"""Stage 78c, user decision "count only bending" and master data mould_support_max_rows 3 -> 8.

What the flow check found (sample plastic_large, a deep PP tub, 1 cavity, after the core/cavity fix):
- Core insert (solid, 446 mm tall, held in its pocket): 0.109 mm against the 0.05 mm limit, 96 MPa against 300 MPa. Root
  cause: the check took the largest movement, and a tall insert gets evenly shorter under the cavity pressure (46 MPa:
  46 / 210,000 x 446 = 0.098 mm) - no bending, the moulding face moves as a whole. No tall insert could pass. Now, for an
  insert held in its pocket, the deflection checked is the bending of the moulding face: its even squeeze, the bulge that
  goes with it and any tilt are taken out. The total movement is still shown. Plates on supports are checked as before.
- B plate: with 3 rows of support pillars (the most mould_support_max_rows allowed) 0.058 mm against 0.05 mm, span 192.5 mm
  across a 770 mm ejector box. 7 rows give 97.5 mm. Master data: mould_support_max_rows 8 (EXAMPLE)."""
import shutil
import sqlite3

import cadquery as cq
import numpy as np
import pytest

from backend.app import costing_db, fea, mould_support

needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


def test_the_even_part_is_taken_out_and_the_bending_is_left():
    rng = np.random.default_rng(1)
    pts = rng.uniform(-100, 100, size=(200, 3))
    nodes = {i + 1: tuple(p) for i, p in enumerate(pts)}
    # even squeeze along z, the bulge with it, a tilt and a shift: all of the form a + b·x + c·y + d·z
    even = {i: (2e-4 * p[0] + 1e-5, 2e-4 * p[1] - 3e-5 * p[2], -5e-4 * p[2] + 1e-4 * p[0] - 0.02) for i, p in nodes.items()}
    assert fea._bending(nodes, even, list(nodes)) < 1e-9
    bump = dict(even)
    bump[7] = (even[7][0], even[7][1], even[7][2] - 0.03)          # one point of the face bends 0.03 mm more
    assert abs(fea._bending(nodes, bump, list(nodes)) - 0.03) < 0.003


@needs_solver
def test_a_tall_solid_insert_passes_on_bending_and_shows_its_total_movement():
    H = 400.0
    block = cq.Workplane("XY").box(120, 120, H, centered=(True, True, False)).val()
    R = dict(fea.rules("plastic"), fea_mesh_mm=25.0)
    p = 46.0                                                       # MPa, as the large tub
    out = fea._check_part(block, (120, 120, H), p * 120 * 120, (120, 120), None, R, "tall insert")
    assert out["support"].startswith("full back face") and out["deflection_is"] == fea.BENDING_ONLY
    squeeze = p / R["fea_e_mpa"] * H                               # 0.088 mm: the even shortening
    assert 0.8 * squeeze < out["total_movement_mm"] < 1.3 * squeeze
    assert out["max_deflection_mm"] < 0.2 * out["total_movement_mm"] and out["ok_deflection"]
    assert out["max_von_mises_mpa"] < R["fea_allow_stress_mpa"]


@needs_solver
def test_a_plate_on_supports_is_checked_on_its_largest_movement_as_before():
    plate = cq.Workplane("XY").box(300, 200, 30, centered=(True, True, False)).val()
    R = dict(fea.rules("plastic"), fea_mesh_mm=20.0)
    out = fea._check_part(plate, (300, 200, 30), 200000.0, (200, 120), 40.0, R, "B plate")
    assert out["deflection_is"] == "largest movement" and out["max_deflection_mm"] == out["total_movement_mm"]


def test_scaled_result_scales_the_total_movement_too():
    base = {"force_n": 1000.0, "total_movement_mm": 0.1, "_raw": (0.02, 50.0, 1.0, {1: (0, 0, 0)}, {1: (0, 0, -0.1)}, [1]),
            "max_deflection_mm": 0.02}
    out = fea._scaled(base, 2000.0, fea.rules("plastic"), "x", "same part")
    assert out["total_movement_mm"] == 0.2 and out["max_deflection_mm"] == 0.04


def test_master_data_allows_eight_rows_of_pillars():
    con = sqlite3.connect(costing_db.DEFAULT_PATH)
    rows = dict(con.execute("select part_type, value from design_rules where parameter = 'mould_support_max_rows'").fetchall())
    assert rows == {"plastic": 8.0, "die_casting": 8.0}
    assert dict((k, v) for k, v, *_ in mould_support.RULES)["mould_support_max_rows"] == 8.0


def test_a_wide_ejector_box_gets_the_rows_it_needs():
    # the sample plastic_large ejector box (1340 x 770 mm, ejector pins on a 192.5 mm grid across): 3 rows leave 192.5 mm
    box = {"x0": -670.0, "x1": 670.0, "y0": -385.0, "y1": 385.0, "h": 601.3, "z_floor": 0.0, "L": 1340.0, "W": 770.0,
           "keep_out": [(x, y, 4.0) for x in range(-600, 601, 200) for y in (-192.5, 0.0, 192.5)]}
    R = mould_support.rules("plastic")
    _, span3 = mould_support.place(box, 3, R)
    _, span8 = mould_support.place(box, int(R["mould_support_max_rows"]), R)
    assert span8 < span3 * 0.6 and (span8 / span3) ** 3 * 0.058 <= 0.05
