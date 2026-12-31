"""Side actions shaped from the part (round R6 part 2, roadmap stage 82; owner's decisions 20 Dec 2026).

Before, a slide or lifter was only counted (in the tool cost) and drawn as a plain block: its moulding face was "cut by
the designer", and a snap bump on the outside wall was not counted at all (the mould concept sees it from below). Now each
place where a mould half cannot come off the part (release check: a part face looking down with cavity steel under it,
or looking up with core steel over it) is worked out from the part itself:

    locked steel    the steel of that half in the column under (cavity) / over (core) the place: cavity or core ∩ a box
                    round the place, so its faces are the part's own faces
    clear           the part is pushed off the core (+Z): steel is in the way while some part material lies under it in
                    the same column (plan view overlap of the steel and the part below the steel's top)
    stepped         locked cavity steel that is already clear on the parting plane goes with the core half: a step in
                    the parting line (stage 82d, step_parting), not a slide; a step higher than step_slender_max × its
                    thinnest width is widened away from the part so it is no thin blade of steel
    slide           else the steel moves out sideways (±X / ±Y) by the smallest stroke that clears it, without cutting
                    through the part on the way; a ring round the part (outside groove, outside thread) is split in two
                    halves that move apart
    lifter          locked core steel (plastic moulds) moves inwards while the ejectors push: stroke s needs the angle
                    atan((s + lifter_clearance_mm) / ejector stroke), at most lifter_angle_max_deg
    not shaped      none of these frees it: the slide / lifter stays in the cost and the design self-check says which
                    place and where ("Designer review needed"; owner's decision: the design cannot be released until a
                    designer clears it)

Die-casting dies have no lifters (as before): their locked core steel is a review note.
All sizes are Design rules (Mould & die database), shipped as EXAMPLE values."""

from __future__ import annotations

import math

import cadquery as cq

from . import mould_db

RULES = {pt: [
    ("slide_clearance_mm", 2.0, "mm", "Shaped slide (R6): it moves this far past the undercut before the part is pushed off"),
    ("slide_stroke_max_mm", 80.0, "mm", "Shaped slide (R6): longest slide stroke tried; more is a review note"),
    ("slide_scrape_max_pct", 0.1, "%", "Shaped slide (R6): part material the slide may scrape on its way out, % of the "
     "slide steel (a thread is flattened there by the designer); more is not a way out"),
    ("slide_split_stroke_ratio", 5.0, "-", "Shaped slide (R6): a ring round the part is made of 2 halves rather than 4 "
     "pieces when the halves' stroke is at most this × the 4 pieces' stroke"),
    # stage 82d: stepped parting line (owner's decision: extra machining hours per step + fitting, own BOM lines)
    ("step_merge_mm", 10.0, "mm", "Stepped parting line (R6): steps closer than this are machined as one step"),
    ("step_slender_max", 3.0, "-", "Stepped parting line (R6): a step at most this × its thinnest width high; a taller "
     "step is widened away from the part (no thin blade of steel)"),
] for pt in ("plastic", "die_casting")}
RULES["plastic"] += [
    ("lifter_clearance_mm", 1.0, "mm", "Shaped lifter (R6): it moves this far past the undercut while ejecting"),
    ("lifter_angle_max_deg", 12.0, "°", "Shaped lifter (R6): steepest lifter angle; a deeper undercut is a review note"),
    # stage 82b: unscrewing core for a thread inside the part (owner's decision: 3 drives, suggested by a rule, switchable)
    ("unscrew_extra_turns", 1.0, "turns", "Unscrewing core (R6): turns past the thread length before the part is free"),
    ("unscrew_rack_max_cavities", 4.0, "cavities", "Unscrewing core (R6): up to this many cavities the rack and gear "
     "(driven by the mould opening) is suggested; more cavities: electric servo motor"),
    ("unscrew_rpm", 60.0, "rpm", "Unscrewing core (R6): turning speed of a motor-driven unscrewing core"),
    ("unscrew_rack_extra_s", 1.0, "s", "Unscrewing core (R6): slower mould opening with a rack and gear, per cycle"),
    ("unscrew_gear_factor", 1.6, "-", "Unscrewing core (R6): gear pitch diameter = this × the threaded core diameter"),
    ("unscrew_gear_t_mm", 20.0, "mm", "Unscrewing core (R6): gear thickness"),
    ("unscrew_pinion_d_mm", 30.0, "mm", "Unscrewing core (R6): pinion the rack drives (on the step-up gear shaft)"),
    ("unscrew_step_up", 3.0, "-", "Unscrewing core (R6): step-up ratio of the gear train (drive gear Ø / core gear Ø)"),
    ("unscrew_rack_travel_max_mm", 150.0, "mm", "Unscrewing core (R6): longest rack travel; the rule suggests a servo "
     "motor when the rack would travel more"),
]
DRIVES = {"rack": "Rack and gear (driven by the mould opening)", "servo": "Electric servo motor with gears",
          "hydraulic": "Hydraulic motor with gears"}
_EX = "EXAMPLE placeholder - replace with your supplier / catalogue value."
_BOM_BASE = {"unit_cost_rule": "0", "weight_rule": "0", "hours_rule": "0", "amount_rule": "0", "process_code": "", "material_code": "",
             "operations": "", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True,
             "notes": _EX + " R6 stage 82b: unscrewing core (0 until a thread inside the part is found)."}
BOM = {"plastic": (
    {"element": "Unscrewing core (threaded, turned and ground)", "category": "made", "quantity_rule": "us_cores * cavities",
     "material_code": "H13 (1.2344)", "weight_rule": "1.5", "process_code": "Grinding", "hours_rule": "6 + 2 * us_turns"},
    {"element": "Unscrewing gear train (gear, bearings, gear plate)", "category": "bought_out",
     "quantity_rule": "us_cores * cavities", "unit_cost_rule": "18000"},
    {"element": "Rack and rack guide (unscrewing drive)", "category": "bought_out", "quantity_rule": "us_rack",
     "unit_cost_rule": "45000"},
    {"element": "Electric servo motor and drive (unscrewing)", "category": "bought_out", "quantity_rule": "us_servo",
     "unit_cost_rule": "350000"},
    {"element": "Hydraulic motor and valve (unscrewing)", "category": "bought_out", "quantity_rule": "us_hyd",
     "unit_cost_rule": "220000"},
    {"element": "Unscrewing mechanism fitting", "category": "process", "quantity_rule": "min(us_cores, 1)",
     "process_code": "Fitting & assembly", "hours_rule": "16"},
)}
_STEP_NOTE = _EX + " R6 stage 82d: stepped parting line, per step (0 when the parting line is flat)."
STEP_BOM = (
    {"element": "Stepped parting line machining (core and cavity, per step)", "category": "process",
     "quantity_rule": "pl_steps * cavities", "process_code": "CNC milling", "hours_rule": "6", "notes": _STEP_NOTE},
    {"element": "Stepped parting line fitting (spotting the shut-off)", "category": "process",
     "quantity_rule": "pl_steps * cavities", "process_code": "Fitting & assembly", "hours_rule": "4", "notes": _STEP_NOTE},
)
BOM["die_casting"] = STEP_BOM
BOM["plastic"] = BOM["plastic"] + STEP_BOM
DIRS = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
TYPES = ("plastic", "die_casting")


def seed() -> dict:
    """Add the Design rules of stage 82 when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for pt, rows in RULES.items():
        for name, value, unit, desc in rows:
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": value, "text": "", "unit": unit,
                                          "description": desc, "is_example": True})
                added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for pt, rows in BOM.items():
        for row in rows:
            if (pt, row["element"]) not in have:
                d["bom_elements"].append({"part_type": pt} | _BOM_BASE | row)
                added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules(part_type: str) -> dict:
    r = mould_db.design_rules(part_type)
    out = {}
    for name, value, *_ in RULES.get(part_type, ()):
        v = (r.get(name) or {}).get("value")
        out[name] = float(v) if v not in (None, "") else float(value)
    return out


class _Plan:
    """Plan views (XY) of the part below a height and of solids, from triangle meshes (shapely)."""

    def __init__(self, part):
        self.tri = self.mesh(part, 0.2)
        self.fine = _fine(part)               # for the way out of the steel
        self._below: dict = {}

    @staticmethod
    def mesh(solid, angle: float = 0.3, tol: float = 0.1):
        """Triangles of the solid (n × 3 × 3); measured on a copy, so no mesh stays on the solid itself."""
        import numpy as np
        verts, tris = solid.copy().tessellate(tol, angle)
        v = np.array([(p.x, p.y, p.z) for p in verts], float)
        return v[np.array(tris, dtype=np.int64)] if len(tris) else np.zeros((0, 3, 3))

    @staticmethod
    def _union(tri):
        import shapely
        polys = shapely.polygons(tri[:, :, :2]) if len(tri) else []
        polys = polys[shapely.area(polys) > 1e-6] if len(polys) else polys
        return shapely.union_all(polys).buffer(0) if len(polys) else shapely.Polygon()

    def below(self, z: float):
        """Plan view of the part material below height z (its faces lower than z)."""
        k = round(z, 2)
        if k not in self._below:
            low = self.tri[self.tri[:, :, 2].min(axis=1) < z - 0.05]
            self._below[k] = self._union(low)
        return self._below[k]

    def of(self, solid):
        import numpy as np
        tri = self.mesh(solid)
        if not len(tri):
            return None
        a, b = tri[:, 1, :2] - tri[:, 0, :2], tri[:, 2, :2] - tri[:, 0, :2]
        up = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0] > 0             # seen from above a closed solid is its faces that look up
        return self._union(tri[up] if np.any(up) else tri)


class _Steel:
    """A piece of mould steel as upright lines on a fine grid: its volume and top, whole or inside an outline seen from above,
    and how much part material it meets on its way out. 31 Dec 2026: before, that was cut out as exact solids; on a cup
    with a handle one such cut of two curved faces did not end, and the part page waited for it for ever."""
    MOST_LINES = 1_000_000

    def __init__(self, solid):
        self.tri = _fine(solid)
        lo, hi = (self.tri.reshape(-1, 3).min(axis=0), self.tri.reshape(-1, 3).max(axis=0)) if len(self.tri) else ((0, 0), (0, 0))
        wide, deep = float(hi[0] - lo[0]), float(hi[1] - lo[1])
        self.h = h = max(min(0.25, min(wide, deep) / 12), 0.05, (wide * deep / self.MOST_LINES) ** 0.5)
        self.x0, self.y0 = lo[0] + 0.3711 * h, lo[1] + 0.4237 * h
        self.nx, self.ny = int(wide / h) + 1, int(deep / h) + 1
        self.lines = _columns(self.tri, self.x0, self.y0, h, self.nx, self.ny)

    def inside(self, region):
        """Which lines are inside the outline (None = all)."""
        import numpy as np
        if region is None:
            return np.ones(self.nx * self.ny, bool)
        import shapely
        gx, gy = np.meshgrid(self.x0 + self.h * np.arange(self.nx), self.y0 + self.h * np.arange(self.ny), indexing="ij")
        return shapely.contains_xy(region, gx.ravel(), gy.ravel())

    def size(self, mine) -> tuple[float, float]:
        """(volume mm³, top z) of the steel on these lines."""
        import numpy as np
        a = self.lines[mine]
        if not a.size or np.isnan(a).all():
            return 0.0, 0.0
        return float(np.nansum(a[:, 1::2] - a[:, ::2])) * self.h ** 2, float(np.nanmax(a))

    def meets(self, plan, mine, dx: float, dy: float) -> float:
        """Part material in the way of the steel moved by (dx, dy), mm³."""
        import numpy as np
        a = np.where(mine[:, None], self.lines, np.nan)
        b = _columns(plan.fine, self.x0 + dx, self.y0 + dy, self.h, self.nx, self.ny)
        cut = _overlap(a, b, self.nx, self.ny, self.h, 0.1)
        if cut:
            return cut
        # nothing wide: a finer look (0.05 mm) where the two come close - a thread flattened at the split line, a small lip
        near = np.flatnonzero(_shared(a, b, 0.02) > 0)
        if not len(near):
            return 0.0
        i, j = near // self.ny, near % self.ny
        i0, j0, i1, j1 = max(i.min() - 1, 0), max(j.min() - 1, 0), i.max() + 1, j.max() + 1
        wide, deep = (i1 - i0) * self.h, (j1 - j0) * self.h
        h = max(0.05, (wide * deep / self.MOST_LINES) ** 0.5)
        if h > 0.6 * self.h:
            return 0.0
        x0, y0, nx, ny = self.x0 + i0 * self.h, self.y0 + j0 * self.h, int(wide / h) + 1, int(deep / h) + 1
        a = _columns(self.tri, x0, y0, h, nx, ny)
        back = np.minimum(i0 + np.round(np.arange(nx) * h / self.h).astype(int), self.nx - 1)[:, None] * self.ny \
            + np.minimum(j0 + np.round(np.arange(ny) * h / self.h).astype(int), self.ny - 1)[None, :]
        a = np.where(mine[back.ravel()][:, None], a, np.nan)
        return _overlap(a, _columns(plan.fine, x0 + dx, y0 + dy, h, nx, ny), nx, ny, h, 0.05)


def _shared(a, b, least: float):
    """Height that two solids share on every line (their lines from _columns); overlaps up to least mm do not count."""
    import numpy as np
    both = np.zeros(len(a))
    for i in range(a.shape[1] // 2):
        for j in range(b.shape[1] // 2):
            d = np.minimum(a[:, 2 * i + 1], b[:, 2 * j + 1]) - np.maximum(a[:, 2 * i], b[:, 2 * j])
            both += np.where(d > least, d, 0.0)
    return both


def _overlap(a, b, nx: int, ny: int, h: float, least: float) -> float:
    """The volume two solids share, mm³. Counted where they overlap by more than least mm in height on a line and on the four
    lines next to it: less is only the two meshes (0.02 mm) of faces that touch."""
    import numpy as np
    g = np.pad(_shared(a, b, least).reshape(nx, ny), 1)
    sure = np.minimum.reduce([g[1:-1, 1:-1], g[:-2, 1:-1], g[2:, 1:-1], g[1:-1, :-2], g[1:-1, 2:]]) > 0
    near = np.pad(sure, 1)                               # the lines round a sure one count too: the whole overlap, not its middle
    near = near[1:-1, 1:-1] | near[:-2, 1:-1] | near[2:, 1:-1] | near[1:-1, :-2] | near[1:-1, 2:]
    return float(g[1:-1, 1:-1][near].sum()) * h ** 2


def _columns(tri, x0: float, y0: float, h: float, nx: int, ny: int):
    """Where upright lines on a grid go in and out of a mesh: one row per line, heights in, out, in, out … (nan = no more).
    A line that meets the mesh an odd number of times (it runs through an edge) counts as empty."""
    import numpy as np
    if not len(tri):
        return np.full((nx * ny, 0), np.nan)
    x, y, z = tri[:, :, 0], tri[:, :, 1], tri[:, :, 2]
    i0 = np.clip(np.ceil((x.min(axis=1) - x0) / h), 0, nx).astype(np.int64)
    i1 = np.clip(np.floor((x.max(axis=1) - x0) / h), -1, nx - 1).astype(np.int64)
    j0 = np.clip(np.ceil((y.min(axis=1) - y0) / h), 0, ny).astype(np.int64)
    j1 = np.clip(np.floor((y.max(axis=1) - y0) / h), -1, ny - 1).astype(np.int64)
    ni, nj = np.maximum(i1 - i0 + 1, 0), np.maximum(j1 - j0 + 1, 0)
    n = ni * nj
    k = np.repeat(np.arange(len(tri)), n)                             # one entry per triangle and line in its box
    off = np.arange(len(k)) - np.repeat(np.cumsum(n) - n, n)
    i, j = i0[k] + off // np.maximum(nj[k], 1), j0[k] + off % np.maximum(nj[k], 1)
    px, py = x0 + i * h, y0 + j * h
    det = (y[:, 1] - y[:, 2]) * (x[:, 0] - x[:, 2]) + (x[:, 2] - x[:, 1]) * (y[:, 0] - y[:, 2])
    good = np.abs(det[k]) > 1e-12
    k, i, j, px, py = k[good], i[good], j[good], px[good], py[good]
    a = ((y[k, 1] - y[k, 2]) * (px - x[k, 2]) + (x[k, 2] - x[k, 1]) * (py - y[k, 2])) / det[k]
    b = ((y[k, 2] - y[k, 0]) * (px - x[k, 2]) + (x[k, 0] - x[k, 2]) * (py - y[k, 2])) / det[k]
    c = 1 - a - b
    inside = (a >= 0) & (b >= 0) & (c >= 0)
    line = (i * ny + j)[inside]
    zz = (a * z[k, 0] + b * z[k, 1] + c * z[k, 2])[inside]
    order = np.lexsort((zz, line))
    line, zz = line[order], zz[order]
    count = np.bincount(line, minlength=nx * ny)
    nth = np.arange(len(line)) - np.repeat(np.cumsum(count) - count, count)
    width = int(count.max()) if len(line) else 0
    out = np.full((nx * ny, width + width % 2), np.nan)
    out[line, nth] = zz
    out[count % 2 == 1] = np.nan
    return out


def _fine(s):
    """The fine mesh of a solid, made once."""
    if "_dtc_fine" not in s.__dict__:
        s.__dict__["_dtc_fine"] = _Plan.mesh(s, 0.1, 0.02)
    return s.__dict__["_dtc_fine"]


def _bb(s):
    """The box of a solid from its fine mesh (0.02 mm): the box from the curved faces themselves takes up to 3 s a time, and there
    are some 50 to measure on a cup."""
    if "_dtc_fine_box" not in s.__dict__:
        p = _fine(s).reshape(-1, 3)
        b = cq.occ_impl.geom.Bnd_Box()
        b.Update(*[float(v) for v in (*p.min(axis=0), *p.max(axis=0))])
        s.__dict__["_dtc_fine_box"] = cq.BoundBox(b)
    return s.__dict__["_dtc_fine_box"]


def _vol(s) -> float:
    try:
        return float(s.Volume())
    except Exception:  # noqa: BLE001
        return 0.0


def _clear(plan: _Plan, steel_plan, ztop: float, dx: float = 0.0, dy: float = 0.0) -> bool:
    import shapely
    from shapely import affinity
    moved = affinity.translate(steel_plan, dx, dy)
    try:
        return moved.intersection(plan.below(ztop)).area < 0.5
    except shapely.errors.GEOSException:                       # outlines that nearly touch: again, snapped to 1 µm
        return shapely.intersection(moved, plan.below(ztop), grid_size=0.001).area < 0.5


def _free_down(plan, steel, pl: float, tol: float = 1.0) -> bool:
    """Stage 82d: the steel stands on the parting plane in every column, so no part material is under it anywhere - it can
    stay with the core while the part is pushed off (+Z). Exact test: the steel has no face looking down above the
    parting plane (such a face sits on the part; steel above and below a part feature in one column is caught too)."""
    if _vol(steel) < 0.5:
        return False
    down = 0.0
    for f in steel.copy().Faces():
        vs, tris = f.tessellate(0.1, 0.3)
        for a, b, c in tris:
            p0, p1, p2 = vs[a], vs[b], vs[c]
            area = (p1 - p0).cross(p2 - p0).Length / 2
            if area < 1e-9:
                continue
            cen = (p0 + p1 + p2) * (1 / 3)
            if cen.z > pl + 0.05 and f.normalAt(cen).z < -0.05:
                down += area
                if down > tol:
                    return False
    return any(v.Z <= pl + 0.05 for v in steel.Vertices()) or _bb(steel).zmin <= pl + 0.05       # the box only when it decides


def _path_cut(plan, steel: _Steel, mine, d, stroke: float, limit: float) -> float:
    """Part material the steel cuts on its way out (largest of a third, two thirds and the full stroke), mm³. Above the limit
    this is no way out, so the other places are not worked out any more."""
    cut = 0.0
    for f in (1 / 3, 2 / 3, 1.0):
        cut = max(cut, steel.meets(plan, mine, d[0] * stroke * f, d[1] * stroke * f))
        if cut > limit:
            break
    return cut


def _stroke(plan, steel: _Steel, steel_plan, d, clear_mm, max_mm, scrape_pct=0.0, shorter_than=math.inf, region=None):
    """(stroke, scraped mm³) along d: the smallest stroke (0.5 mm steps) that clears the steel (only its part inside the outline
    region), plus the clearance; the steel may scrape at most scrape_pct % of its volume on the way. None when no stroke
    does, or none shorter than the one already found."""
    mine = steel.inside(region)
    volume, ztop = steel.size(mine)
    if region is not None:
        steel_plan = steel_plan.intersection(region)
    t = 0.5
    while t <= max_mm and t + clear_mm < shorter_than:
        if _clear(plan, steel_plan, ztop, d[0] * t, d[1] * t):
            s = t + clear_mm
            limit = max(0.05, scrape_pct / 100 * volume)
            cut = _path_cut(plan, steel, mine, d, s, limit)
            return (s, cut if cut > 0.05 else 0.0) if cut <= limit else None
        t += 0.5
    return None


def _box(x0, y0, z0, x1, y1, z1):
    return cq.Solid.makeBox(max(x1 - x0, 0.01), max(y1 - y0, 0.01), max(z1 - z0, 0.01), cq.Vector(x0, y0, z0))


def _prism(pts, z0, z1):
    w = cq.Workplane("XY").workplane(offset=z0).polyline(pts).close().extrude(z1 - z0)
    return w.val()


def _rings(steel):
    """Ways to split steel all round the part: two halves (across X, across Y) and four quarters cut on the diagonals
    of its plan box, each piece as (direction it moves out, its outline seen from above, how to cut it out of the steel)."""
    from shapely.geometry import Polygon, box
    b = _bb(steel)
    z0, z1 = b.zmin - 1, b.zmax + 1
    big = 10 * max(b.xlen, b.ylen, 10.0)
    cx, cy = b.center.x, b.center.y
    out = []
    for d in (DIRS[0], DIRS[2]):
        if d[0]:
            pos, neg = (cx, cy - big, cx + big, cy + big), (cx - big, cy - big, cx, cy + big)
        else:
            pos, neg = (cx - big, cy, cx + big, cy + big), (cx - big, cy - big, cx + big, cy)
        out.append([(way, box(*q), lambda q=q: steel.intersect(_box(q[0], q[1], z0, q[2], q[3], z1)))
                    for way, q in ((d, pos), ((-d[0], -d[1]), neg))])
    k = big / max(b.xlen, b.ylen, 1.0)
    c = [(cx + (b.xmax - cx) * k, cy + (b.ymax - cy) * k), (cx + (b.xmin - cx) * k, cy + (b.ymax - cy) * k),
         (cx + (b.xmin - cx) * k, cy + (b.ymin - cy) * k), (cx + (b.xmax - cx) * k, cy + (b.ymin - cy) * k)]
    o = (cx, cy)
    quarters = [((1.0, 0.0), [o, c[3], c[0]]), ((0.0, 1.0), [o, c[0], c[1]]), ((-1.0, 0.0), [o, c[1], c[2]]),
                ((0.0, -1.0), [o, c[2], c[3]])]
    out.append([(d, Polygon(pts), lambda pts=pts: steel.intersect(_prism(pts, z0, z1))) for d, pts in quarters])
    return out


def _step_ok(steel, pl: float, R: dict) -> bool:
    """A step of the parting line is sturdy: not higher than step_slender_max × its thinnest plan width."""
    b = _bb(steel)
    return (b.zmax - pl) <= R["step_slender_max"] * max(min(b.xlen, b.ylen), 1e-6)


def _thicken(cavity, plan, steel, pl: float, R: dict):
    """A slender step (a bump high up on the outside wall) made sturdy: widened away from the part, across its thin side,
    until it is step_slender_max × as wide as it is high. None when the wider step would reach under the part."""
    b = _bb(steel)
    need = 1.02 * (b.zmax - pl) / R["step_slender_max"]
    cb = _bb(cavity)
    if b.ylen <= b.xlen:
        sign = 1.0 if b.center.y > 0 else -1.0
        y0, y1 = (b.ymin, min(b.ymin + need, cb.ymax)) if sign > 0 else (max(b.ymax - need, cb.ymin), b.ymax)
        box = _box(b.xmin, y0, pl, b.xmax, y1, b.zmax)
    else:
        sign = 1.0 if b.center.x > 0 else -1.0
        x0, x1 = (b.xmin, min(b.xmin + need, cb.xmax)) if sign > 0 else (max(b.xmax - need, cb.xmin), b.xmax)
        box = _box(x0, b.ymin, pl, x1, b.ymax, b.zmax)
    wide = cavity.intersect(box)
    pieces = [q for q in wide.Solids() if q.Volume() > 1.0] if _vol(wide) > 0 else []
    if not pieces:
        return None
    wide = max(pieces, key=lambda q: q.Volume())       # the piece that holds the locked steel
    if not _free_down(plan, wide, pl) or not _step_ok(wide, pl, R):
        return None
    return wide


def step_parting(sp: dict, part_type: str, grow: float = 1.0) -> list:
    """Stage 82d: a stepped parting line. Cavity steel locked under the part (a face looking down, e.g. a bump on the outside
    wall or a recessed underside) that sits on the parting plane and is clear of the part below it is given to the core:
    the core rises there (a step in the parting line) and the cavity no longer holds steel under the part. Changes sp in
    place (cavity, core, release places) and returns the steps [{"at", "box", "height", "places", "volume_mm3"}]; steps
    closer than step_merge_mm are one step. Places it cannot free stay for analyse (slide, or a review note)."""
    places = (sp.get("release") or {}).get("places") or []
    if part_type not in TYPES or not places or sp.get("steps") is not None:
        return sp.get("steps") or []
    R = rules(part_type)
    s, pl, cavity = sp["part"], sp["pl"], sp["cavity"]
    plan = None
    done, keep = [], []
    for p in places:
        if p["half"] != "cavity":
            keep.append(p)
            continue
        x0, y0, z0, x1, y1, z1 = p["box"]
        try:
            steel = cavity.intersect(_box(x0 - grow, y0 - grow, pl, x1 + grow, y1 + grow, z1))
            pieces = [q for q in steel.Solids() if q.Volume() > 0.5] if _vol(steel) >= 1.0 else []
            if not pieces:
                keep.append(p)
                continue
            if plan is None:
                plan = _Plan(s)
            # each separate piece of steel on its own: one standing on the parting plane in every column goes to the core
            # (sturdy, or widened away from the part); one with part material under it is a hook - left for the slides
            free, hooked = [], []
            for q in pieces:
                ok = _free_down(plan, q, pl)
                if ok and not _step_ok(q, pl, R):
                    q2 = _thicken(cavity, plan, q, pl, R)
                    ok, q = q2 is not None, (q2 if q2 is not None else q)
                (free if ok else hooked).append(q)
            if not free:
                keep.append(p)
                continue
            done.append((p, free[0].fuse(*free[1:]).clean() if len(free) > 1 else free[0]))
            if hooked:                                   # the rest of the place: its own box, for analyse
                hb = [_bb(q) for q in hooked]
                keep.append(dict(p, box=[min(b.xmin for b in hb), min(b.ymin for b in hb), min(b.zmin for b in hb),
                                         max(b.xmax for b in hb), max(b.ymax for b in hb), max(b.zmax for b in hb)]))
        except Exception:  # noqa: BLE001 - not worked out here: analyse says what it is
            keep.append(p)
    if not done:
        sp["steps"] = []
        return []
    steel = done[0][1].fuse(*[d[1] for d in done[1:]]).clean() if len(done) > 1 else done[0][1]
    sp["cavity"] = cavity.cut(steel)
    sp["core"] = sp["core"].fuse(steel).clean()
    sp["release"] = dict(sp["release"], places=keep, cavity=sum(1 for p in keep if p["half"] == "cavity"))
    merge = R["step_merge_mm"]
    steps: list = []
    for p, st in done:
        b = _bb(st)
        box = [b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax]
        near = lambda q: all(box[i] <= q["box"][i + 3] + merge and q["box"][i] <= box[i + 3] + merge for i in (0, 1))  # noqa: E731
        g = next((g for g in steps if near(g)), None)
        if g is None:
            steps.append({"box": box, "places": 1, "volume_mm3": st.Volume(), "at": [p.get("at")]})
        else:
            g["box"] = [min(g["box"][i], box[i]) for i in range(3)] + [max(g["box"][i], box[i]) for i in range(3, 6)]
            g["places"] += 1
            g["volume_mm3"] += st.Volume()
            g["at"].append(p.get("at"))
    for g in steps:
        g["height"] = round(g["box"][5] - pl, 2)
        g["box"] = [round(v, 2) for v in g["box"]]
        g["volume_mm3"] = round(g["volume_mm3"], 1)
        g["at"] = g["at"][0]
    sp["steps"] = steps
    return steps


def analyse(sp: dict, part_type: str, eject_stroke: float | None = None, grow: float = 1.0) -> dict:
    """Side actions of one cavity (design coordinates of split_core_cavity).

    Returns {"slides": [{"dir", "core" (solid), "centre", "stroke", "kind": "hole" | "shaped"}], "lifters": [{"head",
    "dir", "stroke", "angle_deg", "at"}], "stepped": [{"steel", "at"}], "open": [{"half", "at", "why"}]}."""
    out = {"slides": [], "lifters": [], "stepped": [], "open": [], "threads": []}
    for h in sp.get("side_holes") or []:
        out["slides"].append({"dir": tuple(h["dir"]), "core": h["core"], "centre": tuple(h["centre"]), "stroke": None,
                              "kind": "hole"})
    places = (sp.get("release") or {}).get("places") or []
    if part_type not in TYPES or not places:
        return out
    R = rules(part_type)
    s, pl, cavity, core = sp["part"], sp["pl"], sp["cavity"], sp["core"]
    plan = _Plan(s)
    for p in places:
        x0, y0, z0, x1, y1, z1 = p["box"]
        at = p.get("at") or [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1), round(z1, 1)]
        try:
            if p["half"] == "cavity":
                steel = cavity.intersect(_box(x0 - grow, y0 - grow, pl, x1 + grow, y1 + grow, z1))
                if _vol(steel) < 1.0:
                    out["open"].append({"half": "cavity", "at": at, "why": "no steel found under the place"})
                    continue
                sb = _bb(steel)
                sp_plan = plan.of(steel)
                if sb.zmin <= pl + 0.05 and _clear(plan, sp_plan, sb.zmax):
                    if _step_ok(steel, pl, R):
                        out["stepped"].append({"steel": steel, "at": at})       # stage 82d: a step of the parting line
                    else:
                        out["open"].append({"half": "cavity", "at": at, "why": f"a step of the parting line here would be a "
                                            f"thin blade of steel {sb.zmax - pl:.0f} mm high: widen it or use a slide"})
                    continue
                best, lines = None, _Steel(steel)
                for d in DIRS:
                    st = _stroke(plan, lines, sp_plan, d, R["slide_clearance_mm"], R["slide_stroke_max_mm"],
                                 shorter_than=best[1] if best else math.inf)
                    if st is not None and (best is None or st[0] < best[1]):
                        best = (d, st[0])
                if best:
                    out["slides"].append({"dir": best[0], "core": steel, "centre": (sb.center.x, sb.center.y, sb.center.z),
                                          "stroke": round(best[1], 1), "kind": "shaped", "at": at})
                    continue
                # a ring round the part (outside groove / thread): two halves moving apart, or four quarters (one per
                # side) when the halves would have to slide along a straight groove; the one with the shortest stroke
                options = []
                for option in _rings(steel):
                    got = []
                    for d, region, cut_out in option:
                        if lines.size(lines.inside(region))[0] < 1.0:
                            continue
                        st = _stroke(plan, lines, sp_plan, d, R["slide_clearance_mm"], R["slide_stroke_max_mm"],
                                     R["slide_scrape_max_pct"], region=region)
                        if st is None:
                            got = None
                            break
                        got.append((d, cut_out, st[0], st[1]))
                    if got:
                        options.append(got)
                split = None
                if options:
                    shortest = min(max(g[2] for g in o) for o in options)
                    fit = [o for o in options if max(g[2] for g in o) <= R["slide_split_stroke_ratio"] * shortest]
                    split = min(fit, key=lambda o: (len(o), max(g[2] for g in o)))
                if split:
                    for d, cut_out, st, cut in split:
                        half = cut_out()
                        hb = _bb(half)
                        out["slides"].append({"dir": d, "core": half, "centre": (hb.center.x, hb.center.y, hb.center.z),
                                              "stroke": round(st, 1), "kind": "shaped", "at": at, "ring": len(split),
                                              "scrape_mm3": round(cut, 2)})
                    continue
                out["open"].append({"half": "cavity", "at": at, "why": "no side movement frees the steel under it"})
            else:
                ring = p.get("ring")
                if ring and ring.get("helix"):
                    # stage 82b: a thread inside the part - an unscrewing core turns out of it
                    if part_type != "plastic":
                        out["open"].append({"half": "core", "at": at, "why": "a thread inside a die-cast part: machine it, "
                                            "or an unscrewing core by the designer"})
                        continue
                    out["threads"].append(_thread(p, ring, core, R))
                    continue
                if ring:
                    out["open"].append({"half": "core", "at": at, "why": "a groove or rib all round the inside: it needs a "
                                        "collapsible core"})
                    continue
                if part_type != "plastic":
                    out["open"].append({"half": "core", "at": at, "why": "dies have no lifters"})
                    continue
                cb = _bb(core)
                head = core.intersect(_box(x0 - grow, y0 - grow, z0 - 0.01, x1 + grow, y1 + grow, cb.zmax))
                if _vol(head) < 1.0:
                    out["open"].append({"half": "core", "at": at, "why": "no steel found over the place"})
                    continue
                # only the column part of the core that sits over the place (the core above the part's own inside)
                pieces = sorted(head.Solids(), key=lambda q: -q.Volume())
                head = pieces[0] if pieces else head
                hb = _bb(head)
                h_plan = plan.of(head)
                best, lines = None, _Steel(head)
                for d in DIRS:
                    st = _stroke(plan, lines, h_plan, d, R["lifter_clearance_mm"], 40.0,
                                 shorter_than=best[1] if best else math.inf)
                    if st is not None and (best is None or st[0] < best[1]):
                        best = (d, st[0])
                if not best:
                    out["open"].append({"half": "core", "at": at, "why": "no inward movement frees the core steel over it"})
                    continue
                es = float(eject_stroke or 0.0)
                ang = math.degrees(math.atan(best[1] / es)) if es > 0 else 0.0     # no stroke known (tool cost): not checked
                if ang > R["lifter_angle_max_deg"]:
                    out["open"].append({"half": "core", "at": at, "why": f"the lifter would need {ang:.1f}° (more than "
                                        f"lifter_angle_max_deg {R['lifter_angle_max_deg']:g}°) for a {best[1]:.1f} mm stroke"})
                    continue
                out["lifters"].append({"head": head, "dir": best[0], "stroke": round(best[1], 1),
                                       "angle_deg": round(max(ang, 1.0), 1), "at": at, "box": p["box"]})
        except Exception as exc:  # noqa: BLE001 - one place that cannot be worked out is a review note, not a stopped design
            out["open"].append({"half": p["half"], "at": at, "why": f"could not be worked out ({exc})"})
    return out


def _thread(p: dict, ring: dict, core, R: dict) -> dict:
    """The threaded core: the core steel inside the thread's outer radius (+0.5 mm) from the parting plane up, turned out
    by thread length / pitch + unscrew_extra_turns turns."""
    cx, cy = ring["centre"]
    x0, y0, z0, x1, y1, z1 = p["box"]
    r_out = max(x1 - x0, y1 - y0) / 2 + 0.5
    cb = _bb(core)
    cyl = cq.Solid.makeCylinder(r_out, cb.zmax - cb.zmin + 2, cq.Vector(cx, cy, cb.zmin - 1))
    steel = core.intersect(cyl)
    pieces = sorted(steel.Solids(), key=lambda q: -q.Volume()) if _vol(steel) > 0 else []
    steel = pieces[0] if pieces else steel
    length = z1 - z0
    pitch = float(ring.get("pitch") or length)
    turns = length / pitch + R["unscrew_extra_turns"]
    return {"steel": steel, "centre": (cx, cy), "r_out": round(r_out, 2), "z0": z0, "z1": z1, "pitch": round(pitch, 2),
            "length": round(length, 1), "turns": round(turns, 2), "at": p.get("at")}


def rack_travel(turns: float, part_type: str = "plastic") -> float:
    """Rack travel (mm) for the turns: the rack drives a pinion on the step-up gear shaft."""
    R = rules(part_type)
    return turns * math.pi * R["unscrew_pinion_d_mm"] / max(R["unscrew_step_up"], 1e-6)


def drive(cavities: int, typed: str | None, turns: float = 0.0, part_type: str = "plastic") -> tuple[str, str]:
    """(drive, why) of an unscrewing core: what you chose under Tool features, else the rule (owner's decision): a rack
    and gear up to unscrew_rack_max_cavities when its travel fits unscrew_rack_travel_max_mm, else an electric servo motor."""
    if typed in DRIVES:
        return typed, "your choice under Tool features"
    R = rules(part_type)
    lim, tmax = R["unscrew_rack_max_cavities"], R["unscrew_rack_travel_max_mm"]
    travel = rack_travel(turns, part_type)
    if cavities > lim:
        return "servo", f"{cavities} cavities > unscrew_rack_max_cavities {lim:g} (EXAMPLE rule)"
    if travel > tmax:
        return "servo", (f"the rack would travel {travel:.0f} mm > unscrew_rack_travel_max_mm {tmax:g} (EXAMPLE rule)")
    return "rack", (f"{cavities} cavit{'y' if cavities == 1 else 'ies'} ≤ unscrew_rack_max_cavities {lim:g} and rack travel "
                    f"{travel:.0f} mm ≤ {tmax:g} mm (EXAMPLE rules)")


def open_counts(res: dict, merge: float, part_type: str = "plastic") -> tuple[int, int]:
    """Owner's decision (R6 part 2): a slide or lifter that could not be shaped still counts in the tool cost. Places not
    freed, grouped like the shaped ones (within merge mm): (slides per cavity, lifters per cavity). A locked place of the
    cavity is a slide; of the core a lifter (plastic moulds; dies have no lifters)."""
    out = []
    for half in ("cavity", "core"):
        groups: list = []
        for o in res.get("open") or []:
            if o["half"] != half or not o.get("at"):
                continue
            g = next((g for g in groups if any(math.dist(o["at"][:2], q[:2]) <= merge for q in g)), None)
            if g is None:
                groups.append([o["at"]])
            else:
                g.append(o["at"])
        out.append(len(groups))
    return out[0], (out[1] if part_type == "plastic" else 0)


def counts(res: dict, merge: float) -> dict:
    """Slides per cavity (side holes and shaped slides on the same side within merge mm are one slide) and lifters."""
    groups: list = []
    for a in res["slides"]:
        g = next((g for g in groups if g["dir"] == a["dir"]
                  and any(math.dist(a["centre"][:2], q["centre"][:2]) <= merge for q in g["items"])), None)
        if g is None:
            groups.append({"dir": a["dir"], "items": [a]})
        else:
            g["items"].append(a)
    return {"slides": len(groups), "lifters": len(res["lifters"]), "groups": groups}


_FOUND: dict = {}


def found(shape, part_type: str, axis: str, key=None) -> dict:
    """Slides and lifters per cavity worked out from the part for the tool cost (same analysis as the mould design;
    cached by key, e.g. the file's content hash). {"slides", "lifters", "steps" (built), "stepped" (not built), "open"}."""
    from .tool_design import Rules
    from . import mould_design
    if key is not None and key in _FOUND:
        return _FOUND[key]
    R = Rules(part_type)
    bb = mould_design._orient(shape, axis).BoundingBox()
    sp = mould_design.split_core_cavity(shape, axis, R("shrinkage_pct") / 100, bb.xlen + 50, bb.ylen + 50,
                                        R("cavity_wall_mm"), close_mm=R("side_hole_close_mm", 0.0),
                                        step_mm=R("side_hole_step_mm", 1.0))
    steps = step_parting(sp, part_type)             # stage 82d: steps of the parting line, as the mould design builds them
    res = analyse(sp, part_type)
    merge = float((mould_db.sizing_rules(part_type).get("undercut_merge_mm") or {}).get("value") or 120.0)
    c = counts(res, merge)
    os_, ol = open_counts(res, merge, part_type)
    out = {"slides": c["slides"] + os_, "lifters": c["lifters"] + ol, "open_slides": os_, "open_lifters": ol, "steps": len(steps),
           "step_mm": max((g["height"] for g in steps), default=0.0), "stepped": len(res["stepped"]), "open": len(res["open"]),
           "threads": [{k: t[k] for k in ("pitch", "length", "turns", "r_out")} for t in res.get("threads") or []]}
    if key is not None:
        _FOUND[key] = out
    return out
