"""A backtest of an energy management on made-up data: 14 days of a plant with PV, a battery and dynamic prices.

Run it from the project folder:  python examples/em_backtest_demo.py

The data are invented to show how the backtest works. The numbers are NOT a saving that a real plant would have.
"""

import numpy as np
import pandas as pd

from backend.input_schema import SolverConfig
from backend.rolling_horizon import PERSISTENCE, backtest, plant_from_inputs

DAYS = 14
index = pd.date_range("2023-06-05", periods=24 * DAYS, freq="h")
rng = np.random.default_rng(3)
hour, day = index.hour.to_numpy(), np.arange(len(index)) // 24

demand = 30 + np.where((index.dayofweek < 5) & (hour >= 8) & (hour < 17), 30.0, 0.0) + rng.normal(0, 2, len(index))            # kW
sun = np.clip(np.sin(np.pi * (hour - 6) / 12), 0, None) ** 1.3 * rng.uniform(0.2, 1.0, DAYS)[day]                           # per kWp
spot = np.select([hour < 6, hour < 10, hour < 15, hour < 20], [0.08, 0.16, 0.05, 0.20], 0.12) + rng.uniform(-0.04, 0.04, DAYS)[day]

selected = ["demand", "grid", "grid_feedin", "pv", "battery"]
tech = {
    "demand": {"scaling_factor": 1.0},
    "grid": {"price_mode": "timeseries", "price_unit": "€/kWh"},                    # the price of the grid in EUR/kWh: the spot price and 0.14 of fees
    "grid_feedin": {"feedin_tariff": 0.07},
    "pv": {"mode": "fixed", "capacity": 80.0},                                      # 80 kWp
    "battery": {"mode": "fixed", "capacity": 200.0, "c_rate": 0.5, "efficiency_charge": 0.95, "efficiency_discharge": 0.95,
                "loss_rate": 0.0, "initial_level": 0.5},
}
data = {"timeindex": index, "electricity_demand": list(demand), "grid_price": list(spot + 0.14), "pv": list(sun)}

plant = plant_from_inputs(selected, tech, data, SolverConfig())
result = backtest(plant, window_hours=24, step_hours=24, forecast=PERSISTENCE,
                  progress=lambda done, total: print(f"  plan {done} of {total}", end="\r"))

names = {"no_storage": "no battery", "rule": "battery with the rule", "rolling": "energy management (rolling plan)", "foresight": "limit (perfect foresight)"}
print(f"{DAYS} days, plan of 24 hours every 24 hours, forecast: the day before\n")
print(f"{'case':36s} {'cost EUR':>10s} {'saving vs no battery':>22s} {'saving vs rule':>16s}")
for row in result.rows():
    print(f"{names[row['case']]:36s} {row['cost_eur']:10.2f} {row['saving_vs_no_storage']:22.2f} {row['saving_vs_rule']:16.2f}")