"""Owner's report 22 Dec 2026: "data was already made (tool design, Sim 1, Sim 2 and other data); after I close the software and
open it again it starts from zero - I cannot re-use the data."

Reproduced with a real server (start, steps, close, open): after the start the design analysis was "Out of date - not worked
out for the current data" and the tool cost / tool design pages were worked out again. Root cause: at every app start the
monthly rate update (Windows kit: DTC_AUTO_RATES=1) writes its own records into the master data database - last run, last
message (table auto_rate_state) and a log line (update_runs); when a source cannot be reached it runs again at the next
start. No rate changed, but the kept results compared the database file (design analysis: all its tables except rates and
settings; the tool cost / tool design pages: the file's bytes), so they looked made on other master data.
Fix: those two record tables (costing_db.BOOKKEEPING) are left out of both comparisons.
"""

import os
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.app import auto_rates, costing_db, design_analysis, rates, register
from backend.app.main import app
from tests.test_fast_part_page import _sheet_part, counted  # noqa: F401  (the fixture)

client = TestClient(app)


def _no_internet(url, accept=None):
    raise OSError("no internet (test)")


def _app_start(tmp_path):
    """What the app does when it starts again: the monthly rate update runs (its sources cannot be reached here, as on a
    laptop without internet or behind a proxy) and the results kept in memory are gone."""
    try:                                                        # the file or the PostgreSQL server alike
        with closing(costing_db.connect()) as con:
            before = con.execute("SELECT COUNT(*) FROM update_runs").fetchone()[0]
    except Exception:  # noqa: BLE001 - no update run yet: the table is made by the first one
        before = 0
    res = auto_rates.run(http=_no_internet, out_dir=tmp_path / "country_rates", build=False)
    assert res["status"] == "ok", res
    with closing(costing_db.connect()) as con:                 # the update wrote its records into the database
        assert con.execute("SELECT COUNT(*) FROM update_runs").fetchone()[0] == before + 1
        assert con.execute("SELECT value FROM auto_rate_state WHERE key = 'last_run'").fetchone()
    register.clear_live_cache()
    design_analysis._KEPT.clear()
    design_analysis._STAMPS.clear()
    register._MASTER_CONTENT.clear()


def test_after_close_and_open_the_kept_results_are_used_again(counted, tmp_path):  # noqa: F811
    _app_start(tmp_path)        # the first start ever: fills the 24-month rate history once (new rates: real new data)
    pid = _sheet_part("RS1", counted)
    part = client.get(f"/api/parts/{pid}").json()                       # tool cost / tool design page results
    da = client.get(f"/api/parts/{pid}/design-analysis").json()
    assert counted["tool"] == 1 and design_analysis.kept(pid) is not None
    stamp = costing_db.stamp()                                      # the file's time, or PostgreSQL's change counter

    _app_start(tmp_path)
    assert costing_db.stamp() != stamp                              # the master data database did change at the start

    assert design_analysis.kept(pid) == da                          # before the fix: None ("Out of date")
    again = client.get(f"/api/parts/{pid}").json()
    assert again["tool"] == part["tool"]
    assert counted["tool"] == 1                                     # before the fix: 2 (worked out again)
    steps = {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert steps["design_analysis"]["state"] != "Out of date", steps["design_analysis"]

    _app_start(tmp_path)                                             # and the start after that
    assert design_analysis.kept(pid) == da
    client.get(f"/api/parts/{pid}")
    assert counted["tool"] == 1


def test_a_real_rate_change_still_works_the_cost_out_again(counted, tmp_path):  # noqa: F811
    """The fix leaves out only the update's own records: a new approved rate is still new master data for the cost."""
    pid = _sheet_part("RS2", counted)
    client.get(f"/api/parts/{pid}")
    base = rates.lookup("forex", "EUR", "", "2026-10")
    rates.create({k: base[k] for k in ("category", "item", "country", "unit", "currency", "is_example")}
                 | {"value": base["value"] * 1.1, "month": "2026-10", "source": "test", "comment": "new rate"},
                 approve=True, approver="Test", system=True)
    register.clear_live_cache()
    client.get(f"/api/parts/{pid}")
    assert counted["tool"] == 2


@pytest.mark.skipif(bool(os.environ.get("DTC_TEST_COSTING_PG")), reason="hashes the SQLite file itself; on PostgreSQL see "
                    "test_costing_pg (a changed design rule changes the design analysis key)")
def test_the_design_analysis_still_follows_a_design_master_data_change(tmp_path):
    """A table a design rule reads (mould & die database) still makes the design analysis out of date."""
    before = design_analysis._rows_hash(costing_db.path())
    auto_rates.set_state("last_run", "2026-12-22T09:00:00")               # what every app start writes
    assert design_analysis._rows_hash(costing_db.path()) == before
    with closing(costing_db.connect()) as con, con:
        t = next(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'import_sources'"))
        con.execute(f"DELETE FROM {t} WHERE id = (SELECT MAX(id) FROM {t})")
    assert design_analysis._rows_hash(costing_db.path()) != before


def test_new_item_codes_do_not_make_the_design_analysis_out_of_date():
    """Found with the browser check: the first view of a part page gives item codes (RM-STL-023 …) to materials; the
    design analysis counted that as a design change and got a new revision. No design rule reads the codes."""
    from backend.app import item_codes
    before = design_analysis._rows_hash(costing_db.path())
    with closing(item_codes._db()) as con, con:
        n = con.execute("SELECT COUNT(*) FROM item_codes").fetchone()[0]
        item_codes.code_of(con, "material", "Test grade for the restart check")
    with closing(item_codes._db()) as con:
        assert con.execute("SELECT COUNT(*) FROM item_codes").fetchone()[0] == n + 1
    assert design_analysis._rows_hash(costing_db.path()) == before
