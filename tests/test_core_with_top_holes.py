"""Step 1 of the separate inserts (30 Dec 2026): a cover with a hole through its top face had no core at all.

The hole joins the inside of the part to the outside, so the steel block came out as one piece: the inside of the part stayed in the
cavity and the "core" was a flat block. Now each hole is shut off (the core pin meets the cavity there) and the core is real.
Made-up parts only."""
import cadquery as cq
import pytest

from backend.app import mould_design as m

L, W, H, T = 80, 60, 20, 2


def _tub():
    return cq.Workplane("XY").box(L, W, H, centered=(True, True, False)).faces("<Z").shell(-T)


def _hole():
    return _tub().faces(">Z").workplane().center(20, 10).hole(6)


def _slot():
    return _tub().faces(">Z").workplane().center(-15, 0).slot2D(20, 4).cutThruAll()


def _countersunk():
    return _tub().faces(">Z").workplane().center(0, 5).cskHole(5, 9, 90)


def _many():
    b = _tub().union(cq.Workplane("XY", origin=(15, 0, 4)).circle(5).circle(2).extrude(15))
    return b.faces(">Z").workplane(origin=(0, 0, H)).pushPoints([(-25, 15), (-25, -15), (0, 20)]).hole(5)


def _split(shape, close_mm=30.0):
    return m.split_core_cavity(shape.val(), "z", 0.0, L + 50, W + 50, 25, close_mm=close_mm)


@pytest.mark.parametrize("make", [_hole, _slot, _countersunk, _many])
def test_the_core_fills_the_inside_and_the_holes(make):
    part = make()
    sp = _split(part)
    core, cav, s = sp["core"], sp["cavity"], sp["part"]
    assert len(core.Solids()) == 1 and len(cav.Solids()) == 1
    # the pin reaches the outside face; under a countersink it stops at the narrow place and the cavity forms the cone
    top = core.BoundingBox().zmax
    assert top == pytest.approx(H, abs=0.01) if make is not _countersunk else H - T < top < H - 1
    inside = _split(_tub())["core"].Volume()
    assert core.Volume() > 0.9 * inside
    # nothing is lost and nothing overlaps: cavity + core + part = the two blocks
    blocks = (L + 50) * (W + 50) * (sp["ha"] + sp["hb"])
    assert cav.Volume() + core.Volume() + s.Volume() == pytest.approx(blocks, rel=1e-5)
    assert core.intersect(cav).Volume() < 1e-3 and core.intersect(s).Volume() < 1e-3 and cav.intersect(s).Volume() < 1e-3
    assert not any("could not be separated" in n for n in sp["notes"])
    assert any("shut" in n for n in sp["notes"])


def test_a_hole_in_the_top_and_one_in_the_side_together():
    part = _hole().cut(cq.Workplane("XZ", origin=(0, 0, 0)).center(-10, 8).circle(3).extrude(60))
    sp = _split(part, close_mm=12.0)
    assert len(sp["side_holes"]) == 1
    assert sp["core"].BoundingBox().zmax == pytest.approx(H, abs=0.01) and len(sp["core"].Solids()) == 1


def test_parts_without_such_a_hole_are_split_as_before():
    sp = _split(_tub())
    assert not any("shut" in n for n in sp["notes"]) and sp["core"].BoundingBox().zmax == pytest.approx(H - T, abs=0.01)
    plate = cq.Workplane("XY").box(80, 60, 4, centered=(True, True, False)).faces(">Z").workplane().hole(6)
    assert not any("shut" in n for n in _split(plate)["notes"])                 # no inside: nothing to separate
