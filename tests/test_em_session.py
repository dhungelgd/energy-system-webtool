"""The state of the energy management area: the plant that is read from a scenario, the settings, and the result of a test."""

import pytest

from backend.rolling_horizon import WEEKDAY, RollingError
from backend.scenario_v2 import ScenarioV2
from examples.make_examples_v2 import EXAMPLES
from frontend_nicegui.em_session import DEFAULT_SETTINGS, MAX_HOURS, EMSession, plant_signature
from tests.test_storage_initial_level import with_battery


def battery_scenario(revenue=0.05, **storage):
    """The example with PV and a grid (24 hours, 0.30 EUR/kWh), and a battery of 200 kWh and 100 kW, and a feed-in of `revenue` EUR/kWh."""

    values = with_battery(**storage).model_dump()
    values["components"].append({
        "id": "grid_feedin", "name": "Feed-in", "template": "grid_feedin", "kind": "sink",
        "connections": [{"carrier": "electricity", "direction": "in"}], "blocks": {"costs": {"revenue": revenue}}})

    return ScenarioV2(**values)


def test_a_new_session_has_the_default_settings_the_scenario_being_built_and_nothing_else():
    session = EMSession()

    assert session.settings == DEFAULT_SETTINGS == {"forecast": WEEKDAY, "window_hours": 24, "step_hours": 24}
    assert session.source == "draft" and session.plant is None and session.result is None and session.error is None and session.run_error is None
    assert session.findings == [] and session.failed is False and (session.done, session.total) == (0, 0) and session.running_limit is False
    assert session.is_stale() is False


def test_the_plant_is_read_from_a_scenario_with_a_battery():
    session = EMSession()

    assert session.prepare(battery_scenario(initial_level=50.0)) is True
    assert session.findings == [] and session.error is None
    assert len(session.plant.index) == 24 and session.plant.storage.capacity_kwh == 200.0 and session.plant.storage.initial_level == 0.5


def test_errors_of_the_scenario_stop_it_and_name_what_is_wrong():
    session = EMSession()

    assert session.prepare(battery_scenario(min_level=60.0, max_level=50.0)) is False
    assert [finding.code for finding in session.findings] == ["storage_range"] and session.plant is None and session.error is None


def test_a_plant_that_cannot_be_tested_says_why():
    without_battery = battery_scenario().model_dump()
    without_battery["components"] = [component for component in without_battery["components"] if component["id"] != "battery"]
    session = EMSession()

    assert session.prepare(ScenarioV2(**without_battery)) is False
    assert session.findings == [] and session.plant is None and session.error.code == "needs_battery"
    assert session.prepare(ScenarioV2(**EXAMPLES["pv_and_grid"]().model_dump())) is False          # the PV has no fixed size: that comes first
    assert session.plant is None and session.error.code == "fixed_size" and session.error.params == {"component": "pv"}


def test_preparing_again_forgets_what_was_found_before_but_keeps_the_result_and_the_error_of_a_run():
    session = EMSession()
    session.prepare(battery_scenario())
    session.run()
    session.run_error = RollingError("step")

    session.prepare(battery_scenario(min_level=60.0, max_level=50.0))
    assert session.plant is None and session.findings
    session.prepare(battery_scenario())

    assert session.plant is not None and session.findings == [] and session.result is not None and session.run_error.code == "step"


@pytest.mark.parametrize("window, step, fine", [
    (24, 24, True), (24, 1, True), (1, 1, True), (MAX_HOURS, MAX_HOURS, True), (MAX_HOURS, 1, True),
    (24, 25, False), (24, 0, False), (0, 0, False), (MAX_HOURS + 1, 24, False), (24, None, False), (None, 24, False), (24, -3, False),
])
def test_the_step_must_be_between_one_hour_and_the_window_and_the_window_at_most_a_week(window, step, fine):
    session = EMSession()
    session.settings.update(window_hours=window, step_hours=step)

    problem = session.settings_error()

    assert (problem is None) is fine
    assert fine or problem.code == "step"


def test_a_test_runs_with_the_settings_counts_its_plans_and_remembers_what_it_was_for():
    session = EMSession()
    session.prepare(battery_scenario(initial_level=50.0))
    session.settings.update(forecast="perfect", window_hours=12, step_hours=6)

    session.run()

    assert (session.done, session.total) == (4, 4) and session.running_limit is True                # 24 hours, a plan every 6
    assert session.result.forecast == "perfect" and (session.result.window_hours, session.result.step_hours) == (12, 6)
    assert session.result_settings == {"forecast": "perfect", "window_hours": 12, "step_hours": 6}
    assert session.result_plant == plant_signature(session.plant) and session.is_stale() is False


def test_a_result_is_stale_when_the_plant_changed_and_not_when_only_the_settings_did():
    session = EMSession()
    session.prepare(battery_scenario())
    session.run()

    session.settings["window_hours"] = 6
    assert session.is_stale() is False
    session.prepare(battery_scenario(revenue=0.07))                                                    # another feed-in
    assert session.is_stale() is True
    session.prepare(battery_scenario())
    assert session.is_stale() is False


def test_the_signature_of_a_plant_changes_with_the_battery_the_prices_and_the_series():
    def signature(**storage):
        session = EMSession()
        session.prepare(battery_scenario(**storage))

        return plant_signature(session.plant)

    assert signature() == signature() and signature(initial_level=40.0) != signature(initial_level=60.0)
    assert signature(min_level=10.0) != signature() and signature(revenue=0.07) != signature(revenue=0.05)


def test_a_plan_that_cannot_be_made_raises_the_error_with_the_reason_and_leaves_no_result(monkeypatch):
    def refuse(plant, **settings):
        raise RollingError("plan_failed", start="2021-01-01 00:00:00", reason="infeasible")

    monkeypatch.setattr("frontend_nicegui.em_session.backtest", refuse)
    session = EMSession()
    session.prepare(battery_scenario())

    with pytest.raises(RollingError) as error:
        session.run()

    assert error.value.code == "plan_failed" and error.value.params["reason"] == "infeasible" and session.result is None


def test_feeding_in_above_the_price_of_the_grid_is_stopped_by_the_check_of_the_scenario_before_a_plan_is_made():
    session = EMSession()

    assert session.prepare(battery_scenario(revenue=0.60)) is False and session.plant is None
    assert [finding.code for finding in session.findings] == ["feedin_above_price"]


def test_a_new_test_forgets_the_error_and_the_failure_of_the_one_before():
    session = EMSession()
    session.prepare(battery_scenario())
    session.run_error, session.failed = RollingError("step"), True

    session.run()

    assert session.run_error is None and session.failed is False and session.result is not None