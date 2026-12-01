"""What the energy management page shows of a test: the plant, four figures, a table, three charts and the course as a CSV file."""

import csv
import io

import numpy as np
import pytest

from backend.i18n import ENGLISH, Translator
from backend.rolling_horizon import CASES, FORESIGHT, NO_STORAGE, PERFECT, ROLLING, RULE, backtest
from frontend_nicegui.em_result import (
    CASE_COLORS,
    CASE_TEXTS,
    FORECAST_TEXTS,
    TABLE_COLUMNS,
    case_rows,
    csv_text,
    cumulative_figure,
    level_figure,
    money,
    percent,
    plant_rows,
    savings_figure,
    summary_items,
    summary_text,
)
from tests.test_rolling_horizon import evening_cheap_morning_dear, plant_of

DE = Translator("de")


@pytest.fixture(scope="module")
def hand_case():
    """Two days, 10 kW all the time, a battery of 40 kWh that starts empty, a price that is 0.40 from 0:00 to 6:00, 0.05 from 20:00 to 24:00 and 0.20
    otherwise. Costs worked out by hand: no battery 108, the rule 108, the rolling plan (48 hours ahead) 96, the limit 94."""

    plant = plant_of(price=evening_cheap_morning_dear())

    return plant, backtest(plant, window_hours=48, step_hours=24, forecast=PERFECT)


def test_money_has_two_decimals_and_the_point_or_comma_of_the_language_and_a_percentage_has_none():
    assert money(12.0, ENGLISH) == "12.00" and money(12.0, DE) == "12,00" and money(-0.5, DE) == "-0,50" and money(1234.567, ENGLISH) == "1234.57"
    assert percent(12, 108, ENGLISH) == "11" and percent(12, 14, ENGLISH) == "86" and percent(-5, 100, ENGLISH) == "-5"
    assert percent(1, 0, ENGLISH) == "-" and percent(1, None, ENGLISH) == "-" and percent(1, 1e-12, ENGLISH) == "-"


def test_the_four_figures_are_the_saving_the_limit_the_share_of_it_and_the_value_of_the_battery_with_the_rule(hand_case):
    _, result = hand_case

    items = summary_items(result, ENGLISH)

    assert [item[0] for item in items] == ["saving", "limit", "share", "battery"]
    assert [item[2] for item in items] == ["12.00 EUR", "14.00 EUR", "86 %", "0.00 EUR"]              # 108 - 96, 108 - 94, 12 / 14, 108 - 108
    assert items[0][1] == "Saving of the energy management" and items[0][3] == "against the usual rule (11 % of its cost)"       # 12 / 108
    assert [item[2] for item in summary_items(result, DE)] == ["12,00 EUR", "14,00 EUR", "86 %", "0,00 EUR"]
    assert summary_items(result, DE)[0][1] == "Einsparung des Energiemanagements"


def test_the_share_of_the_limit_is_a_dash_when_there_is_nothing_to_save():
    plant = plant_of(price=np.full(48, 0.20))                                   # one price all day: nothing to gain

    result = backtest(plant, window_hours=24, step_hours=24, forecast=PERFECT)

    items = {item[0]: item[2] for item in summary_items(result, ENGLISH)}
    assert items["limit"] == "0.00 EUR" and items["share"] == "- %"


def test_the_table_has_the_four_cases_in_order_with_cost_and_savings_as_text(hand_case):
    _, result = hand_case

    rows = case_rows(result, ENGLISH)

    assert [row["name"] for row in rows] == list(CASES)
    assert [(row["case"], row["cost"], row["vs_rule"], row["vs_none"]) for row in rows] == [
        ("No battery", "108.00", "0.00", "0.00"), ("Battery with the usual rule", "108.00", "0.00", "0.00"),
        ("Energy management", "96.00", "12.00", "12.00"), ("Limit (perfect foresight)", "94.00", "14.00", "14.00")]
    assert [row["case"] for row in case_rows(result, DE)] == ["Keine Batterie", "Batterie mit der üblichen Regel", "Energiemanagement", "Grenze (perfekte Voraussicht)"]
    assert list(TABLE_COLUMNS) == ["case", "cost", "vs_rule", "vs_none"] and set(CASE_TEXTS) == set(CASES) == set(CASE_COLORS)


def test_the_summary_sentence_says_the_period_the_plans_and_the_forecast(hand_case):
    _, result = hand_case

    assert summary_text(result, ENGLISH) == "48 hours, a new plan every 24 hours for the next 48 hours, forecast: Perfect (what really happens, for comparison)."
    assert summary_text(result, DE).startswith("48 Stunden, alle 24 Stunden ein neuer Plan für die nächsten 48 Stunden, Prognose: Perfekt")
    assert set(FORECAST_TEXTS) == {"weekday", "persistence", "perfect"}


def test_the_plant_is_described_in_sentences_with_the_sun_only_if_there_is_any(hand_case):
    plant, _ = hand_case
    sunny = plant_of(hours=24, price=np.full(24, 0.30), pv=np.r_[np.zeros(10), [30.0, 30.0], np.zeros(12)], feedin=0.05, initial_level=0.25,
                     min_level=0.25, max_level=0.75)

    rows = dict(plant_rows(plant, ENGLISH))
    sunny_rows = dict(plant_rows(sunny, ENGLISH))

    assert list(rows) == ["period", "demand", "price", "battery"] and list(sunny_rows) == ["period", "demand", "generation", "price", "battery"]
    assert rows["period"] == "48 hours, from 2023-01-02 to 2023-01-03" and rows["demand"] == "Demand: 480 kWh, up to 10 kW"
    assert rows["price"] == "Grid price: 0.05 to 0.4 EUR/kWh. Feed-in: 0 EUR/kWh"
    assert rows["battery"] == "Battery: 40 kWh, 40 kW, usable from 0 % to 100 %, starts at 0 %"
    assert sunny_rows["generation"] == "PV and wind: 60 kWh, up to 30 kW"
    assert sunny_rows["battery"] == "Battery: 40 kWh, 40 kW, usable from 25 % to 75 %, starts at 25 %"
    assert dict(plant_rows(sunny, DE))["battery"] == "Batterie: 40 kWh, 40 kW, nutzbar von 25 % bis 75 %, Start bei 25 %"
    assert dict(plant_rows(plant, DE))["price"] == "Netzpreis: 0,05 bis 0,4 EUR/kWh. Einspeisung: 0 EUR/kWh"


def test_the_bars_show_what_each_case_saves_against_the_rule(hand_case):
    _, result = hand_case

    figure = savings_figure(result, ENGLISH)

    assert len(figure.data) == 1 and list(figure.data[0].x) == [ENGLISH(CASE_TEXTS[name]) for name in CASES]
    assert list(figure.data[0].y) == [0.0, 0.0, 12.0, 14.0] and list(figure.data[0].marker.color) == [CASE_COLORS[name] for name in CASES]
    assert figure.layout.yaxis.title.text == "EUR" and not figure.layout.showlegend


def test_the_cumulative_saving_ends_at_the_saving_of_the_whole_period_and_starts_at_the_first_hour(hand_case):
    _, result = hand_case

    figure = cumulative_figure(result, ENGLISH)

    by_name = {trace.name: trace for trace in figure.data}
    assert [trace.name for trace in figure.data] == [ENGLISH(CASE_TEXTS[name]) for name in (ROLLING, FORESIGHT, NO_STORAGE)]
    assert by_name["Energy management"].y[-1] == pytest.approx(12.0) and by_name["Limit (perfect foresight)"].y[-1] == pytest.approx(14.0)
    assert by_name["No battery"].y[-1] == pytest.approx(0.0) and len(by_name["Energy management"].y) == 48
    assert by_name["Energy management"].x[0] == "2023-01-02 00:00" and by_name["Energy management"].x[-1] == "2023-01-03 23:00"
    assert figure.layout.yaxis.title.text == "EUR, added up" and figure.layout.showlegend


def test_the_level_chart_shows_the_battery_of_the_management_and_of_the_rule_in_percent_of_its_capacity(hand_case):
    _, result = hand_case

    figure = level_figure(result, ENGLISH)

    assert [trace.name for trace in figure.data] == ["Energy management", "Battery with the usual rule"]
    assert max(figure.data[0].y) == pytest.approx(100.0) and min(figure.data[0].y) == pytest.approx(0.0) and set(figure.data[1].y) == {0.0}
    assert tuple(figure.layout.yaxis.range) == (0, 100) and figure.layout.yaxis.title.text == "% of the capacity"


def test_the_charts_have_their_titles_in_german_too(hand_case):
    _, result = hand_case

    assert savings_figure(result, DE).layout.yaxis.title.text == "EUR" and cumulative_figure(result, DE).layout.yaxis.title.text == "EUR, aufsummiert"
    assert level_figure(result, DE).layout.yaxis.title.text == "% der Kapazität" and cumulative_figure(result, DE).data[0].name == "Energiemanagement"


def test_the_course_as_a_csv_file_has_a_row_for_each_hour_and_the_cost_and_level_of_each_case(hand_case):
    _, result = hand_case

    rows = list(csv.reader(io.StringIO(csv_text(result))))

    assert rows[0] == ["time"] + [f"{name}_{what}" for name in CASES for what in ("cost_eur", "level_percent")] and len(rows) == 49
    assert rows[1][0] == "2023-01-02 00:00" and rows[-1][0] == "2023-01-03 23:00"
    assert float(rows[1][1]) == pytest.approx(4.0) and float(rows[1][2]) == pytest.approx(0.0)           # 10 kW at 0.40, the battery starts empty
    totals = [sum(float(row[1 + 2 * position]) for row in rows[1:]) for position in range(len(CASES))]
    assert totals == pytest.approx([result.cases[name].cost_eur for name in CASES])
    assert float(rows[-1][2 * CASES.index(ROLLING) + 2]) == pytest.approx(100.0)                         # the rolling plan ends with a full battery
    assert csv_text(result).endswith("\n") and "\r" not in csv_text(result)
    assert RULE in CASES


def test_the_battery_with_the_rule_has_a_value_of_its_own_that_is_not_the_saving_of_the_management():
    # 10 kW all day, the sun gives 30 kW in two hours (a surplus of 2 x 20 kWh), the grid costs 0.30 and the feed-in earns 0.05: without a battery
    # 64 EUR, with the rule 54 EUR (the battery keeps the surplus), and the plan with the same prices does the same: 54 EUR
    sun = np.zeros(24)
    sun[10:12] = 30.0
    result = backtest(plant_of(hours=24, price=np.full(24, 0.30), pv=sun, feedin=0.05), window_hours=24, step_hours=24, forecast=PERFECT)

    items = {item[0]: item[2] for item in summary_items(result, ENGLISH)}
    rows = case_rows(result, ENGLISH)

    assert items == {"saving": "0.00 EUR", "limit": "0.00 EUR", "share": "- %", "battery": "10.00 EUR"}
    assert [(row["cost"], row["vs_rule"], row["vs_none"]) for row in rows] == [
        ("64.00", "-10.00", "0.00"), ("54.00", "0.00", "10.00"), ("54.00", "0.00", "10.00"), ("54.00", "0.00", "10.00")]
    assert list(savings_figure(result, ENGLISH).data[0].y) == [-10.0, 0.0, 0.0, 0.0]                # what no battery loses against the rule
    assert cumulative_figure(result, ENGLISH).data[2].y[-1] == pytest.approx(-10.0)                  # the line of no battery ends below the rule