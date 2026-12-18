"""Stage 77n: the strength check (FEA) checks every die and finishes in reasonable time.

What Amit saw (OM00123, 0.5 mm filter with many slots, multi-stage dies): the FEA tab showed results for Die 1 only, Dies 2-4
"not checked on this revision", and "The last strength check stopped: CalculiX took more than 10 minutes: make fea_mesh_mm
larger". A new check sat on "part 1 of 7" for 10 minutes. Causes found on a slotted test part:
- one part that could not be checked stopped the whole check (the other dies were never checked);
- the slug escapes of the piercing die's bottom shoe and die plate lie a few tenths of a mm apart: the thin webs between them
  made a 178,000-element mesh (381,000 before it was made coarser by itself) that CalculiX could not solve in 10 minutes;
- each stored result wrote a line in the part's history, which made the kept tool design out of date (it was made again).
Now: every part is checked (one that cannot be is stored with its reason), openings closer than half the element size are
taken as one opening (on the safe side), a slow solve is solved again on a coarser mesh, the same part of two dies is solved
once, and a result no longer throws the tool design away."""
import shutil

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from backend.app import auth, fea, register, tool_design
from backend.app import projects_db as db
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


def _slotted_plate(L=240.0, W=160.0, H=30.0, slots=24, gap=0.6):
    """A plate with a row of 3.2 x 32 mm slots `gap` mm apart (slug escapes of a slotted part) and four screw holes."""
    p = tool_design.Plate(L, W, H)
    x0 = L / 2 - slots * (3.2 + gap) / 2
    for i in range(slots):
        x = x0 + i * (3.2 + gap)
        p.opening([[x, W / 2 - 16], [x + 3.2, W / 2 - 16], [x + 3.2, W / 2 + 16], [x, W / 2 + 16]], "Slug escape")
    for x, y in ((20, 20), (L - 20, 20), (20, W - 20), (L - 20, W - 20)):
        p.hole(x, y, 8.5, label="Screw")
    return p.comp("Bottom shoe (die set)", [(0, 0, 0)])


def test_close_openings_are_taken_as_one_opening_on_the_safe_side():
    c = _slotted_plate()
    shape, note = fea._fea_shape(c, 5.0)
    v0, v1 = c.shape.Volume(), shape.Volume()
    assert v1 < v0                                          # the webs are left out: never stiffer than the tool
    assert (v0 - v1) / v0 < 0.03                            # ... and not much more than the webs
    assert "24 openings closer than 5 mm" in note and "1 larger opening" in note and "safe side" in note
    bb = shape.BoundingBox()
    assert (bb.xlen, bb.ylen, bb.zlen) == pytest.approx((240, 160, 30), abs=0.01)
    # openings far apart (or a single one) are left exactly as designed
    far = _slotted_plate(slots=4, gap=40.0)
    assert fea._fea_shape(far, 5.0) == (far.shape, "")
    assert fea._fea_shape(c, 0) == (c.shape, "")


@needs_solver
def test_the_merged_plate_meshes_far_smaller_and_bends_a_little_more():
    c = _slotted_plate()
    R = dict(fea.rules("sheet_metal"), fea_mesh_mm=10.0)
    shape, _ = fea._fea_shape(c, R["fea_mesh_mm"] / 2)
    n_designed = len(fea._mesh(c.shape, 10.0, 0, None, 1e7, 12)[1])
    n_merged = len(fea._mesh(shape, 10.0, 0, None, 1e7, 12)[1])
    assert n_merged < n_designed * 0.7, (n_merged, n_designed)      # the slotted test part of the report: 381,000 → 68,700
    # webs of 2 mm (still under half the element size): with webs of a few tenths of a mm the plate as designed shows the
    # webs themselves bending under the pressure put on their tops, which says nothing of the plate
    c = _slotted_plate(gap=2.0)
    shape, _ = fea._fea_shape(c, R["fea_mesh_mm"] / 2)
    full = fea.check_part(c.shape, c.size, 300000, (120, 60), 40.0, R, "as designed")
    fast = fea.check_part(shape, c.size, 300000, (120, 60), 40.0, R, "merged")
    # the plate in the check is a little weaker: deflection the same or a little larger, never smaller (0.0541 → 0.0604 mm)
    assert full["max_deflection_mm"] * 0.98 <= fast["max_deflection_mm"] <= full["max_deflection_mm"] * 1.25


def test_a_slow_solve_is_solved_again_on_a_coarser_mesh(monkeypatch):
    calls = []

    def check(shape, size, force_n, patch, strip, R, title="", start=0, used=None):
        calls.append(R["fea_max_elements"])
        if len(calls) == 1:
            raise fea.TooSlow("CalculiX took more than 5 minutes to solve a mesh of 180,000 elements.", 180000)
        return {"elements": 90000, "mesh_note": "", "ok": True}
    monkeypatch.setattr(fea, "_check_part", check)
    out = fea.check_part(None, (1, 1, 1), 1.0, (1, 1), None, dict(fea.rules("sheet_metal")), "x")
    assert calls[1] == 90000                                # half the elements of the slow try
    assert out["mesh_note"].startswith("CalculiX took longer than 5 minutes on the finer mesh (180,000 elements): solved again")
    # Gmsh too slow (no element count): first the same size with the fine size of small holes kept at the holes (stage 78c),
    # then larger elements, fewer round a hole
    calls.clear()
    seen = []

    def slow_mesher(shape, size, force_n, patch, strip, R, title="", start=0, used=None):
        seen.append((R["fea_mesh_mm"], R["fea_mesh_per_circle"], R.get("_spread", 1)))
        if len(seen) <= 2:
            raise fea.TooSlow("Gmsh took more than 5 minutes to mesh the part at 10 mm.", 0)
        return {"elements": 1000, "mesh_note": "", "ok": True}
    monkeypatch.setattr(fea, "_check_part", slow_mesher)
    out = fea.check_part(None, (1, 1, 1), 1.0, (1, 1), None, dict(fea.rules("sheet_metal"), fea_mesh_mm=10.0), "x")
    assert seen == [(10.0, 12.0, 1), (10.0, 12.0, 0), (16.0, 6.0, 0)] and out["mesh_note"].startswith("Gmsh took longer than 5 minutes")
    # always too slow: stops after two coarser tries, with the reason
    monkeypatch.setattr(fea, "_check_part", lambda *a, **k: (_ for _ in ()).throw(fea.TooSlow("CalculiX took more than 5 minutes.", 100000)))
    with pytest.raises(fea.FeaError, match="Tried again with coarser meshes"):
        fea.check_part(None, (1, 1, 1), 1.0, (1, 1), None, dict(fea.rules("sheet_metal")), "x")


def test_the_time_allowed_is_given_to_the_programs():
    assert fea.SOLVE_SECONDS <= 300 and fea.MESH_SECONDS <= 300


def _sheet_part(code):
    return add_part(project(code), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", f"{code}-1")


def _fake_check(fail_first=False, seen=None):
    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        if seen is not None:
            seen.append(title)
            if fail_first and len(seen) == 1:
                raise fea.FeaError("CalculiX took more than 5 minutes to solve a mesh of 400,000 elements.")
        return {"max_deflection_mm": 0.01, "max_von_mises_mpa": 50.0, "limit_deflection_mm": 0.05, "limit_stress_mpa": 300.0,
                "ok_deflection": True, "ok_stress": True, "ok": True, "force_n": force_n, "pressure_mpa": 1.0,
                "loaded_area_mm": [1, 1], "support": "two edge strips", "strip_mm": strip, "nodes": 10, "elements": 10,
                "mesh_mm": 10.0, "mesh_note": "", "is_example": True, "png": b"png",
                "_raw": (0.01, 50.0, 1.0, {1: (0, 0, 0)}, {1: (0, 0, 0.01)}, [1])}
    return check


def test_one_part_that_cannot_be_checked_no_longer_stops_the_others(monkeypatch):
    pid = _sheet_part("FA1")
    seen = []
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(fea, "check_part", _fake_check(True, seen))
    monkeypatch.setattr(fea, "_picture", lambda *a: b"png")
    out = fea.run(pid)
    todo = sum(len(fea.targets(des, des.get("part_type", ""))) for _, des in register.tool_designs(pid)[2])
    assert todo >= 2 and len(out["runs"]) == todo and out["failed"] == 1
    bad = out["runs"][0]
    assert bad["failed"] and not bad["ok"] and "400,000 elements" in bad["error"]
    assert all(r["ok"] for r in out["runs"][1:])
    # the FEA tab: the part that could not be checked shows its reason, the others their result
    tab = client.get(f"/api/parts/{pid}/fea").json()
    runs = [p["run"] for t in tab["tools"] for p in t["parts"]]
    assert all(runs) and sum(1 for r in runs if r.get("failed")) == 1
    assert next(r for r in runs if r.get("failed"))["error"].startswith("CalculiX took more than 5 minutes")
    # the toolmaker review does not count it as checked
    d, rev, designs = register.tool_designs(pid)
    facts = [fea.facts(pid, rev["rev"], des) for _, des in designs]
    assert sum(f["fea_checked"] for f in facts) == todo - 1


def test_the_check_stops_only_when_no_part_could_be_checked(monkeypatch):
    pid = _sheet_part("FA2")
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(fea, "check_part", lambda *a, **k: (_ for _ in ()).throw(fea.FeaError("Gmsh could not mesh the part")))
    with pytest.raises(fea.FeaError, match="No part could be checked. .*Gmsh could not mesh the part"):
        fea.run(pid)


def test_the_same_part_of_two_dies_is_solved_once_and_scaled_to_its_force(monkeypatch):
    pid = _sheet_part("FA3")
    seen = []
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    monkeypatch.setattr(fea, "check_part", _fake_check(False, seen))
    monkeypatch.setattr(fea, "_picture", lambda *a: b"png")
    monkeypatch.setattr(fea, "_same_key", lambda c, shape, patch, strip, R: (c.name,))     # every bottom shoe the same
    out = fea.run(pid)
    shoes = [r for r in out["runs"] if r["name"].startswith("Bottom shoe")]
    if len(shoes) < 2:
        pytest.skip("this sample has one die")
    assert len(seen) == len({r["name"] for r in out["runs"]})            # solved once per different part
    a, b = shoes[0], shoes[1]
    f = b["force_n"] / a["force_n"]
    assert b["max_deflection_mm"] == pytest.approx(0.01 * f, rel=1e-3) and b["max_von_mises_mpa"] == pytest.approx(50 * f, rel=1e-3)
    assert b["same_as"] == f"{a['name']} of {a['tool']}" and "not solved again" in b["mesh_note"] and b["seconds"] == 0


def test_a_strength_check_result_does_not_make_the_tool_design_again():
    pid = _sheet_part("FA4")
    before = register._design_fingerprint(pid, files=False)
    with db.engine().begin() as conn:
        for action in register.RESULT_ONLY_ACTIONS:
            auth.log(conn, "part", pid, action, {"tool": "die1", "item": "1", "ok": False})
    assert register._design_fingerprint(pid, files=False) == before       # results only: the kept design stays
    with db.engine().begin() as conn:
        auth.log(conn, "part", pid, "drawing_data_changed", {"tool": "die1"})
    assert register._design_fingerprint(pid, files=False) != before       # a change of the part's data still counts
