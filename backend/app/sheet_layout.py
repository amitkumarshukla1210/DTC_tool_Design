"""Sheet-metal tools II (roadmap stage 10): flat pattern, strip layout and the tool drawing pack.

    flat pattern   a flat part: its real outline and holes (planar face edges); a bent part: the developed
                   rectangle from the blank estimate (bend lines and hole positions need an unfolder, see README)
    strip layout   progressive die: blank turned both ways along the feed; pitch, bridge, edge, strip width,
                   stations, pilots and material utilisation from the Strip rules (master data)
    outputs        blank DXF, strip DXF, and a PDF pack: dimensioned blank, strip layout, simplified stage sketches
"""

from __future__ import annotations

import io
import math

import ezdxf
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

from . import formula, master_data, mould_db


def _drawn_bottom_holes(shape, l: float, w: float, t: float) -> list:
    """Holes of a drawn part's flat bottom placed on the blank about its centre, so the piercing die and its cost see them
    (a perforated filter, a grille, a panel with flanges). The bottom is the largest flat face square to the press direction
    (tool_design.draw_axis: the part may be modelled with its depth along X, Y or Z); only holes through the sheet count
    (rule: Parameters hole_*), so pressed ribs and beads in the bottom are not pierced."""
    try:
        from cadquery.occ_impl.geom import BoundBox
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from .tool_design import draw_axis, edge_face_map, through_holes
        from .unfold import _wire_pts
        axis = draw_axis(shape)
        k = "xyz".index(axis)
        u, v = [i for i in range(3) if i != k]                 # the two directions of the bottom
        faces = [f for f in shape.Faces() if f.geomType() == "PLANE" and abs(f.normalAt().toTuple()[k]) > 0.99 and f.innerWires()]
        if not faces:
            return []
        f = max(faces, key=lambda x: x.Area())
        found = through_holes(f, edge_face_map(shape), t, formed=True)
        if not found:
            return []
        box = Bnd_Box()                               # the exact box takes seconds on a curved part; only its centre is used
        BRepBndLib.Add_s(shape.wrapped, box, False)
        bb = BoundBox(box)
        c = bb.center.toTuple()
        ext = (bb.xlen, bb.ylen, bb.zlen)
        swap = (ext[u] >= ext[v]) != (l >= w)
        out = []
        for wi, _, pre, _ in found:
            if pre:                          # formed hole: pierced at its smallest diameter, then formed
                ctr, dia = pre[0].toTuple(), pre[1]
                ring = [tuple(ctr[i] + (dia / 2 * math.cos(a) if i == u else dia / 2 * math.sin(a) if i == v else 0)
                              for i in range(3)) for a in [2 * math.pi * q / 32 for q in range(33)]]
            else:
                ring = _wire_pts(wi)
            pts = [((p[v] - c[v], p[u] - c[u]) if swap else (p[u] - c[u], p[v] - c[v])) for p in ring]
            if len(pts) >= 3:
                h = [[round(x + l / 2, 3), round(y + w / 2, 3)] for x, y in pts]
                if all(0 < x < l and 0 < y < w for x, y in h):
                    out.append(h if h[0] == h[-1] else h + [h[0]])
        return out
    except Exception:                       # noqa: BLE001 - no holes rather than no flat pattern
        return []


def flat_pattern(shape, geometry: dict, blank: dict, thickness: float) -> dict:
    fp = _flat_pattern(shape, geometry, blank, thickness)
    if shape is not None:
        from .tool_design import flatten_ribs
        fp["ribs"] = flatten_ribs(shape, thickness)[1]["ribs"]
    return fp


def for_sequence(fp: dict, codes: list[str]) -> dict:
    """The flat pattern as the blank really is in this order of operations: when the bottom holes of a drawn part are pierced
    after the draw, the blank has no holes; they are kept in holes_after_draw for the piercing die and the checks."""
    from .sheet_tools import after_draw
    if not fp.get("drawn") or not fp.get("holes") or not after_draw(codes):
        return fp
    return dict(fp, holes=[], holes_after_draw=fp["holes"], area_mm2=fp["length_mm"] * fp["width_mm"],
                method=fp["method"].replace("placed on the blank", "pierced after the draw (the blank has none)"))


def _flat_pattern(shape, geometry: dict, blank: dict, thickness: float) -> dict:
    """Outline and holes (mm, origin at the lower-left of the blank)."""
    b = geometry["bbox_mm"]
    flat = (geometry.get("bend_count") or 0) == 0 and b["height"] <= thickness * 1.05
    if shape is not None:
        # stage 77b: pressed ribs / beads and formed holes are formed, not bent: unfolded as bends they gave one bending
        # die per rib wall. The flat pattern is the part with them filled flat (formed holes pierced at their smallest Ø).
        from .tool_design import flatten_ribs
        filled, rib = flatten_ribs(shape, thickness)
        if filled is not shape:
            shape = filled
            fb = filled.BoundingBox()
            flat = min(fb.xlen, fb.ylen, fb.zlen) <= thickness * 1.05
    if flat:
        face = max((f for f in shape.Faces() if f.geomType() == "PLANE"), key=lambda f: f.Area(), default=None)
        if face is not None:
            n = face.normalAt()
            drop = max(range(3), key=lambda i: abs((n.x, n.y, n.z)[i]))
            keep = [i for i in range(3) if i != drop]
            lines = []
            for e in face.Edges():
                pts = [e.positionAt(k / 24) for k in range(25)]
                # snapped to 0.0001 mm: the end of a closed circle comes back 1e-14 off its start, and an open ring makes
                # polygonize drop the hole (no piercing punch / die opening for round holes)
                lines.append(LineString([(round(p.toTuple()[keep[0]], 4) + 0.0, round(p.toTuple()[keep[1]], 4) + 0.0) for p in pts]))
            polys = sorted(polygonize(unary_union(lines)), key=lambda p: -p.area)
            if polys:
                outer = Polygon(polys[0].exterior)          # polygonize returns the face with its holes cut out
                holes = [p for p in polys[1:] if outer.contains(p)]
                x0, y0, _, _ = outer.bounds
                mv = lambda poly: [[round(x - x0, 3), round(y - y0, 3)] for x, y in poly.exterior.coords]
                if outer.bounds[2] - outer.bounds[0] < outer.bounds[3] - outer.bounds[1]:   # long side along X
                    mv2 = lambda poly: [[y, x] for x, y in mv(poly)]
                else:
                    mv2 = mv
                o = mv2(outer)
                return {"method": "flat part: real outline from the 3D model", "outline": o, "holes": [mv2(h) for h in holes],
                        "length_mm": max(p[0] for p in o), "width_mm": max(p[1] for p in o),
                        "area_mm2": outer.area - sum(h.area for h in holes)}
    from .geometry import drawn_share
    drawn = shape is not None and drawn_share(shape) > (master_data.parameters("sheet_metal").get("drawn_min_share") or 0.001)
    if not flat and shape is not None and not drawn:
        from .unfold import UnfoldError, unfold
        k = (mould_db.design_rules("sheet_metal").get("k_factor") or {}).get("value") or 0.33
        try:
            u = unfold(shape, thickness, k)
            return {"method": f"bent part unfolded from the 3D model (k-factor {k:g}): real outline, holes and bend lines",
                    "outline": u["outline"], "holes": u["holes"], "bends": u["bends"], "frame": u["frame"], "length_mm": u["length_mm"],
                    "width_mm": u["width_mm"], "area_mm2": u["area_mm2"]}
        except (UnfoldError, ValueError, IndexError, ZeroDivisionError):
            pass
    l, w = blank["length"], blank["width"]
    if drawn:
        holes = _drawn_bottom_holes(shape, l, w, thickness)
        return {"method": f"drawn part: {blank.get('method') or 'developed blank'} (blank before drawing; trimmed after)"
                          + (f"; {len(holes)} holes of the flat bottom placed on the blank" if holes else ""),
                "outline": [[0, 0], [l, 0], [l, w], [0, w], [0, 0]], "holes": holes, "length_mm": l, "width_mm": w,
                "area_mm2": l * w - sum(Polygon(h).area for h in holes), "drawn": True}
    return {"method": f"bent part: {blank.get('method') or 'developed rectangle'} (no bend lines or hole positions drawn)",
            "outline": [[0, 0], [l, 0], [l, w], [0, w], [0, 0]], "holes": [], "length_mm": l, "width_mm": w, "area_mm2": l * w}


def strip_variant(fp: dict, feed_len: float, across: float, ops: int, t: float, sheet: dict, net_area: float | None = None) -> dict:
    params = master_data.parameters("sheet_metal")
    env = {k: float(v) for k, v in params.items() if isinstance(v, (int, float))}
    # stage 74: utilisation = part net area (3D volume ÷ thickness) ÷ strip area per part, as the RM cost's material yield
    env |= {"t": t, "feed_len": feed_len, "across_w": across, "part_area": net_area or fp["area_mm2"], "operation_count": ops,
            "blank_l": fp["length_mm"], "blank_w": fp["width_mm"], "progressive": 1.0}   # the strip layout is the progressive strip
    steps = []
    for r in sorted(mould_db.tables()["strip_rules"], key=lambda r: r["step"]):
        env[r["name"]] = float(formula.evaluate(r["formula"], env))
        steps.append({"name": r["name"], "label": r["label"], "formula": r["formula"], "unit": r["unit"], "value": env[r["name"]],
                      "is_example": r["is_example"]})
    return {"feed": "along the blank length" if feed_len == fp["length_mm"] else "along the blank width", "values": env, "steps": steps}


def strip_layout(fp: dict, t: float, ops: int, net_area: float | None = None, codes: list | None = None,
                 mode: str = "progressive") -> dict:
    """Both feed directions, the better one first. With the operation codes the station count is the designed one
    (stage 75: station_plan - pierce + pilot holes, notch, one forming station per bend group, cut-off).
    mode = the part's tool type: the strip width limit is a problem only for a progressive die; a part on stage dies
    (multi_stage) is blanked first, so a wide progressive strip is only a note (it said "use multi-stage" to a
    multi-stage part before)."""
    plan = None
    if codes is not None:
        from . import station_plan
        plan = station_plan.progressive(fp, codes)
        ops = plan["count"]
    a = strip_variant(fp, fp["length_mm"], fp["width_mm"], ops, t, {}, net_area)
    b = strip_variant(fp, fp["width_mm"], fp["length_mm"], ops, t, {}, net_area)
    best, other = sorted((a, b), key=lambda v: -v["values"]["utilisation_pct"])
    mx = master_data.parameters("sheet_metal").get("strip_max_width_mm")
    problems, notes = [], []
    if mx and best["values"]["strip_width_mm"] > mx:
        if mode == "multi_stage":
            notes.append(f"A progressive strip would be {best['values']['strip_width_mm']:.0f} mm wide, above the line limit of "
                         f"{mx:g} mm (Parameters → strip_max_width_mm). This part runs on stage dies (blank first), so the limit "
                         "does not stop it.")
        else:
            problems.append(f"Strip width {best['values']['strip_width_mm']:.0f} mm is above the limit of {mx:g} mm "
                            "(Parameters → strip_max_width_mm): use stage dies (multi-stage) or a wider line.")
    out = {"best": best, "other": other, "problems": problems, "notes": notes,
           "is_example": any(s["is_example"] for s in best["steps"])}
    if plan is not None:
        from . import station_plan
        out |= {"designed_operations": ops, "station_names": [s["name"] for s in plan["stations"]], "bend_groups": plan["groups"],
                "bend_rows": [{"i": f["i"], "span_mm": round(f["span"][1] - f["span"][0], 2), "flange_mm": round(f["length_mm"], 2),
                               **({"tab": True} if fp["bends"][f["i"]].get("region") else {})}
                              for f in station_plan.flanges(fp)]}
        from . import die_club
        out["club_facts"] = die_club.facts(fp)                    # what the clubbing rule of the stage dies needs
    return out


def _place(outline, dx, dy, rot=False):
    return [[(y if rot else x) + dx, (x if rot else y) + dy] for x, y in outline]


def blank_dxf(fp: dict, part_code: str) -> bytes:
    doc = ezdxf.new("R2010")
    doc.layers.add("CUT", color=7)
    doc.layers.add("DIM", color=3)
    msp = doc.modelspace()
    msp.add_lwpolyline(fp["outline"], close=True, dxfattribs={"layer": "CUT"})
    for h in fp["holes"]:
        msp.add_lwpolyline(h, close=True, dxfattribs={"layer": "CUT"})
    if fp.get("bends"):
        doc.layers.add("BEND", color=1, linetype="DASHED")
        for b in fp["bends"]:
            msp.add_line(b["line"][0], b["line"][1], dxfattribs={"layer": "BEND"})
            msp.add_text(f"BEND {'UP' if b['up'] > 0 else 'DOWN'} {b['angle_deg']:g}° R{b['inner_radius_mm']:g}",
                         dxfattribs={"layer": "BEND", "height": 2.5}).set_placement((b["line"][0][0] + 1, b["line"][0][1] + 2))
    msp.add_linear_dim(base=(0, -12), p1=(0, 0), p2=(fp["length_mm"], 0), dimstyle="EZDXF").render()
    msp.add_linear_dim(base=(-12, 0), p1=(0, 0), p2=(0, fp["width_mm"]), angle=90, dimstyle="EZDXF").render()
    msp.add_text(f"{part_code} blank", dxfattribs={"layer": "DIM", "height": 4}).set_placement((0, fp["width_mm"] + 8))
    from .drawings import _dxf_frame
    _dxf_frame(doc, msp, "Blank", {"part_code": part_code, "name": ""}, "",
               [("Blank", f"{fp['length_mm']:.2f} x {fp['width_mm']:.2f} mm"), ("Flat pattern", fp["method"][:60])], "sheet_metal")
    return _dxf_bytes(doc)


def _dxf_bytes(doc) -> bytes:
    s = io.StringIO()
    doc.write(s)
    return s.getvalue().encode()


def strip_cells(fp: dict, sl: dict, count: int = 5):
    """Blank positions along the strip (first `count` stations of parts), turned when the feed is along the width."""
    v = sl["best"]["values"]
    rot = sl["best"]["feed"].endswith("width")
    return [_place(fp["outline"], i * v["pitch_mm"] + v["bridge_mm"] / 2, v["edge_mm"], rot) for i in range(count)], \
           [[_place(h, i * v["pitch_mm"] + v["bridge_mm"] / 2, v["edge_mm"], rot) for h in fp["holes"]] for i in range(count)]


def strip_dxf(fp: dict, sl: dict, part_code: str) -> bytes:
    v = sl["best"]["values"]
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    n = int(v["stations"])
    msp.add_lwpolyline([(0, 0), (n * v["pitch_mm"], 0), (n * v["pitch_mm"], v["strip_width_mm"]), (0, v["strip_width_mm"])], close=True)
    outs, holes = strip_cells(fp, sl, n)
    for o, hs in zip(outs, holes):
        msp.add_lwpolyline(o, close=True)
        for h in hs:
            msp.add_lwpolyline(h, close=True)
    for i in range(n + 1):
        msp.add_circle((i * v["pitch_mm"], v["edge_mm"] / 2 + 0.0), v["pilot_dia_mm"] / 2)
    msp.add_linear_dim(base=(0, -14), p1=(0, 0), p2=(v["pitch_mm"], 0), dimstyle="EZDXF").render()
    msp.add_linear_dim(base=(-14, 0), p1=(0, 0), p2=(0, v["strip_width_mm"]), angle=90, dimstyle="EZDXF").render()
    msp.add_text(f"{part_code} strip, feed {sl['best']['feed']}, pitch {v['pitch_mm']:.1f}", dxfattribs={"height": 4}).set_placement((0, v["strip_width_mm"] + 8))
    from .drawings import _dxf_frame
    _dxf_frame(doc, msp, "Strip layout", {"part_code": part_code, "name": ""}, "",
               [("Pitch", f"{v['pitch_mm']:.2f} mm"), ("Strip width", f"{v['strip_width_mm']:.2f} mm")], "sheet_metal")
    return _dxf_bytes(doc)


def pack_pdf(fp: dict, sl: dict, res: dict, part: dict, rev: str) -> bytes:
    """Tool drawing pack: dimensioned blank, strip layout, simplified stage sketches, forces."""
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer
    from .pdf_report import _example_banner, _table, _theme
    theme = _theme()
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=8, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    W, H = 255 * mm, 120 * mm

    def drawing(polys_list, extent_w, extent_h, dims=()):
        sc = min((W - 30 * mm) / extent_w, (H - 30 * mm) / extent_h)
        d = Drawing(W, H)
        ox, oy = 18 * mm, 16 * mm
        for poly in polys_list:
            d.add(PolyLine([c for x, y in poly for c in (ox + x * sc, oy + y * sc)], strokeColor=theme["ink"], strokeWidth=0.8))
        for (x1, y1, x2, y2, label, off) in dims:
            horizontal = y1 == y2
            if horizontal:
                y = oy + y1 * sc - off
                d.add(Line(ox + x1 * sc, y, ox + x2 * sc, y, strokeColor=theme["brand"]))
                d.add(String((ox + (x1 + x2) / 2 * sc), y - 9, label, fontSize=7, textAnchor="middle", fillColor=theme["brand"]))
            else:
                x = ox + x1 * sc - off
                d.add(Line(x, oy + y1 * sc, x, oy + y2 * sc, strokeColor=theme["brand"]))
                d.add(String(x - 3, oy + (y1 + y2) / 2 * sc, label, fontSize=7, textAnchor="end", fillColor=theme["brand"]))
        return d

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f"Design to Cost — Tool pack {part['part_code']}", author="Design to Cost")
    head = [Paragraph("SHEET-METAL TOOL PACK", ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8)),
            Paragraph(f"{part['part_code']} · {part['name']}", h1),
            Paragraph(f"Rev {rev} · {res['material']} · thickness {res['features']['t']:g} mm · {fp['method']}", note)]
    if res["is_example"] or sl["is_example"]:
        head += [Spacer(1, 2 * mm), _example_banner(ss, "Sheet rules and Strip rules are EXAMPLE values.")]
    holes_txt = ", ".join(f"Ø{math.sqrt(4 * Polygon(h).area / math.pi):.1f}" for h in fp["holes"][:12]) or "none drawn"
    story = head + [Paragraph("1 · Blank (flat pattern)", h2),
        drawing([fp["outline"]] + fp["holes"], fp["length_mm"], fp["width_mm"],
                [(0, 0, fp["length_mm"], 0, f"{fp['length_mm']:.1f}", 8), (0, 0, 0, fp["width_mm"], f"{fp['width_mm']:.1f}", 8)]),
        Paragraph(f"Blank {fp['length_mm']:.1f} × {fp['width_mm']:.1f} mm, area {fp['area_mm2']:.0f} mm², holes: {holes_txt}.", note), PageBreak()]
    v = sl["best"]["values"]
    n = int(v["stations"])
    outs, hs = strip_cells(fp, sl, min(n, 6))
    strip = [[(0, 0), (n * v["pitch_mm"], 0), (n * v["pitch_mm"], v["strip_width_mm"]), (0, v["strip_width_mm"]), (0, 0)]] + outs + [h for g in hs for h in g]
    story += [Paragraph("2 · Progressive strip layout", h2),
        drawing(strip, n * v["pitch_mm"], v["strip_width_mm"],
                [(0, 0, v["pitch_mm"], 0, f"pitch {v['pitch_mm']:.1f}", 8), (0, 0, 0, v["strip_width_mm"], f"width {v['strip_width_mm']:.1f}", 8)]),
        _table([["Item", "Value"], ["Feed", sl["best"]["feed"]], ["Pitch (mm)", f"{v['pitch_mm']:.2f}"], ["Bridge (mm)", f"{v['bridge_mm']:.2f}"],
                ["Edge margin (mm)", f"{v['edge_mm']:.2f}"], ["Strip width (mm)", f"{v['strip_width_mm']:.2f}"], ["Stations", f"{n}"],
                ["Pilots", f"{int(v['pilots'])} × Ø{v['pilot_dia_mm']:.1f}"], ["Material utilisation (%)", f"{v['utilisation_pct']:.1f}"],
                ["Other feed direction utilisation (%)", f"{sl['other']['values']['utilisation_pct']:.1f}"]], theme, [80 * mm, 60 * mm])]
    for p in sl["problems"]:
        story.append(Paragraph(f"<font color='#374151'>■</font> {p}", ss["Normal"]))
    for p in sl.get("notes") or []:
        story.append(Paragraph(p, ss["Normal"]))
    story += [PageBreak(), Paragraph("3 · Stages (simplified sketches)", h2)]
    ew, eh = 85 * mm, 55 * mm
    sketches, pierced = [], False
    for o in res["operations"]:
        pierced = pierced or o["code"] == "pierce"
        sc = min((ew - 10 * mm) / fp["length_mm"], (eh - 18 * mm) / fp["width_mm"])
        d = Drawing(ew, eh)
        for poly in [fp["outline"]] + (fp["holes"] if pierced else []):
            d.add(PolyLine([c for x, y in poly for c in (5 * mm + x * sc, 5 * mm + y * sc)], strokeColor=theme["ink"], strokeWidth=0.7))
        d.add(String(5 * mm, eh - 8 * mm, f"{o['n']} · {o['name']}", fontSize=8, fillColor=theme["brand"]))
        sketches.append(d)
    from reportlab.platypus import Table
    rows = [sketches[i:i + 3] for i in range(0, len(sketches), 3)]
    if rows:
        story.append(Table(rows))
    story += [Spacer(1, 3 * mm), _table([["#", "Operation", "Force (t)", "Stage weight (g)"]] +
              [[str(o["n"]), o["name"], f"{o['force_t']:.1f}", f"{o['stage_weight_g']:.1f}"] for o in res["operations"]], theme, [15 * mm, 80 * mm, 30 * mm, 40 * mm])]
    if res.get("stage_dies") and res["mode"] != "progressive":
        story += [Spacer(1, 3 * mm), Paragraph("4 · Dies: which operations are made together", h2),
                  _table([["Die", "Force × safety (t)", "Press"]] + [[Paragraph(d["name"], note), f"{d['design_force_t']:.1f}", d["press"]["machine_id"] or "none large enough"]
                                                                     for d in res["stage_dies"]], theme, [120 * mm, 40 * mm, 40 * mm]), Spacer(1, 2 * mm),
                  _table([["Together?", "Result", "Why"]] + [[Paragraph(c["what"], note), c["result"], Paragraph(c["why"], note)] for c in res.get("clubbing") or []],
                         theme, [60 * mm, 30 * mm, 140 * mm])]
    story.append(Paragraph("Bend and draw stages are shown as the flat blank: the sketches are not formed-shape drawings.", note))
    from . import drawing_data, drawing_style
    rel, hist = drawing_data.meta_of(part)          # stage 31: logo, release date, approved by, projection, revision history
    story += [Spacer(1, 3 * mm), drawing_style.pdf_title_block(269 * mm, [("Part", f"{part['part_code']} {part.get('name', '')}"),
              ("Material", res.get("material", "")), ("Thickness", f"{res['features']['t']:g} mm"), ("Feed", sl["best"]["feed"])],
              "sheet_metal", "as shown", "1 / 1", f"{part['part_code']}-STRIP", rev, None, rel, hist)]
    doc.build(story)
    return buf.getvalue()


def turned(fp: dict) -> dict:
    """The flat pattern turned 90° (counter-clockwise; a rotation, not a mirror) so its width runs along the feed - for a
    progressive die whose strip layout feeds the blank width first (stage 74c: the die design used the unturned blank,
    so the stations overlapped)."""
    L = fp["length_mm"]
    rot = lambda p: [round(p[1], 3), round(L - p[0], 3)]
    out = dict(fp, outline=[rot(p) for p in fp["outline"]], holes=[[rot(p) for p in h] for h in fp.get("holes") or []],
               length_mm=fp["width_mm"], width_mm=L)
    if fp.get("bends"):
        out["bends"] = [dict(b, line=[rot(p) for p in b["line"]], far_side=rot(b["far_side"]),
                             **{k: [rot(p) for p in b[k]] for k in ("own", "region") if b.get(k)}) if b.get("line") else dict(b)
                        for b in fp["bends"]]
    if fp.get("formed"):
        from . import die_forms
        out["formed"] = die_forms.turned(fp["formed"], L)
    out["turned"] = True
    return out
