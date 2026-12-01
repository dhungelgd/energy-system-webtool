"""Energy management by rolling planning: the plant as numbers, a plan that is carried out with the real values, and the backtest."""

import numpy as np
import pandas as pd
import pytest
from oemof import solph

from backend.config_builder import build_config
from backend.input_schema import SolverConfig
from backend.rolling_horizon import (
    CASES,
    FORESIGHT,
    NO_STORAGE,
    PERFECT,
    PERSISTENCE,
    ROLLING,
    RULE,
    WEEKDAY,
    FORECASTS,
    Backtest,
    Plant,
    RollingError,
    Storage,
    _carry_out,
    backtest,
    forecast_values,
    plant_from_inputs,
    rolling_text,
)
from backend.scenario_convert import scenario_to_v1
from backend.scenario_runner import run_scenario

SOLVER = SolverConfig()


def inputs(hours=48, price=None, demand=10.0, pv=None, feedin=0.0, **battery):
    """The four inputs of the engine for a plant: 10 kW all the time (or `demand`), an hourly price (0.20 EUR/kWh if none), the sun (kW,
    if given), and a battery of 40 kWh and 40 kW without losses that starts empty (what `battery` changes)."""

    index = pd.date_range("2023-01-02", periods=hours, freq="h")
    selected = ["demand", "grid", "grid_feedin", "battery"] + (["pv"] if pv is not None else [])
    tech = {
        "demand": {"scaling_factor": 1.0},
        "grid": {"price_mode": "timeseries", "price_unit": "€/kWh"},
        "grid_feedin": {"feedin_tariff": feedin},
        "battery": {"mode": "fixed", "capacity": 40.0, "c_rate": 1.0, "efficiency_charge": 1.0, "efficiency_discharge": 1.0,
                    "loss_rate": 0.0, "initial_level": 0.0, **battery},
    }
    data = {"timeindex": index, "electricity_demand": list(np.full(hours, demand) if np.isscalar(demand) else demand),
            "grid_price": list(np.full(hours, 0.20) if price is None else price)}
    if pv is not None:
        tech["pv"] = {"mode": "fixed", "capacity": 1.0}
        data["pv"] = list(pv)

    return selected, tech, data, SOLVER


def plant_of(**kwargs):
    return plant_from_inputs(*inputs(**kwargs))


def evening_cheap_morning_dear(hours=48):
    """0.40 EUR/kWh from 0:00 to 6:00, 0.05 from 20:00 to 24:00, 0.20 otherwise, every day."""

    hour = np.arange(hours) % 24

    return np.where(hour < 6, 0.40, np.where(hour >= 20, 0.05, 0.20))


# ---------------------------------------------------------------------------
# the four cases, with numbers that can be worked out by hand
# ---------------------------------------------------------------------------

def costs(result):
    return {name: round(result.cases[name].cost_eur, 6) for name in CASES}


def test_two_days_with_a_cheap_evening_and_an_expensive_morning_cost_what_can_be_worked_out_by_hand():
    # without the battery: 6 h at 0.40 (24 EUR) + 14 h at 0.20 (28) + 4 h at 0.05 (2) = 54 EUR a day (10 kW all the time)
    plant = plant_of(price=evening_cheap_morning_dear())

    window_24 = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)
    window_48 = backtest(plant, window_hours=48, step_hours=24, forecast=PERFECT)

    assert costs(window_24) == {NO_STORAGE: 108.0, RULE: 108.0, ROLLING: 108.0, FORESIGHT: 94.0}     # a day alone cannot use its evening
    # 48 hours ahead: charge 40 kWh at 0.05 in the first evening (2 EUR), use it at 0.40 the next morning (16 EUR), and charge again
    # in the second evening (2 EUR) because a plan ends at the level where it began: 108 - 16 + 2 + 2 = 96
    assert costs(window_48) == {NO_STORAGE: 108.0, RULE: 108.0, ROLLING: 96.0, FORESIGHT: 94.0}


def test_the_foresight_for_the_whole_period_cannot_be_beaten_by_the_rolling_plan_and_the_rule_saves_nothing_without_a_sun():
    result = backtest(plant_of(price=evening_cheap_morning_dear()), window_hours=48, step_hours=24, forecast=PERFECT)

    assert result.cases[FORESIGHT].cost_eur <= result.cases[ROLLING].cost_eur <= result.cases[NO_STORAGE].cost_eur
    assert result.cases[RULE].cost_eur == result.cases[NO_STORAGE].cost_eur                       # no surplus, so the rule never charges


def test_the_savings_are_the_difference_of_the_costs_and_the_rows_say_them_for_the_four_cases_in_order():
    result = backtest(plant_of(price=evening_cheap_morning_dear()), window_hours=48, step_hours=24, forecast=PERFECT)

    assert result.saving(ROLLING, NO_STORAGE) == pytest.approx(12.0) and result.saving(ROLLING, RULE) == pytest.approx(12.0)
    assert result.saving(NO_STORAGE, ROLLING) == pytest.approx(-12.0)
    rows = result.rows()
    assert [row["case"] for row in rows] == list(CASES)
    assert [round(row["saving_vs_no_storage"], 6) for row in rows] == [0.0, 0.0, 12.0, 14.0]
    assert [round(row["saving_vs_rule"], 6) for row in rows] == [0.0, 0.0, 12.0, 14.0]
    assert isinstance(result, Backtest) and (result.steps, result.window_hours, result.step_hours, result.forecast) == (48, 48, 24, PERFECT)


def test_the_rule_stores_the_surplus_of_the_sun_and_gives_it_back_and_a_plan_with_the_same_prices_does_the_same():
    # 10 kW all day, the sun gives 30 kW in two hours: a surplus of 2 x 20 kWh. Without the battery it is sold at 0.05 (2 EUR) and
    # 22 h x 10 kWh are bought at 0.30 (66): 64 EUR. With the battery the 40 kWh are used from 12:00 to 16:00: 180 kWh x 0.30 = 54 EUR.
    sun = np.zeros(24)
    sun[10:12] = 30.0
    plant = plant_of(hours=24, price=np.full(24, 0.30), pv=sun, feedin=0.05)

    result = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    assert costs(result) == {NO_STORAGE: 64.0, RULE: 54.0, ROLLING: 54.0, FORESIGHT: 54.0}
    assert result.cases[NO_STORAGE].feedin_kwh == 40.0 and result.cases[RULE].feedin_kwh == 0.0
    assert result.cases[RULE].import_kwh == 180.0 and result.cases[RULE].discharge_kwh == 40.0
    rows = result.rows()                                                                             # the saving against the rule is not the one against no battery
    assert [round(row["saving_vs_no_storage"], 6) for row in rows] == [0.0, 10.0, 10.0, 10.0]
    assert [round(row["saving_vs_rule"], 6) for row in rows] == [-10.0, 0.0, 0.0, 0.0]


def test_the_end_level_of_each_case_is_a_share_of_the_capacity():
    result = backtest(plant_of(price=evening_cheap_morning_dear()), window_hours=48, step_hours=24, forecast=PERFECT)

    assert result.cases[FORESIGHT].end_level == pytest.approx(0.0) and result.cases[NO_STORAGE].end_level == 0.0
    assert result.cases[ROLLING].end_level == pytest.approx(1.0)                                  # the second evening's recharge


# ---------------------------------------------------------------------------
# the physics of the battery is the one of the model
# ---------------------------------------------------------------------------

def test_a_plan_carried_out_with_the_values_that_it_was_made_for_costs_what_the_model_says():
    sun = 60 * np.clip(np.sin(np.pi * (np.arange(48) % 24 - 6) / 12), 0, None)
    selected, tech, data, solver = inputs(price=evening_cheap_morning_dear(), pv=sun, feedin=0.04, efficiency_charge=0.9,
                                          efficiency_discharge=0.92, loss_rate=0.01, initial_level=0.25, c_rate=0.5)
    plant = plant_from_inputs(selected, tech, data, solver)

    result = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    _, _, meta, _ = run_scenario(build_config(selected, tech, data, solver), data, selected)
    assert result.cases[FORESIGHT].cost_eur == pytest.approx(meta["objective"], abs=1e-4)           # losses, efficiencies and the end level included


def test_a_battery_gives_no_more_than_it_has_and_takes_no_more_than_it_can_hold():
    plant = plant_of(hours=2)

    gives = _carry_out(plant, 0, 1, 10.0, [50.0])                       # asked for 50 kW, has 10 kWh (and may give 40 kW)
    takes = _carry_out(plant, 0, 1, 35.0, [-20.0])                      # asked to take 20 kW, has room for 5 kWh

    assert gives[3] == pytest.approx(10.0) and gives[4] == pytest.approx(0.0) and gives[1] == pytest.approx(0.0)     # the demand of 10 kW: the battery covers all of it
    assert takes[4] == pytest.approx(40.0) and takes[1] == pytest.approx(15.0)                                       # 10 kW of demand and 5 kW into the battery


def test_a_battery_gives_no_more_than_its_content_leaves_after_the_loss_of_discharging():
    storage = Storage(capacity_kwh=100.0, power_kw=50.0, efficiency_charge=1.0, efficiency_discharge=0.9, loss_rate=0.0, initial_level=0.1)
    plant = Plant(index=pd.date_range("2023-01-02", periods=1, freq="h"), demand=np.array([0.0]), generation=np.array([0.0]),
                  price=np.array([0.3]), feedin=0.0, storage=storage)

    given = _carry_out(plant, 0, 1, 10.0, [40.0])                       # asked for 40 kW, but 10 kWh of content are 9 kWh at the output

    assert given[3] == pytest.approx(9.0) and given[4] == pytest.approx(0.0)


def test_the_power_of_the_battery_and_its_losses_and_efficiencies_are_those_of_the_model():
    storage = Storage(capacity_kwh=100.0, power_kw=25.0, efficiency_charge=0.8, efficiency_discharge=0.9, loss_rate=0.01, initial_level=0.5)
    plant = Plant(index=pd.date_range("2023-01-02", periods=1, freq="h"), demand=np.array([0.0]), generation=np.array([0.0]),
                  price=np.array([0.3]), feedin=0.0, storage=storage)

    discharged = _carry_out(plant, 0, 1, 100.0, [30.0])                 # the limit is 25 kW; the loss comes first: 99 kWh, 25 / 0.9 come out
    charged = _carry_out(plant, 0, 1, 50.0, [-40.0])                    # the limit is 25 kW: 25 x 0.8 = 20 kWh go in after the loss of 0.5

    assert discharged[3] == pytest.approx(25.0) and discharged[4] == pytest.approx(99.0 - 25.0 / 0.9)
    assert charged[4] == pytest.approx(49.5 + 25.0 * 0.8)


# ---------------------------------------------------------------------------
# the forecast: what is known before the plan is made
# ---------------------------------------------------------------------------

def test_the_forecast_by_persistence_is_the_day_before_again_and_uses_nothing_from_the_hours_that_are_planned():
    actual = np.arange(72, dtype=float)

    assert forecast_values(actual, 30, 36, PERSISTENCE) == list(actual[6:12])                       # the same hours of the day before
    assert forecast_values(actual, 48, 72, PERSISTENCE) == list(actual[24:48])
    assert forecast_values(actual, 48, 56, PERSISTENCE) == list(actual[24:32])
    assert forecast_values(actual, 24, 72, PERSISTENCE) == list(actual[0:24]) * 2                    # a window of two days: the day before twice
    assert forecast_values(actual, 5, 12, PERSISTENCE) == list(actual[5:12])                        # no day before: the real values
    assert forecast_values(actual, 30, 36, PERFECT) == list(actual[30:36])
    with pytest.raises(RollingError, match="unknown forecast"):
        forecast_values(actual, 30, 36, "oracle")


def test_the_plan_of_a_day_does_not_depend_on_the_sun_of_that_day_when_the_forecast_is_the_day_before():
    hours = np.arange(48) % 24
    day_1 = 60 * np.clip(np.sin(np.pi * (hours[:24] - 6) / 12), 0, None)
    sunny = np.concatenate([day_1, day_1])
    cloudy = np.concatenate([day_1, 0.2 * day_1])
    price = evening_cheap_morning_dear()

    plans_sunny = backtest(plant_of(price=price, pv=sunny, feedin=0.05), forecast=PERSISTENCE).plans
    plans_cloudy = backtest(plant_of(price=price, pv=cloudy, feedin=0.05), forecast=PERSISTENCE).plans

    assert np.allclose(plans_sunny[1], plans_cloudy[1]) and np.allclose(plans_sunny[0], plans_cloudy[0])


def test_a_plan_made_with_a_wrong_forecast_costs_what_the_real_values_say_and_not_what_was_planned():
    hours = np.arange(48) % 24
    day_1 = 60 * np.clip(np.sin(np.pi * (hours[:24] - 6) / 12), 0, None)
    cloudy = np.concatenate([day_1, 0.2 * day_1])
    price = np.concatenate([np.full(24, 0.30), np.full(24, 0.30)])

    plant = plant_of(price=price, pv=cloudy, feedin=0.05)
    perfect = backtest(plant, forecast=PERFECT)
    wrong = backtest(plant, forecast=PERSISTENCE)

    assert wrong.cases[ROLLING].cost_eur >= perfect.cases[ROLLING].cost_eur - 1e-9               # a plan that knew the day does not cost more
    assert wrong.cases[FORESIGHT].cost_eur == pytest.approx(perfect.cases[FORESIGHT].cost_eur)     # the limit does not depend on the forecast


# ---------------------------------------------------------------------------
# windows
# ---------------------------------------------------------------------------

def test_a_period_that_is_not_a_whole_number_of_steps_ends_with_a_shorter_plan_and_each_plan_is_reported():
    seen = []
    result = backtest(plant_of(hours=50), window_hours=24, step_hours=24, forecast=PERFECT, progress=lambda done, total: seen.append((done, total)))

    assert [len(plan) for plan in result.plans] == [24, 24, 2] and seen == [(1, 3), (2, 3), (3, 3)]


def test_a_step_shorter_than_the_window_plans_more_often_and_still_carries_out_every_hour_once():
    result = backtest(plant_of(price=evening_cheap_morning_dear()), window_hours=24, step_hours=6, forecast=PERFECT)

    assert [len(plan) for plan in result.plans] == [24, 24, 24, 24, 24, 18, 12, 6]                # the last plans are cut at the end of the data
    energy = result.cases[ROLLING].import_kwh - result.cases[ROLLING].feedin_kwh + result.cases[ROLLING].discharge_kwh
    assert energy >= 480.0 - 40.0 - 1e-6                                                      # the demand of 48 hours is covered (the battery may end fuller)
    assert result.cases[FORESIGHT].cost_eur <= result.cases[ROLLING].cost_eur + 1e-9


def test_a_longer_window_never_costs_more_here_because_it_can_carry_the_energy_over_the_end_of_a_day():
    plant = plant_of(price=evening_cheap_morning_dear())

    short = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT).cases[ROLLING].cost_eur
    long = backtest(plant, window_hours=48, step_hours=24, forecast=PERFECT).cases[ROLLING].cost_eur

    assert long < short


# ---------------------------------------------------------------------------
# the plant from the inputs
# ---------------------------------------------------------------------------

def test_the_plant_has_the_demand_the_sun_the_price_and_the_battery_in_the_units_of_the_model():
    selected, tech, data, solver = inputs(hours=4, demand=[0.1, 0.2, 0.3, 0.4], pv=[0.0, 0.5, 1.0, 0.5], feedin=0.07,
                                          price=[0.1, 0.2, 0.3, 0.4], capacity=20.0, c_rate=0.25, efficiency_charge=0.9, loss_rate=0.002)
    tech["demand"]["scaling_factor"] = 100.0                         # the demand is a share of an annual demand of 100 kWh
    tech["pv"]["capacity"] = 5.0

    plant = plant_from_inputs(selected, tech, data, solver)

    assert plant.demand.tolist() == pytest.approx([10.0, 20.0, 30.0, 40.0]) and plant.generation.tolist() == pytest.approx([0.0, 2.5, 5.0, 2.5])
    assert plant.price.tolist() == [0.1, 0.2, 0.3, 0.4] and plant.feedin == 0.07 and len(plant.index) == 4
    assert plant.storage == Storage(20.0, 5.0, 0.9, 1.0, 0.002, 0.0)


def test_the_wind_is_added_to_the_sun_with_its_own_size_and_profile():
    selected, tech, data, solver = inputs(hours=4, pv=[0.0, 0.5, 1.0, 0.5], feedin=0.05)
    tech["pv"]["capacity"] = 5.0
    selected.append("wind")
    tech["wind"] = {"mode": "fixed", "capacity": 2.0}
    data["wind"] = [0.5, 1.0, 0.0, 0.25]

    plant = plant_from_inputs(selected, tech, data, solver)

    assert plant.generation.tolist() == pytest.approx([1.0, 4.5, 5.0, 3.0]) and plant.series_keys == ("electricity_demand", "pv", "wind")


def test_a_price_that_is_one_number_is_the_same_in_every_hour_and_a_series_is_converted_to_eur_per_kwh():
    selected, tech, data, solver = inputs(hours=3)
    tech["grid"] = {"price_mode": "constant", "variable_costs": 0.31}
    constant = plant_from_inputs(selected, tech, data, solver)

    selected, tech, data, solver = inputs(hours=3, price=[10.0, 20.0, 30.0])
    tech["grid"]["price_unit"] = "ct/kWh"
    in_cents = plant_from_inputs(selected, tech, data, solver)

    assert constant.price.tolist() == [0.31, 0.31, 0.31] and in_cents.price.tolist() == pytest.approx([0.1, 0.2, 0.3])


def test_a_battery_without_a_level_starts_half_full_and_one_with_a_level_starts_there():
    selected, tech, data, solver = inputs()
    del tech["battery"]["initial_level"]

    assert plant_from_inputs(selected, tech, data, solver).storage.initial_level == 0.5
    assert plant_of(initial_level=0.8).storage.initial_level == 0.8


@pytest.mark.parametrize("change, message", [
    (lambda s, t, d: s.append("heat_pump"), "does not support these components yet: heat_pump"),
    (lambda s, t, d: t["battery"].update(mode="invest"), "battery: a plan cannot choose a size"),
    (lambda s, t, d: s.remove("grid"), "needs the component 'grid'"),
    (lambda s, t, d: s.remove("demand"), "needs the component 'demand'"),
    (lambda s, t, d: d.update(electricity_demand=[1.0] * 5), "the time series 'electricity_demand' must have a value for each of the 48 hours"),
    (lambda s, t, d: d.update(electricity_demand=[1.0] * 47 + [float("nan")]), "must have a value for each of the 48 hours"),
    (lambda s, t, d: d.update(grid_price=[0.2] * 10), "the price series must have a value for each of the 48 hours"),
    (lambda s, t, d: d.pop("electricity_demand"), "the time series 'electricity_demand' is missing"),
])
def test_a_plant_that_rolling_planning_cannot_run_is_refused_with_the_reason(change, message):
    selected, tech, data, solver = inputs()
    change(selected, tech, data)

    with pytest.raises(RollingError, match=message):
        plant_from_inputs(selected, tech, data, solver)


def test_the_sun_needs_a_feed_in_and_the_steps_must_be_hours():
    selected, tech, data, solver = inputs(pv=[0.0] * 48)
    selected.remove("grid_feedin")
    with pytest.raises(RollingError, match="needs a grid feed-in component"):
        plant_from_inputs(selected, tech, data, solver)

    selected, tech, data, solver = inputs()
    data["timeindex"] = pd.date_range("2023-01-02", periods=48, freq="15min")
    with pytest.raises(RollingError, match="hourly steps only"):
        plant_from_inputs(selected, tech, data, solver)


def test_the_backtest_needs_a_battery_and_a_step_that_fits_the_window():
    selected, tech, data, solver = inputs()
    selected.remove("battery")

    with pytest.raises(RollingError, match="needs a battery"):
        backtest(plant_from_inputs(selected, tech, data, solver))
    with pytest.raises(RollingError, match="at most the window"):
        backtest(plant_of(), window_hours=12, step_hours=24)
    with pytest.raises(RollingError, match="at least 1 hour"):
        backtest(plant_of(), window_hours=24, step_hours=0)


def test_a_feed_in_above_the_lowest_price_cannot_be_planned_and_is_reported_and_not_a_crash():
    price = evening_cheap_morning_dear()                                                      # as low as 0.05
    plant = plant_of(price=price, pv=[0.0] * 48, feedin=0.06)

    with pytest.raises(RollingError, match="unbounded"):
        backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)


def test_a_plan_that_cannot_be_made_is_reported_with_the_hour_and_not_as_a_crash():
    # a surplus of the sun with no way to sell it and a battery that is full: the model has no solution
    plant = plant_of(hours=24, pv=[50.0] * 24, feedin=0.0, capacity=1.0)
    plant.inputs[0].remove("grid_feedin")

    with pytest.raises(RollingError, match="the plan for the hours from 2023-01-02 00:00:00 could not be made"):
        backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)


# ---------------------------------------------------------------------------
# a scenario of the tool
# ---------------------------------------------------------------------------

def test_a_scenario_of_the_tool_with_a_battery_runs_through_the_backtest():
    from tests.test_storage_initial_level import with_battery

    scenario = with_battery(initial_level=50.0)
    values = scenario.model_dump()
    values["components"].append({
        "id": "grid_feedin", "name": "Feed-in", "template": "grid_feedin", "kind": "sink",
        "connections": [{"carrier": "electricity", "direction": "in"}], "blocks": {"costs": {"revenue": 0.05}}})
    from backend.scenario_v2 import ScenarioV2

    selected, tech_inputs, input_data, solver = scenario_to_v1(ScenarioV2(**values)).to_inputs()
    plant = plant_from_inputs(selected, tech_inputs, input_data, solver)

    result = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    assert plant.storage.initial_level == pytest.approx(0.5) and plant.storage.capacity_kwh == 200.0 and len(plant.index) == 24
    assert result.cases[FORESIGHT].cost_eur <= result.cases[NO_STORAGE].cost_eur + 1e-9
    assert solph is not None


def test_the_prices_of_the_day_that_is_planned_are_known_and_are_not_forecast_with_the_day_before():
    # day 1 has one price all day, day 2 is cheap from 0:00 to 6:00 (0.05) and dear from 12:00 to 18:00 (0.40), 0.20 otherwise:
    # the battery charges 40 kWh in the cheap hours (2 EUR) and gives them back in the dear ones (16 EUR): 14 EUR saved on day 2
    hour = np.arange(24)
    day_2 = np.where(hour < 6, 0.05, np.where((hour >= 12) & (hour < 18), 0.40, 0.20))
    plant = plant_of(price=np.concatenate([np.full(24, 0.20), day_2]))

    known = backtest(plant, window_hours=24, step_hours=24, forecast=PERSISTENCE)
    perfect = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    assert known.cases[NO_STORAGE].cost_eur == pytest.approx(99.0)                              # 48 EUR on day 1, 51 on day 2
    assert known.cases[ROLLING].cost_eur == pytest.approx(85.0) == pytest.approx(perfect.cases[ROLLING].cost_eur)


# ---------------------------------------------------------------------------
# the usable range of the battery
# ---------------------------------------------------------------------------

def ranged_plant(hours=24, **settings):
    """A battery of 100 kWh and 100 kW without losses and without a plant around it (no demand, no sun), for the physics of one hour."""

    storage = Storage(capacity_kwh=100.0, power_kw=100.0, efficiency_charge=1.0, efficiency_discharge=1.0, loss_rate=0.0, initial_level=0.5, **settings)

    return Plant(index=pd.date_range("2023-01-02", periods=hours, freq="h"), demand=np.zeros(hours), generation=np.zeros(hours),
                 price=np.full(hours, 0.3), feedin=0.0, storage=storage)


def test_the_storage_of_the_plant_has_the_whole_capacity_unless_a_range_is_given():
    assert plant_of().storage.min_level == 0.0 and plant_of().storage.max_level == 1.0
    ranged = plant_of(min_level=0.25, max_level=0.75, initial_level=0.5).storage

    assert (ranged.min_level, ranged.max_level, ranged.initial_level) == (0.25, 0.75, 0.5)


def test_a_battery_is_not_emptied_below_its_minimum_and_not_filled_above_its_maximum():
    plant = ranged_plant(min_level=0.2, max_level=0.8)

    gives = _carry_out(plant, 0, 1, 50.0, [100.0])                       # asked for 100 kW, may go down to 20 kWh: 30 kWh
    takes = _carry_out(plant, 0, 1, 50.0, [-100.0])                      # asked to take 100 kW, may go up to 80 kWh: 30 kWh (from the grid)

    assert gives[3] == pytest.approx(30.0) and gives[4] == pytest.approx(20.0) and gives[1] == pytest.approx(0.0)
    assert takes[4] == pytest.approx(80.0) and takes[1] == pytest.approx(30.0)


def test_the_range_counts_the_efficiencies_and_the_loss_that_takes_the_content_a_little_below_the_minimum_stops_the_giving():
    storage = Storage(capacity_kwh=100.0, power_kw=100.0, efficiency_charge=0.8, efficiency_discharge=0.9, loss_rate=0.01, initial_level=0.5,
                      min_level=0.2, max_level=0.8)
    plant = Plant(index=pd.date_range("2023-01-02", periods=1, freq="h"), demand=np.zeros(1), generation=np.zeros(1),
                  price=np.array([0.3]), feedin=0.0, storage=storage)

    gives = _carry_out(plant, 0, 1, 50.0, [100.0])                       # 49.5 kWh after the loss: 29.5 above the minimum, 26.55 at the output
    takes = _carry_out(plant, 0, 1, 50.0, [-100.0])                      # 49.5 kWh after the loss: 30.5 of room, 38.125 at the input
    at_the_minimum = _carry_out(plant, 0, 1, 20.0, [10.0])               # 19.8 kWh after the loss: below the minimum, nothing to give

    assert gives[3] == pytest.approx(29.5 * 0.9) and gives[4] == pytest.approx(20.0)
    assert takes[1] == pytest.approx(30.5 / 0.8) and takes[4] == pytest.approx(80.0)
    assert at_the_minimum[3] == 0.0 and at_the_minimum[4] == pytest.approx(19.8)


def test_a_start_level_that_is_not_given_is_moved_into_the_range_and_one_that_is_given_outside_it_is_refused():
    def plant_with(**levels):
        selected, tech, data, solver = inputs()
        del tech["battery"]["initial_level"]
        tech["battery"].update(levels)

        return plant_from_inputs(selected, tech, data, solver)

    assert plant_with().storage.initial_level == 0.5
    assert plant_with(min_level=0.6).storage.initial_level == 0.6 and plant_with(max_level=0.3).storage.initial_level == 0.3
    assert plant_with(min_level=0.2, max_level=0.8).storage.initial_level == 0.5
    assert plant_with(min_level=0.2, max_level=0.8, initial_level=0.8).storage.initial_level == 0.8
    with pytest.raises(RollingError, match="lies outside the range from the minimum to the maximum charge level"):
        plant_with(min_level=0.2, max_level=0.8, initial_level=0.9)
    with pytest.raises(RollingError, match="lies outside the range"):
        plant_with(min_level=0.2, max_level=0.8, initial_level=0.1)
    with pytest.raises(RollingError, match="the minimum charge level must be lower than the maximum charge level"):
        plant_with(min_level=0.7, max_level=0.7)


def test_a_usable_range_makes_the_saving_smaller_and_the_costs_can_be_worked_out_by_hand():
    # the battery of 40 kWh may only use 25 % to 75 % of it: 20 kWh, between 10 and 30. One cycle at 0.05 in and 0.40 out: 20 x 0.40 - 20 x 0.05 = 7
    # EUR (instead of 14 for 40 kWh). Rolling plans: charge in the first evening (1 EUR), use it in the next morning (8), charge again (1):
    # 108 + 1 - 8 + 1 = 102. One plan for both days ends where it began (10 kWh): 108 + 1 - 8 = 101.
    price = evening_cheap_morning_dear()
    whole = backtest(plant_of(price=price, initial_level=0.0), window_hours=48, step_hours=24, forecast=PERFECT)
    ranged = backtest(plant_of(price=price, initial_level=0.25, min_level=0.25, max_level=0.75), window_hours=48, step_hours=24, forecast=PERFECT)

    assert costs(whole) == {NO_STORAGE: 108.0, RULE: 108.0, ROLLING: 96.0, FORESIGHT: 94.0}
    assert costs(ranged) == {NO_STORAGE: 108.0, RULE: 108.0, ROLLING: 102.0, FORESIGHT: 101.0}
    assert ranged.cases[FORESIGHT].end_level == pytest.approx(0.25) and ranged.cases[ROLLING].end_level == pytest.approx(0.75)


def test_the_rule_stays_in_the_range_too():
    # as the test of the rule above (a surplus of 20 kWh in each of two hours), but the battery may take only 20 kWh above its minimum of 10 kWh:
    # 20 kWh are stored, 20 kWh are fed in (1 EUR), 20 kWh are given back; the minimum of 10 kWh is kept, so there are 200 kWh to buy: 60 - 1 = 59
    sun = np.zeros(24)
    sun[10:12] = 30.0
    plant = plant_of(hours=24, price=np.full(24, 0.30), pv=sun, feedin=0.05, initial_level=0.25, min_level=0.25, max_level=0.75)

    result = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    assert costs(result) == {NO_STORAGE: 64.0, RULE: 59.0, ROLLING: 59.0, FORESIGHT: 59.0}
    assert result.cases[RULE].feedin_kwh == 20.0 and result.cases[RULE].discharge_kwh == 20.0 and result.cases[RULE].end_level == pytest.approx(0.25)


def test_a_battery_that_the_loss_took_a_little_below_its_minimum_is_planned_again_from_the_nearest_level_of_its_range():
    # the model ends a plan at the level where it began (the minimum), the loss of the hours that are carried out takes the real content below it:
    # the next plan starts from the minimum, and not from a level that the model refuses
    plant = plant_of(price=evening_cheap_morning_dear(), initial_level=0.25, min_level=0.25, max_level=0.75, loss_rate=0.001)

    result = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    assert len(result.plans) == 2                                                          # both plans were made
    assert 108.0 < result.cases[ROLLING].cost_eur < 108.5                                  # a day alone cannot use its evening, and the loss of the held 10 kWh costs a little


# ---------------------------------------------------------------------------
# the forecast by weekday
# ---------------------------------------------------------------------------

def test_the_forecast_by_weekday_is_the_same_hour_of_the_same_weekday_of_the_week_before():
    actual = np.arange(400, dtype=float)

    assert forecast_values(actual, 200, 224, WEEKDAY) == list(actual[32:56])                       # 168 hours before
    assert forecast_values(actual, 168, 192, WEEKDAY) == list(actual[0:24])                        # a week of history is enough
    assert forecast_values(actual, 200, 400, WEEKDAY) == list(np.tile(actual[32:200], 2)[:200])    # a window of more than a week: the week again
    assert forecast_values(actual, 100, 124, WEEKDAY) == list(actual[76:100])                      # less than a week: the day before
    assert forecast_values(actual, 10, 20, WEEKDAY) == list(actual[10:20])                         # less than a day: the real values


def test_the_forecast_by_weekday_uses_nothing_from_the_hours_that_are_planned():
    actual = np.arange(500, dtype=float)

    for begin, end in ((168, 192), (200, 400), (300, 324)):
        assert max(forecast_values(actual, begin, end, WEEKDAY)) < begin


def test_a_load_that_repeats_every_week_is_forecast_exactly_by_weekday_and_not_by_the_day_before():
    hour = np.arange(21 * 24)
    week = np.where((hour // 24) % 7 < 5, 50.0, 10.0) + (hour % 24)                               # workdays 50, the weekend 10, plus the hour
    weekday_errors = [max(abs(np.array(forecast_values(week, begin, begin + 24, WEEKDAY)) - week[begin:begin + 24])) for begin in range(168, 480, 24)]
    day_errors = [max(abs(np.array(forecast_values(week, begin, begin + 24, PERSISTENCE)) - week[begin:begin + 24])) for begin in range(168, 480, 24)]

    assert max(weekday_errors) == 0.0
    assert max(day_errors) == 40.0 and sum(error > 0 for error in day_errors) == 4      # only the Saturdays and the Mondays: the Sunday is like the Saturday


def test_every_forecast_is_known_and_an_unknown_one_is_refused_whatever_the_hour():
    assert FORECASTS == (WEEKDAY, PERSISTENCE, PERFECT)
    for begin in (5, 30, 200):
        with pytest.raises(RollingError, match="unknown forecast: oracle"):
            forecast_values(np.arange(300, dtype=float), begin, begin + 10, "oracle")


def test_a_backtest_with_the_forecast_by_weekday_runs_and_says_which_forecast_it_used():
    hour = np.arange(10 * 24)
    sun = 60 * np.clip(np.sin(np.pi * (hour % 24 - 6) / 12), 0, None)
    plant = plant_of(hours=240, price=np.tile(evening_cheap_morning_dear(24), 10), pv=sun, feedin=0.04, demand=np.where((hour // 24) % 7 < 5, 30.0, 8.0))

    result = backtest(plant, window_hours=24, step_hours=24, forecast=WEEKDAY)

    assert result.forecast == WEEKDAY and len(result.plans) == 10
    assert result.cases[FORESIGHT].cost_eur <= result.cases[ROLLING].cost_eur + 1e-9


# ---------------------------------------------------------------------------
# the course of each hour
# ---------------------------------------------------------------------------

def test_every_case_keeps_the_cost_and_the_content_of_each_hour_and_they_add_up_to_the_totals():
    result = backtest(plant_of(price=evening_cheap_morning_dear(), initial_level=0.25, min_level=0.25, max_level=0.75), window_hours=48, step_hours=24,
                      forecast=PERFECT)

    for name in CASES:
        case = result.cases[name]
        assert len(case.hourly_cost) == 48 and len(case.level) == 48
        assert case.hourly_cost.sum() == pytest.approx(case.cost_eur) and case.level[-1] == pytest.approx(case.end_level)
    assert (result.cases[NO_STORAGE].level == 0.25).all() and (result.cases[RULE].level == 0.25).all()        # no surplus: the battery does nothing
    assert result.cases[ROLLING].level.min() >= 0.25 - 1e-9 and result.cases[ROLLING].level.max() <= 0.75 + 1e-9
    assert result.cases[ROLLING].level.max() == pytest.approx(0.75)                                         # and it uses the whole range
    assert list(result.index) == list(pd.date_range("2023-01-02", periods=48, freq="h"))


def test_the_cost_of_the_first_hours_is_the_price_times_the_demand_and_a_surplus_earns():
    sun = np.zeros(24)
    sun[10:12] = 30.0
    result = backtest(plant_of(hours=24, price=np.full(24, 0.30), pv=sun, feedin=0.05), window_hours=24, step_hours=24, forecast=PERFECT)

    no_storage = result.cases[NO_STORAGE].hourly_cost
    assert no_storage[0] == pytest.approx(10 * 0.30) and no_storage[10] == pytest.approx(-20 * 0.05)            # 10 kW at 0.30, a surplus of 20 kW at 0.05


# ---------------------------------------------------------------------------
# a battery that is not usable
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("change, code", [
    ({"capacity": 0.0}, "capacity"), ({"capacity": None}, "capacity"), ({"c_rate": 0.0}, "power"), ({"c_rate": None}, "power"),
    ({"efficiency_charge": 0.0}, "efficiency"), ({"efficiency_discharge": None}, "efficiency"), ({"efficiency_charge": 1.2}, "efficiency"),
])
def test_a_battery_without_a_size_a_power_or_an_efficiency_is_refused_with_its_reason(change, code):
    selected, tech, data, solver = inputs()
    tech["battery"].update(change)

    with pytest.raises(RollingError) as error:
        plant_from_inputs(selected, tech, data, solver)

    assert error.value.code == code


# ---------------------------------------------------------------------------
# the words of the errors
# ---------------------------------------------------------------------------

SAMPLES = {
    "series_missing": {"name": "demand", "series": "load"}, "series_length": {"name": "demand", "series": "load", "steps": 48},
    "unsupported": {"components": "heat_pump, chp"}, "needs_component": {"component": "grid"}, "fixed_size": {"component": "pv"},
    "hourly_only": {}, "needs_feedin": {}, "price_length": {"steps": 48}, "range": {}, "initial_outside": {}, "unknown_forecast": {"method": "oracle"},
    "plan_failed": {"start": "2023-01-02 00:00:00", "reason": "infeasible"}, "needs_battery": {}, "step": {}, "capacity": {}, "power": {},
    "efficiency": {},
}


@pytest.mark.parametrize("code", list(SAMPLES))
def test_every_error_has_a_sentence_in_both_languages_with_its_parameters_in_it(code):
    from backend.i18n import Translator

    error = RollingError(code, **SAMPLES[code])
    english, german = rolling_text(error, Translator("en")), rolling_text(error, Translator("de"))

    assert error.code == code and str(error) == english
    assert english and german and german != english and "{" not in english and "{" not in german and "rolling.error" not in german
    for value in SAMPLES[code].values():
        assert str(value) in english and str(value) in german


def test_an_error_survives_being_pickled_and_is_worded_in_german():
    import pickle

    from backend.i18n import Translator

    error = RollingError("series_length", name="demand", series="load", steps=48)
    again = pickle.loads(pickle.dumps(error))

    assert again.code == "series_length" and again.params == error.params and str(again) == str(error)
    assert rolling_text(again, Translator("de")) == "demand: die Zeitreihe 'load' muss für jede der 48 Stunden einen Wert haben"