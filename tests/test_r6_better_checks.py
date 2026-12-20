"""Round R6, part 1 - Better checks (owner's decisions 20 Dec 2026).

Root cause (gap, roadmap stage 78b): foundry and blow moulds had no Simulation 2 (step 'N/A - stage 80'), so their pattern /
mould design was never checked before the Tool BOM and cost; a sink mark left after a mould fix offered no way on; and the
insert moulding process had no check at all ('Not yet: flow around inserts, weld-line and insert-shift risk'). The place of an
insert in the part was not even kept at the import.

Decisions: 1 foundry and blow Simulation 2 problems block like the other moulds; 2 foundry fixes riser (bigger / extra),
chill, added ingate, vent; 3 blow fixes larger preform, mould vents, base cooling, part change for sharp corners; 4 a sink /
porosity left after a mould fix only shows the 'Fix part 3D' button; 5 the insert check blocks like the other defects;
6 insert fixes added gate, holding pins, pre-heating (no part change); 7 approval and prices as R5 (EXAMPLE).

Found on the way (root cause, end-to-end try on the sample bottle): the blow mould took the part concept's opening axis,
which for a bottle is its long axis - the mould split the bottle across its middle and cut the neck / base inserts along
its side. A blow mould now opens across the bottle (register.blow_opening_axis).

The solver tests run the real fill / cooling solver on small CadQuery parts; the API tests run the real import, tool design,
Simulation 2, Fix mould design, approval and tool cost of the sample parts."""

from __future__ import annotations

from pathlib import Path

import cadquery as cq
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app import cad_import, flow_sim, mould_db, mould_fix, process_params, register, sim_jobs, step_revs
from backend.app.main import app
from tests.test_rm_cost import SAMPLES, add_part, project

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def _run(shape, pt, mat, gate, fixes=None, wall=2.5, gd=None, extra=None, axis="z"):
    v, t = shape.tessellate(0.2, 0.3)
    bb = shape.BoundingBox()
    facts = {"wall_mm": wall, "part_l": bb.xlen, "part_w": bb.ylen, "part_h": bb.zlen, "volume_cm3": shape.Volume() / 1000,
             "part_weight_g": shape.Volume() / 1000 * 7.0, "cavities": 1, "projected_area_cm2": bb.xlen * bb.ylen / 100,
             "density_g_cm3": 7.0} | (extra or {})
    return flow_sim.run([(p.x, p.y, p.z) for p in v], [list(x) for x in t], pt, flow_sim.material(mat), process_params.window(mat),
                        facts, axis, 1, gate, gate_design=gd, fixes=fixes)


def _area(r, key):
    return sum(c["area_cm2"] for c in r["clusters"].get(key) or [])


# ---------------------------------------------------------------- master data ----------

def test_r6_rules_and_prices_are_shipped_as_examples_and_seeds_are_idempotent():
    fr = {(r["part_type"], r["name"]): r for r in mould_db.tables()["flow_rules"]}
    for key in (("foundry", "riser_feed_ratio"), ("foundry", "fix_chill_factor"), ("foundry", "fix_vent_reach_mm"),
                ("blow", "fix_preform_factor"), ("blow", "fix_blow_vent_reach_mm"), ("blow", "fix_base_cool_drop_c"),
                ("plastic", "insert_chill_c"), ("plastic", "insert_hold_n"), ("plastic", "fix_pin_hold_n"), ("plastic", "fix_preheat_s")):
        assert fr[key]["is_example"], key
    els = {(e["part_type"], e["element"]): e for e in mould_db.tables()["bom_elements"]}
    for key in (("foundry", "Riser pattern (mould fix)"), ("foundry", "Chill block (mould fix)"), ("foundry", "Added ingate pattern (mould fix)"),
                ("foundry", "Vent pin / whistler (mould fix)"), ("blow", "Mould vent insert (mould fix)"),
                ("blow", "Base cooling channel drilling (mould fix)"), ("blow", "Preform change - preform mould core / cavity (mould fix)"),
                ("plastic", "Insert holding pin / magnet (mould fix)"), ("plastic", "Insert pre-heater (mould fix)")):
        assert els[key]["is_example"], key
    assert mould_fix.seed() == {"added": 0} and flow_sim.seed()["rules"] == 0


# ---------------------------------------------------------------- the solver ----------

CAST = cq.Workplane("XY").box(200, 120, 20).union(cq.Workplane("XY").box(50, 50, 40).translate((60, 0, 20))).val()   # plate + thick boss


def test_foundry_simulation_2_pours_through_the_designed_ingate_and_a_bigger_riser_feeds_the_boss():
    s1 = _run(CAST, "foundry", "Grey cast iron FG260", None, wall=20)
    assert "bottom of the casting" in s1["gate_note"]                                   # Simulation 1: gravity from the bottom
    gd = {"risers": [{"at_mm": [0, 0, 10], "d_mm": 60}]}
    s2 = _run(CAST, "foundry", "Grey cast iron FG260", [[-100, 0, 0]], wall=20, gd=gd)
    assert s2["gates"][0]["at_mm"][0] < -90                                             # Simulation 2: the designed ingate
    assert s2["riser_feed"] and s2["riser_feed"][0]["d_mm"] == 60 and s2["riser_feed"][0]["modulus_mm"] == pytest.approx(0.214 * 60, abs=0.01)
    por0 = _area(s2, "porosity")
    assert por0 > 0 and any(c.startswith("Shrinkage porosity") for c in s2["corrections"])
    rec = min(s2["risers"], key=lambda r: np.linalg.norm(np.asarray(r["centre_mm"]) - [60, 0, 30]))
    d = float(np.ceil(rec["riser_d_mm"] * 1.1 / 10) * 10)                                # as the draft sizes it (modulus method)
    s3 = _run(CAST, "foundry", "Grey cast iron FG260", [[-100, 0, 0]], wall=20, gd=gd,
              fixes=[{"kind": "riser", "at_mm": [60, 0, 40], "d_mm": d}])
    fed = [x for x in s3["riser_feed"] if x["fix"]][0]
    assert fed["fed_cm2"] > 0 and _area(s3, "porosity") < por0
    assert any(f["kind"] == "riser" for f in s3["fixes"])


def test_foundry_chill_halves_the_solidification_time_and_a_vent_clears_the_gas():
    s2 = _run(CAST, "foundry", "Grey cast iron FG260", [[-100, 0, 0]], wall=20)
    at = [60.0, 0.0, -10.0]
    s3 = _run(CAST, "foundry", "Grey cast iron FG260", [[-100, 0, 0]], wall=20, fixes=[{"kind": "chill", "at_mm": at}])
    ch = [f for f in s3["fixes"] if f["kind"] == "chill"][0]
    assert ch["factor"] == 0.5 and ch["time_after_s"] == pytest.approx(ch["time_before_s"] * 0.5, rel=1e-6)
    assert s3["results"]["solidification_s"] <= s2["results"]["solidification_s"]
    gas = s2["clusters"].get("air_trap") or []
    if gas:                                                                             # a vent within its reach takes the gas out
        g = gas[0]["centre_mm"]
        s4 = _run(CAST, "foundry", "Grey cast iron FG260", [[-100, 0, 0]], wall=20, fixes=[{"kind": "vent", "at_mm": g}])
        assert s4["fix_cleared"]["air_trap_cm2"] > 0


BOTTLE = cq.importers.importStep(str(SAMPLES / "pet_bottle.step")).val()


def test_blow_simulation_2_vents_preform_and_base_cooling():
    r0 = _run(BOTTLE, "blow", "PET bottle grade (IV 0.80)", None, wall=0.3, axis="z")
    assert r0["clusters"]["air_trap"] and any(c.startswith("Air traps between the bottle") for c in r0["corrections"])
    assert r0["results"]["cooling_s"] > 0 and r0["clusters"]["hot_spot"]
    vents = [{"kind": "vent", "at_mm": c["centre_mm"]} for c in r0["clusters"]["air_trap"]]
    hot = r0["clusters"]["hot_spot"][0]["centre_mm"]
    r1 = _run(BOTTLE, "blow", "PET bottle grade (IV 0.80)", None, wall=0.3, axis="z",
              fixes=vents + [{"kind": "preform", "factor": 1.15}, {"kind": "base_cooler", "at_mm": hot}])
    assert r1["fix_cleared"]["air_trap_cm2"] > 0 and r1["areas_cm2"]["air_trap"] < r0["areas_cm2"]["air_trap"]
    assert r1["results"]["preform_od_mm"] == pytest.approx(r0["results"]["preform_od_mm"] * 1.15)
    assert r1["results"]["stretch_max"] < r0["results"]["stretch_max"]                  # a larger preform stretches less
    bc = [f for f in r1["fixes"] if f["kind"] == "base_cooler"][0]
    assert bc["time_after_s"] < bc["time_before_s"]
    # Simulation 2 verdicts: an air trap blocks (decision 1); sharp corners stay a Watch (decision 3: part change)
    assert any(c.startswith(step_revs.SIM2_DEFECTS) for c in r0["corrections"])
    corner = [c for c in r0["corrections"] if c.startswith("Sharp corners on")]
    assert corner and not corner[0].startswith(step_revs.SIM2_HARD + step_revs.SIM2_DEFECTS)


HOUSING = None


def _housing():
    global HOUSING
    if HOUSING is None:
        t = cad_import.read_structure(str(SAMPLES / "insert_moulded_housing.step"), "x")
        det = cad_import.detect_inserts(t["defs"], 0.5, 0.3, 200)[0]
        HOUSING = (cq.Shape.cast(t["defs"][det["body"]]["shape"]), det["places"])
    return HOUSING


def test_import_keeps_where_each_insert_sits_in_the_body():
    _, places = _housing()
    assert len(places) == 4
    centres = sorted((round((b[0] + b[3]) / 2), round((b[1] + b[4]) / 2)) for b in places)
    assert centres == [(-30, -17), (-30, 17), (30, -17), (30, 17)]                     # the 4 threaded inserts of the sample


def test_insert_check_weak_weld_preheat_and_holding_pins():
    body, places = _housing()
    ins = [{"part_code": "INS", "name": "insert", "material": "brass", "box_mm": b} for b in places]
    gate = [-40, 0, 0]
    r0 = _run(body, "plastic", "PA66 GF30", gate, wall=2.0, extra={"insert_places": ins})
    rows = r0["inserts"]
    assert len(rows) == 4 and all(x["checked"] for x in rows)
    weak = [x for x in rows if x["weak_weld_faces"]]
    assert weak and any(c.startswith("Weak weld line at the insert") for c in r0["corrections"])
    # pre-heating that insert keeps the front hot: no weak weld there
    at = weak[0]["at_mm"]
    r1 = _run(body, "plastic", "PA66 GF30", gate, wall=2.0, extra={"insert_places": ins}, fixes=[{"kind": "preheat", "at_mm": at}])
    row = [x for x in r1["inserts"] if x["at_mm"] == at][0]
    assert row["preheated"] and row["weak_weld_faces"] == 0 and row["front_min_c"] > weak[0]["front_min_c"]
    assert r1["results"]["cycle_s"] == pytest.approx(r0["results"]["cycle_s"] + 3.0, abs=0.01)   # fix_preheat_s (EXAMPLE)
    # an insert pushed harder than it is held moves; holding pins add their force
    assert max(x["force_n"] for x in rows) > 0
    flow_rows = {(r["part_type"], r["name"]): r for r in mould_db.tables()["flow_rules"]}
    hold = float(flow_rows[("plastic", "insert_hold_n")]["formula"])
    assert all(x["moves"] == (x["force_n"] > hold) and x["hold_n"] == hold for x in rows)
    # an insert without a place is not checked and says so
    r3 = _run(body, "plastic", "PA66 GF30", gate, wall=2.0, extra={"insert_places": [{"part_code": "X", "name": "x", "material": "", "box_mm": None}]})
    assert any(c.startswith("Insert check not made for insert X") for c in r3["corrections"])


def test_holding_pins_stop_an_insert_from_moving(monkeypatch):
    body, places = _housing()
    ins = [{"part_code": "INS", "name": "insert", "material": "brass", "box_mm": b} for b in places]
    monkeypatch.setitem(flow_sim.FIX_DEFAULTS, "insert_hold_n", lambda w: 1.0)         # held by almost nothing: every insert moves
    rules = [r for r in mould_db.tables()["flow_rules"] if not (r["part_type"] == "plastic" and r["name"] == "insert_hold_n")]
    monkeypatch.setattr(flow_sim, "_rules", lambda pt: [r for r in rules if r["part_type"] == pt])
    r0 = _run(body, "plastic", "PA66 GF30", [-40, 0, 0], wall=2.0, extra={"insert_places": ins})
    moving = [x for x in r0["inserts"] if x["moves"]]
    assert moving and any(c.startswith("Insert can move") for c in r0["corrections"])
    at = moving[0]["at_mm"]
    r1 = _run(body, "plastic", "PA66 GF30", [-40, 0, 0], wall=2.0, extra={"insert_places": ins}, fixes=[{"kind": "pin", "at_mm": at}])
    row = [x for x in r1["inserts"] if x["at_mm"] == at][0]
    assert row["pins"] == 1 and row["hold_n"] == pytest.approx(1.0 + 2000.0) and not row["moves"]


# ---------------------------------------------------------------- through the app ----------

def _import(code, file, material, process, volume, with_inserts=False):
    p = project(code)
    with open(SAMPLES / file, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (file, fh)}).json()
    key = next((k for k, v in m["defs"].items() if not v["is_assembly"] and (v.get("suggestion") or {}).get("process") == process), m["root"])
    item = {"material": material, "process": process, "part_code": f"{code}-1"}
    if with_inserts:                                                          # the user ticks the inserts the import found
        item["inserts"] = sorted({d["insert"] for d in m.get("inserts") or [] if d["body"] == key})
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {key: item}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids_by_key"][key]
    client.put(f"/api/parts/{pid}", json={"annual_volume": volume})
    register.compute_tool(pid, "test")
    return pid


def _sim2(pid):
    r = client.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "design", "video": False})
    assert r.status_code == 200, r.text
    j = sim_jobs.wait(r.json()["id"], 1200)
    assert j["status"] == "done", j
    return j


def _step(pid, key="sim2"):
    return {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}[key]


def test_foundry_simulation_2_blocks_then_fix_mould_design_draft_approval_and_again():
    pid = _import("R6F", "plastic_cover.step", "Grey cast iron FG260", "foundry", 20000)
    gd = register.design_gates(pid)
    assert gd["kinds"] == ["ingate"] and gd["risers"] and gd["parting"]                # the pattern design's ingate, riser, parting
    _sim2(pid)
    s = _step(pid)
    assert s["state"] == "Fail" and "Shrinkage porosity" in s["latest"]["detail"]      # decision 1: blocks like the moulds
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409
    d = client.get(f"/api/parts/{pid}/mould-fix").json()
    assert d["part_type"] == "foundry" and d["items"]
    kinds = {i["kind"] for i in d["items"]}
    assert kinds <= {"riser", "chill", "gate", "vent"}
    for i in d["items"]:                                                              # decision 2: riser above, chill below the parting
        side = sum((a - b) * u for a, b, u in zip(i["at_mm"], gd["parting"]["at_mm"], gd["parting"]["up"]))
        if i["kind"] == "chill":
            assert side < 0
        if i["kind"] == "riser":
            assert side >= 0 and i["d_mm"] > 0
    assert d["cost"]["tool_after_inr"] > d["cost"]["tool_before_inr"]
    ap = client.post(f"/api/parts/{pid}/mould-fix", json={"note": "R6 test"}).json()["approval"]
    assert ap["design_rev"] == 1
    lines = {l["element"]: l for l in register.tool_trace(pid)["lines"]}
    if "chill" in kinds:
        cav = float(register.tool_trace(pid)["nodes"]["v:cavities"]["value"])
        assert lines["Chill block (mould fix)"]["quantity"] == sum(1 for i in d["items"] if i["kind"] == "chill") * cav
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    assert any(c.name.startswith(("Chill block", "Riser pattern", "Vent pin", "Added ingate")) for c in des["components"])
    assert {f["kind"] for f in des["mould_fixes"]} == kinds
    j = _sim2(pid)
    summ = register.sim_run(pid, j["run_id"])
    summ = summ.get("summary") or summ
    assert {f["kind"] for f in summ["fixes"]} & kinds                                  # Simulation 2 models them


def test_blow_mould_opens_across_the_bottle_and_simulation_2_fixes():
    pid = _import("R6B", "pet_bottle.step", "PET bottle grade (IV 0.80)", "stretch_blow_moulding", 5000000)
    # root cause: the bottle (218 mm long) was split across its middle; now the neck and base inserts sit at its two ends
    gd = register.design_gates(pid)
    assert abs(gd["neck_at_mm"][0] - gd["base_at_mm"][0]) > 150
    geo = register.part_detail(pid, with_rm=False)["revisions"][0]["geometry"]["bbox_axes_mm"]
    assert register.blow_opening_axis({"bbox_axes_mm": geo}) != max(geo, key=geo.get)
    _sim2(pid)
    s = _step(pid)
    assert s["state"] == "Fail" and "Air traps between the bottle" in s["latest"]["detail"]
    d = client.get(f"/api/parts/{pid}/mould-fix").json()
    kinds = {i["kind"] for i in d["items"]}
    assert "vent" in kinds and kinds <= {"vent", "preform", "base_cooler"}
    for i in d["items"]:
        if i["kind"] == "base_cooler":                                                # only at the base end
            assert np.linalg.norm(np.subtract(i["at_mm"], gd["base_at_mm"])) < np.linalg.norm(np.subtract(i["at_mm"], gd["neck_at_mm"]))
    corners = [x for x in d["not_mould"] if x["what"] == "Sharp corners"]
    assert corners and corners[0]["part_fix"]                                         # decision 3: Fix part 3D
    client.post(f"/api/parts/{pid}/mould-fix", json={})
    tr = register.tool_trace(pid)
    lines = {l["element"]: l for l in tr["lines"]}
    cav = float(tr["nodes"]["v:cavities"]["value"])                                    # quantity rule mf_vents * cavities
    assert lines["Mould vent insert (mould fix)"]["quantity"] == sum(1 for i in d["items"] if i["kind"] == "vent") * cav
    j = _sim2(pid)
    summ = register.sim_run(pid, j["run_id"])
    summ = summ.get("summary") or summ
    assert summ["fix_cleared"]["air_trap_cm2"] > 0
    assert _step(pid)["state"] in ("Watch", "Pass", "Fail")


def test_insert_moulding_check_through_the_app_gate_then_preheat():
    pid = _import("R6I", "insert_moulded_housing.step", "PA66 GF30", "insert_moulding", 100000, with_inserts=True)
    places = register.insert_places(pid)
    assert len(places) == 4 and all(p["box_mm"] for p in places)
    _sim2(pid)
    s = _step(pid)
    assert s["state"] == "Fail" and "insert" in s["latest"]["detail"].lower()          # decision 5: blocks
    d = client.get(f"/api/parts/{pid}/mould-fix").json()
    ins_items = [i for i in d["items"] if i["defect"].startswith("insert_")]
    assert ins_items and all(i["kind"] in ("gate", "pin", "preheat") for i in ins_items)
    assert all(i.get("insert") for i in ins_items)
    weld = [i for i in ins_items if i["defect"] == "insert_weld"]
    if weld:
        # a gate already there for that insert and the weld still weak: the next draft offers pre-heating it
        ti = mould_fix.with_items(register.part_detail(pid, with_rm=False)["tool_inputs"], [weld[0]], "t", "test")
        client.put(f"/api/parts/{pid}", json={"tool_inputs": ti})
        summ_items = mould_fix.propose(pid)
        same = [i for i in summ_items["items"] if i["at_mm"] == weld[0]["at_mm"] and i["defect"] == "insert_weld"]
        assert not same or same[0]["kind"] == "preheat"


def test_sink_left_after_a_mould_fix_only_shows_the_fix_part_3d_button(monkeypatch):
    run = {"id": 7, "rev": "A", "current": True}
    summ = {"clusters": {"porosity": [{"area_cm2": 3.0, "centre_mm": [10.0, 0.0, 0.0], "span_mm": [5, 5, 5]}]}, "steps": [],
            "corrections": [], "wall_mm": 2.0}
    monkeypatch.setattr(mould_fix, "_summary", lambda pid, pt, rev: (run, summ))
    from backend.app import output_pack
    monkeypatch.setattr(output_pack, "part_type", lambda pid: "plastic")
    monkeypatch.setattr(register, "part_detail", lambda pid, with_rm=False: {
        "revisions": [{"rev": "A"}], "tool_inputs": {"mould_fix": {"rev": 1, "items": [
            {"id": "cooler-porosity-1", "kind": "cooler", "defect": "porosity", "at_mm": [10.0, 0.0, 0.0]}]}}})
    d = mould_fix.propose(1)
    assert not d["items"]
    assert d["left"] and d["left"][0]["part_fix"] and "Fix part 3D" in d["left"][0]["why"]     # decision 4: the button only
    js = (ROOT / "frontend" / "parts.js").read_text()
    assert "x.part_fix ? partFixButton()" in js and "data-pf-open" in js and "partFixFromMould" in js
