"""Separate pins, slots and ribs in moulds and dies (owner's request, 30 Dec 2026): a small pin cut from the solid core breaks one day,
and then the whole core insert has to be made again. Step 1: injection moulds and die-casting dies.

    find        the steel that stands up from the core (or down from the cavity) is followed slice by slice. Small, or tall and thin
                (Design rules ins_*): it can be a separate insert, held by a shoulder from the back. Large and strong: it stays solid.
                A place where the shank would meet a cooling line, a pin, a screw or the edge stays solid too, with the reason
    design      with "Use separate inserts": the inserts are cut out of the core / cavity of the tool design and become parts of their
                own (3D, drawings, BOM, STEP, release pack). The moulding faces stay exactly the same
    cost        BOM rows with the variables ins_*, 0 until the inserts are used; existing rates only
    repair      cost of a new core / cavity insert against the cost of one new separate insert, from the same tool cost

The inserts in use are the tool input `inserts` of the part: the tool cost, the part cost and their traces see it like the others."""

from __future__ import annotations

import copy
import math

from . import mould_db

MOULDS = ("plastic", "die_casting")
CASTS = ("eps", "blow", "foundry")                          # Step 4: aluminium EPS / blow moulds and foundry patterns, cast_inserts.py
BLOCKS = MOULDS + CASTS                                     # pins that stand on a block: found and cut out here
TYPES = BLOCKS + ("sheet_metal", "forging", "fin")          # press dies: die_buttons.py, forging dies: forging_inserts.py, fin dies: fin_buttons.py
EX = "EXAMPLE - replace with your mould-shop practice"
HALVES = {"core": ("Core insert",), "cavity": ("Cavity insert",)}

STEEL = "H13 (1.2344)"          # the steel of the made inserts (its hardness: Tool materials)
RULES = (      # name, plastic, die casting, unit, description
    ("ins_small_mm", 12.0, 12.0, "mm", "Separate inserts: a pin / slot / rib of the core or cavity up to this width is made separate"),
    ("ins_tall_width_mm", 25.0, 25.0, "mm", "Separate inserts: up to this width it is made separate when it is tall and thin"),
    ("ins_tall_ratio", 1.5, 1.5, "×", "Separate inserts: tall and thin = height at least this many times the width"),
    ("ins_len_max_mm", 100.0, 100.0, "mm", "Separate inserts: a longer slot or rib stays solid"),
    ("ins_min_h_mm", 2.0, 2.0, "mm", "Separate inserts: lower steps stay solid"),
    ("ins_wall_mm", 3.0, 4.0, "mm", "Separate inserts: least steel between a shank and a cooling line, pin, screw or the edge"),
    ("ins_shoulder_mm", 2.0, 2.0, "mm", "Separate inserts: the shoulder is this much wider than the shank on every side"),
    ("ins_shoulder_h_mm", 6.0, 8.0, "mm", "Separate inserts: height of the shoulder"),
    ("ins_spares", 1.0, 1.0, "pcs", "Separate inserts: spare inserts of each kind delivered with the mould"),
    ("ins_side_mpa", 5.0, 20.0, "MPa", "Separate inserts: pressure on one side of a pin when the material flows past it (bending check)"),
    ("ins_stress_mpa", 800.0, 600.0, "MPa", "Separate inserts: allowed bending stress of the hardened insert"),
    ("ins_stop_solid_h", 0.0, 0.0, "h", "Separate inserts: hours the mould stands when a solid core / cavity insert has to be made again (0 = not given yet)"),
    ("ins_stop_separate_h", 0.0, 0.0, "h", "Separate inserts: hours the mould stands when one separate insert is changed from the spare (0 = not given yet)"),
)

_B = {"category": "process", "material_code": "", "weight_rule": "0", "operations": "", "process_code": "", "hours_rule": "0",
      "amount_rule": "0", "unit_cost_rule": "0", "make": "", "std_part": "", "price_each_inr": 0}
_M = {"category": "made", "material_code": "H13 (1.2344)"}
MARK = "(separate inserts)"
BOM = (
    _M | {"element": f"Round insert, steel and grinding {MARK}", "quantity_rule": "ins_round", "weight_rule": "ins_round_cm3 * density / 1000",
          "process_code": "Grinding", "hours_rule": "2"},
    _M | {"element": f"Shaped insert, steel and wire cut {MARK}", "quantity_rule": "ins_shape", "weight_rule": "ins_shape_cm3 * density / 1000",
          "process_code": "Wire cut", "hours_rule": "3"},
    {"element": f"Insert hardening {MARK}", "quantity_rule": "min(1, ins_round + ins_shape)", "process_code": "Vacuum heat treatment (per kg)",
     "amount_rule": "(ins_round * ins_round_cm3 + ins_shape * ins_shape_cm3 + ins_spare_cm3) * steel_density_g_cm3 / 1000"},
    {"element": f"Seat for a round insert {MARK}", "quantity_rule": "ins_round", "process_code": "CNC milling", "hours_rule": "0.75"},
    {"element": f"Seat for a shaped insert {MARK}", "quantity_rule": "ins_shape", "process_code": "Wire cut", "hours_rule": "2"},
    {"element": f"Insert fitting {MARK}", "quantity_rule": "ins_round + ins_shape", "process_code": "Fitting & assembly", "hours_rule": "0.75"},
    _M | {"element": f"Spare round insert {MARK}", "quantity_rule": "ins_spare_round", "weight_rule": "ins_round_cm3 * density / 1000",
          "process_code": "Grinding", "hours_rule": "2"},
    _M | {"element": f"Spare shaped insert {MARK}", "quantity_rule": "ins_spare_shape", "weight_rule": "ins_shape_cm3 * density / 1000",
          "process_code": "Wire cut", "hours_rule": "3"},
)
SMALL = {"element": "Small insert", "category": "made", "material_code": "H13 (1.2344)", "quantity_rule": "cavities * inserts_per_cavity",
         "weight_rule": "0.4", "process_code": "Wire cut", "hours_rule": "3"}      # die casting had the box, but no cost row
VARS = {      # name: (label, unit, sample)
    "ins_round": ("Separate inserts: round inserts in the mould", "pcs", 4), "ins_round_cm3": ("Separate inserts: average steel of a round insert", "cm³", 5),
    "ins_shape": ("Separate inserts: shaped inserts in the mould", "pcs", 2), "ins_shape_cm3": ("Separate inserts: average steel of a shaped insert", "cm³", 15),
    "ins_spare_round": ("Separate inserts: spare round inserts", "pcs", 1), "ins_spare_shape": ("Separate inserts: spare shaped inserts", "pcs", 1),
    "ins_spare_cm3": ("Separate inserts: steel of all spares", "cm³", 20), "ins_spare_punch": ("Separate inserts: spare piercing punches", "pcs", 1),
}


KINDS = ("Separate inserts are worked out for injection moulds, die-casting dies, press dies, forging dies, fin dies, EPS moulds, blow moulds "
         "and foundry pattern sets.")


class InsertError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules and BOM rows that are missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    n = 0
    for name, pl, dc, unit, desc in RULES:
        for pt, v in (("plastic", pl), ("die_casting", dc)):
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": v, "text": "", "unit": unit, "description": desc, "is_example": True})
                n += 1
    from . import cast_inserts, die_buttons, fin_buttons, forging_inserts
    for pt, m in (("sheet_metal", die_buttons), ("forging", forging_inserts), ("fin", fin_buttons)):
        for name, v, unit, desc in m.RULES:
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": v, "text": "", "unit": unit, "description": desc, "is_example": True})
                n += 1
    for pt, name, v, unit, desc in cast_inserts.rule_rows():
        if (pt, name) not in have:
            d["design_rules"].append({"part_type": pt, "parameter": name, "value": v, "text": "", "unit": unit, "description": desc, "is_example": True})
            n += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    note = EX + ". 0 until 'Use separate inserts' is pressed."
    for pt, row, text in [(pt, r, note) for pt in MOULDS for r in BOM] + [("sheet_metal", r, die_buttons.EX + ". 0 until 'Use separate inserts' is pressed.")
                                                                            for r in die_buttons.BOM] + [("fin", r, fin_buttons.EX + ". 0 until 'Use separate inserts' is pressed.")
                                                                            for r in fin_buttons.BOM] + [("die_casting", SMALL, EX + ". Tool features → Small inserts per cavity.")] \
            + [(pt, r, cast_inserts.EX + ". 0 until 'Use separate inserts' is pressed.") for pt in cast_inserts.TYPES for r in cast_inserts.bom(pt)]:
        if (pt, row["element"]) not in have:
            d["bom_elements"].append(_B | {"part_type": pt, "is_example": True, "notes": text} | row)
            n += 1
    if n:
        mould_db.write(d)
    return {"added": n + sum(forging_inserts.seed().values())}


def rules(part_type: str) -> dict:
    from . import die_buttons, fin_buttons, forging_inserts
    own = {"sheet_metal": die_buttons, "forging": forging_inserts, "fin": fin_buttons}.get(part_type)
    r, names = mould_db.design_rules(part_type), [k for k, *_ in (own.RULES if own else RULES)]
    missing = [k for k in names if k not in r or r[k].get("value") in (None, "")]
    if missing:
        raise InsertError(f"Mould & die database → Design rules ({part_type}) has no {', '.join(missing)}.")
    return {k: float(r[k]["value"]) for k in names}


# ---------- find ----------

def _polys(g) -> list:
    return [q for q in (g.geoms if hasattr(g, "geoms") else [g]) if q.geom_type == "Polygon" and q.area > 0.05]


def _size(q) -> tuple:
    """(width, length) of the smallest rectangle round an outline."""
    c = list(q.minimum_rotated_rectangle.exterior.coords) if q.area > 0 else [(0, 0)] * 4
    return tuple(sorted((math.dist(c[0], c[1]), math.dist(c[1], c[2]))))


def _standing(shape, face: float, up: int, R: dict) -> list:
    """The steel that stands on the body of an insert, highest first: [{poly (its foot), shaft, top, base, w, l, h, big}].
    face = the parting plane (core) or the outside of the part (cavity); up = 1 core, -1 cavity (the steel hangs down)."""
    from .mould_design import _Slicer
    b = shape.BoundingBox()
    top = b.zmax if up > 0 else b.zmin
    H = (top - face) * up
    if H < R["ins_min_h_mm"]:
        return []
    cut = _Slicer(shape)
    step = min(max(H / 150, 0.4), 1.5)
    n = max(3, int(H / step))
    zs = [top - up * H * (k + 0.5) / n for k in range(n)]
    dz = H / n
    limit = 2 * R["ins_tall_width_mm"]
    fits = lambda q: (lambda s: s[0] <= limit and s[1] <= 2 * R["ins_len_max_mm"])(_size(q))
    live, done = [], []
    for z in zs + [None]:
        now = _polys(cut.at(z)) if z is not None else []
        nxt = [{"poly": q, "from": []} for q in now]
        for f in live:
            c = f["polys"][-1].representative_point()
            host = next((x for x in nxt if x["poly"].buffer(0.05).contains(c)), None)
            if host is None:
                host = max(nxt, key=lambda x: x["poly"].intersection(f["polys"][-1]).area, default=None)
            if host is not None:
                host["from"].append(f)
            elif z is None:
                done.append(f)
        live = []
        for x in nxt:
            q, own = x["poly"], x["from"]
            if fits(q) and len(own) <= 1:
                f = own[0] if own else {"polys": [], "top": z + up * dz / 2}
                f["polys"].append(q)
                f["base"] = z - up * dz / 2
                live.append(f)
            else:                       # joins the body (or two become one): what stood there ends here
                done += own
    out = []
    for f in done:
        ps, h = f["polys"], (f["top"] - f["base"]) * up
        if h < R["ins_min_h_mm"] or len(ps) < 3:
            continue
        areas = [p.area for p in ps]
        if areas[len(ps) // 4] < 0.5 * areas[(3 * len(ps)) // 4]:            # a dome or a cone: no straight shaft
            continue
        mid = sorted(areas)[len(areas) // 2]
        k = max(i for i, a in enumerate(areas) if a <= 1.6 * mid)            # below it: the fillet or the slope at the foot
        while k < len(ps) - 1 and areas[k + 1] <= 1.05 * areas[k]:
            k += 1
        w, l_ = _size(ps[k])
        out.append({"poly": ps[-1], "shaft": ps[k], "top": f["top"], "base": f["base"], "w": w, "l": l_, "h": h})
    return out


def posts(core, pl: float, part_type: str) -> list:
    """The feet of the thin steel standing on a core: an ejector pin keeps clear of them (and of the shank of a separate insert)."""
    R = rules(part_type)
    return [f["poly"] for f in _standing(core, pl, 1, R) if f["l"] <= R["ins_len_max_mm"] and
            (f["w"] <= R["ins_small_mm"] or (f["w"] <= R["ins_tall_width_mm"] and f["h"] >= R["ins_tall_ratio"] * f["w"]))]


def feet(block, face: float, up: int, part_type: str) -> list:
    """The feet of the thin pins standing on (up 1) or hanging from (up -1) a block, in its own coordinates: a steam vent keeps clear of
    them (cast_inserts.py). [] when the Design rules of the separate inserts are not there yet."""
    try:
        R = rules(part_type)
        return [f["poly"] for f in _standing(block, face, up, R) if f["l"] <= R["ins_len_max_mm"] and
                (f["w"] <= R["ins_small_mm"] or (f["w"] <= R["ins_tall_width_mm"] and f["h"] >= R["ins_tall_ratio"] * f["w"]))]
    except InsertError:
        return []


def clear_of(x: float, y: float, d: float, feet_: list, part_type: str) -> bool:
    """A round part Ø d at (x, y) leaves room for the shank and the shoulder of every thin pin."""
    if not feet_:
        return True
    from shapely.geometry import Point
    R = rules(part_type)
    need = d / 2 + R["ins_shoulder_mm"] + R["ins_wall_mm"] + 0.5
    return all(q.distance(Point(x, y)) >= need for q in feet_)


def clear_line(y: float, d: float, feet: list, part_type: str) -> float:
    """A cooling line along X at y, moved sideways by up to its own diameter so that it is clear of the thin pins above it; y itself
    when it is clear, or when no place is (then those pins stay solid)."""
    need = d / 2 + rules(part_type)["ins_wall_mm"] + 0.5
    span = [(q.bounds[1], q.bounds[3]) for q in feet]
    tries = [y] + [y + s * k for k in range(1, int(d) + 1) for s in (1, -1)]
    return next((t for t in tries if all(a - t >= need or t - b >= need for a, b in span)), y)


def clear_place(x: float, y: float, d: float, feet: list, part_type: str, reach: float, under):
    """The ejector place itself when it is clear of the thin pins, else the nearest clear one with a flat face over the whole pin
    (under(x, y) = height of the part there, None = no part); None when there is none within reach."""
    from shapely.geometry import Point
    R = rules(part_type)
    need = d / 2 + R["ins_shoulder_mm"] + R["ins_wall_mm"] + 0.5
    free = lambda px, py: all(q.distance(Point(px, py)) >= need for q in feet)
    if free(x, y):
        return x, y
    for k in range(1, int(reach) + 1):
        for a in range(16):
            px, py = x + k * math.cos(a * math.pi / 8), y + k * math.sin(a * math.pi / 8)
            if free(px, py):
                hs = [under(px + dx * d / 2, py + dy * d / 2) for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))]
                if None not in hs and max(hs) - min(hs) < 0.05:
                    return px, py
    return None


def _round(q) -> float | None:
    """The diameter when an outline is a circle."""
    c = q.centroid
    r = [math.dist((c.x, c.y), p) for p in q.exterior.coords]
    return 2 * max(r) if max(r) - min(r) <= max(0.06, 0.02 * max(r)) and 4 * math.pi * q.area / q.length ** 2 > 0.95 else None


def _solid(sh: dict, z0: float, z1: float, grow: float = 0.0):
    import cadquery as cq

    from .mould_design import _prism
    z0, z1 = min(z0, z1), max(z0, z1)
    if sh["d"]:
        return cq.Solid.makeCylinder(sh["d"] / 2 + grow, z1 - z0, cq.Vector(sh["x"], sh["y"], z0))
    from shapely.geometry import Polygon
    return _prism(Polygon(sh["pts"]).buffer(grow, join_style=2, mitre_limit=5), z0, z1)


def _bend(f: dict, d, R: dict) -> float:
    """Bending stress at the foot when the material pushes on one side over the whole height (MPa)."""
    b, w = (d, d) if d else (f["l"], f["w"])
    z = math.pi * d ** 3 / 32 if d else b * w ** 2 / 6
    return R["ins_side_mpa"] * b * f["h"] ** 2 / 2 / z


def _blocker(comps, probe, at, other: str = "a cooling line, a pocket or the edge of the insert") -> str:
    """What a shank would meet: the pin or screw that is there, else a cooling line, a hole or the edge."""
    for c in comps:
        if c.kind != "std":
            continue
        for q in c.locs:
            s = c.shape.translate((q[0] - at[0], q[1] - at[1], q[2] - at[2]) if not hasattr(q, "x") else q)
            b, p = s.BoundingBox(), probe.BoundingBox()
            if b.xmax < p.xmin or b.xmin > p.xmax or b.ymax < p.ymin or b.ymin > p.ymax or b.zmax < p.zmin or b.zmin > p.zmax:
                continue
            if s.intersect(probe).Volume() > 1e-3:
                return "the " + c.name[0].lower() + c.name[1:]
    return other


def _halves(des: dict, part_type: str) -> dict:
    """The parts of the tool the pins stand on: core and cavity insert of a mould, bottom and top half of a forging die, the blocks /
    halves of an EPS or blow mould and each pattern and core box of a foundry pattern set (cast_inserts.py)."""
    from . import cast_inserts, forging_inserts
    if part_type in CASTS:
        return cast_inserts.halves(des, part_type)
    return forging_inserts.halves(des) if part_type == "forging" else HALVES


def _up(half: str, part_type: str) -> int:
    if part_type in CASTS:
        from . import cast_inserts
        return cast_inserts.up(half)
    return 1 if half == "core" else -1


def _std_in(comps, probe, at) -> str:
    """The bought-out part a shank would run into although no hole is cut for it in the block (an EPS steam vent), else ""."""
    name = _blocker(comps, probe, at)
    return name if name.startswith("the ") else ""


def _material(part_type: str) -> tuple[str, str]:
    """(material, hardness) of the made inserts: the material of the round insert BOM row of this tool type (master data)."""
    t = mould_db.tables()
    code = next((r["material_code"] for r in t["bom_elements"] if r["part_type"] == part_type and r["element"].startswith("Round insert")
                 and MARK in r["element"] and r.get("material_code")), STEEL) if part_type in CASTS else STEEL
    return code, next((r["hardness"] or "" for r in t["tool_materials"] if r["code"] == code), "")


def find(des: dict, part_type: str) -> dict:
    """{"inserts": [...], "solid": [...]}: what can be separate and what stays solid, in the coordinates of one cavity."""
    from .mould_seats import STD_PIN
    R = rules(part_type)
    comps = des["components"]
    ref = next((c for c in comps if c.kind == "ref"), None)
    out = {"inserts": [], "solid": [], "cells": len(ref.locs) if ref else 0}
    if ref is None:
        return out
    at, rb = ref.locs[0], ref.shape.BoundingBox()
    for half, names in _halves(des, part_type).items():
        own = [c for c in comps if c.kind == "made" and c.name.startswith(names)]
        if not own:
            continue
        up = _up(half, part_type)
        blocks = [(c, loc) for c in own for loc in c.locs]
        cell = lambda loc: min(ref.locs, key=lambda q: math.hypot(q[0] - loc[0] - c0.x, q[1] - loc[1] - c0.y))
        c0 = own[0].shape.BoundingBox().center
        placed = [c.shape.translate(tuple(loc[i] - cell(loc)[i] for i in range(3))) for c, loc in blocks if c.locs[0] is loc]
        body = placed[0]
        bb = body.BoundingBox()
        back = bb.zmin if up > 0 else bb.zmax
        face = rb.zmin if up > 0 else rb.zmax                    # behind this level there is no moulding face
        cast = part_type in CASTS
        if cast:
            from . import cast_inserts
            if part_type == "foundry":                             # a pattern or core box: its own foot / inside roof
                face = cast_inserts.face(body, half)
        taken = []
        for f in sorted(_standing(body, face, up, R), key=lambda x: (round(x["shaft"].centroid.x, 1), round(x["shaft"].centroid.y, 1))):
            if cast and cast_inserts.pattern(half) and abs(f["base"] - face) < 0.05:
                continue                                           # it stands on the match plate: it is the pattern itself
            if cast and cast_inserts.at_edge(f["poly"], bb):
                continue                                           # the wall of the block beside the part, not a pin
            d = _round(f["shaft"])
            c = f["shaft"].centroid
            row = {"half": half, "x": round(c.x, 2), "y": round(c.y, 2), "w": round(d or f["w"], 2), "l": round(d or f["l"], 2), "h": round(f["h"], 1),
                   "round": bool(d), "visible": cast_inserts.visible(part_type, half) if cast else half == "cavity"}
            if cast:
                row["where"] = cast_inserts.label(part_type, half).capitalize()
            small = f["w"] <= R["ins_small_mm"]
            tall = f["w"] <= R["ins_tall_width_mm"] and f["h"] >= R["ins_tall_ratio"] * f["w"]
            if not (small or tall):
                out["solid"].append(row | {"why": f"Large and strong ({row['w']:g} mm wide, {row['h']:g} mm high): it stays in the solid steel."})
                continue
            if f["l"] > R["ins_len_max_mm"]:
                out["solid"].append(row | {"why": f"Longer than {R['ins_len_max_mm']:g} mm: it stays in the solid steel."})
                continue
            foot = _round(f["poly"]) if d else None
            if d and foot:
                size = next((float(s) for s in STD_PIN if s >= foot - 0.06), None) or float(math.ceil(foot))
                sh = {"d": size, "x": c.x, "y": c.y, "pts": None}
            else:
                sh = {"d": 0.0, "x": c.x, "y": c.y, "pts": [[round(px, 3), round(py, 3)] for px, py in
                      list(f["poly"].minimum_rotated_rectangle.buffer(0.02, join_style=2).exterior.coords)[:-1]]}
            sho_z = back + up * R["ins_shoulder_h_mm"]
            deep = face if (f["base"] - face) * up > 0 else f["base"]
            if (deep - back) * up < 0.1:                           # a pattern: the shank starts at its foot, behind it is the match plate
                deep = f["base"] - up * 1.0                        # (the foot of the pin is known to a slice: keep 1 mm short of it)
            probes = [_solid(sh, back, deep, R["ins_wall_mm"]), _solid(sh, back, f["base"] - up * 0.3), _solid(sh, back, sho_z, R["ins_shoulder_mm"] + R["ins_wall_mm"])]
            why = ""
            short = lambda p: any(b.intersect(p).Volume() < p.Volume() - max(0.05, 1e-4 * p.Volume()) for b in placed)
            if cast and not cast_inserts.pattern(half) and (f["base"] - face) * up > 0 and short(probes[1]):
                # a pin on a curved face (the side of a bottle): the moulding face round its foot falls away, so the shank goes up to
                # the lowest moulding face only; the insert then carries the bit of curved face round its foot (a parting line only)
                probes[1] = _solid(sh, back, face - up * 0.3)
            for p in probes:
                if short(p):
                    why = f"No room for the shank: {_blocker(comps, p, at, cast_inserts.other(part_type, half)) if cast else _blocker(comps, p, at)} is in the way or nearer than {R['ins_wall_mm']:g} mm."
                    break
                hit = _std_in(comps, p, at) if cast else ""
                if hit:
                    why = f"No room for the shank: {hit} is in the way or nearer than {R['ins_wall_mm']:g} mm."
                    break
            if not why:
                near = next((t for t in taken if probes[2].intersect(t["probe"]).Volume() > 1e-3 or probes[0].intersect(t["shank"]).Volume() > 1e-3), None)
                if near:
                    why = f"Too near insert {near['id']}: there is no steel for two shoulders."
            if why:
                out["solid"].append(row | {"why": why + " It stays in the solid steel."})
                continue
            stress = _bend(f, d, R)
            ids = out.setdefault("_n", {})
            pre = cast_inserts.prefix(half) if cast else "K" if half == "core" else "C"
            ids[pre] = ids.get(pre, 0) + 1
            row |= {"id": f"{pre}{ids[pre]}", "shank": sh, "shank_text": f"Ø{sh['d']:g}" if sh["d"] else "%.1f × %.1f mm" % _size(f["poly"]),
                    "back": back, "shoulder_z": sho_z, "tip": f["top"], "why": "Small" if small else "Tall and thin",
                    "stress_mpa": round(stress) if R["ins_side_mpa"] else None,
                    "weak": stress > R["ins_stress_mpa"], "std": bool(sh["d"]) and sh["d"] in STD_PIN}
            taken.append({"id": row["id"], "probe": probes[2], "shank": _solid(sh, back, f["base"] - up * 0.3)})
            body_ = _cut_out(body, row, up, R)
            if body_ is None:
                taken.pop()
                ids[pre] -= 1
                out["solid"].append({k: row[k] for k in ("half", "x", "y", "w", "l", "h", "round", "visible", "where") if k in row}
                                    | {"why": "Its shape could not be cut out as one piece. It stays in the solid steel."})
                continue
            row["cm3"] = round(body_[0].Volume() / 1000, 3)
            out["inserts"].append(row)
    out.pop("_n", None)
    if part_type in CASTS:                                      # aluminium blocks and patterns, not steel
        for r in out["solid"]:
            r["why"] = r["why"].replace("in the solid steel", "solid").replace("no steel for", "no metal for")
    _kinds(out["inserts"])
    return out


def _cut_out(body, row: dict, up: int, R: dict):
    """(insert, body without it) or None. The insert keeps the moulding face of the body: only a parting is added."""
    import cadquery as cq
    sh = row["shank"]
    pin = body.intersect(_solid(sh, row["back"], row["tip"] + up * 1.0))
    keep = cq.Vector(sh["x"], sh["y"], row["back"] + up * R["ins_shoulder_h_mm"] / 2)
    pin = next((s for s in pin.Solids() if s.isInside(keep, 1e-3)), None)
    if pin is None:
        return None
    pin = pin.fuse(body.intersect(_solid(sh, row["back"], row["shoulder_z"], R["ins_shoulder_mm"]))).clean()
    b = pin.BoundingBox()
    if len(pin.Solids()) != 1 or (row["tip"] - (b.zmax if up > 0 else b.zmin)) * up > 1.0:
        return None
    rest = body.cut(pin)
    main = max(rest.Solids(), key=lambda s: s.Volume(), default=None)
    if main is None or abs(rest.Volume() - main.Volume()) > 1e-3:              # a loose piece would be left behind
        return None
    return pin.Solids()[0], main


def _kinds(rows: list) -> None:
    """Inserts of one half with the same size and steel are one kind (one drawing, one spare)."""
    seen = {}
    for r in rows:
        key = (r["half"], r["round"], round(r["w"], 1), round(r["l"], 1), round(r["h"], 1), r["shank_text"], round(r["cm3"], 2))
        r["kind"] = seen.setdefault(key, r["id"])


def counts(found: dict, part_type: str) -> dict:
    """The BOM variables of the inserts found."""
    R, cells = rules(part_type), max(1, found.get("cells") or 1)
    v = dict.fromkeys(VARS, 0.0)
    for name, is_round in (("round", True), ("shape", False)):
        rows = [r for r in found["inserts"] if bool(r["shank"]["d"]) == is_round]
        kinds = {r["kind"]: r for r in rows}
        v[f"ins_{name}"] = float(len(rows) * cells)
        v[f"ins_{name}_cm3"] = round(sum(r["cm3"] for r in rows) / len(rows), 3) if rows else 0.0
        v[f"ins_spare_{name}"] = float(len(kinds) * R["ins_spares"])
        v["ins_spare_cm3"] = round(v["ins_spare_cm3"] + sum(r["cm3"] for r in kinds.values()) * R["ins_spares"], 3)
    return v


# ---------- design ----------

def split(des: dict, found: dict, part_type: str) -> dict:
    """The design with the inserts as parts of their own."""
    from .tool_design import Comp
    R = rules(part_type)
    comps = [copy.copy(c) for c in des["components"]]
    ref = next(c for c in comps if c.kind == "ref")
    made: dict = {}
    forged, cast = part_type == "forging", part_type in CASTS
    metal, hard = _material(part_type)
    if cast:
        from . import cast_inserts
    for half, names in _halves(des, part_type).items():
        rows = [r for r in found["inserts"] if r["half"] == half]
        up = _up(half, part_type)
        body_word = f"{'bottom' if half == 'core' else 'top'} die" if forged else cast_inserts.label(part_type, half) if cast else f"{half} insert"
        for c in [c for c in comps if rows and c.kind == "made" and c.name.startswith(names)]:
            b = c.shape.BoundingBox().center
            cells = [min(ref.locs, key=lambda q: math.hypot(q[0] - loc[0] - b.x, q[1] - loc[1] - b.y)) for loc in c.locs]
            off = tuple(c.locs[0][i] - cells[0][i] for i in range(3))
            body = c.shape.translate(off)
            for r in rows:
                got = _cut_out(body, r, up, R)
                if got is None:
                    raise InsertError(f"Insert {r['id']} could not be cut out of the {c.name.lower()}.")
                pin, body = got
                pb = pin.BoundingBox()
                org = (pb.xmin, pb.ymin, pb.zmin)
                locs = [(q[0] + org[0], q[1] + org[1], q[2] + org[2]) for q in cells]
                first = made.get(r["kind"])
                if first is not None and abs(first.shape.Volume() - pin.Volume()) < 0.01 * pin.Volume():
                    first.locs += locs
                    continue
                made[r["kind"]] = Comp(
                    f"Separate insert {r['kind']} ({body_word if forged or cast else half})", pin.translate(tuple(-v for v in org)), locs, material=metal, hardness=hard, color="hard",
                    size=(pb.xlen, pb.ylen, pb.zlen), drawing="solid",
                    notes=[f"Shank {r['shank_text']}, held by its shoulder from the back of the {body_word}; to change it take the {body_word} off its holder" if forged else
                           f"Shank {r['shank_text']}, held by its shoulder from the back of the {body_word}; {cast_inserts.change(part_type, half)}" if cast else
                           f"Shank {r['shank_text']}, held by its shoulder from the back of the {half} insert; to change it take the {half} insert out",
                           f"Shank fit H7/g6, tip flush as the 3D model, {metal} as the {body_word}, not hardened. Drawn without clearance" if cast else
                           "Shank fit H7/g6, tip flush as the 3D model, hardened. Drawn without clearance",
                           "One flat on the shoulder against turning" if r["shank"]["d"] and not r["round"] else "Round: it may turn" if r["round"] else "Its shape keeps it from turning"]
                          + ([f"Standard pin size {r['shank_text']}"] if r["std"] else [])
                          + (["Visible side of the part: the parting line round this insert can be seen; the customer must approve it"] if r["visible"] else []))
            c.shape = body.translate(tuple(-v for v in off))
            c.notes = list(c.notes or []) + [f"{len(rows)} separate insert(s): shank seat H7, shoulder seat from the back"]
    order = [c for c in comps if c.kind == "made"] + list(made.values()) + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    return des | {"components": order, "notes": list(des.get("notes") or []) + [f"Separate inserts in use: {len(found['inserts'])}{'' if forged else ' per cavity'}, held by a shoulder from the back."]}


def design(des: dict, d: dict, part_type: str) -> dict:
    """The mould design with what can be separate (des["inserts"]); cut out only when "Use separate inserts" was pressed."""
    if part_type not in BLOCKS:
        return des
    try:
        found = find(des, part_type)
        out = des | {"inserts": found}
        return split(out, found, part_type) if applied(d) and found["inserts"] else out
    except Exception as exc:  # noqa: BLE001 - the mould design itself must not fail for this; the page and the notes say it
        return des | {"inserts": {"inserts": [], "solid": [], "cells": 0, "error": str(exc) or exc.__class__.__name__},
                      "notes": list(des.get("notes") or []) + [f"Designer review needed: the separate inserts could not be worked out ({exc})."]}


# ---------- use, cost ----------

def part_sig(d: dict) -> str:
    from . import cooling_design
    sig = cooling_design.part_sig(d)
    if d.get("process") == "fin_press":              # the holes of a fin die come from the typed fin inputs too
        import hashlib
        import json
        typed = {k: v for k, v in (d.get("fin_inputs") or {}).items() if k in ("hole_d_mm", "hole_pitch_mm", "row_pitch_mm", "die_rows", "progressions", "pattern", "staggered", "read")}
        sig = hashlib.sha1((sig + json.dumps(typed, sort_keys=True, default=str)).encode()).hexdigest()[:16]
    return sig


def applied(d: dict) -> dict:
    """The separate inserts in use, else {}: {vars, sig, by, at}. Another 3D revision, material or number of cavities: not used any more."""
    a = (d.get("tool_inputs") or {}).get("inserts") or {}
    return a if a and a.get("sig") == part_sig(d) else {}


def validate(v) -> dict:
    if not v:
        return {}
    if not isinstance(v, dict):
        raise InsertError("The separate inserts are not readable.")
    out = {"sig": str(v.get("sig") or "")[:40], "by": str(v.get("by") or "")[:100], "at": str(v.get("at") or "")[:40], "vars": _numbers(v.get("vars"))}
    if v.get("dies"):                               # press dies: the same numbers die by die
        if not isinstance(v["dies"], dict) or len(v["dies"]) > 50:
            raise InsertError("The separate inserts are not readable.")
        out["dies"] = {str(k)[:80]: _numbers(x) for k, x in v["dies"].items()}
    return out


def _numbers(v) -> dict:
    out = {}
    for k in VARS:
        try:
            x = float((v or {}).get(k) or 0)
        except (TypeError, ValueError, AttributeError):
            raise InsertError(f"{VARS[k][0]}: not a number.") from None
        if not 0 <= x <= 1e6:
            raise InsertError(f"{VARS[k][0]}: out of range.")
        out[k] = x
    return out


def _part(part_id: int) -> tuple[dict, str]:
    from . import register, register_setup
    d = register.part_detail(part_id, with_rm=False)
    return d, (register_setup.processes().get(d["process"]) or {}).get("part_type") or ""


def _design(part_id: int) -> dict:
    from . import register
    return next(x for _, x in register.tool_designs(part_id)[2] if x.get("key") in ("mould", "pattern"))       # pattern: foundry


def _found(part_id: int, pt: str) -> dict:
    """The inserts of the kept design; a design kept from before this function is searched now (once per state of the part)."""
    from . import die_buttons, register
    if pt == "fin":
        from . import fin_buttons
        return fin_buttons.find(part_id)
    if pt == "forging":
        from . import forging_inserts
        dies = register.tool_designs(part_id)[2]
        return forging_inserts.merged(dies) if all(des.get("inserts") for _, des in dies) else register._kept_live("inserts", part_id, (), lambda: forging_inserts.merged(dies))
    if pt == "sheet_metal":
        dies = register.tool_designs(part_id)[2]
        if all(des.get("inserts") for _, des in dies):
            return die_buttons.merged(dies)
        t = _thickness(part_id)
        return register._kept_live("inserts", part_id, (), lambda: die_buttons.merged([(k, des | {"inserts": die_buttons.find(des, t, rules(pt))}) for k, des in dies]))
    des = _design(part_id)
    return des["inserts"] if des.get("inserts") else register._kept_live("inserts", part_id, (), lambda: find(des, pt))


def _thickness(part_id: int) -> float:
    from . import register
    return float(register._sheet_context(part_id)[4]["features"]["t"])


def _value(found: dict, pt: str) -> dict:
    """What "Use separate inserts" stores: {"vars"}, for press dies also {"dies"}."""
    from . import die_buttons, fin_buttons, forging_inserts
    if pt == "sheet_metal":
        return die_buttons.counts(found, rules(pt))
    return forging_inserts.counts(found) if pt == "forging" else {"vars": fin_buttons.counts(found) if pt == "fin" else counts(found, pt)}


def _money(part_id: int, d: dict, value: dict, pt: str) -> dict:
    """Mould cost, part cost and the cost of one repair, solid against separate: the software's own calculation, nothing stored."""
    from . import die_buttons, register, tool_cost
    v = value["vars"]
    ti = {k: x for k, x in (d.get("tool_inputs") or {}).items() if k != "inserts"}
    try:
        was = register._tool_compute_live(part_id, patch={"tool_inputs": ti})
        now = register._tool_compute_live(part_id, patch={"tool_inputs": ti | {"inserts": value | {"sig": part_sig(d)}}})
    except (tool_cost.ToolCostError, register.ToolNotApplicable, register.RegisterError) as exc:
        return {"note": f"The mould cost could not be worked out: {exc}"}
    fx = now["value_inr"] / now["value"] if now["value"] else 1.0
    if pt == "forging":
        from . import forging_inserts
        out = {"note": "", "tool_now_inr": was["value_inr"], "tool_new_inr": now["value_inr"], "tool_add_inr": now["value_inr"] - was["value_inr"]} | forging_inserts.money(now)
        return out | _part_money(part_id, d, was, now, out["note"])
    lines = [{"element": x["element"], "qty": x["quantity"], "inr": x["total"] * fx, "is_example": x["is_example"], "die": x.get("die") or "", "die_key": x.get("die_key") or ""} for x in now["lines"]]
    new = [x for x in lines if MARK in x["element"] and x["qty"]]
    cav = max(1.0, float(now["nodes"]["cavities"]["value"]) if "cavities" in now["nodes"] else float((d.get("tool_inputs") or {}).get("cavities") or 1))
    steel = [x["inr"] for x in lines if x["element"].startswith(("Core insert (", "Ejector die insert"))]
    work = [x["inr"] for x in lines if x["element"].startswith("Insert ") and MARK not in x["element"] and x["element"] != "Insert pocket machining"]
    n = v["ins_round"] + v["ins_shape"]
    one = sum(x["inr"] for x in new if x["element"].startswith(("Round", "Shaped", "Insert fitting")))
    hard = sum(x["inr"] for x in new if x["element"].startswith("Insert hardening"))      # hardened alone: the whole charge again
    out = {"note": "", "tool_now_inr": was["value_inr"], "tool_new_inr": now["value_inr"], "tool_add_inr": now["value_inr"] - was["value_inr"], "lines": new,
           "repair_solid_inr": sum(steel) / cav + sum(work) / (2 * cav), "repair_separate_inr": one / n + hard if n else None}
    if pt in CASTS:                                       # one aluminium block, mould half or pattern / core box with its machining
        from . import cast_inserts
        out["repair_solid_inr"] = cast_inserts.repair_solid(lines, pt)
    if pt == "sheet_metal":
        out |= die_buttons.repair(lines, value["dies"])
    if pt == "fin":
        from . import fin_buttons
        return out | fin_buttons.money(part_id, was, now, lines)
    return out | _part_money(part_id, d, was, now, "")


def _part_money(part_id: int, d: dict, was: dict, now: dict, note: str) -> dict:
    """The part cost with the solid and with the separate steel."""
    from . import formula, piece_cost, register
    out = {"note": note}
    try:
        p = piece_cost.run(part_id)
        env0 = {x["variable"]: p["nodes"][x["node"]]["value"] for x in p["inputs"]}
        base = now["value_inr"] if applied(d) else was["value_inr"]

        def cost(tool):
            env = env0 | {k: env0[k] * tool / base for k in ("tool_cost", "tool_capex") if k in env0}
            for r in p["steps"]:
                env[r["name"]] = formula.evaluate(p["nodes"][r["node"]]["formula"], env)
            return env[next(r["name"] for r in p["steps"] if r["is_result"])] * (p["value_inr"] / p["value"] if p["value"] else 1.0)
        out |= {"part_now_inr": cost(was["value_inr"]), "part_new_inr": cost(now["value_inr"])}
    except (piece_cost.PieceError, register.RegisterError, ZeroDivisionError, KeyError) as exc:
        out["note"] = f"The part cost could not be worked out: {exc}"
    return out


def state(part_id: int) -> dict:
    """What the page shows. Without a finished tool design nothing is worked out here (ready = false)."""
    from . import register
    d, pt = _part(part_id)
    if pt not in TYPES:
        return {"applies": False}
    a = applied(d)
    typed = (d.get("tool_inputs") or {}).get("inserts") or {}
    out = {"applies": True, "ready": False, "used": bool(a), "used_old": bool(typed) and not a, "by": typed.get("by"), "at": typed.get("at"),
           "word": "mould" if pt == "plastic" else "die", "press": pt == "sheet_metal", "type": pt}
    if pt in CASTS:
        from . import cast_inserts
        out |= cast_inserts.words(pt)
    if pt != "fin" and not register.tool_design_kept(part_id):         # the fin die is worked out from its numbers at once
        return out
    found, R = _found(part_id, pt), rules(pt)
    value = _value(found, pt)
    v = value["vars"]
    drop = ("shank", "back", "shoulder_z", "tip")
    return out | {"ready": True, "error": found.get("error") or "", "inserts": [{k: x for k, x in r.items() if k not in drop} for r in found["inserts"]],
                  "solid": found["solid"], "cells": found["cells"], "changed": bool(a) and (a["vars"] != v or (a.get("dies") or {}) != (value.get("dies") or {})), "money": _money(part_id, d, value, pt) if found["inserts"] else None,
                  "spares": v["ins_spare_round"] + v["ins_spare_shape"], "spare_punches": v["ins_spare_punch"], "stop_solid_h": R["ins_stop_solid_h"] or None, "stop_separate_h": R["ins_stop_separate_h"] or None,
                  "limits": {k: R.get(k) for k in ("ins_small_mm", "ins_tall_width_mm", "ins_tall_ratio", "ins_len_max_mm")}, "bending_given": bool(R.get("ins_side_mpa"))}


def use(part_id: int, on: bool = True) -> dict:
    """'Use separate inserts' / take them out again: new cost versions, the old ones stay."""
    from datetime import datetime

    from . import register
    d, pt = _part(part_id)
    if pt not in TYPES:
        raise InsertError(KINDS)
    ti = {k: x for k, x in (d.get("tool_inputs") or {}).items() if k != "inserts"}
    if on:
        if pt != "fin" and not register.tool_design_kept(part_id):
            raise InsertError("Make the tool design first.")
        found = _found(part_id, pt)
        if not found["inserts"]:
            raise InsertError("No die opening of this part can get its own button." if pt in ("sheet_metal", "fin") else "No pin, slot or rib of this part can be made separate.")
        value = _value(found, pt) | {"sig": part_sig(d), "by": register.user(), "at": datetime.now().isoformat(timespec="minutes")}
        register.set_tool_inputs(part_id, ti | {"inserts": value}, None, "separate inserts used")
    else:
        register.set_tool_inputs(part_id, ti | {"inserts": {}}, None, "separate inserts taken out")
    return state(part_id)


def view_html(part_id: int) -> str:
    """The core and cavity with the inserts in their own colour, before or after they are used."""
    from . import outputs3d
    d, pt = _part(part_id)
    if pt not in TYPES:
        raise InsertError(KINDS)
    if pt == "sheet_metal":
        from . import die_buttons, register
        R, t, keep = rules(pt), _thickness(part_id), []
        for _, des in register.tool_designs(part_id)[2]:
            if not any(c.name.startswith("Separate insert") for c in des["components"]):
                des = die_buttons.split(des, des.get("inserts") or die_buttons.find(des, t, R), R)
            if any(c.name.startswith("Separate insert") for c in des["components"]) and not keep:     # one die at a time: they stand at the same place
                keep = [c for c in des["components"] if c.name.startswith("Separate insert") or die_buttons._has_openings(c) or c.name.startswith("Die plate")]
        return _coloured(d, keep)
    if pt == "fin":
        from . import fin_buttons
        return _coloured(d, fin_buttons.view(part_id))
    if pt == "forging":
        from . import forging_inserts, register
        for _, des in register.tool_designs(part_id)[2]:               # one die at a time: they stand at the same place
            found = des.get("inserts") or forging_inserts.find(des)
            if found["inserts"]:
                if not any(c.name.startswith("Separate insert") for c in des["components"]):
                    des = split(des, found, pt)
                names = tuple(n for v in forging_inserts.halves(des).values() for n in v)
                return _coloured(d, [c for c in des["components"] if c.kind == "ref" or c.name.startswith(("Separate insert",) + names)])
        return _coloured(d, [])
    des, found = _design(part_id), _found(part_id, pt)
    if not any(c.name.startswith("Separate insert") for c in des["components"]) and found["inserts"]:
        des = split(des, found, pt)
    names = tuple(n for v in _halves(des, pt).values() for n in v)
    keep = [c for c in des["components"] if (c.kind == "ref" and pt != "foundry") or c.name.startswith(("Separate insert",) + names)]     # a pattern is the casting
    return _coloured(d, keep)


def _coloured(d: dict, keep: list) -> str:
    from . import outputs3d
    data = outputs3d.viewer_data(d, {"name": "Separate inserts", "components": keep, "motion": None}, d.get("rev") or "")
    for p, c in zip(data["parts"], keep):
        if c.name.startswith("Separate insert"):
            p["rgb"] = [0.96, 0.65, 0.10]
    return outputs3d.viewer_html(data)
