"""What the page of the analysis of a load profile shows, as plain data: the names of the German states, the choices of the
holidays and of the period, and the cards of the key figures with their explanations. No NiceGUI code in here, so it is easy
to test."""

from backend.column_names import kind_of
from backend.holidays_de import DAY_TYPES
from backend.load_analysis import PEAK_SHARE, YEAR_DAYS, capping
from backend.timeseries_import import StepText
from frontend_nicegui.analysis_charts import DAY_TYPE_TEXTS, SEASON_TEXTS
from frontend_nicegui.names import component_label

ALL_YEARS = "all"                                    # the choice of the whole profile (the value of the year is None)
CAP_MIN_SHARE, CAP_MAX_SHARE, CAP_DEFAULT_SHARE = 50, 100, 95          # the limit as a percentage of the peak

STATE_TEXTS = {
    "BW": "state.BW", "BY": "state.BY", "BE": "state.BE", "BB": "state.BB", "HB": "state.HB", "HH": "state.HH",
    "HE": "state.HE", "MV": "state.MV", "NI": "state.NI", "NW": "state.NW", "RP": "state.RP", "SL": "state.SL",
    "SN": "state.SN", "ST": "state.ST", "SH": "state.SH", "TH": "state.TH",
}


def state_options(tr):
    """The states to choose from as {code: name}, in the order of their names in the language of the page."""

    names = {code: tr(key) for code, key in STATE_TEXTS.items()}

    return dict(sorted(names.items(), key=lambda item: item[1].lower()))


def year_options(years, tr):
    """The periods to choose from as {value: text}: the whole profile and each calendar year that it has. `years` is
    [(year, days)] (LoadAnalysis.years). Empty if the profile is within one year."""

    if len(years) < 2:
        return {}

    return {ALL_YEARS: tr("analysis.settings.period_all"), **{str(year): str(year) for year, _ in years}}


def stamp_text(stamp, tr):
    return stamp.strftime(tr("profile.stamp_format"))


def kpi_items(analysis, tr):
    """The cards of the key figures as a list of dicts with `key`, `label`, `value`, `sub` (a line below the value or None)
    and `help` (what the figure means)."""

    kpis = analysis.kpis
    unit_kw = lambda value: f"{tr.number(round(value, 1))} kW"                                    # noqa: E731
    help_peak = tr("analysis.help.peak") + (f" {tr('analysis.help.peak_coarse')}" if analysis.step_minutes > 15 else "")

    if kpis.yearly:
        gaps = kpis.energy_estimate_kwh - kpis.energy_kwh
        energy_sub = (tr("analysis.kpi.energy_gaps", energy=tr.integer(int(round(gaps)))) if kpis.missing_share > 0 else None)
        energy_label = tr("analysis.kpi.energy_year")
    else:
        energy_sub = tr.plural("analysis.kpi.days", int(round(kpis.days)))
        energy_label = tr("analysis.kpi.energy_period")

    return [
        dict(key="energy", label=energy_label, value=f"{tr.integer(int(round(kpis.energy_kwh)))} kWh", sub=energy_sub,
             help=tr("analysis.help.energy")),
        dict(key="peak", label=tr("analysis.kpi.peak"), value=unit_kw(kpis.peak_kw),
             sub=tr("analysis.kpi.peak_when", time=stamp_text(kpis.peak_time, tr)), help=help_peak),
        dict(key="base_percentile", label=tr("analysis.kpi.base_percentile"), value=unit_kw(kpis.base_percentile_kw), sub=None,
             help=tr("analysis.help.base_percentile")),
        dict(key="base_night", label=tr("analysis.kpi.base_night"),
             value=unit_kw(kpis.base_night_kw) if kpis.base_night_kw is not None else "–",
             sub=None if kpis.base_night_kw is not None else tr("analysis.kpi.base_night_none"), help=tr("analysis.help.base_night")),
        dict(key="utilization", label=tr("analysis.kpi.utilization"),
             value=f"{tr.integer(int(round(kpis.utilization_hours)))} h" if kpis.utilization_hours is not None else "–",
             sub=None if kpis.utilization_hours is not None else tr("analysis.kpi.utilization_none", days=YEAR_DAYS),
             help=tr("analysis.help.utilization")),
        dict(key="load_factor", label=tr("analysis.kpi.load_factor"),
             value=f"{tr.number(round(100 * kpis.load_factor))} %" if kpis.load_factor is not None else "–", sub=None,
             help=tr("analysis.help.load_factor")),
    ]


def day_counts_text(analysis, tr):
    """How many days of each type the period has, and whose holidays were counted: the reader sees what the typical days are
    made of."""

    counts = " · ".join(f"{tr(DAY_TYPE_TEXTS[kind])}: {tr.integer(analysis.day_type_days[kind])}" for kind in DAY_TYPES)

    return tr("analysis.patterns.days", counts=counts, state=tr(STATE_TEXTS[analysis.options.state]))


def peak_rows(analysis, tr):
    """The highest peaks as rows of a table: rank, date, time, power, type of day and season (all text, in the language)."""

    return [
        {"rank": str(number), "date": peak.time.strftime(tr("result.chart.date_format")), "time": peak.time.strftime("%H:%M"),
         "power": tr.number(round(peak.kw, 1)), "daytype": tr(DAY_TYPE_TEXTS[peak.day_type]), "season": tr(SEASON_TEXTS[peak.season])}
        for number, peak in enumerate(analysis.peaks, start=1)
    ]


def cap_limit(analysis, share):
    """The limit in kW for a share of the peak (a percentage from CAP_MIN_SHARE to CAP_MAX_SHARE)."""

    return analysis.kpis.peak_kw * min(max(share, CAP_MIN_SHARE), CAP_MAX_SHARE) / 100


def cap_items(analysis, share, tr):
    """What is above the limit that a share of the peak gives, as a list of dicts with `key`, `label` and `value`."""

    limit = cap_limit(analysis, share)
    effect = capping(analysis, limit)
    kw = lambda value: f"{tr.number(round(value, 1))} kW"                                         # noqa: E731
    hours = lambda value: f"{tr.number(round(value, 1))} h"                                       # noqa: E731

    return [
        dict(key="limit", label=tr("analysis.peaks.cap_limit"), value=f"{kw(limit)} ({tr.number(share)} %)"),
        dict(key="reduction", label=tr("analysis.peaks.cap_reduction"), value=kw(effect.reduction_kw)),
        dict(key="hours", label=tr("analysis.peaks.cap_hours"), value=hours(effect.hours_above)),
        dict(key="energy", label=tr("analysis.peaks.cap_energy"), value=f"{tr.integer(int(round(effect.energy_above_kwh)))} kWh"),
        dict(key="days", label=tr("analysis.peaks.cap_days"), value=tr.integer(effect.days_above)),
        dict(key="longest", label=tr("analysis.peaks.cap_longest"), value=hours(effect.longest_hours)),
    ]


def near_peak_text(analysis, tr):
    """How rare the highest values are: the hours at which the load is near the peak (PEAK_SHARE of it), and the days."""

    kpis = analysis.kpis

    return tr("analysis.peaks.near", limit=tr.number(round(PEAK_SHARE * kpis.peak_kw, 1)), hours=tr.number(round(kpis.hours_near_peak, 1)),
              days=tr.integer(kpis.days_near_peak))


def profile_in_period(power_kw, analysis):
    """The profile as the file has it, within the period that was analysed (the whole profile or one calendar year)."""

    return power_kw if analysis.year is None else power_kw[power_kw.index.year == analysis.year]


SHEET_COLUMNS = {                                    # the columns of the table of the sheets of a file
    "sheet": "profile.sheets.col.sheet", "rows": "profile.sheets.col.rows", "columns": "profile.sheets.col.columns",
    "period": "profile.sheets.col.period", "step": "profile.sheets.col.step", "note": "profile.sheets.col.note",
}
SHEET_PROBLEMS = {"no_time": "profile.sheets.no_time", "unreadable": "profile.sheets.unreadable"}


def sheet_rows(infos, current, tr):
    """What each sheet of the file holds as rows of text for a table; the sheet that is analysed now is marked in the note."""

    shown = tr("result.chart.date_format")
    rows = []
    for info in infos:
        note = tr(SHEET_PROBLEMS[info.problem]) if info.problem else ""
        if info.name == current:
            note = (f"{tr('profile.sheets.current')}. " + note).strip(". ") if note else tr("profile.sheets.current")
        rows.append({
            "sheet": info.name, "rows": tr.integer(info.rows) if not info.problem == "unreadable" else "",
            "columns": tr.integer(info.number_columns) if not info.problem == "unreadable" else "",
            "period": f"{info.start.strftime(shown)} – {info.end.strftime(shown)}" if info.start is not None else "",
            "step": StepText(int(round(info.step_minutes))).render(tr) if info.step_minutes else "", "note": note})

    return rows


FILE_COLUMNS = {                                     # the columns of the table of the columns of a file
    "column": "bulk.col.column", "values": "bulk.col.values", "kind": "bulk.col.kind", "note": "profile.sheets.col.note",
}


def column_rows(file, analysed, tr):
    """A row of text for each column of numbers of the file (an UploadSession): how many values it has, what its name looks like,
    and a note for the column that is analysed."""

    frame = file.table.df

    return [{
        "column": column, "values": tr.integer(int(frame[column].notna().sum())),
        "kind": component_label(tr, kind_of(column)) if kind_of(column) is not None else tr("bulk.kind.unknown"),
        "note": tr("profile.sheets.current") if column == analysed else "",
    } for column in file.columns()]


VERDICT_TEXTS = {"fine": "hourly.verdict.fine",
                     "repaired": "hourly.verdict.repaired"}  # literal keys: the test of the texts finds them
VERDICT_ICONS = {"fine": ("check_circle", "positive"), "repaired": ("build_circle", "warning")}


def prepare_items(hourly, tr):
    """The cards of the hourly profile: period, energy, highest hour (and the highest value of the file), repaired hours; as a list
    of dicts with `key`, `label`, `value` and `sub`."""

    shown = tr("result.chart.date_format")
    kw = lambda value: f"{tr.number(round(value, 1))} kW"  # noqa: E731
    repaired = tr("hourly.card.repaired_none") if hourly.repaired_hours == 0 else tr(
        "hourly.card.repaired_sub", straight=tr.integer(hourly.interpolated_hours),
        typical=tr.integer(hourly.typical_hours),
        longest=tr.integer(hourly.longest_gap_hours))

    return [
        dict(key="period", label=tr("hourly.card.period"),
             sub=tr("hourly.card.period_sub", hours=tr.integer(hourly.steps)),
             value=f"{hourly.start.strftime(shown)} – {hourly.index[-1].strftime(shown)}"),
        dict(key="energy", label=tr("hourly.card.energy"), value=f"{tr.integer(int(round(hourly.energy_kwh)))} kWh",
             sub=tr("hourly.card.energy_sub", energy=tr.integer(int(round(hourly.profile_energy_kwh))))),
        dict(key="peak", label=tr("hourly.card.peak"), value=kw(hourly.peak_hourly_kw),
             sub=tr("hourly.card.peak_sub", step=StepText(hourly.step_minutes).render(tr),
                    peak=kw(hourly.peak_step_kw))),
        dict(key="repaired", label=tr("hourly.card.repaired"), sub=repaired,
             value=f"{tr.integer(hourly.repaired_hours)} ({tr.number(round(100 * hourly.repaired_share, 1))} %)"),
    ]
