"""Roadmap stage 27: detailed tool design (3D + drawings), drawing settings, forming report and video, 3D correction."""

import io
import zipfile
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient

from backend.app import part_fix, register, sim_report, unfold
from backend.app.geometry import load_step
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def bracket(code="TD"):
    return add_part(project(code), "example_bracket_revA.step", "Galvanised steel GI", "sheet_metal_multistage", f"{code}-1")


def test_blanking_and_piercing_of_a_bracket_are_one_die():
    pid = bracket("TD0")
    tools = client.get(f"/api/parts/{pid}/tool-design").json()["tools"]
    assert [t["key"] for t in tools] == ["blank_pierce", "bend"]
    die = {c["name"]: c for c in tools[0]["components"]}
    assert die["Die plate (cutting post, lower)"]["material"] == "D2 (1.2379)" and die["Piercing punch Ø8.50"]["qty"] == 6
    # the drawing of the cutting post has its dowel holes and the threads of its screws in the hole table, and its own outline
    post = next(c for c in register.tool_designs(pid)[2][0][1]["components"] if c.name.startswith("Die plate"))
    labels = [h["label"] for h in post.holes]
    assert post.drawing == "plate" and sum("dowel" in x for x in labels) == 2 and sum("tapped" in x for x in labels) >= 2
    names = [n for n in zipfile.ZipFile(io.BytesIO(client.get(f"/api/parts/{pid}/tool-design.zip", params={"die": "blank_pierce"}).content)).namelist()]
    assert any("_03_Die_plate" in n and n.endswith(".dxf") for n in names)


def test_every_die_stage_is_designed_with_its_parts():
    pid = bracket("TD1")
    assert client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"club": "off"}}).status_code == 200      # one die per operation
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    tools = r.json()["tools"]
    assert [t["key"] for t in tools] == ["blank", "pierce", "bend"]
    blank = {c["name"]: c for c in tools[0]["components"]}
    assert blank["Die plate"]["material"] == "D2 (1.2379)" and blank["Die plate"]["hardness"]
    assert blank["Blanking punch"]["qty"] == 1 and sum(c["qty"] for n, c in blank.items() if n.startswith("Stock guide")) == 2
    assert any(n.startswith("Guide pillar") and c["qty"] == 4 for n, c in blank.items())
    pierce = {c["name"]: c for c in tools[1]["components"]}
    assert pierce["Piercing punch Ø8.50"]["qty"] == 6                                 # one punch per hole of the part
    bend = {c["name"] for c in tools[2]["components"]}
    assert {"Forming die steel (bend 1)", "Wiping punch (bend 1)", "Pressure pad (station 1)"} <= bend   # stage 75: wipe + pad


def test_release_pack_has_3d_of_every_part_and_drawings():
    pid = bracket("TD2")
    assert client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"club": "off"}}).status_code == 200
    r = client.get(f"/api/parts/{pid}/tool-design.zip", params={"die": "blank"})
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "README.txt" in names
    assert any(n.endswith("_assembly.step") for n in names)
    parts = [n for n in names if "/3D/parts/" in n]
    assert len(parts) >= 12 and all(z.read(n)[:13] == b"ISO-10303-21;" for n in parts)
    pdf = next(n for n in names if n.endswith("_drawing_set.pdf"))
    assert z.read(pdf)[:4] == b"%PDF"
    dxf = next(n for n in names if n.endswith("_03_Die_plate.dxf"))
    doc = ezdxf.read(io.StringIO(z.read(dxf).decode()))
    msp = doc.modelspace()
    assert msp.query('HATCH[layer=="LOGO"]') and msp.query('TEXT[layer=="TITLE"]')        # logo and title block
    assert any("ISO 2768" in t.dxf.text for t in msp.query("TEXT"))                       # general tolerance
    assert any(n.endswith("_BOM.xlsx") for n in names)


def test_mould_is_designed_with_core_cavity_and_plates():
    pid = add_part(project("TD3"))
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    (tool,) = r.json()["tools"]
    names = {c["name"] for c in tool["components"]}
    assert {"Cavity insert", "Core insert", "A plate (cavity side)", "B plate (core side)", "Top clamp plate",
            "Bottom clamp plate", "Ejector plate"} <= names
    assert any(n.startswith("Ejector pin") for n in names) and any(n.startswith("Sprue bush") for n in names)
    r = client.get(f"/api/parts/{pid}/tool-design.step")
    assert r.status_code == 200 and r.content[:13] == b"ISO-10303-21;"
    assert client.get(f"/api/parts/{pid}/tool-design.png").content[:4] == b"\x89PNG"


def test_drawing_settings_and_logo():
    r = client.put("/api/register-setup/drawing", json={"drawing_company": "ACME Tools", "drawing_checked_by": "QA"})
    assert r.status_code == 200 and r.json()["settings"]["drawing_company"] == "ACME Tools"
    png = (Path(__file__).resolve().parents[1] / "theme" / "logo.png").read_bytes()
    r = client.post("/api/register-setup/drawing/logo", files={"file": ("logo.png", png, "image/png")})
    assert r.status_code == 200 and r.json()["logo"] != "default"
    assert client.post("/api/register-setup/drawing/logo", files={"file": ("x.txt", b"not an image")}).status_code == 400
    assert client.get("/api/drawing-logo.png").content[:4] == b"\x89PNG"
    pid = bracket("TD4")
    dxf = client.get(f"/api/parts/{pid}/drawing.dxf").content.decode()
    assert "ACME Tools" in dxf
    assert client.delete("/api/register-setup/drawing/logo").json()["logo"] == "default"


def test_forming_report_pdf_and_video():
    pid = bracket("TD5")
    r = client.get(f"/api/parts/{pid}/forming-simulation.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    r = client.get(f"/api/parts/{pid}/forming-simulation.video")
    assert r.status_code == 200 and r.headers["content-type"] in ("video/mp4", "image/gif") and len(r.content) > 10000


def test_moulding_video_frames():
    pid = add_part(project("TD6"))
    from backend.app import register
    d, rev, res = register._simulate(pid)
    data, ext = sim_report.moulding_video(res, d, fps=2, size=(320, 180))
    assert ext in ("mp4", "gif") and len(data) > 1000


def test_bend_radius_correction_keeps_outside_size_and_matches_the_designer_rev_b():
    a = load_step(str(SAMPLES / "example_bracket_revA.step"))
    new, changes = part_fix.fix_bend_radius(a, 2.0, 2.0)
    assert changes == [{"from_mm": 0.5, "to_mm": 2.0, "angle_deg": 90.0}]
    bb0, bb1 = a.BoundingBox(), new.BoundingBox()
    assert (bb1.xlen, bb1.ylen, bb1.zlen) == pytest.approx((bb0.xlen, bb0.ylen, bb0.zlen), abs=0.01)
    b = load_step(str(SAMPLES / "example_bracket_revB.step"))        # the same correction made in CAD
    assert unfold.unfold(new, 2.0, 0.33)["length_mm"] == pytest.approx(unfold.unfold(b, 2.0, 0.33)["length_mm"], abs=0.01)
    sharp = load_step(str(SAMPLES / "sheet_metal_bracket.step"))      # sharp corner (no bend cylinders)
    s2, ch = part_fix.fix_bend_radius(sharp, 2.0, 2.0)
    assert ch[0]["from_mm"] == 0 and len(s2.Solids()) == 1
    with pytest.raises(part_fix.FixError):
        part_fix.fix_bend_radius(new, 2.0, 2.0)                       # nothing left to correct


def test_correction_released_as_a_new_revision():
    pid = bracket("TD7")
    pre = client.get(f"/api/parts/{pid}/correction").json()
    assert pre["changes"][0]["what"] == "inside bend radius" and pre["next_rev"] == "B"
    assert client.get(f"/api/parts/{pid}/correction.png").content[:4] == b"\x89PNG"
    assert client.get(f"/api/parts/{pid}/correction.step").content[:13] == b"ISO-10303-21;"
    r = client.post(f"/api/parts/{pid}/correction", json={"rev": "B"})
    assert r.status_code == 200, r.text
    d = client.get(f"/api/parts/{pid}").json()
    assert d["rev"] == "B" and len(d["revisions"]) == 2
    sim = client.get(f"/api/parts/{pid}/sheet-tools").json()
    assert not [p for p in sim["problems"] if p["check"] == "bend_radius"]
    assert client.get(f"/api/parts/{pid}/correction").status_code == 400            # nothing more to correct


def test_progressive_die_pierces_every_round_hole_pilots_the_strip_and_passes_its_review():
    """Stage 74c (tool designer's audit): a round hole of a flat part was lost (the circle's end came back 1e-14 mm off its
    start), so the die had no piercing punch. Now: piercing punch, pilots at the later stations, blanking punch with a head,
    no clashing parts, and the design review passes."""
    from backend.app import register, sheet_layout
    from tests.test_rm_cost import add_part, project
    pid = add_part(project("TD74C"), "plate_with_hole.step", "Mild steel CRCA / HR", "sheet_metal_progressive", "TD74C-1")
    d, rev, shape, blank, res = register._sheet_context(pid)
    fp = sheet_layout.flat_pattern(shape, rev["geometry"], blank, res["features"]["t"])
    assert len(fp["holes"]) == res["features"]["hole_count"] >= 1
    _d, _rev, designs = register.tool_designs(pid)
    des = designs[0][1]
    names = [c.name for c in des["components"]]
    assert any(n.startswith("Piercing punch") for n in names) and any(n.startswith("Pilot") for n in names)
    blank_punch = next(c for c in des["components"] if c.name == "Blanking punch")
    assert any("Head" in o["label"] for o in blank_punch.openings)
    assert des["review"] and all(r["ok"] for r in des["review"]), des["review"]
    assert des["notes"][0].startswith("Design review:")


def test_turned_flat_pattern_is_a_rotation_not_a_mirror():
    from backend.app import sheet_layout
    fp = {"length_mm": 100.0, "width_mm": 40.0, "outline": [[0, 0], [100, 0], [100, 40], [0, 40], [0, 0]],
          "holes": [[[10, 5], [12, 5], [12, 7], [10, 5]]], "area_mm2": 4000}
    t = sheet_layout.turned(fp)
    assert (t["length_mm"], t["width_mm"]) == (40.0, 100.0)
    assert t["holes"][0][0] == [5, 90]                      # (x, y) -> (y, L - x): the hole near the start ends up at the far end
    assert all(0 <= x <= 40 and 0 <= y <= 100 for x, y in t["outline"])


def _fp(L, W, bends):
    return {"length_mm": L, "width_mm": W, "outline": [[0, 0], [L, 0], [L, W], [0, W], [0, 0]], "holes": [], "area_mm2": L * W,
            "bends": [{"angle_deg": 90, "inner_radius_mm": 1, "developed_mm": 3, "up": True, "line": ln, "far_side": fs}
                      for ln, fs in bends]}


def test_station_plan_forms_parallel_bends_together_and_the_outer_flange_first():
    """Stage 75: one forming station per bend group; a bend that lies on another bend's flange is formed first."""
    from backend.app import station_plan
    channel = _fp(100, 80, [([[0, 20], [100, 20]], [50, 5]), ([[0, 60], [100, 60]], [50, 75])])
    assert station_plan.bend_groups(channel) == [[0, 1]]
    p = station_plan.progressive(channel, ["blank", "pierce", "bend"], idle=1)
    assert [s["ops"][0] for s in p["stations"]] == ["pierce", "notch", "idle", "bend", "cutoff"] and p["count"] == 5
    # an L flange (bend 0, flange y > 60) that carries a second bend across it (bend 1 at x = 80 inside the flange)
    z = _fp(100, 80, [([[0, 60], [100, 60]], [50, 75]), ([[80, 60], [80, 80]], [90, 70])])
    assert station_plan.bend_groups(z) == [[1], [0]]
    flat = station_plan.progressive(_fp(100, 80, []), ["blank", "pierce"])
    assert [s["ops"][0] for s in flat["stations"]] == ["pierce", "blank"] and not flat["formed"]   # flat parts: as before
    assert station_plan.carrier_side(_fp(100, 80, [([[0, 60], [100, 60]], [50, 75])])) == -1      # web on the low edge


def test_stage_bending_dies_follow_the_bend_groups():
    from backend.app import die_cost
    sheet = {"mode": "multistage", "features": {"blank_l": 100, "blank_w": 80, "part_l": 100, "part_w": 60},
             "operations": [{"code": "blank", "name": "Blanking", "force_t": 10}, {"code": "bend", "name": "Bending (V)", "force_t": 6}]}
    dies = die_cost.plan(sheet, {"strip": {"bend_groups": [[1], [0]]}})
    assert [d["key"] for d in dies] == ["blank", "bend", "bend2"]
    assert [d["bends"] for d in dies[1:]] == [[1], [0]] and sum(d["force_t"] for d in dies[1:]) == 6


def test_progressive_die_makes_a_bent_part_notch_carrier_tab_wipe_with_pad_and_cut_off():
    """Stage 75 (tool designer): the bent bracket in a progressive die - holes and carrier pilot holes pierced, scrap notched
    with the part left on a tab to the carrier, the bend wiped down with a pressure pad, the tab cut off; every check passes
    and the tool cost uses the designed stations."""
    from backend.app import register
    from tests.test_rm_cost import add_part, project
    pid = add_part(project("TD75"), "example_bracket_revA.step", "Galvanised steel GI", "sheet_metal_progressive", "TD75-1")
    lay = register.sheet_layout_result(pid)["strip"]
    assert lay["designed_operations"] == 4 and lay["best"]["values"]["stations"] == 5       # pierce, notch, form, cut-off + idle
    _d, _rev, designs = register.tool_designs(pid)
    des = designs[0][1]
    names = [c.name for c in des["components"]]
    for want in ("Notching punch", "Cut-off punch", "Wiping punch (bend 1)", "Forming die steel (bend 1)", "Pressure pad (station 4)"):
        assert want in names, (want, names)
    assert any(n.startswith("Pilot") for n in names) and any(n.startswith("Die spring") for n in names)
    assert des["review"] and all(r["ok"] for r in des["review"]), des["review"]
    assert any(r["check"].startswith("Outline cut (notch") for r in des["review"])
    assert "5 stations" in register.tool_trace(pid)["dies"][0]["name"]
