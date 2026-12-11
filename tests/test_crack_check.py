"""Roadmap stage 76: crack checks per feature (bend, draw wall, box corner, flange, hole edge), red / amber / green."""

from fastapi.testclient import TestClient

from backend.app import crack_check, mould_db
from backend.app.main import app
from tests.test_rm_cost import add_part, project
from tests.test_sheet_compare import set_param

client = TestClient(app)


def check(pid):
    r = client.get(f"/api/parts/{pid}/crack-check")
    assert r.status_code == 200, r.text
    return r.json()


def test_seed_is_shipped_and_every_sheet_material_has_formability_values():
    assert crack_check.seed() == {"parameters": 0, "rules": 0, "materials": 0}
    d = mould_db.tables()
    assert {r["feature"] for r in d["crack_rules"]} == set(crack_check.FEATURES)
    have = {r["material"] for r in d["sheet_formability"]}
    assert {r["material"] for r in d["sheet_materials"]} <= have
    assert all(r["is_example"] for r in d["sheet_formability"])


def test_a_sharp_bend_is_red_and_the_amber_band_is_a_parameter():
    """Bracket: R0.5 on 2 mm sheet stretches the outer fibre 2 / (2 × 0.5 + 2) = 66.7 %, above the limit -> red; its long
    flange is green. Lowering crack_amber_pct turns the flange amber."""
    pid = add_part(project("CK1"), "example_bracket_revA.step", "Galvanised steel GI", "sheet_metal_multistage", "CK1-1")
    c = check(pid)
    bend = next(r for r in c["rows"] if r["feature"] == "bend")
    assert bend["status"] == "red" and abs(bend["value"] - 66.67) < 0.01 and bend["util_pct"] > 100 and bend["message"]
    assert bend["formula"]["value"] == "100 * t / (2 * R + t)" and bend["inputs"]["R"] == 0.5
    flange = next(r for r in c["rows"] if r["feature"] == "flange")
    assert flange["status"] == "green" and flange["unit"] == "mm"
    assert c["counts"]["red"] >= 1 and c["worst"] == "red"
    set_param("sheet_metal", "crack_amber_pct", 5)
    flange = next(r for r in check(pid)["rows"] if r["feature"] == "flange")
    assert flange["status"] == "amber"
    pdf = client.get(f"/api/parts/{pid}/forming-simulation.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_a_generous_radius_is_green_and_a_hole_in_the_bend_zone_is_checked():
    fp = {"length_mm": 100, "width_mm": 60, "outline": [[0, 0], [100, 0], [100, 60], [0, 60], [0, 0]], "area_mm2": 6000,
          "holes": [[[48 + 3 * __import__("math").cos(k / 8 * 3.14159), 36 + 3 * __import__("math").sin(k / 8 * 3.14159)]
                     for k in range(17)]],
          "bends": [{"angle_deg": 90, "inner_radius_mm": 3, "developed_mm": 5, "up": True, "line": [[0, 40], [100, 40]], "far_side": [50, 55]}]}
    res = {"material": "Mild steel CRCA / HR", "features": {"t": 1.5, "bends": 1, "bend_radius": 3, "draw_depth": 0}}
    c = crack_check.run(fp, res)
    bend = next(r for r in c["rows"] if r["feature"] == "bend")
    assert bend["status"] == "green" and abs(bend["value"] - 100 * 1.5 / 7.5) < 0.01
    hole = next(r for r in c["rows"] if r["feature"] == "hole")
    assert hole["value"] > 0 and hole["inputs"]["edge_dist"] < 2                 # 1 mm from the bend line: in the bend zone
    assert crack_check.colours(c)[("hole", 0)] == hole["status"]


def test_a_drawn_tray_checks_the_draw_wall_and_each_box_corner():
    pid = add_part(project("CK3"), "large_sheet_tray.step", "CRCA D513 EDD (deep drawing)", "sheet_metal_multistage", "CK3-1")
    c = check(pid)
    feats = [r["feature"] for r in c["rows"]]
    assert "draw" in feats and "corner" in feats
    corner = next(r for r in c["rows"] if r["feature"] == "corner")
    assert corner["limit"] > next(r for r in c["rows"] if r["feature"] == "draw")["limit"]      # corner_relief × cup limit
