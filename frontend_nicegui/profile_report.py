"""What the PDF report of a load profile says: its sections, cards, tables and charts, as plain data (report_data.Report).

No NiceGUI, no PDF and no drawing code in here, so it is easy to test. The report says what the page of the load profile says, in the
same words and with the same numbers (analysis_view.py, analysis_charts.py, profile_session.py): nothing is calculated twice. The look is
in report_pdf.py (the same pages as the report of the optimization), the charts are in profile_report_charts.py.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from backend.hourly_profile import hourly_text
from backend.i18n import ENGLISH
from backend.load_analysis import analysis_text
from backend.load_profile import profile_text
from backend.timeseries_import import StepText
from frontend_nicegui.analysis_view import (
    VERDICT_TEXTS,
    cap_items,
    day_counts_text,
    kpi_items,
    near_peak_text,
    peak_rows,
    prepare_items,
    profile_in_period,
    state_options,
)
from frontend_nicegui.profile_report_charts import LONG_DAYS
from frontend_nicegui.report_data import Card, Cards, ChartRef, Paragraph, Report, Section, Table, TableData, date_text

CAP_SHARES = (98, 95, 90, 80)                          # the limits of the table of what a limit would cut, as a share of the peak
PEAK_TABLE = (("rank", "analysis.peaks.col.rank"), ("date", "analysis.peaks.col.date"), ("time", "analysis.peaks.col.time"),
              ("power", "analysis.peaks.col.power"), ("daytype", "analysis.peaks.col.daytype"), ("season", "analysis.peaks.col.season"))


@dataclass
class ReportSource:
    """What the report is made from (and what its charts are drawn from): the file, the profile that was read, its analysis, the
    profile in the analysed period, and the hourly profile for the optimization (an HourlyProfile, the HourlyError that says why
    there is none, or None)."""

    filename: str
    profile: object
    analysis: object
    power: object
    hourly: object


def source_of(session):
    """The ReportSource of a ProfileSession that is ready and analysed."""

    return ReportSource(
        session.filename, session.profile, session.analysis, profile_in_period(session.profile.power_kw, session.analysis),
        session.prepared())


def quality_rows(profile, tr):
    """What was read, as (label, value): the period, the time step, how many values, how many are missing, the energy and the
    highest power. The same as the cards at the top of the tab of the data quality on the page."""

    power = profile.power_kw
    shown = tr("profile.stamp_format")
    last_end = power.index[-1] + timedelta(minutes=profile.step_minutes)

    return [
        (tr("profile.summary.period"), tr("profile.summary.period_value", start=power.index[0].strftime(shown), end=last_end.strftime(shown))),
        (tr("profile.summary.step"), StepText(profile.step_minutes).render(tr)),
        (tr("profile.summary.values"), tr.integer(len(power))),
        (tr("profile.summary.missing"), f"{tr.number(round(100 * profile.missing_share(), 1))} %"),
        (tr("profile.summary.energy"), f"{tr.integer(int(round(profile.energy_kwh())))} kWh"),
        (tr("profile.summary.peak"), f"{tr.number(round(profile.peak_kw(), 1))} kW"),
    ]


def _kpi_section(analysis, tr):
    items = kpi_items(analysis, tr)

    return Section(tr("profile.report.sec.kpi"), [
        Paragraph(tr("profile.report.kpi_hint"), "small"),
        Cards([Card(item["label"], item["value"], item["sub"] or "") for item in items]),
        Table("", TableData([tr("profile.report.col.figure"), tr("profile.report.col.meaning")], [[item["label"], item["help"]] for item in items])),
    ])


def _time_section(source, tr):
    long = (source.power.index[-1] - source.power.index[0]).days > LONG_DAYS
    profile_note = tr("profile.report.chart.daily_note") if long else tr(
        "profile.report.chart.profile_hint", step=StepText(source.profile.step_minutes).render(tr))

    return Section(tr("profile.report.sec.over_time"), [
        ChartRef("profile", tr("analysis.chart.profile_title"), note=profile_note),
        ChartRef("typical", tr("analysis.chart.typical_title"), note=tr("analysis.chart.typical_hint")),
        ChartRef("duration", tr("analysis.chart.duration_title"), note=tr("analysis.chart.duration_hint")),
        ChartRef("monthly", tr("analysis.chart.monthly_title"), note=tr("analysis.chart.monthly_hint")),
    ], big=True)


def _patterns_section(analysis, tr):
    return Section(tr("profile.report.sec.patterns"), [
        ChartRef("heatmap", tr("analysis.chart.heatmap_title"), note=tr("analysis.chart.heatmap_hint")),
        ChartRef("seasonal", tr("analysis.chart.seasonal_title"), note=tr("analysis.chart.seasonal_hint")),
        Paragraph(day_counts_text(analysis, tr), "small"),
        ChartRef("weekday", tr("analysis.chart.weekday_title"), note=tr("analysis.chart.weekday_hint")),
    ], new_page=True)


def _peaks_section(analysis, tr):
    peaks = peak_rows(analysis, tr)
    rows = [[row[name] for name, _ in PEAK_TABLE] for row in peaks]
    cap_rows = [cap_items(analysis, share, tr) for share in CAP_SHARES]

    return Section(tr("profile.report.sec.peaks"), [
        Paragraph(tr("analysis.peaks.table_hint"), "small"),
        Table(tr("analysis.peaks.table_title"), TableData([tr(key) for _, key in PEAK_TABLE], rows)),
        Paragraph(near_peak_text(analysis, tr)),
        Paragraph(tr("analysis.peaks.cap_hint"), "small"),
        Table(tr("profile.report.cap.title"), TableData(
            [item["label"] for item in cap_rows[0]], [[item["value"] for item in row] for row in cap_rows])),
        Paragraph(tr("analysis.peaks.cap_note"), "small"),
    ])


def _hints_section(analysis, tr):
    hints = [Paragraph(analysis_text(hint, tr), "note") for hint in analysis.hints]

    return Section(tr("profile.report.sec.hints"), hints or [Paragraph(tr("profile.report.no_hints"), "small")])


def _quality_section(source, tr, region, choices):
    blocks = [Table("", TableData([tr("profile.report.col.item"), tr("profile.report.col.value")],
                                  [list(row) for row in quality_rows(source.profile, tr)]))]
    for notice in source.profile.notices:
        blocks.append(Paragraph(profile_text(notice, tr), "note" if notice[0] == "warning" else "small"))

    assumed = [[tr("analysis.settings.state"), region]]
    if choices.get("state", "BY") == "BY":
        assumed.append([tr("analysis.settings.catholic"), tr("profile.report.yes" if choices.get("catholic_municipality", True) else "profile.report.no")])
    blocks += [
        Table(tr("profile.report.assumptions"), TableData([tr("profile.report.col.item"), tr("profile.report.col.value")], assumed)),
        Paragraph(tr("analysis.settings.hint"), "small"),
    ]

    return Section(tr("profile.report.sec.quality"), blocks)


def _optimization_section(source, tr):
    """What the profile is as the demand of an optimization: the hourly profile (or the reason that there is none). None if the
    session has no answer."""

    hourly = source.hourly
    if hourly is None:
        return None
    blocks = [Paragraph(tr("hourly.intro"), "small")]
    if isinstance(hourly, Exception):
        blocks += [Paragraph(tr("hourly.verdict.refused") + " " + hourly_text(hourly, tr), "note"), Paragraph(tr("hourly.refused_hint"), "small")]

        return Section(tr("profile.report.sec.optimization"), blocks)

    blocks += [
        Paragraph(tr(VERDICT_TEXTS[hourly.verdict]), "note"),
        Cards([Card(item["label"], item["value"], item["sub"]) for item in prepare_items(hourly, tr)]),
    ]
    if hourly.clock_hours:
        blocks.append(Paragraph(tr("hourly.clock_note"), "small"))
    if source.profile.unit == "share":
        blocks.append(Paragraph(tr("hourly.shares_note"), "small"))
    if hourly.repaired_hours:
        blocks.append(ChartRef("hourly", tr("hourly.chart.title"), note=tr("profile.report.chart.hourly_hint")))

    return Section(tr("profile.report.sec.optimization"), blocks)


def build_profile_report(source, tr=ENGLISH, today=None, choices=None):
    """The report of an analysed load profile: what the page shows, in the order a reader needs it. `choices` are the choices of the
    analysis (the state of the holidays and whether Mary's Assumption counts), as the session has them."""

    today = today or date.today()
    analysis, choices = source.analysis, choices or {}
    shown = tr("result.chart.date_format")
    region = state_options(tr)[choices.get("state", "BY")]
    start, last = analysis.kpis.start, analysis.kpis.end - timedelta(seconds=1)        # the end of the analysis is the end of its last time step

    facts = [
        (tr("report.fact.period"), f"{start.strftime(shown)} – {last.strftime(shown)}"),
        (tr("profile.summary.step"), StepText(source.profile.step_minutes).render(tr)),
        (tr("analysis.settings.state"), region),
    ]
    sections = [
        _kpi_section(analysis, tr), _time_section(source, tr), _patterns_section(analysis, tr), _peaks_section(analysis, tr),
        _hints_section(analysis, tr), _quality_section(source, tr, region, choices), _optimization_section(source, tr),
    ]

    return Report(
        tag=tr("profile.report.tag", date=date_text(today, tr)),
        title=Path(source.filename).stem.replace("_", " "),               # with spaces, so that a long name breaks between words
        subtitle=tr("profile.report.subtitle"),
        facts=facts,
        sections=[section for section in sections if section is not None],
        language=tr.language,
        footer=tr("profile.report.footer"),
        page_word=tr("report.page"),
    )