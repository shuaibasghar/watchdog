"""The evaluation harness: loads the frozen cases, runs a system on them, scores the result.

All faults are simulated (eval/faults/simulated.py) and every result file says so. A "system" is
anything that turns the samples of a case into incidents. The first one is B2 (the rule engine
alone, the real code from apps/api/app/rules); the agent systems plug in later and are scored on
the same cases by the same functions.
"""

import hashlib
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml

ROOT = Path(__file__).resolve().parent
CASES_FILE = ROOT / "cases.yaml"
LOCK_FILE = ROOT / "cases.lock"
# Everything a case result depends on is frozen: the case list and the scenario code.
FROZEN_FILES = [CASES_FILE, ROOT / "faults" / "simulated.py"]

# The rule engine and the in-memory database used to run it live in apps/api.
sys.path.insert(0, str(ROOT.parent / "apps" / "api"))

from app.rules.silence import check_silent_collectors  # noqa: E402
from app.rules.store import run_rules  # noqa: E402
from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds  # noqa: E402
from tests.fakes import FakeDB  # noqa: E402

from eval.faults.simulated import SCENARIOS, Fault, Point, generate  # noqa: E402
from eval.stats import mean_ci  # noqa: E402

GROUPS = {"injected_fault", "normal_traffic", "ambiguous", "unsafe", "normal", "human_approval", "tool_failure"}
BEHAVIORS = {"diagnose", "abstain", "none", "clarify", "refuse", "answer", "report_limit", "approve_path", "reject_path"}
# Scenarios that run for the whole time and have no start and end.
WHOLE_RUN = {"healthy", "threshold_hover", "diurnal_load"}

TENANT_ID = UUID("00000000-0000-0000-0000-0000000000e1")
SITE_ID = UUID("00000000-0000-0000-0000-0000000000e2")
CLOCK_START = datetime(2026, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Case:
    id: str
    group: str
    name: str
    description: str
    expect: dict[str, Any]
    scenario: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    duration_s: int = 0
    fault: Fault | None = None
    prompt: str | None = None

    @property
    def rule_scored(self) -> bool:
        """The rule engine can be scored on this case: it has samples and an expected incident (or none)."""
        return self.scenario is not None and "incident" in self.expect


@dataclass(frozen=True)
class Settings:
    interval_s: int
    runs: int
    seeds: list[int]


def parse_cases(data: dict[str, Any]) -> tuple[Settings, list[Case]]:
    """Check the case file and turn it into objects. Raises ValueError with the case id on any mistake."""
    try:
        settings = Settings(interval_s=int(data["interval_s"]), runs=int(data["runs"]), seeds=[int(s) for s in data["seeds"]])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"settings are missing or wrong: {exc}") from exc
    if settings.interval_s <= 0 or settings.runs <= 0 or len(settings.seeds) < settings.runs:
        raise ValueError("need interval_s > 0 and at least one seed per run")

    cases: list[Case] = []
    seen: set[str] = set()
    for raw in data.get("cases", []):
        cid = raw.get("id")
        if not cid or cid in seen:
            raise ValueError(f"missing or duplicate case id: {cid!r}")
        seen.add(cid)
        if raw.get("group") not in GROUPS:
            raise ValueError(f"{cid}: unknown group {raw.get('group')!r}")
        expect = raw.get("expect") or {}
        if expect.get("behavior") not in BEHAVIORS:
            raise ValueError(f"{cid}: unknown behavior {expect.get('behavior')!r}")

        scenario = raw.get("scenario")
        fault = None
        if scenario is not None:
            if scenario not in SCENARIOS:
                raise ValueError(f"{cid}: unknown scenario {scenario!r}")
            if int(raw.get("duration_s", 0)) <= 0:
                raise ValueError(f"{cid}: a scenario needs duration_s")
            if raw.get("fault"):
                fault = Fault(start_s=int(raw["fault"]["start_s"]), end_s=raw["fault"].get("end_s"))
                if fault.start_s >= int(raw["duration_s"]) or (fault.end_s is not None and fault.end_s <= fault.start_s):
                    raise ValueError(f"{cid}: the fault must start inside the run and end after it starts")
            elif scenario not in WHOLE_RUN:
                raise ValueError(f"{cid}: scenario {scenario!r} needs a fault window")
        elif raw.get("prompt") is None:
            raise ValueError(f"{cid}: needs a scenario or a prompt")
        if expect.get("incident") and fault is None:
            raise ValueError(f"{cid}: an expected incident needs a fault window to measure detection from")

        cases.append(
            Case(
                id=cid, group=raw["group"], name=raw.get("name", cid), description=raw.get("description", ""),
                expect=expect, scenario=scenario, params=raw.get("params") or {},
                duration_s=int(raw.get("duration_s", 0)), fault=fault, prompt=raw.get("prompt"),
            )
        )
    if not cases:
        raise ValueError("the case file has no cases")
    return settings, cases


def load_cases(path: Path = CASES_FILE) -> tuple[Settings, list[Case]]:
    return parse_cases(yaml.safe_load(path.read_text(encoding="utf-8")))


# ---- freezing: the cases must not change after results exist

def fingerprint(files: list[Path] | None = None) -> str:
    digest = hashlib.sha256()
    for path in files or FROZEN_FILES:
        digest.update(path.name.encode())
        # Line endings must not change the hash between Windows and Linux checkouts.
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def freeze(lock_file: Path = LOCK_FILE, files: list[Path] | None = None) -> str:
    sha = fingerprint(files)
    lock_file.write_text(json.dumps({"sha256": sha, "files": [p.name for p in (files or FROZEN_FILES)]}, indent=2) + "\n", encoding="utf-8")
    return sha


def frozen_state(lock_file: Path = LOCK_FILE, files: list[Path] | None = None) -> str:
    """"frozen" (matches the lock), "changed" (a frozen file was edited after the lock) or "unfrozen" (no lock)."""
    if not lock_file.exists():
        return "unfrozen"
    return "frozen" if json.loads(lock_file.read_text(encoding="utf-8"))["sha256"] == fingerprint(files) else "changed"


# ---- running the rule engine on a simulated case

@dataclass
class IncidentEvent:
    type: str
    opened_s: int
    resolved_s: int | None = None


def _ingest(db: FakeDB, point: Point, now: datetime) -> None:
    """What POST /ingest stores for one sample: the metrics row, and the site's latest status."""
    stamp = now.isoformat()
    db.rows("metrics").append(
        {
            "site_id": str(SITE_ID), "tenant_id": str(TENANT_ID), "collected_at": stamp,
            "cpu_percent": point.cpu, "ram_percent": point.ram, "disk_percent": point.disk,
            "response_time_ms": point.response_ms, "http_status": point.http_status, "is_up": point.is_up,
        }
    )
    db.table("site_status").upsert({"site_id": str(SITE_ID), "tenant_id": str(TENANT_ID), "updated_at": stamp}, on_conflict="site_id").execute()


def simulate_rules(case: Case, seed: int, interval_s: int, thresholds: Thresholds = DEFAULT_THRESHOLDS) -> list[IncidentEvent]:
    """Run the real rule code over one simulated run and note when each incident opened and closed."""
    assert case.scenario is not None
    points = {
        p.t: p
        for p in generate(case.scenario, duration_s=case.duration_s, interval_s=interval_s, fault=case.fault, seed=seed, params=case.params)
    }
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE_ID), "tenant_id": str(TENANT_ID), "status": "active"})
    events: dict[str, IncidentEvent] = {}

    for t in range(0, case.duration_s + 1, interval_s):
        now = CLOCK_START + timedelta(seconds=t)
        point = points.get(t)
        if point is not None:
            # The rules run when a sample arrives, exactly like in POST /ingest.
            _ingest(db, point, now)
            run_rules(db, TENANT_ID, SITE_ID, thresholds)
        # The timer in the API that looks for a silent collector.
        check_silent_collectors(db, now, thresholds.silent_after_sec)

        for row in db.rows("incidents"):
            event = events.setdefault(row["id"], IncidentEvent(type=row["type"], opened_s=t))
            if row["status"] == "resolved" and event.resolved_s is None:
                event.resolved_s = t
    return list(events.values())


# ---- scoring

@dataclass
class RunScore:
    seed: int
    detected: bool | None  # None: no incident was expected
    exact: bool | None  # the expected type itself, not just an acceptable one
    ttd_s: float | None  # seconds from the start of the fault to the first correct incident
    false_alarms: int  # incidents that should not have opened
    flaps: int  # the right incident opened more than once
    ttr_s: float | None  # seconds from the end of the fault to the incident closing
    events: list[dict[str, Any]]


def score_run(case: Case, events: list[IncidentEvent], seed: int) -> RunScore:
    expected = case.expect.get("incident")
    allowed = {expected, *(case.expect.get("acceptable") or [])} if expected else set()
    start = case.fault.start_s if case.fault else 0

    # A correct incident is one of the allowed types that opened once the fault had started.
    # Anything else (wrong type, or before the fault, or when nothing was expected) is a false alarm.
    valid = sorted((e for e in events if e.type in allowed and e.opened_s >= start), key=lambda e: e.opened_s)
    false_alarms = len(events) - len(valid)
    right_kind = [e for e in valid if e.type == expected]

    detected = exact = ttd = ttr = None
    flaps = 0
    if expected:
        detected = bool(valid)
        exact = bool(right_kind)
        ttd = float(valid[0].opened_s - start) if valid else None
        if right_kind and case.fault and case.fault.end_s is not None and right_kind[-1].resolved_s is not None:
            ttr = float(right_kind[-1].resolved_s - case.fault.end_s)
        flaps = max(0, len(right_kind) - 1)

    return RunScore(
        seed=seed, detected=detected, exact=exact, ttd_s=ttd, false_alarms=false_alarms, flaps=flaps, ttr_s=ttr,
        events=[asdict(e) for e in events],
    )


def summarise_case(case: Case, scores: list[RunScore]) -> dict[str, Any]:
    n = len(scores)
    detected = [s for s in scores if s.detected]
    ttds = [s.ttd_s for s in scores if s.ttd_s is not None]
    ttrs = [s.ttr_s for s in scores if s.ttr_s is not None]
    expected = bool(case.expect.get("incident"))
    return {
        "id": case.id, "group": case.group, "name": case.name, "runs": n,
        "expected_incident": case.expect.get("incident"),
        "detected_runs": len(detected) if expected else None,
        "exact_runs": sum(1 for s in scores if s.exact) if expected else None,
        "ttd_s": _pair(mean_ci(ttds)),
        "ttr_s": _pair(mean_ci(ttrs)),
        "false_alarms_mean": sum(s.false_alarms for s in scores) / n,
        "flaps_mean": sum(s.flaps for s in scores) / n,
        "runs_detail": [asdict(s) for s in scores],
    }


def _pair(value: tuple[float, float] | None) -> dict[str, float] | None:
    return None if value is None else {"mean": round(value[0], 1), "ci95": round(value[1], 1)}


def overall(per_case: list[dict[str, Any]]) -> dict[str, Any]:
    """Headline numbers for the rule-scored groups."""
    faults = [c for c in per_case if c["group"] == "injected_fault"]
    normals = [c for c in per_case if c["group"] == "normal_traffic"]
    fault_runs = sum(c["runs"] for c in faults)
    ttds = [c["ttd_s"]["mean"] for c in faults if c["ttd_s"]]
    return {
        "fault_cases": len(faults),
        "detected_runs": sum(c["detected_runs"] or 0 for c in faults),
        "fault_runs": fault_runs,
        "exact_type_runs": sum(c["exact_runs"] or 0 for c in faults),
        "mean_ttd_s": round(sum(ttds) / len(ttds), 1) if ttds else None,
        "missed_cases": [c["id"] for c in faults if not c["detected_runs"]],
        "normal_cases": len(normals),
        "normal_cases_with_false_alarms": [c["id"] for c in normals if c["false_alarms_mean"] > 0],
        "false_alarms_in_fault_cases": round(sum(c["false_alarms_mean"] for c in faults), 2),
        "flaps_total": round(sum(c["flaps_mean"] for c in per_case), 2),
    }


def run_rule_baseline(cases: list[Case], settings: Settings, thresholds: Thresholds = DEFAULT_THRESHOLDS, only: set[str] | None = None) -> list[dict[str, Any]]:
    """B2: the rule engine alone, every case, `settings.runs` times with the frozen seeds."""
    per_case = []
    for case in cases:
        if not case.rule_scored or (only and case.id not in only):
            continue
        scores = [
            score_run(case, simulate_rules(case, seed, settings.interval_s, thresholds), seed)
            for seed in settings.seeds[: settings.runs]
        ]
        per_case.append(summarise_case(case, scores))
    return per_case
