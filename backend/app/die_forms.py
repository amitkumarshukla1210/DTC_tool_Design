"""Steel for the pressed features of a sheet-metal part: ribs, beads, embosses and openings with a turned-up edge (lips, collars).

Before (stage 77b) their punches and die inserts were priced in the tool cost, but the 3D of the forming die had none of them, and the
dies after it had flat pads and flat die steels that press a formed edge down again. One rule for every such feature:

    read()       the formed metal itself, cut out of the part's own 3D model and laid on the flat sheet
    tool()       the forming station: a punch on the hollow side and a die insert on the other side, both shaped by that metal,
                 and a pad that holds the sheet flat round them
    rooms()      every later station and die: room for the features in the steels that touch the sheet
    on_sheet()   the reference part with the features on it, so that the clash and the opening checks see them
    checks()     rows for the design review

A feature that does not stand on the flat middle of the part, or whose steel cannot be made, is counted as missed and named."""

from __future__ import annotations

import collections
import math

import cadquery as cq
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from .tool_design import Comp, _move, _offset, _pieces, _prism, _pts_of, _short, _spread

PUNCH, INSERT, PAD = "Rib forming punch", "Rib forming die insert", "Pressure pad (rib forming)"          # the names of the tool cost lines
SCREWS = (3, 4, 5, 6, 8, 10)
_KEPT: collections.OrderedDict = collections.OrderedDict()


# ---------- the features ----------

def _xy(face) -> list:
    from .unfold import _wire_pts
    pts = [[round(p[0], 4), round(p[1], 4)] for p in _wire_pts(face.outerWire())]
    return pts + [pts[0]] if pts[0] != pts[-1] else pts


def _rings(cell, z: float):
    """(outer outline, opening) of a formed edge at a height, None when there is no opening."""
    from .stage_body import _polys, section
    ps = [p for p in _polys(section(cell, z)) if p.interiors]
    if not ps:
        return None
    p = max(ps, key=lambda q: q.area)
    return [list(c) for c in p.exterior.coords], [list(c) for c in max(p.interiors, key=lambda r: Polygon(r).area).coords]


def read(shape, fp: dict, t: float) -> dict:
    """{items, missed, flat, t}: every feature of the flat middle, in the place of the flat pattern, the sheet from 0 to t.
    item: area (outline with its bends), up (+1 / -1), h (out of the sheet), cell (the metal), rim / mouth (outside / inside of an open edge)."""
    from .stage_parts import _moved
    from .tool_design import flatten_ribs
    info = flatten_ribs(shape, t)[1]
    n = max(int(info.get("ribs") or 0) + int(info.get("collars") or 0), len(info.get("forms") or []))
    if not n:
        return {"items": [], "missed": 0, "flat": None, "t": t}
    if not fp.get("frame") or not info["forms"]:
        return {"items": [], "missed": n, "flat": None, "t": t}
    key = (id(shape), t, tuple(tuple(r) for r in fp["frame"]))
    if key in _KEPT and _KEPT[key][0] is shape:
        _KEPT.move_to_end(key)
        return _KEPT[key][1]
    m = [list(r) for r in fp["frame"]]
    m[2][3] += t
    flat = Polygon(fp["outline"]).buffer(0)
    for b in fp.get("bends") or []:
        from .stage_parts import fold_side
        flat = flat.difference(Polygon(b["own"]).buffer(0) if b.get("own") else fold_side(b))
    final, high = _moved(shape, m), float(info.get("form_h") or 0) + 2 * t
    areas = []
    for f, _n in info["forms"]:
        g = _moved(f, m)
        b = g.BoundingBox()
        if b.zmax < 2 * t and b.zmin > -t and flat.buffer(1e-3).contains(Polygon(_xy(g))):
            areas.append(_xy(g))
    # a straight box round each feature where it holds nothing else: cutting along the curved outlines took 3 minutes for 39 slots
    boxes, others = [], [Polygon(h) for h in fp.get("holes") or []]
    for n_, a in enumerate(areas):
        g = box(*Polygon(a).bounds)
        clear = flat.buffer(1e-3).contains(g) and not any(g.intersects(Polygon(b)) for i, b in enumerate(areas) if i != n_) \
            and not any(g.intersects(h) and not Polygon(a).contains(h) for h in others)
        boxes.append([list(c) for c in g.exterior.coords] if clear else a)
    areas = boxes
    middle, cells = None, []
    if areas:
        g = box(*unary_union([Polygon(a) for a in areas]).buffer(0.5 * t).bounds)
        whole = final.intersect(_prism([list(c) for c in g.exterior.coords], -high, 2 * high + t).val())
        if flat.buffer(1e-3).contains(g) and all(g.contains(h) or g.disjoint(h) for h in others) and len(whole.Solids()) == 1:
            middle = {"area": [list(c) for c in g.exterior.coords], "cell": whole.Solids()[0]}         # all of them in one piece of the part
        cells = whole.intersect(*[_prism(a, -high, 2 * high + t).val() for a in areas]).Solids()
    items = []
    cells = [(s, s.BoundingBox()) for s in cells]              # measured once: an exact box takes 0.07 s
    for a in areas:
        p = Polygon(a)
        own = [(s, b) for s, b in cells if p.distance(_point(b.center)) < 1e-6]
        if len(own) != 1:
            continue
        own, b = own[0]
        over, under = b.zmax - t, -b.zmin
        if min(over, under) > 0.1 * t or max(over, under) < 0.05 * t:        # out of the sheet on both sides, or not at all: not one punch and one insert
            continue
        up = 1 if over > under else -1
        h = max(over, under)
        rings = _rings(own, t + h - 0.3 * t if up > 0 else 0.3 * t - h)
        items.append({"area": a, "up": up, "h": h, "cell": own, "rim": rings and rings[0], "mouth": rings and rings[1]})
    flat = max(_pieces(flat, 0.0), key=lambda g: g.area, default=Polygon())
    out = {"items": items, "missed": n - len(items), "flat": [list(c) for c in flat.exterior.coords], "t": t, "middle": middle if len(items) == n else None}
    _KEPT[key] = (shape, out)
    while len(_KEPT) > 4:
        _KEPT.popitem(last=False)
    return out


def _point(c):
    from shapely.geometry import Point
    return Point(c.x, c.y)


def _changed(item: dict, pts, solid, up: int) -> dict:
    return item | {"area": pts(item["area"]), "cell": solid(item["cell"]), "up": up, "rim": item["rim"] and pts(item["rim"]), "mouth": item["mouth"] and pts(item["mouth"])}


def _placed(got: dict, pts, solid, turn: int) -> dict:
    mid = got.get("middle")
    return got | {"items": [_changed(q, pts, solid, turn * q["up"]) for q in got["items"]], "flat": got["flat"] and pts(got["flat"]),
                  "middle": mid and {"area": pts(mid["area"]), "cell": solid(mid["cell"])}}


def over(got: dict, width: float) -> dict:
    """The features of the sheet laid in with its other face up (station_plan.face_down)."""
    t, pts = got["t"], lambda a: [[x, width - y] for x, y in a][::-1]
    turn = lambda s: s.rotate(cq.Vector(0, width / 2, t / 2), cq.Vector(1, width / 2, t / 2), 180)
    return _placed(got, pts, turn, -1)


def turned(got: dict, length: float) -> dict:
    """The features of the sheet turned by 90 degrees (sheet_layout.turned)."""
    pts = lambda a: [[y, length - x] for x, y in a]
    turn = lambda s: s.rotate(cq.Vector(), cq.Vector(0, 0, 1), -90).translate(cq.Vector(0, length, 0))
    return _placed(got, pts, turn, 1)


def on_sheet(solid, got: dict, t: float):
    """The sheet (its middle at height 0 to t) with the features formed."""
    items = [got["middle"]] if got.get("middle") else got["items"]
    if not items:
        return solid
    s = solid.cut(*[_prism(q["area"], -1, t + 2).val() for q in items]).fuse(*[q["cell"] for q in items], tol=1e-4)
    one = max(s.Solids(), key=lambda x: x.Volume())
    if not one.isValid() or one.Volume() < 0.999 * s.Volume():
        raise ValueError("the formed ribs and edges could not be put on the sheet")
    return one


# ---------- the forming station ----------

def _blocks(items: list, room, w: float, near: float) -> list:
    """The outline of the die insert of every feature: a rectangle with w of steel round the feature, up to the middle between two neighbours."""
    bs = [list(Polygon(q["area"]).bounds) for q in items]
    out = []
    for i, b in enumerate(bs):
        r = [b[0] - w, b[1] - w, b[2] + w, b[3] + w]
        for j, o in enumerate(bs):
            if i == j:
                continue
            gaps = (b[0] - o[2], b[1] - o[3], o[0] - b[2], o[1] - b[3])           # to the neighbour on the left, below, on the right, above
            side = max(range(4), key=lambda k: gaps[k])
            half = (b[side] + o[(side + 2) % 4]) / 2
            r[side] = min(r[side], half) if side > 1 else max(r[side], half)
        own = Polygon(items[i]["area"]).buffer(near, join_style=2).intersection(box(*r))
        got = box(*r).intersection(room.union(own))
        out.append(max(_pieces(got, 0.0), key=lambda g: g.intersection(own).area))
    return out


def _steels(q: dict, block: list, t: float, low: float, high: float) -> tuple:
    """(punch, die insert) of one feature in the place of the flat sheet; low / high: how far the steels go down and up from there."""
    if q["up"] < 0:                                            # worked out for a feature that stands up, turned back afterwards
        flip = lambda s: s.rotate(cq.Vector(0, 0, t / 2), cq.Vector(1, 0, t / 2), 180)
        pts = lambda a: [[x, -y] for x, y in a][::-1]
        a, b = _steels(_changed(q, pts, flip, 1), pts(block), t, t - high, t - low)
        return flip(a), flip(b)
    top = t + q["h"]
    if q["mouth"]:                                             # an open edge: a body under the sheet, a nose through the opening
        nose = _offset(q["mouth"], -0.005)
        lead = min(0.3 * _short(nose), max(1.0, 0.75 * q["h"]))
        punch = _prism(q["area"], low, -low).union(_prism(nose, -0.01, top + 0.51)).val()
        tip = cq.Solid.extrudeLinear(cq.Face.makeFromWires(_prism(nose, top + 0.5, 1).faces("<Z").wires().val()), cq.Vector(0, 0, lead), 30)
        if tip.isValid() and tip.Volume() > 0:
            punch = punch.fuse(tip)
        punch = punch.cut(q["cell"]) if punch.intersect(q["cell"]).Volume() > 0.01 else punch
        insert = _prism(block, t, high - t).val().cut(q["cell"], _prism(_offset(q["rim"], 0.005), t - 1, q["h"] + lead + 3).val())
    else:                                                      # a closed rib: both sides are the sheet's own faces
        punch = _prism(q["area"], low, top - low).val().cut(q["cell"])
        insert = _prism(block, t, high - t).val().cut(q["cell"])
        punch = max(punch.Solids(), key=lambda s: -s.BoundingBox().zmin)
        insert = max(insert.Solids(), key=lambda s: s.BoundingBox().zmax)
    punch, insert = (max(s.Solids(), key=lambda x: x.Volume()) for s in (punch, insert))
    if not (punch.isValid() and insert.isValid()) or punch.BoundingBox().zmin > low + 0.01 or insert.BoundingBox().zmax < high - 0.01 \
            or punch.BoundingBox().zmax < 0.5 * t:
        raise ValueError("no clean steel")
    return punch, insert


def _same(a: dict, b: dict) -> bool:
    """Two features of the same shape, only moved."""
    if a["up"] != b["up"] or abs(a["h"] - b["h"]) > 0.005 or bool(a["mouth"]) != bool(b["mouth"]) or abs(a["cell"].Volume() - b["cell"].Volume()) > 1e-3 * a["cell"].Volume():
        return False
    p, q = Polygon(a["area"]), Polygon(b["area"])
    (x0, y0, *_), (x1, y1, *_) = p.bounds, q.bounds
    moved = Polygon(_move(b["area"], x0 - x1, y0 - y1))
    ca, cb = a["cell"].Center(), b["cell"].Center()
    return p.symmetric_difference(moved).area < 2e-3 * p.area and math.dist((ca.x - x0, ca.y - y0, ca.z), (cb.x - x1, cb.y - y1, cb.z)) < 0.01


def _bolt(outline) -> tuple | None:
    """(size, x, y): one screw in the back of a steel."""
    p = Polygon(outline)
    c = p.centroid if p.buffer(-2).contains(p.centroid) else p.buffer(-0.01).representative_point()
    room = p.exterior.distance(c)
    size = max((s for s in SCREWS if room >= 0.5 * s + 0.4), default=None)
    return (size, c.x, c.y) if size else None


def tool(k: dict, items: list, x_st: float, web, taken: list, missed: int = 0) -> tuple:
    """The forming station at x_st: (parts, notes, outlines of the lower steels). web: the flat middle of the part on the flat pattern;
    taken: outlines on the die that bending steels need. k: the plates and heights of the die."""
    rules, t = k["rules"], k["t"]
    DL, DW, SL, SW = k["DL"], k["DW"], k["SL"], k["SW"]
    dx, dy = k["ox"] + x_st, k["oy"]
    low, high = k["z_die"] - k["die_top"], k["z_pback"] - k["die_top"]
    gap, notes, lost = rules("stripper_opening_mm"), [], missed
    room = web.buffer(-1.0)
    if taken:
        room = room.difference(unary_union([Polygon(_move(p, -dx, -dy)).buffer(gap + 1, join_style=2) for p in taken]))
    blocks = _blocks(items, room, rules("forming_steel_w_mm"), 5.0)
    kinds, made = [], []                                       # features (and inserts) of the same shape are one part in the list
    for q, g in zip(items, blocks):
        x, y = Polygon(q["area"]).bounds[:2]
        pts = _pts_of(g)
        old = next((n for n, (p, h) in enumerate(kinds) if _same(p, q) and Polygon(_move(h, x - Polygon(p["area"]).bounds[0], y - Polygon(p["area"]).bounds[1]))
                    .symmetric_difference(Polygon(pts)).area < 2e-3 * g.area), None)
        if old is None:
            kinds.append((q, pts))
            made.append({"q": q, "block": pts, "at": []})
            old = len(kinds) - 1
        p0 = Polygon(made[old]["q"]["area"]).bounds
        made[old]["at"].append((x - p0[0], y - p0[1]))
    comps, below, above, bolts, holes = [], [], [], [], {"low": [], "up": []}
    several = len(made) > 1
    for n, g in enumerate(made, start=1):
        q = g["q"]
        try:
            punch, insert = _steels(q, g["block"], t, low, high)
        except Exception:                                      # noqa: BLE001 - counted and named in the review
            lost += len(g["at"])
            continue
        for name, s, outline, lower in ((PUNCH, punch, q["area"], q["up"] > 0), (INSERT, insert, g["block"], q["up"] < 0)):
            bolt = _bolt(outline)
            b = s.BoundingBox()
            half = "lower" if lower else "upper"
            label = f"{name} ({half}{f', type {n}' if several else ''})"
            if bolt:
                size, bx, by = bolt
                s = s.cut(cq.Solid.makeCylinder(0.425 * size, 2 * size + 1, cq.Vector(bx, by, low if lower else high - 2 * size - 1)))
                bolts.append((size, half, [(bx + dx + ax, by + dy + ay) for ax, ay in g["at"]]))
            else:
                notes.append(f"Designer review needed: the {label.lower()} is too narrow for a screw: hold it with a keeper.")
            m, hd = k["mat"](name)
            comps.append(Comp(label, s.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)),
                              [(b.xmin + dx + ax, b.ymin + dy + ay, b.zmin + k["die_top"]) for ax, ay in g["at"]],
                              material=m, hardness=hd, color="hard", size=(b.xlen, b.ylen, b.zlen), drawing="solid",
                              notes=[("Shape taken from the part's own 3D: " + (f"nose through the opening, {q['h']:.2f} mm edge turned {'up' if lower else 'down'}" if q["mouth"]
                                                                               else f"{q['h']:.2f} mm high rib")) if name == PUNCH else
                                     f"Cavity = outside of the {'turned edge' if q['mouth'] else 'rib'}, {q['h']:.2f} mm high, with its bend radius",
                                     f"Held in the {'die plate seat, on the backing plate' if lower else 'punch holder seat, against the punch backing plate'}"
                                     + (f"; 1 screw M{bolt[0]:g} from the back" if bolt else ""),
                                     rules.text("heat_treat_note"), f"Working faces {rules.text('finish_working')}"]))
            for ax, ay in g["at"]:
                (below if lower else above).append(_move(outline, dx + ax, dy + ay))
    for name, outs in (("low", below), ("up", above)):         # inserts side by side share one seat
        holes[name] = [_pts_of(p) for p in _pieces(unary_union([Polygon(o).buffer(0.002, join_style=2) for o in outs]), 0.0)] if outs else []
    fit = rules.text("fit_insert", "H7")
    for p in holes["low"]:
        k["dp"].opening(_move(p, DL / 2, DW / 2), "Seat for the rib / edge forming steel", fit)
    for p in holes["up"]:
        k["hp"].opening(_move(p, DL / 2, DW / 2), "Seat for the rib / edge forming steel", fit)
        k["st"].opening(_move(_offset(p, gap), DL / 2, DW / 2), "Opening for the rib / edge forming steel + gap")
    comps += _screwed(k, bolts)
    pad = _pad(k, x_st, web, holes["up"], [q for q in items if q["up"] > 0], taken, comps, gap)
    comps += pad
    if comps:
        n_u, n_d = (sum(1 for q in items if q["up"] == s) for s in (1, -1))
        notes.append(f"Ribs, beads and turned-up edges: {len(items) - (lost - missed)} feature(s) formed by a punch and a die insert each"
                     + (f" ({n_u} standing up, {n_d} hanging down)" if n_u and n_d else f", standing {'up' if n_u else 'down'} in this die")
                     + "; the steels take their shape from the part's 3D" + (f"; {len(pad)} pad(s) hold the sheet flat round them." if pad else "."))
    if lost:
        notes.append(f"Designer review needed: {lost} rib(s) / turned-up edge(s) have no forming steel in this 3D (not on the flat middle of the part, or no clean shape): model them by hand.")
    k["form_made"] = {"want": len(items) + missed, "got": len(items) - (lost - missed)}
    return comps, notes, (holes["low"], holes["up"])


def _screwed(k: dict, bolts: list) -> list:
    """The screws from the shoes into the back of the forming steels, one line for each size and half."""
    rows = {}
    for size, half, at in bolts:
        rows.setdefault((size, half), []).extend(at)
    out, thick = [], k["shoe_h"]
    for (size, half), at in rows.items():
        sink = max(size + 1, thick - 12)                       # the head deep in the shoe: a short screw
        mid = k["back_h"] if half == "lower" else k["pback_h"]
        length = math.floor(thick - sink + mid + 1.6 * size)
        for x, y in at:
            shoe, plate = (k["bshoe"], k["bp"]) if half == "lower" else (k["ts"], k["pb"])
            shoe.hole(x + k["SL"] / 2, y + k["SW"] / 2, size + 0.5, "cbore", f"M{size:g} forming steel", from_top=half != "lower", cb_d=1.6 * size + 1, cb_h=sink)
            plate.hole(x + k["DL"] / 2, y + k["DW"] / 2, size + 0.5, "thru", f"Ø{size + 0.5:g} screw clearance")
        body = cq.Workplane("XY").circle(0.75 * size).extrude(-size).union(cq.Workplane("XY").circle(size / 2).extrude(length)).val()
        z = k["z_bshoe"] + sink
        if half != "lower":
            body, z = body.rotate(cq.Vector(), cq.Vector(1, 0, 0), 180), k["z_tshoe"] + thick - sink
        out.append(Comp(f"Socket head cap screw M{size:g} × {length:g} (rib forming, {half})", body, [(x, y, z) for x, y in at], kind="std",
                        std=f"ISO 4762 M{size:g} × {length:g} - 12.9", size=(1.5 * size, 1.5 * size, length + size), color="screw", drawing="none"))
    return out


def _pad(k: dict, x_st: float, web, used: list, ups: list, taken: list, comps: list, gap: float) -> list:
    """The pad that holds the sheet flat round the features: screwed under the spring stripper, it lies on the sheet first."""
    rules, t = k["rules"], k["t"]
    z0, z1 = k["die_top"] + t, k["z_str"]
    if z1 - z0 < 2:
        return []
    dx, dy, size = k["ox"] + x_st, k["oy"], 5
    room = Polygon(_move(_pts_of(web.buffer(-1.0)), dx, dy))
    away = [Polygon(p).buffer(gap, join_style=2) for p in used + taken] + [Polygon(_move(q["area"], dx, dy)).buffer(gap, join_style=2) for q in ups]
    room = room.difference(unary_union(away)).buffer(-3, join_style=2).buffer(3, join_style=2)
    m, hd = k["mat"](PAD)
    out = []
    for g in sorted(_pieces(room, 400.0), key=lambda p: -p.area)[:4]:
        at = _spread(g.buffer(-(0.8 * size + 1.5)), 4, 4 * size)
        if not at:
            continue
        x0, y0, x1, y1 = g.bounds
        s = _prism(_move(_pts_of(g), -x0, -y0), 0, z1 - z0).val()
        cuts = [_prism(_move([list(c) for c in r.coords], -x0, -y0), -1, z1 - z0 + 2).val() for r in g.interiors]
        s = s.cut(*cuts, *[cq.Solid.makeCylinder(0.425 * size, z1 - z0 + 2, cq.Vector(x - x0, y - y0, -1)) for x, y in at])
        out.append(Comp(PAD, s, [(x0, y0, z0)], material=m, hardness=hd, color="plate", size=(x1 - x0, y1 - y0, z1 - z0), drawing="solid",
                        notes=["Lies on the sheet round the ribs and turned-up edges before they are formed", f"{len(at)} screws M{size:g} from the top of the spring stripper"]))
        for x, y in at:
            k["st"].hole(x + k["DL"] / 2, y + k["DW"] / 2, size + 0.5, "cbore", f"M{size:g} pad (rib forming)", cb_d=1.6 * size + 1, cb_h=size + 1)
        length = k["strip_h"] - size - 1 + z1 - z0 - 0.5
        body = cq.Workplane("XY").circle(size / 2).extrude(-length).union(cq.Workplane("XY").circle(0.75 * size).extrude(size)).val()
        out.append(Comp(f"Socket head cap screw M{size:g} × {length:g} (pad, rib forming)", body, [(x, y, z1 + k["strip_h"] - size - 1) for x, y in at], kind="std",
                        std=f"ISO 4762 M{size:g} × {length:g} - 8.8", size=(1.5 * size, 1.5 * size, length + size), color="screw", drawing="none"))
    pads = [c for c in out if c.name == PAD]
    for n, c in enumerate(pads, start=1):
        c.name = f"{PAD[:-1]}, {n})" if len(pads) > 1 else PAD
    return _merged(out)


def _merged(comps: list) -> list:
    seen = {}
    for c in comps:
        if c.name in seen:
            seen[c.name].locs += c.locs
        else:
            seen[c.name] = c
    return list(seen.values())


# ---------- the stations and dies after it ----------

SOFT_UP = ("Pressure pad (station", "Wiping punch", "U-bending punch")
SOFT_LOW = ("Forming die steel", "Pressure pad (ejector")


def rooms(k: dict, items: list, x_st: float) -> int:
    """Room for features formed before in the plates of this station; the pads and steels are cut by relieve() when all of them are there."""
    gap = k["rules"]("stripper_opening_mm")
    dx, dy = k["ox"] + x_st, k["oy"]
    for q in items:
        p = _move(_offset(q["area"], gap), dx + k["DL"] / 2, dy + k["DW"] / 2)
        if q["up"] > 0:
            if k["die_top"] + k["t"] + q["h"] + gap > k["z_str"]:
                k["st"].opening(p, "Room for a rib / turned-up edge")
        else:
            k["dp"].pocket(p, min(round(q["h"] + gap, 2), k["DH"]), "Room for a rib / turned-up edge")
    return len(items)


def relieve(comps: list, items: list, at: tuple, t: float, gap: float, whole=()) -> None:
    """Pads, punches and die steels that touch the sheet get room for the features; at: where the flat sheet's corner and lower face are.
    whole: (lower outlines, upper outlines) of the forming steels of this station, cut all the way through."""
    cut = {1: [], -1: []}
    for q in items:
        p, h = _move(_offset(q["area"], gap), at[0], at[1]), q["h"] + gap
        cut[q["up"]].append(_prism(p, at[2] + t - 0.01, h + 0.01).val() if q["up"] > 0 else _prism(p, at[2] - h, h + 0.01).val())
    for side, outs in zip((-1, 1), whole or ((), ())):
        cut[side] += [_prism(_offset(p, gap if side > 0 else 0.002), at[2] - 500, 1000).val() for p in outs]
    cut = {side: [(w, w.BoundingBox()) for w in ws] for side, ws in cut.items()}
    for c in comps:
        side = 1 if c.name.startswith(SOFT_UP) else -1 if c.name.startswith(SOFT_LOW) else 0
        if not side or not cut[side] or len(c.locs) != 1:
            continue
        x, y, z = c.locs[0]
        s = c.shape.translate(cq.Vector(x, y, z))
        b = s.BoundingBox()
        near = [w for w, m in cut[side] if _over(b, m)]
        if near:
            got = s.cut(*near).Solids()
            if got:
                c.shape = max(got, key=lambda q: q.Volume()).translate(cq.Vector(-x, -y, -z))
                c.notes = list(c.notes or []) + ["Relieved for the ribs / turned-up edges of the part"]


def _over(a, b) -> bool:
    return a.xmin < b.xmax and b.xmin < a.xmax and a.ymin < b.ymax and b.ymin < a.ymax and a.zmin < b.zmax and b.zmin < a.zmax


# ---------- design review ----------

def checks(des: dict) -> list:
    """Every feature that this die has to form has its punch and its insert (counted on the parts, not on the plan)."""
    want = des.get("form_want")
    if not want:
        return []
    n = lambda name: sum(len(c.locs) for c in des.get("components") or [] if c.name.startswith(name))
    p, i = n(PUNCH), n(INSERT)
    return [{"check": "Every rib / turned-up edge formed", "ok": p >= want and i >= want, "detail": f"{want} rib(s) / turned-up edge(s), {p} forming punch(es), {i} die insert(s)"}]
