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


import pytest  # noqa: E402


@pytest.mark.parametrize("f,proc", [("example_bracket_revA.step", "sheet_metal_multistage"), ("sheet_metal_bracket.step", "sheet_metal_progressive")])
def test_strip_rows_match_the_rm_cost(f, proc):
    """Stage 74: the Blank table shows the strip per part of a stage tool (no carrier) and a progressive die (carrier);
    the row of the part's process gives the same material yield as the stored RM cost."""
    pid = add_part(project("S" + proc[12:16]), f, "Mild steel CRCA / HR", proc, "S-" + proc[12:16])
    client.post(f"/api/parts/{pid}/rm-cost", json={})
    rows = register.sheet_tools_result(pid)["strip_rows"]
    assert [r["progressive"] for r in rows] == [False, True]
    stage, prog = rows
    assert stage["carrier_mm"] == 0 and prog["strip_width_mm"] >= stage["strip_width_mm"]
    used = next(r for r in rows if r["used"])
    assert used["progressive"] == (proc == "sheet_metal_progressive")
    assert used["rm"] and used["material_yield_pct"] == pytest.approx(used["rm"]["yield_pct"], abs=0.1)
    assert used["material_yield_pct"] == pytest.approx(100 * used["net_area_mm2"] / (used["pitch_mm"] * used["strip_width_mm"]), abs=0.1)
    lay = client.get(f"/api/parts/{pid}/sheet-layout").json()
    assert lay["strip_rows"] == rows


def test_carrier_rule_follows_the_thickness_on_a_progressive_strip_only():
    """Stage 74c: carrier_mm = progressive × max(carrier_min_mm, carrier_t_factor × t) (Strip rules + Parameters, editable)."""
    from backend.app import feed_weight, master_data
    p = master_data.parameters("sheet_metal")
    for t in (0.5, 1.2, 3.0):
        prog = feed_weight.strip_plan(60, 40, t, True, 2000)
        stage = feed_weight.strip_plan(60, 40, t, False, 2000)
        assert prog["carrier_mm"] == pytest.approx(max(p["carrier_min_mm"], p["carrier_t_factor"] * t), abs=0.01)
        assert stage["carrier_mm"] == 0
        assert prog["strip_width_mm"] == pytest.approx(stage["strip_width_mm"] + prog["carrier_mm"], abs=0.01)
