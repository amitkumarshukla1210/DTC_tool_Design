"""Stage 78c: a mould B plate over the FEA limits is corrected in the tool design (support pillars under it, through the
ejector plates) as the next tool design revision, and the strength check run again on it passes. The limits are never changed.

What the flow check found (plastic sample, 1 cavity): the B plate (core side) failed at 0.152 mm against 0.05 mm and the FEA
page offered no correction. Root cause: the B plate rests only on the two spacer blocks and spans the ejector box with nothing
under its middle; the mould base is chosen by size only. Same cause as the bottom shoe of stage 78a.

The scenario here, as a user does it on the FEA page: run the check, see the B plate fail, open the correction, apply it
(Rev01), see the pillars in the tool design, BOM and cost, run the check again until it passes. Synthetic parts only."""
import math
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.app import fea, mould_db, mould_support, register
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


def test_rules_and_bom_rows_are_shipped_and_seed_is_idempotent():
    for pt in mould_support.TYPES:
        R = mould_support.rules(pt)
        assert R["mould_support_pillar_d_mm"] > 0 and R["mould_fix_target"] == 1.0 and R["is_example"]
        assert any(r["part_type"] == pt and r["element"] == mould_support.BOM["element"] for r in mould_db.tables()["bom_elements"])
    assert mould_support.seed() == {"added": 0}


def test_pillars_keep_clear_of_the_ejector_pins_and_shorten_the_span():
    box = {"L": 300, "W": 250, "x0": -110, "x1": 110, "y0": -80, "y1": 80, "h": 80, "z_floor": 0,
           "keep_out": [(0.0, 0.0, 20.0), (-40.0, 0.0, 3.0), (40.0, 0.0, 3.0), (60.0, 30.0, 3.0)]}
    R = mould_support.rules("plastic")
    pts, span = mould_support.place(box, 1, R)
    assert len(pts) >= 2 and span == pytest.approx(80)
    d, gap = R["mould_support_pillar_d_mm"], R["mould_support_gap_mm"]
    for x, y in pts:
        assert box["x0"] + d / 2 <= x <= box["x1"] - d / 2
        assert all(math.hypot(x - kx, y - ky) >= d / 2 + kr + gap - 1e-6 for kx, ky, kr in box["keep_out"])
    pts3, span3 = mould_support.place(box, 3, R)               # rows on both sides of the middle one
    assert span3 < span and len(pts3) > len(pts)


def test_stored_correction_is_checked_and_kept_by_the_tool_features_form():
    pid = add_part(project("MS0"), code="MS0-1")
    with pytest.raises(register.RegisterError):
        register.update_part(pid, {"tool_inputs": {"mould_support": {"pillars": [[0, 10]], "d_mm": 0}}})
    ms = {"pillars": [[-50, 0], [50, 0]], "d_mm": 40, "h_mm": 80, "span_mm": 80, "rows": 1, "rev": 1, "history": []}
    register.update_part(pid, {"tool_inputs": {"mould_support": ms}}, refresh=False)
    register.update_part(pid, {"tool_inputs": {"cavities": 1}}, refresh=False)            # the form saves without it
    kept = register.part_detail(pid, with_rm=False)["tool_inputs"]
    assert kept["cavities"] == 1 and kept["mould_support"]["pillars"] == [[-50.0, 0.0], [50.0, 0.0]]


@needs_solver
def test_b_plate_fea_fail_then_support_pillars_until_the_check_passes():
    pid = add_part(project("MS1"), code="MS1-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_tool(pid, "test")
    cost0 = register.tool_trace(pid)["value_inr"]
    _, _, designs = register.tool_designs(pid)
    shut0 = designs[0][1]["shut_height"]

    out = fea.run(pid)
    b0 = next(r for r in out["runs"] if r["name"].startswith("B plate"))
    if b0["ok"]:
        pytest.skip("the B plate of this sample passes on this mould base: nothing to correct")
    assert b0["design_rev"] == 0 and b0["support"] == "two edge strips"
    tab = client.get(f"/api/parts/{pid}/fea").json()
    assert tab["fix_offered"] and tab["design_rev"] == 0
    assert (tab["tools"][0]["rules"]["fea_max_deflection_mm"], tab["tools"][0]["rules"]["fea_allow_stress_mpa"]) == (0.05, 300.0)

    p = client.get(f"/api/parts/{pid}/fea/fix").json()
    assert p["kind"] == "mould" and p["next_rev"] == 1 and len(p["dies"]) == 1
    x = p["dies"][0]
    assert x["after"]["pillars"] >= 2 and x["after"]["span_mm"] < x["before"]["span_mm"] and "ejector" in x["why"]
    a = client.post(f"/api/parts/{pid}/fea/fix", json={"note": "pillars"})
    assert a.status_code == 200, a.text and a.json()["design_rev"] == 1

    # tool cost: the pillars are a BOM line; tool design Rev01: pillars on the clamp plate, holes in the ejector plates
    tr = register.tool_trace(pid)
    line = next(ln for ln in tr["lines"] if ln["element"] == mould_support.BOM["element"])
    assert line["quantity"] == x["after"]["pillars"] and line["total"] > 0 and tr["value_inr"] > cost0
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    assert des["design_rev"] == 1 and des["shut_height"] == shut0
    pil = next(c for c in des["components"] if c.name.startswith("Support pillar"))
    assert len(pil.locs) == x["after"]["pillars"] and pil.size[2] == des["ejector_box"]["h"]
    ep = next(c for c in des["components"] if c.name == "Ejector plate")
    assert sum("support pillar clearance" in h["label"] for h in ep.holes) == len(pil.locs)
    assert any("FEA correction" in n for n in des["notes"])
    tab = client.get(f"/api/parts/{pid}/fea").json()
    assert tab["design_rev"] == 1 and not tab["fix_offered"] and all(
        q["out_of_date"] == q["name"].startswith("B plate") for t in tab["tools"] for q in t["parts"] if q["run"])      # line by line: the inserts did not change

    for _ in range(3):
        out = fea.run(pid)
        b = next(r for r in out["runs"] if r["name"].startswith("B plate"))
        assert "support pillars" in b["support"] and b["design_rev"] == client.get(f"/api/parts/{pid}/fea").json()["design_rev"]
        if b["ok"]:
            break
        assert client.post(f"/api/parts/{pid}/fea/fix", json={}).status_code == 200
    assert b["ok"] and b["max_deflection_mm"] <= 0.05 and b["max_von_mises_mpa"] <= 300, (b["max_deflection_mm"], b["max_von_mises_mpa"])
    tab = client.get(f"/api/parts/{pid}/fea").json()
    assert tab["corrections"][0]["note"] == "pillars" and not tab["fix_offered"]


def test_pillars_in_and_still_over_then_the_rules_allow_no_more_and_say_so(monkeypatch):
    """Sample plastic_large (flow check round 4): after Rev01 (36 pillars) the B plate was at 0.058 mm against 0.05 mm and no
    more rows or larger pillars would do better. The correction then said 'there is no clear place for support pillars
    between the ejector pins' - wrong, the pillars were in. Now it says the rules allow no further correction, and why."""
    pid = add_part(project("MS9"), code="MS9-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_tool(pid, "test")
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    box = des["ejector_box"]
    pts, span = mould_support.place(box, 1, mould_support.rules(des["part_type"]), 20.0)
    assert pts
    d = register.part_detail(pid, with_rm=False)
    ti = dict(d.get("tool_inputs") or {})
    ti["mould_support"] = {"pillars": [list(p) for p in pts], "d_mm": 20.0, "h_mm": box["h"], "span_mm": span, "rows": 1, "rev": 1}
    register.update_part(pid, {"tool_inputs": ti}, refresh=False)
    _, _, designs = register.tool_designs(pid)
    des = designs[0][1]
    b = mould_support.b_plate_of(des)
    run = {"id": 1, "ok": False, "failed": False, "design_rev": 1, "max_deflection_mm": 0.05756, "max_von_mises_mpa": 49.7,
           "support": "two spacer-block strips + pillars"}
    monkeypatch.setattr(fea, "latest", lambda part_id, rev: {(des["key"], b.no): run})
    monkeypatch.setattr(mould_support, "place", lambda *a, **k: ([], 0.0))      # nothing better fits between the pins
    # stage 78c R3 (owner 17 Dec 2026, "thicker, then bigger"): the B plate is made thicker next ...
    own = float(register.tool_trace(pid)["base"]["b_plate_mm"])
    R = mould_support.rules(des["part_type"])
    p = client.get(f"/api/parts/{pid}/fea/fix").json()
    x = p["dies"][0]
    assert x["lever"] == "b_plate" and own < x["after"]["b_plate_mm"] <= own + R["mould_b_plate_max_add_mm"], x
    assert "pillars help no more" in x["why"] and x["support"]["pillars"] == [list(p_) for p_ in pts]
    # ... then, at its thickest, the next bigger mould base (with a thicker B plate of its own) ...
    ti["mould_support"]["b_plate_mm"] = own + R["mould_b_plate_max_add_mm"]
    register.update_part(pid, {"tool_inputs": ti}, refresh=False)
    _, _, designs = register.tool_designs(pid)
    assert float(mould_support.b_plate_of(designs[0][1]).size[2]) == own + R["mould_b_plate_max_add_mm"]   # the design follows
    p = client.get(f"/api/parts/{pid}/fea/fix").json()
    x = p["dies"][0]
    assert x["lever"] == "base" and x["after"]["b_plate_mm"] > own + R["mould_b_plate_max_add_mm"], x
    # ... and when there is no bigger base, the rules allow no further correction, and it says why
    monkeypatch.setattr(mould_support, "_base_rows", lambda pt: [])
    p = client.get(f"/api/parts/{pid}/fea/fix").json()
    assert p["dies"] == [] and len(p["stopped"]) == 1
    why = p["stopped"][0]["why"]
    assert f"already rests on {len(pts)} support pillars" in why and "0.058 mm" in why and "Go with risk" in why
    assert "no bigger mould base" in why
    r = client.post(f"/api/parts/{pid}/fea/fix", json={"note": "again"})
    assert r.status_code == 400 and "No further correction within the design rules" in r.text and "no clear place" not in r.text
    assert mould_support.current(register.part_detail(pid, with_rm=False).get("tool_inputs"))["rev"] == 1   # nothing changed


def test_stored_pillars_that_stand_in_a_pin_or_outside_the_mould_are_placed_again():
    """The same rule as the parallels of a die: the correction follows the mould when its base or its ejector pins change."""
    pid = add_part(project("MSF"), code="MSF-1")
    register.compute_tool(pid, "t")
    box = register.tool_designs(pid)[2][0][1]["ejector_box"]
    R, d = mould_support.rules("plastic"), 30.0
    good, span = mould_support.place(box, 1, R, d)
    pin = box["keep_out"][0]
    for bad in ([[pin[0], pin[1]], [good[0][0], good[0][1]]], [[box["x1"] + 50, 0.0], [good[0][0], good[0][1]]]):
        ms = {"rev": 1, "pillars": bad, "d_mm": d, "h_mm": box["h"], "span_mm": 500.0, "rows": 1, "history": []}
        register.update_part(pid, {"tool_inputs": {"mould_support": ms}})
        des = register.tool_designs(pid)[2][0][1]
        assert [tuple(p) for p in des["support_pillars"]] == [tuple(p) for p in good] and any("placed again" in n for n in des["notes"])
        assert all(mould_support._clear(x, y, d / 2, box["keep_out"], 0) for x, y in des["support_pillars"])
    register.update_part(pid, {"tool_inputs": {"mould_support": ms | {"pillars": [list(p) for p in good], "span_mm": span}}})
    des = register.tool_designs(pid)[2][0][1]
    assert not des.get("support_refit") and not any("placed again" in n for n in des["notes"])
