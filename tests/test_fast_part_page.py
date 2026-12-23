"""Stage 77o: the Dashboard opens after log in, a part opens fast, and the strength check checks parts side by side.

What Amit saw (Dec 14, OM00123, a 0.5 mm filter part, multi-stage dies):
1. "after login, my dash board page should open" - the app opens http://127.0.0.1:8100/ and "/" was the Estimate page.
2. "after click on part row line - too much time to load data" - "Loading the part..." for 17-25 s on every open: the part
   page worked out the sheet-metal tools, the strip layout (twice) and the whole tool cost again each time.
3. "too much time for FEA" - the 7 parts were meshed and solved one after the other on one CPU core of his 8.
"""
import os
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.app import auth, fea, register
from backend.app import projects_db as db
from backend.app.main import app
from tests.test_fea_all_dies import _fake_check
from tests.test_rm_cost import add_part, project

client = TestClient(app)


# ---------- 1. the Dashboard after log in ----------

def test_the_start_address_opens_the_dashboard():
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    assert "Dashboard" in client.get("/").text                                   # what the browser shows
    # the Estimate page has its own address; old links to "/?part=5" still open it
    r = client.get("/?part=5", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/estimate?part=5"
    est = client.get("/estimate")
    assert est.status_code == 200 and "PART COST ESTIMATOR" in est.text.upper()


def test_the_log_in_goes_to_the_dashboard_and_the_menus_link_the_estimate_page():
    from pathlib import Path
    front = Path(__file__).resolve().parents[1] / "frontend"
    assert '|| "/dashboard"' in (front / "login.html").read_text()
    for f in front.glob("*.html"):
        s = f.read_text()
        assert '<a href="/">Estimate</a>' not in s and 'href="/" class="active" aria-current="page">Estimate' not in s, f.name
        if ">Estimate</a>" in s and 'href="/import"' in s:
            assert 'href="/estimate"' in s, f.name
    assert 'href="/?part=' not in (front / "parts.js").read_text()


def test_after_log_in_on_the_start_address_the_dashboard_opens(monkeypatch):
    """Logins on: the start address asks for the log in, and after it the Dashboard opens (not the Estimate page)."""
    monkeypatch.setenv("DTC_MODE", "server")
    c = TestClient(app)
    if not auth.has_users():
        auth.setup_first_admin("amit", "a-long-pass-1", "Amit")
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] in ("/login", "/dashboard")
    assert c.post("/api/auth/login", json={"username": "amit", "password": "a-long-pass-1"}).status_code == 200
    r = c.get("/", follow_redirects=False)
    assert r.headers["location"] == "/dashboard"
    assert c.get("/dashboard").status_code == 200


# ---------- 2. a part opens fast ----------

def _sheet_part(code, counted=None):
    pid = add_part(project(code), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", f"{code}-1")
    if counted is not None:
        counted.update(sheet=0, layout=0, tool=0)          # adding the part already priced it once
    return pid


@pytest.fixture
def counted(monkeypatch):
    """How often the slow parts are worked out: the sheet tools (3D features), the strip layout, the tool cost."""
    n = {"sheet": 0, "layout": 0, "tool": 0}
    real_s, real_l, real_t = register._sheet_context_live, register._sheet_layout_live, register._tool_compute_live

    def s(*a, **k):
        n["sheet"] += 1
        return real_s(*a, **k)

    def lay(*a, **k):
        n["layout"] += 1
        return real_l(*a, **k)

    def t(*a, **k):
        n["tool"] += 1
        return real_t(*a, **k)
    monkeypatch.setattr(register, "_sheet_context_live", s)
    monkeypatch.setattr(register, "_sheet_layout_live", lay)
    monkeypatch.setattr(register, "_tool_compute_live", t)
    register.clear_live_cache()
    return n


def test_opening_a_part_again_works_nothing_out_again(counted):
    pid = _sheet_part("FP1", counted)
    first = client.get(f"/api/parts/{pid}").json()
    assert first["tool"]["applicable"] and first["tool"]["live"]
    assert counted == {"sheet": 1, "layout": 1, "tool": 1}          # before: the 3D features twice (tool cost + strip layout)
    for _ in range(3):
        again = client.get(f"/api/parts/{pid}").json()
        assert again["tool"] == first["tool"] and again["rm"] == first["rm"]
    # the tabs of the part use the same results
    assert client.get(f"/api/parts/{pid}/sheet-layout").status_code == 200
    assert client.get(f"/api/parts/{pid}/sheet-tools").status_code == 200
    assert counted == {"sheet": 1, "layout": 1, "tool": 1}


def test_after_a_restart_the_part_opens_from_the_kept_results(counted):
    pid = _sheet_part("FP2", counted)
    first = client.get(f"/api/parts/{pid}").json()
    register.clear_live_cache()                                        # closing and opening the app
    assert client.get(f"/api/parts/{pid}").json()["tool"] == first["tool"]
    assert counted["tool"] == 1 and counted["layout"] == 1


def test_a_change_of_the_part_works_it_out_again(counted):
    pid = _sheet_part("FP3", counted)
    before = client.get(f"/api/parts/{pid}").json()
    r = client.put(f"/api/parts/{pid}", json={"annual_volume": (before["annual_volume"] or 10000) * 2})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/parts/{pid}").json()
    assert counted["tool"] == 2                                        # the new volume is costed
    assert after["annual_volume"] == (before["annual_volume"] or 10000) * 2


def test_a_master_data_edit_made_in_the_app_works_it_out_again(counted):
    pid = _sheet_part("FP4", counted)
    client.get(f"/api/parts/{pid}")
    tables = client.get("/api/mould-db").json()
    assert client.put("/api/mould-db", json=tables).status_code == 200
    client.get(f"/api/parts/{pid}")
    assert counted["tool"] == 2


def test_an_update_that_writes_the_master_data_again_keeps_the_results(counted):
    """DTC_Update merges the master data files: the same content with a new file time keeps the results, new content
    (e.g. new rates in the update) works them out again."""
    import os
    import time
    from backend.app import costing_db, master_data
    pid = _sheet_part("FP13", counted)
    client.get(f"/api/parts/{pid}")
    later = time.time() + 120
    for f in (costing_db.path(), master_data.path()):
        os.utime(f, (later, later))
    register.clear_live_cache()                                        # the app is started again after the update
    client.get(f"/api/parts/{pid}")
    assert counted["tool"] == 1


@pytest.mark.skipif(bool(os.environ.get("DTC_TEST_COSTING_PG")), reason="edits the SQLite file itself; on PostgreSQL see test_costing_pg")
def test_the_master_data_is_compared_by_content(monkeypatch, tmp_path):
    import os
    import time
    from backend.app import costing_db, master_data
    a, b = tmp_path / "costing_db.sqlite", tmp_path / "master_data.xlsx"
    a.write_bytes(b"rates v1")
    b.write_bytes(b"sheets v1")
    monkeypatch.setattr(costing_db, "path", lambda: a)
    monkeypatch.setattr(master_data, "path", lambda: b)
    first = register._master_content()
    later = time.time() + 120
    os.utime(a, (later, later))                                        # written again, same content
    assert register._master_content() == first
    a.write_bytes(b"rates v2")                                         # new rates
    assert register._master_content() != first


def test_a_new_day_works_it_out_again(counted, clock):
    """Rates are chosen by date: the next day the tool cost is worked out with the rates of that day."""
    pid = _sheet_part("FP5", counted)
    client.get(f"/api/parts/{pid}")
    clock.set("2026-11-01")
    client.get(f"/api/parts/{pid}")
    assert counted["tool"] == 2


def test_a_strength_check_result_does_not_work_it_out_again(counted):
    pid = _sheet_part("FP6", counted)
    client.get(f"/api/parts/{pid}")
    with db.engine().begin() as conn:
        conn.execute(db.tool_fea_runs.insert().values(part_id=pid, rev="00", tool_key="die1", item="01", name="Bottom shoe",
                                                      result={"ok": True}, png=None, by="test"))
        for action in register.RESULT_ONLY_ACTIONS:
            auth.log(conn, "part", pid, action, {"tool": "die1", "item": "01", "ok": True})
    client.get(f"/api/parts/{pid}")
    assert counted["tool"] == 1


def test_the_stored_tool_cost_still_says_when_it_is_out_of_date(counted):
    """The kept live result is compared with the stored version on every open: an older version still shows as out of date."""
    pid = _sheet_part("FP7", counted)
    assert client.post(f"/api/parts/{pid}/tool-cost", json={}).status_code == 200
    d = client.get(f"/api/parts/{pid}").json()
    assert d["tool"]["latest"] and not d["tool"]["outdated"]
    with db.engine().begin() as conn:                                  # the stored version was made from other inputs
        row = conn.execute(db.tool_costs.select().where(db.tool_costs.c.part_id == pid)).mappings().first()
        conn.execute(db.tool_costs.update().where(db.tool_costs.c.id == row["id"])
                     .values(key=dict(row["key"], inputs={"older": True})))
    d = client.get(f"/api/parts/{pid}").json()
    assert d["tool"]["outdated"].startswith("Inputs, volume, master data or formulas changed")


def test_callers_get_their_own_copy():
    pid = _sheet_part("FP8")
    a = register.sheet_layout_result(pid)
    a["strip"]["changed by a caller"] = True
    assert "changed by a caller" not in register.sheet_layout_result(pid)["strip"]


# ---------- 3. the strength check checks parts side by side ----------

def test_how_many_parts_are_checked_at_the_same_time(monkeypatch):
    monkeypatch.delenv("DTC_FEA_PARALLEL")
    monkeypatch.setattr(fea.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(fea, "_free_gb", lambda: 12.0)
    assert fea.side_by_side(250000) == 3                     # Amit's PC: 8 cores, free memory for 3 solves
    monkeypatch.setattr(fea, "_free_gb", lambda: 3.0)
    assert fea.side_by_side(250000) == 1                     # little free memory: one after the other
    monkeypatch.setattr(fea, "_free_gb", lambda: None)
    monkeypatch.setattr(fea.os, "cpu_count", lambda: 2)
    assert fea.side_by_side(250000) == 1                     # two cores: one after the other
    monkeypatch.setenv("DTC_FEA_PARALLEL", "2")
    assert fea.side_by_side(250000) == 2
    assert fea._free_gb() is None or fea._free_gb() > 0


def test_the_solver_gets_the_cores_left_free(monkeypatch):
    monkeypatch.setattr(fea.os, "cpu_count", lambda: 8)
    fea._SIDE["n"] = 3
    try:
        env = fea._solver_env()
    finally:
        fea._SIDE["n"] = 1
    assert env["OMP_NUM_THREADS"] == "2" and env["CCX_NPROC_EQUATION_SOLVER"] == "2"
    assert fea._solver_env()["OMP_NUM_THREADS"] == "8"


def test_parts_are_checked_side_by_side_and_stored_in_page_order(monkeypatch):
    import threading
    import time
    pid = _sheet_part("FP9")
    monkeypatch.setenv("DTC_FEA_PARALLEL", "3")
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(fea, "_picture", lambda *a: b"png")
    busy, most, lock = [0], [0], threading.Lock()
    base = _fake_check()

    def check(*a, **k):
        with lock:
            busy[0] += 1
            most[0] = max(most[0], busy[0])
        time.sleep(0.3)
        with lock:
            busy[0] -= 1
        return base(*a, **k)
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "_same_key", lambda c, shape, patch, strip, R: (id(c),))      # every part different
    said = []
    out = fea.run(pid, progress=lambda pct, text: said.append(text))
    d, rev, designs = register.tool_designs(pid)
    want = [(des["key"], c.no) for _, des in designs for c in fea.targets(des, des.get("part_type", ""))]
    assert [(r["tool_key"], r["item"]) for r in out["runs"]] == want                 # page order, every part
    assert len(want) >= 2 and most[0] >= 2                                            # more than one at a time
    assert most[0] <= 3
    assert any("parts at a time" in t for t in said) or most[0] == 1
    assert fea._SIDE["n"] == 1


def test_side_by_side_gives_the_same_results_as_one_after_the_other(monkeypatch):
    pid = _sheet_part("FP10")
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(fea, "_picture", lambda *a: b"png")
    seen = []
    monkeypatch.setattr(fea, "check_part", _fake_check(False, seen))
    one = fea.run(pid)
    monkeypatch.setenv("DTC_FEA_PARALLEL", "3")
    three = fea.run(pid)
    keep = ("tool_key", "item", "max_deflection_mm", "max_von_mises_mpa", "ok", "force_n", "same_as")
    assert [{k: r.get(k) for k in keep} for r in one["runs"]] == [{k: r.get(k) for k in keep} for r in three["runs"]]


def test_a_part_that_cannot_be_checked_side_by_side_still_lets_the_others_finish(monkeypatch):
    pid = _sheet_part("FP11")
    monkeypatch.setenv("DTC_FEA_PARALLEL", "3")
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(fea, "_picture", lambda *a: b"png")
    base = _fake_check()

    def check(shape, size, force_n, patch, strip, R, title=""):
        if "Die plate" in title:
            raise fea.FeaError("Gmsh could not mesh the part")
        return base(shape, size, force_n, patch, strip, R, title)
    monkeypatch.setattr(fea, "check_part", check)
    out = fea.run(pid)
    bad = [r for r in out["runs"] if r.get("failed")]
    good = [r for r in out["runs"] if not r.get("failed")]
    assert good and all("Die plate" in r["name"] for r in bad)
    assert out["failed"] == len(bad)


needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


@needs_solver
def test_a_real_check_side_by_side_gives_the_same_numbers(monkeypatch):
    """Real Gmsh + CalculiX on two parts at once: the same meshes and the same results as one after the other."""
    from tests.test_fea_all_dies import _slotted_plate
    R = dict(fea.rules("sheet_metal"), fea_mesh_mm=14.0)
    a, b = _slotted_plate(slots=6, gap=20.0), _slotted_plate(L=200.0, W=140.0, slots=4, gap=25.0)
    solo = [fea.check_part(fea._fea_shape(c, 7.0)[0], c.size, 50000.0, (100, 60), None, R, "t") for c in (a, b)]
    from concurrent.futures import ThreadPoolExecutor
    fea._SIDE["n"] = 2
    try:
        with ThreadPoolExecutor(2) as ex:
            both = list(ex.map(lambda c: fea.check_part(fea._fea_shape(c, 7.0)[0], c.size, 50000.0, (100, 60), None, R, "t"), (a, b)))
    finally:
        fea._SIDE["n"] = 1
    for x, y in zip(solo, both):
        assert (x["elements"], x["max_deflection_mm"], x["max_von_mises_mpa"]) == (y["elements"], y["max_deflection_mm"], y["max_von_mises_mpa"])


# ---------- the old "stopped" note ----------

def test_the_old_stop_note_of_a_pack_goes_once_a_newer_check_has_results(monkeypatch):
    from datetime import datetime, timedelta
    pid = _sheet_part("FP12")
    items = [{"kind": "job", "path": "fea", "status": "failed", "reason": "CalculiX took more than 10 minutes", "label": "FEA"}]
    t0 = datetime(2026, 12, 13, 13, 55)
    with db.engine().begin() as conn:
        conn.execute(db.output_packs.insert().values(part_id=pid, rev_no=1, status="done", items=items, created_at=t0,
                                                     started_at=t0, finished_at=t0))
    assert fea.last_job(pid)["status"] == "failed"                                  # nothing newer: the reason shows
    with db.engine().begin() as conn:
        conn.execute(db.tool_fea_runs.insert().values(part_id=pid, rev="00", tool_key="die1", item="01", name="Bottom shoe",
                                                      result={"ok": True}, png=None, by="test", at=t0 + timedelta(hours=12)))
    assert fea.last_job(pid) is None                                                 # a newer check: its results show
    js = (__import__("pathlib").Path(__file__).resolve().parents[1] / "frontend" / "parts.js").read_text()
    assert 'data-fea-stopped' in js and 'querySelector("[data-fea-stopped]")?.remove()' in js
