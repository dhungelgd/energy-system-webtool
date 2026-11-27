"""The area of the load profile on the NiceGUI page (simulated user): load a file, answer what it does not say, see what
was read and what is wrong with it."""

import asyncio
import threading

import numpy as np
import pytest

pytest.importorskip("nicegui")
from nicegui.elements.upload_files import SmallFileUpload  # noqa: E402
from nicegui.testing import User  # noqa: E402

from backend.i18n import Translator  # noqa: E402
from frontend_nicegui.profile_session import ProfileSession  # noqa: E402
from tests.test_load_profile import kw, render, starts, workshop  # noqa: E402
from tests.test_nicegui_bulk import texts  # noqa: E402
from tests.test_nicegui_draft_run import exists, field, settle, switched_to  # noqa: E402
from tests.test_profile_session import two_years  # noqa: E402

EN = Translator("en")


def a_file(header="Zeitstempel;Leistung kW", first="2024-02-05 00:00", last="2024-02-06 23:45", columns=None):
    """The bytes of a quarter-hour file (and its values)."""

    index = starts(first, last)
    values = kw(index)
    if columns:
        lines = [f"Zeit;{columns[0]};{columns[1]}"] + [
            f"{stamp.strftime('%d.%m.%Y %H:%M')};{str(v).replace('.', ',')};{str(round(v / 3, 3)).replace('.', ',')}"
            for stamp, v in zip(index, values)]
        return ("\n".join(lines) + "\n").encode(), values

    return render(index, values, header=header).encode(), values


async def reading_done(user: User):
    for _ in range(60):
        if not exists(user, "profile-reading") and not exists(user, "profile-analysing"):
            break
        await asyncio.sleep(0.2)
    await settle()


async def upload(user: User, content: bytes, name="Lastgang.csv"):
    await field(user, "profile-upload").handle_uploads([SmallFileUpload(name, "text/csv", content)])
    await settle()
    await reading_done(user)


async def to_profile(user: User, query="?area=profile"):
    await user.open(f"/{query}")


async def apply(user: User):
    user.find(marker="profile-ask-apply").click()
    await settle()
    await reading_done(user)


# ---------------------------------------------------------------------------
# the area and the start page
# ---------------------------------------------------------------------------

async def test_the_area_opens_with_a_title_an_intro_and_a_place_to_upload_and_nothing_else(user: User):
    await to_profile(user)

    assert field(user, "area-bar").value == "profile" and field(user, "profile-title").text == "Load profile"
    assert exists(user, "profile-intro") and exists(user, "profile-upload")
    assert not any(exists(user, marker) for marker in ("profile-settings", "profile-summary", "profile-notes", "views", "draft-name"))


async def test_the_bar_has_the_load_profile_between_the_start_and_the_optimization(user: User):
    await user.open("/?area=start")

    assert [field(user, f"area-{key}").props["label"] for key in ("start", "profile", "optimization")] == [
        "Start", "Load profile", "Optimization"]


async def test_the_start_page_recommends_the_load_profile_as_the_place_to_begin(user: User):
    await user.open("/?area=start")

    assert exists(user, "start-card-profile") and exists(user, "start-recommended-profile")
    assert not exists(user, "start-recommended-optimization")
    assert field(user, "start-profile").text == "Load a file"
    assert field(user, "start-recommended-profile").text == "Recommended start"


async def test_the_start_page_is_in_german_for_the_load_profile(user: User):
    await user.open("/?area=start&lang=de")

    assert field(user, "start-profile").text == "Lastgang laden"
    assert field(user, "start-recommended-profile").text == "Empfohlener Einstieg"
    await user.should_see("Laden Sie Ihren Lastgang hoch (CSV oder Excel).")


async def test_the_card_of_the_load_profile_takes_to_its_area(user: User):
    await user.open("/?area=start")

    user.find(marker="start-profile").click()
    await settle()

    assert field(user, "area-bar").value == "profile" and exists(user, "profile-upload")


# ---------------------------------------------------------------------------
# a file that says everything
# ---------------------------------------------------------------------------

async def test_a_file_is_read_and_shows_what_was_read_and_what_the_reader_noted(user: User):
    content, values = a_file()
    await to_profile(user)

    await upload(user, content)

    assert field(user, "profile-file").text == "File: Lastgang.csv" and not exists(user, "profile-upload")
    assert texts(user, "profile-fact-period") == ["Period", "2024-02-05 00:00 to 2024-02-07 00:00"]
    assert texts(user, "profile-fact-step") == ["Time step", "15 minutes"]
    assert texts(user, "profile-fact-values") == ["Values", "192"]
    assert texts(user, "profile-fact-missing") == ["Missing", "0 %"]
    assert texts(user, "profile-fact-energy") == ["Energy in the period", f"{EN.integer(round(values.sum() / 4))} kWh"]
    assert texts(user, "profile-fact-peak") == ["Highest power", f"{EN.number(round(values.max(), 1))} kW"]
    for code in ("file_info", "column_info", "unit_info", "stamp_start"):
        assert exists(user, f"profile-note-{code}"), code
    assert not exists(user, "profile-ask-hint") and not exists(user, "profile-error")


async def test_a_german_page_shows_the_numbers_and_the_notes_in_german(user: User):
    content, _ = a_file()
    await to_profile(user, "?area=profile&lang=de")

    await upload(user, content)

    assert texts(user, "profile-fact-period") == ["Zeitraum", "05.02.2024 00:00 bis 07.02.2024 00:00"]
    assert texts(user, "profile-fact-step")[1] == "15 Minuten" and texts(user, "profile-fact-missing")[1] == "0 %"
    assert any("Zeitpunkte von 05.02.2024" in label for label in texts(user, "profile-note-file_info"))


async def test_the_settings_are_there_for_a_file_that_is_ready_and_show_what_was_worked_out(user: User):
    content, _ = a_file()
    await to_profile(user)

    await upload(user, content)

    assert field(user, "profile-ask-unit").value == "kW" and field(user, "profile-ask-stamp").value == "start"
    assert not exists(user, "profile-ask-column") and not exists(user, "profile-ask-energy")


async def test_a_gap_in_the_file_is_shown_as_a_warning_and_in_the_missing_value(user: User):
    index = starts("2024-02-05 00:00", "2024-02-06 23:45")
    values = kw(index)
    text = render(index[:50], values[:50]) + "\n".join(
        line for line in render(index[60:], values[60:]).splitlines()[1:]) + "\n"
    await to_profile(user)

    await upload(user, text.encode())

    assert exists(user, "profile-note-gaps") and texts(user, "profile-fact-missing") == ["Missing", "5.2 %"]


# ---------------------------------------------------------------------------
# what the file does not say
# ---------------------------------------------------------------------------

async def test_a_file_without_a_unit_asks_for_it_and_shows_what_the_two_readings_would_give(user: User):
    content, values = a_file(header="Zeit;Wert")
    await to_profile(user)

    await upload(user, content)

    assert exists(user, "profile-ask-hint") and field(user, "profile-ask-unit").value is None
    assert not exists(user, "profile-summary")
    preview = texts(user, "profile-settings")
    assert any(f"{EN.integer(round(values.sum() / 4))} kWh" in line and f"{EN.integer(round(values.sum()))} kWh" in line for line in preview)


async def test_the_answer_is_applied_and_the_file_is_read_again_with_it(user: User):
    content, values = a_file(header="Zeit;Wert")
    await to_profile(user)
    await upload(user, content)

    field(user, "profile-ask-unit").set_value("kWh")
    await apply(user)

    assert exists(user, "profile-summary") and not exists(user, "profile-ask-hint")
    assert texts(user, "profile-fact-energy")[1] == f"{EN.integer(round(values.sum()))} kWh"
    assert exists(user, "profile-note-unit_info")


async def test_applying_without_the_answer_that_is_asked_says_so_and_changes_nothing(user: User):
    content, _ = a_file(header="Zeit;Wert")
    await to_profile(user)
    await upload(user, content)

    user.find(marker="profile-ask-apply").click()
    await settle()

    assert user.notify.contains("Please fill in what is asked first.") and exists(user, "profile-ask-hint")
    assert not exists(user, "profile-summary")


async def test_two_columns_that_could_be_the_load_ask_which_and_then_it_is_read(user: User):
    content, values = a_file(columns=("Last Halle 1 kW", "Last Halle 2 kW"))
    await to_profile(user)
    await upload(user, content)
    assert exists(user, "profile-ask-hint") and not exists(user, "profile-summary")
    assert field(user, "profile-ask-column").value is None

    field(user, "profile-ask-column").set_value("Last Halle 2 kW")
    await apply(user)

    assert exists(user, "profile-summary") and field(user, "profile-ask-column").value == "Last Halle 2 kW"
    assert texts(user, "profile-fact-peak")[1] == f"{EN.number(round(float(np.round(values / 3, 3).max()), 1))} kW"


async def test_a_column_of_shares_asks_for_the_energy_and_an_energy_that_is_not_above_zero_is_refused(user: User):
    content, _ = workshop(hours=240)
    await to_profile(user)
    await upload(user, content.encode(), "workshop.csv")
    assert exists(user, "profile-ask-energy") and not exists(user, "profile-ask-unit") and exists(user, "profile-ask-hint")

    field(user, "profile-ask-energy").set_value(0)
    user.find(marker="profile-ask-apply").click()
    await settle()
    assert user.notify.contains("Please give an energy above zero, in kWh.") and not exists(user, "profile-summary")

    field(user, "profile-ask-energy").set_value(12000)
    await apply(user)

    assert exists(user, "profile-summary") and texts(user, "profile-fact-energy")[1] == "12,000 kWh"
    assert exists(user, "profile-note-share_info") and field(user, "profile-ask-energy").value == 12000


async def test_what_the_reader_was_not_sure_about_stays_a_warning_until_the_visitor_decides_it(user: User):
    content, _ = a_file(first="2024-02-05 08:00", last="2024-02-06 16:45")
    await to_profile(user)

    await upload(user, content)
    assert exists(user, "profile-note-stamp_assumed")
    assert texts(user, "profile-fact-period")[1] == "2024-02-05 08:00 to 2024-02-06 17:00"

    field(user, "profile-ask-stamp").set_value("end")
    await apply(user)

    assert not exists(user, "profile-note-stamp_assumed") and field(user, "profile-ask-stamp").value == "end"
    assert texts(user, "profile-fact-period")[1] == "2024-02-05 07:45 to 2024-02-06 16:45"


async def test_an_answer_to_one_question_does_not_decide_another_that_the_reader_was_not_sure_about(user: User):
    content, _ = a_file(header="Zeit;Wert", first="2024-02-05 08:00", last="2024-02-06 16:45")
    await to_profile(user)
    await upload(user, content)

    field(user, "profile-ask-unit").set_value("kW")
    await apply(user)

    assert exists(user, "profile-summary") and exists(user, "profile-note-stamp_assumed")


# ---------------------------------------------------------------------------
# a file that cannot be used
# ---------------------------------------------------------------------------

async def test_a_file_without_a_time_is_explained_and_nothing_else_is_shown(user: User):
    await to_profile(user)

    await upload(user, b"Name;kW\na;1\nb;2\nc;3\nd;4\n")

    assert field(user, "profile-error").text == "No column with dates and times was found."
    assert not any(exists(user, marker) for marker in ("profile-settings", "profile-summary", "profile-notes"))


async def test_a_file_that_is_empty_is_explained_by_the_reader_of_files(user: User):
    await to_profile(user)

    await upload(user, b"", "leer.csv")

    assert exists(user, "profile-error") and not exists(user, "profile-summary")


async def test_a_german_page_explains_an_error_in_german(user: User):
    await to_profile(user, "?area=profile&lang=de")

    await upload(user, b"Name;kW\na;1\nb;2\nc;3\nd;4\n")

    assert field(user, "profile-error").text == "Es wurde keine Spalte mit Datum und Uhrzeit gefunden."


async def test_a_reading_that_breaks_in_a_way_that_was_not_foreseen_is_told_and_logged_and_the_page_goes_on(user: User, monkeypatch, caplog):
    def broken(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(ProfileSession, "read", broken)
    content, _ = a_file()
    await to_profile(user)

    await upload(user, content)

    assert exists(user, "profile-failed") and not exists(user, "profile-summary") and exists(user, "profile-remove")
    assert "could not be read" in caplog.text
    caplog.clear()


# ---------------------------------------------------------------------------
# the file stays with the project
# ---------------------------------------------------------------------------

async def test_another_file_can_be_loaded_after_taking_the_first_away(user: User):
    content, _ = a_file()
    await to_profile(user)
    await upload(user, content)

    user.find(marker="profile-remove").click()
    await settle()

    assert exists(user, "profile-upload") and not exists(user, "profile-file") and not exists(user, "profile-summary")


async def test_the_file_is_still_there_after_a_visit_to_the_start_page_and_the_start_card_says_to_continue(user: User):
    content, _ = a_file()
    await to_profile(user)
    await upload(user, content)

    field(user, "area-bar").set_value("start")
    await settle()
    assert field(user, "start-profile").text == "Continue with the load profile"
    user.find(marker="start-profile").click()
    await settle()

    assert exists(user, "profile-summary") and field(user, "profile-file").text == "File: Lastgang.csv"


async def test_the_language_switch_keeps_the_file_and_shows_it_in_the_new_language(user: User):
    content, _ = a_file()
    await to_profile(user)
    await upload(user, content)

    await switched_to(user, "de")
    await settle()

    assert field(user, "area-bar").value == "profile" and field(user, "profile-file").text == "Datei: Lastgang.csv"
    assert texts(user, "profile-fact-step") == ["Zeitschritt", "15 Minuten"]


async def test_while_the_file_is_being_read_the_page_says_so_and_goes_on_working(user: User, monkeypatch):
    release = threading.Event()
    original = ProfileSession.read

    def slow(self):
        release.wait(10)
        original(self)

    monkeypatch.setattr(ProfileSession, "read", slow)
    content, _ = a_file()
    await to_profile(user)

    await field(user, "profile-upload").handle_uploads([SmallFileUpload("Lastgang.csv", "text/csv", content)])
    await settle()
    assert exists(user, "profile-reading") and not exists(user, "profile-summary")

    field(user, "area-bar").set_value("start")                         # the visitor goes away meanwhile
    await settle()
    release.set()
    await asyncio.sleep(1.0)
    field(user, "area-bar").set_value("profile")
    await settle()

    assert not exists(user, "profile-reading") and exists(user, "profile-summary")


# ---------------------------------------------------------------------------
# the analysis: key figures, tabs, charts, choices
# ---------------------------------------------------------------------------

THREE_WEEKS = dict(first="2024-02-05 00:00", last="2024-02-25 23:45")


def names_of(user, marker="analysis-typical"):
    """The names of the lines in a chart of the typical days (the bands have none)."""

    return [trace["name"] for trace in field(user, marker).figure["data"] if trace.get("name")]


async def loaded(user: User, content=None, query="?area=profile", **file):
    content = content if content is not None else a_file(**(file or THREE_WEEKS))[0]
    await to_profile(user, query)
    await upload(user, content)


async def test_a_file_that_is_ready_shows_the_key_figures_and_two_tabs_and_the_charts(user: User):
    await loaded(user)

    assert exists(user, "analysis-kpis") and field(user, "analysis-tabs").value == "overview"
    for key in ("energy", "peak", "base_percentile", "base_night", "utilization", "load_factor"):
        assert exists(user, f"analysis-kpi-{key}"), key
    assert [field(user, f"analysis-tab-{name}").props["label"] for name in ("overview", "quality")] == ["Overview", "Data quality"]
    assert all(exists(user, marker) for marker in ("analysis-typical", "analysis-duration", "analysis-monthly", "analysis-hints"))


async def test_the_key_figures_are_those_of_the_profile(user: User):
    content, values = a_file(**THREE_WEEKS)
    index = starts(THREE_WEEKS["first"], THREE_WEEKS["last"])
    await loaded(user, content)

    assert texts(user, "analysis-kpi-energy") == ["Energy in the period", f"{EN.integer(round(values.sum() / 4))} kWh", "21 days"]
    assert texts(user, "analysis-kpi-peak") == [
        "Peak load", f"{EN.number(round(float(values.max()), 1))} kW", f"on {index[int(np.argmax(values))].strftime('%Y-%m-%d %H:%M')}"]
    assert texts(user, "analysis-kpi-utilization") == ["Hours of use", "–", "Only for 330 days or more"]
    assert texts(user, "analysis-kpi-load_factor")[0] == "Load factor"


async def test_the_page_shows_the_key_figures_and_the_tabs_in_german(user: User):
    await loaded(user, query="?area=profile&lang=de")

    assert texts(user, "analysis-kpi-energy")[0] == "Energie im Zeitraum" and texts(user, "analysis-kpi-energy")[2] == "21 Tage"
    assert texts(user, "analysis-kpi-base_percentile")[0] == "Grundlast (95-%-Wert)" and texts(user, "analysis-kpi-base_night")[0] == "Grundlast (Nacht)"
    assert [field(user, f"analysis-tab-{name}").props["label"] for name in ("overview", "quality")] == ["Übersicht", "Datenqualität"]
    assert texts(user, "analysis-card-typical")[0] == "Typische Tage" and any("Tagesspitzen" in t or "Grundlast" in t or "Last erreicht" in t for t in texts(user, "analysis-hints"))


async def test_the_observations_are_there_and_say_how_rare_the_peak_is(user: User):
    await loaded(user)

    assert texts(user, "analysis-hints")[0] == "Observations" and exists(user, "analysis-hint-peak_rare")
    assert any("90 % of the peak" in line for line in texts(user, "analysis-hint-peak_rare"))


async def test_a_profile_with_too_few_days_for_a_typical_day_says_so_instead_of_drawing_one(user: User):
    await loaded(user, **dict(first="2024-02-05 00:00", last="2024-02-06 23:45"))

    assert field(user, "analysis-typical-none").text == "A typical day needs at least 3 days of its kind."
    assert exists(user, "analysis-duration") and exists(user, "analysis-monthly") and not exists(user, "analysis-typical")


async def test_the_lines_of_the_typical_days_are_for_the_types_of_day_that_have_enough_days(user: User):
    await loaded(user)

    assert names_of(user) == ["Workday (n = 15)", "Saturday (n = 3)", "Sunday or holiday (n = 3)"]


async def test_the_data_of_the_file_is_in_the_second_tab_with_the_count_of_the_warnings_a_gap_adds_one(user: User):
    index = starts("2024-02-05 00:00", "2024-02-25 23:45")
    values = kw(index)
    text = render(index[:200], values[:200]) + "\n".join(render(index[220:], values[220:]).splitlines()[1:]) + "\n"
    await loaded(user, text.encode())

    assert field(user, "analysis-quality-badge").text == "2"                          # the gap, and that the profile is not a year
    assert exists(user, "profile-summary") and exists(user, "profile-settings") and exists(user, "profile-notes")


async def test_a_file_without_a_gap_has_only_the_warning_that_it_is_less_than_a_year(user: User):
    await loaded(user)

    assert field(user, "analysis-quality-badge").text == "1" and exists(user, "profile-note-short_period")


async def test_a_file_that_is_not_ready_has_no_key_figures_and_no_tabs(user: User):
    content, _ = a_file(header="Zeit;Wert", **THREE_WEEKS)
    await loaded(user, content)

    assert exists(user, "profile-ask-hint") and not any(exists(user, m) for m in ("analysis-kpis", "analysis-tabs", "analysis-settings"))


async def test_the_state_is_bavaria_at_first_and_it_has_the_assumption_to_switch(user: User):
    await loaded(user)

    assert field(user, "analysis-state").value == "BY" and field(user, "analysis-catholic").value is True
    assert not exists(user, "analysis-year") and exists(user, "analysis-settings-hint")


async def test_another_state_gives_other_holidays_and_the_typical_days_follow(user: User):
    content, _ = a_file(first="2023-01-02 00:00", last="2023-01-22 23:45")           # the 6th of January is a Friday
    await loaded(user, content)
    assert names_of(user)[0] == "Workday (n = 14)"

    field(user, "analysis-state").set_value("NW")
    await settle()
    await reading_done(user)

    assert names_of(user)[0] == "Workday (n = 15)" and field(user, "analysis-state").value == "NW"
    assert not exists(user, "analysis-catholic")                                        # only Bavaria has the choice


async def test_the_assumption_can_be_switched_off_and_the_typical_days_follow(user: User):
    content, _ = a_file(first="2023-08-14 00:00", last="2023-09-03 23:45")
    await loaded(user, content)
    assert names_of(user)[0] == "Workday (n = 14)"

    field(user, "analysis-catholic").set_value(False)
    await settle()
    await reading_done(user)

    assert names_of(user)[0] == "Workday (n = 15)" and field(user, "analysis-catholic").value is False


async def test_a_profile_of_two_years_is_analysed_for_the_latest_year_and_the_period_can_be_changed(user: User):
    text, index = two_years()
    values = kw(index)
    await loaded(user, text.encode())

    assert field(user, "analysis-year").value == "2023"
    assert texts(user, "analysis-kpi-energy")[:2] == ["Yearly energy", f"{EN.integer(round(values[index.year == 2023].sum()))} kWh"]

    field(user, "analysis-year").set_value("all")
    await settle()
    await reading_done(user)
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(values.sum()))} kWh"

    field(user, "analysis-year").set_value("2022")
    await settle()
    await reading_done(user)
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(values[index.year == 2022].sum()))} kWh"
    assert field(user, "analysis-year").value == "2022"


async def test_the_tab_that_is_open_stays_open_when_an_answer_reads_the_file_again(user: User):
    await loaded(user)
    field(user, "analysis-tabs").set_value("quality")
    await settle()

    field(user, "profile-ask-stamp").set_value("end")
    await apply(user)

    assert field(user, "analysis-tabs").value == "quality" and exists(user, "profile-summary")
    assert not exists(user, "profile-note-stamp_assumed") and field(user, "profile-ask-stamp").value == "end"


async def test_the_language_switch_keeps_the_tab_and_the_choices_of_the_analysis(user: User):
    await loaded(user)
    field(user, "analysis-state").set_value("SN")
    await settle()
    await reading_done(user)
    field(user, "analysis-tabs").set_value("quality")
    await settle()

    await switched_to(user, "de")
    await settle()

    assert field(user, "analysis-tabs").value == "quality" and field(user, "analysis-state").value == "SN"
    assert field(user, "analysis-tab-overview").props["label"] == "Übersicht"


async def test_while_the_analysis_is_worked_out_again_the_page_says_so(user: User, monkeypatch):
    await loaded(user)
    release = threading.Event()
    original = ProfileSession.analyse

    def slow(self):
        release.wait(10)
        original(self)

    monkeypatch.setattr(ProfileSession, "analyse", slow)

    field(user, "analysis-state").set_value("BE")
    await settle()
    assert exists(user, "profile-analysing") and not exists(user, "analysis-kpis")

    release.set()
    await reading_done(user)

    assert not exists(user, "profile-analysing") and exists(user, "analysis-kpis") and field(user, "analysis-state").value == "BE"


async def test_an_analysis_that_has_no_values_to_work_on_is_told_and_the_data_of_the_file_is_still_shown(user: User, monkeypatch):
    def nothing(self):
        self.analysis, self.analysis_failed = None, True                                # what the session does when it raises

    monkeypatch.setattr(ProfileSession, "analyse", nothing)

    await loaded(user)

    assert field(user, "analysis-error").text == "The profile could not be analysed: there are no values in the chosen period."
    assert exists(user, "profile-summary") and exists(user, "analysis-settings") and not exists(user, "analysis-kpis")


async def test_a_german_page_has_the_choices_of_the_analysis_in_german(user: User):
    await loaded(user, query="?area=profile&lang=de")

    assert field(user, "analysis-state").props["label"] == "Feiertage von" and field(user, "analysis-catholic").text.startswith("Mariä Himmelfahrt")
    assert any(label.startswith("Die Tagesarten") for label in texts(user, "analysis-settings-hint")) or field(user, "analysis-settings-hint").text.startswith("Die Tagesarten")


async def test_a_new_file_begins_in_the_overview_even_if_the_data_tab_was_open_before(user: User):
    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, content)
    field(user, "analysis-tabs").set_value("quality")
    await settle()

    user.find(marker="profile-remove").click()
    await settle()
    await upload(user, content)

    assert field(user, "analysis-tabs").value == "overview"


# ---------------------------------------------------------------------------
# the usage patterns: heat map, typical days by season, weekdays
# ---------------------------------------------------------------------------

async def open_patterns(user: User):
    field(user, "analysis-tabs").set_value("patterns")
    await settle()


async def test_the_usage_patterns_have_their_own_tab_between_the_overview_and_the_data(user: User):
    await loaded(user)

    assert [field(user, f"analysis-tab-{name}").props["label"] for name in ("overview", "patterns", "quality")] == [
        "Overview", "Usage patterns", "Data quality"]


async def test_the_patterns_are_built_only_when_their_tab_is_opened(user: User):
    await loaded(user)
    assert exists(user, "analysis-panel-patterns")
    assert not any(exists(user, marker) for marker in ("analysis-heatmap", "analysis-seasonal", "analysis-weekday", "analysis-day-counts"))

    await open_patterns(user)

    assert field(user, "analysis-tabs").value == "patterns"
    assert all(exists(user, marker) for marker in ("analysis-heatmap", "analysis-seasonal", "analysis-weekday", "analysis-day-counts"))


async def test_the_heat_map_has_a_row_for_each_time_of_day_and_a_column_for_each_day_of_the_file(user: User):
    await loaded(user)
    await open_patterns(user)

    z = field(user, "analysis-heatmap").figure["data"][0]["z"]

    assert len(z) == 96 and len(z[0]) == 21 and all(value is not None for row in z for value in row)


async def test_the_days_of_the_period_are_counted_and_the_count_follows_the_state_of_the_holidays(user: User):
    content, _ = a_file(first="2023-01-02 00:00", last="2023-01-22 23:45")           # the 6th of January is a Friday
    await loaded(user, content)
    await open_patterns(user)
    assert field(user, "analysis-day-counts").text == (
        "Days in the period: Workday: 14 · Saturday: 3 · Sunday or holiday: 4 (holidays of Bavaria).")

    field(user, "analysis-state").set_value("NW")
    await settle()
    await reading_done(user)

    assert field(user, "analysis-tabs").value == "patterns"
    assert field(user, "analysis-day-counts").text == (
        "Days in the period: Workday: 15 · Saturday: 3 · Sunday or holiday: 3 (holidays of North Rhine-Westphalia).")


async def test_a_profile_with_too_few_days_for_the_seasons_says_so_and_still_has_the_heat_map_and_the_weekdays(user: User):
    await loaded(user, **dict(first="2024-02-05 00:00", last="2024-02-06 23:45"))
    await open_patterns(user)

    assert field(user, "analysis-seasonal-none").text == "For typical days by season, a type of day needs at least 3 days in that season."
    assert len(field(user, "analysis-heatmap").figure["data"][0]["z"][0]) == 2 and exists(user, "analysis-weekday")
    assert not exists(user, "analysis-seasonal")


async def test_the_titles_of_the_three_charts_are_in_the_patterns_tab(user: User):
    await loaded(user)
    await open_patterns(user)

    assert texts(user, "analysis-card-heatmap")[0] == "Load over the period"
    assert texts(user, "analysis-card-seasonal")[0] == "Typical days by season" and texts(user, "analysis-card-weekday")[0] == "Mean load by weekday"


async def test_the_language_switch_on_the_patterns_tab_builds_them_again_in_german(user: User):
    await loaded(user)
    await open_patterns(user)

    await switched_to(user, "de")
    await settle()

    assert field(user, "analysis-tabs").value == "patterns" and field(user, "analysis-day-counts").text.startswith("Tage im Zeitraum: Werktag:")
    assert texts(user, "analysis-card-heatmap")[0] == "Last über den Zeitraum" and field(user, "analysis-tab-patterns").props["label"] == "Verbrauchsmuster"


async def test_going_back_to_the_overview_keeps_it_and_opening_the_patterns_again_builds_them_again(user: User):
    await loaded(user)
    await open_patterns(user)

    field(user, "analysis-tabs").set_value("overview")
    await settle()
    assert exists(user, "analysis-typical") and field(user, "analysis-tabs").value == "overview"

    await open_patterns(user)
    assert exists(user, "analysis-heatmap")


# ---------------------------------------------------------------------------
# the peaks: the highest peaks, how rare they are, what is above a limit
# ---------------------------------------------------------------------------

def peak_week_file():
    """A week from a Monday of which the figures can be worked out by hand: 100 kW on workdays from 8:00 to 16:00, 20 kW at
    other times, and 150 kW on the Wednesday from 10:00 to 11:00."""

    index = starts("2023-02-06 00:00", "2023-02-12 23:45")
    values = np.where((index.dayofweek < 5) & (index.hour >= 8) & (index.hour < 16), 100.0, 20.0)
    values[(index.dayofweek == 2) & (index.hour == 10)] = 150.0

    return render(index, values).encode()


async def test_the_peaks_have_their_own_tab_after_the_patterns_and_before_the_data(user: User):
    await loaded(user)

    assert [field(user, f"analysis-tab-{name}").props["label"] for name in ("overview", "patterns", "peaks", "quality")] == [
        "Overview", "Usage patterns", "Peaks", "Data quality"]


async def test_the_table_of_the_highest_peaks_has_a_row_for_each_of_the_five_days(user: User):
    await loaded(user, peak_week_file())

    rows = field(user, "analysis-peaks-table").rows

    assert len(rows) == 5
    assert rows[0] == {"rank": "1", "date": "2023-02-08", "time": "10:00", "power": "150", "daytype": "Workday", "season": "Winter"}
    assert [row["date"] for row in rows[1:]] == ["2023-02-06", "2023-02-07", "2023-02-09", "2023-02-10"]
    assert [column["label"] for column in field(user, "analysis-peaks-table").columns] == [
        "#", "Date", "Time", "Power (kW)", "Type of day", "Season"]


async def test_how_rare_the_highest_values_are_is_said_in_a_sentence_under_the_table(user: User):
    await loaded(user, peak_week_file())

    assert field(user, "analysis-peaks-near").text == "At 90 % of the peak (135 kW) or more: 1 h (days with such values: 1)."


async def test_the_limit_begins_at_95_percent_of_the_peak_and_the_figures_above_it_are_worked_out(user: User):
    await loaded(user, peak_week_file())

    assert field(user, "analysis-cap-slider").value == 95
    assert texts(user, "analysis-cap-limit") == ["Limit", "142.5 kW (95 %)"]
    assert texts(user, "analysis-cap-reduction") == ["The peak is cut by", "7.5 kW"]
    assert texts(user, "analysis-cap-hours")[1] == "1 h" and texts(user, "analysis-cap-energy")[1] == "8 kWh"
    assert texts(user, "analysis-cap-days")[1] == "1" and texts(user, "analysis-cap-longest")[1] == "1 h"


async def test_moving_the_slider_changes_the_limit_the_chart_and_the_figures(user: User):
    await loaded(user, peak_week_file())

    field(user, "analysis-cap-slider").set_value(60)
    await settle()

    assert texts(user, "analysis-cap-limit")[1] == "90 kW (60 %)" and texts(user, "analysis-cap-reduction")[1] == "60 kW"
    assert texts(user, "analysis-cap-hours")[1] == "40 h" and texts(user, "analysis-cap-energy")[1] == "450 kWh"
    assert texts(user, "analysis-cap-days")[1] == "5" and texts(user, "analysis-cap-longest")[1] == "8 h"
    names = [trace.get("name") for trace in field(user, "analysis-cap-chart").figure["data"]]
    assert names[:2] == ["Limit: 90 kW", "Above the limit"]
    assert field(user, "analysis-tabs").value == "overview"                              # the page was not drawn again


async def test_the_limit_stays_when_the_tab_is_changed_and_when_the_language_is_switched(user: User):
    await loaded(user, peak_week_file())
    field(user, "analysis-cap-slider").set_value(70)
    await settle()

    field(user, "analysis-tabs").set_value("patterns")
    await settle()
    field(user, "analysis-tabs").set_value("peaks")
    await settle()
    assert field(user, "analysis-cap-slider").value == 70 and texts(user, "analysis-cap-limit")[1] == "105 kW (70 %)"

    await switched_to(user, "de")
    await settle()
    assert field(user, "analysis-cap-slider").value == 70 and texts(user, "analysis-cap-limit")[1] == "105 kW (70 %)"


async def test_the_peaks_tab_is_in_german_with_the_texts_of_the_table_and_of_the_figures(user: User):
    await loaded(user, peak_week_file(), query="?area=profile&lang=de")

    assert field(user, "analysis-tab-peaks").props["label"] == "Spitzen"
    assert [column["label"] for column in field(user, "analysis-peaks-table").columns] == [
        "Nr.", "Datum", "Uhrzeit", "Leistung (kW)", "Tagesart", "Jahreszeit"]
    assert field(user, "analysis-peaks-table").rows[0]["date"] == "08.02.2023" and field(user, "analysis-peaks-table").rows[0]["daytype"] == "Werktag"
    assert texts(user, "analysis-cap-limit") == ["Grenze", "142,5 kW (95 %)"] and texts(user, "analysis-cap-reduction")[0] == "Die Spitze sinkt um"
    assert field(user, "analysis-peaks-near").text.startswith("Bei 90 % der Spitze")


async def test_the_peaks_tab_says_what_the_figures_mean_and_that_no_costs_are_calculated(user: User):
    await loaded(user, peak_week_file())

    assert texts(user, "analysis-card-cap")[0] == "Cutting the peak" and "No costs are calculated." in texts(user, "analysis-card-cap")[1]
    assert field(user, "analysis-cap-note").text.startswith("This energy is what a battery would have to deliver")


# ---------------------------------------------------------------------------
# a file with several columns that could be the load (the file of a user)
# ---------------------------------------------------------------------------

def several_columns_file():
    lines = ["time,temperatur_aussen_c,pv_kw_je_kwp_ost,strom_niedrig_kwh,strom_basis_kwh,strom_hoch_kwh"]
    lines += [f"2026-01-0{day} {hour:02d}:00,1.5,0.0,0.3,0.5,{0.8 + hour / 100}" for day in (1, 2, 3, 4) for hour in range(24)]

    return ("\n".join(lines) + "\n").encode()


async def test_choosing_the_column_is_enough_when_the_unit_is_given_by_its_name(user: User):
    await to_profile(user)
    await upload(user, several_columns_file(), "zeitreihen.csv")
    assert exists(user, "profile-ask-column") and not exists(user, "profile-ask-unit") and not exists(user, "analysis-kpis")

    field(user, "profile-ask-column").set_value("strom_hoch_kwh")
    await apply(user)

    assert not user.notify.contains("Please fill in what is asked first.")
    assert exists(user, "analysis-kpis") and field(user, "analysis-tabs").value == "overview"
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(sum(0.8 + h / 100 for _ in range(4) for h in range(24))))} kWh"


async def test_the_button_still_asks_when_nothing_was_chosen_for_a_file_with_several_columns(user: User):
    await to_profile(user)
    await upload(user, several_columns_file(), "zeitreihen.csv")

    user.find(marker="profile-ask-apply").click()
    await settle()

    assert user.notify.contains("Please fill in what is asked first.") and not exists(user, "analysis-kpis")


# ---------------------------------------------------------------------------
# the profile itself on the overview
# ---------------------------------------------------------------------------

async def test_the_overview_shows_the_profile_itself_with_a_point_for_every_value_of_the_file(user: User):
    content, values = a_file(**THREE_WEEKS)
    await loaded(user, content)

    trace = field(user, "analysis-profile").figure["data"][0]

    assert len(trace["y"]) == 21 * 96 and trace["y"][0] == pytest.approx(values[0], abs=1e-6) and trace["type"] == "scattergl"
    assert texts(user, "analysis-card-profile")[0] == "The profile over time" and "one point for each time step (15 minutes)" in texts(user, "analysis-card-profile")[1]


async def test_an_hourly_profile_is_drawn_with_a_point_for_each_hour(user: User):
    await to_profile(user)
    await upload(user, several_columns_file(), "zeitreihen.csv")
    field(user, "profile-ask-column").set_value("strom_hoch_kwh")
    await apply(user)

    trace = field(user, "analysis-profile").figure["data"][0]

    assert len(trace["y"]) == 4 * 24 and trace["x"][0] == "2026-01-01 00:00" and trace["y"][5] == pytest.approx(0.85)
    assert "(1 hour)" in texts(user, "analysis-card-profile")[1]


async def test_a_profile_of_two_years_shows_only_the_year_that_is_analysed_and_all_of_it_when_chosen(user: User):
    text, index = two_years()
    await loaded(user, text.encode())
    assert len(field(user, "analysis-profile").figure["data"][0]["y"]) == 8760

    field(user, "analysis-year").set_value("all")
    await settle()
    await reading_done(user)

    assert len(field(user, "analysis-profile").figure["data"][0]["y"]) == 2 * 8760


async def test_the_profile_chart_is_in_german_for_a_german_page(user: User):
    await loaded(user, query="?area=profile&lang=de")

    assert texts(user, "analysis-card-profile")[0] == "Das Profil im Zeitverlauf" and "Zeitschritt (15 Minuten)" in texts(user, "analysis-card-profile")[1]


async def test_a_single_column_that_looks_like_something_else_can_be_chosen_as_the_load_and_then_its_unit_is_asked(user: User):
    lines = ["time,pv_profile_1kwp"] + [f"2026-01-0{day} {hour:02d}:00,{0.1 + hour / 100}" for day in (1, 2, 3, 4) for hour in range(24)]
    await to_profile(user)
    await upload(user, ("\n".join(lines) + "\n").encode(), "ein_profil.csv")
    assert exists(user, "profile-ask-column") and not exists(user, "analysis-kpis")

    field(user, "profile-ask-column").set_value("pv_profile_1kwp")
    await apply(user)
    assert exists(user, "profile-ask-unit") and not exists(user, "analysis-kpis")                    # the name gives no unit

    field(user, "profile-ask-unit").set_value("kW")
    await apply(user)

    assert exists(user, "analysis-kpis") and texts(user, "analysis-kpi-peak")[1] == "0.3 kW"                       # 0.1 + 23 / 100


# ---------------------------------------------------------------------------
# how the file is read: the sheet and the settings of the import
# ---------------------------------------------------------------------------

def workbook_bytes():
    from tests.test_load_profile import workbook_of_sheets

    return workbook_of_sheets()


async def test_a_workbook_with_several_sheets_shows_the_sheet_that_was_read_and_lets_the_visitor_choose_another(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")

    assert field(user, "series-sheet-profile").value == "2023" and field(user, "series-sheet-profile").options == ["Info", "2022", "2023"]
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(3 * 96 * 30 * 0.25))} kWh"
    assert "The sheet '2023' was read; the file has 3 sheets." in texts(user, "profile-note-sheet_info")[0]

    field(user, "series-sheet-profile").set_value("2022")
    await settle()
    await reading_done(user)

    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(2 * 96 * 20 * 0.25))} kWh"
    assert field(user, "series-sheet-profile").value == "2022" and "The sheet '2022' was read" in texts(user, "profile-note-sheet_info")[0]
    assert exists(user, "profile-settings-reset")                                          # a setting was changed: a way back


async def test_a_csv_file_has_no_choice_of_the_sheet_but_the_settings_of_the_import_that_are_automatic_at_first(user: User):
    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, content)

    assert not exists(user, "series-sheet-profile") and not exists(user, "profile-settings-reset")
    assert [field(user, f"series-{name}-profile").value for name in ("delimiter", "decimal", "encoding")] == ["auto", "auto", "auto"]


async def test_a_wrong_delimiter_shows_the_error_and_the_settings_stay_so_that_the_visitor_can_go_back(user: User):
    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, content)

    field(user, "series-delimiter-profile").set_value(",")
    await settle()
    await reading_done(user)

    assert field(user, "profile-error").text == "No column with dates and times was found." and not exists(user, "analysis-kpis")
    assert exists(user, "profile-error-settings") and field(user, "series-delimiter-profile").value == ","

    field(user, "series-delimiter-profile").set_value("auto")
    await settle()
    await reading_done(user)

    assert exists(user, "analysis-kpis") and not exists(user, "profile-error") and not exists(user, "profile-settings-reset")


async def test_a_wrong_encoding_that_makes_the_file_unreadable_has_a_button_back_to_the_automatic_settings(user: User):
    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, content)

    field(user, "series-encoding-profile").set_value("utf-16")
    await settle()
    await reading_done(user)

    assert exists(user, "profile-error") and not exists(user, "series-delimiter-profile") and not exists(user, "analysis-kpis")
    user.find(marker="profile-settings-reset").click()
    await settle()
    await reading_done(user)

    assert exists(user, "analysis-kpis") and not exists(user, "profile-settings-reset")


async def test_the_button_back_to_the_automatic_settings_takes_every_setting_back(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")
    field(user, "series-sheet-profile").set_value("2022")
    await settle()
    await reading_done(user)
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(2 * 96 * 20 * 0.25))} kWh"

    user.find(marker="profile-settings-reset").click()
    await settle()
    await reading_done(user)

    assert field(user, "series-sheet-profile").value == "2023" and not exists(user, "profile-settings-reset")
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(3 * 96 * 30 * 0.25))} kWh"


async def test_the_sheet_and_the_settings_are_in_the_language_of_the_page(user: User):
    await to_profile(user, "?area=profile&lang=de")
    await upload(user, workbook_bytes(), "jahre.xlsx")

    german = Translator("de")
    assert field(user, "series-sheet-profile").props["label"] == german("series.sheet")
    assert "Es wurde das Blatt '2023' gelesen" in texts(user, "profile-note-sheet_info")[0]
    assert german("series.settings.heading") != "series.settings.heading"


async def test_what_was_chosen_for_one_sheet_is_forgotten_when_another_sheet_is_chosen(user: User):
    import io

    import pandas as pd
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    new = book.create_sheet("Neu")
    new.append(["Zeitstempel", "Last A kW", "Last B kW"])
    old = book.create_sheet("Alt")
    old.append(["Zeitstempel", "Wirkleistung kW"])
    for stamp in pd.date_range("2024-02-05", periods=3 * 96, freq="15min"):
        new.append([stamp.to_pydatetime(), 30.0, 10.0])
    for stamp in pd.date_range("2024-02-05", periods=96, freq="15min"):
        old.append([stamp.to_pydatetime(), 20.0])
    buffer = io.BytesIO()
    book.save(buffer)
    await to_profile(user)
    await upload(user, buffer.getvalue(), "zwei_blaetter.xlsx")
    assert field(user, "series-sheet-profile").value == "Neu" and exists(user, "profile-ask-column")

    field(user, "profile-ask-column").set_value("Last A kW")
    await apply(user)
    assert exists(user, "analysis-kpis")

    field(user, "series-sheet-profile").set_value("Alt")
    await settle()
    await reading_done(user)

    assert not exists(user, "profile-error") and exists(user, "analysis-kpis")             # the column 'Last A kW' is not asked for again
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(96 * 20 * 0.25))} kWh"


# ---------------------------------------------------------------------------
# the sheet in the row of the file, and what is on each sheet
# ---------------------------------------------------------------------------

def inside(user, marker, container_marker):
    """True if the element with the marker is somewhere in the element with the other marker."""

    element, container = field(user, marker), field(user, container_marker)
    while element is not None:
        if element is container:
            return True
        slot = getattr(element, "parent_slot", None)
        element = slot.parent if slot is not None else None

    return False


async def sheets_loaded(user: User):
    for _ in range(50):
        if exists(user, "profile-sheets-table"):
            break
        await asyncio.sleep(0.2)
    await settle()


async def test_the_sheet_selector_is_in_the_row_of_the_file_and_only_there_and_in_sight_in_every_tab(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")

    assert len(user.find(marker="series-sheet-profile").elements) == 1
    assert inside(user, "series-sheet-profile", "profile-file-card") and not inside(user, "series-sheet-profile", "analysis-panel-quality")
    field(user, "analysis-tabs").set_value("peaks")
    await settle()
    assert exists(user, "series-sheet-profile") and field(user, "series-sheet-profile").value == "2023"


async def test_the_overview_of_the_sheets_is_there_for_a_workbook_with_several_sheets_and_closed_at_first(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")

    assert exists(user, "profile-sheets") and field(user, "profile-sheets").value is False
    assert not exists(user, "profile-sheets-table") and not exists(user, "profile-sheets-loading")


async def test_a_csv_file_has_no_overview_of_sheets(user: User):
    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, content)

    assert not exists(user, "profile-sheets") and not exists(user, "series-sheet-profile")


async def test_opening_the_overview_reads_the_sheets_and_shows_what_each_holds_and_which_one_is_analysed(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")

    field(user, "profile-sheets").set_value(True)
    await settle()
    await sheets_loaded(user)

    rows = field(user, "profile-sheets-table").rows
    assert [row["sheet"] for row in rows] == ["Info", "2022", "2023"]
    assert rows[0]["note"] == "cannot be read" and rows[1] == {
        "sheet": "2022", "rows": "192", "columns": "1", "period": "2022-02-05 – 2022-02-06", "step": "15 minutes", "note": ""}
    assert rows[2]["note"] == "analysed now" and rows[2]["rows"] == "288" and field(user, "profile-sheets").value is True
    assert "Choose a sheet above to analyse it." in texts(user, "profile-sheets")[0]


async def test_another_sheet_moves_the_mark_and_keeps_the_box_open_without_reading_the_sheets_again(user: User, monkeypatch):
    calls = []
    original = ProfileSession.load_sheet_overview

    def counting(self):
        calls.append(1)
        return original(self)

    monkeypatch.setattr(ProfileSession, "load_sheet_overview", counting)
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")
    field(user, "profile-sheets").set_value(True)
    await settle()
    await sheets_loaded(user)
    assert len(calls) == 1

    field(user, "series-sheet-profile").set_value("2022")
    await settle()
    await reading_done(user)
    await sheets_loaded(user)

    rows = field(user, "profile-sheets-table").rows
    assert [row["note"] for row in rows] == ["cannot be read", "analysed now", ""] and field(user, "profile-sheets").value is True
    assert len(calls) == 1 and texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(2 * 96 * 20 * 0.25))} kWh"


async def test_a_change_of_how_the_file_is_read_makes_the_sheets_be_read_again_when_the_box_is_open(user: User, monkeypatch):
    calls = []
    original = ProfileSession.load_sheet_overview

    def counting(self):
        calls.append(1)
        return original(self)

    monkeypatch.setattr(ProfileSession, "load_sheet_overview", counting)
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")
    field(user, "profile-sheets").set_value(True)
    await settle()
    await sheets_loaded(user)

    field(user, "series-decimal-profile").set_value(",")
    await settle()
    await reading_done(user)
    await sheets_loaded(user)

    assert len(calls) == 2


async def test_a_sheet_that_cannot_be_read_can_be_chosen_and_the_selector_stays_so_that_the_visitor_can_go_back(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")

    field(user, "series-sheet-profile").set_value("Info")
    await settle()
    await reading_done(user)

    assert exists(user, "profile-error") and not exists(user, "analysis-kpis")
    assert field(user, "series-sheet-profile").value == "Info" and field(user, "series-sheet-profile").options == ["Info", "2022", "2023"]
    assert exists(user, "profile-sheets") and exists(user, "profile-settings-reset")

    field(user, "series-sheet-profile").set_value("2023")
    await settle()
    await reading_done(user)

    assert exists(user, "analysis-kpis") and not exists(user, "profile-error")
    assert texts(user, "analysis-kpi-energy")[1] == f"{EN.integer(round(3 * 96 * 30 * 0.25))} kWh"


async def test_the_overview_of_the_sheets_in_the_error_state_still_lists_all_the_sheets(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")
    field(user, "series-sheet-profile").set_value("Info")
    await settle()
    await reading_done(user)

    field(user, "profile-sheets").set_value(True)
    await settle()
    await sheets_loaded(user)

    rows = field(user, "profile-sheets-table").rows
    assert [row["sheet"] for row in rows] == ["Info", "2022", "2023"] and rows[2]["rows"] == "288" and all("analysed now" not in row["note"] for row in rows[1:])


async def test_when_the_sheets_cannot_be_worked_out_the_page_goes_on_without_the_overview(user: User, monkeypatch, caplog):
    def broken(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(ProfileSession, "load_sheet_overview", broken)
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")

    field(user, "profile-sheets").set_value(True)
    await settle()
    await sheets_loaded(user)

    assert field(user, "profile-sheets-table").rows == [] and exists(user, "analysis-kpis") and exists(user, "series-sheet-profile")
    assert "The sheets of the file could not be read" in caplog.text
    caplog.clear()


async def test_the_overview_of_the_sheets_is_in_german_for_a_german_page(user: User):
    await to_profile(user, "?area=profile&lang=de")
    await upload(user, workbook_bytes(), "jahre.xlsx")

    field(user, "profile-sheets").set_value(True)
    await settle()
    await sheets_loaded(user)

    rows = field(user, "profile-sheets-table").rows
    assert texts(user, "profile-sheets")[0].startswith("Jedes Blatt der Datei.") and field(user, "profile-sheets").props["label"] == "Was auf den Blättern steht"
    assert [column["label"] for column in field(user, "profile-sheets-table").columns][:3] == ["Blatt", "Zeilen", "Spalten mit Zahlen"]
    assert rows[1]["period"] == "05.02.2022 – 06.02.2022" and rows[2]["note"] == "wird ausgewertet" and rows[0]["note"] == "nicht lesbar"


# ---------------------------------------------------------------------------
# what the file contains, as soon as it is loaded
# ---------------------------------------------------------------------------

async def test_what_the_file_contains_is_shown_as_soon_as_it_is_loaded_with_its_columns_and_the_first_10_rows(user: User):
    content, values = a_file(**THREE_WEEKS)
    await loaded(user, content)

    assert exists(user, "profile-contents") and field(user, "profile-contents").value is True
    columns = field(user, "profile-columns").rows
    assert len(columns) == 1 and columns[0]["values"] == EN.integer(21 * 96) and columns[0]["note"] == "analysed now"
    assert len(field(user, "series-preview-profile").rows) == 10
    assert "Preview: 2,016 rows, 2 columns. The first rows are shown." in texts(user, "profile-contents")
    assert any("time step 15 minutes" in line for line in texts(user, "profile-contents"))


async def test_the_columns_say_what_their_names_look_like_and_which_one_is_analysed(user: User):
    await to_profile(user)
    await upload(user, several_columns_file(), "zeitreihen.csv")
    assert [row["note"] for row in field(user, "profile-columns").rows] == ["", "", "", "", ""]                # nothing is analysed yet

    field(user, "profile-ask-column").set_value("strom_hoch_kwh")
    await apply(user)

    rows = field(user, "profile-columns").rows
    assert [row["column"] for row in rows] == ["temperatur_aussen_c", "pv_kw_je_kwp_ost", "strom_niedrig_kwh", "strom_basis_kwh", "strom_hoch_kwh"]
    assert [row["kind"] for row in rows] == ["not recognised", "PV system", "Electricity demand", "Electricity demand", "Electricity demand"]
    assert [row["note"] for row in rows] == ["", "", "", "", "analysed now"]
    assert [column["label"] for column in field(user, "profile-columns").columns] == ["Column", "Values", "Looks like", "Note"]


async def test_the_contents_follow_the_sheet_that_is_chosen(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")
    assert field(user, "profile-columns").rows[0]["values"] == "288" and len(field(user, "series-preview-profile").rows) == 10
    before = field(user, "series-preview-profile").rows[0]

    field(user, "series-sheet-profile").set_value("2022")
    await settle()
    await reading_done(user)

    assert field(user, "profile-columns").rows[0]["values"] == "192"
    assert field(user, "series-preview-profile").rows[0] != before and "05.02.2022" in field(user, "series-preview-profile").rows[0]["0"]


async def test_a_visitor_who_closes_the_box_finds_it_closed_after_the_page_is_drawn_again(user: User):
    await to_profile(user)
    await upload(user, workbook_bytes(), "jahre.xlsx")
    field(user, "profile-contents").set_value(False)
    await settle()

    field(user, "series-sheet-profile").set_value("2022")
    await settle()
    await reading_done(user)

    assert field(user, "profile-contents").value is False and exists(user, "profile-columns")


async def test_the_contents_say_when_the_date_and_the_time_of_day_were_in_two_columns(user: User):
    from tests.test_shared_file import two_column_file

    content, _ = two_column_file()
    await to_profile(user)
    await upload(user, content, "netz.csv")

    lines = texts(user, "profile-contents")
    assert any("time of day in the column 'Uhrzeit'" in line for line in lines) and any("time step 15 minutes" in line for line in lines)
    assert [row["column"] for row in field(user, "profile-columns").rows] == ["Wirkleistung kW"]


async def test_the_contents_are_there_for_a_file_that_asks_a_question_and_for_one_that_has_an_error_and_not_for_one_that_cannot_be_read(user: User):
    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, content)

    field(user, "series-delimiter-profile").set_value(",")                              # a profile error, the file is still readable
    await settle()
    await reading_done(user)
    assert exists(user, "profile-error") and exists(user, "profile-contents") and exists(user, "series-preview-profile")

    user.find(marker="profile-settings-reset").click()
    await settle()
    await reading_done(user)
    field(user, "series-encoding-profile").set_value("utf-16")                          # the file cannot be read
    await settle()
    await reading_done(user)

    assert exists(user, "profile-error") and not exists(user, "profile-contents")


async def test_the_contents_are_in_german_for_a_german_page(user: User):
    await loaded(user, query="?area=profile&lang=de")

    german = Translator("de")
    assert field(user, "profile-contents").props["label"] == "Was die Datei enthält"
    assert [column["label"] for column in field(user, "profile-columns").columns] == ["Spalte", "Werte", "Sieht aus wie", "Hinweis"]
    assert field(user, "profile-columns").rows[0]["note"] == german("profile.sheets.current") == "wird ausgewertet"
    assert any(line.startswith("Vorschau:") for line in texts(user, "profile-contents"))


# ---------------------------------------------------------------------------
# the hourly profile for the optimization
# ---------------------------------------------------------------------------

def without_hours(content, hours):
    """The file without the lines of some hours (a gap in the profile): `hours` are texts like '06.02.2024 10'."""

    lines = content.decode("utf-8").splitlines()

    return ("\n".join(line for line in lines if not any(line.startswith(hour + ":") for hour in hours)) + "\n").encode("utf-8")


async def open_prepare(user: User):
    field(user, "analysis-tabs").set_value("prepare")
    await settle()


async def area_is(user: User, key):
    for _ in range(50):
        if field(user, "area-bar").value == key:
            break
        await asyncio.sleep(0.2)
    await settle()


async def test_the_hourly_profile_has_its_own_tab_after_the_peaks_that_is_built_only_when_it_is_opened(user: User):
    await loaded(user)

    assert [field(user, f"analysis-tab-{name}").props["label"] for name in ("overview", "patterns", "peaks", "prepare", "quality")] == [
        "Overview", "Usage patterns", "Peaks", "For the optimization", "Data quality"]
    assert not exists(user, "prepare-intro")

    await open_prepare(user)

    assert exists(user, "prepare-intro") and exists(user, "prepare-verdict") and exists(user, "prepare-cards")


async def test_the_hourly_profile_of_a_file_without_gaps_is_fine_and_says_its_period_energy_and_both_peaks(user: User):
    await loaded(user)
    await open_prepare(user)

    assert texts(user, "prepare-verdict") == ["Fine: the profile can be used as it is."]
    assert texts(user, "prepare-card-period") == ["Period", "2024-02-05 – 2024-02-25", "504 hours"]
    assert texts(user, "prepare-card-energy") == ["Energy", "15,363 kWh", "In the file for these days: 15,363 kWh"]
    assert texts(user, "prepare-card-peak")[0] == "Highest hour" and "Highest value of the file (15 minutes): 43.7 kW" in texts(user, "prepare-card-peak")[2]
    assert texts(user, "prepare-card-repaired") == ["Repaired hours", "0 (0 %)", "No gaps"]
    assert not exists(user, "prepare-clock") and len(field(user, "analysis-prepare").figure["data"]) == 1


async def test_repaired_hours_are_counted_marked_in_the_chart_and_shown_as_repaired(user: User):
    content, _ = a_file(**THREE_WEEKS)
    gappy = without_hours(content, [f"{day:02d}.02.2024 10" for day in range(6, 18)])                    # 12 hours, one by one: 2.4 %
    await loaded(user, gappy)
    await open_prepare(user)

    assert texts(user, "prepare-verdict") == ["Usable: some hours were repaired (see the figures and the chart)."]
    assert texts(user, "prepare-card-repaired")[1] == "12 (2.4 %)" and texts(user, "prepare-card-repaired")[2].startswith("12 by a straight line, 0 by the typical value")
    traces = field(user, "analysis-prepare").figure["data"]
    assert [trace["name"] for trace in traces] == ["Hourly mean", "Repaired hours"] and len(traces[1]["x"]) == 12


async def test_a_gap_of_four_hours_is_filled_with_the_typical_value_and_counted_so(user: User):
    content, _ = a_file(**THREE_WEEKS)
    gappy = without_hours(content, [f"14.02.2024 {hour:02d}" for hour in (8, 9, 10, 11)])
    await loaded(user, gappy)
    await open_prepare(user)

    assert texts(user, "prepare-card-repaired") == [
        "Repaired hours", "4 (0.8 %)", "0 by a straight line, 4 by the typical value, longest gap 4 h"]
    assert texts(user, "prepare-verdict") == ["Fine: the profile can be used as it is."]                 # up to 2 % is fine


async def test_a_profile_that_cannot_be_made_hourly_says_why_and_has_no_buttons(user: User):
    text, _ = two_years()
    await loaded(user, text.encode())
    field(user, "analysis-year").set_value("all")
    await settle()
    await reading_done(user)

    await open_prepare(user)

    assert field(user, "prepare-error").text == "The period has 17520 hours, but the optimization takes 8784 at most. Choose one year in the settings above."
    assert "Not usable as it is." in texts(user, "prepare-refused") and exists(user, "prepare-intro")
    assert not exists(user, "prepare-use") and not exists(user, "prepare-download") and not exists(user, "prepare-verdict")


async def test_choosing_a_year_after_a_refusal_makes_the_hourly_profile(user: User):
    text, _ = two_years()
    await loaded(user, text.encode())
    field(user, "analysis-year").set_value("all")
    await settle()
    await reading_done(user)
    await open_prepare(user)
    assert exists(user, "prepare-refused")

    field(user, "analysis-year").set_value("2022")
    await settle()
    await reading_done(user)

    assert exists(user, "prepare-verdict") and not exists(user, "prepare-refused")
    assert texts(user, "prepare-card-period")[2] == "8,760 hours" and field(user, "analysis-tabs").value == "prepare"


async def test_the_hourly_profile_goes_to_the_card_of_the_optimization_as_the_demand_in_kw(user: User):
    await loaded(user)
    await open_prepare(user)

    user.find(marker="prepare-use").click()
    await area_is(user, "optimization")

    assert exists(user, "series-bulk-prepare") and "Lastgang_hourly.csv" in texts(user, "series-bulk-prepare")[0]
    user.find(marker="series-bulk-add-components").click()
    await settle()
    assert field(user, "series-bulk-map-demand").value == "load_kw"
    user.find(marker="series-bulk-use").click()
    await settle()
    assert exists(user, "series-bulk-absolute")


async def test_the_hourly_profile_can_be_downloaded_with_the_flags_of_the_repaired_hours(user: User, monkeypatch):
    from nicegui import ui

    content, _ = a_file(**THREE_WEEKS)
    await loaded(user, without_hours(content, ["06.02.2024 10"]))
    await open_prepare(user)
    calls = []                                                  # after the page is open: NiceGUI puts its own stand-in there when it opens
    monkeypatch.setattr(ui.download, "content", lambda content, filename=None, media_type="": calls.append((content, filename, media_type)))

    user.find(marker="prepare-download").click()
    await settle()

    data, filename, media_type = calls[0]
    lines = data.decode("utf-8").splitlines()
    assert filename == "Lastgang_hourly.csv" and media_type == "text/csv" and lines[0] == "time,load_kw,repaired" and len(lines) == 505
    assert lines[1 + 24 + 10].endswith(",1") and lines[1 + 24 + 11].endswith(",0")        # the 6th of February 10:00 was repaired, 11:00 was not


async def test_the_hourly_tab_is_in_german_for_a_german_page(user: User, monkeypatch):
    from nicegui import ui

    await loaded(user, query="?area=profile&lang=de")
    assert field(user, "analysis-tab-prepare").props["label"] == "Für die Optimierung"

    await open_prepare(user)
    calls = []
    monkeypatch.setattr(ui.download, "content", lambda content, filename=None, media_type="": calls.append((content, filename, media_type)))
    user.find(marker="prepare-download").click()
    await settle()

    assert texts(user, "prepare-verdict") == ["In Ordnung: das Profil kann so benutzt werden."]
    assert texts(user, "prepare-card-period")[2] == "504 Stunden" and calls[0][1] == "Lastgang_stunden.csv"
    assert texts(user, "prepare-intro")[1].startswith("Die Optimierung rechnet mit Stundenwerten.")


# ---------------------------------------------------------------------------
# the PDF report of the analysis
# ---------------------------------------------------------------------------

async def test_the_page_has_a_button_for_the_pdf_report_once_the_profile_is_analysed_and_not_before(user: User):
    await to_profile(user)
    assert not exists(user, "profile-report")
    await upload(user, a_file(columns=("Last A kW", "Last B kW"))[0], "zwei.csv")
    assert not exists(user, "profile-report")                                    # the file asks for the column first

    await loaded(user)

    assert exists(user, "profile-report") and field(user, "profile-report").text == "Download the PDF report"


async def test_the_button_gives_the_report_as_a_pdf_named_after_the_file(user: User, monkeypatch):
    pytest.importorskip("reportlab")
    pytest.importorskip("matplotlib")
    from nicegui import ui

    await loaded(user)
    calls = []                                                  # after the page is open: NiceGUI puts its own stand-in there when it opens
    monkeypatch.setattr(ui.download, "content", lambda content, filename=None, media_type="": calls.append((content, filename, media_type)))

    user.find(marker="profile-report").click()
    for _ in range(100):
        if calls:
            break
        await asyncio.sleep(0.2)

    content, filename, media_type = calls[0]
    assert content[:5] == b"%PDF-" and filename == "Lastgang_load_profile_report.pdf" and media_type == "application/pdf"
    assert not field(user, "profile-report").props.get("loading") and field(user, "profile-report").enabled


async def test_the_report_is_in_german_for_a_german_page(user: User, monkeypatch):
    pytest.importorskip("reportlab")
    pytest.importorskip("matplotlib")
    from nicegui import ui

    await loaded(user, query="?area=profile&lang=de")
    assert field(user, "profile-report").text == "PDF-Bericht herunterladen"
    calls = []
    monkeypatch.setattr(ui.download, "content", lambda content, filename=None, media_type="": calls.append((content, filename, media_type)))

    user.find(marker="profile-report").click()
    for _ in range(100):
        if calls:
            break
        await asyncio.sleep(0.2)

    assert calls[0][1] == "Lastgang_lastprofil_bericht.pdf" and b"LASTPROFIL-BERICHT" not in calls[0][0][:10]


async def test_when_the_report_cannot_be_made_the_visitor_is_told_and_the_page_goes_on(user: User, monkeypatch, caplog):
    from nicegui import ui

    import frontend_nicegui.profile_report_pdf as report_module

    def broken(session, tr, today=None):
        raise RuntimeError("the drawing went wrong")

    await loaded(user)
    monkeypatch.setattr(report_module, "build_profile_pdf", broken)
    calls = []
    monkeypatch.setattr(ui.download, "content", lambda content, filename=None, media_type="": calls.append(content))

    user.find(marker="profile-report").click()
    for _ in range(100):
        if user.notify.contains("The report could not be created."):
            break
        await asyncio.sleep(0.05)

    assert user.notify.contains("The report could not be created.") and calls == []
    assert not user.notify.contains("the drawing went wrong")             # the details are not for the visitor ...
    assert "the drawing went wrong" in caplog.text                        # ... but for the developers
    caplog.clear()                                                        # the log entry is expected here
    assert exists(user, "analysis-kpis") and field(user, "profile-report").enabled and not field(user, "profile-report").props.get("loading")