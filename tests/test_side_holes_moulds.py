"""Stage 78d: holes through the side walls of a moulded / cast part - plastic mould, die-casting die, foundry pattern.

What the user's review found (a deep tub with a 30 x 20 mm hole in one wall, run through the app):
- the core / cavity split made the cavity hold the inside of the part and the core a flat 30 mm plate, with no warning;
- the mould concept found the undercut but counted one hole as two slides (its top and its bottom face);
- the tool cost and the mould design took only the typed number of slides (default none): no slide in cost or design;
- the foundry pattern lost its core box.
Root cause: a hole through a side wall joins the inside of the part to the outside, so the block minus the part was one
piece. Fix: the side walls are closed over their holes, slice by slice, for the split; the steel in each hole is a side core
on a slide (foundry: a sand core with its own core box); a slot open to the parting plane is a shut-off of the core.
Synthetic parts only; the scenario as the user does it: import the STEP, cost the tool, open the tool design."""
import tempfile
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from backend.app import mould_design, register
from backend.app.main import app
from tests.test_rm_cost import project

client = TestClient(app)
L, W, H, T = 200.0, 140.0, 120.0, 3.0


def _tub(holes=0, slot=False):
    tub = cq.Solid.makeBox(L, W, H, cq.Vector(-L / 2, -W / 2, 0)).cut(
        cq.Solid.makeBox(L - 2 * T, W - 2 * T, H - T, cq.Vector(-L / 2 + T, -W / 2 + T, 0)))
    if holes >= 1:                                   # a 30 x 20 window in the +X wall
        tub = tub.cut(cq.Solid.makeBox(10, 30, 20, cq.Vector(L / 2 - 5, -15, 50)))
    if holes >= 2:                                   # a round Ø16 hole in the +Y wall
        tub = tub.cut(cq.Solid.makeCylinder(8, 10, cq.Vector(0, W / 2 - 5, 40), cq.Vector(0, 1, 0)))
    if slot:                                         # a slot from the open edge of the -X wall
        tub = tub.cut(cq.Solid.makeBox(10, 30, 40, cq.Vector(-L / 2 - 5, -15, -1)))
    return tub


INSIDE = cq.Vector(0, 0, 60)


@pytest.mark.parametrize("holes", [0, 1, 2])
def test_the_split_keeps_the_inside_in_the_core_and_finds_each_side_hole(holes):
    sp = mould_design.split_core_cavity(_tub(holes), "z", 0.0, 260, 200, 20.0, close_mm=60, step_mm=1.0)
    assert sp["core"].isInside(INSIDE) and not sp["cavity"].isInside(INSIDE)
    assert len(sp["side_holes"]) == holes
    dirs = sorted(h["dir"] for h in sp["side_holes"])
    assert dirs == sorted([(1, 0), (0, 1)][:holes])
    for h in sp["side_holes"]:
        assert h["core"].Volume() > 0                                    # steel left in the hole for the side core
        assert not sp["cavity"].isInside(cq.Vector(*h["centre"], sum(h["z"]) / 2))   # not in the cavity any more


def test_the_side_core_has_the_exact_hole_shape():
    sp = mould_design.split_core_cavity(_tub(1), "z", 0.0, 260, 200, 20.0, close_mm=60, step_mm=1.0)
    c = sp["side_holes"][0]["core"]
    b = c.BoundingBox()
    assert abs(b.ylen - 30) < 0.01 and abs(b.zlen - 20) < 0.01 and abs(b.xlen - T) < 0.01   # the hole: 30 x 20 through the 3 mm wall
    assert c.isInside(cq.Vector(L / 2 - 1.5, 0, 60))               # in the wall where the hole is


def test_a_slot_open_to_the_parting_plane_is_formed_by_the_core_without_a_slide():
    sp = mould_design.split_core_cavity(_tub(0, slot=True), "z", 0.0, 260, 200, 20.0, close_mm=60, step_mm=1.0)
    assert sp["core"].isInside(INSIDE) and sp["side_holes"] == []
    assert sp["core"].isInside(cq.Vector(-L / 2 + 1.5, 0, 20))     # the core shuts the slot off
    assert any("shut-off" in n for n in sp["notes"])


def test_no_rule_no_change():
    sp = mould_design.split_core_cavity(_tub(1), "z", 0.0, 260, 200, 20.0)      # close_mm 0: as before stage 78d
    assert sp["side_holes"] == [] and sp["cavity"].isInside(INSIDE)


def _part(holes, material, process, code):
    tmp = Path(tempfile.mkdtemp())
    step = tmp / f"{code}.step"
    cq.exporters.export(cq.Workplane().add(_tub(holes)), str(step))
    p = project(code)
    with open(step, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (step.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
    return pid


@pytest.mark.parametrize("material,process,slide_line", [
    ("PP (polypropylene)", "injection_moulding", "Slide block"),
    ("Aluminium ADC12 / A383", "die_casting", "Slide block (H13)"),
])
def test_mould_with_side_holes_end_to_end(material, process, slide_line):
    costs = {}
    for holes in (0, 1, 2):
        pid = _part(holes, material, process, f"SH{process[:3].upper()}{holes}")
        con = client.get(f"/api/parts/{pid}/concept").json()
        assert con["slides"] == holes                                # one slide per hole (two faces each)
        register.compute_tool(pid, "test")
        tr = register.tool_trace(pid)
        line = next((ln for ln in tr["lines"] if ln["element"] == slide_line), None)
        assert (line["quantity"] if line and line.get("total") else 0) == holes
        costs[holes] = tr["value_inr"]
        des = register.tool_designs(pid)[2][0][1]
        names = [c.name for c in des["components"]]
        assert sum(n.startswith("Slide ") for n in names) == holes
        assert sum(n.startswith("Heel block") for n in names) == holes
        core = next(c for c in des["components"] if c.name == "Core insert")
        assert core.size[2] > H                                      # the inside of the part, not a flat plate
        assert not any("Designer review needed" in n for n in des["notes"]), [n for n in des["notes"] if "Designer" in n]
    assert costs[0] < costs[1] < costs[2]


def test_foundry_pattern_with_side_holes_end_to_end():
    for holes in (0, 1, 2):
        pid = _part(holes, "Grey cast iron FG260", "foundry", f"SHFDY{holes}")
        register.compute_tool(pid, "test")
        tr = register.tool_trace(pid)
        side = next((ln for ln in tr["lines"] if ln["element"] == "Side core box (aluminium)"), None)
        assert (side["quantity"] if side and side.get("total") else 0) == holes
        names = [c.name for c in register.tool_designs(pid)[2][0][1]["components"]]
        assert "Core box" in names                                   # the sand core of the inside is kept
        assert sum(n.startswith("Side core box") for n in names) == holes
