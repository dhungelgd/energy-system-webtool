"""What the PDF report of a load profile says: its sections, cards, tables and charts, as plain data (no PDF here)."""

import re
from datetime import date

import pytest

from backend.hourly_profile import HourlyError
from backend.i18n import Translator
from frontend_nicegui.profile_report import CAP_SHARES, ReportSource, build_profile_report, quality_rows, source_of
from frontend_nicegui.profile_session import ProfileSession
from frontend_nicegui.report_data import Cards, ChartRef, Paragraph, Table
from tests.test_load_analysis import week
from tests.test_load_profile import render

DE, EN = Translator("de"), Translator("en")
TODAY = date(2026, 11, 19)


def session_of_week(days=21, freq="15min", name="Lastgang.csv", **choices):
    series, _ = week(freq, days=days, spike=False)
    session = ProfileSession(render(series.index.tz_localize(None), series.to_numpy(), step=freq).encode(), name)
    session.read()
    if choices:
        session.choose_analysis(**choices)
        session.analyse()

    return session


def report_of(session, tr=EN):
    return build_profile_report(source_of(session), tr, TODAY, session.analysis_choices)


def blocks(section, kind):
    return [block for block in section.blocks if isinstance(block, kind)]


def section(report, heading):
    return next(found for found in report.sections if found.heading == heading)


@pytest.fixture(scope="module")
def report():
    return report_of(session_of_week())


# ---------------------------------------------------------------------------
# the cover and the order of the sections
# ---------------------------------------------------------------------------

def test_the_cover_has_the_tag_with_the_date_the_name_of_the_file_and_the_period_the_step_and_the_region(report):
    assert report.tag == "LOAD PROFILE REPORT · 2026-11-19" and report.title == "Lastgang" and report.subtitle == "Analysis of a load profile"
    assert report.facts == [("Period", "2023-02-06 – 2023-02-26"), ("Time step", "15 minutes"), ("Holidays of", "Bavaria")]
    assert report.footer == "DecarbCompany | Hochschule Kempten | ILE & IEAT | Load profile report" and report.page_word == "Page"
    assert report.language == "en"


def test_the_title_has_spaces_for_the_underscores_of_the_file_name_so_that_it_breaks_between_words():
    report = report_of(session_of_week(name="werk_halle_2025.csv"))

    assert report.title == "werk halle 2025"


def test_the_sections_are_in_the_order_that_a_reader_needs(report):
    assert [found.heading for found in report.sections] == [
        "Key figures", "The load over time", "Usage patterns", "Peaks and what a limit would cut", "Observations",
        "Data quality and assumptions", "For the optimization"]
    assert [found.new_page for found in report.sections] == [False, False, True, False, False, False, False]
    assert report.sections[1].big is True


# ---------------------------------------------------------------------------
# the key figures, the charts, the peaks
# ---------------------------------------------------------------------------

def test_the_key_figures_are_the_cards_of_the_page_with_a_table_that_says_what_each_figure_means(report):
    found = section(report, "Key figures")
    cards = blocks(found, Cards)[0].cards
    meaning = blocks(found, Table)[0].data

    assert [(card.title, card.value) for card in cards] == [
        ("Energy in the period", "19,680 kWh"), ("Peak load", "100 kW"), ("Base load (95 % value)", "20 kW"),
        ("Base load (night)", "20 kW"), ("Hours of use", "–"), ("Load factor", "39 %")]
    assert meaning.columns == ["Figure", "What it means"] and [row[0] for row in meaning.rows] == [card.title for card in cards]
    assert all(row[1] for row in meaning.rows)


def test_the_charts_are_the_charts_of_the_page_in_the_same_order_with_their_titles(report):
    over_time = [(block.kind, block.title) for block in blocks(section(report, "The load over time"), ChartRef)]
    patterns = [(block.kind, block.title) for block in blocks(section(report, "Usage patterns"), ChartRef)]

    assert over_time == [("profile", "The profile over time"), ("typical", "Typical days"), ("duration", "Duration curve"), ("monthly", "Months")]
    assert patterns == [("heatmap", "Load over the period"), ("seasonal", "Typical days by season"), ("weekday", "Mean load by weekday")]
    assert "Drag" not in " ".join(block.note for found in report.sections for block in found.blocks if isinstance(block, ChartRef))      # paper


def test_a_profile_of_more_than_two_weeks_says_that_it_is_drawn_as_daily_values_and_a_shorter_one_says_its_time_step(report):
    short = report_of(session_of_week(days=7))

    assert blocks(section(report, "The load over time"), ChartRef)[0].note == (
        "Drawn as the mean and the highest value of each day: on paper nobody can zoom in.")
    assert blocks(section(short, "The load over time"), ChartRef)[0].note == "Every value of the file, one point for each time step (15 minutes)."


def test_the_highest_peaks_are_the_table_of_the_page(report):
    found = section(report, "Peaks and what a limit would cut")
    peaks = blocks(found, Table)[0]

    assert peaks.title == "Highest peaks" and peaks.data.columns == ["#", "Date", "Time", "Power (kW)", "Type of day", "Season"]
    assert len(peaks.data.rows) == 5 and peaks.data.rows[0][3] == "100" and peaks.data.rows[0][4] == "Workday"


def test_the_table_of_what_a_limit_would_cut_has_a_row_for_each_limit_with_figures_that_can_be_checked_by_hand(report):
    cut = blocks(section(report, "Peaks and what a limit would cut"), Table)[1]

    # 15 workdays of 8 hours at 100 kW and 20 kW otherwise: a limit of 98 kW cuts 2 kW in 120 hours (240 kWh) on 15 days, 8 hours in a row
    assert CAP_SHARES == (98, 95, 90, 80) and cut.title == "What a limit would cut"
    assert cut.data.columns == [
        "Limit", "The peak is cut by", "Hours above the limit", "Energy above the limit", "Days with values above the limit",
        "Longest time in a row above the limit"]
    assert cut.data.rows == [
        ["98 kW (98 %)", "2 kW", "120 h", "240 kWh", "15", "8 h"], ["95 kW (95 %)", "5 kW", "120 h", "600 kWh", "15", "8 h"],
        ["90 kW (90 %)", "10 kW", "120 h", "1,200 kWh", "15", "8 h"], ["80 kW (80 %)", "20 kW", "120 h", "2,400 kWh", "15", "8 h"]]


def test_the_observations_are_the_hints_of_the_page_and_a_profile_without_any_says_so():
    found = section(report_of(session_of_week()), "Observations")
    assert len(found.blocks) >= 2 and all(isinstance(block, Paragraph) and block.style == "note" for block in found.blocks)

    source = source_of(session_of_week())
    source.analysis.hints.clear()
    none = section(build_profile_report(source, EN, TODAY, {}), "Observations")

    assert [(block.text, block.style) for block in none.blocks] == [("The analysis has no special observations.", "small")]


# ---------------------------------------------------------------------------
# the quality, the assumptions, the optimization
# ---------------------------------------------------------------------------

def test_what_was_read_is_the_same_as_on_the_page_and_the_notes_follow_with_their_weight(report):
    from frontend_nicegui.profile_view import facts

    session = session_of_week()
    found = section(report, "Data quality and assumptions")
    table = blocks(found, Table)[0].data

    assert quality_rows(session.profile, EN) == [(label, value) for _, label, value in facts(session.profile, EN)]
    assert table.columns == ["What was read", "Value"] and [tuple(row) for row in table.rows] == quality_rows(session.profile, EN)
    notes = blocks(found, Paragraph)
    assert [note.style for note in notes if "less than a year" in note.text] == ["note"]
    assert [note.style for note in notes if "is used as the load" in note.text] == ["small"]


def test_the_assumptions_say_whose_holidays_count_and_mary_s_assumption_only_for_bavaria():
    bavaria = blocks(section(report_of(session_of_week()), "Data quality and assumptions"), Table)[1]
    saxony = blocks(section(report_of(session_of_week(state="SN")), "Data quality and assumptions"), Table)[1]
    no = blocks(section(report_of(session_of_week(catholic_municipality=False)), "Data quality and assumptions"), Table)[1]

    assert bavaria.title == "Assumptions of the analysis" and bavaria.data.rows == [
        ["Holidays of", "Bavaria"], ["Mary's Assumption (August 15) is a holiday here", "yes"]]
    assert saxony.data.rows == [["Holidays of", "Saxony"]]
    assert no.data.rows[1] == ["Mary's Assumption (August 15) is a holiday here", "no"]


def test_the_hourly_profile_is_in_the_report_with_its_verdict_and_cards_and_a_chart_only_if_something_was_repaired(report):
    found = section(report, "For the optimization")
    cards = blocks(found, Cards)[0].cards

    assert [block.text for block in blocks(found, Paragraph) if block.style == "note"] == ["Fine: the profile can be used as it is."]
    assert [(card.title, card.value) for card in cards] == [
        ("Period", "2023-02-06 – 2023-02-26"), ("Energy", "19,680 kWh"), ("Highest hour", "100 kW"), ("Repaired hours", "0 (0 %)")]
    assert not blocks(found, ChartRef)

    series, _ = week("60min", days=21, spike=False)
    gappy = series.copy()
    gappy.iloc[[34, 200, 201, 202]] = float("nan")
    session = ProfileSession(render(gappy.index.tz_localize(None), gappy.to_numpy(), step="60min").encode(), "x.csv")
    session.read()
    repaired = section(report_of(session), "For the optimization")
    assert [block.kind for block in blocks(repaired, ChartRef)] == ["hourly"] and "red" in blocks(repaired, ChartRef)[0].note


def test_a_profile_that_cannot_be_made_hourly_says_why_and_the_other_sections_are_there_all_the_same():
    session = session_of_week()
    source = source_of(session)
    refused = ReportSource(source.filename, source.profile, source.analysis, source.power, HourlyError("too_long", hours=17544, limit=8784))

    report = build_profile_report(refused, EN, TODAY, {})
    found = section(report, "For the optimization")

    assert blocks(found, Paragraph)[1].text == (
        "Not usable as it is. The period has 17544 hours, but the optimization takes 8784 at most. Choose one year in the settings above.")
    assert not blocks(found, Cards) and len(report.sections) == 7


def test_without_an_answer_for_the_optimization_the_section_is_left_out():
    source = source_of(session_of_week())
    source.hourly = None

    assert "For the optimization" not in [found.heading for found in build_profile_report(source, EN, TODAY, {}).sections]


def test_a_normalized_profile_says_that_it_goes_into_the_optimization_as_shares():
    lines = ["time,anteil"] + [f"2026-01-{day + 1:02d} {hour:02d}:00,{(1 + hour % 4) / 180}" for day in range(3) for hour in range(24)]
    session = ProfileSession(("\n".join(lines) + "\n").encode(), "normiert.csv")
    session.decide(energy_kwh=7200.0)
    session.read()

    found = section(report_of(session), "For the optimization")

    assert any("normalized profile" in block.text for block in blocks(found, Paragraph))


def test_the_clock_change_is_mentioned_only_when_an_hour_was_smoothed():
    from dataclasses import replace

    source = source_of(session_of_week())
    plain = section(build_profile_report(source, EN, TODAY, {}), "For the optimization")
    source.hourly = replace(source.hourly, clock_hours=1)
    smoothed = section(build_profile_report(source, EN, TODAY, {}), "For the optimization")

    assert not any("clock change" in block.text for block in blocks(plain, Paragraph))
    assert [block.text for block in blocks(smoothed, Paragraph) if "clock change" in block.text] == [
        "The clock change is smoothed: the hour that the clocks skip in spring is filled from its neighbours, the one that they repeat in autumn is averaged."]


# ---------------------------------------------------------------------------
# the language and the words
# ---------------------------------------------------------------------------

def test_the_report_is_in_german_for_a_german_reader():
    report = report_of(session_of_week(), DE)

    assert report.tag == "LASTPROFIL-BERICHT · 19.11.2026" and report.subtitle == "Analyse eines Lastprofils" and report.page_word == "Seite"
    assert [found.heading for found in report.sections] == [
        "Kennzahlen", "Die Last im Zeitverlauf", "Verbrauchsmuster", "Spitzen und was eine Grenze kappen würde", "Hinweise",
        "Datenqualität und Annahmen", "Für die Optimierung"]
    assert report.facts == [("Zeitraum", "06.02.2023 – 26.02.2023"), ("Zeitschritt", "15 Minuten"), ("Feiertage von", "Bayern")]
    cut = blocks(section(report, "Spitzen und was eine Grenze kappen würde"), Table)[1]
    assert cut.data.rows[0] == ["98 kW (98 %)", "2 kW", "120 h", "240 kWh", "15", "8 h"] and cut.data.rows[3][3] == "2.400 kWh"


@pytest.mark.parametrize("tr", [EN, DE])
def test_no_text_of_the_report_is_a_key_that_was_not_found(tr):
    report = report_of(session_of_week(), tr)
    texts = [report.tag, report.title, report.subtitle, report.footer, *[value for pair in report.facts for value in pair]]
    for found in report.sections:
        texts.append(found.heading)
        for block in found.blocks:
            if isinstance(block, Paragraph):
                texts.append(block.text)
            elif isinstance(block, Cards):
                texts += [part for card in block.cards for part in (card.title, card.value, card.note)]
            elif isinstance(block, Table):
                texts += [block.title, *block.data.columns, *[cell for row in block.data.rows for cell in row]]
            else:
                texts += [block.title, block.note]

    assert not [text for text in texts if re.fullmatch(r"[a-z_]+(\.[a-z_0-9]+)+", text)]