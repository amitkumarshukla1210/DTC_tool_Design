"""Stage 77r: RF220CRLRL002 (an L-shaped GI part, multistage sheet metal) stopped its tool design with
"BRepAdaptor_Curve::No geometry". The punch outline of its drawing die is the union of the part's section faces; two of its
points were 0.00000000000006 mm apart, which makes an edge of length ~0 that OpenCascade cannot build. Points that close are
now merged before any outline becomes a CAD profile."""
import cadquery as cq
import pytest
import shapely.ops
from fastapi.testclient import TestClient
from shapely.geometry import Polygon

from backend.app import tool_design
from backend.app.main import app
from tests.test_rm_cost import project

client = TestClient(app)

# an outline like RF220CRLRL002's: one corner point repeated 6e-14 mm away
SQUARE = [(0.0, 0.0), (120.0, 0.0), (120.0, 285.00999999996213), (120.0, 285.0099999999621), (0.0, 285.01), (0.0, 0.0)]


def test_points_this_close_are_merged_and_the_profile_builds():
    with pytest.raises(Exception, match="No geometry"):       # what the old code did with this outline
        cq.Workplane("XY").polyline(SQUARE[:-1]).close().extrude(10).val()
    ring = tool_design._ring(SQUARE)
    assert ring == [(0.0, 0.0), (120.0, 0.0), (120.0, 285.00999999996213), (0.0, 285.01)]   # open, no repeat, no closing point
    assert abs(tool_design._prism(SQUARE, 0, 10).val().Volume() - 120 * 285.01 * 10) < 1


def _cup(tmp_path):
    cup = cq.Workplane("XY").box(120, 80, 20).edges("|Z").fillet(10).faces("<Z").edges().fillet(3).faces(">Z").shell(-0.8)
    path = tmp_path / "cup.step"
    cq.exporters.export(cup, str(path))
    return path


def test_a_drawn_part_whose_punch_outline_has_two_points_almost_on_top_gets_its_tool_design(tmp_path, monkeypatch):
    real = shapely.ops.unary_union

    def union_with_a_repeated_point(polys):          # the section union gives a corner twice, 6e-14 mm apart
        u = real(polys)
        if u.geom_type != "Polygon":
            return u
        c = list(u.exterior.coords)[:-1]
        x, y = c[len(c) // 2]
        return Polygon(c[:len(c) // 2 + 1] + [(x, y + 6e-14)] + c[len(c) // 2 + 1:])

    monkeypatch.setattr(shapely.ops, "unary_union", union_with_a_repeated_point)
    path = _cup(tmp_path)
    with open(path, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (path.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project("TE1")["id"], "items": {m["root"]: {
        "material": "Galvanised steel GI", "process": "sheet_metal_multistage", "part_code": "TE1-1"}}})
    pid = r.json()["part_ids"][0]
    d = client.get(f"/api/parts/{pid}/tool-design")
    assert d.status_code == 200, d.text
    assert any("draw" in t["key"].lower() or "Drawing" in t["name"] for t in d.json()["tools"]), [t["name"] for t in d.json()["tools"]]
