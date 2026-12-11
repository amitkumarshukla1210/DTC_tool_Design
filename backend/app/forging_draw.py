"""Forging drawing and process-sequence drawing of a forged part (roadmap stage 71b).

    forging drawing     three views of the forging (machined part + machining stock, room temperature) with the flash land
                        ring, the parting line, overall sizes, weights (forging, flash, webs, scale, billet, yield) from the RM
                        cost, machining stock, draft, tolerances, heat treatment / shot blasting, title block
    sequence drawing    billet → bust / upset → blocker → fuller → finisher with flash → trimmed and pierced forging, each in 3D
                        with its size and weight; heating before and heat treatment / shot blasting after
Every number is the RM cost / forging cost / Design rules value (Master data); the 3D model stays the master.
"""

from __future__ import annotations

import io
import math
from datetime import date

import cadquery as cq

from . import forging_die
from .tool_design import _offset, _prism


def _rmv(rm: dict, name: str) -> float:
    n = rm["nodes"].get(f"calc:{name}")
    return float(n["value"]) if n else 0.0


def _flash_ring(c: dict):
    cx = c["cx"]
    land, t = cx.v("land_w_mm"), cx.v("flash_t_mm")
    if land <= 0 or t <= 0 or not c["outline"]:
        return None
    a = _prism(_offset(c["outline"], land), -t / 2, t).val()
    return a.cut(_prism(c["outline"], -t / 2 - 0.01, t + 0.02).val())


def _png(shapes: list, size=(520, 400), az=-50, el=28) -> bytes:
    from . import render3d
    items = []
    for s, rgb in shapes:
        if s is None:
            continue
        v, t = render3d.mesh(s, tol=0.5)
        items.append((v, t, rgb))
    img = render3d.render(items, size=size, az=az, el=el)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def forging_pdf(part_id: int) -> tuple[bytes, str]:
    """A3 forging drawing (PDF)."""
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    from . import drawing_style
    from .drawings import _dim, _doc, _meta_of, _scale_label, _styles, views
    c = forging_die.context(part_id)
    d, rev, rm, cx, proc, R = c["d"], c["rev"], c["rm"], c["cx"], c["proc"], c["rules"]
    theme, ss, st = _styles()
    ring = _flash_ring(c)
    shape = c["solid"] if ring is None else cq.Compound.makeCompound([c["solid"], ring])
    vs = {v["title"]: v for v in views(shape)}
    top, front, side = vs["TOP VIEW"], vs["FRONT VIEW"], vs["SIDE VIEW"]
    W, H = 270 * mm, 190 * mm
    gap = 24 * mm
    sc = min((W - 3 * gap) / (front["w"] + side["w"]), (H - 3 * gap) / (front["h"] + top["h"]))
    dr = Drawing(W, H)
    dr.add(Rect(0, 0, W, H, strokeColor=theme["ink"], fillColor=None, strokeWidth=0.8))
    places = {"FRONT VIEW": (gap, gap), "TOP VIEW": (gap, gap + front["h"] * sc + gap), "SIDE VIEW": (gap + front["w"] * sc + gap, gap)}
    for title, (px, py) in places.items():
        v = vs[title]
        for poly in v["polys"]:
            dr.add(PolyLine([q for x, y in poly for q in (px + x * sc, py + y * sc)], strokeColor=theme["ink"], strokeWidth=0.6))
        dr.add(String(px, py - 14, f"{title} ({v['axes'][0]}–{v['axes'][1]})", fontSize=8, fillColor=theme["grey"]))
    bb = shape.BoundingBox()
    for title in ("FRONT VIEW", "SIDE VIEW"):          # parting line: z = 0 in the die position
        px, py = places[title]
        y = py + (0 - bb.zmin) * sc
        dr.add(Line(px - 8, y, px + vs[title]["w"] * sc + 8, y, strokeColor=theme["brand"], strokeWidth=0.8, strokeDashArray=[6, 2, 1, 2]))
        dr.add(String(px + vs[title]["w"] * sc + 10, y - 3, "PL", fontSize=8, fillColor=theme["brand"]))
    fx, fy = places["FRONT VIEW"]
    _dim(dr, fx, fy - 6, fx + front["w"] * sc, fy - 6, f"{front['w']:.1f}", theme, side=-1)
    _dim(dr, fx - 8, fy, fx - 8, fy + front["h"] * sc, f"{front['h']:.1f}", theme)
    tx, ty = places["TOP VIEW"]
    _dim(dr, tx - 8, ty, tx - 8, ty + top["h"] * sc, f"{top['h']:.1f}", theme)
    rows = [["Forging weight", f"{_rmv(rm, 'forged_g'):,.0f} g"], ["Flash", f"{_rmv(rm, 'flash_g'):,.0f} g"],
            ["Pierced webs", f"{_rmv(rm, 'web_g'):,.0f} g"], ["Scale loss", f"{_rmv(rm, 'scale_g'):,.0f} g"],
            ["Billet (gross)", f"{_rmv(rm, 'gross_g'):,.0f} g"], ["Material yield", f"{_rmv(rm, 'material_yield_pct'):.1f} %"],
            ["Flash thickness / land", f"{cx.v('flash_t_mm'):.2f} / {cx.v('land_w_mm'):.1f} mm"],
            ["Machining stock", f"{float(proc['machining_allowance_mm']):g} mm on machined faces"],
            ["Draft (volume)", f"{float(proc['draft_allowance_pct']):g} %"],
            ["Parting line", f"{c['f']['parting_mm']:g} mm from the lower end (largest section)"],
            ["Tolerances", R.text("general_tolerance") or "EN 10243-1"],
            ["After forging", ", ".join(x for x, on in (("heat treatment", cx.v("heat_treat_on")), ("shot blasting", cx.v("shot_blast_on"))) if on)
             or "none"]]
    t = Table([[Paragraph(f"<b>{a}</b>", st["c"]), Paragraph(b, st["c"])] for a, b in rows], colWidths=[40 * mm, 72 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (0, -1), theme["alt"])]))
    body = Table([[dr, t]], colWidths=[W + 4 * mm, None])
    body.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    notes = [f"Forging = the machined part scaled to the forging volume of the RM cost (× {c['scale']:.3f}) when the 3D model is the "
             "machined part; flash land ring shown at the parting line (PL).", "Weights from the RM cost (Rates and Master data: EXAMPLE "
             "values are marked there)."]
    buf = io.BytesIO()
    doc = _doc(buf, f"Design to Cost — Forging drawing {d['part_code']}")
    fields = [("Part code", d["part_code"]), ("Part name", d["name"]), ("Material", d.get("material") or "—"),
              ("Process", d.get("process") or "—"), ("Forging weight", f"{_rmv(rm, 'forged_g'):,.0f} g"),
              ("3D file (master)", rev.get("original_name", ""))]
    doc.build([drawing_style.pdf_header(st, "FORGING DRAWING", f"{d['part_code']} · {d['name']} · rev {rev.get('rev', '')}"), body,
               Spacer(1, 2 * mm), drawing_style.pdf_title_block(396 * mm, fields, "forging", _scale_label(sc), "1 / 1",
                                                                f"{d['part_code']}-FG", rev.get("rev", ""), notes, *_meta_of(d),
                                                                general_tolerance=R.text("general_tolerance") or None)])
    return buf.getvalue(), f"{d['part_code']}_forging_drawing.pdf"


def stages(part_id: int, c: dict | None = None) -> list[dict]:
    """The forging sequence as solids with size and weight: billet, bust, blocker, fuller, finisher with flash, trimmed forging."""
    c = c or forging_die.context(part_id)
    rm, cx, R, proc = c["rm"], c["cx"], c["rules"], c["proc"]
    dens = _rmv(rm, "forged_g") / max(_rmv(rm, "forging_cm3"), 1e-9)          # g/cm³ of the RM cost
    gross, heated = _rmv(rm, "gross_g"), _rmv(rm, "heated_g") or _rmv(rm, "gross_g")
    vol = gross / dens * 1000                                                    # mm³ of the billet
    ld = R("billet_ld_ratio")
    D = (4 * vol / (math.pi * ld)) ** (1 / 3)
    out = [{"key": "billet", "name": "Billet", "solid": cq.Solid.makeCylinder(D / 2, ld * D), "weight_g": gross,
            "size": f"Ø{D:.1f} × {ld * D:.1f} mm (L/D {ld:g}, Design rules)", "color": (0.62, 0.62, 0.66)}]
    if proc["heated"]:
        out[0]["note"] = f"Sheared / sawn, heated to {forging_die_temp(c)}"
    bb = c["solid"].BoundingBox()
    area = c["f"]["area_mm2"]
    Db = R("bust_d_ratio") * math.sqrt(4 * area / math.pi)
    hv = heated / dens * 1000
    hb = hv / (math.pi * Db ** 2 / 4)
    out.append({"key": "bust", "name": "Bust / upset", "solid": cq.Solid.makeCylinder(Db / 2, hb), "weight_g": heated,
                "size": f"Ø{Db:.1f} × {hb:.1f} mm (bust Ø = {R('bust_d_ratio'):g} × the plan-area circle)", "color": (0.86, 0.45, 0.2)})
    if cx.v("needs_fuller") >= 1:
        length = max(bb.xlen, bb.ylen)
        dia = math.sqrt(4 * hv / math.pi / max(length, 1))
        out.append({"key": "fuller", "name": "Fullered bar", "solid": cq.Solid.makeCylinder(dia / 2, length, cq.Vector(0, 0, 0), cq.Vector(1, 0, 0)),
                    "weight_g": heated, "size": f"Ø{dia:.1f} × {length:.0f} mm", "color": (0.86, 0.45, 0.2)})
    if cx.v("needs_blocker") >= 1:
        sp = R("blocker_spread_pct") / 100
        blk = c["solid"].transformGeometry(cq.Matrix([[1 + sp, 0, 0, 0], [0, 1 + sp, 0, 0], [0, 0, 1 / (1 + sp) ** 2, 0]]))
        bb2 = blk.BoundingBox()
        out.append({"key": "blocker", "name": "Blocker", "solid": blk, "weight_g": heated,
                    "size": f"{bb2.xlen:.0f} × {bb2.ylen:.0f} × {bb2.zlen:.0f} mm (spread {sp * 100:g} %)", "color": (0.9, 0.55, 0.25)})
    ring = _flash_ring(c)
    fin = c["solid"] if ring is None else c["solid"].fuse(ring)
    if c["holes"]:                                   # the web left in each pierced hole until the trim press
        from . import forging
        p = forging.params()
        web = max(float(p.get("web_min_mm") or 0), float(p.get("web_t_ratio") or 0) * cx.v("flash_t_mm"))
        for h in c["holes"]:
            fin = fin.fuse(_prism(h, -web / 2, web).val())
    fb = fin.BoundingBox()
    out.append({"key": "finisher", "name": "Finisher (with flash)" if ring is not None else "Finisher", "solid": fin,
                "weight_g": _rmv(rm, "forged_g") + _rmv(rm, "flash_g") + _rmv(rm, "web_g"),
                "size": f"{fb.xlen:.0f} × {fb.ylen:.0f} × {fb.zlen:.0f} mm, flash {cx.v('flash_t_mm'):.2f} mm", "color": (0.95, 0.6, 0.3)})
    if ring is not None or c["holes"]:
        out.append({"key": "trimmed", "name": "Trimmed" + (" and pierced" if c["holes"] else ""), "solid": c["solid"],
                    "weight_g": _rmv(rm, "forged_g"), "size": f"{bb.xlen:.0f} × {bb.ylen:.0f} × {bb.zlen:.0f} mm",
                    "color": (0.55, 0.6, 0.68)})
    after = [x for x, on in (("Heat treatment", cx.v("heat_treat_on")), ("Shot blasting", cx.v("shot_blast_on"))) if on]
    if after:
        out[-1]["note"] = "then " + ", ".join(after).lower()
    return out


def forging_die_temp(c: dict) -> str:
    from . import forging
    t = forging.material_row(c["d"]["material"]).get("forging_temp_c")
    return f"{float(t):g} °C" if t else "forging temperature"


def sequence_pdf(part_id: int) -> tuple[bytes, str]:
    """A3 sequence drawing: one picture per stage with size and weight, arrows between."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle
    from . import drawing_style
    from .drawings import _doc, _meta_of, _styles
    c = forging_die.context(part_id)
    d, rev = c["d"], c["rev"]
    theme, ss, st = _styles()
    sts = stages(part_id, c)
    n = len(sts)
    colw = (396 * mm - (n - 1) * 8 * mm) / n
    pics, caps = [], []
    for k, s in enumerate(sts, start=1):
        png = _png([(s["solid"], s["color"])], size=(int(colw / mm * 6), int(colw / mm * 5)))
        pics.append(Image(io.BytesIO(png), width=colw, height=colw * 5 / 6))
        caps.append(Paragraph(f"<b>{k}. {s['name']}</b><br/>{s['size']}<br/>{s['weight_g']:,.0f} g"
                              + (f"<br/><i>{s['note']}</i>" if s.get("note") else ""), st["c"]))
    row1, row2, widths = [], [], []
    for k in range(n):
        row1.append(pics[k])
        row2.append(caps[k])
        widths.append(colw)
        if k < n - 1:
            row1.append(Paragraph("<font size=18>→</font>", st["c"]))
            row2.append("")
            widths.append(8 * mm)
    t = Table([row1, row2], colWidths=widths)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (-1, -1), "CENTER")]))
    from . import forging
    seq = forging.sequence(c["proc"])
    press = (c["tr"].get("press") or {}).get("machine_id", "")
    lines = [f"Press {press}: forging force {c['cx'].v('forging_force_t'):,.0f} t, cycle {c['cx'].v('cycle_s'):.1f} s per part.",
             "Stations of the process (Forging processes): " + " → ".join(seq) + ".",
             "Sizes from the RM cost weights and the Design rules (billet_ld_ratio, bust_d_ratio, blocker_spread_pct): EXAMPLE values "
             "until replaced."]
    buf = io.BytesIO()
    doc = _doc(buf, f"Design to Cost — Forging sequence {d['part_code']}")
    fields = [("Part code", d["part_code"]), ("Part name", d["name"]), ("Material", d.get("material") or "—"),
              ("Process", d.get("process") or "—"), ("Billet", sts[0]["size"]), ("Date", date.today().isoformat())]
    doc.build([drawing_style.pdf_header(st, "FORGING SEQUENCE", f"{d['part_code']} · {d['name']} · rev {rev.get('rev', '')}"),
               Spacer(1, 6 * mm), t, Spacer(1, 6 * mm), *[Paragraph(x, st["c"]) for x in lines], Spacer(1, 4 * mm),
               drawing_style.pdf_title_block(396 * mm, fields, "forging", "–", "1 / 1", f"{d['part_code']}-SEQ", rev.get("rev", ""),
                                             [], *_meta_of(d))])
    return buf.getvalue(), f"{d['part_code']}_forging_sequence.pdf"
