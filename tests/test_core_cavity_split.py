"""Stage 78c: the core and the cavity of a deep part with thin steel round it are not swapped.

Root cause (sample plastic_large, a deep PP tub, insert 1100 × 750 for a part of 1055 × 703): the upper block minus the part
gave two pieces, and the larger was taken as the cavity. The inside of the tub held more steel than the 22 mm ring round it,
so the 'core insert' became a hollow box (thin walls under a closed top) and the strength check showed 17 mm of bending."""

import cadquery as cq

from backend.app import mould_design
from tests.test_mould_systems import _design
from tests.test_rm_cost import add_part, project


def _tub(L=200.0, W=140.0, H=120.0, t=3.0):
    """A tub with its open side down (z = 0), thin walls."""
    outer = cq.Solid.makeBox(L, W, H, cq.Vector(-L / 2, -W / 2, 0))
    inner = cq.Solid.makeBox(L - 2 * t, W - 2 * t, H - t, cq.Vector(-L / 2 + t, -W / 2 + t, 0))
    return outer.cut(inner)


def test_a_deep_tub_with_thin_steel_round_it_keeps_its_inside_in_the_core():
    il, iw = 210.0, 150.0
    sp = mould_design.split_core_cavity(_tub(), "z", 0.0, il, iw, 20.0)
    cav, core = sp["cavity"], sp["core"]
    # the inside of the tub holds more steel than the ring round it: the case that went wrong
    assert sp["enclosed"] is not None and sp["enclosed"].Volume() > cav.Volume()
    bb = cav.BoundingBox()
    assert abs(bb.xlen - il) < 0.01 and abs(bb.ylen - iw) < 0.01        # the cavity reaches the sides of the insert
    inside = cq.Vector(0, 0, 60)                                         # a point inside the tub
    assert core.isInside(inside) and not cav.isInside(inside)
    assert "Core formed by the region the part encloses" in " ".join(sp["notes"])


def test_a_small_part_is_split_as_before():
    # a shallow cover in a wide insert: the ring round it is the larger piece, the same pieces as before the fix
    sp = mould_design.split_core_cavity(_tub(100, 80, 30, 3), "z", 0.0, 300, 300, 30.0)
    assert sp["cavity"].Volume() > sp["enclosed"].Volume()
    assert sp["core"].isInside(cq.Vector(0, 0, 15)) and not sp["cavity"].isInside(cq.Vector(0, 0, 15))


def test_sample_large_tub_core_insert_is_solid_steel_inside():
    # end to end: the sample part through the tool cost to the mould design, as in the app
    pid = add_part(project("CORE78C"), "large_plastic_tub.step", "PP (polypropylene)", "injection_moulding", "CORE78C-1")
    des = _design(pid)
    core = next(c for c in des["components"] if c.name == "Core insert")
    cav = next(c for c in des["components"] if c.name == "Cavity insert")
    bb = core.shape.BoundingBox()
    mid = cq.Solid.makeBox(bb.xlen + 2, bb.ylen + 2, 0.5, cq.Vector(bb.xmin - 1, bb.ymin - 1, bb.zmin + bb.zlen / 2))
    area = core.shape.intersect(mid).Volume() / 0.5
    # half-way up, the core is the inside of the tub (more than half the insert), not a thin ring round an empty box
    assert area > 0.5 * bb.xlen * bb.ylen, area
    cb = cav.shape.BoundingBox()
    assert cb.xlen >= core.size[0] - 0.01 and cb.ylen >= core.size[1] - 0.01
