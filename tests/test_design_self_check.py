"""Stage 78e: design self-checks - the safety net for features no rule foresaw.

What the user asked: "in future more STEP files will come ... more mould design challenges ... how will my software handle
them?" No rule set can foresee every part. So after every tool design the software now compares the design with what the
part needs, found independently from the 3D model (mould concept: undercuts; sheet features: holes and their axes; crack
check: holes near a bend). Whatever is not tooled becomes a red note "Designer review needed: ..." on the design, and the
blocking toolmaker-review row "Every feature of the part has a tool element (design self-check)" stays open, so the design
cannot be released by mistake.

Three root causes found by this net while it was built:
(1) the top and bottom halves of a ROUND hole through a side wall face
straight up / down; the mould concept averaged their sideways direction to zero and rounding called it 'inward', so a round
side hole was costed as a slide AND a lifter. Fix: a region flat to the opening is a slide when a straight side path from
it leaves the part (a slide can reach it from outside), else a lifter.
(2) A bump on the OUTSIDE wall faces down but is visible from below: the concept saw no undercut, yet the flat parting
plane puts cavity steel under it and the mould cannot open - nothing said so. Fix: a release check per half.
(3) The "found in the 3D model" cache was keyed by file id; a reset or restored database reuses ids, so a part got
another part's count. Fix: keyed by the file's content hash.

Synthetic parts only; the scenario as the user does it: import the STEP, cost the tool, open the design and the review."""
import tempfile
from pathlib import Path

import cadquery as cq
import numpy as np
from fastapi.testclient import TestClient

from backend.app import concept, design_check, register
from backend.app.main import app
from tests.test_rm_cost import project

client = TestClient(app)
L, W, H, T = 200.0, 140.0, 120.0, 3.0
ROW = "Every feature of the part has a tool element (design self-check)"


def _tub(window=False, round_hole=False, inner_bump=False, outer_bump=False, wide=False):
    tub = cq.Solid.makeBox(L, W, H, cq.Vector(-L / 2, -W / 2, 0)).cut(
        cq.Solid.makeBox(L - 2 * T, W - 2 * T, H - T, cq.Vector(-L / 2 + T, -W / 2 + T, 0)))
    if window:                                       # 30 x 20 window in the +X wall: a side core on a slide
        tub = tub.cut(cq.Solid.makeBox(10, 30, 20, cq.Vector(L / 2 - 5, -15, 50)))
    if round_hole:                                   # Ø16 hole in the +Y wall: a side core on a slide
        tub = tub.cut(cq.Solid.makeCylinder(8, 10, cq.Vector(0, W / 2 - 5, 40), cq.Vector(0, 1, 0)))
    if inner_bump:                                   # snap bump on the inside of the +X wall: a lifter
        tub = tub.fuse(cq.Solid.makeBox(3, 20, 10, cq.Vector(L / 2 - T - 3, -10, 60)))
    if outer_bump:                                   # snap bump on the outside of the -Y wall: a slide with no hole
        tub = tub.fuse(cq.Solid.makeBox(20, 3, 10, cq.Vector(-10, -W / 2 - 3, 60)))
    if wide:                                         # 120 mm window: wider than side_hole_close_mm (60)
        tub = tub.cut(cq.Solid.makeBox(10, 120, 40, cq.Vector(L / 2 - 5, -60, 40)))
    return tub


def _import(shape, code, material, process, volume=50000):
    step = Path(tempfile.mkdtemp()) / f"{code}.step"
    cq.exporters.export(cq.Workplane().add(shape), str(step))
    p = project(code)
    with open(step, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (step.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": volume})
    register.compute_tool(pid, "test")
    return pid


def _mould(shape, code):
    return _import(shape, code, "PP (polypropylene)", "injection_moulding")


def _review_notes(pid):
    return [n for _, des in register.tool_designs(pid)[2] for n in des["notes"] if n.startswith(design_check.PREFIX)]


def _row(pid):
    r = client.get(f"/api/parts/{pid}/tool-review").json()
    return {x["item"]: x for t in r["tools"] for x in t["rows"]}[ROW], r


def _concept(shape):
    v, t = shape.tessellate(0.1)
    return concept.analyze([(p.x, p.y, p.z) for p in v], t, "plastic", {"x": 1, "y": 1, "z": 1e9})


def test_a_round_side_hole_is_one_slide_and_no_lifter():
    c = _concept(_tub(window=True, round_hole=True))
    assert (c["slides"], c["lifters"]) == (2, 0)
    assert all(r["kind"] == "slide" for r in c["regions"])


def test_an_inner_snap_bump_is_still_a_lifter():
    c = _concept(_tub(inner_bump=True))
    assert (c["slides"], c["lifters"]) == (0, 1)


def test_side_holes_are_tooled_so_no_review_note_and_the_row_passes():
    pid = _mould(_tub(window=True, round_hole=True), "SC1")
    assert _review_notes(pid) == []
    tr = {ln["element"]: ln for ln in register.tool_trace(pid)["lines"] if ln.get("total")}
    assert tr["Slide block"]["quantity"] == 2 and "Lifter" not in " ".join(tr)          # the round hole: no lifter cost
    row, _ = _row(pid)
    assert row["auto"] and row["status"] == "ok"


def test_release_check_finds_what_locks_each_half():
    """A bump on the outside wall faces down but is visible from below, so the concept finds no undercut; the flat parting
    plane still puts cavity steel under it. The release check finds it; side holes (on slides) lock nothing."""
    from backend.app import mould_design
    r = lambda **k: mould_design.split_core_cavity(_tub(**k), "z", 0.005, 260, 200, 20.0, close_mm=60, step_mm=1.0)["release"]
    assert (r()["cavity"], r()["core"]) == (0, 0)
    out = r(outer_bump=True)
    assert (out["cavity"], out["core"]) == (1, 0) and abs(out["where"][0][1] + 70) < 1
    assert (r(inner_bump=True)["cavity"], r(inner_bump=True)["core"]) == (0, 1)
    assert (r(window=True, round_hole=True)["cavity"], r(window=True, round_hole=True)["core"]) == (0, 0)
    assert _concept(_tub(outer_bump=True))["slides"] == 0                                # why the concept alone missed it


def test_an_outside_snap_bump_gets_a_stepped_parting_line_and_no_review_note():
    """R6 part 2 (stage 82d): before, a review note that blocked the release; now the parting line steps up under the bump
    (the core rises there), widened away from the part so the step is no thin blade of steel."""
    pid = _mould(_tub(outer_bump=True), "SC2")
    assert _review_notes(pid) == []
    row, r = _row(pid)
    assert row["status"] == "ok" and not row["blocks_release"]


def test_an_inner_snap_bump_gets_a_shaped_lifter_and_no_review_note():
    """R6 part 2 (owner's decision): the lifter head is now shaped from the part, so the note "lifter heads are not shaped"
    is gone; the lifter is in the 3D model and in the cost (before: a review note and an open row)."""
    pid = _mould(_tub(inner_bump=True), "SC3")
    assert _review_notes(pid) == []
    lifters = [c for _, des in register.tool_designs(pid)[2] for c in des["components"] if c.name.startswith("Lifter ")]
    assert len(lifters) == 1 and "shaped from the part" in lifters[0].notes[0]
    tr = {ln["element"]: ln for ln in register.tool_trace(pid)["lines"] if ln.get("total")}
    assert tr["Lifter"]["quantity"] == 1
    assert _row(pid)[0]["status"] == "ok"


def test_a_window_too_wide_to_close_gets_a_review_note():
    pid = _mould(_tub(wide=True), "SC4")
    assert any("could not be separated" in n for n in _review_notes(pid))


def test_a_drawn_wall_hole_is_cam_pierced_so_no_review_note():
    from tests.test_side_holes_sheet import _drawn_box
    pid = _import(_drawn_box(True), "SC5", "Mild steel CRCA / HR", "sheet_metal_multistage", 30000)
    assert any(c.name.startswith("Cam piercing punch") for _, d in register.tool_designs(pid)[2] for c in d["components"])
    assert _review_notes(pid) == []
    assert _row(pid)[0]["status"] == "ok"


def test_a_hole_too_close_to_a_bend_gets_a_review_note():
    t = 2.0
    u = cq.Workplane("XZ").polyline([(-40, 0), (40, 0), (40, 50), (40 - t, 50), (40 - t, t), (-40 + t, t), (-40 + t, 50),
                                     (-40, 50)]).close().extrude(100, both=True).val()
    u = u.cut(cq.Solid.makeCylinder(3, 10, cq.Vector(35, 0, 5.5), cq.Vector(1, 0, 0)))    # Ø6, 0.5 mm above the inner base
    pid = _import(u, "SC6", "Mild steel CRCA / HR", "sheet_metal_multistage", 30000)
    red = [r for r in register.crack_check_result(pid)["rows"] if r.get("feature") == "hole" and r.get("status") == "red"]
    assert red                                                                            # the fact the check is built on
    notes = _review_notes(pid)
    assert len(notes) == len(red) and all("cam piercing station after bending" in n for n in notes)
    assert _row(pid)[0]["status"] == "issue"


def test_the_self_check_never_stops_a_design():
    class Boom(dict):
        def get(self, k, d=None):
            if k == "components":
                raise RuntimeError("bad data")
            return super().get(k, d)
    des = Boom(part_type="plastic", notes=[])
    out = design_check.apply(-1, {}, [("x", des)])
    assert out[0][1]["review_needed"] == 1 and "could not run" in out[0][1]["notes"][0]
    assert design_check.apply(-1, {}, []) == []


def test_reachability_ray_test():
    box = cq.Solid.makeBox(10, 10, 10)
    v, t = box.tessellate(0.1)
    tri = np.asarray([(p.x, p.y, p.z) for p in v])[np.asarray(t)]
    assert not concept._reachable(tri, np.array([5.0, 5.0, 5.0]), [0, 1])               # inside a closed box: walls all round
    assert concept._reachable(tri, np.array([5.0, 5.0, 12.0]), [0, 1])                  # above it: free


def test_a_plate_with_a_recessed_underside_gets_a_stepped_parting_line():
    """Like the user's tub cover: the underside is not flat, so the flat parting plane at the lowest point leaves a thin
    sliver of cavity steel under the part - the cavity cannot lift. Found on the real part; flagged, not hidden."""
    plate = cq.Solid.makeBox(200, 120, 6, cq.Vector(-100, -60, 0)).cut(cq.Solid.makeBox(40, 130, 2, cq.Vector(-20, -65, -0.01)))
    # a 2 mm step across the whole underside (open at both edges); a closed recess is already formed by the core
    pid = _mould(plate, "SC7")
    # R6 part 2 (stage 82d): before, a review note "it needs a stepped parting line"; now the step is built
    assert _review_notes(pid) == []
    from backend.app import register
    des = register.tool_designs(pid)[2][0][1]
    steps = des["release"]["side_actions"]["steps"]
    assert len(steps) == 1 and abs(steps[0]["height"] - 2.0) < 0.05
    assert any(n.startswith("Stepped parting line (R6), step 1 of 1: the core rises 2.0 mm") for n in des["notes"])


def test_a_blow_moulded_bottle_gets_no_slides_from_its_blown_inside():
    """The inside of a bottle is blown air: its inside faces are no undercut. Before, the slides found from them went into
    the blow mould cost (2 slides for the sample PET bottle)."""
    p = project("SC8")
    with open("samples/pet_bottle.step", "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("pet_bottle.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": "PET bottle grade (IV 0.80)", "process": "stretch_blow_moulding", "part_code": "SC8"}}})
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 5000000})
    register.compute_tool(pid, "test")
    tr = {ln["element"]: ln for ln in register.tool_trace(pid)["lines"] if ln.get("total")}
    assert not any(k.lower().startswith("slide") for k in tr)
    assert _review_notes(pid) == []


def test_release_check_does_not_change_the_part_size():
    """Root cause (stage 78e): the release check meshed the part itself; OpenCascade kept that coarse mesh on the
    shape, so BoundingBox() grew and the tub's height went 462.3 -> 462.37 mm (ejector stroke and mould size changed)."""
    import cadquery as cq
    from backend.app.mould_design import release_check
    part = cq.Workplane("XY").box(300, 200, 100).faces(">Z").shell(-3).val()
    before = part.BoundingBox()
    release_check(part, -50.0, True, True)
    after = part.BoundingBox()
    assert (after.xlen, after.ylen, after.zlen) == (before.xlen, before.ylen, before.zlen)
