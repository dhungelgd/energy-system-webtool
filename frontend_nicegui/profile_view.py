"""The area of the load profile: load a file, answer what the file does not say, and see what the profile says: the key
figures, the typical days, the duration curve, the months and a few observations, and what was read and what is wrong with it.
The reading is in backend/load_profile.py, the analysis in backend/load_analysis.py, the state of one file in
profile_session.py and the charts in analysis_charts.py; this file only builds the page."""

import logging
from datetime import timedelta
from pathlib import Path

from nicegui import background_tasks, events, run, ui

from backend.holidays_de import DEFAULT_STATE
from backend.hourly_profile import hourly_text
from backend.load_analysis import analysis_text
from backend.load_profile import UnitText, profile_text
from backend.timeseries_import import ImportOptions, StepText
from frontend_nicegui.analysis_charts import (
    duration_figure,
    heatmap_figure,
    hourly_figure,
    monthly_figure,
    profile_figure,
    seasonal_figure,
    typical_days_figure,
    weekday_figure,
)
from frontend_nicegui.analysis_view import (
    ALL_YEARS,
    CAP_MAX_SHARE,
    CAP_MIN_SHARE,
    FILE_COLUMNS,
    SHEET_COLUMNS,
    VERDICT_ICONS,
    VERDICT_TEXTS,
    cap_items,
    cap_limit,
    column_rows,
    day_counts_text,
    kpi_items,
    near_peak_text,
    peak_rows,
    prepare_items,
    profile_in_period,
    sheet_rows,
    state_options,
    year_options,
)
from frontend_nicegui.chart_style import as_chart
from frontend_nicegui.profile_session import ProfileSession
from frontend_nicegui.series_widgets import ACCEPT, notice_line, preview_block, settings_box
from frontend_nicegui.shared_file import bulk_from_hourly, bulk_from_profile, is_the_file_of

logger = logging.getLogger(__name__)

UNIT_ORDER = ("kW", "kWh", "W", "Wh", "MW", "MWh")                  # the units to choose from
NOTICE_ICONS = {"warning": ("warning", "warning"), "info": ("info", "primary")}
OVERVIEW, PATTERNS, PEAKS, PREPARE, QUALITY = "overview", "patterns", "peaks", "prepare", "quality"         # the tabs of the analysis
OPTIMIZATION_AREA = "optimization"                                                       # where the visitor goes with the file
SYSTEM_VIEW = "system"                                                                    # the view of the optimization with the card
PEAK_COLUMNS = {                                                                          # the columns of the table of peaks
    "rank": "analysis.peaks.col.rank", "date": "analysis.peaks.col.date", "time": "analysis.peaks.col.time",
    "power": "analysis.peaks.col.power", "daytype": "analysis.peaks.col.daytype", "season": "analysis.peaks.col.season",
}


def facts(profile, tr):
    """What was read, as (key, label, value) for the cards: the period, the time step, how many values, how many are
    missing, the energy and the highest power."""

    power = profile.power_kw
    shown = tr("profile.stamp_format")
    last_end = power.index[-1] + timedelta(minutes=profile.step_minutes)

    return [
        ("period", tr("profile.summary.period"),
         tr("profile.summary.period_value", start=power.index[0].strftime(shown), end=last_end.strftime(shown))),
        ("step", tr("profile.summary.step"), StepText(profile.step_minutes).render(tr)),
        ("values", tr("profile.summary.values"), tr.integer(len(power))),
        ("missing", tr("profile.summary.missing"), f"{tr.number(round(100 * profile.missing_share(), 1))} %"),
        ("energy", tr("profile.summary.energy"), f"{tr.integer(int(round(profile.energy_kwh())))} kWh"),
        ("peak", tr("profile.summary.peak"), f"{tr.number(round(profile.peak_kw(), 1))} kW"),
    ]


def make_profile_view(state, open_area=None):
    """The refreshable view of the area. It is drawn again when a file is loaded, answered or removed, and when a choice of
    the analysis is changed. `open_area(key)` takes the visitor to another area (with the file, to the optimization)."""

    async def work(session, job):
        """Run `job` (reading or analysing) in a thread; if it breaks in a way that was not foreseen, tell it and go on."""

        try:
            await run.io_bound(job)
        except Exception:  # noqa: BLE001 - the page must stay alive whatever happens
            logger.exception("The load profile could not be read")
            session.failed = True
            session.profile = None
            session.error = None
            session.analysis = None

    async def read(session):
        state.profile_reading = True
        view.refresh()
        try:
            await work(session, session.read)
        finally:
            state.profile_reading = False
        view.refresh()

    async def reanalyse(session, **choices):
        try:
            session.choose_analysis(**choices)
        except ValueError:
            return
        state.profile_analysing = True
        view.refresh()
        try:
            await work(session, session.analyse)
        finally:
            state.profile_analysing = False
        view.refresh()

    async def receive(event: events.UploadEventArguments):
        content = await event.file.read()
        name = event.file.name
        state.profile = ProfileSession(content, name)
        state.profile_tab = OVERVIEW
        await read(state.profile)

    def remove():
        if is_the_file_of(state.bulk, state.profile):               # the file is not kept in the optimization either
            state.bulk, state.bulk_done = None, None
            state.refresh_bulk()
        state.profile = None
        view.refresh()

    async def use_in_optimization():
        """Give the file to the optimization: its card shows it, read in the same way, with the column that was analysed as the
        demand. Nothing is taken over before the visitor presses the button there."""

        session = state.profile
        state.bulk = await run.io_bound(bulk_from_profile, session)
        state.bulk_done = None
        state.view = SYSTEM_VIEW
        state.refresh_bulk()
        if open_area is not None:
            open_area(OPTIMIZATION_AREA)

    def read_again():
        """The visitor changed how the file is read (sheet, delimiter ...): read the profile again from the new table."""

        session = state.profile
        session.layout_changed()
        background_tasks.create(read(session))

    def reset_file_settings():
        """Back to detecting everything: the way out of settings that made the file unreadable."""

        state.profile.file.change(encoding=None, delimiter=None, decimal=None, header_line=None, first_data_line=None, sheet=None)
        read_again()

    async def load_sheet_info(session):
        try:
            await run.io_bound(session.load_sheet_overview)
        except Exception:  # noqa: BLE001 - the overview is only a help: the page must go on without it
            logger.exception("The sheets of the file could not be read")
            session.sheet_info = []
        session.sheet_loading = False
        view.refresh()

    def sheets_overview(session):
        """What each sheet of the file holds, so that the right one can be chosen. The sheets are read only when the box is open."""

        tr = state.tr

        def toggled(event):
            session.sheets_open = event.value
            view.refresh()

        if session.sheets_open and session.sheet_info is None and not session.sheet_loading:
            session.sheet_loading = True
            background_tasks.create(load_sheet_info(session))

        with ui.expansion(tr("profile.sheets.title"), value=session.sheets_open, on_value_change=toggled).classes("w-full").mark(
                "profile-sheets"):
            ui.label(tr("profile.sheets.hint")).classes("text-grey text-sm")
            if session.sheet_info is None:
                if session.sheets_open:
                    with ui.row().classes("items-center gap-3").mark("profile-sheets-loading"):
                        ui.spinner()
                        ui.label(tr("profile.sheets.loading"))
                return
            columns = [{"name": name, "label": tr(key), "field": name, "align": "left"} for name, key in SHEET_COLUMNS.items()]
            ui.table(columns=columns, rows=sheet_rows(session.sheet_info, current_sheet(session), tr), row_key="sheet").props(
                "flat dense").classes("w-full").mark("profile-sheets-table")

    def current_sheet(session):
        """The sheet that is read now (None if the file cannot be read and no sheet was chosen)."""

        return session.file.options.sheet or (session.file.table.used.sheet if session.file.readable else None)

    def choose_sheet(sheet):
        state.profile.file.change(sheet=sheet)
        read_again()

    def file_settings(session):
        """The box with the settings of the import (the same as in the optimization), and the way back to automatic."""

        if session.file.readable:
            settings_box(session.file, state.tr, "profile", read_again)
        if not session.file.readable or session.file.options != ImportOptions():
            ui.button(state.tr("profile.settings.reset"), on_click=reset_file_settings).props("flat no-caps dense").mark(
                "profile-settings-reset")

    def contents_card(session):
        """What the file contains: what the reader found about the time, the columns with numbers and what they look like, and
        the first rows, as in the optimization. Open at first, and it stays as the visitor leaves it."""

        tr, file = state.tr, session.file
        analysed = session.profile.value_column if session.profile is not None else None

        with ui.expansion(
            tr("bulk.overview.heading"), icon="table_view", value=session.contents_open,
            on_value_change=lambda event: setattr(session, "contents_open", event.value),
        ).classes("w-full").mark("profile-contents"):
            for notice in file.table.messages:
                if notice.code in ("time_info", "time_joined", "time_unusable", "no_date_column"):
                    notice_line(notice, tr)
            columns = [{"name": name, "label": tr(key), "field": name, "align": "left"} for name, key in FILE_COLUMNS.items()]
            ui.table(columns=columns, rows=column_rows(file, analysed, tr), row_key="column").props("dense flat").classes(
                "w-full").mark("profile-columns")
            preview_block(file, tr, "profile")

    def upload_card(session):
        tr = state.tr

        with ui.card().classes("w-full gap-3").mark("profile-file-card"):
            if session is not None:
                several_sheets = len(session.sheet_names) > 1                # also when the sheet that is read cannot be
                with ui.row().classes("items-center gap-3 w-full"):
                    ui.icon("description", color="primary")
                    ui.label(tr("profile.file", name=session.filename)).classes("font-semibold").mark("profile-file")
                    if several_sheets:                      # always in sight: the visitor can go to another sheet at any time
                        with ui.column().classes("w-64"):
                            ui.select(
                                session.sheet_names, value=current_sheet(session), label=tr("series.sheet"),
                                on_change=lambda event: choose_sheet(event.value),
                            ).classes("w-full").mark("series-sheet-profile")
                    ui.space()
                    if session.file.readable:
                        with ui.button(tr("profile.use_in_optimization"), icon="arrow_forward", on_click=use_in_optimization).props(
                                "no-caps color=primary").mark("profile-use-in-optimization"):
                            ui.tooltip(tr("profile.use_hint")).classes("text-body2")
                    ui.button(tr("profile.another"), on_click=remove).props("flat no-caps dense").mark("profile-remove")
                if several_sheets:
                    sheets_overview(session)
                return

            ui.upload(label=tr("profile.upload"), on_upload=receive, auto_upload=True, max_files=1).props(
                f"accept={ACCEPT} flat bordered").classes("w-full").mark("profile-upload")

    def questions_card(session):
        """What the file does not say, and the settings that can be changed. Only what the visitor touches is a decision."""

        tr, profile = state.tr, session.profile
        touched = {}
        ask_for_the_column = "value_column" in profile.needs or len(profile.candidates) > 1      # also for a single column that is not sure

        def touch(name):
            return lambda event: touched.__setitem__(name, event.value)

        async def apply():
            # only what is on the page can be asked for: the unit is chosen after the column (the name of the column often
            # gives it), the energy only for a column of shares
            wanted = {"value_column": "value_column", "unit": "unit", "energy": "energy_kwh"}
            shown = {
                "value_column": ask_for_the_column,
                "unit": profile.value_column is not None and profile.unit != "share",
                "energy": profile.unit == "share",
            }
            missing = [need for need in profile.needs if shown[need] and wanted[need] not in touched]
            if missing:
                ui.notify(tr("profile.ask.incomplete"), type="warning")
                return
            energy = touched.get("energy_kwh")
            if "energy_kwh" in touched and not (energy is not None and energy > 0):
                ui.notify(tr("profile.ask.energy_invalid"), type="warning")
                return

            session.decide(**touched)
            await read(session)

        with ui.card().classes("w-full gap-3").mark("profile-settings"):
            ui.label(tr("profile.ask.title")).classes("text-xl font-semibold")
            file_settings(session)
            if profile.needs:
                ui.label(tr("profile.ask.hint")).classes("text-warning").mark("profile-ask-hint")

            with ui.row().classes("w-full items-start gap-4"):
                if ask_for_the_column:
                    ui.select(
                        [c.name for c in profile.candidates], value=profile.value_column, label=tr("profile.ask.column"),
                        on_change=touch("value_column"),
                    ).props("outlined dense").classes("min-w-[16rem]").mark("profile-ask-column")

                if profile.value_column is not None and profile.unit != "share":
                    ui.select(
                        {unit: UnitText(unit).render(tr) for unit in UNIT_ORDER}, value=profile.unit,
                        label=tr("profile.ask.unit"), on_change=touch("unit"),
                    ).props("outlined dense").classes("min-w-[22rem]").mark("profile-ask-unit")

                if profile.unit == "share":
                    ui.number(
                        tr("profile.ask.energy"), value=session.choices.get("energy_kwh"), min=0, on_change=touch("energy_kwh"),
                    ).props("outlined dense").classes("min-w-[22rem]").mark("profile-ask-energy")

                if profile.value_column is not None:
                    with ui.column().classes("gap-1"):
                        ui.label(tr("profile.ask.stamp")).classes("text-sm text-grey")
                        ui.toggle(
                            {"start": tr("profile.ask.stamp.start"), "end": tr("profile.ask.stamp.end")},
                            value=profile.stamp_at, on_change=touch("stamp_at"),
                        ).props("dense no-caps").mark("profile-ask-stamp")

            if profile.preview:
                ui.label(tr(
                    "profile.ask.preview", power=tr.integer(int(round(profile.preview["as_power_kwh"]))),
                    energy=tr.integer(int(round(profile.preview["as_energy_kwh"]))))).classes("text-grey text-sm").mark(
                    "profile-ask-preview")

            ui.button(tr("profile.ask.apply"), on_click=apply).props("no-caps color=primary").mark("profile-ask-apply")

    def summary_card(profile):
        tr = state.tr

        with ui.row().classes("w-full gap-4").mark("profile-summary"):
            for key, label, value in facts(profile, tr):
                with ui.card().classes("min-w-[11rem]").mark(f"profile-fact-{key}"):
                    ui.label(label).classes("text-grey text-sm")
                    ui.label(value).classes("text-lg font-semibold")

    def notes_card(profile):
        tr = state.tr

        with ui.card().classes("w-full gap-2").mark("profile-notes"):
            ui.label(tr("profile.notes.title")).classes("text-xl font-semibold")
            for notice in profile.notices:
                icon, color = NOTICE_ICONS.get(notice[0], NOTICE_ICONS["info"])
                with ui.row().classes("items-start gap-2 no-wrap").mark(f"profile-note-{getattr(notice, 'code', 'import')}"):
                    ui.icon(icon, color=color)
                    ui.label(profile_text(notice, tr))

    # ----- the analysis -------------------------------------------------------

    async def download_report(button):
        """Give the PDF report of the analysis to the visitor. The report is made in a thread; if it fails, the visitor is told and the
        page goes on."""

        from frontend_nicegui.profile_report_pdf import build_profile_pdf, \
            profile_report_file_name  # here: the page works without the library

        tr, session = state.tr, state.profile
        button.props("loading")
        button.disable()
        try:
            content = await run.io_bound(build_profile_pdf, session, tr)
        except Exception:  # noqa: BLE001 - the page must stay alive whatever happens
            logger.exception("The report of the load profile could not be created")
            ui.notify(tr("profile.report.failed"), type="negative")
            return
        finally:
            button.props(remove="loading")
            button.enable()

        ui.download.content(content, profile_report_file_name(session.filename, tr), "application/pdf")

    def settings_row(session):
        """The choices that the analysis depends on: whose holidays count, and which period; and the report."""

        tr = state.tr
        choices = session.analysis_choices
        chosen_state = choices.get("state", DEFAULT_STATE)
        years = year_options(session.years(), tr)

        async def choose_state(event):
            if event.value != chosen_state:
                await reanalyse(session, state=event.value)

        async def choose_catholic(event):
            if event.value != choices.get("catholic_municipality", True):
                await reanalyse(session, catholic_municipality=event.value)

        async def choose_year(event):
            year = None if event.value == ALL_YEARS else int(event.value)
            if year != choices.get("year"):
                await reanalyse(session, year=year)

        with ui.row().classes("w-full items-center gap-4").mark("analysis-settings"):
            ui.select(
                state_options(tr), value=chosen_state, label=tr("analysis.settings.state"), on_change=choose_state,
            ).props("outlined dense").classes("min-w-[16rem]").mark("analysis-state")
            if session.analysis is not None:
                ui.space()
                report = ui.button(tr("profile.report.button"), icon="picture_as_pdf", on_click=lambda: download_report(report)).props(
                    "outline no-caps").mark("profile-report")
            if chosen_state == "BY":
                ui.checkbox(
                    tr("analysis.settings.catholic"), value=choices.get("catholic_municipality", True), on_change=choose_catholic,
                ).mark("analysis-catholic")
            if years:
                current = choices.get("year")
                ui.select(
                    years, value=ALL_YEARS if current is None else str(current), label=tr("analysis.settings.period"),
                    on_change=choose_year,
                ).props("outlined dense").classes("min-w-[12rem]").mark("analysis-year")

        ui.label(tr("analysis.settings.hint")).classes("text-grey text-sm").mark("analysis-settings-hint")

    def kpi_cards(analysis):
        tr = state.tr

        with ui.row().classes("w-full gap-4").mark("analysis-kpis"):
            for item in kpi_items(analysis, tr):
                with ui.card().classes("flex-1 gap-1").style("min-width: 12rem").mark(f"analysis-kpi-{item['key']}"):
                    ui.label(item["label"]).classes("text-grey text-sm")
                    ui.label(item["value"]).classes("text-xl font-semibold")
                    if item["sub"]:
                        ui.label(item["sub"]).classes("text-grey text-xs")
                    ui.tooltip(item["help"]).classes("text-body2")

    def chart_card(marker, title, hint, figure, name, none_text=None, wide=False):
        with ui.card().classes("w-full gap-2" if wide else "flex-1 gap-2").style("min-width: 26rem").mark(f"analysis-card-{marker}"):
            ui.label(title).classes("text-xl font-semibold")
            ui.label(hint).classes("text-grey text-sm")
            if figure is None:
                ui.label(none_text).classes("text-grey").mark(f"analysis-{marker}-none")
            else:
                ui.plotly(as_chart(figure, name)).classes("w-full").mark(f"analysis-{marker}")

    def hints_card(analysis):
        tr = state.tr

        with ui.card().classes("flex-1 gap-3").style("min-width: 22rem").mark("analysis-hints"):
            ui.label(tr("analysis.hints.title")).classes("text-xl font-semibold")
            for hint in analysis.hints:
                with ui.row().classes("items-start gap-2 no-wrap").mark(f"analysis-hint-{hint.code}"):
                    ui.icon("lightbulb", color="primary")
                    ui.label(analysis_text(hint, tr))

    def overview(session):
        tr = state.tr
        analysis = session.analysis

        chart_card("profile", tr("analysis.chart.profile_title"),
                   tr("analysis.chart.profile_hint", step=StepText(session.profile.step_minutes).render(tr)),
                   profile_figure(profile_in_period(session.profile.power_kw, analysis), tr), "profile", wide=True)
        with ui.row().classes("w-full gap-6 items-stretch"):
            chart_card("typical", tr("analysis.chart.typical_title"), tr("analysis.chart.typical_hint"),
                       typical_days_figure(analysis, tr), "typical-days", tr("analysis.chart.typical_none"))
            chart_card("duration", tr("analysis.chart.duration_title"), tr("analysis.chart.duration_hint"),
                       duration_figure(analysis, tr), "duration-curve")
        with ui.row().classes("w-full gap-6 items-stretch"):
            chart_card("monthly", tr("analysis.chart.monthly_title"), tr("analysis.chart.monthly_hint"),
                       monthly_figure(analysis, tr), "months")
            hints_card(analysis)

    def patterns(analysis):
        """How the load goes over the period, the seasons and the weekdays. The heat map is heavy, so this is built only while
        its tab is open."""

        tr = state.tr

        chart_card("heatmap", tr("analysis.chart.heatmap_title"), tr("analysis.chart.heatmap_hint"),
                   heatmap_figure(analysis, tr), "heatmap", wide=True)
        chart_card("seasonal", tr("analysis.chart.seasonal_title"), tr("analysis.chart.seasonal_hint"),
                   seasonal_figure(analysis, tr), "seasonal-days", tr("analysis.chart.seasonal_none"), wide=True)
        ui.label(day_counts_text(analysis, tr)).classes("text-grey text-sm").mark("analysis-day-counts")
        chart_card("weekday", tr("analysis.chart.weekday_title"), tr("analysis.chart.weekday_hint"),
                   weekday_figure(analysis, tr), "weekdays", wide=True)

    def peaks(analysis):
        """The highest peaks, how rare the highest values are, and what is above a limit that the visitor chooses."""

        tr = state.tr

        @ui.refreshable
        def capping_view():
            share = state.profile_cap_share
            ui.plotly(as_chart(duration_figure(analysis, tr, limit_kw=cap_limit(analysis, share)), "duration-capped")).classes(
                "w-full").mark("analysis-cap-chart")
            with ui.row().classes("w-full gap-4").mark("analysis-cap-items"):
                for item in cap_items(analysis, share, tr):
                    with ui.card().classes("flex-1 gap-1").style("min-width: 12rem").mark(f"analysis-cap-{item['key']}"):
                        ui.label(item["label"]).classes("text-grey text-sm")
                        ui.label(item["value"]).classes("text-lg font-semibold")

        def change_share(event):
            state.profile_cap_share = int(event.value)
            capping_view.refresh()

        columns = [{"name": name, "label": tr(key), "field": name, "align": "left"} for name, key in PEAK_COLUMNS.items()]

        with ui.card().classes("w-full gap-2").mark("analysis-card-peaks"):
            ui.label(tr("analysis.peaks.table_title")).classes("text-xl font-semibold")
            ui.label(tr("analysis.peaks.table_hint")).classes("text-grey text-sm")
            ui.table(columns=columns, rows=peak_rows(analysis, tr), row_key="rank").props("flat dense").classes("w-full").mark(
                "analysis-peaks-table")
            ui.label(near_peak_text(analysis, tr)).classes("text-grey").mark("analysis-peaks-near")

        with ui.card().classes("w-full gap-2").mark("analysis-card-cap"):
            ui.label(tr("analysis.peaks.cap_title")).classes("text-xl font-semibold")
            ui.label(tr("analysis.peaks.cap_hint")).classes("text-grey text-sm")
            ui.label(tr("analysis.peaks.cap_slider")).classes("text-sm")
            ui.slider(min=CAP_MIN_SHARE, max=CAP_MAX_SHARE, step=1, value=state.profile_cap_share, on_change=change_share).props(
                "label-always").classes("w-full").mark("analysis-cap-slider")
            capping_view()
            ui.label(tr("analysis.peaks.cap_note")).classes("text-grey text-sm").mark("analysis-cap-note")

    async def use_hourly(prepared):
        """Give the hourly profile to the optimization: its card shows it as a file, with the demand suggested."""

        stem = Path(state.profile.filename).stem
        shares = state.profile.profile.unit == "share"                 # a normalized profile stays normalized
        state.bulk = await run.io_bound(bulk_from_hourly, prepared, f"{stem}_{state.tr('hourly.file_suffix')}.csv", "load_kw", shares)
        state.bulk_done = None
        state.view = SYSTEM_VIEW
        state.refresh_bulk()
        if open_area is not None:
            open_area(OPTIMIZATION_AREA)

    def download_hourly(prepared):
        stem = Path(state.profile.filename).stem
        ui.download.content(prepared.to_csv_bytes(flags=True), f"{stem}_{state.tr('hourly.file_suffix')}.csv", "text/csv")

    def prepare(session):
        """The hourly profile for the optimization: what will be handed over, what was repaired, and the way into the optimization.
        It is worked out when this tab is opened."""

        tr = state.tr
        prepared = session.prepared()

        with ui.card().classes("w-full gap-2").mark("prepare-intro"):
            ui.label(tr("hourly.title")).classes("text-xl font-semibold")
            ui.label(tr("hourly.intro")).classes("text-grey")

        if isinstance(prepared, Exception):
            with ui.card().classes("w-full gap-2").mark("prepare-refused"):
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("cancel", color="negative")
                    ui.label(tr("hourly.verdict.refused")).classes("font-semibold")
                ui.label(hourly_text(prepared, tr)).classes("text-negative").mark("prepare-error")
                ui.label(tr("hourly.refused_hint")).classes("text-grey text-sm")
            return

        icon, color = VERDICT_ICONS[prepared.verdict]
        with ui.row().classes("items-center gap-2 no-wrap").mark("prepare-verdict"):
            ui.icon(icon, color=color)
            ui.label(tr(VERDICT_TEXTS[prepared.verdict])).classes("font-semibold")

        with ui.row().classes("w-full gap-4").mark("prepare-cards"):
            for item in prepare_items(prepared, tr):
                with ui.card().classes("flex-1 gap-1").style("min-width: 14rem").mark(f"prepare-card-{item['key']}"):
                    ui.label(item["label"]).classes("text-grey text-sm")
                    ui.label(item["value"]).classes("text-lg font-semibold")
                    ui.label(item["sub"]).classes("text-grey text-xs")
        if prepared.clock_hours:
            ui.label(tr("hourly.clock_note")).classes("text-grey text-sm").mark("prepare-clock")

        if session.profile.unit == "share":
            ui.label(tr("hourly.shares_note")).classes("text-grey text-sm").mark("prepare-shares")

        chart_card("prepare", tr("hourly.chart.title"), tr("hourly.chart.hint"), hourly_figure(prepared, tr), "hourly", wide=True)

        with ui.row().classes("items-center gap-3"):
            with ui.button(tr("hourly.use"), icon="arrow_forward", on_click=lambda: use_hourly(prepared)).props(
                    "no-caps color=primary").mark("prepare-use"):
                ui.tooltip(tr("hourly.use_hint")).classes("text-body2")
            ui.button(tr("hourly.download"), icon="download", on_click=lambda: download_hourly(prepared)).props("outline no-caps").mark(
                "prepare-download")

    def quality(session):
        """What was read, the details of the file that can be changed, and the notes of the check."""

        summary_card(session.profile)
        questions_card(session)
        notes_card(session.profile)

    def analysis_block(session):
        tr = state.tr
        settings_row(session)

        if session.analysis is None:
            ui.label(tr("analysis.error")).classes("text-negative").mark("analysis-error")
            quality(session)
            return

        kpi_cards(session.analysis)
        warnings = sum(1 for notice in session.profile.notices if notice[0] == "warning")

        def switch_tab(event):
            opening_heavy = event.value in (PATTERNS, PREPARE) and state.profile_tab != event.value
            state.profile_tab = event.value
            if opening_heavy:
                view.refresh()                          # the patterns and the hourly profile are built now, not before

        with ui.tabs(value=state.profile_tab, on_change=switch_tab).classes("w-full").mark("analysis-tabs") as tabs:
            ui.tab(OVERVIEW, tr("analysis.tab.overview")).mark("analysis-tab-overview")
            ui.tab(PATTERNS, tr("analysis.tab.patterns")).mark("analysis-tab-patterns")
            ui.tab(PEAKS, tr("analysis.tab.peaks")).mark("analysis-tab-peaks")
            ui.tab(PREPARE, tr("analysis.tab.prepare")).mark("analysis-tab-prepare")
            with ui.tab(QUALITY, tr("analysis.tab.quality")).mark("analysis-tab-quality"):
                if warnings:
                    ui.badge(str(warnings)).props("color=warning floating").mark("analysis-quality-badge")

        with ui.tab_panels(tabs, value=state.profile_tab).classes("w-full gap-4"):
            with ui.tab_panel(OVERVIEW).classes("gap-4").mark("analysis-panel-overview"):
                overview(session)
            with ui.tab_panel(PATTERNS).classes("gap-4").mark("analysis-panel-patterns"):
                if state.profile_tab == PATTERNS:
                    patterns(session.analysis)
            with ui.tab_panel(PEAKS).classes("gap-4").mark("analysis-panel-peaks"):
                peaks(session.analysis)
            with ui.tab_panel(PREPARE).classes("gap-4").mark("analysis-panel-prepare"):
                if state.profile_tab == PREPARE:
                    prepare(session)
            with ui.tab_panel(QUALITY).classes("gap-4").mark("analysis-panel-quality"):
                quality(session)

    @ui.refreshable
    def view():
        tr = state.tr
        session = state.profile

        ui.label(tr("profile.page.title")).classes("text-h4 text-weight-bold").mark("profile-title")
        ui.label(tr("profile.page.intro")).classes("text-grey-8").mark("profile-intro")

        upload_card(session)
        if session is None:
            return
        if session.file.readable:
            contents_card(session)

        if state.profile_reading:
            with ui.row().classes("items-center gap-3").mark("profile-reading"):
                ui.spinner()
                ui.label(tr("profile.reading"))
        elif state.profile_analysing:
            with ui.row().classes("items-center gap-3").mark("profile-analysing"):
                ui.spinner()
                ui.label(tr("analysis.analysing"))
        elif session.failed:
            ui.label(tr("profile.unexpected")).classes("text-negative").mark("profile-failed")
        elif session.error is not None:
            ui.label(profile_text(session.error, tr)).classes("text-negative").mark("profile-error")
            with ui.card().classes("w-full gap-3").mark("profile-error-settings"):
                file_settings(session)              # the way the file is read may be the reason: let the visitor change it
        elif session.profile is not None:
            if session.ready:
                analysis_block(session)
            else:
                questions_card(session)
                notes_card(session.profile)

    return view