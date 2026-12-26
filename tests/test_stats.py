import pytest

from holdout import stats


def test_a_perfect_score_on_few_tasks_is_not_certainty():
    assert stats.interval([1.0] * 6) == pytest.approx((0.54, 1), abs=0.01)
    assert stats.interval([0.0] * 6, floor=-1) == pytest.approx((-0.46, 0.46), abs=0.01)


def test_interval_widens_with_fewer_tasks():
    few, many = stats.interval([1, 0] * 3), stats.interval([1, 0] * 100)
    assert few[1] - few[0] > 3 * (many[1] - many[0])
    assert many == pytest.approx((0.43, 0.57), abs=0.01)


def fake(results, state="done"):
    return {"suite": "s", "jobs": [
        {"task": t, "attempt": i, "state": state, "reward": r} for t, rs in results.items() for i, r in enumerate(rs)]}


def test_a_better_average_does_not_excuse_a_regression():
    v = stats.compare(fake({"a": [1, 1], "b": [0, 0], "c": [0, 0]}), fake({"a": [1, 0], "b": [1, 1], "c": [1, 1]}))
    assert v.candidate > v.base
    assert not v.ship
    assert v.regressions == [("a", 1.0, 0.5)]


def test_several_suites_get_one_verdict():
    easy, hard, worse = fake({"a": [1, 1]}), fake({"b": [1, 1], "c": [0, 0]}), fake({"b": [1, 0], "c": [1, 1]})
    hard["suite"] = worse["suite"] = "another"
    v = stats.compare(stats.join([easy, hard]), stats.join([easy, worse]))
    assert v.regressions == [("b", 1.0, 0.5)]
    assert (v.base, v.candidate, v.ship) == (pytest.approx(2 / 3), pytest.approx(5 / 6), False)
    assert stats.compare(stats.join([easy]), easy).ship
    with pytest.raises(ValueError, match="different suites"):
        stats.compare(stats.join([easy, hard]), easy)
    with pytest.raises(ValueError, match="a task called a"):
        stats.join([easy, easy])


def test_a_flaky_baseline_task_is_not_a_regression():
    assert stats.compare(fake({"a": [1, 0], "b": [1, 1]}), fake({"a": [0, 0], "b": [1, 1]})).ship


@pytest.mark.parametrize("before,after,expected", [(5, 4, 1 / 2), (5, 2, 1 / 12), (5, 0, 1 / 252), (4, 1, 26 / 252)])
def test_the_gate_says_how_likely_a_drop_is_by_chance(before, after, expected):
    old, new = ([1] * n + [0] * (5 - n) for n in (before, after))
    assert stats.compare(fake({"a": old}), fake({"a": new})).chances == {"a": pytest.approx(expected)}


def test_a_falling_average_is_held_back_when_the_baseline_was_never_sure():
    v = stats.compare(fake({t: [1, 1, 1, 1, 0] for t in "abcdef"}), fake({t: [0] * 5 for t in "abcdef"}))
    assert v.high < 0 and v.regressions == []
    assert (v.ship, v.blockers) == (False, ["the average fell"])


def test_a_drop_that_could_be_chance_is_listed_but_does_not_block():
    v = stats.compare(fake({"a": [1, 0], "b": [1, 1], "c": [0, 1]}), fake({"a": [0, 0], "b": [1, 1], "c": [0, 1]}))
    assert v.ship and v.drops == [("a", 0.5, 0.0)]


def test_unfinished_runs_cannot_ship():
    good = fake({"a": [1]})
    broken = fake({"a": [1]})
    broken["jobs"].append({"task": "b", "attempt": 0, "state": "error", "reward": None})
    assert not stats.compare(good, broken).ship
