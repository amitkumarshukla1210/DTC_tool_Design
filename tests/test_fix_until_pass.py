"""Stage 78c, round R3 (owner's decisions 17 Dec 2026): FEA "Fix until pass", end to end.

    1. Scope: the FEA fix (Simulation 1 part 3D fix = R4, Simulation 2 mould fix = R5).
    2. Any logged-in user approves; who, when, the ceiling and the note are kept (History "fea_fix_approved").
    3. Next fix after the support rules are used up: thicker B plate / bottom shoe in steps up to a master-data max, then the next
       bigger mould base (moulds). Steel grade: each part against its own steel; an insert over it gets a stronger steel.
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
    assert r.status_code == 400 and "nothing to fix" in r.text.lower()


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
    # 25 Dec 2026: a line at Go with risk is corrected only after the user sets it to Do correction
    r = client.post(f"/api/parts/{pid}/fea/fix-until-pass", json={"ceiling_pct": 50})
    assert r.status_code == 400 and "goes with risk" in r.json()["detail"]
    row = next(p for t in client.get(f"/api/parts/{pid}/fea").json()["tools"] for p in t["parts"] if p["name"].startswith("B plate"))
    assert client.post(f"/api/parts/{pid}/fea/decisions", json={"lines": [{"run_id": row["run"]["id"], "decision": "correct"}]}).status_code == 200
    assert _run(pid, ceiling_pct=50)["last"]["result"] == "Pass"
    client.get(f"/api/parts/{pid}/steps")                       # the Revisions tab: the risk is closed
    assert client.get(f"/api/projects/{proj}/dashboard").json()["open_risks"]["parts"] == 0


# ---------- owner's decision "Limit per steel grade" (17 Dec 2026) ----------
# Root cause (flow check, sample diecast_low): after the Real split load the B plate passed, but the core insert showed 370 MPa
# against the single limit fea_allow_stress_mpa 300 MPa - a limit meant for P20, used for every steel. Each FEA part is now checked
# against the allowed stress of its own steel (Tool materials allow_stress_mpa); an insert still over it gets the next
# stronger steel of the same use. The die-casting inserts carried no steel in the tool design (BOM names "Cover die insert" /
# "Ejector die insert" were not found), so they could not use the H13 limit - fixed too.

def _fake_insert(monkeypatch, stress: float):
    """check_part: the core insert has `stress` MPa; it is OK when its steel allows it (the limit the FEA passes in R)."""
    seen = []

    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        mine = "Core insert" in title
        s_ = stress if mine else 50.0
        ok = s_ <= R["fea_allow_stress_mpa"]
        if mine:
            seen.append((R.get("_steel"), R["fea_allow_stress_mpa"]))
        return {"max_deflection_mm": 0.01, "max_von_mises_mpa": s_, "limit_deflection_mm": 0.05,
                "limit_stress_mpa": R["fea_allow_stress_mpa"], "steel": R.get("_steel") or "", "ok_deflection": True,
                "ok_stress": ok, "ok": ok, "force_n": force_n, "pressure_mpa": 1.0, "loaded_area_mm": [1, 1], "support": "test",
                "strip_mm": strip, "nodes": 10, "elements": 10, "mesh_mm": 10.0, "mesh_note": "", "is_example": True, "png": b"png",
                "_raw": (0.01, s_, 1.0, {1: (0, 0, 0)}, {1: (0, 0, 0.01)}, [1])}
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    return seen


def test_every_steel_has_its_allowed_stress_in_master_data():
    from backend.app import mould_db
    rows = {r["code"]: r for r in mould_db.tables()["tool_materials"]}
    assert rows["P20 (1.2311)"]["allow_stress_mpa"] == 300                     # the old single limit, for P20
    assert rows["H13 (1.2344)"]["allow_stress_mpa"] == 450 and rows["C45 / S50C"]["allow_stress_mpa"] == 120
    assert fea.seed_steels() == 0                                              # delivered rows are filled
    R = fea.rules("plastic")
    assert fea.steel_limit("H13 (1.2344)", R) == (450.0, "steel H13 (1.2344) (Tool materials allow_stress_mpa)")
    assert fea.steel_limit("", R)[0] == R["fea_allow_stress_mpa"] and fea.steel_limit("nonsense", R)[0] == R["fea_allow_stress_mpa"]
    now, nxt = mould_support.stronger_steel("2738 (1.2738)", 370.0, 1.0)
    assert now["allow_stress_mpa"] == 320 and nxt["code"] == "1.2767 (45NiCrMo16)"     # cheapest core / cavity steel ≥ 370 MPa
    assert nxt["application"] == now["application"]
    assert mould_support.stronger_steel("Tungsten carbide (K20 / G20)", 900.0, 1.0)[1] is None   # no value: no step


def test_die_casting_inserts_carry_their_hot_work_steel_and_are_checked_against_it(monkeypatch):
    seen = _fake_insert(monkeypatch, 370.0)
    pid = add_part(project("FU8"), "plastic_cover.step", "Aluminium ADC12 / A383", "die_casting", "FU8-1")
    register.compute_tool(pid, "test")
    _, _, designs = register.tool_designs(pid)
    steels = {c.name: c.material for c in designs[0][1]["components"] if "insert" in c.name.lower()}
    from backend.app import mould_db
    rows = {r["code"]: r for r in mould_db.tables()["tool_materials"]}
    steel = steels.get("Core insert")
    assert steel and steels.get("Cavity insert") and rows[steel]["application"] == "hot_work", steels    # H13 family (grade rules)
    out = fea.run(pid)
    core = next(r for r in out["runs"] if r["name"] == "Core insert")
    assert core["steel"] == steel and core["limit_stress_mpa"] == rows[steel]["allow_stress_mpa"] == 450
    assert core["ok"] and seen[-1] == (steel, 450.0)                                                # 370 < 450: Pass


def test_insert_over_its_steel_gets_a_stronger_steel_until_the_fea_passes(monkeypatch):
    seen = _fake_insert(monkeypatch, 370.0)
    pid = add_part(project("FU9"), code="FU9-1")                                  # plastic, inserts of 2738 (320 MPa)
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_tool(pid, "test")
    fea.run(pid)
    s = client.get(f"/api/parts/{pid}/fea").json()
    core = next(p["run"] for t in s["tools"] for p in t["parts"] if p["name"] == "Core insert")
    assert not core["ok"] and core["steel"] == "2738 (1.2738)" and core["limit_stress_mpa"] == 320
    assert s["fix_offered"]
    cost0 = float(register.part_detail(pid, with_rm=False)["tool_capex_inr"])
    p = client.get(f"/api/parts/{pid}/fea/fix-until-pass").json()
    assert p["first_step"]["lever"] == "grade" and p["first_step"]["after"]["steel"] == "1.2767 (45NiCrMo16)"
    assert "does not bend less" in p["first_step"]["why"]
    last = _run(pid, ceiling_pct=10, note="stronger insert steel")["last"]
    assert last["result"] == "Pass", last
    assert [x["lever"] for x in last["steps"]] == ["grade"] and last["steps"][0]["fea"] == "Pass"
    # the Tool BOM line, the tool design and the FEA all use the new steel; the tool cost went up by the steel price
    ti = register.part_detail(pid, with_rm=False)["tool_inputs"]
    assert any(v.get("grade") == "1.2767 (45NiCrMo16)" for v in (ti.get("bom") or {}).values())
    _, _, designs = register.tool_designs(pid)
    assert next(c for c in designs[0][1]["components"] if c.name == "Core insert").material == "1.2767 (45NiCrMo16)"
    assert seen[-1] == ("1.2767 (45NiCrMo16)", 530.0)
    cost1 = float(register.part_detail(pid, with_rm=False)["tool_capex_inr"])
    assert cost1 >= cost0 and last["steps"][0]["cost_change_pct"] >= 0
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "frontend" / "parts.js").read_text(encoding="utf-8")
    assert 'x.lever === "grade"' in page and "Stronger steel" in page and "data-fea-steel" in page


def test_insert_over_the_strongest_steel_says_no_fix_left(monkeypatch):
    _fake_insert(monkeypatch, 5000.0)
    pid = add_part(project("FU10"), code="FU10-1")
    register.compute_tool(pid, "test")
    fea.run(pid)
    last = _run(pid, ceiling_pct=100)["last"]
    assert last["result"] != "Pass"
    p = mould_support.propose(pid)
    assert not p["dies"] and p["stopped"] and "no stronger steel" in p["stopped"][0]["why"]


def _fake_stress(monkeypatch, name: str, stress: float):
    """check_part: the part named `name` bends little but has `stress` MPa whatever its thickness (stress where it rests on its
    supports); OK when its steel allows it."""
    seen = []

    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        mine = name in title
        s_ = stress if mine else 50.0
        ok = s_ <= R["fea_allow_stress_mpa"]
        if mine:
            seen.append((float(size[2]), R.get("_steel"), R["fea_allow_stress_mpa"]))
        return {"max_deflection_mm": 0.01, "max_von_mises_mpa": s_, "limit_deflection_mm": 0.05,
                "limit_stress_mpa": R["fea_allow_stress_mpa"], "steel": R.get("_steel") or "", "ok_deflection": True,
                "ok_stress": ok, "ok": ok, "force_n": force_n, "pressure_mpa": 1.0, "loaded_area_mm": [1, 1],
                "support": "test (parallels)", "strip_mm": strip, "nodes": 10, "elements": 10, "mesh_mm": 10.0, "mesh_note": "",
                "is_example": True, "png": b"png", "_raw": (0.01, s_, 1.0, {1: (0, 0, 0)}, {1: (0, 0, 0.01)}, [1])}
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    return seen


def test_sheet_shoe_over_its_steel_takes_the_cheaper_of_thicker_and_stronger_steel(monkeypatch):
    """Owner 18 Dec 2026, "cheapest fix first" (replaces "thicker first" for plates / shoes): a C45 shoe over its 120 MPa that bends
    little (131 MPa, as the real test die) can be made thicker or of a stronger plate steel; each step prices both with the real
    tool cost calculation and takes the cheaper one. Here a 5 mm thicker shoe (+₹ a few hundred) is cheaper than a 4140 die set
    (+₹ a few thousand), so thicker is taken while it helps; when thickness helps no more the steel is changed and the FEA passes."""
    from backend.app import die_support, mould_db
    pid = _sheet_part("FU11")
    seen = _fake_stress(monkeypatch, "Bottom shoe", 131.0)
    monkeypatch.setattr(die_support, "rules", _rules_small)
    fea.run(pid)
    R = _rules_small()
    assert seen[0][1] == "C45 / S50C" and seen[0][2] == 120.0
    last = _run(pid, ceiling_pct=500)["last"]
    assert last["result"] == "Pass", last
    levers = [s["lever"] for s in last["steps"]]
    assert levers[-1] == "grade" and "grade" not in levers[:-1] and len(levers) <= 4, levers
    # the thicker step on the same parallels says both prices and took the cheaper (thicker)
    cmp_ = [s["what"] for s in last["steps"] if "Cheapest fix first" in s["what"]]
    assert cmp_ and "Cheapest fix first: thicker +₹" in cmp_[0], cmp_
    t_inr, s_inr = (float(x.split("+₹")[1].split(" ")[0].replace(",", "")) for x in cmp_[0].split("Cheapest fix first:")[1].split("against"))
    assert 0 < t_inr < s_inr
    assert "C45 / S50C →" in last["steps"][-1]["what"]
    thick, steel, allow = seen[-1]
    assert R["shoe_fix_max_mm"] >= thick > seen[0][0] and steel != "C45 / S50C" and allow == 220.0
    rows = {r["code"]: r for r in mould_db.tables()["tool_materials"]}
    assert rows[steel]["material_type"] == rows["C45 / S50C"]["material_type"] and "pin" not in steel.lower()
    # the Tool BOM die set line carries the new steel, priced higher, and the design's shoes are drawn of it
    ti = register.part_detail(pid, with_rm=False)["tool_inputs"]
    assert any(k.endswith("|__base__") and v.get("grade") == steel for k, v in (ti.get("bom") or {}).items())
    _, _, designs = register.tool_designs(pid)
    assert any(c.material == steel for _, des in designs for c in des["components"] if c.name.startswith("Bottom shoe"))


def test_cheapest_fix_first_takes_the_stronger_steel_when_it_costs_less(monkeypatch):
    """The same C45 shoe, but here the stronger steel prices below the thicker shoe: after the parallels the steel is changed at
    once (no thicker steps), and the FEA passes. The step says both prices."""
    from backend.app import die_support
    pid = _sheet_part("FU13")
    _fake_stress(monkeypatch, "Bottom shoe", 131.0)
    monkeypatch.setattr(die_support, "rules", _rules_small)
    real = register.tool_cost_if

    def priced(part_id, patch):
        v = real(part_id, patch)
        bom = (patch.get("tool_inputs") or {}).get("bom") or {}
        thick = any((x or {}).get("shoe_mm", 0) > (x or {}).get("shoe_base_mm", 1e9)
                    for x in ((patch.get("sheet_inputs") or {}).get("die_support") or {}).get("dies", {}).values())
        return v + (50000.0 if thick and not any(k.endswith("|__base__") for k in bom) else 0.0)   # thicker made dearer
    monkeypatch.setattr(register, "tool_cost_if", priced)
    fea.run(pid)
    last = _run(pid, ceiling_pct=500)["last"]
    assert last["result"] == "Pass", last
    levers = [s["lever"] for s in last["steps"]]
    assert levers == ["support", "grade"], levers                  # parallels, then the cheaper stronger steel at once
    w = last["steps"][-1]["what"]
    assert "Cheapest fix first: stronger steel" in w and "instead of a thicker shoe" in w, w


def test_mould_b_plate_over_its_steel_takes_the_cheaper_of_thicker_and_stronger_steel(monkeypatch):
    """Moulds, the same rule: the B plate rests on pillars (no more help) and is over its steel's stress only; each step prices a
    thicker B plate / bigger base against a stronger mould base plate steel and takes the cheaper; the FEA passes."""
    pid, own = _mould_with_pillars_used_up("FU15", monkeypatch)
    fea.run(pid)     # the B plate's own steel and limit
    lim = next(r for r in fea.latest(pid, register.tool_designs(pid)[1]["rev"]).values() if r["name"].startswith("B plate"))
    seen = _fake_stress(monkeypatch, "B plate", float(lim["limit_stress_mpa"]) + 15)
    fea.run(pid)
    last = _run(pid, ceiling_pct=500)["last"]
    assert last["result"] == "Pass", last
    assert last["steps"][-1]["lever"] == "grade" and "mould base plate steel" in last["steps"][-1]["what"]
    assert any("Cheapest fix first" in s["what"] for s in last["steps"]), [s["what"] for s in last["steps"]]
    assert seen[-1][1] != lim["steel"] and seen[-1][2] > float(lim["limit_stress_mpa"])
    ti = register.part_detail(pid, with_rm=False)["tool_inputs"]
    assert (ti.get("bom") or {}).get("__base__", {}).get("grade") == seen[-1][1]


def test_die_set_in_a_stronger_plate_steel_costs_its_extra_steel_value():
    """Root cause found for "cheapest fix first": a die set / mould base has a catalogue price for its catalogue plate steel, and
    a stronger steel chosen on the Tool BOM cost nothing more (C45 → EN19 die set: +₹0), so a steel change always looked free.
    Now it costs the catalogue price + base weight × (rate of the new steel - rate of the catalogue steel)."""
    from backend.app import rates
    pid = _sheet_part("FU14")
    register.compute_tool(pid, "test")
    tr0 = register.tool_trace(pid)
    line0 = next(x for x in tr0["lines"] if x.get("is_base"))
    key, cat = line0["key"], line0["grade"]
    assert cat == "C45 / S50C"
    r = client.put(f"/api/parts/{pid}/tool-bom/grade", json={"keys": [key], "grade": "EN19 (42CrMo4) plates"})   # Tool BOM page
    assert r.status_code == 200, r.text
    register.compute_tool(pid, "test: EN19 die set")
    tr1 = register.tool_trace(pid)
    line1 = next(x for x in tr1["lines"] if x["key"] == key)
    country, as_of = tr1["country"], tr1["as_of"]
    r_new = rates.lookup("tool_material", "EN19 (42CrMo4) plates", country, as_of)["value"]
    r_cat = rates.lookup("tool_material", cat, country, as_of)["value"]
    extra = line0["weight_each_kg"] * (r_new - r_cat)
    assert extra > 0 and line1["grade"].startswith("EN19")
    assert abs(line1["total"] - (line0["total"] + extra)) < 1.0, (line0["total"], line1["total"], extra)
    assert tr1["value_inr"] > tr0["value_inr"]


def test_forging_dies_keep_the_forging_design_rule_not_the_steel_limit(monkeypatch):
    """Owner 18 Dec 2026: the flow check found the forging finisher dies (steel 1.2714, 496 MPa) failing against the steel's
    370 MPa; before R3 they were checked against the forging Design rule (700 MPa EXAMPLE). Forging keeps its own rule."""
    seen = _fake_stress(monkeypatch, "Finisher", 496.0)
    pid = add_part(project("FU12"), "forged_flange.step", "C45 (EN8) forging steel", "forging_hot_closed", "FU12-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
    register.compute_tool(pid, "test")
    out = fea.run(pid)
    fin = [r for r in out["runs"] if r["name"].startswith("Finisher")]
    R = fea.rules("forging")
    assert fin and all(r["ok"] and r["limit_stress_mpa"] == R["fea_allow_stress_mpa"] for r in fin), fin
    assert R["fea_allow_stress_mpa"] > 496 and all(x[2] == R["fea_allow_stress_mpa"] for x in seen)
    assert fea.steel_limit("1.2714 (55NiCrMoV7) die block", R)[0] == 370.0        # the steel's own value is still there
