"""How every part of a press die is held (tooling-head audit, 25 Dec 2026).

The die plate and the punch holder had their screws; the draw, trim, U-bending and cam dies, the cutting stations of a progressive
die of a drawn part, forming steels, wiping punches, stock guides and strippers had none, and nothing stopped a sprung stripper or
pad from falling out of the open die. hold(des) gives

    fixed parts      socket screws from the shoe (or from the top of a fixed stripper / nest) through everything between
    moving parts     stop bolts: the head sits in the shoe and stops the plate after its spring travel

where there is solid steel for them; a part without room is named in a 'Designer review needed' note."""

from __future__ import annotations

import copy
import math
import re

import cadquery as cq
from shapely.geometry import Point, Polygon

from .mould_seats import _bb, _by, _cyl, _join, _solid, _touch, bore
from .tool_design import Comp, Rules, _outline_at

ISO_10243 = (25, 32, 38, 44, 51, 64, 76, 89, 102, 115, 127, 139, 152, 178, 203, 254, 305)          # free lengths of die springs, mm
SIZES = (3, 4, 5, 6, 8, 10, 12, 16, 20)
LOWER = ("Draw punch", "Trim post", "Cutting die plate", "Nest (part locator)", "Cam base", "U-bending die", "Forming die steel", "Lower forming", "Die insert",
         "Die plate (cutting post")
UPPER = ("Draw die", "Trim steel", "Cutting ring", "Punch holder plate", "U-bending punch", "Cam driver", "Wiping punch", "Notching punch", "Cut-off punch",
         "Blanking punch", "Forming punch", "Bending punch")
SPRUNG_UP = ("Stripper plate (spring", "Pressure pad (station", "Pressure pad (upper", "Knock-out pad")         # hang from the upper half
SPRUNG_LOW = ("Pressure pad (ejector", "Stripper ring", "Blank holder", "Lifter rail")                          # stand on the lower half
ON_TOP = ("Stripper plate (fixed", "Nest plate", "Stock guide")                                               # screwed down on the die plate


def _spots(b, d) -> list:
    """Places in a box, the corners first, two and two opposite each other."""
    x0, y0, x1, y1 = b[0], b[1], b[3], b[4]
    nx, ny = (max(3, min(13, int((v1 - v0) / (1.2 * d)) + 1)) for v0, v1 in ((x0, x1), (y0, y1)))
    e = 1.1 * d
    xs = [x0 + e + (x1 - x0 - 2 * e) * i / (nx - 1) for i in range(nx)] if x1 - x0 > 2 * e else [(x0 + x1) / 2]
    ys = [y0 + e + (y1 - y0 - 2 * e) * i / (ny - 1) for i in range(ny)] if y1 - y0 > 2 * e else [(y0 + y1) / 2]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return sorted(((x, y) for x in xs for y in ys), key=lambda q: -math.hypot((q[0] - cx) / max(x1 - x0, 1), (q[1] - cy) / max(y1 - y0, 1)))


def _solid_spots(p, z, d, near: float = 2.0) -> list:
    """The places of _spots where the part has steel round the screw, on its section at height z."""
    q = p.locs[0]
    b = _bb(p, q)
    if min(b[3] - b[0], b[4] - b[1]) < 1.4 * d:
        return []
    ring = _outline_at(p.shape, max(min(z, b[5] - 1.5), b[2] + 0.2) - q[2] - 0.5)
    if not ring:
        return []
    room = Polygon([(x + q[0], y + q[1]) for x, y in ring]).buffer(0).buffer(-(d / 2 + near))
    out = [w for w in _spots(b, d) if room.covers(Point(w))]
    for g in getattr(room, "geoms", [room]) if len(out) < 12 and not room.is_empty else []:         # a narrow or slanting part: along its own middle
        n = max(2, min(16, int(g.exterior.length / (2 * d))))
        out += [(w.x, w.y) for w in (g.exterior.interpolate(i / n, normalized=True) for i in range(n))]
    return out


def _next(chosen, spots, gap) -> list:
    """The free places, the one farthest from the screws already there first."""
    left = [q for q in spots if all(math.dist(q, w) > gap for w in chosen)]
    return sorted(left, key=lambda q: -min((math.dist(q, w) for w in chosen), default=0)) if chosen else left


def _between(comps, p, q, z0, z1, x, y) -> list:
    """Parts with steel at (x, y) between two heights, without p; the heights of that steel are kept in _STEEL."""
    out, probe = [], _cyl(x, y, z0 + 0.05, z1 - 0.05, 1.0) if z1 - z0 > 0.2 else None
    for c in comps:
        if c is p or c.kind != "made" or len(c.locs) != 1:
            continue
        b = _bb(c, c.locs[0])
        if probe is None or c is q or not (b[0] < x < b[3] and b[1] < y < b[4]) or min(b[5], z1) - max(b[2], z0) < 1:
            continue
        got = c.shape.translate(cq.Vector(*c.locs[0])).intersect(probe)
        if got.Volume() > 0.5:                                 # also the floor under a slot or a blind seat
            g = got.BoundingBox()
            _STEEL[id(c)] = (g.zmin if g.zmin > z0 + 0.1 else max(z0, b[2]), g.zmax if g.zmax < z1 - 0.1 else min(z1, b[5]))
            out.append(c)
    return out


_STEEL: dict = {}


def _merge(comps, n0) -> None:
    """Screws of one kind and one part in one line of the parts list."""
    seen = {}
    for c in comps[n0:]:
        if c.name in seen:
            seen[c.name].locs += c.locs
        else:
            seen[c.name] = c
    comps[n0:] = list(seen.values())


def _screws(comps, head, p, d, up, want) -> int:
    n0, b, h = len(comps), _bb(p, p.locs[0]), _bb(head, head.locs[0])
    z_head, z_face = (h[2], b[2]) if up else (h[5], b[5])
    chosen = []
    thin = min(b[3] - b[0], b[4] - b[1])
    for size in dict.fromkeys(min(SIZES, key=lambda v: abs(v - f * d)) for f in (1, 0.8, 0.6, 0.4)):
        if 1.4 * size > thin:
            continue
        rim = 2.0 if thin > 1.2 * d else 1.0
        spots, tries = _solid_spots(p, z_face + (0.6 if up else -0.6), size, rim), 0
        while len(chosen) < want and tries < 60:
            left = _next(chosen, spots, 2.5 * size)
            if not left:
                break
            q = left[0]
            spots.remove(q)
            tries += 1
            mid = _between(comps, p, head, *((h[5], b[2]) if up else (b[5], h[2])), *q)
            if _join(comps, head, mid, p, [[q]], size, up, z_head, z_face, p.name[0].lower() + p.name[1:], want=1, rim=rim):
                chosen.append(q)
        if len(chosen) >= min(want, 2):
            break
    _merge(comps, n0)
    return len(chosen)


def _stop_bolts(comps, shoe, p, d, upper, travel, want=4) -> int:
    """Shoulder bolts for a moving plate; the head stops as high as it can, else on a deeper plate of the stack (punch holder)."""
    n, b = _bolts(comps, shoe, p, d, upper, travel, want, None), _bb(p, p.locs[0])
    for c in [c for c in comps if n < 1 and c.name.startswith("Punch holder" if upper else "Die plate") and len(c.locs) == 1]:
        m = _bb(c, c.locs[0])
        if m[0] <= b[0] + 1 and m[3] >= b[3] - 1:
            n = n or _bolts(comps, shoe, p, d, upper, travel, want, m[2] + 7 if upper else m[5] - 7)
    return n or (0 if upper else _keepers(comps, shoe, p, travel, want))


def _keepers(comps, shoe, p, travel, want) -> int:
    """A narrow rail that lifts more than the shoe is thick: its bolt heads would stand out under the shoe. They stop under keeper
    blocks screwed on the shoe below the rail, as high as the rail leaves room."""
    b, h = _bb(p, p.locs[0]), _bb(shoe, shoe.locs[0])
    at, n0 = [], len(comps)
    for size in (6, 5, 4):                                         # M4: shoulder Ø6
        hd, hh = 1.5 * (size + 2), 0.7 * size + 1
        seat = max(h[2] + travel + hh + 1, h[5] + 0.5)             # the head just inside the shoe when the die is closed
        z1 = min(b[2] - 1.0, seat + 12)
        wide, long = hd + 6, hd + 6 + 2 * 18
        if z1 - seat < max(5.0, 0.6 * size) or min(b[3] - b[0], b[4] - b[1]) < size + 4:
            continue
        ax, spots = 0 if b[3] - b[0] >= b[4] - b[1] else 1, _solid_spots(p, b[2] + 0.6, size)
        half = (long / 2, wide / 2) if ax == 0 else (wide / 2, long / 2)
        e = long / 2 - 8
        while len(at) < min(want, 3):
            spots = _next(at, spots, long + 5)
            if not spots:
                break
            x, y = spots.pop(0)
            if any(_touch(_bb(c, q), (x - half[0], y - half[1], h[5] + 0.05, x + half[0], y + half[1], z1)) for c in comps if c.kind != "ref" for q in c.locs):
                continue
            legs = [(x + v, y) if ax == 0 else (x, y + v) for v in (-e, 0, e)]
            if not all(_solid(comps, _cyl(*q, h[2] + 0.05, h[5] - 0.05, w), [shoe]) for q, w in zip(legs, (14, hd + 5, 14))):
                continue
            block = Comp(f"Keeper block {len(at) + 1} ({p.name[0].lower() + p.name[1:]})", cq.Workplane("XY").box(2 * half[0], 2 * half[1], z1 - h[5], centered=(True, True, False)).val(),
                         [(x, y, h[5])], kind="made", material="C45 / S50C", size=(2 * half[0], 2 * half[1], z1 - h[5]), color="plate", drawing="plate", holes=[],
                         notes=[f"The stop bolt heads of the {p.name.lower()} stop under it"])
            ends = [[legs[0]], [legs[2]]]
            comps.append(block)
            if _join(comps, shoe, [], block, ends, 6, True, h[2], h[5], block.name[0].lower() + block.name[1:], want=2, rim=1.0) == 2 \
                    and _bolts(comps, shoe, p, size / 0.8, False, travel, 1, seat, [(x, y)]):
                at.append((x, y))
            else:                                                  # no steel under it: its screws go with it
                comps[:] = [c for c in comps if c is not block and block.name[0].lower() + block.name[1:] not in c.name]
        if len(at) > 1:
            break
    _merge(comps, n0)
    return len(at)


def _bolts(comps, shoe, p, d, upper, travel, want, seat, only=None) -> int:
    """The thread is in the moving plate, the head `travel` away from its stop when the die is closed; seat = height of that stop."""
    b, h = _bb(p, p.locs[0]), _bb(shoe, shoe.locs[0])
    s = -1 if upper else 1                                       # the way from the head to the plate
    z_out, z_in, z_face = (h[5], h[2], b[5]) if upper else (h[2], h[5], b[2])
    chosen, comps_new = [], []
    for size in dict.fromkeys(min(SIZES, key=lambda v: abs(v - f * d)) for f in (0.8, 0.6, 0.5)):
        sh, hd, hh = size + 2, 1.5 * (size + 2), 0.7 * size + 1           # shoulder, head Ø, head height
        deep = travel + hh + 1                                     # counterbore: the head comes up by the travel
        if seat is not None:
            if abs(seat - z_out) < deep:
                continue
            deep = abs(seat - z_out)
        if (b[5] - b[2]) < size:
            continue
        grip = min(1.5 * size, 0.7 * (b[5] - b[2]))
        z_seat = z_out + s * deep                                  # the head stops here
        z_h = z_seat - s * travel                                  # under the head, closed die
        mids = [(q[0], q[1]) for k in _springs(comps, p) if k.size[0] / 2 >= sh + 2 for q in k.locs] if sh <= 12 else []
        spots, tries = list(only) if only else _solid_spots(p, z_face + 0.6 * s, size), 0
        spots += [] if only else [q for q in mids if q not in spots]
        while len(chosen) < want and tries < 40 + len(mids):
            left = _next(chosen, spots, 1.5 * hd)
            if len(chosen) < 2 and tries >= 12 and any(q in left for q in mids):            # through the middle of its springs
                left = [q for q in left if q in mids]
            if not left:
                break
            q = left[0]
            spots.remove(q)
            tries += 1
            x, y = q
            mid = _between(comps, p, shoe, *sorted((z_in, z_face)), x, y)
            own, floor, fits = [shoe, *mid, p], None, True
            levels = [(0, 0, h[2], 0, 0, h[5])] + [(0, 0, _STEEL[id(c)][0], 0, 0, _STEEL[id(c)][1]) for c in mid]
            for c, m in zip(own, levels):                          # the head stops on a floor of solid steel: in the shoe or in a plate under it
                lo, hi = sorted((max(m[2], min(z_out, z_seat)), min(m[5], max(z_out, z_seat))))
                if min(m[5], max(z_out, z_seat)) - max(m[2], min(z_out, z_seat)) > 0.1:              # the counterbore goes through it
                    fits = fits and _solid(comps, _cyl(x, y, lo + 0.05, hi - 0.05, hd + 5), [c])
                end = m[2] if upper else m[5]                      # plates lying on each other carry the head together
                for w in sorted(levels, key=lambda w: s * w[2]):
                    if abs((w[5] if upper else w[2]) - end) < 0.05:
                        end = w[2] if upper else w[5]
                rest = abs(z_seat - end)
                if m[2] - 0.01 <= z_seat <= m[5] + 0.01 and rest >= max(5.0, 0.6 * size):
                    floor = c
                fits = fits and _solid([c], _cyl(x, y, m[2] + 0.05, m[5] - 0.05, sh + 4), [c])
            tap = sorted((z_face, z_face + s * (grip + 1)))
            if floor is None or not fits or not _solid(comps, _cyl(x, y, *tap, size + 4), [p]):
                continue
            way = _cyl(x, y, *sorted((z_in, z_face)), sh + 2) if abs(z_in - z_face) > 0.1 else None
            if way is not None and any(_touch(_bb(c, r), _box(way)) and c.shape.translate(cq.Vector(*r)).intersect(way).Volume() > 0.5
                                       for c in comps if c.kind != "ref" and not any(c is o for o in own) for r in c.locs):
                continue
            for c, m in zip(own, levels):
                part = min(m[5], max(z_out, z_seat)) - max(m[2], min(z_out, z_seat))              # how much of the counterbore is in this part
                bore(c, c.locs[0], x, y, sh + 0.5, m[2] - 0.01, m[5] + 0.01, "cbore" if part > 0.1 else "thru",
                     f"Ø{sh + 0.5:g} for the stop bolt of the {p.name.lower()}", (hd + 1, round(part, 2), upper) if part > 0.1 else None)
            bore(p, p.locs[0], x, y, 0.85 * size, *sorted((z_face - s * 0.01, z_face + s * (grip + 1))), "tap", f"M{size:g} tapped (stop bolt)")
            chosen.append(q)
        if chosen:
            length = abs(z_face - z_h)
            body = (cq.Workplane("XY").circle(hd / 2).extrude(-hh).union(cq.Workplane("XY").circle(sh / 2).extrude(length))
                    .union(cq.Workplane("XY").workplane(offset=length).circle(0.425 * size).extrude(grip))).val()
            if upper:
                body = body.rotate(cq.Vector(), cq.Vector(1, 0, 0), 180)
            comps_new = Comp(f"Stop bolt Ø{sh:g} × {length:.0f}, M{size:g} ({p.name[0].lower() + p.name[1:]})", body, [(x, y, z_h) for x, y in chosen], kind="std",
                             std=f"Shoulder screw ISO 7379 Ø{sh:g} × {length:.0f}, M{size:g}", size=(hd, hd, hh + length + grip), color="screw", drawing="none",
                             notes=[f"Stops the {p.name.lower()} after {travel:.1f} mm of travel"])
            comps.append(comps_new)
            break
    return len(chosen)


def _flat(comps, head, into, x, y, d, label) -> bool:
    """A countersunk screw from the top of a thin plate into the plate under it (no room for a cylinder head)."""
    b, z = _bb(head, head.locs[0]), _bb(into, into.locs[0])
    H, hh = b[5] - b[2], 0.55 * d
    grip = min(1.5 * d, 0.6 * (z[5] - z[2]))
    if H < hh + 1 or abs(b[2] - z[5]) > 0.05 or not _solid(comps, _cyl(x, y, b[2] + 0.05, b[5] - 0.05, 2 * d + 2), [head]) or \
            not _solid(comps, _cyl(x, y, z[5] - grip - 2, z[5] - 0.05, d + 3), [into]):
        return False
    bore(head, head.locs[0], x, y, d + 0.5, b[2] - 0.01, b[5] + 0.01, "thru", f"Ø{d + 0.5:g} thru, countersunk Ø{2 * d + 0.4:g} × 90° for M{d:g} ({label})")
    q = head.locs[0]
    head.shape = head.shape.cut(cq.Solid.makeCone(d / 2, d + 0.2, hh + 0.05, cq.Vector(x - q[0], y - q[1], b[5] - hh - q[2])))
    bore(into, into.locs[0], x, y, 0.85 * d, z[5] - grip - 2, z[5] + 0.01, "tap", f"M{d:g} tapped ({label})")
    length = H + grip
    body = cq.Workplane("XY").circle(d / 2).extrude(length - hh / 2).union(cq.Workplane(obj=cq.Solid.makeCone(d / 2, d, hh, cq.Vector(0, 0, length - hh)))).val()
    comps.append(Comp(f"Countersunk screw M{d:g} × {length:.0f} ({label})", body, [(x, y, b[5] - length)], kind="std", std=f"ISO 10642 M{d:g} × {length:.0f} - 10.9",
                      size=(2 * d, 2 * d, length), color="screw", drawing="none"))
    return True


def _rod(comps, shoe, p, d, travel, des) -> bool:
    """A knock-out rod in the middle of the pad, up through the top shoe: the knock-out bar of the press pushes it, for a draw deeper than
    stop bolts and springs can follow. A spring in the middle gives way to it."""
    b, h, rd = _bb(p, p.locs[0]), _bb(shoe, shoe.locs[0]), 2.0 * d
    if min(b[3] - b[0], b[4] - b[1]) < rd + 6:
        rd = 1.2 * d
    ring = _outline_at(p.shape, 1.0)
    if not ring:
        return False
    c = Polygon([(x + p.locs[0][0], y + p.locs[0][1]) for x, y in ring]).buffer(0)
    at = c.centroid if c.buffer(-(rd / 2 + 2)).contains(c.centroid) else c.representative_point()
    x, y = at.x, at.y
    for s_ in [k for k in comps if k.name.startswith("Die spring")]:
        s_.locs = [q for q in s_.locs if not (math.hypot(q[0] - x, q[1] - y) < s_.size[0] / 2 + rd / 2 + 1 and q[2] > b[2])]
    comps[:] = [k for k in comps if k.locs]
    if not _solid(comps, _cyl(x, y, h[2] + 0.05, h[5] - 0.05, rd + 6), [shoe]) or c.buffer(-(rd / 2 + 1)).is_empty:
        return False
    grip = min(rd, 0.6 * (b[5] - b[2]))
    bore(shoe, shoe.locs[0], x, y, rd + 1, h[2] - 0.01, h[5] + 0.01, "thru", f"Ø{rd + 1:g} for the knock-out rod")
    bore(p, p.locs[0], x, y, 0.85 * rd, b[5] - grip - 1, b[5] + 0.01, "tap", f"M{rd:g} tapped (knock-out rod)")
    length = h[5] - b[5] + grip + travel
    comps.append(Comp(f"Knock-out rod Ø{rd:g} × {length:.0f} ({p.name[0].lower() + p.name[1:]})", cq.Workplane("XY").circle(rd / 2).extrude(length).val(),
                      [(x, y, b[5] - grip)], kind="std", std=f"Knock-out rod Ø{rd:g} × {length:.0f}, M{rd:g}, with stop collar", size=(rd, rd, length), color="std", drawing="none",
                      notes=[f"Stands {travel:.0f} mm out of the top shoe when the die is closed, in the knock-out hole of the press slide"]))
    des.setdefault("notes", []).append(f"Knock-out rod Ø{rd:g}: the press needs a knock-out bar in the slide, stroke {travel:.0f} mm or more (check it on the press).")
    return True


def _box(s):
    b = s.BoundingBox()
    return b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax


def _springs(comps, p) -> list:
    return [c for c in comps if c.name.startswith("Die spring") and any(_touch(_grow(_bb(p, p.locs[0])), _bb(c, q)) for q in c.locs)]


def _gives(spring) -> float:
    """Free length of a die spring minus its length in the closed die."""
    free = re.search(r"× ([\d.]+)", spring.name)
    return float(free.group(1)) - spring.shape.BoundingBox().zlen if free else 0.0


def _rail_springs(des, comps, low, p, travel, d: float = 16.0, seat: float = 15.0) -> None:
    """The springs under a lifter rail of the strip, in blind seats of the bottom shoe (they were only a note)."""
    b, h, at = _bb(p, p.locs[0]), _bb(low, low.locs[0]), []
    n, d = max(2, round((b[3] - b[0]) / 200)), min(d, max(8.0, round(0.7 * (b[4] - b[1]))))
    y = (b[1] + b[4]) / 2
    for i in range(n):
        x = b[0] + (b[3] - b[0]) * (i + 0.5) / n
        for x in [x + k * 0.6 * d for k in (0, -1, 1, -2, 2, -3, 3, -4, 4, -5, 5, -6, 6) if b[0] + d / 2 < x + k * 0.6 * d < b[3] - d / 2]:
            room = _cyl(x, y, h[5] + 0.05, b[2] - 0.05, d + 2)
            if _solid(comps, _cyl(x, y, h[5] - seat - 3, h[5] - 0.05, d + 4), [low]) and not any(
                    _touch(_bb(c, q), _box(room)) and c.shape.translate(cq.Vector(*q)).intersect(room).Volume() > 0.5 for c in comps if c.kind != "ref" for q in c.locs):
                bore(low, low.locs[0], x, y, d + 1, h[5] - seat, h[5] + 0.01, "blind", f"Ø{d + 1:g} seat of the rail spring")
                at.append((x, y, h[5] - seat))
                break
    if len(at) < 2:
        des.setdefault("notes", []).append(f"Designer review needed: {len(at)} spring(s) found room under the {p.name.lower()}: it needs two or more.")
    if at and travel:
        long = b[2] - h[5] + seat
        comps.append(Comp(f"Rail spring Ø{d:g}, stroke {travel:.0f} ({p.name[0].lower() + p.name[1:]})", cq.Workplane("XY").circle(d / 2).circle(d / 4).extrude(long).val(), at,
                          kind="std", std=f"{'Die spring' if travel < 0.4 * (long + travel) else 'Gas spring'} Ø{d:g}, stroke {travel:.0f} mm, closed length {long:.0f} mm",
                          size=(d, d, long), color="std", drawing="none"))


def _on_cushion(comps, low, p, d, travel, des) -> bool:
    """A pad in the lower half that must rise more than its springs give stands on pins from the die cushion of the press."""
    b, h, pin = _bb(p, p.locs[0]), _bb(low, low.locs[0]), 2.0 * d
    for s_ in _springs(comps, p):
        spots = [(q[0] + s_.shape.BoundingBox().center.x, q[1] + s_.shape.BoundingBox().center.y) for q in s_.locs]
        for c in [c for c in comps if c.kind == "made" and c is not p and len(c.locs) == 1]:
            m = _bb(c, c.locs[0])
            for x, y in spots:
                if m[0] < x < m[3] and m[1] < y < m[4] and m[5] <= b[2] + 200 and m[2] < b[2] and not c.name.startswith(UPPER):
                    bore(c, c.locs[0], x, y, pin + 1, m[2] - 0.01, min(m[5], b[2]) + 0.01, "thru", f"Ø{pin + 1:g} for the cushion pin")
        comps.remove(s_)
        length = b[2] - h[2] + travel
        comps.append(Comp(f"Cushion pin Ø{pin:g} × {length:.0f}", cq.Workplane("XY").circle(pin / 2).extrude(length).val(),
                          [(x, y, b[2] - length) for x, y in spots], kind="std", std=f"Cushion pin Ø{pin:g} × {length:.0f}", size=(pin, pin, length),
                          color="std", drawing="none", notes=[f"On the die cushion of the press, stroke {travel:.0f} mm"]))
        des.setdefault("notes", []).append(f"The {p.name.lower()} rises {travel:.0f} mm on cushion pins: the press needs a die cushion with this stroke.")
        return True
    return False


def _travel(des, p, comps) -> float:
    """How far a sprung part moves: a spring stripper past the cutting punches, a knock-out pad to the mouth of the die, the others
    what their springs give; a lifter rail what its note says; 0 = it rests on cushion pins."""
    b = _bb(p, p.locs[0])
    if p.name.startswith("Stripper plate (spring"):
        tips = [_bb(c, q)[2] for c in comps if c.name.startswith(("Piercing punch", "Notching", "Cut-off", "Blanking punch", "Pilot")) for q in c.locs
                if b[0] < q[0] + c.size[0] / 2 < b[3] or b[0] < q[0] < b[3]]
        return max(b[2] - min(tips), 0) + 1 if tips else 10.0     # a bending die: the pads hold the web, the stripper only guides the punches
    if p.name.startswith("Pressure pad (station"):                # on the web before the wiping punch touches the flange
        tips = [_bb(c, c.locs[0]) for c in comps if c.name.startswith("Wiping punch")]
        tips = [w[2] for w in tips if w[0] < b[3] + 5 and w[3] > b[0] - 5 and w[1] < b[4] + 5 and w[4] > b[1] - 5]
        if tips:
            return max(b[2] - min(tips), 0) + 1
    if p.name.startswith("Pressure pad (ejector"):                # up to the mouth of the die: the part must come out by itself
        die = _by(comps, "U-bending die")
        if die is not None:
            return max(_bb(die, die.locs[0])[5] - b[5], 0) + 1
    if p.name.startswith("Knock-out pad"):
        dies = [_bb(c, c.locs[0]) for c in comps if c.name.startswith(("Draw die", "Trim steel", "Cutting ring"))]
        mouth = next((m[2] for m in dies if m[0] < (b[0] + b[3]) / 2 < m[3]), None)
        if mouth is not None:
            return b[2] - mouth + 1
    springs = _springs(comps, p)
    if springs:
        return max(_gives(springs[0]), 3.0)
    rail = re.search(r"lifts the strip ([\d.]+) mm", " ".join(p.notes or []))
    return float(rail.group(1)) if rail else 0.0


def _grow(b, g: float = 0.5):
    return (b[0], b[1], b[2] - g, b[3], b[4], b[5] + g)


def hold(des: dict) -> None:
    d = Rules("sheet_metal")("screw_d_mm")
    comps = des["components"]
    low, top = _by(comps, "Bottom shoe"), _by(comps, "Top shoe")
    if low is None or top is None:
        return
    open_, made = [], [c for c in comps if c.kind == "made"]
    bolts = [_bb(c, q) for c in comps if c.kind == "std" and "screw" in c.name.lower() for q in c.locs]
    held = lambda p: any(_touch(_bb(p, p.locs[0]), s) for s in bolts)
    for p in made:
        if len(p.locs) != 1 or p.name.startswith(ON_TOP + SPRUNG_UP + SPRUNG_LOW) or held(p):
            continue
        up = p.name.startswith(LOWER)
        if not up and not p.name.startswith(UPPER) or any("Head " in str(n) for n in p.notes or []):
            continue                                            # a punch with a head hangs in its holder
        b = _bb(p, p.locs[0])
        want = 4 if min(b[3] - b[0], b[4] - b[1]) > 5 * d else 2
        n = _screws(comps, low if up else top, p, d, up, want)
        if n < 2 and not (n == 1 and p.name.startswith(("Notching", "Cut-off", "Wiping", "Forming"))):
            open_.append(f"the {p.name.lower()} ({n} screw{'' if n == 1 else 's'})")
    for p in [c for c in made if c.name.startswith("Lifter rail")]:
        _rail_springs(des, comps, low, p, _travel(des, p, comps))
    plate = _by(comps, "Die plate")
    if plate is not None:                                       # guides, nest and fixed stripper: screwed down on the die plate
        cover = _by(comps, "Stripper plate (fixed")
        for p in [c for c in made if c.name.startswith("Stock guide")]:
            for k, q in enumerate(p.locs[1:], start=2):         # each guide has its own holes: its own part
                more = copy.copy(p)
                more.name, more.locs, more.holes, more.notes = f"Stock guide {k}", [q], list(p.holes or []), list(p.notes or [])
                comps.append(more)
            p.locs = p.locs[:1]
        for p in [c for c in comps if c.name.startswith("Stock guide")]:
            n = _guide(comps, cover, p, plate, d)
            if n < 2:
                open_.append(f"the {p.name.lower()} ({n} screws)")
        nest = _by(comps, "Nest plate")
        if nest is not None or (cover is not None and not any(c.name.startswith("Stock guide") for c in made)):
            head = cover or nest
            n = _down(comps, head, plate, d)
            if n < 2:
                open_.append(f"the {head.name.lower()} ({n} screws)")
    for p in made:
        if len(p.locs) != 1 or not p.name.startswith(SPRUNG_UP + SPRUNG_LOW):
            continue
        t = _travel(des, p, comps)
        sp = _springs(comps, p)
        for k in sp:                                            # the next standard length that gives the travel, pressed together by half at most
            if _gives(k) < t - 0.5:
                closed = k.shape.BoundingBox().zlen
                long = next((v for v in ISO_10243 if v - closed >= t and closed >= 0.5 * v), None)
                if long:
                    was = re.search(r"× ([\d.]+)", k.name).group(1)
                    k.name, k.std = k.name.replace(f"× {was}", f"× {long:g}", 1), k.std.replace(f"× {was}", f"× {long:g}", 1)
        if sp and _gives(sp[0]) < t - 0.5:
            if p.name.startswith("Pressure pad (ejector") and _on_cushion(comps, low, p, d, t, des):
                continue
            if p.name.startswith("Knock-out pad"):
                if not _rod(comps, top, p, d, t, des):
                    open_.append(f"the {p.name.lower()} (moves {t:.0f} mm)")
                continue
            open_.append(f"the springs of the {p.name.lower()} give {_gives(sp[0]):.0f} mm, it needs {t:.0f} mm: longer springs or gas springs")
        if not t:                                               # on cushion pins: it rests on them by its own weight, the pins stop it
            continue
        n = _stop_bolts(comps, top if p.name.startswith(SPRUNG_UP) else low, p, d, p.name.startswith(SPRUNG_UP), t)
        if n < 2 and p.name.startswith("Knock-out pad"):
            n = 2 if _rod(comps, top, p, d, t, des) else n
        b = _bb(p, p.locs[0])
        if n == 1 and max(b[3] - b[0], b[4] - b[1]) < 6 * d:   # a small pad: one stop bolt, through the middle of its spring
            continue
        if n < 2:
            open_.append(f"the {p.name.lower()} (moves {t:.0f} mm)" if t else f"the {p.name.lower()}")
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    comps[:] = order
    des.setdefault("notes", []).append("Every part of the die is held: fixed parts by screws from the shoe, sprung plates and pads by stop bolts." if not open_ else
                                       "Designer review needed: no room for the usual screws or stop bolts, choose another holding (keeper, larger part): " + "; ".join(open_) + ".")


def _down(comps, head, plate, d) -> int:
    n0, b, z = len(comps), _bb(head, head.locs[0]), _bb(plate, plate.locs[0])
    chosen = []
    for size in dict.fromkeys(min(SIZES, key=lambda v: abs(v - f * d)) for f in (0.8, 0.6, 0.5, 0.4)):
        spots, tries = _solid_spots(head, b[2], size), 0
        while len(chosen) < 4 and tries < 60:
            left = _next(chosen, spots, 3 * size)
            if not left:
                break
            q = left[0]
            spots.remove(q)
            tries += 1
            mid = _between(comps, plate, head, z[5], b[2], *q)
            if _join(comps, head, mid, plate, [[q]], size, False, b[5], z[5], head.name[0].lower() + head.name[1:], want=1) or \
                    (not mid and _flat(comps, head, plate, *q, size, head.name[0].lower() + head.name[1:])):
                chosen.append(q)
        if len(chosen) >= 2:
            break
    _merge(comps, n0)
    return len(chosen)


def _guide(comps, cover, p, plate, d) -> int:
    """Screws of one stock guide: through the fixed stripper when there is one, else from the top of the guide."""
    n0, b, z = len(comps), _bb(p, p.locs[0]), _bb(plate, plate.locs[0])
    head, chosen = cover or p, []
    for size in dict.fromkeys(min(SIZES, key=lambda v: abs(v - f * d)) for f in (0.8, 0.6, 0.5, 0.4, 0.3)):
        spots, tries = _solid_spots(p, b[2], size, 0.5), 0
        while len(chosen) < 2 and tries < 40:
            left = _next(chosen, spots, 3 * size)
            if not left:
                break
            q = left[0]
            spots.remove(q)
            tries += 1
            if _join(comps, head, [p] if cover is not None else [], plate, [[q]], size, False, _bb(head, head.locs[0])[5], z[5], "stock guide", want=1) or \
                    (cover is None and _flat(comps, p, plate, *q, size, "stock guide")):
                chosen.append(q)
        if len(chosen) >= 2:
            break
    _merge(comps, n0)
    return len(chosen)
