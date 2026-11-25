"""CPU steal written down with every experiment (eval/hostinfo.py), so a result from a squeezed machine can be read with care."""

import json
import sys
from pathlib import Path

import pytest
from eval import hostinfo
from eval.hostinfo import CpuSteal, host_description, read_cpu_times
from eval.runners import agent_b3

from tests.test_eval_agent import scripted

ROOT = Path(__file__).resolve().parents[3]
STAT = "cpu  4705 150 1120 16250 520 0 45 {steal} 0 0\ncpu0 1000 0 200 4000 100 0 10 5 0 0\nintr 12345\n"


def stat_file(tmp_path, steal=30, text=None):
    path = tmp_path / "stat"
    path.write_text(text if text is not None else STAT.format(steal=steal), encoding="utf-8")
    return str(path)


def test_the_steal_and_the_total_are_read_from_the_first_cpu_line_and_not_from_a_single_core(tmp_path):
    steal, total = read_cpu_times(stat_file(tmp_path, steal=30))
    assert steal == 30 and total == 4705 + 150 + 1120 + 16250 + 520 + 0 + 45 + 30  # guest time is not added again


@pytest.mark.parametrize("text", ["", "\n", "cpu0 1 2 3\n", "cpu  1 2 3\n", "cpu  a b c d e f g h\n", "intr 5\ncpu  1 2 3 4 5 6 7 8\n", "cpu0 1 2 3 4 5 6 7 8\n", "cpux 1 2 3 4 5 6 7 8 9\n", "garbage"])
def test_an_unreadable_or_unexpected_file_gives_none_never_a_made_up_number(tmp_path, text):
    assert read_cpu_times(stat_file(tmp_path, text=text)) is None


def test_a_missing_file_gives_none(tmp_path):
    assert read_cpu_times(str(tmp_path / "nothing")) is None


def reader(*values):
    it = iter(values)
    return lambda: next(it)


def test_steal_is_the_share_of_all_cpu_time_during_the_experiment():
    info = CpuSteal(reader((100, 1000), (150, 1500))).stop()
    assert info["cpu_steal_percent"] == 10.0 and info["cpu_steal_available"] is True
    assert info["cpus"] == host_description()["cpus"] and info["platform"]


def test_no_steal_is_zero_not_unknown():
    info = CpuSteal(reader((100, 1000), (100, 1400))).stop()
    assert info["cpu_steal_percent"] == 0.0 and info["cpu_steal_available"] is True


@pytest.mark.parametrize(
    "start,end",
    [(None, (1, 2)), ((1, 2), None), (None, None), ((100, 1000), (100, 1000)), ((100, 1000), (90, 1100)), ((100, 1000), (150, 900))],
)
def test_when_it_cannot_be_known_it_says_so(start, end):
    info = CpuSteal(reader(start, end)).stop()
    assert info["cpu_steal_percent"] is None and info["cpu_steal_available"] is False


def test_the_real_reader_works_or_says_it_is_not_available_on_this_machine():
    info = CpuSteal().stop()
    assert info["cpu_steal_available"] in (True, False) and (info["cpu_steal_percent"] is None) == (not info["cpu_steal_available"])


def test_the_result_file_of_an_agent_run_carries_the_host_steal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(agent_b3, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(agent_b3, "CpuSteal", lambda: CpuSteal(reader((0, 1000), (25, 2000))))
    code = agent_b3.main(["--system", "b3", "--only", "N01", "--runs", "1", "--allow-unfrozen", "--yes"], make_llm=lambda c, s: scripted(c))
    assert code == 0
    saved = json.loads(next(tmp_path.glob("b3_*.json")).read_text(encoding="utf-8"))
    assert saved["host"]["cpu_steal_percent"] == 2.5 and saved["simulated"] is True
    assert "host CPU steal during the run: 2.5%" in capsys.readouterr().out


def test_the_printed_line_says_so_when_the_machine_cannot_tell(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(agent_b3, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(agent_b3, "CpuSteal", lambda: CpuSteal(lambda: None))
    agent_b3.main(["--system", "b3", "--only", "N01", "--runs", "1", "--allow-unfrozen", "--yes", "--no-save"], make_llm=lambda c, s: scripted(c))
    assert "not available on this machine" in capsys.readouterr().out


def test_every_fault_injection_record_carries_the_host_steal(tmp_path):
    sys.path.insert(0, str(ROOT))
    import importlib.util

    spec = importlib.util.spec_from_file_location("fault_inject_host", ROOT / "infra" / "faults" / "inject.py")
    inject = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inject)
    inject.CpuSteal = lambda: CpuSteal(reader((10, 1000), (40, 2000)))
    record = inject.run_fault("poll", 5, params={"rate": 2}, log_path=tmp_path / "l.jsonl", fetch=lambda url: 200, sleep=lambda s: None, clock=iter(range(0, 1000)).__next__)
    assert record["host"]["cpu_steal_percent"] == 3.0
    assert json.loads((tmp_path / "l.jsonl").read_text())["host"]["cpu_steal_available"] is True
    assert hostinfo.PROC_STAT == "/proc/stat"
