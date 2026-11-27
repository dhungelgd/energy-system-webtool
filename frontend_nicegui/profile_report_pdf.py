"""The PDF of the report of a load profile: the data of profile_report.py laid out as the report of the optimization is (report_pdf.py:
the logos, the blue tag, the cards, the tables, the foot line with the page number), with the charts of profile_report_charts.py.
This is the only module of the report that needs the PDF library, so the page works without it."""

import re
from datetime import date
from pathlib import Path

from backend.i18n import ENGLISH
from frontend_nicegui.profile_report import build_profile_report, source_of
from frontend_nicegui.profile_report_charts import chart_png
from frontend_nicegui.report_pdf import render_pdf


def profile_report_file_name(filename, tr):
    """The file name of the report: 'lastgang_load_profile_report.pdf', in German 'lastgang_lastprofil_bericht.pdf'."""

    stem = re.sub(r"_+", "_", "".join(character if character.isalnum() or character in "-_" else "_" for character in Path(filename).stem)).strip("_") or "report"

    return f"{stem}_{tr('profile.report.file_suffix')}.pdf"


def build_profile_pdf(session, tr=ENGLISH, today=None):
    """The PDF report of a ProfileSession that is ready and analysed (bytes)."""

    source = source_of(session)
    report = build_profile_report(source, tr, today or date.today(), session.analysis_choices)

    return render_pdf(report, source, tr, make_chart=chart_png)