import pytest

from holdout import stats


def test_a_perfect_score_on_few_tasks_is_not_certainty():
    assert stats.interval([1.0] * 6) == pytest.approx((0.54, 1), abs=0.01)
    assert stats.interval([0.0] * 6, floor=-1) == pytest.approx((-0.46, 0.46), abs=0.01)


def test_interval_widens_with_fewer_tasks():
    few, many = stats.interval([1, 0] * 3), stats.interval([1, 0] * 100)
    assert few[1] - few[0] > 3 * (many[1] - many[0])
    assert many == pytest.approx((0.43, 0.57), abs=0.01)
