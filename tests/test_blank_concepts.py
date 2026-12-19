"""Stage 80 R5 - large blank: the three concepts for a bottom shoe the FEA correction can no longer fix.

Root cause (flow check, sample sheet_drawn_large): the blanking die drops the whole blank through the bottom shoe; the slug
escape is as large as the blank, so no parallel stands under the loaded area (span 1162 mm) and the shoe bends 0.083 mm
against 0.05 mm even at shoe_fix_max_mm - die_support.propose stopped with no fix. Owner's decision (19 Dec 2026, "Show all
3, I pick"): the FEA page shows (a) blank returned on top, (b) shear / blanking line, (c) shoe bend limit by span side by side,
each with its FEA result and cost impact; the user ticks one and approves = tool design Rev n+1.

The FEA runs of the stop are faked (fast); one test solves the bottom shoe for real (Gmsh + CalculiX) to show that the
preview of (a) is the FEA of the design that the approval makes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import blank_concepts, die_support, fea, mould_db, register, sim_jobs
from backend.app.main import app
from tests.test_fea_all_dies import _sheet_part
from tests.test_fix_until_pass import _history, _rules_small

client = TestClient(app)
REAL_CHECK = fea.check_part
_BC_RULES = blank_concepts.rules


def _fake(monkeypatch, shoe_mm: float = 0.06):
    """Every bottom shoe bends shoe_mm (whatever its thickness: the shoe fix runs out); the other parts pass. The limits come
    from the rules given to the check (R), as the real check does."""
    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        d = shoe_mm if "Bottom shoe" in title else 0.01
        ok = d <= R["fea_max_deflection_mm"]
        return {"max_deflection_mm": d, "max_von_mises_mpa": 50.0, "limit_deflection_mm": R["fea_max_deflection_mm"],
                "limit_deflection_from": R.get("_defl_from") or "Design rules fea_max_deflection_mm",
                "limit_stress_mpa": R["fea_allow_stress_mpa"], "ok_deflection": ok, "ok_stress": True, "ok": ok,
                "force_n": force_n, "pressure_mpa": 1.0, "loaded_area_mm": [1, 1], "support": "test", "strip_mm": strip,
                "nodes": 10, "elements": 10, "mesh_mm": 10.0, "mesh_note": "", "is_example": True, "png": b"png",
                "_raw": (d, 50.0, 1.0, {1: (0, 0, 0)}, {1: (0, 0, d)}, [1])}
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(die_support, "rules", _rules_small)
    R = _BC_RULES() | {"blank_return_min_mm": 10.0}                    # the test bracket's blank is small
    monkeypatch.setattr(blank_concepts, "rules", lambda: R)


def _stopped(code, monkeypatch, shoe_mm=0.06):
    """A sheet part whose bottom shoes are over the limit and whose shoe fix has run out (as sheet_drawn_large)."""
    pid = _sheet_part(code)
    _fake(monkeypatch, shoe_mm)
    register.compute_tool(pid, "test")
    for _ in range(30):                     # the FEA page: run the check, apply the offered correction, until none is left
        fea.run(pid)
        p = client.get(f"/api/parts/{pid}/fea/fix").json()
        if not p["dies"]:
            break
        assert client.post(f"/api/parts/{pid}/fea/fix", json={"dies": [], "note": "test"}).status_code == 200
    assert p["stopped"] and not p["dies"], p
    return pid


def _plan(pid):
    r = client.get(f"/api/parts/{pid}/fea/blank-concepts")
    assert r.status_code == 200, r.text
    return r.json()


def _con(plan, key, kind):
    die = next(d for d in plan["dies"] if d["key"] == key)
    return next(c for c in die["concepts"] if c["kind"] == kind)


def _lines(pid, die_key):
    return {l["element"]: l for l in register.tool_trace(pid)["lines"] if l.get("die_key") == die_key}


def test_rules_bom_rows_post_process_and_rate_are_shipped_as_examples():
    r = mould_db.design_rules("sheet_metal")
    for k in ("blank_return_min_mm", "blank_ejector_h_mm", "blank_ejector_springs", "shoe_bend_span_ratio"):
        assert r[k]["is_example"], k
    assert float(r["shoe_bend_span_ratio"]["value"]) == 10000
    els = {e["element"]: e for e in mould_db.tables()["bom_elements"] if e["part_type"] == "sheet_metal"}
    assert els["Blank ejector (blank returned on top)"]["quantity_rule"] == "bc_return"
    assert els["Ejector springs (blank returned on top)"]["quantity_rule"] == "bc_return * blank_ejector_springs"
    from backend.app import post_process, rates
    row = next(x for x in post_process.table() if x["code"] == "shear_blank")
    assert row["basis"] == "per_piece" and row["is_example"]
    rate = rates.lookup(post_process.RATE_CAT, row["rate_item"], "IN")
    assert float(rate["value"]) == 12 and rate["is_example"]
    assert blank_concepts.seed() == {"added": 0}                          # idempotent


def test_three_concepts_side_by_side_with_fea_result_and_cost(monkeypatch):
    pid = _stopped("BC1", monkeypatch)
    plan = _plan(pid)
    keys = [d["key"] for d in plan["dies"]]
    assert "blank" in keys
    a, b, c = (_con(plan, "blank", k) for k in ("blank_return", "shear_line", "span_limit"))
    assert a["offered"] and b["offered"] and c["offered"]
    now = register.tool_cost_if(pid, {})
    # (a): an ejector and springs added; its FEA comes from the preview (not worked out yet)
    assert a["fea"] is None and a["fea_state"] == "Not worked out"
    assert a["cost"]["tool_before_inr"] == pytest.approx(now, abs=0.01) and a["cost"]["tool_change_inr"] > 0
    # (b): the blanking die leaves the die set (tool cost goes down), shear line per stroke, one press stroke less
    assert b["cost"]["tool_change_inr"] < 0
    assert b["shear"]["rate"] == 12 and b["shear"]["is_example"]
    assert b["shear"]["strokes_after"] == b["shear"]["strokes_before"] - 1
    assert "not checked" in b["fea"]["text"]
    # (c): exact from the latest run: limit = max(fea_max_deflection_mm, span / 10000); no cost
    span = next(d for d in plan["dies"] if d["key"] == "blank")["span_mm"]
    assert c["fea"]["limit_mm"] == pytest.approx(max(0.05, span / 10000), abs=1e-4)
    assert c["fea"]["deflection_mm"] == 0.06 and c["fea_state"] == ("Pass" if 0.06 <= c["fea"]["limit_mm"] else "Fail")
    assert c["cost"]["tool_change_inr"] == 0
    # (a) and (b) are for the die that cuts the blank only
    for d in plan["dies"]:
        if d["key"] != "blank":
            assert not _con(plan, d["key"], "blank_return")["offered"] and not _con(plan, d["key"], "shear_line")["offered"]
    # nothing was changed
    assert register.tool_cost_if(pid, {}) == pytest.approx(now, abs=0.01)
    assert plan["next_rev"] == plan["design_rev"] + 1


def test_preview_then_approve_blank_returned_on_top(monkeypatch):
    pid = _stopped("BC2", monkeypatch)
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts/preview")
    assert r.status_code == 200, r.text
    job = sim_jobs.wait(r.json()["job"]["id"], 600)
    assert job["status"] == "done", job
    # flow check R5 (sheet_drawn_large): the preview closed the opening in the KEPT tool design, so the FEA correction saw room
    # for parallels again and the three concepts were gone. The preview must leave the kept design as it was.
    _, _, kept = register.tool_designs(pid)
    shoe0 = next(c for c in next(x for _, x in kept if x["key"] == "blank")["components"] if c.name.lower().startswith("bottom shoe"))
    assert [o for o in shoe0.openings if o["label"] == "Slug escape"]
    assert "blank" in [s["key"] for s in die_support.propose(pid)["stopped"]]
    # flow check R5 (sheet_drawn_large): the background re-run made a second, equal FEA run of the same design while the
    # preview ran; the preview was matched to the run number and showed as 'Not worked out'. It belongs to the design.
    fea.run(pid)
    plan = _plan(pid)
    a = _con(plan, "blank", "blank_return")
    assert a["fea_state"] == "Fail" and a["fea"]["deflection_mm"] == 0.06             # the fake shoe still bends 0.06
    before = plan["design_rev"]
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts", json={"die": "blank", "concept": "blank_return", "note": "test"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["design_rev"] == before + 1
    rec = _history(pid, "blank_concept_approved")[-1]
    assert rec["by"] and rec["at"] and rec["concept"] == "blank_return" and rec["note"] == "test"
    # the tool design: the blank's opening closed in the backing plate and the bottom shoe, the ejector drawn in the die opening
    _, _, designs = register.tool_designs(pid)
    des = next(x for _, x in designs if x["key"] == "blank")
    names = {c.name: c for c in des["components"]}
    assert "Blank ejector (blank returned on top)" in names
    shoe = next(c for c in des["components"] if c.name.lower().startswith("bottom shoe"))
    back = next(c for c in des["components"] if c.name.lower().startswith("backing plate (die)"))
    assert not [o for o in shoe.openings if o["label"] == "Slug escape"]
    assert not [o for o in back.openings if o["label"] == "Slug relief"]
    assert des["design_rev"] == before + 1 and des["blank_concept"] == "blank_return"
    # the Tool BOM and cost: ejector 1, springs blank_ejector_springs (8); the tool cost is what the plan said
    lines = _lines(pid, "blank")
    assert lines["Blank ejector (blank returned on top)"]["quantity"] == 1
    assert lines["Ejector springs (blank returned on top)"]["quantity"] == 8
    assert register.part_detail(pid, with_rm=False)["tool_cost_inr"] == pytest.approx(a["cost"]["tool_after_inr"], abs=0.01)
    # the other dies keep no ejector
    assert "Blank ejector (blank returned on top)" not in _lines(pid, "pierce") or \
        _lines(pid, "pierce")["Blank ejector (blank returned on top)"]["quantity"] == 0
    # the FEA is out of date on the new design
    steps = {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert steps["fea"]["state"] in ("Out of date", "Not run")


def test_approve_shear_line_takes_the_blanking_die_out_and_costs_the_shear_per_stroke(monkeypatch):
    pid = _stopped("BC3", monkeypatch)
    plan = _plan(pid)
    b = _con(plan, "blank", "shear_line")
    piece0 = register.part_detail(pid, with_rm=False)["piece_cost_inr"]
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts", json={"die": "blank", "concept": "shear_line"})
    assert r.status_code == 200, r.text
    d = register.part_detail(pid, with_rm=False)
    assert "blank" not in d["sheet_inputs"]["operations"]
    assert "blank" not in [x["key"] for x in register.tool_trace(pid)["dies"]]
    assert d["tool_cost_inr"] == pytest.approx(b["cost"]["tool_after_inr"], abs=0.01)          # the plan's what-if is exact
    pc = register.piece_live(pid)
    sh = [x for x in pc["post_processes"] if x["code"] == "shear_blank"]
    assert sh and sh[0]["value"] == pytest.approx(12.0, abs=1e-6)
    res = register.sheet_tools_result(pid)
    assert len(res["operations"]) == b["shear"]["strokes_after"]
    assert d["piece_cost_inr"] != piece0


def test_approve_bend_limit_by_span_rechecks_the_shoe_against_span_over_ratio(monkeypatch):
    pid = _stopped("BC4", monkeypatch)
    R = blank_concepts.rules() | {"shoe_bend_span_ratio": 500.0}           # a limit the 0.06 mm shoe meets on this small die
    monkeypatch.setattr(blank_concepts, "rules", lambda: R)
    plan = _plan(pid)
    c = _con(plan, "blank", "span_limit")
    span = next(d for d in plan["dies"] if d["key"] == "blank")["span_mm"]
    assert c["fea"]["limit_mm"] == pytest.approx(max(0.05, span / 500), abs=1e-4) and c["fea_state"] == "Pass"
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts", json={"die": "blank", "concept": "span_limit"})
    assert r.status_code == 200, r.text
    assert register.part_detail(pid, with_rm=False)["tool_cost_inr"] == pytest.approx(c["cost"]["tool_after_inr"], abs=0.01)
    fea.run(pid)
    s = client.get(f"/api/parts/{pid}/fea").json()
    blank = next(t for t in s["tools"] if "Blanking" in t["name"])
    shoe = next(p for p in blank["parts"] if p["name"].startswith("Bottom shoe"))["run"]
    assert shoe["ok"] and shoe["limit_deflection_mm"] == pytest.approx(c["fea"]["limit_mm"], abs=1e-4)
    assert "shoe_bend_span_ratio" in shoe["limit_deflection_from"]
    other = next(t for t in s["tools"] if "Blanking" not in t["name"])
    oshoe = next(p for p in other["parts"] if p["name"].startswith("Bottom shoe"))["run"]
    assert oshoe["limit_deflection_mm"] == 0.05 and not oshoe["ok"]                          # only the chosen die


def test_refusals_say_why(monkeypatch):
    pid = _stopped("BC5", monkeypatch)
    plan = _plan(pid)
    other = next(d["key"] for d in plan["dies"] if d["key"] != "blank")
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts", json={"die": other, "concept": "blank_return"})
    assert r.status_code == 400 and "not offered" in r.json()["detail"]
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts", json={"die": "blank", "concept": "bigger_press"})
    assert r.status_code == 400
    R = blank_concepts.rules() | {"blank_return_min_mm": 10000.0}
    monkeypatch.setattr(blank_concepts, "rules", lambda: R)
    a = _con(_plan(pid), "blank", "blank_return")
    assert not a["offered"] and "blank_return_min_mm" in a["why"]


def test_no_concepts_while_the_shoe_fix_still_has_a_step(monkeypatch):
    pid = _sheet_part("BC6")
    _fake(monkeypatch)
    register.compute_tool(pid, "test")
    fea.run(pid)
    assert client.get(f"/api/parts/{pid}/fea/fix").json()["dies"]           # a correction is still offered
    assert _plan(pid)["dies"] == []
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts/preview")
    assert r.status_code == 400 and "No die is stopped" in r.json()["detail"]


def test_fea_page_shows_the_three_choices():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend/parts.js").read_text()
    assert "fea/blank-concepts" in js and "Show the 3 large-blank choices" in js and "blank-concepts/preview" in js


def test_real_fea_preview_of_a_is_the_fea_of_the_approved_design(monkeypatch):
    """Gmsh + CalculiX: the preview of (a) solves the closed bottom shoe; after the approval the stored design's shoe gives the
    same result, and the closed shoe bends less than the open one."""
    if not REAL_CHECK.__module__.endswith("fea") or not fea.available()["available"]:
        pytest.skip("Gmsh / CalculiX not installed")
    pid = _stopped("BC7", monkeypatch)
    monkeypatch.setattr(fea, "check_part", REAL_CHECK)
    open_ = _real_shoe(pid)
    pv = blank_concepts._preview_one(pid, "blank", "")
    r = client.post(f"/api/parts/{pid}/fea/blank-concepts", json={"die": "blank", "concept": "blank_return"})
    assert r.status_code == 200, r.text
    after = _real_shoe(pid)
    assert after["max_deflection_mm"] == pytest.approx(pv["max_deflection_mm"], rel=1e-6)
    assert after["max_von_mises_mpa"] == pytest.approx(pv["max_von_mises_mpa"], rel=1e-6)
    assert pv["max_deflection_mm"] < open_["max_deflection_mm"]


def _real_shoe(pid):
    d, rev, designs = register.tool_designs(pid, "blank")
    jobs = fea.make_jobs(pid, d, rev, designs, register.tool_trace(pid),
                         only=lambda des, c: des["key"] == "blank" and c.name.lower().startswith("bottom shoe"))
    res = fea._solve_one(jobs[0])
    res.pop("_raw", None)
    res.pop("png", None)
    return res
