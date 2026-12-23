"""Stage 77p: the kept Design analysis is used again after a software update.

What Amit saw (14 Dec 2026, after DTC_Update.bat): every part's Design analysis tab showed "Working… reading the 3D model"
again, although neither the part nor the master data had changed. Two reasons: the kept result was filed under the
software version (a hash of the program code, new with every update), and its key held the bytes of master_data.xlsx and
costing_db.sqlite, which the update's master-data merge writes again even when no row changes. Now it is kept under
ANALYSIS_FORMAT and the key holds the rows of the master data (not the files' bytes; the rate library left out)."""
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import costing_db, design_analysis as da, master_data, saved_files, upgrade_tools
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


@pytest.fixture
def worked(monkeypatch):
    made = []
    real = da._work_out
    monkeypatch.setattr(da, "_work_out", lambda p: made.append(p) or real(p))
    da._KEPT.clear()
    da._STAMPS.clear()
    return made


def _part(code):
    return add_part(project(code), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", f"{code}-1")


def _app_restarted_after_update(monkeypatch, version: str):
    """What DTC_Update.bat does: new program code (a new software version), the master data merged with the new
    version's master data (both files written again), then the app started again (nothing kept in memory)."""
    monkeypatch.setattr(saved_files, "software_stamp", lambda: version)
    mine = Path(master_data.path()).parent
    assert mine == Path(costing_db.path()).parent
    upgrade_tools.merge(mine, Path(master_data.DEFAULT_PATH).parent)
    da._KEPT.clear()


def test_it_is_used_again_after_a_software_update(monkeypatch, worked):
    pid = _part("DU1")
    first = client.get(f"/api/parts/{pid}/design-analysis").json()
    assert first.get("sections") and len(worked) == 1
    files_before = (Path(master_data.path()).read_bytes(), Path(costing_db.path()).read_bytes())

    _app_restarted_after_update(monkeypatch, "software after the update")
    files_after = (Path(master_data.path()).read_bytes(), Path(costing_db.path()).read_bytes())
    assert files_after[0] != files_before[0]           # the update wrote master_data.xlsx again (same rows) ...

    t = time.time()
    again = client.get(f"/api/parts/{pid}/design-analysis?wait=0").json()
    assert again == first                              # ... the same outputs, read from the kept result,
    assert len(worked) == 1 and time.time() - t < 2.0  # not worked out again and no "Working…"
    assert "working" not in again
    assert client.get(f"/api/parts/{pid}/design-analysis.pdf").status_code == 200 and len(worked) == 1

    _app_restarted_after_update(monkeypatch, "and the next update")    # and over the next update as well
    assert client.get(f"/api/parts/{pid}/design-analysis?wait=0").json() == first and len(worked) == 1


def test_a_new_month_of_rates_keeps_it(worked):
    pid = _part("DU2")
    first = client.get(f"/api/parts/{pid}/design-analysis").json()
    with closing(sqlite3.connect(costing_db.path())) as con:            # the rate library has no design rule
        cols = [r[1] for r in con.execute("PRAGMA table_info(rates)") if r[1] != "id"]
        con.execute(f"INSERT INTO rates ({', '.join(cols)}) SELECT {', '.join(cols)} FROM rates LIMIT 1")
        con.commit()
    da._KEPT.clear()
    assert client.get(f"/api/parts/{pid}/design-analysis").json() == first and len(worked) == 1


@pytest.mark.skipif(bool(os.environ.get("DTC_TEST_COSTING_PG")), reason="edits the SQLite file itself; on PostgreSQL see test_costing_pg")
def test_a_changed_design_rule_still_works_it_out_again(monkeypatch, worked):
    pid = _part("DU3")
    client.get(f"/api/parts/{pid}/design-analysis")
    k1 = da.key(pid)
    with closing(sqlite3.connect(costing_db.path())) as con:            # a row the design reads changes
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "design_rules" in tables
        cols = [r[1] for r in con.execute("PRAGMA table_info(design_rules)")]
        text = next(c for c in cols if c not in ("id",) and con.execute(f'SELECT typeof("{c}") FROM design_rules LIMIT 1').fetchone()[0] == "text")
        con.execute(f'UPDATE design_rules SET "{text}" = "{text}" || \' (changed)\' WHERE rowid = (SELECT MIN(rowid) FROM design_rules)')
        con.commit()
    da._KEPT.clear()
    assert da.key(pid) != k1
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 2

    sheets = master_data.tables()                                       # a master data parameter changes
    row = next(r for r in sheets["Parameters"] if r["parameter"] == "analysis_round_min_span_deg" and r["part_type"] == "plastic")
    row["value"] = float(row["value"]) + 5
    master_data.write(sheets)
    da._KEPT.clear()
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 3


def test_a_new_analysis_format_works_it_out_again_once(monkeypatch, worked):
    pid = _part("DU4")
    client.get(f"/api/parts/{pid}/design-analysis")
    monkeypatch.setattr(da, "ANALYSIS_FORMAT", da.ANALYSIS_FORMAT + 1)   # an update that changes the analysis itself
    da._KEPT.clear()
    client.get(f"/api/parts/{pid}/design-analysis")
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 2
