"""R6 part 2, piece 1 (roadmap stage 82a): slides and lifters shaped from the part.

Owner's decisions (20 Dec 2026): shape slides and lifters from the part (snap hooks, bosses, outside threads, inside hooks);
when one cannot be shaped, a grey "Designer review needed" note says which and where, the cost still counts it, and the
design cannot be released until a designer clears the note.

Root cause of the old gap: a slide was a plain block ("moulding face cut by the designer"), a lifter a plain bar, and the
count came from the mould concept, which sees a bump on the OUTSIDE wall from below and counts nothing for it. Now each
place where a half cannot come off the part (release check) is worked out from the part itself: locked steel → slide
(moves out sideways), lifter (moves inwards while ejecting), a step of the parting line (piece 4), or a review note.

Test parts are simple shapes made here (not the owner's parts): a tub with a groove in one wall, a groove all round, an
inner snap bump, an outer snap bump; a round cup with an outside ring groove and an outside thread."""
import cadquery as cq
import pytest

from backend.app import mould_design, register, side_actions
from tests.test_design_self_check import H, L, T, W, _mould, _review_notes, _row, _tub


def _groove(ring=False):
    tub = _tub()
    if ring:                                     # 2 mm deep, 6 mm high groove all round the outside, z 60..66
        outer = cq.Solid.makeBox(L + 10, W + 10, 6, cq.Vector(-L / 2 - 5, -W / 2 - 5, 60))
        return tub.cut(outer.cut(cq.Solid.makeBox(L - 4, W - 4, 6, cq.Vector(-L / 2 + 2, -W / 2 + 2, 60))))
    return tub.cut(cq.Solid.makeBox(2, 40, 6, cq.Vector(L / 2 - 2, -20, 60)))   # in the +X wall only


def _cup(thread=False):
    R = 30.0
    cup = cq.Solid.makeCylinder(R, 50).cut(cq.Solid.makeCylinder(R - 2.5, 47.5))
    if not thread:                               # ring groove 1.2 mm deep, z 30..34
        return cup.cut(cq.Solid.makeCylinder(R + 5, 4, cq.Vector(0, 0, 30)).cut(cq.Solid.makeCylinder(R - 1.2, 4, cq.Vector(0, 0, 30))))
    helix = cq.Wire.makeHelix(4, 12, R - 1.2, cq.Vector(0, 0, 20))  # outside thread: pitch 4, 3 turns, 1.2 deep
    prof = cq.Workplane("XZ").center(R - 0.6, 20).rect(1.4, 1.8).val()
    return cup.cut(cq.Solid.sweep(prof, [], helix, isFrenet=True))


def _analyse(shape, part_type="plastic", eject=60.0, il=260, iw=200):
    sp = mould_design.split_core_cavity(shape, "z", 0.005, il, iw, 20.0, close_mm=60, step_mm=1.0)
    return sp, side_actions.analyse(sp, part_type, eject_stroke=eject)


def _comps(pid, prefix):
    return [(c, des) for _, des in register.tool_designs(pid)[2] for c in des["components"] if c.name.startswith(prefix)]


def _placed(c):
    x, y, z = c.locs[0]
    return c.shape.translate(cq.Vector(x, y, z))


def _ref(des):
    ref = next(c for c in des["components"] if c.name == "Moulded part (reference)")
    return _placed(ref)


def _cost(pid):
    return {ln["element"]: ln["quantity"] for ln in register.tool_trace(pid)["lines"] if ln.get("total")}


def test_rules_are_example_design_rules_and_the_seed_runs_once():
    assert side_actions.seed() == {"added": 0}                   # already in the shipped master data
    for pt in ("plastic", "die_casting"):
        rows = {r["parameter"]: r for r in side_actions.mould_db.tables()["design_rules"] if r["part_type"] == pt}
        for name, value, *_ in side_actions.RULES[pt]:
            assert rows[name]["is_example"] and float(rows[name]["value"]) == value
    assert side_actions.rules("plastic")["lifter_angle_max_deg"] == 12.0


def test_each_locked_place_gets_its_way_out():
    """Solver level: outer bump → step of the parting line; groove → 1 slide; groove all round a box → 4 slides (2 halves
    would slide 70 mm along the straight grooves); inner bump → 1 lifter moving inwards (-X), angle from the strokes."""
    _, r = _analyse(_tub(outer_bump=True))
    assert (len(r["stepped"]), r["slides"], r["open"]) == (1, [], [])
    _, r = _analyse(_groove())
    assert [(a["dir"], a["stroke"]) for a in r["slides"]] == [((1.0, 0.0), 4.0)]       # 2 mm deep + 2 mm clearance
    _, r = _analyse(_groove(ring=True))
    assert sorted(a["dir"] for a in r["slides"]) == sorted(side_actions.DIRS) and all(a["stroke"] < 10 for a in r["slides"])
    _, r = _analyse(_tub(inner_bump=True))
    (lf,) = r["lifters"]
    assert lf["dir"] == (-1.0, 0.0) and lf["stroke"] == 4.0 and 1 <= lf["angle_deg"] <= 12
    assert lf["head"].intersect(_tub(inner_bump=True).scale(1.005)).Volume() < 0.5    # the head does not cut the part


def test_a_round_ring_and_an_outside_thread_are_two_halves():
    """A round cup: the ring groove and the outside thread are freed by 2 halves moving apart (fewer slides than 4,
    stroke within slide_split_stroke_ratio). The thread halves scrape a little near the split line (thread flattened
    there by the designer, below slide_scrape_max_pct)."""
    _, r = _analyse(_cup(), il=100, iw=100)
    assert len(r["slides"]) == 2 and {a["dir"] for a in r["slides"]} in ({(1.0, 0.0), (-1.0, -0.0)}, {(0.0, 1.0), (-0.0, -1.0)})
    _, r = _analyse(_cup(thread=True), il=100, iw=100)
    assert len(r["slides"]) == 2 and not r["open"]
    for a in r["slides"]:
        assert 0 < a["scrape_mm3"] <= side_actions.rules("plastic")["slide_scrape_max_pct"] / 100 * a["core"].Volume()


def test_lifter_too_steep_and_die_casting_core_lock_are_review_notes(monkeypatch):
    real = side_actions.rules
    monkeypatch.setattr(side_actions, "rules", lambda pt: real(pt) | {"lifter_angle_max_deg": 1.0})
    _, r = _analyse(_tub(inner_bump=True))
    assert r["lifters"] == [] and "more than lifter_angle_max_deg" in r["open"][0]["why"]
    monkeypatch.setattr(side_actions, "rules", real)
    _, r = _analyse(_tub(inner_bump=True), part_type="die_casting")
    assert r["lifters"] == [] and r["open"][0]["why"] == "dies have no lifters"


def test_groove_slide_through_the_app_is_shaped_costed_and_needs_no_review():
    pid = _mould(_groove(), "SA1")
    (slide, des), = _comps(pid, "Slide ")
    assert any("Side core shaped from the part" in n for n in slide.notes) and any("stroke 4 mm" in n for n in slide.notes)
    sl, part = _placed(slide), _ref(des)
    assert sl.intersect(part).Volume() < 1.0                          # the slide face is the part's own face
    groove = cq.Solid.makeBox(2, 40, 6, cq.Vector(L / 2 - 2, -20, 60)).scale(1.005)
    assert abs(sl.intersect(groove).Volume() - groove.Volume()) < 0.02 * groove.Volume()   # it fills the groove
    cav = next(c for c in des["components"] if c.name == "Cavity insert")
    assert _placed(cav).intersect(sl).Volume() < 1.0                  # pocket cut in the cavity insert
    assert _cost(pid)["Slide block"] == 1
    assert _review_notes(pid) == [] and _row(pid)[0]["status"] == "ok"


def test_ring_groove_through_the_app_is_four_slides_in_3d_and_cost():
    pid = _mould(_groove(ring=True), "SA2")
    slides = _comps(pid, "Slide ")
    assert len(slides) == 4 and all("one of 4 pieces round the part" in " ".join(c.notes) for c, _ in slides)
    part = _ref(slides[0][1])
    assert all(_placed(c).intersect(part).Volume() < 1.0 for c, _ in slides)
    assert _cost(pid)["Slide block"] == 4 and _review_notes(pid) == []


def test_inner_bump_lifter_through_the_app():
    pid = _mould(_tub(inner_bump=True), "SA3")
    (lf, des), = _comps(pid, "Lifter ")
    body, part = _placed(lf), _ref(des)
    assert body.intersect(part).Volume() < 1.0
    over = cq.Solid.makeBox(3, 20, 20, cq.Vector(L / 2 - T - 3, -10, 71)).scale(1.005)    # core steel over the bump
    assert body.intersect(over).Volume() > 0.9 * over.Volume()
    core = next(c for c in des["components"] if c.name == "Core insert")
    assert _placed(core).intersect(body).Volume() < 1.0
    assert "moves 4 mm inwards (-X)" in lf.notes[1]
    assert _cost(pid)["Lifter"] == 1 and _review_notes(pid) == []


def test_outer_bump_needs_a_step_in_the_parting_line_until_piece_4():
    pid = _mould(_tub(outer_bump=True), "SA4")
    (note,) = _review_notes(pid)
    assert "stepped parting line (a step under them)" in note and "y -69.8" in note
    assert "Slide block" not in _cost(pid)                             # no slide in the cost for a step
    assert _row(pid)[0]["status"] == "issue"
