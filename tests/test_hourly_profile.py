"""The hourly profile for the optimization: hourly means, whole days, the clock change, and the repair of gaps."""

import pickle
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.hourly_profile import (
    FINE_SHARE,
    MAX_GAP_HOURS,
    MAX_HOURS,
    MAX_INTERPOLATED_RUN,
    MAX_REPAIRED_SHARE,
    HourlyError,
    HourlyProfile,
    hourly_profile,
    hourly_text,
)
from backend.i18n import Translator
from backend.load_analysis import AnalysisOptions, analyze
from tests.test_load_analysis import ZONE, a_year, week

DE, EN = Translator("de"), Translator("en")


def make(series_and_step, **options):
    series, step = series_and_step

    return hourly_profile(analyze(series, step, AnalysisOptions(**options)))


def workdays(days=21, freq="60min"):
    """Monday to Sunday from the 6th of February 2023: 100 kW on workdays from 8:00 to 16:00, 20 kW at other times."""

    return week(freq, days=days, spike=False)


def drop(series, positions):
    """The series with the values at these hours (counted from the start, one hour each) missing."""

    series = series.copy()
    series.iloc[list(positions)] = np.nan

    return series


# ---------------------------------------------------------------------------
# the hourly values
# ---------------------------------------------------------------------------

def test_an_hourly_profile_of_a_week_is_made_as_it_is_and_nothing_is_repaired():
    series, step = week()

    profile = make((series, step))

    assert isinstance(profile, HourlyProfile) and profile.start == date(2023, 2, 6) and profile.steps == 168
    assert profile.values == series.tolist() and profile.repaired == [False] * 168
    assert (profile.energy_kwh, profile.profile_energy_kwh, profile.peak_hourly_kw, profile.peak_step_kw) == (6610.0, 6610.0, 150.0, 150.0)
    assert (profile.interpolated_hours, profile.typical_hours, profile.clock_hours, profile.longest_gap_hours) == (0, 0, 0, 0)
    assert profile.verdict == "fine" and profile.repaired_share == 0 and profile.step_minutes == 60


@pytest.mark.parametrize("freq", ["15min", "30min"])
def test_a_profile_of_a_shorter_time_step_is_the_mean_of_each_hour(freq):
    quarter, _ = week(freq)
    hourly, _ = week("60min")

    profile = make((quarter, int(freq[:-3])))

    assert profile.values == pytest.approx(hourly.tolist()) and profile.steps == 168
    assert profile.energy_kwh == pytest.approx(6610.0) and profile.profile_energy_kwh == pytest.approx(6610.0)


def test_the_peak_of_the_hours_is_lower_than_the_peak_of_the_quarter_hours_and_both_are_given():
    index = pd.date_range("2023-02-06", periods=2 * 24 * 4, freq="15min", tz=ZONE)
    values = np.full(len(index), 100.0)
    values[40] = 500.0                                                          # one quarter-hour of 500 kW (10:00 to 10:15)

    profile = make((pd.Series(values, index=index), 15))

    assert profile.values[10] == 200.0 and profile.peak_hourly_kw == 200.0 and profile.peak_step_kw == 500.0
    assert profile.energy_kwh == pytest.approx(profile.profile_energy_kwh) == pytest.approx((100 * 192 + 400) / 4)


def test_a_first_and_a_last_day_that_the_profile_has_in_part_are_left_out():
    index = pd.date_range("2023-02-06 08:00", "2023-02-12 16:00", freq="60min", tz=ZONE)
    series = pd.Series(np.arange(len(index), dtype=float), index=index)

    profile = make((series, 60))

    assert profile.start == date(2023, 2, 7) and profile.steps == 5 * 24
    assert profile.values[0] == series["2023-02-07 00:00"] and profile.values[-1] == series["2023-02-11 23:00"]
    assert profile.profile_energy_kwh == pytest.approx(series["2023-02-07 00:00":"2023-02-11 23:00"].sum())


def test_a_profile_without_a_whole_day_is_refused():
    twelve = pd.Series(np.full(12, 40.0), index=pd.date_range("2023-02-06 06:00", periods=12, freq="60min", tz=ZONE))
    between = pd.Series(np.full(30, 40.0), index=pd.date_range("2023-02-06 06:00", periods=30, freq="60min", tz=ZONE))

    for series in (twelve, between):
        with pytest.raises(HourlyError) as error:
            hourly_profile(analyze(series, 60))
        assert error.value.code == "too_short"


def test_more_than_a_leap_year_is_refused_but_a_year_of_it_can_be_made():
    index = pd.date_range("2022-01-01", periods=400 * 24, freq="60min", tz=ZONE)
    series = pd.Series(np.full(len(index), 40.0), index=index)

    with pytest.raises(HourlyError) as error:
        hourly_profile(analyze(series, 60, AnalysisOptions(year=None)))
    assert error.value.code == "too_long" and hourly_text(error.value, EN) == (
        "The period has 9600 hours, but the optimization takes 8784 at most. Choose one year in the settings above.")

    assert hourly_profile(analyze(series, 60, AnalysisOptions(year=2022))).steps == 8760


def test_the_longest_scenario_of_the_optimization_is_the_limit():
    from frontend_nicegui.draft import MAX_STEPS

    assert MAX_HOURS == MAX_STEPS == 8784


# ---------------------------------------------------------------------------
# the clock change
# ---------------------------------------------------------------------------

def a_year_with_the_clock_change():
    series, step = a_year(level=40.0)
    series.loc["2023-03-26 01:00"], series.loc["2023-03-26 03:00"] = 30.0, 50.0           # around the hour that is skipped
    autumn = series.index[(series.index.tz_localize(None).date == date(2023, 10, 29)) & (series.index.hour == 2)]
    series[autumn[0]], series[autumn[1]] = 10.0, 30.0                                      # the hour that is repeated

    return series, step


def test_a_year_in_local_time_has_8760_hours_and_the_hour_of_the_clock_change_is_smoothed():
    profile = make(a_year_with_the_clock_change())

    assert profile.steps == 8760 and profile.start == date(2023, 1, 1) and profile.clock_hours == 1
    spring = (date(2023, 3, 26) - date(2023, 1, 1)).days * 24
    assert profile.values[spring + 1: spring + 4] == [30.0, 40.0, 50.0]                      # the skipped hour: the mean of its neighbours
    assert profile.values[(date(2023, 10, 29) - date(2023, 1, 1)).days * 24 + 2] == 20.0     # the repeated hour: the mean of the two
    assert profile.repaired_hours == 0 and not any(profile.repaired)                         # the clock change is not a repair


def test_the_energy_that_the_clock_change_moves_is_the_difference_and_it_is_small():
    profile = make(a_year_with_the_clock_change())

    assert profile.profile_energy_kwh == 40 * 8758 + 40 and profile.energy_kwh == 40 * 8759 + 20
    assert abs(profile.energy_kwh - profile.profile_energy_kwh) / profile.profile_energy_kwh < 0.0005


def test_a_leap_year_has_8784_hours_and_a_profile_used_as_written_has_no_hour_of_the_clock_change():
    leap = make(a_year(2024, level=25.0))
    index = pd.date_range("2023-01-01", "2024-01-01", freq="60min", tz="UTC", inclusive="left")
    written = make((pd.Series(np.full(len(index), 40.0), index=index), 60))

    assert leap.steps == 8784 and leap.start == date(2024, 1, 1)
    assert written.steps == 8760 and written.clock_hours == 0 and written.energy_kwh == 40.0 * 8760


# ---------------------------------------------------------------------------
# gaps up to two hours: a straight line
# ---------------------------------------------------------------------------

def a_curve(days=21):
    """A profile that is not a straight line: the value of each hour is the square of its number (so a straight line and the
    typical value of a day cannot be mistaken for each other)."""

    series, step = workdays(days)
    series[:] = np.arange(len(series), dtype=float) ** 2

    return series, step


def test_a_gap_of_one_hour_is_bridged_by_a_straight_line_between_the_hours_around_it_and_counted():
    series, step = a_curve()

    profile = make((drop(series, [30]), step))

    assert profile.values[30] == (29 ** 2 + 31 ** 2) / 2 and profile.values[29] == 29 ** 2 and profile.values[31] == 31 ** 2
    assert (profile.interpolated_hours, profile.typical_hours, profile.longest_gap_hours) == (1, 0, 1)
    assert [i for i, flag in enumerate(profile.repaired) if flag] == [30]


def test_a_gap_of_two_hours_is_a_straight_line_too_and_one_of_three_is_not():
    series, step = a_curve()

    two = make((drop(series, [100, 101]), step))
    three = make((drop(series, [100, 101, 102]), step))

    assert two.values[100:102] == pytest.approx([99 ** 2 + (102 ** 2 - 99 ** 2) / 3, 99 ** 2 + 2 * (102 ** 2 - 99 ** 2) / 3])
    assert (two.interpolated_hours, two.typical_hours) == (2, 0) and MAX_INTERPOLATED_RUN == 2
    assert (three.interpolated_hours, three.typical_hours) == (0, 3)                         # not a straight line any more


def test_an_hour_of_which_a_part_is_missing_is_a_gap_hour():
    series, step = workdays(freq="15min")
    series.iloc[(24 + 10) * 4 + 2] = np.nan                                  # one quarter-hour of Tuesday 10:00 to 11:00

    profile = make((series, step))

    assert profile.interpolated_hours == 1 and profile.values[24 + 10] == 100.0


def test_a_gap_at_the_start_of_the_profile_has_no_hour_before_it_and_is_filled_with_the_typical_value():
    series, step = workdays()

    profile = make((drop(series, [0]), step))

    assert profile.values[0] == 20.0 and (profile.interpolated_hours, profile.typical_hours) == (0, 1)


# ---------------------------------------------------------------------------
# longer gaps: the typical value
# ---------------------------------------------------------------------------

def test_a_gap_of_three_hours_is_filled_with_the_typical_value_of_the_type_of_day_and_the_time_of_day_and_counted():
    series, step = workdays()
    gap = [24 + 14, 24 + 15, 24 + 16]                                         # Tuesday 14:00 to 17:00: 100, 100, then 20 kW

    profile = make((drop(series, gap), step))

    assert profile.values[gap[0]: gap[-1] + 1] == [100.0, 100.0, 20.0]                       # a straight line would give 80, 60, 40
    assert (profile.interpolated_hours, profile.typical_hours, profile.longest_gap_hours) == (0, 3, 3)
    assert profile.energy_kwh == profile.profile_energy_kwh + 220.0                          # the energy that was made up


def test_a_gap_on_a_day_of_a_type_that_the_season_has_too_few_of_takes_the_typical_day_of_all_seasons():
    index = pd.date_range("2023-03-14", "2023-04-03 23:00", freq="60min", tz=ZONE)       # winter to March 20, then the transition
    values = np.where((index.dayofweek < 5) & (index.hour >= 8) & (index.hour < 16), 100.0, 20.0)
    series = pd.Series(values, index=index)
    series["2023-03-18 10:00": "2023-03-18 12:00"] = np.nan                               # three hours on a Saturday in winter

    profile = make((series, 60))

    assert profile.values[(date(2023, 3, 18) - date(2023, 3, 14)).days * 24 + 10: (date(2023, 3, 18) - date(2023, 3, 14)).days * 24 + 13] == [20.0] * 3


def test_a_gap_where_no_typical_day_exists_takes_the_mean_of_the_hours_that_there_are():
    index = pd.date_range("2023-02-06", periods=2 * 24, freq="60min", tz=ZONE)            # two days: too few for a typical day
    series = pd.Series(np.arange(len(index), dtype=float), index=index)
    gap = [24 + 10, 24 + 11, 24 + 12]

    profile = make((drop(series, gap), 60))

    expected = np.nanmean(drop(series, gap).to_numpy())
    assert profile.values[gap[0]: gap[-1] + 1] == pytest.approx([expected] * 3) and profile.typical_hours == 3


def test_the_longest_gap_that_can_be_filled_is_seven_days_and_a_longer_one_is_refused_with_the_hours_and_the_start():
    series, step = workdays(days=100)
    seven = drop(series, range(24 * 20, 24 * 20 + 168))
    eight = drop(series, range(24 * 20, 24 * 20 + 192))

    profile = make((seven, step))
    assert profile.typical_hours == 168 and profile.longest_gap_hours == 168 and MAX_GAP_HOURS == 168

    with pytest.raises(HourlyError) as error:
        make((eight, step))
    assert error.value.code == "gap_too_long" and error.value.params["hours"] == 192 and error.value.params["limit"] == 7
    assert hourly_text(error.value, EN) == "There is a gap of 192 hours (from 2023-02-26 00:00); a gap of up to 7 days can be filled in."
    assert hourly_text(error.value, DE) == "Es gibt eine Lücke von 192 Stunden (ab 26.02.2023 00:00); eine Lücke von bis zu 7 Tagen kann ergänzt werden."


# ---------------------------------------------------------------------------
# how much may be repaired
# ---------------------------------------------------------------------------

def spread_gaps(count, hours=480):
    """`count` hours missing in gaps of two hours (and one of one hour if the count is odd), far from each other."""

    positions, at = [], 5
    while len(positions) < count:
        positions += [at, at + 1][: count - len(positions)]
        at += 15

    return positions


def test_a_tenth_of_the_hours_may_be_repaired_and_one_hour_more_is_refused_with_the_share():
    series, step = workdays(days=20)                                          # 480 hours: 48 are exactly a tenth, 49 are more

    exactly = make((drop(series, spread_gaps(48)), step))
    with pytest.raises(HourlyError) as error:
        make((drop(series, spread_gaps(49)), step))

    assert exactly.repaired_hours == 48 and exactly.repaired_share == MAX_REPAIRED_SHARE == 0.10
    assert error.value.code == "too_many_gaps"
    assert hourly_text(error.value, EN) == "10.2 % of the hours have no value; up to 10 % can be filled in."
    assert hourly_text(error.value, DE) == "Bei 10,2 % der Stunden fehlt ein Wert; bis zu 10 % können ergänzt werden."


def test_the_profile_is_fine_up_to_two_percent_repaired_and_repaired_above():
    series, step = workdays()                                                 # 504 hours: 10 are 1.98 %, 11 are 2.18 %

    ten = make((drop(series, [5 + 30 * i for i in range(10)]), step))
    eleven = make((drop(series, [5 + 30 * i for i in range(11)]), step))

    assert FINE_SHARE == 0.02 and ten.verdict == "fine" and eleven.verdict == "repaired"


def test_the_repaired_hours_are_marked_and_counted_by_kind_and_the_longest_gap_is_known():
    series, step = workdays()
    positions = [30] + [200, 201, 202] + [300, 301]                          # one hour (a line), three (typical), two (a line)

    profile = make((drop(series, positions), step))

    assert [i for i, flag in enumerate(profile.repaired) if flag] == positions
    assert (profile.interpolated_hours, profile.typical_hours, profile.repaired_hours, profile.longest_gap_hours) == (3, 3, 6, 3)
    assert profile.repaired_share == 6 / 504


# ---------------------------------------------------------------------------
# the file
# ---------------------------------------------------------------------------

def test_the_profile_as_a_file_has_the_times_the_values_and_if_asked_the_flags_of_the_repaired_hours():
    series, step = workdays()
    profile = make((drop(series, [34]), step))                                # Tuesday 10:00

    plain = profile.to_csv_bytes().decode("utf-8").splitlines()
    flagged = profile.to_csv_bytes(column="strom_kw", flags=True).decode("utf-8").splitlines()

    assert plain[0] == "time,load_kw" and len(plain) == 505 and plain[1] == "2023-02-06 00:00,20.0000"
    assert flagged[0] == "time,strom_kw,repaired" and flagged[1 + 34].endswith(",100.0000,1") and flagged[1].endswith(",20.0000,0")


def test_the_optimization_reads_the_file_of_the_profile_as_hourly_values():
    from backend.timeseries_import import read_table

    profile = make(workdays())

    table = read_table(profile.to_csv_bytes(), "stunden.csv")

    assert table.time.step_minutes == 60 and table.time.rows == 504 and table.time.gaps == 0 and table.time.duplicates == 0
    assert list(table.df.columns) == ["time", "load_kw"] and table.df["load_kw"].sum() == pytest.approx(profile.energy_kwh)


# ---------------------------------------------------------------------------
# the errors
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("code, params", [
    ("too_short", {}), ("too_long", {"hours": 9600, "limit": 8784}), ("too_many_gaps", {"share": 12.0, "limit": 10.0}),
    ("gap_too_long", {"hours": 200, "limit": 7, "start": "2023-01-01 00:00"}),
])
def test_every_error_has_a_sentence_in_both_languages_and_survives_being_pickled(code, params):
    error = HourlyError(code, **params)

    for tr in (EN, DE):
        sentence = hourly_text(error, tr)
        assert sentence and "{" not in sentence and "hourly.error" not in sentence
    again = pickle.loads(pickle.dumps(error))
    assert again.code == code and again.params == params and str(again) == str(error)


# ---------------------------------------------------------------------------
# the profile as shares
# ---------------------------------------------------------------------------

def test_the_profile_as_shares_has_the_share_of_each_hour_in_the_energy_and_they_add_up_to_one():
    profile = make(workdays())

    lines = profile.to_csv_bytes(column="load_share", shares=True).decode("utf-8").splitlines()

    assert lines[0] == "time,load_share" and len(lines) == 505
    shares = [float(line.split(",")[1]) for line in lines[1:]]
    assert sum(shares) == pytest.approx(1.0, abs=1e-6) and shares[0] == pytest.approx(20.0 / profile.energy_kwh, abs=1e-9)
    assert lines[1].split(",")[1] == f"{20.0 / profile.energy_kwh:.10f}"                      # ten decimals: a share is small
    assert [share * profile.energy_kwh for share in shares][:3] == pytest.approx(profile.values[:3], abs=1e-3)


def test_the_profile_in_kw_is_as_before_when_no_shares_are_asked_for():
    profile = make(workdays())

    assert profile.to_csv_bytes().decode("utf-8").splitlines()[1] == "2023-02-06 00:00,20.0000"