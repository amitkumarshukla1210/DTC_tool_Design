"""Stage 80 (R5) - Fix mould design from Simulation 2.

Root cause (flow check R4, samples plastic_low / diecast_low / eps): Simulation 2 listed sink marks, shrinkage porosity, air
traps and weak welds as warnings only; Simulation 2 passed while the part would be scrap, nothing offered a mould fix, and
the simulation did not know vents, overflows, coolers or squeeze pins (only the designed gate points).

Owner's decisions (19 Dec 2026): 1 the defects are a Fail too (block the Tool BOM / cost until fixed or Go with risk);
2 all five fix types (overflow + vent, vacuum valve, bubbler / jet cooler, squeeze pin, gate added); 3 each fix is modelled in
the simulation (gate = a real gate; overflow fills last; cooler = colder steel, cooling time worked out again; vent / vacuum /
squeeze pin clear the defect within a reach of Flow rules, EXAMPLE); 4 one draft with ticks and its cost, one approval by any
logged-in user = tool design Rev n+1, Simulation 2 runs again, a defect left is shown; 6 EPS walls too thin: no mould fix.

The solver tests run the real fill / cooling solver on small CadQuery parts (a few seconds each); the API tests run the real
tool design, Simulation 2 and tool cost of the sample plastic_cover.step."""

from __future__ import annotations

import cadquery as cq
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app import flow_sim, mould_db, mould_fix, process_params, register, sim_jobs, step_revs
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


# ---------------------------------------------------------------- the solver ----------

def _run(shape, pt, mat, gate, fixes=None, wall=2.5):
    v, t = shape.tessellate(0.1, 0.3)
    bb = shape.BoundingBox()
    facts = {"wall_mm": wall, "part_l": bb.xlen, "part_w": bb.ylen, "part_h": bb.zlen, "volume_cm3": shape.Volume() / 1000,
             "part_weight_g": shape.Volume() / 1000 * 2.6, "cavities": 1, "projected_area_cm2": bb.xlen * bb.ylen / 100,
             "density_g_cm3": 2.6}
    return flow_sim.run([(p.x, p.y, p.z) for p in v], [list(x) for x in t], pt, flow_sim.material(mat), process_params.window(mat),
                        facts, "z", 1, gate, fixes=fixes)


def _area_near(r, kind, at, reach):
    return sum(c["area_cm2"] for c in r["clusters"].get(kind) or []
               if np.linalg.norm(np.asarray(c["centre_mm"]) - np.asarray(at)) <= reach)


RING = cq.Workplane("XY").circle(100).circle(85).extrude(1.0).val()          # plastic: weak weld + short shot opposite the gate
FAR = cq.Workplane("XY").box(200, 40, 3).union(cq.Workplane("XY").center(90, 0).rect(20, 40).extrude(-1.0).translate((0, 0, -1.5))).val()
CUP = cq.Workplane("XY").box(150, 60, 30).faces(">Z").shell(-2.5).val()


def test_fix_rules_are_shipped_as_examples():
    fr = {(r["part_type"], r["name"]): r for r in mould_db.tables()["flow_rules"]}
    for pt, name in (("plastic", "fix_vent_reach_mm"), ("plastic", "fix_cooler_drop_c"), ("die_casting", "fix_squeeze_reach_mm"),
                     ("die_casting", "fix_overflow_reach_mm"), ("die_casting", "fix_vacuum_reach_mm"), ("eps", "fix_vent_reach_mm")):
        assert fr[(pt, name)]["is_example"], (pt, name)
    dr = mould_db.design_rules("die_casting")
    assert dr["fix_squeeze_max_cm2"]["is_example"] and dr["fix_vacuum_min_cm2"]["is_example"]
    els = {(e["part_type"], e["element"]) for e in mould_db.tables()["bom_elements"]}
    for pt, el in (("plastic", "Bubbler (mould fix)"), ("plastic", "Vent plug (mould fix)"),
                   ("die_casting", "Vacuum valve / chill block (mould fix)"), ("die_casting", "Overflow & vent machining (mould fix)")):
        assert (pt, el) in els
    assert mould_fix.seed() == {"added": 0} and flow_sim.seed()["rules"] == 0                 # idempotent


def test_vent_clears_the_weak_weld_within_its_reach():
    gate = [-99.0, 0.0, 0.5]
    r0 = _run(RING, "plastic", "ABS", gate, wall=1.1)
    ww = r0["clusters"]["weak_weld"]
    assert ww, "the ring has a weak weld opposite the gate"
    at = ww[0]["centre_mm"]
    r1 = _run(RING, "plastic", "ABS", gate, fixes=[{"kind": "vent", "at_mm": at}], wall=1.1)
    reach = r1["fixes"][0]["reach_mm"]
    assert reach == pytest.approx(max(6.0, 3 * 1.1), abs=0.05)                            # Flow rules fix_vent_reach_mm
    assert r1["fix_cleared"]["weak_weld_cm2"] > 0
    assert _area_near(r1, "weak_weld", at, reach) == 0 < _area_near(r0, "weak_weld", at, reach)


def test_vent_and_vacuum_take_the_trapped_air_out():
    """The last-to-fill faces (no neighbour fills later) are the air traps; small ones are below min_defect_cm2 and not listed,
    so the raw face map is compared. A vent clears them within fix_vent_reach_mm; a vacuum valve (die casting) within
    fix_vacuum_reach_mm (10000 mm, EXAMPLE: the whole cavity)."""
    gate = [-74.0, 0.0, 0.0]
    r0 = _run(CUP, "plastic", "ABS", gate)
    trap0 = r0["_faces"]["air_trap"]
    assert trap0.sum() >= 1
    cen = np.asarray(r0["_faces"]["tri"]).mean(axis=1) if np.asarray(r0["_faces"]["tri"]).ndim == 3 else None
    i = int(np.nonzero(trap0)[0][0])
    at = [float(x) for x in cen[i]] if cen is not None else None
    assert at is not None
    r1 = _run(CUP, "plastic", "ABS", gate, fixes=[{"kind": "vent", "at_mm": at}])
    assert r1["fix_cleared"]["air_trap_cm2"] > 0 and r1["_faces"]["air_trap"].sum() < trap0.sum()
    d0 = _run(CUP, "die_casting", "Aluminium ADC12 / A383", gate)
    assert d0["_faces"]["air_trap"].sum() >= 1
    d1 = _run(CUP, "die_casting", "Aluminium ADC12 / A383", gate, fixes=[{"kind": "vacuum", "at_mm": [0.0, 0.0, 0.0]}])
    assert d1["_faces"]["air_trap"].sum() == 0 and d1["fix_cleared"]["air_trap_cm2"] > 0


def test_added_gate_fills_the_short_shot():
    gate = [-99.0, 0.0, 0.5]
    r0 = _run(RING, "plastic", "ABS", gate, wall=1.1)
    ss = r0["clusters"]["short_shot"]
    assert ss and ss[0]["area_cm2"] > 1
    at = ss[0]["centre_mm"]
    r1 = _run(RING, "plastic", "ABS", [gate, at], fixes=[{"kind": "gate", "at_mm": at}], wall=1.1)
    assert sum(c["area_cm2"] for c in r1["clusters"]["short_shot"]) < sum(c["area_cm2"] for c in ss)


def test_squeeze_pin_feeds_the_porosity_under_it_only():
    gate = [-99.0, 0.0, 1.0]
    r0 = _run(FAR, "die_casting", "Aluminium ADC12 / A383", gate)
    por = r0["clusters"]["porosity"]
    assert por and por[0]["area_cm2"] > 5
    at = por[0]["centre_mm"]
    r1 = _run(FAR, "die_casting", "Aluminium ADC12 / A383", gate, fixes=[{"kind": "squeeze", "at_mm": at}])
    reach = r1["fixes"][0]["reach_mm"]
    assert reach == pytest.approx(max(6.0, 3 * 2.5), abs=0.05)
    assert r1["fix_cleared"]["porosity_cm2"] > 0
    left = sum(c["area_cm2"] for c in r1["clusters"]["porosity"])
    assert 0 < left < sum(c["area_cm2"] for c in por)          # a cluster larger than the reach: what is left is shown


def test_bubbler_shortens_the_cooling_of_the_hot_spot():
    gate = [-74.0, 0.0, -14.5]
    r0 = _run(CUP, "plastic", "ABS", gate)
    por = r0["clusters"]["porosity"]
    assert por
    at = por[0]["centre_mm"]
    r1 = _run(CUP, "plastic", "ABS", gate, fixes=[{"kind": "cooler", "at_mm": at}])
    f = r1["fixes"][0]
    assert f["kind"] == "cooler" and f["drop_c"] == 25 and f["time_after_s"] < f["time_before_s"]
    assert sum(c["area_cm2"] for c in r1["clusters"]["porosity"]) <= sum(c["area_cm2"] for c in por)


def test_no_fixes_gives_the_same_result_as_before():
    gate = [-99.0, 0.0, 0.5]
    a = _run(RING, "plastic", "ABS", gate, wall=1.1)
    b = _run(RING, "plastic", "ABS", gate, fixes=[], wall=1.1)
    assert a["results"] == b["results"] and a["clusters"] == b["clusters"] and b["fixes"] == [] and b["fix_cleared"] == {}


# ---------------------------------------------------------------- the defects are a Fail ----------

def test_a_defect_alone_makes_simulation_2_a_fail():
    for text in ("Sink mark / void risk on 8.1 cm² (...)", "Air traps on 0.4 cm² (...)", "Gas porosity / blow-hole risk at ...",
                 "Shrinkage porosity on 6.0 cm² (...)", "Cold-shut risk where the metal fronts meet ...", "Weak / visible weld lines on 1 cm²"):
        assert text.startswith(step_revs.SIM2_HARD + step_revs.SIM2_DEFECTS), text
    assert not "Weld lines on 10.1 cm²".startswith(step_revs.SIM2_HARD + step_revs.SIM2_DEFECTS)   # hot welds stay a Watch


# ---------------------------------------------------------------- the page: draft, cost, approval ----------

def _part(code, material="ABS", process="injection_moulding", volume=20000):
    pid = add_part(project(code), material=material, process=process, code=f"{code}-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": volume})
    register.compute_tool(pid, "test")
    return pid


def _sim2(pid):
    r = client.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "design", "video": False})
    assert r.status_code == 200, r.text
    j = sim_jobs.wait(r.json()["id"], 1200)
    assert j["status"] == "done", j
    return j


def _sim2_step(pid):
    return {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}["sim2"]


def test_plastic_sink_draft_approval_rev01_and_simulation_2_again():
    pid = _part("MF1")
    _sim2(pid)
    s = _sim2_step(pid)
    assert s["state"] == "Fail" and "Sink mark" in s["latest"]["detail"]                 # decision 1: a defect is a Fail
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409
    r = client.get(f"/api/parts/{pid}/mould-fix")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["items"] and all(i["kind"] == "cooler" for i in d["items"]) and d["changed"]
    c = d["cost"]
    assert c["tool_after_inr"] > c["tool_before_inr"] and c["tool_change_inr"] == pytest.approx(c["tool_after_inr"] - c["tool_before_inr"], abs=0.01)
    # untick one: the cost is worked out again for the ticked ones only
    keep = [i["id"] for i in d["items"]][:1]
    one = client.get(f"/api/parts/{pid}/mould-fix", params={"ids": ",".join(keep)}).json()
    assert 0 < one["cost"]["tool_change_inr"] < c["tool_change_inr"]
    a = client.post(f"/api/parts/{pid}/mould-fix", json={"note": "test"})
    assert a.status_code == 200, a.text
    ap = a.json()["approval"]
    assert ap["design_rev"] == d["design_rev"] + 1 and ap["by"] and ap["at"] and len(ap["fixes"]) == len(d["items"])
    assert register.part_detail(pid, with_rm=False)["tool_cost_inr"] == pytest.approx(c["tool_after_inr"], abs=0.01)
    hist = client.get(f"/api/parts/{pid}/mould-fix/history").json()
    assert hist[-1]["design_rev"] == ap["design_rev"]
    # the mould design draws the bubblers; the BOM has them; Simulation 2 is out of date and models them when run again
    lines = {l["element"]: l for l in register.tool_trace(pid)["lines"]}
    assert lines["Bubbler (mould fix)"]["quantity"] == len(d["items"])
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    assert len([f for f in des["mould_fixes"] if f["kind"] == "cooler"]) == len(d["items"]) and des["design_rev"] == ap["design_rev"]
    j = _sim2(pid)
    run = register.sim_run(pid, j["run_id"])
    summ = run.get("summary") or run
    assert summ["fixes"] and all(f["time_after_s"] < f["time_before_s"] for f in summ["fixes"] if f["kind"] == "cooler")
    # owner's decision 4: a defect left is shown, never fixed again without the user
    s = _sim2_step(pid)
    if s["state"] == "Fail":
        again = client.get(f"/api/parts/{pid}/mould-fix").json()
        assert again["design_rev"] == ap["design_rev"]


def test_eps_walls_too_thin_get_no_mould_fix():
    pid = _part("MF2", "EPS bead grade S (20 kg/m3)", "eps_moulding", 100000)
    _sim2(pid)
    d = client.get(f"/api/parts/{pid}/mould-fix").json()
    assert not d["items"] and any("thin" in x["why"].lower() or "thin" in x["what"].lower() for x in d["not_mould"])
    r = client.post(f"/api/parts/{pid}/mould-fix", json={})
    assert r.status_code == 400


def test_every_fix_kind_is_drawn_costed_and_reaches_simulation_2():
    pid = _part("MF3", "Aluminium ADC12 / A383", "die_casting", 10000)
    j = _sim2(pid)
    run = register.sim_run(pid, j["run_id"])
    trap = [30.0, 10.0, -15.0]          # the placing is what this test checks; the air-trap clearing: test_vent_and_vacuum_*
    items = [{"id": "vent-air_trap-1", "kind": "vent", "defect": "air_trap", "at_mm": trap},
             {"id": "overflow-weak_weld-1", "kind": "overflow", "defect": "weak_weld", "at_mm": [59.0, 20.0, 10.0]},
             {"id": "vacuum-air_trap-1", "kind": "vacuum", "defect": "air_trap", "at_mm": [0.0, 39.0, 0.0]},
             {"id": "gate-short_shot-1", "kind": "gate", "defect": "short_shot", "at_mm": [0.0, -39.0, 10.0]}]
    r = client.put(f"/api/parts/{pid}", json={"tool_inputs": {"mould_fix": {"rev": 1, "items": items}}})
    assert r.status_code == 200, r.text
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    drawn = {f["kind"] for f in des["mould_fixes"]}
    assert {"vent", "overflow", "vacuum"} <= drawn, (drawn, des.get("mould_fix_unplaced"))
    assert any(g.get("kind") == "added edge (mould fix)" for g in des["gates"])
    pts = register.design_gates(pid)
    assert len(pts["points"]) >= 2 and {f["kind"] for f in pts["fixes"]} >= {"vent", "overflow", "vacuum"}
    register.compute_tool(pid, "test")
    lines = {l["element"]: l for l in register.tool_trace(pid)["lines"]}
    for el in ("Vent plug (mould fix)", "Overflow & vent machining (mould fix)", "Vacuum valve / chill block (mould fix)",
               "Added gate & runner machining (mould fix)"):
        assert lines[el]["quantity"] >= 1, el
    j = _sim2(pid)
    run = register.sim_run(pid, j["run_id"])
    summ = run.get("summary") or run
    assert {f["kind"] for f in summ["fixes"]} >= {"vent", "overflow", "vacuum"}
    assert set(summ["fix_cleared"]) == {"air_trap_cm2", "porosity_cm2", "weak_weld_cm2"}


def test_simulation_page_has_the_fix_mould_design_button():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend/parts.js").read_text()
    assert "Fix mould design" in js and "/mould-fix" in js


def test_fea_correction_after_a_mould_fix_is_still_offered(monkeypatch):
    """Flow check R5, plastic_low: after Fix mould design (tool design Rev01) the B plate failed the FEA and Fix until pass said
    'no correction offered'. Root cause: mould_support.propose compared the FEA run's design revision (Rev01, the shared count)
    with the pillars' own count (Rev00), so every run looked old and was skipped."""
    from backend.app import fea
    from tests.test_fix_until_pass import _fake
    pid = _part("MF4")
    items = [{"id": "cooler-porosity-1", "kind": "cooler", "defect": "porosity", "at_mm": [-50.8, -32.0, -14.8]}]
    assert client.put(f"/api/parts/{pid}", json={"tool_inputs": {"mould_fix": {"rev": 1, "items": items}}}).status_code == 200
    register.compute_tool(pid, "test")
    _fake(monkeypatch, "B plate", 10_000)
    fea.run(pid)
    p = client.get(f"/api/parts/{pid}/fea/fix").json()
    assert p["design_rev"] == 1 and p["next_rev"] == 2
    assert p["dies"], p
    a = client.post(f"/api/parts/{pid}/fea/fix", json={"note": "test"})
    assert a.status_code == 200 and a.json()["design_rev"] == 2
    ti = register.part_detail(pid, with_rm=False)["tool_inputs"]
    assert ti["mould_fix"]["items"] == items                                  # the mould fix stays with the pillars


# ---------------------------------------------------------------- decision 8: the FEA of the squeeze pins in the draft ----------
# Flow check R5, sample diecast_low: Fix mould design added 4 squeeze pins (Ø10) into the core insert. The porosity went down
# (12.9 → 6.3 cm²), but the FEA of the same core insert gave 403 MPa without the bores and 585 MPa with them (470 MPa allowed
# for 1.2344 ESR): Fix until pass had no fix left and the tool cost rose 52.9 %. Root cause: the draft offered a squeeze pin
# without knowing what its bore does to the core insert. Owner's decision 8 ("Check FEA in draft"): a ticked squeeze pin needs
# the real FEA of the core insert with its bores before the approval; when it fails, the draft shows it and offers a jet cooler
# at that place instead; the user still ticks and approves.

def _squeeze_part(code):
    pid = _part(code, "Aluminium ADC12 / A383", "die_casting", 10000)
    _sim2(pid)
    d = client.get(f"/api/parts/{pid}/mould-fix").json()
    assert any(i["kind"] == "squeeze" for i in d["items"]), d["items"]
    return pid, d


def _check(pid, ids=None):
    r = client.post(f"/api/parts/{pid}/mould-fix/fea-check", json={} if ids is None else {"ids": ids})
    assert r.status_code == 200, r.text
    j = sim_jobs.wait(r.json()["job"]["id"], 1800)
    assert j["status"] == "done", j
    return client.get(f"/api/parts/{pid}/mould-fix", params={"ids": ",".join(ids)} if ids else None).json()


def test_squeeze_pin_weakens_the_core_insert_real_fea_then_jet_cooler_offered():
    pid, d = _squeeze_part("MF5")
    sq = [i["id"] for i in d["items"] if i["kind"] == "squeeze"]
    fc = d["fea_check"]
    assert fc["needed"] and fc["status"] == "not run" and set(fc["ids"]) == set(sq)
    r = client.post(f"/api/parts/{pid}/mould-fix", json={})                         # no approval before the FEA
    assert r.status_code == 400 and "FEA of the core insert" in r.json()["detail"]
    after = _check(pid)
    res = after["fea_check"]["result"]
    # the real FEA: the bores take the core insert over its steel's limit; without them it is lower (same mesh rules)
    plain = mould_fix._fea_now(pid, [])
    assert not res["ok"] and res["stress_mpa"] > res["limit_mpa"]
    assert plain["max_von_mises_mpa"] < res["stress_mpa"]
    # the draft offers a jet cooler at each failing squeeze pin's place, with the reason, and can be approved
    alts = {i["replaces"]: i for i in after["items"] if i.get("replaces")}
    assert set(alts) == set(sq) and all(i["kind"] == "cooler" for i in alts.values())
    assert all(f"{res['stress_mpa']:.0f} MPa" in i["why"] for i in alts.values())
    assert {i["id"]: i["at_mm"] for i in d["items"] if i["id"] in alts} == {k: v["at_mm"] for k, v in alts.items()}
    assert not any(i["kind"] == "squeeze" for i in after["items"]) and not after["fea_check"]["needed"]
    assert "Fail" in after["fea_check"]["text"] and after["cost"]["tool_change_inr"] < d["cost"]["tool_change_inr"]
    a = client.post(f"/api/parts/{pid}/mould-fix", json={"note": "test"})
    assert a.status_code == 200, a.text
    lines = {l["element"]: l for l in register.tool_trace(pid)["lines"]}
    assert lines["Jet cooler (mould fix)"]["quantity"] >= len(sq)
    assert "Squeeze pin with cylinder (mould fix)" not in lines or not lines["Squeeze pin with cylinder (mould fix)"]["quantity"]


def test_squeeze_pin_with_a_passing_fea_is_approved_as_a_squeeze_pin(monkeypatch):
    pid, d = _squeeze_part("MF6")
    sq = [i["id"] for i in d["items"] if i["kind"] == "squeeze"]
    seen = []

    def fake(part_id, pick):
        seen.append(sorted(i["id"] for i in pick))
        return {"ok": True, "max_von_mises_mpa": 300.0, "limit_stress_mpa": 450.0, "steel": "H13 (1.2344)",
                "max_deflection_mm": 0.01, "limit_deflection_mm": 0.05}
    monkeypatch.setattr(mould_fix, "_fea_now", fake)
    after = _check(pid)
    assert seen == [sorted(sq)]                               # the FEA is made with exactly the ticked squeeze pins drawn in
    assert not after["fea_check"]["needed"] and "Pass" in after["fea_check"]["text"]
    assert sorted(i["id"] for i in after["items"] if i["kind"] == "squeeze") == sorted(sq)
    # a squeeze pin the FEA did not see (ticked set grown) needs the FEA again; fewer pins than checked do not
    one = client.get(f"/api/parts/{pid}/mould-fix", params={"ids": sq[0]}).json()
    assert not one["fea_check"]["needed"]
    a = client.post(f"/api/parts/{pid}/mould-fix", json={})
    assert a.status_code == 200, a.text
    lines = {l["element"]: l for l in register.tool_trace(pid)["lines"]}
    assert lines["Squeeze pin with cylinder (mould fix)"]["quantity"] == len(sq)


def test_unticked_squeeze_pins_need_no_fea_and_a_new_design_forgets_the_check(monkeypatch):
    pid, d = _squeeze_part("MF7")
    other = [i["id"] for i in d["items"] if i["kind"] != "squeeze"]
    r = client.get(f"/api/parts/{pid}/mould-fix", params={"ids": ",".join(other) or "none"}).json()
    assert not r["fea_check"]["needed"]
    assert client.post(f"/api/parts/{pid}/mould-fix/fea-check", json={"ids": other}).status_code == 400   # nothing to check
    monkeypatch.setattr(mould_fix, "_fea_now", lambda part_id, pick: {"ok": False, "max_von_mises_mpa": 600.0, "limit_stress_mpa": 450.0,
                                                                       "steel": "H13", "max_deflection_mm": 0.01, "limit_deflection_mm": 0.05})
    _check(pid)
    assert mould_fix._fea_state(pid, d["design_rev"], d["run"]["id"])
    assert mould_fix._fea_state(pid, d["design_rev"] + 1, d["run"]["id"]) is None          # another design: checked again
    # a new part that gets the same part number and run number (a new database) does not see this check
    mould_fix._FEA[pid]["fp"] = "another part"
    assert mould_fix._fea_state(pid, d["design_rev"], d["run"]["id"]) is None
    assert client.get(f"/api/parts/{pid}/mould-fix").json()["fea_check"]["needed"]


def test_fix_mould_design_page_has_the_squeeze_pin_fea_button():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend/parts.js").read_text()
    assert "Check the FEA" in js and "/mould-fix/fea-check" in js and "mfFea" in js
