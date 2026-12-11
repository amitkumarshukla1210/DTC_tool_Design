"""Fast fill check of a forging (roadmap stage 71b): will the preform fill the finisher die, and where can it fold?

    slices      the forging (room temperature, die position) cut into fill_slices slices along its longest side in plan
    needs       per slice: the forging + its share of the flash ring (what the finisher die has to be filled with)
    brings      per slice: the preform just before the finisher (the blocker when there is one, else the bust / upset billet,
                cold forming: the billet), scaled to the heated weight of the RM cost
    flow        a slice with surplus gives metal to slices that lack it, nearest first, up to flow_reach_mm along the part
    result      fill % per slice (≥ underfill_pct: ok, else under-fill risk), lap risk where the preform is more than
                lap_ratio × the forging section (metal folds over) inside the part (within flow_reach_mm of its ends the surplus leaves as
                flash); the forging coloured by fill, a PDF and a video
It is a volume-distribution check (the mass-distribution method of forging design), not a finite-element flow simulation;
every limit is a Design rule (part type forging, EXAMPLE).
"""

from __future__ import annotations

import io
import math

import cadquery as cq
import numpy as np

from . import forging_die, forging_draw

COLORS = {"ok": (0.25, 0.7, 0.35), "watch": (0.95, 0.75, 0.2), "underfill": (0.85, 0.2, 0.2), "lap": (0.25, 0.45, 0.9)}
LABEL = {"ok": "fills", "watch": "fills with little reserve", "underfill": "under-fill risk", "lap": "lap / fold risk"}


def _slab(bb, axis: int, u0: float, u1: float):
    big = 4 * max(bb.xlen, bb.ylen, bb.zlen) + 50
    if axis == 0:
        return cq.Solid.makeBox(u1 - u0, big, big, cq.Vector(u0, -big / 2, -big / 2))
    return cq.Solid.makeBox(big, u1 - u0, big, cq.Vector(-big / 2, u0, -big / 2))


def _vol(shape, slab) -> float:
    if shape is None:
        return 0.0
    try:
        return shape.intersect(slab).Volume() / 1000
    except Exception:
        return 0.0


def _build(part_id: int) -> dict:
    c = forging_die.context(part_id)
    R, rm = c["rules"], c["rm"]
    sts = forging_draw.stages(part_id, c)
    pre = next((s for s in reversed(sts) if s["key"] in ("blocker", "fuller", "bust")), sts[0])
    fin = next(s for s in sts if s["key"] == "finisher")
    solid = c["solid"]
    ring = forging_draw._flash_ring(c)
    bb = solid.BoundingBox() if ring is None else cq.Compound.makeCompound([solid, ring]).BoundingBox()
    axis = 0 if bb.xlen >= bb.ylen else 1
    lo, hi = (bb.xmin, bb.xmax) if axis == 0 else (bb.ymin, bb.ymax)
    n = max(4, int(R("fill_slices")))
    w = (hi - lo) / n
    # preform centred on the forging, lying along the same axis
    p = pre["solid"]
    if pre["key"] == "fuller" and axis == 1:          # the fullered bar lies along the forging's longest side
        p = p.rotate((0, 0, 0), (0, 0, 1), 90)
    pb = p.BoundingBox()
    p = p.translate(cq.Vector(-pb.center.x, -pb.center.y, -pb.center.z))
    p_total = p.Volume() / 1000
    dens = forging_draw._rmv(rm, "forged_g") / max(forging_draw._rmv(rm, "forging_cm3"), 1e-9)
    brings_total = pre["weight_g"] / dens
    k = brings_total / p_total if p_total else 1.0
    need, brings = [], []
    for i in range(n):
        u0, u1 = lo + i * w, lo + (i + 1) * w
        sl = _slab(bb, axis, u0, u1)
        need.append(_vol(solid, sl) + _vol(ring, sl))
        brings.append(_vol(p, sl) * k)
    # flow: surplus to the nearest slices lacking metal, within flow_reach_mm
    reach = max(0, int(math.floor(R("flow_reach_mm") / max(w, 1e-9))))
    have = list(brings)
    got = [min(have[i], need[i]) for i in range(n)]
    spare = [have[i] - got[i] for i in range(n)]
    for i in range(n):
        lack = need[i] - got[i]
        for dist in range(1, reach + 1):
            for j in (i - dist, i + dist):
                if lack <= 1e-9 or not 0 <= j < n:
                    continue
                take = min(spare[j], lack)
                spare[j] -= take
                got[i] += take
                lack -= take
    under, lap_r = R("underfill_pct"), R("lap_ratio")
    rows = []
    for i in range(n):
        fill = 100.0 * got[i] / need[i] if need[i] > 1e-9 else 100.0
        ratio = brings[i] / need[i] if need[i] > 1e-9 else 0.0
        inside = reach < i < n - 1 - reach              # near the ends the surplus leaves as flash: no fold there
        st = ("lap" if inside and need[i] > 1e-9 and ratio > lap_r else "underfill" if fill < under else
              "watch" if fill < 100 - 1e-6 or (spare[i] < 0.02 * need[i] and brings[i] < need[i]) else "ok")
        rows.append({"slice": i + 1, "from_mm": round(lo + i * w, 2), "to_mm": round(lo + (i + 1) * w, 2), "needs_cm3": round(need[i], 3),
                     "brings_cm3": round(brings[i], 3), "fill_pct": round(fill, 1), "preform_ratio": round(ratio, 2), "status": st})
    bad = [r for r in rows if r["status"] in ("underfill", "lap")]
    total_fill = 100.0 * sum(got) / max(sum(need), 1e-9)
    summary = (f"{len([r for r in rows if r['status'] == 'underfill'])} slice(s) with under-fill risk, "
               f"{len([r for r in rows if r['status'] == 'lap'])} with lap risk" if bad else "The preform fills every slice of the finisher")
    return {"part_id": part_id, "part_code": c["d"]["part_code"], "rev": c["rev"]["rev"], "axis": "XY"[axis], "slice_mm": round(w, 2),
            "preform": {"key": pre["key"], "name": pre["name"], "size": pre["size"], "weight_g": round(pre["weight_g"], 1)},
            "finisher": {"name": fin["name"], "weight_g": round(fin["weight_g"], 1)},
            "needs_cm3": round(sum(need), 2), "brings_cm3": round(sum(brings), 2), "fill_pct": round(total_fill, 1),
            "flash_share_pct": round(100 * (sum(brings) - sum(need)) / max(sum(need), 1e-9), 1), "rows": rows, "ok": not bad,
            "summary": summary, "rules": {k: R(k) for k in ("fill_slices", "flow_reach_mm", "underfill_pct", "lap_ratio")},
            "is_example": R.is_example, "lo": lo, "w": w, "_c": c, "_stages": sts}


def run(part_id: int) -> dict:
    from . import register
    return register._kept_file(part_id, ("forging_fill",), lambda: _build(part_id))


def public(res: dict) -> dict:
    return {k: v for k, v in res.items() if not k.startswith("_") and k not in ("lo", "w")}


def _face_colors(res: dict, tri: np.ndarray) -> np.ndarray:
    ax = 0 if res["axis"] == "X" else 1
    u = tri.mean(1)[:, ax]
    idx = np.clip(((u - res["lo"]) / res["w"]).astype(int), 0, len(res["rows"]) - 1)
    pal = np.array([COLORS[r["status"]] for r in res["rows"]])
    return pal[idx]


def _tri(shape) -> np.ndarray:
    from . import render3d
    v, t = render3d.mesh(shape, tol=0.4)
    return v[t]


def _legend(img, res: dict, title: str):
    from PIL import ImageDraw
    from .sim_report import _font
    dr = ImageDraw.Draw(img)
    f = _font(16)
    dr.text((14, 10), title, fill=(30, 30, 30), font=f)
    y = 36
    for key in ("ok", "watch", "underfill", "lap"):
        dr.rectangle([14, y, 30, y + 14], fill=tuple(int(x * 255) for x in COLORS[key]))
        dr.text((38, y - 2), LABEL[key], fill=(60, 60, 60), font=_font(14))
        y += 20
    return img


def picture(part_id: int) -> bytes:
    from . import render3d
    res = run(part_id)
    tri = _tri(res["_c"]["solid"])
    view = render3d.face_view(tri, size=(900, 620), az=-50, el=32)
    img = render3d.paint(view, _face_colors(res, tri))
    img = _legend(img, res, f"Fill check · {res['part_code']} · {res['summary']}")
    return render3d.png(img) if hasattr(render3d, "png") else _png(img)


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def video(part_id: int, fps: int = 12, size=(960, 540)) -> tuple[bytes, str, str]:
    """The stages one after the other (billet → … → finisher), then the forging coloured by fill turning."""
    from . import render3d
    from .sim_report import _caption, _encode
    res = run(part_id)
    sts = res["_stages"]
    frames = []
    items_all = []
    for s in sts:
        v, t = render3d.mesh(s["solid"], tol=0.5)
        items_all.append((v, t, s["color"]))
    sph = render3d.sphere_of(items_all)
    view = dict(size=(size[0], size[1] + 64), sphere=(sph[0], sph[1] * 0.9), margin=0.04)
    head = f"{res['part_code']} rev {res['rev']} · forging sequence"
    for k, (s, it) in enumerate(zip(sts, items_all), start=1):
        for i in range(fps):
            img = render3d.render([it], az=-50 + 10 * i / fps, el=28, **view)
            frames.append(_caption(img, head, f"{k}. {s['name']} · {s['size']} · {s['weight_g']:,.0f} g", False))
    tri = _tri(res["_c"]["solid"])
    rgb = _face_colors(res, tri)
    for i in range(fps * 3):
        fv = render3d.face_view(tri, size=(size[0], size[1] + 64), az=-50 - 360 * i / (fps * 3), el=30, sphere=view["sphere"], margin=0.04)
        frames.append(_caption(render3d.paint(fv, rgb), f"Fill check: {res['fill_pct']:.1f} % of the finisher filled",
                               res["summary"], not res["ok"]))
    data, ext = _encode(frames, fps)
    return data, ("video/mp4" if ext == "mp4" else "image/gif"), f"{res['part_code']}_forging_fill.{ext}"


def pdf(part_id: int) -> tuple[bytes, str]:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from . import drawing_style
    from .drawings import _styles
    res = run(part_id)
    theme, ss, st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Forging fill check {res['part_code']}", author="Design to Cost")
    img = Image(io.BytesIO(picture(part_id)), width=180 * mm, height=124 * mm)
    head = [["Preform before the finisher", f"{res['preform']['name']}: {res['preform']['size']}, {res['preform']['weight_g']:,.0f} g"],
            ["Finisher needs (forging + flash)", f"{res['needs_cm3']:,.1f} cm³"], ["Preform brings", f"{res['brings_cm3']:,.1f} cm³"],
            ["Filled", f"{res['fill_pct']:.1f} %"], ["Result", res["summary"]],
            ["Rules (Design rules, forging)", f"{res['rules']['fill_slices']:g} slices of {res['slice_mm']:g} mm along {res['axis']}, "
                                              f"flow reach {res['rules']['flow_reach_mm']:g} mm, under-fill below {res['rules']['underfill_pct']:g} %, "
                                              f"lap above {res['rules']['lap_ratio']:g} × section" + (" (EXAMPLE)" if res["is_example"] else "")]]
    t1 = Table([[Paragraph(f"<b>{a}</b>", st["c"]), Paragraph(str(b), st["c"])] for a, b in head], colWidths=[55 * mm, 127 * mm])
    t1.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (0, -1), theme["alt"])]))
    rows = [["Slice", "From–to (mm)", "Needs cm³", "Brings cm³", "Preform ÷ needs", "Filled %", "Result"]] + [
        [r["slice"], f"{r['from_mm']:g} – {r['to_mm']:g}", f"{r['needs_cm3']:.2f}", f"{r['brings_cm3']:.2f}", f"{r['preform_ratio']:.2f}",
         f"{r['fill_pct']:.1f}", LABEL[r["status"]]] for r in res["rows"]]
    t2 = Table(rows, repeatRows=1)
    style = [("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("FONTSIZE", (0, 0), (-1, -1), 7.5),
             ("BACKGROUND", (0, 0), (-1, 0), theme["alt"])]
    for i, r in enumerate(res["rows"], start=1):
        if r["status"] != "ok":
            from reportlab.lib.colors import Color
            style.append(("BACKGROUND", (6, i), (6, i), Color(*COLORS[r["status"]], alpha=0.35)))
    t2.setStyle(TableStyle(style))
    note = ("Volume-distribution check (mass-distribution method): the metal each slice of the preform brings against what the "
            "finisher die needs there, surplus flowing to its neighbours within the flow reach. It shows where to change the "
            "blocker / preform or add a fuller; it is not a finite-element flow simulation.")
    doc.build([drawing_style.pdf_header(st, "FORGING FILL CHECK", f"{res['part_code']} · rev {res['rev']}"), Spacer(1, 3 * mm), img,
               Spacer(1, 3 * mm), t1, Spacer(1, 3 * mm), Paragraph(note, st["n"]), Spacer(1, 3 * mm), t2])
    return buf.getvalue(), f"{res['part_code']}_forging_fill_check.pdf"
