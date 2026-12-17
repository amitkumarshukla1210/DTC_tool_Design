"""Stage 78c, round R3 (owner's decisions 17 Dec 2026): FEA "Fix until pass", end to end.

    1. Scope: the FEA fix (Simulation 1 part 3D fix = R4, Simulation 2 mould fix = R5).
    2. Any logged-in user approves; who, when, the ceiling and the note are kept (History "fea_fix_approved").
    3. Next fix after the support rules are used up: thicker B plate / bottom shoe in steps up to a master-data max, then the next
       bigger mould base (moulds). Steel grade does not reduce bending, so no grade step.
    4. One approval, then fix → FEA → fix ... by itself; each step its own tool design revision.
    5. Cost ceiling: default +10 % of the tool cost at the approval (Design rules fix_cost_ceiling_pct), changeable each time.
The FEA here is a fake (seconds, no CalculiX): the B plate / bottom shoe passes from a given thickness on, as a real plate
does when it is thick enough. Synthetic parts only."""

from fastapi.testclient import TestClient

from backend.app import fea, fix_until_pass, mould_support, register, sim_jobs, step_revs
from backend.app.main import app
from tests.test_fea_all_dies import _sheet_part
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def _fake(monkeypatch, name: str, pass_from_mm: float):
    """check_part: the part whose name contains `name` bends like a plate (~ 1 / thickness³) and is over the 0.05 mm limit while
    thinner than pass_from_mm."""
    seen = []

    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        # a plate bends ~ 1 / thickness³: exactly at the 0.05 mm limit at pass_from_mm
        h = float(size[2])
        mine = name in title
        defl = 0.05 * (pass_from_mm / h) ** 3 if mine and pass_from_mm > 0 else 0.01
        bad = mine and h < pass_from_mm - 1e-6
        if mine:
            seen.append(h)
        return {"max_deflection_mm": round(defl, 5) if bad else min(defl, 0.05), "max_von_mises_mpa": 120.0 if bad else 50.0,
                "limit_deflection_mm": 0.05, "limit_stress_mpa": 300.0, "ok_deflection": not bad, "ok_stress": True, "ok": not bad,
                "force_n": force_n, "pressure_mpa": 1.0, "loaded_area_mm": [1, 1], "support": "test (parallels / pillars)",
                "strip_mm": strip, "nodes": 10, "elements": 10, "mesh_mm": 10.0, "mesh_note": "", "is_example": True, "png": b"png",
                "_raw": (0.01, 50.0, 1.0, {1: (0, 0, 0)}, {1: (0, 0, 0.01)}, [1])}
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    return seen


def _mould_with_pillars_used_up(code, monkeypatch):
    """A plastic mould whose B plate already rests on support pillars and no more pillars help (as the large tub)."""
    pid = add_part(project(code), code=f"{code}-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_tool(pid, "test")
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    box = des["ejector_box"]
    pts, span = mould_support.place(box, 1, mould_support.rules(des["part_type"]), 20.0)
    ti = dict(register.part_detail(pid, with_rm=False).get("tool_inputs") or {})
    ti["mould_support"] = {"pillars": [list(p) for p in pts], "d_mm": 20.0, "h_mm": box["h"], "span_mm": span, "rows": 1, "rev": 1}
    register.update_part(pid, {"tool_inputs": ti}, refresh=False)
    register.compute_tool(pid, "test: pillars in")
    monkeypatch.setattr(mould_support, "place", lambda *a, **k: ([], 0.0))     # no more rows / larger pillars fit
    own = float(register.tool_trace(pid)["base"]["b_plate_mm"])
    return pid, own


def _run(pid, **body):
    r = client.post(f"/api/parts/{pid}/fea/fix-until-pass", json=body)
    assert r.status_code == 200, r.text
    job = sim_jobs.wait(r.json()["job"]["id"], 900)
    assert job and job["status"] == "done", job
    return client.get(f"/api/parts/{pid}/fea/fix-until-pass").json()


def _history(pid, action):
    from sqlalchemy import select

    from backend.app import projects_db as db
    with db.engine().connect() as conn:
        return [r.detail for r in conn.execute(select(db.history.c.detail).where(
            (db.history.c.entity == "part") & (db.history.c.entity_id == pid) & (db.history.c.action == action)))]


def test_rules_are_shipped_in_master_data():
    for pt in ("plastic", "die_casting", "sheet_metal"):
        R = fix_until_pass.rules(pt)
        assert R["fix_cost_ceiling_pct"] == 10.0 and R["fix_max_steps"] >= 4          # owner: +10 % of the tool cost
    assert fix_until_pass.seed() == {"added": 0} and mould_support.seed() == {"added": 0}
    R = mould_support.rules("plastic")
    assert R["mould_b_plate_step_mm"] > 0 and R["mould_b_plate_max_add_mm"] > 0
    from backend.app import die_support
    D = die_support.rules()
    assert D["shoe_fix_max_mm"] > D["shoe_max_mm"]


def test_mould_one_approval_then_thicker_b_plate_until_the_fea_passes(monkeypatch):
    pid, own = _mould_with_pillars_used_up("FU1", monkeypatch)
    seen = _fake(monkeypatch, "B plate", own + 20)
    fea.run(pid)
    cost0 = float(register.part_detail(pid, with_rm=False)["tool_capex_inr"])
    p = client.get(f"/api/parts/{pid}/fea/fix-until-pass").json()
    # the approval screen: FEA Fail, the first correction with before / after and why, the tool cost and the default ceiling
    assert p["fea"]["state"] == "Fail" and p["can_start"] and p["ceiling_pct"] == 10.0
    assert p["first_step"]["lever"] == "b_plate" and p["first_step"]["before"]["b_plate_mm"] == own
    assert p["tool_cost_inr"] == round(cost0, 2)
    rev0 = mould_support.current(register.part_detail(pid, with_rm=False)["tool_inputs"])["rev"]
    out = _run(pid, ceiling_pct=50, note="large tub: thicker B plate approved")
    last = out["last"]
    assert last["result"] == "Pass", last
    assert all(s["lever"] == "b_plate" for s in last["steps"]) and last["steps"][-1]["fea"] == "Pass"
    # each step is its own tool design revision; the B plate really is thicker in the design and in the FEA
    revs = [s["design_rev"] for s in last["steps"]]
    assert revs == list(range(rev0 + 1, rev0 + 1 + len(revs)))
    _, _, designs = register.tool_designs(pid)
    t = float(mould_support.b_plate_of(designs[0][1]).size[2])
    assert t >= own + 20 and seen[-1] == t
    assert any("B plate made" in n for n in designs[0][1]["notes"])
    # the extra steel is a BOM line of the tool cost, and the tool cost went up by it
    bom = client.get(f"/api/parts/{pid}/tool-bom").json()
    assert any(r.get("element", r.get("name", "")).startswith("B plate extra thickness") for r in bom.get("lines") or bom.get("cost_lines") or []) \
        or "B plate extra thickness" in str(bom)
    cost1 = float(register.part_detail(pid, with_rm=False)["tool_capex_inr"])
    assert cost1 > cost0 and last["steps"][-1]["cost_change_pct"] > 0
    # the approval is kept (who, ceiling, note) and the result is in History
    ap = _history(pid, "fea_fix_approved")
    assert ap and ap[-1]["ceiling_pct"] == 50 and ap[-1]["note"].startswith("large tub") and ap[-1]["by"]
    assert _history(pid, "fea_fix_until_pass")[-1]["result"] == "Pass"
    # the Revisions tab: FEA Pass on the last tool design revision; nothing blocks the outputs
    steps = {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert steps["fea"]["state"] == "Pass" and steps["tool_design"]["latest"]["numbers"]["design_rev"] == revs[-1]
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 200


def test_cost_ceiling_stops_and_asks_again_then_a_new_approval_goes_on(monkeypatch):
    pid, own = _mould_with_pillars_used_up("FU2", monkeypatch)
    _fake(monkeypatch, "B plate", own + 20)
    fea.run(pid)
    out = _run(pid, ceiling_pct=0)                          # no cost increase allowed: stops after the first step
    last = out["last"]
    assert last["result"] == "Cost ceiling" and len(last["steps"]) == 1, last
    assert "above the ceiling of 0%" in last["message"] and "Approve again" in last["message"]
    assert last["steps"][0]["fea"] == "Not run"                       # its FEA is not run: you decide first
    assert fix_until_pass.fea_state(pid)["state"] == "Not run"
    out = _run(pid)                                         # approve again with the default ceiling (10 %)
    last = out["last"]
    assert last["result"] == "Pass", last
    assert len(_history(pid, "fea_fix_approved")) == 2


def test_nothing_to_fix_when_the_fea_passes(monkeypatch):
    pid = add_part(project("FU3"), code="FU3-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_tool(pid, "test")
    _fake(monkeypatch, "B plate", 0)
    fea.run(pid)
    r = client.post(f"/api/parts/{pid}/fea/fix-until-pass", json={})
    assert r.status_code == 400 and "nothing to fix" in r.text


def test_sheet_die_shoe_thicker_beyond_its_max_until_the_fea_passes(monkeypatch):
    """The large tray / channel: the bottom shoe at shoe_max_mm (160) with every parallel that fits was still over the limit.
    Fix until pass makes it thicker beyond shoe_max_mm up to shoe_fix_max_mm; the die passes."""
    from backend.app import die_support
    pid = _sheet_part("FU4")
    R = die_support.rules()
    seen = _fake(monkeypatch, "Bottom shoe", R["shoe_max_mm"] + 30)
    fea.run(pid)
    out = _run(pid, ceiling_pct=500)
    last = out["last"]
    assert last["result"] == "Pass", last
    assert seen[-1] >= R["shoe_max_mm"] + 30 and seen[-1] <= R["shoe_fix_max_mm"]
    assert any("beyond shoe_max_mm" in s["what"] for s in last["steps"]), [s["what"] for s in last["steps"]]


def test_sheet_die_no_fix_left_says_so_and_offers_go_with_risk(monkeypatch):
    from backend.app import die_support
    pid = _sheet_part("FU5")
    _fake(monkeypatch, "Bottom shoe", 10_000)                # never passes
    monkeypatch.setattr(die_support, "rules", _rules_small)
    fea.run(pid)
    out = _run(pid, ceiling_pct=1000)
    last = out["last"]
    assert last["result"] in ("No fix left", "Stopped"), last
    assert "Go with risk" in last["message"]
    steps = {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert steps["fea"]["state"] == "Fail"
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409          # still blocked: Fix or Go with risk


def _rules_small():
    """The shipped rules with a small shoe_fix_max_mm, so the fixes run out in a few steps."""
    from backend.app import mould_db
    r = mould_db.design_rules("sheet_metal")
    from backend.app.die_support import RULES
    out = {k: float(r[k]["value"]) for k, *_ in RULES}
    out["shoe_fix_max_mm"] = out["shoe_max_mm"] + out["shoe_step_mm"]
    out["is_example"] = True
    return out


def test_revisions_tab_fix_for_fea_points_to_fix_until_pass(monkeypatch):
    pid, own = _mould_with_pillars_used_up("FU6", monkeypatch)
    _fake(monkeypatch, "B plate", own + 20)
    fea.run(pid)
    r = client.post(f"/api/parts/{pid}/steps/fea/fix", json={"note": "fix it"})
    assert r.status_code == 200, r.text
    assert r.json()["tab"] == "fea" and "Fix until pass" in r.json()["how"]
    assert step_revs.FIX["fea"][0] == "fea"


def test_fea_page_has_the_fix_until_pass_button():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend/part-extra.js").read_text() + \
        "".join(p.read_text() for p in (Path(__file__).resolve().parents[1] / "frontend").glob("*.js"))
    assert "fea/fix-until-pass" in js and "Fix until pass" in js


def test_dashboard_lists_parts_with_open_risks_until_the_check_passes(monkeypatch):
    """Stage 78d (owner 17 Dec 2026): a Dashboard tile 'Parts with open risks' with the list; the link opens the Revisions tab.
    The risk closes by itself when Fix until pass makes the FEA pass, and the part leaves the list."""
    pid, own = _mould_with_pillars_used_up("FU7", monkeypatch)
    _fake(monkeypatch, "B plate", own + 20)
    fea.run(pid)
    proj = register.part_detail(pid, with_rm=False)["project_id"]
    r = client.post(f"/api/parts/{pid}/steps/fea/risk", json={"reason": "trial tool: B plate checked at T0"})
    assert r.status_code == 200, r.text
    d = client.get(f"/api/projects/{proj}/dashboard").json()
    assert d["open_risks"]["parts"] == 1
    row = d["open_risks"]["rows"][0]
    assert row["part_id"] == pid and row["step"] == "fea" and row["step_label"] == "FEA" and row["reason"].startswith("trial tool")
    js = (__import__("pathlib").Path(__file__).resolve().parents[1] / "frontend/dashboard.js").read_text()
    assert "Parts with open risks" in js and "tab=revisions" in js
    assert _run(pid, ceiling_pct=50)["last"]["result"] == "Pass"
    client.get(f"/api/parts/{pid}/steps")                       # the Revisions tab: the risk closes on the FEA Pass
    assert client.get(f"/api/projects/{proj}/dashboard").json()["open_risks"]["parts"] == 0
