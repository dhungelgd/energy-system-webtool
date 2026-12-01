"""The area of the energy management on the NiceGUI page (simulated user): the card on the start page, the plant of the scenario, the settings,
the test with its progress and its result, and what is said when it cannot be run."""

import asyncio
import logging
import threading

import pytest

pytest.importorskip("nicegui")
from nicegui import events, ui  # noqa: E402
from nicegui.elements.upload_files import SmallFileUpload  # noqa: E402
from nicegui.element_filter import ElementFilter  # noqa: E402
from nicegui.testing import User  # noqa: E402

from backend.i18n import ENGLISH  # noqa: E402
from backend.rolling_horizon import RollingError  # noqa: E402
from backend.scenario_v2 import ScenarioV2  # noqa: E402
from frontend_nicegui.em_result import case_rows, csv_text, summary_items, summary_text  # noqa: E402
from frontend_nicegui.em_session import EMSession  # noqa: E402
from tests.test_em_session import battery_scenario  # noqa: E402
from tests.test_nicegui_areas import label_of  # noqa: E402
from tests.test_nicegui_bulk import texts  # noqa: E402
from tests.test_nicegui_draft_run import exists, field, settle  # noqa: E402
from tests.test_nicegui_forms import choose_template  # noqa: E402

PLANT_ROWS = {
    "period": "24 hours, from 2021-01-01 to 2021-01-01", "demand": "Demand: 240 kWh, up to 14.3 kW", "generation": "PV and wind: 304 kWh, up to 40 kW",
    "price": "Grid price: 0.3 to 0.3 EUR/kWh. Feed-in: 0.05 EUR/kWh", "battery": "Battery: 200 kWh, 100 kW, usable from 0 % to 100 %, starts at 50 %",
}


async def open_file(user: User, scenario, query="/", name="battery.json"):
    await user.open(query)
    await field(user, "upload").handle_uploads([SmallFileUpload(name, "application/json", scenario.model_dump_json().encode())])
    await user.should_see(marker="scenario-name")


def element(user: User, marker: str):
    """An element even if it is hidden (`field` only finds what is shown)."""

    with user.client:
        return list(ElementFilter(marker=marker))[0]


async def to_em(user: User):
    user.find(marker="area-em").click()
    await settle()


async def run_test(user: User):
    user.find(marker="em-run").click()
    for _ in range(60):
        await settle()
        if any(exists(user, marker) for marker in ("em-result", "em-failed", "em-run-error")):
            break
    await settle()


async def press(user: User, marker: str):
    """Press a button by calling its handler, also if it is disabled: the browser sends no click to a disabled button, but a second click that
    was sent before the page was drawn again would reach the handler."""

    button = field(user, marker)
    with user.client:
        for listener in list(button._event_listeners.values()):
            if listener.type == "click":
                outcome = listener.handler(events.ClickEventArguments(sender=button, client=user.client))
                if asyncio.iscoroutine(outcome):
                    await outcome
    await settle()


def expected_of(scenario, **settings):
    """What a test of the scenario gives when it is run directly."""

    session = EMSession()
    session.prepare(scenario)
    session.settings.update(settings)
    session.run()

    return session


# ---------------------------------------------------------------------------
# the card on the start page, the bar, and a page with nothing to test
# ---------------------------------------------------------------------------

async def test_the_start_page_has_a_card_for_the_energy_management_that_takes_to_its_page(user: User):
    await user.open("/?area=start")

    assert exists(user, "start-card-em") and field(user, "start-em").text == "Start the test"
    assert "Test what a battery would save if an energy management runs it instead of a simple rule, with the data of your plant." in texts(user, "start-card-em")
    user.find(marker="start-em").click()
    await settle()

    assert field(user, "area-bar").value == "em" and field(user, "em-title").text == "Energy management" and label_of(user, "area-em") == "Energy management"


async def test_without_a_scenario_the_page_says_so_and_leads_to_the_optimization(user: User):
    await user.open("/?area=em")

    assert field(user, "em-empty").text.startswith("There is no scenario yet.") and not exists(user, "em-plant") and not exists(user, "em-settings")
    user.find(marker="em-go").click()
    await settle()

    assert field(user, "area-bar").value == "optimization"


async def test_the_page_speaks_german_too(user: User):
    await open_file(user, battery_scenario(initial_level=50.0), query="/?lang=de")
    await to_em(user)

    assert field(user, "em-title").text == "Energiemanagement" and label_of(user, "area-em") == "Energiemanagement"
    assert field(user, "em-plant-battery").text == "Batterie: 200 kWh, 100 kW, nutzbar von 0 % bis 100 %, Start bei 50 %"
    assert field(user, "em-forecast").options["weekday"] == "Gleicher Wochentag der Vorwoche" and field(user, "em-run").text == "Test starten"
    await user.should_see("Einstellungen des Tests")


# ---------------------------------------------------------------------------
# the plant and the settings
# ---------------------------------------------------------------------------

async def test_the_plant_of_an_opened_file_is_described_and_the_settings_start_with_the_forecast_by_weekday_and_a_day(user: User):
    await open_file(user, battery_scenario(initial_level=50.0))
    await to_em(user)

    assert {marker: field(user, f"em-plant-{marker}").text for marker in PLANT_ROWS} == PLANT_ROWS
    assert field(user, "em-forecast").value == "weekday" and field(user, "em-forecast").options == {
        "weekday": "The same weekday of the week before", "persistence": "The day before", "perfect": "Perfect (what really happens, for comparison)"}
    assert (field(user, "em-window").value, field(user, "em-step").value) == (24, 24)
    assert field(user, "em-run").enabled and element(user, "em-problem").text == "" and not element(user, "em-problem").visible and not exists(user, "em-result")


async def test_a_step_that_does_not_fit_the_window_is_said_at_once_and_blocks_the_button_until_it_is_fixed(user: User):
    await open_file(user, battery_scenario())
    await to_em(user)

    field(user, "em-step").set_value(48)
    await settle()
    assert field(user, "em-problem").text == "the step must be at least 1 hour and at most the window" and not field(user, "em-run").enabled

    field(user, "em-step").set_value(12)
    await settle()
    assert element(user, "em-problem").text == "" and not element(user, "em-problem").visible and field(user, "em-run").enabled


async def test_a_scenario_with_errors_lists_them_and_nothing_else(user: User):
    await open_file(user, battery_scenario(min_level=60.0, max_level=50.0))
    await to_em(user)

    assert exists(user, "em-findings") and not exists(user, "em-plant") and not exists(user, "em-settings") and exists(user, "em-go")
    assert "the minimum charge level (60 %) must be lower than the maximum charge level (50 %)." in field(user, "em-finding").text
    await user.should_see("The scenario has errors that stop the test. Fix them in the optimization:")


async def test_a_plant_that_cannot_be_tested_says_why_and_has_no_settings(user: User):
    values = battery_scenario().model_dump()
    values["components"] = [component for component in values["components"] if component["id"] != "battery"]
    await open_file(user, ScenarioV2(**values))
    await to_em(user)

    assert exists(user, "em-unsupported") and field(user, "em-error").text == "rolling planning needs a battery"
    assert not exists(user, "em-settings") and not exists(user, "em-plant")
    await user.should_see("This plant cannot be tested yet:")


# ---------------------------------------------------------------------------
# the test and its result
# ---------------------------------------------------------------------------

async def test_the_test_shows_what_a_direct_run_of_the_same_plant_gives(user: User):
    scenario = battery_scenario(initial_level=50.0)
    expected = expected_of(scenario)
    await open_file(user, scenario)
    await to_em(user)

    await run_test(user)

    assert exists(user, "em-result") and not exists(user, "em-running") and not exists(user, "em-stale")
    assert field(user, "em-summary").text == summary_text(expected.result, ENGLISH)
    for marker, title, value, hint in summary_items(expected.result, ENGLISH):
        assert field(user, f"em-kpi-{marker}-value").text == value
        assert title in texts(user, f"em-kpi-{marker}") and hint in texts(user, f"em-kpi-{marker}")
    assert field(user, "em-table").rows == case_rows(expected.result, ENGLISH)
    assert all(exists(user, marker) for marker in ("em-chart-savings", "em-chart-cumulative", "em-chart-level", "em-download", "em-note"))
    assert field(user, "em-note").text.startswith("A test says what would have happened with these data and this forecast.")
    assert field(user, "em-run").enabled


async def test_the_forecast_and_the_window_that_are_chosen_are_used_and_said_in_the_summary(user: User):
    scenario = battery_scenario(initial_level=50.0)
    expected = expected_of(scenario, forecast="perfect", window_hours=12, step_hours=6)
    await open_file(user, scenario)
    await to_em(user)
    field(user, "em-forecast").set_value("perfect")
    field(user, "em-window").set_value(12)
    field(user, "em-step").set_value(6)
    await settle()

    await run_test(user)

    assert field(user, "em-summary").text == "24 hours, a new plan every 6 hours for the next 12 hours, forecast: Perfect (what really happens, for comparison)."
    assert [field(user, f"em-kpi-{marker}-value").text for marker in ("saving", "limit", "share", "battery")] == [
        item[2] for item in summary_items(expected.result, ENGLISH)]


async def test_the_course_of_the_test_can_be_downloaded_as_a_csv_file(user: User, monkeypatch):
    scenario = battery_scenario(initial_level=50.0)
    expected = expected_of(scenario)
    await open_file(user, scenario)
    await to_em(user)
    await run_test(user)
    seen = []
    monkeypatch.setattr(ui.download, "content", lambda content, filename=None, media_type="": seen.append((content, filename, media_type)))      # after the page is open

    user.find(marker="em-download").click()
    await settle()

    assert seen == [(csv_text(expected.result).encode("utf-8"), "energy_management_course.csv", "text/csv")]


async def test_the_result_stays_when_the_visitor_goes_to_the_start_page_and_comes_back(user: User):
    await open_file(user, battery_scenario(initial_level=50.0))
    await to_em(user)
    await run_test(user)
    value = field(user, "em-kpi-saving-value").text

    user.find(marker="area-start").click()
    await settle()
    assert field(user, "start-em").text == "Continue the test"
    user.find(marker="start-em").click()
    await settle()

    assert exists(user, "em-result") and field(user, "em-kpi-saving-value").text == value


async def test_while_the_test_runs_the_progress_is_shown_and_the_button_is_blocked(user: User, monkeypatch):
    first, release = threading.Event(), threading.Event()

    def slow(self):
        self.done, self.total = 3, 10
        first.wait(10)
        self.done = 10                                                      # the last plan is made: the limit is calculated now
        release.wait(10)

    monkeypatch.setattr(EMSession, "run", slow)
    await open_file(user, battery_scenario())
    await to_em(user)

    user.find(marker="em-run").click()
    await settle()
    await settle()
    assert exists(user, "em-running") and not field(user, "em-run").enabled
    assert field(user, "em-progress-text").text == "Planning: 3 of 10" and field(user, "em-progress").value == pytest.approx(0.3)

    first.set()
    await settle()
    await settle()
    assert field(user, "em-progress-text").text == "Calculating the limit with perfect foresight ..."

    release.set()
    for _ in range(20):
        await settle()
        if not exists(user, "em-running"):
            break
    assert not exists(user, "em-running") and field(user, "em-run").enabled and not exists(user, "em-result")


async def test_a_plan_that_cannot_be_made_is_said_with_its_reason_and_the_page_stays(user: User, monkeypatch):
    def refuse(self):
        raise RollingError("plan_failed", start="2021-01-01 00:00:00", reason="infeasible")

    monkeypatch.setattr(EMSession, "run", refuse)
    await open_file(user, battery_scenario())
    await to_em(user)

    await run_test(user)

    assert field(user, "em-run-error").text == "the plan for the hours from 2021-01-01 00:00:00 could not be made: infeasible"
    assert not exists(user, "em-result") and not exists(user, "em-running") and field(user, "em-run").enabled and exists(user, "em-title")


async def test_an_error_that_nobody_expected_is_logged_and_the_page_stays(user: User, monkeypatch, caplog):
    def boom(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(EMSession, "run", boom)
    await open_file(user, battery_scenario())
    await to_em(user)

    await run_test(user)

    assert field(user, "em-failed").text == "The test stopped because of an unexpected error. The details are in the log of the server."
    assert not exists(user, "em-result") and field(user, "em-run").enabled
    assert "The test of the energy management could not be run" in caplog.text
    caplog.clear()
    caplog.set_level(logging.CRITICAL)


# ---------------------------------------------------------------------------
# two scenarios: the one that is being built and the opened file
# ---------------------------------------------------------------------------

async def test_with_a_scenario_being_built_and_an_opened_file_the_visitor_chooses_which_is_tested(user: User):
    await user.open("/")
    await choose_template(user, "PV + battery")                              # a draft that has no time series yet
    await field(user, "upload").handle_uploads([SmallFileUpload("battery.json", "application/json", battery_scenario().model_dump_json().encode())])
    await user.should_see(marker="scenario-name")
    await to_em(user)

    assert field(user, "em-source").value == "draft" and field(user, "em-source").options == {
        "draft": "The scenario that I am building", "file": "The opened file: battery.json"}
    assert exists(user, "em-findings") and not exists(user, "em-plant")               # the draft cannot be tested yet

    field(user, "em-source").set_value("file")
    await settle()

    assert exists(user, "em-plant") and not exists(user, "em-findings") and field(user, "em-source").value == "file"


async def test_with_only_one_scenario_there_is_no_choice(user: User):
    await open_file(user, battery_scenario())
    await to_em(user)

    assert not exists(user, "em-source") and exists(user, "em-plant")


async def test_a_result_is_marked_when_the_scenario_has_changed_since_and_the_mark_goes_with_a_new_test(user: User):
    await open_file(user, battery_scenario(initial_level=50.0))
    await to_em(user)
    await run_test(user)
    assert exists(user, "em-result") and not exists(user, "em-stale")

    other = battery_scenario(initial_level=50.0, revenue=0.07)                  # another feed-in: another plant
    user.find(marker="area-optimization").click()                               # a file is opened in the optimization
    await settle()
    await field(user, "upload").handle_uploads([SmallFileUpload("other.json", "application/json", other.model_dump_json().encode())])
    await user.should_see(marker="scenario-name")
    await to_em(user)

    assert exists(user, "em-result") and field(user, "em-stale").text == "The scenario was changed after this test. Run it again to update the result."
    assert field(user, "em-plant-price").text == "Grid price: 0.3 to 0.3 EUR/kWh. Feed-in: 0.07 EUR/kWh"

    await run_test(user)

    assert exists(user, "em-result") and not exists(user, "em-stale")


async def test_a_test_with_settings_that_cannot_be_run_does_not_start_even_if_the_button_is_pressed(user: User, monkeypatch):
    calls = []
    monkeypatch.setattr(EMSession, "run", lambda self: calls.append("run"))
    await open_file(user, battery_scenario())
    await to_em(user)
    field(user, "em-step").set_value(48)                                       # more than the window of 24 hours
    await settle()

    await press(user, "em-run")
    await settle()

    assert calls == [] and not exists(user, "em-running") and not exists(user, "em-result") and not exists(user, "em-run-error")


async def test_a_second_press_while_the_test_runs_does_not_start_another_one(user: User, monkeypatch):
    calls, release = [], threading.Event()

    def slow(self):
        calls.append("run")
        release.wait(10)

    monkeypatch.setattr(EMSession, "run", slow)
    await open_file(user, battery_scenario())
    await to_em(user)
    user.find(marker="em-run").click()
    await settle()

    await press(user, "em-run")                                                  # a second press, sent before the page was drawn again
    release.set()
    for _ in range(20):
        await settle()
        if not exists(user, "em-running"):
            break

    assert calls == ["run"]


async def test_the_card_of_the_start_page_says_continue_only_when_there_is_a_result(user: User):
    await open_file(user, battery_scenario(initial_level=50.0))
    await to_em(user)
    user.find(marker="area-start").click()
    await settle()
    assert field(user, "start-em").text == "Start the test"                       # the page was opened, but nothing was tested

    user.find(marker="start-em").click()
    await settle()
    await run_test(user)
    user.find(marker="area-start").click()
    await settle()

    assert field(user, "start-em").text == "Continue the test"