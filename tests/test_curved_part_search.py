"""The search for slides ends on every part (31 Dec 2026: a cup with a foot and a handle, made from a photo as a stack of thin rings,
kept its page on "about 98 %" for ever: one exact cut of two curved faces did not end). A made-up cup of the same kind."""
import cadquery as cq
import pytest

from backend.app import mould_design, side_actions
from backend.app.tool_design import Rules


def ring_cup(rings: int = 8):
    """A cup on a foot, its wall a stack of rings, with a handle."""
    import math
    r = [20 + 14 * math.sin(math.pi / 2 * k / rings) for k in range(rings + 1)]
    z = [6 + 44 * k / rings for k in range(rings + 1)]
    out, inn = list(zip(r, z)), list(zip([v - 2.5 for v in r], [v + (2.5 if k == 0 else 0) for k, v in enumerate(z)]))
    w = cq.Workplane("XZ").moveTo(0, 6).lineTo(15, 6).lineTo(15, 0).lineTo(18, 0).lineTo(18, 6)
    for q in out:
        w = w.lineTo(*q)
    for q in inn[::-1]:
        w = w.lineTo(*q)
    cup = w.lineTo(0, 8.5).close().revolve(360, (0, 0, 0), (0, 1, 0))
    path = cq.Workplane("XZ").moveTo(31, 42).threePointArc((52, 30), (28, 18))
    handle = cq.Workplane("YZ", origin=(31, 0, 42)).ellipse(2.5, 3.5).sweep(path)
    s = cup.union(handle).val()
    return s if s.ShapeType() == "Solid" else s.Solids()[0]


def split(shape):
    R, bb = Rules("plastic"), shape.BoundingBox()
    return mould_design.split_core_cavity(shape, "Z", R("shrinkage_pct") / 100, bb.xlen + 50, bb.ylen + 50, R("cavity_wall_mm"),
                                          close_mm=R("side_hole_close_mm", 0.0), step_mm=R("side_hole_step_mm", 1.0))


def test_the_way_out_of_the_steel_needs_no_exact_cut_with_the_part(monkeypatch):
    s = ring_cup()
    assert s.isValid()
    sp, cuts = split(s), []
    assert sp["release"]["places"]
    side_actions.step_parting(sp, "plastic")
    for kind in (cq.Shape, cq.Compound):                                 # both have their own
        real = kind.intersect
        monkeypatch.setattr(kind, "intersect", lambda self, *o, real=real, **k: (
            cuts.append(any(q is sp["part"] for q in o)), real(self, *o, **k))[1])
    res = side_actions.analyse(sp, "plastic")
    assert cuts and not any(cuts)                                        # steel out of the block: yes; steel with the part: never
    assert res["slides"] or res["open"]                                  # the places are not lost
    assert not any("could not be worked out" in o["why"] for o in res["open"]), res["open"]


@pytest.mark.parametrize("move, cut", [(0, 0), (5, 5 * 20 * 10), (12, 10 * 20 * 10), (40, 0)])
def test_what_is_in_the_way_is_measured_right(move, cut):
    part = cq.Workplane("XY").box(10, 60, 30).translate((25, 0, 0)).val()                  # 20 … 30 in X
    plan, steel = side_actions._Plan(part), side_actions._Steel(cq.Workplane("XY").box(20, 20, 10).translate((10, 0, 0)).val())
    assert steel.meets(plan, steel.inside(None), move, 0) == pytest.approx(cut, rel=0.05, abs=0.05)      # 0: the faces only touch
    assert steel.size(steel.inside(None))[0] == pytest.approx(4000, rel=0.05)


def test_round_faces_that_touch_are_not_a_cut_but_a_small_hook_is():
    pipe = cq.Workplane("XY").circle(30).circle(20).extrude(20)
    rod = side_actions._Steel(cq.Workplane("XY").circle(20).extrude(20).val())
    assert rod.meets(side_actions._Plan(pipe.val()), rod.inside(None), 0, 0) == 0
    hook = pipe.union(cq.Workplane("XY").box(3, 3, 1).translate((19, 0, 10)))              # 1.5 × 3 × 1 mm inside the bore
    assert rod.meets(side_actions._Plan(hook.val()), rod.inside(None), 0, 0) > 1


def test_the_box_of_a_moved_part_is_worked_out_right():
    s = cq.Workplane("XY").box(30, 20, 10).edges("|Z").fillet(3).union(cq.Workplane("XY").sphere(6).translate((9, 3, 5))).val()
    b = s.BoundingBox()
    by, m = (1.0, -2.0, 3.0), mould_design._moved_box
    for got, want in ((m(b, 1.02), s.scale(1.02)), (m(b, by=by), s.translate(cq.Vector(*by))),
                      (m(b, flip=7.0), s.rotate((0, 0, 0), (1, 0, 0), 180).translate(cq.Vector(0, 0, 7.0)))):
        w = want.BoundingBox()
        assert [getattr(got, k) for k in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")] == pytest.approx(
            [getattr(w, k) for k in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")], abs=1e-3)
