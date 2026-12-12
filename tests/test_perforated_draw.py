"""A perforated drawn part (0.5 mm filter tray with pierced holes): the holes link the inside and the outside of the part,
which stopped the drawing die ("The drawn shape encloses no punch region"). The pierced holes are closed for the punch and
die (the piercing die makes them), the piercing die gets the holes of the flat bottom, and a part that is really open is
designed as a forming die with a note instead of stopping."""
import cadquery as cq
from fastapi.testclient import TestClient

from backend.app import tool_design
from backend.app.main import app
from tests.test_rm_cost import project

client = TestClient(app)


def _filter_tray(tmp_path):
    t = 0.5
    cup = (cq.Workplane("XY").box(160, 100, 25).edges("|Z").fillet(12).faces("<Z").edges().fillet(4).faces(">Z").shell(-t))
    holes = cq.Workplane("XY").pushPoints([(x, y) for x in range(-60, 61, 8) for y in range(-36, 37, 8)]) \
        .circle(1.5).extrude(10).translate((0, 0, -20))
    path = tmp_path / "filter_tray.step"
    cq.exporters.export(cup.cut(holes), str(path))
    return path, cup.cut(holes).val()


def _add(path, code):
    p = project(code)
    with open(path, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (path.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": "CRCA IS 513 CR1 / D (DC01)", "process": "sheet_metal_multistage", "part_code": code + "-1"}}})
    assert r.status_code == 200, r.text
    return r.json()["part_ids"][0]


def test_close_pierced_holes_keeps_the_open_side(tmp_path):
    _, shape = _filter_tray(tmp_path)
    filled, n = tool_design.close_pierced_holes(shape, 0.5)
    assert n == 160
    assert abs(filled.Volume() - shape.Volume() - 160 * 3.14159 * 1.5 ** 2 * 0.5) < 5      # only the hole metal added
    assert filled.BoundingBox().zlen == shape.BoundingBox().zlen
    tray = cq.importers.importStep("samples/large_sheet_tray.step").val()
    assert tool_design.close_pierced_holes(tray, 1.2)[1] == 0                                  # the open side stays open


def test_perforated_drawn_part_gets_its_stage_dies(tmp_path, monkeypatch):
    path, _ = _filter_tray(tmp_path)
    pid = _add(path, "PDR")
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    tools = {x["name"].split(": ")[1]: x for x in r.json()["tools"]}
    assert set(tools) == {"Blanking", "Piercing", "Drawing", "Trimming"}
    assert any("160 pierced holes are closed" in n for n in tools["Drawing"]["notes"])
    assert "Draw punch" in [c["name"] for c in tools["Drawing"]["components"]]
    assert all(v["ok"] for v in tools["Piercing"]["review"])                 # every hole of the bottom pierced
    r = client.get(f"/api/parts/{pid}/tool-design.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    # a part that is really open on one side: forming punch from its outline, trim die as a cutting die - no error
    monkeypatch.setattr(tool_design, "close_pierced_holes", lambda s, t: (s, 0))
    pid = _add(path, "PDO")
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    tools = {x["name"].split(": ")[1]: x for x in r.json()["tools"]}
    assert any(n.startswith("Open corners: forming die") for n in tools["Drawing"]["notes"])   # punch from the outline
    assert "Draw punch" in [c["name"] for c in tools["Drawing"]["components"]]
    assert "cutting die from the flat pattern" in tools["Trimming"]["notes"][0]


def test_press_direction_follows_the_part(tmp_path):
    """A part modelled with its depth along Y (OM00123: a 389 x 287 panel with flanges, 14 mm deep along Y) is drawn along Y;
    a tray with its bottom on XY along Z."""
    _, shape = _filter_tray(tmp_path)
    assert tool_design.draw_axis(shape) == "z"
    turned = shape.rotate((0, 0, 0), (1, 0, 0), 90)
    assert tool_design.draw_axis(turned) == "y"
    assert tool_design.close_pierced_holes(turned, 0.5)[1] == 160


def test_embossed_rib_is_not_a_hole(tmp_path):
    """The rounded edge of a rib pressed into the panel bounds an opening of the flat face but is not a hole: it is kept."""
    t = 0.5
    panel = cq.Workplane("XY").box(120, 80, t)
    rib = (cq.Workplane("XY").box(60, 10, 3).edges("|X").fillet(1.4).translate((0, 0, 1.5 + t / 2))
           .faces("<Z").shell(-t))
    part = panel.union(rib).cut(cq.Workplane("XY").pushPoints([(-45, 0), (45, 0)]).circle(3).extrude(5, both=True)).val()
    filled, n = tool_design.close_pierced_holes(part, t)
    assert n == 2                                     # the two Ø6 holes, not the rib


def test_step_file_is_read_once_until_it_changes(tmp_path):
    from backend.app import geometry
    path, _ = _filter_tray(tmp_path)
    a = geometry.load_step(str(path))
    assert geometry.load_step(str(path)) is a          # kept in memory
    assert geometry.drawn_share(a) == geometry.drawn_share(a)
    cq.exporters.export(cq.Workplane("XY").box(10, 10, 1), str(path))
    b = geometry.load_step(str(path))                  # changed file: read again
    assert b is not a and abs(b.Volume() - 100) < 1e-6


def _panel_with_formed_hole():
    """0.5 mm panel 120 x 80 with a plain Ø6 hole and a formed (countersunk) hole: cone pressed 1.75 deep, Ø8.4 at the top,
    Ø5 at its smallest - modelled with the depth along Y (as OM00123)."""
    prof = [(20, 0), (4.2, 0), (2.5, -1.75), (2.858, -2.099), (4.411, -0.5), (20, -0.5)]
    dimple = cq.Workplane("XZ").polyline(prof).close().revolve(360, (0, 0, 0), (0, 1, 0))
    panel = (cq.Workplane("XY").box(120, 80, 0.5).translate((0, 0, -0.25))
             .cut(cq.Workplane("XY").circle(20).extrude(5, both=True))
             .cut(cq.Workplane("XY").center(40, 0).circle(3).extrude(5, both=True)))
    part = panel.union(dimple).clean().val()
    return part.rotate((0, 0, 0), (1, 0, 0), 90)


def test_piercing_holes_by_rule_any_press_direction():
    """Holes of the flat bottom placed on the blank for the piercing die, whatever the model's press direction; a formed
    hole is pierced at its smallest diameter (rule: Parameters hole_form_depth_t_factor)."""
    from shapely.geometry import Polygon
    from backend.app import sheet_layout
    part = _panel_with_formed_hole()
    assert tool_design.draw_axis(part) == "y"
    holes = sheet_layout._drawn_bottom_holes(part, 130, 90, 0.5)
    sizes = sorted(round(Polygon(h).bounds[2] - Polygon(h).bounds[0], 1) for h in holes)
    assert sizes == [5.0, 6.0]


def test_open_corner_panel_gets_a_forming_punch():
    """A panel with flanges on four sides and open corners encloses no closed region; the forming punch is the inside of the
    part within its outline."""
    t = 0.5
    panel = cq.Workplane("XY").box(200, 150, t).translate((0, 0, 8 + t / 2))
    fl = [cq.Workplane("XY").box(190, t, 8).translate((0, y, 4 + 0.25)) for y in (-75 + t / 2, 75 - t / 2)] + \
         [cq.Workplane("XY").box(t, 140, 8).translate((x, 0, 4 + 0.25)) for x in (-100 + t / 2, 100 - t / 2)]
    part = panel
    for f in fl:
        part = part.union(f)
    s = part.val()
    punch = tool_design._outline_punch(s, s.BoundingBox(), s.BoundingBox().zmin, t)
    assert punch is not None and punch.isValid()
    assert 0.8 * 199 * 149 * 8 < punch.Volume() < 200 * 150 * 8.5
