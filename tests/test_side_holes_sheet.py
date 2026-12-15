"""Stage 78d: holes in the side walls of a sheet-metal part - stage (multi-stage) dies and progressive die.

What the user's review asked: are holes in side walls handled in stage and progressive tools? Found (run through the app):
- bent part (U-channel, Ø10 hole in a flange): pierced in the flat blank before bending (both dies have the punch) -
  correct practice, kept and locked by a test here;
- drawn part (box drawn 40 mm deep, Ø8 hole in its wall): the 'Piercing' die came before the 'Drawing' die (the draw
  would stretch the hole out of shape and place) and had no punch for it; its own review said 'Every hole pierced' failed.
Root cause: holes were classified only as 'in the sheet', never by their axis against the press direction.
Fix: a hole in the wall of a drawn part (axis across the press) is pierced after the draw by a cam: operation
'cam_pierce' (Sheet operations, after trimming), its own die in a multi-stage tool and a cam station in a progressive
die; cam units and cam punches in the BOM and cost; in the design each cam pushes a punch along the hole's own axis
into a die button in the nest. Synthetic parts only."""
import tempfile
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from backend.app import register
from backend.app.main import app
from tests.test_rm_cost import project

client = TestClient(app)


def _u_channel(side: bool):
    t = 2.0
    u = cq.Workplane("XZ").polyline([(-40, 0), (40, 0), (40, 50), (40 - t, 50), (40 - t, t), (-40 + t, t), (-40 + t, 50),
                                     (-40, 50)]).close().extrude(100, both=True).val()
    u = u.cut(cq.Solid.makeCylinder(5, 10, cq.Vector(0, 0, -2), cq.Vector(0, 0, 1)))
    if side:
        u = u.cut(cq.Solid.makeCylinder(5, 10, cq.Vector(35, 30, 25), cq.Vector(1, 0, 0)))
    return u


def _drawn_box(side: bool):
    t = 1.0
    outer = cq.Workplane("XY").rect(160, 120).extrude(40).edges("|Z").fillet(15).faces("<Z").edges().fillet(5)
    u = outer.faces(">Z").shell(-t).val()
    if side:
        u = cq.Workplane().add(u).cut(cq.Workplane().add(cq.Solid.makeCylinder(4, 10, cq.Vector(75, 0, 22), cq.Vector(1, 0, 0)))).val()
    return u


def _part(shape, process, code, material="Mild steel CRCA / HR"):
    step = Path(tempfile.mkdtemp()) / f"{code}.step"
    cq.exporters.export(cq.Workplane().add(shape), str(step))
    p = project(code)
    with open(step, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (step.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 30000})
    register.compute_tool(pid, "test")
    return pid


def _designs(pid):
    return [des for _, des in register.tool_designs(pid)[2]]


def _punches(des, prefix="Piercing punch"):
    return sum(len(c.locs) for c in des["components"] if c.name.startswith(prefix))


@pytest.mark.parametrize("process", ["sheet_metal_multistage", "sheet_metal_progressive"])
def test_a_flange_hole_of_a_bent_part_is_pierced_flat_before_bending(process):
    for side in (False, True):
        dies = _designs(_part(_u_channel(side), process, f"UCH{process[12:15]}{int(side)}"))
        assert sum(_punches(d) for d in dies) - (1 if process.endswith("progressive") else 0) == 1 + side   # less the pilot
        assert not any(d["name"].startswith("Die") and "Cam" in d["name"] for d in dies)
        assert not any(c.name.startswith("Cam unit") for d in dies for c in d["components"])


def _cost_lines(pid):
    tr = register.tool_trace(pid)
    return {ln["element"]: ln for ln in tr["lines"] if ln.get("total")}, tr["value_inr"]


def test_a_hole_in_a_drawn_wall_is_cam_pierced_after_the_draw_in_stage_dies():
    pid0 = _part(_drawn_box(False), "sheet_metal_multistage", "DRW0")
    pid1 = _part(_drawn_box(True), "sheet_metal_multistage", "DRW1")
    names0 = [d["name"] for d in _designs(pid0)]
    dies1 = _designs(pid1)
    names1 = [d["name"] for d in dies1]
    assert not any("Cam" in n for n in names0)
    # the draw before the hole: no flat piercing die, the cam piercing die after drawing and trimming
    assert not any(n.endswith("Piercing") for n in names1)
    order = [n.split(": ", 1)[1] for n in names1]
    assert order.index("Drawing") < order.index("Trimming") < next(i for i, n in enumerate(order) if n.startswith("Cam piercing"))
    cam_die = next(d for d in dies1 if "Cam piercing" in d["name"])
    names = [c.name for c in cam_die["components"]]
    assert "Cam unit 1" in names and "Cam piercing punch Ø8.00" in names and "Nest (part locator)" in names
    # the punch is at the hole: it goes through the wall of the drawn part where the hole is
    punch = next(c for c in cam_die["components"] if c.name.startswith("Cam piercing punch"))
    ref = next(c for c in cam_die["components"] if c.kind == "ref")
    p = punch.shape.translate(cq.Vector(*punch.locs[0]))
    assert p.intersect(ref.shape).Volume() > 0.5 * 3.14159 * 16 * 1.0      # through the 1 mm wall (hole closed in the ref)
    assert not any("Designer review needed" in n for n in cam_die["notes"])
    lines0, cost0 = _cost_lines(pid0)
    lines1, cost1 = _cost_lines(pid1)
    assert "Cam unit (side piercing)" not in lines0
    assert lines1["Cam unit (side piercing)"]["quantity"] == 1 and lines1["Cam piercing punch"]["quantity"] == 1
    assert cost1 > cost0


def test_a_hole_in_a_drawn_wall_gets_a_cam_station_in_a_progressive_die():
    pid = _part(_drawn_box(True), "sheet_metal_progressive", "DRWP1")
    des = _designs(pid)[0]
    names = [c.name for c in des["components"]]
    assert "Cam unit 1" in names and "Cam piercing punch Ø8.00" in names
    lines, _ = _cost_lines(pid)
    assert lines["Cam unit (side piercing)"]["quantity"] == 1
