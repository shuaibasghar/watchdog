"""Demo website that WatchDog monitors locally. It misbehaves on purpose, so REAL faults can be injected for testing and
for the evaluation: a slow home page, a share of 500 errors, a page that always fails, a process that burns CPU, memory
that leaks, and traffic that the injection script (infra/faults/inject.py) sends at it.

The faults are switched by `POST /_fault`, and that endpoint is OFF unless the environment variable FAULT_TOKEN is set
(then it needs the same value in the header X-Fault-Token). Without the token the endpoint does not exist (404), so a
demo site that is reachable from the internet cannot be driven by strangers. Never set a token on a real site.
"""

import asyncio
import gc
import multiprocessing
import os
import random
import secrets
import threading
import time
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

app = FastAPI(title="WatchDog Demo Site")

MAX_SLOW_SECONDS = 30
MAX_CPU_WORKERS = 4
MAX_MEMORY_CAP_MB = 1024
MODES = ("none", "slow", "errors", "down", "cpu", "memory")


# ---- the fault that is on now

class Fault(BaseModel):
    """What the injection script may ask for. Strict: anything else is refused, and every number has a ceiling."""

    model_config = ConfigDict(extra="forbid")
    mode: str
    seconds: float = Field(3.0, ge=0, le=MAX_SLOW_SECONDS)  # slow: how long the home page waits
    probability: float = Field(0.5, ge=0, le=1)  # errors: the share of requests that fail
    workers: int = Field(1, ge=1, le=MAX_CPU_WORKERS)  # cpu: how many processes burn
    mb_per_minute: int = Field(120, ge=1, le=600)  # memory: how fast it grows
    cap_mb: int = Field(400, ge=1, le=MAX_MEMORY_CAP_MB)  # memory: where it stops


_lock = threading.Lock()
_state: dict[str, Any] = {"mode": "none", "params": {}, "since": None}
_burners: list[multiprocessing.Process] = []
_hog: list[bytearray] = []
_hog_stop = threading.Event()


def _burn() -> None:  # pragma: no cover - runs in another process
    x = 1.0
    while True:
        x = (x * 1.0000001) % 1000.0


def _grow(per_chunk_s: float, cap_mb: int, stop: threading.Event) -> None:
    while not stop.is_set() and len(_hog) < cap_mb:
        _hog.append(bytearray(1024 * 1024))
        stop.wait(per_chunk_s)


def reset() -> None:
    """Back to normal: stop the burners, free the memory."""
    global _hog_stop
    for process in _burners:
        process.terminate()
    for process in _burners:
        process.join(timeout=2)
    _burners.clear()
    _hog_stop.set()
    _hog.clear()
    _hog_stop = threading.Event()
    gc.collect()
    _state.update(mode="none", params={}, since=None)


def apply(fault: Fault) -> dict[str, Any]:
    if fault.mode not in MODES:
        raise ValueError(f"unknown mode {fault.mode!r}")
    with _lock:
        reset()
        if fault.mode == "cpu":
            for _ in range(fault.workers):
                process = multiprocessing.Process(target=_burn, daemon=True)
                process.start()
                _burners.append(process)
        elif fault.mode == "memory":
            threading.Thread(target=_grow, args=(60.0 / fault.mb_per_minute, fault.cap_mb, _hog_stop), daemon=True).start()
        if fault.mode != "none":
            _state.update(mode=fault.mode, params=fault.model_dump(exclude={"mode"}), since=time.time())
        return status()


def status() -> dict[str, Any]:
    return {"mode": _state["mode"], "params": _state["params"], "since": _state["since"], "burning_processes": len(_burners), "memory_held_mb": len(_hog)}


def _allowed(token: str | None) -> None:
    expected = os.environ.get("FAULT_TOKEN", "")
    # No token set: the endpoint does not exist. A wrong or missing header is refused the same way as no endpoint, so
    # nothing is learned from the answer.
    if not expected or not token or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=404)


@app.get("/_fault")
def fault_status(x_fault_token: str | None = Header(None)) -> dict[str, Any]:
    _allowed(x_fault_token)
    return status()


@app.post("/_fault")
def fault_set(fault: Fault, x_fault_token: str | None = Header(None)) -> dict[str, Any]:
    _allowed(x_fault_token)
    if fault.mode not in MODES:
        raise HTTPException(status_code=422, detail=f"mode must be one of {', '.join(MODES)}")
    return apply(fault)


# ---- the site

@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    mode, params = _state["mode"], _state["params"]
    if mode == "slow":
        await asyncio.sleep(params.get("seconds", 3.0))
    elif mode == "errors" and random.random() < params.get("probability", 0.5):
        raise HTTPException(status_code=500, detail="simulated failure")
    elif mode == "down":
        raise HTTPException(status_code=500, detail="simulated failure")
    return "<h1>WatchDog demo site</h1><p>Everything is fine.</p>"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/poll")
def poll() -> dict[str, bool]:
    """A cheap endpoint a client can call far too often."""
    return {"ok": True}


@app.get("/search")
def search(q: str = Query("", max_length=200)) -> dict[str, list[str]]:
    return {"results": []}


@app.get("/slow")
async def slow(seconds: float = Query(5, ge=0, le=MAX_SLOW_SECONDS)) -> dict[str, float]:
    """Responds after a delay, to simulate a slow endpoint."""
    await asyncio.sleep(seconds)
    return {"delayed_seconds": seconds}


@app.get("/error")
def error() -> None:
    """Always returns 500, to simulate a 5xx spike."""
    raise HTTPException(status_code=500, detail="simulated failure")
