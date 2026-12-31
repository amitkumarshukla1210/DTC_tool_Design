"""Seats and screws of a mould (tooling-head audit, 25 Dec 2026).

Found on the 3D of every mould type: plates and inserts were solid steel where a standard part goes through them (shot sleeve,
ejector pins in the core insert, steam vents, blow pin), the inserts and the ejector half were held by no screw, a corner screw
could run into the guide pillar, and a blow mould kept steel inside the bottle. Root cause: each feature cut its own hole in some
plates only, and nothing looked at the finished mould. Now one rule closes the design: every round standard part gets its hole in
every plate and insert it passes, and every insert and plate of the moving half is screwed. The holes are in the 3D, so STEP, FEA,
drawings and hole tables have them."""

from __future__ import annotations

import math

import cadquery as cq

from . import geometry
from .tool_design import Comp

# standard part (start of the name): (clearance on Ø, text of the hole)
SEATS = {"Ejector pin": (0.0, "H7 ejector pin hole"), "Return pin": (1.0, "return pin clearance"), "Sprue bush": (0.0, "H7 sprue bush seat"), "Shot sleeve": (0.0, "H7 shot sleeve seat"), "Steam vent": (0.0, "H7 steam vent seat"),
         "Blow pin": (1.0, "blow nozzle clearance"), "Cooling plug": (0.0, "plug thread"), "Flask pin": (0.5, "flask pin hole"),
         "O-ring": (0.0, "O-ring seat")}
STD_M = (5, 6, 8, 10, 12, 16, 20, 24, 30, 36, 42, 48)
STD_PIN = (3, 4, 5, 6, 8, 10, 12, 14, 16, 20, 25, 32)
RULES = {        # parameter: (value, unit, text)
    "screw_slender": (25, "", "Longest grip of a screw ÷ its diameter: a longer screw takes the next size"),
    "ejector_pin_slender": (80, "", "Longest ejector pin ÷ its diameter (against buckling): a longer pin takes the next size"),
}
MOULDS = ("plastic", "die_casting", "eps", "blow")


def seed() -> int:
    """Add the Design rules that are missing (existing rows are never changed)."""
    from . import mould_db
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    new = [{"part_type": pt, "parameter": n, "value": v, "text": "", "unit": u, "is_example": True, "description": f"{t} (EXAMPLE)"}
           for pt in MOULDS for n, (v, u, t) in RULES.items() if (pt, n) not in have]
    if new:
        d["design_rules"] += new
        mould_db.write(d)
    return len(new)


def size_for(d: float, length: float, ratio: float, sizes=STD_M) -> float:
    """The diameter d, or the next standard one when `length` is more than `ratio` times longer."""
    need = length / ratio
    return d if d >= need else float(next((x for x in sizes if x >= need), sizes[-1]))


def box_of(shape) -> tuple:
    """The bounding box of a solid, worked out once per solid: a drawn free-form face takes 0.1 s, it was asked hundreds of times."""
    got = getattr(shape, "_dtc_box", None)
    if got is None:
        b = shape.BoundingBox()
        got = shape._dtc_box = (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)
    return got


def moved(shape, x: float, y: float, z: float):
    """The solid moved, its box moved with it."""
    b, out = box_of(shape), shape.translate(cq.Vector(x, y, z))
    out._dtc_box = (b[0] + x, b[1] + y, b[2] + z, b[3] + x, b[4] + y, b[5] + z)
    return out


def _bb(c, q):
    b = box_of(c.shape)
    return (b[0] + q[0], b[1] + q[1], b[2] + q[2], b[3] + q[0], b[4] + q[1], b[5] + q[2])


def _touch(a, b) -> bool:
    return all(a[k] < b[k + 3] - 1e-6 and b[k] < a[k + 3] - 1e-6 for k in range(3))


def _cyl(x, y, z0, z1, d):
    return cq.Solid.makeCylinder(d / 2, z1 - z0, cq.Vector(x, y, z0))


def bore(c, q, x, y, d, z0, z1, kind, label, cb=None) -> None:
    """A vertical hole Ø d from z0 to z1 (mould coordinates) in one part, with its line in the hole table of a plate.
    cb = (Ø, height, True = head on top)."""
    t = [_cyl(x, y, z0, z1, d)]
    if cb:
        t.append(_cyl(x, y, z1 - cb[1], z1 + 0.01, cb[0]) if cb[2] else _cyl(x, y, z0 - 0.01, z0 + cb[1], cb[0]))
    c.shape = c.shape.cut(*[s.translate(cq.Vector(-q[0], -q[1], -q[2])) for s in t])
    b = _bb(c, q)
    lo, hi = max(z0, b[2]), min(z1, b[5])
    if c.drawing == "plate" and hi > lo:
        thru = lo <= b[2] + 0.05 and hi >= b[5] - 0.05
        c.holes = list(c.holes or []) + [{"x": round(x - b[0], 3), "y": round(y - b[1], 3), "d": round(d, 3), "kind": kind,
                                          "label": label + (f", counterbore Ø{cb[0]:g} × {cb[1]:g}" + ("" if cb[2] else " from below") if cb else ""),
                                          "depth": None if thru else round(hi - lo, 2), "top": hi >= b[5] - 0.05, "cb_d": cb[0] if cb else None, "cb_h": cb[1] if cb else None}]


def _free(comps, x, y, d, z0, z1, own=(), rim: float = 2.0) -> bool:
    return _solid(comps, _cyl(x, y, z0, z1, d + 2 * rim), own)


def _solid(comps, s, own) -> bool:
    """Only solid steel of the parts `own` stands there: no hole, channel or other part."""
    b = s.BoundingBox()
    box = (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)
    inside = 0.0
    for c in comps:
        if c.kind == "ref":
            continue
        for q in c.locs:
            if _touch(_bb(c, q), box):
                v = c.shape.translate(cq.Vector(*q)).intersect(s).Volume()
                if any(c is o for o in own):
                    inside += v
                elif v > 0.5:
                    return False
    return inside > s.Volume() * 0.999


def seats(comps: list) -> None:
    """The hole of every round standard part in every plate and insert it passes."""
    made = [c for c in comps if c.kind == "made"]
    for p in [c for c in comps if c.kind == "std" and c.name.startswith(tuple(SEATS))]:
        clear, text = next(v for k, v in SEATS.items() if p.name.startswith(k))
        hull = p.shape
        if p.name.startswith("Shot sleeve"):                       # the sleeve is a tube: its seat is its outside
            b = p.shape.BoundingBox()
            hull = _cyl(b.center.x, b.center.y, b.zmin, b.zmax, b.xlen)
        if p.name.startswith("O-ring"):                            # a flat round seat for the ring and its groove
            b = p.shape.BoundingBox()
            size = [b.xlen, b.ylen, b.zlen]
            k = size.index(min(size))
            at0 = cq.Vector(*[lo if i == k else (lo + hi) / 2 for i, (lo, hi) in enumerate(((b.xmin, b.xmax), (b.ymin, b.ymax), (b.zmin, b.zmax)))])
            hull = cq.Solid.makeCylinder(max(size) / 2, size[k], at0, cq.Vector(*[1 if i == k else 0 for i in range(3)]))
        upright = not p.name.startswith(("Blow pin", "Cooling plug", "O-ring", "Sprue bush"))
        for q in p.locs:
            at, body = _bb(p, q), hull.translate(cq.Vector(*q))
            for c in made:
                for j, r in enumerate(c.locs):
                    cb = _bb(c, r)
                    if not _touch(cb, at) or c.shape.translate(cq.Vector(*r)).intersect(body).Volume() < 0.5:
                        continue
                    b = hull.BoundingBox()
                    d = min(b.xlen, b.ylen) if not p.name.startswith("Ejector pin") else _shank(p.shape)
                    if upright:
                        x, y = (at[0] + at[3]) / 2, (at[1] + at[4]) / 2
                        bore(c, r, x, y, d + clear, at[2] if at[2] > cb[2] + 0.01 else cb[2] - 0.01, at[5], "fit" if not clear else "thru", f"Ø{d + clear:g} {text}")
                    else:
                        c.shape = c.shape.cut(hull.translate(cq.Vector(q[0] - r[0], q[1] - r[1], q[2] - r[2])))
                    note = f"Seat of {p.name}: {text}"
                    if note not in (c.notes or []):
                        c.notes = list(c.notes or []) + [note]


def _shank(shape) -> float:
    r = [geometry.cylinder(f).Radius() for f in shape.Faces() if f.geomType() == "CYLINDER"]
    return 2 * min(r)


def _screw(d, length, up: bool):
    """Head below (up) or above; origin at the head's seat."""
    s = cq.Workplane("XY").circle(d / 2).extrude(length).union(cq.Workplane("XY").workplane(offset=-d).circle(0.75 * d).extrude(d)).val()
    return s if up else s.rotate(cq.Vector(), cq.Vector(1, 0, 0), 180)


def _by(comps, name):
    return next((c for c in comps if c.kind == "made" and c.name.startswith(name)), None)


def _join(comps, head, through, into, spots, d, up, z_head, z_face, label, want=4, rim=2.0) -> int:
    """Screws from the plate `head` (its outer face at z_head) through `through` into `into`, whose back is at z_face.
    spots: groups of places, one place per equal insert (all of a group must be free)."""
    s = 1 if up else -1
    grip = abs(z_face - z_head) - (d + 1)
    ins = _bb(into, into.locs[0])
    depth = min(1.5 * d, 0.6 * (ins[5] - ins[2]))
    if grip < 3 or depth < d * 0.8:
        return 0
    seat = z_head + s * (d + 1)
    own, locs, n = [head, *through, into], [], 0
    reach, room = sorted((z_head + s * 0.01, z_face + s * (depth + 2))), sorted((z_head + s * 0.01, seat))
    for spot in spots:
        if n >= want:
            break
        if not all(_free(comps, x, y, d + 1, *reach, own, rim) and _free(comps, x, y, 1.6 * d + 1, *room, [head]) for x, y in spot):
            continue
        for x, y in spot:
            for c in [head, *through]:
                for q in c.locs:
                    b = _bb(c, q)
                    if b[0] <= x <= b[3] and b[1] <= y <= b[4]:
                        bore(c, q, x, y, d + 1, b[2] - (0.0 if c is head and up else 0.01), b[5] + (0.0 if c is head and not up else 0.01),
                             "cbore" if c is head else "thru", f"Ø{d + 1:g} thru for M{d:g} ({label})", (1.6 * d + 1, d + 1, not up) if c is head else None)
                        break
            locs.append((x, y, seat))
        bore(into, into.locs[0], *spot[0], 0.85 * d, *sorted((z_face - s * 0.01, z_face + s * (depth + 2))), "tap", f"M{d:g} tapped ({label})")
        n += 1
    if n:
        length = grip + depth
        comps.append(Comp(f"Socket head cap screw M{d:g} × {length:.0f} ({label})", _screw(d, length, up), locs, kind="std",
                          std=f"ISO 4762 M{d:g} × {length:.0f} - 12.9", size=(1.5 * d, 1.5 * d, length + d), color="screw", drawing="none"))
    return n


def loose_blocks(comps, d: float, notes: list) -> None:
    """A plate cut into pieces by its openings (a block left standing between two flange reliefs) is not one part: each block
    of the die plate or its backing plate becomes a part of its own, held by screws from below; crumbs are not made."""
    lower = [("Backing plate (die)", "Backing block"), ("Die plate", "Die block")]
    shoe, blocks = _by(comps, "Bottom shoe"), []
    for c in [x for x in comps if x.kind == "made" and x.drawing == "plate" and len(x.locs) == 1 and len(x.shape.Solids()) > 1]:
        # the piece with the corner screws stays the plate: the one that reaches farthest out, not always the heaviest one
        parts = sorted(c.shape.Solids(), key=lambda q: (-round(q.BoundingBox().xlen * q.BoundingBox().ylen), -q.Volume()))
        c.shape = parts[0]
        name = next((b for a, b in lower if c.name == a), None)
        big = [q for q in parts[1:] if q.BoundingBox().xlen > 2 * d and q.BoundingBox().ylen > 2 * d and q.Volume() > 1000]
        if big and name is None:
            notes.append(f"Designer review needed: the openings cut the {c.name.lower()} into {1 + len(big)} pieces.")
            continue
        for q in big:
            b, at = q.BoundingBox(), c.locs[0]
            blocks.append(type(c)(name, q.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(at[0] + b.xmin, at[1] + b.ymin, at[2] + b.zmin)],
                                  material=c.material, hardness=c.hardness, color=c.color, size=(b.xlen, b.ylen, b.zlen), drawing="solid",
                                  notes=[f"Stands alone between the openings of the {c.name.lower()}: made as its own block"]))
    for n, tops in enumerate([b for b in blocks if b.name == "Die block"], start=1):
        tops.name = f"Die block {n}"
        box = _bb(tops, tops.locs[0])
        under = [b for b in blocks if b.name.startswith("Backing block") and _touch(_bb(b, b.locs[0]), [box[0], box[1], box[2] - 1, *box[3:]])]
        for b in under:
            b.name = f"Backing block {n}"
        comps += [tops, *under]
        cx, cy = (box[0] + box[3]) / 2, (box[1] + box[4]) / 2
        far = sorted(((box[0] + (box[3] - box[0]) * i / 16, box[1] + (box[4] - box[1]) * j / 8) for i in range(1, 16) for j in range(1, 8)),
                     key=lambda q: -math.hypot(q[0] - cx, q[1] - cy))
        chosen = []
        for size in (d, 0.8 * d, 0.6 * d):
            size = min((3, 4, 5, 6, 8, 10, 12, 16, 20), key=lambda v: abs(v - size))
            for q in far if shoe is not None else []:
                if len(chosen) < 2 and all(math.dist(q, w) > 2.5 * size for w in chosen) and \
                        _join(comps, shoe, under, tops, [[q]], size, True, _bb(shoe, shoe.locs[0])[2], box[2], f"die block {n}", want=1):
                    chosen.append(q)
                    if len(chosen) == 2 and comps[-1].name == comps[-2].name:
                        comps[-2].locs += comps.pop().locs
        done = len(chosen)
        if done < 2:
            notes.append(f"Designer review needed: die block {n} is held by {done} screw(s) from below: no room for two.")


def _edge_places(b, e: float, nx: int = 9) -> list:
    """Places along the four edges of a block: the corners first, then towards the middle, mirrored ones together."""
    cx, cy = (b[0] + b[3]) / 2, (b[1] + b[4]) / 2
    hx, hy, out = (b[3] - b[0]) / 2 - e, (b[4] - b[1]) / 2 - e, []
    for i in range(nx):
        f = 1 - i / (nx - 1)
        for u, v in ((hx * f, hy), (hx, hy * f)):
            for sx, sy in ((-1, -1), (1, 1), (-1, 1), (1, -1)):
                at = (round(cx + sx * u, 3), round(cy + sy * v, 3))
                if at not in out and all(math.dist(at, o) > 1 for o in out):
                    out.append(at)
    return out


INSERTS = ("Cavity insert", "Core insert", "Neck insert", "Base (push-up) insert")


def _side(comps, ins, host, d: float, label: str) -> int:
    """An insert as deep as its plate has no steel behind it: screws from the two long side faces of the plate."""
    if ins.qty != 1:
        return 0
    b, h = _bb(ins, ins.locs[0]), _bb(host, host.locs[0])
    z0, z1 = max(b[2], h[2]), min(b[5], h[5])
    want, locs, shapes, r = 2, [], [], host.locs[0]
    for s in (-1, 1):
        face, wall = (b[1], h[1]) if s < 0 else (b[4], h[4])
        t = abs(wall - face)
        grip = min(3 * d, t - d - 1)
        if grip < 3:
            return 0
        n = 0
        for f in (0.7, -0.7, 0.55, -0.55, 0.4, -0.4, 0.25, -0.25, 0.1, -0.1):
            for g in (0.5, 0.35, 0.65, 0.25, 0.75):
                x, z = (b[0] + b[3]) / 2 + f * (b[3] - b[0]) / 2, z0 + g * (z1 - z0)
                y_in, v = face - s * (1.5 * d + 2), cq.Vector(0, s, 0)
                hole = cq.Solid.makeCylinder(d / 2 + 0.5, abs(wall - y_in), cq.Vector(x, y_in, z), v)
                cb = cq.Solid.makeCylinder(0.8 * d + 0.5, t - grip, cq.Vector(x, face + s * grip, z), v)
                if any(abs(x - q[0]) < 3 * d for q in locs if q[3] == s):
                    continue
                if not _solid(comps, hole, [host, ins]) or not _solid(comps, cb, [host]):
                    continue
                tap = cq.Solid.makeCylinder(0.425 * d, 1.5 * d + 2, cq.Vector(x, y_in, z), v)
                thru = cq.Solid.makeCylinder(d / 2 + 0.5, t + 0.02, cq.Vector(x, face - s * 0.01, z), v)
                q = ins.locs[0]
                ins.shape = ins.shape.cut(tap.translate(cq.Vector(-q[0], -q[1], -q[2])))
                host.shape = host.shape.cut(thru.translate(cq.Vector(-r[0], -r[1], -r[2])), cb.translate(cq.Vector(-r[0], -r[1], -r[2])))
                locs.append((x, face + s * grip, z, s))
                n += 1
                break
            if n >= want:
                break
        if not n:
            break
    if locs:
        ins.notes = list(ins.notes or []) + [f"M{d:g} tapped in the long side faces ({label})"]
        host.notes = list(host.notes or []) + ["Side screws of the " + label + f", Ø{d + 1:g} thru, counterbore Ø{1.6 * d + 1:g} from the side: " +
                                               ", ".join(f"{'-Y' if s < 0 else '+Y'} side X {x - h[0]:.1f} Z {z - h[2]:.1f}" for x, _, z, s in locs)]
        length = 4.5 * d
        for s in (-1, 1):
            at = [(x, y, z) for x, y, z, k in locs if k == s]
            if at:
                comps.append(Comp(f"Socket head cap screw M{d:g} × {length:.0f} ({label}, {'-Y' if s < 0 else '+Y'} side)",
                                  _screw(d, length, True).rotate(cq.Vector(), cq.Vector(1, 0, 0), 90 * s), at, kind="std",
                                  std=f"ISO 4762 M{d:g} × {length:.0f} - 12.9", size=(1.5 * d, 1.5 * d, length + d), color="screw", drawing="none"))
    return len(locs)


def screws(comps: list, d: float, pl: float, notes: list, slender: float = 25) -> None:
    """Inserts and the plates of the moving half are held by screws; a place is used only where the steel is free."""
    A, B, TC, SP, BC, ER, EP, SB = (next((c for c in comps if c.kind == "made" and c.name.startswith(n)), None) for n in
                                    ("A plate", "B plate", "Top clamp plate", "Support plate", "Bottom clamp plate", "Ejector retainer plate", "Ejector plate", "Spacer block"))
    ds, loose = max(5.0, d - 2), []
    for ins in [c for c in comps if c.kind == "made" and c.name.startswith(INSERTS)]:
        b = _bb(ins, ins.locs[0])
        cav = ins.name.startswith("Cavity") or "(cavity half)" in ins.name
        host, back = (A, TC) if cav else (B, SP)
        if host is None:
            continue
        h, face = _bb(host, host.locs[0]), b[5] if cav else b[2]
        head = host if ((h[5] - face) if cav else (face - h[2])) > ds + 5 else back
        k, label, ok = _bb(head, head.locs[0]) if head else None, ins.name.lower(), 0
        if head is not None:
            z = k[5] if cav else k[2]
            m = size_for(ds, abs(z - face), slender)
            spots = [[(x + q[0] - ins.locs[0][0], y + q[1] - ins.locs[0][1]) for q in ins.locs] for x, y in _edge_places(b, m + 4)]
            ok = _join(comps, head, [host] if head is not host else [], ins, spots, m, not cav, z, face, label)
        if not ok and not _side(comps, ins, host, ds, label):
            loose.append(label)
    if BC and SB and B:
        b, bb = _bb(SB, SB.locs[0]), _bb(BC, BC.locs[0])
        y, w = abs((b[1] + b[4]) / 2), (b[4] - b[1]) / 4
        spots = [[(sx * f * (bb[3] - bb[0]) / 2, sy * (y + e))] for f in (0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2) for e in (0, w, -w) for sx, sy in ((-1, -1), (1, 1), (-1, 1), (1, -1))]
        if not _join(comps, BC, [SB] + ([SP] if SP else []), B, spots, size_for(d, _bb(B, B.locs[0])[2] - bb[2], slender), True, bb[2], _bb(B, B.locs[0])[2], "moving half"):
            loose.append("plates of the moving half")
    if ER and EP:
        e = _bb(EP, EP.locs[0])
        if not _join(comps, EP, [], ER, [[p] for p in _edge_places(e, 10)], 5.0, True, e[2], e[5], "ejector plates"):
            loose.append("ejector plates")
    for side, up in (("cavity side", False), ("core side", True)):               # EPS steam chamber: back plate and frame bolted to the mould plate
        back, frame = (_by(comps, f"Steam chamber {n} ({side})") for n in ("back plate", "frame"))
        host = B if up else A
        if back and frame and host:
            k, h, b = _bb(back, back.locs[0]), _bb(host, host.locs[0]), _bb(frame, frame.locs[0])
            z, face = (k[2], h[2]) if up else (k[5], h[5])
            m = size_for(d, abs(z - face), slender)
            side_, area = b[3] - b[0] + b[4] - b[1], frame.shape.Volume() / (b[5] - b[2])
            ew = (2 * side_ - math.sqrt(max(4 * side_ ** 2 - 16 * area, 0))) / 16                     # the middle of the frame wall
            m = min(m, max(x for x in (5, 6, 8, 10, 12, 16) if 1.6 * x + 5 <= max(2 * ew, 13)))
            spots = [[(sx * (b[3] - ew) if ax else sx * f * (b[3] - ew), sy * f * (b[4] - ew) if ax else sy * (b[4] - ew))]
                     for f in (0.95, 0.5, 0.3) for ax in (1, 0) for sx, sy in ((-1, -1), (1, 1), (-1, 1), (1, -1))]
            if not _join(comps, back, [frame], host, spots, m, up, z, face, f"steam chamber, {side}", want=8):
                loose.append(f"steam chamber ({side})")
    if loose:
        notes.append(f"Designer review needed: no free place for the screws of the {', the '.join(dict.fromkeys(loose))}.")


def apply(comps: list, d: float, pl: float, notes: list, slender: float = 25) -> None:
    seats(comps)
    screws(comps, d, pl, notes, slender)
