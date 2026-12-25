"""Owner, 25 Dec 2026: "Die - tool mould should have Clamp slot manually and hydraulic clamp to fit in machine, otherwise I am not
able to load die / tool / mould in machine; and 3D, 2D and drawing should be updated". And the seats and screws of the moulds that
the audit found missing: holes for ejector pins and sleeves, screws of inserts and plates. Synthetic / sample parts only."""
import io
import re

import cadquery as cq
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from backend.app import mould_db, register
from backend.app.clamping import RULES, rules
from backend.app.main import app
from backend.app.mould_seats import _bb, _touch
from scripts.audit_e2e import CASES as SAMPLES
from tests.test_rm_cost import add_part, project
from tests.test_side_holes_sheet import _part
from tests.press_parts import shell

client = TestClient(app)
MOULDS = [c for c in SAMPLES if c[5] in ("plastic", "die_casting", "eps", "blow", "forging") and c[0] != "insert_moulding"]          # (an assembly)


def _sample(name):
    _, f, m, p, _, _ = next(c for c in SAMPLES if c[0] == name)
    return add_part(project("CL" + name[:12]), f, m, p, "CL-" + name)


def _free_for_the_clamp(design, R):
    """At every clamping place: the T-bolt goes in from the edge, the nut / jaw has its room, the ledge under it is solid."""
    x = design["clamping"]
    assert x["ok"] and [h["half"] for h in x["halves"]] == ["lower", "upper"]
    comps = [c for c in design["components"] if c.kind != "ref"]
    boxes = [(c, q, _bb(c, q)) for c in comps for q in c.locs]
    lo, hi = min(b[2] for _, _, b in boxes), max(b[5] for _, _, b in boxes)
    for h in x["halves"]:
        assert h["clamps"] >= 2 and h["ledge_mm"] >= 15
        up = h["half"] == "lower"
        # the plate the clamps hold: the outermost wide plate of this half
        z = [b for c, _, b in boxes if any("Clamp slots" in str(n) for n in c.notes or [])]
        assert z and (min(b[2] for b in z) < (lo + hi) / 2 and max(b[5] for b in z) > (lo + hi) / 2), h["half"]
        plate = min(z, key=lambda b: b[2]) if up else max(z, key=lambda b: b[5])
        ax = 1 if h["side"] == "front and back" else 0
        mid = (plate[0] + plate[3]) / 2, (plate[1] + plate[4]) / 2
        z0, z1 = (plate[2], plate[2] + h["ledge_mm"]) if up else (plate[5] - h["ledge_mm"], plate[5])
        for at in h["places_mm"]:
            for s in (-1, 1):
                edge = plate[ax + 3] if s > 0 else plate[ax]
                c0 = [0.0, 0.0, 0.0]
                c0[ax], c0[1 - ax], c0[2] = edge - s * 8, mid[1 - ax] + at, (z0 + z1) / 2
                bolt = cq.Solid.makeCylinder(R["clamp_slot_w_mm"] / 2 - 1, z1 - z0 - 1, cq.Vector(c0[0], c0[1], z0 + 0.5))
                bb = bolt.BoundingBox()
                bb = (bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax)
                for c, q, b in boxes:
                    if _touch(b, bb):
                        assert c.shape.translate(cq.Vector(*q)).intersect(bolt).Volume() < 1, (h["half"], at, s, c.name)


@pytest.mark.parametrize("name", [c[0] for c in MOULDS])
def test_every_mould_and_forging_die_can_be_clamped_and_its_plates_are_screwed(name):
    pid = _sample(name)
    part_type = next(c[5] for c in SAMPLES if c[0] == name)
    for _, x in register.tool_designs(pid)[2]:
        if "clamping" not in x and part_type == "forging":
            continue
        _free_for_the_clamp(x, rules(part_type))
        assert not [n for n in x["notes"] if "no room for the usual screws" in n], x["name"]


@pytest.mark.parametrize("process", ["sheet_metal_multistage", "sheet_metal_progressive"])
def test_every_press_die_has_clamp_slots_in_3d_and_on_the_drawing(process):
    pid = _part(shell(sides=("y+",)), process, "CP" + process[-3:])
    for _, x in register.tool_designs(pid)[2]:
        _free_for_the_clamp(x, rules("sheet_metal"))
        assert next(r for r in x["review"] if r["check"].startswith("Clamp slots"))["ok"]
        text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(register.tool_design_file(pid, "pdf", x["key"])[0])).pages)
        assert "Clamp U-slot" in text.replace("\n", " "), x["name"]


def test_the_slot_size_comes_from_the_design_rules():
    rows = {(r["part_type"], r["parameter"]) for r in mould_db.tables()["design_rules"]}
    assert {(t, n) for t in ("sheet_metal", "forging", "plastic", "die_casting", "eps", "blow") for n in RULES} <= rows
    from backend.app.clamping import seed
    assert seed() == 0                                             # shipped already: running it again adds nothing


def test_a_foundry_pattern_is_held_by_the_flask_not_clamped():
    x = register.tool_designs(_sample("foundry"))[2][0][1]
    assert "clamping" not in x and any("no clamp slots" in n for n in x["notes"])


def test_an_ejector_pin_can_move_and_every_insert_is_held():
    """The pins stood in solid steel: no holes for them in the core insert, the plates and the retainer; inserts without screws."""
    x = register.tool_designs(_sample("plastic_low"))[2][0][1]
    comps = x["components"]
    pins = [c for c in comps if re.match(r"Ejector pin", c.name)]
    assert pins
    steel = [(c, q) for c in comps if c.kind == "made" for q in c.locs]
    for p in pins:
        for r in p.locs:
            solid = p.shape.translate(cq.Vector(*r))
            for c, q in steel:
                if _touch(_bb(c, q), _bb(p, r)):
                    assert c.shape.translate(cq.Vector(*q)).intersect(solid).Volume() < 1, (p.name, c.name)
    screws = " ".join(c.name.lower() for c in comps if c.kind == "std" and "screw" in c.name.lower())
    assert "insert" in screws and "ejector" in screws, screws


def test_the_forging_trim_die_has_an_upper_half_and_lets_the_forging_go():
    """The trim and pierce punches hung in the air (no holder, nothing to clamp to the ram); the pierced forging went up with them."""
    x = next(x for _, x in register.tool_designs(_sample("forging_hot_flange"))[2] if x["key"] == "trim")
    comps = {c.name: c for c in x["components"]}
    holder = _bb(comps["Trim punch holder"], comps["Trim punch holder"].locs[0])
    punches = [c for n, c in comps.items() if n.startswith(("Trim punch", "Pierce punch")) and n != "Trim punch holder"]
    screws = " ".join(n.lower() for n in comps if "cap screw" in n.lower())
    assert len(punches) == 6
    for c in punches:
        assert _bb(c, c.locs[0])[5] >= holder[2] and f"({c.name.lower()})" in screws, c.name
    die = _bb(comps["Trim die"], comps["Trim die"].locs[0])
    latches = [_bb(c, c.locs[0]) for n, c in comps.items() if n.startswith("Stripper latch")]
    assert len(latches) == 4 and all(b[5] < die[2] for b in latches)
    assert x["shut_height"] > holder[5] - holder[2] + die[5] - die[2]


def test_a_mould_with_slides_on_all_four_sides_gets_a_wider_clamp_plate():
    """The heel blocks of four slides left no free edge for the clamps of the fixed half."""
    from tests.test_r6_side_actions import _groove, _mould
    pid = _mould(_groove(ring=True), "CL4S")
    x = register.tool_designs(pid)[2][0][1]
    top, a = (next(c for c in x["components"] if c.name.startswith(n)) for n in ("Top clamp plate", "A plate"))
    t, b = _bb(top, top.locs[0]), _bb(a, a.locs[0])
    assert t[3] - t[0] == pytest.approx(b[3] - b[0] + 50) and t[4] - t[1] == pytest.approx(b[4] - b[1] + 50)
    _free_for_the_clamp(x, rules("plastic"))
    assert top.shape.isValid() and len(top.shape.Solids()) == 1 and tuple(top.size)[:2] == pytest.approx((t[3] - t[0], t[4] - t[1]))
    screw = [h for h in top.holes if "screw" in h["label"].lower() or "M1" in h["label"]]
    assert screw and all(25 < h["x"] < t[3] - t[0] - 25 for h in screw)                      # the holes moved with the corner of the drawing
    assert any("mould base type I" in n for n in x["notes"])


def test_a_plate_with_many_holes_keeps_a_readable_drawing():
    """68 holes with three-line texts made the views of the bottom shoe as small as a stamp; the drawing set failed on added holes."""
    from backend.app.tool_drawings import _short_kind
    assert _short_kind("Ø7 thru for M6 (keeper block 1 (lifter rail (strip, lower edge, 2))), counterbore Ø10.6 × 7 from below") == "M6, cb Ø10.6×7 below"
    assert _short_kind("Ø8.5 for the stop bolt of the lifter rail (strip, lower edge, 1), counterbore Ø13 × 40") == "Stop bolt, cb Ø13×40"
    assert _short_kind("Ø9 seat of the rail spring, depth 15") == "Rail spring seat, depth 15"
    assert _short_kind("Ø75 H7 pillar seat") == "Ø75 H7 pillar seat"
