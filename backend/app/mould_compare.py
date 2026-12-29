"""Compare part and moulded part: what would come out of the designed mould, against the part of the drawing.

The moulded part is NOT a scaled copy of the part. It is the empty space the closed mould leaves for the plastic or metal: a block round
one cavity, minus every steel part of the tool design in its place (inserts, slides, lifters, side cores, pins). That space is scaled
back by the shrinkage the mould was made with, turned back to the position of the part model, and compared: size, volume, faces, the
biggest difference and a colour map. A foundry pattern is the other way round: the cope and drag patterns are the shape the sand takes.

What it can find: a wrong or missing scale, steel left inside the part, a pocket the inserts do not form, a pin that stands in or out.
What it can not find: warpage, sinks or uneven shrinkage (a real moulded part). It is a check of the design, not a measurement.
"""

from __future__ import annotations

import base64
import math

import cadquery as cq
import numpy as np
from sqlalchemy import select

from . import projects_db as db

TYPES = {"plastic": "mould", "die_casting": "die", "eps": "mould", "foundry": "pattern"}
LINEAR_MM, ANGULAR = 0.05, 0.2            # tessellation used for the measurement
SAME_MM = 0.1                             # up to this the surfaces count as the same (the meshes are up to 0.05 mm off each)
MARGIN_MM = 4.0
BANDS = ((SAME_MM, (0.80, 0.83, 0.87), "same"), (0.3, (0.62, 0.78, 0.94), "0.1 to 0.3 mm"), (1.0, (0.26, 0.55, 0.85), "0.3 to 1 mm"),
         (math.inf, (0.05, 0.20, 0.45), "more than 1 mm"))       # no red


class CompareError(ValueError):
    pass


# ---------- geometry ----------

def _back(shape, ops):
    """A shape in design coordinates (one cavity) back in the coordinates of the part model: the inverse of ops."""
    for op, a in reversed(ops):
        if op == "orient":
            shape = shape.rotate((0, 0, 0), (0, 1, 0), 90) if a == "x" else shape.rotate((0, 0, 0), (1, 0, 0), -90) if a == "y" else shape
        elif op == "scale":
            shape = shape.scale(1 / a)
        elif op == "move":
            shape = shape.translate(cq.Vector(*(-v for v in a)))
        elif op == "flip":
            shape = shape.translate(cq.Vector(0, 0, -a)).rotate((0, 0, 0), (1, 0, 0), 180)
    return shape


def _mesh(shape) -> np.ndarray:
    v, t = shape.copy().tessellate(LINEAR_MM, ANGULAR)            # a copy: a mesh left on the shape makes its box inexact
    v = np.array([p.toTuple() for p in v])
    tri = v[np.array(t)]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    return tri[area > 1e-9]


def _point_triangles(p, tri):
    """Distance of each point p (n x 3) to its own triangle tri (n x k x 3 x 3): n x k."""
    a, b, c = tri[..., 0, :], tri[..., 1, :], tri[..., 2, :]
    p = p[:, None, :]
    n = np.cross(b - a, c - a)
    n = n / np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-15)
    h = ((p - a) * n).sum(-1)
    q = p - h[..., None] * n
    inside = np.ones(h.shape, bool)
    edge = np.full(h.shape, np.inf)
    for u, v in ((a, b), (b, c), (c, a)):
        e = v - u
        inside &= (np.cross(e, q - u) * n).sum(-1) >= -1e-12
        t = np.clip(((p - u) * e).sum(-1) / np.maximum((e * e).sum(-1), 1e-15), 0, 1)
        edge = np.minimum(edge, np.linalg.norm(p - (u + t[..., None] * e), axis=-1))
    return np.where(inside, np.abs(h), edge)


def distances(points: np.ndarray, tri: np.ndarray, size: float) -> np.ndarray:
    """Distance of every point to the surface tri. The triangles are cut to `size` first. The 16 triangles whose middle is nearest give a
    distance; where it is not near 0, every triangle that could still be nearer is tried too (a flat wall next to a small radius has
    many thin triangles whose middles are nearer than the one under the point)."""
    from scipy.spatial import cKDTree
    from .flow_sim import refine
    fine, _, s = refine(tri, size, 400000)
    tree = cKDTree(fine.mean(axis=1))
    out = np.empty(len(points))
    k = min(16, len(fine))
    for i in range(0, len(points), 20000):
        p = points[i:i + 20000]
        _, idx = tree.query(p, k=k)
        out[i:i + 20000] = _point_triangles(p, fine[idx.reshape(len(p), k)]).min(1)
    reach = float(np.linalg.norm(fine - fine.mean(axis=1)[:, None], axis=2).max())
    for i in np.nonzero(out > SAME_MM / 2)[0]:
        near = tree.query_ball_point(points[i], out[i] + reach)
        out[i] = min(out[i], _point_triangles(points[i][None], fine[near][None]).min())
    return out


def _steel(des: dict, block, at) -> list:
    """Every steel part of the design that reaches into the block round one cavity, in the coordinates of that cavity."""
    bb = block.BoundingBox()
    out = []
    for c in des["components"]:
        if c.kind == "ref":
            continue
        for loc in c.locs:
            s = c.shape.translate(cq.Vector(*(loc[i] - at[i] for i in range(3))))
            b = s.BoundingBox()
            if b.xmax < bb.xmin or b.xmin > bb.xmax or b.ymax < bb.ymin or b.ymin > bb.ymax or b.zmax < bb.zmin or b.zmin > bb.zmax:
                continue
            out.append((c.name, s))
    return out


def _place(b, ops) -> np.ndarray:
    from .mould_design import to_design
    return np.array([to_design((x, y, z), ops) for x in (b.xmin, b.xmax) for y in (b.ymin, b.ymax) for z in (b.zmin, b.zmax)])


def _inside_points(shape, ops, count: int = 40) -> list:
    """Points just under the skin of the part, moved into the cavity as the mould design moved the part: they say which of the empty
    spaces is the cavity (a block may also hold a piece of a cooling line)."""
    from .mould_design import to_design
    tri = _mesh(shape)
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = np.linalg.norm(n, axis=1)
    p = tri.mean(axis=1) - n / area[:, None] * 0.3
    pick = np.argsort(-area)[:count]
    return [cq.Vector(*to_design(tuple(p[i]), ops)) for i in pick]


def moulded(des: dict, shape, part_type: str) -> tuple:
    """(moulded part in the coordinates of the part model, [(name, box) of the pins near it], notes, gate material cut off in cm³)."""
    ops = des["ops"]
    names = lambda rows, at=(0, 0, 0): [(n, _box_back(s, at, ops)) for n, s in rows]
    if part_type == "foundry":                        # the patterns are the shape itself: the two halves put together
        half = {c.name: c for c in des["components"] if c.name in ("Cope pattern", "Drag pattern")}
        if len(half) != 2:
            raise CompareError("The tool design has no cope and drag pattern to compare.")
        up, low = half["Cope pattern"], half["Drag pattern"]
        x, y, z = low.locs[0]
        plate = next(c for c in des["components"] if c.name == "Match plate").size[2]
        cell = lambda c, dz: c.shape.translate(cq.Vector(c.locs[0][0], c.locs[0][1], c.locs[0][2] + dz))
        whole = cell(up, -plate / 2).fuse(cell(low, plate / 2)).clean()
        at = _cell_of(des, whole, shape, ops)
        return _back(whole.translate(cq.Vector(-at[0], -at[1], 0)), ops), [], ["Taken from the cope and drag patterns put together (the match plate taken out)."], 0.0
    ref = next((c for c in des["components"] if c.kind == "ref"), None)
    if ref is None:
        raise CompareError("The tool design does not say where its cavities are.")
    at = ref.locs[0]
    pts = _place(shape.BoundingBox(), ops)
    lo, hi = pts.min(0) - MARGIN_MM, pts.max(0) + MARGIN_MM
    block = cq.Solid.makeBox(*(float(v) for v in hi - lo), cq.Vector(*(float(v) for v in lo)))
    steel = _steel(des, block, at)
    if len(steel) < 2:
        raise CompareError("The tool design has no cavity and core steel round the part.")
    rooms = block.cut(*[s for _, s in steel]).Solids()
    want = _inside_points(shape, ops)
    keep = [r for r in rooms if any(r.isInside(p, 1e-3) for p in want)]
    if not keep:
        raise CompareError("No empty space was found between the cavity and the core where the part should be.")
    space = keep[0] if len(keep) == 1 else cq.Compound.makeCompound(keep)
    feed = [(n, s.translate(cq.Vector(*(-v for v in at)))) for n, s in des.get("feed") or []]
    small = [(n, s) for n, s in steel if "plate" not in n.lower() and "insert" not in n.lower()]
    gaps = [n for n, _ in steel if any(w in n.lower() for w in ("nozzle", "pneumatic ejector", "injector"))]
    for n, s in steel:
        if n in gaps:                   # hot runner: the room round the nozzle tip is the gate; EPS: the running gap round ejector and injector
            b = s.BoundingBox()
            feed.append((n, cq.Solid.makeCylinder(max(b.xlen, b.ylen) / 2 + 2, b.zlen + 4, cq.Vector(b.center.x, b.center.y, b.zmin - 2))))
    # the gate is cut off, as on the moulding machine: only what lies outside the part goes; a gate that digs into the part stays seen
    space, gate = _back(space, ops), 0.0
    if feed:
        whole = space.Volume()
        space = space.cut(*[_back(s, ops).cut(shape) for _, s in feed])
        gate = (whole - space.Volume()) / 1000
    return space, names(small), [f"Taken from the empty space between {len(steel)} steel parts of the closed mould."] + (
        [f"The empty space is in {len(keep)} separate pieces: steel cuts through the part."] if len(keep) > 1 else []) + ([f"Gate{' and running gaps' if gaps else ''} cut off before the comparison: {', '.join(dict.fromkeys(n for n, _ in feed))} ({gate:.3f} cm³ next to the part)."]
                                     if gate > 1e-4 else []), gate


def _cell_of(des, whole, shape, ops):
    """Centre of the first cavity on the match plate (the patterns are placed by their own corner)."""
    b, p = whole.BoundingBox(), _place(shape.BoundingBox(), ops)
    c = (p.min(0) + p.max(0)) / 2
    return b.center.x - c[0], b.center.y - c[1]


def _box_back(s, at, ops):
    from .mould_design import to_model
    b = s.BoundingBox()
    p = np.array([to_model((x, y, z), ops) for x in (b.xmin, b.xmax) for y in (b.ymin, b.ymax) for z in (b.zmin, b.zmax)])
    return p.min(0), p.max(0)


def compare(shape, made, near: list) -> dict:
    """Size, volume, faces, biggest difference and the places that differ; the arrays for the pictures under "_"."""
    from .concept import _regions
    from .flow_sim import refine
    from . import geometry
    a, b = geometry.box(shape), geometry.box(made)
    size = lambda x: [round(v, 3) for v in (x.xlen, x.ylen, x.zlen)]
    big = max(a.xlen, a.ylen, a.zlen)
    step = max(1.0, big / 150)
    tp, tm = _mesh(shape), _mesh(made)
    fp, fm = refine(tp, step, 60000)[0], refine(tm, step, 60000)[0]

    def off(fine, other):                               # the biggest of the middle and the three corners of each small triangle
        pts = np.round(np.concatenate([fine.mean(axis=1)[:, None], fine], axis=1).reshape(-1, 3), 4)
        one, back = np.unique(pts, axis=0, return_inverse=True)        # a corner is shared by about six triangles
        return distances(one, other, step)[back.reshape(-1)].reshape(-1, 4).max(1)
    dp, dm = off(fp, tm), off(fm, tp)
    places = []
    for fine, d, more in ((fm, dm, True), (fp, dp, False)):
        idx = np.nonzero(d > SAME_MM)[0]
        for g in (_regions(fine, idx) if len(idx) else []):
            p = fine[g].reshape(-1, 3)
            lo, hi = p.min(0), p.max(0)
            hit = [n for n, (l, h) in near if np.all(hi >= l - 1) and np.all(lo <= h + 1)]
            places.append({"max_mm": round(float(d[g].max()), 3), "at": [round(float(v), 1) for v in (lo + hi) / 2],
                           "size": [round(float(v), 1) for v in hi - lo], "seen_on": "moulded part" if more else "part", "near": hit[0] if hit else ""})
    places.sort(key=lambda r: -r["max_mm"])
    vp, vm = shape.Volume() / 1000, made.Volume() / 1000
    sp, sm = size(a), size(b)
    worst = float(max(dp.max(), dm.max()))
    size_off = max(abs(x - y) for x, y in zip(sp, sm))
    return {"part": {"size": sp, "volume_cm3": round(vp, 4), "faces": len(shape.Faces())},
            "moulded": {"size": sm, "volume_cm3": round(vm, 4), "faces": len(made.Faces())},
            "size_diff_mm": [round(y - x, 3) + 0.0 for x, y in zip(sp, sm)], "volume_diff_pct": round((vm - vp) / vp * 100, 3) + 0.0,
            "max_diff_mm": round(worst, 3), "same_mm": SAME_MM, "places": places[:12], "places_total": len(places),
            "same_share_pct": round(100 * _share(fm, dm), 2), "size_ok": size_off <= SAME_MM, "same": worst <= SAME_MM,
            "_": (fp, dp, fm, dm)}


def _share(tri, d) -> float:
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    return float(area[d <= SAME_MM].sum() / area.sum())


def pictures(fm, dm) -> dict:
    """The moulded part coloured by its distance to the part, from above and from below (PNG, base64)."""
    from . import render3d
    rgb = np.empty((len(fm), 3))
    lo = -1.0
    for hi, colour, _ in BANDS:
        rgb[(dm > lo) & (dm <= hi)] = colour
        lo = hi
    out = {}
    for name, az, el in (("above", -50, 30), ("below", -50, -35)):
        view = render3d.face_view(fm, (1100, 700), az, el)
        out[name] = base64.b64encode(render3d.png(render3d.paint(view, rgb, edges=False))).decode()
    return out


# ---------- the part page ----------

def _part(part_id: int) -> tuple[dict, str]:
    from . import register, register_setup
    d = register.part_detail(part_id, with_rm=False)
    return d, (register_setup.processes().get(d["process"]) or {}).get("part_type") or ""


def _sig(part_id: int) -> str:
    from . import register
    return register.tool_design_state(part_id)


def run(part_id: int, inputs: dict | None = None, progress=lambda pct, text: None) -> int:
    from . import register
    d, pt = _part(part_id)
    if pt not in TYPES:
        raise CompareError("This check is for injection moulds, die-casting dies, EPS moulds and foundry patterns.")
    progress(5, "Tool design")
    sig = _sig(part_id)
    _d, rev, designs = register.tool_designs(part_id)
    des = designs[0][1]
    shape = register._revision_shape(part_id)[2]
    progress(40, "Empty space between cavity and core")
    made, near, notes, gate = moulded(des, shape, pt)
    progress(55, "Comparing the surfaces")
    out = compare(shape, made, near)
    fp, dp, fm, dm = out.pop("_")
    progress(85, "Colour map")
    out |= {"pictures": pictures(fm, dm), "notes": notes, "gate_cm3": round(gate, 4), "shrinkage": des.get("shrinkage"), "legend": [
        {"text": t, "colour": "#%02x%02x%02x" % tuple(round(c * 255) for c in rgb)} for _, rgb, t in BANDS]}
    t = db.mould_compares
    vals = {"rev": str(rev["rev"]), "sig": sig, "result": out, "created_by": register.user(), "created_at": db.now()}
    with db.engine().begin() as conn:
        row = conn.execute(select(t.c.id).where(t.c.part_id == part_id)).scalar()
        if row:
            conn.execute(t.update().where(t.c.id == row).values(**vals))
            return row
        return conn.execute(t.insert().values(part_id=part_id, **vals)).inserted_primary_key[0]


def state(part_id: int) -> dict:
    """What the page shows: the latest result, whether it is of today's tool design, and the job at work."""
    from . import sim_jobs
    d, pt = _part(part_id)
    if pt not in TYPES or not d.get("file_id"):
        return {"applies": False}
    with db.engine().connect() as conn:
        r = conn.execute(select(db.mould_compares).where(db.mould_compares.c.part_id == part_id)).mappings().first()
    j = sim_jobs.latest(part_id, "mould_compare")
    return {"applies": True, "tool": TYPES[pt], "result": r["result"] if r else None, "rev": r["rev"] if r else None,
            "current": bool(r) and r["sig"] == _sig(part_id), "job": j if j and j["status"] in ("queued", "running") else None}
