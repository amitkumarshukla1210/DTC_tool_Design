"""The Revisions tab as a PDF (roadmap stage 78b, part A): every step of the part's flow with its state, its revisions (what
changed, made from, who / when), the risks accepted (red) and the set revisions (output packs). In every output pack."""

from __future__ import annotations

import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .pdf_report import _theme

STATE_BG = {"Pass": "#dcfce7", "Watch": "#fef9c3", "Fail": "#fee2e2", "Risk": "#fecaca", "Out of date": "#e5e7eb",
            "Not run": "#ffffff", "N/A": "#f3f4f6"}


def _esc(s) -> str:
    return str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def pdf(part_id: int, pack_rev: str | None = None) -> tuple[bytes, str]:
    from . import register, step_revs
    d = register.part_detail(part_id, with_rm=False)
    st = step_revs.status(part_id)
    th = _theme()
    ss = getSampleStyleSheet()
    small = ss["Normal"].clone("small", fontSize=7, leading=8.5)
    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=f"{d['part_code']} revisions and checks")
    P = lambda t, s=small: Paragraph(t, s)
    out = [Paragraph(f"<b>Revisions and checks</b> · {_esc(d['part_code'])} · {_esc(d['name'])}", ss["Title"]),
           P(f"Made {datetime.now():%Y-%m-%d %H:%M}" + (f" for output pack {pack_rev}" if pack_rev else "")
             + ". Each step has its own revisions; a step gets a new revision only when its own input or its result changed. "
               "Fail = a hard limit (owner's rule): it blocks the Tool BOM, cost and output until Fix or Go with risk.", ss["Normal"]),
           Spacer(1, 4 * mm)]
    g = st["gate"]
    if g["blocked"] or g["warnings"]:
        lines = ([f"<b>BLOCKED:</b> {_esc(g['message'])}"] if g["blocked"] else []) + [f"! {_esc(w)}" for w in g["warnings"]]
        t = Table([[P("<br/>".join(lines), ss["Normal"])]], colWidths=[None])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fee2e2")),
                               ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#b91c1c")),
                               ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#7f1d1d"))]))
        out += [t, Spacer(1, 4 * mm)]
    rows = [[P("<b>Step</b>"), P("<b>State now</b>"), P("<b>Rev</b>"), P("<b>Result / numbers</b>"), P("<b>Made from</b>"),
             P("<b>What changed</b>"), P("<b>Who / when</b>")]]
    styles = []
    short = {k: v.split(" (")[0] for k, v in step_revs.LABEL.items()}
    for s in st["steps"]:
        revs = s["revisions"] or [None]
        for i, r in enumerate(revs):
            mf = ", ".join(f"{short.get(k, k)} R{v:02d}" for k, v in ((r or {}).get("made_from") or {}).items())
            rows.append([P(f"<b>{_esc(s['label'])}</b>" if i == 0 else ""), P(_esc(s["state"]) if i == 0 else ""),
                         P(f"Rev{r['rev']:02d} {r['result']}" if r else "-"),
                         P(_esc((r or {}).get("detail") or (s["now"] if i == 0 else ""))[:400]), P(_esc(mf)),
                         P(_esc((r or {}).get("change") or "")), P(_esc(f"{(r or {}).get('created_by') or ''} {((r or {}).get('created_at') or '')[:16]}"))])
            if i == 0:
                styles.append(("BACKGROUND", (1, len(rows) - 1), (1, len(rows) - 1), colors.HexColor(STATE_BG.get(s["state"], "#ffffff"))))
    t = Table(rows, colWidths=[30 * mm, 20 * mm, 18 * mm, 80 * mm, 45 * mm, 45 * mm, 32 * mm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), th["head"]), ("TEXTCOLOR", (0, 0), (-1, 0), th["head_text"]),
                           ("GRID", (0, 0), (-1, -1), 0.3, th["border"]), ("VALIGN", (0, 0), (-1, -1), "TOP"), *styles]))
    out += [t, Spacer(1, 5 * mm)]
    if st["risks"]:
        rr = [[P("<b>Check</b>"), P("<b>Rev</b>"), P("<b>Failed with</b>"), P("<b>Reason (Go with risk)</b>"), P("<b>Accepted by / on</b>"),
               P("<b>Closed</b>")]]
        for r in st["risks"]:
            rr.append([P(_esc(r["label"])), P(f"Rev{r['step_rev']:02d}"), P(_esc(r["detail"])[:300]), P(_esc(r["reason"])),
                       P(_esc(f"{r['accepted_by']} {str(r['accepted_at'])[:16]}")),
                       P(_esc(f"{str(r['closed_at'])[:16]} {r['closed_note']}") if r.get("closed_at") else "<font color='#b91c1c'><b>OPEN</b></font>")])
        t = Table(rr, colWidths=[30 * mm, 14 * mm, 80 * mm, 60 * mm, 40 * mm, 46 * mm], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#b91c1c")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("GRID", (0, 0), (-1, -1), 0.3, th["border"]), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        out += [Paragraph("<b>Risks accepted (kept for ever)</b>", ss["Heading3"]), t, Spacer(1, 5 * mm)]
    if st["sets"]:
        sr = [[P("<b>Set revision (output pack)</b>"), P("<b>Status</b>"), P("<b>Made from</b>"), P("<b>Warnings</b>"), P("<b>Who / when</b>")]]
        for x in st["sets"]:
            mf = ", ".join(f"{short.get(k, k)} R{v['rev']:02d} {v['result']}" for k, v in (x["steps"] or {}).items())
            w = "; ".join(((x.get("gate") or {}).get("warnings") or []))
            sr.append([P(_esc(x["rev"])), P(_esc(x["status"])), P(_esc(mf) or "made before stage 78b"), P(_esc(w)),
                       P(_esc(f"{x['created_by']} {str(x['created_at'] or '')[:16]}"))])
        t = Table(sr, colWidths=[30 * mm, 18 * mm, 110 * mm, 70 * mm, 42 * mm], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), th["head"]), ("TEXTCOLOR", (0, 0), (-1, 0), th["head_text"]),
                               ("GRID", (0, 0), (-1, -1), 0.3, th["border"]), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        out += [Paragraph("<b>Set revisions: Tool / Mould Rev = cost Rev = output pack Rev</b>", ss["Heading3"]), t]
    doc.build(out)
    return bio.getvalue(), f"{d['part_code']}_revisions_and_checks.pdf"
