"""Demo website that WatchDog monitors locally. It has endpoints that misbehave on purpose,
so faults (slow responses, 5xx spikes) can be injected for testing and evaluation."""

import asyncio

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

app = FastAPI(title="WatchDog Demo Site")

MAX_SLOW_SECONDS = 30


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return "<h1>WatchDog demo site</h1><p>Everything is fine.</p>"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/slow")
async def slow(seconds: float = Query(5, ge=0, le=MAX_SLOW_SECONDS)) -> dict[str, float]:
    """Responds after a delay, to simulate a slow endpoint."""
    await asyncio.sleep(seconds)
    return {"delayed_seconds": seconds}


@app.get("/error")
def error() -> None:
    """Always returns 500, to simulate a 5xx spike."""
    raise HTTPException(status_code=500, detail="simulated failure")
