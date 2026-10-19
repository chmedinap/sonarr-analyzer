"""
Tests for the time-based storage forecast.
"""

import pandas as pd
import pytest

from sonarr_analyzer.forecast import fit_storage_trend


def test_irregular_spacing_uses_real_time():
    # 10 GB/day growth, sampled on days 0, 1, 2 and 30. An index-based fit would see
    # the last jump (+280 GB) as a single step and badly overestimate the slope.
    dates = ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-31"]
    sizes = [100, 110, 120, 400]
    trend = fit_storage_trend(dates, sizes)

    assert trend.slope_gb_per_day == pytest.approx(10)
    assert trend.gb_per_month == pytest.approx(10 * 365.25 / 12)
    assert trend.residual_std_gb == pytest.approx(0, abs=1e-9)
    assert trend.predict(pd.Timestamp("2024-02-10"))[()] == pytest.approx(500)


def test_unsorted_input_is_handled():
    trend = fit_storage_trend(["2024-01-03", "2024-01-01", "2024-01-02"], [120, 100, 110])
    assert trend.slope_gb_per_day == pytest.approx(10)
    assert trend.last_value_gb == 120


def test_needs_three_points():
    assert fit_storage_trend(["2024-01-01", "2024-01-05"], [1, 2]) is None


def test_needs_more_than_a_day_of_history():
    dates = ["2024-01-01 10:00:00", "2024-01-01 12:00:00", "2024-01-01 14:00:00"]
    assert fit_storage_trend(dates, [1, 2, 3]) is None


def test_date_reaching_capacity():
    trend = fit_storage_trend(["2024-01-01", "2024-01-02", "2024-01-03"], [100, 110, 120])
    when = trend.date_reaching(200)
    assert abs(when - pd.Timestamp("2024-01-11")) < pd.Timedelta(seconds=1)


def test_shrinking_library_never_fills():
    trend = fit_storage_trend(["2024-01-01", "2024-01-02", "2024-01-03"], [120, 110, 100])
    assert trend.date_reaching(500) is None


def test_free_space_runs_out():
    trend = fit_storage_trend(["2024-01-01", "2024-01-02", "2024-01-03"], [100, 110, 120])
    when = trend.date_free_space_runs_out(50)  # 10 GB/day from the last analysis
    assert abs(when - pd.Timestamp("2024-01-08")) < pd.Timedelta(seconds=1)
    shrinking = fit_storage_trend(["2024-01-01", "2024-01-02", "2024-01-03"], [3, 2, 1])
    assert shrinking.date_free_space_runs_out(50) is None


def test_r_squared_and_runway_range():
    trend = fit_storage_trend(
        ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"], [100, 112, 118, 130]
    )
    assert 0.9 < trend.r_squared < 1
    runway = trend.runway(100)
    assert runway.earliest < runway.date < runway.latest
    assert runway.months == pytest.approx(runway.days / (365.25 / 12))
