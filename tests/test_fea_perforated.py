"""Strength check of a die for a perforated part (owner, 25 Dec 2026: "Check FEA time-out").

The bottom shoe of the piercing die (360 slug escapes Ø10.15 every 12 mm) was never solved: 3 x 5 minutes, then "not checked".
Root cause: openings closer than 5 mm were taken as one opening. In a field of holes that left 322 pieces of steel between the holes
hanging loose in the big opening; held by nothing they have no solution, and the solver's error never came down.
Taking the loose pieces out gives a result, but a wrong one: 1.92 mm and 596 MPa, against 2.22 mm and 904 MPa of the shoe with its
holes. So a net of webs is checked as designed; only single webs in a row (slots side by side) are left out as before."""
import shutil

import pytest

from backend.app import fea, tool_design
from tests.test_fea_all_dies import _slotted_plate

needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


def _field(nx=8, ny=6, d=10.0, pitch=12.0, L=220.0, W=180.0, H=20.0, slot=None):
    """A bottom shoe with nx x ny slug escapes (round-ish, or slots w x l) `pitch` mm apart."""
    import math
    p = tool_design.Plate(L, W, H)
    w, l = slot or (d, d)
    px, py = (pitch, pitch) if not slot else (w + pitch, l + pitch)
    for i in range(nx):
        for k in range(ny):
            x, y = L / 2 + (i - (nx - 1) / 2) * px, W / 2 + (k - (ny - 1) / 2) * py
            pts = ([[x - w / 2, y - l / 2], [x + w / 2, y - l / 2], [x + w / 2, y + l / 2], [x - w / 2, y + l / 2]] if slot else
                   [[x + d / 2 * math.cos(math.pi * a / 8), y + d / 2 * math.sin(math.pi * a / 8)] for a in range(16)])
            p.opening(pts, "Slug escape")
    return p.comp("Bottom shoe (die set)", [(0, 0, 0)])


@pytest.mark.parametrize("c", [
    lambda: _field(), lambda: _field(d=5.0, pitch=6.0),               # loose pieces left / none left, but one big hole
    lambda: _field(nx=10, ny=2, slot=(3.2, 32), pitch=0.8)], ids=["holes", "small holes close together", "two rows of slots"])
def test_a_field_of_openings_is_checked_as_designed(c):
    c, nets = c(), []
    assert fea._fea_shape(c, 5.0, nets) == (c.shape, "") and nets == [len(c.openings)]
    joined, _ = fea._fea_shape(c, 5.0, join_nets=True)
    assert len(joined.Solids()) == 1 and joined.Volume() < c.shape.Volume()


def test_a_row_of_slots_or_holes_is_still_taken_as_one_opening():
    for c, n in ((_slotted_plate(), 24), (_field(nx=8, ny=1), 8)):
        nets = []
        shape, note = fea._fea_shape(c, 5.0, nets)
        assert not nets and f"{n} openings closer than 5 mm" in note and len(shape.Solids()) == 1
        assert shape.Volume() < c.shape.Volume()


def _job(c, force=60000.0, **more):
    R = dict(fea.rules("sheet_metal"), fea_mesh_mm=10.0, **more)
    return ({"name": "Die 2"}, c, force, "test", 30.0, (150.0, 110.0), R, "t", c.shape, "", "k", None)


@needs_solver
def test_the_shoe_with_its_holes_is_solved_and_bends_more_than_with_one_big_opening():
    c = _field()
    res = fea._solve_one(_job(c, _net_web=5.0))
    assert res["max_deflection_mm"] > 0 and res["seconds"] < 120
    fine = fea.check_part(c.shape, c.size, 60000.0, (150.0, 110.0), 30.0, dict(fea.rules("sheet_metal"), fea_mesh_mm=10.0, _spread=0,
                                                                               fea_mesh_per_circle=8.0), "finer")
    assert fine["elements"] > res["elements"]
    assert res["max_deflection_mm"] == pytest.approx(fine["max_deflection_mm"], rel=0.05)


def test_when_the_holes_cannot_be_solved_only_a_result_over_the_limit_counts(monkeypatch):
    c, seen = _field(), []

    def check(ok):
        def f(shape, *a, **k):
            seen.append(shape)
            if shape is c.shape:
                raise fea.FeaError("CalculiX took more than 5 minutes to solve a mesh of 68,298 elements.")
            return {"ok": ok, "mesh_note": "", "elements": 10}
        return f
    monkeypatch.setattr(fea, "check_part", check(False))
    res = fea._solve_one(_job(c, _net_web=5.0))
    assert not res["ok"] and "the real part bends more" in res["mesh_note"] and len(seen) == 2 and len(seen[1].Solids()) == 1
    monkeypatch.setattr(fea, "check_part", check(True))
    with pytest.raises(fea.FeaError, match="68,298 elements. .*not proven"):        # never "OK" on a shape stiffer than the part
        fea._solve_one(_job(c, _net_web=5.0))


@needs_solver
def test_a_mesh_that_cannot_be_made_coarser_is_solved_to_the_end(monkeypatch):
    """The corrected Die 2 shoe (90 mm thick, 25 Dec 2026): stopped after 5 minutes, half of its elements cannot be meshed, so it was
    "not checked" although it passes. The solver now goes on when there is no coarser mesh; else it still stops and tries again."""
    c = _field(nx=10, ny=8, H=60.0)
    R = dict(fea.rules("sheet_metal"), fea_mesh_mm=25.0, fea_mesh_per_circle=4.0, _spread=0)
    check = lambda: fea.check_part(c.shape, c.size, 60000.0, (150.0, 110.0), 30.0, R, "t")
    whole = check()
    assert whole["elements"] > 4000
    asked, real = [], fea._smaller_mesh
    monkeypatch.setattr(fea, "MIN_RETRY_ELEMENTS", 100)
    monkeypatch.setattr(fea, "_smaller_mesh", lambda *a: asked.append(real(*a)) or asked[-1])
    monkeypatch.setattr(fea, "SOLVE_SECONDS", 0.2)
    res = check()
    assert asked == [False]                                                              # really no coarser mesh for these holes
    assert (res["elements"], res["max_deflection_mm"], res["mesh_note"]) == (whole["elements"], whole["max_deflection_mm"], whole["mesh_note"])
    monkeypatch.setattr(fea, "SOLVE_LONGEST", 1.2)                                       # never without an end
    with pytest.raises(fea.FeaError, match="cannot be meshed coarser"):
        check()


@needs_solver
def test_a_mesh_that_can_be_made_coarser_is_still_stopped_and_tried_again(monkeypatch):
    import cadquery as cq
    shape, stops, real = cq.Workplane("XY").box(220, 180, 40, centered=False).val(), [], fea._solve

    def once(job, tmp, smaller):                                                         # only the first solve is too slow
        monkeypatch.setattr(fea, "SOLVE_SECONDS", 300 if stops else 0.05)
        stops.append(1)
        return real(job, tmp, smaller)
    monkeypatch.setattr(fea, "_solve", once)
    monkeypatch.setattr(fea, "MIN_RETRY_ELEMENTS", 100)
    res = fea.check_part(shape, (220, 180, 40), 60000.0, (150.0, 110.0), 30.0, dict(fea.rules("sheet_metal"), fea_mesh_mm=8.0), "t")
    assert len(stops) == 2 and "solved again on a coarser mesh" in res["mesh_note"]
