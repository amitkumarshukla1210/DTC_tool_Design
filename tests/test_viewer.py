"""Stage 74: viewer (STEP / STL / DXF in a new window), 3D strip, progressive die with a draw station on an open part,
blank options smaller than the flat part shown as not possible."""

import struct

from backend.app import register
from tests.test_die_cost import client
from tests.test_rm_cost import add_part, project


def _stl_ok(b: bytes) -> int:
    n = struct.unpack("<I", b[80:84])[0]
    assert n > 0 and len(b) == 84 + 50 * n
    return n


def test_viewer_page_and_conversions():
    assert client.get("/viewer").status_code == 200
    pid = add_part(project("V1"), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_progressive", "V-1")
    d = client.get(f"/api/parts/{pid}").json()
    step = client.get(f"/api/files/{d['file_id']}").content
    r = client.post("/api/viewer/step-to-stl", content=step)
    assert r.status_code == 200 and _stl_ok(r.content)
    assert client.post("/api/viewer/step-to-stl", content=step).content == r.content          # kept: same answer
    assert client.post("/api/viewer/step-to-stl", content=b"not a step").status_code == 400
    dxf = client.get(f"/api/parts/{pid}/sheet-layout/strip.dxf").content
    s = client.post("/api/viewer/dxf-to-svg", content=dxf)
    assert s.status_code == 200 and b"<svg" in s.content[:500]
    strip = client.get(f"/api/parts/{pid}/sheet-layout/strip.stl")
    assert strip.status_code == 200 and _stl_ok(strip.content)


def test_progressive_die_with_draw_on_an_open_part_is_designed():
    pid = add_part(project("V2"), "large_sheet_channel.step", "Mild steel CRCA / HR", "sheet_metal_progressive", "V-2")
    client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"mode": "progressive", "draw_depth_mm": 20}})
    client.post(f"/api/parts/{pid}/tool-cost", json={})
    tr = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    assert "draw" in tr["dies"][0]["ops"]
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    assert any("Draw station" in n for n in r.json()["tools"][0]["notes"])
    assert client.get(f"/api/parts/{pid}/tool-design.stl").status_code == 200


def test_blank_smaller_than_the_flat_part_is_not_possible():
    from backend.app.geometry import developed_blank
    pid = add_part(project("V3"), "example_bracket_revA.step", "Mild steel CRCA / HR", "sheet_metal_progressive", "V-3")
    s = register.sheet_tools_result(pid)
    for o in s["blank"]["options"]:
        assert o["possible"] == (o["yield_pct"] <= 100.5)
        if not o["possible"]:
            assert o["note"].startswith("not possible")
    assert next(o for o in s["blank"]["options"] if o["name"] == s["blank"]["chosen"])["possible"]
    assert developed_blank  # imported for the options shape
