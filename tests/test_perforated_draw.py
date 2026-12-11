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
    # a part that is really open on one side: designed as a forming die with a note, not an error
    monkeypatch.setattr(tool_design, "close_pierced_holes", lambda s, t: (s, 0))
    pid = _add(path, "PDO")
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    tools = {x["name"].split(": ")[1]: x for x in r.json()["tools"]}
    assert "designed as a forming die" in tools["Drawing"]["notes"][0]
    assert "cutting die from the flat pattern" in tools["Trimming"]["notes"][0]
