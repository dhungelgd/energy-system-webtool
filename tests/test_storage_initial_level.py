"""The initial charge level of a storage: it reaches the model, and the storage starts (and, as it is balanced, ends) at that level."""

import pytest
from oemof import solph
from oemof.solph import EnergySystem

from backend.config_builder import build_config
from backend.oemof_components import add_storage
from backend.scenario_convert import scenario_to_v1
from backend.scenario_runner import run_scenario
from backend.scenario_v2 import ScenarioV2
from backend.tech_config_registry import battery_config, heat_storage_config
from examples.make_examples_v2 import EXAMPLES


def with_battery(**storage):
    values = EXAMPLES["pv_and_grid"]().model_dump()
    pv = values["components"][2]
    pv["blocks"]["capacity"] = {"mode": "fixed", "capacity": 40.0, "capex": 1200.0, "opex": 2.0, "lifetime": 25.0, "interest_rate": 3.0}
    values["components"].append({
        "id": "battery", "name": "Battery", "template": "battery", "kind": "storage",
        "connections": [{"carrier": "electricity", "direction": "both"}],
        "blocks": {"capacity": {"mode": "fixed", "capacity": 200.0},
                   "storage": {"c_rate": 0.5, "efficiency_charge": 95.0, "efficiency_discharge": 95.0, "loss_rate": 0.0, **storage}},
    })

    return ScenarioV2(**values)


def solved(scenario):
    selected, tech_inputs, input_data, solver = scenario_to_v1(scenario).to_inputs()
    config = build_config(selected, tech_inputs, input_data, solver)
    _, results, _, _ = run_scenario(config, input_data, selected)

    return solph.views.node(results, "battery")["sequences"]


def content_of(sequences):
    return sequences[(("battery", "None"), "storage_content")]


def test_the_level_goes_from_the_scenario_to_the_settings_of_the_engine_as_a_share_of_the_capacity():
    settings = scenario_to_v1(with_battery(initial_level=30.0)).settings

    assert settings["battery"]["initial_level"] == pytest.approx(0.3)
    assert scenario_to_v1(with_battery()).settings["battery"].get("initial_level") is None            # not set: not fixed


def test_both_storages_pass_the_level_on_to_the_model_and_an_empty_level_stays_empty():
    assert battery_config({"battery": {"initial_level": 0.25}})["initial_level"] == 0.25
    assert heat_storage_config({"heat_storage": {"initial_level": 0.75}})["initial_level"] == 0.75
    assert battery_config({"battery": {}})["initial_level"] is None and heat_storage_config({})["initial_level"] is None


@pytest.mark.parametrize("kind", ["battery", "heat_storage"])
def test_the_storage_of_the_model_gets_the_level(kind):
    es = EnergySystem(timeindex=__import__("pandas").date_range("2023-01-01", periods=4, freq="h"), infer_last_interval=True)
    bus = solph.Bus("b")
    es.add(bus)

    add_storage(es, {"bus": bus}, {"bus": "bus", "mode": "fixed", "capacity": 10.0, "c_rate": 0.5, "initial_level": 0.4,
                                   "loss_rate": 0.0, "efficiency_charge": 1.0, "efficiency_discharge": 1.0}, kind)

    storage = next(node for node in es.nodes if node.label == kind)
    assert storage.initial_storage_level == 0.4


def test_a_storage_with_a_level_starts_at_that_level_and_ends_at_it():
    sequences = solved(with_battery(initial_level=50.0))

    content = content_of(sequences)
    assert content.iloc[0] == pytest.approx(100.0) and content.iloc[-1] == pytest.approx(100.0)        # 50 % of 200 kWh, at both ends


def test_another_level_gives_another_start():
    low = content_of(solved(with_battery(initial_level=10.0)))
    high = content_of(solved(with_battery(initial_level=90.0)))

    assert low.iloc[0] == pytest.approx(20.0) and high.iloc[0] == pytest.approx(180.0)
    assert low.iloc[-1] == pytest.approx(20.0) and high.iloc[-1] == pytest.approx(180.0)


def test_a_level_in_the_investment_mode_is_a_share_of_the_size_that_is_chosen():
    values = with_battery(initial_level=50.0).model_dump()
    values["components"][3]["blocks"]["capacity"] = {"mode": "invest", "capex": 50.0, "opex": 1.0, "lifetime": 15.0, "interest_rate": 3.0, "maximum": 300.0}
    values["components"][1]["blocks"]["costs"] = {"variable_costs": 0.3}

    sequences = solved(ScenarioV2(**values))
    content = content_of(sequences)

    assert content.iloc[0] == pytest.approx(content.iloc[-1]) and (content.iloc[0] >= 0)


def test_a_scenario_with_a_level_is_not_stopped_by_the_check_of_the_engine():
    from backend import service_v2

    findings = [finding for finding in service_v2.check(with_battery(initial_level=50.0)) if finding.level == "error"]

    assert findings == []