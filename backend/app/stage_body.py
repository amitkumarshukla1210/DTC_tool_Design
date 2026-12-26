"""The body of a drawn part before its openings are made (owner, 26 Dec 2026: "stage 3D is not correct, it is showing part 3D").

The finished 3D model has every opening. After the draw there is none yet: no hole (piercing makes them), no notch or window in the wall
or the flange (trimming makes them). tool_design.close_pierced_holes closes round and clean holes by their faces; a CAD file with loose
bodies, a face split in two or a slot over an edge was not closed, and the finished part was shown without a word. Here the openings
are read from cross-sections of the metal, which work for every model, closed, and the result is checked."""

from __future__ import annotations

import math

import cadquery as cq
from shapely.geometry import LineString, Polygon, box
from shapely.ops import polygonize, unary_union


def main_solid(shape):
    """(largest solid, number of small loose bodies left out): a CAD file may hold loose bodies (a weld nut, a reference body)."""
    got = sorted(shape.Solids(), key=lambda s: -s.Volume())
    return (got[0], len(got) - 1) if got else (shape, 0)


def section(solid, z: float):
    """The metal at height z as a shapely area, read from the section lines."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    op = BRepAlgoAPI_Section(solid.wrapped, gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), False)
    op.Build()
    lines = []
    for e in cq.Shape.cast(op.Shape()).Edges():
        n = 1 if e.geomType() == "LINE" else 48
        pts = [e.positionAt(k / n) for k in range(n + 1)]
        lines.append(LineString([(round(p.x, 4) + 0.0, round(p.y, 4) + 0.0) for p in pts]))
    cells = list(polygonize(unary_union(lines))) if lines else []
    full = [Polygon(c.exterior) for c in cells]
    metal = []
    for i, c in enumerate(cells):
        p = c.representative_point()
        if sum(1 for j, f in enumerate(full) if j != i and f.area > c.area and f.contains(p)) % 2 == 0:
            metal.append(c)
    return unary_union(metal) if metal else Polygon()


def _polys(g, least=0.0):
    return [p for p in (g.geoms if hasattr(g, "geoms") else [g]) if p.geom_type == "Polygon" and p.area > least]


def _prism(poly, z0, z1):
    ring = lambda r: cq.Wire.makePolygon([cq.Vector(x, y, z0) for x, y in list(r.coords)[:-1]], close=True)
    return cq.Solid.extrudeLinear(ring(poly.exterior), [ring(h) for h in poly.interiors], cq.Vector(0, 0, z1 - z0))


def _filled(g):
    return unary_union([Polygon(p.exterior) for p in _polys(g)])


def web_top(solid) -> float:
    """Height of the flat bottom of the part (it stands bottom up): its largest flat face that looks up."""
    up = [f for f in solid.Faces() if f.geomType() == "PLANE" and f.normalAt().z > 0.99]
    return max(up, key=lambda f: f.Area()).Center().z if up else solid.BoundingBox().zmax


def web_openings(solid, t: float, zw: float) -> list[Polygon]:
    """Openings through the flat bottom, as they are at half its thickness."""
    return [Polygon(r) for p in _polys(section(solid, zw - t / 2)) for r in p.interiors if Polygon(r).area > 0.05 * t * t]


def _outline(metal, foot: float):
    """Outline without its notches: gaps are bridged step by step until the metal goes all the way round."""
    for d in (10, 20, 40, 80):
        got = _polys(_filled(metal.buffer(d, join_style=2).buffer(-d, join_style=2)))
        if len(got) == 1 and got[0].area > 0.9 * foot:
            return got[0]
    return None


def notches(solid, t: float, zw: float) -> list[dict]:
    """Openings in the wall, the flange or over an edge: [{plan: area seen from above, z0, z1}], from sections at several heights."""
    bb = solid.BoundingBox()
    web = section(solid, zw - t / 2)
    foot = _filled(web).area
    hits = []
    hs = [bb.zmin + 0.4 * t] + [bb.zmin + 1.13 * t + (zw - 2.3 * t - bb.zmin) * k / 9 for k in range(10)] + [zw - t / 2]
    for z in hs:
        m = section(solid, z)
        o = _outline(m, 0.8 * foot) if not m.is_empty else None
        if o is None:
            continue
        wall = 2 * m.area / max(m.length, 1e-6)                                         # a thin strip: area / half its edge length
        band = o if z == hs[-1] else o.difference(o.buffer(-0.6 * wall, join_style=2))         # the bottom is a plate, the wall a ring
        gone = band.difference(m.buffer(0.05 * t))
        gone = gone.buffer(-0.15 * t, join_style=2).buffer(0.15 * t, join_style=2)
        up = min([h for h in hs if h > z], default=None)
        hits += [(p.buffer(0.05 * t, join_style=2).intersection(o), z, up) for p in _polys(gone, t * t)]
    out: list[dict] = []
    for p, z, up in hits:                                                                   # the same notch at several heights is one
        same = [q for q in out if q["plan"].distance(p) < 5 * t]
        plan = unary_union([p] + [q["plan"] for q in same])
        out = [q for q in out if q not in same] + [{"plan": plan, "z0": min([z] + [q["z0"] for q in same]), "z1": max([z] + [q["z1"] for q in same]),
                                                   "above": None if up is None or any(q["above"] is None for q in same) else max([up] + [q["above"] for q in same])}]
    return out


def _along(o: Polygon, at):
    """Direction of the outline next to a point: that of its nearest long side."""
    pts = list(o.exterior.simplify(0.05).coords)
    segs = sorted((LineString(s).distance(at) + 0.02 * max(0, 10 - LineString(s).length), i) for i, s in enumerate(zip(pts, pts[1:])))
    (x0, y0), (x1, y1) = pts[segs[0][1]], pts[segs[0][1] + 1]
    n = math.hypot(x1 - x0, y1 - y0) or 1.0
    return (x1 - x0) / n, (y1 - y0) / n


def _patch(solid, notch: dict, others, o: Polygon, t: float):
    """The metal that was there before the notch was cut: the wall beside it has the same profile, so a piece of it is copied along."""
    from shapely.affinity import rotate, translate
    c = notch["plan"].centroid
    ax, ay = _along(o, c)
    ang = math.degrees(math.atan2(ay, ax))
    x0, y0, x1, y1 = rotate(notch["plan"], -ang, origin=c).bounds
    rim = rotate(o.exterior.interpolate(o.exterior.project(c)), -ang, origin=c)               # out to the rim: a window in the wall may go on in the flange
    y0, y1 = min(y0, rim.y), max(y1, rim.y)
    w, m = x1 - x0 + 0.04, 2.5 * t
    zone = rotate(box(x0 - 0.02, y0 - m, x1 + 0.02, y1 + m), ang, origin=c)
    bb = solid.BoundingBox()
    for k in (1.0, -1.0, 1.5, -1.5, 2.5, -2.5):
        dx, dy = ax * k * (w + t), ay * k * (w + t)
        src = translate(zone, dx, dy)
        if others.intersects(src) or notch["plan"].intersects(src):
            continue
        edge = o.exterior.intersection(src.buffer(0.01))
        if edge.is_empty or edge.length < 0.98 * w or abs(_along(o, src.centroid)[0] * ay - _along(o, src.centroid)[1] * ax) > 0.01:
            continue
        got = solid.intersect(_prism(src, bb.zmin - 1, bb.zmax + 1))
        if got.Solids():
            return [g.translate(cq.Vector(-dx, -dy, 0)) for g in got.Solids()]
    if notch["above"] is not None:                       # a low rim, also round a corner: the wall above it goes straight down
        z = notch["above"]
        wall = section(solid, z).intersection(notch["plan"].buffer(0.6 * t))
        # a hair thinner than the wall and up into it: two faces almost in one plane take the CAD kernel minutes to join
        return [_prism(p, bb.zmin, z + 0.3 * t) for p in _polys(wall.buffer(-0.02 * t, join_style=2), 0.1 * t * t)] or None
    return None


def _height(final, whole, plan, zw):
    """Height of a notch from the lowest edge: the metal that is missing there, None when it goes up into the bottom."""
    bb = whole.BoundingBox()
    c = plan.centroid
    x0, y0, x1, y1 = plan.bounds
    q = box(c.x - 0.2, y0 - 0.5, c.x + 0.2, y1 + 0.5) if x1 - x0 >= y1 - y0 else box(x0 - 0.5, c.y - 0.2, x1 + 0.5, c.y + 0.2)
    zone = _prism(q, bb.zmin - 1, bb.zmax + 1)
    gone = whole.intersect(zone).cut(final)
    if not gone.Solids():
        return None
    top = max(s.BoundingBox().zmax for s in gone.Solids() if s.Volume() > 1e-3)
    return round(top - bb.zmin, 2) if top < zw - 0.01 else None


def _one(s):
    got = sorted(s.Solids(), key=lambda x: -x.Volume())
    return got[0] if got and sum(x.Volume() for x in got[1:]) < 1e-3 * got[0].Volume() else None


def close(final, closed, t: float) -> dict:
    """{whole: no opening at all, flat: only the holes closed (notches open), web: openings of the bottom, notches, notes}."""
    zw, notes = web_top(final), []
    openings = web_openings(final, t, zw)
    body, left = closed, web_openings(closed, t, zw)
    if left:
        try:
            plugs = [_prism(p.buffer(0.3 * t, join_style=2), zw - t, zw) for p in left]      # the lines of a round hole are chords: a little wider
            rings = [p for p in _polys(section(closed, zw - t - 0.02)) if any(Polygon(p.exterior).buffer(0.2 * t).contains(q) for q in left)]
            inner = _polys(section(closed, zw - t - 0.02))
            collars = [_prism(Polygon(p.exterior).buffer(0.15 * t), closed.BoundingBox().zmin - 1, zw - t) for p in rings if p.area < 0.2 * max(q.area for q in inner)]
            s = closed.cut(*collars) if collars else closed                                # the collar of an extruded hole: formed when it is pierced
            got = _one(s.fuse(*plugs, tol=1e-3).clean())
            if got and not web_openings(got, t, zw):
                body = got
        except Exception:                        # noqa: BLE001 - said in the note below
            pass
        if web_openings(body, t, zw):
            notes.append("Some holes could not be closed in the 3D shown before the piercing stage: the piercing stage makes them.")
    cuts, whole = [], body
    try:
        cuts = notches(body, t, zw)
        if cuts:
            o = _outline(section(body, body.BoundingBox().zmin + 0.4 * t), 0.0) or _filled(section(body, zw - t / 2)).convex_hull
            plans = [c["plan"] for c in cuts]
            add = []
            for i, c in enumerate(cuts):
                got = _patch(body, c, unary_union(plans[:i] + plans[i + 1:]) if len(plans) > 1 else Polygon(), o, t)
                if got is None:
                    notes.append("A notch at a corner is shown open before the trimming stage too: the trimming stage makes it.")
                add += got or []
            s = _one(body.fuse(*add, tol=1e-3).clean()) if add else None
            if s is not None and s.Volume() > body.Volume() * 0.9999:
                whole = s
            elif add:
                notes.append("The notches of the rim are shown open before the trimming stage too: the trimming stage makes them.")
        for c in cuts:                                                                   # how high the notch goes, measured at its middle
            c["height"] = _height(final, whole, c["plan"], zw)
    except Exception:                            # noqa: BLE001
        notes.append("The notches of the rim are shown open before the trimming stage too: the trimming stage makes them.")
    return {"whole": whole, "flat": body, "web": openings, "notches": cuts, "notes": list(dict.fromkeys(notes)), "zw": zw}


def with_rim(s, t: float, volume: float):
    """(solid, rim width) with a flat rim round its lowest edge so that it has the blank's volume; built from the outline of the metal."""
    more = volume - s.Volume()
    z0 = s.BoundingBox().zmin
    m = section(s, z0 + 0.5 * t)
    o = _polys(_filled(m))
    if more <= 0.001 * volume or len(o) != 1:
        return (s, 0.0) if more <= 0.001 * volume else (None, 0.0)
    p, inner = o[0], o[0].buffer(-0.3 * min(t, 2 * m.area / m.length), join_style=2)
    lo, hi = 0.0, 10 + more / t / p.length
    for _ in range(40):
        c = (lo + hi) / 2
        lo, hi = (c, hi) if (p.buffer(c, 32).area - p.area) * t < more else (lo, c)
    got = _one(s.fuse(_prism(Polygon(p.buffer(hi, 32).exterior, [inner.exterior]) if inner.geom_type == "Polygon" else p.buffer(hi, 32), z0, z0 + t), tol=1e-3).clean())
    return got, hi
