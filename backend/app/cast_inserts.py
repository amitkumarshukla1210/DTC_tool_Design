"""Separate pins and ribs in EPS moulds, blow moulds and foundry pattern equipment (owner's request, 31 Dec 2026, Step 4 of
separate_inserts.py).

A thin pin or rib machined from the solid aluminium block of an EPS mould, from a blow-mould half, or from a pattern or core box breaks
or wears one day, and then the whole block, half or pattern is made again. Here the small, and the tall and thin ones, can become
pieces of their own, held by a shoulder from the back (owner's choices of 31 Dec 2026: the same material as the block, no hardening;
the starting limits of the plastic moulds; patterns held from the back, so the pattern comes off the match plate to change one).

Finding, cutting out, cost variables ins_* and "0 cost until used" are those of separate_inserts.py; this module only knows these
three tools: their Design rules, BOM rows, the pieces the pins stand on and the words for them. Already separate today and not
changed: the neck and base (push-up) inserts of a blow mould; steam vents, fill guns and ejectors of an EPS mould; gating and riser
patterns, match plate and flasks of a foundry pattern set."""

from __future__ import annotations

TYPES = ("eps", "blow", "foundry")
EX = "EXAMPLE - replace with your mould-shop / pattern-shop practice"
METAL = {"eps": "Aluminium 7075-T6", "blow": "Aluminium 7075-T6", "foundry": "Aluminium 6061-T6"}     # same as the block (owner, 31 Dec 2026)

RULES = (      # name, eps, blow, foundry, unit, description (the starting values: those of the plastic moulds, owner's choice)
    ("ins_small_mm", 12.0, 12.0, 12.0, "mm", "Separate inserts: a pin or rib of the block, mould half, pattern or core box up to this width is made separate"),
    ("ins_tall_width_mm", 25.0, 25.0, 25.0, "mm", "Separate inserts: up to this width it is made separate when it is tall and thin"),
    ("ins_tall_ratio", 1.5, 1.5, 1.5, "×", "Separate inserts: tall and thin = height at least this many times the width"),
    ("ins_len_max_mm", 100.0, 100.0, 100.0, "mm", "Separate inserts: a longer rib stays solid"),
    ("ins_min_h_mm", 2.0, 2.0, 2.0, "mm", "Separate inserts: lower steps stay solid"),
    ("ins_wall_mm", 3.0, 3.0, 3.0, "mm", "Separate inserts: least metal between a shank and a cooling line, a vent, a bore, a screw or the edge"),
    ("ins_shoulder_mm", 2.0, 2.0, 2.0, "mm", "Separate inserts: the shoulder is this much wider than the shank on every side"),
    ("ins_shoulder_h_mm", 6.0, 6.0, 6.0, "mm", "Separate inserts: height of the shoulder"),
    ("ins_spares", 1.0, 1.0, 1.0, "pcs", "Separate inserts: spare inserts of each kind delivered with the tool"),
    ("ins_side_mpa", 0.12, 3.5, 0.0, "MPa", "Separate inserts: pressure on one side of a pin (bending check). EPS = steam 1.2 bar, blow = blow "
     "pressure 35 bar (Flow rules steam_bar / blow_bar); foundry: 0 = not given yet, no bending check"),
    ("ins_stress_mpa", 170.0, 170.0, 90.0, "MPa", "Separate inserts: allowed bending stress of the insert (Tool materials: Aluminium 7075-T6 170, "
     "Aluminium 6061-T6 90)"),
    ("ins_stop_solid_h", 0.0, 0.0, 0.0, "h", "Separate inserts: hours the tool stands when a solid block, mould half or pattern has to be made "
     "again (0 = not given yet)"),
    ("ins_stop_separate_h", 0.0, 0.0, 0.0, "h", "Separate inserts: hours the tool stands when one separate insert is changed from the spare "
     "(0 = not given yet)"),
)


def bom(pt: str) -> tuple:
    """The BOM rows of the separate inserts of one tool type: aluminium, so no hardening row."""
    from .separate_inserts import MARK
    m = {"category": "made", "material_code": METAL[pt]}
    return (
        m | {"element": f"Round insert, aluminium and CNC {MARK}", "quantity_rule": "ins_round", "weight_rule": "ins_round_cm3 * density / 1000",
             "process_code": "CNC milling", "hours_rule": "2"},
        m | {"element": f"Shaped insert, aluminium and wire cut {MARK}", "quantity_rule": "ins_shape", "weight_rule": "ins_shape_cm3 * density / 1000",
             "process_code": "Wire cut", "hours_rule": "3"},
        {"element": f"Seat for a round insert {MARK}", "quantity_rule": "ins_round", "process_code": "CNC milling", "hours_rule": "0.75"},
        {"element": f"Seat for a shaped insert {MARK}", "quantity_rule": "ins_shape", "process_code": "Wire cut", "hours_rule": "2"},
        {"element": f"Insert fitting {MARK}", "quantity_rule": "ins_round + ins_shape", "process_code": "Fitting & assembly", "hours_rule": "0.75"},
        m | {"element": f"Spare round insert {MARK}", "quantity_rule": "ins_spare_round", "weight_rule": "ins_round_cm3 * density / 1000",
             "process_code": "CNC milling", "hours_rule": "2"},
        m | {"element": f"Spare shaped insert {MARK}", "quantity_rule": "ins_spare_shape", "weight_rule": "ins_shape_cm3 * density / 1000",
             "process_code": "Wire cut", "hours_rule": "3"},
    )


def rule_rows() -> list:
    """(part type, name, value, unit, description) of every Design rule this module adds."""
    return [(pt, name, v, unit, desc) for name, *vs, unit, desc in RULES for pt, v in zip(TYPES, vs)]


# ---------- the pieces the pins stand on ----------

def halves(des: dict, pt: str) -> dict:
    """{half: names}: core and cavity blocks (EPS), the two mould halves (blow), each pattern and core box (foundry)."""
    if pt != "foundry":
        return {"core": ("Core insert",), "cavity": ("Cavity insert",)}
    out = {}
    for c in des["components"]:
        if c.kind != "made":
            continue
        if c.name in ("Cope pattern", "Drag pattern"):
            out[c.name.split()[0].lower()] = (c.name,)
        elif c.name == "Core box":
            out["corebox"] = (c.name,)
        elif c.name.startswith("Side core box"):
            out["side" + c.name.rsplit(" ", 1)[-1]] = (c.name,)
    return out


def up(half: str) -> int:
    """1 = the pins stand up (core, cope pattern), -1 = they hang down (cavity, drag pattern, core boxes)."""
    return 1 if half in ("core", "cope") else -1


def pattern(half: str) -> bool:
    """A pattern is the casting itself: what stands on the match plate is the pattern, not a pin of it."""
    return half in ("cope", "drag")


def face(body, half: str) -> float:
    """The level behind which the piece has no moulding face: the foot of a pattern on the match plate, the inside roof of a core box."""
    import cadquery as cq
    b = body.BoundingBox()
    if pattern(half):
        return b.zmin if up(half) > 0 else b.zmax
    room = cq.Solid.makeBox(b.xlen, b.ylen, b.zlen, cq.Vector(b.xmin, b.ymin, b.zmin)).cut(body)
    return room.BoundingBox().zmax if room.Volume() > 1e-3 else b.zmax


def label(pt: str, half: str) -> str:
    """The piece the insert sits in, as the drawing and the page call it."""
    if pt == "eps":
        return f"{half} block"
    if pt == "blow":
        return "lower mould half" if half == "core" else "upper mould half"
    if half.startswith("side"):
        return f"side core box {half[4:]}"
    return {"corebox": "core box"}.get(half, f"{half} pattern")


def prefix(half: str) -> str:
    return {"core": "K", "cavity": "C", "cope": "P", "drag": "D", "corebox": "B"}.get(half, "S")


def visible(pt: str, half: str) -> bool:
    """A parting line round the insert shows on the outside of the part: cavity side (EPS), both halves (blow), both patterns (casting)."""
    return half == "cavity" if pt == "eps" else pt == "blow" or pattern(half)


def other(pt: str, half: str) -> str:
    """What else a shank can run into when no bought-out part is there."""
    if pt == "foundry":
        return f"the {label(pt, half)} is too thin behind it, or a hollow, a pocket or its edge"
    return "a cooling line, a bore, a pocket or the edge of the " + ("block" if pt == "eps" else "mould half")


def at_edge(poly, bb, gap: float = 0.1) -> bool:
    """The outline reaches the outside of the block: it is the block's own wall beside the part, not a pin."""
    x0, y0, x1, y1 = poly.bounds
    return x0 - bb.xmin < gap or y0 - bb.ymin < gap or bb.xmax - x1 < gap or bb.ymax - y1 < gap


def change(pt: str, half: str) -> str:
    """How one insert is changed."""
    if pattern(half):
        return f"to change it take the {half} pattern off the match plate"
    if pt == "foundry":
        return f"it is changed from the back of the {label(pt, half)}"
    return f"to change it take the {label(pt, half)} off"


# ---------- cost of one repair ----------

SOLID = {      # the BOM lines of one solid piece the pin stands on, and of its machining (shipped names)
    "eps": (("Cavity block", "Core block"), ("Block machining",)),
    "blow": (("Cavity half",), ("Cavity machining",)),
    "foundry": (("Cope pattern", "Drag pattern", "Core box ("), ("Pattern machining", "Core box machining")),
}


def repair_solid(lines: list, pt: str) -> float | None:
    """One solid piece made again: the average material of one block / half / pattern + its machining, from the tool cost itself."""
    blocks, work = SOLID[pt]
    per = 0.0
    for names in (blocks, work):
        got = [x for x in lines if x["element"].startswith(names) and x["qty"]]
        if not got:
            return None if names is blocks else per
        per += sum(x["inr"] for x in got) / sum(x["qty"] for x in got)
    return per


def words(pt: str) -> dict:
    """What the page calls things for these tools."""
    return {"eps": {"word": "mould", "remake": "the whole core or cavity block"},
            "blow": {"word": "mould", "remake": "the whole mould half"},
            "foundry": {"word": "pattern set", "remake": "the whole pattern or core box"}}[pt] | {"solid_word": "Solid block"}
