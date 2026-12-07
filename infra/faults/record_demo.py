"""Write down when each fault of the demo site starts and ends, while the faults are switched in its own control panel.

    FAULT_TOKEN=... python3 infra/faults/record_demo.py --url http://127.0.0.1:8000
    FAULT_TOKEN=... python3 infra/faults/record_demo.py --url http://localhost/demo-site --interval 5

The demo site (a separate project) lists the faults that are on at `GET <url>/_fault` (header X-Fault-Token), but keeps no
history. This script asks every few seconds and appends to eval/real_runs/faults.jsonl:
  - one `started` line when a fault appears (its id, mode and parameters, the time it was first seen),
  - one `ended` line when it is gone (start, end, duration),
  - the same for `unreachable`: the time the control API did not answer at all (a crashed or stopped site).
Those times are the ground truth for time to detect and time to clear on real runs (`simulated: false`). They are exact to
`--interval` seconds, which every line says (`resolution_s`).

It only reads: it never switches a fault on or off. It only talks to a machine of your own (localhost, a private address,
or a Docker service name). Stop it with Ctrl+C: faults still on are written as `ended` with `"open": true`, because their
real end was not seen.
"""

import argparse
import ipaddress
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_LOG = Path(__file__).resolve().parents[2] / "eval" / "real_runs" / "faults.jsonl"
SOURCE = "demo site control panel, recorded by infra/faults/record_demo.py"
LOCAL_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10"))
MIN_INTERVAL, MAX_INTERVAL = 1.0, 60.0
UNREACHABLE = "unreachable"

# (status, json body or None). Status 0 = no answer at all.
Fetch = Callable[[str, str], tuple[int, Any]]


class Refused(Exception):
    """The script will not do that."""


def check_url(url: str) -> str:
    """The base address without a trailing slash, only when it is a machine of your own. A path (/demo-site) is fine."""
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # noqa: B018  (raises ValueError for a port that is not a number)
    except ValueError as exc:
        raise Refused("that is not a valid address") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise Refused("give a plain address such as http://localhost:8000 or http://localhost/demo-site")
    host = parts.hostname.lower()
    local = host == "localhost"
    try:
        ip = ipaddress.ip_address(host)
        local = any(ip in network for network in LOCAL_NETWORKS if ip.version == network.version)
    except ValueError:
        local = local or ("." not in host and host.replace("-", "").replace("_", "").isalnum())
    if not local:
        raise Refused("this only reads a machine of your own (localhost, a private address, or a Docker service name)")
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed: it could lead to a public address (and the token with it). It shows as its 3xx status."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def fetch_json(url: str, token: str) -> tuple[int, Any]:
    request = urllib.request.Request(url, headers={"X-Fault-Token": token, "Accept": "application/json"}, method="GET")
    try:
        with _OPENER.open(request, timeout=5) as response:  # (the address was checked above; redirects are not followed)
            return response.status, json.loads(response.read(200_000) or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, None


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def fault_key(fault: dict[str, Any]) -> str:
    """The demo site gives each fault an id; without one, its mode and parameters name it."""
    if fault.get("id") is not None:
        return str(fault["id"])
    return json.dumps({"mode": fault.get("mode"), "params": fault.get("params")}, sort_keys=True)


class Recorder:
    def __init__(self, base: str, token: str, log_path: Path, interval: float, fetch: Fetch = fetch_json,
                 clock: Callable[[], float] = time.time):
        self.url, self.token, self.log_path, self.interval = base + "/_fault", token, log_path, interval
        self.fetch, self.clock = fetch, clock
        self.active: dict[str, dict[str, Any]] = {}  # key -> {"fault", "started"}
        self.lines = 0

    def _write(self, record: dict[str, Any]) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({**record, "simulated": False, "source": SOURCE, "resolution_s": self.interval}) + "\n")
        self.lines += 1

    def _start(self, key: str, fault: dict[str, Any], now: float) -> None:
        self.active[key] = {"fault": fault, "started": now}
        self._write({"event": "started", "fault_id": key if key != UNREACHABLE else None, "mode": fault.get("mode"),
                     "params": fault.get("params", {}), "started_at": iso(now)})

    def _end(self, key: str, now: float, still_open: bool = False) -> None:
        item = self.active.pop(key)
        fault = item["fault"]
        record = {"event": "ended", "fault_id": key if key != UNREACHABLE else None, "mode": fault.get("mode"),
                  "params": fault.get("params", {}), "started_at": iso(item["started"]), "ended_at": iso(now),
                  "duration_s": round(now - item["started"], 1)}
        self._write({**record, "open": True} if still_open else record)

    def step(self) -> None:
        """Ask once and write what changed since the last answer."""
        status, body = self.fetch(self.url, self.token)
        now = self.clock()
        if status == 404:
            raise Refused("the demo site answered 404: FAULT_TOKEN is not set there, or this token is not the same")
        if 300 <= status < 400:
            raise Refused(f"the address redirects ({status}): give the demo site's own address on this machine, e.g. its container's port")
        if status != 200 or not isinstance(body, dict):
            if UNREACHABLE not in self.active:
                self._start(UNREACHABLE, {"mode": UNREACHABLE, "params": {"status": status}}, now)
            return
        if UNREACHABLE in self.active:
            self._end(UNREACHABLE, now)
        seen = {fault_key(f): f for f in body.get("faults") or [] if isinstance(f, dict)}
        for key in [k for k in self.active if k not in seen and k != UNREACHABLE]:
            self._end(key, now)
        for key, fault in seen.items():
            if key not in self.active:
                self._start(key, fault, now)

    def close(self) -> None:
        now = self.clock()
        for key in list(self.active):
            self._end(key, now, still_open=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record when the demo site's faults start and end (read only).")
    parser.add_argument("--url", required=True, help="the demo site on this machine, e.g. http://localhost/demo-site")
    parser.add_argument("--token", default="", help="the demo site's FAULT_TOKEN (default: the FAULT_TOKEN variable)")
    parser.add_argument("--interval", type=float, default=5.0, help=f"seconds between checks ({MIN_INTERVAL:g} to {MAX_INTERVAL:g}, default 5)")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG, help="where the records are appended")
    args = parser.parse_args(argv)
    try:
        base = check_url(args.url)
        token = args.token or os.environ.get("FAULT_TOKEN", "")
        if not token:
            raise Refused("a token is needed: --token or the FAULT_TOKEN variable, the same value the demo site has")
        if not MIN_INTERVAL <= args.interval <= MAX_INTERVAL:
            raise Refused(f"--interval must be between {MIN_INTERVAL:g} and {MAX_INTERVAL:g} seconds")
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    recorder = Recorder(base, token, args.log, args.interval)
    print(f"recording {base}/_fault every {args.interval:g} s into {args.log} (Ctrl+C to stop)")
    try:
        while True:
            recorder.step()
            time.sleep(args.interval)
    except Refused as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    finally:
        recorder.close()
        print(f"{recorder.lines} line(s) written to {args.log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
