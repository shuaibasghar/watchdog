"""The rule for containers and processes: one that is not running for a while is a `container_crash`.

Only the ones the owner marked for monitoring are ever reported, so a stopped container here is one the owner said
should be running. "A while" is `service_down_after_sec`, so a restart that takes a few seconds is not an incident.
A container that keeps restarting has the state "restarting" and counts the same way.
"""

from datetime import datetime
from typing import Any

from app.rules.engine import Evaluation, Finding
from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds
from app.site_state import parse_timestamp

MAX_NAMES_IN_TITLE = 5


def evaluate_services(rows: list[dict[str, Any]], now: datetime, thresholds: Thresholds = DEFAULT_THRESHOLDS) -> Evaluation:
    """`rows` are site_services rows. No rows means nothing is monitored, and nothing is said about it."""
    result = Evaluation()
    if not rows:
        return result

    down = []
    for row in rows:
        if row["state"] == "running":
            continue
        age = (now - parse_timestamp(row["state_since"])).total_seconds()
        if age >= thresholds.service_down_after_sec:
            down.append({"name": row["name"], "kind": row["kind"], "state": row["state"], "for_seconds": round(age), "restarts": row.get("restarts", 0)})

    if down:
        names = ", ".join(d["name"] for d in down[:MAX_NAMES_IN_TITLE]) + (" and more" if len(down) > MAX_NAMES_IN_TITLE else "")
        result.firing["container_crash"] = Finding(
            type="container_crash",
            severity="critical",
            title=f"{len(down)} monitored service{'s' if len(down) != 1 else ''} not running: {names}",
            evidence={"services": down[:20]},
        )
    elif all(r["state"] == "running" for r in rows):
        result.clear.add("container_crash")
    # A service that stopped a moment ago is neither: it is left as it is until the time has passed.
    return result


def merge(first: Evaluation, second: Evaluation) -> Evaluation:
    """Combine two evaluations. A problem that is firing in either one is not also cleared."""
    firing = {**first.firing, **second.firing}
    return Evaluation(firing=firing, clear=(first.clear | second.clear) - set(firing))
