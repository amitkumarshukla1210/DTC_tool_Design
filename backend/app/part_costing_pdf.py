"""Part costing report (stage 71c): the should-cost PDF of the output pack, in the user's report format.

Sections: 1 Executive summary, 2 Assumptions & basis, 3 Cost breakdown, 4 Price levers (what-if), 5 Raw material,
6 Process (and post processes), 7 Tooling, 8 Packaging, 9 Logistics, 10 Mark-ups vs agreed norm.

Should-cost only (no supplier quote). Every number is read from the stored traces of the part (part cost version, and the
RM / tool cost versions it was built on); nothing is typed here. The what-if re-evaluates the part cost formulas of the
trace with one input changed. Data the software does not hold is listed as MISSING, never guessed.
"""

from __future__ import annotations

import io
from datetime import date

from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import formula
from .pdf_report import _example_banner, _table, _theme
from .trace import source_text

LEVERS = [("rm_cost", "Raw material price"), ("cycle_s", "Cycle time"), ("mhr", "Machine hour rate"),
          ("labour_rate", "Labour rate"), ("tool_cost", "Tool cost"), ("post_process_cost", "Post processes")]
STEPS_PCT = (-10, -5, 5, 10)
MARKUPS = ["secondary_ops_pct", "rejection_pct", "part_overhead_pct", "insert_handling_pct", "profit_pct", "packing_pct"]


def money(v, cur="INR"):
    """INR in lakh / crore above 1 lakh; 2 decimals below (per-piece values)."""
    if v is None:
        return "—"
    if cur == "INR" and abs(v) >= 1e7:
        return f"INR {v / 1e7:,.2f} crore"
    if cur == "INR" and abs(v) >= 1e5:
        return f"INR {v / 1e5:,.2f} lakh"
    return f"{cur} {v:,.2f}"


def _num(v):
    return f"{v:,.4f}".rstrip("0").rstrip(".") if isinstance(v, (int, float)) else str(v)


# ---------- reading the trace ----------

def env_of(tr: dict) -> dict:
    """Formula inputs of the part cost trace: variable -> value."""
    n = tr["nodes"]
    return {i["variable"]: n[i["node"]]["value"] for i in tr.get("inputs", []) if i.get("variable") and i["node"] in n}


def evaluate(tr: dict, changes: dict | None = None) -> float | None:
    """Re-run the part cost formulas of the trace (in order) with some inputs changed; None if they cannot run."""
    n, env = tr["nodes"], env_of(tr)
    for k, f in (changes or {}).items():
        if k in env:
            env[k] = env[k] * f
    value = None
    for s in tr.get("steps", []):
        text = n[s["node"]].get("formula")
        if not text:
            return None
        try:
            value = env[s["name"]] = formula.evaluate(text, env)
        except formula.FormulaError:
            return None
    return value


def _sum_terms(text: str) -> list | None:
    parts = [p.strip() for p in (text or "").split("+")]
    return parts if parts and all(p.isidentifier() for p in parts) else None


def breakdown(tr: dict) -> list:
    """Cost elements of the result: the result formula opened down through every plain sum (a + b + ...)."""
    n = tr["nodes"]
    steps = {s["name"]: n[s["node"]] for s in tr.get("steps", [])}
    by_name = {i["variable"]: n[i["node"]] for i in tr.get("inputs", []) if i.get("variable") and i["node"] in n} | steps
    root = next((s["name"] for s in tr.get("steps", []) if s.get("is_result")), None)
    out = []

    def walk(name, depth):
        node = by_name.get(name)
        if node is None:
            return
        terms = _sum_terms(node.get("formula")) if name in steps and depth < 4 else None
        if terms and all(t in by_name for t in terms):
            for t in terms:
                walk(t, depth + 1)
        else:
            out.append({"name": name, "label": node["label"], "value": node["value"], "formula": node.get("formula", ""),
                        "source": source_text(node) if node.get("kind") == "input" else "Calculated"})
    if root:
        walk(root, 0)
    return out


def _named(tr, name):
    n = tr["nodes"]
    for s in tr.get("steps", []):
        if s["name"] == name:
            return n[s["node"]]
    for i in tr.get("inputs", []):
        if i.get("variable") == name and i["node"] in n:
            return n[i["node"]]
    return None


def _norm(node, name, params):
    """The agreed norm of a mark-up: the master data value (Parameters or the rate library)."""
    src = (node.get("source") or {}).get("type")
    if src == "user":
        return params.get(name), "Master data → Parameters"
    return node["value"], source_text(node)


# ---------- the report ----------

def build(tr: dict, part: dict, rm_tr: dict | None, tool_tr: dict | None, params: dict) -> bytes:
    th = _theme()
    cur = tr["currency"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=f"Design to Cost — Should-cost report {part['part_code']}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=th["ink"], fontSize=17, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=th["ink"], fontSize=11.5, spaceBefore=9, spaceAfter=4)
    body = ParagraphStyle("b", parent=ss["Normal"], fontSize=8.5, leading=11)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=th["grey"], fontSize=7.5, leading=9)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.5, leading=9)
    miss_style = ParagraphStyle("m", parent=cell, textColor="#b91c1c")
    W = doc.width

    def P(t, st=cell):
        return Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), st)

    missing = []                                       # (section, what) – data the software does not hold

    def gap(section, what):
        missing.append((section, what))
        return P("MISSING – " + what, miss_style)

    value = tr["value"]
    annual = part.get("annual_volume")
    elements = breakdown(tr)
    total = sum(e["value"] for e in elements) or 1.0
    story = [Paragraph("SHOULD-COST REPORT · PART COSTING", ParagraphStyle("k", parent=ss["Normal"], textColor=th["brand"], fontSize=8)),
             Paragraph(f"{part['part_code']} · {part['name']}", h1),
             Paragraph(f"Rev {tr['revision']['rev']} · {part.get('process', '').replace('_', ' ')} · {part.get('material') or 'material —'} · "
                       f"country {tr['country']} · costing month {tr['as_of']} · "
                       + (f"part cost version {tr['version']}" if tr.get("version") else "live, not stored")
                       + f" · printed {date.today().isoformat()}", note)]
    if tr.get("is_example"):
        story += [Spacer(1, 2 * mm), _example_banner(ss, "Rates or master data rows marked EXAMPLE are used. Replace and approve them "
                                                         "before you use this report in a negotiation.")]

    # 1 Executive summary
    story.append(Paragraph("1. Executive summary", h2))
    top = sorted(elements, key=lambda e: -abs(e["value"]))[:3]
    tiles = [["Should-cost per piece", "Annual spend", "Tool cost (one tool)", "Tool CAPEX"],
             [money(value, cur), money(value * annual, cur) if annual else "MISSING – annual volume",
              money(tool_tr["value"], tool_tr["currency"]) if tool_tr else "—",
              money(tool_tr.get("capex"), tool_tr["currency"]) if tool_tr and tool_tr.get("capex") is not None else "—"]]
    if not annual:
        missing.append(("1 Executive summary", "Annual volume of the part (Part register) – annual spend not shown"))
    t = Table(tiles, colWidths=[W / 4] * 4)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, 0), 7.5), ("TEXTCOLOR", (0, 0), (-1, 0), th["grey"]),
                           ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("FONTSIZE", (0, 1), (-1, 1), 12),
                           ("BOX", (0, 0), (-1, -1), 0.5, th["border"]), ("INNERGRID", (0, 0), (-1, -1), 0.25, th["border"]),
                           ("TOPPADDING", (0, 1), (-1, 1), 5), ("BOTTOMPADDING", (0, 1), (-1, 1), 6)]))
    story.append(t)
    target = part.get("target_piece_cost_inr")
    lines = [f"The should-cost of <b>{part['part_code']}</b> is <b>{money(value, cur)}</b> per piece"
             + (f" (INR {tr['value_inr']:,.2f})" if cur != "INR" else "") + ". Largest elements: "
             + ", ".join(f"{e['label']} {money(e['value'], cur)} ({e['value'] / total * 100:.0f} %)" for e in top) + "."]
    if target:
        gapv = tr["value_inr"] - target
        lines.append(f"Target price INR {target:,.2f}: the should-cost is {'above' if gapv > 0 else 'below'} target by "
                     f"INR {abs(gapv):,.2f} per piece" + (f" (INR {abs(gapv) * annual / 1e5:,.2f} lakh per year)." if annual else "."))
    story += [Spacer(1, 2 * mm)] + [Paragraph(x, body) for x in lines] + [Spacer(1, 2 * mm), _bars(elements, total, W, th, cur)]

    # 2 Assumptions & basis
    story.append(Paragraph("2. Assumptions & basis", h2))
    ex = sum(1 for r in tr.get("rates_used", []) if r.get("is_example"))
    rows = [["Item", "Value", "Comes from"],
            ["Part / revision", f"{part['part_code']} rev {tr['revision']['rev']}", "Part register"],
            ["Process / part type", f"{part.get('process', '')} / {tr.get('part_type', '')}", "Part register → Processes"],
            ["Material", part.get("material") or "—", "Part register"],
            ["Producing country / currency", f"{tr['country']} / {cur}", "Part register, else project"],
            ["Costing month (rates as of)", tr["as_of"], "Approved rates of that month or earlier"],
            ["Machine", tr.get("machine") or "—", "Picked by tonnage / clamp force (Machines)"],
            ["Annual volume", f"{annual:,} pcs" if annual else P("MISSING", miss_style), "Part register"]]
    for name in ("cavities", "cycle_s", "lifetime_volume", "tools_for_capacity"):
        node = _named(tr, name)
        if node:
            rows.append([node["label"], f"{_num(node['value'])} {node.get('unit', '')}", P(source_text(node))])
    rows += [["RM cost version / tool cost version", f"{tr.get('rm_version') or '—'} / {tr.get('tool_version') or '—'}", "Stored versions used"],
             ["Rates used", f"{len(tr.get('rates_used', []))} ({ex} EXAMPLE)", "Rate library, approved only"],
             ["Basis", "Should-cost (bottom-up); no supplier quote", "Design to Cost engine"]]
    story.append(_table(rows, th, [W * .34, W * .28, W * .38]))

    # 3 Cost breakdown
    story.append(Paragraph("3. Cost breakdown (per piece)", h2))
    rows = [["Element", f"{cur} / pc", "Share", "How it is worked out"]]
    rows += [[P(e["label"]), f"{e['value']:,.2f}", f"{e['value'] / total * 100:.1f} %", P(e["formula"] or e["source"])] for e in elements]
    rows.append(["Should-cost per piece", f"{value:,.2f}", "100 %", ""])
    if abs(total - value) > 0.01:
        rows.insert(-1, ["Not split (formula is not a plain sum)", f"{value - total:,.2f}", "", ""])
    story.append(_table(rows, th, [W * .3, W * .14, W * .1, W * .46], total_rows=(len(rows) - 1,)))

    # 4 Price levers
    story.append(Paragraph("4. Price levers – what-if", h2))
    base = evaluate(tr)
    if base is None or abs(base - value) > max(0.01, abs(value) * 1e-6):
        story.append(P("The part cost formulas of this version cannot be re-run here; what-if not shown.", miss_style))
        missing.append(("4 Price levers", "What-if: formulas of this version could not be re-run"))
    else:
        rows = [["Lever (change in the input)"] + [f"{p:+d} %" for p in STEPS_PCT] + ["per year at +10 %"]]
        env = env_of(tr)
        for k, label in LEVERS:
            if not env.get(k):
                continue
            res = [evaluate(tr, {k: 1 + p / 100}) for p in STEPS_PCT]
            if any(r is None for r in res):
                continue
            rows.append([label] + [f"{r - value:+,.2f}" for r in res]
                        + [money((res[-1] - value) * annual, cur) if annual else "—"])
        story += [P(f"Change of the should-cost per piece ({cur}) when one input moves; all other inputs stay. Re-run of the "
                    "part cost formulas of this version.", note), _table(rows, th, [W * .3] + [W * .12] * 4 + [W * .22])]

    # 5 Raw material
    story.append(Paragraph("5. Raw material", h2))
    if rm_tr:
        n = rm_tr["nodes"]
        rows = [["Item", "Value", "Unit", "Comes from"]]
        rows += [[P(n[i["node"]]["label"]), _num(n[i["node"]]["value"]), n[i["node"]].get("unit", ""), P(source_text(n[i["node"]]))]
                 for i in rm_tr.get("inputs", []) if (n[i["node"]].get("source") or {}).get("type") in ("rate", "cad", "register", "user")]
        rows += [[P(n[s["node"]]["label"]), _num(n[s["node"]]["value"]), n[s["node"]].get("unit", ""), P(n[s["node"]].get("formula", ""))]
                 for s in rm_tr.get("steps", [])]
        story += [P(f"Material {rm_tr.get('material') or part.get('material') or '—'} · RM cost version {rm_tr.get('version') or 'live'} "
                    f"· net RM cost {money(rm_tr['value'], rm_tr['currency'])} per piece", note),
                  _table(rows, th, [W * .3, W * .14, W * .1, W * .46])]
    else:
        story.append(gap("5 Raw material", "No RM cost version for this revision"))

    # 6 Process
    story.append(Paragraph("6. Process", h2))
    rows = [["Item", "Value", "Unit", "Comes from / formula"]]
    for name in ("mhr", "labour_rate", "operators_per_machine", "cycle_s", "cavities", "parts_per_h", "process_cost",
                 "secondary_ops_pct", "secondary_cost", "utility_cost", "process_extra_cost"):
        node = _named(tr, name)
        if node:
            rows.append([P(node["label"]), _num(node["value"]), node.get("unit", ""),
                         P(node.get("formula") or source_text(node))])
    story.append(_table(rows, th, [W * .3, W * .14, W * .1, W * .46]))
    pp = tr.get("post_processes") or []
    if pp:
        n = tr["nodes"]
        rows = [["Post process", "Basis", "Quantity", f"{cur} / pc", "Trace"]]
        for x in pp:
            pre = x["node"].rsplit("calc:", 1)[0]
            qty = n.get(pre + "in:qty", {}).get("value")
            rows.append([P(x["name"] + (" (EXAMPLE)" if x.get("is_example") else "")), x["basis"].replace("_", " "),
                         _num(qty) if qty is not None else "—", f"{x['value']:,.2f}", P(n.get(x["node"], {}).get("formula", ""))])
        rows.append(["Post processes total", "", "", f"{sum(x['value'] for x in pp):,.2f}", ""])
        story += [Spacer(1, 2 * mm), _table(rows, th, [W * .26, W * .14, W * .1, W * .12, W * .38], total_rows=(len(rows) - 1,))]
    else:
        story.append(P("No post processes chosen on this part (Part costing tab → Post processes).", note))

    # 7 Tooling
    story.append(Paragraph("7. Tooling", h2))
    rows = [["Item", "Value", "Comes from / formula"]]
    if tool_tr:
        tc = tool_tr["currency"]
        rows += [["Tool cost (one tool)", money(tool_tr["value"], tc), f"Tool cost version {tool_tr.get('version') or 'live'}"],
                 ["Tool CAPEX (all tools over the programme)", money(tool_tr.get("capex"), tc), "Tool cost engine"],
                 ["Cavities", _num(tool_tr.get("cavities")), "Tool cost version"]]
        tn = tool_tr["nodes"]
        rows += [[P(tn[s["node"]]["label"]), money(tn[s["node"]]["value"], tc), P(tn[s["node"]].get("formula", ""))]
                 for s in tool_tr.get("steps", []) if tn[s["node"]].get("money") and tn[s["node"]]["value"]]
    else:
        rows.append([gap("7 Tooling", "No tool cost version"), "", ""])
    for name in ("tool_life_parts", "parts_per_tool", "amortisation"):
        node = _named(tr, name)
        if node:
            rows.append([P(node["label"]), f"{_num(node['value'])} {node.get('unit', '')}", P(node.get("formula", ""))])
    fam = tr.get("family")
    if fam:
        rows.append(["Family tool share", f"{fam.get('pct')} %", f"Family {fam.get('code')} version {fam.get('version')}"])
    story.append(_table(rows, th, [W * .36, W * .22, W * .42]))

    # 8 Packaging
    story.append(Paragraph("8. Packaging", h2))
    rows = [["Item", "Value", "Comes from / formula"]]
    for name in ("packing_pct", "packing"):
        node = _named(tr, name)
        if node:
            rows.append([P(node["label"]), f"{_num(node['value'])} {node.get('unit', '')}", P(node.get("formula") or source_text(node))])
    rows += [["Pack type, parts per pack, returnable or not", gap("8 Packaging", "Packaging specification (not held; packing is a % of cost)"), ""]]
    story.append(_table(rows, th, [W * .36, W * .3, W * .34]))

    # 9 Logistics
    story.append(Paragraph("9. Logistics", h2))
    rows = [["Item", "Value", "Comes from / formula"]]
    for name in ("total_weight_kg", "transport_rate", "logistics"):
        node = _named(tr, name)
        if node:
            rows.append([P(node["label"]), f"{_num(node['value'])} {node.get('unit', '')}", P(node.get("formula") or source_text(node))])
    rows += [["Route, distance, Incoterm, transport mode", gap("9 Logistics", "Route / Incoterm / mode (logistics is weight × rate)"), ""],
             ["Other countries (landed)", P("See 'All countries: part and tool landed' in the output pack"), ""]]
    story.append(_table(rows, th, [W * .36, W * .3, W * .34]))

    # 10 Mark-ups vs agreed norm
    story.append(Paragraph("10. Mark-ups vs agreed norm", h2))
    rows = [["Mark-up", "Applied", "Agreed norm", "Gap", f"{cur} / pc effect", "Norm comes from"]]
    for name in MARKUPS:
        node = _named(tr, name)
        if not node:
            continue
        norm, where = _norm(node, name, params)
        if norm is None:
            rows.append([P(node["label"]), f"{_num(node['value'])} %", P("MISSING", miss_style), "", "", "Master data → Parameters"])
            missing.append(("10 Mark-ups", f"Norm of {node['label']}"))
            continue
        eff = None
        if node["value"] != norm and node["value"]:
            r = evaluate(tr, {name: norm / node["value"]})
            eff = None if r is None else value - r
        rows.append([P(node["label"]), f"{_num(node['value'])} %", f"{_num(norm)} %",
                     "at norm" if node["value"] == norm else f"{node['value'] - norm:+.2f} pts",
                     "—" if eff is None else f"{eff:+,.2f}", P(where)])
    story.append(_table(rows, th, [W * .24, W * .1, W * .12, W * .1, W * .12, W * .32]))

    # Missing data
    story.append(Paragraph("Data not held by the software", h2))
    if missing:
        story.append(_table([["Section", "What is missing"]] + [[a, P(b)] for a, b in missing], th, [W * .3, W * .7]))
    else:
        story.append(P("Nothing missing.", note))
    story += [Spacer(1, 3 * mm), P("Every value above comes from the stored traces of this part (part cost, RM cost and tool cost "
                                   "versions); the full step-by-step trace is in 'Part cost (PDF)' and 'Part cost (Excel)'.", note)]
    doc.build(story, onFirstPage=_footer(part), onLaterPages=_footer(part))
    return buf.getvalue()


def _bars(elements, total, width, th, cur) -> Drawing:
    rows = sorted([e for e in elements if e["value"]], key=lambda e: -abs(e["value"]))
    h = 11
    d = Drawing(width, h * len(rows) + 4)
    lab_w, val_w = width * .32, width * .16
    bar_w = width - lab_w - val_w
    top = max(abs(e["value"]) for e in rows) if rows else 1
    for i, e in enumerate(rows):
        y = d.height - (i + 1) * h
        d.add(String(0, y + 2, e["label"][:44], fontName="Helvetica", fontSize=7, fillColor=th["ink"]))
        d.add(Rect(lab_w, y + 1, max(0.5, bar_w * abs(e["value"]) / top), h - 3, fillColor=th["brand"], strokeColor=None))
        d.add(String(width, y + 2, f"{e['value']:,.2f} ({e['value'] / total * 100:.0f} %)", fontName="Helvetica", fontSize=7, textAnchor="end",
                     fillColor=th["ink"]))
    return d


def _footer(part):
    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillGray(0.45)
        canvas.drawString(14 * mm, 8 * mm, f"Design to Cost · should-cost report · {part['part_code']}")
        canvas.drawRightString(A4[0] - 14 * mm, 8 * mm, f"page {doc.page}")
        canvas.restoreState()
    return draw
