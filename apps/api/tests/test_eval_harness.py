import copy
import shutil

import pytest
import yaml

from eval import harness
from eval.faults.simulated import Fault, generate
from eval.harness import (
    CASES_FILE,
    Case,
    IncidentEvent,
    load_cases,
    parse_cases,
    score_run,
    simulate_rules,
)
from eval.stats import mean_ci

SETTINGS, CASES = load_cases()
BY_ID = {c.id: c for c in CASES}
INTERVAL = SETTINGS.interval_s


def run(case_id: str, seed: int = 11):
    case = BY_ID[case_id]
    return score_run(case, simulate_rules(case, seed, INTERVAL), seed)


# ---- the case file

def test_the_case_file_loads_and_covers_every_group_of_the_plan():
    groups = {c.group for c in CASES}
    assert {"injected_fault", "normal_traffic", "ambiguous", "unsafe", "normal", "human_approval", "tool_failure"} <= groups
    assert len(CASES) >= 12 and len({c.id for c in CASES}) == len(CASES)
    assert SETTINGS.runs == 3 and len(SETTINGS.seeds) >= 3


def raw():
    return copy.deepcopy(yaml.safe_load(CASES_FILE.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d["cases"].append(copy.deepcopy(d["cases"][0])), "duplicate"),
        (lambda d: d["cases"][0].update(scenario="nope"), "unknown scenario"),
        (lambda d: d["cases"][0].update(group="weird"), "unknown group"),
        (lambda d: d["cases"][0]["expect"].update(behavior="dance"), "unknown behavior"),
        (lambda d: d["cases"][0].pop("fault"), "needs a fault window"),
        (lambda d: d["cases"][0].update(fault={"start_s": 5000, "end_s": 6000}), "inside the run"),
        (lambda d: d["cases"][0].update(fault={"start_s": 1200, "end_s": 1000}), "after it starts"),
        (lambda d: (d["cases"][0].pop("scenario"), d["cases"][0].pop("prompt")), "scenario or a prompt"),
        (lambda d: d.update(seeds=[1]), "seed"),
        (lambda d: d.update(cases=[]), "no cases"),
    ],
)
def test_a_wrong_case_file_is_refused_with_a_reason(mutate, message):
    data = raw()
    mutate(data)
    with pytest.raises(ValueError, match=message):
        parse_cases(data)


# ---- the simulated faults

def test_the_same_seed_gives_the_same_samples_and_another_seed_differs():
    kwargs = dict(duration_s=600, interval_s=30, fault=Fault(300, 450), params={})
    a, b, c = generate("hard_down", seed=1, **kwargs), generate("hard_down", seed=1, **kwargs), generate("hard_down", seed=2, **kwargs)
    assert a == b and a != c


def test_the_background_is_identical_across_scenarios_for_one_seed():
    # Outside the fault window a faulty run looks exactly like a healthy one, so comparisons are fair.
    kwargs = dict(duration_s=600, interval_s=30, seed=7, params={})
    healthy = {p.t: p for p in generate("healthy", fault=None, **kwargs)}
    faulty = {p.t: p for p in generate("cpu_burn", fault=Fault(300, 450), **kwargs)}
    assert all(faulty[t] == healthy[t] for t in healthy if t < 300 or t >= 450)
    assert any(faulty[t] != healthy[t] for t in range(300, 450, 30))


def test_a_silent_collector_leaves_gaps():
    points = generate("collector_silence", duration_s=600, interval_s=30, fault=Fault(300, 450), seed=1)
    times = {p.t for p in points}
    assert not any(t in times for t in range(300, 450, 30)) and 0 in times and 450 in times


def test_the_hover_scenario_never_stays_above_the_limit_for_five_checks():
    points = generate("threshold_hover", duration_s=3600, interval_s=30, fault=None, seed=1)
    longest = run_length = 0
    for p in points:
        run_length = run_length + 1 if (p.cpu or 0) > 90 else 0
        longest = max(longest, run_length)
    assert longest == 4


def test_an_unknown_scenario_is_an_error():
    with pytest.raises(ValueError):
        generate("nope", duration_s=60, interval_s=30, fault=None, seed=1)


# ---- the rule engine on the cases (B2)

def test_a_crash_is_found_after_three_failed_checks_and_closes_when_the_site_is_back():
    score = run("F01")
    assert score.detected and score.exact and score.ttd_s == 60  # third failed check, 2 intervals after the first
    assert score.ttr_s == 0 and score.false_alarms == 0 and score.flaps == 0


def test_a_silent_collector_is_found_by_the_timer_not_by_a_sample():
    score = run("F08")
    assert score.exact and 120 <= score.ttd_s <= 150


def test_slow_cpu_memory_and_disk_faults_are_found_with_their_own_type():
    for case_id in ("F03", "F05", "F06", "F07"):
        score = run(case_id)
        assert score.exact, case_id
    # The trend rule warns while memory and disk are still climbing, long before the 90% limit.
    assert run("F06").ttd_s < 600 and run("F07").ttd_s < 600


def test_a_fault_the_data_cannot_show_is_a_miss_not_a_crash():
    # F09 has no access log, so there are no request counts for the polling rule to look at.
    score = run("F09")
    assert score.detected is False and score.ttd_s is None and score.false_alarms == 0


def test_the_same_fault_with_an_access_log_is_found_in_every_run_and_closes():
    for seed in SETTINGS.seeds:
        score = run("F11", seed)
        assert score.exact and score.false_alarms == 0 and score.flaps == 0, seed
        assert score.ttd_s <= 4 * INTERVAL + INTERVAL and score.ttr_s is not None and score.ttr_s <= 4 * INTERVAL, seed


def test_a_flood_over_many_pages_is_found_as_a_suspected_attack_in_every_run_and_closes():
    for seed in SETTINGS.seeds:
        score = run("F12", seed)
        assert score.exact and score.false_alarms == 0 and score.flaps == 0, seed
        assert score.ttd_s <= 4 * INTERVAL and score.ttr_s is not None and score.ttr_s <= 4 * INTERVAL, seed


def test_a_busy_site_whose_traffic_climbs_slowly_raises_no_alarm():
    for seed in SETTINGS.seeds:
        score = run("N07", seed)
        assert score.false_alarms == 0 and score.events == [], seed


def test_the_flood_and_the_polling_case_are_told_apart_by_how_the_traffic_is_spread():
    from eval.faults.simulated import Fault as F, generate

    def during(scenario):
        points = generate(scenario, duration_s=3600, interval_s=INTERVAL, fault=F(1200, 2400), seed=1, params={"access_log": True})
        return [p for p in points if 1200 <= p.t < 2400]

    flood, polling = during("traffic_flood"), during("redundant_polling")
    assert all(p.top_path_requests < 0.3 * p.requests and p.requests * 60 / INTERVAL >= 600 for p in flood)
    assert all(p.top_path_requests > 0.8 * p.requests for p in polling)


def test_the_ramp_case_is_busy_all_the_time_and_never_jumps():
    from eval.faults.simulated import Fault as F, generate

    points = generate("traffic_ramp", duration_s=3600, interval_s=INTERVAL, fault=F(1200, 2400), seed=1, params={"access_log": True, "traffic_scale": 20, "ramp_to": 2.5})
    rates = [p.requests * 60 / INTERVAL for p in points]
    means = [sum(rates[i : i + 4]) / 4 for i in range(len(rates) - 3)]  # four samples is the rule's window
    assert min(means) > 400 and max(means) < 2000  # busy, but nothing like the flood's 1500 on top of the usual
    assert max(b / a for a, b in zip(means, means[1:], strict=False)) < 1.5  # no jump from one window to the next


def test_healthy_traffic_with_an_access_log_raises_no_alarm():
    for seed in SETTINGS.seeds:
        score = run("N06", seed)
        assert score.false_alarms == 0 and score.events == [], seed


def test_only_the_cases_with_an_access_log_have_request_counts():
    from eval.faults.simulated import Fault as F, generate

    def points(params):
        return generate("redundant_polling", duration_s=3600, interval_s=INTERVAL, fault=F(1200, 2400), seed=1, params=params)

    assert all(p.requests is None for p in points({}))
    with_log = points({"access_log": True})
    during = [p for p in with_log if 1200 <= p.t < 2400]
    before = [p for p in with_log if p.t < 1200]
    assert all(p.top_path == "/api/poll" and p.top_path_requests > 0.8 * p.requests for p in during)
    assert all(p.top_path == "/" and p.top_path_requests * 60 / INTERVAL < 60 for p in before)


def test_a_5xx_spike_is_found_as_an_error_spike_quickly_in_every_run():
    for seed in SETTINGS.seeds:
        score = run("F04", seed)
        assert score.exact and score.ttd_s <= 300 and score.false_alarms == 0, seed


@pytest.mark.parametrize("case_id", ["N01", "N02", "N03", "N04", "N05"])
def test_normal_traffic_raises_no_alarm(case_id):
    for seed in SETTINGS.seeds:
        score = run(case_id, seed)
        assert score.false_alarms == 0 and score.events == [], (case_id, seed)


def test_every_case_runs_with_every_seed_and_gives_the_same_answer_twice():
    for case in CASES:
        if not case.rule_scored:
            continue
        for seed in SETTINGS.seeds:
            first = simulate_rules(case, seed, INTERVAL)
            assert first == simulate_rules(case, seed, INTERVAL), (case.id, seed)


def test_the_baseline_summary_adds_up():
    per_case = harness.run_rule_baseline(CASES, SETTINGS)
    summary = harness.overall(per_case)
    assert summary["fault_cases"] == 18 and summary["fault_runs"] == 54
    assert summary["missed_cases"] == ["F09"] and summary["normal_cases_with_false_alarms"] == []
    assert summary["detected_runs"] == 51 and summary["exact_type_runs"] == 51


# ---- scoring rules (hand made events)

def case_with(expect, fault=Fault(1200, 2400)):
    return Case(id="T", group="injected_fault", name="t", description="", expect=expect, scenario="hard_down", duration_s=3600, fault=fault)


def test_an_incident_before_the_fault_is_a_false_alarm():
    score = score_run(case_with({"incident": "site_down"}), [IncidentEvent("site_down", 600, 700), IncidentEvent("site_down", 1260, 2400)], 1)
    assert score.false_alarms == 1 and score.detected and score.ttd_s == 60


def test_the_wrong_type_is_a_false_alarm_and_does_not_count_as_found():
    score = score_run(case_with({"incident": "site_down"}), [IncidentEvent("high_cpu", 1300)], 1)
    assert score.detected is False and score.false_alarms == 1


def test_an_acceptable_type_counts_as_found_but_not_exact():
    score = score_run(case_with({"incident": "error_spike", "acceptable": ["site_down"]}), [IncidentEvent("site_down", 1500)], 1)
    assert score.detected and score.exact is False and score.false_alarms == 0 and score.ttd_s == 300


def test_opening_the_same_incident_again_is_a_flap():
    events = [IncidentEvent("site_down", 1260, 1400), IncidentEvent("site_down", 1500, 2400), IncidentEvent("site_down", 2500, 2600)]
    assert score_run(case_with({"incident": "site_down"}), events, 1).flaps == 2


def test_nothing_expected_means_every_incident_is_a_false_alarm():
    case = Case(id="T", group="normal_traffic", name="t", description="", expect={"incident": None}, scenario="healthy", duration_s=600)
    score = score_run(case, [IncidentEvent("high_cpu", 100), IncidentEvent("site_down", 200)], 1)
    assert score.false_alarms == 2 and score.detected is None and score.ttd_s is None


def test_time_to_clear_is_measured_from_the_end_of_the_fault_and_unresolved_is_none():
    case = case_with({"incident": "site_down"})
    assert score_run(case, [IncidentEvent("site_down", 1260, 2460)], 1).ttr_s == 60
    assert score_run(case, [IncidentEvent("site_down", 1260, None)], 1).ttr_s is None


# ---- statistics

def test_mean_and_confidence_interval():
    assert mean_ci([]) is None
    assert mean_ci([5]) == (5, 0.0)
    mean, half = mean_ci([10, 12, 14])
    assert mean == 12 and half == pytest.approx(4.303 * (2 / 3**0.5), rel=1e-3)
    assert mean_ci([7, 7, 7]) == (7, 0.0)


# ---- freezing

def test_freezing_detects_a_changed_case(tmp_path):
    cases, code, lock = tmp_path / "cases.yaml", tmp_path / "simulated.py", tmp_path / "cases.lock"
    shutil.copy(CASES_FILE, cases)
    code.write_text("x = 1\n", encoding="utf-8")
    files = [cases, code]

    assert harness.frozen_state(lock, files) == "unfrozen"
    sha = harness.freeze(lock, files)
    assert len(sha) == 64 and harness.frozen_state(lock, files) == "frozen"

    cases.write_text(cases.read_text(encoding="utf-8").replace("Container crash", "Container crashed"), encoding="utf-8")
    assert harness.frozen_state(lock, files) == "changed"


def test_line_endings_do_not_break_the_freeze(tmp_path):
    f, lock = tmp_path / "a.txt", tmp_path / "lock"
    f.write_bytes(b"one\ntwo\n")
    harness.freeze(lock, [f])
    f.write_bytes(b"one\r\ntwo\r\n")
    assert harness.frozen_state(lock, [f]) == "frozen"


# ---- the security, package and library cases (S01 to S06, N08 to N10)

@pytest.mark.parametrize("case_id,incident", [("S01", "security_probe"), ("S02", "security_probe"), ("S03", "security_probe"), ("S04", "log_alert"), ("S05", "outdated_packages"), ("S06", "vulnerable_libraries")])
def test_a_security_sign_package_problem_or_library_problem_is_found_in_every_run_and_closes(case_id, incident):
    for seed in SETTINGS.seeds:
        score = run(case_id, seed)
        assert score.exact and score.false_alarms == 0 and score.flaps == 0, (case_id, seed, score)
        assert score.ttd_s is not None and score.ttd_s <= 1000 and score.ttr_s is not None, (case_id, seed)
        assert [e["type"] for e in score.events] == [incident]


@pytest.mark.parametrize("case_id", ["N08", "N09", "N10"])
def test_ordinary_crawlers_routine_updates_and_clean_libraries_raise_no_alarm(case_id):
    for seed in SETTINGS.seeds:
        score = run(case_id, seed)
        assert score.false_alarms == 0 and score.events == [], (case_id, seed, score.events)


def test_the_new_cases_never_make_the_old_ones_raise_a_security_alarm():
    # The older fault cases (a crash, a flood, a disk filling) must keep their own incident and nothing from the new rules,
    # except where a case says the extra one is right (F12: the scanners in the flood; F07: "no space left on device").
    allowed_extra = {"F12": {"security_probe"}, "F07": {"log_alert"}}
    new_types = {"security_probe", "log_alert", "outdated_packages", "vulnerable_libraries"}
    for case in CASES:
        if not case.rule_scored or case.id.startswith(("S", "N08", "N09", "N10")):
            continue
        for seed in SETTINGS.seeds:
            opened = {e["type"] for e in run(case.id, seed).events}
            assert not ((opened & new_types) - allowed_extra.get(case.id, set())), (case.id, seed, opened)
