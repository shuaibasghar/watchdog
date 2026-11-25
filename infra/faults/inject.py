"""Inject REAL faults into the local demo site and write down exactly when, for the evaluation.

    python infra/faults/inject.py list
    python infra/faults/inject.py run crash   --duration 1200
    python infra/faults/inject.py run slow    --duration 1200 --seconds 3
    python infra/faults/inject.py run errors  --duration 600  --probability 0.6
    python infra/faults/inject.py run down    --duration 1200
    python infra/faults/inject.py run cpu     --duration 1200 --workers 2
    python infra/faults/inject.py run memory  --duration 1200 --mb-per-minute 120 --cap-mb 400
    python infra/faults/inject.py run poll    --duration 1200 --rate 4
    python infra/faults/inject.py run flood   --duration 1200 --rate 25
    python infra/faults/inject.py clear

What they do to the demo site (infra/docker-compose.yml, `FAULT_TOKEN` set in .env):
  crash   stops the demo container with `docker stop`, starts it again at the end
  slow    the home page waits N seconds before it answers
  errors  a share of the home page requests fail with 500
  down    the home page always fails with 500 (the app is up, something behind it is not)
  cpu     real processes burn CPU inside the demo container
  memory  the demo container holds more and more memory, up to a cap
  poll    sends N requests a second to ONE path (/api/poll): a client that polls too often
  flood   sends N requests a second to MANY different paths (many of them 404): a flood

Every run is written to a JSON lines file (default eval/real_runs/faults.jsonl) with the start and the end time. That is
the ground truth the evaluation needs to measure how fast WatchDog noticed. The fault is always cleared at the end, also
when the script is stopped with Ctrl+C.

SAFETY. This only talks to a machine of your own: localhost, a private address, or a name with no dot (a Docker service).
It refuses anything else, and there is no switch to allow it: it must not become a tool to load somebody else's site.
Rates and durations have a ceiling. Everything it does is REAL traffic and REAL load on the demo site, and the result
is labelled `simulated: false`.
"""

import argparse
import ipaddress
import json
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# The CPU steal of this machine during a run is written in the record (eval/hostinfo.py).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from eval.hostinfo import CpuSteal  # noqa: E402

DEFAULT_URL = "http://localhost:8082"  # the demo site through Caddy, so the requests reach Caddy's access log
DEFAULT_CONTAINER = "watchdog-demo-site"
DEFAULT_LOG = Path(__file__).resolve().parents[2] / "eval" / "real_runs" / "faults.jsonl"
MAX_DURATION_S = 7200
MAX_RATE = 200  # requests a second
MAX_WORKERS = 4
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
FAULTS = ("crash", "slow", "errors", "down", "cpu", "memory", "poll", "flood")
SERVER_FAULTS = {"slow", "errors", "down", "cpu", "memory"}  # switched on the demo site itself
LOAD_FAULTS = {"poll", "flood"}  # traffic sent at it
# The machines of your own: this computer, a home or office network, and the addresses Docker hands out. Not Python's
# is_private, which also counts documentation ranges such as 203.0.113.0/24 that no real machine uses.
LOCAL_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10"))
FLOOD_PATHS = ("/", "/search?q={n}", "/wp-login.php", "/.env", "/admin", "/products/{n}", "/api/items/{n}", "/about", "/xmlrpc.php", "/{n}")


class Refused(Exception):
    """The script will not do that."""


# ---- where it may point

def check_target(url: str) -> str:
    """The base address, only when it is a machine of your own."""
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # reading it raises ValueError for a port that is not a number
    except ValueError as exc:
        raise Refused("that is not a valid address") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.path not in ("", "/"):
        raise Refused("give a plain address such as http://localhost:8082")
    host = parts.hostname.lower()
    local = host == "localhost"
    try:
        ip = ipaddress.ip_address(host)
        local = any(ip in network for network in LOCAL_NETWORKS if ip.version == network.version)
    except ValueError:
        local = local or ("." not in host and bool(NAME.match(host)))  # a Docker service name, like `caddy`
    if not local:
        raise Refused("this only works on your own machine (localhost, a private address, or a Docker service name)")
    return f"{parts.scheme}://{parts.netloc}"


def check_limits(duration: float, rate: float | None = None, workers: int | None = None) -> None:
    if not 1 <= duration <= MAX_DURATION_S:
        raise Refused(f"the duration must be from 1 to {MAX_DURATION_S} seconds")
    if rate is not None and not 0 < rate <= MAX_RATE:
        raise Refused(f"the rate must be above 0 and at most {MAX_RATE} requests a second")
    if workers is not None and not 1 <= workers <= MAX_WORKERS:
        raise Refused(f"workers must be from 1 to {MAX_WORKERS}")


# ---- the demo site's switch

Http = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Any]]


def http_json(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, Any]:
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the address was checked above
            raw = response.read(65536)
            status = response.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(65536), exc.code
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


class Control:
    """Talks to POST /_fault of the demo site."""

    def __init__(self, base: str, token: str, http: Http = http_json):
        self.url, self.token, self.http = base + "/_fault", token, http

    def _call(self, method: str, body: dict[str, Any] | None = None) -> Any:
        headers = {"X-Fault-Token": self.token, "Content-Type": "application/json"}
        status, data = self.http(method, self.url, headers, json.dumps(body).encode() if body is not None else None)
        if status == 404:
            raise Refused("the demo site has no fault endpoint: set FAULT_TOKEN in .env, restart the site, and give the same token here")
        if status != 200:
            raise Refused(f"the demo site refused the request (HTTP {status})")
        return data

    def set(self, mode: str, **params: Any) -> Any:
        return self._call("POST", {"mode": mode, **params})

    def clear(self) -> Any:
        return self._call("POST", {"mode": "none"})

    def status(self) -> Any:
        return self._call("GET")


# ---- traffic

Fetch = Callable[[str], int]


def fetch_status(url: str) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": "WatchDog-FaultInjector/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310 - the address was checked above
            response.read(1024)
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0


def send_load(
    base: str, kind: str, rate: float, duration: float, *, fetch: Fetch = fetch_status,
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep, rng: random.Random | None = None,
) -> dict[str, int]:
    """Send `rate` requests a second for `duration` seconds. Returns what was sent and how many failed."""
    rng = rng or random.Random()
    started = clock()
    sent = failed = 0
    while True:
        due = started + sent / rate
        now = clock()
        if now - started >= duration:
            break
        if due > now:
            sleep(min(due - now, 0.5))
            continue
        path = "/api/poll" if kind == "poll" else rng.choice(FLOOD_PATHS).format(n=rng.randint(1, 9999))
        status = fetch(base + path)
        sent += 1
        failed += 1 if status == 0 or status >= 500 else 0
    return {"sent": sent, "failed": failed}


# ---- one run

def append_log(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


def run_fault(
    fault: str, duration: float, *, url: str = DEFAULT_URL, token: str = "", params: dict[str, Any] | None = None,
    container: str = DEFAULT_CONTAINER, log_path: Path = DEFAULT_LOG, http: Http = http_json, fetch: Fetch = fetch_status,
    docker: Callable[[list[str]], int] | None = None, clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> dict[str, Any]:
    """Start the fault, hold it for `duration` seconds, always clear it, write down when. Returns the record."""
    params = dict(params or {})
    if fault not in FAULTS:
        raise Refused(f"unknown fault {fault!r}; choose one of: {', '.join(FAULTS)}")
    base = check_target(url)
    check_limits(duration, params.get("rate") if fault in LOAD_FAULTS else None, params.get("workers") if fault == "cpu" else None)
    if fault == "crash" and not NAME.match(container):
        raise Refused("that is not a plain container name")
    if fault in SERVER_FAULTS and not token:
        raise Refused("a token is needed: set FAULT_TOKEN in .env and give the same value with --token or in the FAULT_TOKEN variable")
    if docker is None:
        docker = lambda args: subprocess.run(["docker", *args], capture_output=True, text=True, check=False, shell=False).returncode  # noqa: E731, S603, S607

    control = Control(base, token, http)
    record: dict[str, Any] = {"fault": fault, "params": params, "duration_s": duration, "target": base, "simulated": False}
    steal = CpuSteal()
    started_at = now()
    record["started_at"] = started_at.isoformat()
    result: dict[str, Any] = {}
    try:
        if fault == "crash":
            if docker(["stop", container]) != 0:
                raise Refused(f"`docker stop {container}` did not work")
            sleep(duration)
        elif fault in SERVER_FAULTS:
            control.set(fault, **params)
            sleep(duration)
        else:
            result = send_load(base, fault, float(params["rate"]), duration, fetch=fetch, clock=clock, sleep=sleep)
    finally:
        record["ended_at"] = now().isoformat()
        # Whatever happened, the site is put back.
        cleanup: list[str] = []
        if fault == "crash" and docker(["start", container]) != 0:
            cleanup.append(f"could NOT start {container} again: run `docker start {container}`")
        if fault in SERVER_FAULTS:
            try:
                control.clear()
            except Refused as exc:
                cleanup.append(f"could NOT clear the fault: {exc}")
        record["cleanup_problems"] = cleanup
        record["host"] = steal.stop()
        record.update(result)
        append_log(log_path, record)
    return record


# ---- the command line

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inject real faults into the local demo site and log when.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show the faults")
    clear = sub.add_parser("clear", help="switch every fault off now")
    run = sub.add_parser("run", help="run one fault for a while")
    run.add_argument("fault", choices=FAULTS)
    run.add_argument("--duration", type=float, required=True, help="seconds to hold the fault")
    run.add_argument("--seconds", type=float, help="slow: how long the home page waits (default 3)")
    run.add_argument("--probability", type=float, help="errors: the share of requests that fail (default 0.5)")
    run.add_argument("--workers", type=int, help="cpu: processes that burn (default 1)")
    run.add_argument("--mb-per-minute", type=int, dest="mb_per_minute", help="memory: growth (default 120)")
    run.add_argument("--cap-mb", type=int, dest="cap_mb", help="memory: where it stops (default 400)")
    run.add_argument("--rate", type=float, help="poll and flood: requests a second (defaults 4 and 25)")
    run.add_argument("--container", default=DEFAULT_CONTAINER, help="crash: the container to stop")
    for p in (run, clear):
        p.add_argument("--url", default=DEFAULT_URL, help=f"the demo site (default {DEFAULT_URL})")
        p.add_argument("--token", default="", help="the FAULT_TOKEN of the demo site (default: the FAULT_TOKEN variable)")
    run.add_argument("--log", type=Path, default=DEFAULT_LOG, help="where the record is written")
    return parser


def main(argv: list[str] | None = None, **hooks: Any) -> int:
    import os

    args = build_parser().parse_args(argv)
    if args.command == "list":
        for name in FAULTS:
            print(name)
        return 0
    token = args.token or os.environ.get("FAULT_TOKEN", "")
    try:
        if args.command == "clear":
            Control(check_target(args.url), token, hooks.get("http", http_json)).clear()
            print("cleared")
            return 0
        params = {k: v for k, v in {
            "seconds": args.seconds, "probability": args.probability, "workers": args.workers,
            "mb_per_minute": args.mb_per_minute, "cap_mb": args.cap_mb, "rate": args.rate,
        }.items() if v is not None}
        if args.fault in LOAD_FAULTS:
            params.setdefault("rate", 4 if args.fault == "poll" else 25)
        # Only what the fault uses goes on, so an option for another fault cannot reach the demo site.
        used = {"slow": ("seconds",), "errors": ("probability",), "cpu": ("workers",), "memory": ("mb_per_minute", "cap_mb"), "poll": ("rate",), "flood": ("rate",)}.get(args.fault, ())
        params = {k: v for k, v in params.items() if k in used}
        record = run_fault(args.fault, args.duration, url=args.url, token=token, params=params, container=args.container, log_path=args.log, **hooks)
    except Refused as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(record, indent=2, sort_keys=True))
    return 1 if record["cleanup_problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
