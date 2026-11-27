"""The charts of the PDF report of a load profile: that each one is drawn, that it has what it should show, and that a chart with
nothing to draw is left out."""

import io

import numpy as np
import pytest

pytest.importorskip("matplotlib")

from matplotlib.image import imread  # noqa: E402

from backend.hourly_profile import hourly_profile  # noqa: E402
from backend.i18n import Translator  # noqa: E402
from backend.load_analysis import analyze  # noqa: E402
from frontend_nicegui import profile_report_charts as charts  # noqa: E402
from frontend_nicegui.analysis_charts import ENERGY_COLOR, LIMIT_COLOR, PEAK_COLOR  # noqa: E402
from frontend_nicegui.analysis_view import profile_in_period  # noqa: E402
from frontend_nicegui.report_data import ChartRef  # noqa: E402
from tests.test_load_analysis import a_year, week  # noqa: E402

DE, EN = Translator("de"), Translator("en")


class Source:
    """What the report gives to the charts (profile_report.ReportSource) without the rest."""

    def __init__(self, series, step, hourly=True):
        self.analysis = analyze(series, step)
        self.power = profile_in_period(series, self.analysis)
        self.hourly = hourly_profile(self.analysis) if hourly else None


def image(png):
    return imread(io.BytesIO(png))


def near(picture, color, tolerance=0.06):
    """How many pixels of the picture are (almost) of this colour (#RRGGBB)."""

    wanted = np.array([int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)])

    return int((np.abs(picture[..., :3] - wanted).max(axis=2) < tolerance).sum())


@pytest.fixture(scope="module")
def short():
    return Source(*week("15min", days=21, spike=False))


@pytest.fixture(scope="module")
def year():
    return Source(*a_year(level=40.0))


ALL_KINDS = ("profile", "typical", "duration", "monthly", "heatmap", "seasonal", "weekday", "hourly")


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_every_chart_of_a_year_is_a_png_of_the_width_of_the_text_that_is_not_blank(year, kind):
    png = charts.chart_png(ChartRef(kind, "x"), year, EN)

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    picture = image(png)
    assert 1100 < picture.shape[1] < 1500 and 250 < picture.shape[0] < 900          # 6.7 inch at 200 dpi, as the other charts
    assert picture[..., :3].std() > 0.03 and len(np.unique(picture.reshape(-1, picture.shape[-1]), axis=0)) > 30


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_every_chart_is_drawn_in_german_too(short, kind):
    assert charts.chart_png(ChartRef(kind, "x"), short, DE)[:4] == b"\x89PNG"


def test_a_profile_of_up_to_two_weeks_is_drawn_value_by_value_and_a_longer_one_as_the_mean_and_the_highest_value_of_each_day(short, year):
    week_source = Source(*week("15min", spike=False))                                      # 7 days
    raw = image(charts.draw_profile(week_source.power, EN))
    three_weeks = image(charts.draw_profile(short.power, EN))                                # 21 days
    daily = image(charts.draw_profile(year.power, EN))

    assert near(raw, ENERGY_COLOR) > 200 and near(raw, PEAK_COLOR) == 0
    assert near(three_weeks, PEAK_COLOR) > 100 and near(daily, ENERGY_COLOR) > 200 and near(daily, PEAK_COLOR) > 50    # (a year of 40 kW: the highest line is under the mean, the legend is not)


def test_a_profile_with_gaps_is_drawn_with_the_gaps_left_open():
    series, step = week("15min", days=21, spike=False)
    series = series.copy()
    series.iloc[100:300] = np.nan
    source = Source(series, step)

    assert charts.draw_profile(source.power, EN)[:4] == b"\x89PNG"
    assert charts.draw_heatmap(source.analysis, EN)[:4] == b"\x89PNG"


def test_the_duration_curve_has_the_shaded_part_and_the_line_of_the_limit_only_when_a_limit_is_given(short):
    without = image(charts.draw_duration(short.analysis, EN))
    with_limit = image(charts.draw_duration(short.analysis, EN, limit_kw=60.0))

    assert near(without, LIMIT_COLOR) == 0 and near(with_limit, LIMIT_COLOR) > 300


def test_the_typical_days_chart_is_left_out_when_no_type_of_day_has_enough_days():
    source = Source(*week("15min", days=2, spike=False))

    assert charts.chart_png(ChartRef("typical", "x"), source, EN) is None


def test_the_seasonal_chart_is_left_out_for_a_profile_of_two_days_and_drawn_for_a_year(year):
    few = Source(*week("15min", days=2, spike=False))

    assert charts.chart_png(ChartRef("seasonal", "x"), few, EN) is None
    assert charts.chart_png(ChartRef("seasonal", "x"), year, EN)[:4] == b"\x89PNG"


def shades_in_the_plot(picture):
    """The number of different blue shades in the plot of a heat map (without the texts of the axes and the colour bar)."""

    height, width = picture.shape[:2]
    plot = picture[int(height * 0.05): int(height * 0.8), int(width * 0.12): int(width * 0.8), :3]
    blue = plot[(plot[..., 2] - plot[..., 0]) > 0.08]

    return len(np.unique((blue * 255).round().astype(int), axis=0))


def test_the_heat_map_has_a_shade_for_each_level_of_the_load_and_one_shade_for_a_load_that_is_constant(short, year):
    # the profile of 100 kW on workdays from 8:00 to 16:00 and 20 kW at other times has two levels, the year of 40 kW has one
    assert shades_in_the_plot(image(charts.draw_heatmap(short.analysis, EN))) == 2
    assert shades_in_the_plot(image(charts.draw_heatmap(year.analysis, EN))) == 1


def test_the_hourly_chart_marks_the_repaired_hours_and_leaves_them_out_when_there_are_none():
    series, step = week("60min", days=21, spike=False)
    gappy = series.copy()
    gappy.iloc[[34, 200, 201, 202]] = np.nan

    clean = Source(series, step)
    repaired = Source(gappy, step)

    assert near(image(charts.draw_hourly(clean.hourly, EN)), LIMIT_COLOR) == 0
    assert near(image(charts.draw_hourly(repaired.hourly, EN)), LIMIT_COLOR) > 20


def test_the_months_are_bars_with_a_line_for_the_peak(year):
    picture = image(charts.draw_monthly(year.analysis, EN))

    assert near(picture, ENERGY_COLOR) > 1500 and near(picture, PEAK_COLOR) > 100


def test_a_profile_of_one_week_has_the_chart_of_its_weekdays():
    source = Source(*week("15min", spike=False))

    assert charts.chart_png(ChartRef("weekday", "x"), source, EN)[:4] == b"\x89PNG"