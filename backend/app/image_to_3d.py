"""Image to 3D.Step (Amit, 31 Dec 2026): 3 to 10 photos of a part + its length, height, thickness, weight and material
-> a 3D STEP, a 2D CAD (DXF) with dimensions, a 2D PDF with numbered dimensions and ISO 2768-m tolerances, the density,
volume and weight; then his judgement:

    OK      part code (suggested from the image, editable), part name, project and process -> the part moves to Parts
    Not OK  the 4-5 dimensions that make the 3D are listed (D1, D2 ...); he types the actual ones he knows (blanks are kept)
            and "Create 3D" makes Rev.01, Rev.02, Rev.03 ... with the same outputs

Everything works OFFLINE with plain image code (his words: "should not read by AI. i want to work off line"). No AI model,
no cloud. What the code does with each photo:

    1. the background colour is read from the photo border; every pixel far from it is "part" (Otsu threshold)
    2. small specks are removed, the largest piece is kept, its holes are filled -> the silhouette
    3. a silhouette that is mirror-symmetric is a side view of a ROUND part (cup, bush, flange); a near-circle is its top view
       Otherwise the part is FLAT / BOX: the first photo is its top view (outline + through holes)
    4. sizes come from HIS numbers, not from the photo: the photo gives only the shape (profile or outline) and ratios
       round  ->  profile r(z) of the side view, revolved; diameter = Length, height = Height
       flat   ->  outline of the top view, extruded; length = Length (width from the photo ratio), height = Height
    5. hollow or solid: Auto compares the solid weight with his actual weight; a part much lighter than its solid is
       made hollow (open top, wall = Thickness)

Limits (said in the page and the report): one photo cannot show hidden inside shapes, handles and side holes are not
built, undercuts are not built, a part on a background of the same colour cannot be separated. Rev.01+ correct sizes.
"""

from __future__ import annotations

import io
import json
import math
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

MIN_PHOTOS, MAX_PHOTOS = 3, 10
TOL_CLASS = "m"                   # his answer 3: ISO 2768-m
MAX_SIDE_PX = 640                 # photos are read at this size (speed); shape ratios do not change
PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
SHAPES = {"auto": "Auto (from the photos)", "round": "Round (turned: cup, bush, flange, shaft)",
          "flat": "Flat / box (plate, bracket, block)"}
BODIES = {"auto": "Auto (from the weight)", "solid": "Solid", "hollow": "Hollow, open top (cup, box, tray)"}
_ISO2768_M = ((0.5, 3, 0.1), (3, 6, 0.1), (6, 30, 0.2), (30, 120, 0.3), (120, 400, 0.5), (400, 1000, 0.8),
              (1000, 2000, 1.2), (2000, 4000, 2.0))


class Image3DError(ValueError):
    pass


# ---------------------------------------------------------------- storage

def _root() -> Path:
    from . import register_setup
    p = register_setup.storage_root() / "image3d"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _job_dir(jid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", jid or ""):
        raise Image3DError("Unknown job.")
    p = _root() / jid
    if not (p / "job.json").exists():
        raise Image3DError("This job is not found. Please start again.")
    return p


def _save(job: dict) -> dict:
    d = _root() / job["id"]
    tmp = d / "job.json.part"
    tmp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    tmp.replace(d / "job.json")
    return job


def load(jid: str) -> dict:
    return json.loads((_job_dir(jid) / "job.json").read_text(encoding="utf-8"))


def recent(limit: int = 20) -> list[dict]:
    out = []
    for f in sorted(_root().glob("*/job.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        last = j["revs"][-1] if j.get("revs") else {}
        out.append({"id": j["id"], "created": j["created"], "name": j["inputs"].get("name") or "", "shape": j["reading"]["shape"],
                    "revs": len(j.get("revs") or []), "last_rev": last.get("rev", ""), "judgement": j.get("judgement") or "",
                    "part_code": (j.get("moved") or {}).get("part_code", "")})
    return out


# ---------------------------------------------------------------- 1-2: photo -> silhouette

def _otsu(values: np.ndarray) -> float:
    hist, edges = np.histogram(values, bins=256)
    p = hist.astype(float) / max(hist.sum(), 1)
    w = np.cumsum(p)
    mu = np.cumsum(p * edges[:-1])
    between = (mu[-1] * w - mu) ** 2 / np.maximum(w * (1 - w), 1e-12)
    return float(edges[int(np.nanargmax(between))])


def _open_image(content: bytes) -> Image.Image:
    try:
        im = Image.open(io.BytesIO(content))
        im = ImageOps.exif_transpose(im)        # phone photos: stand them up as they were taken
        im = im.convert("RGB")
    except Exception:
        raise Image3DError("A photo could not be opened. Please use JPG or PNG files.") from None
    im.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX))
    return im


def silhouette(im: Image.Image) -> np.ndarray:
    """Boolean mask of the part: far from the border (background) colour, largest piece, holes filled."""
    from scipy import ndimage
    a = np.asarray(im, dtype=float)
    h, w = a.shape[:2]
    b = max(2, int(min(h, w) * 0.04))
    ring = np.concatenate([a[:b].reshape(-1, 3), a[-b:].reshape(-1, 3), a[:, :b].reshape(-1, 3), a[:, -b:].reshape(-1, 3)])
    bg = np.median(ring, axis=0)
    dist = np.sqrt(((a - bg) ** 2).sum(axis=2))
    spread = np.median(np.sqrt(((ring - bg) ** 2).sum(axis=1)))
    thr = max(_otsu(dist), spread * 3 + 12)      # never closer to the background than its own noise
    mask = dist > thr
    mask = ndimage.binary_opening(mask, iterations=2)
    mask = ndimage.binary_closing(mask, iterations=3)
    lab, n = ndimage.label(mask)
    if n == 0:
        raise Image3DError("No part was found in a photo. Please use a plain background of a different colour from the part.")
    sizes = ndimage.sum(mask, lab, range(1, n + 1))
    keep = lab == (int(np.argmax(sizes)) + 1)
    if keep.sum() < 0.01 * h * w:
        raise Image3DError("The part is too small in a photo. Please fill most of the photo with the part.")
    return keep


def _fill(mask: np.ndarray) -> np.ndarray:
    from scipy import ndimage
    return ndimage.binary_fill_holes(mask)


def _crop(mask: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(mask)
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _symmetry(m: np.ndarray) -> tuple[float, float, np.ndarray]:
    """Best vertical mirror axis of a (cropped, filled) silhouette, how well rows agree with it (0-1) and the half widths
    of each row from that axis (the smaller side, so a handle on one side is left out)."""
    h, w = m.shape
    left = np.array([np.argmax(r) if r.any() else -1 for r in m], dtype=float)
    right = np.array([w - 1 - np.argmax(r[::-1]) if r.any() else -1 for r in m], dtype=float)
    ok = left >= 0
    best = (0.0, w / 2)
    for xc in np.linspace(w * 0.3, w * 0.7, 81):
        dl, dr = xc - left[ok], right[ok] - xc
        agree = np.abs(dl - dr) <= max(2.0, 0.03 * w)
        score = float(agree.mean())
        if score > best[0]:
            best = (score, xc)
    score, xc = best
    # Gap found in testing (cup with a handle read as 59 % symmetric -> FLAT): the rows of a handle are not mirror rows.
    # Root cause: every row that did not mirror counted against the part. A handle or lug sticks out on ONE side only, so rows
    # whose extra width is all on the same side count as symmetric body + side feature.
    diff = (right[ok] - xc) - (xc - left[ok])
    tol = max(2.0, 0.03 * w)
    if score >= 0.5:
        score = min(1.0, score + max(float((diff > tol).mean()), float((diff < -tol).mean())))
    half = np.where(ok, np.minimum(xc - left, right - xc), 0.0)
    return score, float(xc), np.clip(half, 0, None)


def read_photo(content: bytes) -> dict:
    im = _open_image(content)
    raw = silhouette(im)
    full = _fill(raw)
    # his rule: a photo with no closed outline gives a clear message and no part. A part cut off by the photo edge has no
    # closed outline (and the part may continue outside the photo).
    # (the clean-up step erodes the outermost pixels, so the band 4 px in from the edge is looked at)
    b = 4
    edge = np.concatenate([full[:b].ravel(), full[-b:].ravel(), full[:, :b].ravel(), full[:, -b:].ravel()])
    if edge.mean() > 0.01:
        raise Image3DError("the part touches the edge of the photo, so its outline is not closed. Please take the photo again "
                           "with some space all round the part.")
    m = _crop(full)
    h, w = m.shape
    ys, xs = np.nonzero(full)
    raw_c = raw[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    area = float(m.sum())
    sym, xc, half = _symmetry(m)
    # Gap found in testing: a cup side view (trapezoid, w/h 1.18) passed as a "round top view" by its fill ratio alone.
    # A top view must be near a circle in its box: width = height within 10 % and the silhouette matching the inscribed ellipse.
    yy, xx = np.mgrid[0:h, 0:w]
    ell = ((xx - (w - 1) / 2) / (w / 2)) ** 2 + ((yy - (h - 1) / 2) / (h / 2)) ** 2 <= 1.0
    iou = float((m & ell).sum() / max((m | ell).sum(), 1))
    round_top = 0.9 <= w / h <= 1.11 and iou >= 0.93
    return {"image": im, "mask": raw, "filled": full, "box": (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())),
            "w_px": w, "h_px": h, "aspect": h / w, "fill": area / (w * h), "symmetry": sym, "axis_px": xc, "half": half,
            "round_top": bool(round_top), "crop": m, "raw_crop": raw_c}


# ---------------------------------------------------------------- 3: what the photos show

def _profile(half: np.ndarray, n: int = 36) -> list[list[float]]:
    """Normalised side profile [z 0..1 from the bottom, r 0..1] with n points, lightly smoothed."""
    rows = len(half)
    r = half[::-1].astype(float)                           # bottom first
    k = max(1, rows // 60)
    r = np.convolve(np.pad(r, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    rmax = max(r.max(), 1e-9)
    zs = np.linspace(0, 1, n)
    rs = np.interp(zs * (rows - 1), np.arange(rows), r) / rmax
    rs = np.clip(rs, 0.02, 1.0)
    return [[round(float(z), 4), round(float(v), 4)] for z, v in zip(zs, rs)]


def _handle(sp: dict) -> dict | None:
    """A handle on one side of a round part's side view, in units of the body radius (reach, bar) and the height (z1, z2).
    None when nothing sticks out by more than 8 % of the width."""
    m, raw, xc, half = sp["crop"], sp["raw_crop"], sp["axis_px"], sp["half"]
    h, w = m.shape
    R = float(half.max())
    if (w - 2 * R) / w <= 0.08:
        return None
    left = np.array([np.argmax(r) if r.any() else 0 for r in m], dtype=float)
    right = np.array([w - 1 - np.argmax(r[::-1]) if r.any() else 0 for r in m], dtype=float)
    out_r, out_l = right - xc - half, xc - left - half
    side_r = out_r.max() >= out_l.max()
    out = out_r if side_r else out_l
    rows = np.nonzero(out > max(3.0, 0.04 * w))[0]
    if len(rows) < 3:
        return None
    top, bot = int(rows.min()), int(rows.max())                   # image rows: top first
    mid = (top + bot) // 2
    line = raw[mid] if side_r else raw[mid][::-1]
    start = int(round(xc + half[mid])) if side_r else int(round(w - 1 - (xc - half[mid])))
    seg = line[start:]
    runs, run = [], 0
    for v in seg:
        if v:
            run += 1
        elif run:
            runs.append(run)
            run = 0
    if run:
        runs.append(run)
    bar = float(runs[-1]) if len(runs) >= 2 else float(out[mid]) / 3      # outer run = the bar; a filled blob: a third of it
    reach = float(out.max()) + float(half[mid])
    z1, z2 = 1 - top / (h - 1), 1 - bot / (h - 1)                       # from the bottom, 0..1
    return {"side": "right" if side_r else "left", "z_top": round(min(z1, 0.94), 4), "z_bottom": round(max(z2, 0.06), 4),
            "reach": round(reach / R, 4), "bar": round(min(max(bar / R, 0.06), 0.4), 4)}


def _outline(mask: np.ndarray) -> dict:
    """Outline and through holes of a top view, normalised so the longest side is 1 (x along it)."""
    import contourpy
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    m = _crop(mask).astype(float)
    m = np.pad(m, 1)
    lines = contourpy.contour_generator(z=m).lines(0.5)
    polys = [Polygon(l) for l in lines if len(l) >= 4]
    polys = [p.buffer(0) for p in polys if p.is_valid or p.buffer(0).area > 0]
    polys = [p for p in polys if p.area > 0]
    if not polys:
        raise Image3DError("The outline of the top view could not be read.")
    outer = max(polys, key=lambda p: p.area)
    holes = [p for p in polys if p is not outer and outer.contains(p.representative_point()) and p.area > 0.002 * outer.area]
    shape = outer.difference(unary_union(holes)) if holes else outer
    # Gap found in testing: a 100 mm plate came out 99.7 mm. Root cause: the outline was simplified AFTER its size was
    # taken, and simplifying cut a corner. Now it is simplified first and sized from the simplified outline.
    shape = shape.simplify(max(shape.bounds[2] - shape.bounds[0], shape.bounds[3] - shape.bounds[1]) * 0.006, preserve_topology=True)
    if shape.geom_type == "MultiPolygon":
        shape = max(shape.geoms, key=lambda p: p.area)
    # his rule 1: no photo pixels as geometry. The outline becomes a rectangle when it is one, else a few straight lines
    # (no edge under 2 % of the size); a round hole becomes one circle.
    ext = Polygon(shape.exterior.coords)
    rect = ext.minimum_rotated_rectangle
    if ext.area / rect.area > 0.97:
        minx, miny, maxx, maxy = ext.bounds
        ext = Polygon([(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)])
    else:
        ext = ext.simplify(max(ext.bounds[2] - ext.bounds[0], ext.bounds[3] - ext.bounds[1]) * 0.015, preserve_topology=True)
    circles, others = [], []
    for ring in shape.interiors:
        hp = Polygon(ring.coords)
        (cx, cy), r = hp.centroid.coords[0], math.sqrt(hp.area / math.pi)
        circ = Point(cx, cy).buffer(r, 64)
        if hp.symmetric_difference(circ).area / hp.area < 0.12:
            circles.append((cx, cy, r))
        else:
            others.append(hp.simplify(r * 0.15))
    minx, miny, maxx, maxy = ext.bounds
    w, h = maxx - minx, maxy - miny
    swap = h > w
    s = max(w, h)

    def norm_pt(x, y):
        a, b = (x - minx) / s, (maxy - y) / s                  # image y down -> drawing y up
        return [round(b, 5), round(a, 5)] if swap else [round(a, 5), round(b, 5)]

    def norm(coords):
        return [norm_pt(x, y) for x, y in coords]

    return {"outer": norm(ext.exterior.coords), "holes": [norm(o.exterior.coords) for o in others],
            "circles": [norm_pt(cx, cy) + [round(r / s, 5)] for cx, cy, r in circles],
            "rectangle": len(ext.exterior.coords) == 5, "width_ratio": round(min(w, h) / s, 5)}


def read_photos(contents: list[bytes], shape: str = "auto") -> tuple[dict, list[dict]]:
    if not MIN_PHOTOS <= len(contents) <= MAX_PHOTOS:
        raise Image3DError(f"Please give {MIN_PHOTOS} to {MAX_PHOTOS} photos (you gave {len(contents)}).")
    photos = []
    for i, c in enumerate(contents, 1):
        try:
            photos.append(read_photo(c))
        except Image3DError as exc:
            msg = str(exc)
            raise Image3DError(f"Photo {i}: {msg[0].lower() + msg[1:]}") from None
    sides = sorted(range(len(photos)), key=lambda i: (photos[i]["round_top"], -photos[i]["symmetry"]))
    side = sides[0]
    tops = [i for i, p in enumerate(photos) if p["round_top"]]
    notes = []
    if shape == "auto":
        # Gap found in testing: a plate (rectangles are mirror-symmetric too) was read as ROUND. Root cause: two symmetric
        # photos were enough. Now a round part needs a round top view AND a symmetric side view.
        good_side = photos[side]["symmetry"] >= 0.85 and not photos[side]["round_top"]
        shape = "round" if good_side and tops else "flat"
        notes.append(f"Shape read as {'ROUND (turned)' if shape == 'round' else 'FLAT / BOX'}: the best side view is "
                     f"{photos[side]['symmetry'] * 100:.0f} % mirror-symmetric"
                     + (f", photo {tops[0] + 1} looks like a round top view." if tops else ", no round top view was found (a round part needs one).")
                     + " Change Shape if this is wrong.")
    else:
        notes.append(f"Shape chosen by you: {SHAPES[shape]}.")
    reading = {"shape": shape, "photos": []}
    for i, p in enumerate(photos):
        role = ""
        if shape == "round":
            role = "side view (profile used)" if i == side else ("top view" if i in tops else "extra view")
        else:
            role = "top view (outline used)" if i == 0 else "extra view"
        reading["photos"].append({"no": i + 1, "role": role, "w_px": p["w_px"], "h_px": p["h_px"],
                                  "symmetry_pct": round(p["symmetry"] * 100), "round_top": p["round_top"]})
    if shape == "round":
        sp = photos[side]
        reading["side_photo"] = side + 1
        reading["profile"] = _profile(sp["half"])
        reading["photo_h_over_d"] = round(sp["h_px"] / max(2 * float(sp["half"].max()), 1), 4)
        handle = _handle(sp)
        if handle:
            reading["handle"] = handle
            notes.append(f"A handle was seen on one side in photo {side + 1}: it is built as one swept round bar whose ends go "
                         "into the wall. Check it in the 3D.")
    else:
        top = photos[0]
        reading["top_photo"] = 1
        reading["outline"] = _outline(top["mask"])
        o = reading["outline"]
        kind = "a rectangle" if o["rectangle"] else f"{len(o['outer']) - 1} straight lines"
        notes.append(f"Top view outline: {kind}; through holes: {len(o['circles'])} round, {len(o['holes'])} other.")
    reading["notes"] = notes
    return reading, photos


# ---------------------------------------------------------------- 4-5: the 3D model

def _density(material: str) -> float:
    from . import master_data
    for m in master_data.tables()["Materials"]:
        if m["material"] == material:
            return float(m["density_g_cm3"])
    raise Image3DError(f"Material '{material}' is not in Master data → Materials.")


def materials() -> list[dict]:
    from . import master_data
    seen, out = set(), []
    for m in master_data.tables()["Materials"]:
        if m["material"] in seen:
            continue
        seen.add(m["material"])
        out.append({"material": m["material"], "density": float(m["density_g_cm3"]), "part_type": m["part_type"],
                    "material_type": m.get("material_type") or ""})
    return sorted(out, key=lambda r: r["material"].lower())


def _num(v, name, positive=True, blank_ok=False):
    if v in (None, ""):
        if blank_ok:
            return None
        raise Image3DError(f"Please enter {name}.")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise Image3DError(f"{name} must be a number.") from None
    if positive and not x > 0:
        raise Image3DError(f"{name} must be more than 0.")
    return x


# ---- settings in Master data → Parameters (part type "all"); seed() only ADDS missing rows, never changes one ----
PARAMETERS = {
    "image3d_max_faces": (40, "faces", "Image to 3D.Step: most faces a 3D made from photos may have (start value for a simple cup)"),
    "image3d_min_edge_mm": (0.3, "mm", "Image to 3D.Step: shortest edge allowed in a 3D made from photos"),
    "image3d_min_face_mm2": (1.0, "mm2", "Image to 3D.Step: smallest face allowed in a 3D made from photos"),
    "image3d_weight_tol_pct": (2.0, "%", "Image to 3D.Step: software weight within this % of the actual weight is OK"),
}


def seed() -> int:
    from . import master_data
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    add = [{"part_type": "all", "parameter": k, "value": v, "unit": u, "description": d}
           for k, (v, u, d) in PARAMETERS.items() if ("all", k) not in have]
    if add:
        sheets["Parameters"] += add
        master_data.write(sheets)
    return len(add)


def setting(name: str) -> float:
    from . import master_data
    v = master_data.parameters("all").get(name)
    if v in (None, ""):
        seed()
        v = master_data.parameters("all").get(name)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(PARAMETERS[name][0])


# ---- the solid ----

def _dense_outer(p: dict) -> np.ndarray:
    """Outside profile (r, z) in mm, bottom to top, 200 points along the smoothed photo profile, base diameter correction
    blended up to the widest point."""
    prof = np.array(p["profile"], dtype=float)
    R, H = p["diameter"] / 2, p["height"]
    zmax = prof[int(np.argmax(prof[:, 1])), 0] or 1.0
    base_now = prof[0, 1] * p["diameter"]
    s0 = (p["base_diameter"] / base_now) if p.get("base_diameter") and base_now > 0 else 1.0
    z = np.linspace(0, 1, 200)
    r = np.interp(z, prof[:, 0], prof[:, 1])
    s = s0 + (1 - s0) * np.minimum(z / zmax, 1.0)
    return np.column_stack([np.maximum(r * R * s, 0.3), z * H])


def _resample(pts: np.ndarray, n: int) -> list[tuple[float, float]]:
    """n points spread evenly along the curve (more points where the profile turns, none in pixel steps)."""
    seg = np.hypot(*np.diff(pts, axis=0).T)
    s = np.concatenate([[0], np.cumsum(seg)])
    t = np.linspace(0, s[-1], n)
    return [(float(np.interp(v, s, pts[:, 0])), float(np.interp(v, s, pts[:, 1]))) for v in t]


def _inner(outer: np.ndarray, t: float, H: float) -> np.ndarray:
    """The inside curve: the outside moved inwards by the wall t along its normal (true wall thickness), from the floor
    (at least t above the bottom) up to the rim at H."""
    d = np.gradient(outer, axis=0)
    d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-12)[:, None]
    n_in = np.column_stack([-d[:, 1], d[:, 0]])                         # to the inside of the material
    q = outer + t * n_in
    keep = (q[:, 1] >= t) & (q[:, 1] < H - 1e-6)
    q = q[keep]
    if len(q) < 4:
        raise Image3DError("The wall thickness is too big for this part: nothing is left inside.")
    k = min(len(q) - 1, 3)
    slope = (q[-1, 0] - q[-1 - k, 0]) / max(q[-1, 1] - q[-1 - k, 1], 1e-9)
    top = (q[-1, 0] + slope * (H - q[-1, 1]), H)
    q = np.vstack([q, top])
    if (q[:, 0] <= 0.3).any():
        raise Image3DError("The wall thickness is too big for this part: the inside closes up.")
    return q


def _round_solid(p: dict):
    """Rule 2 + 3: ONE closed profile (outside curve, rim, inside curve, floor, axis), ONE revolve. Each curve is one
    smooth spline through a few points, not pixel steps."""
    import cadquery as cq
    H, t = p["height"], p["wall"]
    outer = _dense_outer(p)
    o = _resample(outer, 12)
    wp = cq.Workplane("XZ").moveTo(0, 0).lineTo(o[0][0], 0).spline(o[1:], includeCurrent=True)
    inner = None
    if p["hollow"]:
        inner = _inner(outer, t, H)
        i = _resample(inner, 12)[::-1]                                  # rim down to the floor
        wp = wp.lineTo(*i[0]).spline(i[1:], includeCurrent=True).lineTo(0, i[-1][1])
    else:
        wp = wp.lineTo(0, H)
    body = wp.close().revolve(360, (0, 0, 0), (0, 1, 0))
    return body, inner


def _handle_solid(p: dict, inner: np.ndarray | None):
    """Rule 4: one round bar swept along one smooth arc; its ends go into the wall (to the middle of it, and further in);
    whatever would be inside the cup is cut off before the union."""
    import cadquery as cq
    hd = p["handle"]
    R, H, t = p["diameter"] / 2, p["height"], p["wall"]
    outer = _dense_outer(p)
    r_at = lambda z: float(np.interp(z, outer[:, 1], outer[:, 0]))
    bar = max(hd["bar"] * R, 1.0)
    z1, z2 = hd["z_top"] * H, hd["z_bottom"] * H
    zm = (z1 + z2) / 2
    sign = 1 if hd["side"] == "right" else -1
    into = t / 2 + bar / 2                                               # ends inside the wall, well past its surface
    p1 = (sign * (r_at(z1) - into), z1)
    p2 = (sign * (r_at(z2) - into), z2)
    pm = (sign * max(hd["reach"] * R - bar / 2, r_at(zm) + bar), zm)
    path = cq.Workplane("XZ").moveTo(*p1).threePointArc(pm, p2)
    edge = path.val()
    tan = edge.tangentAt(0)
    start = edge.startPoint()
    prof = cq.Workplane(cq.Plane(origin=start, xDir=cq.Vector(0, 1, 0).cross(tan).normalized(), normal=tan)).circle(bar / 2)
    tube = prof.sweep(path)
    if inner is not None:                                               # nothing of the handle inside the cup
        i = _resample(inner, 12)
        cav = cq.Workplane("XZ").moveTo(0, i[0][1]).lineTo(*i[0]).spline(i[1:], includeCurrent=True) \
            .lineTo(i[-1][0] + 5, H + 5).lineTo(0, H + 5).close().revolve(360, (0, 0, 0), (0, 1, 0))
        tube = tube.cut(cav)
    return tube


def build(p: dict):
    """CadQuery solid from the model parameters, cleaned (split faces merged). No fillets are made."""
    import cadquery as cq
    H = p["height"]
    if p["shape"] == "round":
        body, inner = _round_solid(p)
        if p.get("handle"):
            body = body.union(_handle_solid(p, inner))
        return body.val().clean()
    from shapely.geometry import Polygon
    L, W = p["length"], p["width"]
    o = p["outline"]
    sx, sy = L, W / max(o["width_ratio"], 1e-6)
    pts = [(x * sx, y * sy) for x, y in o["outer"]][:-1]
    wp = cq.Workplane("XY").polyline(pts).close().extrude(H)
    for hole in o["holes"]:
        wp = wp.cut(cq.Workplane("XY").polyline([(x * sx, y * sy) for x, y in hole][:-1]).close().extrude(H))
    for cx, cy, r in o.get("circles", []):
        wp = wp.cut(cq.Workplane("XY").center(cx * sx, cy * sy).circle(r * (sx + sy) / 2).extrude(H))
    if p["hollow"]:
        t = p["wall"]
        inner = Polygon(pts).buffer(-t, join_style=2)
        if inner.is_empty or inner.area < 1:
            raise Image3DError("The wall thickness is too big for this part: nothing is left inside.")
        geoms = inner.geoms if inner.geom_type == "MultiPolygon" else [inner]
        for g in geoms:
            if g.area > 1:
                wp = wp.cut(cq.Workplane("XY").workplane(offset=t).polyline(list(g.exterior.coords)[:-1]).close().extrude(H))
    return wp.val().clean()


def _weight_g(p: dict) -> float:
    return build(p).Volume() / 1000.0 * p["density"]


# ---- his checks before the STEP is saved ----

def quality(shape, step_path: Path) -> list[dict]:
    """1 closed valid solid with volume, no tiny edges or faces, face count within the master-data limit, and the saved
    STEP read back with the same volume and outside size. Every line: name, ok, plain words."""
    import cadquery as cq
    from OCP.BRep import BRep_Tool
    out = []

    def add(name, ok, text):
        out.append({"name": name, "ok": bool(ok), "text": text})
    solids = shape.Solids()
    closed = all(sh.Closed() for sh in shape.Shells())
    vol = shape.Volume()
    add("One solid", len(solids) == 1, f"{len(solids)} solid(s)" + ("" if len(solids) == 1 else ": the 3D is in pieces"))
    add("Closed and valid", closed and shape.isValid(),
        "closed and valid" if closed and shape.isValid() else "the 3D has a gap or a broken face")
    add("Volume", vol > 0, f"{vol / 1000:,.2f} cm³" if vol > 0 else "the 3D has no volume")
    edges = [e for e in shape.Edges() if not BRep_Tool.Degenerated_s(e.wrapped)]
    lmin = min((e.Length() for e in edges), default=0)
    emin = setting("image3d_min_edge_mm")
    short = sum(e.Length() < emin for e in edges)
    add("No tiny edges", short == 0, f"shortest edge {lmin:.2f} mm (limit {emin:g} mm)"
        + ("" if short == 0 else f": {short} edge(s) shorter, they can hang the mould checks"))
    faces = shape.Faces()
    amin = min((f.Area() for f in faces), default=0)
    fmin = setting("image3d_min_face_mm2")
    small = sum(f.Area() < fmin for f in faces)
    add("No tiny faces", small == 0, f"smallest face {amin:.2f} mm² (limit {fmin:g} mm²)"
        + ("" if small == 0 else f": {small} face(s) smaller"))
    fmax = int(setting("image3d_max_faces"))
    add("Number of faces", len(faces) <= fmax, f"{len(faces)} faces (limit {fmax}, Master data → Parameters)")
    try:
        back = cq.importers.importStep(str(step_path)).val()
        same_v = abs(back.Volume() - vol) <= max(vol * 1e-4, 1e-3)
        b1, b2 = back.BoundingBox(), shape.BoundingBox()
        same_b = all(abs(a - b) <= 0.05 for a, b in ((b1.xlen, b2.xlen), (b1.ylen, b2.ylen), (b1.zlen, b2.zlen)))
        add("STEP read back", same_v and same_b, "same volume and outside size" if same_v and same_b else
            f"the saved STEP differs: volume {back.Volume() / 1000:,.3f} vs {vol / 1000:,.3f} cm³")
    except Exception as exc:                                            # the file itself cannot be read
        add("STEP read back", False, f"the saved STEP could not be read back ({exc.__class__.__name__})")
    return out


def first_params(inputs: dict, reading: dict) -> tuple[dict, list[str]]:
    notes = []
    p = {"shape": reading["shape"], "height": inputs["height"], "wall": inputs["thickness"], "density": inputs["density"]}
    if p["shape"] == "round":
        p |= {"diameter": inputs["length"], "profile": reading["profile"], "base_diameter": None,
              "handle": reading.get("handle")}
        photo_ratio = reading["photo_h_over_d"]
        given = inputs["height"] / inputs["length"]
        if abs(photo_ratio - given) / given > 0.15:
            notes.append(f"Height ÷ diameter is {given:.2f} in your sizes but {photo_ratio:.2f} in the side photo. Please check the "
                         "sizes or take the side photo straight from the side.")
    else:
        o = reading["outline"]
        p |= {"length": inputs["length"], "width": round(inputs["length"] * o["width_ratio"], 2), "outline": o}
    body = inputs["body"]
    if body == "auto":
        solid = _weight_g(p | {"hollow": False, "handle": None})
        hollow_ok = inputs["thickness"] < min(p["height"], p.get("diameter") or p.get("width")) / 2
        p["hollow"] = bool(inputs["weight"] < solid * 0.8 and hollow_ok)
        notes.append(f"A solid part would weigh {solid:,.1f} g; your part weighs {inputs['weight']:,.1f} g, so it is made "
                     + ("HOLLOW (open top, wall = thickness)." if p["hollow"] else "SOLID.") + " Change Body if this is wrong.")
    else:
        p["hollow"] = body == "hollow"
    return p, notes


# ---------------------------------------------------------------- the dimensions that make the 3D

def dims(p: dict, actual_weight: float | None = None) -> list[dict]:
    """The 4-5 dimensions he can correct (D1 ...), with their ISO 2768-m tolerance."""
    if p["shape"] == "round":
        base = float(_dense_outer(p)[0, 0]) * 2
        rows = [("diameter", "Outside diameter (max)", p["diameter"]), ("height", "Height", p["height"]),
                ("base_diameter", "Base / foot diameter", round(base, 2))]
    else:
        rows = [("length", "Length", p["length"]), ("width", "Width", p["width"]),
                ("height", "Height" if p["hollow"] else "Height / plate thickness", p["height"])]
    if p["hollow"]:
        rows.append(("wall", "Wall thickness", p["wall"]))
    out = []
    for i, (key, label, val) in enumerate(rows, 1):
        t = tolerance(val)
        out.append({"no": f"D{i}", "key": key, "label": label, "value": round(val, 2), "tol": t,
                    "min": round(val - t, 3), "max": round(val + t, 3)})
    out.append({"no": "W", "key": "weight", "label": "Weight (g)", "value": actual_weight, "tol": None, "min": None, "max": None})
    return out


def tolerance(size: float) -> float:
    try:
        from . import dim_tolerances
        v = dim_tolerances.general(TOL_CLASS, size)
        if v is not None:
            return float(v)
    except Exception:
        pass
    for lo, hi, v in _ISO2768_M:
        if lo < size <= hi:
            return v
    return _ISO2768_M[0][2] if size <= 0.5 else _ISO2768_M[-1][2]


# ---------------------------------------------------------------- outputs of one revision

def _section_lines(shape, normal) -> list[list[tuple]]:
    """Edges of a cut through the part's axis: both sides of the wall, as a drawing shows a turned part."""
    import cadquery as cq
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    sec = BRepAlgoAPI_Section(shape.wrapped, gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(*normal)))
    sec.Build()
    out = []
    for e in cq.Shape.cast(sec.Shape()).Edges():
        n = 1 if e.geomType() == "LINE" else 40
        out.append([e.positionAt(k / n).toTuple() for k in range(n + 1)])
    return out


def _views(shape, round_part: bool = False) -> list[dict]:
    """Top, front and side views. A round part: front and side are sections through the axis (the edges of a revolved
    face alone would show only one side of the wall)."""
    from . import drawings
    vs = drawings.views(shape)
    if not round_part:
        return vs
    for v, normal, (h, ax) in ((vs[1], (0, 1, 0), (0, 2)), (vs[2], (1, 0, 0), (1, 2))):
        lines = _section_lines(shape, normal)
        if lines:
            polys, (w, ht) = drawings.project(lines, *(h, ax))
            v.update({"title": v["title"], "polys": polys, "w": max(w, 1e-6), "h": max(ht, 1e-6), "section": True})
    return vs


def _bbox(shape) -> dict:
    bb = shape.BoundingBox()
    return {"x": round(bb.xlen, 2), "y": round(bb.ylen, 2), "z": round(bb.zlen, 2)}


def _preview_png(vs: list[dict], path: Path) -> None:
    W, H, pad = 900, 360, 30
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    show = [v for v in vs if v["title"] in ("FRONT VIEW", "TOP VIEW", "SIDE VIEW")]
    cell = (W - pad * (len(show) + 1)) / len(show)
    for k, v in enumerate(show):
        sc = min(cell / v["w"], (H - 2 * pad - 20) / v["h"])
        ox = pad + k * (cell + pad) + (cell - v["w"] * sc) / 2
        oy = H - pad - (H - 2 * pad - 20 - v["h"] * sc) / 2
        for poly in v["polys"]:
            d.line([(ox + x * sc, oy - y * sc) for x, y in poly], fill=(14, 26, 44), width=1)
        d.text((pad + k * (cell + pad), 8), v["title"].title(), fill=(70, 80, 95))
    im.save(path)


def _pdf(path: Path, job: dict, rev: dict, shape, vs: list[dict]) -> None:
    """A3 landscape: three views, numbered dimension balloons, tolerance table, weight check, title block."""
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    ink, grey, dark = HexColor("#0e1a2c"), HexColor("#5b6878"), HexColor("#374151")
    W, H = landscape(A3)
    c = canvas.Canvas(str(path), pagesize=(W, H))
    c.setTitle(f"Design to Cost — Image to 3D {rev['rev']}")
    c.setAuthor("Design to Cost")
    c.setStrokeColor(ink)
    c.rect(10 * mm, 10 * mm, W - 20 * mm, H - 20 * mm)
    c.setFillColor(ink)
    c.setFont("Helvetica-Bold", 14)
    name = job["inputs"].get("name") or "Part from photos"
    c.drawString(16 * mm, H - 20 * mm, f"2D DRAWING FROM PHOTOS · {name} · {rev['rev']}")
    c.setFont("Helvetica", 8.5)
    c.setFillColor(grey)
    c.drawString(16 * mm, H - 26 * mm, "Made offline from photos and your sizes. Check every dimension before use. "
                 f"General tolerances ISO 2768-{TOL_CLASS} unless shown otherwise. The 3D model (STEP) is the master.")
    area_w, area_h = W * 0.62, H - 60 * mm
    x0, y0 = 20 * mm, 36 * mm
    front = next(v for v in vs if v["title"] == "FRONT VIEW")
    top = next(v for v in vs if v["title"] == "TOP VIEW")
    side = next(v for v in vs if v["title"] == "SIDE VIEW")
    gap = 30 * mm
    sc = min((area_w - 2 * gap) / (front["w"] + side["w"]), (area_h - 2 * gap) / (front["h"] + top["h"]))
    places = {"FRONT VIEW": (x0 + gap, y0 + gap), "TOP VIEW": (x0 + gap, y0 + gap * 2 + front["h"] * sc),
              "SIDE VIEW": (x0 + gap * 2 + front["w"] * sc, y0 + gap)}
    c.setLineWidth(0.6)
    for v in (front, top, side):
        px, py = places[v["title"]]
        c.setStrokeColor(ink)
        for poly in v["polys"]:
            pth = c.beginPath()
            pth.moveTo(px + poly[0][0] * sc, py + poly[0][1] * sc)
            for x, y in poly[1:]:
                pth.lineTo(px + x * sc, py + y * sc)
            c.drawPath(pth, stroke=1, fill=0)
        c.setFillColor(grey)
        c.setFont("Helvetica", 8)
        c.drawString(px, py - 34, ("Section " if v.get("section") else "") + v["title"].title())

    def dim_line(xa, ya, xb, yb, no, text):
        c.setStrokeColor(dark)
        c.setLineWidth(0.5)
        c.line(xa, ya, xb, yb)
        for (x, y, ang) in ((xa, ya, math.atan2(yb - ya, xb - xa)), (xb, yb, math.atan2(ya - yb, xa - xb))):
            p = c.beginPath()
            p.moveTo(x, y)
            p.lineTo(x + 5 * math.cos(ang + 0.3), y + 5 * math.sin(ang + 0.3))
            p.lineTo(x + 5 * math.cos(ang - 0.3), y + 5 * math.sin(ang - 0.3))
            p.close()
            c.setFillColor(dark)
            c.drawPath(p, stroke=0, fill=1)
        mx, my = (xa + xb) / 2, (ya + yb) / 2
        c.setFillColor(dark)
        c.circle(mx - 22, my + 6, 6.5, stroke=0, fill=1)                 # dark grey balloon, white number
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 6.5)
        c.drawCentredString(mx - 22, my + 3.8, no)
        c.setFillColor(ink)
        c.setFont("Helvetica", 7.5)
        c.drawString(mx - 13, my + 3.5, text)

    ds = {d["key"]: d for d in rev["dims"]}
    fx, fy = places["FRONT VIEW"]
    tx, ty = places["TOP VIEW"]
    sx, sy = places["SIDE VIEW"]

    def lab(k):
        d = ds[k]
        pre = "Ø" if k in ("diameter", "base_diameter") else ""
        return f"{pre}{d['value']:g} ±{d['tol']:g}"
    if rev["params"]["shape"] == "round":
        # diameters on the side section (no handle in it, so its width is the body); height on the front section
        dim_line(sx, sy + side["h"] * sc + 10, sx + side["w"] * sc, sy + side["h"] * sc + 10, ds["diameter"]["no"], lab("diameter"))
        dim_line(fx - 12, fy, fx - 12, fy + front["h"] * sc, ds["height"]["no"], lab("height"))
        b = ds["base_diameter"]["value"] * sc
        cx = sx + side["w"] * sc / 2
        dim_line(cx - b / 2, sy - 10, cx + b / 2, sy - 10, ds["base_diameter"]["no"], lab("base_diameter"))
    else:
        dim_line(tx, ty - 10, tx + top["w"] * sc, ty - 10, ds["length"]["no"], lab("length"))
        dim_line(tx - 12, ty, tx - 12, ty + top["h"] * sc, ds["width"]["no"], lab("width"))
        dim_line(fx - 12, fy, fx - 12, fy + front["h"] * sc, ds["height"]["no"], lab("height"))
    if "wall" in ds:
        c.setFillColor(ink)
        c.setFont("Helvetica", 7.5)
        c.drawString(sx, sy - 46, f"{ds['wall']['no']}: wall thickness {lab('wall')} (hollow, open top)")
    # table: dimension number, nominal, tolerance, min, max
    tx0, ty0 = W * 0.67, H - 40 * mm
    cols = [("No.", 14 * mm), ("Dimension", 46 * mm), ("Nominal", 20 * mm), ("Tol. ±", 16 * mm), ("Min", 18 * mm), ("Max", 18 * mm)]
    rowh = 7 * mm
    c.setFillColor(dark)
    c.rect(tx0, ty0 - rowh, sum(w for _, w in cols), rowh, stroke=0, fill=1)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 8)
    x = tx0
    for t, w in cols:
        c.drawString(x + 2, ty0 - rowh + 7, t)
        x += w
    y = ty0 - rowh
    c.setFont("Helvetica", 8)
    for d in rev["dims"]:
        if d["key"] == "weight":
            continue
        y -= rowh
        c.setFillColor(ink)
        c.setStrokeColor(grey)
        c.rect(tx0, y, sum(w for _, w in cols), rowh, stroke=1, fill=0)
        vals = [d["no"], d["label"] + " (mm)", f"{d['value']:g}", f"{d['tol']:g}", f"{d['min']:g}", f"{d['max']:g}"]
        x = tx0
        for (t, w), v in zip(cols, vals):
            c.drawString(x + 2, y + 7, str(v))
            x += w
    m, chk = rev["metrics"], rev["check"]
    lines = [("Material", job["inputs"]["material"]), ("Density", f"{m['density']:g} g/cm³"),
             ("Volume", f"{m['volume_cm3']:,.2f} cm³"), ("Software weight", f"{m['weight_g']:,.2f} g"),
             ("Actual weight (yours)", f"{chk['actual_g']:,.2f} g" if chk["actual_g"] else "—"),
             ("Difference", f"{chk['diff_g']:+,.2f} g, {chk['diff_pct']:+.2f} % (limit ±{chk['tol_pct']:g} %)" if chk["diff_pct"] is not None else "—"),
             ("Weight check", chk["text"]), ("Shape / body", f"{rev['params']['shape']} / {'hollow' if rev['params']['hollow'] else 'solid'}"),
             ("3D checks", "OK" if rev["quality_ok"] else "Not OK: " + ", ".join(c["name"] for c in rev["quality"] if not c["ok"])),
             ("Faces", str(rev["faces"])), ("Revision", rev["rev"]), ("Date", rev["created"][:10])]
    y -= 12 * mm
    for k, v in lines:
        c.setFillColor(grey)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(tx0, y, k)
        c.setFillColor(ink)
        c.setFont("Helvetica", 8)
        c.drawString(tx0 + 40 * mm, y, v)
        y -= 6 * mm
    c.setFillColor(grey)
    c.setFont("Helvetica", 7)
    c.drawString(16 * mm, 14 * mm, "© Design to Cost · Image to 3D.Step · concept from photos, for costing and quotation reference")
    c.showPage()
    c.save()


def _dxf(path: Path, rev: dict, vs: list[dict]) -> None:
    import ezdxf
    doc = ezdxf.new("R2010", setup=True)
    msp = doc.modelspace()
    doc.layers.add("VIEWS", color=7)
    doc.layers.add("DIMS", color=8)
    doc.layers.add("TEXT", color=8)
    ds = {d["key"]: d for d in rev["dims"]}
    order = ("FRONT VIEW", "TOP VIEW", "SIDE VIEW")
    x, at = 0.0, {}
    for title in order:
        v = next(v for v in vs if v["title"] == title)
        at[title] = x
        for poly in v["polys"]:
            msp.add_lwpolyline([(x + a, b) for a, b in poly], dxfattribs={"layer": "VIEWS"})
        msp.add_text(title, dxfattribs={"layer": "TEXT", "height": 3}).set_placement((x, -12))
        x += v["w"] + 40
    front = next(v for v in vs if v["title"] == "FRONT VIEW")
    top = next(v for v in vs if v["title"] == "TOP VIEW")

    def dim(p1, p2, base, angle, d):
        pre = "%%c" if d["key"] in ("diameter", "base_diameter") else ""
        msp.add_linear_dim(base=base, p1=p1, p2=p2, angle=angle, text=f"{d['no']} {pre}<> ±{d['tol']:g}",
                           dxfattribs={"layer": "DIMS"}).render()
    fx = at["FRONT VIEW"]
    if rev["params"]["shape"] == "round":
        side = next(v for v in vs if v["title"] == "SIDE VIEW")
        sx = at["SIDE VIEW"]
        dim((sx, side["h"]), (sx + side["w"], side["h"]), (sx, side["h"] + 6), 0, ds["diameter"])
        dim((fx, 0), (fx, front["h"]), (fx - 8, 0), 90, ds["height"])
        b = ds["base_diameter"]["value"]
        cx = sx + side["w"] / 2
        dim((cx - b / 2, 0), (cx + b / 2, 0), (cx, -6), 0, ds["base_diameter"])
    else:
        tx = at["TOP VIEW"]
        dim((tx, 0), (tx + top["w"], 0), (tx, -6), 0, ds["length"])
        dim((tx, 0), (tx, top["h"]), (tx - 8, 0), 90, ds["width"])
        dim((fx, 0), (fx, front["h"]), (fx - 8, 0), 90, ds["height"])
    if "wall" in ds:
        msp.add_text(f"{ds['wall']['no']} wall thickness {ds['wall']['value']:g} ±{ds['wall']['tol']:g}",
                     dxfattribs={"layer": "TEXT", "height": 3}).set_placement((0, -20))
    msp.add_text(f"From photos, {rev['rev']}. General tolerances ISO 2768-{TOL_CLASS}. STEP is master.",
                 dxfattribs={"layer": "TEXT", "height": 3}).set_placement((0, -26))
    doc.saveas(path)


def _check(weight_g: float, actual: float | None) -> dict:
    """His formula: % = (software - actual) / actual x 100; within the master-data limit (start +/- 2 %) is OK."""
    tol = setting("image3d_weight_tol_pct")
    if not actual:
        return {"actual_g": None, "software_g": round(weight_g, 2), "diff_g": None, "diff_pct": None, "ok": None,
                "tol_pct": tol, "text": "No actual weight given"}
    diff = (weight_g - actual) / actual * 100
    ok = abs(diff) <= tol
    return {"actual_g": actual, "software_g": round(weight_g, 2), "diff_g": round(weight_g - actual, 2),
            "diff_pct": round(diff, 2), "ok": ok, "tol_pct": tol,
            "text": (f"OK: software {weight_g:,.1f} g vs actual {actual:,.1f} g, {diff:+.1f} % (within ±{tol:g} %)" if ok else
                     f"Not OK: software {weight_g:,.1f} g vs actual {actual:,.1f} g, {weight_g - actual:+,.1f} g, {diff:+.1f} % "
                     f"(outside ±{tol:g} %)")}


def make_revision(job: dict, params: dict, note: str, changes: list[dict]) -> dict:
    import cadquery as cq
    n = len(job["revs"])
    rev_name = f"Rev.{n:02d}"
    folder = _root() / job["id"] / f"rev{n:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    shape = build(params)
    stem = f"image3d_{rev_name.replace('.', '')}"
    cq.exporters.export(cq.Workplane().add(shape), str(folder / f"{stem}.step"))
    checks = quality(shape, folder / f"{stem}.step")
    vol = shape.Volume() / 1000.0
    weight = vol * params["density"]
    rev = {"rev": rev_name, "n": n, "created": datetime.now().isoformat(timespec="seconds"), "note": note, "changes": changes,
           "params": params, "metrics": {"density": params["density"], "volume_cm3": round(vol, 3), "weight_g": round(weight, 2),
                                         "bbox_mm": _bbox(shape)},
           "check": _check(weight, job["inputs"].get("weight")), "quality": checks,
           "quality_ok": all(c["ok"] for c in checks), "faces": len(shape.Faces()), "fillets": "none made"}
    rev["dims"] = dims(params, job["inputs"].get("weight"))
    vs = _views(shape, params["shape"] == "round")
    _preview_png(vs, folder / "preview.png")
    _dxf(folder / f"{stem}.dxf", rev, vs)
    _pdf(folder / f"{stem}.pdf", job, rev, shape, vs)
    rev["files"] = {"step": f"{stem}.step", "dxf": f"{stem}.dxf", "pdf": f"{stem}.pdf", "png": "preview.png"}
    job["revs"].append(rev)
    # his rule: outside the weight limit the software shows Not OK and opens the size comparison by itself
    job["judgement"] = "not_ok" if rev["check"]["ok"] is False else ""
    return rev


def _photo_previews(folder: Path, photos: list[dict]) -> None:
    for i, p in enumerate(photos, 1):
        p["image"].save(folder / f"photo{i}.png")
        over = p["image"].convert("L").convert("RGB")
        a = np.asarray(over).copy()
        a[p["mask"]] = (a[p["mask"]] * 0.35 + np.array([55, 65, 81]) * 0.65).astype(np.uint8)   # read part: dark grey
        Image.fromarray(a).save(folder / f"mask{i}.png")


# ---------------------------------------------------------------- the flow

def create(contents: list[bytes], form: dict) -> dict:
    inputs = {"length": _num(form.get("length"), "Length (mm)"), "height": _num(form.get("height"), "Height (mm)"),
              "thickness": _num(form.get("thickness"), "Thickness (mm)"), "weight": _num(form.get("weight"), "Weight (g)"),
              "material": (form.get("material") or "").strip(), "shape": form.get("shape") or "auto",
              "body": form.get("body") or "auto", "name": (form.get("name") or "").strip()[:80]}
    if not inputs["material"]:
        raise Image3DError("Please choose the material.")
    if inputs["shape"] not in SHAPES or inputs["body"] not in BODIES:
        raise Image3DError("Shape or body choice is not known.")
    inputs["density"] = _density(inputs["material"])
    reading, photos = read_photos(contents, inputs["shape"])
    params, notes = first_params(inputs, reading)
    reading["notes"] += notes
    jid = uuid.uuid4().hex
    folder = _root() / jid
    folder.mkdir(parents=True)
    try:
        _photo_previews(folder, photos)
        job = {"id": jid, "created": datetime.now().isoformat(timespec="seconds"), "inputs": inputs, "reading": reading,
               "revs": [], "judgement": "", "moved": None}
        make_revision(job, params, "First 3D from the photos and your sizes", [])
        return _save(job)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def judge(jid: str, ok: bool) -> dict:
    job = load(jid)
    if job.get("moved"):
        raise Image3DError(f"This part is already in Parts as {job['moved']['part_code']}.")
    job["judgement"] = "ok" if ok else "not_ok"
    if ok:
        job["suggested"] = suggest(job)
    return _save(job)


def new_revision(jid: str, values: dict, note: str = "") -> dict:
    """values: {dimension key: his actual value or blank}. Blank = keep the 2D value. Nothing else is changed."""
    job = load(jid)
    if job.get("moved"):
        raise Image3DError(f"This part is already in Parts as {job['moved']['part_code']}.")
    last = job["revs"][-1]
    p = dict(last["params"])
    old = {d["key"]: d for d in last["dims"]}
    changes = []
    for key, raw in (values or {}).items():
        if key not in old:
            raise Image3DError(f"Dimension '{key}' is not one of this part.")
        v = _num(raw, old[key]["label"], blank_ok=True)
        if v is None:
            continue
        if key == "weight":
            if v != job["inputs"]["weight"]:
                changes.append({"no": "W", "label": "Weight (g)", "from": job["inputs"]["weight"], "to": v})
                job["inputs"]["weight"] = v
            continue
        if abs(v - (old[key]["value"] or 0)) > 1e-9:
            changes.append({"no": old[key]["no"], "label": old[key]["label"], "from": old[key]["value"], "to": v})
            p[key] = v
    if not changes:
        raise Image3DError("Nothing was changed: type at least one actual value that differs from the model.")
    # his rule: never change a size, the density or the weight by the software only to reach the limit; only his values
    for c in changes:
        c["diff"] = None if c["from"] is None else round(c["to"] - c["from"], 3)
    make_revision(job, p, note or "Your sizes: " + ", ".join(f"{c['no']} {c['label']} {c['from']:g} → {c['to']:g}"
                                                              for c in changes if c["from"] is not None), changes)
    return _save(job)


def suggest(job: dict) -> dict:
    """Part code from the image (e.g. ABC011 after ABC010), editable; name from the job or the shape."""
    from sqlalchemy import select
    from . import projects_db as db
    name = job["inputs"].get("name") or ("Round part" if job["reading"]["shape"] == "round" else "Flat part")
    words = re.findall(r"[A-Za-z]+", name)
    words = [w for w in words if w.lower() not in ("part", "parts", "from", "photo", "photos")]
    prefix = words[-1][:3].upper() if words and len(words[-1]) >= 3 else ("RND" if job["reading"]["shape"] == "round" else "FLT")
    with db.engine().connect() as conn:
        codes = [r[0] for r in conn.execute(select(db.parts.c.part_code)).all()]
    nums = [int(m.group(1)) for c in codes if (m := re.fullmatch(re.escape(prefix) + r"(\d+)", c or "", re.I))]
    return {"part_code": f"{prefix}{(max(nums) + 1 if nums else 1):03d}", "name": name}


def to_parts(jid: str, data: dict) -> dict:
    """Register the judged-OK revision as a part (same path as Import → 3D file), so it shows on Parts."""
    from . import register, register_setup
    job = load(jid)
    if job.get("moved"):
        raise Image3DError(f"This part is already in Parts as {job['moved']['part_code']}.")
    if job.get("judgement") != "ok":
        raise Image3DError("Please judge the 3D as OK first.")
    bad = [c for c in job["revs"][-1].get("quality", []) if not c["ok"]]
    if bad:
        raise Image3DError("This 3D did not pass the checks, so it is not sent to Parts: "
                           + "; ".join(f"{c['name']}: {c['text']}" for c in bad) + ".")
    code = (data.get("part_code") or "").strip()
    name = (data.get("name") or "").strip()
    process = (data.get("process") or "").strip()
    try:
        project_id = int(data.get("project_id"))
    except (TypeError, ValueError):
        raise Image3DError("Please choose the project.") from None
    if not code or not name:
        raise Image3DError("Please enter the part code and the part name.")
    if process not in register_setup.processes():
        raise Image3DError("Please choose the process.")
    rev = job["revs"][-1]
    step = (_root() / jid / f"rev{rev['n']:02d}" / rev["files"]["step"]).read_bytes()
    m = register.import_preview(step, f"{code}.step")
    out = register.import_commit(m["token"], project_id, None, {m["root"]: {
        "part_code": code, "name": name, "material": job["inputs"]["material"], "process": process}},
        "", f"Made from photos (Image to 3D.Step, {rev['rev']})")
    if not out["part_ids"]:
        raise Image3DError("The part could not be registered.")
    job["moved"] = {"part_id": out["part_ids"][0], "part_code": code, "name": name, "project_id": project_id,
                    "process": process, "rev": rev["rev"], "at": datetime.now().isoformat(timespec="seconds")}
    _save(job)
    return job


def file_path(jid: str, n: int, kind: str) -> tuple[Path, str]:
    job = load(jid)
    if not 0 <= n < len(job["revs"]):
        raise Image3DError("No such revision.")
    rev = job["revs"][n]
    if kind not in rev["files"]:
        raise Image3DError("No such file.")
    return _job_dir(jid) / f"rev{n:02d}" / rev["files"][kind], rev["files"][kind]


def photo_path(jid: str, i: int, mask: bool) -> Path:
    p = _job_dir(jid) / f"{'mask' if mask else 'photo'}{int(i)}.png"
    if not p.exists():
        raise Image3DError("No such photo.")
    return p
