"""Part 3D corrections from Simulation 1 (roadmap stage 79): the geometry.

Each finder reads the exact 3D model (B-rep) and returns the features that break a design rule; each fixer changes the
model for one feature and is checked (one valid solid, the cut or added material where it should be). What a rule cannot
change, or a change that does not come out clean, goes on the list for CAD with the reason.

    fillet      sharp inside corners (two faces meeting at a concave edge with no radius): radius = factor x wall
                (at least the minimum) - plastic, die casting, EPS, blow, foundry, forging
    hole        sheet metal: a round hole closer than k x t to an edge, or k x t + R to a bend, moved away just enough
    box_corner  drawn box: the vertical corner radius raised to the smallest radius the crack check passes (the wall
                profile is turned about the new corner axis: floor, bottom radius and wall stay as they are)
    rib         straight rib thicker than ratio x wall: both side faces moved in (rib height and position kept)
    wall        flat wall pair thinner than thin_ratio x wall or thicker than sink_ratio x wall: the inside face moved to
                the nominal wall (the outside face, the visible side, stays)
    core        solid boss: cored from its top, leaving the nominal wall; boss with a hole: outside made smaller, leaving
                the nominal wall round the hole; solid block: pocket from its open face, leaving the nominal wall

The size rules are Parameters rows (PARAMETERS, EXAMPLE until replaced); nothing here is a hidden constant except the
geometric tolerances of the model checks.
"""

from __future__ import annotations

import math
import time

import cadquery as cq
import numpy as np

from . import master_data

MOULDED = ("plastic", "die_casting", "eps", "blow", "foundry")
FILLET_TYPES = MOULDED + ("forging",)

# Parameters rows (part type, name): value, unit, description - added by seed() when missing; the value is the fall-back
PARAMETERS = {
    **{(pt, "fix_fillet_wall_factor"): (0.5, "x wall", "Part 3D correction: inside corner fillet radius = this x nominal wall")
       for pt in MOULDED},
    **{(pt, "fix_fillet_min_mm"): (0.5, "mm", "Part 3D correction: smallest inside corner fillet radius") for pt in MOULDED},
    ("forging", "fix_fillet_wall_factor"): (0.0, "x wall", "Part 3D correction: a forging has no nominal wall - the fillet is fix_fillet_min_mm"),
    ("forging", "fix_fillet_min_mm"): (3.0, "mm", "Part 3D correction: inside corner fillet radius of a forging (metal flow, die life)"),
    **{(pt, "fix_sharp_turn_deg"): (20.0, "°", "Part 3D correction: two faces that turn by more than this at an inside edge "
                                               "with no radius = sharp inside corner") for pt in FILLET_TYPES},
    ("sheet_metal", "fix_hole_edge_t_factor"): (2.0, "x t", "Part 3D correction: a hole edge at least this x t from the edge of the sheet"),
    ("sheet_metal", "fix_hole_bend_t_factor"): (2.0, "x t", "Part 3D correction: a hole edge at least this x t + inside bend radius from a bend"),
    ("sheet_metal", "fix_corner_step_mm"): (0.5, "mm", "Part 3D correction: box corner radius raised in steps of this until the crack check passes"),
    ("plastic", "fix_rib_wall_ratio"): (0.6, "x wall", "Part 3D correction: rib thickness at most this x nominal wall (sink mark)"),
    ("die_casting", "fix_rib_wall_ratio"): (0.8, "x wall", "Part 3D correction: rib thickness at most this x nominal wall (porosity)"),
    **{(pt, "fix_block_plate_ratio"): (4.0, "x", "Part 3D correction: a thick section is a solid block (cored) when its smaller "
                                                   "side is at most this x its depth; wider = a thick wall (made thinner)")
       for pt in ("plastic", "die_casting")},
    **{(pt, "fix_time_max_s"): (180.0, "s", "Part 3D correction: longest time the software works on the corrections of one part; "
                                            "what is not made by then goes on the list for CAD")
       for pt in FILLET_TYPES + ("sheet_metal",)},
}

TOL = 1e-3
TIME_UP = " (time limit reached: Parameters, fix_time_max_s)"


class CorrectError(ValueError):
    pass


def seed() -> int:
    """Add the Parameters rows that are missing (existing rows are never changed)."""
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    n = 0
    for (pt, k), (v, u, desc) in PARAMETERS.items():
        if (pt, k) not in have:
            sheets["Parameters"].append({"part_type": pt, "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            n += 1
    if n:
        master_data.write(sheets)
    return n


def param(part_type: str, name: str) -> float:
    v = master_data.parameters(part_type).get(name)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if (part_type, name) not in PARAMETERS:
        raise CorrectError(f"Master data → Parameters has no '{name}' for part type {part_type}.")
    return float(PARAMETERS[(part_type, name)][0])


# ---------- small geometry helpers ----------

def solid(shape):
    """The one solid of a model (a STEP file or a CadQuery result is often a compound holding it: OpenCascade booleans
    on the compound gave wrong volumes)."""
    sol = [x for x in shape.Solids() if x.Volume() > 1e-6]
    if len(sol) != 1:
        raise CorrectError(f"the model has {len(sol)} bodies: the 3D corrections work on one solid part")
    return sol[0]


def _v(p) -> np.ndarray:
    return np.array(p.toTuple() if hasattr(p, "toTuple") else p, float)


def _unit(x) -> np.ndarray:
    x = np.asarray(x, float)
    n = np.linalg.norm(x)
    return x / n if n > 1e-12 else x


def _kept(shape, name: str, make):
    """An OpenCascade tool of the solid, made once and kept with it (made again for every point it took most of the time)."""
    kept = shape.__dict__.setdefault("_dtc_tools", {})
    if name not in kept:
        kept[name] = make(shape.wrapped)
    return kept[name]


def _inside(shape, p) -> bool:
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN
    k = _kept(shape, "inside", BRepClass3d_SolidClassifier)
    k.Perform(gp_Pnt(*map(float, p)), 1e-4)
    return bool(k.State() == TopAbs_IN or k.IsOnAFace())


def _plane(f):
    """(point, outward unit normal) of a planar face."""
    return _v(f.Center()), _unit(_v(f.normalAt()))


def _common_volume(a, b) -> float:
    """Volume of a ∩ b, worked out as b ∩ a (b = the small tool): part ∩ tool came out double on a shelled part."""
    try:
        return float(b.intersect(a).Volume())
    except Exception:  # noqa: BLE001 - OpenCascade boolean failure
        return -1.0


def _one_solid(s, ref_volume: float, change_max: float = 0.5):
    sol = [x for x in s.Solids() if x.Volume() > 1e-6]
    if len(sol) != 1:
        raise CorrectError(f"the changed model came out as {len(sol)} bodies")
    s = sol[0]
    if not s.isValid():
        raise CorrectError("the changed model is not a valid solid")
    if abs(s.Volume() - ref_volume) > change_max * ref_volume:
        raise CorrectError("the changed model differs too much from the original")
    return s


def _cut_inside(shape, tool, what: str):
    """shape − tool, where the tool must lie in the material (else the change would open the part somewhere else)."""
    v = tool.Volume()
    if v <= 1e-9:
        raise CorrectError(f"{what}: nothing to remove")
    if _common_volume(shape, tool) < 0.98 * v:
        raise CorrectError(f"{what}: the material to remove is not all inside the part (another feature is in the way)")
    return _one_solid(shape.cut(tool).clean(), shape.Volume())


def _add_outside(shape, tool, what: str):
    """shape ∪ tool, where the tool must lie in empty space (only touching the part)."""
    v = tool.Volume()
    if v <= 1e-9:
        raise CorrectError(f"{what}: nothing to add")
    if _common_volume(shape, tool) > 0.02 * v:
        raise CorrectError(f"{what}: the material to add runs into another feature")
    return _one_solid(shape.fuse(tool).clean(), shape.Volume())


def _neighbours(shape) -> dict:
    """face hash -> set of hashes of the faces sharing an edge with it."""
    by_edge: dict = {}
    for f in shape.Faces():
        for e in f.Edges():
            by_edge.setdefault(e.hashCode(), set()).add(f.hashCode())
    out: dict = {}
    for fs in by_edge.values():
        for a in fs:
            out.setdefault(a, set()).update(fs - {a})
    return out


def _edge_faces(shape) -> dict:
    """edge hash -> (edge, [faces])."""
    out: dict = {}
    for f in shape.Faces():
        for e in f.Edges():
            out.setdefault(e.hashCode(), (e, []))[1].append(f)
    return out


def _depth(shape, p, d, reach: float) -> float:
    """Length of material from point p (on the surface) along direction d."""
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

    def make(wrapped):
        k = IntCurvesFace_ShapeIntersector()
        k.Load(wrapped, 1e-6)
        return k
    q0 = np.asarray(p, float) + 1e-3 * d
    ray = _kept(shape, "ray", make)
    ray.Perform(gp_Lin(gp_Pnt(*map(float, q0)), gp_Dir(*map(float, d))), 0.0, float(reach))
    if not ray.IsDone():
        return 0.0
    stops = sorted({0.0, *(round(float(ray.WParameter(i)), 6) for i in range(1, ray.NbPnt() + 1))})
    depth = 0.0
    for a, b in zip(stops, stops[1:]):                      # from face to face: the material ends where the middle is empty
        if not _inside(shape, q0 + (a + b) / 2 * d):
            if a < 0.05 and not depth:                      # the ray starts in a gap thinner than the tolerance
                continue
            break
        depth += b - a
    return depth + 1e-3 if depth else 0.0


# ---------- 1. sharp inside corners ----------

def _into(face, n, e) -> np.ndarray:
    """Direction in the face, square to its edge e, that points into the face (e as it runs round this face; n = outward normal)."""
    from OCP.TopAbs import TopAbs_REVERSED
    along = _v(e.positionAt(0.505)) - _v(e.positionAt(0.495))
    return _unit(np.cross(n, -along if e.wrapped.Orientation() == TopAbs_REVERSED else along))


def sharp_edges(shape, turn_deg: float) -> list:
    """Concave edges with no radius: the faces turn by more than turn_deg there, each rising out of the other.

    Read from the two faces alone. Before 30 Dec 2026 two points beside every edge were tested against the whole solid,
    which is slow on a large part (same corners found on 24 sample parts)."""
    out = []
    cos_lim = math.cos(math.radians(turn_deg))
    sides: dict = {}
    for f in shape.Faces():
        for e in f.Edges():
            sides.setdefault(e.hashCode(), []).append((e, f))
    for pair in sides.values():
        if len(pair) != 2 or pair[0][0].Length() < 0.05:
            continue
        (e, f1), (_, f2) = pair
        p = _v(e.positionAt(0.5))
        try:
            n1 = _unit(_v(f1.normalAt(cq.Vector(*p))))
            n2 = _unit(_v(f2.normalAt(cq.Vector(*p))))
        except Exception:  # noqa: BLE001
            continue
        if float(n1 @ n2) > cos_lim:
            continue                              # tangent or nearly flat: already rounded
        if float(_into(f1, n1, e) @ n2) > 1e-6:
            out.append(e)
    return out


def _groups(edges: list) -> list[list]:
    """The edges in chains that share a corner: a chain is rounded together."""
    at: dict = {}
    for k, e in enumerate(edges):
        for v in e.Vertices():
            at.setdefault(v.hashCode(), []).append(k)
    todo, out = set(range(len(edges))), []
    while todo:
        chain, new = [], [min(todo)]
        todo.discard(new[0])
        while new:
            k = new.pop()
            chain.append(k)
            for v in edges[k].Vertices():
                for j in at[v.hashCode()]:
                    if j in todo:
                        todo.discard(j)
                        new.append(j)
        out.append([edges[k] for k in chain])
    return out


def _halves(edges: list) -> list[list]:
    """Two halves of the edges, whole chains kept together while there are two or more."""
    chains = _groups(edges)
    if len(chains) == 1:
        chains = [[e] for e in chains[0]]
    half, first, rest = len(edges) / 2, [], []
    for c in chains:
        (first if len(first) < half and (not first or len(first) + len(c) <= half + 1) else rest).extend(c)
    return [first, rest] if rest else [first[:len(first) // 2], first[len(first) // 2:]]


def fix_fillets(shape, radius: float, turn_deg: float, until: float | None = None):
    """(new shape, filleted edges, edges left for CAD) - all at once, else in halves until the corners that cannot take the
    radius stand alone; until = time.monotonic() at which it stops with what is made.

    Before 30 Dec 2026 it went edge by edge and looked through the whole part before each one: an output pack of a part with many
    ribs stood at "List for CAD" (33 %) for a day."""
    edges = sharp_edges(shape, turn_deg)
    if not edges:
        raise CorrectError("no sharp inside corner")
    v0 = shape.Volume()
    try:
        return _one_solid(shape.fillet(radius, edges), v0), len(edges), 0
    except Exception:  # noqa: BLE001 - one edge spoils the whole set: go one by one
        pass
    s, done = shape, 0
    todo = _halves(edges) if len(edges) > 1 else []
    while todo and (until is None or time.monotonic() < until):
        group = todo.pop(0)
        here = _same_edges(s, group)                 # an edge an earlier round changed is not touched again
        if not here:
            continue
        try:
            s = _one_solid(s.fillet(radius, here), v0)
            done += len(here)
        except Exception:  # noqa: BLE001
            if len(here) > 1:
                todo = _halves(here) + todo
    if not done:
        raise CorrectError(f"the fillet R{radius:g} could not be made on any of the {len(edges)} sharp inside corners"
                           + (TIME_UP if todo else ""))
    return s, done, len(sharp_edges(s, turn_deg))


def _same_edges(shape, edges: list) -> list:
    """The edges of the shape that are still where the given edges were (same middle)."""
    now = shape.Edges()
    mid = np.array([_v(e.positionAt(0.5)) for e in now])
    out = []
    for e in edges:
        gap = np.linalg.norm(mid - _v(e.positionAt(0.5)), axis=1)
        k = int(gap.argmin())
        if gap[k] < 1e-3:
            out.append(now[k])
    return out


# ---------- 2. sheet metal: holes near an edge or a bend ----------

def _round_holes(shape, t: float) -> list[dict]:
    out = []
    for f in shape.Faces():
        if f.geomType() != "CYLINDER":
            continue
        a, o, r = _cyl(f)
        bb = f.BoundingBox()
        length = abs(a[0]) * bb.xlen + abs(a[1]) * bb.ylen + abs(a[2]) * bb.zlen
        if abs(length - t) > 0.05 * t + 0.01:
            continue
        mid = _v(f.Center())
        if np.linalg.norm(mid - o - ((mid - o) @ a) * a) > 0.5 * r:
            continue                               # part of a cylinder (bend, slot end), not a whole hole
        centre = o + ((mid - o) @ a) * a
        out.append({"centre": centre, "axis": a, "r": r, "face": f})
    return out


def _sheet_face_of(shape, hole) -> object | None:
    """The flat face of the sheet that the hole goes through (normal along the hole, the hole's circle in its edges)."""
    for f in shape.Faces():
        if f.geomType() != "PLANE":
            continue
        pt, n = _plane(f)
        if abs(abs(n @ hole["axis"]) - 1) > 1e-3:
            continue
        for w in f.innerWires():
            wc = _v(w.Center())
            if np.linalg.norm((wc - hole["centre"]) - ((wc - hole["centre"]) @ n) * n) < 0.05 * hole["r"] + 0.01:
                return f
    return None


def _face_poly(f, origin, e1, e2):
    """The face seen in its own plane (2D, origin and axes e1 e2), from its triangles."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    vs, tris = f.tessellate(0.05, 0.3)
    q = [((_v(v) - origin) @ e1, (_v(v) - origin) @ e2) for v in vs]
    return unary_union([Polygon([q[i] for i in t]).buffer(1e-6) for t in tris])


def _basis(n):
    e1 = _unit(np.cross(n, [1, 0, 0] if abs(n[0]) < 0.9 else [0, 1, 0]))
    return e1, np.cross(n, e1)


def _boundary(shape, face, t: float, bend_r: float) -> list[dict]:
    """Points along the outer edges of the face, each marked 'bend' (shared with a bend cylinder) or 'edge'."""
    ef = _edge_faces(shape)
    out = []
    for e in face.outerWire().Edges():
        others = [g for g in ef.get(e.hashCode(), (None, []))[1] if not g.isSame(face)]
        kind = "edge"
        for g in others:
            if g.geomType() == "CYLINDER":
                kind = "bend"                 # the bend zone starts here: the rule counts from its inside radius
            elif g.geomType() == "PLANE" and abs(_plane(g)[1] @ _plane(face)[1]) < 0.99:
                c_g, n_g = _plane(g)          # a sharp bend: the face met is another leg of the sheet (t of material behind it)
                bb = shape.BoundingBox()
                if abs(_depth(shape, c_g, -n_g, max(bb.xlen, bb.ylen, bb.zlen) + 10) - t) < 0.05 * t + 0.01:
                    kind = "bend"
        n = max(4, min(400, int(e.Length() / 0.5)))
        for k in range(n + 1):
            out.append({"p": _v(e.positionAt(k / n)), "kind": kind, "r": bend_r if kind == "bend" else 0.0})
    return out


def hole_problems(shape, t: float, bend_r: float, k_edge: float, k_bend: float) -> list[dict]:
    """Holes whose edge is too close to the sheet edge, another hole or a bend: where to move them (or why not)."""
    holes = _round_holes(shape, t)
    out = []
    for i, h in enumerate(holes):
        face = _sheet_face_of(shape, h)
        if face is None:
            continue
        pt, n = _plane(face)
        e1, e2 = _basis(n)
        to2 = lambda p: np.array([(np.asarray(p) - pt) @ e1, (np.asarray(p) - pt) @ e2])  # noqa: E731
        pts = [b | {"q": to2(b["p"])} for b in _boundary(shape, face, t, bend_r)]
        for j, o in enumerate(holes):         # the other holes of the same face count as edges
            if j != i and abs((o["centre"] - pt) @ n) < 2 * t and _sheet_face_of(shape, o) is not None \
                    and _sheet_face_of(shape, o).isSame(face):
                c2 = to2(o["centre"])
                pts += [{"q": c2 + o["r"] * np.array([math.cos(a), math.sin(a)]), "kind": "edge", "r": 0.0}
                        for a in np.linspace(0, 2 * math.pi, 48, endpoint=False)]
        need = lambda b: (k_bend * t + b["r"]) if b["kind"] == "bend" else k_edge * t  # noqa: E731
        c = to2(h["centre"])

        def worst(c):
            w = None
            for b in pts:
                gap = float(np.linalg.norm(b["q"] - c)) - h["r"]
                short = need(b) - gap
                if short > 1e-3 and (w is None or short > w[0]):
                    w = (short, b, gap)
            return w
        w0 = worst(c)
        if w0 is None:
            continue
        from shapely.geometry import Point
        poly = _face_poly(face, pt, e1, e2).union(Point(*c).buffer(h["r"] + 1e-3, 64))   # the old hole is filled
        c_new, ok = c.copy(), False
        for _ in range(12):
            w = worst(c_new)
            if w is None:
                ok = True
                break
            c_new = c_new + _unit(c_new - w[1]["q"]) * (w[0] + 0.05)
        if ok and not poly.buffer(1e-3).contains(Point(*c_new).buffer(h["r"], 64)):
            ok = False
        new3 = pt + c_new[0] * e1 + c_new[1] * e2 + ((h["centre"] - pt) @ n) * n
        out.append({"no": i + 1, "d": 2 * h["r"], "centre": h["centre"], "axis": h["axis"], "r": h["r"], "face_pt": pt, "n": n,
                    "gap": w0[2], "need": need(w0[1]), "near": w0[1]["kind"], "fixable": ok, "to": new3,
                    "move_mm": float(np.linalg.norm(c_new - c)) if ok else None})
    return out


def fix_hole(shape, h: dict, t: float):
    """Fill the hole and drill it again at its new place."""
    n, r = h["n"], h["r"]
    base = h["centre"] - ((h["centre"] - h["face_pt"]) @ n) * n        # the hole's centre on the face plane
    plug = cq.Solid.makeCylinder(r, t, cq.Vector(*base), cq.Vector(*(-n)))
    s = _one_solid(shape.fuse(plug).clean(), shape.Volume())
    to = h["to"] - ((h["to"] - h["face_pt"]) @ n) * n + n * t
    drill = cq.Solid.makeCylinder(r, 3 * t, cq.Vector(*to), cq.Vector(*(-n)))
    return _one_solid(s.cut(drill).clean(), shape.Volume())


# ---------- 3. drawn box: vertical corner radius ----------

def box_corners(shape, t: float, depth: float) -> list[dict]:
    """Vertical corners of a drawn box: (axis, centre, inside radius, the two wall directions)."""
    from . import part_fix
    if depth <= 0:
        return []
    bb = shape.BoundingBox()
    ext = (bb.xlen, bb.ylen, bb.zlen)
    ax = min(range(3), key=lambda i: ext[i])
    out = []
    for b in part_fix.bends(shape, t):
        if abs(b["axis"][ax]) > 0.95 and b["a1"] - b["a0"] > 0.3 * depth:
            out.append(b)
    return out


def fix_box_corner(shape, b: dict, new_r: float, t: float):
    """Turn the wall profile next to the corner about the new corner axis (inside radius new_r)."""
    from .part_fix import _sector
    a, o, r, th, u1, u2 = b["axis"], b["centre"], b["r"], b["theta"], b["u1"], b["u2"]
    if new_r <= r + 1e-6:
        raise CorrectError("the corner radius is already at least the radius needed")
    m = _unit(u1 + u2)
    o2 = o + m * (r - new_r) / math.cos(th / 2)
    bb = shape.BoundingBox()
    big = 2 * max(bb.xlen, bb.ylen, bb.zlen) + 10
    ends = [(np.array([bb.xmin, bb.ymin, bb.zmin]) - o) @ a, (np.array([bb.xmax, bb.ymax, bb.zmax]) - o) @ a]
    lo, hi = min(ends) - 5, max(ends) + 5
    reach = (new_r + t) * 4 + 20

    def profile(origin, u):
        """The section of the part in the half plane from the axis (origin, a) along u, as a face."""
        p0 = origin + a * lo
        pts = [p0, p0 + u * reach, p0 + u * reach + a * (hi - lo), p0 + a * (hi - lo)]
        sheet = cq.Face.makeFromWires(cq.Wire.makePolygon([cq.Vector(*q) for q in pts], close=True))
        sec = sheet.intersect(shape)                  # face ∩ solid (OpenCascade gives nothing the other way round)
        fs = sec.Faces()
        if not fs:
            raise CorrectError("no wall section next to the corner")
        return fs

    def turned(origin, faces, ang):
        out = None
        for f in faces:
            ax_end = origin + a if ang >= 0 else origin - a       # a negative turn: the same turn about the reversed axis
            s = cq.Solid.revolve(f, abs(ang), cq.Vector(*origin), cq.Vector(*ax_end))
            out = s if out is None else out.fuse(s)
        return out

    # the sense of turning from u1 to u2 about a
    sign = 1.0 if float(np.cross(u1, u2) @ a) >= 0 else -1.0
    ang = math.degrees(th) * sign
    # check: the old corner is a pure turn of the wall profile (nothing else in the corner, e.g. a hole in the floor)
    old_zone = _sector(o, a, u1, u2, 0, reach, lo, hi)
    mid = profile(o, _unit(u1 + u2))                  # the profile in the middle of the corner, turned both ways
    old_turn = turned(o, mid, ang / 2).fuse(turned(o, mid, -ang / 2))
    if abs(_common_volume(shape, old_zone) - old_turn.Volume()) > 0.02 * old_turn.Volume() + 1.0:
        raise CorrectError("the corner holds other features (hole, rib, boss): change its radius in CAD")
    zone = _sector(o2, a, u1, u2, 0, reach * 2, lo, hi)
    new_turn = turned(o2, profile(o2, u1), ang)
    s = shape.cut(zone).fuse(new_turn).clean()
    return _one_solid(s, shape.Volume(), 0.2)


def radius_needed(feature: str, var: str, r_now: float, extra: dict, material: str, step: float, r_max: float) -> float | None:
    """Smallest radius `var` (in steps above r_now) for which the crack rule of `feature` passes; None if none up to r_max."""
    from . import crack_check, formula, mould_db
    params = {k: float(v) for k, v in master_data.parameters("sheet_metal").items() if isinstance(v, (int, float))}
    menv, _, _ = crack_check.material_env(material)
    rule = next((r for r in mould_db.tables().get("crack_rules") or [] if r["feature"] == feature), None)
    if rule is None:
        return None
    env = params | menv | extra
    r = math.ceil((r_now + 1e-6) / step) * step
    while r <= r_max + 1e-9:
        e = env | {var: r}
        if float(formula.evaluate(rule["value_formula"], e)) <= float(formula.evaluate(rule["limit_formula"], e)):
            return round(r, 3)
        r += step
    return None


def corner_radius_needed(r_now: float, depth: float, t: float, material: str, step: float, r_max: float) -> float | None:
    """Smallest inside corner radius (in steps) for which the crack check of the corner passes; None if none below r_max."""
    return radius_needed("corner", "corner_r", r_now, {"t": t, "draw_depth": depth}, material, step, r_max)


# ---------- 4/5. ribs and walls: pairs of parallel flat faces with the material between them ----------

def _overlap(fa, fb, n, seen: dict | None = None) -> float:
    """Area of fa and fb seen along n (shapely), as a share of the smaller face."""
    from shapely.geometry import Polygon
    e1, e2 = _basis(n)
    seen = {} if seen is None else seen

    def poly(f):                      # the face's own triangles: holes and edge order need no care
        from shapely.ops import unary_union
        key = (f.hashCode(), tuple(np.round(n, 9)))
        if key not in seen:
            seen[key] = _poly(f, unary_union)
        return seen[key]

    def _poly(f, unary_union):
        vs, tris = f.tessellate(0.1, 0.5)
        q = [(v.toTuple()[0] * e1[0] + v.toTuple()[1] * e1[1] + v.toTuple()[2] * e1[2],
              v.toTuple()[0] * e2[0] + v.toTuple()[1] * e2[1] + v.toTuple()[2] * e2[2]) for v in vs]
        return unary_union([Polygon([q[i] for i in t]).buffer(1e-6) for t in tris])
    try:
        pa, pb = poly(fa), poly(fb)
        common = pa.intersection(pb).area
        return float(common / max(min(pa.area, pb.area), 1e-9)), float(common / max(pa.area, pb.area, 1e-9))
    except Exception:  # noqa: BLE001
        return 0.0, 0.0


def flat_pairs(shape, max_gap: float, min_area: float) -> list[dict]:
    """Pairs of flat faces facing away from each other, parallel, the material between them, at most max_gap apart."""
    faces = [f for f in shape.Faces() if f.geomType() == "PLANE" and f.Area() >= min_area]
    nb = _neighbours(shape)
    out, seen = [], {}
    planes = [_plane(f) for f in faces]
    centres, normals = np.array([p[0] for p in planes]).reshape(-1, 3), np.array([p[1] for p in planes]).reshape(-1, 3)
    for i, fa in enumerate(faces):
        ca, na = planes[i]
        gaps = (ca - centres) @ na                    # fa's outside faces away from fb: the material lies between them
        for j in np.flatnonzero((normals @ na <= -0.999) & (gaps > TOL) & (gaps <= max_gap)):
            if j <= i:
                continue
            fb, cb, gap = faces[j], planes[j][0], float(gaps[j])
            ov_small, ov_big = _overlap(fa, fb, na, seen)
            if ov_small < 0.6:
                continue
            if not _inside(shape, (ca + cb) / 2):
                continue
            common = nb.get(fa.hashCode(), set()) & nb.get(fb.hashCode(), set())
            out.append({"a": fa, "b": fb, "gap": gap, "common": len(common), "n": na, "overlap_big": ov_big})
    return out


def ribs(shape, wall: float, ratio: float) -> list[dict]:
    """Straight ribs (two side faces sharing a top and the face they stand on) thicker than ratio x wall."""
    out = []
    for p in flat_pairs(shape, 3 * wall + 1, 0.5 * wall * wall):
        if p["common"] < 2:
            continue
        ha = max(p["a"].BoundingBox().xlen, p["a"].BoundingBox().ylen, p["a"].BoundingBox().zlen)
        if ha < 2 * p["gap"]:
            continue                                  # a short stub, not a rib
        if p["gap"] > ratio * wall * 1.02:
            out.append(p | {"target": round(ratio * wall, 3)})
    return out


def fix_rib(shape, p: dict, target: float):
    """Both side faces moved in by half the difference."""
    d = (p["gap"] - target) / 2
    if d <= TOL:
        raise CorrectError("the rib is already thin enough")
    s = shape
    for f in (p["a"], p["b"]):
        _, n = _plane(f)
        cur = next((g for g in s.Faces() if g.geomType() == "PLANE" and np.linalg.norm(_v(g.Center()) - _v(f.Center())) < 1e-3), None)
        if cur is None:
            raise CorrectError("the rib face was changed by an earlier correction")
        slab = cq.Solid.extrudeLinear(cur, cq.Vector(*(-n * d)))
        s = _cut_inside(s, slab, "rib")
    return s


def walls(shape, wall: float, thin_ratio: float, sink_ratio: float, plate_ratio: float, opening: np.ndarray | None) -> list[dict]:
    """Flat wall pairs (no rib) thinner than thin_ratio x wall or thicker than sink_ratio x wall, plate-like."""
    out = []
    bb = shape.BoundingBox()
    centre = np.array([bb.center.x, bb.center.y, bb.center.z])
    for p in flat_pairs(shape, max(sink_ratio * wall * 6, 3 * wall), 4 * wall * wall):
        if p["common"] >= 2 or p["overlap_big"] < 0.5:
            continue                                  # a rib, or a small face over a large one (rib top over the floor)
        g = p["gap"]
        if thin_ratio * wall <= g <= sink_ratio * wall:
            continue
        fb = p["a"].BoundingBox()
        dims = sorted((fb.xlen, fb.ylen, fb.zlen))[1:]
        if g > sink_ratio * wall and min(dims) <= plate_ratio * g:
            continue                                  # chunky: a solid block (cored), not a wall
        # the face that moves: the one on the inside of the part (its outward normal points towards the middle)
        a_in = float(_plane(p["a"])[1] @ (centre - _v(p["a"].Center()))) > float(_plane(p["b"])[1] @ (centre - _v(p["b"].Center())))
        out.append(p | {"inner": p["a"] if a_in else p["b"], "kind": "thin" if g < thin_ratio * wall else "thick"})
    return out


def fix_wall(shape, p: dict, wall: float):
    f = p["inner"]
    c, n = _plane(f)
    cur = next((g for g in shape.Faces() if g.geomType() == "PLANE" and np.linalg.norm(_v(g.Center()) - c) < 1e-3), None)
    if cur is None:
        raise CorrectError("the wall face was changed by an earlier correction")
    d = wall - p["gap"]
    if d > 0:
        return _add_outside(shape, cq.Solid.extrudeLinear(cur, cq.Vector(*(n * d))), "thicker wall")
    return _cut_inside(shape, cq.Solid.extrudeLinear(cur, cq.Vector(*(n * d))), "thinner wall")


# ---------- 6. coring: bosses and solid blocks ----------

def _cyl(f):
    from .part_fix import _cyl as cyl
    a, o, r = cyl(f)
    return _unit(a), o, r


def bosses(shape, wall: float, sink_ratio: float) -> list[dict]:
    """Round bosses (a whole outside cylinder with a flat top) whose wall (solid: diameter) is above sink_ratio x wall."""
    cyl = [f for f in shape.Faces() if f.geomType() == "CYLINDER"]
    out = []
    for f in cyl:
        a, o, r = _cyl(f)
        mid = _v(f.Center())
        if np.linalg.norm(mid - o - ((mid - o) @ a) * a) > 0.5 * r:
            continue                                   # not a whole cylinder
        pm = _v(f.positionAt(0.5, 0.5)) if hasattr(f, "positionAt") else mid
        radial = _unit(pm - o - ((pm - o) @ a) * a)
        if float(_v(f.normalAt(cq.Vector(*pm))) @ radial) < 0:
            continue                                   # a hole (material outside the cylinder)
        ts = [float((_v(v) - o) @ a) for v in f.Vertices()]
        if len(ts) < 2 or max(ts) - min(ts) < TOL:
            continue
        t0, t1 = min(ts), max(ts)
        length = t1 - t0
        hole = None
        for g in cyl:
            if g is f:
                continue
            a2, o2, r2 = _cyl(g)
            if r2 < r - 1e-3 and abs(abs(a2 @ a) - 1) < 1e-3 and np.linalg.norm((o2 - o) - ((o2 - o) @ a) * a) < 1e-3:
                hole = r2 if hole is None else max(hole, r2)
        rp = o + radial * (r + (hole or 0.0)) / 2           # a point in the boss wall (a screw boss is empty on its axis)
        top = None
        for t_end, sgn in ((t1, 1.0), (t0, -1.0)):
            if not _inside(shape, rp + a * (t_end + sgn * 0.05)) and _inside(shape, rp + a * (t_end - sgn * 0.05 * min(1, length))):
                top = (t_end, sgn)
                break
        if top is None:
            continue
        thick = (r - hole) if hole else 2 * r
        if thick > sink_ratio * wall + 1e-6:
            out.append({"axis": a, "centre": o, "r": r, "hole_r": hole, "top_t": top[0], "sense": top[1], "length": length,
                        "thick": thick})
    return out


def fix_boss(shape, b: dict, wall: float):
    a, o, r = b["axis"], b["centre"], b["r"]
    top = o + a * b["top_t"]
    down = -a * b["sense"]
    if b["hole_r"]:
        r_new = b["hole_r"] + wall
        if r_new >= r - TOL:
            raise CorrectError("the boss wall is already the nominal wall")
        ring = (cq.Solid.makeCylinder(r + 0.01, b["length"], cq.Vector(*top), cq.Vector(*down))
                .cut(cq.Solid.makeCylinder(r_new, b["length"], cq.Vector(*top), cq.Vector(*down))))
        # the ring stands outside the boss's own cylinder by 0.01 mm: only what is boss material is checked
        inner = ring.intersect(cq.Solid.makeCylinder(r, b["length"], cq.Vector(*top), cq.Vector(*down)))
        if _common_volume(shape, inner) < 0.98 * inner.Volume():
            raise CorrectError("the boss is joined to another feature: make it smaller in CAD")
        return _one_solid(shape.cut(ring).clean(), shape.Volume())
    r_core = r - wall
    if r_core <= TOL:
        raise CorrectError("the boss is too small to core")
    core = cq.Solid.makeCylinder(r_core, b["length"], cq.Vector(*top), cq.Vector(*down))
    return _cut_inside(shape, core, "boss core")


def blocks(shape, wall: float, sink_ratio: float, plate_ratio: float, opening: np.ndarray) -> list[dict]:
    """Solid blocks: a flat face square to the opening direction with nothing on it, the material under it deeper than
    sink_ratio x wall, and chunky (its smaller side at most plate_ratio x the depth)."""
    out = []
    bb = shape.BoundingBox()
    reach = 2 * max(bb.xlen, bb.ylen, bb.zlen) + 10
    for f in shape.Faces():
        if f.geomType() != "PLANE" or f.innerWires():
            continue
        if all(e.geomType() == "CIRCLE" for e in f.outerWire().Edges()):
            continue                                   # the round top of a boss: the boss rule cores it
        c, n = _plane(f)
        if abs(abs(n @ opening) - 1) > 1e-3:
            continue
        fb = f.BoundingBox()
        dims = sorted((fb.xlen, fb.ylen, fb.zlen))[1:]
        if min(dims) <= 2 * wall + 1:
            continue
        depth = _depth(shape, c, -n, reach)
        if depth <= sink_ratio * wall or min(dims) > plate_ratio * depth:
            continue
        out.append({"face": f, "centre": c, "n": n, "depth": depth, "size": dims})
    return out


def fix_block(shape, b: dict, wall: float):
    cur = next((g for g in shape.Faces() if g.geomType() == "PLANE" and np.linalg.norm(_v(g.Center()) - b["centre"]) < 1e-3), None)
    if cur is None:
        raise CorrectError("the block face was changed by an earlier correction")
    try:
        wire = cur.outerWire().offset2D(-wall)[0]
        inset = cq.Face.makeFromWires(wire)
    except Exception:  # noqa: BLE001
        raise CorrectError("the block outline cannot be inset by the wall") from None
    pocket = cq.Solid.extrudeLinear(inset, cq.Vector(*(-b["n"] * (b["depth"] - wall))))
    return _cut_inside(shape, pocket, "block core")


# ---------- the whole correction: what is found, what the software changes, what goes to CAD ----------
#
# ctx (made by register.part_fix_context): part_type, wall (nominal wall, mm; sheet: t), t, bend_r, depth (draw), material,
# opening (unit vector of the mould opening), thin_ratio, sink_ratio, sim_corrections (Simulation 1 texts), failed (sheet
# checks that failed), crack_rows, draft_deg / draft_low_cm2 / opening_axis (moulded), radius_mm / hole_mm (sheet), fill.

ORDER = ("core", "block", "rib", "wall", "hole", "box_corner", "bend_radius", "small_holes", "draft", "fillet")


def _item(id_, kind, what, where, now, needed, reason, fixable=True, why_not="", data=None) -> dict:
    return {"id": id_, "kind": kind, "what": what, "where": where, "now": now, "needed": needed, "reason": reason,
            "fixable": fixable, "why_not": why_not, "_data": data}


def _xyz(p) -> str:
    return "(" + ", ".join(f"{float(x):.1f}" for x in p) + ")"


def find(shape, ctx: dict) -> list[dict]:
    """Every problem the rules see on the model: fixable items first (in the order they are made), then the CAD list."""
    pt = ctx["part_type"]
    out: list[dict] = []
    wall = float(ctx.get("wall") or 0)
    if pt in ("plastic", "die_casting") and wall > 0:
        op = np.asarray(ctx["opening"], float)
        sink, thin = float(ctx["sink_ratio"]), float(ctx["thin_ratio"])
        plate = param(pt, "fix_block_plate_ratio")
        for k, b in enumerate(bosses(shape, wall, sink)):
            if b["hole_r"]:
                needed = f"outside Ø{2 * (b['hole_r'] + wall):.2f} mm (nominal {wall:.2f} mm wall round the Ø{2 * b['hole_r']:.2f} hole)"
            else:
                needed = f"cored Ø{2 * (b['r'] - wall):.2f} mm from the top, {wall:.2f} mm wall left"
            out.append(_item(f"core-{k + 1}", "core", "Thick boss", f"boss Ø{2 * b['r']:.2f} at {_xyz(b['centre'])}",
                             f"wall {b['thick']:.2f} mm", needed,
                             f"Thicker than {sink:g} × the {wall:.2f} mm wall: sink / porosity risk (Simulation 1 sink_ratio)", data=b))
        for k, b in enumerate(blocks(shape, wall, sink, plate, op)):
            out.append(_item(f"block-{k + 1}", "block", "Solid block", f"face at {_xyz(b['centre'])}",
                             f"{b['depth']:.2f} mm deep", f"pocket {b['depth'] - wall:.2f} mm deep, {wall:.2f} mm wall left",
                             f"Deeper than {sink:g} × the {wall:.2f} mm wall: sink / porosity, long cooling", data=b))
        ratio = param(pt, "fix_rib_wall_ratio")
        for k, r in enumerate(ribs(shape, wall, ratio)):
            out.append(_item(f"rib-{k + 1}", "rib", "Thick rib", f"rib at {_xyz((_v(r['a'].Center()) + _v(r['b'].Center())) / 2)}",
                             f"{r['gap']:.2f} mm", f"{r['target']:.2f} mm ({ratio:g} × {wall:.2f} mm wall)",
                             "A rib thicker than the rule leaves a sink mark on the face behind it", data=r))
        for k, w in enumerate(walls(shape, wall, thin, sink, plate, op)):
            word = "Thin wall" if w["kind"] == "thin" else "Thick wall"
            out.append(_item(f"wall-{k + 1}", "wall", word, f"wall face at {_xyz(_v(w['inner'].Center()))}",
                             f"{w['gap']:.2f} mm", f"{wall:.2f} mm (nominal wall; the outside face stays)",
                             (f"Thinner than {thin:g} × the wall: short shot / weak" if w["kind"] == "thin"
                              else f"Thicker than {sink:g} × the wall: sink / porosity"), data=w))
    if pt == "sheet_metal":
        t, R = float(ctx["t"]), float(ctx.get("bend_r") or 0)
        ke, kb = param(pt, "fix_hole_edge_t_factor"), param(pt, "fix_hole_bend_t_factor")
        for h in hole_problems(shape, t, R, ke, kb):
            near = "a bend" if h["near"] == "bend" else "the edge"
            rule = f"{kb:g} × t + R = {h['need']:.2f} mm" if h["near"] == "bend" else f"{ke:g} × t = {h['need']:.2f} mm"
            out.append(_item(f"hole-{h['no']}", "hole", f"Hole too close to {near}", f"hole Ø{h['d']:.2f} at {_xyz(h['centre'])}",
                             f"{h['gap']:.2f} mm from {near}",
                             f"at least {rule}" + (f": moved {h['move_mm']:.2f} mm" if h["fixable"] else ""),
                             "Tears or distorts when the sheet is cut or bent", h["fixable"],
                             "" if h["fixable"] else "no room on this face to move it far enough (other holes, edges, bends)", h))
        depth = float(ctx.get("depth") or 0)
        if depth > 0:
            red = [r for r in ctx.get("crack_rows") or [] if r["feature"] == "corner" and r["status"] == "red"]
            cs = box_corners(shape, t, depth)
            if red and cs:
                bb = shape.BoundingBox()
                r_now = min(b["r"] for b in cs)
                r_max = 0.45 * min(sorted((bb.xlen, bb.ylen, bb.zlen))[1:])
                need = corner_radius_needed(r_now, depth, t, ctx["material"], param(pt, "fix_corner_step_mm"), r_max)
                if need is None:
                    out.append(_item("box_corner", "box_corner", "Box corner radius", f"{len(cs)} drawn corner(s)", f"R{r_now:g}",
                                     "-", red[0]["message"], False,
                                     f"no corner radius up to R{r_max:.0f} passes the crack check at {depth:.1f} mm draw: "
                                     "a shallower draw or two draws (CAD / process)"))
                else:
                    out.append(_item("box_corner", "box_corner", "Box corner radius", f"{len(cs)} drawn corner(s)",
                                     f"R{r_now:g} (inside)", f"R{need:g} (smallest radius the crack check passes)",
                                     red[0]["message"], data={"corners": cs, "r": need}))
            dr = ctx.get("draw") or {}
            if dr.get("ratio") and dr.get("ldr") and dr["ratio"] > dr["ldr"]:
                d = float(dr.get("draw_dia") or 0)
                h_ok = d * (dr["ldr"] ** 2 - 1) / 4 if d > 0 else None
                out.append(_item("draw_depth", "draw_depth", "Draw depth", f"draw {depth:.1f} mm",
                                 f"draw ratio {dr['ratio']:.2f}", f"at most {dr['ldr']:.2f}" +
                                 (f": about {h_ok:.1f} mm deep in one draw (cup blank formula D = √(d² + 4dh))" if h_ok else ""),
                                 "Deeper than one draw can make: cracks at the punch radius", False,
                                 "suggested only (roadmap stage 79): the depth is a product decision - change it in CAD, or plan a redraw"))
        failed = set(ctx.get("failed") or [])
        red_bend = [r for r in ctx.get("crack_rows") or [] if r["feature"] == "bend" and r["status"] == "red"]
        if "bend_radius" in failed or red_bend:
            # the design rule reads the radius typed / found on bend cylinders (a sharp bend has none: the default radius
            # is used there), Simulation 1 reads the flat pattern; a red crack row on a bend is corrected the same way.
            from . import part_fix
            geo = [b["r"] for b in part_fix.bends(shape, t)]
            r_now = min(geo) if geo else R
            need, how = float(ctx["radius_mm"]), "min_bend_r_factor × t"
            if red_bend:
                r_max = max(10 * t, need)
                crack = radius_needed("bend", "R", r_now, {"t": t, "angle_deg": 90.0}, ctx["material"],
                                      param(pt, "fix_corner_step_mm"), r_max)
                if crack is None:
                    out.append(_item("bend_radius", "bend_radius", "Bend radius", f"{len(geo) or 'all'} bend(s)", f"R{r_now:g}",
                                     "-", red_bend[0]["message"], False,
                                     f"no inside radius up to R{r_max:g} passes the crack check: another material or "
                                     "thickness (CAD / product decision)"))
                elif crack > need:
                    need, how = crack, "smallest radius the crack check passes"
            if not red_bend or crack is not None:
                out.append(_item("bend_radius", "bend_radius", "Bend radius", "bends below the minimum", f"R{r_now:g}",
                                 f"R{need:g} ({how})", (red_bend[0]["message"] if red_bend else "Cracks on the outside of the bend"),
                                 data={"r": need}))
        if "hole_diameter" in failed:
            out.append(_item("small_holes", "small_holes", "Hole too small", "holes below the minimum", "-",
                             f"Ø{ctx['hole_mm']:g} (min_hole_factor × t)", "The punch breaks or the hole tears"))
        if "springback" in failed:
            out.append(_item("springback", "springback", "Springback", "bends", "above the limit", "-",
                             "The bend angle springs back more than allowed", False,
                             "a process / tool matter (over-bend, coining, stiffening bead): not a 3D rule"))
    if pt in MOULDED and float(ctx.get("draft_low_cm2") or 0) > 0:
        out.append(_item("draft", "draft", "Draft", f"{ctx['draft_low_cm2']:.1f} cm² of walls along {ctx['opening_axis'].upper()}",
                         "below the minimum", f"{ctx['draft_deg']:g}°", "The part sticks or scuffs when it comes out of the mould"))
    if pt in FILLET_TYPES and (wall > 0 or pt == "forging"):
        turn = param(pt, "fix_sharp_turn_deg")
        edges = sharp_edges(shape, turn)
        if edges:
            r = max(param(pt, "fix_fillet_min_mm"), param(pt, "fix_fillet_wall_factor") * wall)
            out.append(_item("fillet", "fillet", "Sharp inside corners", f"{len(edges)} edge(s)", "no radius",
                             f"R{r:.2f} mm" + (f" ({param(pt, 'fix_fillet_wall_factor'):g} × {wall:.2f} mm wall, at least "
                                               f"{param(pt, 'fix_fillet_min_mm'):g} mm)" if wall > 0 else " (forging fillet rule)"),
                             "Stress concentration, hot tear / crack, poor fill at the corner", data={"r": r, "turn": turn}))
    out += cad_only(ctx, {i["kind"] + ("-" + i["_data"]["kind"] if i["kind"] == "wall" else "") for i in out})
    return out


CAD_HINTS = (("Undercuts", "undercut: change the shape, or keep the slides / lifters"),
             ("No '", "machine: fewer cavities or a larger machine (not a part 3D rule)"),
             ("Estimated cycle", "cycle time: thinner walls or coring (see the other items), else a planning matter"),
             ("Check thin walls", "thin areas the rules could not place on a flat wall pair: check them in CAD"),
             ("Core out thick sections", "thick areas the rules could not place on a boss, block or wall: core them in CAD"))


def cad_only(ctx: dict, kinds: set = frozenset()) -> list[dict]:
    """Simulation 1 findings no rule changes in 3D (a finding an item above already covers is left out)."""
    out = []
    covered = {"Add draft": True, "Core out thick sections": bool(kinds & {"core", "block", "wall-thick"}),
               "Check thin walls": "wall-thin" in kinds}
    for k, text in enumerate(ctx.get("sim_corrections") or []):
        if any(text.startswith(p) and c for p, c in covered.items()):
            continue
        hint = next((h for p, h in CAD_HINTS if text.startswith(p)), "a design change in CAD")
        out.append(_item(f"sim-{k + 1}", "simulation", "Simulation 1", "-", "-", "-", text, False, hint))
    f = ctx.get("fill")
    if f and f.get("fill_pct") is not None and f["fill_pct"] < f.get("limit_pct", 99):
        out.append(_item("underfill", "underfill", "Under-fill (forging)", "die cavity", f"fill {f['fill_pct']}%",
                         f"at least {f['limit_pct']:g}%", "The forging does not fill the die", False,
                         "larger fillets / draft help (see the fillet item); otherwise preform, flash land or stock size"))
    return out


def public(items: list[dict]) -> list[dict]:
    return [{k: v for k, v in i.items() if k != "_data"} for i in items]


def apply(shape, items: list[dict], chosen: set[str], ctx: dict):
    """(new shape, done [items], cad [items with why_not]) - every chosen fixable item in ORDER; one that fails goes to CAD."""
    s = solid(shape)
    done, cad = [], [i for i in items if not i["fixable"]]
    todo = sorted((i for i in items if i["fixable"] and i["id"] in chosen), key=lambda i: ORDER.index(i["kind"]))
    wall = float(ctx.get("wall") or 0)
    until = time.monotonic() + param(ctx["part_type"], "fix_time_max_s")
    for i in todo:
        d = i["_data"]
        if time.monotonic() >= until:
            cad.append(i | {"fixable": False, "why_not": "not tried" + TIME_UP})
            continue
        try:
            k = i["kind"]
            if k == "core":
                s = fix_boss(s, d, wall)
            elif k == "block":
                s = fix_block(s, d, wall)
            elif k == "rib":
                s = fix_rib(s, d, d["target"])
            elif k == "wall":
                s = fix_wall(s, d, wall)
            elif k == "hole":
                s = fix_hole(s, d, float(ctx["t"]))
            elif k == "box_corner":
                for b in d["corners"]:
                    s = fix_box_corner(s, b, d["r"], float(ctx["t"]))
            elif k == "bend_radius":
                from . import part_fix
                r = float((d or {}).get("r") or ctx["radius_mm"])
                s, _ = part_fix.fix_bend_radius(s, float(ctx["t"]), r, only_below=r)
            elif k == "small_holes":
                from . import part_fix
                s, _ = part_fix.fix_small_holes(s, float(ctx["t"]), float(ctx["hole_mm"]))
            elif k == "draft":
                from . import part_fix
                s, ch = part_fix.add_draft(s, ctx["opening_axis"], float(ctx["draft_deg"]))
                if ch and ch[0].get("faces_skipped"):
                    i = i | {"note": f"{ch[0]['faces_skipped']} wall face(s) the draft could not take: add it there in CAD"}
            elif k == "fillet":
                s, n, left = fix_fillets(s, d["r"], d["turn"], until)
                late = TIME_UP if left and time.monotonic() >= until else ""
                i = i | {"note": f"{n} edge(s) filleted" + (f"; {left} could not take R{d['r']:.2f}: round them in CAD" if left else "")}
                if left:
                    cad.append(i | {"id": "fillet-left", "fixable": False, "where": f"{left} edge(s)",
                                    "why_not": f"the fillet R{d['r']:.2f} could not be made on these edges (too little room)" + late})
            s = solid(s)
            done.append(i)
        except Exception as exc:  # noqa: BLE001 - CorrectError, FixError or an OpenCascade failure: the item goes to CAD
            msg = str(exc) or type(exc).__name__
            cad.append(i | {"fixable": False, "why_not": f"the software could not make it: {msg}"})
    return s, done, cad
