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
    """Solver level: outer bump → (step_parting, see test_stepped_*) not freed by analyse alone; groove → 1 slide; groove all round a box → 4 slides (2 halves
    would slide 70 mm along the straight grooves); inner bump → 1 lifter moving inwards (-X), angle from the strokes."""
    sp, r = _analyse(_tub(outer_bump=True))      # not built by analyse: a step 60 mm high under a 4 mm bump is a thin blade
    assert (r["stepped"], r["slides"], len(r["open"])) == ([], [], 1) and "thin blade" in r["open"][0]["why"]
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


PP = 1.016           # the test part is PP: Material shrinkage 1.6 % (a 2 mm undercut is 2.03 mm in the steel, so 0.5 mm more stroke)


def test_groove_slide_through_the_app_is_shaped_costed_and_needs_no_review():
    pid = _mould(_groove(), "SA1")
    (slide, des), = _comps(pid, "Slide ")
    assert any("Side core shaped from the part" in n for n in slide.notes) and any("stroke 4.5 mm" in n for n in slide.notes)
    sl, part = _placed(slide), _ref(des)
    assert sl.intersect(part).Volume() < 1.0                          # the slide face is the part's own face
    groove = cq.Solid.makeBox(2, 40, 6, cq.Vector(L / 2 - 2, -20, 60)).scale(PP)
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
    over = cq.Solid.makeBox(3, 20, 20, cq.Vector(L / 2 - T - 3, -10, 71)).scale(PP)    # core steel over the bump
    assert body.intersect(over).Volume() > 0.9 * over.Volume()
    core = next(c for c in des["components"] if c.name == "Core insert")
    assert _placed(core).intersect(body).Volume() < 1.0
    assert "moves 4.5 mm inwards (-X)" in lf.notes[1]
    assert _cost(pid)["Lifter"] == 1 and _review_notes(pid) == []


# ---------- piece 4 (stage 82d): stepped parting line ----------
# Owner's decision: the cost of a step = extra machining hours + a fitting allowance by rule (EXAMPLE), own Tool BOM lines.

def test_outer_bump_gets_a_stepped_parting_line_in_3d_and_cost():
    """TEST SHAPE: a tub with a snap bump 60 mm up its outside wall. Before (R6 piece 1): a review note that blocked the
    release. Now the core rises under the bump (the cavity no longer holds steel under it); the step is widened away from
    the part to step_slender_max (3) × its height, so it is no thin blade of steel."""
    pid = _mould(_tub(outer_bump=True), "SA4")
    assert _review_notes(pid) == [] and _row(pid)[0]["status"] == "ok"
    des = register.tool_designs(pid)[2][0][1]
    (step,) = des["release"]["side_actions"]["steps"]
    b = step["box"]
    assert abs(step["height"] - 60 * PP) < 0.1 and b[4] - b[1] >= step["height"] / 3        # widened: ≥ height / 3
    cav = _placed(next(c for c in des["components"] if c.name == "Cavity insert"))
    core = _placed(next(c for c in des["components"] if c.name == "Core insert"))
    part = _ref(des)
    y_under = -(W / 2 + 1.5) * PP                       # under the bump, half-way up the wall
    for y in (y_under, -(W / 2 + 15)):                     # and in the widened part of the step
        p = cq.Vector(0, y, 30)
        assert core.isInside(p) and not cav.isInside(p)
    assert core.intersect(part).Volume() < 1.0 and cav.intersect(part).Volume() < 1.0
    assert cav.intersect(core).Volume() < 1.0                                           # no steel in both halves
    c = _cost(pid)
    assert c["Stepped parting line machining (core and cavity, per step)"] == 1
    assert c["Stepped parting line fitting (spotting the shut-off)"] == 1
    assert "Slide block" not in c                                                       # a step, not a slide
    tt = register.tool_trace(pid)
    node = next(n for k, n in tt["nodes"].items() if k.endswith("pl_steps"))
    assert node["value"] == 1 and "Stepped parting line found in the 3D model" in node["source"]["note"]


def test_two_bumps_close_together_are_one_step_and_a_flat_tub_has_none():
    """step_merge_mm (10): two bumps 6 mm apart on the same wall are machined as one step."""
    two = _tub().fuse(cq.Solid.makeBox(20, 3, 10, cq.Vector(-26, -W / 2 - 3, 20))).fuse(
        cq.Solid.makeBox(20, 3, 10, cq.Vector(0, -W / 2 - 3, 20)))
    sp = mould_design.split_core_cavity(two, "z", 0.005, 260, 200, 20.0, close_mm=60, step_mm=1.0)
    steps = side_actions.step_parting(sp, "plastic")
    assert len(steps) == 1 and steps[0]["places"] == 2 and sp["release"]["places"] == []
    assert side_actions.analyse(sp, "plastic")["stepped"] == []                         # nothing left for analyse
    sp = mould_design.split_core_cavity(_tub(), "z", 0.005, 260, 200, 20.0, close_mm=60, step_mm=1.0)
    assert side_actions.step_parting(sp, "plastic") == []


def test_steel_trapped_in_a_long_tube_is_a_review_note_and_still_in_the_cost():
    """TEST SHAPE: a hollow square tube 90 mm long standing out of the tub wall. The steel under the tube is a step of the
    parting line; the steel inside the tube has the tube wall under it (a hook) and only a 92 mm core pull frees it, more
    than slide_stroke_max_mm (80). Owner's decision: it stays a review note (release blocked) and the slide still counts in
    the tool cost - before this round the cost had no slide for it."""
    tube = cq.Solid.makeBox(20, 90, 20, cq.Vector(-10, -W / 2 - 90, 30)).cut(cq.Solid.makeBox(14, 92, 14, cq.Vector(-7, -W / 2 - 91, 33)))
    pid = _mould(_tub().fuse(tube), "SA9")
    notes = _review_notes(pid)
    assert len(notes) == 1 and "is not freed by a shaped slide or lifter (no side movement frees the steel" in notes[0], notes
    assert "the tool cost has" not in notes[0]                                    # no count mismatch note on top
    c = _cost(pid)
    assert c["Slide block"] == 1 and c["Stepped parting line machining (core and cavity, per step)"] == 1
    tt = register.tool_trace(pid)
    node = next(n for k, n in tt["nodes"].items() if k.endswith("slides_per_cavity"))
    assert "0 shaped from the part, 1 to be shaped by the designer" in node["source"]["note"]
    assert _row(pid)[0]["blocks_release"]


# ---------- piece 2 (stage 82b): unscrewing core for a thread inside the part ----------
# Owner's decisions: all 3 drives (rack and gear, electric servo, hydraulic) with their cost; the software suggests one by
# an EXAMPLE rule and the user can switch under Tool features, the cost following.

def _cap(turns=3, ring=False, R=20.0, H=25.0, T=2.5, pitch=4.0, z0=3.0):
    """A cap open at the bottom with a thread inside (a helical rib 1.3 mm deep), or a plain rib all round (ring)."""
    c = cq.Solid.makeCylinder(R, H).cut(cq.Solid.makeCylinder(R - T, H - T))
    if ring:
        return c.fuse(cq.Solid.makeCylinder(R - T + 0.01, 1.6, cq.Vector(0, 0, 8)).cut(
            cq.Solid.makeCylinder(R - T - 1.3, 1.6, cq.Vector(0, 0, 8)))).clean()
    helix = cq.Wire.makeHelix(pitch, pitch * turns, R - T, cq.Vector(0, 0, z0))
    prof = cq.Workplane("XZ").center(R - T - 0.55, z0).rect(1.3, 1.6).val()
    return c.fuse(cq.Solid.sweep(prof, [], helix, isFrenet=True)).clean()


def test_a_thread_inside_is_found_with_its_pitch_and_turns():
    sp, r = _analyse(_cap(), il=80, iw=80)
    (th,) = r["threads"]
    assert abs(th["pitch"] - 4.0 * 1.005) < 0.15 and abs(th["turns"] - (th["length"] / th["pitch"] + 1)) < 0.02
    assert r["open"] == [] and r["lifters"] == []
    assert th["steel"].intersect(sp["part"]).Volume() < 0.5                  # the threaded core is the part's own thread
    _, r = _analyse(_cap(ring=True), il=80, iw=80)                           # a plain rib all round: no unscrewing
    assert r["threads"] == [] and "collapsible core" in r["open"][0]["why"]
    _, r = _analyse(_cap(), part_type="die_casting", il=80, iw=80)
    assert r["threads"] == [] and "machine it" in r["open"][0]["why"]


def test_drive_rule():
    assert side_actions.drive(2, None, 2.5)[0] == "rack"                       # few cavities, short travel
    assert side_actions.drive(8, None, 2.5)[0] == "servo"                      # more than unscrew_rack_max_cavities
    d, why = side_actions.drive(1, None, 20)
    assert d == "servo" and "unscrew_rack_travel_max_mm" in why                # the rack would travel too far
    assert side_actions.drive(8, "hydraulic", 2.5) == ("hydraulic", "your choice under Tool features")
    assert abs(side_actions.rack_travel(3) - 3 * 3.14159265 * 30 / 3) < 0.01


def test_unscrewing_cap_through_the_app_and_switching_the_drive():
    from tests.test_design_self_check import client
    pid = _mould(_cap(turns=2), "US1")
    cost = _cost(pid)
    assert cost["Unscrewing core (threaded, turned and ground)"] == cost["Unscrewing gear train (gear, bearings, gear plate)"]
    assert cost["Rack and rack guide (unscrewing drive)"] == 1 and "Electric servo motor and drive (unscrewing)" not in cost
    (core, des), = _comps(pid, "Unscrewing core")[:1]
    assert "Threaded core shaped from the part" in core.notes[0]
    assert _placed(core).intersect(_ref(des)).Volume() < 1.0
    assert _comps(pid, "Unscrewing rack") and _comps(pid, "Step-up gear")
    assert _review_notes(pid) == []                                            # 3 turns: 94 mm rack travel ≤ the opening
    assert register.unscrew_time(pid) == side_actions.rules("plastic")["unscrew_rack_extra_s"]
    live = register.tool_summary(register.part_detail(pid, with_rm=False))["live"]["unscrew"]
    assert live["drive"] == "rack" and "EXAMPLE" in live["why"]
    # the user switches to the electric servo motor: cost, 3D and cycle follow
    r = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"unscrew_drive": "servo"}, "reason": "test"})
    assert r.status_code == 200, r.text
    cost = _cost(pid)
    assert cost["Electric servo motor and drive (unscrewing)"] == 1 and "Rack and rack guide (unscrewing drive)" not in cost
    assert _comps(pid, "Unscrewing motor (electric servo)") and not _comps(pid, "Unscrewing rack")
    turns = register.tool_summary(register.part_detail(pid, with_rm=False))["live"]["unscrew"]["turns"]
    assert register.unscrew_time(pid) == round(turns / side_actions.rules("plastic")["unscrew_rpm"] * 60, 2)
    bad = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"unscrew_drive": "chain"}, "reason": "test"})
    assert bad.status_code == 400 and "rack, servo, hydraulic" in bad.text


def test_rack_longer_than_the_mould_opening_is_a_review_note():
    pid = _mould(_cap(turns=3), "US2")                                         # 4 turns: 128 mm of rack, the mould opens 100
    (note,) = _review_notes(pid)
    assert "unscrewing rack must travel 128 mm" in note and "choose a motor drive" in note


def test_unscrewing_time_is_in_the_simulation_2_cycle(monkeypatch):
    """Solver: the cycle grows by the unscrewing time. App: Simulation 2 is given that time (rack: unscrew_rack_extra_s)."""
    from tests.test_r6_better_checks import _run
    cap = _cap(turns=2)
    r0 = _run(cap, "plastic", "PP (polypropylene)", [0, 0, 25], wall=2.5)
    r1 = _run(cap, "plastic", "PP (polypropylene)", [0, 0, 25], wall=2.5, extra={"unscrew_s": 4.0})
    assert r1["results"]["cycle_s"] == pytest.approx(r0["results"]["cycle_s"] + 4.0, abs=0.01) and r1["results"]["unscrew_s"] == 4.0
    pid = _mould(cap, "US3")
    from backend.app import flow_sim
    seen = {}

    def fake(verts, tris, pt, mat, window, facts, *a, **k):
        seen.update(facts)
        raise RuntimeError("stop here")
    monkeypatch.setattr(flow_sim, "run", fake)
    with pytest.raises(Exception):
        register.flow_simulation_run(pid, video=False)
    assert seen["unscrew_s"] == side_actions.rules("plastic")["unscrew_rack_extra_s"]


def test_screen_has_the_drive_choice():
    js = open("frontend/parts.js", encoding="utf-8").read()
    assert 'name="unscrew_drive"' in js and '"unscrew_drive"]) if (f.get(k))' in js and "function unscrewName" in js
