"""The charts of the PDF report of a load profile.

They show what the charts of the page show (analysis_charts.py: the same data of the LoadAnalysis, the same colours, the same words in
the language of the reader), drawn with matplotlib and no browser, in the style of the charts of the report of the optimization
(report_charts.py). A profile of more than two weeks is drawn as the mean and the highest value of each day: on paper nobody can zoom in.
`chart_png(ref, source, tr)` gives the PNG of a chart of the report (a report_data.ChartRef), or None if there is nothing to draw.
"""

import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.dates import AutoDateLocator, date2num
from matplotlib.figure import Figure

from backend.holidays_de import DAY_TYPES
from backend.i18n import ENGLISH
from frontend_nicegui.analysis_charts import (
    BASE_COLORS,
    DAY_TYPE_COLORS,
    DAY_TYPE_TEXTS,
    ENERGY_COLOR,
    ENERGY_COLOR_PALE,
    HEATMAP_COLORS,
    LIMIT_COLOR,
    PEAK_COLOR,
    SEASON_ORDER,
    SEASON_TEXTS,
    WEEKDAY_COLOR,
    WEEKDAY_TEXTS,
    clock,
    month_label,
)
from frontend_nicegui.report_charts import DPI, FONT, WIDTH_INCH, _date_formatter, _figure, _label, _number, _png
from frontend_nicegui.result_charts import GRID

LONG_DAYS = 14                    # a profile of more than this many days is drawn as daily values
BAND_ALPHA = 0.16                 # the middle half of the days is drawn see-through
HOURS_BETWEEN_TICKS = 3
GREY = "#8795A3"


def _style(axes):
    """The look of the other charts of the report, for axes that were not made by `_figure` (the side-by-side ones)."""

    axes.tick_params(labelsize=FONT, length=2.5, color=GREY)
    axes.grid(True, color=GRID, linewidth=0.6)
    axes.set_axisbelow(True)
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color(GREY)


def _legend_below(axes, handles, labels):
    if handles:
        axes.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=min(5, len(handles)), frameon=False,
                    fontsize=FONT - 0.5)


def _hours_axis(axes, last, step=HOURS_BETWEEN_TICKS):
    ticks = list(range(0, 25, step))
    axes.set_xlim(0, last)
    axes.set_xticks(ticks)
    axes.set_xticklabels([clock(60 * hour) for hour in ticks])


def _last_hour(slots):
    """The end of the day on the axis of the hours: the last slot and its length."""

    return (slots[-1] + (slots[1] - slots[0] if len(slots) > 1 else 0)) / 60


def _date_axis(axes, tr):
    axes.xaxis.set_major_locator(AutoDateLocator())
    axes.xaxis.set_major_formatter(_date_formatter(tr))


def draw_profile(power_kw, tr=ENGLISH):
    """The profile over time: every value if the period is short, else the mean and the highest value of each day."""

    local = power_kw.copy()
    local.index = local.index.tz_localize(None) if local.index.tz is not None else local.index
    figure, axes = _figure(2.3)

    if (local.index[-1] - local.index[0]).days <= LONG_DAYS:
        axes.plot(local.index.to_pydatetime(), local.to_numpy(dtype=float), color=ENERGY_COLOR, linewidth=0.9)
    else:
        mean, highest = local.resample("D").mean(), local.resample("D").max()
        axes.plot(highest.index.to_pydatetime(), highest.to_numpy(), color=PEAK_COLOR, linewidth=0.7, label=tr("profile.report.chart.daily_max"))
        axes.plot(mean.index.to_pydatetime(), mean.to_numpy(), color=ENERGY_COLOR, linewidth=1.3, label=tr("profile.report.chart.daily_mean"))
        axes.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=2, frameon=False, fontsize=FONT - 0.5)

    axes.set_ylim(bottom=0)
    _date_axis(axes, tr)
    axes.yaxis.set_major_formatter(_number(tr, axes))
    _label(axes, tr("result.chart.power"))

    return _png(figure)


def draw_typical(analysis, tr=ENGLISH):
    """The mean load at each time of day for each type of day, with the middle half of the days as a band; None if no type of day
    has enough days."""

    days = {day.day_type: day for day in analysis.typical_days if day.season is None}
    if not days:
        return None

    figure, axes = _figure(2.4)
    for kind in DAY_TYPES:
        day = days.get(kind)
        if day is None:
            continue
        hours = np.array(day.slots) / 60
        axes.fill_between(hours, day.p25, day.p75, color=DAY_TYPE_COLORS[kind], alpha=BAND_ALPHA, linewidth=0)
        axes.plot(hours, day.mean, color=DAY_TYPE_COLORS[kind], linewidth=1.8,
                  label=tr("analysis.chart.typical_name", name=tr(DAY_TYPE_TEXTS[kind]), days=day.days))

    _hours_axis(axes, _last_hour(days[next(iter(days))].slots))
    axes.set_ylim(bottom=0)
    axes.yaxis.set_major_formatter(_number(tr, axes))
    _label(axes, tr("result.chart.power"))
    _label(axes, tr("analysis.chart.time_of_day"), "x")
    handles, labels = axes.get_legend_handles_labels()
    _legend_below(axes, handles, labels)

    return _png(figure)


def draw_duration(analysis, tr=ENGLISH, limit_kw=None):
    """The duration curve with the two base loads as lines; with a limit, the part above it is shaded and the limit is a line."""

    curve = analysis.duration
    hours, kw = np.asarray(curve.hours, dtype=float), np.asarray(curve.kw, dtype=float)
    figure, axes = _figure(2.4)

    if limit_kw is not None:
        axes.axhline(limit_kw, color=LIMIT_COLOR, linewidth=1.3, linestyle="--", label=tr("analysis.chart.cap_line", value=tr.number(round(limit_kw, 1))))
        axes.fill_between(hours, limit_kw, kw, where=kw > limit_kw, color=LIMIT_COLOR, alpha=0.30, linewidth=0, label=tr("analysis.chart.above_limit"))
    axes.plot(hours, kw, color=ENERGY_COLOR, linewidth=1.8)
    kpis = analysis.kpis
    for value, key, color in ((kpis.base_percentile_kw, "analysis.chart.base_percentile_line", BASE_COLORS[0]),
                              (kpis.base_night_kw, "analysis.chart.base_night_line", BASE_COLORS[1])):
        if value is not None:
            axes.axhline(value, color=color, linewidth=1.2, linestyle=":", label=tr(key, value=tr.number(round(value, 1))))

    axes.set_xlim(0, curve.total_hours)
    axes.set_ylim(bottom=0)
    axes.xaxis.set_major_formatter(_number(tr, axes, "x"))
    axes.yaxis.set_major_formatter(_number(tr, axes))
    _label(axes, tr("result.chart.power"))
    _label(axes, tr("result.chart.hours"), "x")
    handles, labels = axes.get_legend_handles_labels()
    _legend_below(axes, handles, labels)

    return _png(figure)


def draw_monthly(analysis, tr=ENGLISH):
    """The energy of each month as bars (a month that is not complete is pale) and its highest power as a line on a second axis;
    None if there are no months."""

    months = analysis.months
    if not months:
        return None

    import calendar

    figure, axes = _figure(2.4)
    x = np.arange(len(months))
    full = [month.missing_share == 0 and month.days >= calendar.monthrange(month.year, month.month)[1] for month in months]
    bars = axes.bar(x, [month.energy_kwh for month in months], 0.7, color=[ENERGY_COLOR if flag else ENERGY_COLOR_PALE for flag in full],
                    linewidth=0, label=tr("result.chart.energy"))
    axes.set_xticks(x)
    axes.set_xticklabels([month_label(month, tr) for month in months], rotation=35 if len(months) > 6 else 0,
                         ha="right" if len(months) > 6 else "center")
    axes.yaxis.set_major_formatter(_number(tr, axes))
    _label(axes, tr("result.chart.energy"))

    second = axes.twinx()
    second.tick_params(labelsize=FONT, length=2.5, color=GREY)
    second.spines["top"].set_visible(False)
    second.spines["right"].set_color(GREY)
    line, = second.plot(x, [month.peak_kw for month in months], color=PEAK_COLOR, linewidth=1.8, marker="o", markersize=3.5,
                        label=tr("analysis.chart.peak_axis"))
    second.set_ylim(bottom=0)
    second.yaxis.set_major_formatter(_number(tr, second))
    second.set_ylabel(tr("analysis.chart.peak_axis"), fontsize=FONT + 0.5, fontweight="bold")
    _legend_below(axes, [bars, line], [tr("result.chart.energy"), tr("analysis.chart.peak_axis")])

    return _png(figure)


def draw_heatmap(analysis, tr=ENGLISH):
    """The load at each time of each day: the day along the horizontal axis, the time of day down the vertical axis (midnight at
    the top), a cell is empty where there is no value; None if there are no days."""

    heat = analysis.heatmap
    if not heat.dates:
        return None

    values = np.ma.masked_invalid(np.asarray(heat.values, dtype=float).T)
    low = float(values.min()) if values.count() else 0.0
    colors = LinearSegmentedColormap.from_list("load", [(position, color) for position, color in HEATMAP_COLORS])
    figure, axes = _figure(3.0)
    axes.grid(False)
    left, right = date2num(pd.Timestamp(heat.dates[0])), date2num(pd.Timestamp(heat.dates[-1])) + 1
    image = axes.imshow(values, aspect="auto", cmap=colors, vmin=min(0.0, low), interpolation="nearest", extent=[left, right, 24, 0])
    axes.xaxis_date()
    _date_axis(axes, tr)
    ticks = list(range(0, 25, HOURS_BETWEEN_TICKS))
    axes.set_yticks(ticks)
    axes.set_yticklabels([clock(60 * hour) for hour in ticks])
    _label(axes, tr("analysis.chart.time_of_day"))
    bar = figure.colorbar(image, ax=axes, pad=0.015, fraction=0.035)
    bar.ax.tick_params(labelsize=FONT, length=2.5)
    bar.set_label(tr("analysis.chart.heatmap_color"), fontsize=FONT)

    return _png(figure)


def draw_seasonal(analysis, tr=ENGLISH):
    """The typical days of each season side by side, a line for each type of day; None if no season has a typical day."""

    found = {(day.season, day.day_type): day for day in analysis.typical_days if day.season is not None}
    seasons = [name for name in SEASON_ORDER if any((name, kind) in found for kind in DAY_TYPES)]
    if not seasons:
        return None

    figure = Figure(figsize=(WIDTH_INCH, 2.5), dpi=DPI)
    grid = figure.subplots(1, len(seasons), sharey=True)
    grid = np.atleast_1d(grid)
    last = max(_last_hour(day.slots) for day in found.values())
    shown = {}
    for axes, name in zip(grid, seasons):
        _style(axes)
        for kind in DAY_TYPES:
            day = found.get((name, kind))
            if day is None:
                continue
            line, = axes.plot(np.array(day.slots) / 60, day.mean, color=DAY_TYPE_COLORS[kind], linewidth=1.6)
            shown.setdefault(kind, line)
        axes.set_title(tr(SEASON_TEXTS[name]), fontsize=FONT + 1, fontweight="bold")
        _hours_axis(axes, last, step=6)
        axes.set_ylim(bottom=0)
    grid[0].yaxis.set_major_formatter(_number(tr, grid[0]))
    _label(grid[0], tr("result.chart.power"))
    kinds = [kind for kind in DAY_TYPES if kind in shown]
    figure.legend([shown[kind] for kind in kinds], [tr(DAY_TYPE_TEXTS[kind]) for kind in kinds], loc="lower center", ncol=len(kinds),
                  frameon=False, fontsize=FONT - 0.5, bbox_to_anchor=(0.5, -0.08))

    return _png(figure)


def draw_weekday(analysis, tr=ENGLISH):
    """The mean power of each weekday as bars (a weekday that the profile does not have is left out); None if none."""

    days = [(number, value) for number, value in enumerate(analysis.weekdays) if value is not None]
    if not days:
        return None

    figure, axes = _figure(2.0)
    axes.bar(range(len(days)), [value for _, value in days], 0.62, color=WEEKDAY_COLOR, linewidth=0)
    axes.set_xticks(range(len(days)))
    axes.set_xticklabels([tr(WEEKDAY_TEXTS[number]) for number, _ in days])
    axes.grid(axis="x", visible=False)
    axes.yaxis.set_major_formatter(_number(tr, axes))
    _label(axes, tr("analysis.chart.mean_power"))

    return _png(figure)


def draw_hourly(hourly, tr=ENGLISH):
    """The hourly profile (as daily means if it is long) with the repaired hours as red points."""

    times = hourly.index.to_pydatetime()
    values = np.asarray(hourly.values, dtype=float)
    figure, axes = _figure(2.3)

    if hourly.steps <= LONG_DAYS * 24:
        axes.plot(times, values, color=ENERGY_COLOR, linewidth=0.9, label=tr("hourly.chart.values"))
    else:
        days = hourly.index[::24].to_pydatetime()
        axes.plot(days, values.reshape(-1, 24).mean(axis=1), color=ENERGY_COLOR, linewidth=1.3, label=tr("profile.report.chart.daily_mean"))
    marked = [position for position, flag in enumerate(hourly.repaired) if flag]
    if marked:
        axes.scatter([times[position] for position in marked], values[marked], s=9, color=LIMIT_COLOR, zorder=3, linewidths=0,
                     label=tr("hourly.chart.repaired"))
    axes.set_ylim(bottom=0)
    _date_axis(axes, tr)
    axes.yaxis.set_major_formatter(_number(tr, axes))
    _label(axes, tr("result.chart.power"))
    handles, labels = axes.get_legend_handles_labels()
    _legend_below(axes, handles, labels)

    return _png(figure)


def chart_png(ref, source, tr=ENGLISH):
    """The PNG of a chart of the report of a load profile (a report_data.ChartRef), or None if there is nothing to draw.
    `source` is a profile_report.ReportSource."""

    analysis = source.analysis
    if ref.kind == "profile":
        return draw_profile(source.power, tr) if len(source.power) else None
    if ref.kind == "hourly":
        return draw_hourly(source.hourly, tr)
    drawers = {
        "typical": draw_typical, "duration": draw_duration, "monthly": draw_monthly, "heatmap": draw_heatmap,
        "seasonal": draw_seasonal, "weekday": draw_weekday,
    }

    return drawers[ref.kind](analysis, tr)