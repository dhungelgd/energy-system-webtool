"""One file for the whole session: the file of the load profile page is also the file of the optimization."""

import pandas as pd
import pytest

from backend.timeseries_import import ImportOptions
from frontend_nicegui.draft import ScenarioDraft
from frontend_nicegui.profile_session import ProfileSession
from frontend_nicegui.series_bulk import BulkSession
from frontend_nicegui.shared_file import bulk_from_profile, is_the_file_of
from tests.test_load_profile import kw, render, starts, workbook_of_sheets


def several_columns(unit="kwh", step="60min"):
    lines = [f"time,temperatur_aussen_c,strom_niedrig_{unit},strom_hoch_{unit}"]
    lines += [f"2026-01-0{day} {hour:02d}:00,1.5,0.3,{0.8 + hour / 100}" for day in (1, 2, 3) for hour in range(24)]

    return ("\n".join(lines) + "\n").encode()


def ready(content, name="a.csv", **choices):
    session = ProfileSession(content, name)
    if choices:
        session.decide(**choices)
    session.read()

    return session


def test_the_file_of_the_optimization_is_the_same_bytes_and_name_as_the_file_of_the_load_profile_page():
    profile = ready(several_columns(), "zeitreihen.csv", value_column="strom_hoch_kwh")

    bulk = bulk_from_profile(profile)

    assert isinstance(bulk, BulkSession) and bulk.filename == "zeitreihen.csv" and bulk.master.content is profile.content
    assert bulk.readable and bulk.columns() == ["temperatur_aussen_c", "strom_niedrig_kwh", "strom_hoch_kwh"]
    assert is_the_file_of(bulk, profile)


def test_the_column_that_was_analysed_is_the_preferred_demand_and_its_unit_gives_the_answer_for_the_hours():
    energy = bulk_from_profile(ready(several_columns("kwh"), value_column="strom_hoch_kwh"))
    power = bulk_from_profile(ready(several_columns("kw"), value_column="strom_hoch_kw"))

    assert energy.preferred == {"demand": "strom_hoch_kwh"} and energy.master.aggregate == "sum"       # kWh in each step: the sum
    assert power.preferred == {"demand": "strom_hoch_kw"} and power.master.aggregate == "mean"          # kW: the mean


def test_a_profile_that_is_not_ready_gives_the_file_without_a_preferred_column_and_without_an_answer_for_the_hours():
    profile = ProfileSession(several_columns(), "a.csv")
    profile.read()
    assert not profile.ready

    bulk = bulk_from_profile(profile)

    assert bulk.readable and bulk.preferred == {} and bulk.master.aggregate is None


def test_a_column_of_shares_has_a_preferred_demand_but_no_answer_for_the_hours():
    lines = ["time,anteil"] + [f"2026-01-0{day} {hour:02d}:00,{1 / 72}" for day in (1, 2, 3) for hour in range(24)]
    profile = ready(("\n".join(lines) + "\n").encode(), energy_kwh=7200.0)

    bulk = bulk_from_profile(profile)

    assert profile.ready and profile.profile.unit == "share"
    assert bulk.preferred == {"demand": "anteil"} and bulk.master.aggregate is None


def test_the_sheet_and_the_settings_of_the_import_come_with_the_file_and_the_lines_stay():
    content = workbook_of_sheets()
    profile = ProfileSession(content, "jahre.xlsx")
    profile.file.change(sheet="2022", first_data_line=12)
    profile.layout_changed()
    profile.read()

    bulk = bulk_from_profile(profile)

    assert bulk.master.table.used.sheet == "2022" and bulk.master.options.sheet == "2022"
    assert bulk.master.options.first_data_line == 12 and len(bulk.master.table.df) == 182           # the lines were not detected again
    assert bulk.period().start.isoformat() == "2022-02-05T02:30:00"


def test_with_everything_automatic_the_optimization_reads_the_file_with_everything_automatic():
    profile = ready(several_columns())

    bulk = bulk_from_profile(profile)

    assert bulk.master.options == ImportOptions() and profile.file.options == ImportOptions()


def test_the_file_of_another_session_or_none_is_not_the_file_of_the_profile():
    profile = ready(several_columns())
    other = bulk_from_profile(ready(several_columns()))

    assert not is_the_file_of(other, profile) and not is_the_file_of(None, profile) and not is_the_file_of(other, None)


def test_a_quarter_hour_file_in_energy_units_gives_the_sum_of_the_hours_and_the_energy_of_the_profile_is_the_sum_of_its_values():
    index = starts("2024-02-05 00:00", "2024-02-06 23:45")
    values = kw(index)
    profile = ready(render(index, values, header="Zeitstempel;Verbrauch kWh").encode(), "viertel.csv")

    bulk = bulk_from_profile(profile)

    assert profile.ready and profile.profile.unit == "kWh" and bulk.master.aggregate == "sum"
    assert profile.profile.energy_kwh() == pytest.approx(values.sum())


def test_the_same_name_or_the_same_bytes_are_not_the_same_file_only_the_very_file_of_the_session_is():
    content = several_columns()
    profile = ready(content, "zeitreihen.csv")
    same_name = BulkSession(several_columns("kw"), "zeitreihen.csv")                  # another file with the same name
    same_bytes = BulkSession(bytes(bytearray(content)), "anders.csv")                  # the same bytes, uploaded again

    assert not is_the_file_of(same_name, profile) and not is_the_file_of(same_bytes, profile)
    assert is_the_file_of(bulk_from_profile(profile), profile)


# ---------------------------------------------------------------------------
# a file with the date and the time of day in two columns (as the grid operators write it)
# ---------------------------------------------------------------------------

def two_column_file(header="Wirkleistung kW", value=lambda t: 20 + t.hour + 0.5):
    index = pd.date_range("2024-02-05 00:00", "2024-02-06 23:45", freq="15min")
    lines = [f"Datum;Uhrzeit;{header}"] + [f"{t:%d.%m.%Y};{t:%H:%M};{str(value(t)).replace('.', ',')}" for t in index]

    return ("\n".join(lines) + "\n").encode(), index


def absolute_demand_draft():
    draft = ScenarioDraft(steps=48)
    draft.set("demand", True)
    draft.component("demand").blocks["demand"]["profile_type"] = "absolute"

    return draft


def test_a_file_with_the_date_and_the_time_of_day_in_two_columns_is_read_in_the_same_way_by_both_pages():
    content, index = two_column_file()
    profile = ready(content, "netz.csv")

    bulk = bulk_from_profile(profile)

    assert profile.ready and profile.profile.step_minutes == 15 and profile.profile.rows == len(index)
    assert bulk.readable and bulk.master.table.time.step_minutes == 15 and bulk.columns() == ["Wirkleistung kW"]
    assert bulk.period().start == pd.Timestamp("2024-02-05 00:00").to_pydatetime() and bulk.period().hours == 48


def test_the_hourly_demand_of_the_optimization_from_a_power_in_kw_has_the_energy_of_the_profile():
    content, _ = two_column_file()
    profile = ready(content, "netz.csv")
    bulk, draft = bulk_from_profile(profile), absolute_demand_draft()
    components = BulkSession.components_with_series(draft)
    bulk.update(components)

    data, problem = bulk.results(components, draft.start)["demand"]

    assert problem is None and bulk.master.aggregate == "mean" and len(data.values) == 48
    assert sum(data.values) == pytest.approx(profile.profile.energy_kwh())                # the mean of the hours, in kW: kWh per hour


def test_the_hourly_demand_of_the_optimization_from_energy_in_kwh_per_step_has_the_energy_of_the_profile():
    content, _ = two_column_file("Verbrauch kWh", value=lambda t: 2 + t.hour / 10)
    profile = ready(content, "netz.csv")
    bulk, draft = bulk_from_profile(profile), absolute_demand_draft()
    components = BulkSession.components_with_series(draft)
    bulk.update(components)

    data, problem = bulk.results(components, draft.start)["demand"]

    assert problem is None and profile.profile.unit == "kWh" and bulk.master.aggregate == "sum" and len(data.values) == 48
    assert sum(data.values) == pytest.approx(profile.profile.energy_kwh())                # the sum of the quarter-hours of each hour


def test_a_file_whose_dates_repeat_and_have_no_time_of_day_gives_no_division_by_zero_but_a_warning_and_rows_as_hours():
    lines = ["Datum;Last"] + [f"05.02.2024;{value},5" for value in range(10)]
    bulk = BulkSession(("\n".join(lines) + "\n").encode(), "datum.csv")
    draft = ScenarioDraft(steps=10)
    draft.set("demand", True)
    components = BulkSession.components_with_series(draft)
    bulk.update(components)

    results = bulk.results(components, draft.start)

    assert bulk.master.table.time is None and bulk.master.table.messages[0].code == "time_unusable"
    assert results["demand"][1] is None and len(results["demand"][0].values) == 10                 # the rows are taken as hours


# ---------------------------------------------------------------------------
# a demand from a measured load profile holds kW
# ---------------------------------------------------------------------------

def a_draft_with_a_demand(profile_type=None):
    draft = ScenarioDraft(steps=48)
    draft.set("demand", True)
    if profile_type:
        draft.component("demand").blocks["demand"]["profile_type"] = profile_type

    return draft


def take_over(content, column=None, choose=None, draft=None, name="netz.csv", **choices):
    """The file of the load profile page taken over by the card into a draft that has a demand."""

    profile = ready(content, name, **({"value_column": column} if column else {}), **choices)
    bulk = bulk_from_profile(profile)
    draft = draft or a_draft_with_a_demand()
    components = BulkSession.components_with_series(draft)
    bulk.update(components)
    if choose is not None:
        bulk.choose("demand", choose)
        bulk.update(components)

    return profile, bulk, draft, bulk.apply(draft, components)


def demand_type(draft):
    return draft.component("demand").blocks["demand"].get("profile_type", "annual_share")


def test_a_demand_from_a_power_or_an_energy_is_measured_and_one_from_shares_or_from_nothing_is_not():
    power = bulk_from_profile(ready(several_columns("kw"), value_column="strom_hoch_kw"))
    energy = bulk_from_profile(ready(several_columns("kwh"), value_column="strom_hoch_kwh"))
    lines = ["time,anteil"] + [f"2026-01-0{day} {hour:02d}:00,{1 / 72}" for day in (1, 2, 3) for hour in range(24)]
    shares = bulk_from_profile(ready(("\n".join(lines) + "\n").encode(), energy_kwh=7200.0))
    unsure = ProfileSession(several_columns(), "a.csv")
    unsure.read()

    assert power.measured == {"demand"} and energy.measured == {"demand"}
    assert shares.measured == set() and bulk_from_profile(unsure).measured == set()


def test_the_demand_of_a_quarter_hour_profile_in_kw_becomes_absolute_and_has_the_energy_of_the_profile():
    content, _ = two_column_file()
    assert demand_type(a_draft_with_a_demand()) == "annual_share"                                  # the default

    profile, bulk, draft, done = take_over(content)

    assert done == ["demand"] and demand_type(draft) == "absolute" and bulk.absolute_set is True
    assert len(draft.series_of("demand").values) == 48
    assert sum(draft.series_of("demand").values) == pytest.approx(profile.profile.energy_kwh())      # not four times too big


def test_the_demand_of_a_quarter_hour_profile_in_kwh_becomes_absolute_and_has_the_energy_of_the_profile():
    content, _ = two_column_file("Verbrauch kWh", value=lambda t: 2 + t.hour / 10)

    profile, bulk, draft, done = take_over(content)

    assert demand_type(draft) == "absolute" and profile.profile.unit == "kWh"
    assert sum(draft.series_of("demand").values) == pytest.approx(profile.profile.energy_kwh())


def test_the_analysed_column_of_an_hourly_file_becomes_the_absolute_demand_with_its_own_values():
    profile, bulk, draft, done = take_over(several_columns("kw"), column="strom_hoch_kw", draft=a_draft_with_a_demand())

    assert demand_type(draft) == "absolute" and bulk.mapping["demand"] == "strom_hoch_kw"
    assert draft.series_of("demand").values[:3] == pytest.approx([0.8, 0.81, 0.82])


def test_when_the_visitor_chose_another_column_for_the_demand_the_type_is_left_as_it_is():
    profile, bulk, draft, done = take_over(several_columns("kw"), column="strom_hoch_kw", choose="strom_niedrig_kw")

    assert done == ["demand"] and demand_type(draft) == "annual_share" and bulk.absolute_set is False


def test_a_demand_that_is_absolute_already_is_not_said_to_have_been_set():
    profile, bulk, draft, done = take_over(two_column_file()[0], draft=a_draft_with_a_demand("absolute"))

    assert demand_type(draft) == "absolute" and bulk.absolute_set is False


def test_a_file_without_a_preferred_column_and_a_column_of_shares_leave_the_type_alone():
    plain = BulkSession(two_column_file()[0], "netz.csv")
    draft = a_draft_with_a_demand()
    components = BulkSession.components_with_series(draft)
    plain.update(components)
    plain.apply(draft, components)
    lines = ["time,anteil"] + [f"2026-01-0{day} {hour:02d}:00,{1 / 72}" for day in (1, 2, 3) for hour in range(24)]

    _, shares, shares_draft, _ = take_over(("\n".join(lines) + "\n").encode(), energy_kwh=7200.0, draft=ScenarioDraft(steps=72))

    assert demand_type(draft) == "annual_share" and plain.absolute_set is False
    assert shares.absolute_set is False


def test_taking_the_same_file_over_again_changes_nothing_and_says_nothing():
    profile, bulk, draft, done = take_over(two_column_file()[0])
    components = BulkSession.components_with_series(draft)

    again = bulk.apply(draft, components)

    assert done == ["demand"] and again == [] and bulk.absolute_set is False and demand_type(draft) == "absolute"


def test_another_component_keeps_its_type_when_the_demand_becomes_absolute():
    draft = a_draft_with_a_demand()
    draft.set("heat_demand", True)

    take_over(two_column_file()[0], draft=draft)

    assert demand_type(draft) == "absolute"
    assert draft.component("heat_demand").blocks["demand"].get("profile_type", "annual_share") == "annual_share"


# ---------------------------------------------------------------------------
# the hourly profile of a load profile goes to the card of the files
# ---------------------------------------------------------------------------

def hourly_of_a_week_in_quarter_hours():
    from backend.hourly_profile import hourly_profile
    from backend.load_analysis import analyze
    from tests.test_load_analysis import week

    return hourly_profile(analyze(*week("15min", spike=False)))


def test_the_hourly_profile_is_a_file_in_memory_with_its_column_as_the_demand_that_the_card_suggests():
    from frontend_nicegui.shared_file import bulk_from_hourly

    hourly = hourly_of_a_week_in_quarter_hours()

    bulk = bulk_from_hourly(hourly, "lastgang_hourly.csv")

    assert bulk.filename == "lastgang_hourly.csv" and bulk.readable and bulk.columns() == ["load_kw"]
    assert bulk.preferred == {"demand": "load_kw"} and bulk.measured == {"demand"}
    assert bulk.master.table.time.step_minutes == 60 and bulk.master.table.time.rows == 168


def test_the_card_takes_the_hourly_profile_over_as_an_absolute_demand_with_the_energy_of_the_profile():
    from frontend_nicegui.shared_file import bulk_from_hourly

    hourly = hourly_of_a_week_in_quarter_hours()
    bulk, draft = bulk_from_hourly(hourly, "x.csv"), a_draft_with_a_demand()
    draft.steps = 168
    components = BulkSession.components_with_series(draft)
    bulk.update(components)

    done = bulk.apply(draft, components)

    assert done == ["demand"] and demand_type(draft) == "absolute" and bulk.absolute_set is True
    assert sum(draft.series_of("demand").values) == pytest.approx(hourly.energy_kwh) == pytest.approx(6560.0)


# ---------------------------------------------------------------------------
# a normalized profile (shares) stays normalized when it goes into the optimization
# ---------------------------------------------------------------------------

def a_shares_file(days=3):
    hours = days * 24
    lines = ["time,anteil"] + [f"2026-01-{day + 1:02d} {hour:02d}:00,{(1 + hour % 4) / (hours * 2.5)}" for day in range(days) for hour in range(24)]

    return ("\n".join(lines) + "\n").encode()


def shares_profile(energy=7200.0):
    session = ProfileSession(a_shares_file(), "normiert.csv")
    session.decide(energy_kwh=energy)
    session.read()

    return session


def test_a_normalized_profile_taken_over_from_the_file_keeps_its_type_and_gets_the_annual_demand_that_was_given():
    profile = shares_profile()
    assert profile.ready and profile.profile.unit == "share"
    bulk, draft = bulk_from_profile(profile), ScenarioDraft(steps=72)
    draft.set("demand", True)
    components = BulkSession.components_with_series(draft)
    bulk.update(components)

    done = bulk.apply(draft, components)

    blocks = draft.component("demand").blocks["demand"]
    assert done == ["demand"] and blocks.get("profile_type", "annual_share") == "annual_share" and blocks["annual_demand"] == 7200.0
    assert bulk.annual == {"demand": 7200.0} and bulk.measured == set() and bulk.annual_set is True and bulk.absolute_set is False
    assert sum(draft.series_of("demand").values) == pytest.approx(1.0)
    assert sum(value * 7200.0 for value in draft.series_of("demand").values) == pytest.approx(profile.profile.energy_kwh())


def test_the_annual_demand_that_the_visitor_changes_afterwards_stays_when_the_same_file_is_taken_over_again():
    profile = shares_profile()
    bulk, draft = bulk_from_profile(profile), ScenarioDraft(steps=72)
    draft.set("demand", True)
    components = BulkSession.components_with_series(draft)
    bulk.update(components)
    bulk.apply(draft, components)
    draft.component("demand").blocks["demand"]["annual_demand"] = 12345.0

    again = bulk.apply(draft, components)

    assert again == [] and draft.component("demand").blocks["demand"]["annual_demand"] == 12345.0 and bulk.annual_set is False


def test_nothing_is_filled_in_for_a_measured_profile_for_another_column_or_for_a_demand_that_holds_kw_already():
    measured = bulk_from_profile(ready(several_columns("kw"), value_column="strom_hoch_kw"))
    assert measured.annual == {}

    profile = shares_profile()
    draft_kw = a_draft_with_a_demand("absolute")
    draft_kw.steps = 72
    bulk = bulk_from_profile(profile)
    components = BulkSession.components_with_series(draft_kw)
    bulk.update(components)
    bulk.apply(draft_kw, components)
    assert bulk.annual_set is False and demand_type(draft_kw) == "absolute"

    other = bulk_from_profile(profile)
    draft = ScenarioDraft(steps=72)
    draft.set("demand", True)
    components = BulkSession.components_with_series(draft)
    other.update(components)
    other.mapping["demand"] = None
    assert other.apply(draft, components) == [] and other.annual_set is False


def test_the_hourly_profile_of_a_normalized_profile_goes_back_in_as_shares_with_the_energy_as_the_annual_demand():
    from frontend_nicegui.shared_file import bulk_from_hourly

    profile = shares_profile()
    hourly = profile.prepared()
    bulk, draft = bulk_from_hourly(hourly, "normiert_hourly.csv", shares=True), ScenarioDraft(steps=72)
    draft.set("demand", True)
    components = BulkSession.components_with_series(draft)
    bulk.update(components)

    done = bulk.apply(draft, components)

    blocks = draft.component("demand").blocks["demand"]
    assert bulk.columns() == ["load_share"] and bulk.preferred == {"demand": "load_share"} and bulk.measured == set()
    assert done == ["demand"] and blocks.get("profile_type", "annual_share") == "annual_share" and blocks["annual_demand"] == pytest.approx(7200.0)
    assert sum(draft.series_of("demand").values) == pytest.approx(1.0)
    assert [value * blocks["annual_demand"] for value in draft.series_of("demand").values] == pytest.approx(hourly.values, abs=1e-3)


def test_the_hourly_profile_of_a_measured_profile_is_not_turned_into_shares():
    from frontend_nicegui.shared_file import bulk_from_hourly

    bulk = bulk_from_hourly(hourly_of_a_week_in_quarter_hours(), "x.csv", shares=False)

    assert bulk.columns() == ["load_kw"] and bulk.measured == {"demand"} and bulk.annual == {}


def test_the_annual_demand_is_not_filled_in_when_the_visitor_took_another_column_for_the_demand():
    hours = 72
    lines = ["time,anteil,weiter"] + [f"2026-01-{day + 1:02d} {hour:02d}:00,{(1 + hour % 4) / (hours * 2.5)},{(1 + hour % 3) / (hours * 2)}" for day in range(3) for hour in range(24)]
    profile = ProfileSession(("\n".join(lines) + "\n").encode(), "zwei.csv")
    profile.decide(value_column="anteil", energy_kwh=7200.0)
    profile.read()
    bulk, draft = bulk_from_profile(profile), ScenarioDraft(steps=72)
    draft.set("demand", True)
    components = BulkSession.components_with_series(draft)
    bulk.update(components)
    assert bulk.mapping["demand"] == "anteil"
    bulk.choose("demand", "weiter")
    bulk.update(components)

    done = bulk.apply(draft, components)

    assert done == ["demand"] and bulk.annual_set is False and draft.component("demand").blocks["demand"]["annual_demand"] != 7200.0