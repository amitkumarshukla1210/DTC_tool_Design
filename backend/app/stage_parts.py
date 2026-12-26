"""Stage drawings of a press part (owner's request, 25 Dec 2026): what goes into every stage, what comes out, what is scrap.

    die type Stage type    one stage per die (die_cost.plan): the output of a stage is the input of the next one
    die type Progressive   one row per station of the strip (station_plan), plus the strip layout station by station

    shapes      solids worked out from the part's own 3D model: blank, drawn part with its rim before trimming, trimmed part, pierced
                part; bent parts: flat blank, holes, every bend group folded in turn. The last stage is the 3D model itself.
    weights     from the areas of the strip, the blank, the holes and the net weight: nothing is lost from the strip to the part
    sizes       numbered; tolerance = the general tolerance of the final part (Mould & die database → General tolerances)

The rim before trimming is a calculated shape (same volume as the blank), so its sizes are for reference only.
"""

from __future__ import annotations

import math
import re
import threading
from collections import OrderedDict

import cadquery as cq
from shapely.geometry import Point, Polygon

from . import station_plan

COLOR_IN, COLOR_OUT = (0.75, 0.78, 0.82), (0.35, 0.55, 0.8)
MANY_HOLES = 4                       # up to this many holes of a size get their own position; more get pitch and rows


class StageError(ValueError):
    pass


# ---------- shapes ----------

def _plate(outline, holes, t):
    from .tool_design import _prism
    p = _prism(outline, 0, t).val()
    return p.cut(*[_prism(h, -0.1, t + 0.2).val() for h in holes]) if holes else p


def _unit(v):
    n = math.hypot(*v) or 1.0
    return [x / n for x in v]


def fold(fp: dict, t: float, bent: set, holes: bool = True):
    """The flat pattern with the bends of `bent` formed: flat pieces turned about their bend axis, the bend itself an arc with
    the inside radius (the far side moves in by the developed length of the bend, as unfold.py laid it out)."""
    from .tool_design import _pieces, _prism, _pts_of
    bends = fp.get("bends") or []
    body = Polygon(fp["outline"], [h for h in (fp["holes"] if holes else [])]).buffer(0)
    info = {}
    for i in sorted(bent):
        b = bends[i]
        (x1, y1), (x2, y2) = b["line"]
        a = _unit((x2 - x1, y2 - y1))
        n = [-a[1], a[0]]
        if (b["far_side"][0] - x1) * n[0] + (b["far_side"][1] - y1) * n[1] < 0:
            n = [-n[0], -n[1]]
        big, dev = 1e5, float(b.get("developed_mm") or 0)
        half = lambda d0, d1: Polygon([(x1 + a[0] * s + n[0] * d, y1 + a[1] * s + n[1] * d) for s, d in
                                       ((-big, d0), (big, d0), (big, d1), (-big, d1))])
        info[i] = {"a": a, "n": n, "dev": dev, "p": (x1 - n[0] * dev / 2, y1 - n[1] * dev / 2), "far": half(dev / 2, big),
                   "zone": half(-dev / 2, dev / 2), "side": half(0, big), "ang": float(b["angle_deg"]), "r": float(b["inner_radius_mm"]),
                   "up": b["up"], "mid": Point((x1 + x2) / 2, (y1 + y2) / 2)}
    # a bend only turns what hangs on its far side; bends lying there go with it, so they are folded first
    depth = {i: sum(1 for j in info if j != i and info[j]["side"].contains(info[i]["mid"])) for i in info}
    order = sorted(info, key=lambda i: -depth[i])
    flat, arcs = body, []
    for i in order:
        if info[i]["dev"] > 0:
            # slivers of the rounding (0.001 mm) along the edge of the zone are not metal of the bend: they made it too wide
            span = body.intersection(info[i]["zone"]).buffer(-0.01, join_style=2).buffer(0.01, join_style=2)
            arcs += [(i, g) for g in _pieces(span, 1e-3)]
            flat = flat.difference(info[i]["zone"])
        else:
            x, y = info[i]["p"]
            a, n = info[i]["a"], info[i]["n"]
            arcs += [(i, g) for g in _pieces(body.intersection(Polygon([(x + a[0] * s + n[0] * d, y + a[1] * s + n[1] * d) for s, d in
                                                                        ((-1e5, -0.05), (1e5, -0.05), (1e5, 0.05), (-1e5, 0.05))])), 1e-6)]
            flat = flat.difference(Polygon([(x + a[0] * s + n[0] * d, y + a[1] * s + n[1] * d) for s, d in
                                            ((-1e5, -1e-5), (1e5, -1e-5), (1e5, 1e-5), (-1e5, 1e-5))]))

    def axis(i):
        q = info[i]
        z = t + q["r"] if q["up"] > 0 else -q["r"]
        s = 1 if q["up"] > 0 else -1
        # turning n towards +z (up) about an axis along a: right hand rule sign from a × n
        sgn = (q["a"][0] * q["n"][1] - q["a"][1] * q["n"][0]) * s
        return cq.Vector(q["p"][0], q["p"][1], z), cq.Vector(q["p"][0] + q["a"][0], q["p"][1] + q["a"][1], z), sgn * q["ang"]

    def turn(solid, at, skip=None):
        for i in order:
            if i != skip and info[i]["side"].contains(at):
                q = info[i]
                p0, p1, ang = axis(i)
                solid = solid.translate(cq.Vector(-q["n"][0] * q["dev"], -q["n"][1] * q["dev"], 0)).rotate(p0, p1, ang)
        return solid
    out = []
    for g in _pieces(flat, 1e-3):
        pr = _prism(_pts_of(g), 0, t).val()
        for h in g.interiors:
            pr = pr.cut(_prism([list(c) for c in h.coords], -0.1, t + 0.2).val())
        out.append(turn(pr, g.representative_point()))
    for i, g in arcs:
        q = info[i]
        s = [(x - q["p"][0]) * q["a"][0] + (y - q["p"][1]) * q["a"][1] for x, y in g.exterior.coords]
        p0, p1, ang = axis(i)
        c = [q["p"][k] + q["a"][k] * min(s) for k in (0, 1)]
        face = cq.Face.makeFromWires(cq.Wire.makePolygon([cq.Vector(c[0] + q["a"][0] * u, c[1] + q["a"][1] * u, z) for u, z in
                                                          ((0, 0), (max(s) - min(s), 0), (max(s) - min(s), t), (0, t))], close=True))
        arc = cq.Solid.revolve(face, abs(ang), p0, p1 if ang > 0 else p0 - (p1 - p0))
        # the arc hangs on the near side of its own bend: only the other bends move it
        out.append(turn(arc, g.representative_point(), skip=i))
    if len(out) == 1:
        return out[0]
    # the pieces only touch: without a tolerance the kernel may leave them apart, and a flange would be lost
    s = out[0].fuse(*out[1:], tol=1e-4).clean()
    got = sorted(s.Solids(), key=lambda x: -x.Volume())
    if sum(x.Volume() for x in got[1:]) > 0.001 * s.Volume():
        raise ValueError(f"the bent part came out in {len(got)} separate pieces")
    return got[0]


def _moved(shape, m):
    """The solid turned and moved by a 3 × 4 rigid matrix (faces stay planes and cylinders)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf
    tr = gp_Trsf()
    tr.SetValues(*[float(v) for r in m[:3] for v in r[:4]])
    return cq.Shape.cast(BRepBuilderAPI_Transform(shape.wrapped, tr, True).Shape())


class Shapes:
    """The part after any set of operations. Drawn part: as it stands in the dies (bottom up, centred); else in the flat pattern's place."""

    def __init__(self, shape, fp: dict, t: float, feat: dict):
        from .tool_design import close_pierced_holes, draw_axis, flatten_ribs, press_shape
        self.fp, self.t, self.feat, self.notes, self._kept = fp, t, feat, [], {}
        self.drawn = bool(fp.get("drawn")) and bool(feat.get("drawn"))
        self.holes = fp.get("holes_after_draw") or fp.get("holes") or []
        self.L, self.W = fp["length_mm"], fp["width_mm"]
        self.excess = max(0.0, feat["blank_l"] * feat["blank_w"] * t - feat["weight_g"] / feat["density"] * 1000
                          - (feat["hole_area"] + (feat.get("cam_hole_area") or 0)) * t) if self.drawn else 0.0
        if self.drawn:
            from .mould_design import _orient, _section_area
            shape = press_shape(shape)
            self.closed, _ = close_pierced_holes(shape, t)
            ax = draw_axis(shape)
            ops = [("orient", ax)]
            bb = _orient(self.closed, ax).BoundingBox()
            ops.append(("move", (-bb.center.x, -bb.center.y, -bb.zmin)))
            s = self._place(self.closed, ops)
            if _section_area(s, bb.zlen * 0.98) < _section_area(s, bb.zlen * 0.02):        # open side on top: turned over
                ops.append(("flip", bb.zlen))
            self.ops = ops
            from . import stage_body
            self.final, loose = stage_body.main_solid(self._place(shape, ops))
            if loose:
                self.notes.append(f"The 3D file holds {loose} more loose body(ies): the stages show the sheet-metal part only.")
            self.by_faces = stage_body.main_solid(self._place(self.closed, ops))[0]       # holes of the bottom and the walls closed by their faces
            self.body = stage_body.close(self.final, self.by_faces, t)
            self.closed = self.body["flat"]
            self.notes += self.body["notes"]
            seen, counted = self.body["web"], int(feat.get("hole_count") or 0)
            area = sum(p.area for p in seen)
            if len(seen) > counted and area > 1.02 * feat["hole_area"]:
                self.notes.append(f"The 3D has {len(seen)} openings in the bottom; {counted} could be read as single holes for the die cost. The stage weights use all {len(seen)}.")
                self.excess = max(0.0, self.excess - (area - feat["hole_area"]) * t)
                self.feat = feat = dict(feat, hole_area=area, hole_count=len(seen))
            self.H = bb.zlen
        else:
            self.ops, self.closed = [], None
            if fp.get("frame"):
                m = [list(r) for r in fp["frame"]]
                m[2][3] += t
                self.final = _moved(shape, m)
            else:
                self.final = _lie_flat(shape)
        self.ribs = 0
        filled, rib = flatten_ribs(shape, t)
        if rib["ribs"]:
            self.ribs = rib["ribs"]
            self.no_ribs = self._place(filled, self.ops) if self.drawn else None

    def _place(self, s, ops):
        from .tool_design import in_frame
        return in_frame(s, ops)

    def at(self, st: dict):
        """The solid of a state {pierced, cam, drawn, trimmed, ribs, bends (set), formed (all)}."""
        key = tuple(sorted((k, tuple(sorted(v)) if isinstance(v, set) else v) for k, v in st.items()))
        if key not in self._kept:
            self._kept[key] = self._drawn_state(st) if self.drawn else self._bent_state(st)
        return self._kept[key]

    def _drawn_state(self, st):
        if not st["drawn"]:
            b = cq.Solid.makeBox(self.L, self.W, self.t, cq.Vector(-self.L / 2, -self.W / 2, 0))
            if st["pierced"] and self.holes:
                from .tool_design import _move, _prism
                b = b.cut(*[_prism(_move(h, -self.L / 2, -self.W / 2), -0.1, self.t + 0.2).val() for h in self.holes])
            return b
        cam = st["cam"] or not self.feat.get("cam_hole_count")
        pierced = st["pierced"] or not self.feat.get("hole_count")
        untrimmed = not st["trimmed"] and self.excess > 0
        s = self.final
        if not (cam and pierced) or untrimmed:
            # after the draw nothing is cut yet: no hole, and no notch in the rim before the trimming die
            s = self.body["whole"] if untrimmed else self.closed
            if (st["pierced"] and self.feat.get("hole_count")) or (st["cam"] and self.feat.get("cam_hole_count")):       # the kind made so far is cut again
                plugs = [p for p in self.closed.cut(self.final).Solids()]
                flat = [p for p in plugs if p.BoundingBox().zmax > self.body["zw"] - 0.1 * self.t]                       # through the bottom, else the wall
                want = (flat if st["pierced"] else []) + ([p for p in plugs if p not in flat] if st["cam"] else [])
                s = s.cut(*want) if want else s
        if self.ribs and not st["ribs"]:
            self.notes.append("Pressed ribs are shown formed from the draw on; their size is checked after the forming stage.")
        return self._with_rim(s, st) if untrimmed else s

    def _with_rim(self, s, st):
        """The rim before trimming: the blank's metal that is not in the part (same volume), as a wider flange or a higher wall."""
        from . import stage_body
        gone = (self.feat["hole_area"] if st["pierced"] else 0.0) + ((self.feat.get("cam_hole_area") or 0.0) if st["cam"] else 0.0)
        want = self.feat["blank_l"] * self.feat["blank_w"] * self.t - gone * self.t
        more = want - s.Volume()                       # the notches of the rim are closed: that metal is there already
        if more <= 0.001 * want:
            return s
        try:
            got = self._flat_rim(s, more)
        except Exception:                              # noqa: BLE001 - the outline from the section does it
            got = None
        if got is None or len(got.Solids()) != 1 or abs(got.Volume() - want) > 0.01 * want:
            got, self.rim_mm = stage_body.with_rim(s, self.t, want)
        if got is None:
            self.notes.append("The rim before trimming could not be drawn: the 3D shows the part without it; the weights include it.")
            return s
        return got

    def _flat_rim(self, s, more):
        t = self.t
        ring = [f for f in s.Faces() if f.geomType() == "PLANE" and f.normalAt().z < -0.99 and f.BoundingBox().zmax < 1e-3 + s.BoundingBox().zmin]
        if not ring:
            return None
        # a wide flange was wider all round; a straight wall ends in a small flange that the trimming die pinches off
        from .tool_design import _rim_outline
        from .unfold import _wire_pts
        f = max(ring, key=lambda x: Polygon([(q[0], q[1]) for q in _wire_pts(x.outerWire())]).area)
        p = Polygon(_rim_outline(s, t)).buffer(0)
        if Polygon([(q[0], q[1]) for q in _wire_pts(f.outerWire())]).area < 0.98 * p.area or len(ring) > 1:
            return None                                # the lowest edge is in several pieces: the rim goes round the whole outline
        lo, hi = 0.0, 10.0 + more / t / max(p.length, 1)
        for _ in range(50):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if (p.buffer(m, 32).area - p.area) * t < more else (lo, m)
        self.rim_mm = hi
        try:
            outer = f.outerWire().offset2D(hi, "arc")[0]
        except Exception:                        # noqa: BLE001 - an outline the kernel cannot offset: its polygon
            outer = cq.Wire.makePolygon([cq.Vector(x, y, f.BoundingBox().zmin) for x, y in p.buffer(hi, 32).exterior.coords[:-1]], close=True)
        add = cq.Solid.extrudeLinear(outer, [], cq.Vector(0, 0, t)).cut(cq.Solid.extrudeLinear(f.outerWire(), [], cq.Vector(0, 0, t)))
        return s.fuse(add).clean()

    def _bent_state(self, st):
        bends = self.fp.get("bends") or []
        pierced = st["pierced"] or not self.holes
        done = st["formed"] or (len(st["bends"]) >= len(bends) and (bends or st["bent"] or not self.feat.get("bends")))
        if done and pierced and (st["ribs"] or not self.ribs):
            return self.final
        if self.ribs and st["ribs"] != done:
            self.notes.append("Pressed ribs are not drawn between the first and the last stage; the finished part shows them.")
        if bends and (st["bends"] or done):
            return fold(self.fp, self.t, set(range(len(bends))) if done else st["bends"], pierced)
        if done and self.feat.get("bends"):
            return self.final
        return _plate(self.fp["outline"], self.holes if pierced else [], self.t)


def _lie_flat(shape):
    """The part lying on its largest flat face, long side along X, lower-left corner at the origin."""
    from .mould_design import _orient
    from .tool_design import draw_axis
    s = _orient(shape, draw_axis(shape))
    bb = s.BoundingBox()
    if bb.ylen > bb.xlen + 0.01:
        s = s.rotate((0, 0, 0), (0, 0, 1), 90)
        bb = s.BoundingBox()
    return s.translate(cq.Vector(-bb.xmin, -bb.ymin, -bb.zmin))


# ---------- sizes with tolerance ----------

def tolerance_class() -> str:
    """The class letter of the part's general tolerance (Design rules → general_tolerance, e.g. ISO 2768-mK → m)."""
    from .drawing_style import tolerances
    m = re.search(r"2768\s*-\s*([fmcv])", tolerances("sheet_metal").get("general_tolerance") or "")
    return m.group(1) if m else "m"


def _angular(cls: str, leg: float) -> float | None:
    from .drawing_data import tolerance_table
    rows = tolerance_table(cls, "angular")
    r = next((r for r in rows if r["from"] < leg <= r["to"]), rows[-1] if rows else None)
    return round(r["value"] / 60, 2) if r else None                         # minutes → degrees


class Sizes:
    def __init__(self, cls: str):
        self.cls, self.rows = cls, []

    def add(self, label, value, view="", at=None, kind="mm", ref=False, qty=1, leg=100.0):
        from .dim_tolerances import general
        if value is None or value <= 0:
            return
        tol = None if ref else _angular(self.cls, leg) if kind == "deg" else general(self.cls, value)
        dec = 2 if kind == "mm" and round(value, 1) != round(value, 2) else 1
        self.rows.append({"no": len(self.rows) + 1, "label": label, "nominal": round(value, dec), "unit": "°" if kind == "deg" else "mm", "qty": qty,
                          "tol": tol, "min": None if tol is None else round(value - tol, 3), "max": None if tol is None else round(value + tol, 3),
                          "view": view, "at": at, "ref": ref})


def _hole_sizes(z: Sizes, holes: list, x0: float, y0: float, x1: float, y1: float, where: str):
    """Hole sizes by size, with their place from the lower-left edges; a field of holes by pitch and first / last row."""
    from .tool_design import _circle_of
    groups = OrderedDict()
    for h in holes:
        c = _circle_of(h)
        if c:
            k, ctr = ("Ø", round(2 * c[2], 2)), (c[0], c[1])
        else:
            b = Polygon(h).bounds
            k, ctr = (round(b[2] - b[0], 2), round(b[3] - b[1], 2)), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        groups.setdefault(k, []).append(ctr)
    for k, pts in sorted(groups.items(), key=lambda g: str(g[0])):
        first = min(pts, key=lambda p: (round(p[1], 1), p[0]))
        n = len(pts)
        if k[0] == "Ø":
            z.add("Hole Ø", k[1], "top", first, qty=n)
        else:
            z.add("Opening length", k[0], "top", first, qty=n)
            z.add("Opening width", k[1], "top", first, qty=n)
        name = f"Ø{k[1]:g}" if k[0] == "Ø" else f"{k[0]:g} × {k[1]:g}"
        if n <= MANY_HOLES:
            order = sorted(pts)
            for i, (p, q) in enumerate(zip(order, order[1:]), start=1):
                z.add(f"{name}: centre distance no. {i} to no. {i + 1}", math.dist(p, q), "top", p)
            for i, p in enumerate(order, start=1):
                tag = f"{name} no. {i}" if n > 1 else name
                z.add(f"{tag}: centre from the left {where}", p[0] - x0, "top", p)
                z.add(f"{tag}: centre from the lower {where}", p[1] - y0, "top", p)
            continue
        import numpy as np
        a = np.array(pts)
        near = min((float(np.sort(np.hypot(*(a - p).T))[1]) for p in a[:60]))
        z.add(f"{name}: pitch (nearest centres)", near, "top", first)
        lo, hi = a.min(axis=0), a.max(axis=0)
        for axis, word in ((0, "along the length"), (1, "along the width")):
            step = _steps(a[:, axis])
            if step:
                z.add(f"{name}: row to row centre distance {word}", step, "top", first)
        z.add(f"{name}: first to last row along the length", float(hi[0] - lo[0]), "top", first)
        z.add(f"{name}: first to last row along the width", float(hi[1] - lo[1]), "top", first)
        z.add(f"{name}: first row from the left {where}", float(lo[0]) - x0, "top", first)
        z.add(f"{name}: first row from the lower {where}", float(lo[1]) - y0, "top", first)
        z.add(f"{name}: last row from the right {where}", x1 - float(hi[0]), "top", first)
        z.add(f"{name}: last row from the upper {where}", y1 - float(hi[1]), "top", first)


def _steps(values) -> float | None:
    """Distance between neighbouring rows when all rows are evenly spaced, else None."""
    v = sorted({round(float(x), 2) for x in values})
    v = [x for i, x in enumerate(v) if i == 0 or x - v[i - 1] > 0.05]
    d = [b - a for a, b in zip(v, v[1:])]
    return d[0] if d and max(d) - min(d) < 0.06 else None


def _notch_sizes(z: Sizes, sh, bb):
    """Notches and windows of the rim and the wall: their place from the sides and their size (made by the trimming die)."""
    for i, c in enumerate(sorted(sh.body["notches"], key=lambda c: c["plan"].bounds), start=1):
        x0, y0, x1, y1 = c["plan"].bounds
        at = ((x0 + x1) / 2, (y0 + y1) / 2)
        if (x1 - x0) > 0.9 * bb.xlen and (y1 - y0) > 0.9 * bb.ylen:
            continue
        z.add(f"Notch {i}: centre from the left rim edge", at[0] - bb.xmin, "top", at)
        z.add(f"Notch {i}: centre from the lower rim edge", at[1] - bb.ymin, "top", at)
        long_x = x1 - x0 >= y1 - y0
        z.add(f"Notch {i}: width along the edge", max(x1 - x0, y1 - y0), "top", at)
        top = c.get("height")
        if top:
            z.add(f"Notch {i}: height from the lowest edge", top, "front" if long_x else "", (at[0], bb.zmin + top) if long_x else None)


def web_rings(solid, t: float) -> list:
    """Openings through the largest flat face of a formed part, seen from above."""
    from .stage_body import _polys, section, web_top
    return [[list(p) for p in r.coords] for q in _polys(section(solid, web_top(solid) - t / 2)) for r in q.interiors
            if Polygon(r).area < 0.25 * Polygon(q.exterior).area]


def _solid_hole_sizes(z: Sizes, solid, t: float, bb, side_only: bool = False, web=None):
    """Holes where they stand on the formed part, measured from its outside edges: seen from above, from the front or from the side."""
    from .geometry import sheet_features
    views = {2: ("top", 0, 1, "the left edge", "the lower edge", "seen from above"), 1: ("front", 0, 2, "the left end", "the lowest edge", "front / back wall"),
             0: ("side", 1, 2, "the front edge", "the lowest edge", "left / right wall")}
    low = (bb.xmin, bb.ymin, bb.zmin)
    groups = OrderedDict()
    for h in sheet_features(solid, t)["holes"]:
        ax = max(range(3), key=lambda k: abs(h["normal"][k]))
        if ax == 2 and (side_only or (web is not None and web - 1.5 * t < h["at"][2] < web + 0.5 * t)):
            continue                                      # the web's own holes are listed from their real outline
        round_ = h["perimeter_mm"] ** 2 / (4 * math.pi * h["area_mm2"]) < 1.02
        square = abs(h["normal"][ax]) > 0.99
        groups.setdefault((ax if square else None, round_, round(math.sqrt(4 * h["area_mm2"] / math.pi), 1)), []).append(h["at"])
    for (ax, round_, dia), pts in groups.items():
        word = "Hole Ø" if round_ else "Opening, Ø of the same area"
        if ax is None:                                    # a hole in a sloping face: only its size
            z.add(f"{word} in a sloping face", dia, "", None, qty=len(pts), ref=not round_)
            continue
        view, a, b, ea, eb, face = views[ax]
        pts = sorted(((p[a], p[b]) for p in pts), key=lambda p: (round(p[0], 2), p[1]))
        z.add(f"{word} ({face})", dia, view, pts[0] if view else None, qty=len(pts), ref=not round_)
        for i, (p, q) in enumerate(zip(pts[:MANY_HOLES], pts[1:MANY_HOLES]), start=1):
            z.add(f"Ø{dia:g} ({face}): centre distance no. {i} to no. {i + 1}", math.dist(p, q), view, p if view else None)
        for i, p in enumerate(pts[:MANY_HOLES], start=1):
            tag = f"Ø{dia:g} ({face})" + (f" no. {i}" if len(pts) > 1 else "")
            z.add(f"{tag}: centre from {ea}", p[0] - low[a], view, p if view else None)
            z.add(f"{tag}: centre from {eb}", p[1] - low[b], view, p if view else None)


def drawn_rings(sh: Shapes) -> list:
    """The holes of a drawn part's bottom where they stand on the finished part (centred on it)."""
    from .sheet_layout import _drawn_bottom_holes
    fb = sh.final.BoundingBox()
    got = _drawn_bottom_holes(sh.final, fb.xlen, fb.ylen, sh.t)
    if not got or len(got) < len(sh.body["web"]):              # split faces or loose bodies: read from the cross-section
        return [[list(p) for p in r.exterior.coords] for r in sh.body["web"]]
    return [[[x - fb.xlen / 2 + fb.center.x, y - fb.ylen / 2 + fb.center.y] for x, y in h] for h in got]


def hole_table(sh: Shapes, s, st: dict) -> dict | None:
    """Every hole seen from above with its centre from the left and the lower side of the part as it is after the stage."""
    from .tool_design import _circle_of
    bb = s.BoundingBox()
    if not st["pierced"] or not sh.holes:
        return None
    if sh.drawn and st["drawn"]:
        rings = drawn_rings(sh)
    elif bb.zlen <= sh.t * 1.05:
        off = (bb.xmin, bb.ymin) if sh.drawn else (0.0, 0.0)
        rings = [[[x + off[0], y + off[1]] for x, y in h] for h in sh.holes]
    else:
        rings = web_rings(s, sh.t)
    rows = []
    for h in rings:
        c = _circle_of(h)
        b = Polygon(h).bounds
        x, y = (c[0], c[1]) if c else ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        rows.append({"size": f"Ø{2 * c[2]:.2f}".rstrip("0").rstrip(".") if c else f"{b[2] - b[0]:.1f} × {b[3] - b[1]:.1f}", "x": round(x - bb.xmin, 2), "y": round(y - bb.ymin, 2),
                     "ring": [[round(p - bb.xmin, 3), round(q - bb.ymin, 3)] for p, q in h]})
    rows.sort(key=lambda r: (r["size"], round(r["y"], 1), r["x"]))
    letters = {k: chr(65 + i) if i < 26 else f"Z{i}" for i, k in enumerate(OrderedDict.fromkeys(r["size"] for r in rows))}
    count: dict = {}
    for r in rows:
        k = letters[r["size"]]
        count[k] = count.get(k, 0) + 1
        r["id"], r["group"] = f"{k}{count[k]}", k
    return {"length": round(bb.xlen, 2), "width": round(bb.ylen, 2), "rows": rows} if rows else None


def _drawn_sizes(z: Sizes, sh: Shapes, s, st: dict):
    from .tool_design import _outline_at
    bb, t, H = s.BoundingBox(), sh.t, sh.H
    trimmed = st["trimmed"]
    z.add("Length over the rim", bb.xlen, "top", "L", ref=not trimmed)
    z.add("Width over the rim", bb.ylen, "top", "W", ref=not trimmed)
    z.add("Height", bb.zlen, "front", "H", ref=not trimmed and bb.zlen > H + 0.01)
    z.add("Draw depth inside (without the sheet thickness)", sh.body["zw"] - t - bb.zmin, "front", "D", ref=not trimmed and bb.zlen > H + 0.01)
    mid = _outline_at(sh.closed, H / 2 - 0.6)
    if mid:
        x0, y0, x1, y1 = Polygon(mid).bounds
        if x1 - x0 < sh.closed.BoundingBox().xlen - 0.2:
            z.add("Body outside length, half height", x1 - x0, "top", "L2")
            z.add("Body: from the left rim edge", x0 - bb.xmin, "top", (x0, (y0 + y1) / 2), ref=not trimmed)
        if y1 - y0 < sh.closed.BoundingBox().ylen - 0.2:
            z.add("Body outside width, half height", y1 - y0, "top", "W2")
            z.add("Body: from the lower rim edge", y0 - bb.ymin, "top", ((x0 + x1) / 2, y0), ref=not trimmed)
    rad = {"corner": [], "bottom": [], "rim": []}
    for f in sh.closed.Faces():
        g = f.geomType()
        if g == "CYLINDER":
            c = f._geomAdaptor().Cylinder()
            dz = abs(c.Axis().Direction().Z())
            r = c.Radius()
        elif g == "TORUS":
            dz, r = 0.0, f._geomAdaptor().Torus().MinorRadius()
        else:
            continue
        zc = f.Center().z
        (rad["corner"] if dz > 0.95 else rad["bottom"] if zc > H / 2 else rad["rim"]).append(round(r, 2))
    b = sh.closed.BoundingBox()
    for k, label, view, at in (("corner", "Inside corner radius (seen from above)", "top", (b.xmax * 0.93, b.ymax * 0.9)),
                               ("bottom", "Inside radius at the bottom", "front", (b.xmax * 0.9, H)), ("rim", "Inside radius at the rim", "front", (b.xmin * 0.9, H * 0.1))):
        if rad[k]:
            z.add(label, min(rad[k]), view, at)
    z.add("Sheet thickness", t, "front", (0.0, H))
    if trimmed:
        _notch_sizes(z, sh, bb)
    if st["pierced"] and sh.holes:
        edge = "rim edge" if trimmed else "untrimmed rim"
        _hole_sizes(z, drawn_rings(sh), bb.xmin, bb.ymin, bb.xmax, bb.ymax, edge)
    if st["cam"] and sh.feat.get("cam_hole_count"):
        _solid_hole_sizes(z, sh.final, t, bb, side_only=True)


def sizes(sh: Shapes, s, st: dict, cls: str) -> list[dict]:
    z, bb, t = Sizes(cls), s.BoundingBox(), sh.t
    if sh.drawn and st["drawn"]:
        _drawn_sizes(z, sh, s, st)
        return z.rows
    bends = sh.fp.get("bends") or []
    done = set(range(len(bends))) if st["formed"] else st["bends"]
    flat = bb.zlen <= t * 1.05
    z.add("Length", bb.xlen, "top", "L")
    z.add("Width", bb.ylen, "top", "W")
    if not flat:
        z.add("Height", bb.zlen, "front", "H")
    z.add("Sheet thickness", t, "front", (bb.center.x, bb.zmin)) if flat else z.add("Sheet thickness", t)
    if st["pierced"] and sh.holes:
        off = (bb.xmin, bb.ymin) if sh.drawn else (0.0, 0.0)
        if flat:
            _hole_sizes(z, [[[x + off[0], y + off[1]] for x, y in h] for h in sh.holes], bb.xmin, bb.ymin, bb.xmax, bb.ymax, "edge")
        else:
            n = len(z.rows)
            from .stage_body import web_top
            rings = web_rings(s, t)
            _hole_sizes(z, rings, bb.xmin, bb.ymin, bb.xmax, bb.ymax, "edge")
            _solid_hole_sizes(z, s, t, bb, web=web_top(s) if rings else None)
            if len(z.rows) == n:                          # not readable on the bent solid: the sizes of the flat blank
                tmp = Sizes(cls)
                _hole_sizes(tmp, sh.holes, 0, 0, 0, 0, "edge")
                for r in tmp.rows:
                    if r["label"].startswith(("Hole Ø", "Opening")):
                        z.add(r["label"], r["nominal"], "", None, qty=r["qty"])
    if done:
        try:
            fl = {f["i"]: f for f in station_plan.flanges(sh.fp)}
        except Exception:                                  # noqa: BLE001 - no flange lengths: radius and angle only
            fl = {}
        for i in sorted(done):
            b = bends[i]
            r, dev, ang = float(b["inner_radius_mm"]), float(b.get("developed_mm") or 0), float(b["angle_deg"])
            leg = fl[i]["length_mm"] - dev / 2 if i in fl else 0.0
            inside = Polygon(sh.fp["outline"]).buffer(0).intersection(fold_side(b))
            nested = any(j != i and inside.contains(Point(*[(bends[j]["line"][0][k] + bends[j]["line"][1][k]) / 2 for k in (0, 1)])) for j in done)
            z.add(f"Bend {i + 1}: angle", ang, "", None, kind="deg", leg=max(leg, 1.0))
            z.add(f"Bend {i + 1}: inside radius", r, "", None)
            if leg > 0 and abs(ang - 90) < 0.5 and not nested:
                z.add(f"Bend {i + 1}: flange height outside", leg + r + t, "", None)
                z.add(f"Bend {i + 1}: flange height inside (without the sheet thickness)", leg + r, "", None)
    return z.rows


def fold_side(b: dict) -> Polygon:
    (x1, y1), (x2, y2) = b["line"]
    a = _unit((x2 - x1, y2 - y1))
    n = [-a[1], a[0]]
    if (b["far_side"][0] - x1) * n[0] + (b["far_side"][1] - y1) * n[1] < 0:
        n = [-n[0], -n[1]]
    return Polygon([(x1 + a[0] * s + n[0] * d, y1 + a[1] * s + n[1] * d) for s, d in ((-1e5, 0), (1e5, 0), (1e5, 1e5), (-1e5, 1e5))])


# ---------- the stages ----------

def _size(s) -> str:
    bb = s.BoundingBox()
    return f"{bb.xlen:.1f} × {bb.ylen:.1f} × {bb.zlen:.1f} mm" if bb.zlen >= 1 else f"{bb.xlen:.1f} × {bb.ylen:.1f} × {bb.zlen:g} mm"


def _advance(st: dict, code: str, bends) -> None:
    if code == "pierce" or code == "pierce_drawn":
        st["pierced"] = True
    elif code == "cam_pierce":
        st["cam"] = True
    elif code == "draw":
        st["drawn"] = st["formed"] = True
    elif code == "trim":
        st["trimmed"] = True
    elif code in ("form", "emboss"):
        st["ribs"] = True
    elif code in ("bend", "flange"):
        st["bent"] = True
        if bends is None:
            st["formed"] = True
        else:
            st["bends"] = set(st["bends"]) | set(bends)


NAMES = {"blank": "Blank", "pierce": "Pierced part", "pierce_drawn": "Pierced part", "cam_pierce": "Part with side holes", "draw": "Drawn part",
         "trim": "Trimmed part", "form": "Part with pressed ribs", "bend": "Bent part", "notch": "Notched part on its carrier", "cutoff": "Finished part",
         "idle": "Same part (idle station)", "flange": "Flanged part", "pilot_holes": "Strip with pilot holes"}
SCRAP = {"blank": "strip skeleton round the blank", "pierce": "slugs of the holes", "pierce_drawn": "slugs of the holes", "cam_pierce": "slugs of the side holes",
         "trim": "trimmed rim", "notch": "scrap round the blank", "cutoff": "carrier and tab"}


def build(shape, fp: dict, res: dict, dies: list[dict], sl: dict, cls: str | None = None) -> dict:
    """{mode, stages: [...], strip, solids: [(in, out)], notes}: solids stay out of the JSON (public())."""
    feat, t = res["features"], res["features"]["t"]
    codes = [o["code"] for o in res["operations"]]
    sh, cls = Shapes(shape, fp, t, feat), cls or tolerance_class()
    feat = sh.feat
    dens = feat["density"]
    grams = lambda mm2: mm2 * t * dens / 1000
    slug, cam, net = grams(feat["hole_area"]), grams(feat.get("cam_hole_area") or 0), feat["weight_g"]
    trim = sh.excess * dens / 1000
    st = {"pierced": False, "cam": False, "drawn": False, "trimmed": False, "ribs": False, "bent": False, "formed": False, "bends": set()}
    prog = res["mode"] == "progressive"
    v = sl["best"]["values"]
    rows, strip = [], None
    if prog:
        draws = 1
        from .sheet_layout import turned
        rot = sl["best"]["feed"].endswith("width")
        fpp = turned(fp) if rot else fp
        plan = station_plan.progressive(fpp, codes, draws=draws)
        n_st = int(v.get("stations") or plan["count"])
        if n_st > plan["count"]:
            plan = station_plan.progressive(fpp, codes, idle=n_st - plan["count"], draws=draws)
        pitch, width = v["pitch_mm"], v["strip_width_mm"]
        for s_ in plan["stations"]:
            rows.append({"key": f"station{s_['no']}", "title": f"Station {s_['no']}: {s_['name']}", "codes": list(s_["ops"]), "bends": s_.get("bends"),
                         "force_t": None, "press": ""})
        strip = {"pitch_mm": pitch, "width_mm": width, "stations": len(rows), "turned": rot, "carrier_mm": v.get("carrier_mm") or 0.0,
                 "edge_mm": v["edge_mm"], "bridge_mm": v["bridge_mm"], "pilot_mm": v.get("pilot_dia_mm") or 0.0,
                 "carrier_side": plan["carrier_side"] or -1, "feed": sl["best"]["feed"]}
    else:
        row = next((r for r in res.get("strip_rows") or [] if not r.get("progressive")), None)
        pitch, width = (row["pitch_mm"], row["strip_width_mm"]) if row else (feat["blank_l"], feat["blank_w"])
        for d in dies:
            rows.append({"key": d["key"], "title": d["name"].replace("Bending (V)", "Bending"), "codes": list(d["ops"]), "bends": d.get("bends"), "force_t": d.get("force_t"),
                         "press": ""})
    gross = grams(pitch * width)
    sheet = cq.Solid.makeBox(pitch, width, t)
    blank_g = net + slug + cam + trim
    carrier_g = grams(pitch * strip["carrier_mm"]) if strip else 0.0
    left = {"pierce": slug if feat["hole_count"] else 0.0, "cam_pierce": cam, "trim": trim}
    left["pierce_drawn"] = left["pierce"]
    solid, w, name = sheet, gross, "Strip piece for one part" if prog else "Sheet strip for one part"
    out, solids = [], []
    flat_prog = prog and not plan["formed"]
    late = bool(prog and any("pierce_drawn" in r["codes"] for r in rows))
    for n, r in enumerate(rows, start=1):
        before = dict(st)
        scrap, what = 0.0, []
        for c in r["codes"]:
            if c == "pierce" and late:
                continue                                     # only pilot holes at the first station
            if c == "pierce" and not feat["hole_count"]:
                continue
            _advance(st, c, r["bends"])
            lose = 0.0
            if c in ("pierce", "pierce_drawn", "cam_pierce", "trim"):
                lose = left.get(c, 0.0)
                left[c] = 0.0
                if c.startswith("pierce"):
                    left["pierce"] = left["pierce_drawn"] = 0.0
            elif c == "blank" and prog:
                lose = w - net - left["cam_pierce"]
            elif c == "blank":
                lose = w - blank_g
            elif c == "notch":
                lose = w - (carrier_g + net + left["pierce"] + left["cam_pierce"] + left["trim"])
            elif c == "cutoff":
                lose = carrier_g
            if lose > 0.005:
                what.append(SCRAP[c])
            scrap += lose
        if prog and (n == 1 or (n > 1 and flat_prog and n < len(rows))):
            new = _strip_cell(sh, strip, st["pierced"], plan)
        elif prog and not out and st == before:
            new = solid
        else:
            new = sh.at({k: (set(x) if isinstance(x, set) else x) for k, x in st.items()})
        main = next((c for c in reversed(r["codes"]) if c in NAMES), "blank")
        oname = "Finished part" if n == len(rows) else NAMES[main]
        cell = prog and (n == 1 or (flat_prog and n < len(rows)))
        z = _cell_sizes(sh, new, strip, st, cls) if cell else sizes(sh, new, st, cls)
        table = None
        if not cell and st["pierced"] and (st["pierced"] != before["pierced"] or st["drawn"] != before["drawn"] or st["trimmed"] != before["trimmed"] or n == len(rows)):
            table = hole_table(sh, new, st)
        note, drawn_g = _note(sh, r["codes"], st, prog, n, len(rows)), new.Volume() * dens / 1000
        if not prog and abs(drawn_g - (w - scrap)) > 0.02 * (w - scrap):          # never a 3D and a weight that disagree without a word
            note = (note + " " if note else "") + (f"Check this stage: the 3D weighs {drawn_g:.1f} g, the table says {w - scrap:.1f} g. "
                                                   "Some openings or the rim could not be read exactly from the 3D model.")
        out.append({"no": n, "key": r["key"], "title": r["title"], "codes": r["codes"], "force_t": r["force_t"],
                    "input": {"name": name, "size": _size(solid), "weight_g": round(w, 2)},
                    "output": {"name": oname, "size": _size(new), "weight_g": round(w - scrap, 2)},
                    "scrap_g": round(scrap, 2), "scrap": ", ".join(what) or "none", "sizes": z, "holes": table,
                    "note": note})
        solids.append((solid, new))
        solid, w, name = new, w - scrap, oname
    total = {"in_g": round(gross, 2), "out_g": round(w, 2), "scrap_g": round(gross - w, 2), "net_g": round(net, 2), "balanced": abs(w - net) <= 0.01 * net}
    return {"mode": res["mode"], "recommended": res["recommended"], "stages": out, "strip": strip, "total": total, "tol_class": f"ISO 2768-{cls}",
            "material": res["material"], "thickness_mm": t, "sequence_source": res.get("sequence_source") or "", "notes": list(OrderedDict.fromkeys(sh.notes)),
            "solids": solids, "is_example": True}


def _note(sh, codes, st, prog, n, last) -> str:
    out = []
    if sh.drawn and st["drawn"] and not st["trimmed"]:
        out.append("The rim before trimming is a calculated shape (same volume as the blank): its sizes are for reference, not to be checked.")
    if "idle" in codes:
        out.append("Idle station: no work, room for the tool steels.")
    if prog and n < last:
        out.append("The part is still on the strip: check it on a strip stopped at this station.")
    if n == last:
        out.append("Last stage: the 3D model of the part itself.")
    return " ".join(out)


def _strip_cell(sh, strip, pierced, plan):
    """One pitch of the strip after station 1: the strip piece with the pilot hole and (flat pierced) the part's holes."""
    L, W = strip["pitch_mm"], strip["width_mm"]
    b = cq.Solid.makeBox(L, W, sh.t)
    cuts = [cq.Solid.makeCylinder(strip["pilot_mm"] / 2, sh.t + 1, cq.Vector(*_pilot(sh, strip), -0.5))] if strip["pilot_mm"] and plan["formed"] else []
    if pierced:
        from .tool_design import _prism
        cuts += [_prism(h, -0.1, sh.t + 0.2).val() for h in _cell_holes(sh, strip)]
    return b.cut(*cuts) if cuts else b


def _origin(strip):
    """Lower-left corner of the part in its strip cell."""
    low = strip["carrier_mm"] if strip["carrier_side"] < 0 else 0.0
    return strip["bridge_mm"] / 2, strip["edge_mm"] + low


def _turn(sh, strip, x, y):
    return (y, sh.L - x) if strip["turned"] else (x, y)


def _cell_holes(sh, strip):
    x0, y0 = _origin(strip)
    return [[[a + x0, b + y0] for a, b in (_turn(sh, strip, *p) for p in h)] for h in sh.holes]


def _pilot(sh, strip):
    y = strip["carrier_mm"] / 2 if strip["carrier_side"] < 0 else strip["width_mm"] - strip["carrier_mm"] / 2
    if not strip["carrier_mm"]:
        y = strip["edge_mm"] / 2 if strip["carrier_side"] < 0 else strip["width_mm"] - strip["edge_mm"] / 2
    return strip["pitch_mm"] / 2, y


def _cell_sizes(sh, s, strip, st, cls):
    z, bb = Sizes(cls), s.BoundingBox()
    z.add("Pitch (feed per stroke)", bb.xlen, "top", "L")
    z.add("Strip width", bb.ylen, "top", "W")
    z.add("Sheet thickness", sh.t, "front", (bb.center.x, 0.0))
    if len(s.Faces()) > 6 and strip["pilot_mm"] and strip["carrier_side"] and any(abs(f.Center().y - _pilot(sh, strip)[1]) < 1e-3 and f.geomType() == "CYLINDER" for f in s.Faces()):
        z.add("Pilot hole Ø", strip["pilot_mm"], "top", _pilot(sh, strip))
    if st["pierced"]:
        _hole_sizes(z, _cell_holes(sh, strip), bb.xmin, bb.ymin, bb.xmax, bb.ymax, "strip end / edge")
    return z.rows


def public(b: dict) -> dict:
    """What the page needs: no solids, and of the hole table the number only (its rows are in the PDF and the DXF)."""
    return {k: v for k, v in b.items() if k not in ("solids", "stages")} | {
        "stages": [{k: v for k, v in s.items() if k != "holes"} | {"hole_rows": len((s.get("holes") or {}).get("rows") or [])} for s in b["stages"]]}


_KEPT: OrderedDict = OrderedDict()
_LOCK = threading.Lock()
_DRAW = threading.Lock()


def kept(part_id: int) -> dict | None:
    """What the Stage drawings page shows, when it is already made for the part's current data; else None (nothing worked out)."""
    from . import register, saved_files
    key = register._live_key(part_id)
    hit = _KEPT.get(key)
    return public(hit[2]) if hit else saved_files.disk_get("stage_page", key)


def made(part_id: int) -> dict:
    """The stages, made and kept on disk when they are not there yet (called in its own process: apart.call)."""
    from . import register
    try:
        got = kept(part_id)
        if not got:
            b = for_part(part_id)[2]
            got = public(b)
            for s in b["stages"]:                              # with their pictures: the page asks for all of them at once
                picture(part_id, s["no"])
        return got
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise StageError(str(exc)) from None


def picture(part_id: int, n: int) -> bytes:
    """The picture of a stage, drawn once for the part's current data."""
    from . import register, saved_files, stage_drawings
    key = (register._live_key(part_id), n)
    png = saved_files.disk_get("stage_picture", key)
    if png is None:
        with _DRAW:                                            # one at a time: they share their solids
            png = saved_files.disk_get("stage_picture", key) or stage_drawings.picture(for_part(part_id)[2], n)
            saved_files.disk_put("stage_picture", key, png)
    return png


def for_part(part_id: int) -> tuple:
    """(part, revision, build) of the current data; the last three parts are kept in memory, and on disk for the next start."""
    from . import die_cost, register, saved_files
    key = register._live_key(part_id)
    with _LOCK:
        got = _KEPT.get(key) or saved_files.disk_get("stage_solids", key)
        if got:
            _keep(key, got)
            return got
        d, rev, shape, _blank, _res = register._sheet_context(part_id)
        d, rev, fp, sl, res = register._layout(part_id)
        try:
            dies = die_cost.plan(res, {"strip": sl})
        except Exception as exc:                          # noqa: BLE001 - no operation yet: said in plain words
            raise StageError(str(exc)) from None
        got = (d, rev, build(shape, fp, res, dies, sl))
        for s, o in zip(got[2]["stages"], res["operations"] if res["mode"] != "progressive" else []):
            s["press"] = (o.get("press") or {}).get("machine_id") or ""
        if register._live_key(part_id) == key:                # nothing changed while the stages were made
            _keep(key, got)
            saved_files.disk_put("stage_solids", key, got)
            saved_files.disk_put("stage_page", key, public(got[2]))
        return got


def _keep(key, got) -> None:
    _KEPT[key] = got
    _KEPT.move_to_end(key)
    while len(_KEPT) > 3:
        _KEPT.popitem(last=False)
