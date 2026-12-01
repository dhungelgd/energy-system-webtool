"""The state of the energy management area: the plant that is read from the scenario, the settings of the test, and its result.

The test itself (the rolling planning and the backtest) is in backend/rolling_horizon; this file holds what the page needs between two
drawings of it. No NiceGUI code in here, so it is easy to test.
"""

import math

from backend import service_v2
from backend.rolling_horizon import WEEKDAY, RollingError, backtest, plant_from_inputs
from backend.scenario_convert import scenario_to_v1

DEFAULT_SETTINGS = {"forecast": WEEKDAY, "window_hours": 24, "step_hours": 24}
MIN_HOURS, MAX_HOURS = 1, 168                  # a plan looks ahead one hour to one week


def plant_signature(plant):
    """What makes two plants the same for a test: the same period, the same sums of the series, the same prices and the same battery."""

    return (len(plant.index), str(plant.index[0]), round(float(plant.demand.sum()), 6), round(float(plant.generation.sum()), 6),
            round(float(plant.price.sum()), 9), plant.feedin, plant.storage)


class EMSession:
    """The plant of the scenario, the settings, and the result of the last test."""

    def __init__(self):
        self.settings = dict(DEFAULT_SETTINGS)
        self.source = "draft"                   # which scenario is tested if there are two: "draft" (being built) or "file" (opened)
        self.plant = None                      # the Plant that was read from the scenario, or None
        self.findings = []                     # the errors of the check of the scenario that stop it (Findings)
        self.error = None                      # a RollingError: the plant of the scenario cannot be tested
        self.run_error = None                  # a RollingError of the last test: a plan could not be made
        self.result = None                     # the Backtest of the last test
        self.result_plant = None               # the signature of the plant that the result is for
        self.result_settings = None            # the settings that the result is for
        self.failed = False                    # the last test stopped with an error that nobody expected
        self.done = 0                          # plans that are made
        self.total = 0                         # plans that are needed

    def prepare(self, scenario):
        """Read the plant from a ScenarioV2. True if there is a plant; else `findings` holds what stops the scenario, or `error` why this
        plant cannot be tested."""

        self.plant, self.error, self.findings = None, None, []
        self.findings = [finding for finding in service_v2.check(scenario) if finding.level == "error"]
        if self.findings:
            return False
        selected, tech_inputs, input_data, solver = scenario_to_v1(scenario).to_inputs()
        try:
            plant = plant_from_inputs(selected, tech_inputs, input_data, solver)
            if plant.storage is None:
                raise RollingError("needs_battery")
            self.plant = plant
        except RollingError as error:
            self.error = error

        return self.plant is not None

    def settings_error(self):
        """A RollingError for settings that cannot be run (the step is not between 1 hour and the window), else None."""

        window, step = self.settings["window_hours"], self.settings["step_hours"]
        if window is None or step is None or not (MIN_HOURS <= step <= window <= MAX_HOURS):
            return RollingError("step")

        return None

    def run(self):
        """Test the plant with the settings (this takes a while for a year: call it in a thread). A plan that cannot be made raises a
        RollingError (the caller keeps it in `run_error`)."""

        self.failed, self.run_error = False, None
        window, step = int(self.settings["window_hours"]), int(self.settings["step_hours"])
        self.done, self.total = 0, math.ceil(len(self.plant.index) / step)
        self.result = None

        def progress(done, total):
            self.done, self.total = done, total

        self.result = backtest(self.plant, window_hours=window, step_hours=step, forecast=self.settings["forecast"], progress=progress)
        self.result_plant, self.result_settings = plant_signature(self.plant), dict(self.settings)

    @property
    def running_limit(self):
        """True while the last plan is made and the limit (one plan for the whole period) is calculated."""

        return self.total > 0 and self.done >= self.total

    def is_stale(self):
        """True if there is a result, but the scenario has changed since (another plant)."""

        return self.result is not None and self.plant is not None and self.result_plant != plant_signature(self.plant)