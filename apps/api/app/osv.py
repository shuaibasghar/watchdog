"""Asks the public vulnerability database OSV (https://osv.dev) which of the website's libraries have known security problems.

Only library names and exact versions are sent (never a path, a host name or anything about the owner), from this server, to one fixed
address. The answer is untrusted text: it is cut, cleaned of control characters and only a few fixed fields are kept.
"""

import logging
import re
from typing import Any

import httpx

from app.redact import sanitize_log_line

log = logging.getLogger("watchdog.osv")

BASE_URL = "https://api.osv.dev"
BATCH_SIZE = 500
MAX_IDS_PER_PACKAGE = 15
MAX_DETAILS = 60  # advisories read in full per scan; the serious ones first
TIMEOUT_S = 20.0
SEVERITIES = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}
ID_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,63}$")


class OsvError(Exception):
    """The database could not be asked or answered in a way that cannot be used; the scan is tried again later."""


def _severity(detail: dict[str, Any]) -> str:
    raw = str((detail.get("database_specific") or {}).get("severity") or "").upper()
    raw = "MEDIUM" if raw == "MODERATE" else raw
    return raw if raw in SEVERITIES else "UNKNOWN"


def _fixed_in(detail: dict[str, Any], ecosystem: str, name: str) -> str | None:
    for affected in detail.get("affected") or []:
        package = affected.get("package") or {}
        if str(package.get("name", "")).lower() != name.lower() or package.get("ecosystem") != ecosystem:
            continue
        for rng in affected.get("ranges") or []:
            for event in rng.get("events") or []:
                if isinstance(event, dict) and isinstance(event.get("fixed"), str):
                    return event["fixed"][:40]
    return None


class OsvClient:
    def __init__(self, http: httpx.Client | None = None):
        self._http = http or httpx.Client(timeout=TIMEOUT_S)

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.post(BASE_URL + path, json=body)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OsvError(type(exc).__name__) from exc
        if not isinstance(data, dict):
            raise OsvError("unexpected answer")
        return data

    def _get(self, path: str) -> dict[str, Any] | None:
        try:
            response = self._http.get(BASE_URL + path)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError):
            return None  # one advisory that cannot be read is skipped, not the whole scan
        return data if isinstance(data, dict) else None

    def scan(self, packages: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
        """The known problems among `packages` ((ecosystem, name, version) each): one finding per package and advisory."""
        hits: list[tuple[tuple[str, str, str], str]] = []
        for start in range(0, len(packages), BATCH_SIZE):
            chunk = packages[start:start + BATCH_SIZE]
            queries = [{"package": {"name": name, "ecosystem": eco}, "version": version} for eco, name, version in chunk]
            results = self._post("/v1/querybatch", {"queries": queries}).get("results")
            if not isinstance(results, list) or len(results) != len(chunk):
                raise OsvError("the answer does not match the question")
            for package, result in zip(chunk, results):
                for vuln in ((result or {}).get("vulns") or [])[:MAX_IDS_PER_PACKAGE]:
                    vuln_id = vuln.get("id") if isinstance(vuln, dict) else None
                    if isinstance(vuln_id, str) and ID_OK.fullmatch(vuln_id):
                        hits.append((package, vuln_id))
        if not hits:
            return []
        details: dict[str, dict[str, Any]] = {}
        for vuln_id in list(dict.fromkeys(i for _, i in hits))[:MAX_DETAILS]:
            if detail := self._get(f"/v1/vulns/{vuln_id}"):
                details[vuln_id] = detail
        findings = []
        for (eco, name, version), vuln_id in hits:
            detail = details.get(vuln_id, {})
            findings.append({
                "id": vuln_id, "ecosystem": eco, "package": name, "version": version, "severity": _severity(detail),
                "fixed_in": _fixed_in(detail, eco, name),
                "summary": sanitize_log_line(str(detail.get("summary") or ""), 160) or None,
            })
        # The most serious first, so a cut keeps them.
        return sorted(findings, key=lambda f: (-SEVERITIES.get(f["severity"], 0), f["package"]))
