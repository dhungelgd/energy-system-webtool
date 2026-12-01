"""Energy management by rolling planning, and its test on past data (a backtest).

An energy management does not plan once for a whole year. It plans the next hours with what it knows (prices that are known, forecasts of the
load and of the sun), carries out the first part of the plan with what really happens, and plans again. This module does that for the
electric plant of the tool: a demand, a grid with a price, a feed-in, PV or wind of a fixed size and a battery. The plan is made by the
optimization of the tool itself (the same model, the same solver), so the planning and the operation of a plant agree.

A backtest runs a past period four ways and says what each costs, so that the value of an energy management is a number that can be checked:

  no_storage  the plant without the battery
  rule        the battery as most of them work today: charged from a surplus of the sun, discharged when the plant needs energy
  rolling     the energy management: a plan every `step_hours` for the next `window_hours`, made with forecasts, carried out with the real values
  foresight   one plan for the whole period with the real values: the limit that no energy management can beat

The saving of `rolling` against `rule` is the saving of the management; against `no_storage` it would sell the battery's own value as the
management's. The cost of an hour is the energy from the grid times its price, less the energy fed in times the tariff.

Hourly steps only, and only what the electric plant needs: PV and wind, battery, grid and feed-in. A component with a fixed size is needed
(a plan cannot choose a size). Heat comes later. The forecasts of the load and of the sun are PERFECT (what really happens, for the limit and for
tests), PERSISTENCE (the day before again) and WEEKDAY (the same weekday of the week before). A backtest also keeps the cost and the content of the
battery of each hour for each case, for the charts. An error says what is wrong as a code and parameters (the sentence is in the catalogs of
backend/i18n under "rolling.error.<code>"; `rolling_text` words it in a language). No NiceGUI code in here, so any frontend can call it.
"""

import copy
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from oemof import solph

from backend.config_builder import build_config
from backend.findings import coded_text
from backend.i18n import ENGLISH
from backend.price_units import DEFAULT_PRICE_UNIT, price_series_in_eur_per_kwh
from backend.scenario_runner import run_scenario

SUPPORTED = ("demand", "grid", "grid_feedin", "pv", "wind", "battery")
NO_STORAGE, RULE, ROLLING, FORESIGHT = "no_storage", "rule", "rolling", "foresight"
CASES = (NO_STORAGE, RULE, ROLLING, FORESIGHT)
PERFECT, PERSISTENCE, WEEKDAY = "perfect", "persistence", "weekday"      # the forecasts: what really happens, the day before, the week before
FORECASTS = (WEEKDAY, PERSISTENCE, PERFECT)
STEPS_PER_DAY = 24
STEPS_PER_WEEK = 168
DEFAULT_LEVEL = 0.5                                              # the start level of a battery that has none given


class RollingError(ValueError):
    """The plant cannot be run by rolling planning (something it has is not supported yet), or a plan could not be made. `code` and `params`
    say why; the sentence for the user is in the catalogs under "rolling.error.<code>". `str(error)` is the English sentence."""

    def __init__(self, code, **params):
        self.code = code
        self.params = params
        super().__init__(coded_text("rolling.error", code, params, ENGLISH))

    def __reduce__(self):
        return (_error, (self.code, self.params))


def _error(code, params):
    return RollingError(code, **params)


def rolling_text(error, tr):
    """The sentence for a RollingError in the language of `tr`."""

    return coded_text("rolling.error", error.code, error.params, tr)


@dataclass(frozen=True)
class Storage:
    capacity_kwh: float
    power_kw: float
    efficiency_charge: float          # a share (0 to 1) of the energy that arrives in the storage
    efficiency_discharge: float       # a share (0 to 1) of the stored energy that comes out
    loss_rate: float                  # a share (0 to 1) of the content that is lost each hour
    initial_level: float              # a share (0 to 1) of the capacity at the start
    min_level: float = 0.0            # a share (0 to 1) of the capacity: the battery is not emptied below it
    max_level: float = 1.0            # a share (0 to 1) of the capacity: the battery is not filled above it


@dataclass(frozen=True)
class Plant:
    """The electric plant as numbers (kW for each hour) and the inputs of the engine that its plans are made from."""

    index: pd.DatetimeIndex
    demand: np.ndarray
    generation: np.ndarray            # PV and wind together
    price: np.ndarray                 # EUR/kWh from the grid, for each hour
    feedin: float                     # EUR/kWh for the energy that is fed in
    storage: object                   # a Storage, or None
    inputs: tuple = field(repr=False, compare=False, default=())          # (selected, tech_inputs, input_data, solver) of the engine
    series_keys: tuple = ()           # the keys of the input data that are profiles of the load or of the sun (they have a forecast)


@dataclass(frozen=True)
class CaseResult:
    name: str
    cost_eur: float
    import_kwh: float
    feedin_kwh: float
    discharge_kwh: float              # the energy that the battery gave to the plant
    end_level: float                  # a share of the capacity at the end
    hourly_cost: object = field(default=None, compare=False, repr=False)       # numpy array: the cost of each hour (EUR; negative: it earned)
    level: object = field(default=None, compare=False, repr=False)             # numpy array: the content of the battery after each hour, a share of the capacity


@dataclass(frozen=True)
class Backtest:
    cases: dict                       # name -> CaseResult
    steps: int
    window_hours: int
    step_hours: int
    forecast: str
    plans: list = field(default_factory=list, compare=False)       # the planned net power of the battery of each window (rolling)
    index: object = field(default=None, compare=False, repr=False)  # the time of each hour

    def saving(self, name, against):
        """The money that case `name` saves against case `against` (EUR; negative if it costs more)."""

        return self.cases[against].cost_eur - self.cases[name].cost_eur

    def rows(self):
        """The four cases in order, as dicts with the cost and the saving against the plant without the battery and against the rule."""

        return [dict(case=name, cost_eur=self.cases[name].cost_eur, saving_vs_no_storage=self.saving(name, NO_STORAGE),
                     saving_vs_rule=self.saving(name, RULE)) for name in CASES]


# ---------------------------------------------------------------------------
# the plant
# ---------------------------------------------------------------------------

def _profile(input_data, key, scale, steps, name):
    values = input_data.get(key)
    if values is None:
        raise RollingError("series_missing", name=name, series=key)
    array = np.asarray(values, dtype=float)
    if len(array) < steps or not np.isfinite(array[:steps]).all():
        raise RollingError("series_length", name=name, series=key, steps=steps)

    return array[:steps] * scale


def plant_from_inputs(selected, tech_inputs, input_data, solver):
    """The Plant of the four inputs of the engine (a scenario's `to_inputs()`), or a RollingError that says what is not supported."""

    unsupported = [key for key in selected if key not in SUPPORTED]
    if unsupported:
        raise RollingError("unsupported", components=", ".join(unsupported))
    for key in ("demand", "grid"):
        if key not in selected:
            raise RollingError("needs_component", component=key)
    for key in ("pv", "wind", "battery"):
        if key in selected and (tech_inputs.get(key, {}).get("mode") or "fixed") != "fixed":
            raise RollingError("fixed_size", component=key)

    index = pd.DatetimeIndex(input_data["timeindex"])
    steps = len(index)
    if steps > 1 and (index[1] - index[0]) != pd.Timedelta(hours=1):
        raise RollingError("hourly_only")

    demand_key = tech_inputs.get("demand", {}).get("profile_key", "electricity_demand")
    demand = _profile(input_data, demand_key, tech_inputs.get("demand", {}).get("scaling_factor") or 1.0, steps, "demand")
    keys, generation = [demand_key], np.zeros(steps)
    for key, default in (("pv", "pv"), ("wind", "wind")):
        if key in selected:
            profile_key = tech_inputs.get(key, {}).get("profile_key", default)
            generation = generation + _profile(input_data, profile_key, tech_inputs.get(key, {}).get("capacity") or 0.0, steps, key)
            keys.append(profile_key)
    if keys[1:] and "grid_feedin" not in selected:
        raise RollingError("needs_feedin")

    grid = tech_inputs.get("grid", {})
    if grid.get("price_mode", "constant") == "timeseries":
        price = np.asarray(price_series_in_eur_per_kwh(input_data.get("grid_price") or [], grid.get("price_unit", DEFAULT_PRICE_UNIT)), dtype=float)
        if len(price) < steps or not np.isfinite(price[:steps]).all():
            raise RollingError("price_length", steps=steps)
        price = price[:steps]
    else:
        price = np.full(steps, float(grid.get("variable_costs") or 0.0))

    storage = None
    if "battery" in selected:
        battery = tech_inputs["battery"]
        capacity = float(battery.get("capacity") or 0.0)
        power = capacity * float(battery.get("c_rate") or 0.0)
        if capacity <= 0:
            raise RollingError("capacity")
        if power <= 0:
            raise RollingError("power")
        efficiencies = [battery.get(key, 1.0) for key in ("efficiency_charge", "efficiency_discharge")]
        if any(value is None or not 0 < float(value) <= 1 for value in efficiencies):
            raise RollingError("efficiency")
        low = 0.0 if battery.get("min_level") is None else float(battery["min_level"])
        high = 1.0 if battery.get("max_level") is None else float(battery["max_level"])
        if low >= high:
            raise RollingError("range")
        level = battery.get("initial_level")
        if level is None:
            level = min(max(DEFAULT_LEVEL, low), high)                  # half full, or the nearest level that the range allows
        elif not low <= float(level) <= high:
            raise RollingError("initial_outside")
        storage = Storage(
            capacity_kwh=capacity, power_kw=power, efficiency_charge=float(efficiencies[0]), efficiency_discharge=float(efficiencies[1]),
            loss_rate=float(battery.get("loss_rate") or 0.0), initial_level=float(level), min_level=low, max_level=high)

    return Plant(index=index, demand=demand, generation=generation, price=price,
                 feedin=float((tech_inputs.get("grid_feedin", {}) or {}).get("feedin_tariff") or 0.0), storage=storage,
                 inputs=(list(selected), copy.deepcopy(tech_inputs), dict(input_data), solver), series_keys=tuple(keys))


# ---------------------------------------------------------------------------
# carrying out a plan with what really happens
# ---------------------------------------------------------------------------

def _store(storage, content, power):
    """One hour of the battery: the power that it can really give (positive) or take (negative) when asked for `power`, and the content after.
    The loss of the hour comes first, as in the model of the storage. The battery is not emptied below its minimum level and not filled above
    its maximum level (the loss itself can take it a little below the minimum: that is what a real battery does)."""

    available = content * (1.0 - storage.loss_rate)
    low, high = storage.min_level * storage.capacity_kwh, storage.max_level * storage.capacity_kwh
    if power > 0:
        power = min(power, storage.power_kw, max(available - low, 0.0) * storage.efficiency_discharge)

        return power, available - power / storage.efficiency_discharge
    if power < 0:
        power = max(power, -storage.power_kw, -max(high - available, 0.0) / storage.efficiency_charge)

        return power, available - power * storage.efficiency_charge

    return 0.0, available


def _carry_out(plant, begin, end, content, setpoints, trace=None):
    """The hours `begin` to `end` with the real values. `setpoints` is the planned net power of the battery for each hour (positive: it
    gives), or None for no battery. The grid takes what the battery cannot. Returns (cost, import_kwh, feedin_kwh, discharge_kwh, content).
    With a list as `trace`, the cost of each hour and the content after it are appended to it, as (cost, content) pairs."""

    cost = imported = fed = given = 0.0
    for hour in range(begin, end):
        power = 0.0
        if plant.storage is not None and setpoints is not None:
            power, content = _store(plant.storage, content, float(setpoints[hour - begin]))
            given += max(power, 0.0)
        grid = plant.demand[hour] - plant.generation[hour] - power
        if grid > 0:
            hour_cost, imported = grid * plant.price[hour], imported + grid
        else:
            hour_cost, fed = grid * plant.feedin, fed - grid                             # grid is negative: the revenue lowers the cost
        cost += hour_cost
        if trace is not None:
            trace.append((hour_cost, content))

    return cost, imported, fed, given, content


def _rule_setpoints(plant, begin, end, content):
    """What a battery with the usual rule does: charge from a surplus, discharge into a deficit. Returns (setpoints, content at the end)."""

    setpoints = []
    for hour in range(begin, end):
        need = plant.demand[hour] - plant.generation[hour]
        power, content = _store(plant.storage, content, need)
        setpoints.append(power)

    return setpoints, content


# ---------------------------------------------------------------------------
# planning
# ---------------------------------------------------------------------------

def forecast_values(actual, begin, end, method):
    """What is known at hour `begin` about the hours `begin` to `end` of a profile (only values before `begin` are used):

    PERFECT      what really happens
    PERSISTENCE  the day before, again and again
    WEEKDAY      the week before, again and again: each hour is the same hour of the same weekday of the week before. With less than a
                 week of history it is PERSISTENCE, and with less than a day of history the real values (there is nothing to go by)
    """

    if method not in FORECASTS:
        raise RollingError("unknown_forecast", method=method)
    if method == PERFECT:
        return list(actual[begin:end])
    if method == WEEKDAY and begin >= STEPS_PER_WEEK:
        week = np.asarray(actual[begin - STEPS_PER_WEEK:begin], dtype=float)

        return list(np.tile(week, math.ceil((end - begin) / STEPS_PER_WEEK))[: end - begin])
    if begin < STEPS_PER_DAY:
        return list(actual[begin:end])
    day = np.asarray(actual[begin - STEPS_PER_DAY:begin], dtype=float)

    return list(np.tile(day, math.ceil((end - begin) / STEPS_PER_DAY))[: end - begin])


def _plan(plant, begin, end, level, method):
    """The plan for the hours `begin` to `end` by the model of the tool: the net power of the battery for each hour (positive: it gives)."""

    selected, tech_inputs, input_data, solver = plant.inputs
    tech = copy.deepcopy(tech_inputs)
    tech["battery"]["initial_level"] = min(max(level, plant.storage.min_level), plant.storage.max_level)      # the loss can leave it below the range
    data = {"timeindex": input_data["timeindex"][begin:end]}
    for key, values in input_data.items():
        if key != "timeindex":
            data[key] = forecast_values(values, begin, end, method) if key in plant.series_keys else list(values[begin:end])
    try:
        config = build_config(selected, tech, data, solver)
        _, results, _, _ = run_scenario(config, data, selected)
    except (ValueError, RuntimeError) as error:
        raise RollingError("plan_failed", start=str(plant.index[begin]), reason=str(error)) from error
    flows = solph.views.node(results, "battery")["sequences"]
    gives = next(column for column in flows if column[1] == "flow" and column[0][0] == "battery")
    takes = next(column for column in flows if column[1] == "flow" and column[0][1] == "battery")

    return (flows[gives].to_numpy()[: end - begin] - flows[takes].to_numpy()[: end - begin])


def backtest(plant, window_hours=24, step_hours=24, forecast=PERSISTENCE, progress=None):
    """Run the plant over its whole period the four ways (see the top of this module) and return a Backtest.

    window_hours  how far ahead each plan looks (the battery ends a window at the level where it began it)
    step_hours    how much of each plan is carried out before the next plan is made (at most the window)
    forecast      PERFECT, PERSISTENCE or WEEKDAY for the profiles of the load and of the sun (the prices are known)
    progress      called as progress(done, total) after each plan
    """

    if plant.storage is None:
        raise RollingError("needs_battery")
    if not 1 <= step_hours <= window_hours:
        raise RollingError("step")
    steps = len(plant.index)
    storage, level = plant.storage, plant.storage.initial_level
    content = level * storage.capacity_kwh

    def result(name, parts, trace):
        cost, imported, fed, given, end_content = parts
        costs = np.array([hour_cost for hour_cost, _ in trace])
        levels = np.array([after / storage.capacity_kwh for _, after in trace])

        return CaseResult(name, float(cost), float(imported), float(fed), float(given), float(end_content / storage.capacity_kwh),
                          hourly_cost=costs, level=levels)

    trace = []
    cases = {NO_STORAGE: result(NO_STORAGE, _carry_out(plant, 0, steps, content, None, trace), trace)}
    rule, _ = _rule_setpoints(plant, 0, steps, content)
    trace = []
    cases[RULE] = result(RULE, _carry_out(plant, 0, steps, content, rule, trace), trace)

    totals, plans, begin, trace = np.zeros(4), [], 0, []
    windows = math.ceil(steps / step_hours)
    for number in range(windows):
        end = min(begin + window_hours, steps)
        planned = _plan(plant, begin, end, content / storage.capacity_kwh, forecast)
        until = min(begin + step_hours, steps)
        cost, imported, fed, given, content = _carry_out(plant, begin, until, content, planned[: until - begin], trace)
        totals += (cost, imported, fed, given)
        plans.append(planned)
        begin = until
        if progress is not None:
            progress(number + 1, windows)
    cases[ROLLING] = result(ROLLING, (*totals, content), trace)

    whole = _plan(plant, 0, steps, level, PERFECT)
    trace = []
    cases[FORESIGHT] = result(FORESIGHT, _carry_out(plant, 0, steps, level * storage.capacity_kwh, whole, trace), trace)

    return Backtest(cases=cases, steps=steps, window_hours=window_hours, step_hours=step_hours, forecast=forecast, plans=plans, index=plant.index)