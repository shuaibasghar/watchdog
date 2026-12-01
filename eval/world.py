"""A simulated server, moved forward one sample at a time through the REAL code of the API.

Each step does what the API does for one sample from a collector: store the metrics, the containers and the error
logs, run the rule engine, and (on a timer) look for a silent collector. Every system under test (the rules alone,
the agent, the one-call baseline) is given a World, so they all see exactly the same facts.

The in-memory database and the clock are the only things that are not real. Everything is SIMULATED.
"""

import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.libraries_store import evaluate_libraries
from app.rules.silence import check_silent_collectors
from app.rules.store import apply_evaluation, run_rules
from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds
from app.schemas import ServiceIn
from app.services_store import sync_services
from app.updates_store import evaluate_updates
from tests.fakes import FakeDB

from eval.faults.simulated import Fault, Point, generate
from eval.faults.world_facts import ALLOWED_CONTAINERS, SERVICES, Tick, logs, service_states

TENANT_ID = UUID("00000000-0000-0000-0000-0000000000e1")
SITE_ID = UUID("00000000-0000-0000-0000-0000000000e2")
CLOCK_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
# A separate random stream for the facts, so they never shift the numbers.
FACTS_SEED_OFFSET = 20_011


@dataclass
class IncidentEvent:
    type: str
    opened_s: int
    resolved_s: int | None = None


def site_settings() -> dict[str, Any]:
    # Actions are on and one container may be restarted: the agent can propose, and still only the owner approves.
    return {"runtime": "docker", "proxy": "caddy", "actions_enabled": True, "containers": list(ALLOWED_CONTAINERS)}


class World:
    def __init__(self, scenario: str, *, duration_s: int, interval_s: int, fault: Fault | None, seed: int, params: dict[str, Any] | None = None, thresholds: Thresholds = DEFAULT_THRESHOLDS):
        self.scenario, self.duration_s, self.interval_s = scenario, duration_s, interval_s
        self.fault, self.params, self.thresholds = fault, params or {}, thresholds
        self._points = {p.t: p for p in generate(scenario, duration_s=duration_s, interval_s=interval_s, fault=fault, seed=seed, params=params)}
        self._rng = random.Random(seed + FACTS_SEED_OFFSET)
        self.db = FakeDB()
        self.db.rows("sites").append(
            {"id": str(SITE_ID), "tenant_id": str(TENANT_ID), "name": "Acme Shop", "status": "active", "settings": site_settings()}
        )
        self.events: dict[str, IncidentEvent] = {}
        self.t = -interval_s  # nothing has happened yet

    def now(self, t: int | None = None) -> datetime:
        return CLOCK_START + timedelta(seconds=self.t if t is None else t)

    def step(self) -> None:
        self.t += self.interval_s
        t, now = self.t, self.now()
        point = self._points.get(t)
        if point is not None:
            self._ingest(point, now)
            tick = Tick(t=t, i=t // self.interval_s, fault=self.fault, point=point, params=self.params, rng=self._rng)
            self._facts(tick, now)
            # The rules run when a sample arrives, exactly like in POST /ingest.
            run_rules(self.db, TENANT_ID, SITE_ID, self.thresholds, now=now)
        # The timer in the API that looks for a silent collector.
        check_silent_collectors(self.db, now, self.thresholds.silent_after_sec)
        for row in self.db.rows("incidents"):
            # The real table fills this in itself (default now()); the in-memory one does not.
            row.setdefault("opened_at", now.isoformat())
            event =self.events.setdefault(row["id"], IncidentEvent(type=row["type"], opened_s=t))
            if row["status"] == "resolved" and event.resolved_s is None:
                event.resolved_s = t

    def advance_to(self, t_end: int) -> "World":
        while self.t + self.interval_s <= t_end:
            self.step()
        return self

    def incident_events(self) -> list[IncidentEvent]:
        return list(self.events.values())

    # ---- what one sample stores

    def _traffic(self, point: Point) -> dict[str, Any]:
        if point.requests is None:
            return {}
        return {
            "requests": point.requests, "request_seconds": self.interval_s,
            "top_path": point.top_path, "top_path_requests": point.top_path_requests,
        }

    def _ingest(self, point: Point, now: datetime) -> None:
        stamp = now.isoformat()
        self.db.rows("metrics").append(
            {
                "site_id": str(SITE_ID), "tenant_id": str(TENANT_ID), "collected_at": stamp,
                "cpu_percent": point.cpu, "ram_percent": point.ram, "disk_percent": point.disk,
                "response_time_ms": point.response_ms, "http_status": point.http_status, "is_up": point.is_up,
                # Only present when the case has an access log, as a collector without one sends nothing.
                **self._traffic(point),
            }
        )
        self.db.table("site_status").upsert(
            {
                "site_id": str(SITE_ID), "tenant_id": str(TENANT_ID), "is_up": point.is_up, "cpu_percent": point.cpu, "ram_percent": point.ram,
                "disk_percent": point.disk, "response_time_ms": point.response_ms, "http_status": point.http_status, "updated_at": stamp,
            },
            on_conflict="site_id",
        ).execute()

    def _facts(self, tick: Tick, now: datetime) -> None:
        states = service_states(self.scenario, tick)
        sync_services(
            self.db, TENANT_ID, SITE_ID,
            [ServiceIn(name=n, kind="container", state=states[n], uptime_seconds=3600 + tick.t if states[n] == "running" else None, restarts=0) for n in SERVICES],
            now,
        )
        self._reports(tick)
        for line in logs(self.scenario, tick):
            self.db.rows("error_logs").append(
                {
                    "site_id": str(SITE_ID), "tenant_id": str(TENANT_ID), "occurred_at": now.isoformat(), "source": line.source, "container_name": None,
                    "level": line.level, "http_status": line.http_status, "method": line.method, "path": line.path, "message": line.message,
                }
            )

    # ---- what the collector reports now and then about the server's packages and the website's libraries

    def _reports(self, tick: Tick) -> None:
        """Package updates and library problems, as the real ingest and the library job would turn them into incidents.

        A case lists them in its params; while the fault is active they are there, and when it ends they are gone (the updates were
        installed, the libraries were updated). The library lookup itself is not simulated: its answer is the list in the params."""
        spec = self.params.get("updates")
        if spec is not None:
            record = {"upgradable": spec["upgradable"], "security": spec["security"], "reboot_required": spec.get("reboot_required", False), "packages": spec.get("packages", []), "os": "Ubuntu 22.04"}
            if not tick.active:
                record = {**record, "security": 0}
            apply_evaluation(self.db, TENANT_ID, SITE_ID, evaluate_updates(record))
        libraries = self.params.get("libraries")
        if libraries is not None:
            apply_evaluation(self.db, TENANT_ID, SITE_ID, evaluate_libraries(libraries if tick.active else []))
