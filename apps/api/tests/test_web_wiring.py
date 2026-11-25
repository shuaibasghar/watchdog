"""The dashboard must never show demo data as if it were real: a static check on how the web app picks its data source.

It reads the source text only (the web app has no test runner for components). What it guards: in live mode every function the
screens call has a REAL version, nothing outside `lib/` opens the demo data directly, and demo mode says so on every screen.
"""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[3] / "apps" / "web"
SRC = WEB / "src"
EXPORT = re.compile(r"^export (?:async )?(?:function|const) (\w+)", re.M)


def names(path: Path) -> set[str]:
    return set(EXPORT.findall(path.read_text(encoding="utf-8")))


MOCK, LIVE = names(SRC / "lib" / "mock" / "db.ts"), names(SRC / "lib" / "live" / "api.ts")
# A pure helper with no data in it: it is taken from the demo module on purpose (see lib/backend.ts).
PURE_HELPERS = {"normalizeHostname"}


def test_every_function_of_the_demo_backend_has_a_real_twin_except_a_pure_helper():
    assert len(MOCK) > 25 and len(LIVE) > 25
    assert sorted(MOCK - LIVE - PURE_HELPERS) == []


def test_the_screens_call_only_functions_that_exist_in_both_backends():
    hooks = (SRC / "features" / "dashboard" / "hooks.ts").read_text(encoding="utf-8")
    called = set(re.findall(r"backend\.(\w+)", hooks))
    assert called and sorted(called - MOCK) == [] and sorted(called - LIVE - PURE_HELPERS) == []


def test_live_mode_does_not_start_from_the_demo_backend():
    backend = (SRC / "lib" / "backend.ts").read_text(encoding="utf-8")
    assert "...mock" not in backend  # that is how a missing live function used to keep showing demo data
    assert "isLive ?" in backend and "...live" in backend
    assert sorted(re.findall(r"mock\.(\w+)", backend)) == sorted(PURE_HELPERS)


def test_nothing_outside_the_lib_folder_opens_the_demo_data_directly():
    offenders = []
    for path in SRC.rglob("*.ts*"):
        relative = path.relative_to(SRC).as_posix()
        if relative.startswith("lib/"):
            continue
        if re.search(r"^\s*import .*from [\"'][^\"']*lib/mock", path.read_text(encoding="utf-8"), re.M):
            offenders.append(relative)
    assert offenders == []


def test_demo_mode_says_so_on_every_screen_and_live_mode_does_not():
    banner = (SRC / "features" / "dashboard" / "demo-banner.tsx").read_text(encoding="utf-8")
    assert "if (isLive) return null" in banner and "Demo data" in banner and "NEXT_PUBLIC_DATA_SOURCE=live" in banner
    shell = (SRC / "components" / "layout" / "app-shell.tsx").read_text(encoding="utf-8")
    assert "<DemoBanner />" in shell


def test_the_switch_is_documented_where_a_new_checkout_will_look():
    example = (WEB / ".env.example").read_text(encoding="utf-8")
    assert "NEXT_PUBLIC_DATA_SOURCE=live" in example


def test_the_data_source_is_live_only_for_the_exact_word():
    source = (SRC / "lib" / "data-source.ts").read_text(encoding="utf-8")
    assert 'process.env.NEXT_PUBLIC_DATA_SOURCE === "live"' in source


def test_no_notice_in_the_web_app_still_calls_a_finished_screen_demo_data():
    text = " ".join(p.read_text(encoding="utf-8") for p in (SRC / "features").rglob("*.tsx"))
    assert "still use demo data" not in text and "cannot be saved yet" not in text
