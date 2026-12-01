"""The area of the energy management: the plant of the scenario, the settings of a test, and the result of the test (what the rolling
planning would have saved against a battery with the usual rule). The test is in backend/rolling_horizon, the state in em_session.py and
the figures and charts in em_result.py; this file only builds the page."""

import logging

from nicegui import run, ui

from backend.findings import finding_text
from backend.rolling_horizon import RollingError, rolling_text
from frontend_nicegui.chart_style import as_chart
from frontend_nicegui.em_result import (
    FORECAST_TEXTS,
    TABLE_COLUMNS,
    case_rows,
    csv_text,
    cumulative_figure,
    level_figure,
    plant_rows,
    savings_figure,
    summary_items,
    summary_text,
)
from frontend_nicegui.em_session import MAX_HOURS, MIN_HOURS, EMSession

logger = logging.getLogger(__name__)

OPTIMIZATION_AREA = "optimization"                         # where the visitor goes to build or to fix the scenario
CSV_NAME = "energy_management_course.csv"
PROGRESS_SECONDS = 0.4                                      # how often the progress of a running test is shown again


def make_em_view(state, open_area=None):
    """The refreshable view of the area. `open_area(key)` takes the visitor to another area (to the optimization)."""

    chrome = {}                                             # the progress label and bar of a running test, for the timer

    def session():
        if state.em is None:
            state.em = EMSession()
        return state.em

    def progress_text(current):
        tr = state.tr
        if current.running_limit:
            return tr("em.running.limit")
        return tr("em.running.plans", done=tr.integer(current.done), total=tr.integer(current.total))

    def show_progress():
        current = session()
        if "label" in chrome:
            chrome["label"].text = progress_text(current)
            chrome["bar"].set_value((current.done / current.total) if current.total else 0.0)

    timer = ui.timer(PROGRESS_SECONDS, show_progress, active=False)      # outside the refreshable view: its drawing again must not delete it

    async def run_test():
        current = session()
        if state.em_running or current.plant is None or current.settings_error() is not None:
            return
        state.em_running = True
        current.done, current.total = 0, 0
        view.refresh()
        timer.activate()
        try:
            await run.io_bound(current.run)
        except RollingError as error:                       # a plan could not be made: it is said with its reason
            current.run_error, current.result = error, None
        except Exception:  # noqa: BLE001 - the page must stay alive whatever happens
            logger.exception("The test of the energy management could not be run")
            current.failed, current.result = True, None
        finally:
            timer.deactivate()
            state.em_running = False
        view.refresh()

    def source_scenario():
        """(scenario, source) of what is tested: the scenario that is being built, else the opened file; (None, None) if there is neither.
        With both, the visitor chooses (the choice is kept in the session)."""

        current = session()
        built, opened = len(state.draft) > 0, state.opened is not None
        if not built and not opened:
            return None, None
        source = current.source if built and opened else ("draft" if built else "file")
        if source == "draft":
            return state.draft.scenario(state.tr("scenario.default_name")), source

        return state.opened.scenario, source

    def choose_source(event):
        session().source = event.value
        view.refresh()

    def set_forecast(event):
        session().settings["forecast"] = event.value

    def hours_setter(name):
        def apply(event):
            session().settings[name] = None if event.value is None else int(event.value)
            check_settings()
        return apply

    def check_settings():
        """Show the problem with the settings (and keep the button from running) as soon as one is typed."""

        current = session()
        problem = current.settings_error()
        if "problem" in chrome:
            chrome["problem"].text = rolling_text(problem, state.tr) if problem is not None else ""
            chrome["problem"].set_visibility(problem is not None)
        if "run" in chrome:
            chrome["run"].set_enabled(problem is None)

    def download():
        ui.download.content(csv_text(session().result).encode("utf-8"), CSV_NAME, "text/csv")

    def plant_card(current):
        tr = state.tr
        with ui.card().classes("w-full gap-1").mark("em-plant"):
            ui.label(tr("em.plant.title")).classes("text-xl font-semibold")
            for marker, text in plant_rows(current.plant, tr):
                ui.label(text).mark(f"em-plant-{marker}")

    def settings_card(current):
        tr = state.tr
        settings = current.settings
        with ui.card().classes("w-full gap-3").mark("em-settings"):
            ui.label(tr("em.settings.title")).classes("text-xl font-semibold")
            with ui.row().classes("w-full items-start gap-4"):
                ui.select({key: tr(text) for key, text in FORECAST_TEXTS.items()}, value=settings["forecast"], label=tr("em.forecast.label"),
                          on_change=set_forecast).props("outlined dense").classes("min-w-[24rem]").mark("em-forecast")
                ui.number(tr("em.window.label"), value=settings["window_hours"], min=MIN_HOURS, max=MAX_HOURS, step=1, format="%d",
                          on_change=hours_setter("window_hours")).props("outlined dense").classes("min-w-[14rem]").mark("em-window")
                ui.number(tr("em.step.label"), value=settings["step_hours"], min=MIN_HOURS, max=MAX_HOURS, step=1, format="%d",
                          on_change=hours_setter("step_hours")).props("outlined dense").classes("min-w-[14rem]").mark("em-step")
            ui.label(tr("em.forecast.hint")).classes("text-grey")
            ui.label(tr("em.window.hint")).classes("text-grey")
            chrome["problem"] = ui.label("").classes("text-negative").mark("em-problem")
            with ui.row().classes("items-center gap-3"):
                chrome["run"] = ui.button(tr("em.run"), icon="play_arrow", on_click=run_test).props("no-caps color=primary").mark("em-run")
            check_settings()

    def running_card(current):
        with ui.card().classes("w-full gap-2").mark("em-running"):
            chrome["label"] = ui.label(progress_text(current)).mark("em-progress-text")
            chrome["bar"] = ui.linear_progress(value=0.0, show_value=False).classes("w-full").mark("em-progress")

    def result_card(current):
        tr = state.tr
        result = current.result
        with ui.card().classes("w-full gap-3").mark("em-result"):
            ui.label(tr("em.result.title")).classes("text-xl font-semibold")
            if current.is_stale():
                ui.label(tr("em.stale")).classes("text-warning").mark("em-stale")
            ui.label(summary_text(result, tr)).classes("text-grey").mark("em-summary")
            with ui.row().classes("w-full gap-4 items-stretch"):
                for marker, title, value, hint in summary_items(result, tr):
                    with ui.card().classes("flex-1 min-w-[14rem] gap-1").mark(f"em-kpi-{marker}"):
                        ui.label(title).classes("text-caption text-grey-8")
                        ui.label(value).classes("text-h5 text-weight-bold").mark(f"em-kpi-{marker}-value")
                        ui.label(hint).classes("text-caption text-grey")
            columns = [{"name": name, "label": tr(key), "field": name, "align": "left"} for name, key in TABLE_COLUMNS.items()]
            ui.table(columns=columns, rows=case_rows(result, tr), row_key="name").props("flat dense").classes("w-full").mark("em-table")
            ui.label(tr("em.chart.savings.title")).classes("text-lg font-semibold")
            ui.plotly(as_chart(savings_figure(result, tr), "em-savings")).classes("w-full").mark("em-chart-savings")
            ui.label(tr("em.chart.cumulative.title")).classes("text-lg font-semibold")
            ui.plotly(as_chart(cumulative_figure(result, tr), "em-cumulative")).classes("w-full").mark("em-chart-cumulative")
            ui.label(tr("em.chart.level.title")).classes("text-lg font-semibold")
            ui.plotly(as_chart(level_figure(result, tr), "em-level")).classes("w-full").mark("em-chart-level")
            with ui.row().classes("items-center gap-3"):
                ui.button(tr("em.download"), icon="download", on_click=download).props("no-caps outline").mark("em-download")
            ui.label(tr("em.note")).classes("text-grey").mark("em-note")

    @ui.refreshable
    def view():
        tr = state.tr
        current = session()

        ui.label(tr("em.title")).classes("text-h4 text-weight-bold").mark("em-title")
        ui.label(tr("em.intro")).classes("text-grey-8").mark("em-intro")

        scenario, source = source_scenario()
        if scenario is None:                                # nothing to test yet
            ui.label(tr("em.empty")).classes("text-body1").mark("em-empty")
            ui.button(tr("em.go_optimization"), icon="arrow_forward", on_click=lambda: open_area and open_area(OPTIMIZATION_AREA)).props(
                "no-caps color=primary").mark("em-go")
            return

        if len(state.draft) > 0 and state.opened is not None:       # two scenarios: which one is tested
            ui.toggle({"draft": tr("em.source.draft"), "file": tr("em.source.file", name=state.opened.file_name)}, value=source,
                      on_change=choose_source).props("no-caps").mark("em-source")
        if not state.em_running:                            # a running test keeps the plant that it started with
            current.prepare(scenario)

        if current.findings:
            with ui.card().classes("w-full gap-1").mark("em-findings"):
                ui.label(tr("em.findings.title")).classes("text-negative")
                for finding in current.findings:
                    ui.label(finding_text(finding, tr)).mark("em-finding")
                ui.button(tr("em.go_optimization"), icon="arrow_forward", on_click=lambda: open_area and open_area(OPTIMIZATION_AREA)).props(
                    "flat no-caps").mark("em-go")
            return
        if current.plant is None and current.error is not None:
            with ui.card().classes("w-full gap-1").mark("em-unsupported"):
                ui.label(tr("em.error.title")).classes("font-semibold")
                ui.label(rolling_text(current.error, tr)).classes("text-negative").mark("em-error")
                ui.button(tr("em.go_optimization"), icon="arrow_forward", on_click=lambda: open_area and open_area(OPTIMIZATION_AREA)).props(
                    "flat no-caps").mark("em-go")
            return

        plant_card(current)
        settings_card(current)
        if state.em_running:
            running_card(current)
            chrome["run"].set_enabled(False)
        elif current.failed:
            ui.label(tr("em.failed")).classes("text-negative").mark("em-failed")
        elif current.run_error is not None:                 # a plan could not be made
            ui.label(rolling_text(current.run_error, tr)).classes("text-negative").mark("em-run-error")
        elif current.result is not None:
            result_card(current)

    return view