"""Part page, one page each (roadmap stage 73): Tool BOM, History and Output.

    Tool BOM   the tool parts of the 3D tool design (name, grade, hardness, size L × W × H, qty, made / standard, make /
               catalogue no.) and the tool cost BOM (element, qty, grade, make, standard part, weight each, price, line cost,
               source); the cost BOM is editable (register.save_bom_line: typed, the tool cost recalculates, history keeps it).
               Assemblies: the fixture BOM of each station (stage 72b). Excel and PDF.
    History    one timeline of everything that happened to the part: 3D revisions, RM / tool / part cost versions with the
               old → new INR and %, the change log (who changed which field, why), output packs; filter by type; two cost
               versions compared line by line (inputs, results, rates). Excel.
    Output     every output the part's process makes from its 3D (the Output pack catalogue), grouped, each with its live
               link and its state in the latest pack (ready / not possible and why / not checked yet).
"""

from __future__ import annotations

import io

from sqlalchemy import select

from . import projects_db as db
from . import register


class PageError(ValueError):
    pass


# ---------- Tool BOM ----------

def tool_bom(part_id: int) -> dict:
    d = register.part_detail(part_id, with_rm=False)
    out = {"part_id": part_id, "part_code": d["part_code"], "is_assembly": d["is_assembly"], "design": [], "design_note": "",
           "cost": [], "cost_note": "", "currency": "INR", "fixtures": []}
    if d["is_assembly"]:
        vs = register.piece_versions(part_id)
        tr = register.piece_trace(part_id, vs[0]["version"]) if vs else {}
        a = tr.get("assembly") or {}
        out["currency"] = tr.get("currency", "INR")
        out["fixtures"] = [{"no": f["no"], "machine_id": f["layout"]["machine_id"], "copies": f["copies"], "each": f["each"],
                            "total": f["total"], "bom": f["bom"]} for f in a.get("fixtures") or []]
        out["cost_note"] = ("Fixture BOM of each station from the stored assembly cost (Fixtures tab)." if out["fixtures"] else
                            "No station fixture: store the assembly cost (Part costing tab), or no station holds two parts.")
        return out
    try:
        s = register.tool_design_summary(part_id)
        for t in s["tools"]:
            for c in t["components"]:
                out["design"].append({"tool": t["name"], "no": c["no"], "name": c["name"], "qty": c["qty"],
                                      "kind": "standard part" if c["kind"] == "std" else c["kind"], "grade": c["material"] or "",
                                      "hardness": c["hardness"] or "", "make": c["std"] or "", "size": c["size"]})
        out["design_note"] = f"3D tool design of rev {s['rev']}: {len(s['tools'])} tool(s), {len(out['design'])} parts."
    except Exception as exc:  # noqa: BLE001 - no design possible yet: said on the page
        out["design_note"] = f"No 3D tool design: {exc}"
    vs = register.tool_versions(part_id)
    if not vs:
        out["cost_note"] = "No tool cost stored yet (Tool / mould cost)."
        return out
    tr = register.tool_trace(part_id, vs[0]["version"])
    out["currency"] = tr.get("currency", "INR")
    typed = (d.get("tool_inputs") or {}).get("bom") or {}
    for line in tr.get("lines") or []:
        if line.get("category") == "process":
            src = "calculated (process)"
        else:
            src = "typed" if line["key"] in typed or line.get("changed") else "calculated"
        out["cost"].append({"key": line["key"], "die": line.get("die") or "", "element": line["element"], "category": line["category"],
                            "qty": line.get("quantity"), "grade": line.get("grade") or "", "grade_reason": line.get("grade_reason") or "",
                            "make": line.get("make") or "", "std_part": line.get("std_part") or "",
                            "part_number": line.get("part_number") or "", "process": line.get("process") or "",
                            "weight_each_kg": line.get("weight_each_kg") or 0, "total": line.get("total") or 0,
                            "typed": typed.get(line["key"]) or {}, "source": src, "is_example": bool(line.get("is_example"))})
    out["cost_note"] = f"Tool cost version {vs[0]['version']} (rev {vs[0]['rev']}, {vs[0]['as_of']}): {len(out['cost'])} lines."
    out["tool_total"] = tr.get("value")
    return out


def _size(s) -> str:
    return " × ".join(f"{v:g}" for v in s) if s else ""


def tool_bom_xlsx(part_id: int) -> tuple[bytes, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    b = tool_bom(part_id)
    wb = Workbook()
    ws = wb.active

    def sheet(ws, title, head, rows):
        ws.title = title
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(r)
    if b["is_assembly"]:
        sheet(ws, "Fixture BOM", ["Station", "Machine", "Item", "Name", "Specification", "Code", "Make", "Qty", "Price each", "Currency"],
              [[f["no"], f["machine_id"], r["item"], r["name"], r["spec"], r["code"], r["make"], r["qty"], r.get("price"), r.get("currency")]
               for f in b["fixtures"] for r in f["bom"]])
    else:
        sheet(ws, "Tool parts (3D design)", ["Tool", "No.", "Name", "Qty", "Made / standard", "Grade", "Hardness", "Size L × W × H mm",
                                            "Make / catalogue no."],
              [[r["tool"], r["no"], r["name"], r["qty"], r["kind"], r["grade"], r["hardness"], _size(r["size"]), r["make"]] for r in b["design"]])
        sheet(wb.create_sheet(), "Cost BOM", ["Die", "Element", "Kind", "Qty", "Grade", "Make", "Standard part", "Part no.", "Process",
                                              "Weight each kg", f"Line ({b['currency']})", "Source", "EXAMPLE"],
              [[r["die"], r["element"], r["category"], r["qty"], r["grade"], r["make"], r["std_part"], r["part_number"], r["process"],
                round(r["weight_each_kg"], 3), round(r["total"], 2), r["source"], "yes" if r["is_example"] else ""] for r in b["cost"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"{b['part_code']}_tool_bom.xlsx"


def tool_bom_pdf(part_id: int) -> tuple[bytes, str]:
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .drawings import _doc, _styles
    b = tool_bom(part_id)
    theme, _ss, st = _styles()
    P = lambda t: Paragraph(str(t), st["c"])  # noqa: E731

    def table(head, rows, widths):
        t = Table([[P(h) for h in head]] + [[P(x) for x in r] for r in rows], colWidths=[w * mm for w in widths], repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t
    story = [drawing_style.pdf_header(st, "TOOL BILL OF MATERIAL", f"{b['part_code']}")]
    if b["is_assembly"]:
        story.append(Paragraph(b["cost_note"], st["n"]))
        for f in b["fixtures"]:
            story += [Spacer(1, 3 * mm), Paragraph(f"<b>Station {f['no']} · {f['machine_id']}</b> · copies {f['copies']:g} · one set "
                                                   f"{b['currency']} {f['each']:,.0f}", st["c"]),
                      table(["#", "Item", "Specification", "Code / make", "Qty"],
                            [[r["item"], r["name"], r["spec"], f"{r['code']} {r['make']}".strip() or "made", r["qty"]] for r in f["bom"]],
                            [10, 40, 150, 70, 15])]
    else:
        story += [Paragraph(f"<b>Tool parts (3D design)</b> · {b['design_note']}", st["c"]),
                  table(["Tool", "No.", "Name", "Qty", "Kind", "Grade", "Hardness", "Size L × W × H mm", "Make / catalogue no."],
                        [[r["tool"], r["no"], r["name"], r["qty"], r["kind"], r["grade"], r["hardness"], _size(r["size"]), r["make"]]
                         for r in b["design"]], [40, 14, 70, 12, 26, 40, 26, 50, 90]),
                  Spacer(1, 4 * mm), Paragraph(f"<b>Cost BOM</b> · {b['cost_note']}", st["c"]),
                  table(["Element", "Kind", "Qty", "Grade", "Make", "Standard part", "kg each", f"Line {b['currency']}", "Source"],
                        [[r["element"], r["category"], f"{r['qty'] or 0:g}", r["grade"], r["make"], f"{r['std_part']} {r['part_number']}".strip(),
                          f"{r['weight_each_kg']:,.2f}", f"{r['total']:,.0f}", r["source"] + (" · EXAMPLE" if r["is_example"] else "")]
                         for r in b["cost"]], [80, 22, 14, 40, 40, 50, 20, 28, 50])]
    buf = io.BytesIO()
    _doc(buf, f"Tool BOM {b['part_code']}").build(story)
    return buf.getvalue(), f"{b['part_code']}_tool_bom.pdf"


# ---------- History ----------

KINDS = ("revision", "rm_cost", "tool_cost", "part_cost", "change", "output_pack")


def _when(v) -> str:
    return v.isoformat(timespec="seconds") if hasattr(v, "isoformat") else str(v or "")


def timeline(part_id: int) -> dict:
    d = register.part_detail(part_id, with_rm=False)
    ev = []
    for r in d["revisions"]:
        ev.append({"at": str(r["created_at"]), "who": r.get("created_by") or "", "kind": "revision", "title": f"3D revision {r['rev']}",
                   "detail": (r.get("change_note") or "") + (f" · {r['original_name']}" if r.get("original_name") else ""),
                   "ref": {"revision_id": r["id"]}})

    def versions(table, value_col, kind, label, extra=None):
        with db.engine().connect() as conn:
            rows = conn.execute(select(*[c for c in table.c if c.name != "trace"]).where(table.c.part_id == part_id)
                                .order_by(table.c.version)).mappings().all()
        prev = None
        for r in rows:
            v = r[value_col]
            delta = (v - prev) if (v is not None and prev is not None) else None
            pct = (delta / prev * 100) if delta is not None and prev else None
            text = f"INR {v:,.2f}" if v is not None else "no value"
            if delta is not None:
                text = f"INR {prev:,.2f} → {v:,.2f} ({delta:+,.2f}, {pct:+.1f} %)"
            if extra:
                text += extra(r)
            ev.append({"at": _when(r["created_at"]), "who": r["created_by"] or "", "kind": kind, "title": f"{label} version {r['version']}",
                       "detail": f"{text} · rev {r['rev']} · rates {r['as_of']}" + (f" · {r['reason']}" if r["reason"] else ""),
                       "value_inr": v, "delta_inr": delta, "delta_pct": pct, "ref": {"version": r["version"]}})
            prev = v if v is not None else prev
    versions(db.rm_costs, "net_rm_cost_inr", "rm_cost", "RM cost")
    versions(db.tool_costs, "tool_cost_inr", "tool_cost", "Tool cost",
             lambda r: f" · CAPEX INR {r['tool_capex_inr']:,.0f}" if r["tool_capex_inr"] is not None else "")
    versions(db.piece_costs, "piece_cost_inr", "part_cost", "Part cost")
    for h in d["history"]:
        ev.append({"at": str(h["at"]), "who": h.get("user") or "", "kind": "change", "title": str(h["action"]).replace("_", " "),
                   "detail": _detail(h.get("detail")), "ref": {}})
    with db.engine().connect() as conn:
        packs = conn.execute(select(db.output_packs.c.rev_no, db.output_packs.c.status, db.output_packs.c.created_by,
                                    db.output_packs.c.created_at, db.output_packs.c.zip_name)
                             .where(db.output_packs.c.part_id == part_id)).mappings().all()
    for p in packs:
        ev.append({"at": _when(p["created_at"]), "who": p["created_by"] or "", "kind": "output_pack", "title": f"Output pack Rev.{p['rev_no']:02d}",
                   "detail": f"{p['status']}" + (f" · {p['zip_name']}" if p["zip_name"] else ""), "ref": {"rev_no": p["rev_no"]}})
    # Newest first. Events made in the same second (a fast re-cost saves two versions at once) keep the order
    # they were made in: each kind is added oldest first, so the later one in the list is the newer one.
    order = {id(e): i for i, e in enumerate(ev)}
    ev.sort(key=lambda e: (e["at"], order[id(e)]), reverse=True)
    counts = {k: sum(1 for e in ev if e["kind"] == k) for k in KINDS}
    return {"part_id": part_id, "part_code": d["part_code"], "events": ev, "counts": counts,
            "versions": {k: [e["ref"]["version"] for e in ev if e["kind"] == k][::-1] for k in ("rm_cost", "tool_cost", "part_cost")}}


def _detail(det) -> str:
    if not det:
        return ""
    if not isinstance(det, dict):
        return str(det)
    out = []
    for k, v in det.items():
        if isinstance(v, dict) and set(v) >= {"old", "new"}:
            out.append(f"{k}: {_short(v['old'])} → {_short(v['new'])}")
        else:
            out.append(f"{k}: {_short(v)}")
    return "; ".join(out)


def _short(v) -> str:
    s = str(v)
    return s if len(s) <= 80 else s[:77] + "…"


def compare(part_id: int, kind: str, a: int, b: int) -> dict:
    """Two stored cost versions line by line: every result / input that changed, and the rates that changed."""
    getters = {"rm_cost": register.rm_trace if hasattr(register, "rm_trace") else None, "tool_cost": register.tool_trace,
               "part_cost": register.piece_trace}
    if kind not in getters:
        raise PageError("Compare rm_cost, tool_cost or part_cost versions.")
    if kind == "rm_cost":
        def get(v):
            with db.engine().connect() as conn:
                r = conn.execute(select(db.rm_costs.c.trace).where(db.rm_costs.c.part_id == part_id, db.rm_costs.c.version == v)).first()
            if not r:
                raise PageError(f"RM cost version {v} does not exist.")
            return r[0]
    else:
        def get(v):
            try:
                return getters[kind](part_id, v)
            except register.RegisterError as exc:
                raise PageError(str(exc)) from None
    ta, tb = get(a), get(b)
    na, nb = ta.get("nodes", {}), tb.get("nodes", {})
    rows = []
    for k in sorted(set(na) | set(nb)):
        x, y = na.get(k), nb.get(k)
        vx = x.get("value") if x else None
        vy = y.get("value") if y else None
        if not isinstance(vx, (int, float)) and not isinstance(vy, (int, float)):
            continue
        if vx is not None and vy is not None and abs(vx - vy) <= 1e-9 * max(1, abs(vx)):
            continue
        n = y or x
        if ":" in k and not (k.startswith("calc:") or k.startswith("in:")):     # deep sub-trace nodes: the top lines tell the story
            continue
        rows.append({"node": k, "label": n.get("label") or k, "unit": n.get("unit") or "", "a": vx, "b": vy,
                     "delta": (vy - vx) if vx is not None and vy is not None else None})
    rates = register._rate_changes(ta.get("rates_used") or [], tb.get("rates_used") or [])
    return {"kind": kind, "a": a, "b": b, "value_a": ta.get("value_inr", ta.get("value")), "value_b": tb.get("value_inr", tb.get("value")),
            "rows": rows[:200], "rates": rates}


def timeline_xlsx(part_id: int) -> tuple[bytes, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    t = timeline(part_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "History"
    ws.append(["When", "Who", "Type", "What", "Details", "Value INR", "Change INR", "Change %"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for e in t["events"]:
        ws.append([e["at"][:19].replace("T", " "), e["who"], e["kind"].replace("_", " "), e["title"], e["detail"], e.get("value_inr"),
                   e.get("delta_inr"), round(e["delta_pct"], 2) if e.get("delta_pct") is not None else None])
    ws.column_dimensions["E"].width = 90
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"{t['part_code']}_history.xlsx"


# ---------- Output ----------

def pct_band(pct) -> str:
    """Colour of an output card by the % it shows (stage 77j, Amit's rule): 100 % = done (green, white text),
    1 % to 99.99 % = run (dark grey, white text), below 1 % or no % = wait (white, black text)."""
    p = float(pct or 0)
    return "done" if p >= 100 else "run" if p >= 1 else "wait"


def _pack_files(part_id: int, pack_id: int, n: int, it: dict) -> list[dict]:
    """The files a pack holds for one output: [{name, url}] (the download of each on its own); [] when it holds none."""
    files = it.get("files") or ([it] if it.get("file_id") else [])
    base = f"/api/parts/{part_id}/output-packs/{pack_id}/items/{n}"
    out = [{"name": f.get("filename") or it["label"], "label": f.get("label") or it["label"],
            "kind": (f.get("filename") or "").rsplit(".", 1)[-1].upper() if "." in (f.get("filename") or "") else "",
            "url": base + (f"?k={k}" if k else "")} for k, f in enumerate(files) if f.get("file_id")]
    kinds = [f["kind"] for f in out]
    for i, f in enumerate(out):              # button text: PDF / MP4, or PDF 1 / PDF 2 when two files are of one type
        f["short"] = (f["kind"] if kinds.count(f["kind"]) == 1 else f"{f['kind']} {kinds[:i + 1].count(f['kind'])}").strip() or str(i + 1)
    return out


def outputs(part_id: int) -> dict:
    """Every output of the part's process, grouped like the Output pack, with its live link and its state in the latest pack."""
    from . import output_pack
    ov = output_pack.overview(part_id)
    latest = ov["packs"][0] if ov["packs"] else None
    done = {it["label"]: it for it in (latest or {}).get("items") or []} if latest else {}
    # stage 77h: a file made by an earlier pack stays usable while a newer pack waits, runs, failed or was stopped - the
    # newest DONE file of each item is shown (with its revision), not "waiting"
    older = {}
    # owner, 1 Jan 2027: only the final revision's data - a simulation / FEA file of an older pack made from an earlier revision of its step
    # (e.g. Simulation 2 Rev.01 while the step is at Rev.02) is not offered; older revisions stay on the step's Revisions page
    final = {}
    try:
        from . import step_revs
        final = {k: h[-1]["rev"] for k, h in step_revs._rows(part_id).items() if h}
    except Exception:  # noqa: BLE001
        pass
    step_of = {"sim": "sim2", "fea": "fea"}
    for pk in ov["packs"][1:] if latest else []:
        if pk.get("status") not in ("done", "failed", "stopped"):
            continue
        for k, it in enumerate(pk.get("items") or []):
            st = step_of.get(it.get("group")) if it.get("kind") != "get" else None
            made = ((pk.get("steps") or {}).get(st) or {}).get("rev") if st else None
            if st and st in final and made != final[st]:
                continue
            if it.get("status") == "done" and it["label"] not in older:
                older[it["label"]] = (pk, k)
    # a file that waited for a decision (failed check) is not "not possible": say which check, as it is now
    gate = None
    if latest and output_pack.blocked_items(latest):
        from . import step_revs
        gate = step_revs.gate(part_id)
    groups = []
    steps_files = ov.get("steps_files") or {}
    from .output_pack import _part_cost_done
    pc_wait = _part_cost_done(part_id) if ov["part_type"] not in ("assembly", "fin") else ""
    for col in ov["columns"]:
        items = []
        for x in output_pack.catalogue(ov["part_type"]):
            if x["group"] != col["key"]:
                continue
            it = done.get(x["label"])
            earlier = False
            state = "unchecked"
            reason = "Make the output pack to check this file." if not latest else ""
            if it:
                state = {"done": "ready", "n/a": "not_possible", "failed": "failed"}.get(it.get("status"), it.get("status") or "unchecked")
                reason = it.get("reason") or it.get("note") or ""
                if gate is not None and it in output_pack.blocked_items(latest):
                    names = " and ".join(b["label"] + (f" Rev.{b['rev']:02d}" if b["rev"] is not None else "") for b in gate["blocked"])
                    state, reason = ("blocked", f"{names} failed: open it on the left and choose Fix or Go with risk") if names else (
                        "unchecked", "The failed check is decided now. Press Make output pack to make this file.")
            link = f"/api/parts/{part_id}/{x['path']}" if x["kind"] == "get" else None
            # owner, 2 Jan 2027: one download button per file the pack holds for this output. A simulation / FEA job card holds no
            # file of its own (its report and video are in "Saved simulation runs" / "FEA results"): it gets no "From pack" (was a
            # 404 "not made"); an output with several files (PDF + video) gets a button for each, not only the first
            in_latest = bool(it and it.get("status") == "done" and latest)
            pack_files = _pack_files(part_id, latest["id"], it.get("n", latest["items"].index(it)), it) if in_latest else []
            if not in_latest and x["label"] in older:
                pk, k = older[x["label"]]
                pack_files = _pack_files(part_id, pk["id"], k, pk["items"][k])
                if latest.get("status") not in ("running", "queued"):
                    state, reason = "ready", f"from {pk['rev']}"        # the newer pack stopped / failed: the older file stands
                elif (it or {}).get("status") in (None, "waiting", "running"):
                    # stage 77k (Amit): while the newer pack waits or runs, the finished older file counts as ready (green,
                    # 100 %); the newer pack's state is said in the reason (was: "waiting 0 %" on every card)
                    now = (f"{latest['rev']} making {round((it or {}).get('pct') or 0)} %" if (it or {}).get("status") == "running"
                           else f"{latest['rev']} in line" if latest.get("status") == "queued" else f"{latest['rev']} waiting")
                    state, reason, earlier = "ready", f"from {pk['rev']} · {now}", True
                if ov["out_of_date"]:
                    reason += " (made before the last change)"
            # owner, 2 Jan 2027, rule 3: the step that makes the file is done -> its file is here now, without a pack; made but its
            # decision table is still open -> the file is here to look at, "waits for your decision"
            sf = steps_files.get(x["label"])
            waited = state == "not_possible" and str(reason or "").startswith("Waits for Part costing")   # the pack waited for the step
            if sf and (waited or (not in_latest and not earlier and state in ("unchecked", "waiting", "blocked"))):
                state = "ready" if sf["state"] == "ready" else "blocked"
                reason = sf["note"]
                pack_files = [{"name": f["filename"], "label": f["label"], "kind": f["filename"].rsplit(".", 1)[-1].upper(), "url": f["url"],
                               "short": f["filename"].rsplit(".", 1)[-1].upper(), "from_step": True} for f in sf["files"]
                              if x["kind"] != "get"]                     # a file made on click has its Open button already
            if x["group"] == "part_cost" and pc_wait:       # owner, 2 Jan 2027: no part cost file while Part costing is not done
                state, reason, pack_files = "blocked", pc_wait, []
            pack_file = pack_files[0]["url"] if pack_files else None
            if latest and latest.get("status") == "queued" and state == "waiting" and not reason and latest.get("place"):
                reason = f"in line, place {latest['place']}"            # stage 77j: why it waits (was: no reason at all)
            raw = (it or {}).get("status")
            pct = 100 if state == "ready" else ((it or {}).get("pct") or 0) if raw == "running" else 0 if raw == "waiting" else None
            items.append({"label": x["label"], "kind": x["kind"], "link": link, "pack_file": pack_file, "pack_files": pack_files,
                          "state": state, "reason": reason,
                          "pct": pct, "band": pct_band(pct), "earlier": earlier,
                          "tab": {"sim": "sim", "fea": "fea"}.get(x["group"]) if x["kind"] != "get" else None})
        groups.append({"key": col["key"], "label": col["label"], "items": items})
    every = [it for g in groups for it in g["items"]]
    return {"part_id": part_id, "part_type": ov["part_type"], "groups": groups, "out_of_date": ov["out_of_date"], "gate": gate,
            "files_ready": sum(1 for it in every if it["state"] == "ready"), "files_total": len(every),
            "files_with_file": sum(1 for it in every if it["pack_file"]),
            "files_earlier": sum(1 for it in every if it["earlier"]),
            "latest": {k: latest.get(k) for k in ("id", "rev", "status", "progress", "zip_name", "created_at", "step", "place", "line_text")}
            if latest else None}
