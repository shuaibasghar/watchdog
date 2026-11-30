"""The package-update report: it only looks, and it only sends numbers, a flag and package names."""

from collector.sender import build_payload
from collector.updates import REPORT_EVERY_SEC, UpdatesReporter, parse_upgradable, read_updates

APT = """Listing...
openssl/jammy-updates,jammy-security 3.0.2-0ubuntu1.15 amd64 [upgradable from: 3.0.2-0ubuntu1.14]
libc6/jammy-updates,jammy-security 2.35-0ubuntu3.8 amd64 [upgradable from: 2.35-0ubuntu3.7]
nano/jammy-updates 6.2-1ubuntu0.1 amd64 [upgradable from: 6.2-1]
WARNING: apt does not have a stable CLI interface.
"""


def test_security_updates_are_told_from_the_others():
    security, other = parse_upgradable(APT)
    assert security == ["openssl", "libc6"] and other == ["nano"]


def test_the_report_has_counts_a_flag_names_and_nothing_else():
    report = read_updates(lambda: APT, lambda path: path == "/var/run/reboot-required")
    assert set(report) == {"upgradable", "security", "reboot_required", "packages", "os"}
    assert (report["upgradable"], report["security"], report["reboot_required"], report["packages"]) == (3, 2, True, ["openssl", "libc6", "nano"])


def test_a_server_without_apt_sends_nothing():
    assert read_updates(lambda: None) is None


def test_odd_package_names_are_not_sent():
    text = "Evil Name;rm/jammy-updates 1 amd64 [upgradable from: 0]\nok-pkg/jammy-updates 1 amd64 [upgradable from: 0]\n"
    assert read_updates(lambda: text, lambda p: False)["packages"] == ["ok-pkg"]


def test_it_is_asked_once_and_then_only_every_few_hours():
    clock = [0.0]
    calls = []
    reporter = UpdatesReporter(lambda: calls.append(1) or {"upgradable": 0}, lambda: clock[0])
    assert reporter.read() == {"upgradable": 0} and reporter.read() is None
    clock[0] = REPORT_EVERY_SEC - 1
    assert reporter.read() is None
    clock[0] = REPORT_EVERY_SEC + 1
    assert reporter.read() == {"upgradable": 0} and len(calls) == 2


def test_a_failing_look_never_breaks_a_cycle():
    def boom():
        raise RuntimeError("apt exploded")

    assert UpdatesReporter(boom, lambda: 0.0).read() is None


def test_the_payload_carries_updates_only_when_there_are_some():
    from datetime import datetime, timezone

    from collector.metrics import SystemMetrics
    from collector.site_check import SiteCheck

    now = datetime(2026, 11, 5, tzinfo=timezone.utc)
    metrics = SystemMetrics(**{f: 1.0 for f in SystemMetrics.__dataclass_fields__})
    check = SiteCheck(**{f: None for f in SiteCheck.__dataclass_fields__})
    assert "updates" not in build_payload(now, metrics, check)
    assert build_payload(now, metrics, check, updates={"upgradable": 1})["updates"] == {"upgradable": 1}
