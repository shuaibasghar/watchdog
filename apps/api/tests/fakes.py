"""A tiny in-memory stand-in for the Supabase client, enough for the queries the API makes."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from postgrest.exceptions import APIError


def _ts(value: Any) -> Any:
    """Compare timestamp strings as datetimes, anything else as it is."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return value
    return value


ACTIVE_COMMAND = ("pending", "approved", "running")


class FakeQuery:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table = db, table
        self.op, self.payload, self.filters = "select", None, []
        self.order_by: tuple[str, bool] | None = None
        self.max_rows: int | None = None
        self.on_conflict: list[str] = []
        self.want_count = False
        self.ignore_duplicates = False

    # ---- builders
    def select(self, *_a, count=None, **_k): self.op = "select"; self.want_count = count is not None; return self
    def insert(self, row): self.op, self.payload = "insert", ([dict(r) for r in row] if isinstance(row, list) else dict(row)); return self
    def update(self, row): self.op, self.payload = "update", dict(row); return self
    def delete(self, **_options): self.op = "delete"; return self

    def upsert(self, row, on_conflict="", ignore_duplicates=False):
        self.op, self.payload = "upsert", dict(row)
        self.on_conflict = [c for c in on_conflict.split(",") if c]
        self.ignore_duplicates = ignore_duplicates
        return self

    def eq(self, column, value): self.filters.append(lambda r: r.get(column) == value); return self
    def neq(self, column, value): self.filters.append(lambda r: r.get(column) != value); return self
    def gte(self, column, value): self.filters.append(lambda r: r.get(column) is not None and _ts(r[column]) >= _ts(value)); return self
    def lte(self, column, value): self.filters.append(lambda r: r.get(column) is not None and _ts(r[column]) <= _ts(value)); return self
    def lt(self, column, value): self.filters.append(lambda r: r.get(column) is not None and _ts(r[column]) < _ts(value)); return self
    def is_(self, column, value): self.filters.append(lambda r: (r.get(column) is None) == (value == "null")); return self
    def in_(self, column, values): self.filters.append(lambda r: r.get(column) in values); return self
    def order(self, column, desc=False): self.order_by = (column, desc); return self
    def limit(self, count): self.max_rows = count; return self

    # ---- run
    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            batch = self.payload if isinstance(self.payload, list) else [self.payload]
            return SimpleNamespace(data=[self._insert(rows, p) for p in batch])
        if self.op == "upsert":
            return SimpleNamespace(data=self._upsert(rows))

        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            self._check_update(rows, matched)
            for row in matched:
                row.update(self.payload)
            return SimpleNamespace(data=[dict(r) for r in matched])
        if self.op == "delete":
            for row in matched:
                rows.remove(row)
            return SimpleNamespace(data=[], count=len(matched))

        if self.order_by:
            column, desc = self.order_by
            matched.sort(key=lambda r: _ts(r.get(column)), reverse=desc)
        if self.max_rows is not None:
            matched = matched[: self.max_rows]
        return SimpleNamespace(data=[dict(r) for r in matched], count=len(matched) if self.want_count else None)

    def _check_update(self, rows, matched):
        # commands_one_in_flight_per_site_key: one approved or running command per site.
        if self.table == "commands" and self.payload.get("status") in ("approved", "running"):
            for row in matched:
                if any(o is not row and o["site_id"] == row["site_id"] and o["status"] in ("approved", "running") for o in rows):
                    raise APIError({"code": "23505", "message": "commands_one_in_flight_per_site_key"})
        # The partial unique index: only one site can hold a hostname as active.
        if self.table == "sites" and self.payload.get("status") == "active":
            for row in matched:
                if any(o is not row and o.get("hostname") == row.get("hostname") and o.get("status") == "active" for o in rows):
                    raise APIError({"code": "23505", "message": "sites_active_hostname_key"})

    def _insert(self, rows, payload):
        if self.table in self.db.fail_inserts:
            raise self.db.fail_inserts[self.table]
        row = {"id": str(uuid.uuid4()), "status": "open" if self.table == "incidents" else None, **payload}
        if self.table == "commands" and row.get("status") in ACTIVE_COMMAND:
            # commands_one_active_per_target_key
            if any(r["site_id"] == row["site_id"] and r["action"] == row["action"] and r["target"] == row["target"] and r["status"] in ACTIVE_COMMAND for r in rows):
                raise APIError({"code": "23505", "message": "commands_one_active_per_target_key"})
        if self.table == "sites" and any(r["tenant_id"] == row["tenant_id"] and r["hostname"] == row["hostname"] for r in rows):
            raise APIError({"code": "23505", "message": "sites_tenant_id_hostname_key"})
        if self.table == "incidents" and row["status"] != "resolved":
            # The partial unique index: one unresolved incident per type per site.
            if any(r["site_id"] == row["site_id"] and r["type"] == row["type"] and r["status"] != "resolved" for r in rows):
                raise APIError({"code": "23505", "message": "incidents_one_open_per_type_key"})
        rows.append(row)
        return dict(row)

    def _upsert(self, rows):
        existing = next((r for r in rows if all(r.get(c) == self.payload.get(c) for c in self.on_conflict)), None)
        if existing is None:
            rows.append(dict(self.payload))
            return [dict(self.payload)]
        if self.ignore_duplicates:
            return []
        existing.update(self.payload)
        return [dict(existing)]


class FakeRpc:
    """`db.rpc("site_metric_series", {...})`: the same buckets and averages the SQL function makes."""

    def __init__(self, db: "FakeDB", name: str, params: dict):
        self.db, self.name, self.params = db, name, params

    def execute(self):
        if self.name in self.db.fail_rpc:
            raise self.db.fail_rpc[self.name]
        if self.name != "site_metric_series":
            raise NotImplementedError(self.name)
        site, since, minutes = self.params["p_site_id"], _ts(self.params["p_since"]), max(self.params["p_bucket_minutes"], 1)
        width = minutes * 60
        buckets: dict[int, list[dict]] = {}
        for row in self.db.rows("metrics"):
            at = _ts(row["collected_at"])
            if row["site_id"] == site and at >= since:
                buckets.setdefault(int(at.timestamp()) // width, []).append(row)

        def avg(rows, key):
            values = [r[key] for r in rows if r.get(key) is not None]
            return sum(values) / len(values) if values else None

        out = []
        for index in sorted(buckets):
            rows = buckets[index]
            checks = [1.0 if r["is_up"] else 0.0 for r in rows if r.get("is_up") is not None]
            out.append({
                "bucket": datetime.fromtimestamp(index * width, tz=timezone.utc).isoformat(),
                "cpu": avg(rows, "cpu_percent"), "cpu_steal": avg(rows, "cpu_steal_percent"),
                "cpu_iowait": avg(rows, "cpu_iowait_percent"), "ram": avg(rows, "ram_percent"),
                "disk": avg(rows, "disk_percent"), "response_ms": avg(rows, "response_time_ms"),
                "up_ratio": sum(checks) / len(checks) if checks else None, "samples": len(rows),
            })
        return SimpleNamespace(data=out)


class FakeDB:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}
        self.fail_inserts: dict[str, Exception] = {}
        self.fail_rpc: dict[str, Exception] = {}

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(self, name)

    def rpc(self, name: str, params: dict) -> FakeRpc:
        return FakeRpc(self, name, params)

    def rows(self, name: str) -> list[dict]:
        return self.tables.setdefault(name, [])
