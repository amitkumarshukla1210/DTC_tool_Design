"""Assembly costing report (stage 72a): landed-cost build-up, child parts by group, joints, the line and station layout.

Every number is read from the stored assembly cost trace (nothing typed here):
    1 Summary            landed cost, ex-works, roll-up, value-add, annual spend
    2 Landed cost build-up   children → joining → consumables → fixture → rejection → overhead → R&D → profit → packing → logistics
    3 Child parts        grouped: sub-assemblies, made parts (by process), bought-out; quantity, cost each, extended, source
    4 Joints             process, length / count, time, cost (work content)
    5 Line               takt, cycle, balance; stations with machine, joints, time, parallel stations, cost; station layout
    6 Basis              mark-ups and parameters with where each comes from
"""

from __future__ import annotations

import io
from datetime import date

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .part_costing_pdf import money
from .pdf_report import _example_banner, _table, _theme
from .trace import source_text

BUILD_UP = [("children_cost", "Child parts (made + bought + sub-assemblies)"), ("joining_cost", "Joining / assembly line"),
            ("consumables_cost", "Consumables (wire, gas, solder, adhesive, labels)"), ("calc:fixture_amortisation", "Fixture amortisation"),
            ("calc:rejection_cost", "Rejection"), ("calc:overhead", "Overhead"), ("calc:rd_cost", "R&D / engineering"),
            ("calc:profit", "Profit"), ("calc:packing", "Packing"), ("calc:logistics", "Logistics to the plant")]
BASIS = ["rejection_pct", "part_overhead_pct", "rd_pct", "profit_pct", "packing_pct", "markup_on_children", "transport_rate"]


def group_of(c: dict, procs: dict) -> str:
    if c.get("is_assembly"):
        return "Sub-assembly"
    if "buy price" in (c.get("source") or ""):
        return "Bought-out"
    return "Made – " + (procs.get(c.get("process") or "", {}).get("name") or c.get("process") or "part")


def build(tr: dict, part: dict, procs: dict) -> bytes:
    th = _theme()
    cur = tr["currency"]
    a = tr["assembly"]
    n = tr["nodes"]
    v = lambda k: n[k]["value"] if k in n else 0.0  # noqa: E731
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=f"Design to Cost — Assembly costing {part['part_code']}", author="Design to Cost")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=th["ink"], fontSize=17, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=th["ink"], fontSize=11.5, spaceBefore=9, spaceAfter=4)
    body = ParagraphStyle("b", parent=ss["Normal"], fontSize=8.5, leading=11)
    note = ParagraphStyle("n", parent=ss["Normal"], textColor=th["grey"], fontSize=7.5, leading=9)
    cell = ParagraphStyle("c", parent=ss["Normal"], fontSize=7.2, leading=8.6)
    W = doc.width

    def P(t, st=cell):
        return Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;"), st)

    value = tr["value"]
    annual = a.get("annual_volume")
    f = a["figures"]
    story = [Paragraph("ASSEMBLY COSTING · LANDED COST", ParagraphStyle("k", parent=ss["Normal"], textColor=th["brand"], fontSize=8)),
             Paragraph(f"{part['part_code']} · {part['name']}", h1),
             Paragraph(f"Rev {tr['revision']['rev']} · country {tr['country']} · costing month {tr['as_of']} · "
                       + (f"part cost version {tr['version']}" if tr.get("version") else "live, not stored")
                       + f" · printed {date.today().isoformat()}", note)]
    if tr.get("is_example"):
        story += [Spacer(1, 2 * mm), _example_banner(ss, "Rates, buy prices or joining processes marked EXAMPLE are used. Replace "
                                                         "and approve them before you use this report.")]
    story.append(Paragraph("1. Summary", h2))
    tiles = [["Landed cost / piece", "Ex-works / piece", "Roll-up (children + value-add)", "Value-add", "Annual spend"],
             [money(value, cur), money(f.get("ex_works"), cur), money(f["rollup"], cur), money(f["value_add"], cur),
              money(value * annual, cur) if annual else "—"]]
    t = Table(tiles, colWidths=[W / 5] * 5)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, 0), 7), ("TEXTCOLOR", (0, 0), (-1, 0), th["grey"]),
                           ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("FONTSIZE", (0, 1), (-1, 1), 10.5),
                           ("BOX", (0, 0), (-1, -1), 0.5, th["border"]), ("INNERGRID", (0, 0), (-1, -1), 0.25, th["border"]),
                           ("TOPPADDING", (0, 1), (-1, 1), 5), ("BOTTOMPADDING", (0, 1), (-1, 1), 6)]))
    story.append(t)
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(f"{len(a['children'])} child part lines, {len(a['joints'])} joints on {len(a['stations'])} stations. "
                           f"Takt {a['takt_s']:,.1f} s for {annual or 0:,.0f} assemblies a year; line cycle {a['cycle_s']:,.1f} s; "
                           f"line balance {a['balance_pct']:,.0f} %.", body))

    story.append(Paragraph("2. Landed cost build-up", h2))
    rows = [["Element", f"{cur} / piece", "Share"]]
    for k, label in BUILD_UP:
        rows.append([label, f"{v(k):,.2f}", f"{v(k) / value * 100:.1f} %" if value else ""])
    rows.append(["Ex-works price", f"{f.get('ex_works', 0):,.2f}", f"{f.get('ex_works', 0) / value * 100:.1f} %" if value else ""])
    rows.append(["Landed cost per assembly", f"{value:,.2f}", "100 %"])
    story.append(_table(rows, th, [W * .6, W * .22, W * .18], total_rows=(len(rows) - 1,)))
    story.append(Spacer(1, 2 * mm))
    story.append(_bars([(label, v(k)) for k, label in BUILD_UP], W, th))

    story.append(Paragraph("3. Child parts by group", h2))
    groups: dict = {}
    for c in a["children"]:
        groups.setdefault(group_of(c, procs), []).append(c)
    rows = [["Group / part", "Qty", f"{cur} each", f"{cur} total", "Comes from"]]
    tot_rows = []
    for g in sorted(groups, key=lambda x: ("Sub" not in x, "Bought" in x, x)):
        sub = sum(c["cost"] * c["quantity"] for c in groups[g])
        rows.append([P(f"<b>{g}</b>".replace("<b>", "").replace("</b>", "")), "", "", f"{sub:,.2f}", ""])
        tot_rows.append(len(rows) - 1)
        for c in groups[g]:
            rows.append([P(f"   {c['part_code']} · {c['name']}"), f"{c['quantity']:g}", f"{c['cost']:,.2f}",
                         f"{c['cost'] * c['quantity']:,.2f}", P(c["source"] + (" · EXAMPLE" if c.get("is_example") else ""))])
    rows.append(["Child parts total", "", "", f"{v('children_cost'):,.2f}", P(a.get("children_note", ""))])
    story.append(_table(rows, th, [W * .32, W * .07, W * .12, W * .13, W * .36], total_rows=tuple(tot_rows) + (len(rows) - 1,)))

    story.append(Paragraph("4. Joints (work content)", h2))
    rows = [["Joint", "Parts", "Process", "mm", "Count", "Sides", "Time s", f"{cur}", "Station"]]
    for j in a["joints"]:
        rows.append([j.get("id"), P(f"{j.get('a', '')}" + (f" – {j['b']}" if j.get("b") else "")), P(j.get("process_name", j.get("process"))),
                     f"{j.get('length_mm') or 0:,.0f}", f"{j.get('count') or 0:g}", f"{j.get('sides') or 1:g}", f"{j['time_s']:,.1f}",
                     f"{j['cost']:,.2f}", str(j.get("station", ""))])
    story.append(_table(rows, th, [W * .06, W * .25, W * .2, W * .09, W * .07, W * .06, W * .08, W * .09, W * .1]))
    story.append(P(f"Joint list: {a.get('joints_note', '')}. Joint cost = (MHR + operators × labour rate) × joint time + consumables; "
                   "the line cost below charges each station for the line cycle.", note))

    story.append(Paragraph("5. Line balancing and station layout", h2))
    rows = [["Station", "Machine", "Joints", "Work s", "Parallel", "Cycle s", "Operators", f"{cur} / piece"]]
    for s in a["stations"]:
        rows.append([str(s["no"]), s["machine_id"], P(", ".join(s["joints"])), f"{s['time_s']:,.1f}", f"{s['parallel']:g}",
                     f"{s['cycle_s']:,.1f}", f"{s['operators'] * s['parallel']:g}", f"{s['cost']:,.2f}"])
    rows.append(["Line", "", "", f"{sum(s['time_s'] for s in a['stations']):,.1f}", f"{sum(s['parallel'] for s in a['stations']):g}",
                 f"{a['cycle_s']:,.1f}", f"{sum(s['operators'] * s['parallel'] for s in a['stations']):g}", f"{v('joining_cost'):,.2f}"])
    story.append(_table(rows, th, [W * .08, W * .16, W * .2, W * .1, W * .1, W * .1, W * .11, W * .15], total_rows=(len(rows) - 1,)))
    story.append(Spacer(1, 2 * mm))
    story.append(_layout(a, W, th))
    story.append(P(f"Takt = working days × shifts × hours × 3600 × OEE ÷ annual volume = {a['takt_s']:,.1f} s. A station whose work "
                   "is longer than the takt runs in parallel; the line cycle is the slowest station.", note))

    story.append(Paragraph("6. Weld / assembly fixtures", h2))
    fx = a.get("fixtures") or []
    if fx:
        rows = [["Station", "Machine", "Parts held", "Plate mm", "Pads", "Locators", "Clamps", "Copies", f"One set {cur}", f"Total {cur}"]]
        for f in fx:
            lay = f["layout"]
            pl = lay["plate"]
            rows.append([str(f["no"]), lay["machine_id"] + (" (robot)" if lay["robotic"] else ""), P(", ".join(lay["names"])),
                         f"{pl[3] - pl[0]:.0f} × {pl[4] - pl[1]:.0f}", str(len(lay["pads"])), str(len(lay["locators"])),
                         str(len(lay["clamps"])), f"{f['copies']:g}", f"{f['each']:,.0f}", f"{f['total']:,.0f}"])
        rows.append(["Fixtures", "", "", "", "", "", "", "", "", f"{sum(f['total'] for f in fx):,.0f}"])
        story.append(_table(rows, th, [W * .07, W * .14, W * .22, W * .1, W * .06, W * .08, W * .07, W * .07, W * .09, W * .1],
                            total_rows=(len(rows) - 1,)))
    used = n.get("in:fixture_cost") or n.get("fixtures_cost")
    story.append(P(("No station holds two or more parts: no fixture. " if not fx else
                    "Each fixture is designed from the 3D (base plate, rest pads, locators, clamps) and costed from its BOM: plate steel, "
                    "machining, standard parts, design / build / try-out hours, robotic factor, tool overhead and profit (scope fixture). ")
                   + (f"A typed fixture cost of {cur} {a.get('fixture_cost') or 0:,.0f} replaces them. " if a.get("fixture_typed") else "")
                   + (f"Amortised over {v('in:lifetime_volume'):,.0f} assemblies: {cur} {v('calc:fixture_amortisation'):,.4f} per piece; "
                      "each station fixture is also a line of the project CAPEX plan." if used else ""), note))

    story.append(Paragraph("7. Basis (where each mark-up comes from)", h2))
    rows = [["Item", "Value", "Comes from"]]
    for i in tr.get("inputs", []):
        if i["variable"] in BASIS and i["node"] in n:
            nd = n[i["node"]]
            rows.append([nd["label"], f"{nd['value']:g} {nd.get('unit', '')}", P(source_text(nd))])
    story.append(_table(rows, th, [W * .3, W * .15, W * .55]))
    story += [Spacer(1, 3 * mm), P("The full step-by-step trace (every child cost, joint, station and rate) is in 'Part cost (PDF)' "
                                   "and 'Part cost (Excel)' of this assembly.", note)]
    doc.build(story, onFirstPage=_footer(part), onLaterPages=_footer(part))
    return buf.getvalue()


def _bars(items, width, th) -> Drawing:
    rows = [x for x in items if x[1]]
    h = 11
    d = Drawing(width, h * len(rows) + 4)
    lab_w, val_w = width * .4, width * .14
    bar_w = width - lab_w - val_w
    top = max((abs(x[1]) for x in rows), default=1) or 1
    for i, (label, val) in enumerate(rows):
        y = d.height - (i + 1) * h
        d.add(String(0, y + 2, label[:60], fontName="Helvetica", fontSize=7, fillColor=th["ink"]))
        d.add(Rect(lab_w, y + 1, max(0.5, bar_w * abs(val) / top), h - 3, fillColor=th["brand"], strokeColor=None))
        d.add(String(width, y + 2, f"{val:,.2f}", fontName="Helvetica", fontSize=7, textAnchor="end", fillColor=th["ink"]))
    return d


def _layout(a: dict, width, th) -> Drawing:
    """Station layout: boxes in flow order (parallel stations stacked), work time bar against the takt line."""
    st = a["stations"]
    gap = 8
    bw = max(40, (width - gap * (len(st) - 1)) / max(len(st), 1))
    rows = max((int(s["parallel"]) for s in st), default=1)
    box_h, bar_h = 26, 40
    d = Drawing(width, rows * (box_h + 4) + bar_h + 24)
    top = d.height - 4
    peak = max([a["takt_s"]] + [s["cycle_s"] for s in st]) or 1
    for i, s in enumerate(st):
        x = i * (bw + gap)
        for k in range(int(s["parallel"])):
            y = top - (k + 1) * (box_h + 4)
            d.add(Rect(x, y, bw, box_h, fillColor=th["alt"], strokeColor=th["border"]))
            d.add(String(x + 3, y + box_h - 9, f"S{s['no']}" + (f".{k + 1}" if s["parallel"] > 1 else ""), fontName="Helvetica-Bold",
                         fontSize=7, fillColor=th["ink"]))
            d.add(String(x + 3, y + 4, s["machine_id"][:max(6, int(bw / 4))], fontName="Helvetica", fontSize=6, fillColor=th["grey"]))
        if i < len(st) - 1:
            yy = top - box_h / 2 - 4
            d.add(Line(x + bw, yy, x + bw + gap, yy, strokeColor=th["grey"]))
        hb = bar_h * s["cycle_s"] / peak
        d.add(Rect(x + bw * .25, 10, bw * .5, hb, fillColor=th["brand"], strokeColor=None))
        d.add(String(x + bw / 2, 2, f"{s['cycle_s']:,.0f} s", fontName="Helvetica", fontSize=6, textAnchor="middle", fillColor=th["ink"]))
    yt = 10 + bar_h * a["takt_s"] / peak
    d.add(Line(0, yt, width, yt, strokeColor="#b91c1c", strokeDashArray=[3, 2]))
    d.add(String(width, yt + 2, f"takt {a['takt_s']:,.0f} s", fontName="Helvetica", fontSize=6.5, textAnchor="end", fillColor="#b91c1c"))
    return d


def _footer(part):
    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillGray(0.45)
        canvas.drawString(14 * mm, 8 * mm, f"Design to Cost · assembly costing · {part['part_code']}")
        canvas.drawRightString(A4[0] - 14 * mm, 8 * mm, f"page {doc.page}")
        canvas.restoreState()
    return draw
