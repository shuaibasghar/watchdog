"""The server measurements: clamping, missing values, a bad disk path, and the first reading. psutil is replaced by a fake."""

from types import SimpleNamespace

import pytest
from collector import metrics
from collector.metrics import _percent, collect_system_metrics, prime


class FakePsutil:
    def __init__(self, cpu=12.34, times=None, ram=55.55, disk=48.0, disk_error=None):
        self.cpu, self.times, self.ram, self.disk, self.disk_error = cpu, times, ram, disk, disk_error
        self.cpu_calls, self.times_calls, self.disk_paths = 0, 0, []

    def cpu_percent(self, interval=None):
        self.cpu_calls += 1
        assert interval is None, "a reading must never block"
        return self.cpu

    def cpu_times_percent(self, interval=None):
        self.times_calls += 1
        assert interval is None
        return self.times if self.times is not None else SimpleNamespace(steal=1.26, iowait=3.04)

    def virtual_memory(self):
        return SimpleNamespace(percent=self.ram)

    def disk_usage(self, path):
        self.disk_paths.append(path)
        if self.disk_error:
            raise self.disk_error
        return SimpleNamespace(percent=self.disk)


@pytest.fixture
def fake(monkeypatch):
    def install(**kw):
        f = FakePsutil(**kw)
        monkeypatch.setattr(metrics, "psutil", f)
        monkeypatch.setattr(metrics, "_primed", True)
        return f

    return install


@pytest.mark.parametrize("value,expected", [(0, 0.0), (12.34, 12.3), (12.36, 12.4), (100, 100.0), (100.1, 100.0), (250, 100.0), (-0.4, 0.0), (-50, 0.0), (99.95, 100.0)])
def test_a_value_is_rounded_to_one_decimal_and_kept_between_0_and_100(value, expected):
    assert _percent(value) == expected


def test_every_reading_is_a_rounded_percentage(fake):
    fake(cpu=12.34, ram=55.55, disk=48.04)
    m = collect_system_metrics("/data")
    assert (m.cpu_percent, m.ram_percent, m.disk_percent, m.cpu_steal_percent, m.cpu_iowait_percent) == (12.3, 55.5, 48.0, 1.3, 3.0)


def test_a_reading_the_kernel_pushed_past_the_range_never_leaves_it(fake):
    fake(cpu=100.4, ram=100.2, disk=-1, times=SimpleNamespace(steal=101.0, iowait=-3.0))
    m = collect_system_metrics()
    assert (m.cpu_percent, m.ram_percent, m.disk_percent, m.cpu_steal_percent, m.cpu_iowait_percent) == (100.0, 100.0, 0.0, 100.0, 0.0)


def test_steal_and_iowait_are_none_where_the_platform_does_not_have_them_never_a_made_up_zero(fake):
    fake(times=SimpleNamespace())  # Windows and macOS have neither
    m = collect_system_metrics()
    assert m.cpu_steal_percent is None and m.cpu_iowait_percent is None and m.cpu_percent == 12.3
    fake(times=SimpleNamespace(steal=0.0, iowait=0.0))
    m = collect_system_metrics()
    assert m.cpu_steal_percent == 0.0 and m.cpu_iowait_percent == 0.0  # a real zero is a value


@pytest.mark.parametrize("error", [FileNotFoundError("no such mount"), PermissionError("denied"), OSError("stale handle")])
def test_one_bad_disk_path_does_not_stop_cpu_and_memory(fake, error):
    fake(disk_error=error)
    m = collect_system_metrics("/missing")
    assert m.disk_percent is None and m.cpu_percent == 12.3 and m.ram_percent == 55.5


def test_the_asked_path_is_the_one_measured_and_the_default_is_the_root(fake):
    f = fake()
    collect_system_metrics("/host/data")
    collect_system_metrics()
    assert f.disk_paths == ["/host/data", "/"]


def test_a_reading_that_is_not_an_oserror_is_not_hidden(fake):
    fake(disk_error=RuntimeError("a bug"))
    with pytest.raises(RuntimeError):
        collect_system_metrics()


def test_priming_starts_both_counters_and_a_primed_collector_does_not_wait(monkeypatch):
    f = FakePsutil()
    monkeypatch.setattr(metrics, "psutil", f)
    monkeypatch.setattr(metrics, "_primed", False)
    slept = []
    monkeypatch.setattr(metrics.time, "sleep", lambda s: slept.append(s))
    prime()
    assert (f.cpu_calls, f.times_calls, metrics._primed) == (1, 1, True)
    collect_system_metrics()
    assert slept == []


def test_an_unprimed_collector_primes_itself_and_waits_a_moment_so_the_first_reading_is_not_a_meaningless_zero(monkeypatch):
    f = FakePsutil()
    monkeypatch.setattr(metrics, "psutil", f)
    monkeypatch.setattr(metrics, "_primed", False)
    slept = []
    monkeypatch.setattr(metrics.time, "sleep", lambda s: slept.append(s))
    collect_system_metrics()
    assert slept == [1] and f.cpu_calls == 2 and metrics._primed is True


def test_the_result_is_a_plain_frozen_record_the_api_schema_accepts():
    """The contract with the API: the field names and the 0..100 limits of `MetricsIn`."""
    import dataclasses

    names = {f.name for f in dataclasses.fields(metrics.SystemMetrics)}
    assert names == {"cpu_percent", "cpu_steal_percent", "cpu_iowait_percent", "ram_percent", "disk_percent"}
    with pytest.raises(dataclasses.FrozenInstanceError):
        metrics.SystemMetrics(1.0, None, None, 2.0, None).cpu_percent = 5.0  # type: ignore[misc]
