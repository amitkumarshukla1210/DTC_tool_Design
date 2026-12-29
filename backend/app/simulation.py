"""Simulation & analysis v1 (roadmap stage 6) for plastic mouldings and die castings.

    mesh                -> wall thickness per face (ray from the face into the part), draft angle per face to the
                           opening direction, undercut faces (concept.py)
    maps + rules        -> thin / thick (sink-risk) / low-draft / undercut areas
    Simulation rules    -> cooling / solidification time -> cycle time; flow length / wall -> pressure -> clamp force
    clamp force         -> smallest machine of Parameters → trial_machine_process whose tonnage takes it
    all of it           -> "Corrections required" and a coloured PDF report

Every number comes from Mould & die database → Simulation rules (formulas evaluated in order, each may use the
ones before), Parameters, Insert moulding rules and the 3D file. Analytical estimates, not Moldflow accuracy.
"""

from __future__ import annotations

from . import timing  # noqa: E402 - speed work: seconds per step (no result changes)

import io
import math
import os

import numpy as np

from . import concept, costing_setup, formula, master_data, mould_db, register_setup

REQUIRED = ("min_draft_deg", "thin_ratio", "sink_ratio", "cycle_s", "clamp_t")
SIM_VARS = concept.CONCEPT_VARS | {
    "max_wall_mm": "Thickest wall: 95th percentile of the measured thickness, by area (mm)",
    "min_wall_mm": "Thinnest wall: 5th percentile of the measured thickness, by area (mm)",
    "thick_width_ratio": "Shape of the thickest section: its width across ÷ its thickness (about 1 = a solid boss / rod, much more = a plate)",
    "flow_length_mm": "Flow length estimate = part_l + part_h (gate on one edge) (mm)",
    "shot_weight_g": "Shot weight = part weight (body only, inserts excluded) × cavities (g)",
    "inserts_per_shot": "Moulded-in inserts × cavities",
}


def sample_env(part_type: str) -> dict:
    """Variables a Simulation rule can use, with sample values (to check the rules)."""
    env = {k: 1.0 for k in SIM_VARS}
    env |= {k: float(v) for k, v in master_data.parameters(part_type).items() if isinstance(v, (int, float))}
    if part_type == "plastic":
        env |= {k: float(r["value"]) for k, r in register_setup.insert_rules().items()}
    return env


# Thick-section shape and coring (audit after stage 56): rows added to Simulation rules (plastic, EXAMPLE); the shipped cooling_s
# row takes the shape factors only while it is still the shipped formula (approved), as the update kit does.
COOL_OLD = "max_wall_mm ** 2 / (9.8696 * diffusivity_mm2_s) * log(4 / 3.1416 * (melt_c - mould_c) / (eject_c - mould_c))"
COOL_NEW = "max_wall_mm ** 2 / (cool_shape_factor * diffusivity_mm2_s) * log(cool_log_factor * (melt_c - mould_c) / (eject_c - mould_c))"
SEED_RULES = [  # step, name, formula, unit, label
    (7.5, "thick_is_rod", "1 if thick_width_ratio <= 1.6 else 0", "",
     "Thickest section round (solid boss column, rod: about as wide as thick, width ÷ thickness ≤ 1.6) = 1, a plate = 0"),
    (7.6, "cool_shape_factor", "23.13 if thick_is_rod > 0 else 9.8696", "",
     "Cooling shape factor: a rod cools from all round (4 × 2.405² = 23.13), a plate from two faces (π² = 9.87)"),
    (7.7, "cool_log_factor", "1.602 if thick_is_rod > 0 else 4 / 3.1416", "",
     "Cooling log factor of the centre-line formula: rod 1.602, plate 4 / π = 1.273"),
    (13.1, "cooling_cored_s", "wall_mm ** 2 / (9.8696 * diffusivity_mm2_s) * log(4 / 3.1416 * (melt_c - mould_c) / (eject_c - mould_c))", "s",
     "Cooling time if the thick sections are cored out to the nominal wall"),
    (13.2, "cycle_cored_s", "fill_s + cooling_cored_s + open_eject_s + insert_load_s", "s",
     "Cycle time if the thick sections are cored out to the nominal wall"),
]


def seed() -> dict:
    """Add the thick-section rows that are missing (plastic); change cooling_s only while it is still the shipped formula."""
    d = mould_db.tables()
    have = {(r["part_type"], r["name"]) for r in d["simulation_rules"]}
    out = {"rules": 0, "cooling_s": 0}
    for step, name, f, unit, label in SEED_RULES:
        if ("plastic", name) not in have:
            d["simulation_rules"].append({"part_type": "plastic", "step": step, "name": name, "formula": f, "unit": unit, "label": label,
                                          "is_example": True, "notes": "EXAMPLE - audit after stage 56: thick boss columns cool as rods"})
            out["rules"] += 1
    for r in d["simulation_rules"]:
        if r["part_type"] == "plastic" and r["name"] == "cooling_s" and r["formula"].replace(" ", "") == COOL_OLD.replace(" ", ""):
            r["formula"] = COOL_NEW
            r["label"] = "Cooling time of the thickest section (centre-line formula; rod or plate shape)"
            out["cooling_s"] = 1
    if out["rules"] or out["cooling_s"]:
        mould_db.write(d)
    return out


def _rules(part_type: str) -> list[dict]:
    rows = sorted((r for r in mould_db.tables()["simulation_rules"] if r["part_type"] == part_type), key=lambda r: r["step"])
    missing = [k for k in REQUIRED if k not in {r["name"] for r in rows}]
    if missing:
        raise ValueError(f"Mould & die database → Simulation rules has no {', '.join(missing)} for '{part_type}'.")
    return rows


def _triangle_grid(tri: np.ndarray, resolution: int = 96) -> dict:
    bounds_min, bounds_max = tri.min(axis=1), tri.max(axis=1)
    lo, hi = bounds_min.min(axis=0), bounds_max.max(axis=0)
    span = hi - lo
    cell = float(max(span) / resolution)
    dims = np.maximum(1, np.ceil(span / cell).astype(int))
    cell_min = np.minimum(dims - 1, np.maximum(0, np.floor((bounds_min - lo) / cell).astype(int)))
    cell_max = np.minimum(dims - 1, np.floor((bounds_max - lo) / cell).astype(int))
    widths = cell_max - cell_min + 1
    counts = widths.prod(axis=1)
    oversized = np.flatnonzero(counts > 512)
    counts[oversized] = 0
    tri_ids = np.repeat(np.arange(len(tri), dtype=np.int32), counts)
    offsets = np.arange(len(tri_ids)) - np.repeat(np.cumsum(counts) - counts, counts)
    x_width = np.repeat(widths[:, 0], counts)
    y_width = np.repeat(widths[:, 1], counts)
    x = np.repeat(cell_min[:, 0], counts) + offsets % x_width
    y = np.repeat(cell_min[:, 1], counts) + (offsets // x_width) % y_width
    z = np.repeat(cell_min[:, 2], counts) + offsets // (x_width * y_width)
    ny, nz = int(dims[1]), int(dims[2])
    keys = (x * ny + y) * nz + z
    order = np.argsort(keys)
    sorted_keys = keys[order]
    starts = np.r_[0, np.flatnonzero(np.diff(sorted_keys)) + 1] if len(order) else []
    buckets = {int(sorted_keys[start]): tri_ids[order[start:end]]
               for start, end in zip(starts, np.r_[starts[1:], len(order)])}
    return {"lo": lo, "hi": hi, "span": span, "cell": cell, "dims": dims,
            "buckets": buckets, "oversized": oversized}


def _ray_box(origin: np.ndarray, direction: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> tuple[float, float] | None:
    near, far = 0.0, math.inf
    for axis in range(3):
        if abs(direction[axis]) < 1e-15:
            if origin[axis] < lo[axis] or origin[axis] > hi[axis]:
                return None
            continue
        a = (lo[axis] - origin[axis]) / direction[axis]
        b = (hi[axis] - origin[axis]) / direction[axis]
        near = max(near, min(a, b))
        far = min(far, max(a, b))
        if far < near:
            return None
    return near, far


def _ray_triangles(origin: np.ndarray, direction: np.ndarray, tri: np.ndarray) -> tuple[float, int]:
    p0 = tri[:, 0]
    e1 = tri[:, 1] - p0
    e2 = tri[:, 2] - p0
    h = np.cross(np.broadcast_to(direction, e2.shape), e2)
    det = np.einsum("ij,ij->i", e1, h)
    valid = np.abs(det) > 1e-12
    inv_det = 1 / np.where(valid, det, 1)
    s = origin - p0
    u = inv_det * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = inv_det * np.einsum("j,ij->i", direction, q)
    distance = inv_det * np.einsum("ij,ij->i", e2, q)
    hit = valid & (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 1e-6)
    if not np.any(hit):
        return math.inf, -1
    k = int(np.argmin(np.where(hit, distance, math.inf)))
    return float(distance[k]), k


def thickness(tri: np.ndarray, n: np.ndarray, idx: np.ndarray, offset: float) -> np.ndarray:
    """Distance from sampled face centroids along inward normals to the next mesh face."""
    return thickness_hits(tri, n, idx, offset)[0]


def rim_corrected(tri: np.ndarray, n: np.ndarray, idx: np.ndarray, th: np.ndarray, offset: float, typical: float) -> np.ndarray:
    """Thickness with rims told from thick sections (stage 39 flow simulation, also the simulation report).

    A long ray may run along a wall (from a rim, an edge, through an opening) instead of across it: 4 more rays tilted by 40°
    tell a rim (thin sideways) from a thick section (thick every way). Two opposite tilted rays leaving a section of width W
    through its sides run d1 + d2 = W / sin 40° wherever the face is: the width is the smaller pair, never more than the
    straight ray. Only rays longer than 1.5 × `typical` (or that hit nothing) are checked."""
    sus = np.nonzero(~np.isfinite(th) | (th > 1.5 * typical))[0]
    tmin = th.copy()
    if len(sus):
        nn = n[idx[sus]]
        helper = np.where(np.abs(nn[:, [0]]) < 0.9, [[1.0, 0, 0]], [[0, 1.0, 0]])
        u = np.cross(nn, helper)
        u /= np.linalg.norm(u, axis=1)[:, None]
        w = np.cross(nn, u)
        c, sn = math.cos(math.radians(40)), math.sin(math.radians(40))
        tilted = np.stack([thickness_hits(tri, n, idx[sus], offset, -nn * c + side * sn)[0] for side in (u, -u, w, -w)], 1)
        tilted = np.where(np.isfinite(tilted), tilted, np.inf)
        width = np.minimum(tilted[:, 0] + tilted[:, 1], tilted[:, 2] + tilted[:, 3]) * sn
        tmin[sus] = np.fmin(np.where(np.isfinite(th[sus]), th[sus], np.inf), width)
        tmin[sus] = np.where(np.isfinite(tmin[sus]), tmin[sus], np.nan)
    return tmin


def thick_width_ratio(tri: np.ndarray, n: np.ndarray, idx: np.ndarray, th: np.ndarray, area: np.ndarray, thickest: float,
                      width=np.maximum) -> float:
    """Shape of the thickest section: from the middle of each face's section within 10 % of the thickest wall, the widths
    across it in two directions square to the measured one; the larger width ÷ the thickness, area-weighted median.
    About 1 = thick every way (a solid boss column, a rod: it cools from all round); much more = a plate (cools from two faces).
    width = np.minimum takes the smaller width instead: a tall post is round too, whatever its height (hot spots, cooling_design).
    99 when no section is measured. The Simulation rules decide with it (thick_is_rod)."""
    ok = np.isfinite(th) & (th >= 0.9 * thickest)
    sel = np.nonzero(ok)[0]
    if not len(sel) or thickest <= 0:
        return 99.0
    nn = n[idx[sel]]
    mid = tri[idx[sel]].mean(axis=1) - nn * (th[sel] / 2)[:, None]
    helper = np.where(np.abs(nn[:, [0]]) < 0.9, [[1.0, 0, 0]], [[0, 1.0, 0]])
    u = np.cross(nn, helper)
    u /= np.linalg.norm(u, axis=1)[:, None]
    w = np.cross(nn, u)
    d = np.stack([thickness_hits(tri, n, idx[sel], 0.0, v, mid)[0] for v in (u, -u, w, -w)], 1)
    d = np.where(np.isfinite(d), d, np.inf)
    ratio = width(d[:, 0] + d[:, 1], d[:, 2] + d[:, 3]) / th[sel]
    o = np.argsort(ratio)
    cum = np.cumsum(area[sel][o])
    r = float(ratio[o][min(np.searchsorted(cum, cum[-1] / 2), len(o) - 1)])
    return r if math.isfinite(r) else 99.0


def _thickness_hits_loop(tri: np.ndarray, n: np.ndarray, idx: np.ndarray, offset: float,
                   dirs: np.ndarray | None = None, origins: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The ray casting as it was up to the speed work: one ray at a time in Python (kept to check thickness_hits against)."""
    if not len(idx):
        return np.empty(0), np.empty(0, int)
    grid = _triangle_grid(tri)
    lo, hi, cell, dims = grid["lo"], grid["hi"], grid["cell"], grid["dims"]
    out = np.full(len(idx), np.nan)
    opp = np.full(len(idx), -1)
    for out_i, face_i in enumerate(idx):
        origin = tri[face_i].mean(axis=0) - n[face_i] * offset if origins is None else origins[out_i]
        direction = -n[face_i] if dirs is None else dirs[out_i]
        interval = _ray_box(origin, direction, lo, hi)
        if interval is None:
            continue
        current, exit_t = interval
        current += max(cell * 1e-10, 1e-12)
        position = origin + direction * current
        cell_pos = np.floor((position - lo) / cell).astype(int)
        cell_pos = np.minimum(np.maximum(cell_pos, 0), dims - 1)
        ray_step = np.sign(direction).astype(int)
        next_boundary = lo + (cell_pos + (ray_step > 0)) * cell
        t_max = np.divide(next_boundary - origin, direction,
                          out=np.full(3, math.inf), where=np.abs(direction) > 1e-15)
        t_delta = np.divide(cell, np.abs(direction),
                            out=np.full(3, math.inf), where=np.abs(direction) > 1e-15)
        best, best_face = math.inf, -1
        seen = set()
        oversized = grid["oversized"]
        if len(oversized):
            best, k = _ray_triangles(origin, direction, tri[oversized])
            best_face = int(oversized[k]) if k >= 0 else -1
            seen.update(oversized.tolist())
        while np.all((cell_pos >= 0) & (cell_pos < dims)) and current <= exit_t and current < best:
            key = (cell_pos[0] * dims[1] + cell_pos[1]) * dims[2] + cell_pos[2]
            faces = grid["buckets"].get(int(key))
            if faces is not None:
                new_faces = [int(face) for face in faces if int(face) not in seen]
                if new_faces:
                    seen.update(new_faces)
                    d, k = _ray_triangles(origin, direction, tri[new_faces])
                    if d < best:
                        best, best_face = d, new_faces[k]
            axis = int(np.argmin(t_max))
            current = t_max[axis]
            if current >= best:
                break
            cell_pos[axis] += ray_step[axis]
            t_max[axis] += t_delta[axis]
        if math.isfinite(best):
            out[out_i] = best + (offset if origins is None else 0.0)
            opp[out_i] = best_face
    return out, opp


@timing.timed("Wall thickness (ray casting)", lambda a, k: {"rays": len(a[2]), "triangles": len(a[0]), "engine": engine()})
def thickness_hits(tri: np.ndarray, n: np.ndarray, idx: np.ndarray, offset: float,
                   dirs: np.ndarray | None = None, origins: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """thickness() and the face each ray hits (-1 = none): the opposite skin of the wall. dirs: other ray directions
    (one per face of idx) instead of the inward normal; origins: other start points (one per face; the length is then measured
    from there).

    Speed work: the same grid walk and the same ray / triangle test as _thickness_hits_loop, done for all rays together
    (numpy arrays; CuPy on an NVIDIA GPU when there is one, see engine()). Same numbers, same faces hit (tests compare the
    two on the sample parts)."""
    if not len(idx):
        return np.empty(0), np.empty(0, int)
    xp = _xp()
    grid = _triangle_grid(tri)
    out, opp = np.full(len(idx), np.nan), np.full(len(idx), -1)
    for a in range(0, len(idx), RAY_CHUNK):
        sl = slice(a, a + RAY_CHUNK)
        o, f = _batch(xp, tri, n, np.asarray(idx)[sl], offset, None if dirs is None else np.asarray(dirs)[sl],
                      None if origins is None else np.asarray(origins)[sl], grid)
        out[sl], opp[sl] = o, f
    return out, opp


RAY_CHUNK = 20000          # rays walked together (memory: a few hundred bytes per ray and per triangle tested)


def engine() -> str:
    """'gpu' (CuPy finds an NVIDIA GPU) or 'cpu'. DTC_GPU=0 keeps the CPU."""
    return "gpu" if _xp() is not np else "cpu"


_XP = []


def _xp():
    if not _XP:
        mod = np
        if os.environ.get("DTC_GPU", "1") != "0":
            try:
                import cupy                                     # optional: only on a PC / server with an NVIDIA GPU
                if cupy.cuda.runtime.getDeviceCount() > 0:
                    mod = cupy
            except Exception:  # noqa: BLE001 - no CuPy or no GPU: the CPU
                mod = np
        _XP.append(mod)
    return _XP[0]


def _first_min(xp, ray: "np.ndarray", dist: "np.ndarray", n_rays: int):
    """Per ray: the smallest distance and the position of its first pair (as np.argmin in _ray_triangles), else inf / -1."""
    best = xp.full(n_rays, xp.inf)
    pos = xp.full(n_rays, -1, dtype=xp.int64)
    if not len(ray):
        return best, pos
    order = xp.lexsort(xp.stack([xp.arange(len(ray)), dist, ray]))
    r_sorted = ray[order]
    first = xp.concatenate([xp.ones(1, dtype=bool), r_sorted[1:] != r_sorted[:-1]])
    rs, ps = r_sorted[first], order[first]
    best[rs] = dist[ps]
    pos[rs] = xp.where(xp.isfinite(dist[ps]), ps, -1)
    return best, pos


def _pair_test(xp, O, D, p0, e1, e2):
    """_ray_triangles for many (ray, triangle) pairs at once: the same arithmetic, row by row."""
    h = xp.cross(D, e2)
    det = xp.einsum("ij,ij->i", e1, h)
    valid = xp.abs(det) > 1e-12
    inv_det = 1 / xp.where(valid, det, 1)
    s = O - p0
    u = inv_det * xp.einsum("ij,ij->i", s, h)
    q = xp.cross(s, e1)
    v = inv_det * xp.einsum("ij,ij->i", D, q)
    distance = inv_det * xp.einsum("ij,ij->i", e2, q)
    hit = valid & (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 1e-6)
    return xp.where(hit, distance, xp.inf)


def _batch(xp, tri, n, idx, offset, dirs, origins, grid):
    lo_np, hi_np, cell, dims_np = grid["lo"], grid["hi"], grid["cell"], grid["dims"]
    R = len(idx)
    if origins is None:
        O = np.stack([tri[i].mean(axis=0) - n[i] * offset for i in idx]) if R else np.empty((0, 3))
    else:
        O = np.asarray(origins, float)
    D = -n[idx] if dirs is None else np.asarray(dirs, float)
    T = xp.asarray(tri)
    P0 = T[:, 0]
    E1, E2 = T[:, 1] - P0, T[:, 2] - P0
    O, D = xp.asarray(O), xp.asarray(D)
    lo, hi, dims = xp.asarray(lo_np), xp.asarray(hi_np), xp.asarray(dims_np)
    # the ray / bounding box interval (_ray_box)
    par = xp.abs(D) < 1e-15
    Ds = xp.where(par, 1.0, D)
    A, B = (lo - O) / Ds, (hi - O) / Ds
    near, far = xp.zeros(R), xp.full(R, xp.inf)
    ok = xp.ones(R, dtype=bool)
    for ax in range(3):
        outside = par[:, ax] & ((O[:, ax] < lo[ax]) | (O[:, ax] > hi[ax]))
        np_ = ~par[:, ax]
        near = xp.where(np_, xp.maximum(near, xp.minimum(A[:, ax], B[:, ax])), near)
        far = xp.where(np_, xp.minimum(far, xp.maximum(A[:, ax], B[:, ax])), far)
        ok &= ~outside & ~(far < near)
    current = near + max(cell * 1e-10, 1e-12)
    exit_t = far
    pos = O + D * current[:, None]
    cp = xp.floor((pos - lo) / cell).astype(xp.int64)
    cp = xp.minimum(xp.maximum(cp, 0), dims - 1)
    step = xp.sign(D).astype(xp.int64)
    nb = lo + (cp + (step > 0)) * cell
    t_max = xp.where(xp.abs(D) > 1e-15, (nb - O) / Ds, xp.inf)
    t_delta = xp.where(xp.abs(D) > 1e-15, cell / xp.abs(Ds), xp.inf)
    best = xp.full(R, xp.inf)
    best_face = xp.full(R, -1, dtype=xp.int64)
    ov = xp.asarray(grid["oversized"]).astype(xp.int64)
    if len(ov) and R:
        ray = xp.repeat(xp.arange(R), len(ov))
        fc = xp.tile(ov, R)
        d = _pair_test(xp, O[ray], D[ray], P0[fc], E1[fc], E2[fc])
        b, p = _first_min(xp, ray, d, R)
        hit = ok & (p >= 0)
        best = xp.where(hit, b, best)
        best_face = xp.where(hit, fc[xp.maximum(p, 0)], best_face)
    # the buckets as sorted keys + one flat list (CSR)
    keys = sorted(grid["buckets"])
    bkeys = xp.asarray(np.asarray(keys, dtype=np.int64))
    lens = np.asarray([len(grid["buckets"][k]) for k in keys], dtype=np.int64)
    starts = xp.asarray(np.r_[0, np.cumsum(lens)[:-1]] if len(lens) else np.empty(0, np.int64))
    flat = xp.asarray(np.concatenate([grid["buckets"][k] for k in keys]).astype(np.int64) if keys else np.empty(0, np.int64))
    blen = xp.asarray(lens)
    active = ok.copy()
    while True:
        inside = xp.all((cp >= 0) & (cp < dims), axis=1)
        active &= inside & (current <= exit_t) & (current < best)
        rays = xp.nonzero(active)[0]
        if not len(rays):
            break
        c = cp[rays]
        key = (c[:, 0] * dims[1] + c[:, 1]) * dims[2] + c[:, 2]
        if len(bkeys):
            j = xp.minimum(xp.searchsorted(bkeys, key), len(bkeys) - 1)
            has = bkeys[j] == key
            cnt = xp.where(has, blen[j], 0)
            total = int(cnt.sum())
            if total:
                csum = xp.cumsum(cnt)
                k = xp.arange(total)
                owner = xp.searchsorted(csum, k, side="right")        # which of `rays` each pair belongs to
                within = k - (csum[owner] - cnt[owner])
                fc = flat[starts[j[owner]] + within]
                r = rays[owner]
                d = _pair_test(xp, O[r], D[r], P0[fc], E1[fc], E2[fc])
                b, p = _first_min(xp, owner, d, len(rays))
                better = (p >= 0) & (b < best[rays])
                upd = rays[better]
                best[upd] = b[better]
                best_face[upd] = fc[p[better]]
        # next cell (the axis whose boundary comes first; ties: the lowest axis, as np.argmin)
        tm = t_max[rays]
        ax = xp.argmin(tm, axis=1)
        current[rays] = tm[xp.arange(len(rays)), ax]
        go = current[rays] < best[rays]
        active[rays[~go]] = False
        g = rays[go]
        ag = ax[go]
        cp[g, ag] += step[g, ag]
        t_max[g, ag] += t_delta[g, ag]
    hit = xp.isfinite(best)
    add = offset if origins is None else 0.0
    out = xp.where(hit, best + add, xp.nan)
    face = xp.where(hit, best_face, -1)
    if xp is not np:
        out, face = xp.asnumpy(out), xp.asnumpy(face)
    return np.asarray(out, float), np.asarray(face, int)


def _machine(part_type: str, force_t: float) -> dict:
    process = master_data.parameters(part_type).get("trial_machine_process")
    ms = [m for m in costing_setup.tables()["machines"] if m["process"] == process]
    fits = sorted((m for m in ms if (m["tonnage_t"] or 0) >= force_t), key=lambda m: m["tonnage_t"])
    if fits:
        return {"machine_id": fits[0]["machine_id"], "name": fits[0]["name"], "tonnage_t": fits[0]["tonnage_t"],
                "process": process, "is_example": fits[0]["is_example"]}
    return {"machine_id": None, "process": process,
            "biggest_t": max((m["tonnage_t"] or 0 for m in ms), default=0)}


@timing.timed("Simulation 1 (part)", lambda a, k: {"part_type": a[2] if len(a) > 2 else k.get("part_type")})
def run(vertices, triangles, part_type: str, facts: dict, projected_area_mm2: dict,
        concept_result: dict | None = None) -> dict:
    rules = _rules(part_type)
    c = dict(concept_result) if concept_result is not None else concept.analyze(vertices, triangles, part_type, projected_area_mm2)
    p = c["rules"]
    v = np.asarray(vertices, float)
    tri = v[np.asarray(triangles, int)]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    twice = np.linalg.norm(cross, axis=1)
    area = twice / 2
    n = cross / np.where(twice > 0, twice, 1)[:, None]
    ax = concept.AXES.index(c["opening_axis"])
    draft = np.degrees(np.arcsin(np.clip(np.abs(n[:, ax]), 0, 1)))
    step = max(1, math.ceil(len(tri) / p["undercut_max_faces"]))
    idx = np.arange(0, len(tri), step)
    th = np.full(len(tri), np.nan)
    raw = thickness(tri, n, idx, p["undercut_offset_mm"])
    fin = np.isfinite(raw)
    typical = 0.0
    if fin.any():   # area-weighted median: a coarse CAD mesh has as many rim triangles as wall triangles
        o = np.argsort(raw[fin])
        cum = np.cumsum(area[idx][fin][o])
        typical = float(raw[fin][o][min(np.searchsorted(cum, cum[-1] / 2), len(o) - 1)])
    # a ray from a rim or a side face runs along the wall: measured as the section width instead (no false sink / thick wall)
    th[idx] = rim_corrected(tri, n, idx, raw, p["undercut_offset_mm"], max(typical, facts.get("wall_mm") or 0)) if typical else raw
    ok = ~np.isnan(th)
    meas = th[ok]
    w_area = area[ok]

    def pct(q):        # area-weighted percentile: many small faces (rims, fillets) must not outweigh the walls
        if not len(meas):
            return 0.0
        o = np.argsort(meas)
        cum = np.cumsum(w_area[o]) / max(w_area.sum(), 1e-12)
        return float(meas[o][min(np.searchsorted(cum, q / 100), len(meas) - 1)])
    wall = facts.get("wall_mm") or pct(50)
    env = sample_env(part_type) | {k: 0.0 for k in SIM_VARS}
    env |= {k: float(x) for k, x in facts.items() if k in SIM_VARS}
    thickest = pct(95) if len(meas) else wall
    shape_ratio = thick_width_ratio(tri, n, idx, th[idx], area[idx], thickest) if len(meas) else 99.0
    env |= {"wall_mm": wall, "max_wall_mm": thickest, "thick_width_ratio": shape_ratio,
            "min_wall_mm": pct(5) if len(meas) else wall,
            "flow_length_mm": facts["part_l"] + facts["part_h"],
            "shot_weight_g": facts["part_weight_g"] * facts["cavities"],
            "inserts_per_shot": facts.get("inserts", 0) * facts["cavities"],
            "undercut_area_cm2": c["undercut_area_cm2"]}
    steps = []
    for r in rules:
        try:
            env[r["name"]] = float(formula.evaluate(r["formula"], env))
        except (ArithmeticError, ValueError) as exc:
            raise ValueError(f"Simulation rule '{r['name']}' ({r['formula']}): {exc}") from None
        steps.append({"name": r["name"], "label": r["label"], "formula": r["formula"], "unit": r["unit"],
                      "value": env[r["name"]], "is_example": r["is_example"]} | formula.calc_fields(r["formula"], env))
    low = draft < env["min_draft_deg"]
    thin = th < env["thin_ratio"] * wall
    thick = th > env["sink_ratio"] * wall
    undercut = c.pop("_mask")
    # thickness is measured on every step-th face only, so its areas are scaled back up
    maps = {"draft_low_cm2": float(area[low].sum()) / 100, "thin_cm2": float(area[thin].sum()) * step / 100,
            "sink_risk_cm2": float(area[thick].sum()) * step / 100,
            "undercut_cm2": c["undercut_area_cm2"], "surface_cm2": float(area.sum()) / 100}
    machine = _machine(part_type, env["clamp_t"])
    corr = []
    if maps["draft_low_cm2"] > 0:
        corr.append(f"Add draft of at least {env['min_draft_deg']:g}° on {maps['draft_low_cm2']:.1f} cm² of walls along the opening direction {c['opening_axis'].upper()}.")
    if maps["sink_risk_cm2"] > 0:
        cored = (f" Cored to the {wall:.2f} mm wall the cycle would be {env['cycle_cored_s']:.0f} s instead of {env['cycle_s']:.0f} s "
                 "(the part cost shows the saving)." if env.get("cycle_cored_s") and env.get("cycle_s", 0) > env["cycle_cored_s"] + 0.5 else "")
        corr.append(f"Core out thick sections: {maps['sink_risk_cm2']:.1f} cm² is thicker than {env['sink_ratio']:g} × the {wall:.2f} mm wall (sink / porosity risk)." + cored)
    if maps["thin_cm2"] > 0:
        corr.append(f"Check thin walls: {maps['thin_cm2']:.1f} cm² is thinner than {env['thin_ratio']:g} × the {wall:.2f} mm wall (short-shot risk).")
    if c["slides"] or c["lifters"]:
        corr.append(f"Undercuts ({maps['undercut_cm2']:.1f} cm²) need {c['slides']} slide(s) / {c['lifters']} lifter(s), or a design change.")
    if not machine["machine_id"]:
        corr.append(f"No '{machine['process']}' machine takes {env['clamp_t']:.0f} t (largest {machine['biggest_t']:g} t): fewer cavities or a larger machine.")
    plan = master_data.parameters(part_type).get("cycle_time_s")
    if plan and env["cycle_s"] > plan:
        corr.append(f"Estimated cycle {env['cycle_s']:.1f} s is longer than the planned {plan:g} s (Parameters → cycle_time_s).")
    return {"part_type": part_type, "opening_axis": c["opening_axis"], "wall_mm": wall, "steps": steps, "results": env,
            "maps": maps, "machine": machine, "concept": c, "corrections": corr, "sampled": step > 1,
            "is_example": any(s["is_example"] for s in steps),
            "_faces": {"tri": tri, "thickness": th, "draft": draft, "low": low, "thick": thick, "thin": thin, "undercut": undercut}}


def pictures(res: dict) -> list[tuple[str, bytes]]:
    """Coloured maps (PNG): wall thickness, draft, and risk areas (sink / thin / undercut)."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    f = res["_faces"]
    tri = f["tri"]
    out = []
    risk = np.full((len(tri), 4), (0.82, 0.85, 0.88, 1.0))
    risk[f["thin"]] = (0.15, 0.45, 0.85, 1)
    risk[f["low"]] = (0.95, 0.65, 0.1, 1)
    risk[f["thick"]] = (0.85, 0.15, 0.15, 1)
    risk[f["undercut"]] = (0.55, 0.2, 0.7, 1)
    th = f["thickness"]
    cmap = plt.get_cmap("viridis")
    lo, hi = (np.nanmin(th), np.nanmax(th)) if np.isfinite(th).any() else (0, 1)
    wall = np.where(np.isnan(th), 0, (th - lo) / max(hi - lo, 1e-9))
    wall_c = cmap(wall)
    wall_c[np.isnan(th)] = (0.82, 0.85, 0.88, 1)
    draft_c = plt.get_cmap("RdYlGn")(np.clip(f["draft"] / max(3 * res["results"]["min_draft_deg"], 1e-9), 0, 1))
    for title, col in ((f"Wall thickness {lo:.2f}–{hi:.2f} mm (yellow = thick)", wall_c),
                       (f"Draft to {res['opening_axis'].upper()} (red = below {res['results']['min_draft_deg']:g}°)", draft_c),
                       ("Risk: red sink, blue thin, orange low draft, purple undercut", risk)):
        fig = plt.figure(figsize=(4.2, 3.4), dpi=110)
        a = fig.add_subplot(111, projection="3d")
        a.add_collection3d(Poly3DCollection(tri, facecolors=col, edgecolor="none"))
        mn, mx = tri.reshape(-1, 3).min(0), tri.reshape(-1, 3).max(0)
        r = (mx - mn).max() / 2
        mid = (mx + mn) / 2
        a.set_xlim(mid[0] - r, mid[0] + r); a.set_ylim(mid[1] - r, mid[1] + r); a.set_zlim(mid[2] - r, mid[2] + r)
        a.set_axis_off()
        a.set_title(title, fontsize=7)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight")
        plt.close(fig)
        out.append((title, buf.getvalue()))
    return out


def public(res: dict) -> dict:
    """The result without the per-face arrays (for the API)."""
    out = {k: v for k, v in res.items() if k != "_faces"}
    out["results"] = {k: v for k, v in res["results"].items() if k in SIM_VARS or k in {s["name"] for s in res["steps"]}}
    return out
