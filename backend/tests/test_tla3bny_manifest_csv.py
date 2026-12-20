"""Audit (Dec 2026): the papers export's manifest.csv carries text an academy
typed (paper label, original file name). A cell starting with = + - @ would run
as a formula when an organizer opens the file in Excel or Sheets."""

import csv
import io
import os
import zipfile
from types import SimpleNamespace as NS

from app.api.tla3bny import competitions
from app.api.tla3bny.competitions import _build_documents_zip, _csv_cell


def test_formula_starts_become_plain_text():
    assert _csv_cell('=HYPERLINK("http://x","click")') == '\'=HYPERLINK("http://x","click")'
    for start in ("+1", "-1", "@SUM(A1)", "\t=1", "\r=1"):
        assert _csv_cell(start) == "'" + start
    assert _csv_cell("شهادة ميلاد") == "شهادة ميلاد"
    assert _csv_cell("birth.pdf") == "birth.pdf"
    assert _csv_cell(42) == 42


def test_manifest_neutralises_academy_text(monkeypatch):
    monkeypatch.setattr(competitions.storage, "read_bytes", lambda path: b"pdf")
    paper = NS(id=1, file_path="private/a.pdf", label='=HYPERLINK("http://evil")',
               original_name="@cmd.pdf")
    academy = NS(name="Academy")
    team = NS(academy=academy, display_name=lambda: "Team")
    reg = NS(player=NS(id=7, name="Player"), entry=NS(team=team), files=[paper])

    path, files, players = _build_documents_zip([reg])
    try:
        with zipfile.ZipFile(path) as zf:
            text = zf.read("manifest.csv").decode("utf-8-sig")
    finally:
        os.remove(path)

    rows = list(csv.reader(io.StringIO(text)))
    assert files == 1 and players == 1
    assert rows[1][4] == '\'=HYPERLINK("http://evil")'
    assert rows[1][5] == "'@cmd.pdf"
    assert rows[1][7] == "ok"
