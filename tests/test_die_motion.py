"""Audit of 25 Dec 2026 (owner: "how die will operate, part should not get stuck at any stage, side cam operation").

Found on the 3D designs of drawn parts, by opening the dies step by step:
- drawing die: nothing pushed the part out of the upper die, no air vent in the punch;
- trimming die: the trim steel stopped above the part (it never reached the trim line) and its opening followed the body
  wall, not the edge of the flange; the trimmed rim stayed on the post;
- cam piercing die: blind slug holes in the nest, cam units without base, driver or stripper, outside the die set.
Root cause: the closed position was drawn, but the stroke was never checked. Synthetic parts only."""
import re

import cadquery as cq
import pytest

from backend.app import register, tool_design
from tests.press_parts import angle, cup, shell
from tests.test_side_holes_sheet import _part


def tray(flange=True, side=False, bottom=False, L=200, W=140, H=30, t=1.0, F=12):
    """A drawn tray, open side down; flange, a hole in the wall, holes in the bottom as asked."""
    o = cq.Workplane("XY").box(L, W, H, centered=(True, True, False)).edges("|Z").fillet(20).faces(">Z").edges().fillet(5)
    i = cq.Workplane("XY").box(L - 2 * t, W - 2 * t, H - t, centered=(True, True, False)).edges("|Z").fillet(20 - t).faces(">Z").edges().fillet(5 - t)
    s = o.cut(i)
    if flange:
        s = s.union(cq.Workplane("XY").box(L + 2 * F, W + 2 * F, t, centered=(True, True, False)).edges("|Z").fillet(20 + F).cut(
            cq.Workplane("XY").box(L - 2 * t, W - 2 * t, t, centered=(True, True, False)).edges("|Z").fillet(20 - t)))
    if side:
        s = s.cut(cq.Workplane("YZ").center(0, H * 0.55).circle(4).extrude(400))
    if bottom:
        s = s.cut(cq.Workplane("XY").rarray(30, 30, 4, 3).circle(4).extrude(100))
    return s.val()


# ---------- the dies opened step by step, every part held, every die clamped ----------

STAGE, PROG = "sheet_metal_multistage", "sheet_metal_progressive"
CASES = {                                                       # kind of part: (solid, process, dies, what its designer may still have to decide)
    "deep cup with flange": (lambda: cup(60, 90, 1.0, 6, 8), STAGE, 3, ""),
    "cup, progressive": (lambda: cup(40, 20, 1.0, 4), PROG, 1, ""),
    "tray with wall holes": (lambda: tray(side=True, L=120, W=90, H=25), STAGE, 4, ""),
    "45 degree flange": (lambda: shell(sides=("y+",), ang=45), STAGE, 2, ""),
    "sharp angle": (angle, STAGE, 2, ""),
    "Z lip": (lambda: shell(sides=("y+",), lip=-12), STAGE, 3, ""),
    "flanges up and down": (lambda: shell(sides=("y+", "y-"), up=("y+",)), STAGE, 3, ""),
    "four flanges": (lambda: shell(), STAGE, 3, ""),
    "four flanges, progressive": (lambda: shell(), PROG, 1, ""),
    "up and down, progressive": (lambda: shell(sides=("y+", "y-"), up=("y+",)), PROG, 1, "goes the other way"),
}


@pytest.mark.parametrize("kind", CASES)
def test_every_die_opens_lets_the_part_go_and_holds_together(kind):
    make, process, dies, known = CASES[kind]
    pid = _part(make(), process, "DM" + str(list(CASES).index(kind)))
    designs = [x for _, x in register.tool_designs(pid)[2]]
    assert len(designs) == dies, [x["name"] for x in designs]
    for x in designs:
        comps = x["components"]
        assert [r for r in x["review"] if not r["ok"]] == [], x["name"]
        open_ = [n for n in x["notes"] if "Designer review needed" in n]
        assert all(known and known in n for n in open_), (x["name"], open_)
        assert tool_design.clashes(comps, 160) == [], x["name"]
        for c in comps:
            if c.kind != "ref":
                assert c.shape.isValid(), (x["name"], c.name)
            if c.kind == "made":
                assert len(c.shape.Solids()) == 1, (x["name"], c.name)
                assert getattr(c, "dims", None), (x["name"], c.name)
        assert any("Every part of the die is held" in n for n in x["notes"]), x["name"]
        assert x["clamping"]["ok"], x["name"]
        assert register.tool_design_file(pid, "step", x["key"])[0][:5] == b"ISO-1", x["name"]


def test_a_deep_cup_with_a_flange_is_drawn_not_ribbed():
    """Its open mouth was read as a pressed rib: a flat ring was the 'blank', the material was far too small."""
    from backend.app.geometry import sheet_features
    solid = cup(60, 90, 1.0, 6, 8)
    flat, rib = tool_design.flatten_ribs(solid, 1.0)
    assert rib["ribs"] == 0 and flat is solid
    res = register.sheet_tools_result(_part(solid, STAGE, "DM30"))
    f = res["features"]
    assert [o["code"] for o in res["operations"]] == ["blank", "draw", "trim"]
    assert f["draw_depth"] == pytest.approx(89, abs=0.5)
    area = solid.Volume() / 1.0
    assert f["blank_l"] * f["blank_w"] * 3.1416 / 4 > 0.98 * area
    assert sheet_features(solid, 1.0)["holes"] == []


def test_two_faces_with_a_gap_of_one_thickness_are_no_sheet():
    """Corner relief as wide as the sheet is thick: 16 false bends were found on a web with four flanges."""
    from backend.app.geometry import sheet_features
    assert len(sheet_features(shell(), 1.5)["bends"]) == 4


def test_a_flange_is_never_lost_when_the_part_is_folded():
    s = shell()
    b = s.BoundingBox()
    assert len(s.Solids()) == 1 and (b.xlen, b.ylen, b.zlen) == pytest.approx((103, 73, 20), abs=6)


def test_sprung_parts_travel_far_enough():
    """The knock-out pad follows the part to the mouth of the die, the pressure pad is on the web before the wiping punch comes."""
    from backend.app.die_fixing import _bb, _gives, _springs, _travel
    pid = _part(cup(60, 90, 1.0, 6, 8), STAGE, "DM31")
    draw = next(x for _, x in register.tool_designs(pid)[2] if x["key"] == "draw")
    pad = next(c for c in draw["components"] if c.name.startswith("Knock-out pad"))
    die = next(c for c in draw["components"] if c.name.startswith("Draw die"))
    need = _bb(pad, pad.locs[0])[2] - _bb(die, die.locs[0])[2]
    assert need > 80 and any(c.name.startswith("Knock-out rod") for c in draw["components"])
    assert any(re.search(r"knock-out bar in the slide, stroke \d+ mm", n) for n in draw["notes"])
    bend = register.tool_designs(_part(shell(sides=("y+",)), STAGE, "DM32"))[2][-1][1]["components"]
    pad = next(c for c in bend if c.name.startswith("Pressure pad"))
    wipe = next(c for c in bend if c.name.startswith("Wiping punch"))
    t = _travel({}, pad, bend)
    assert t > _bb(pad, pad.locs[0])[2] - _bb(wipe, wipe.locs[0])[2]
    assert all(_gives(k) >= t - 0.5 for k in _springs(bend, pad))


def test_a_picture_or_a_check_of_the_part_does_not_change_its_draw_die():
    """A mesh on the shape (picture, STL, quick box) made it measure 0.1 mm off: no draw punch was found, the pad stood in the part."""
    from backend.app.geometry import box, sheet_features
    from backend.app.mould_design import split_core_cavity
    solid = cup(60, 90, 1.0, 6, 8)
    sheet_features(solid, 1.0), tool_design.flatten_ribs(solid, 1.0)
    clean = solid.BoundingBox()
    assert (clean.xlen, clean.zlen) == (pytest.approx(76, abs=1e-3), pytest.approx(90, abs=1e-3))           # the checks leave no mesh behind
    before = split_core_cavity(solid, "z", 0.0, 200, 200, 30)["enclosed"].Volume()
    from backend.app import geometry, render3d
    render3d.mesh(solid, tol=0.5), geometry.tessellate(solid)
    assert solid.BoundingBox().xlen == pytest.approx(76, abs=1e-3)                                          # nor does a picture
    solid.tessellate(0.5)
    assert box(solid).xlen == pytest.approx(76, abs=1e-3)
    assert split_core_cavity(solid, "z", 0.0, 200, 200, 30)["enclosed"].Volume() == pytest.approx(before, rel=1e-6)
