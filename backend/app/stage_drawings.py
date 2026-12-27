"""Files of the stage drawings (stage_parts.py): per stage the STEP of what goes in and what comes out, the 2D CAD (DXF), a
picture and the PDF: drawing with numbered sizes and tolerances, and the inspection sheet with empty boxes for the measured
values. Progressive: the strip layout station by station (PDF + DXF). all.pdf / all.zip = everything of the part."""

from __future__ import annotations

import io
import math
import zipfile
from datetime import date

import cadquery as cq

from . import stage_parts
from .geometry import box
from .stage_parts import COLOR_IN, COLOR_OUT, StageError

KINDS = {"step": "stage_out.step", "input.step": "stage_in.step", "dxf": "drawing.dxf", "pdf": "drawing.pdf", "png": "picture.png"}
COLOR_LEFT = (0.62, 0.62, 0.6)                     # what is left of the strip
SAMPLES = 5                                        # boxes for measured parts on the inspection sheet


def _stage(b: dict, n: int) -> tuple:
    if not 1 <= n <= len(b["stages"]):
        raise StageError(f"There is no stage {n}: this part has {len(b['stages'])}.")
    return b["stages"][n - 1], *b["solids"][n - 1]


def picture(b: dict, n: int) -> bytes:
    """What goes in (left) and what comes out (right), same scale."""
    s, a, o = _stage(b, n)
    import numpy as np

    from . import render3d
    ba, bo = box(a), box(o)
    gap = 0.25 * max(ba.xlen, bo.xlen)
    to_a, to_o = (-ba.xmax - gap / 2, -ba.center.y, -ba.zmin), (-bo.xmin + gap / 2, -bo.center.y, -bo.zmin)
    left = _left_over(b, n)
    show = [(a, to_a, COLOR_IN), (o, to_o, COLOR_OUT)] + ([(left, to_o, COLOR_LEFT)] if left is not None else [])
    items = []
    for shape, by, rgb in show:                              # the mesh is moved, not the solid: a moved solid was measured and meshed again
        v, t = render3d.mesh(shape, tol=0.5)
        items.append((v + np.array(by), t, rgb))
    buf = io.BytesIO()
    render3d.render(items, size=(900, 420), az=-62, el=38).save(buf, "PNG")
    return buf.getvalue()


def _left_over(b: dict, n: int):
    """The strip skeleton round the blank, at the blanking stage of stage dies; else None."""
    k = b.get("skeleton")
    return k["solid"] if k and k["no"] == n else None


def step(b: dict, n: int, which: str = "out") -> bytes:
    from .tool_design import step_bytes
    _s, a, o = _stage(b, n)
    left = _left_over(b, n) if which == "out" else None
    if left is not None:                              # the blank as it is cut: with the strip round it, each a body with its name
        asm = cq.Assembly(name="blanking")
        asm.add(o, name="Blank", color=cq.Color(*COLOR_OUT))
        asm.add(left, name="Strip skeleton (scrap)", color=cq.Color(*COLOR_LEFT))
        return step_bytes(asm)
    return step_bytes(a if which == "in" else o)


# ---------- views with numbered sizes ----------

def _fit(vs, W, H, gap=30):
    top, front, side = vs
    sc = min((W - 3 * gap) / (max(front["w"], top["w"]) + side["w"]), (H - 3 * gap) / (front["h"] + top["h"]))
    nice = [1, 2, 2.5, 3, 4, 5, 7.5, 10, 15, 20, 25, 50, 100]
    from reportlab.lib.units import mm
    for k in nice:
        if mm / k <= sc:
            return (min(sc, 5 * mm) if k == 1 and sc > 2 * mm else mm / k), k
    return sc, None


def _balloon(d, x, y, no, theme, tx=None, ty=None):
    from reportlab.graphics.shapes import Circle, Line, String
    if tx is not None:
        d.add(Line(x, y, tx, ty, strokeColor=theme["brand"], strokeWidth=0.5))
        d.add(Circle(tx, ty, 1.2, fillColor=theme["brand"], strokeColor=theme["brand"], strokeWidth=0))
    d.add(Circle(x, y, 6.5, fillColor=theme["brand"], strokeColor=theme["brand"], strokeWidth=0.4))
    d.add(String(x, y - 2.6, str(no), fontSize=7.5, textAnchor="middle", fillColor=theme["white"] if "white" in theme else "#ffffff",
                 fontName="Helvetica-Bold"))


def _views(solid, sizes, W, H, theme):
    """The three views with overall dimensions and a numbered balloon per size of the table."""
    from reportlab.graphics.shapes import Drawing, PolyLine, String

    from .drawings import _dim, views
    vs = views(solid)
    top, front, side = vs
    gap = 34
    sc, k = _fit(vs, W, H, gap)
    H = (front["h"] + top["h"]) * sc + 3 * gap + 6                   # only the height the views need
    d = Drawing(W, H)
    places = {"TOP VIEW": (gap + 14, gap + front["h"] * sc + gap + 12), "FRONT VIEW": (gap + 14, gap),
              "SIDE VIEW": (gap + 14 + max(front["w"], top["w"]) * sc + gap, gap)}
    for v in vs:
        px, py = places[v["title"]]
        for poly in v["polys"]:
            d.add(PolyLine([q for x, y in poly for q in (px + x * sc, py + y * sc)], strokeColor=theme["ink"], strokeWidth=0.5))
        d.add(String(px, py - 24 if v["title"] != "TOP VIEW" else py + v["h"] * sc + 22, v["title"], fontSize=7, fillColor=theme["grey"]))
    bb = box(solid)
    tx, ty = places["TOP VIEW"]
    fx, fy = places["FRONT VIEW"]
    nos = {z["at"]: z for z in sizes if isinstance(z["at"], str)}
    text = lambda z: f"{z['nominal']:g}" + (" (ref)" if z["ref"] else f" ±{z['tol']:g}" if z["tol"] is not None else "")
    if "L" in nos:
        y = ty + top["h"] * sc + 9
        _dim(d, tx, y, tx + top["w"] * sc, y, text(nos["L"]), theme)
        _balloon(d, tx + top["w"] * sc + 10, y, nos["L"]["no"], theme)
    if "W" in nos:
        x = tx - 12
        _dim(d, x, ty, x, ty + top["h"] * sc, "", theme)
        d.add(String(tx - 14, ty - 9, text(nos["W"]), fontSize=7, textAnchor="middle", fillColor=theme["brand"]))
        _balloon(d, x, ty + top["h"] * sc + 10, nos["W"]["no"], theme)
    if "H" in nos:
        x = fx - 12
        _dim(d, x, fy, x, fy + front["h"] * sc, "", theme)
        d.add(String(fx - 14, fy - 9, text(nos["H"]), fontSize=7, textAnchor="middle", fillColor=theme["brand"]))
        _balloon(d, x - 14, fy + front["h"] * sc / 2, nos["H"]["no"], theme)
    if "D" in nos:                                                      # inside depth: right of the front view, up to the underside of the bottom
        x = fx + front["w"] * sc + 12
        _dim(d, x, fy, x, fy + nos["D"]["nominal"] * sc, "", theme)
        d.add(String(x, fy - 9, text(nos["D"]), fontSize=7, textAnchor="middle", fillColor=theme["brand"]))
        _balloon(d, x, fy + front["h"] * sc + 12, nos["D"]["no"], theme)
    for at, frac in (("L2", 0.35), ("W2", 0.35)):
        if at in nos:
            z = nos[at]
            if at == "L2":
                y = ty + top["h"] * sc * frac
                a = tx + (top["w"] - z["nominal"]) / 2 * sc
                _dim(d, a, y, a + z["nominal"] * sc, y, "", theme)
                _balloon(d, a + z["nominal"] * sc * 0.25, y, z["no"], theme)
            else:
                x = tx + top["w"] * sc * frac
                a = ty + (top["h"] - z["nominal"]) / 2 * sc
                _dim(d, x, a, x, a + z["nominal"] * sc, "", theme)
                _balloon(d, x, a + z["nominal"] * sc * 0.75, z["no"], theme)
    # balloons with a leader: sizes at the same point stand side by side
    seen, right, right_side = {}, {}, {}
    for z in sizes:
        if z["at"] is None or isinstance(z["at"], str):
            continue
        if z["view"] == "side":                                        # a hole in the left / right wall: its numbers right of the side view
            sx, sy = places["SIDE VIEW"]
            x, y = sx + (z["at"][0] - bb.ymin) * sc, sy + (z["at"][1] - bb.zmin) * sc
            key = ("side", round(x), round(y))
            i = seen[key] = seen.get(key, -1) + 1
            right_side.setdefault(key, len(right_side))
            bx, by = sx + side["w"] * sc + 16 + 15 * i, sy + side["h"] * sc * 0.12 + 17 * right_side[key]
            _balloon(d, bx, by, z["no"], theme, x, y) if i == 0 else _balloon(d, bx, by, z["no"], theme)
            continue
        px, py = (tx, ty) if z["view"] == "top" else (fx, fy)
        v = top if z["view"] == "top" else front
        x = px + (z["at"][0] - bb.xmin) * sc
        y = py + (z["at"][1] - (bb.ymin if z["view"] == "top" else bb.zmin)) * sc
        key = (round(x), round(y))
        i = seen[key] = seen.get(key, -1) + 1
        if z["view"] == "top" and not (0.02 < (x - px) / max(v["w"] * sc, 1) < 0.98 and 0.02 < (y - py) / max(v["h"] * sc, 1) < 0.98):
            up, bx = 16, min(max(x + 14 + 15 * i, px + 6), px + v["w"] * sc + 14 + 15 * i)
        elif z["view"] == "top":                                       # a size inside the part: its numbers stand beside the view
            right.setdefault(key, len(right))
            up, bx = 0, px + v["w"] * sc + 16 + 15 * i
            _y = py + v["h"] * sc * 0.12 + 17 * right[key]
            _balloon(d, bx, _y, z["no"], theme, x, y) if i == 0 else _balloon(d, bx, _y, z["no"], theme)
            continue
        else:
            up, bx = 14 + front["h"] * sc - (y - py), min(max(x + 14 + 15 * i, px + 6), px + max(v["w"] * sc, 120) + 14 + 15 * i)
        _balloon(d, bx, y + up, z["no"], theme, x, y) if i == 0 else _balloon(d, bx, y + up, z["no"], theme)
    return d, (f"1:{k:g}" if k else "to fit")


def _table(sizes, theme, st, width, measured: bool):
    """The numbered sizes; measured = inspection sheet with empty boxes."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle
    head = ["No.", "Size to check", "Qty", "Nominal", "Tolerance", "Smallest", "Largest"] + (
        [f"Part {i}" for i in range(1, SAMPLES + 1)] + ["OK", "Not OK"] if measured else [])
    rows = [head]
    for z in sizes:
        ref = z["ref"] or z["tol"] is None
        u = z["unit"]
        num = lambda v: "" if v is None else f"{v:.2f}{'°' if u == '°' else ''}"
        rows.append([str(z["no"]), Paragraph(z["label"], st["c"]), str(z["qty"]), num(z["nominal"]), "reference" if ref else f"±{z['tol']:g}{'°' if u == '°' else ''}",
                     num(z["min"]), num(z["max"])] + (["–" if ref else ""] * (SAMPLES + 2) if measured else []))
    w = [0.05, 0.27, 0.05, 0.08, 0.08, 0.08, 0.08] + [0.045] * SAMPLES + [0.04, 0.045] if measured else [0.08, 0.40, 0.08, 0.12, 0.12, 0.10, 0.10]
    t = Table(rows, colWidths=[width * x / sum(w) for x in w], repeatRows=1, rowHeights=None)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5), ("FONT", (0, 1), (-1, -1), "Helvetica", 7.5), ("GRID", (0, 0), (-1, -1), 0.4, theme["border"]),
                           ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (2, 0), (-1, -1), "CENTER"),
                           ("TOPPADDING", (0, 1), (-1, -1), 4 if measured else 2), ("BOTTOMPADDING", (0, 1), (-1, -1), 4 if measured else 2),
                           ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#111827"))]))
    return t


# ---------- hole positions: dimension lines and a table of every hole ----------

BLOCKS, ROWS_FIRST, ROWS_NEXT, NAMED = 6, 18, 48, 150                   # columns of the table, its rows per sheet; up to so many holes carry their number


def _chain(values, total, most=8) -> list[tuple]:
    """Dimension spans along one side: edge to first row, row to row, last row to the other edge; many rows: the pitch once and first to last."""
    v = sorted({round(x, 2) for x in values})
    v = [x for i, x in enumerate(v) if i == 0 or x - v[i - 1] > 0.05]
    if len(v) <= most:
        return [list(zip([0.0] + v, v + [total]))]
    return [[(0.0, v[0]), (v[0], v[-1]), (v[-1], total)], [(v[0], v[1])]]


def _hole_view(o, h: dict, W, H, theme):
    """The part seen from above with the hole positions dimensioned from its left and lower side, one line of dimensions per hole size."""
    from reportlab.graphics.shapes import Drawing, PolyLine, String

    from .drawings import _dim, views
    top = views(o)[0]
    groups: dict = {}
    for r in h["rows"]:
        groups.setdefault(r["group"], []).append(r)
    xs = [(k, line) for k, g in list(groups.items())[:4] for line in _chain([r["x"] for r in g], h["length"])]
    ys = [(k, line) for k, g in list(groups.items())[:4] for line in _chain([r["y"] for r in g], h["width"])]
    left, low = 30 + 34 * len(ys), 14 + 17 * len(xs)
    dx, dy = h.get("dx") or 0.0, h.get("dy") or 0.0                      # a tab stands out beyond the wall the holes are measured from
    sc = min((W - left - 40) / top["w"], (H - low - 14) / top["h"])
    d = Drawing(W, top["h"] * sc + low + 14)
    ox, oy = left + dx * sc, low + dy * sc
    for poly in top["polys"]:
        d.add(PolyLine([q for x, y in poly for q in (ox + (x - dx) * sc, oy + (y - dy) * sc)], strokeColor=theme["ink"], strokeWidth=0.5))
    for i, (k, line) in enumerate(xs):
        y = low - 15 - 17 * i
        d.add(String(ox - 6, y - 2, k, fontSize=8, textAnchor="end", fontName="Helvetica-Bold", fillColor=theme["brand"]))
        for a, b in line:
            _dim(d, ox + a * sc, y, ox + b * sc, y, f"{b - a:.2f}".rstrip("0").rstrip("."), theme)
    for i, (k, line) in enumerate(ys):
        x = left - 14 - 34 * i
        d.add(String(x, oy + h["width"] * sc + 5, k, fontSize=8, textAnchor="middle", fontName="Helvetica-Bold", fillColor=theme["brand"]))
        for a, b in line:
            _dim(d, x, oy + a * sc, x, oy + b * sc, f"{b - a:.2f}".rstrip("0").rstrip("."), theme)
    for k, g in groups.items():
        for r in g if len(h["rows"]) <= NAMED else [g[0], g[-1]]:
            d.add(String(ox + r["x"] * sc, oy + r["y"] * sc - 2, r["id"], fontSize=5.5, textAnchor="middle", fillColor=theme["brand"], fontName="Helvetica-Bold"))
    return d, groups


def _hole_sheets(h: dict) -> int:
    return 1 + math.ceil(max(0, len(h["rows"]) - BLOCKS * ROWS_FIRST) / (BLOCKS * ROWS_NEXT)) if h else 0


def _hole_story(o, h, st, theme, head, block, first: int, last: int) -> list:
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, Spacer, Table, TableStyle
    W = 396 * mm
    view, groups = _hole_view(o, h, W, 128 * mm, theme)
    words = "; ".join(f"<b>{k}</b> = {len(g)} × {g[0]['size']} mm" for k, g in groups.items())
    out = [PageBreak(), head("HOLE POSITIONS"), Spacer(1, 1 * mm), view,
           Paragraph(f"{words}. X = hole centre from the left side, Y = from the lower side, in mm. Numbers run row by row from the lower left.", st["c"]), Spacer(1, 1 * mm)]
    rows, at, sheet = h["rows"], 0, first
    while at < len(rows):
        room = ROWS_FIRST if at == 0 else ROWS_NEXT
        part = rows[at:at + BLOCKS * room]
        tall = min(room, math.ceil(len(part) / BLOCKS)) if len(part) > BLOCKS * 6 else min(len(part), 6)
        cols = [part[i:i + tall] for i in range(0, len(part), tall)]
        data = [["Hole", "X", "Y", ""] * BLOCKS]
        for r in range(tall):
            line = []
            for c in range(BLOCKS):
                q = cols[c][r] if c < len(cols) and r < len(cols[c]) else None
                line += [q["id"], f"{q['x']:.2f}", f"{q['y']:.2f}", ""] if q else [""] * 4
            data.append(line)
        w = [W / BLOCKS * x for x in (0.27, 0.32, 0.32, 0.09)] * BLOCKS
        style = [("FONT", (0, 0), (-1, -1), "Helvetica", 7), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                 ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("ALIGN", (0, 0), (-1, -1), "CENTER")]
        for c in range(len(cols)):
            style += [("GRID", (4 * c, 0), (4 * c + 2, len(cols[c])), 0.3, theme["border"]), ("BACKGROUND", (4 * c, 0), (4 * c + 2, 0), theme["alt"])]
        for c in range(len(cols), BLOCKS):
            data[0][4 * c:4 * c + 4] = [""] * 4
        t = Table(data, colWidths=w, rowHeights=[4.4 * mm] * len(data))
        t.setStyle(TableStyle(style))
        if at:
            out += [PageBreak(), head("HOLE POSITIONS, continued"), Spacer(1, 2 * mm)]
        out += [t, Spacer(1, 2 * mm), block(f"{sheet} / {last}")]
        at += len(part)
        sheet += 1
    return out


def _skeleton_story(b, o, s, st, theme, head, block, sheet: int, last: int) -> list:
    """The strip with three blanks cut out of it: pitch, strip width and what is left round the blank."""
    from reportlab.graphics.shapes import Drawing, Line, Polygon as Shape, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, Spacer

    from .drawings import _dim
    k, W, H, many = b["skeleton"], 396 * mm, 150 * mm, 3
    bb = box(o)
    pitch, width = k["pitch_mm"], k["width_mm"]
    turn = (lambda x, y: (y, bb.xlen - x)) if k["turned"] else (lambda x, y: (x, y))
    bw, bh = (bb.ylen, bb.xlen) if k["turned"] else (bb.xlen, bb.ylen)
    sc = min((W - 90) / (many * pitch), (H - 60) / width)
    dr = Drawing(W, width * sc + 60)
    ox, oy = (W - many * pitch * sc) / 2, 34
    grey = colors.HexColor("#d1d5db")
    dr.add(Shape([ox, oy, ox + many * pitch * sc, oy, ox + many * pitch * sc, oy + width * sc, ox, oy + width * sc], fillColor=grey, strokeColor=theme["ink"], strokeWidth=0.8))
    for i in range(many):
        x0, y0 = i * pitch + (pitch - bw) / 2, (width - bh) / 2
        dr.add(Shape([q for x, y in k["outline"] for q in (ox + (x0 + turn(x, y)[0]) * sc, oy + (y0 + turn(x, y)[1]) * sc)],
                     fillColor=colors.white, strokeColor=theme["ink"], strokeWidth=0.8))
        dr.add(String(ox + (i + 0.5) * pitch * sc, oy + width * sc / 2, "blank", fontSize=9, textAnchor="middle", fillColor=theme["ink"]))
        dr.add(Line(ox + i * pitch * sc, oy - 6, ox + i * pitch * sc, oy + width * sc + 6, strokeColor=theme["grey"], strokeWidth=0.4, strokeDashArray=[4, 2]))
    _dim(dr, ox, oy - 16, ox + pitch * sc, oy - 16, f"pitch {pitch:.1f}", theme, side=-1)
    _dim(dr, ox - 14, oy, ox - 14, oy + width * sc, "", theme)
    dr.add(String(ox - 16, oy - 11, f"{width:.1f}", fontSize=8, textAnchor="middle", fillColor=theme["brand"]))
    dr.add(String(ox + many * pitch * sc, oy - 20, "feed →", fontSize=9, textAnchor="end", fillColor=theme["ink"]))
    return [PageBreak(), head("STRIP AND SKELETON"), Spacer(1, 3 * mm), dr, Spacer(1, 2 * mm),
            Paragraph(f"Grey = the strip skeleton that is left when the blanks are cut out: <b>{s['scrap_g']:,.1f} g</b> for every part. Between two blanks {pitch - bw:.2f} mm, "
                      f"at each side of the strip {(width - bh) / 2:.2f} mm. Strip width {width:.1f} mm, pitch {pitch:.1f} mm.", st["c"]), Spacer(1, 3 * mm), block(f"{sheet} / {last}")]


def _fields(d, b, s):
    return [("Part code", d["part_code"]), ("Part name", d["name"]), ("Material", f"{b['material'] or '—'}, t {b['thickness_mm']:g} mm"),
            ("Goes in", f"{s['input']['name']} {s['input']['size']}, {s['input']['weight_g']:,.1f} g"),
            ("Comes out", f"{s['output']['name']} {s['output']['size']}, {s['output']['weight_g']:,.1f} g"),
            ("Scrap", f"{s['scrap_g']:,.1f} g ({s['scrap']})"), ("Die type", "Progressive" if b["mode"] == "progressive" else "Stage type"),
            ("Date", date.today().isoformat())]


def _stage_story(d, rev, b, n):
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, KeepInFrame, PageBreak, Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .drawings import _meta_of, _styles
    theme, _ss, st = _styles()
    s, _a, o = _stage(b, n)
    W = 396 * mm
    head = lambda k: drawing_style.pdf_header(st, k, f"{d['part_code']} · {d['name']} · rev {rev.get('rev', '')} · {s['title']}")
    dw, dh = 250 * mm, (178 if len(s["sizes"]) <= 15 else 104) * mm
    view, scale = _views(o, s["sizes"], dw, dh, theme)
    pic = Image(io.BytesIO(picture(b, n)), width=138 * mm, height=138 * 420 / 900 * mm)
    side = [pic, Paragraph(f"<b>In:</b> {s['input']['name']}, {s['input']['size']}, {s['input']['weight_g']:,.1f} g &nbsp; → &nbsp; "
                           f"<b>Out:</b> {s['output']['name']}, {s['output']['size']}, {s['output']['weight_g']:,.1f} g", st["c"]),
            Paragraph(f"<b>Scrap:</b> {s['scrap_g']:,.1f} g ({s['scrap']})", st["c"]), Spacer(1, 2 * mm)]
    room = 15                                                          # more sizes go on under the views, so the table stays readable
    side += [KeepInFrame(138 * mm, 92 * mm, [_table(s["sizes"][:room], theme, st, 138 * mm, False)], mode="shrink")]
    more = s["sizes"][room:]
    if more:
        half = math.ceil(len(more) / 2)
        cells = [_table(x, theme, st, 122 * mm, False) for x in (more[:half], more[half:]) if x]
        under = Table([cells + [""] * (2 - len(cells))], colWidths=[126 * mm] * 2)
        under.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    if s["note"]:
        side += [Spacer(1, 2 * mm), Paragraph(s["note"], st["n"])]
    if more:
        view = [view, Spacer(1, 1 * mm), KeepInFrame(252 * mm, (186 * mm - view.height), [under], mode="shrink")]
    body = Table([[view, side]], colWidths=[dw + 4 * mm, 142 * mm])
    body.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    tol = f"{b['tol_class']} (same as the final part)"
    block = lambda sheet: drawing_style.pdf_title_block(W, _fields(d, b, s), "sheet_metal", scale, sheet, f"{d['part_code']}-ST{n:02d}", rev.get("rev", ""), [],
                                                         *_meta_of(d), general_tolerance=tol)
    holes = s.get("holes")
    strip = 1 if _left_over(b, n) is not None else 0
    last = 2 + _hole_sheets(holes) + strip
    ok = Table([["Checked by", "", "Date", "", "Lot / batch", "", "Press / die no.", "", "Result: OK / Not OK", ""]],
               colWidths=[W * x for x in (0.07, 0.13, 0.05, 0.1, 0.08, 0.13, 0.1, 0.13, 0.13, 0.08)], rowHeights=[9 * mm])
    ok.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, theme["border"]), ("FONT", (0, 0), (-1, -1), "Helvetica", 7.5), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
                           + [("BACKGROUND", (i, 0), (i, 0), theme["alt"]) for i in (0, 2, 4, 6, 8)]))
    return [head("STAGE DRAWING" if b["mode"] != "progressive" else "STATION DRAWING"), Spacer(1, 2 * mm), body, Spacer(1, 2 * mm), block(f"1 / {last}"),
            *(_skeleton_story(b, o, s, st, theme, head, block, 2, last) if strip else []),
            *(_hole_story(o, holes, st, theme, head, block, 2 + strip, last) if holes else []), PageBreak(), head("INSPECTION SHEET"), Spacer(1, 3 * mm), _table(s["sizes"], theme, st, W, True), Spacer(1, 2 * mm),
            Paragraph("Measure the part at this stage and write each value in its box. Sizes marked reference are not checked. " + s["note"], st["c"]), Spacer(1, 3 * mm),
            ok, Spacer(1, 3 * mm), block(f"{last} / {last}")]


def _summary_story(d, rev, b):
    """First page of all.pdf: every stage with what goes in, what comes out and the scrap."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .drawings import _meta_of, _styles
    theme, _ss, st = _styles()
    rows = [["Stage", "Goes in", "g", "Comes out", "g", "Scrap g", "Scrap is", "Picture"]]
    n = len(b["stages"])
    ph = min(30.0, 185.0 / n)
    for s in b["stages"]:
        rows.append([Paragraph(f"<b>{s['title']}</b>", st["c"]), Paragraph(f"{s['input']['name']}<br/>{s['input']['size']}", st["c"]), f"{s['input']['weight_g']:,.1f}",
                     Paragraph(f"{s['output']['name']}<br/>{s['output']['size']}", st["c"]), f"{s['output']['weight_g']:,.1f}", f"{s['scrap_g']:,.1f}",
                     Paragraph(s["scrap"], st["c"]), Image(io.BytesIO(picture(b, s["no"])), width=ph * 900 / 420 * mm, height=ph * mm)])
    t_ = b["total"]
    rows.append(["Total", "", f"{t_['in_g']:,.1f}", "", f"{t_['out_g']:,.1f}", f"{t_['scrap_g']:,.1f}", "in = out + scrap", ""])
    w = [78, 72, 18, 72, 18, 18, 48, 72]
    t = Table(rows, colWidths=[x * mm for x in w])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, theme["border"]), ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
                           ("FONT", (0, 1), (-1, -1), "Helvetica", 8), ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    f = [("Part code", d["part_code"]), ("Part name", d["name"]), ("Material", f"{b['material'] or '—'}, t {b['thickness_mm']:g} mm"),
         ("Die type", "Progressive" if b["mode"] == "progressive" else "Stage type"), ("Order", b["sequence_source"] or "—"), ("Date", date.today().isoformat())]
    return [drawing_style.pdf_header(st, "STAGES OF THE PART", f"{d['part_code']} · {d['name']} · rev {rev.get('rev', '')}"), Spacer(1, 3 * mm), t, Spacer(1, 3 * mm),
            *[Paragraph(x, st["n"]) for x in [n for n in [b.get("dies_note")] if n] + b["notes"]],
            drawing_style.pdf_title_block(396 * mm, f, "sheet_metal", "–", "1", f"{d['part_code']}-ST00", rev.get("rev", ""), [], *_meta_of(d),
                                          general_tolerance=f"{b['tol_class']} (same as the final part)")]


# ---------- strip layout station by station (progressive) ----------

def _strip_geometry(b: dict) -> dict:
    """Lines of the strip in mm: {views: [(station, polylines)], bands: [...], w, h}."""
    from .drawings import edge_polylines, project
    s = b["strip"]
    pitch, width = s["pitch_mm"], s["width_mm"]
    low = s["carrier_mm"] if s["carrier_side"] < 0 else 0.0
    out = []
    n = len(b["stages"])
    carrier = (0.0, s["carrier_mm"]) if s["carrier_side"] < 0 else (width - s["carrier_mm"], width)
    for k, (row, (_a, o)) in enumerate(zip(b["stages"], b["solids"])):
        cell = abs(box(o).xlen - pitch) < 0.01 and abs(box(o).ylen - width) < 0.01
        if not cell and s["turned"]:
            o = o.rotate(cq.Vector(), cq.Vector(0, 0, 1), -90)
        polys, (w, h) = project(edge_polylines(o), 0, 1)
        if cell:
            dx, dy = 0.0, 0.0
        else:
            dx = pitch / 2 - w / 2
            dy = low + s["edge_mm"] + (width - s["carrier_mm"] - 2 * s["edge_mm"]) / 2 - h / 2
        lines = [[(k * pitch + dx + x, dy + y) for x, y in p] for p in polys]
        if not cell and k < n - 1 and s["carrier_mm"]:                    # the carrier that takes the part along, and its tab
            y0, y1 = carrier
            lines.append([(k * pitch, y0), ((k + 1) * pitch, y0), ((k + 1) * pitch, y1), (k * pitch, y1), (k * pitch, y0)])
            r, px = s["pilot_mm"] / 2, k * pitch + pitch / 2
            lines.append([(px + r * math.cos(a / 24 * math.pi * 2), (y0 + y1) / 2 + r * math.sin(a / 24 * math.pi * 2)) for a in range(25)])
            ya, yb = (y1, dy) if s["carrier_side"] < 0 else (dy + h, y0)
            lines += [[(px - 2, ya), (px - 2, yb)], [(px + 2, ya), (px + 2, yb)]]
        out.append((row, lines))
    return {"cells": out, "w": n * pitch, "h": width, "pitch": pitch}


def _strip_story(d, rev, b):
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .drawings import _dim, _meta_of, _styles
    theme, _ss, st = _styles()
    g = _strip_geometry(b)
    s = b["strip"]
    W, H = 392 * mm, 128 * mm
    sc = min((W - 60) / g["w"], (H - 60) / g["h"])
    dr = Drawing(W, g["h"] * sc + 62)
    ox, oy = (W - g["w"] * sc) / 2, 28
    for k, (row, lines) in enumerate(g["cells"]):
        for p in lines:
            dr.add(PolyLine([q for x, y in p for q in (ox + x * sc, oy + y * sc)], strokeColor=theme["ink"], strokeWidth=0.5))
        x = ox + k * g["pitch"] * sc
        dr.add(Line(x, oy - 6, x, oy + g["h"] * sc + 6, strokeColor=theme["grey"], strokeWidth=0.4, strokeDashArray=[4, 2]))
        _balloon(dr, x + g["pitch"] * sc / 2, oy + g["h"] * sc + 16, row["no"], theme)
    x = ox + g["w"] * sc
    dr.add(Line(x, oy - 6, x, oy + g["h"] * sc + 6, strokeColor=theme["grey"], strokeWidth=0.4, strokeDashArray=[4, 2]))
    _dim(dr, ox, oy - 14, ox + g["pitch"] * sc, oy - 14, f"pitch {g['pitch']:.1f}", theme, side=-1)
    _dim(dr, ox - 12, oy, ox - 12, oy + g["h"] * sc, "", theme)
    dr.add(String(ox - 14, oy - 10, f"{g['h']:.1f}", fontSize=7, textAnchor="middle", fillColor=theme["brand"]))
    dr.add(String(ox + g["w"] * sc, oy - 18, "feed →", fontSize=9, textAnchor="end", fillColor=theme["ink"]))
    rows = [["Station", "What is done", "Comes out", "g", "Scrap g", "Scrap is"]]
    for q in b["stages"]:
        rows.append([str(q["no"]), Paragraph(q["title"].split(": ", 1)[-1], st["c"]), Paragraph(f"{q['output']['name']}, {q['output']['size']}", st["c"]),
                     f"{q['output']['weight_g']:,.1f}", f"{q['scrap_g']:,.1f}", Paragraph(q["scrap"], st["c"])])
    t = Table(rows, colWidths=[x * mm for x in (16, 120, 110, 24, 24, 102)])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, theme["border"]), ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
                           ("FONT", (0, 1), (-1, -1), "Helvetica", 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    f = [("Part code", d["part_code"]), ("Part name", d["name"]), ("Material", f"{b['material'] or '—'}, t {b['thickness_mm']:g} mm"),
         ("Strip", f"{s['width_mm']:.1f} mm wide, pitch {s['pitch_mm']:.1f} mm, {s['stations']} stations"),
         ("Carrier / edge / bridge", f"{s['carrier_mm']:g} / {s['edge_mm']:g} / {s['bridge_mm']:g} mm"), ("Date", date.today().isoformat())]
    k = mm / sc
    return [drawing_style.pdf_header(st, "STRIP LAYOUT, STATION BY STATION", f"{d['part_code']} · {d['name']} · rev {rev.get('rev', '')}"), Spacer(1, 3 * mm), dr, Spacer(1, 2 * mm),
            t, Spacer(1, 3 * mm), drawing_style.pdf_title_block(396 * mm, f, "sheet_metal", f"about 1:{k:.1f}", "1", f"{d['part_code']}-STRIP", rev.get("rev", ""), [], *_meta_of(d),
                                                               general_tolerance=f"{b['tol_class']} (same as the final part)")]


def _pdf(title: str, stories: list) -> bytes:
    from reportlab.platypus import PageBreak

    from .drawings import _doc
    buf, flat = io.BytesIO(), []
    for i, s in enumerate(stories):
        flat += ([PageBreak()] if i else []) + s
    _doc(buf, title).build(flat)
    return buf.getvalue()


def stage_pdf(d, rev, b, n) -> bytes:
    return _pdf(f"Design to Cost — Stage {n} {d['part_code']}", [_stage_story(d, rev, b, n)])


def strip_pdf(d, rev, b) -> bytes:
    if not b["strip"]:
        raise StageError("The strip layout station by station is for a progressive die: choose Progressive as the die type.")
    return _pdf(f"Design to Cost — Strip layout {d['part_code']}", [_strip_story(d, rev, b)])


def all_pdf(d, rev, b) -> bytes:
    return _pdf(f"Design to Cost — Stage drawings {d['part_code']}", [_summary_story(d, rev, b)] + ([_strip_story(d, rev, b)] if b["strip"] else [])
                + [_stage_story(d, rev, b, s["no"]) for s in b["stages"]])


# ---------- DXF ----------

def stage_dxf(d, rev, b, n) -> bytes:
    import ezdxf

    from .drawings import _dxf_bytes, _dxf_frame, views
    s, _a, o = _stage(b, n)
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for name, col in (("VIEWS", 7), ("SIZES", 5), ("TEXT", 5)):
        doc.layers.add(name, color=col)
    bb = box(o)
    x, tall = 0.0, 0.0
    h = max(2.5, max(bb.xlen, bb.ylen) / 90)
    for v in views(o):
        for poly in v["polys"]:
            msp.add_lwpolyline([(x + a, q) for a, q in poly], dxfattribs={"layer": "VIEWS"})
        msp.add_text(v["title"], dxfattribs={"layer": "TEXT", "height": h}).set_placement((x, -4 * h))
        msp.add_aligned_dim(p1=(x, 0), p2=(x + v["w"], 0), distance=-1.8 * h, dxfattribs={"layer": "SIZES"}, override={"dimtxt": h, "dimasz": h * 0.8}).render()
        msp.add_aligned_dim(p1=(x, 0), p2=(x, v["h"]), distance=1.8 * h, dxfattribs={"layer": "SIZES"}, override={"dimtxt": h, "dimasz": h * 0.8}).render()
        x += v["w"] + 14 * h
        tall = max(tall, v["h"])
    if _left_over(b, n) is not None:                                   # the strip round the blank, one pitch
        k = b["skeleton"]
        doc.layers.add("SKELETON", color=8)
        x0, y0 = (k["l"] - bb.xlen) / 2, (k["w"] - bb.ylen) / 2
        msp.add_lwpolyline([(x, 0), (x + k["l"], 0), (x + k["l"], k["w"]), (x, k["w"])], close=True, dxfattribs={"layer": "SKELETON"})
        msp.add_lwpolyline([(x + x0 + a, y0 + q) for a, q in k["outline"]], close=True, dxfattribs={"layer": "SKELETON"})
        msp.add_text(f"STRIP SKELETON  pitch {k['pitch_mm']:.1f}  strip width {k['width_mm']:.1f}", dxfattribs={"layer": "TEXT", "height": h}).set_placement((x, -4 * h))
        for p, q, g in (((x, 0), (x + k["l"], 0), -1.8 * h), ((x, 0), (x, k["w"]), 1.8 * h)):
            msp.add_aligned_dim(p1=p, p2=q, distance=g, dxfattribs={"layer": "SIZES"}, override={"dimtxt": h, "dimasz": h * 0.8}).render()
    holes = s.get("holes")
    if holes:                                                          # the top view stands first: hole positions as real dimensions
        doc.layers.add("HOLES", color=3)
        groups: dict = {}
        for r in holes["rows"]:
            groups.setdefault(r["group"], []).append(r)
        dx, dy = holes.get("dx") or 0.0, holes.get("dy") or 0.0
        look = {"dimtxt": h * 0.7, "dimasz": h * 0.6}
        lx = [line for g in list(groups.values())[:4] for line in _chain([r["x"] for r in g], holes["length"])]
        ly = [line for g in list(groups.values())[:4] for line in _chain([r["y"] for r in g], holes["width"])]
        for i, line in enumerate(lx):
            for a, q in ((a + dx, q + dx) for a, q in line):
                msp.add_linear_dim(base=(a, -(6.5 + 2.2 * i) * h), p1=(a, 0), p2=(q, 0), dxfattribs={"layer": "HOLES"}, override=look).render()
        for i, line in enumerate(ly):
            for a, q in ((a + dy, q + dy) for a, q in line):
                msp.add_linear_dim(base=(-(2.5 + 2.2 * i) * h, a), p1=(0, a), p2=(0, q), angle=90, dxfattribs={"layer": "HOLES"}, override=look).render()
        for r in holes["rows"]:
            msp.add_text(r["id"], dxfattribs={"layer": "HOLES", "height": h * 0.45}).set_placement((r["x"] + dx, r["y"] + dy))
        y0, per = -(9 + 2.2 * len(lx)) * h, 40
        for i, r in enumerate(holes["rows"]):
            msp.add_text(f"{r['id']}  {r['size'].replace('Ø', '%%c')}  X {r['x']:.2f}  Y {r['y']:.2f}", dxfattribs={"layer": "HOLES", "height": h * 0.6}).set_placement(
                (i // per * 22 * h, y0 - (i % per) * h))
    y = tall + (len(s["sizes"]) + 4) * 1.8 * h
    msp.add_text(f"{s['title']} - sizes to check, tolerance {b['tol_class']} (same as the final part)", dxfattribs={"layer": "TEXT", "height": h * 1.2}).set_placement((0, y))
    for z in s["sizes"]:
        y -= 1.8 * h
        tol = "reference" if z["tol"] is None else f"+/-{z['tol']:g}  ({z['min']:g} to {z['max']:g})"
        unit = "deg" if z["unit"] == "°" else "mm"
        label = z["label"].replace("Ø", "%%c")
        qty = f"  x{z['qty']}" if z["qty"] > 1 else ""
        msp.add_text(f"{z['no']}. {label}{qty}: {z['nominal']:g} {unit}  {tol}", dxfattribs={"layer": "TEXT", "height": h}).set_placement((0, y))
    _dxf_frame(doc, msp, s["title"], d, rev.get("rev", ""), [("Material", b["material"] or "-"), ("In / out / scrap g", f"{s['input']['weight_g']:g} / {s['output']['weight_g']:g} / {s['scrap_g']:g}")],
               "sheet_metal")
    return _dxf_bytes(doc)


def strip_dxf(d, rev, b) -> bytes:
    import ezdxf

    from .drawings import _dxf_bytes, _dxf_frame
    if not b["strip"]:
        raise StageError("The strip layout station by station is for a progressive die: choose Progressive as the die type.")
    g = _strip_geometry(b)
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for name, col in (("STRIP", 7), ("STATIONS", 8), ("TEXT", 5)):
        doc.layers.add(name, color=col)
    h = max(3.0, g["w"] / 200)
    for k, (row, lines) in enumerate(g["cells"]):
        for p in lines:
            msp.add_lwpolyline(p, dxfattribs={"layer": "STRIP"})
        x = k * g["pitch"]
        msp.add_line((x, -2 * h), (x, g["h"] + 2 * h), dxfattribs={"layer": "STATIONS"})
        words, lines_ = row["title"].split(), [""]
        for w_ in words:
            if len(lines_[-1]) + len(w_) > max(8, g["pitch"] / h / 0.9):
                lines_.append("")
            lines_[-1] += w_ + " "
        for i, tx in enumerate(lines_):
            msp.add_text(tx.strip(), dxfattribs={"layer": "TEXT", "height": h}).set_placement((x + h, g["h"] + (2 + 1.6 * (len(lines_) - i)) * h))
    msp.add_line((g["w"], -2 * h), (g["w"], g["h"] + 2 * h), dxfattribs={"layer": "STATIONS"})
    _dxf_frame(doc, msp, "Strip layout", d, rev.get("rev", ""), [("Strip", f"{g['h']:.1f} wide, pitch {g['pitch']:.1f}, {len(g['cells'])} stations")], "sheet_metal")
    return _dxf_bytes(doc)


def file(part_id: int, n: int | None, kind: str) -> tuple[bytes, str]:
    """(content, file name) of one stage file (n = None: strip.pdf, strip.dxf, all.pdf, all.zip)."""
    d, rev, b = stage_parts.for_part(part_id)
    if n and kind == "png":
        _stage(b, n)
        return stage_parts.picture(part_id, n), f"{d['part_code']}_stage{n:02d}_{KINDS[kind]}"
    return make(d, rev, b, n, kind)


def make(d, rev, b, n: int | None, kind: str) -> tuple[bytes, str]:
    """file() of a given build: the present one, or one kept with an earlier revision of the step (step_view)."""
    code = d["part_code"]
    if n is None:
        makes = {"strip.pdf": lambda: strip_pdf(d, rev, b), "strip.dxf": lambda: strip_dxf(d, rev, b), "all.pdf": lambda: all_pdf(d, rev, b), "all.zip": lambda: _zip(d, rev, b)}
        if kind not in makes:
            raise StageError(f"There is no stage drawing file '{kind}'.")
        return makes[kind](), f"{code}_{'strip_by_station' if kind.startswith('strip') else 'stage_drawings'}.{kind.split('.')[-1]}"
    makes = {"step": lambda: step(b, n), "input.step": lambda: step(b, n, "in"), "dxf": lambda: stage_dxf(d, rev, b, n), "pdf": lambda: stage_pdf(d, rev, b, n),
             "png": lambda: picture(b, n)}
    if kind not in makes:
        raise StageError(f"There is no stage drawing file '{kind}'.")
    _stage(b, n)
    return makes[kind](), f"{code}_stage{n:02d}_{KINDS[kind]}"


def _zip(d, rev, b) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{d['part_code']}_stage_drawings.pdf", all_pdf(d, rev, b))
        if b["strip"]:
            z.writestr(f"{d['part_code']}_strip_by_station.dxf", strip_dxf(d, rev, b))
        for s in b["stages"]:
            n = s["no"]
            f = f"Stage {n:02d}/"
            z.writestr(f + "goes_in.step", step(b, n, "in"))
            z.writestr(f + "comes_out.step", step(b, n))
            z.writestr(f + "drawing.dxf", stage_dxf(d, rev, b, n))
    return buf.getvalue()
