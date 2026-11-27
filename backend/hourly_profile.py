"""The hourly profile for the optimization: a load profile (mostly of quarter-hours) made into hourly values in kW.

The optimization works on whole days and hourly steps (at most a leap year). The analysis of a load profile (load_analysis.py)
works on the time steps of the file, in local time. This module turns the analysed period into what the optimization takes:

- hourly values: the mean of the time steps of each hour (the energy of the hour in kWh, which is the same number as the mean
  power in kW), and only for whole days: a first or last day that the profile has in part is left out;
- the clock of the wall: a year has 8760 hours (8784 in a leap year) as the clocks show them, as the price and PV series of a
  file with one row for each hour of the year do. The hour that the clocks skip in spring is filled from its two neighbours, the
  hour that they repeat in autumn is the mean of the two, and the figures say how much energy that moves;
- gaps: an hour with a missing value (a part of an hour counts as missing) is repaired, and every repair is counted:
  a gap of up to MAX_INTERPOLATED_RUN hours is bridged by a straight line between the hours around it; a longer gap (up to
  MAX_GAP_HOURS, seven days) is filled with the typical value of the same type of day, season and time of day. A profile with a
  longer gap, or with more than MAX_REPAIRED_SHARE (a tenth) of its hours repaired, is not made hourly: it is refused with the reason.

The optimization works on hourly means, so the highest value that it sees is lower than the peak of the quarter-hours: both are in
the result. No NiceGUI code in here, so any frontend can call it.
"""

from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import pandas as pd

from backend.findings import Fixed, coded_text
from backend.holidays_de import day_types, season
from backend.i18n import ENGLISH
from backend.load_profile import StampText

MAX_HOURS = 8784                 # the longest scenario: a leap year (the same as the scenario of the optimization)
MAX_INTERPOLATED_RUN = 2         # hours: a gap up to this long is bridged by a straight line
MAX_GAP_HOURS = 7 * 24           # a gap longer than this is not filled: the profile is refused
MAX_REPAIRED_SHARE = 0.10        # more repaired hours than this: the profile is refused
FINE_SHARE = 0.02                # up to this share of repaired hours the profile is 'fine', above it 'repaired'


class HourlyError(ValueError):
    """The profile cannot be made hourly. `code` and `params` say why; the sentence for the user is in the catalogs under
    "hourly.error.<code>" (`hourly_text` words it in a language). `str(error)` is the English sentence."""

    def __init__(self, code, **params):
        self.code = code
        self.params = params
        super().__init__(coded_text("hourly.error", code, params, ENGLISH))

    def __reduce__(self):
        return (_error, (self.code, self.params))


def _error(code, params):
    return HourlyError(code, **params)


def hourly_text(error, tr):
    """The sentence for a HourlyError in the language of `tr`."""

    return coded_text("hourly.error", error.code, error.params, tr)


@dataclass(frozen=True)
class HourlyProfile:
    start: date                      # the first day (the scenario starts at midnight)
    steps: int                       # the number of hours: whole days
    values: list                     # kW for each hour
    repaired: list                   # True for each hour that was repaired (a gap), not for the hour of the clock change
    interpolated_hours: int          # hours that were bridged by a straight line
    typical_hours: int               # hours that were filled with the typical value
    clock_hours: int                 # the hour that the clocks skip in spring, filled from its neighbours
    longest_gap_hours: int           # the longest run of hours with a gap (0 if there is none)
    energy_kwh: float                # of the hourly values
    profile_energy_kwh: float        # of the profile for the same days, as the file has it (without the gaps)
    peak_hourly_kw: float            # the highest hourly value
    peak_step_kw: float              # the highest time step of the profile in the same days
    step_minutes: int                # the time step of the profile that the analysis worked on

    @property
    def repaired_hours(self):
        return self.interpolated_hours + self.typical_hours

    @property
    def repaired_share(self):
        return self.repaired_hours / self.steps

    @property
    def verdict(self):
        """'fine' (up to a fiftieth of the hours repaired) or 'repaired'. A profile that is not usable is not made at all."""

        return "fine" if self.repaired_share <= FINE_SHARE else "repaired"

    @property
    def index(self):
        """The time of each hour (the clock of the wall, no time zone)."""

        return pd.date_range(pd.Timestamp(self.start), periods=self.steps, freq="h")

    def to_csv_bytes(self, column="load_kw", flags=False, shares=False):
        """The profile as a file: a column of times and the column of the hourly values in kW; with `flags` a column that says
        which hours were repaired (1) and which not (0). With `shares` the column holds the share of each hour in the energy of
        the whole profile instead (they add up to 1: a normalized profile, to be multiplied with an annual demand)."""

        values = np.asarray(self.values, dtype=float)
        table = pd.DataFrame({column: values / values.sum() if shares else values}, index=self.index)
        if flags:
            table["repaired"] = [int(flag) for flag in self.repaired]

        return table.to_csv(
            index_label="time", float_format="%.10f" if shares else "%.4f", date_format="%Y-%m-%d %H:%M").encode("utf-8")


def _typical_hours(analysis, per_hour):
    """The typical hourly values for each (season, type of day): an array of 24, from the typical days of the analysis."""

    found = {}
    for day in analysis.typical_days:
        by_slot = dict(zip(day.slots, day.mean))
        step = 60 // per_hour
        hourly = [
            np.mean([by_slot[hour * 60 + part * step] for part in range(per_hour)])
            if all(hour * 60 + part * step in by_slot for part in range(per_hour)) else np.nan
            for hour in range(24)
        ]
        found[(day.season, day.day_type)] = np.array(hourly)

    return found


def _skipped_by_the_clocks(day, hour, zone):
    """True if the wall clock of this zone never shows this hour on this day (the hour that is skipped in spring)."""

    if zone is None:
        return False

    return pd.Timestamp(datetime(day.year, day.month, day.day, hour)).tz_localize(zone, nonexistent="NaT") is pd.NaT


def _runs(flags):
    """The runs of True in a boolean array, as (first, after the last)."""

    padded = np.concatenate(([False], np.asarray(flags, dtype=bool), [False]))
    changes = np.flatnonzero(padded[1:] != padded[:-1])

    return list(zip(changes[::2].tolist(), changes[1::2].tolist()))


def hourly_profile(analysis):
    """The analysed period as the hourly demand of a scenario (an HourlyProfile).

    Raises HourlyError: "too_short" (no whole day), "too_long" (more than MAX_HOURS), "gap_too_long" (a gap of more than
    MAX_GAP_HOURS hours) or "too_many_gaps" (more than MAX_REPAIRED_SHARE of the hours have no value).
    """

    heat = analysis.heatmap
    step = analysis.step_minutes
    per_hour = 60 // step
    dates = list(heat.dates)
    start, end = analysis.kpis.start, analysis.kpis.end

    first = 0 if start.hour * 60 + start.minute == 0 else 1          # a first or last day that is in part is left out
    last = len(dates) if end.hour * 60 + end.minute == 0 else len(dates) - 1
    if last - first < 1:
        raise HourlyError("too_short")

    days = dates[first:last]
    hours = 24 * len(days)
    if hours > MAX_HOURS:
        raise HourlyError("too_long", hours=hours, limit=MAX_HOURS)

    grid = heat.values[first:last].reshape(len(days), 24, per_hour)
    complete = ~np.isnan(grid).any(axis=2)
    hourly = np.where(complete, grid.mean(axis=2), np.nan)           # days x 24

    zone = start.tz
    skipped = np.array([[(not complete[number, hour]) and _skipped_by_the_clocks(day, hour, zone) for hour in range(24)]
                        for number, day in enumerate(days)])
    gaps = (~complete & ~skipped).reshape(-1)
    flat = hourly.reshape(-1).copy()

    runs = _runs(gaps)
    longest = max((stop - begin for begin, stop in runs), default=0)
    if longest > MAX_GAP_HOURS:
        begin = next(begin for begin, stop in runs if stop - begin == longest)
        stamp = pd.Timestamp(days[begin // 24]) + pd.Timedelta(hours=begin % 24)
        raise HourlyError("gap_too_long", hours=longest, limit=MAX_GAP_HOURS // 24, start=StampText(stamp))

    share = float(gaps.sum()) / hours
    if share > MAX_REPAIRED_SHARE:
        raise HourlyError("too_many_gaps", share=Fixed(100 * share, 1), limit=Fixed(100 * MAX_REPAIRED_SHARE, 0))

    repaired = np.zeros(hours, dtype=bool)
    interpolated = typical_count = 0
    if runs:
        typical = _typical_hours(analysis, per_hour)
        types = day_types(days, analysis.options.state, analysis.options.catholic_municipality)
        overall = float(np.nanmean(flat[~gaps]))
        for begin, stop in runs:
            length = stop - begin
            before = flat[begin - 1] if begin > 0 else np.nan
            after = flat[stop] if stop < hours else np.nan
            if length <= MAX_INTERPOLATED_RUN and np.isfinite(before) and np.isfinite(after):
                for offset in range(length):
                    flat[begin + offset] = before + (after - before) * (offset + 1) / (length + 1)
                interpolated += length
            else:
                for position in range(begin, stop):
                    day, hour = days[position // 24], position % 24
                    for key in ((season(day), types[day]), (None, types[day])):
                        value = typical[key][hour] if key in typical else np.nan
                        if not np.isnan(value):
                            break
                    else:
                        value = overall
                    flat[position] = value
                typical_count += length
            repaired[begin:stop] = True

    for position in np.flatnonzero(skipped.reshape(-1)):             # between the hour before and the hour after
        flat[position] = (flat[position - 1] + flat[position + 1]) / 2

    numbers = np.array([day.toordinal() for day in days])
    in_days = analysis.values_kw[np.isin(analysis.day_numbers, numbers)]

    return HourlyProfile(
        start=days[0], steps=hours, values=[float(value) for value in flat], repaired=[bool(flag) for flag in repaired],
        interpolated_hours=interpolated, typical_hours=typical_count, clock_hours=int(skipped.sum()), longest_gap_hours=longest,
        energy_kwh=float(flat.sum()), profile_energy_kwh=float(np.nansum(in_days) * step / 60), peak_hourly_kw=float(flat.max()),
        peak_step_kw=float(np.nanmax(in_days)), step_minutes=step)