"""What the page shows of a test of the energy management: the plant, four figures, a table, three charts and the course as a CSV file.
No NiceGUI code in here, so it is easy to test."""

import csv
import io

import numpy as np
import plotly.graph_objects as go

from backend.i18n import ENGLISH
from backend.rolling_horizon import CASES, FORESIGHT, NO_STORAGE, ROLLING, RULE
from frontend_nicegui.analysis_charts import _layout

CASE_TEXTS = {                                        # literal keys: the test of the texts finds them
    NO_STORAGE: "em.case.no_storage", RULE: "em.case.rule", ROLLING: "em.case.rolling", FORESIGHT: "em.case.foresight",
}
FORECAST_TEXTS = {"weekday": "em.forecast.weekday", "persistence": "em.forecast.persistence", "perfect": "em.forecast.perfect"}
TABLE_COLUMNS = {"case": "em.col.case", "cost": "em.col.cost", "vs_rule": "em.col.vs_rule", "vs_none": "em.col.vs_none"}
CASE_COLORS = {NO_STORAGE: "#8A96A3", RULE: "#E0A100", ROLLING: "#005D9D", FORESIGHT: "#2E7D4F"}


def money(value, tr):
    """An amount in EUR with two decimals, with the decimal point or comma of the language."""

    return tr.localize(f"{value:.2f}")


def percent(part, whole, tr):
    """`part` as a percentage of `whole` with no decimals, or a dash if there is no whole."""

    if whole is None or abs(whole) < 1e-9:
        return "-"

    return tr.integer(int(round(100.0 * part / whole)))


# ---------------------------------------------------------------------------
# the plant
# ---------------------------------------------------------------------------

def plant_rows(plant, tr):
    """The plant in a few sentences: (marker, sentence). Sun and wind only if there are any."""

    index, storage = plant.index, plant.storage
    rows = [("period", tr("em.plant.period", hours=tr.integer(len(index)), start=index[0].strftime("%Y-%m-%d"), end=index[-1].strftime("%Y-%m-%d"))),
            ("demand", tr("em.plant.demand", energy=tr.integer(int(round(plant.demand.sum()))), peak=tr.number(round(float(plant.demand.max()), 1))))]
    if plant.generation.sum() > 0:
        rows.append(("generation", tr("em.plant.generation", energy=tr.integer(int(round(plant.generation.sum()))),
                                      peak=tr.number(round(float(plant.generation.max()), 1)))))
    rows.append(("price", tr("em.plant.price", low=tr.number(round(float(plant.price.min()), 3)), high=tr.number(round(float(plant.price.max()), 3)),
                             feedin=tr.number(round(float(plant.feedin), 3)))))
    rows.append(("battery", tr("em.plant.battery", capacity=tr.number(round(storage.capacity_kwh, 1)), power=tr.number(round(storage.power_kw, 1)),
                               low=tr.integer(int(round(100 * storage.min_level))), high=tr.integer(int(round(100 * storage.max_level))),
                               start=tr.integer(int(round(100 * storage.initial_level))))))

    return rows


# ---------------------------------------------------------------------------
# the result
# ---------------------------------------------------------------------------

def summary_text(result, tr):
    return tr("em.result.summary", hours=tr.integer(result.steps), step=tr.integer(result.step_hours), window=tr.integer(result.window_hours),
              forecast=tr(FORECAST_TEXTS[result.forecast]))


def summary_items(result, tr):
    """The four figures: (marker, title, value, hint). The value is an amount in EUR or a percentage."""

    rule, none = result.cases[RULE].cost_eur, result.cases[NO_STORAGE].cost_eur
    management, limit = result.saving(ROLLING, RULE), result.saving(FORESIGHT, RULE)

    return [
        ("saving", tr("em.kpi.saving.title"), f"{money(management, tr)} EUR", tr("em.kpi.saving.hint", percent=percent(management, rule, tr))),
        ("limit", tr("em.kpi.limit.title"), f"{money(limit, tr)} EUR", tr("em.kpi.limit.hint")),
        ("share", tr("em.kpi.share.title"), f"{percent(management, limit, tr)} %", tr("em.kpi.share.hint")),
        ("battery", tr("em.kpi.battery.title"), f"{money(none - rule, tr)} EUR", tr("em.kpi.battery.hint")),
    ]


def case_rows(result, tr):
    """The four cases for the table: the name, the cost, and the saving against the rule and against no battery, as text."""

    return [{"name": name, "case": tr(CASE_TEXTS[name]), "cost": money(row["cost_eur"], tr), "vs_rule": money(row["saving_vs_rule"], tr),
             "vs_none": money(row["saving_vs_no_storage"], tr)} for name, row in zip(CASES, result.rows())]


def savings_figure(result, tr=ENGLISH):
    """What each case saves against the battery with the usual rule (negative: it costs more), as a bar for each case."""

    names = [tr(CASE_TEXTS[name]) for name in CASES]
    values = [round(result.saving(name, RULE), 2) for name in CASES]
    figure = go.Figure(go.Bar(
        x=names, y=values, marker_color=[CASE_COLORS[name] for name in CASES], text=[f"{value:.2f}" for value in values], textposition="outside",
        hovertemplate="%{x}<br>%{y:.2f} EUR<extra></extra>"))
    figure = _layout(figure, None, tr("em.chart.savings.axis"), tr, showlegend=False)
    figure.update_yaxes(rangemode="normal")

    return figure


def _times(result):
    return list(result.index.strftime("%Y-%m-%d %H:%M"))


def cumulative_figure(result, tr=ENGLISH):
    """The saving against the rule, added up hour by hour: the energy management, the limit, and no battery."""

    rule = result.cases[RULE].hourly_cost
    times = _times(result)
    figure = go.Figure()
    for name in (ROLLING, FORESIGHT, NO_STORAGE):
        saved = np.cumsum(rule - result.cases[name].hourly_cost)
        figure.add_trace(go.Scatter(x=times, y=[round(float(value), 3) for value in saved], mode="lines", name=tr(CASE_TEXTS[name]),
                                    line=dict(color=CASE_COLORS[name], width=2), hovertemplate="%{x}<br>%{y:.2f} EUR<extra>" + tr(CASE_TEXTS[name]) + "</extra>"))
    figure = _layout(figure, None, tr("em.chart.cumulative.axis"), tr, showlegend=True)
    figure.update_xaxes(type="date")
    figure.update_yaxes(rangemode="normal")

    return figure


def level_figure(result, tr=ENGLISH):
    """The charge level of the battery after each hour, as a percentage of its capacity: the energy management and the usual rule."""

    times = _times(result)
    figure = go.Figure()
    for name in (ROLLING, RULE):
        figure.add_trace(go.Scatter(x=times, y=[round(float(value) * 100, 2) for value in result.cases[name].level], mode="lines", name=tr(CASE_TEXTS[name]),
                                    line=dict(color=CASE_COLORS[name], width=2), hovertemplate="%{x}<br>%{y:.0f} %<extra>" + tr(CASE_TEXTS[name]) + "</extra>"))
    figure = _layout(figure, None, tr("em.chart.level.axis"), tr, showlegend=True)
    figure.update_xaxes(type="date")
    figure.update_yaxes(range=[0, 100], rangemode="normal")

    return figure


def csv_text(result):
    """The course of every hour: the time, and for each case the cost of the hour (EUR) and the charge level after it (% of the capacity)."""

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["time"] + [f"{name}_{what}" for name in CASES for what in ("cost_eur", "level_percent")])
    for hour, time in enumerate(result.index):
        row = [time.strftime("%Y-%m-%d %H:%M")]
        for name in CASES:
            case = result.cases[name]
            row += [f"{case.hourly_cost[hour]:.6f}", f"{100.0 * case.level[hour]:.4f}"]
        writer.writerow(row)

    return out.getvalue()