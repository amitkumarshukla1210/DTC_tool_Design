"""Clamp slots of every die and mould (owner, 25 Dec 2026: "die, tool, mould should have clamp slot, manual and hydraulic clamp, to
fit in machine, otherwise I am not able to load").

At each clamping place of the lower and the upper half (centred on the machine's T-slot pitch):

    U-slot         through the clamp ledge, for a T-bolt (manual clamping)
    clamp pocket   free space over the ledge for the nut / strap (manual) or the jaw of a hydraulic clamp
    ledge          the same height on every tool of a kind, so the hydraulic clamps of the machine fit without packing

The place is cut only where plates are solid (no hole, cooling line or moving part there); otherwise the next T-slot is taken. A press die
on parallels gets clamp blocks under its shoe. Sizes: Mould & die database → Design rules, clamp_* (EXAMPLE until replaced by the
machine's T-slot drawing). The slots are in the 3D model, so STEP, STL, drawings and FEA have them."""

from __future__ import annotations

import cadquery as cq

_SRC = "Clamping: "
RULES = {        # parameter: (press dies, moulds, unit, text)
    "clamp_slot_pitch_mm": (150, 70, "mm", "T-slot / clamp hole pitch of the machine bed and slide (platens), from the centre line"),
    "clamp_slot_w_mm": (22, 18, "mm", "U-slot width (T-bolt M20 + 2 / M16 + 2)"),
    "clamp_jaw_w_mm": (80, 60, "mm", "Free width over the ledge for the clamp strap or the hydraulic clamp jaw"),
    "clamp_jaw_depth_mm": (30, 25, "mm", "Depth of the clamp ledge from the edge of the plate"),
    "clamp_jaw_h_mm": (60, 40, "mm", "Free height over the ledge for the nut / hydraulic clamp jaw"),
    "clamp_ledge_h_mm": (40, 40, "mm", "Clamp ledge height (hydraulic clamps need the same on every tool); a thinner clamp plate keeps its thickness"),
    "clamp_max_per_side": (2, 2, "", "Clamps per side of each half (a tool longer than 1000 mm gets twice as many)"),
}
TYPES = {"sheet_metal": 0, "forging": 0, "plastic": 1, "die_casting": 1, "eps": 1, "blow": 1}
NOT_CLAMPED = {"foundry": "Clamping: the flasks are held by the clamps of the moulding machine and located by the flask pins: no clamp slots."}
SOFT = ("Bottom shoe", "Top shoe", "Parallel", "Clamp block", "Top clamp plate", "Bottom clamp plate", "A plate", "B plate", "Support plate", "Spacer block",
        "Top die holder", "Bottom die holder", "Trim die holder", "Trim punch holder", "Riser")


def seed() -> int:
    """Add the clamp Design rules that are missing (existing rows are never changed)."""
    from . import mould_db
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    new = [{"part_type": pt, "parameter": n, "value": v[k], "text": "", "unit": v[2], "is_example": True,
            "description": _SRC + v[3] + " (EXAMPLE: take it from your machine's bed drawing)"}
           for pt, k in TYPES.items() for n, v in RULES.items() if (pt, n) not in have]
    if new:
        d["design_rules"] += new
        mould_db.write(d)
    return len(new)


def rules(part_type: str) -> dict:
    from . import mould_db
    k = TYPES[part_type]
    have = mould_db.design_rules(part_type)
    return {n: float(have[n]["value"]) if n in have and have[n].get("value") not in (None, "") else float(v[k]) for n, v in RULES.items()}


def _bb(c, loc):
    from .mould_seats import box_of
    b = box_of(c.shape)
    return (b[0] + loc[0], b[1] + loc[1], b[2] + loc[2], b[3] + loc[0], b[4] + loc[1], b[5] + loc[2])


def _over(a, b) -> float:
    v = 1.0
    for k in range(3):
        v *= max(0.0, min(a[k + 3], b[k + 3]) - max(a[k], b[k]))
    return v


def _solid(b):
    return cq.Solid.makeBox(b[3] - b[0], b[4] - b[1], b[5] - b[2], cq.Vector(b[0], b[1], b[2]))


def _filled(c, loc, box) -> float:
    """Share of the box, inside this plate's outside, that is steel (1 = no hole or pocket there)."""
    inside = _over(_bb(c, loc), box)
    if inside < 1e-6:
        return 1.0
    return c.shape.intersect(_solid(box).translate(cq.Vector(-loc[0], -loc[1], -loc[2]))).Volume() / inside


def _places(half_len: float, R: dict, off: float = 0.0) -> list[float]:
    """T-slots under the tool: one on its centre line (off = 0) or the centre line between two of them (off = half the pitch)."""
    room, p = half_len - R["clamp_jaw_w_mm"] / 2 - 5, R["clamp_slot_pitch_mm"]
    return [a for a in (off + k * p for k in range(-60, 61)) if abs(a) <= room]


def _side(box, axis: int, s: int, at: float, mid, depth: float, width: float, z0: float, z1: float):
    """Box at one place of side s (±1) of the axis: `at` along the edge, `depth` in from the edge."""
    edge = box[axis + 3] if s > 0 else box[axis]
    a = sorted((edge + s * 0.01, edge - s * depth))
    o = 1 - axis
    b = [0.0] * 6
    b[axis], b[axis + 3] = a
    b[o], b[o + 3] = mid[o] + at - width / 2, mid[o] + at + width / 2
    b[2], b[5] = min(z0, z1), max(z0, z1)
    return tuple(b)


def _wider(row: tuple, by: float) -> tuple:
    """The plate `by` mm larger on every side: 3D, place, sizes, holes and openings of its drawing."""
    c, q, b = row
    at = (b[0] - by, b[1] - by, b[2])
    size = (b[3] - b[0], b[4] - b[1], b[5] - b[2])
    rim = cq.Solid.makeBox(size[0] + 2 * by, size[1] + 2 * by, size[2], cq.Vector(*at)).cut(cq.Solid.makeBox(*size, cq.Vector(*b[:3])))
    c.shape = c.shape.translate(cq.Vector(*q)).fuse(rim).clean().translate(cq.Vector(-at[0], -at[1], -at[2]))
    dx, dy = q[0] - at[0], q[1] - at[1]
    c.holes = [h | {"x": round(h["x"] + dx, 3), "y": round(h["y"] + dy, 3)} for h in c.holes or []]
    c.openings = [o | {"pts": [[p[0] + dx, p[1] + dy] for p in o["pts"]]} for o in c.openings or []]
    c.locs, c.plate = [at], None
    c.size = (round(b[3] - b[0] + 2 * by, 3), round(b[4] - b[1] + 2 * by, 3), *tuple(c.size)[2:])
    return c, at, _bb(c, at)


def apply(des: dict, part_type: str) -> dict:
    """The design with its clamp slots (in place): cuts, drawing entries, notes, des['clamping'], one review row."""
    if des.get("clamping") is not None or part_type in NOT_CLAMPED:
        if part_type in NOT_CLAMPED and NOT_CLAMPED[part_type] not in des["notes"]:
            des["notes"] = list(des["notes"]) + [NOT_CLAMPED[part_type]]
        return des
    if part_type not in TYPES:
        return des
    from .tool_design import Comp
    R = rules(part_type)
    comps = des["components"]
    real = [(c, q, _bb(c, q)) for c in comps if c.kind != "ref" and not c.name.startswith("Cushion pin") for q in c.locs]
    plates = [r for r in real if r[0].kind == "made" and r[0].name.startswith(SOFT)]
    if not plates:                                          # a tool in blocks (EPS, blow): its own outer blocks are clamped
        plates = [r for r in real if r[0].kind == "made"]
    if not plates:
        return des
    z_lo, z_hi = min(r[2][2] for r in plates), max(r[2][5] for r in plates)
    halves = []
    for low in (True, False):
        z_out, up = (z_lo, 1) if low else (z_hi, -1)
        outer = [r for r in plates if abs((r[2][2] if low else r[2][5]) - z_out) < 0.05]
        par = low and outer[0][0].name.startswith("Parallel")
        host = next((r for r in plates if r[0].name.startswith("Bottom shoe")), outer[0]) if par else max(outer, key=lambda r: _over(r[2], r[2]))
        thick = outer[0][2][5] - outer[0][2][2] if par else host[2][5] - host[2][2]
        halves.append({"low": low, "z": z_out, "up": up, "host": host, "par": par, "thick": thick, "ledge": min(thick, R["clamp_ledge_h_mm"])})

    def options(h: dict, axis: int, off: float) -> list[tuple]:
        """[(place, side, jaw box, slot box, plates cut)] that are free on this axis."""
        b, z, up = h["host"][2], h["z"], h["up"]
        mid = ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2)
        out = []
        for at in _places((b[4 - axis] - b[1 - axis]) / 2, R, off):
            for s in (1, -1):
                top = min(h["ledge"] + R["clamp_jaw_h_mm"], h["thick"]) if h["par"] else h["ledge"] + R["clamp_jaw_h_mm"]
                jaw = _side(b, axis, s, at, mid, R["clamp_jaw_depth_mm"], R["clamp_jaw_w_mm"], z + up * h["ledge"], z + up * top)
                slot = _side(b, axis, s, at, mid, R["clamp_jaw_depth_mm"], R["clamp_slot_w_mm"], z, z + up * h["ledge"])
                foot = _side(b, axis, s, at, mid, R["clamp_jaw_depth_mm"], R["clamp_jaw_w_mm"], z, z + up * h["ledge"])
                cut, ok = [], True
                for c, q, bx in real:
                    if _over(bx, jaw) > 1e-3:
                        soft = any(c is p[0] for p in plates) and c.qty == 1
                        left = min(bx[4 - axis] - bx[1 - axis], bx[axis + 3] - bx[axis] - R["clamp_jaw_depth_mm"])
                        if soft and left > 5 and _filled(c, q, jaw) > 0.999:
                            cut.append(c)
                        elif not soft and c.shape.intersect(_solid(jaw).translate(cq.Vector(-q[0], -q[1], -q[2]))).Volume() < 0.5:
                            pass                                           # only its outside box reaches the place
                        else:
                            ok = False
                    if ok and _over(bx, foot) > 1e-3 and not (h["par"] and c.name.startswith("Parallel")) and _filled(c, q, foot) < 0.999:
                        ok = False
                    if not ok:
                        break
                if ok and h["par"]:                                        # the shoe over a clamp block must be solid (no slug hole)
                    under = _side(b, axis, s, at, mid, 2 * R["clamp_jaw_depth_mm"], R["clamp_jaw_w_mm"] + 20, h["host"][2][2], h["host"][2][2] + 5)
                    ok = _filled(h["host"][0], h["host"][1], under) > 0.999
                if ok:
                    out.append((at, s, jaw, slot, cut))
        return out

    def choose(h: dict, axis: int, off: float) -> list[tuple]:
        """The outermost places that are free on both sides, up to the wanted count per side."""
        o = options(h, axis, off)
        both = sorted({a for a, s, *_ in o if s > 0} & {a for a, s, *_ in o if s < 0}, key=lambda a: -abs(a))
        b = h["host"][2]
        want = int(R["clamp_max_per_side"]) * (2 if b[4 - axis] - b[1 - axis] > 1000 else 1)
        take = both[:2]
        for part in ([1 / 3] if want > 2 and take else []):                 # a long tool: one more pair at a third, spread over the length
            near = min(both, key=lambda a: abs(abs(a) - part * abs(take[0])))
            take += [a for a in both if abs(abs(a) - abs(near)) < 0.1 and a not in take]
        if len(take) == 2 and take[0] * take[1] > 0 and -take[0] not in take:       # one-sided: rather one in the middle
            take = [0.0] if 0.0 in both else take[:1]
        return [x for x in o if x[0] in take]
    # a press: both halves clamp on the same edges (the T-slots of bed and slide run the same way). A moulding machine has a grid of
    # holes in both platens, so each mould half takes the edges its cooling fittings and spacer blocks leave free.
    picks, wide = [], []

    def pick(group):
        best = None
        for off in (0.0, R["clamp_slot_pitch_mm"] / 2):
            for axis in (1, 0):                                        # 1 = front and back edge, 0 = left and right edge
                got = [choose(h, axis, off) for h in group]
                n = min(4, *(len(g) for g in got))
                if best is None or n > best[0]:
                    best = (n, axis, got, off)
        return best
    for group in ([halves] if TYPES[part_type] == 0 else [[h] for h in halves]):
        best = pick(group)
        if best[0] < 2 and TYPES[part_type] == 1 and group[0]["host"][0].name.endswith("clamp plate"):
            keep = group[0]["host"]                                    # slides on all four sides: clamp plate wider than the mould (I type base)
            group[0]["host"] = _wider(keep, R["clamp_jaw_depth_mm"])
            swap = lambda rows: [group[0]["host"] if x is keep else x for x in rows]
            real[:], plates[:] = swap(real), swap(plates)
            best = pick(group)
            wide.append(keep[0].name.lower())
        picks += [(g, best[1], best[3]) for g in best[2]]
    new, info = [], []
    for h, (places, axis, off) in zip(halves, picks):
        if h["par"]:
            for k, (at, s, jaw, slot, cut) in enumerate(places, start=1):
                b = h["host"][2]
                mid = ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2)
                bx = _side(b, axis, s, at, mid, 2 * R["clamp_jaw_depth_mm"], R["clamp_jaw_w_mm"] + 20, h["z"], h["z"] + h["thick"])
                if s > 0:
                    bx = tuple(v - (0.01 if i == axis + 3 else 0) for i, v in enumerate(bx))
                else:
                    bx = tuple(v + (0.01 if i == axis else 0) for i, v in enumerate(bx))
                sol = _solid(bx)
                for c, q, b2 in real:
                    if c.name.startswith("Parallel") and _over(b2, bx) > 1e-3:
                        sol = sol.cut(c.shape.translate(cq.Vector(*q)))
                parts = [p for p in sol.Solids() if p.Volume() > 100]
                sol = sol.cut(_solid(jaw), _solid(slot))
                if parts and sol.Volume() > 100:
                    nb = sol.BoundingBox()
                    new.append(Comp(f"Clamp block {k} (under the bottom shoe)", sol.translate(cq.Vector(-nb.xmin, -nb.ymin, -nb.zmin)), [(nb.xmin, nb.ymin, nb.zmin)],
                                    material="C45 / S50C", color="shoe", size=(nb.xlen, nb.ylen, nb.zlen), drawing="solid",
                                    notes=["Screwed to the bottom shoe from below; clamp ledge at its foot, same height as the parallels"]))
        for at, s, jaw, slot, cut in places:
            hit = {id(c): c for c in cut}
            for c, q, bx in real:
                if c.kind == "made" and any(c is p[0] for p in plates) and _over(bx, slot) > 1e-3:
                    hit[id(c)] = c
            for c in hit.values():
                q = c.locs[0]
                bx = _bb(c, q)
                move = cq.Vector(-q[0], -q[1], -q[2])
                c.shape = c.shape.cut(_solid(jaw).translate(move), _solid(slot).translate(move))
                c.plate = None
                for tool, what in ((slot, f"Clamp U-slot {R['clamp_slot_w_mm']:g} wide for a T-bolt M{R['clamp_slot_w_mm'] - 2:g}"), (jaw, "Clamp pocket (nut / strap / hydraulic jaw)")):
                    if c.drawing == "plate" and _over(bx, tool) > 1e-3:
                        x0, y0 = max(tool[0], bx[0]) - q[0], max(tool[1], bx[1]) - q[1]
                        x1, y1 = min(tool[3], bx[3]) - q[0], min(tool[4], bx[4]) - q[1]
                        za, zb = max(tool[2], bx[2]) - bx[2], min(tool[5], bx[5]) - bx[2]
                        full = zb - za > bx[5] - bx[2] - 0.05
                        pts = [[round(v, 3) for v in p] for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
                        c.openings = list(c.openings or []) + [{"pts": pts, "clamp": True, "tol": "general", "label": what + ("" if full else f", {za:.0f} to {zb:.0f} mm above the bottom face")}]
                c.notes = [x for x in (c.notes or []) if not str(x).startswith("Clamp slots")] + ["Clamp slots for manual (T-bolt) and hydraulic clamping"]
        info.append({"half": "lower" if h["low"] else "upper", "clamps": len(places), "ledge_mm": round(h["ledge"], 1),
                     "places_mm": sorted({round(p[0], 1) for p in places}), "side": "front and back" if axis == 1 else "left and right", "between_slots": bool(off)})
    if new:
        for k, c in enumerate(new, start=1):
            c.name = f"Clamp block {k} (under the bottom shoe)"
        made = [c for c in comps if c.kind == "made"] + new
        des["components"] = made + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind not in ("made", "std")]
        for i, c in enumerate(des["components"], start=1):
            c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    ok = all(i["clamps"] >= 2 for i in info)
    say = "; ".join(f"{i['half']} half {i['clamps']} on the {i['side']} edges at {', '.join(f'{p:g}' for p in i['places_mm']) or '-'} mm from the centre, "
                    f"ledge {i['ledge_mm']:g} mm" for i in info)
    des["clamping"] = {"halves": info, "slot_mm": R["clamp_slot_w_mm"], "jaw_mm": [R["clamp_jaw_w_mm"], R["clamp_jaw_depth_mm"], R["clamp_jaw_h_mm"]],
                       "pitch_mm": R["clamp_slot_pitch_mm"], "ok": ok, "is_example": True}
    des["notes"] = list(des["notes"]) + [f"Clamping (T-bolt M{R['clamp_slot_w_mm'] - 2:g} by hand, or hydraulic clamps): {say}. T-slot pitch {R['clamp_slot_pitch_mm']:g} mm "
                                         f"({'the centre line of the tool lies between two T-slots' if any(i['between_slots'] for i in info) else 'one T-slot on the centre line'}) "
                                         "is an EXAMPLE: check it with the machine's bed drawing."]
    if wide:
        des["notes"].append(f"The {' and the '.join(wide)} {'is' if len(wide) == 1 else 'are'} {R['clamp_jaw_depth_mm']:g} mm wider than the mould on every side (mould base type I): side cores "
                            "leave no room for clamps on the mould itself. Check the tie-bar distance with this size, and the price of the mould base.")
    if not ok:
        des["notes"].append("Designer review needed: no free place for two clamps on each half: use a larger die set / mould base or clamp plates.")
    if des.get("review") is not None or part_type == "sheet_metal":
        des["review"] = list(des.get("review") or []) + [{"check": "Clamp slots for the machine (manual + hydraulic)", "ok": ok, "detail": say}]
    return des


def add(designs: list, part_type: str) -> list:
    """Clamp slots in every design of the part, before its drawing data (tolerances) are worked out."""
    for _, des in designs:
        apply(des, des.get("part_type") or part_type)
    return designs


def clamp_count(des: dict) -> int:
    return sum(i["clamps"] for i in (des.get("clamping") or {}).get("halves") or [])


__all__ = ["add", "apply", "seed", "rules", "clamp_count"]
