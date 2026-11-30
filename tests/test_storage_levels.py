"""The usable range of a storage (its minimum and maximum charge level): it goes from the scenario to the model, and the storage never
leaves it."""

import numpy as np
import pandas as pd
import pytest
from oemof import solph
from oemof.solph import EnergySystem

from backend.oemof_components import add_storage
from backend.scenario_convert import scenario_to_v1
from backend.solving import solve
from backend.tech_config_registry import battery_config, heat_storage_config
from tests.test_storage_initial_level import with_battery

CONTENT = (("battery", "None"), "storage_content")


def test_the_range_goes_from_the_scenario_to_the_settings_of_the_engine_as_shares_of_the_capacity():
    settings = scenario_to_v1(with_battery(min_level=20.0, max_level=90.0, initial_level=50.0)).settings["battery"]

    assert (settings["min_level"], settings["max_level"], settings["initial_level"]) == pytest.approx((0.2, 0.9, 0.5))


def test_both_storages_pass_the_range_on_to_the_model_and_a_limit_that_is_not_given_stays_empty():
    assert battery_config({"battery": {"min_level": 0.2, "max_level": 0.9}})["min_level"] == 0.2
    assert battery_config({"battery": {"min_level": 0.2, "max_level": 0.9}})["max_level"] == 0.9
    assert heat_storage_config({"heat_storage": {"min_level": 0.1, "max_level": 0.7}})["min_level"] == 0.1
    assert heat_storage_config({"heat_storage": {"min_level": 0.1, "max_level": 0.7}})["max_level"] == 0.7
    assert battery_config({"battery": {}})["min_level"] is None and battery_config({"battery": {}})["max_level"] is None
    assert heat_storage_config({})["min_level"] is None and heat_storage_config({})["max_level"] is None


@pytest.mark.parametrize("kind", ["battery", "heat_storage"])
def test_the_storage_of_the_model_gets_the_range_and_without_one_it_has_the_whole_capacity(kind):
    def storage_of(**levels):
        es = EnergySystem(timeindex=pd.date_range("2023-01-01", periods=4, freq="h"), infer_last_interval=True)
        bus = solph.Bus("b")
        es.add(bus)
        add_storage(es, {"bus": bus}, {"bus": "bus", "mode": "fixed", "capacity": 10.0, "c_rate": 0.5, "loss_rate": 0.0,
                                       "efficiency_charge": 1.0, "efficiency_discharge": 1.0, **levels}, kind)

        return next(node for node in es.nodes if node.label == kind)

    ranged, whole = storage_of(min_level=0.2, max_level=0.9), storage_of()

    assert (ranged.min_storage_level[0], ranged.max_storage_level[0]) == (0.2, 0.9)
    assert (whole.min_storage_level[0], whole.max_storage_level[0]) == (0, 1)
    assert storage_of(min_level=0.3).max_storage_level[0] == 1 and storage_of(max_level=0.6).min_storage_level[0] == 0      # one limit alone


def solved_storage(hours=48, **settings):
    """A storage of 200 kWh that can charge and discharge in one hour, next to a load of 60 kW and a grid that is dear from 0:00 to 6:00 (0.40),
    cheap from 20:00 to 24:00 (0.05) and 0.20 otherwise: it is worth filling it every evening and emptying it every morning."""

    index = pd.date_range("2023-01-02", periods=hours, freq="h")
    hour = np.arange(hours) % 24
    price = np.where(hour < 6, 0.40, np.where(hour >= 20, 0.05, 0.20))
    es = EnergySystem(timeindex=index, infer_last_interval=True)
    bus = solph.Bus("el")
    es.add(bus)
    es.add(solph.components.Source("grid", outputs={bus: solph.Flow(variable_costs=list(price))}))
    es.add(solph.components.Sink("demand", inputs={bus: solph.Flow(fix=[1.0] * hours, nominal_capacity=60.0)}))
    base = {"bus": "el", "mode": "fixed", "capacity": 200.0, "c_rate": 1.0, "loss_rate": 0.0, "efficiency_charge": 1.0, "efficiency_discharge": 1.0}
    add_storage(es, {"el": bus}, {**base, **settings}, "battery")
    model = solph.Model(es)
    solve(model)
    node = solph.views.node(solph.processing.results(model), "battery")

    return node["sequences"][CONTENT], node


def test_a_storage_without_a_range_uses_its_whole_capacity():
    content, _ = solved_storage(initial_level=0.5)

    assert content.max() == pytest.approx(200.0) and content.min() == pytest.approx(0.0)


def test_a_storage_uses_its_whole_range_and_never_goes_beyond_it():
    content, _ = solved_storage(min_level=0.2, max_level=0.6, initial_level=0.4)

    assert content.max() == pytest.approx(120.0) and content.min() == pytest.approx(40.0)              # 60 % and 20 % of 200 kWh
    assert content.iloc[0] == pytest.approx(80.0) and content.iloc[-1] == pytest.approx(80.0)


def test_one_limit_alone_is_enough():
    only_minimum, _ = solved_storage(min_level=0.25, initial_level=0.5)
    only_maximum, _ = solved_storage(max_level=0.5, initial_level=0.25)

    assert only_minimum.min() == pytest.approx(50.0) and only_minimum.max() == pytest.approx(200.0)
    assert only_maximum.max() == pytest.approx(100.0) and only_maximum.min() == pytest.approx(0.0)


def test_the_range_is_a_share_of_the_size_that_the_optimization_chooses():
    invest = {"mode": "invest", "capex": 1.0, "opex": 0.0, "lifetime": 10.0, "interest_rate": 3.0, "maximum": 300.0}
    content, node = solved_storage(**invest, min_level=0.2, max_level=0.6)
    size = float(node["scalars"][(("battery", "None"), "invest")])

    assert size > 0 and content.max() == pytest.approx(0.6 * size, rel=1e-6) and content.min() == pytest.approx(0.2 * size, rel=1e-6)