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


def _background(a: np.ndarray) -> tuple[np.ndarray, float]:
    """The background light of the photo, as a smooth surface fitted to the border (uneven light, a lighter corner), and
    its noise. Border pixels far from the fit (a part or a light spot touching the border) are left out of the fit."""
    h, w = a.shape[:2]
    b = max(3, int(min(h, w) * 0.05))
    ring = np.zeros((h, w), bool)
    ring[:b] = ring[-b:] = True
    ring[:, :b] = ring[:, -b:] = True
    yy, xx = np.mgrid[0:h, 0:w]

    def terms(x, y):
        return np.column_stack([np.ones(x.size), x, y, x * x, y * y, x * y])
    X, Xa = terms(xx[ring] / w, yy[ring] / h), terms(xx.ravel() / w, yy.ravel() / h)
    out = np.zeros_like(a)
    keep = np.ones(int(ring.sum()), bool)
    for _ in range(3):
        res = []
        for c in range(3):
            coef, *_ = np.linalg.lstsq(X[keep], a[ring][keep, c], rcond=None)
            out[..., c] = (Xa @ coef).reshape(h, w)
            res.append(np.abs(a[ring][:, c] - X @ coef))
        r = np.max(res, axis=0)
        keep = r < max(float(np.percentile(r, 80)) * 2, 6.0)
    noise = float(np.median(np.sqrt(((a[ring] - out[ring]) ** 2).sum(1))[keep]))
    return out, noise


def _colour_mask(a: np.ndarray) -> np.ndarray:
    """Part = pixels far from the border colour (works when the part and background differ in colour or brightness)."""
    from scipy import ndimage
    h, w = a.shape[:2]
    b = max(2, int(min(h, w) * 0.04))
    ring = np.concatenate([a[:b].reshape(-1, 3), a[-b:].reshape(-1, 3), a[:, :b].reshape(-1, 3), a[:, -b:].reshape(-1, 3)])
    bg = np.median(ring, axis=0)
    dist = np.sqrt(((a - bg) ** 2).sum(axis=2))
    spread = np.median(np.sqrt(((ring - bg) ** 2).sum(axis=1)))
    mask = dist > max(_otsu(dist), spread * 3 + 12)      # never closer to the background than its own noise
    mask = ndimage.binary_opening(mask, iterations=2)
    mask = ndimage.binary_closing(mask, iterations=3)
    lab, n = ndimage.label(mask)
    if n == 0:
        return mask
    sizes = ndimage.sum(mask, lab, range(1, n + 1))
    return lab == (int(np.argmax(sizes)) + 1)


def _edge_mask(a: np.ndarray, seed_at, grow: np.ndarray | None = None,
               seed_mask: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    """Part = what is inside its strongest closed edge around the seed (marker watershed on the colour edges: the border
    of the photo floods the background, the seed floods the part, they meet on the part's outline). A light spot or a
    shadow on the table has soft edges, so it floods with the background. Returns the mask and how strong its outline is
    compared with the noise of the photo."""
    from scipy import ndimage
    h, w = a.shape[:2]
    sm = ndimage.gaussian_filter(a, (2, 2, 0))
    grad = np.max([np.hypot(ndimage.sobel(sm[..., c], 0), ndimage.sobel(sm[..., c], 1)) for c in range(3)], axis=0)
    top = max(float(np.percentile(grad, 98)), 1e-6)
    g8 = np.clip(grad / top * 255, 0, 255).astype(np.uint8)
    markers = np.zeros((h, w), np.int16)
    b = max(3, int(min(h, w) * 0.02))
    markers[:b] = markers[-b:] = 1
    markers[:, :b] = markers[:, -b:] = 1
    yy, xx = np.mgrid[0:h, 0:w]
    if grow is not None:                                # second pass: the part found so far floods again
        markers[ndimage.binary_erosion(grow, iterations=2)] = 2
    else:
        disc = ((yy - seed_at[0]) ** 2 + (xx - seed_at[1]) ** 2) < (0.08 * min(h, w)) ** 2
        if seed_mask is not None and seed_mask[seed_at]:
            disc &= seed_mask                              # a thin part (a plate seen from the side) is thinner than the disc
        markers[disc] = 2
    m = ndimage.watershed_ift(g8, markers) == 2
    m = ndimage.binary_opening(ndimage.binary_fill_holes(m), iterations=2)   # also cuts thin leaks along a weak edge
    lab, n = ndimage.label(m)
    if n == 0:
        return m, 0.0
    m = lab == (int(np.argmax(ndimage.sum(m, lab, range(1, n + 1)))) + 1)
    edge = m ^ ndimage.binary_erosion(m, iterations=1)
    flat = float(np.median(grad)) + 1e-6
    return m, float(np.median(grad[edge])) / flat if edge.any() else 0.0


def _refine_edge(m: np.ndarray, a: np.ndarray, bg: np.ndarray, noise: float) -> np.ndarray:
    """The edge flood puts the outline on the blurred edge, a few pixels outside the part; on a thin part seen from the side
    (a 4 mm plate) that was +30 %. Near the outline each pixel now goes to the part only if its colour is more than half way
    from the background to the part's own colour next to it. Where part and background look the same, the flood stays."""
    from scipy import ndimage
    k = max(3, int(0.008 * min(m.shape)))
    inner = ndimage.binary_erosion(m, iterations=2 * k)
    if inner.sum() < 50:
        inner = ndimage.binary_erosion(m, iterations=1)
        if inner.sum() < 10:
            return m
    wsum = ndimage.gaussian_filter(inner.astype(float), 3 * k) + 1e-9
    part = np.dstack([ndimage.gaussian_filter(a[..., c] * inner, 3 * k) / wsum for c in range(3)])
    band = ndimage.binary_dilation(m, iterations=k) & ~ndimage.binary_erosion(m, iterations=k)
    full = np.sqrt(((part - bg) ** 2).sum(2))
    here = np.sqrt(((a - bg) ** 2).sum(2))
    sure = band & (full > max(6 * noise, 15)) & (wsum > 0.02)
    out = m.copy()
    out[sure] = here[sure] > 0.5 * full[sure]
    out = ndimage.binary_fill_holes(ndimage.binary_opening(out, iterations=1))
    lab, n = ndimage.label(out)
    if n > 1:
        out = lab == (int(np.argmax(ndimage.sum(out, lab, range(1, n + 1)))) + 1)
    return out if out.sum() > 0.5 * m.sum() else m


def _add_colour_bands(m: np.ndarray, a: np.ndarray, noise: float, bg: np.ndarray) -> np.ndarray:
    """A strongly coloured band of the part (a gold rim, a printed band) can stop the edge flood; such pieces that touch
    the part and lie within its own width are part of it. Pieces reaching far outside the part (a light spot) are not."""
    from scipy import ndimage
    dist = np.sqrt(((a - bg) ** 2).sum(2))
    # a shadow or a light spot only makes the table darker or lighter; a band of the part has its own colour
    chroma = a.max(2) - a.min(2) - (bg.max(2) - bg.min(2))
    strong = ndimage.binary_opening((dist > max(noise * 8, 30)) & (chroma > 20), iterations=1)
    lab, n = ndimage.label(strong)
    if not n or not m.any():
        return m
    ys, xs = np.nonzero(m)
    H, W = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
    y0, y1 = ys.min() - 0.08 * H, ys.max() + 0.08 * H
    x0, x1 = xs.min() - 0.03 * W, xs.max() + 0.03 * W
    near = ndimage.binary_dilation(m, iterations=max(3, int(0.012 * min(m.shape))))
    out = m.copy()
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        piece = lab[sl] == k
        if sl[0].start >= y0 and sl[0].stop <= y1 and sl[1].start >= x0 and sl[1].stop <= x1 and (near[sl] & piece).any():
            out[sl] |= lab[sl] == k
    return ndimage.binary_fill_holes(ndimage.binary_closing(out, iterations=2))


def _through_holes(m: np.ndarray, a: np.ndarray, bg: np.ndarray, noise: float, strength: float) -> np.ndarray:
    """The edge flood fills a hole through the part (the background seen through it) because no background marker is
    inside it. A through-hole looks like the background AND has a sharp outline all round; a shaded area of a light part
    that happens to be near the table colour has soft edges, so it stays part of the part."""
    from scipy import ndimage
    sm = ndimage.gaussian_filter(a, (2, 2, 0))
    grad = np.max([np.hypot(ndimage.sobel(sm[..., c], 0), ndimage.sobel(sm[..., c], 1)) for c in range(3)], axis=0)
    flat = float(np.median(grad)) + 1e-6
    like_bg = np.sqrt(((a - bg) ** 2).sum(2)) < max(noise * 3, 12)
    inner = ndimage.binary_erosion(m, iterations=3)
    cand = ndimage.binary_opening(like_bg & inner, iterations=2)
    lab, n = ndimage.label(cand)
    out = m.copy()
    area = m.sum()
    for k in range(1, n + 1):
        piece = lab == k
        if piece.sum() < 0.002 * area or piece.sum() > 0.4 * area:
            continue
        ring = ndimage.binary_dilation(piece, iterations=2) & ~piece
        if float(np.median(grad[ring])) / flat >= max(4.0, 0.5 * strength):
            out &= ~ndimage.binary_dilation(piece, iterations=1)
    return out


def silhouette(im: Image.Image) -> np.ndarray:
    """Boolean mask of the part, largest piece.

    Gap found on 2 Jan 2027 (his 5 photos of a white footed cup on a grey table): the part was found only by its colour
    difference from the photo border. Root cause: in shade the white cup was as bright as the grey table (both about 150
    of 255), and the table had light spots and shadows, so the colour method picked the gold band, the inside of the cup, a
    shadow and a light spot. Now the outline is found by its EDGES (watershed from the part's middle), with the
    background light modelled as a smooth surface; the colour method is used when the edges are too weak to trust."""
    from scipy import ndimage
    a = np.asarray(im, dtype=float)
    h, w = a.shape[:2]
    bg, noise = _background(a)
    colour = _colour_mask(a)
    seeds = [(h // 2, w // 2)]                          # a photo is taken with the part in its middle
    if colour.any():                                    # else the middle of the part found by colour
        core = ndimage.binary_erosion(colour, iterations=3)
        ys, xs = np.nonzero(core if core.any() else colour)
        k = np.argsort(ys * w + xs)[len(ys) // 2]
        seeds.append((int(ys[k]), int(xs[k])))
    keep = colour
    for seed in seeds:
        edge, strength = _edge_mask(a, seed, seed_mask=ndimage.binary_erosion(colour, iterations=2))
        # Gap found on 2 Jan 2027 (an L bracket): the photo's middle was just off the part, so the seed disc itself, a piece
        # of table, stayed in the mask. Flood once more from the part found WITHOUT the disc: a disc on the table then goes
        # to the background, a disc inside the part stays (the part is all round it).
        disc = ndimage.binary_dilation(((np.mgrid[0:h, 0:w][0] - seed[0]) ** 2 + (np.mgrid[0:h, 0:w][1] - seed[1]) ** 2)
                                       < (0.08 * min(h, w)) ** 2, iterations=3)
        rest = edge & ~disc
        if rest.sum() > 2 * (edge & disc).sum():
            again, s2 = _edge_mask(a, seed, grow=rest)
            if again.sum() > 0.5 * edge.sum():
                edge = again
        if strength >= 4.0 and 0.02 <= edge.sum() / (h * w) <= 0.9:
            banded = _add_colour_bands(edge, a, noise, bg)
            if (banded & ~edge).any():                  # a band stopped the flood: flood again from part + band
                again, _ = _edge_mask(a, seed, grow=banded)
                banded = again | banded
            keep = _through_holes(_refine_edge(banded, a, bg, noise), a, bg, noise, strength)
            break
    if not keep.any():
        raise Image3DError("No part was found in a photo. Please use a plain background of a different colour from the part.")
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
    one = max(float((diff > tol).mean()), float((diff < -tol).mean()))
    if score >= 0.25 and one <= 0.6:                    # a handle spans part of the height; more is a half-read body
        score = min(1.0, score + one)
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
    # Gap found on 2 Jan 2027: the handle of his cup stuck out of both top views, so neither was seen as round and a top view
    # was used as the side profile (the egg shape). A thin handle is taken off (opening) before the circle test.
    from scipy import ndimage
    k = max(2, int(min(h, w) * 0.06))
    disk = np.hypot(*np.mgrid[-k:k + 1, -k:k + 1]) <= k
    body = ndimage.binary_opening(m, structure=disk)
    if body.sum() < 0.5 * m.sum():
        body = m
    bc = _crop(body)
    bh, bw = bc.shape
    yy, xx = np.mgrid[0:bh, 0:bw]
    ell = ((xx - (bw - 1) / 2) / (bw / 2)) ** 2 + ((yy - (bh - 1) / 2) / (bh / 2)) ** 2 <= 1.0
    iou = float((bc & ell).sum() / max((bc | ell).sum(), 1))
    round_top = 0.9 <= bw / bh <= 1.11 and iou >= 0.93
    # the symmetry of a side view is judged on the body too (the open handle loop and a thin shadow tail taken off)
    side_body = ndimage.binary_fill_holes(ndimage.binary_opening(raw_c, structure=disk))
    if side_body.sum() >= 0.5 * m.sum():
        sb = np.zeros_like(m)
        sb[:] = side_body
        sym_body, _, _ = _symmetry(sb)
        sym = max(sym, sym_body)
    return {"image": im, "mask": raw, "filled": full, "box": (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())),
            "w_px": w, "h_px": h, "aspect": h / w, "fill": area / (w * h), "symmetry": sym, "axis_px": xc, "half": half,
            "round_top": bool(round_top), "crop": m, "raw_crop": raw_c}


# ---------------------------------------------------------------- 3: what the photos show

WAVE = 0.045


def _monotone(y: np.ndarray, up: bool) -> np.ndarray:
    """Closest rising (or falling) line to y: pool-adjacent-violators."""
    v = list(y if up else -y)
    blocks = []                                             # [mean, count]
    for x in v:
        blocks.append([x, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            m2, c2 = blocks.pop()
            m1, c1 = blocks.pop()
            blocks.append([(m1 * c1 + m2 * c2) / (c1 + c2), c1 + c2])
    out = np.concatenate([np.full(c, m) for m, c in blocks])
    return out if up else -out


def _no_waves(r: np.ndarray) -> np.ndarray:
    """Keep the turns of the outline whose rise and fall are both more than WAVE; between them the profile only rises or
    only falls. Then a light 3-point average takes the steps off."""
    r = np.asarray(r, dtype=float)
    n = len(r)
    if n < 5:
        return r
    # turning points with a real size: walk the profile, a turn counts once it has moved back by more than WAVE
    turns, direction, ext = [0], 0, 0
    for i in range(1, n):
        if direction >= 0 and r[i] > r[ext]:
            ext = i
            direction = 1 if direction == 0 and r[i] - r[0] > WAVE else direction
        elif direction <= 0 and r[i] < r[ext]:
            ext = i
            direction = -1 if direction == 0 and r[0] - r[i] > WAVE else direction
        if direction == 1 and r[ext] - r[i] > WAVE:
            turns.append(ext); direction, ext = -1, i
        elif direction == -1 and r[i] - r[ext] > WAVE:
            turns.append(ext); direction, ext = 1, i
    turns.append(n - 1)
    turns = sorted(set(turns))
    out = r.copy()
    for a, b in zip(turns[:-1], turns[1:]):
        seg = r[a:b + 1]
        out[a:b + 1] = _monotone(seg, up=seg[-1] >= seg[0])
    sm = out.copy()
    sm[1:-1] = (out[:-2] + out[1:-1] + out[2:]) / 3
    for t in turns:                                         # the turns keep their own size
        sm[t] = out[t]
    return sm / max(float(sm.max()), 1e-9)


def _profile(half: np.ndarray, n: int = 36) -> list[list[float]]:
    """Normalised side profile [z 0..1 from the bottom, r 0..1] with n points, lightly smoothed."""
    # Gap found on 2 Jan 2027: his side photo had the handle's top curl above the rim, so the top rows held only the handle
    # (body width 0) and the profile closed to a point at the top ("wall too big"). Rows at the top or bottom with almost
    # no body are not part of the body outline.
    half = np.asarray(half, dtype=float)
    big = np.nonzero(half >= 0.15 * half.max())[0]
    if len(big) >= 4:
        half = half[big.min():big.max() + 1]
    rows = len(half)
    r = half[::-1].astype(float)                           # bottom first
    # Gap found on 2 Jan 2027 (his cup): the foot's bottom edge is seen a little from above, so its outline rounds in over
    # the last rows and the foot came out half its real size (22 instead of 46 % of the rim). The bottom 4 % of rows takes
    # the widest width there.
    nb = max(2, rows * 4 // 100)
    r[:nb] = r[:nb + 1].max()
    # 2 Jan 2027 (his cup: "the foot looks rounder than the real cup"): the camera is a little above the part, so the foot's
    # bottom edge is seen as the lower half of an ellipse and the outline rounds in over the last ~10 % of the height. When
    # the widest place of the bottom 18 % lies inside it (the outline above is no wider), the rows below it are that ellipse:
    # they take the widest width, so the foot keeps its flare instead of becoming a bulb. A cone that narrows all the way
    # down (widest at the top of that band) is left as it is.
    band = max(4, rows * 18 // 100)
    k = int(np.argmax(r[:band + 1]))
    if 0 < k < band - 1 and r[min(rows - 1, band + 2)] <= r[k] * 1.01:
        r[:k] = r[k]
    from scipy import ndimage
    r = ndimage.median_filter(r, size=max(3, rows // 25), mode="nearest")   # a missing bit of rim or a speck: no kink
    k = max(1, rows // 40)
    r = np.convolve(np.pad(r, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    rmax = max(r.max(), 1e-9)
    zs = np.linspace(0, 1, n)
    rs = np.interp(zs * (rows - 1), np.arange(rows), r) / rmax
    # 2 Jan 2027 ("3D design is not smooth - make it"): small waves of the photo outline (a gold band, a light spot on the
    # rim) made ripples on the cup. Between the real turns of the outline (the foot, the stem, the widest place) the profile
    # now only rises or only falls; a dip or bump smaller than WAVE of the radius is taken out. (A smoothing curve was
    # tried first: it rounded the foot into a bulb and added a small bump, which gave a mould 8 slides instead of 2.)
    rs = _no_waves(rs)
    rs = np.clip(rs, 0.02, 1.0)
    return [[round(float(z), 4), round(float(v), 4)] for z, v in zip(zs, rs)]


def _handle_path(sp: dict) -> dict | None:
    """2 Jan 2027 ("cup handle picture not matching with original photo ... applicable to future shape also"): the handle
    was always a circle arc (three points: top, furthest out, bottom), so an ear-shaped handle that curls over near the rim
    and runs down to the body came out as a round C. Now the handle follows the photo: its middle line is the inside edge of
    the opening it makes with the body, moved out by half the handle's thickness, smoothed; its thickness is read from the
    photo too. Works for any loop handle (ear, D, ring, square). None when the handle makes no opening (a solid lug)."""
    import contourpy
    from scipy import ndimage
    raw = sp["raw_crop"].astype(bool)
    h, w = raw.shape
    xc, half = sp["axis_px"], sp["half"]
    R = float(half.max())
    xs = np.arange(w)[None, :]
    body = np.abs(xs - xc) <= (half[:, None] + 1)
    side_r = (raw & (xs > xc) & ~body).sum() >= (raw & (xs < xc) & ~body).sum()
    sgn = 1 if side_r else -1
    hand = raw & ~body & ((xs - xc) * sgn > 0)
    lab, n = ndimage.label(hand)
    if not n:
        return None
    big = lab == (int(np.argmax(ndimage.sum(hand, lab, range(1, n + 1)))) + 1)
    if big.sum() < 0.002 * h * w:
        return None
    hole = ndimage.binary_opening(ndimage.binary_fill_holes(big | body) & ~big & ~body, iterations=2)
    lab2, n2 = ndimage.label(hole)
    if not n2:
        return None
    hole = lab2 == (int(np.argmax(ndimage.sum(hole, lab2, range(1, n2 + 1)))) + 1)
    if hole.sum() < max(30, 0.001 * h * w):
        return None
    lines = contourpy.contour_generator(z=np.pad(hole, 1).astype(float)).lines(0.5)
    if not lines:
        return None
    c = max(lines, key=len)[:, :2] - 1                      # x, y of the opening's edge, in crop pixels
    near = ndimage.binary_dilation(big, iterations=3)
    on = np.array([near[min(h - 1, max(0, int(round(y)))), min(w - 1, max(0, int(round(x))))] for x, y in c])
    k = len(c)
    if on.all():                                            # a ring clear of the body: start next to the body
        s0 = int(np.argmin(np.abs(c[:, 0] - xc)))
        idx = [(s0 + j) % k for j in range(k)]
    else:                                                   # the edge along the handle, not along the body
        best, run = (0, 0), None
        seq = np.concatenate([on, on])
        for i, v in enumerate(seq):
            if v and run is None:
                run = i
            if (not v or i == len(seq) - 1) and run is not None:
                if best[1] - best[0] < i - run < k:
                    best = (run, i)
                run = None
        idx = [j % k for j in range(*best)]
    inner = c[idx]
    if len(inner) < 8:
        return None
    dt = ndimage.distance_transform_edt(big)
    thick = 2 * float(np.percentile(dt[big], 95))           # the handle's thickness in the photo
    hc = np.array([np.nonzero(hole)[1].mean(), np.nonzero(hole)[0].mean()])
    d = np.gradient(inner, axis=0)
    d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
    nrm = np.column_stack([-d[:, 1], d[:, 0]])
    nrm[((inner - hc) * nrm).sum(1) < 0] *= -1              # away from the opening, into the handle
    mid = inner + nrm * thick / 2
    # the thickness where the middle line runs (a blob where the handle meets the body would make it too thick)
    yi0 = np.clip(np.round(mid[:, 1]).astype(int), 0, h - 1)
    xi0 = np.clip(np.round(mid[:, 0]).astype(int), 0, w - 1)
    along = dt[yi0, xi0]
    if (along > 0).sum() >= 5:
        thick = min(thick, 2 * float(np.median(along[along > 0])) + 1)
        mid = inner + nrm * thick / 2
    kk = max(2, len(mid) // 15)
    pad = np.pad(mid, ((kk, kk), (0, 0)), mode="edge")
    mid = np.column_stack([np.convolve(pad[:, j], np.ones(2 * kk + 1) / (2 * kk + 1), mode="valid") for j in range(2)])
    # the part of the middle line inside the body is not handle (a ring that overlaps the body): keep the longest run
    # outside the body, going round the loop
    yi = np.clip(np.round(mid[:, 1]).astype(int), 0, h - 1)
    # (a ring that only touches the body: the part of it along the body, within one thickness, is where it joins)
    out = np.abs(mid[:, 0] - xc) > half[yi] + (thick if on.all() else thick / 2)
    if not out.all():
        m2 = len(mid)
        closed_loop = on.all()
        seq = np.concatenate([out, out]) if closed_loop else out
        best, run = (0, 0), None
        for i, v in enumerate(seq):
            if v and run is None:
                run = i
            if (not v or i == len(seq) - 1) and run is not None:
                end = i + (1 if v else 0)
                if best[1] - best[0] < end - run <= m2:
                    best = (run, end)
                run = None
        mid = mid[[j % m2 for j in range(*best)]]
        if len(mid) < 6:
            return None
    if mid[0, 1] > mid[-1, 1]:
        mid = mid[::-1]                                     # top joint first
    seg = np.hypot(*np.diff(mid, axis=0).T)
    at = np.concatenate([[0], np.cumsum(seg)])
    t = np.linspace(0, at[-1], 9)
    pts = np.column_stack([np.interp(t, at, mid[:, 0]), np.interp(t, at, mid[:, 1])])
    # no sharp turn back (a cusp makes a handle that runs into itself): a point where the line turns by more than
    # 110 degrees is dropped
    keep = [pts[0]]
    for i in range(1, len(pts) - 1):
        a, b = pts[i] - keep[-1], pts[i + 1] - pts[i]
        cosang = float(a @ b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-9)
        if cosang > math.cos(math.radians(110)):
            keep.append(pts[i])
    keep.append(pts[-1])
    pts = np.array(keep)
    path = [[round(float(abs(x - xc) / R), 4), round(float(1 - y / (h - 1)), 4)] for x, y in pts]
    rr = np.array([q[0] for q in path])
    zz = np.array([q[1] for q in path])
    return {"side": "right" if sgn > 0 else "left", "path": path, "bar": round(min(max(thick / R, 0.06), 0.4), 4),
            "z_top": round(float(min(zz.max(), 0.99)), 4), "z_bottom": round(float(max(zz.min(), 0.02)), 4),
            "reach": round(float(rr.max() + thick / 2 / R), 4), "from": "photo"}


def _handle_depth(top: dict, bar: float) -> float:
    """How wide the handle is across (seen from above), in units of the body radius: the piece of the top view outside the
    round body, its area over its length out from the body. The side photo's thickness when it cannot be read."""
    from scipy import ndimage
    m = top["mask"]
    body = ndimage.binary_opening(m, iterations=max(2, int(0.04 * min(m.shape))))
    ys, xs = np.nonzero(body)
    if not len(ys):
        return bar
    cy, cx = ys.mean(), xs.mean()
    r = math.sqrt(body.sum() / math.pi)
    yy, xx = np.mgrid[0:m.shape[0], 0:m.shape[1]]
    stub = m & (np.hypot(yy - cy, xx - cx) > r * 1.04)
    lab, n = ndimage.label(stub)
    if not n:
        return bar
    piece = lab == (int(np.argmax(ndimage.sum(stub, lab, range(1, n + 1)))) + 1)
    py, px = np.nonzero(piece)
    length = float(np.hypot(py - cy, px - cx).max() - r)
    if piece.sum() < 0.002 * m.size or length <= 2:
        return bar
    depth = float(piece.sum()) / length / r
    return round(depth, 4) if 0.03 <= depth <= 0.5 else bar


def _handle(sp: dict) -> dict | None:
    """A handle on one side of a round part's side view, in units of the body radius (reach, bar) and the height (z1, z2).
    None when nothing sticks out by more than 8 % of the width."""
    m, raw, xc, half = sp["crop"], sp["raw_crop"], sp["axis_px"], sp["half"]
    h, w = m.shape
    R = float(half.max())
    if (w - 2 * R) / w <= 0.08:
        return None
    try:
        got = _handle_path(sp)
    except Exception:                                       # the photo's handle cannot be traced: the arc below
        got = None
    arc = _handle_arc(sp)
    # the traced line is used when it spans most of the handle's height in the photo; a faint handle (white on grey) can
    # lose its lower arm, and a small loop at the rim would then replace a handle that runs half way down the cup
    if got and (arc is None or got["z_top"] - got["z_bottom"] >= 0.6 * (arc["z_top"] - arc["z_bottom"])):
        return got
    if arc is not None and got:
        arc["note"] = "traced line too short"
    return arc


def _handle_arc(sp: dict) -> dict | None:
    """The handle as one circle arc: top joint, furthest point out, bottom joint (the reading before 2 Jan 2027)."""
    m, raw, xc, half = sp["crop"], sp["raw_crop"], sp["axis_px"], sp["half"]
    h, w = m.shape
    R = float(half.max())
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
    # (2 Jan 2027: was the largest reach of one row plus the body width of another row, 2.5 x the radius on his cup)
    reach = float((out + half)[rows].max())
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
    (ocx, ocy), orad = ext.centroid.coords[0], math.sqrt(ext.area / math.pi)
    round_outer = ext.symmetric_difference(Point(ocx, ocy).buffer(orad, 64)).area / ext.area < 0.08
    if round_outer:
        # Gap found on 2 Jan 2027: a round top view became 24 short jagged lines (51 faces). A round outline is one circle.
        ext = Point(ocx, ocy).buffer(orad, 32)
    elif ext.area / rect.area > 0.97:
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
            "rectangle": len(ext.exterior.coords) == 5 and not round_outer, "width_ratio": round(min(w, h) / s, 5),
            "circle": (norm_pt(ocx, ocy) + [round(orad / s, 5)]) if round_outer else None}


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
    # Gap found in testing: a plate (rectangles are mirror-symmetric too) was read as ROUND. Root cause: two symmetric
    # photos were enough. Now a round part needs a round top view AND a symmetric side view.
    # (2 Jan 2027: a real side photo, with a handle on one side and a shadow on the other, scores about 0.75)
    good_side = photos[side]["symmetry"] >= 0.7 and not photos[side]["round_top"]
    seen = "round" if good_side and tops else "flat"
    if shape == "auto":
        shape = seen
        notes.append(f"Shape read as {'ROUND (turned)' if shape == 'round' else 'FLAT / BOX'}: the best side view is "
                     f"{photos[side]['symmetry'] * 100:.0f} % mirror-symmetric"
                     + (f", photo {tops[0] + 1} looks like a round top view." if tops else ", no round top view was found (a round part needs one).")
                     + " Change Shape if this is wrong.")
    else:
        notes.append(f"Shape chosen by you: {SHAPES[shape]}.")
        # Gap found on 2 Jan 2027: on his laptop the cup photos were made with Shape = Flat / box, so the round top view
        # was pushed up into a straight tube (no foot, no handle, 51 faces). The app now says so when the photos disagree.
        if seen != shape:
            notes.append(
                f"NOTE: the photos look like a {'ROUND (turned)' if seen == 'round' else 'FLAT / BOX'} part"
                + (f" (photo {side + 1} is a mirror-symmetric side view, photo {tops[0] + 1} a round top view)" if seen == "round" else "")
                + f", but you chose {SHAPES[shape]}. "
                + ("A flat part is made by pushing the top view straight up, so a cup or bottle comes out as a straight tube. "
                   if shape == "flat" else "")
                + f"To change it, choose Shape: {SHAPES[seen].split(' (')[0]} under Check the outline.")
    reading = {"shape": shape, "seen_shape": seen, "photos": []}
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
        hb = np.nonzero(sp["half"] >= 0.15 * sp["half"].max())[0]
        body_h = (hb.max() - hb.min() + 1) if len(hb) >= 4 else sp["h_px"]
        reading["photo_h_over_d"] = round(body_h / max(2 * float(sp["half"].max()), 1), 4)
        handle = _handle(sp)
        if handle:
            if handle.get("path") and tops:
                handle["depth"] = _handle_depth(photos[tops[0]], handle["bar"])
            reading["handle"] = handle
            notes.append(f"A handle was seen on one side in photo {side + 1}: it is built as one swept round bar whose ends go "
                         "into the wall. Check it in the 3D.")
    else:
        top = photos[0]
        reading["top_photo"] = 1
        reading["outline"] = _outline(top["mask"])
        others = [q for q in photos[1:]]
        if others:                                      # the flattest other photo is the side view: height / length
            sv = min(others, key=lambda q: q["h_px"] / max(q["w_px"], 1))
            reading["side_h_over_l"] = round(sv["h_px"] / max(sv["w_px"], 1), 4)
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


class OutlineError(Image3DError):
    """The inside cannot be made because of the outline (not the wall): said with the photo it came from."""


def _closing_text(outer: np.ndarray, t: float, where: str) -> str:
    """Plain words for 'nothing left inside' (2 Jan 2027: he was told his 2.5 mm wall was too big when the real cause was a
    wrong outline). A wall under a quarter of the widest radius is a normal wall, so the outline is blamed, with its photo."""
    if t < 0.25 * float(outer[:, 0].max()):
        return (f"The outline read from {where} is very narrow at one place, so the inside closes up there. Your wall "
                f"({t:g} mm) is fine. Please check the outline of {where} (Check the outline, below) or choose Body: Solid.")
    return f"The wall thickness ({t:g} mm) is too big for this part: nothing is left inside."


def _inner(outer: np.ndarray, t: float, H: float, where: str = "the side photo") -> np.ndarray:
    """The inside curve: the outside moved inwards by the wall t along its normal (true wall thickness), from the floor
    (at least t above the bottom) up to the rim at H."""
    d = np.gradient(outer, axis=0)
    d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-12)[:, None]
    n_in = np.column_stack([-d[:, 1], d[:, 0]])                         # to the inside of the material
    q = outer + t * n_in
    # a footed part (cup, glass): the inside floor sits at the narrowest point above the foot, not down inside the foot
    # (2 Jan 2027, his footed cup)
    low = outer[(outer[:, 1] > 0.05 * H) & (outer[:, 1] < 0.5 * H)]
    floor = t
    # A stem wide enough for the wall on both sides keeps the even wall down into the foot (the shape the mould design is
    # built and tested on: 2 slides for the foot). Only a stem too narrow for that gets the floor above it.
    narrow = len(low) and float(low[:, 0].min()) < max(2.5 * t, 0.12 * float(outer[:, 0].max()))
    if len(low) and narrow:
        i = int(np.argmin(low[:, 0]))
        foot = outer[outer[:, 1] < low[i, 1], 0]
        if len(foot) and foot.max() > low[i, 0] * 1.1 and low[i, 0] < 0.9 * outer[:, 0].max():
            floor = max(t, float(low[i, 1]))
    keep = (q[:, 1] >= floor) & (q[:, 1] < H - 1e-6)
    q = q[keep]
    if len(q) < 4:
        raise OutlineError(_closing_text(outer, t, where))
    k = min(len(q) - 1, 3)
    slope = (q[-1, 0] - q[-1 - k, 0]) / max(q[-1, 1] - q[-1 - k, 1], 1e-9)
    top = (q[-1, 0] + slope * (H - q[-1, 1]), H)
    q = np.vstack([q, top])
    if (q[:, 0] <= 0.3).any():
        raise OutlineError(_closing_text(outer, t, where))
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
        inner = _inner(outer, t, H, p.get("outline_from") or "the side photo")
        i = _resample(inner, 12)[::-1]                                  # rim down to the floor
        wp = wp.lineTo(*i[0]).spline(i[1:], includeCurrent=True).lineTo(0, i[-1][1])
    else:
        wp = wp.lineTo(0, H)
    body = wp.close().revolve(360, (0, 0, 0), (0, 1, 0))
    if p["hollow"] and inner is not None:
        recess = _foot_recess(outer, t, float(inner[:, 1].min()))
        if recess is not None:
            r = _resample(recess, 8)
            cut = cq.Workplane("XZ").moveTo(0, -1).lineTo(r[0][0], -1).lineTo(*r[0]).spline(r[1:], includeCurrent=True) \
                .lineTo(0, r[-1][1]).close().revolve(360, (0, 0, 0), (0, 1, 0))
            body = body.cut(cut)
    return body, inner


def _foot_recess(outer: np.ndarray, t: float, floor: float) -> np.ndarray | None:
    """2 Jan 2027 (footed cup): a foot below the inside floor was solid, a thick lump (sink marks, a heavy part, and a
    mould with 8 slides where a real cup needs 2). Like a real footed cup, the foot is now hollow from below: the same wall
    t all round, the underside of the floor t below the inside floor. None when there is no foot."""
    top = floor - t
    if top < 2 * t:
        return None
    d = np.gradient(outer, axis=0)
    d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-12)[:, None]
    q = outer + t * np.column_stack([-d[:, 1], d[:, 0]])
    q = q[(q[:, 1] >= 0) & (q[:, 1] <= top)]
    if len(q) < 4 or (q[:, 0] <= max(t, 1.0)).any():
        return None
    q = np.vstack([[q[0, 0], 0.0], q[q[:, 1] > 0], [q[-1, 0], top]])
    return q


def _handle_solid(p: dict, inner: np.ndarray | None):
    """Rule 4: one round bar swept along one smooth arc; its ends go into the wall (to the middle of it, and further in);
    whatever would be inside the cup is cut off before the union."""
    import cadquery as cq
    hd = p["handle"]
    R, H, t = p["diameter"] / 2, p["height"], p["wall"]
    outer = _dense_outer(p)
    r_at = lambda z: float(np.interp(z, outer[:, 1], outer[:, 0]))
    bar = max(hd["bar"] * R, 1.0)
    if hd.get("path"):
        try:
            return _handle_from_path(p, hd, outer, inner, bar)
        except Exception:                                   # the traced line cannot be built: the arc through its ends
            hd = {k: v for k, v in hd.items() if k != "path"}
    z1, z2 = hd["z_top"] * H, hd["z_bottom"] * H
    if inner is not None:
        # Gap found on 2 Jan 2027 (his cup, Rev.01): the handle's lower end went in below the inside floor, so cutting it
        # at the inside left a 0.5 mm² sliver of the inside face and "No tiny faces" stopped OK to Parts. The lower end
        # now joins the wall above the floor, with the bar and a wall between.
        floor = float(inner[:, 1].min())
        z2 = min(max(z2, floor + bar / 2 + t), z1 - 2 * bar)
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


def _handle_from_path(p: dict, hd: dict, outer: np.ndarray, inner: np.ndarray | None, bar: float):
    """The handle along its middle line read from the photo (one smooth curve), an oval section (thickness from the side
    photo, width from the top photo); both ends go into the wall, nothing of it inside the cup."""
    import cadquery as cq
    R, H, t = p["diameter"] / 2, p["height"], p["wall"]
    sign = 1 if hd["side"] == "right" else -1
    r_at = lambda z: float(np.interp(z, outer[:, 1], outer[:, 0]))
    depth = max(hd.get("depth", hd["bar"]) * R, 1.0)
    pts = [(max(q[0] * R, 0.0), min(max(q[1] * H, 0.0), H)) for q in hd["path"]]
    lo = float(inner[:, 1].min()) + bar / 2 + t if inner is not None else bar / 2
    hi = H - bar / 2
    pts = [(r, min(max(z, lo), hi)) for r, z in pts]
    # out of the body: a point of the path inside the wall is moved to the outside of the wall
    pts = [(max(r, r_at(z) + bar / 2), z) for r, z in pts]
    into = t / 2 + bar / 2
    (r0, z0), (r1, z1) = pts[0], pts[-1]
    ends = [(r_at(z0) - into, z0)] + pts + [(r_at(z1) - into, z1)]
    clean = [ends[0]]
    for q in ends[1:]:
        if math.hypot(q[0] - clean[-1][0], q[1] - clean[-1][1]) > 0.5 * bar:
            clean.append(q)
    if len(clean) < 3:
        raise Image3DError("The handle read from the photo is too short to build.")
    xyz = [cq.Vector(sign * r, 0, z) for r, z in clean]
    path = cq.Workplane("XZ").spline([(sign * r, z) for r, z in clean], includeCurrent=False)
    edge = path.val()
    tan = edge.tangentAt(0)
    prof = cq.Workplane(cq.Plane(origin=edge.startPoint(), xDir=cq.Vector(0, 1, 0), normal=tan)).ellipse(depth / 2, bar / 2)
    tube = prof.sweep(path)
    del xyz
    if not tube.val().isValid() or tube.val().Volume() <= 0:
        raise Image3DError("The handle read from the photo could not be built as one clean solid.")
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
    if o.get("circle"):                                   # a round outline: one circle, not short lines
        ccx, ccy, cr = o["circle"]
        wp = cq.Workplane("XY").center(ccx * sx, ccy * sy).circle(cr * (sx + sy) / 2).extrude(H)
    else:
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
        if o.get("circle") and len(geoms) == 1:
            ccx, ccy, cr = o["circle"]
            return wp.cut(cq.Workplane("XY").workplane(offset=t).center(ccx * sx, ccy * sy)
                          .circle(cr * (sx + sy) / 2 - t).extrude(H)).val().clean()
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


DEFAULT_SIZE_MM = 100.0            # the longest size when none is typed (the photo gives the shape, not the scale)


def _default_wall(size: float) -> float:
    return round(min(4.0, max(1.0, size * 0.03)), 1)


def first_params(inputs: dict, reading: dict) -> tuple[dict, list[str]]:
    """Model parameters from the photos plus whatever sizes he typed. A size he typed is used as it is; a size he did not
    type comes from the photo ratio; with no size at all the longest size is DEFAULT_SIZE_MM and the 3D is marked
    "scale not known" until he types one size."""
    notes = []
    L, H, T = inputs["length"], inputs["height"], inputs["thickness"]
    p = {"shape": reading["shape"], "density": inputs["density"], "scale_known": bool(L or H)}
    if p["shape"] == "round":
        ratio = reading["photo_h_over_d"]                           # height / diameter in the side photo
        if L and H:
            if abs(ratio - H / L) / (H / L) > 0.15:
                notes.append(f"Height ÷ diameter is {H / L:.2f} in your sizes but {ratio:.2f} in side photo "
                             f"{reading['side_photo']}. Please check the sizes or take the side photo straight from the side.")
        elif L:
            H = round(L * ratio, 2)
            notes.append(f"Height not given: {H:g} mm from the side photo's ratio to your diameter.")
        elif H:
            L = round(H / ratio, 2)
            notes.append(f"Diameter not given: {L:g} mm from the side photo's ratio to your height.")
        else:
            L = DEFAULT_SIZE_MM if ratio <= 1 else round(DEFAULT_SIZE_MM / ratio, 2)
            H = round(L * ratio, 2)
            notes.append(f"No size given, so the scale is not known: the 3D is drawn {L:g} mm across and {H:g} mm high in the "
                         "photo's proportions. Type one real size (Not OK → size comparison) and the whole 3D takes that scale.")
        p |= {"diameter": L, "height": round(float(H), 2), "profile": reading["profile"], "base_diameter": None, "handle": reading.get("handle"),
              "outline_from": f"photo {reading['side_photo']}"}
        size = L
    else:
        o = reading["outline"]
        side = reading.get("side_h_over_l")
        if not L:
            L = DEFAULT_SIZE_MM
            if H and side:
                L = round(H / side, 2)
            notes.append(f"Length not given: {L:g} mm" + (" from the side photo's ratio to your height." if H and side else
                                                          ", so the scale is not known. Type one real size to set it."))
        if not H:
            H = round(L * side, 2) if side else round(L * 0.1, 2)
            notes.append(f"Height not given: {H:g} mm " + ("from the side photo." if side else "assumed (10 % of the length)."))
        p |= {"length": L, "width": round(L * o["width_ratio"], 2), "height": round(float(H), 2), "outline": o}
        size = min(L, p["width"])
    if not T:
        T = _default_wall(size)
        notes.append(f"Thickness not given: {T:g} mm assumed (3 % of the size). Type the real one to improve the 3D.")
    p["wall"] = T
    body = inputs["body"]
    if body == "auto" and inputs["weight"] and inputs["density"]:
        solid = _weight_g(p | {"hollow": False, "handle": None})
        hollow_ok = T < min(p["height"], p.get("diameter") or p.get("width")) / 2
        p["hollow"] = bool(inputs["weight"] < solid * 0.8 and hollow_ok)
        notes.append(f"A solid part would weigh {solid:,.1f} g; your part weighs {inputs['weight']:,.1f} g, so it is made "
                     + ("HOLLOW (open top, wall = thickness)." if p["hollow"] else "SOLID.") + " Change Body if this is wrong.")
    elif body == "auto":
        p["hollow"] = p["shape"] == "round"
        notes.append("No weight and material given, so the body is taken as " + ("HOLLOW with an open top (cup, bowl, bottle)."
                     if p["hollow"] else "SOLID.") + " Change Body if this is wrong.")
    else:
        p["hollow"] = body == "hollow"
    return p, notes


# ---------------------------------------------------------------- the dimensions that make the 3D

def dims(p: dict, actual_weight: float | None = None) -> list[dict]:
    """The 5 sizes he can correct, always all 5 (his rule, 2 Jan 2027), with their ISO 2768-m tolerance.
    Round: D1 rim diameter, D2 foot diameter, D3 height, D4 wall, W weight. Flat: length, width, height, wall, weight.
    A solid part shows the wall as "—": typing a wall makes it hollow with that wall."""
    if p["shape"] == "round":
        base = float(_dense_outer(p)[0, 0]) * 2
        rows = [("diameter", "Rim / outside diameter", p["diameter"]), ("base_diameter", "Foot diameter", round(base, 2)),
                ("height", "Height", p["height"])]
    else:
        rows = [("length", "Length", p["length"]), ("width", "Width", p["width"]),
                ("height", "Height" if p["hollow"] else "Height / plate thickness", p["height"])]
    rows.append(("wall", "Wall thickness" if p["hollow"] else "Wall thickness (solid now)", p["wall"] if p["hollow"] else None))
    out = []
    for i, (key, label, val) in enumerate(rows, 1):
        if val is None:
            out.append({"no": f"D{i}", "key": key, "label": label, "value": None, "tol": None, "min": None, "max": None})
            continue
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
    if ds.get("wall", {}).get("value") is not None:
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
        if d["key"] == "weight" or d["value"] is None:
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
    lines = [("Material", job["inputs"]["material"] or "not given"),
             ("Density", f"{m['density']:g} g/cm³" if m["density"] else "—"),
             ("Volume", f"{m['volume_cm3']:,.2f} cm³"),
             ("Software weight", f"{m['weight_g']:,.2f} g" if m["weight_g"] is not None else "— (choose the material)"),
             ("Scale", "from your sizes" if rev["params"].get("scale_known", True) else "NOT KNOWN: no size given"),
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
    if ds.get("wall", {}).get("value") is not None:
        msp.add_text(f"{ds['wall']['no']} wall thickness {ds['wall']['value']:g} ±{ds['wall']['tol']:g}",
                     dxfattribs={"layer": "TEXT", "height": 3}).set_placement((0, -20))
    msp.add_text(f"From photos, {rev['rev']}. General tolerances ISO 2768-{TOL_CLASS}. STEP is master.",
                 dxfattribs={"layer": "TEXT", "height": 3}).set_placement((0, -26))
    doc.saveas(path)


def _check(weight_g: float | None, actual: float | None) -> dict:
    """His formula: % = (software - actual) / actual x 100; within the master-data limit (start +/- 2 %) is OK."""
    tol = setting("image3d_weight_tol_pct")
    if weight_g is None:
        return {"actual_g": actual, "software_g": None, "diff_g": None, "diff_pct": None, "ok": None, "tol_pct": tol,
                "text": "No weight check yet: choose the material" + ("" if actual else " and type the actual weight")}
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
    weight = vol * params["density"] if params.get("density") else None
    rev = {"rev": rev_name, "n": n, "created": datetime.now().isoformat(timespec="seconds"), "note": note, "changes": changes,
           "params": params, "metrics": {"density": params["density"], "volume_cm3": round(vol, 3),
                                         "weight_g": round(weight, 2) if weight is not None else None,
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
    # his rule (2 Jan 2027): "app should give 3D ... if i have additional information - i will fill it to improve. but 3D
    # should be make without this information." Every size, the weight and the material are optional.
    inputs = {"length": _num(form.get("length"), "Length (mm)", blank_ok=True),
              "height": _num(form.get("height"), "Height (mm)", blank_ok=True),
              "thickness": _num(form.get("thickness"), "Thickness (mm)", blank_ok=True),
              "weight": _num(form.get("weight"), "Weight (g)", blank_ok=True),
              "material": (form.get("material") or "").strip(), "shape": form.get("shape") or "auto",
              "body": form.get("body") or "auto", "name": (form.get("name") or "").strip()[:80]}
    if inputs["shape"] not in SHAPES or inputs["body"] not in BODIES:
        raise Image3DError("Shape or body choice is not known.")
    inputs["density"] = _density(inputs["material"]) if inputs["material"] else None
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
        try:
            make_revision(job, params, "First 3D from the photos and your sizes", [])
        except OutlineError as exc:
            # his rule: the app gives a 3D. It is made solid and says why, so he can correct the outline and make Rev.01.
            reading["notes"].append(f"{exc} The 3D is made SOLID for now.")
            make_revision(job, params | {"hollow": False}, "First 3D from the photos (solid: see the note on the outline)", [])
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


MAIN_SIZES = {"round": ("diameter", "base_diameter", "height"), "flat": ("length", "width", "height")}


def new_revision(jid: str, values: dict, note: str = "") -> dict:
    """values: {dimension key: his actual value or blank, "material": a Master data material or blank}. Blank = keep the
    2D value. While no size was ever typed (scale not known), the first size he types sets the scale of the whole 3D;
    after that only what he types changes."""
    job = load(jid)
    if job.get("moved"):
        raise Image3DError(f"This part is already in Parts as {job['moved']['part_code']}.")
    last = job["revs"][-1]
    p = dict(last["params"])
    old = {d["key"]: d for d in last["dims"]}
    changes = []
    values = dict(values or {})
    material = (values.pop("material", "") or "").strip()
    if material and material != job["inputs"].get("material"):
        density = _density(material)
        changes.append({"no": "M", "label": "Material", "from": None, "to": None,
                        "text": f"{job['inputs'].get('material') or 'not given'} → {material} ({density:g} g/cm³)"})
        job["inputs"]["material"], job["inputs"]["density"], p["density"] = material, density, density
    for key, raw in values.items():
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
            if key == "wall" and not p["hollow"]:          # a wall typed on a solid part: he says it is hollow
                p["hollow"] = True
                changes[-1]["why"] = "the part is now hollow with this wall"
    if not changes:
        raise Image3DError("Nothing was changed: type at least one actual value that differs from the model.")
    if not p.get("scale_known", True):
        typed = [c for c in changes if any(old.get(k, {}).get("no") == c["no"] for k in MAIN_SIZES[p["shape"]])]
        if typed:
            key = next(k for k in MAIN_SIZES[p["shape"]] if old.get(k, {}).get("no") == typed[0]["no"])
            f = typed[0]["to"] / typed[0]["from"]
            for k in MAIN_SIZES[p["shape"]]:
                if k != key and not any(old[k]["no"] == c["no"] for c in changes):
                    new = round(old[k]["value"] * f, 2)
                    changes.append({"no": old[k]["no"], "label": old[k]["label"], "from": old[k]["value"], "to": new,
                                    "why": f"scale set by your {old[key]['label'].lower()}"})
                    p[k] = new
            p["scale_known"] = True
    # his rule: never change a size, the density or the weight by the software only to reach the limit; only his values
    for c in changes:
        c["diff"] = None if c["from"] is None else round(c["to"] - c["from"], 3)
    make_revision(job, p, note or "Your sizes: " + ", ".join(
        c.get("text") or f"{c['no']} {c['label']} " + (f"{c['from']:g} → " if c["from"] is not None else "") + f"{c['to']:g}"
        for c in changes), changes)
    return _save(job)


# ---------------------------------------------------------------- check and correct the outline (2 Jan 2027)

ROLES = {"side": "side view", "top": "top or bottom view", "none": "not used"}


def _pt(v, w: int, h: int) -> tuple[float, float]:
    try:
        x, y = float(v[0]), float(v[1])
    except (TypeError, ValueError, IndexError):
        raise Image3DError("A clicked point is not understood.") from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise Image3DError("A clicked point is outside the photo.")
    return x * w, y * h


def profile_from_points(points: list, other, handle: list | None, w: int, h: int) -> dict:
    """His clicks on a side photo -> the same outline data the photo code makes: profile [z, r] (0..1), height / diameter
    and the handle. points: one side of the outline, foot to rim (any order); other: one click on the other side at the
    widest place; handle: 3 clicks (top joint, outermost point, bottom joint). Coordinates 0..1 of the photo."""
    pts = sorted((_pt(v, w, h) for v in points or []), key=lambda q: q[1])
    if len(pts) < 5:
        raise Image3DError("Please click at least 5 points along one side of the outline, from the foot to the rim.")
    if other is None:
        raise Image3DError("Please click once on the other side of the part, at its widest place.")
    ox, oy = _pt(other, w, h)
    near = min(pts, key=lambda q: abs(q[1] - oy))
    axis = (near[0] + ox) / 2
    ys = np.array([q[1] for q in pts])
    rs = np.array([max(abs(q[0] - axis), 0.0) for q in pts])
    if rs.max() <= 0 or ys.max() - ys.min() <= 0:
        raise Image3DError("The clicked points do not make an outline: click down one side, then once on the other side.")
    y0, y1, R = ys.min(), ys.max(), rs.max()
    z = (y1 - ys) / (y1 - y0)                                         # 0 at the foot, 1 at the rim
    order = np.argsort(z)
    zs = np.linspace(0, 1, 36)
    r = np.clip(np.interp(zs, z[order], rs[order]) / R, 0.02, 1.0)
    out = {"profile": [[round(float(a), 4), round(float(b), 4)] for a, b in zip(zs, r)],
           "photo_h_over_d": round((y1 - y0) / (2 * R), 4), "handle": None}
    if handle:
        # 2 Jan 2027: his clicks along the handle (3 to 12, top joint first) are the handle's middle line, as the photo
        # reading makes it, so an ear or D handle is built as he sees it, not as a circle arc
        if not 3 <= len(handle) <= 12:
            raise Image3DError("For the handle, click 3 to 12 points along its middle, from the top joint to the bottom joint.")
        hp = [_pt(v, w, h) for v in handle]
        hs = np.sign(np.mean([x for x, _ in hp]) - axis) or 1.0
        path = [[round(float(abs(x - axis) / R), 4), round(float(np.clip((y1 - y) / (y1 - y0), 0.0, 1.0)), 4)] for x, y in hp]
        if path[0][1] < path[-1][1]:
            path = path[::-1]
        zz = [q[1] for q in path]
        out["handle"] = {"side": "right" if hs > 0 else "left", "path": path, "bar": 0.12, "from": "your clicks",
                         "z_top": round(max(zz), 4), "z_bottom": round(min(zz), 4),
                         "reach": round(max(q[0] for q in path), 4)}
    return out


def _change_shape(job: dict, folder: Path, shape: str) -> dict:
    """Gap found on 2 Jan 2027: his cup was made with Shape = Flat / box and came out a straight tube. He can change the
    shape here: all photos are read again for the new shape; his typed sizes, weight and material stay; next Rev."""
    if shape not in ("round", "flat"):
        raise Image3DError("Shape choice is not known.")
    n = len(job["reading"]["photos"])
    contents = [(folder / f"photo{i}.png").read_bytes() for i in range(1, n + 1)]
    old = job["inputs"]["shape"] if job["inputs"]["shape"] != "auto" else job["reading"]["shape"]
    inputs = dict(job["inputs"]) | {"shape": shape}
    reading, _ = read_photos(contents, shape)
    params, notes = first_params(inputs, reading)
    reading["notes"] += notes
    job["inputs"], job["reading"] = inputs, reading
    change = {"no": "S", "label": "Shape", "from": None, "to": None, "diff": None,
              "text": f"shape changed by you: {SHAPES[old].split(' (')[0]} → {SHAPES[shape].split(' (')[0]}"}
    try:
        make_revision(job, params, f"Shape changed by you to {SHAPES[shape].split(' (')[0]}", [change])
    except OutlineError as exc:
        reading["notes"].append(f"{exc} The 3D is made SOLID for now.")
        make_revision(job, params | {"hollow": False}, f"Shape changed by you (solid: see the note on the outline)", [change])
    return _save(job)


def correct_outline(jid: str, data: dict) -> dict:
    """He checks the outline the app read and corrects it: which photo is the side (or top) view, and for a round part
    optionally his own clicks on the side outline (and 3 on the handle). Makes the next Rev with the same sizes."""
    job = load(jid)
    if job.get("moved"):
        raise Image3DError(f"This part is already in Parts as {job['moved']['part_code']}.")
    folder = _job_dir(jid)
    last = job["revs"][-1]
    p = dict(last["params"])
    reading = job["reading"]
    n_photos = len(reading["photos"])
    new_shape = data.get("shape") or ""
    if new_shape and new_shape != p["shape"]:
        return _change_shape(job, folder, new_shape)
    roles = {str(k): v for k, v in (data.get("roles") or {}).items()}
    for k, v in roles.items():
        if v not in ROLES or not k.isdigit() or not 1 <= int(k) <= n_photos:
            raise Image3DError("A photo role is not understood.")
    try:
        chosen = int(data.get("photo") or 0)
    except (TypeError, ValueError):
        raise Image3DError("Please choose a photo.") from None
    if not chosen:
        want = "side" if p["shape"] == "round" else "top"
        chosen = next((int(k) for k, v in roles.items() if v == want), 0)
    if not 1 <= chosen <= n_photos:
        raise Image3DError("Please choose the side photo (round part) or the top photo (flat part) in the outline check.")
    im = Image.open(folder / f"photo{chosen}.png").convert("RGB")
    w, h = im.size
    if p["shape"] == "round":
        if data.get("points"):
            got = profile_from_points(data["points"], data.get("other"), data.get("handle"), w, h)
            how = f"your {len(data['points'])} points on photo {chosen}"
            if not data.get("handle") and not data.get("no_handle"):
                got["handle"] = p.get("handle")
            elif got.get("handle") and p.get("handle"):        # his clicks give the line; the photo keeps the thickness
                for k in ("bar", "depth"):
                    if k in p["handle"] and p["handle"].get("from") == "photo":
                        got["handle"][k] = p["handle"][k]
        else:
            ph = read_photo((folder / f"photo{chosen}.png").read_bytes())
            got = {"profile": _profile(ph["half"]), "handle": None if data.get("no_handle") else _handle(ph)}
            hb = np.nonzero(ph["half"] >= 0.15 * ph["half"].max())[0]
            got["photo_h_over_d"] = round(((hb.max() - hb.min() + 1) if len(hb) >= 4 else ph["h_px"]) /
                                          max(2 * float(ph["half"].max()), 1), 4)
            how = f"photo {chosen} as the side view"
        p["profile"], p["handle"] = got["profile"], got["handle"]
        p["outline_from"] = f"photo {chosen}"
        typed_d, typed_h = job["inputs"].get("length"), job["inputs"].get("height")
        if not typed_h:                                  # a height he never typed follows the new outline
            p["height"] = round(p["diameter"] * got["photo_h_over_d"], 2)
        elif not typed_d:
            p["diameter"] = round(p["height"] / got["photo_h_over_d"], 2)
        p["base_diameter"] = None
        reading["side_photo"], reading["profile"], reading["photo_h_over_d"] = chosen, got["profile"], got["photo_h_over_d"]
        reading["handle"] = got["handle"]
    else:
        ph = read_photo((folder / f"photo{chosen}.png").read_bytes())
        p["outline"] = _outline(ph["mask"])
        p["width"] = round(p["length"] * p["outline"]["width_ratio"], 2)
        reading["top_photo"], reading["outline"] = chosen, p["outline"]
        how = f"photo {chosen} as the top view"
    for ph in reading["photos"]:
        if str(ph["no"]) in roles:
            ph["role"] = ROLES[roles[str(ph["no"])]]
    change = {"no": "O", "label": "Outline", "from": None, "to": None, "diff": None, "text": f"outline from {how}"}
    try:
        make_revision(job, p, f"Outline corrected by you: {how}", [change])
    except OutlineError as exc:
        raise Image3DError(str(exc)) from None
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


# ---------------------------------------------------------------- pictures for each size row (2 Jan 2027, his ask)
# Each row of the size comparison shows: his photo with that size marked, the 3D with the same size marked, the 2D size.

MARK = (224, 123, 31)          # orange line (no red in his app)
LABEL_BG, LABEL_FG = (55, 65, 81), (255, 255, 255)
DIM_KEYS = ("diameter", "base_diameter", "height", "wall", "length", "width", "weight")


def _font(size: int):
    from PIL import ImageFont
    for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _label(d, xy, text: str, size: int = 15) -> None:
    f = _font(size)
    x, y = xy
    box = d.textbbox((0, 0), text, font=f)
    w, h = box[2] - box[0], box[3] - box[1]
    d.rectangle([x - w / 2 - 5, y - h / 2 - 4, x + w / 2 + 5, y + h / 2 + 5], fill=LABEL_BG)
    d.text((x - w / 2 - box[0], y - h / 2 - box[1]), text, fill=LABEL_FG, font=f)


def _arrow_line(d, a, b, width: int = 3) -> None:
    d.line([a, b], fill=MARK, width=width)
    for p, q in ((a, b), (b, a)):
        ang = math.atan2(q[1] - p[1], q[0] - p[0])
        s = 9
        d.polygon([p, (p[0] + s * math.cos(ang + 0.45), p[1] + s * math.sin(ang + 0.45)),
                   (p[0] + s * math.cos(ang - 0.45), p[1] + s * math.sin(ang - 0.45))], fill=MARK)


def _mark(d, key: str, no: str, box: dict, wall_at=None) -> None:
    """Draw the size on a picture. box: left, right, top, bottom of the part; rim / foot: (x0, x1, y) of those rows;
    side: which side to keep free (the side away from a handle)."""
    L, R, T, B = box["left"], box["right"], box["top"], box["bottom"]
    if key in ("diameter", "length"):
        x0, x1, y = box.get("rim", (L, R, T))
        y = y - 16
        d.line([(x0, y + 4), (x0, y + 16)], fill=MARK, width=2)
        d.line([(x1, y + 4), (x1, y + 16)], fill=MARK, width=2)
        _arrow_line(d, (x0, y), (x1, y))
        _label(d, ((x0 + x1) / 2, y - 14), no)
    elif key == "base_diameter":
        x0, x1, y = box.get("foot", (L, R, B))
        y = y + 16
        d.line([(x0, y - 16), (x0, y - 4)], fill=MARK, width=2)
        d.line([(x1, y - 16), (x1, y - 4)], fill=MARK, width=2)
        _arrow_line(d, (x0, y), (x1, y))
        _label(d, ((x0 + x1) / 2, y + 16), no)
    elif key == "width":
        x = L - 18
        _arrow_line(d, (x, T), (x, B))
        _label(d, (x - 4, (T + B) / 2), no)
    elif key == "height":
        x = (L - 18) if box.get("free") == "left" else (R + 18)
        d.line([(x - 12, T), (x + 12, T)], fill=MARK, width=2)
        d.line([(x - 12, B), (x + 12, B)], fill=MARK, width=2)
        _arrow_line(d, (x, T), (x, B))
        _label(d, (x, (T + B) / 2), no)
    elif key == "wall":
        cx, cy = wall_at or (L, T)
        r = 16
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=MARK, width=3)
        _label(d, (cx + r + 22, cy - r - 8), f"{no} wall")
    elif key == "weight":
        _label(d, ((L + R) / 2, (T + B) / 2), f"{no}: weigh the real part", 14)


def _photo_box(im: Image.Image, shape: str) -> dict:
    """Where the part is in the photo: its box, the rim row and the foot row (round: body only, no handle)."""
    from scipy import ndimage
    m = silhouette(im)
    body = m
    if shape == "round":
        r = max(2, int(0.06 * min(m.shape)))
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        opened = ndimage.binary_opening(m, structure=(yy ** 2 + xx ** 2) <= r * r)
        lab, n = ndimage.label(opened)
        if n:
            main = lab == (int(np.argmax(ndimage.sum(opened, lab, range(1, n + 1)))) + 1)
            mx = np.nonzero(main.any(0))[0]
            keep = np.zeros_like(m)
            keep[:, mx.min():mx.max() + 1] = True
            body = m & keep                                # the foot and stem stay, the handle beside the body goes
    ys, xs = np.nonzero(body)
    T, B, L, R = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
    h = B - T + 1

    def row(y):
        c = np.nonzero(body[y])[0]
        return (int(c.min()), int(c.max()), y) if len(c) else (L, R, y)
    def widest(y0, y1):
        ys_ = range(max(T, y0), min(B, y1) + 1)
        return max((row(y) for y in ys_), key=lambda q: q[1] - q[0])
    box = {"left": L, "right": R, "top": T, "bottom": B, "rim": widest(T, T + h // 10), "foot": widest(B - h // 25, B)}
    hx = np.nonzero(m & ~body)[1]                               # the handle (what the body does not hold)
    box["free"] = "left" if len(hx) and hx.mean() > (L + R) / 2 else "right"
    return box


def _photo_for(job: dict, key: str) -> int:
    r = job["reading"]
    if r["shape"] == "round":
        return r.get("side_photo") or 1
    top = r.get("top_photo") or 1
    if key == "height":
        return next((ph["no"] for ph in r["photos"] if ph["no"] != top and "not used" not in ph["role"]), top)
    return top


def _dim_photo_png(job: dict, folder: Path, key: str, no: str) -> bytes:
    from PIL import ImageDraw
    i = _photo_for(job, key)
    im = Image.open(folder / f"photo{i}.png").convert("RGB")
    im.thumbnail((480, 480))
    box = _photo_box(im, job["reading"]["shape"])
    pad = 46
    canvas = Image.new("RGB", (im.width + 2 * pad, im.height + 2 * pad), (243, 244, 246))
    canvas.paste(im, (pad, pad))
    box = {k: (tuple(v[j] + pad for j in range(3)) if isinstance(v, tuple) else v + pad if isinstance(v, int) else v)
           for k, v in box.items()}
    d = ImageDraw.Draw(canvas)
    wall_at = (box["rim"][0] + 3, box["rim"][2] + 3) if job["reading"]["shape"] == "round" else (box["left"], (box["top"] + box["bottom"]) / 2)
    _mark(d, key, no, box, wall_at)
    _label(d, (pad + 40, 18), f"Photo {i}", 13)
    return _png_bytes(canvas)


def _png_bytes(im: Image.Image) -> bytes:
    import io
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return b.getvalue()


def _arc3(a, m, b, n: int = 40) -> list[tuple[float, float]]:
    """Points along the circle arc through a, m, b (straight line if they are in a row)."""
    (ax, ay), (mx, my), (bx, by) = a, m, b
    dd = 2 * (ax * (my - by) + mx * (by - ay) + bx * (ay - my))
    if abs(dd) < 1e-9:
        return [a, m, b]
    ux = ((ax * ax + ay * ay) * (my - by) + (mx * mx + my * my) * (by - ay) + (bx * bx + by * by) * (ay - my)) / dd
    uy = ((ax * ax + ay * ay) * (bx - mx) + (mx * mx + my * my) * (ax - bx) + (bx * bx + by * by) * (mx - ax)) / dd
    r = math.hypot(ax - ux, ay - uy)
    t0, tm, t1 = (math.atan2(y - uy, x - ux) for x, y in (a, m, b))

    def between(t, s, e):                                   # is t on the way from s to e counter-clockwise
        return (t - s) % (2 * math.pi) <= (e - s) % (2 * math.pi)
    if not between(tm, t0, t1):
        t0, t1 = t1, t0
        rev = True
    else:
        rev = False
    span = (t1 - t0) % (2 * math.pi)
    pts = [(ux + r * math.cos(t0 + span * k / n), uy + r * math.sin(t0 + span * k / n)) for k in range(n + 1)]
    return pts[::-1] if rev else pts


def _model_round_png(p: dict, key: str, no: str) -> bytes:
    """The revolved 3D seen from the front and a little above, shaded like a turned part, with the size marked."""
    from PIL import ImageDraw
    outer = _dense_outer(p)                                  # (r, z) mm
    R, H = float(outer[:, 0].max()), p["height"]
    hd = p.get("handle")
    reach = (hd["reach"] * p["diameter"] / 2) if hd else R
    W_mm = R + max(R, reach) + 4
    size_w, size_h = 480, 400
    sc = min((size_w - 150) / W_mm, (size_h - 130) / (H + 0.3 * R))
    side = 1 if (hd and hd["side"] == "right") else -1
    cx = size_w / 2 - side * (max(R, reach) - R) * sc / 2
    base_y = size_h - 60
    im = Image.new("RGB", (size_w, size_h), (243, 244, 246))
    a = np.asarray(im).astype(float).copy()
    yy, xx = np.mgrid[0:size_h, 0:size_w]
    z = (base_y - yy) / sc
    r_at = np.interp(z, outer[:, 1], outer[:, 0], left=-1, right=-1)
    x = (xx - cx) / sc
    inside = (np.abs(x) <= r_at) & (z >= 0) & (z <= H)
    nx = np.clip(x / np.maximum(r_at, 1e-6), -1, 1)
    shade = 0.35 + 0.65 * np.clip(np.sqrt(1 - nx ** 2) * 0.8 + 0.3 * (-nx), 0, 1)   # light from the upper left
    body = np.array([176, 190, 206])
    a[inside] = (body * shade[inside, None]).clip(0, 255)
    im = Image.fromarray(a.astype("uint8"))
    d = ImageDraw.Draw(im)
    rt = float(outer[-1, 0]) * sc
    ty = base_y - H * sc
    eh = rt * 0.28
    d.ellipse([cx - rt, ty - eh, cx + rt, ty + eh], fill=(150, 163, 180), outline=(55, 65, 81), width=2)
    if p["hollow"]:
        ri = max(rt - p["wall"] * sc, 2)
        d.ellipse([cx - ri, ty - eh * ri / rt, cx + ri, ty + eh * ri / rt], fill=(92, 104, 122))
    if hd:
        z1, z2 = hd["z_top"] * H, hd["z_bottom"] * H
        if hd.get("path"):
            z1, z2 = hd["path"][0][1] * H, hd["path"][-1][1] * H
        r1 = float(np.interp(z1, outer[:, 1], outer[:, 0]))
        r2 = float(np.interp(z2, outer[:, 1], outer[:, 0]))
        zm = (z1 + z2) / 2
        rm = max(reach - hd["bar"] * p["diameter"] / 4, float(np.interp(zm, outer[:, 1], outer[:, 0])) + 2)
        pts = _arc3((side * r1, z1), (side * rm, zm), (side * r2, z2))
        if hd.get("path"):                                 # the handle's own line, as the 3D is built
            Rh = p["diameter"] / 2
            pts = [(side * (r1 - 1), z1)] + [(side * q[0] * Rh, q[1] * H) for q in hd["path"]] + [(side * (r2 - 1), z2)]
        bar = max(hd["bar"] * p["diameter"] / 2 * sc, 4)
        d.line([(cx + u * sc, base_y - v * sc) for u, v in pts], fill=(150, 163, 180), width=int(bar), joint="curve")
    # outline of the body
    left = [(cx - r * sc, base_y - zz * sc) for r, zz in outer]
    right = [(cx + r * sc, base_y - zz * sc) for r, zz in outer[::-1]]
    d.line(left, fill=(55, 65, 81), width=2)
    d.line(right, fill=(55, 65, 81), width=2)
    d.line([left[0], right[-1]], fill=(55, 65, 81), width=2)
    rb = float(outer[0, 0]) * sc
    box = {"left": cx - R * sc, "right": cx + R * sc, "top": ty - eh, "bottom": base_y,
           "rim": (cx - rt, cx + rt, ty - eh), "foot": (cx - rb, cx + rb, base_y), "free": "left" if side > 0 else "right"}
    _mark(d, key, no, box, (cx - rt + 3, ty))
    _label(d, (46, 18), "3D", 13)
    return _png_bytes(im)


def _model_flat_png(p: dict, key: str, no: str) -> bytes:
    """The extruded 3D in an iso view (outline from the top photo), with the size marked."""
    from PIL import ImageDraw
    Lm, Wm, Hm = p["length"], p["width"], p["height"]
    o = p["outline"]
    sx, sy = Lm, Wm / max(o["width_ratio"], 1e-6)            # same scaling as the solid
    pts = np.array(o["outer"], dtype=float)
    pts[:, 0] *= sx
    pts[:, 1] *= sy
    c30, s30 = math.cos(math.radians(30)), math.sin(math.radians(30))

    def iso(x, y, z):
        return ((x - y) * c30, (x + y) * s30 - z)
    allp = [iso(x, y, z) for x, y in pts for z in (0, Hm)]
    xs, ys = [q[0] for q in allp], [q[1] for q in allp]
    size_w, size_h = 480, 400
    sc = min((size_w - 140) / (max(xs) - min(xs) or 1), (size_h - 130) / (max(ys) - min(ys) or 1))
    ox, oy = size_w / 2 - (max(xs) + min(xs)) / 2 * sc, size_h / 2 - (max(ys) + min(ys)) / 2 * sc + 10
    P = lambda x, y, z: (ox + iso(x, y, z)[0] * sc, oy + iso(x, y, z)[1] * sc)
    im = Image.new("RGB", (size_w, size_h), (243, 244, 246))
    d = ImageDraw.Draw(im)
    edges = list(zip(pts[:-1], pts[1:]))
    edges.sort(key=lambda e: -(e[0][0] + e[0][1] + e[1][0] + e[1][1]))        # far faces first
    for (x0, y0), (x1, y1) in edges:
        nx, ny = (y1 - y0), -(x1 - x0)
        light = 0.55 + 0.35 * (1 if nx + ny > 0 else 0.4)
        col = tuple(int(c * light) for c in (176, 190, 206))
        d.polygon([P(x0, y0, 0), P(x1, y1, 0), P(x1, y1, Hm), P(x0, y0, Hm)], fill=col, outline=(55, 65, 81))
    d.polygon([P(x, y, Hm) for x, y in pts], fill=(196, 208, 222), outline=(55, 65, 81))
    for c in o.get("circles", []):
        cxm, cym, rr = c[0] * sx, c[1] * sy, c[2] * (sx + sy) / 2
        ring = [P(cxm + rr * math.cos(t), cym + rr * math.sin(t), Hm) for t in np.linspace(0, 2 * math.pi, 40)]
        d.polygon(ring, fill=(92, 104, 122))
    for hole in o.get("holes", []):
        d.polygon([P(x * sx, y * sy, Hm) for x, y in hole], fill=(92, 104, 122))
    if p["hollow"]:
        from shapely.geometry import Polygon
        inner = Polygon(pts[:-1]).buffer(-p["wall"], join_style=2)
        if not inner.is_empty and inner.geom_type == "Polygon":
            d.polygon([P(x, y, Hm) for x, y in inner.exterior.coords], fill=(92, 104, 122))
    x0s, x1s = float(pts[:, 0].min()), float(pts[:, 0].max())
    y0s, y1s = float(pts[:, 1].min()), float(pts[:, 1].max())
    if key == "length":
        a, b = P(x0s, y1s, 0), P(x1s, y1s, 0)
        a, b = (a[0], a[1] + 22), (b[0], b[1] + 22)
        _arrow_line(d, a, b)
        _label(d, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 16), no)
    elif key == "width":
        a, b = P(x1s, y0s, 0), P(x1s, y1s, 0)
        a, b = (a[0] + 22, a[1]), (b[0] + 22, b[1])
        _arrow_line(d, a, b)
        _label(d, ((a[0] + b[0]) / 2 + 20, (a[1] + b[1]) / 2), no)
    elif key == "height":
        a, b = P(x0s, y1s, 0), P(x0s, y1s, Hm)
        a, b = (a[0] - 18, a[1]), (b[0] - 18, b[1])
        _arrow_line(d, a, b)
        _label(d, (a[0] - 16, (a[1] + b[1]) / 2), no)
    else:
        L_, R_ = min(q[0] for q in map(lambda q: P(*q, Hm), pts)), max(q[0] for q in map(lambda q: P(*q, Hm), pts))
        box = {"left": L_, "right": R_, "top": 60, "bottom": size_h - 60}
        _mark(d, key, no, box, P(x0s, (y0s + y1s) / 2, Hm))
    _label(d, (46, 18), "3D", 13)
    return _png_bytes(im)


def dim_picture(jid: str, n: int, key: str, kind: str) -> Path:
    """PNG of one size row: kind 'photo' (his photo, size marked) or 'model' (the 3D, same size marked). Cached."""
    if kind not in ("photo", "model") or key not in DIM_KEYS:
        raise Image3DError("No such picture.")
    job = load(jid)
    if not 0 <= n < len(job["revs"]):
        raise Image3DError("No such revision.")
    rev = job["revs"][n]
    d = next((x for x in rev["dims"] if x["key"] == key), None)
    if d is None:
        raise Image3DError("No such size for this part.")
    folder = _job_dir(jid)
    path = folder / f"rev{n:02d}" / f"size_{key}_{kind}.png"
    if not path.exists():
        if kind == "photo":
            data = _dim_photo_png(job, folder, key, d["no"])
        elif rev["params"]["shape"] == "round":
            data = _model_round_png(rev["params"], key, d["no"])
        else:
            data = _model_flat_png(rev["params"], key, d["no"])
        path.write_bytes(data)
    return path
