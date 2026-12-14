"""PDF exports in the Design to Cost style (ReportLab; colours read from the theme file)."""

from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .trace import EXAMPLE_WARNING

ROOT = Path(__file__).resolve().parents[2]


def _theme() -> dict:
    css = (ROOT / "theme" / "dtc-theme.css").read_text(encoding="utf-8")
    get = lambda n: colors.HexColor(re.search(rf"--{n}:\s*(#[0-9a-fA-F]{{6}})", css).group(1))
    return {k: get(v) for k, v in {"ink": "ink", "brand": "brand-dark", "head": "table-head-dark",
                                   "head_text": "table-head-dark-text", "alt": "table-row-alt",
                                   "calc": "calc-cell-bg", "grey": "grey", "border": "grey-border"}.items()}


def _example_banner(ss, detail: str = "") -> Table:
    """Dark grey warning box (white text) for a cost that uses EXAMPLE rates."""
    text = f"<font color='#ffffff'><b>{EXAMPLE_WARNING}</b></font>" + (f"<br/><font color='#ffffff' size=7>{detail}</font>" if detail else "")
    t = Table([[Paragraph(text, ss["Normal"])]], colWidths=[None])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#374151")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


def _table(rows, theme, widths=None, total_rows=()):
    t = Table(rows, colWidths=widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), theme["head"]),
        ("TEXTCOLOR", (0, 0), (-1, 0), theme["head_text"]),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("GRID", (0, 0), (-1, -1), 0.25, theme["border"]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
    ]
    for i in range(1, len(rows)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), theme["alt"]))
    for i in total_rows:
        style += [("FONTNAME", (0, i), (-1, i), "Helvetica-Bold"), ("LINEABOVE", (0, i), (-1, i), 1, theme["head"])]
    t.setStyle(TableStyle(style))
    return t


def _money(v):
    return "—" if v is None else f"INR {v:,.0f}"


def dashboard_pdf(d: dict) -> bytes:
    theme = _theme()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Design to Cost — {d['project']['code']} project summary", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    kicker = ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8, leading=10)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=10, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    p = d["project"]
    logo = ROOT / "theme" / "logo.png"
    head = Table([[Image(str(logo), 11 * mm, 11 * mm) if logo.exists() else "",
                   Paragraph("<b>Design to Cost</b><br/><font size=7 color='#6b7683'>PART COST ESTIMATOR</font>", ss["Normal"]),
                   Paragraph(f"<font size=7 color='#6b7683'>{date.today().isoformat()}</font>", ss["Normal"])]],
                 colWidths=[14 * mm, 120 * mm, None])
    story = [head, Spacer(1, 4 * mm), Paragraph("PROJECT SUMMARY", kicker),
             Paragraph(f"{p['code']} · {p['name']}", h1),
             Paragraph(f"Customer: {p.get('customer') or '—'} · CAPEX budget: {_money(p.get('capex_budget_inr'))}", note)]
    if (d.get("scope") or {}).get("limited"):                       # stage 40: only the user's tool groups
        story.append(Paragraph(f"<b>{d['scope']['note']}</b>", note))
    if any(v.get("rm_is_example") for v in d["variants"]) or d["capex"].get("tool_is_example"):
        what = [w for w, on in (("the RM cost of at least one variant", any(v.get("rm_is_example") for v in d["variants"])),
                                ("the tool CAPEX", d["capex"].get("tool_is_example"))) if on]
        story += [Spacer(1, 2 * mm), _example_banner(ss, " and ".join(what).capitalize() + " includes EXAMPLE values.")]

    story += [Paragraph("Parts", h2), _table([
        ["Parts", "File missing", "With target cost", "Open corrections"],
        [d["parts_total"], d["file_missing"], d["parts_with_target"], d["open_corrections"]]], theme)]
    story += [Paragraph("Status", h2), _table([["Status", "Parts"]] + [[s["name"], s["count"]] for s in d["status"]], theme,
                                              [80 * mm, 30 * mm])]
    story += [Paragraph("Variants", h2), _table(
        [["Variant", "Name", "Annual volume", "BOM lines", "Unique parts", "Target BOM cost", "RM cost (costed parts)",
          "Parts without RM", "BOM cost (costed)"]] +
        [[v["code"], v["name"], f"{v['annual_volume']:,}" if v["annual_volume"] else "—", v["bom_lines"], v["unique_parts"],
          _money(v["target_bom_cost_inr"]), _money(v.get("rm_cost_inr")), v.get("rm_parts_missing", 0),
          _money(v["bom_cost_inr"])] for v in d["variants"]], theme)]
    story += [Paragraph("CAPEX", h2), _table(
        [["", "INR"], ["Budget", _money(d["capex"]["budget_inr"])],
         [f"Tools & moulds ({d['capex'].get('tool_parts_costed', 0)} parts costed, "
          f"{d['capex'].get('tool_parts_missing', 0)} without tool cost)", _money(d["capex"]["tool_cost_inr"])],
         ["Tools as % of budget", "—" if d["capex"].get("tool_share_of_budget_pct") is None
          else f"{d['capex']['tool_share_of_budget_pct']} %"],
         ["Machines (costed)", _money(d["capex"]["machine_cost_inr"])]], theme, [110 * mm, 50 * mm])]
    if d["capex"].get("tool_note"):
        story += [Paragraph(d["capex"]["tool_note"], note)]
    story += [Spacer(1, 4 * mm), Paragraph(d["not_costed_note"], note), Spacer(1, 2 * mm),
              Paragraph("© Design to Cost", note)]
    doc.build(story)
    return buf.getvalue()


def rm_cost_pdf(part: dict, tr: dict) -> bytes:
    """RM cost sheet of one part: result, every step with its formula, every input with its source, rate versions."""
    from .trace import source_text
    theme = _theme()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Design to Cost — RM cost {part['part_code']}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    kicker = ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8, leading=10)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=10, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.5, leading=9)
    wrap = lambda t: Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), cell)
    num = lambda v: f"{v:,.4f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.0f}"
    cur = tr["currency"]
    example = any(x.get("is_example") for x in tr["rates_used"])
    logo = ROOT / "theme" / "logo.png"
    head = Table([[Image(str(logo), 11 * mm, 11 * mm) if logo.exists() else "",
                   Paragraph("<b>Design to Cost</b><br/><font size=7 color='#6b7683'>PART COST ESTIMATOR</font>", ss["Normal"]),
                   Paragraph(f"<font size=7 color='#6b7683'>{date.today().isoformat()}</font>", ss["Normal"])]],
                 colWidths=[14 * mm, 120 * mm, None])
    story = [head, Spacer(1, 4 * mm), Paragraph("RAW-MATERIAL COST SHEET", kicker),
             Paragraph(f"{part['part_code']} · {part['name']}", h1),
             Paragraph(f"Rev {tr.get('revision', {}).get('rev', '—')} · {tr['material']} · {tr['country']} · costing month "
                       f"{tr['as_of']} · " + (f"version {tr['version']}" if tr["version"] else "live preview, not stored"), note)]
    if example:
        story += [Spacer(1, 2 * mm), _example_banner(ss, "Replace the EXAMPLE rates marked below on the Rates page first.")]
    story += [Paragraph("Result", h2), _table([
        ["", cur, "INR"], ["Net RM cost per part", num(tr["value"]), num(tr["value_inr"])]], theme, [90 * mm, 40 * mm, 40 * mm], [1])]
    steps = [[wrap(n["label"]), wrap(n["formula"]), num(n["value"]), n["unit"]] for n in tr["nodes"].values()
             if n["kind"] == "calculated"]
    story += [Paragraph("Steps and formulas", h2), _table([["Step", "Formula", "Value", "Unit"]] + steps, theme,
                                                          [60 * mm, 110 * mm, 30 * mm, 25 * mm])]
    inputs = [[wrap(n["label"]), num(n["value"]), n["unit"], wrap(source_text(n))] for n in tr["nodes"].values()
              if n["kind"] == "input"]
    story += [Paragraph("Inputs and where each comes from", h2), _table([["Input", "Value", "Unit", "Comes from"]] + inputs,
                                                                          theme, [60 * mm, 25 * mm, 22 * mm, 118 * mm])]
    used = [[x["id"], f"{x['category']} / {x['item']}", x["country"], x["month"], num(x["value"]), x["unit"], x["status"],
             x["approved_by"], "EXAMPLE" if x.get("is_example") else ""] for x in tr["rates_used"]]
    story += [Paragraph("Rate versions used (the report can be reproduced with these)", h2), _table(
        [["Id", "Rate", "Country", "Month", "Value", "Unit", "Status", "Approved by", ""]] + used, theme)]
    story += [Spacer(1, 4 * mm), Paragraph("© Design to Cost", note)]
    doc.build(story)
    return buf.getvalue()


def tool_cost_pdf(tr: dict, part: dict | None = None, die: str | None = None) -> bytes:
    """Tool cost sheet of one mould / die: result, cost build-up, BOM & processes, steps, inputs with sources, rates.
    Sheet-metal dies: a dies summary and one section (page) per die (stage-wise); `die` = one die only."""
    from .tool_cost import examples
    from .trace import source_text
    theme = _theme()
    buf = io.BytesIO()
    title = part["part_code"] if part else "Estimate"
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Design to Cost — Tool cost {title}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    kicker = ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8, leading=10)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=10, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.5, leading=9)
    wrap = lambda t: Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), cell)
    num = lambda v: "—" if v is None else (f"{v:,.4f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.0f}")
    cur, nodes = tr["currency"], tr["nodes"]
    ex = tr.get("example") or examples(tr)
    logo = ROOT / "theme" / "logo.png"
    head = Table([[Image(str(logo), 11 * mm, 11 * mm) if logo.exists() else "",
                   Paragraph("<b>Design to Cost</b><br/><font size=7 color='#6b7683'>PART COST ESTIMATOR</font>", ss["Normal"]),
                   Paragraph(f"<font size=7 color='#6b7683'>{date.today().isoformat()}</font>", ss["Normal"])]],
                 colWidths=[14 * mm, 120 * mm, None])
    b = tr["base"]
    machine = (tr["trial"]["machine"] or {}).get("machine_id", "missing")
    story = [head, Spacer(1, 4 * mm), Paragraph("TOOL COST SHEET", kicker),
             Paragraph(f"{part['part_code']} · {part['name']}" if part else "Tool cost estimate", h1),
             Paragraph((f"Rev {tr.get('revision', {}).get('rev', '—')} · " if part else "")
                       + f"{tr['part_type'].replace('_', ' ')} · {tr['cavities']} cavities · base {b['series']} {b['size_code']} · "
                       f"try-out on {machine} · tool country {tr['country']} · costing month {tr['as_of']} · "
                       + (f"version {tr['version']}" if tr.get("version") else "live preview, not stored"), note)]
    if ex["any"]:
        story += [Spacer(1, 2 * mm), _example_banner(ss, ex["detail"])]
    dies = tr.get("dies") or []
    if die:
        dies = [d for d in dies if d["key"] == die]
        if not dies:
            raise ValueError(f"There is no die '{die}' in this tool cost.")
    if dies:
        rows = [[wrap(d["name"]), wrap(", ".join(d["op_names"])), wrap(f"{d['base']['series']} {d['base']['size_code']} · {d['base'].get('material') or ''}"),
                 f"{d['die_plate']['die_l']:.0f} × {d['die_plate']['die_w']:.0f} × {d['die_plate']['die_h']:.0f}",
                 wrap(f"{(d['press'] or {}).get('machine_id') or 'none'} ({d['force_t']:.1f} t)"), num(d["value"]), num(d["value_inr"]),
                 num(d.get("capex_inr"))] for d in dies]
        story += [Paragraph("Dies, stage-wise" + (f" · {dies[0]['name']}" if die else ""), h2), _table(
            [["Die", "Operations", "Die set · plate material", "Die plate L × W × H (mm)", "Press (force)", f"Tool cost ({cur})",
              "Tool cost INR", "CAPEX INR"]] + rows, theme, [40 * mm, 40 * mm, 48 * mm, 34 * mm, 32 * mm, 26 * mm, 26 * mm, 26 * mm])]
        for d in dies:
            lines = [l for l in tr["lines"] if l.get("die_key") == d["key"]]
            story += [PageBreak(), Paragraph(f"STAGE {tr['dies'].index(d) + 1} OF {len(tr['dies'])}", kicker),
                      Paragraph(f"{d['name']} · {', '.join(d['op_names'])}", h1),
                      Paragraph(f"Work area {d['work_note']} · die plate {d['die_plate']['die_l']:.0f} × {d['die_plate']['die_w']:.0f} × "
                                f"{d['die_plate']['die_h']:.0f} mm · die set {d['base']['series']} {d['base']['size_code']} "
                                f"({d['base'].get('material') or '—'}) · press {(d['press'] or {}).get('machine_id') or 'none'} for "
                                f"{d['force_t']:.1f} t · tool cost {num(d['value'])} {cur} = {num(d['value_inr'])} INR", note),
                      Paragraph("Bill of material", h2), _table(
                          [["Element", "Category", "Qty", "Grade", "Make", "Standard part / part no.", "Weight each (kg)", "Line total"]] +
                          [[wrap(l["element"] + (" •" if l["is_example"] else "")), l["category"].replace("_", " "), num(l["quantity"]),
                            wrap(l.get("grade") or ""), wrap(l.get("make") or ""),
                            wrap(" ".join(x for x in (l.get("std_part") or "", l.get("part_number") or "") if x)),
                            f"{l['weight_each_kg']:,.2f}" if l["weight_each_kg"] else "", f"{l['total']:,.0f}"] for l in lines],
                          theme, [60 * mm, 22 * mm, 14 * mm, 36 * mm, 34 * mm, 40 * mm, 24 * mm, 26 * mm])]
        if die:
            story += [Spacer(1, 4 * mm), Paragraph("© Design to Cost", note)]
            doc.build(story)
            return buf.getvalue()
        story += [PageBreak()]
    story += [Paragraph("Result", h2), _table([
        ["", cur, "INR"], ["Tool cost per tool", num(tr["value"]), num(tr["value_inr"])],
        [f"Tool CAPEX ({tr['tools_count']} tools over the programme)", num(tr.get("capex")), num(tr.get("capex_inr"))]],
        theme, [110 * mm, 40 * mm, 40 * mm], [1])]
    build = [[wrap(nodes[g["node"]]["label"]), "Σ BOM lines of the group", num(nodes[g["node"]]["value"]), cur] for g in tr["groups"]]
    build += [[wrap(nodes[s["node"]]["label"]), wrap(nodes[s["node"]]["formula"]), num(nodes[s["node"]]["value"]),
               nodes[s["node"]]["unit"]] for s in tr["steps"]]
    story += [Paragraph("Cost build-up (process-wise, then trial, overhead, profit, packing, transport, warranty)", h2),
              _table([["Step", "Formula", "Value", "Unit"]] + build, theme, [70 * mm, 110 * mm, 30 * mm, 25 * mm],
                     [1 + len(tr["groups"]) + i for i, s in enumerate(tr["steps"]) if s["is_result"]])]
    bom = [[wrap(l["element"] + (" •" if l["is_example"] else "")), l["category"].replace("_", " "), num(l["quantity"]),
            wrap(l["material"]), num(l["material_cost"]) if l["material_cost"] else "", num(l["bought_out_cost"]) if l["bought_out_cost"] else "",
            wrap(l["process"]), num(l["hours"]) if l["hours"] else (num(l["amount"]) if l["amount"] else ""),
            num(l["process_cost"]) if l["process_cost"] else "", num(l["total"])] for l in tr["lines"]]
    story += [Paragraph(f"BOM & processes ({cur}; • = EXAMPLE master-data row)", h2), _table(
        [["Element", "Category", "Qty", "Steel", "Steel cost", "Bought-out", "Process", "Hours / amount", "Process cost",
          "Line total"]] + bom, theme, [52 * mm, 20 * mm, 14 * mm, 28 * mm, 22 * mm, 22 * mm, 38 * mm, 22 * mm, 22 * mm, 24 * mm])]
    steps = [[wrap(n["label"]), wrap(n["formula"]), num(n["value"]), n["unit"]] for n in nodes.values() if n["kind"] == "calculated"]
    story += [Paragraph("Every step and formula", h2), _table([["Step", "Formula", "Value", "Unit"]] + steps, theme,
                                                              [70 * mm, 110 * mm, 30 * mm, 25 * mm])]
    inputs = [[wrap(n["label"]), num(n["value"]), n["unit"], wrap(source_text(n))] for n in nodes.values() if n["kind"] == "input"]
    story += [Paragraph("Inputs and where each comes from", h2), _table([["Input", "Value", "Unit", "Comes from"]] + inputs,
                                                                          theme, [70 * mm, 25 * mm, 22 * mm, 118 * mm])]
    used = [[x["id"], f"{x['category']} / {x['item']}", x["country"], x["month"], num(x["value"]), x["unit"], x["status"],
             x["approved_by"], "EXAMPLE" if x.get("is_example") else ""] for x in tr["rates_used"]]
    story += [Paragraph("Rate versions used (the report can be reproduced with these)", h2), _table(
        [["Id", "Rate", "Country", "Month", "Value", "Unit", "Status", "Approved by", ""]] + used, theme)]
    if ex["rows"]:
        story += [Paragraph("Master-data rows still marked EXAMPLE", h2), Paragraph(", ".join(ex["rows"]), note)]
    story += [Spacer(1, 4 * mm), Paragraph("© Design to Cost", note)]
    doc.build(story)
    return buf.getvalue()


def simulation_pdf(res: dict, pictures: list, part: dict, rev: str) -> bytes:
    """Simulation & analysis report: corrections required, coloured maps, results with their formulas."""
    theme = _theme()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f"Design to Cost — Simulation {part['part_code']}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=10, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.5, leading=9)
    wrap = lambda t: Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), cell)
    m = res["machine"]
    story = [Paragraph("SIMULATION &amp; ANALYSIS", ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8)),
             Paragraph(f"{part['part_code']} · {part['name']}", h1),
             Paragraph(f"Rev {rev} · {res['part_type'].replace('_', ' ')} · opening direction {res['opening_axis'].upper()} · "
                       f"wall {res['wall_mm']:.2f} mm · {date.today().isoformat()} · analytical estimate, not a flow simulation", note)]
    if res["is_example"]:
        story += [Spacer(1, 2 * mm), _example_banner(ss, "Simulation rules are EXAMPLE values.")]
    story.append(Paragraph("Corrections required" if res["corrections"] else "No corrections required", h2))
    for c in res["corrections"]:
        story.append(Paragraph(f"<font color='#374151'>■</font> {c}", ss["Normal"]))
    story.append(Paragraph("Maps", h2))
    story.append(Table([[Image(io.BytesIO(png), 85 * mm, 69 * mm) for _, png in pictures]]))
    mp = res["maps"]
    story += [Paragraph("Results", h2), _table([["", "Value"],
        ["Low draft area (cm²)", f"{mp['draft_low_cm2']:.1f}"], ["Sink-risk area (cm²)", f"{mp['sink_risk_cm2']:.1f}"],
        ["Thin-wall area (cm²)", f"{mp['thin_cm2']:.1f}"], ["Undercut area (cm²)", f"{mp['undercut_cm2']:.1f}"],
        ["Cycle time (s)", f"{res['results']['cycle_s']:.1f}"], ["Clamp force (t)", f"{res['results']['clamp_t']:.1f}"],
        ["Machine", f"{m['machine_id']} ({m['tonnage_t']:g} t)" if m["machine_id"] else "none large enough"]], theme, [80 * mm, 50 * mm])]
    story += [Paragraph("Calculation steps (Mould &amp; die database → Simulation rules)", h2),
              _table([["Step", "Formula", "Value", "Unit"]] + [[wrap(x["label"] or x["name"]), wrap(x["formula"]), f"{x['value']:,.3f}", x["unit"]]
                                                          for x in res["steps"]], theme, [70 * mm, 120 * mm, 30 * mm, 20 * mm])]
    doc.build(story)
    return buf.getvalue()


def piece_cost_pdf(tr: dict, part: dict, steps: list, inputs: list, rts: list, kicker: str = "PART COST SHEET",
                   result_label: str = "Part cost per piece") -> bytes:
    """Part cost sheet: result, calculation steps, inputs with their sources, rate versions used."""
    theme = _theme()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f"Design to Cost — {kicker.title()} {part['part_code']}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=10, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.5, leading=9)
    wrap = lambda t: Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), cell)
    num = lambda v: f"{v:,.4f}".rstrip("0").rstrip(".") if isinstance(v, (int, float)) else str(v)
    story = [Paragraph(kicker, ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8)),
             Paragraph(f"{part['part_code']} · {part['name']}", h1),
             Paragraph(f"Rev {tr['revision']['rev']} · {tr['part_type'].replace('_', ' ')} · machine {tr['machine']} · country "
                       f"{tr['country']} · month {tr['as_of']} · " + (f"version {tr['version']}" if tr.get("version") else "live, not stored")
                       + f" · {date.today().isoformat()}", note)]
    if tr["is_example"]:
        story += [Spacer(1, 2 * mm), _example_banner(ss)]
    result = ([["", tr["currency"]], [result_label, num(tr["value"])]] if tr["currency"] == "INR"     # not "INR | INR"
              else [["", tr["currency"], "INR"], [result_label, num(tr["value"]), num(tr["value_inr"])]])
    story += [Paragraph("Result", h2), _table(result, theme, [80 * mm, 40 * mm, 40 * mm][:len(result[0])]),
              Paragraph("Calculation steps", h2),
              _table([["Step", "Formula", "Value", "Unit"]] + [[wrap(a), wrap(b), num(c), dd] for a, b, c, dd in steps], theme,
                     [60 * mm, 130 * mm, 35 * mm, 25 * mm],
                     total_rows=(next((i + 1 for i, x in enumerate(tr.get("steps") or []) if x.get("is_result")), len(steps)),)),
              Paragraph("Inputs and where they come from", h2),
              _table([["Input", "Value", "Unit", "Source"]] + [[wrap(a), num(b), c, wrap(dd)] for a, b, c, dd in inputs], theme,
                     [60 * mm, 35 * mm, 25 * mm, 130 * mm]),
              Paragraph("Rate versions used", h2),
              _table([["#", "Category", "Item", "Country", "Month", "Value", "Unit", "Status", ""]] + [[*r[:5], num(r[5]), *r[6:]] for r in rts], theme)]
    doc.build(story)
    return buf.getvalue()


FLOW_RESULTS = [("fill_time_s", "Fill time", "s"), ("injection_bar", "Injection pressure (machine)", "bar"),
                ("cavity_bar", "Pressure in the cavity at the end of filling", "bar"), ("hold_bar", "Hold pressure in the cavity", "bar"),
                ("intensification_bar", "Intensification pressure", "bar"), ("steam_bar", "Steam pressure", "bar"),
                ("blow_bar", "Blow pressure", "bar"), ("front_speed_m_s", "Mean flow-front speed", "m/s"),
                ("front_temp_min_c", "Coolest flow front", "°C"), ("cooling_s", "Cooling time (thickest 5 %)", "s"),
                ("solidification_s", "Solidification time", "s"), ("cycle_s", "Cycle time", "s"), ("clamp_t", "Clamp force needed", "t"),
                ("cope_weight_kg", "Weight on the cope (lift of the metal)", "kg"), ("metallostatic_bar", "Metal head pressure", "bar"),
                ("shot_volume_cm3", "Shot volume", "cm³"), ("shot_weight_g", "Shot weight", "g"), ("flow_length_mm", "Longest flow path", "mm"),
                ("unfilled_cm2", "Not reached from the gate", "cm²"), ("stretch_max", "Highest stretch ratio", "-"),
                ("hoop_max", "Highest hoop stretch", "-"), ("axial", "Axial stretch", "-"), ("wall_min_mm", "Thinnest wall after blowing", "mm"),
                ("wall_max_mm", "Thickest wall after blowing", "mm")]
FLOW_DEFECTS = {"short_shot": "Short shot / misrun", "air_trap": "Air trap / gas porosity, blow hole", "weld": "Weld line / cold-shut line",
                "weak_weld": "Weak weld / cold shut", "hot_spot": "Hot spot", "porosity": "Sink, void / shrinkage porosity",
                "corner": "Sharp inside corner", "stress": "Stress area", "thin": "Thin after stretching", "over_stretch": "Over-stretched"}


def flow_pdf(res: dict, pictures: list, part: dict, rev: str) -> bytes:
    """Flow simulation report: corrections, results, machine, defect locations, maps, inputs, method and accuracy."""
    theme = _theme()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f"Design to Cost — Flow simulation {part['part_code']}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=theme["ink"], fontSize=18, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=theme["ink"], fontSize=11, spaceBefore=10, spaceAfter=4)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=theme["grey"], fontSize=7.5)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.5, leading=9)
    wrap = lambda t: Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), cell)
    num = lambda v: "-" if v is None else f"{v:,.3f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)
    mat = res["material"]
    story = [Paragraph("FLOW SIMULATION", ParagraphStyle("k", parent=ss["Normal"], textColor=theme["brand"], fontSize=8)),
             Paragraph(f"{part['part_code']} · {part['name']}", h1),
             Paragraph(f"Rev {rev} · {res['part_type'].replace('_', ' ')} · {mat['material']} · opening {res['opening_axis'].upper()} · "
                       f"wall {res['wall_mm']:.2f} mm · solver mesh {res['faces']:,} triangles ({res.get('mesh_mm', 0):.1f} mm) · "
                       f"{date.today().isoformat()}", note)]
    if res["is_example"]:
        story += [Spacer(1, 2 * mm), _example_banner(ss, "Flow materials / Flow rules are EXAMPLE values.")]
    story.append(Paragraph("Corrections required" if res["corrections"] else "No corrections required", h2))
    for c in res["corrections"]:
        story.append(Paragraph(f"<font color='#374151'>■</font> {c}".replace("&", "&amp;").replace("&amp;lt;", "&lt;"), ss["Normal"]))
    r = res["results"]
    rows = [["Result", "Value", "Unit"]] + [[label, num(r[k]), unit] for k, label, unit in FLOW_RESULTS if r.get(k) is not None]
    m = res["machine"]
    mrows = [["Gate and machine", ""], ["Gate(s)", "; ".join(f"({', '.join(f'{x:g}' for x in g['at_mm'])}) mm" for g in res["gates"]) or "-"],
             ["How the gate was chosen", res["gate_note"]],
             ["Machine (smallest that takes the clamp force)", f"{m['machine_id']} ({m['tonnage_t']:g} t)" if m.get("machine_id") else
              ("none large enough" if r.get("clamp_t") else "-")]]
    gd = res.get("gate_design")
    if gd:                                   # stage 46: the gate of the mould design checked in the simulation
        mrows.append(["Designed gate (Mould systems)", f"{gd['width_mm']:.2f} × {gd['thk_mm']:.2f} mm, {gd['per_cavity']} per cavity"])
        mrows.append(["Shear in the gate", f"{gd['shear_1_s']:,.0f} 1/s" + (f" (limit {gd['max_shear_1_s']:,.0f})" if gd.get("max_shear_1_s") else "")])
        if gd.get("freeze_s") is not None:
            mrows.append(["Gate freezes after", f"{gd['freeze_s']:.1f} s (needed {gd.get('freeze_needed_s') or 0:.1f} s)"])
    pm = res.get("production_machine")
    if pm:
        mrows.append(["Production machine (stage 33)", f"{pm['tonnage_t']:g} t · " + ("enough" if pm["ok"] else "TOO SMALL")])
    story.append(Table([[_table(rows, theme, [72 * mm, 30 * mm, 14 * mm]), _table(mrows, theme, [60 * mm, 70 * mm])]],
                       style=[("VALIGN", (0, 0), (-1, -1), "TOP")]))
    drows = [["Defect / area", "Area (cm²)", "Where (largest areas: cm² at the centre x, y, z mm; size of the area)"]]
    for k, label in FLOW_DEFECTS.items():
        cl = res["clusters"].get(k) or []
        if cl:
            where = "; ".join(f"{c['area_cm2']:.1f} at ({', '.join(f'{x:g}' for x in c['centre_mm'])}) "
                              f"[{' × '.join(f'{x:g}' for x in c.get('span_mm', []))} mm]" for c in cl[:4])
            drows.append([label, f"{sum(c['area_cm2'] for c in cl):,.1f}", wrap(where)])
    if len(drows) > 1:
        story.append(KeepTogether([Paragraph("Defects and where they are", h2), _table(drows, theme, [55 * mm, 22 * mm, 180 * mm])]))
    if res.get("risers"):
        story += [Paragraph("Feeding (hot spots)", h2), _table([["Hot spot at (mm)", "Area (cm²)", "Modulus (mm)", "Riser modulus (mm)", "Riser Ø (mm)"]] +
                  [[", ".join(f"{x:g}" for x in x_["centre_mm"]), f"{x_['area_cm2']:.1f}", f"{x_['modulus_mm']:.1f}", f"{x_['riser_modulus_mm']:.1f}",
                    f"{x_['riser_d_mm']:.0f}"] for x_ in res["risers"]], theme)]
    story += [PageBreak(), Paragraph("Maps", h2)]
    pics = [[Image(io.BytesIO(png), 125 * mm, 78 * mm), Paragraph(cap.replace("&", "&amp;"), note)] for cap, png in pictures]
    grid = []
    for i in range(0, len(pics), 2):
        row = pics[i:i + 2]
        grid.append([x[0] for x in row] + [""] * (2 - len(row)))
        grid.append([x[1] for x in row] + [""] * (2 - len(row)))
    story.append(Table(grid))
    story += [PageBreak(), Paragraph("Inputs: Mould &amp; die database → Flow rules", h2),
              _table([["Name", "Meaning", "Formula", "Value", "Unit"]] + [[s["name"], wrap(s["label"]), wrap(s["formula"]), num(s["value"]), s["unit"]]
                                                                         for s in res["steps"]], theme, [38 * mm, 80 * mm, 90 * mm, 25 * mm, 14 * mm])]
    mrow = [[k.replace("_", " "), num(v)] for k, v in mat.items() if k not in ("material", "is_example") and v not in (None, 0, "")]
    w = res.get("window") or {}
    story += [Paragraph(f"Inputs: Flow materials → {mat['material']}" + (" (EXAMPLE)" if mat.get("is_example") else "") +
                        " and Process windows", h2),
              _table([["Property", "Value"]] + mrow + [["melt / metal temperature (°C)", num(w.get("melt_c"))],
                                                    ["mould / die temperature (°C)", num(w.get("mould_c"))],
                                                    ["ejection temperature (°C)", num(w.get("eject_c"))]], theme, [80 * mm, 40 * mm])]
    story += [Paragraph("Method and accuracy", h2), Paragraph(
        "2.5D flow solver on the surface mesh of the 3D model (dual-domain method): the wall thickness is measured by rays through "
        "the part, the two skins of every wall are linked, the gate is typed or found (least flow resistance), the part fills in "
        "the order of the flow resistance length / (h / h_ref)^k (Hele-Shaw), the pressure drop follows the power-law melt "
        "viscosity (12 η v L / h²), cooling and solidification follow the wall thickness (h² / (π² α) · ln …, Chvorinov B · M²), "
        "feeding is checked from the gate (a hot spot that freezes after its feed path = shrinkage porosity / sink). "
        "A physics estimate for design and costing decisions — not a certified 3D Moldflow / MAGMA result: packing, fibre "
        "orientation, warpage magnitude and turbulence are not calculated. Before a tool release of a critical part, check it "
        "with such a program and attach its report to this part (Simulation runs → Attach a report).", ss["Normal"])]
    doc.build(story)
    return buf.getvalue()
