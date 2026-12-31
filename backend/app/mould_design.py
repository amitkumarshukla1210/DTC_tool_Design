"""Detailed 3D mould design (roadmap stage 27): two-plate mould with core and cavity cut from the part.

    part            the 3D model scaled by the shrinkage (Design rules → shrinkage_pct of the part type), turned so the
                    opening direction (concept analysis) is +Z
    parting plane   injection, die casting, EPS: at the end of the part with the smaller cross-section (the open side of
                    a cover); blow moulding: through the middle (largest cross-section), the two halves are cavities
    core / cavity   a steel block per half (insert size per cavity from the tool cost, height = part + insert backing):
                    cavity insert = upper block − part; whatever the part encloses above the parting plane (the inside of
                    a cover) is added to the core insert = lower block + that region − part
    mould base      the plates of the mould base from the tool cost (clamp plates, A / B plates with insert pockets,
                    support plate, spacer blocks, ejector retainer and ejector plate), guide pillars and bushes, return
                    pins, ejector pins under the part (pitch rule, length to the moulding face), sprue bush and locating
                    ring at the centre, cooling channels drilled in the inserts (depth rule, kept clear of the part),
                    socket head screws
Every size comes from the tool cost (mould base, layout, inserts) and Mould & die database → Design rules. A first-cut
design for the mould designer to check: gates, runners, slides, lifters and vents are left to the designer (notes).
"""

from __future__ import annotations

import math

import cadquery as cq

from .tool_design import Comp, DesignError, Plate, Rules, _line, _mat, _pillar_d, _round_up


def _orient(shape, axis: str):
    """Turn the part so that its opening direction is +Z."""
    if axis == "x":
        return shape.rotate((0, 0, 0), (0, 1, 0), -90)
    if axis == "y":
        return shape.rotate((0, 0, 0), (1, 0, 0), 90)
    return shape


def _section_area(shape, z: float) -> float:
    bb = shape.BoundingBox()
    big = 4 * max(bb.xlen, bb.ylen) + 10
    slab = cq.Solid.makeBox(big, big, 0.2, cq.Vector(bb.center.x - big / 2, bb.center.y - big / 2, z - 0.1))
    try:
        return shape.intersect(slab).Volume() / 0.2
    except Exception:
        return 0.0


def _section_area_axis(shape, axis: str, frac: float) -> float:
    """Cross-section area of the shape square to an axis (x / y / z) at a fraction of its length."""
    bb = shape.BoundingBox()
    big = 4 * max(bb.xlen, bb.ylen, bb.zlen) + 10
    if axis == "x":
        x = bb.xmin + frac * bb.xlen
        slab = cq.Solid.makeBox(0.2, big, big, cq.Vector(x - 0.1, bb.center.y - big / 2, bb.center.z - big / 2))
    elif axis == "y":
        y = bb.ymin + frac * bb.ylen
        slab = cq.Solid.makeBox(big, 0.2, big, cq.Vector(bb.center.x - big / 2, y - 0.1, bb.center.z - big / 2))
    else:
        return _section_area(shape, bb.zmin + frac * bb.zlen)
    try:
        return shape.intersect(slab).Volume() / 0.2
    except Exception:
        return 0.0


def _ray_top(shape, x: float, y: float, z0: float):
    """Lowest point of the part above z0 on the vertical line through (x, y), else None."""
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    it = IntCurvesFace_ShapeIntersector()
    it.Load(shape.wrapped, 1e-4)
    it.Perform(gp_Lin(gp_Pnt(x, y, z0), gp_Dir(0, 0, 1)), 0, 1e5)
    zs = [it.Pnt(i).Z() for i in range(1, it.NbPnt() + 1)]
    return min(zs) if zs else None


class _Slicer:
    """Cross-sections of a shape at any height, cut from its triangle mesh (numpy + shapely; stage 78d: OpenCascade sections
    crashed on the edges at the top and bottom of a round side hole)."""

    def __init__(self, shape, tol: float = 0.05):
        import numpy as np
        # Mesh a copy: OpenCascade keeps the mesh on the shape, and a coarse mesh left on the part makes its
        # BoundingBox() grow (stage 78e: the tub's height went 462.3 -> 462.37 mm, so the ejector stroke changed).
        verts, tris = shape.copy().tessellate(tol, 0.2)
        self.v = np.array([(p.x, p.y, p.z) for p in verts], dtype=float)
        self.t = np.array(tris, dtype=np.int64)

    def at(self, z: float):
        import numpy as np
        from shapely.geometry import LineString, Polygon
        from shapely.ops import polygonize, unary_union
        v, t = self.v, self.t
        zz = v[:, 2] - z
        zz[np.abs(zz) < 1e-7] = 1e-7                     # no vertex exactly on the plane
        s = np.sign(zz[t])
        cross = t[(s.min(axis=1) < 0) & (s.max(axis=1) > 0)]
        if not len(cross):
            return Polygon()
        segs = []
        for tri in cross:
            pts = []
            for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                if (zz[a] < 0) != (zz[b] < 0):
                    lo, hi = (a, b) if a < b else (b, a)            # the same edge gives the same point in both triangles
                    f = zz[lo] / (zz[lo] - zz[hi])
                    q = v[lo] + f * (v[hi] - v[lo])
                    pts.append((round(float(q[0]), 6), round(float(q[1]), 6)))
            if len(pts) == 2 and pts[0] != pts[1]:
                segs.append(LineString(pts))
        polys = list(polygonize(unary_union(segs)))
        if not polys:
            return Polygon()
        area = Polygon()
        for q in polys:                                      # even-odd over the loops: a loop inside another is a hole
            area = area.symmetric_difference(Polygon(q.exterior))
        return area.buffer(0)


def _section_polys(shape, z: float):
    """The cross-section of the shape at height z as one shapely (Multi)Polygon (empty if none)."""
    return _Slicer(shape).at(z)


def _prism(poly, lo: float, hi: float):
    """A vertical prism of a shapely polygon outline (its points cleaned: no repeats, no straight-line middles)."""
    q = poly.simplify(0.02, preserve_topology=True)
    pts = []
    for x, y in list(q.exterior.coords)[:-1]:
        if not pts or abs(x - pts[-1][0]) > 1e-4 or abs(y - pts[-1][1]) > 1e-4:
            pts.append((x, y))
    if len(pts) > 2 and abs(pts[0][0] - pts[-1][0]) < 1e-4 and abs(pts[0][1] - pts[-1][1]) < 1e-4:
        pts.pop()
    if len(pts) < 3:
        return None
    try:
        return cq.Workplane("XY").workplane(offset=lo).polyline(pts).close().extrude(hi - lo).val()
    except Exception:  # noqa: BLE001 - an outline OpenCascade cannot take: its bounding box instead
        x0, y0, x1, y1 = q.bounds
        return cq.Solid.makeBox(x1 - x0, y1 - y0, hi - lo, cq.Vector(x0, y0, lo))


def _has_inside(s, bb, pl: float) -> bool:
    """The part has an inside open at its open side: the cross-section just above the parting plane is a ring whose hole is
    at least 5 % of the part's footprint (a tub, a cover)."""
    try:
        S = _Slicer(s).at(pl + max(0.5, 0.02 * (bb.zmax - pl)))
    except Exception:  # noqa: BLE001
        return False
    geoms = list(S.geoms) if S.geom_type == "MultiPolygon" else [S]
    from shapely.geometry import Polygon
    holes = sum(Polygon(r).area for g in geoms if g.geom_type == "Polygon" for r in g.interiors)
    return holes > 0.05 * bb.xlen * bb.ylen


def side_holes(s, bb, pl: float, close_mm: float, step_mm: float, margin: float = 0.5) -> list:
    """Stage 78d: the holes through the side walls of a part (open side down at pl), found slice by slice: at each height the
    wall outline is closed over gaps up to 2 × close_mm wide; a gap that joins the inside of the part to the outside, and is
    a slot open to the parting plane is a shut-off of the core (open = True), any other is a side hole for a slide.
    Returns [{"solid": prism of the hole (a little larger), "dir": (ux, uy) the side it opens to, "z": (z0, z1),
    "centre": (x, y), "open": bool}] - one per hole.""" 
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    H = bb.zmax - pl
    if H <= 2 * step_mm:
        return []
    cut = _Slicer(s)

    def gaps(z):
        S = cut.at(z)
        if S.is_empty:
            return [], Polygon()
        C = S.buffer(close_mm, join_style=2, mitre_limit=5).buffer(-close_mm, join_style=2, mitre_limit=5)
        geoms = list(C.geoms) if C.geom_type == "MultiPolygon" else [C]
        inside = unary_union([Polygon(r) for g in geoms for r in g.interiors]) if geoms else Polygon()
        if inside.is_empty:
            return [], inside
        outer = unary_union([Polygon(g.exterior) for g in geoms]).boundary
        D = C.difference(S)
        parts = list(D.geoms) if D.geom_type in ("MultiPolygon", "GeometryCollection") else [D]
        keep = [d for d in parts if d.geom_type == "Polygon" and d.area > 1e-3 and d.distance(inside) < 0.05
                and d.distance(outer) < 0.05]
        return keep, inside
    rim, _ = gaps(pl + min(1.0, 0.01 * H))
    holes: list = []
    z = pl + step_mm
    while z < bb.zmax - 0.5 * step_mm:
        found, inside = gaps(z)
        for d in found:
            open_pl = any(d.intersects(r) for r in rim)        # a slot open to the parting plane: a shut-off of the core
            ctr = d.centroid
            ic = inside.centroid
            vx, vy = ctr.x - ic.x, ctr.y - ic.y
            dirn = (1 if vx > 0 else -1, 0) if abs(vx) >= abs(vy) else (0, 1 if vy > 0 else -1)
            g0 = d
            g = d.buffer(margin, join_style=2, mitre_limit=5)
            h = next((h for h in holes if h["dir"] == dirn and h["z"][1] >= z - step_mm - 1e-6 and h["poly"].buffer(1.0).intersects(g)), None)
            if h is None:
                h = {"dir": dirn, "z": [z - step_mm / 2, z + step_mm / 2], "poly": g, "open": open_pl, "poly0": g0}
                holes.append(h)
            h["z"][1] = z + step_mm / 2
            h["poly"] = h["poly"].union(g)
            h["poly0"] = h["poly0"].union(g0)
        z += step_mm
    out = []
    for h in holes:
        # one prism per hole: the footprint of every slice of the hole, from one step below it to one step above it; the
        # part's own wall takes back what lies in the wall, so what is left of it in the steel is the exact hole shape
        # (slices fused one by one crashed OpenCascade on a round hole)
        g = h["poly"].buffer(0)
        polys = [q for q in (list(g.geoms) if g.geom_type == "MultiPolygon" else [g]) if q.area > 1e-3]
        if not polys:
            continue
        lo, hi = (pl if h["open"] else h["z"][0] - step_mm), h["z"][1] + step_mm
        prisms = [p_ for p_ in (_prism(q, lo, hi) for q in polys) if p_ is not None]
        if not prisms:
            continue
        solid = prisms[0].fuse(*prisms[1:]).clean() if len(prisms) > 1 else prisms[0]
        g0 = h["poly0"].buffer(0)
        exact = [p_ for p_ in (_prism(q, lo, hi) for q in (list(g0.geoms) if g0.geom_type == "MultiPolygon" else [g0])
                               if q.area > 1e-3) if p_ is not None]
        c = g.centroid
        out.append({"solid": solid, "exact": (exact[0].fuse(*exact[1:]).clean() if len(exact) > 1 else exact[0]) if exact else solid,
                    "dir": h["dir"], "z": (h["z"][0], h["z"][1]), "centre": (c.x, c.y), "open": h["open"]})
    return out


def top_holes(s, bb, pl: float) -> list:
    """The holes seen right through a part along the opening direction, out of its inside (a hole in the top of a cover): each joins
    the inside to the outside. Returns [{"slab": thin closing plate at the outside end of the narrowest place of the hole, "z": its
    top, "centre": (x, y)}]: there the pin of the core meets the cavity (shut-off)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    if not _has_inside(s, bb, pl):
        return []
    cut = _Slicer(s)

    def rings(g):
        return [Polygon(r) for q in (g.geoms if hasattr(g, "geoms") else [g]) if q.geom_type == "Polygon" for r in q.interiors]
    shadow = unary_union([q.buffer(1e-4) for q in (Polygon(tri) for tri in cut.v[cut.t][:, :, :2]) if q.area > 1e-9])
    inside = unary_union(rings(cut.at(pl + max(0.5, 0.02 * (bb.zmax - pl)))))
    levels = [pl + (bb.zmax - pl) * (k + 0.5) / 200 for k in range(200)]
    around = [rings(cut.at(z)) for z in levels]
    step = levels[1] - levels[0]
    out = []
    for q in rings(shadow):
        c = q.representative_point()
        if q.area < 0.1 or not inside.contains(c):
            continue
        narrow = [(z, r) for z, rs in zip(levels, around) for r in rs if r.contains(c) and r.area <= 1.05 * q.area + 0.05]
        if not narrow:
            continue
        z, r = narrow[-1]
        thick = min(0.5, step * len(narrow) / 2)
        top = min(bb.zmax, z + step / 2)
        if top < bb.zmax - step:                       # it widens above (a countersink): the narrow place itself, not the step
            top = z
        slab = _prism(r.buffer(0.2, join_style=2, mitre_limit=5), top - thick, top)
        if slab is not None:
            out.append({"slab": slab, "z": top, "centre": (c.x, c.y)})
    return out


def _moved_box(b, scale: float = 1.0, by=(0.0, 0.0, 0.0), flip: float | None = None):
    """The box of a solid after a scale, a move or a turn about x (flip = the height it is lifted by after it), worked out from the
    box before: measuring a part with free-form faces again takes some seconds each time."""
    lo, hi = [b.xmin, b.ymin, b.zmin], [b.xmax, b.ymax, b.zmax]
    if flip is not None:
        lo, hi = [lo[0], -hi[1], flip - hi[2]], [hi[0], -lo[1], flip - lo[2]]
    box = cq.occ_impl.geom.Bnd_Box()
    box.Update(*[v * scale + m for v, m in zip(lo, by)], *[v * scale + m for v, m in zip(hi, by)])
    return cq.BoundBox(box)


def _cavity_first(solids, il: float, iw: float) -> list:
    """The pieces of the upper block, the cavity first: the piece that reaches the sides of the insert (il × iw), then by
    volume."""
    def outer(x):
        v = [q.Center() for q in x.Vertices()]           # it holds the corners of the block: no box of its curved faces needed
        return bool(v) and max(q.x for q in v) - min(q.x for q in v) >= il - 0.01 \
            and max(q.y for q in v) - min(q.y for q in v) >= iw - 0.01
    return sorted(solids, key=lambda x: (not outer(x), -x.Volume()))


def split_core_cavity(shape, axis: str, shrink: float, il: float, iw: float, backing: float, middle: bool = False,
                      close_mm: float = 0.0, step_mm: float = 1.0, shut_top: bool = True) -> dict:
    """Core and cavity of one cavity (also the punch and die of a drawing die).

    The part (× 1 + shrink) is turned so its opening direction is +Z and its open side is down; the parting plane is the
    bottom of the part (middle = through the middle, blow moulds). cavity = upper block − part; core = lower block − part
    + whatever the part encloses above the parting plane. shut_top = a hole through the top is shut off by the core (moulds, not
    press dies: there the piercing die makes the holes, close_pierced_holes)."""
    s = _orient(shape.copy(), axis)             # the copy has no picture mesh: with one the part is measured 0.1 mm off and floats over the parting plane
    bb = s.BoundingBox()
    ops = [("orient", axis)]                    # stage 46: how the model was moved, to map design points back (to_model)
    if shrink:
        s = s.scale(1 + shrink)
        ops.append(("scale", 1 + shrink))
        bb = _moved_box(bb, 1 + shrink)
    ops.append(("move", (-bb.center.x, -bb.center.y, -bb.zmin)))
    by = (-bb.center.x, -bb.center.y, -bb.zmin)
    s = s.translate(cq.Vector(*by))                                        # centred, bottom at z = 0
    bb = _moved_box(bb, by=by)
    H = bb.zlen
    notes = []
    if middle:
        pl = H / 2
    else:
        lo, hi = _section_area(s, H * 0.02), _section_area(s, H * 0.98)
        if hi < lo:                     # open side at the top: turn the part over so the open side is down
            s = s.rotate((0, 0, 0), (1, 0, 0), 180).translate(cq.Vector(0, 0, H))
            ops.append(("flip", H))
            bb = _moved_box(bb, flip=H)
            lo = hi
        pl = 0.0
    ha = (bb.zmax - pl) + backing                     # cavity insert height (above the parting plane)
    hb = backing + max(0.0, pl - bb.zmin)             # core insert height (below the parting plane)
    upper = cq.Solid.makeBox(il, iw, ha, cq.Vector(-il / 2, -iw / 2, pl))
    lower = cq.Solid.makeBox(il, iw, hb, cq.Vector(-il / 2, -iw / 2, pl - hb))
    # the cavity is the piece that reaches the sides of the insert block; the rest is what the part encloses (the core).
    # stage 78c (sample plastic_large, deep tub, 22 mm steel round it): sorting by volume alone took the inside of the tub
    # as the cavity, because it held more steel than the thin ring round the part - core and cavity were swapped
    pieces = _cavity_first(upper.cut(s).Solids(), il, iw)
    if not middle and len(pieces) == 1:
        # nothing enclosed: maybe the open side is the other end (ribs or bosses made the section test pick it): try it
        f = s.rotate((0, 0, 0), (1, 0, 0), 180).translate(cq.Vector(0, 0, H))
        fp = _cavity_first(upper.cut(f).Solids(), il, iw)
        if len(fp) > 1:
            s, pieces, bb = f, fp, _moved_box(bb, flip=H)
            ops.append(("flip", H))
    side, shuts, part = [], [], s
    if not middle and len(pieces) == 1:
        # 30 Dec 2026: a hole through the top joins the inside to the outside too. It is closed for the split; the steel in it
        # belongs to the core, whose pin meets the cavity there
        shuts = top_holes(s, bb, pl) if shut_top else []
        if shuts:
            s = s.fuse(*[h["slab"] for h in shuts]).clean()
            pieces = _cavity_first(upper.cut(s).Solids(), il, iw)
    if not middle and len(pieces) == 1 and close_mm > 0:
        # stage 78d: holes through the side walls join the inside of the part to the outside, so the block was one piece and
        # the inside of the part went to the cavity. The holes are closed for the split; the steel in each hole is a side
        # core on its own slide.
        side = side_holes(s, bb, pl, close_mm, step_mm)
        if side:
            plug = side[0]["solid"].fuse(*[h["solid"] for h in side[1:]]).clean() if len(side) > 1 else side[0]["solid"]
            closed = s.fuse(plug).clean()
            pc = _cavity_first(upper.cut(closed).Solids(), il, iw)
            if len(pc) > 1:
                pieces = pc
                for h in side:
                    # the side core: the steel in the hole itself (the prism of the gap between the wall faces, less the
                    # wall); the 0.5 mm the closing reached past it stays with the core / cavity it belongs to
                    h["core"] = h["exact"].cut(s).intersect(upper)
                    margin_ = h["solid"].cut(s).intersect(upper).cut(h["core"])
                    h["_margin"] = margin_
                outer_, inner_ = [], []
                for h in side:
                    hc = (h["centre"][0] ** 2 + h["centre"][1] ** 2) ** 0.5
                    for m_ in (h.pop("_margin").Solids() if h.get("_margin") is not None else []):
                        mc = m_.Center()
                        (inner_ if (mc.x ** 2 + mc.y ** 2) ** 0.5 < hc else outer_).append(m_)
                if outer_:
                    pieces[0] = pieces[0].fuse(*outer_).clean()
                if inner_ and len(pieces) > 1:
                    pieces[1] = pieces[1].fuse(*inner_).clean()
                shut = [h for h in side if h["open"]]
                side = [h for h in side if not h["open"]]
                if shut:                      # slots open to the parting plane: the core forms them (shut-off), no slide
                    pieces = [pieces[0]] + [pieces[1].fuse(*[h["core"] for h in shut]).clean()] + pieces[2:] \
                        if len(pieces) > 1 else pieces
                    notes.append(f"{len(shut)} slot(s) open to the parting plane formed by the core (shut-off).")
                if side:
                    notes.append(f"{len(side)} hole(s) through the side walls: closed for the core / cavity split; the "
                                 "steel in each is a side core on a slide.")
            else:
                side = []
    s = part
    if shuts and len(pieces) > 1:
        plugs = [q for h in shuts for q in h["slab"].cut(s).intersect(upper).Solids()]
        pieces = [pieces[0], pieces[1].fuse(*pieces[2:], *plugs).clean()]
        notes.append(f"{len(shuts)} hole(s) through the top of the part: formed by pins of the core that shut off on the cavity.")
    cavity = pieces[0]
    core = lower.cut(s) if middle or pl > bb.zmin + 1e-6 else lower
    enclosed = None
    if len(pieces) > 1:
        enclosed = pieces[1] if len(pieces) == 2 else cq.Compound.makeCompound(pieces[1:])
        core = core.fuse(*pieces[1:]).clean()
        notes.append("Core formed by the region the part encloses (inside of the part).")
    elif not middle and (lo < 0.6 * _section_area(s, H * 0.5) or _has_inside(s, bb, pl)):
        # stage 78d: also a part whose opening shows at its open side (a tub) but whose inside stayed joined to the outside
        # (an opening in a side wall wider than side_hole_close_mm): before, that passed with no note at all
        notes.append("Core and cavity could not be separated cleanly (holes through the part link inside and outside): "
                     "the designer splits the shut-offs.")
    return {"part": s, "bb": bb, "H": H, "pl": pl, "cavity": cavity, "core": core, "enclosed": enclosed, "ha": ha, "hb": hb,
            "notes": notes, "ops": ops, "side_holes": side,
            # blow moulds: the inside of the part is blown air, not steel, so the halves are checked by their outside only
            "release": {} if middle else release_check(s, pl, cavity, core)}


def release_check(s, pl: float, cavity, core, cos_min: float = 0.2, offset: float = 0.3, max_places: int = 200,
                  min_area: float = 1.0) -> dict:
    """Stage 78e design self-check: can each half come off the part along the opening direction?
    The cavity moves up (+Z), the core down (-Z). A face of the part that faces down with cavity steel under it (or faces up
    with core steel over it) locks that half: it needs a side action or a stepped parting line. Found by the user's question
    on new STEP files: a snap bump on the OUTSIDE wall of a tub is visible from below, so the mould concept saw no undercut,
    but the flat parting plane puts cavity steel under it - the mould could not open and nothing said so.
    A place = connected faces of the part that face the wrong way (largest first); each is tested at its 3 largest faces.
    Returns {"cavity": places locked, "core": places locked, "where": [[x, y, z], ...] cavity places first, design mm}."""
    import numpy as np
    from .concept import _regions
    out = {"cavity": 0, "core": 0, "where": [], "places": []}
    try:
        sl = _Slicer(s, 0.2)
        tri = sl.v[sl.t]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        area = np.linalg.norm(n, axis=1)
        ok = area > 1e-9
        n[ok] /= area[ok, None]
        area = area / 2
        c = tri.mean(axis=1)
        for name, solid, sign in (("cavity", cavity, -1.0), ("core", core, 1.0)):
            cand = np.where(ok & (sign * n[:, 2] > cos_min) & (np.abs(c[:, 2] - pl) > 0.5))[0]
            places = [g for g in (_regions(tri, cand) if len(cand) else []) if area[g].sum() >= min_area]
            places.sort(key=lambda g: -area[g].sum())
            for g in places[:max_places]:
                top = g[np.argsort(-area[g])][:3]
                inside = sum(bool(solid.isInside(cq.Vector(*(c[i] + n[i] * offset)), 0.01)) for i in top)
                if 2 * inside > len(top):
                    out[name] += 1
                    out["where"].append([round(float(v), 1) for v in c[top[0]]])          # a point on the face itself
                    # R6 part 2: the place itself (box of its faces), so the side action that frees it can be shaped
                    pts = tri[g].reshape(-1, 3)
                    out["places"].append({"half": name, "box": [float(x) for x in (*pts.min(axis=0), *pts.max(axis=0))],
                                          "at": [round(float(v), 1) for v in c[top[0]]], "area": float(area[g].sum()),
                                          "ring": _ring(pts, c[g])})
    except Exception:  # noqa: BLE001 - a check that cannot run says nothing here; the design self-check reports it
        out["error"] = True
    return out


def _ring(pts, cent):
    """R6 part 2: a place that goes all round an axis along the opening direction (a groove or a thread round a hole or a
    boss): its centre, radii, height and - when its faces climb round the axis (a helix, i.e. a thread) - its pitch.
    None for any other place."""
    import numpy as np
    ctr = (pts.min(axis=0) + pts.max(axis=0))[:2] / 2
    d = cent[:, :2] - ctr
    r = np.hypot(d[:, 0], d[:, 1])
    if len(r) < 12 or r.mean() < 1.0 or r.std() > 0.15 * r.mean():
        return None
    ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 360
    if len(np.unique((ang // 10).astype(int))) < 34:              # not all round
        return None
    z = cent[:, 2]
    helix = float(np.ptp(z)) > 0.5 and _climbs(pts, ctr)
    pitch = None
    if helix:
        gaps = []
        for b in range(36):
            lv = np.sort(z[(ang // 10).astype(int) == b])
            if len(lv) > 1:
                dz = np.diff(lv)
                gaps += [float(g) for g in dz if g > 0.5]
        pitch = float(np.median(gaps)) if gaps else float(np.ptp(z))
    return {"centre": [float(ctr[0]), float(ctr[1])], "r_min": float(r.min()), "r_max": float(r.max()),
            "z0": float(pts[:, 2].min()), "z1": float(pts[:, 2].max()), "helix": helix,
            "pitch": round(pitch, 2) if pitch else None}


def _climbs(pts, ctr) -> bool:
    """A thread: going once round the axis its lower edge climbs all the way (or falls all the way: left hand) and jumps back once
    per start. A round face that only slopes (a cone, the waist of a cup) has its lower edge at one height, a groove that is not
    level climbs one half and falls the other (31 Dec 2026: both were read as a thread)."""
    import numpy as np
    n = 24
    at = (np.degrees(np.arctan2(pts[:, 1] - ctr[1], pts[:, 0] - ctr[0])) % 360 // (360 / n)).astype(int) % n
    low = np.full(n, np.nan)
    for b in range(n):
        if np.any(at == b):
            low[b] = pts[at == b, 2].min()
    low = low[~np.isnan(low)]
    if len(low) < n * 0.75 or np.ptp(low) < 0.3:
        return False
    step = np.diff(np.r_[low, low[0]])
    return max(int((step > 0.01).sum()), int((step < -0.01).sum())) >= 0.8 * len(low)


def _rot(p, axis: str, deg: float):
    import math
    c, s_ = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    x, y, z = p
    if axis == "x":
        return (x, y * c - z * s_, y * s_ + z * c)
    return (x * c + z * s_, y, -x * s_ + z * c)                      # about y


def to_design(p, ops):
    """A point of the part model (mm) in the design coordinates of one cavity (the forward of split_core_cavity)."""
    for op, a in ops:
        if op == "orient":
            p = _rot(p, "y", -90) if a == "x" else _rot(p, "x", 90) if a == "y" else p
        elif op == "scale":
            p = tuple(v * a for v in p)
        elif op == "move":
            p = (p[0] + a[0], p[1] + a[1], p[2] + a[2])
        elif op == "flip":
            p = _rot(p, "x", 180)
            p = (p[0], p[1], p[2] + a)
    return p


def to_model(p, ops):
    """A design point of one cavity (mm, cavity centred) back in the coordinates of the part model (stage 46: the gate of
    the mould design given to the flow simulation)."""
    for op, a in reversed(ops):
        if op == "orient":
            p = _rot(p, "y", 90) if a == "x" else _rot(p, "x", -90) if a == "y" else p
        elif op == "scale":
            p = tuple(v / a for v in p)
        elif op == "move":
            p = (p[0] - a[0], p[1] - a[1], p[2] - a[2])
        elif op == "flip":
            p = _rot((p[0], p[1], p[2] - a), "x", 180)
    return p


def mould_design(part: dict, shape, tr: dict, part_type: str, axis: str = "z") -> dict:
    rules = Rules(part_type)
    lines = tr["lines"]
    nodes = tr["nodes"]
    val = lambda k, d=0.0: float(nodes[k]["value"]) if k in nodes else d
    b = tr["base"]
    if not b.get("length_mm"):
        raise DesignError("The tool cost has no mould base: a detailed mould needs one (Mould & die database → Mould bases).")
    from . import shrinkage
    shr = shrinkage.need(part_type, part)
    shrink = shr["pct"] / 100
    rows, cols = int(val("v:layout_rows", 1)), int(val("v:layout_cols", 1))
    bb0 = _orient(shape, axis).BoundingBox()
    il, iw = val("v:insert_each_l", bb0.xlen + 50), val("v:insert_each_w", bb0.ylen + 50)
    gapc = val("v:insert_gap_mm", 10)
    backing = val("v:insert_backing_mm", rules("cavity_wall_mm"))
    sp = split_core_cavity(shape, axis, shrink, il, iw, backing, middle=part_type == "blow",
                           close_mm=rules("side_hole_close_mm", 0.0), step_mm=rules("side_hole_step_mm", 1.0))
    steps = []
    if part_type in ("plastic", "die_casting"):
        from . import side_actions
        try:                                    # R6 stage 82d: the parting line steps up under a bump / recess of the underside
            steps = side_actions.step_parting(sp, part_type)
        except Exception as exc:  # noqa: BLE001 - a flat parting line as before; the self-check names the places
            sp["notes"] = sp["notes"] + [f"The stepped parting line could not be worked out ({exc})."]
    s, bb, H, pl, cavity, core, ha, hb = (sp[k] for k in ("part", "bb", "H", "pl", "cavity", "core", "ha", "hb"))
    notes = [f"Cavity and core = part × {1 + shrink:g}, shrinkage {shr['label']}."] + shrinkage.notes(shr) + sp["notes"] + \
        ["Vents at the parting line, polish and texture as the part drawing: by the mould designer."]
    for k, g in enumerate(steps, start=1):
        gb = g["box"]
        notes.append(f"Stepped parting line (R6), step {k} of {len(steps)}: the core rises {g['height']:.1f} mm over "
                     f"x {gb[0]:.0f} to {gb[3]:.0f}, y {gb[1]:.0f} to {gb[4]:.0f} mm ({g['places']} place(s) where a flat "
                     "parting line left cavity steel under the part); the cavity is cut back to match.")
    if part_type == "blow":
        notes.append("Blow mould: parting plane through the middle.")
    # cavity centres
    cells = [((c - (cols - 1) / 2) * (il + gapc), (r - (rows - 1) / 2) * (iw + gapc)) for r in range(rows) for c in range(cols)]
    # stage 46: gate, runner, overflow (and later ejection, cooling) worked out by the Mould systems formulas
    from . import mould_features, mould_systems
    # cooling channels in the inserts, kept clear of the part
    cd = rules("cooling_d_mm")
    depth = rules("cooling_depth_factor") * cd
    chans, tried, feet, shifted = [], 0, [], 0
    feet_c = []
    if part_type in ("plastic", "die_casting"):              # 30 Dec 2026: thin pins of the core: lines and ejector pins keep clear
        from . import separate_inserts
        feet = separate_inserts.posts(core, pl, part_type)
    elif part_type in ("eps", "blow"):                       # 31 Dec 2026 (Step 4): the same for the pins of both blocks / halves
        from . import separate_inserts
        feet, feet_c = separate_inserts.feet(core, bb.zmin, 1, part_type), separate_inserts.feet(cavity, bb.zmax, -1, part_type)
    for z, half in ((bb.zmax + depth, "cavity"), (pl - depth if pl - depth > pl - hb + cd else pl - hb / 2, "core")):
        for y in (-iw / 4, iw / 4):
            thin = feet if half == "core" else feet_c
            if thin:
                y0, y = y, separate_inserts.clear_line(y, cd, thin, part_type)
                shifted += y != y0
            cyl = cq.Solid.makeCylinder(cd / 2, il + 2, cq.Vector(-il / 2 - 1, y, z), cq.Vector(1, 0, 0))
            tried += 1
            if cyl.intersect(s).Volume() > 1e-6:
                continue
            chans.append((half, y, z, cyl))
            if half == "cavity" and z + cd / 2 < pl + ha:
                cavity = cavity.cut(cyl)
            elif half == "core" and z - cd / 2 > pl - hb:
                core = core.cut(cyl)
    # stage 46: the channels joined into circuits (cooling_plan) and the Mould systems worked out with the design facts
    L0 = float(b["length_mm"])
    cooling = (mould_features.cooling_plan(chans, s, cells, il, iw, cd, L0, val("v:pocket_l", il), cd + rules("cooling_cross_extra_mm", 1))
               if part_type in ("plastic", "die_casting", "blow") else [])
    facts = mould_systems.design_facts(part, s, cells, rows, cols, val, b, lines) | {
        "cool_circuits": float(len(cooling)) if part_type != "eps" else 2.0,
        "circuit_len_mm": max((c["len_mm"] for c in cooling), default=0.0)}
    systems = mould_systems.compute(part_type, facts, part.get("material") or "", part.get("mould_typed") or {})
    gate_mv = part.get("gate_place") or {}                     # Next Rev. of Simulation 2: the gate moved (mm, mould axes)
    # stage 78c R3: a die-casting die names its inserts "Cover die insert" / "Ejector die insert" in the BOM - before, the
    # design found no line, so its inserts carried no steel (and the FEA could not take the steel's allowed stress)
    cav_line, core_line = _line(lines, "Cavity insert", "Cover die insert"), _line(lines, "Core insert", "Ejector die insert")
    cm, ch = _mat(rules, cav_line, "")
    km, kh = _mat(rules, core_line, cm)
    finish = rules.text("finish_cavity", "")
    comps = []
    cav_local = cavity.translate(cq.Vector(il / 2, iw / 2, -pl))
    core_local = core.translate(cq.Vector(il / 2, iw / 2, -(pl - hb)))
    cav_holes = [{"x": round(il / 2, 2), "y": round(iw / 2 + y, 2), "d": cd, "kind": "cooling",
                  "label": f"Cooling Ø{cd:g} along X at height {z - pl:.1f}", "depth": None, "top": True} for h_, y, z, _ in chans if h_ == "cavity"]
    comps.append(Comp("Cavity insert", cav_local, [(x - il / 2, y - iw / 2, pl) for x, y in cells], material=cm, hardness=ch,
                      color="hard", size=(il, iw, ha), drawing="solid", holes=cav_holes,
                      notes=[f"Moulding faces {finish}", f"Insert in pocket {rules.text('fit_insert', '')}", rules.text("heat_treat_note"),
                             f"Cavity = part × {1 + shrink:g} (shrinkage {shr['label']}); dimensions from the 3D model of this insert"]))
    comps.append(Comp("Core insert", core_local, [(x - il / 2, y - iw / 2, pl - hb) for x, y in cells], material=km, hardness=kh,
                      color="hard", size=(il, iw, core_local.BoundingBox().zlen), drawing="solid",
                      notes=[f"Moulding faces {finish}", f"Insert in pocket {rules.text('fit_insert', '')}", rules.text("heat_treat_note"),
                             f"Core = part × {1 + shrink:g} (shrinkage {shr['label']})"]))
    # ----- mould base plates -----
    L, W = float(b["length_mm"]), float(b["width_mm"])
    ta, tb = float(b.get("a_plate_mm") or ha), float(b.get("b_plate_mm") or hb)
    # stage 78c R3: the FEA correction made the B plate thicker (downwards: the parting face stays, everything under it moves)
    tb_fix = float((((part.get("tool_inputs") or {}).get("mould_support") or {}).get("b_plate_mm")) or 0)
    if part_type in ("plastic", "die_casting") and tb_fix > tb + 1e-6:
        notes.append(f"B plate made {tb_fix - tb:g} mm thicker than the mould base's ({tb:g} → {tb_fix:g} mm) by the FEA correction "
                     f"(tool design Rev{int(((part.get('tool_inputs') or {}).get('mould_support') or {}).get('rev') or 0):02d}); "
                     "shut height grows by the same.")
        tb = tb_fix
    tc, ts = float(b.get("clamp_plates_mm") or 0), float(b.get("support_plate_mm") or 0)
    tsp, tej = float(b.get("spacer_block_mm") or 0), float(b.get("ejector_plates_mm") or 0)
    if tsp and tej and part_type in ("plastic", "die_casting"):
        # stage 46: the spacer blocks give the ejector stroke the part needs (Mould systems → spacer_used)
        need = mould_systems.value(systems, "spacer_used", tsp)
        if need > tsp + 1e-6:
            notes.append(f"Spacer blocks raised from {tsp:g} to {need:.0f} mm: ejector stroke "
                         f"{mould_systems.value(systems, 'eject_stroke', 0):.0f} mm pushes the part off the core.")
            tsp = round(need, 1)
    pocket_l, pocket_w = val("v:pocket_l", il), val("v:pocket_w", iw)
    if tc and ha > ta + tc / 2:
        # the cavity insert must be covered: the A plate grows until half of the clamp plate is left behind the insert
        up = _round_up(ha - tc / 2, 5)
        notes.append(f"A plate raised from {ta:g} to {up:g} mm: the cavity insert is {ha:.0f} mm high and stood out of the mould base "
                     f"({b.get('size_code', '')}). Shut height grows by {up - ta:g} mm; the price of the base stays the catalogue one: ask the maker for the higher plate.")
        ta = up
    da = min(ha, ta)
    dbk = min(hb, tb)
    if ha > ta + 0.5:
        notes.append(f"Cavity insert {ha:.1f} mm is higher than the A plate ({ta:g} mm): pocket of {ha - ta:.1f} mm in the top clamp plate.")
    if hb > tb + ts:
        notes.append(f"Core insert {hb:.0f} mm is higher than B plate + support plate: choose a thicker B plate.")
    z_b = pl - tb
    z_sup = z_b - ts
    z_sp = z_sup - tsp
    z_bc = z_sp - tc
    z_a = pl
    z_tc = pl + ta
    base_mat, base_make = b.get("material") or "", b.get("make") or ""
    pd = _pillar_d(rules, W)
    pe = rules("pillar_edge_factor") * pd
    pillars = [(-L / 2 + pe, -W / 2 + pe), (L / 2 - pe, -W / 2 + pe), (-L / 2 + pe, W / 2 - pe), (L / 2 - pe, W / 2 - pe)]
    bush_od = rules("bush_od_factor") * pd
    sd, se = rules("screw_d_mm"), rules("screw_edge_mm")
    plate_notes = [f"Thickness {rules.text('plate_thk_tol')} mm", f"Flatness {rules.text('plate_flatness')}, parallelism "
                   f"{rules.text('plate_parallelism')}", f"Ground faces {rules.text('finish_general')}"]
    A = Plate(L, W, ta)
    B = Plate(L, W, tb)
    pocket = lambda P, depth, top: P.wp.cut(cq.Workplane("XY").workplane(offset=(P.H - depth) if top else 0)
                                           .center(L / 2, W / 2).rect(pocket_l, pocket_w).extrude(depth))
    A.wp = pocket(A, da, False)
    A.openings.append({"pts": [[L / 2 - pocket_l / 2, W / 2 - pocket_w / 2], [L / 2 + pocket_l / 2, W / 2 - pocket_w / 2],
                                [L / 2 + pocket_l / 2, W / 2 + pocket_w / 2], [L / 2 - pocket_l / 2, W / 2 + pocket_w / 2],
                                [L / 2 - pocket_l / 2, W / 2 - pocket_w / 2]],
                       "label": f"Insert pocket {pocket_l:g} × {pocket_w:g}, depth {da:g} from the parting face", "tol": rules.text("fit_insert")})
    B.wp = pocket(B, dbk, True)
    B.openings.append({"pts": A.openings[0]["pts"], "label": f"Insert pocket {pocket_l:g} × {pocket_w:g}, depth {dbk:g} from the parting face",
                       "tol": rules.text("fit_insert")})
    for (x, y) in pillars:
        A.hole(x + L / 2, y + W / 2, bush_od, "fit", f"Ø{bush_od:g} {rules.text('fit_bush')} guide bush seat")
        B.hole(x + L / 2, y + W / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush')} guide pillar seat")
    # ejector system
    epd = rules("ejector_pin_d_mm")
    if tej and part_type in ("plastic", "die_casting"):
        from .mould_seats import STD_PIN, size_for
        epd0, epd = epd, size_for(epd, bb.zmax - (z_bc + tc + tej / 2), rules("ejector_pin_slender", 80), STD_PIN)
        if epd > epd0:
            notes.append(f"Ejector pins Ø{epd:g} instead of Ø{epd0:g}: at this length a thinner pin buckles (Design rules ejector_pin_slender).")
    pitch = rules("ejector_pitch_mm")
    pins = []
    max_pins = rules("ejector_max_pins", 48)
    pitch = max(pitch, (bb.xlen * bb.ylen / max_pins) ** 0.5)          # large parts: fewer, bigger-spaced pins
    nx, ny = max(2, int(bb.xlen // pitch)), max(1, int(bb.ylen // pitch))
    moved = 0
    for i in range(nx):
        for j in range(ny):
            x = bb.xmin + bb.xlen * (i + 0.5) / nx
            y = bb.ymin + bb.ylen * (j + 0.5) / ny
            ztop = _ray_top(s, x, y, pl - hb - 1)
            if feet and ztop is not None:              # 30 Dec 2026: not beside (or in) a thin pin of the core
                place = separate_inserts.clear_place(x, y, epd, feet, part_type, pitch / 2, lambda a, b: _ray_top(s, a, b, pl - hb - 1))
                if place and place != (x, y):
                    (x, y), moved = place, moved + 1
                    ztop = _ray_top(s, x, y, pl - hb - 1)
            if ztop is not None and ztop > pl - hb:
                pins.append((x, y, ztop))
    if shifted:
        notes.append(f"{shifted} cooling line(s) of the core moved sideways, away from thin pins of the core." if part_type in ("plastic", "die_casting") else
                     f"{shifted} cooling line(s) moved sideways, away from thin pins that can be separate inserts.")
    if moved:
        notes.append(f"{moved} ejector pin(s) per cavity moved away from thin pins of the core.")
    if len(pins) < 2:
        notes.append("Ejector pins: fewer than 2 found under the part - place them by hand.")
    ej_ret_h, ej_h = tej / 2, tej / 2
    z_ej = z_bc + tc                             # ejector plate rests on the bottom clamp plate
    z_ret = z_ej + ej_h
    rails_w = max(30.0, (W - pocket_w) / 2 - 10) if tsp else 0
    comps_plates = []
    ejection = bool(tej) and part_type in ("plastic", "die_casting")
    sprue = part_type == "plastic" and bool(tc)        # die casting: shot sleeve instead (mould_features)
    if not ejection:
        pins = []
    TC = Plate(L, W, tc or 1)
    sprue_d = rules("sprue_bush_d_mm")
    ring_d = rules("locating_ring_d_mm")
    if ha > ta + 1e-6 and tc:
        TC.wp = TC.wp.cut(cq.Workplane("XY").center(L / 2, W / 2).rect(pocket_l, pocket_w).extrude(ha - ta))
        TC.openings.append({"pts": A.openings[0]["pts"], "label": f"Insert pocket {pocket_l:g} × {pocket_w:g}, depth {ha - ta:.1f} "
                            "from the A-plate face", "tol": rules.text("fit_insert")})
    if sprue:
        # a direct sprue goes where its gate is; with a runner the sprue stays in the middle of the mould
        spx, spy = (float(gate_mv.get("dx") or 0), float(gate_mv.get("dy") or 0)) if (
            len(cells) == 1 and val("v:hot_runner", 0) <= 0 and mould_features._hits(s, 0, 0)) else (0.0, 0.0)
        TC.hole(L / 2 + spx, W / 2 + spy, sprue_d, "fit", f"Ø{sprue_d:g} sprue bush seat")
        A.hole(L / 2 + spx, W / 2 + spy, sprue_d * 0.75, "thru", f"Ø{sprue_d * 0.75:g} sprue bush body")
    # clamp plate screws in the corners, moved along the edge until they are clear of the guide bush seat
    px, py = L / 2 - pe, W / 2 - pe
    need = bush_od / 2 + 0.8 * sd + 1.5
    dy = abs(py - (W / 2 - se))
    sx = se if math.hypot(px - (L / 2 - se), dy) >= need else L / 2 - (px - math.sqrt(max(need ** 2 - dy ** 2, 0)))
    corner = ((sx, se), (L - sx, se), (sx, W - se), (L - sx, W - se))
    if tc:
        for (x, y) in corner:
            TC.hole(x, y, sd + 1, "cbore", f"M{sd:g}", cb_d=1.6 * sd + 1, cb_h=sd + 1)
            A.hole(x, y, sd * 0.85, "tap", f"M{sd:g} tapped", depth=2 * sd)
        comps_plates.append(TC.comp("Top clamp plate", [(-L / 2, -W / 2, z_tc)], material=base_mat, make=base_make, color="shoe",
                                    notes=plate_notes))
    comps_plates.append(A.comp("A plate (cavity side)", [(-L / 2, -W / 2, z_a)], material=base_mat, make=base_make, color="plate",
                               notes=plate_notes))
    pin_holes_B = []
    for (x, y, _) in pins:
        for cx_, cy_ in cells:
            pin_holes_B.append((x + cx_, y + cy_))
    for (x, y) in pin_holes_B:
        B.hole(x + L / 2, y + W / 2, epd + 1, "thru", f"Ø{epd + 1:g} ejector pin clearance")
    rpd = rules("return_pin_d_mm")
    rp = [(-pocket_l / 2 - rpd, -pocket_w / 2 + rpd), (pocket_l / 2 + rpd, -pocket_w / 2 + rpd),
          (-pocket_l / 2 - rpd, pocket_w / 2 - rpd), (pocket_l / 2 + rpd, pocket_w / 2 - rpd)] if ejection else []
    for (x, y) in rp:
        B.hole(x + L / 2, y + W / 2, rpd + 1, "thru", f"Ø{rpd + 1:g} return pin clearance")
    comps_plates.append(B.comp("B plate (core side)", [(-L / 2, -W / 2, z_b)], material=base_mat, make=base_make, color="plate",
                               notes=plate_notes))
    if ts:
        SPt = Plate(L, W, ts)
        for (x, y) in pin_holes_B:
            SPt.hole(x + L / 2, y + W / 2, epd + 1, "thru", f"Ø{epd + 1:g} ejector pin clearance")
        for (x, y) in rp:
            SPt.hole(x + L / 2, y + W / 2, rpd + 1, "thru", f"Ø{rpd + 1:g} return pin clearance")
        comps_plates.append(SPt.comp("Support plate", [(-L / 2, -W / 2, z_sup)], material=base_mat, make=base_make, color="plate",
                                     notes=plate_notes))
    if tsp:
        SB = Plate(L, rails_w, tsp)
        comps_plates.append(SB.comp("Spacer block", [(-L / 2, -W / 2, z_sp), (-L / 2, W / 2 - rails_w, z_sp)], material=base_mat,
                                    make=base_make, color="shoe", notes=plate_notes))
    ej_w = W - 2 * rails_w - 4
    ej_l = L - 2 * (pd + 10)
    if ejection:
        ER = Plate(ej_l, ej_w, ej_ret_h)
        EP = Plate(ej_l, ej_w, ej_h)
        for (x, y) in pin_holes_B:
            ER.hole(x + ej_l / 2, y + ej_w / 2, epd, "cbore", "ejector pin", cb_d=epd + 4, cb_h=3, from_top=False)
        for (x, y) in rp:
            ER.hole(x + ej_l / 2, y + ej_w / 2, rpd, "cbore", "return pin", cb_d=rpd + 6, cb_h=5, from_top=False)
        comps_plates.append(ER.comp("Ejector retainer plate", [(-ej_l / 2, -ej_w / 2, z_ret)], material=base_mat, make=base_make,
                                    color="plate", notes=plate_notes))
        comps_plates.append(EP.comp("Ejector plate", [(-ej_l / 2, -ej_w / 2, z_ej)], material=base_mat, make=base_make, color="plate",
                                    notes=plate_notes))
    if tc:
        BC = Plate(L, W, tc)
        if ejection:
            BC.hole(L / 2, W / 2, 40, "thru", "Ø40 ejector rod hole")
        comps_plates.append(BC.comp("Bottom clamp plate", [(-L / 2, -W / 2, z_bc)], material=base_mat, make=base_make, color="shoe",
                                    notes=plate_notes))
    comps = comps_plates + comps
    # standard parts
    gp_line, gb_line = _line(lines, "Guide pillar"), _line(lines, "Guide bush")
    plen = (pl - z_sup) + ta - 5
    comps.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(plen).val(), [(x, y, z_sup) for x, y in pillars],
                      kind="std", make=gp_line.get("make") or base_make,
                      std=" ".join(v for v in (gp_line.get("std_part") or "", gp_line.get("part_number") or "") if v)
                      or f"Guide pillar Ø{pd:g} {rules.text('fit_pillar')} × {_round_up(plen, 5):g}",
                      size=(pd, pd, plen), color="std", drawing="none"))
    blen = min(ta, rules("bush_len_factor") * pd)
    comps.append(Comp(f"Guide bush Ø{pd:g}", cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(blen).val(),
                      [(x, y, pl) for x, y in pillars], kind="std", make=gb_line.get("make") or base_make,
                      std=f"Guide bush Ø{pd:g} {rules.text('fit_bush')} × OD {bush_od:g} × {blen:g}", size=(bush_od, bush_od, blen),
                      color="std", drawing="none"))
    ep_line = _line(lines, "Ejector pin")
    for (x, y, ztop) in pins:
        L_ = ztop - (z_ret + ej_ret_h - 3)
        nm = f"Ejector pin Ø{epd:g} × {_round_up(L_, 5):g}"
        body = cq.Workplane("XY").circle(epd / 2).extrude(L_).union(cq.Workplane("XY").circle((epd + 4) / 2).extrude(3))
        locs = [(x + cx_, y + cy_, z_ret) for cx_, cy_ in cells]
        same = next((c for c in comps if c.name == nm), None)
        if same:
            same.locs += locs
            continue
        comps.append(Comp(nm, body.val(), locs, kind="std", make=ep_line.get("make") or "",
                          std=(" ".join(v for v in (ep_line.get("std_part") or "", ep_line.get("part_number") or "") if v)
                               + f" - cut to {L_:.2f} (fitted to the core surface)").strip(" -"),
                          size=(epd + 4, epd + 4, L_), color="std", drawing="none"))
    rp_line = _line(lines, "Return pin")
    rl = pl - z_ret - 3
    if ejection:
        comps.append(Comp(f"Return pin Ø{rpd:g} × {_round_up(rl, 5):g}",
                          cq.Workplane("XY").circle(rpd / 2).extrude(rl).union(cq.Workplane("XY").circle((rpd + 6) / 2).extrude(5)).val(),
                          [(x, y, z_ret) for x, y in rp], kind="std", make=rp_line.get("make") or "",
                          std=f"Return pin Ø{rpd:g} × {_round_up(rl, 5):g}", size=(rpd + 6, rpd + 6, rl), color="std", drawing="none"))
    if sprue:
        _sprue_parts(comps, lines, sprue_d, ring_d, ta, tc, ha, z_tc, (spx, spy))
    if tc:
        _clamp_screws(comps, sd, corner, tc, L, W, z_tc)
    # process features: gates / runners / hot runner / shot sleeve / overflows, slides, lifters, EPS chambers, blow inserts
    from . import mould_features
    ctx = {"part_type": part_type, "rules": rules, "lines": lines, "val": val, "comps": comps, "notes": notes, "part": s, "bb": bb,
           "pl": pl, "ha": ha, "hb": hb, "cells": cells, "il": il, "iw": iw, "L": L, "W": W, "ta": ta, "tb": tb, "tc": tc,
           "z_tc": z_tc, "z_ret": z_ret, "ej_ret_h": ej_ret_h, "ejection": ejection, "pocket_w": pocket_w, "base_mat": base_mat,
           "base_make": base_make, "core_mat": km, "stack": z_tc + (tc or 0) - z_bc if tc else (pl + ta) - (pl - tb),
           "systems": systems, "cooling": cooling, "pocket_l": pocket_l, "side_holes": sp.get("side_holes") or [],
           "split": sp, "place": gate_mv}
    mould_features.apply(ctx)
    from . import mould_seats                    # every part that goes through a plate has its hole, every insert its screws
    mould_seats.apply(comps, sd, pl, notes, rules("screw_slender", 25))
    # the moulded part (reference)
    comps.append(Comp("Moulded part (reference)", s, [(x, y, 0.0) for x, y in cells], kind="ref", size=(bb.xlen, bb.ylen, bb.zlen),
                      color="ref", drawing="none"))
    des = _finish(comps, notes, chans, cd, depth, ctx["stack"], cells, H, b, L, W, rules, part_type,
                  mould_systems.value(systems, "opening_stroke", 2 * H + 20))
    des["feed"] = list(ctx.get("feed") or [])          # stage 78b: the feed system solids (world), for the shot 3D
    # stage 45: what the rules wanted and what fitted (per cavity): ejector pin grid points vs pins under the part,
    # cooling lines tried (2 per insert half) vs lines placed clear of the part
    des["internals"] = {"pins_wanted": (nx * ny) if ejection else 0, "pins_placed": len(pins), "cool_wanted": tried, "cool_placed": len(chans)}
    des["systems"] = systems
    des["gates"] = ctx.get("gates") or []
    des["gate_clash"] = ctx.get("gate_clash") or []
    des["cooling"] = [{k: v for k, v in c.items() if k != "xs"} for c in cooling]
    des["ops"] = sp["ops"]
    des["shrinkage"] = shr
    des["release"] = {k: v for k, v in (sp.get("release") or {}).items() if k != "places"}
    # R6 part 2: what the side actions shaped from the part freed, and what is still open (design self-check)
    acts = ctx.get("actions")
    if acts is not None:
        des["release"]["side_actions"] = {
            "slides": [{"dir": list(a["dir"]), "stroke": a.get("stroke"), "kind": a["kind"], "at": a.get("at"),
                        "scrape_mm3": a.get("scrape_mm3", 0.0)} for a in acts["slides"]],
            "lifters": [{"dir": list(a["dir"]), "stroke": a["stroke"], "angle_deg": a["angle_deg"], "at": a["at"]}
                        for a in acts["lifters"]],
            "stepped": [{"at": a["at"]} for a in acts["stepped"]],
            "steps": [{k: g[k] for k in ("at", "box", "height", "places")} for g in sp.get("steps") or []],
            "threads": [{k: t[k] for k in ("pitch", "length", "turns", "r_out", "at")} for t in acts.get("threads") or []],
            "open": acts["open"]}
    if ejection and tsp:
        # stage 78c: the room under the support plate between the spacer blocks, for support pillars (FEA correction of
        # the B plate): mould coordinates; keep_out = (x, y, r) of what passes through the ejector plates
        des["ejector_box"] = {"L": L, "W": W, "rails_w": rails_w, "x0": -ej_l / 2, "x1": ej_l / 2, "y0": -W / 2 + rails_w,
                              "y1": W / 2 - rails_w, "z_floor": z_ej, "h": tsp, "tb": tb,
                              "keep_out": [(x, y, epd / 2 + 1) for x, y in pin_holes_B] + [(x, y, rpd / 2 + 1) for x, y in rp]
                              + [(0.0, 0.0, 20.0)]}
    # stage 46: how the mould opens and ejects (3D viewer): the fixed half lifts by the opening stroke, then the ejector
    # system and the part move by the ejector stroke
    eject = mould_systems.value(systems, "eject_stroke", None)
    des["motion"] = {"parting_z": pl, "opening_mm": round(mould_systems.value(systems, "opening_stroke", 2 * H + 20), 1),
                     "eject_mm": round(eject, 1) if eject and (ejection or part_type == "eps") else 0.0,
                     "eject_names": ["Ejector plate", "Ejector retainer plate", "Ejector pin", "Return pin", "Lifter", "Pneumatic ejector"],
                     "stay_names": ["Guide pillar"]}
    des["notes"] += mould_systems.notes(systems)
    return des


def _sprue_parts(comps, lines, sprue_d, ring_d, ta, tc, ha, z_tc, at=(0.0, 0.0)):
    sb_line = _line(lines, "Sprue bush")
    sb_len = ta + tc - ha if ha < ta else tc
    sb = cq.Workplane("XY").circle(sprue_d * 0.375).extrude(max(sb_len, 10)).union(
        cq.Workplane("XY").workplane(offset=max(sb_len, 10) - 10).circle(sprue_d / 2).extrude(10))
    comps.append(Comp(f"Sprue bush Ø{sprue_d:g}", sb.val(), [(*at, z_tc + tc - max(sb_len, 10))], kind="std",
                      make=sb_line.get("make") or "", std=f"Sprue bush Ø{sprue_d:g} × {max(sb_len, 10):g}", size=(sprue_d, sprue_d, sb_len),
                      color="std", drawing="none"))
    lr_line = _line(lines, "Locating ring")
    comps.append(Comp(f"Locating ring Ø{ring_d:g}", cq.Workplane("XY").circle(ring_d / 2).circle(sprue_d / 2 + 2).extrude(10).val(),
                      [(*at, z_tc + tc)], kind="std", make=lr_line.get("make") or "", std=f"Locating ring Ø{ring_d:g} × 10",
                      size=(ring_d, ring_d, 10), color="std", drawing="none"))


def _clamp_screws(comps, sd, corner, tc, L, W, z_tc):
    def screw(d, Ls):
        return cq.Workplane("XY").circle(d / 2).extrude(Ls).union(cq.Workplane("XY").workplane(offset=Ls).circle(0.75 * d).extrude(d)).val()
    Ls = _round_up(tc - (sd + 1) + 1.5 * sd, 5)
    comps.append(Comp(f"Socket head cap screw M{sd:g} × {Ls:g}", screw(sd, Ls).rotate((0, 0, 0), (1, 0, 0), 180),
                      [(x - L / 2, y - W / 2, z_tc + tc - (sd + 1)) for x, y in corner],
                      kind="std", std=f"ISO 4762 M{sd:g} × {Ls:g} - 12.9", size=(1.5 * sd, 1.5 * sd, Ls + sd), color="screw", drawing="none"))


def _finish(comps, notes, chans, cd, depth, stack, cells, H, b, L, W, rules, part_type, opening=None):
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    if chans:
        notes.append(f"Cooling: {len(chans)} channel(s) Ø{cd:g} per cavity in the inserts, {depth:g} mm from the moulding faces.")
    notes.append(f"Mould height {stack:.0f} mm, {len(cells)} cavit{'y' if len(cells) == 1 else 'ies'}, opening stroke ≥ {opening if opening is not None else 2 * H + 20:.0f} mm.")
    return {"name": f"Mould · {len(cells)} cavit{'y' if len(cells) == 1 else 'ies'}", "key": "mould", "components": order,
            "notes": notes, "shut_height": round(stack, 1), "die_set": f"{b.get('series', '')} {b.get('size_code', '')} {L:.0f} × {W:.0f}",
            "rules_are_examples": rules.is_example, "part_type": part_type}


# ---------- foundry: pattern equipment for a sand mould ----------

def foundry_design(part: dict, shape, tr: dict, axis: str = "z") -> dict:
    """Match plate with the cope and drag patterns (the part × shrinkage, split at its largest section), gating (sprue,
    runner bar, ingate) and riser patterns, a core box when the casting encloses a region (inside of a cover / housing),
    cope and drag flasks with pins and bushes."""
    from .mould_features import _box
    rules = Rules("foundry")
    lines, nodes = tr["lines"], tr["nodes"]
    val = lambda k, d=0.0: float(nodes[k]["value"]) if k in nodes else d
    b = tr["base"]
    from . import shrinkage
    shr = shrinkage.need("foundry", part)
    shrink = shr["pct"] / 100
    s = _orient(shape, axis).scale(1 + shrink)
    bb = s.BoundingBox()
    # stage 80 R6: how the model was moved (to_model / to_design), so Simulation 2 pours through the designed ingate and
    # feeds through the designed riser, and Fix mould design places its fixes, in the coordinates of the part model
    ops = [("orient", axis), ("scale", 1 + shrink), ("move", (-bb.center.x, -bb.center.y, -bb.zmin))]
    s = s.translate(cq.Vector(-bb.center.x, -bb.center.y, -bb.zmin))
    bb = s.BoundingBox()
    H = bb.zlen
    zs = [H * f for f in (0.1, 0.3, 0.5, 0.7, 0.9)]
    pl = max(zs, key=lambda z: _section_area(s, z))           # parting plane at the largest cross-section
    rows, cols = int(val("v:layout_rows", 1)), int(val("v:layout_cols", 1))
    il, iw = val("v:insert_each_l", bb.xlen + 120), val("v:insert_each_w", bb.ylen + 120)
    gapc = val("v:insert_gap_mm", 60)
    cells = [((c - (cols - 1) / 2) * (il + gapc), (r - (rows - 1) / 2) * (iw + gapc)) for r in range(rows) for c in range(cols)]
    L, W = float(b["length_mm"]), float(b["width_mm"])
    hc, hd, tp = float(b.get("a_plate_mm") or 200), float(b.get("b_plate_mm") or 200), float(b.get("clamp_plates_mm") or rules("pattern_plate_mm"))
    big = 10 * max(bb.xlen, bb.ylen, bb.zlen)
    upper = cq.Solid.makeBox(big, big, big, cq.Vector(-big / 2, -big / 2, pl))
    cope = s.intersect(upper)
    drag = s.cut(upper)
    notes = shrinkage.notes(shr) + [f"Patterns = casting × {1 + shrink:g}, shrinkage {shr['label']}; machining allowance "
             f"{rules('machining_allowance_mm'):g} mm and draft {rules('pattern_draft_deg'):g}° to be added on the pattern where the "
             "casting drawing asks.", f"Parting plane at the largest cross-section ({pl:.1f} mm from the bottom)."]
    pm = _line(lines, "Cope pattern").get("grade") or "Aluminium 6061-T6"
    comps = []
    # match plate between the flasks; cope pattern on top, drag pattern below (mould closed: patterns shown in place)
    mp = Plate(L, W, tp)
    sd, se = rules("screw_d_mm"), rules("screw_edge_mm")
    for cx, cy in cells:
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            mp.hole(cx + dx * (bb.xlen / 2 - se) + L / 2, cy + dy * (bb.ylen / 2 - se) + W / 2, sd + 1, "thru", f"Ø{sd + 1:g} pattern screw")
    pd = _pillar_d(rules, W)
    pe = rules("pillar_edge_factor") * pd
    pins = [(-L / 2 + pe, 0.0), (L / 2 - pe, 0.0)]
    for (x, y) in pins:
        mp.hole(x + L / 2, y + W / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush')} flask pin bush seat")
    comps.append(mp.comp("Match plate", [(-L / 2, -W / 2, pl - tp / 2)], material=b.get("material") or pm, make=b.get("make") or "",
                         color="plate", notes=[f"Thickness {rules.text('plate_thk_tol')} mm, flatness {rules.text('plate_flatness')}"]))
    cb, db_ = cope.BoundingBox(), drag.BoundingBox()
    cope_s = cope.translate(cq.Vector(-cb.xmin, -cb.ymin, -cb.zmin))
    drag_s = drag.translate(cq.Vector(-db_.xmin, -db_.ymin, -db_.zmin))
    comps.append(Comp("Cope pattern", cope_s, [(cx + cb.xmin, cy + cb.ymin, cb.zmin + tp / 2) for cx, cy in cells], material=pm,
                      color="hard", size=(cb.xlen, cb.ylen, cb.zlen), drawing="solid",
                      notes=[f"Upper half of the casting above the parting plane, finish {rules.text('finish_pattern')}",
                             f"Pattern = casting × {1 + shrink:g} (shrinkage {shr['label']})"]))
    comps.append(Comp("Drag pattern", drag_s, [(cx + db_.xmin, cy + db_.ymin, db_.zmin - tp / 2) for cx, cy in cells], material=pm,
                      color="hard", size=(db_.xlen, db_.ylen, db_.zlen), drawing="solid",
                      notes=["Lower half of the casting below the parting plane", f"Finish {rules.text('finish_pattern')}",
                             f"Pattern = casting × {1 + shrink:g} (shrinkage {shr['label']})"]))
    # gating: sprue (cope), runner bar and ingate on the parting plane, riser on the top of the casting; sized by the Mould systems
    # formulas (stage 46: choke area by Bernoulli, gating ratio, riser by the modulus method), else by the Design rules
    from . import mould_systems
    facts = mould_systems.design_facts(part, s, cells, rows, cols, val, b, lines) | {"cope_h_mm": hc}
    systems = mould_systems.compute("foundry", facts, part.get("material") or "", part.get("mould_typed") or {})
    sv = lambda k, d: mould_systems.value(systems, k, d)
    wall = max(float(part.get("wall_mm") or 0), 4.0)
    spd, rw = sv("sprue_dia", rules("sprue_d_mm")), sv("runner_side", rules("runner_w_mm"))
    igw, igt = sv("ingate_width", rules("ingate_w_mm")), sv("ingate_thk", rw * 0.4)
    rd = sv("riser_dia", max(40.0, rules("riser_d_factor") * wall))
    sx = -(il / 2) + spd + 10
    gating, gdy = [], float((part.get("gate_place") or {}).get("dy") or 0)       # the ingate moved along its side, sprue and runner with it
    for cx, cy0 in cells:
        cy = cy0 + gdy
        gx = cx + sx
        sprue = cq.Solid.makeCylinder(spd / 2, hc - 10, cq.Vector(gx, cy, pl + tp / 2), cq.Vector(0, 0, 1))
        runner = _box(gx, cy - rw / 2, pl + tp / 2, cx - bb.xlen / 2 - igw * 0.2, cy + rw / 2, pl + tp / 2 + rw)
        ingate = _box(cx - bb.xlen / 2 - igw * 0.2, cy - igw / 2, pl + tp / 2, cx - bb.xlen / 2 + 3, cy + igw / 2, pl + tp / 2 + min(igt, rw))
        riser = cq.Solid.makeCylinder(rd / 2, max(rd * 1.5, 40), cq.Vector(cx, cy0, cb.zmax + tp / 2 - 2), cq.Vector(0, 0, 1))
        gating.append(sprue.fuse(runner).fuse(ingate).fuse(riser).clean())
    gl = _line(lines, "Gating & riser patterns")
    for k, g in enumerate(gating, start=1):
        gb = g.BoundingBox()
        comps.append(Comp(f"Gating & riser pattern {k}" if len(gating) > 1 else "Gating & riser pattern", g.translate(cq.Vector(-gb.xmin, -gb.ymin, -gb.zmin)),
                          [(gb.xmin, gb.ymin, gb.zmin)], material=gl.get("grade") or pm, color="std", size=(gb.xlen, gb.ylen, gb.zlen),
                          drawing="solid", notes=[f"Sprue Ø{spd:.1f}, runner {rw:.1f} × {rw:.1f}, ingate {igw:.1f} × {igt:.1f}, riser Ø{rd:.0f}"]))
    # core box: the region the casting encloses (open side down), when there is one
    core_line = _line(lines, "Core box")
    if (core_line.get("quantity") or 0) > 0:
        sp = split_core_cavity(shape, axis, shrink, bb.xlen + 60, bb.ylen + 60, 30,
                               close_mm=rules("side_hole_close_mm", 0.0), step_mm=rules("side_hole_step_mm", 1.0))
        for k, h in enumerate(sp.get("side_holes") or [], start=1):
            # stage 78d: a hole through a side wall of the casting: a small sand core of its own (core prints both ends)
            hb_ = h["core"].BoundingBox()
            prn = 15.0
            ux, uy = h["dir"]
            box = cq.Solid.makeBox(hb_.xlen + 2 * prn + (2 * prn if ux else 0), hb_.ylen + 2 * prn + (2 * prn if uy else 0),
                                   hb_.zlen + 2 * prn, cq.Vector(hb_.xmin - 2 * prn, hb_.ymin - 2 * prn, hb_.zmin - prn))
            shape_ = h["core"].fuse(cq.Solid.makeBox(hb_.xlen + (2 * prn if ux else 0), hb_.ylen + (2 * prn if uy else 0),
                                                     hb_.zlen, cq.Vector(hb_.xmin - (prn if ux else 0), hb_.ymin - (prn if uy else 0),
                                                                         hb_.zmin))).clean()
            sbox = box.cut(shape_)
            kb = sbox.BoundingBox()
            comps.append(Comp(f"Side core box {k}", sbox.translate(cq.Vector(-kb.xmin, -kb.ymin, -kb.zmin)),
                              [(L / 2 + 80, -W / 2 + 80 * k, pl - hd)], material=core_line.get("grade") or pm, color="hard",
                              size=(kb.xlen, kb.ylen, kb.zlen), drawing="solid",
                              notes=[f"Sand core of the hole through the side wall ({'X' if ux else 'Y'} side), core prints "
                                     f"{prn:g} mm both ends (stage 78d)", "Shown beside the flasks"]))
        if sp.get("side_holes"):
            notes.append(f"{len(sp['side_holes'])} hole(s) through the side walls: a sand core and core box each.")
        if sp["enclosed"] is not None:
            enc = sp["enclosed"]
            eb = enc.BoundingBox()
            box = cq.Solid.makeBox(eb.xlen + 60, eb.ylen + 60, eb.zlen + 30, cq.Vector(eb.xmin - 30, eb.ymin - 30, eb.zmin - 0.01))
            cbox = box.cut(enc)
            kb = cbox.BoundingBox()
            comps.append(Comp("Core box", cbox.translate(cq.Vector(-kb.xmin, -kb.ymin, -kb.zmin)), [(L / 2 + 80, -kb.ylen / 2, pl - hd)],
                              material=core_line.get("grade") or pm, color="hard", size=(kb.xlen, kb.ylen, kb.zlen), drawing="solid",
                              notes=["Forms the sand core of the region the casting encloses; split and vent by the pattern maker",
                                     "Shown beside the flasks"]))
            notes.append("Core box for the sand core of the inside of the casting (shown beside the flasks).")
        else:
            notes.append("No enclosed region found: the core box line of the tool BOM can be set to 0.")
    # flasks
    fw = rules("flask_wall_mm")
    for name, z, h in (("Cope flask", pl + tp / 2, hc), ("Drag flask", pl - tp / 2 - hd, hd)):
        frame = _box(0, 0, 0, L, W, h).cut(_box(fw, fw, -1, L - fw, W - fw, h + 1))
        comps.append(Comp(name, frame, [(-L / 2, -W / 2, z)], material="Steel (fabricated)", make=b.get("make") or "", color="shoe",
                          size=(L, W, h), drawing="solid", notes=[f"Wall {fw:g} mm; pin lugs at the ends"]))
    comps.append(Comp(f"Flask pin Ø{pd:g}", cq.Solid.makeCylinder(pd / 2, hc + hd + tp), [(x, y, pl - tp / 2 - hd) for x, y in pins], kind="std",
                      std=f"Flask pin Ø{pd:g} {rules.text('fit_pillar')}", size=(pd, pd, hc + hd + tp), color="std", drawing="none"))
    from . import mould_seats
    mould_seats.seats(comps)                    # the pins go through the flasks and the match plate
    comps.append(Comp("Casting (reference)", s, [(cx, cy, 0.0) for cx, cy in cells], kind="ref", size=(bb.xlen, bb.ylen, bb.zlen),
                      color="ref", drawing="none"))
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    notes.append(f"Flasks {L:.0f} × {W:.0f} mm, cope {hc:g} / drag {hd:g} mm, {len(cells)} pattern(s) on the match plate.")
    notes += mould_systems.notes(systems)
    # stage 78b: the poured metal of the feed system (sprue, runner, ingate, riser) for the shot 3D: the patterns stand on the
    # match plate (tp / 2 above the parting plane), the metal meets the casting at the parting plane
    feed = [("Sprue, runner, ingate and riser", g.translate(cq.Vector(0, 0, -tp / 2))) for g in gating]
    # stage 80 R6: where the metal enters each casting (the ingate mouth at the casting edge on the parting plane) and the
    # riser on its top, in cavity coordinates - Simulation 2 (gate_from 'design') and Fix mould design use them
    gates = [{"cell": (cx, cy), "x": round(-bb.xlen / 2, 2), "y": gdy, "z": round(pl, 2), "kind": "ingate"} for cx, cy in cells]
    risers = [{"cell": (cx, cy), "x": 0.0, "y": 0.0, "z": round(bb.zmax, 2), "d_mm": round(rd, 1), "h_mm": round(max(rd * 1.5, 40), 1),
               "kind": "riser"} for cx, cy in cells]
    return {"feed": feed, "systems": systems, "ops": ops, "gates": gates, "risers": risers, "pl": pl, "name": f"Pattern equipment · {len(cells)} pattern{'s' if len(cells) > 1 else ''}", "key": "pattern", "components": order,
            "notes": notes, "shut_height": round(hc + hd + tp, 1), "die_set": f"{b.get('series', '')} {b.get('size_code', '')} {L:.0f} × {W:.0f}",
            "rules_are_examples": rules.is_example, "part_type": "foundry", "shrinkage": shr}
