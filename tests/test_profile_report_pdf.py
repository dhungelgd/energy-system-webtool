"""The PDF of the report of a load profile: that it is made, what is on its pages, and that it still works when something is missing."""

import io
import time

import pytest

pytest.importorskip("reportlab")
pytest.importorskip("matplotlib")
pypdf = pytest.importorskip("pypdf")

from datetime import date  # noqa: E402

from backend.i18n import Translator  # noqa: E402
from frontend_nicegui.profile_report_pdf import build_profile_pdf, profile_report_file_name  # noqa: E402
from frontend_nicegui.profile_session import ProfileSession  # noqa: E402
from tests.test_load_analysis import a_year, week  # noqa: E402
from tests.test_load_profile import render  # noqa: E402
from tests.test_profile_session import two_years  # noqa: E402

DE, EN = Translator("de"), Translator("en")
TODAY = date(2026, 11, 19)


def session_of(series, step="15min", name="Lastgang.csv"):
    session = ProfileSession(render(series.index.tz_localize(None), series.to_numpy(), step=step).encode(), name)
    session.read()

    return session


@pytest.fixture(scope="module")
def three_weeks():
    return session_of(week("15min", days=21, spike=False)[0])


@pytest.fixture(scope="module")
def pdf_en(three_weeks):
    return build_profile_pdf(three_weeks, EN, TODAY)


def pages(pdf):
    return pypdf.PdfReader(io.BytesIO(pdf)).pages


def text_of(pdf, number=None):
    found = pages(pdf)

    return found[number].extract_text() if number is not None else "\n".join(page.extract_text() for page in found)


def squash(text):
    return " ".join(text.split())


def test_the_report_is_a_pdf_with_the_name_of_the_file_as_its_title_and_a_few_pages(pdf_en):
    information = pypdf.PdfReader(io.BytesIO(pdf_en)).metadata

    assert pdf_en[:5] == b"%PDF-" and information.title == "Lastgang" and information.subject == "Analysis of a load profile"
    assert 4 <= len(pages(pdf_en)) <= 9 and len(pdf_en) < 3_000_000


def test_the_first_page_has_the_tag_the_title_the_facts_and_the_key_figures(pdf_en):
    first = squash(text_of(pdf_en, 0))

    for expected in ("LOAD PROFILE REPORT · 2026-11-19", "Lastgang", "Analysis of a load profile", "2023-02-06 – 2023-02-26", "15 minutes",
                     "Bavaria", "Key figures", "19,680 kWh", "100 kW", "39 %", "Energy in the period"):
        assert expected in first, expected
    assert "Page 1" in first and "Load profile report" in first


def test_every_section_and_the_table_of_what_a_limit_would_cut_are_in_the_text(pdf_en):
    everything = squash(text_of(pdf_en))

    for heading in ("The load over time", "Usage patterns", "Peaks and what a limit would cut", "Observations",
                    "Data quality and assumptions", "For the optimization", "What a limit would cut", "Assumptions of the analysis"):
        assert heading in everything, heading
    for figure in ("98 kW (98 %)", "240 kWh", "2,400 kWh", "Fine: the profile can be used as it is.", "Holidays of Bavaria"):
        assert figure in everything, figure


def test_the_charts_are_pictures_on_the_pages_one_for_each_chart_and_the_logos_on_every_page(pdf_en):
    found = pages(pdf_en)
    images = sum(len(list(page.images)) for page in found)
    logos = len(found)

    assert images - logos >= 7                                   # the profile, typical days, duration, months, heat map, seasons, weekdays


def test_every_page_has_its_number_in_the_foot_line(pdf_en):
    for number, page in enumerate(pages(pdf_en), start=1):
        assert f"Page {number}" in squash(page.extract_text())


def test_the_report_is_in_german_for_a_german_reader_and_the_file_name_follows(three_weeks):
    pdf = build_profile_pdf(three_weeks, DE, TODAY)
    everything = squash(text_of(pdf))

    assert "LASTPROFIL-BERICHT · 19.11.2026" in everything and "Kennzahlen" in everything and "Seite 1" in everything
    assert "Spitzen und was eine Grenze kappen würde" in everything and "Bayern" in everything and "2.400 kWh" in everything
    assert profile_report_file_name("Lastgang.csv", DE) == "Lastgang_lastprofil_bericht.pdf"


def test_the_file_name_of_the_report_is_made_of_the_name_of_the_file_without_signs_that_a_file_name_cannot_have():
    assert profile_report_file_name("Lastgang.csv", EN) == "Lastgang_load_profile_report.pdf"
    assert profile_report_file_name("Werk Halle (2025).xlsx", EN) == "Werk_Halle_2025_load_profile_report.pdf"
    assert profile_report_file_name("...", EN) == "report_load_profile_report.pdf"


def test_a_year_of_quarter_hours_gives_a_report_of_a_few_pages_in_a_few_seconds_with_every_chart():
    session = session_of(a_year(level=40.0)[0])

    started = time.perf_counter()
    pdf = build_profile_pdf(session, EN, TODAY)
    seconds = time.perf_counter() - started

    found = pages(pdf)
    assert 5 <= len(found) <= 9 and len(pdf) < 3_000_000 and seconds < 30
    assert sum(len(list(page.images)) for page in found) - len(found) >= 7


def test_a_profile_that_cannot_be_made_hourly_still_gives_a_report_that_says_why():
    text, _ = two_years()
    session = ProfileSession(text.encode(), "zwei_jahre.csv")
    session.read()
    session.choose_analysis(year=None)
    session.analyse()

    everything = squash(text_of(build_profile_pdf(session, EN, TODAY)))

    assert "Not usable as it is." in everything and "Choose one year in the settings above." in everything and "Key figures" in everything


def test_a_profile_with_repaired_hours_has_the_chart_of_the_hourly_profile():
    series, _ = week("60min", days=21, spike=False)
    gappy = series.copy()
    gappy.iloc[[34, 200, 201, 202]] = float("nan")
    clean = build_profile_pdf(session_of(series, "60min"), EN, TODAY)
    repaired = build_profile_pdf(session_of(gappy, "60min"), EN, TODAY)

    count = lambda pdf: sum(len(list(page.images)) for page in pages(pdf))                    # noqa: E731
    assert count(repaired) == count(clean) + 1 and "The hourly profile" in squash(text_of(repaired)) and "The hourly profile" not in squash(text_of(clean))