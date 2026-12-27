"""One earlier revision of a step, as it was: view and download, never edited (owner's decisions 25 Dec 2026).

    1. An old (Obsolete) revision can be viewed and downloaded only.
    2. Every step keeps its own revision numbers; only a step that changed gets a new one (step_revs).
    3. Every revision is kept for ever, the tool design with its 3D.

keep()  when step_revs records a revision, what the step showed is stored with it (table step_snapshots): the tables of the step,
        and for the tool design the design itself (a compressed file in the CAD storage, so it is in every backup). The 3D viewer,
        STEP, STL and drawings are made from it when you click them.
view()  the revision for the part page: its result, numbers, what changed, what replaced it, its tables, pictures, downloads.
        FEA and Simulation 2 runs and the cost versions were always stored: they open for revisions made before this too. A tool
        design replaced before this has its result and numbers only (its 3D was not kept) and says so.
file()  a download of an earlier tool design; report() any revision as a PDF. A replaced one is marked OBSOLETE.
"""

from __future__ import annotations

import io
import pickle
import zlib

from sqlalchemy import select

from . import projects_db as db

FILES = {"html": "3D viewer", "step": "Assembly 3D (STEP)", "stl": "Assembly STL", "pdf": "Drawing set (PDF)"}
SNAPSHOT = ("design_analysis", "strip_layout", "stage_drawings", "sim1", "tool_design")       # the others are stored as runs / cost versions
PART_STEPS = ("design_analysis", "strip_layout", "stage_drawings", "sim1")  # about the part, not the tool
MARK = "OBSOLETE"


class ViewError(ValueError):
    pass


def _name(rev: int) -> str:
    return f"Rev.{int(rev):02d}"


def _num(v, d=2):
    if isinstance(v, bool) or v is None:
        return {True: "yes", False: "no", None: ""}[v]
    return f"{v:,.{d}f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def _table(title, columns, rows, note="") -> dict:
    return {"title": title, "columns": list(columns), "rows": [[_num(c) for c in r] for r in rows], "note": note}


# ---------- kept when the revision is made ----------

def _design_analysis(part_id) -> list[dict]:
    from . import design_analysis
    got = design_analysis.kept(part_id) or {}
    out = [_table(s["title"], ("Feature", "Value", "Unit", "Note", "Check"),
                  [(r.get("name"), r.get("value"), r.get("unit"), r.get("note"),
                    {"ok": "OK", "warn": "Watch", "bad": "Not OK"}.get(r.get("status"), "")) for r in s.get("rows") or []])
           for s in got.get("sections") or []]
    return out + [_table(s["title"], ("Rule", "Calculation", "Value", "Unit", "Source"),
                         [(r.get("label"), r.get("calc") or r.get("formula"), r.get("value"), r.get("unit"), r.get("source"))
                          for r in s.get("rows") or []]) for s in got.get("logic") or []]


def _strip_layout(part_id) -> list[dict]:
    from . import register
    got = register.peek_live("sheet_layout", part_id) or {}
    fp, best = got.get("flat_pattern") or {}, (got.get("strip") or {}).get("best") or {}
    out = [_table("Blank (flat pattern)", ("Item", "Value"),
                  [("Method", fp.get("method")), ("Length mm", fp.get("length_mm")), ("Width mm", fp.get("width_mm")),
                   ("Area mm²", fp.get("area_mm2")), ("Holes", len(fp.get("holes") or [])), ("Bends", len(fp.get("bends") or []))])]
    if best.get("values"):
        out.append(_table(f"Strip layout: {best.get('feed') or ''}", ("Item", "Value"),
                          [(k.replace("_", " "), v) for k, v in best["values"].items() if isinstance(v, (int, float, str))]))
    if got.get("strip_rows"):
        out.append(_table("Material per part", ("Tool", "Pitch mm", "Strip width mm", "Material yield %", "Used"),
                          [(r.get("tool"), r.get("pitch_mm"), r.get("strip_width_mm"), r.get("material_yield_pct"), r.get("used"))
                           for r in got["strip_rows"]]))
    return out


def _stage_drawings(part_id) -> list[dict]:
    from . import stage_parts
    b = stage_parts.kept(part_id)
    if not b:
        return []
    out = [_table("Stages" if b["mode"] != "progressive" else "Stations", ("No.", "Stage", "Goes in", "Size mm", "Weight g", "Comes out", "Size mm", "Weight g", "Scrap", "Scrap g"),
                  [(s["no"], s["title"], s["input"]["name"], s["input"]["size"], s["input"]["weight_g"], s["output"]["name"], s["output"]["size"],
                    s["output"]["weight_g"], s["scrap"], s["scrap_g"]) for s in b["stages"]], " ".join(b["notes"]))]
    return out + [_table(f"Sizes to check: {s['title']}", ("No.", "Size", "Qty", "Nominal", "Tolerance ±", "Smallest", "Largest", "Unit"),
                         [(z["no"], z["label"], z["qty"], z["nominal"], *(("reference", "", "") if z.get("ref") or z.get("tol") is None
                                                                       else (z["tol"], z["min"], z["max"])), z["unit"]) for z in s["sizes"]]) for s in b["stages"]]


def _sim1(part_id) -> list[dict]:
    from . import register, step_revs
    if step_revs.part_type(part_id) == "sheet_metal":
        c = register.crack_check_result(part_id)
        return [_table("Crack check per feature", ("Feature", "Value", "Limit", "Unit", "Used %", "Result", "Note"),
                       [(r.get("label"), r.get("value"), r.get("limit"), r.get("unit"), r.get("util_pct"),
                         {"red": "Fail", "amber": "Watch", "green": "OK"}.get(r.get("status"), ""), r.get("message"))
                        for r in c.get("rows") or []])]
    got = register.simulation_kept(part_id)
    if not got:
        return []
    res = got[2]
    return [_table("Corrections required", ("Correction",), [(c,) for c in res.get("corrections") or []] or [("None",)]),
            _table("Calculation", ("Step", "Formula", "Value", "Unit"),
                   [(s.get("label") or s.get("name"), s.get("calc") or s.get("formula"), s.get("value"), s.get("unit"))
                    for s in res.get("steps") or []])]


def _design_tables(summary: dict) -> list[dict]:
    out = []
    if summary.get("changes"):
        out.append(_table("Corrections in this design", ("Drawing revision", "By", "What"),
                          [(f"Rev{h['rev']:02d}", h["by"], "; ".join(h["what"])) for h in summary["changes"]]))
    for t in summary["tools"]:
        out.append(_table(f"Tool {t['stage']}: {t['name']}", ("Item", "Qty", "Part", "Material", "Hardness", "Make / standard part", "Size mm"),
                          [(c["no"], c["qty"], c["name"], c["material"], c["hardness"], c["std"], " × ".join(f"{v:g}" for v in c["size"]))
                           for c in t["components"]], "; ".join(str(n) for n in t.get("notes") or [])))
    return out


def _get(conn, part_id: int, step: str, rev: int) -> dict | None:
    s = db.step_snapshots
    r = conn.execute(select(s).where((s.c.part_id == part_id) & (s.c.step == step) & (s.c.rev == rev))).mappings().first()
    return dict(r) if r else None


def _tables(part_id: int, step: str) -> list[dict]:
    return {"design_analysis": _design_analysis, "strip_layout": _strip_layout, "stage_drawings": _stage_drawings, "sim1": _sim1}[step](part_id)


def same_content(part_id: int, step: str, rev: int) -> bool:
    """What the step shows now is what its kept revision `rev` shows (False when that one was not kept)."""
    with db.engine().connect() as conn:
        snap = _get(conn, part_id, step, rev)
    if not snap or not snap["data"].get("tables"):
        return False
    if step == "tool_design":
        from . import register
        if not snap["data"].get("digest"):           # kept before the 3D was compared: cannot tell
            return False
        _, _, designs = register.tool_designs(part_id)
        return snap["data"]["digest"] == _digest(designs) and snap["data"]["tables"] == _design_tables(register.tool_design_summary(part_id))
    return snap["data"]["tables"] == _tables(part_id, step)


def _digest(designs: list) -> str:
    """The 3D of a tool design in short: per part its corner points (count and sums) and its place, so a moved or resized hole counts."""
    import hashlib
    import json
    out = []
    for k, des in designs:
        for c in des["components"]:
            pts = [v.toTuple() for v in c.shape.Vertices()]
            out.append([k, des["key"], int(des.get("design_rev") or 0), c.no, c.name, len(pts), [[round(x, 2) + 0.0 for x in at] for at in c.locs],
                        [round(sum(p[i] for p in pts), 1) + 0.0 for i in range(3)], [round(sum(p[i] ** 2 for p in pts), 0) + 0.0 for i in range(3)]])
    return hashlib.sha1(json.dumps(out, default=str).encode()).hexdigest()


def keep(part_id: int, step: str, rev: int, still) -> bool:
    """Store what the step shows now as its revision `rev` (once). still(): the part's data is still what the revision was made
    from - asked after reading, so a change in between is never stored under the wrong revision."""
    from . import file_store, register
    if step not in SNAPSHOT:
        return False
    with db.engine().connect() as conn:
        if _get(conn, part_id, step, rev):
            return False
    blob = None
    if step == "tool_design":
        summary = register.tool_design_summary(part_id)
        d, prev, designs = register.tool_designs(part_id)
        tables = _design_tables(summary)
        tools = [{"key": t["key"], "stage": t["stage"], "name": t["name"]} for t in summary["tools"]]
        blob = zlib.compress(pickle.dumps((d, prev, designs), protocol=pickle.HIGHEST_PROTOCOL), 6)
        data = {"tables": tables, "tools": tools, "design_rev": summary["design_rev"], "digest": _digest(designs)}
    elif step == "stage_drawings":
        from . import stage_parts
        got = stage_parts.for_part(part_id)
        blob = zlib.compress(pickle.dumps(got, protocol=pickle.HIGHEST_PROTOCOL), 6)
        data = {"tables": _tables(part_id, step), "stages": [{"no": s["no"], "title": s["title"]} for s in got[2]["stages"]]}
    else:
        data = {"tables": _tables(part_id, step)}
    if not still():
        return False
    with db.engine().begin() as conn:
        if _get(conn, part_id, step, rev):
            return False
        fid = file_store.put(blob, f"{step}_{part_id}_{rev:02d}.dtcdesign", f"{step.replace('_', ' ')} revision", conn)["id"] if blob else None
        conn.execute(db.step_snapshots.insert().values(part_id=part_id, step=step, rev=rev, data=data, file_id=fid))
    return True


# ---------- shown ----------

def _part_cost_revs(part_id: int) -> list[dict]:
    """Part costing has no step of its own: its stored versions are its revisions (version 1 = Rev.00)."""
    from . import register
    t = db.piece_costs
    with db.engine().connect() as conn:
        at = {r.version: r.created_at for r in conn.execute(select(t.c.version, t.c.created_at).where(t.c.part_id == part_id))}
    return [{"rev": v["version"] - 1, "part_rev": v["rev"], "result": "Pass", "made_from": {}, "change": v["reason"], "source": {},
             "detail": f"{v['currency']} {v['piece_cost']:,.2f} per piece, rates of {v['as_of']}", "created_by": v["created_by"],
             "created_at": at.get(v["version"]), "numbers": {"piece_inr": v["piece_cost_inr"], "piece_version": v["version"]}}
            for v in reversed(register.piece_versions(part_id))]


def _revs(part_id: int, step: str) -> list[dict]:
    if step == "part_cost":
        return _part_cost_revs(part_id)
    s = db.step_revisions
    with db.engine().connect() as conn:
        return [dict(r) for r in conn.execute(select(s).where((s.c.part_id == part_id) & (s.c.step == step)).order_by(s.c.rev)).mappings()]


def _label(step: str) -> str:
    from . import step_revs
    return step_revs.LABEL.get(step) or "Part costing"


def _find(part_id: int, step: str, rev: int) -> tuple[dict, dict | None]:
    """(the revision, the one that replaced it or None)"""
    from . import step_revs
    if step not in step_revs.LABEL and step != "part_cost":
        raise ViewError(f"There is no step '{step}'.")
    rows = _revs(part_id, step)
    for i, r in enumerate(rows):
        if r["rev"] == rev:
            return r, rows[i + 1] if i + 1 < len(rows) else None
    raise ViewError(f"{_label(step)} has no {_name(rev)}.")


def _runs(part_id: int, ids: list) -> list[dict]:
    t = db.tool_fea_runs
    with db.engine().connect() as conn:
        rows = conn.execute(select(t.c.id, t.c.tool_key, t.c.item, t.c.name, t.c.result).where(
            (t.c.part_id == part_id) & t.c.id.in_(ids or [0])).order_by(t.c.id)).mappings().all()
    return [dict(r) for r in rows]


def _decision(x: dict | None) -> str:
    x = x or {}
    return {"risk": f"Go with risk: {x.get('reason')} ({x.get('by')}, {str(x.get('at') or '')[:10]})", "correct": "Do correction"}.get(x.get("decision"), "")


def _version(table, part_id: int, vid) -> dict:
    if not vid:
        return {}
    with db.engine().connect() as conn:
        r = conn.execute(select(table).where((table.c.id == vid) & (table.c.part_id == part_id))).mappings().first()
    return dict(r) if r else {}


def _bom_table(tr: dict) -> dict:
    return _table("Tool cost lines", ("Element", "Qty", "Grade", "Make", "Process", f"Total {tr.get('currency') or 'INR'}"),
                  [(x.get("element"), x.get("quantity"), x.get("grade"), x.get("make"), x.get("process"),
                    f"{x.get('total') or 0:,.0f}") for x in tr.get("lines") or []])


def _fill(part_id: int, step: str, r: dict, out: dict) -> None:
    from . import register
    base = f"/api/parts/{part_id}"
    n, src = r.get("numbers") or {}, r.get("source") or {}
    with db.engine().connect() as conn:
        snap = _get(conn, part_id, step, r["rev"])
        design = snap if step == "tool_design" else _get(conn, part_id, "tool_design", (r.get("made_from") or {}).get("tool_design", -1)) \
            if step == "tool_bom" else None
    if step == "tool_bom" and design:
        out["tables"] += [t for t in design["data"]["tables"] if t["title"].startswith("Tool ")]
    if snap:
        out["tables"] += snap["data"]["tables"]
    if step == "tool_design":
        if snap and snap["file_id"]:
            u = f"{base}/steps/tool_design/{r['rev']}/file"
            for t in snap["data"]["tools"]:
                q = f"?die={t['key']}"
                out["pictures"].append({"title": f"Tool {t['stage']}: {t['name']}", "url": f"{u}/png{q}"})
                out["downloads"] += [{"label": f"Tool {t['stage']}: {FILES[k]}", "url": f"{u}/{k}{q}", "view": k == "html"} for k in FILES]
        else:
            out["note"] = ("The 3D and drawings of this tool design were not kept: it was replaced before the software stored every "
                           "revision. Its result and numbers are below.")
    elif step == "stage_drawings" and snap and snap["file_id"]:
        u = f"{base}/steps/stage_drawings/{r['rev']}/file"
        out["pictures"] += [{"title": s["title"], "url": f"{u}/{s['no']}.png"} for s in snap["data"]["stages"]]
        out["downloads"] += [{"label": "All drawings (PDF)", "url": f"{u}/all.pdf"}, {"label": "All files: STEP, DXF, PDF (ZIP)", "url": f"{u}/all.zip"}]
    elif step == "fea":
        from . import fea_decisions
        rows, chosen = _runs(part_id, src.get("fea_runs")), fea_decisions.of(part_id)
        out["tables"].append(_table("Strength check (FEA)", ("Tool", "Part", "Load kN", "Deflection mm", "Limit mm", "Von Mises MPa", "Limit MPa", "Result", "Decision"),
                                    [(x["tool_key"], x["name"], (x["result"].get("force_n") or 0) / 1000, *(
                                        _num(x["result"].get(k), d) for k, d in (("max_deflection_mm", 4), ("limit_deflection_mm", 4),
                                                                                 ("max_von_mises_mpa", 1), ("limit_stress_mpa", 1))),
                                      "Could not be checked" if x["result"].get("failed") else "OK" if x["result"].get("ok") else "Over limit", _decision(chosen.get(x["id"])))
                                     for x in rows]))
        out["pictures"] += [{"title": f"{x['tool_key']}: {x['name']}", "url": f"{base}/fea/{x['id']}.png"} for x in rows if not x["result"].get("failed")]
    elif step == "sim2" and src.get("sim_run"):
        try:
            run = register.sim_run(part_id, src["sim_run"])
        except register.RegisterError:
            out["note"] = "This simulation run was deleted; its result and numbers are below."
            return
        s = run["summary"] or {}
        out["tables"] += [_table("Corrections required", ("Correction",), [(c,) for c in s.get("corrections") or []] or [("None",)]),
                          _table("Result", ("Item", "Value"), [(k.replace("_", " "), v) for k, v in (s.get("results") or {}).items()
                                                               if isinstance(v, (int, float, str))])]
        out["downloads"] += [{"label": lab, "url": f"{base}/sim-runs/{run['id']}/{k}"} for k, lab in (("pdf", "Report (PDF)"), ("video", "Video"))
                             if run[f"{k}_file_id"]]
    elif step == "part_cost":
        from .part_costing_pdf import breakdown
        v = n["piece_version"]
        tr = register.piece_trace(part_id, v)
        out["tables"].append(_table("Cost per piece", ("Cost", f"{tr.get('currency') or 'INR'}", "Calculation"),
                                    [(b["label"], b["value"], b["formula"]) for b in breakdown(tr)]))
        out["downloads"] += [{"label": f"Part cost ({k})", "url": f"{base}/piece-cost/export.{x}?version={v}"} for k, x in (("PDF", "pdf"), ("Excel", "xlsx"))]
    elif step == "gross_weight":
        v = _version(db.rm_costs, part_id, src.get("rm_cost_id"))
        if v:
            out["downloads"] += [{"label": f"RM cost ({k})", "url": f"{base}/rm-cost/export.{x}?version={v['version']}"} for k, x in (("PDF", "pdf"), ("Excel", "xlsx"))]
    elif step in ("tool_cost", "tool_bom") and n.get("tool_version"):
        try:
            tr = register.tool_trace(part_id, n["tool_version"])
        except (register.RegisterError, ValueError):
            return
        out["tables"].append(_bom_table(tr))
        out["downloads"] += [{"label": f"Tool cost ({k})", "url": f"{base}/tool-cost/export.{x}?version={n['tool_version']}"} for k, x in (("PDF", "pdf"), ("Excel", "xlsx"))]


NUMBERS = {"stages": "Stages / stations", "in_g": "Goes in g", "out_g": "Part g", "scrap_g": "Scrap g", "design_rev": "Drawing revision", "tools": "Tools", "parts": "Tool parts", "review_needed": "Points for review", "checked": "Parts checked",
           "of": "Parts to check", "over": "Parts over the limit", "max_defl_mm": "Largest deflection mm", "cycle_s": "Cycle time s", "clamp_t": "Clamp force t",
           "injection_bar": "Injection pressure bar", "corrections": "Corrections", "machine": "Machine", "machine_t": "Machine t", "gross_g": "Gross weight g",
           "net_g": "Net weight g", "rm_inr": "RM cost INR", "piece_inr": "Part cost INR per piece", "rm_version": "RM cost version", "tool_version": "Tool cost version", "tool_inr": "Tool cost INR",
           "blank_l_mm": "Blank length mm", "blank_w_mm": "Blank width mm", "mode": "Die type", "dies": "Dies", "checks": "Checks", "bad": "Not OK", "watch": "Watch",
           "red": "Fail", "amber": "Watch", "green": "OK", "fill_pct": "Fill %", "limit_pct": "Limit %", "pack_rev": "Output pack", "items": "Outputs"}


def view(part_id: int, step: str, rev: int) -> dict:
    """One revision of a step, read only."""
    from . import step_revs
    r, later = _find(part_id, step, rev)
    risk = next((x for x in step_revs.risks(part_id) if x["step"] == step and x["step_rev"] == rev), None)
    out = {"part_id": part_id, "step": step, "label": _label(step), "rev": rev, "name": _name(rev), "obsolete": later is not None,
           "result": r["result"], "detail": r["detail"] or "", "change": r["change"] or "", "part_rev": r["part_rev"] or "",
           "by": r["created_by"] or "", "at": r["created_at"].isoformat(timespec="seconds") if r["created_at"] else "",
           "made_from": [f"{step_revs.LABEL.get(k, k)} {_name(v)}" for k, v in (r["made_from"] or {}).items()],
           "risk": f"Go with risk: {risk['reason']} ({risk['accepted_by']}, {str(risk['accepted_at'])[:10]})" if risk else "",
           "replaced_by": {"name": _name(later["rev"]), "change": later["change"] or "", "by": later["created_by"] or "",
                           "at": later["created_at"].isoformat(timespec="seconds") if later["created_at"] else ""} if later else None,
           "numbers": [[lab, _num((r["numbers"] or {})[k])] for k, lab in NUMBERS.items() if (r["numbers"] or {}).get(k) not in (None, "")],
           "tables": [], "pictures": [], "note": "",
           "downloads": [{"label": "This revision (PDF)", "url": f"/api/parts/{part_id}/steps/{step}/{rev}/report.pdf"}]}
    _fill(part_id, step, r, out)
    return out


def latest(part_id: int, step: str) -> dict:
    """The newest stored revision of a step, from the database only: shown while the page still works out the present state."""
    rows = _revs(part_id, step)
    if not rows:
        raise ViewError(f"{_label(step)} has no revision yet.")
    return view(part_id, step, rows[-1]["rev"])


# The saved files (saved_files.file_key) that show a step
STEP_FILES = {"design_analysis": r"design-analysis", "strip_layout": r"sheet-layout", "stage_drawings": r"stage-drawings",
              "sim1": r"simulation|forming-simulation|crack-check|forging/fill", "tool_design": r"tool-design|tool-drawing|drawing-data|production-data|po-pack",
              "tool_bom": r"tool-bom|production-data|po-pack", "tool_cost": r"tool-cost", "gross_weight": r"rm-cost", "part_cost": r"piece-cost|part-costing"}
PACK_GROUPS = {"tool_design": ("design", "2d", "3d"), "strip_layout": ("strip",), "stage_drawings": ("strip",), "sim1": ("sim",), "sim2": ("sim",), "fea": ("fea",)}


def old_files(part_id: int, step: str, rev: int) -> dict:
    """The files on this computer from the time a revision was the current one: saved files (every file the software made is kept with
    its date) and the output packs made from exactly this revision. Nothing is made again: what was never made is not there."""
    import re

    from . import output_pack, saved_files
    r, later = _find(part_id, step, rev)
    plain = lambda t: t.replace(tzinfo=None) if t else None                      # noqa: E731 - both are UTC
    start, end = plain(r["created_at"]), plain(later["created_at"]) if later else None
    out, s = [], db.saved_files
    if step in STEP_FILES and start:
        with db.engine().connect() as conn:
            rows = conn.execute(select(s.c.id, s.c.file_key, s.c.filename, s.c.size_bytes, s.c.created_at, s.c.rev_no).where(s.c.part_id == part_id)
                                .order_by(s.c.file_key, s.c.rev_no)).mappings().all()
        newest: dict = {}
        for x in rows:
            at = plain(x["created_at"])
            if at and at >= start and (end is None or at < end) and re.match(rf"({STEP_FILES[step]})\b", x["file_key"]):
                newest[x["file_key"]] = x                                          # its last version while this revision was the current one
        out += [{"label": saved_files.label(k), "filename": x["filename"], "size": x["size_bytes"], "at": x["created_at"].isoformat(timespec="seconds"),
                 "url": f"/api/parts/{part_id}/saved-files/{x['id']}", "from": "saved file"} for k, x in newest.items()]
    for p in output_pack.packs(part_id):
        if ((p.get("steps") or {}).get(step) or {}).get("rev") != rev:
            continue
        for n, it in enumerate(p.get("items") or []):
            if it.get("group") not in PACK_GROUPS.get(step, ()) or it.get("status") != "done":
                continue
            files = it.get("files") or ([it] if it.get("file_id") else [])
            out += [{"label": f.get("label") or it["label"], "filename": f.get("filename") or "", "size": f.get("size") or 0, "at": str(p.get("finished_at") or p["created_at"]),
                     "url": f"/api/parts/{part_id}/output-packs/{p['id']}/items/{n}" + (f"?k={k}" if len(files) > 1 else ""), "from": f"output pack {p['rev']}"}
                    for k, f in enumerate(files)]
        if p.get("zip_file_id"):
            out.append({"label": f"Output pack {p['rev']}: all in one", "filename": p.get("zip_name") or "pack.zip", "size": p.get("zip_size") or 0,
                        "at": str(p.get("finished_at") or p["created_at"]), "url": f"/api/parts/{part_id}/output-packs/{p['id']}/pack.zip", "from": f"output pack {p['rev']}"})
    return {"step": step, "rev": rev, "name": _name(rev), "from": start.isoformat(timespec="seconds") if start else "",
            "to": end.isoformat(timespec="seconds") if end else "", "files": out}


KEY_COLUMNS = (("Tool", "Part"), ("Part",), ("Size", "Unit"), ("Stage",), ("Feature",), ("Rule",), ("Element", "Process"), ("Cost",), ("Item",))
COUNTERS = {"Item", "No."}                                  # a running number moves when a line is added before it: not a change


def _title(t: str) -> str:
    """The same die in both revisions, also when its place in the sequence changed: 'Tool 2: Piercing' is 'Tool 4: Piercing'."""
    import re
    return re.sub(r"\b(Tool|Die|Stage|Station) \d+: ", "", t)


def _lines(t: dict) -> dict:
    """{(what the line is, its n-th time): {column: value}}"""
    cols = t["columns"]
    key = next((k for k in KEY_COLUMNS if all(c in cols for c in k)), cols[:1])
    out, seen = {}, {}
    names = [c if cols.index(c) == i else f"{c} ({cols[:i].count(c) + 1})" for i, c in enumerate(cols)]
    for r in t["rows"]:
        row = dict(zip(names, r))
        k = " · ".join(_title(str(row[c])) for c in key if row[c])
        seen[k] = seen.get(k, 0) + 1
        out[(k, seen[k])] = {c: v for c, v in row.items() if c not in key and c not in COUNTERS}
    return out


def _diff(a, b) -> str:
    try:
        x, y = (float(str(v).replace(",", "")) for v in (a, b))
    except ValueError:
        return ""
    d = y - x
    return f"{d:+,.4f}".rstrip("0").rstrip(".") + (f" ({d / abs(x) * 100:+.1f} %)" if x else "")


def compare(part_id: int, step: str, a: int, b: int) -> dict:
    """Two revisions of a step side by side: result, numbers, and in every table only the lines that differ."""
    if a == b:
        raise ViewError("Choose two different revisions.")
    va, vb = view(part_id, step, a), view(part_id, step, b)
    na, nb = dict(map(tuple, va["numbers"])), dict(map(tuple, vb["numbers"]))
    numbers = [[k, na.get(k, ""), nb.get(k, ""), _diff(na.get(k, ""), nb.get(k, "")), na.get(k) != nb.get(k)] for k in list(dict.fromkeys([*na, *nb]))]
    ta, tb = ({_title(t["title"]): t for t in v["tables"] if t["rows"]} for v in (va, vb))
    tables = []
    for k in list(dict.fromkeys([*ta, *tb])):
        if not (ta and tb):
            break                                          # one of them kept no tables: said below, not shown as "all lines removed"
        la, lb = (_lines(t[k]) if k in t else {} for t in (ta, tb))
        rows, same = [], 0
        for i in list(dict.fromkeys([*la, *lb])):
            x, y, what = la.get(i), lb.get(i), i[0] + (f" ({i[1]})" if i[1] > 1 else "")
            if x is None or y is None:
                full = ", ".join(f"{c} {v}" for c, v in (y or x).items() if v not in ("", None))
                rows.append([what, "New line" if x is None else "Line removed", "" if x is None else full, "" if y is None else full, ""])
                continue
            ch = [(c, x.get(c, ""), y.get(c, "")) for c in dict.fromkeys([*x, *y]) if x.get(c, "") != y.get(c, "")]
            same += not ch
            rows += [[what, c, p, q, _diff(p, q)] for c, p, q in ch]
        tables.append({"title": k, "rows": rows, "same": same})
    missing = [v["name"] for v, t in ((va, ta), (vb, tb)) if not t]
    steps = [r for r in _revs(part_id, step) if min(a, b) < r["rev"] <= max(a, b)]
    return {"step": step, "label": va["label"], "a": {k: va[k] for k in ("rev", "name", "result", "detail", "at", "by", "pictures", "made_from")},
            "b": {k: vb[k] for k in ("rev", "name", "result", "detail", "at", "by", "pictures", "made_from")}, "numbers": numbers, "tables": tables,
            "why": [{"name": _name(r["rev"]), "change": r["change"] or ""} for r in steps],
            "note": f"{' and '.join(missing)} kept the result and numbers only (made before the software stored every table), so only these are compared."
            if missing else ""}


def _stamp_pdf(data: bytes, text: str) -> bytes:
    """`text` in large grey letters across every page: a drawing of a replaced design is never taken for the current one."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    for page in w.pages:
        pw, ph = float(page.mediabox.width), float(page.mediabox.height)
        bio = io.BytesIO()
        c = canvas.Canvas(bio, pagesize=(pw, ph))
        c.setFillColorRGB(0.22, 0.25, 0.32, alpha=0.22)
        c.translate(pw / 2, ph / 2)
        c.rotate(30)
        c.setFont("Helvetica-Bold", min(pw, ph) / 8)
        c.drawCentredString(0, 0, text)
        c.save()
        page.merge_page(PdfReader(io.BytesIO(bio.getvalue())).pages[0])
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def _blob(part_id: int, step: str, rev: int) -> tuple:
    """(what keep() stored as a file with this revision, the revision that replaced it or None)"""
    from . import file_store
    _, later = _find(part_id, step, rev)
    with db.engine().connect() as conn:
        snap = _get(conn, part_id, step, rev)
        row = conn.execute(select(db.files).where(db.files.c.id == snap["file_id"])).mappings().first() if snap and snap["file_id"] else None
    path = file_store.path_of(dict(row)) if row else None
    if path is None or not path.exists():
        raise ViewError(f"The 3D of {_label(step).lower()} {_name(rev)} was not kept.")
    try:
        return pickle.loads(zlib.decompress(path.read_bytes())), later             # our own file, written by keep()
    except Exception as exc:  # noqa: BLE001 - written by a much older version of the software
        raise ViewError(f"{_label(step)} {_name(rev)} cannot be opened by this software version ({exc.__class__.__name__}); its tables "
                        "are on the page.") from None


def stage_file(part_id: int, rev: int, name: str) -> tuple[bytes, str, str]:
    """(content, media type, file name) of kept stage drawings: all.pdf, all.zip or the picture of a stage (1.png)."""
    import re
    import zipfile

    from . import stage_drawings, stage_parts
    m = re.fullmatch(r"(\d{1,3})\.png", name)
    if not m and name not in ("all.pdf", "all.zip"):
        raise ViewError(f"Stage drawings have no '{name}' download.")
    (d, prev, b), later = _blob(part_id, "stage_drawings", rev)
    try:
        data, fname = stage_drawings.make(d, prev, b, int(m[1]) if m else None, "png" if m else name)
    except stage_parts.StageError as exc:
        raise ViewError(str(exc)) from None
    mark = f"{MARK} {_name(rev)}"
    if later and name == "all.pdf":
        data = _stamp_pdf(data, mark)
    elif later and name == "all.zip":
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for n in a.namelist():
                z.writestr(f"{mark}/{n}", _stamp_pdf(a.read(n), mark) if n.endswith(".pdf") else a.read(n))
        data = buf.getvalue()
    stem, ext = fname.rsplit(".", 1)
    return data, {"pdf": "application/pdf", "zip": "application/zip", "png": "image/png"}[ext], f"{stem}_{_name(rev)}{'_' + MARK if later else ''}.{ext}"


def file(part_id: int, rev: int, kind: str, die: str | None = None) -> tuple[bytes, str, str]:
    """(content, media type, file name) of a kept tool design: png, html (3D viewer), step, stl or pdf (drawing set)."""
    from . import outputs3d, render3d, tool_design, tool_drawings
    if kind not in FILES and kind != "png":
        raise ViewError(f"A tool design has no '{kind}' download.")
    (d, prev, designs), later = _blob(part_id, "tool_design", rev)
    k, des = next(((k, x) for k, x in designs if die in (None, "", x["key"])), (None, None))
    if des is None:
        raise ViewError(f"There is no die '{die}' in this tool design.")
    tag = f"_{MARK}" if later else ""
    stem = f"{d['part_code']}_T{k:02d}_{tool_drawings._safe(des['key'])}_tool_design_{_name(rev)}{tag}"
    if kind == "png":
        img = render3d.render(render3d.design_items(des, tool_design.COLORS), size=(900, 650))
        return render3d.png(img), "image/png", f"{stem}.png"
    if kind == "html":
        text = outputs3d.viewer_html(outputs3d.viewer_data(d, des, f"{prev['rev']}{' ' + MARK if later else ''}", None))
        return text.encode("utf-8"), "text/html; charset=utf-8", f"{stem}_3D_viewer.html"
    if kind == "step":
        return tool_design.step_bytes(tool_design.assembly(des, stem)), "application/step", f"{stem}.step"
    if kind == "stl":
        return outputs3d.assembly_stl(des), "model/stl", f"{stem}.stl"
    data = tool_drawings.design_pdf(d, des, k, prev["rev"])
    return (_stamp_pdf(data, f"{MARK} {_name(rev)}") if later else data), "application/pdf", f"{stem}_drawing_set.pdf"


def report(part_id: int, step: str, rev: int) -> tuple[bytes, str]:
    """The revision as a PDF: what view() shows, without the pictures."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from . import register
    from .pdf_report import _theme
    from .step_report import _esc
    v = view(part_id, step, rev)
    code = register.part_detail(part_id, with_rm=False)["part_code"]
    th, ss = _theme(), getSampleStyleSheet()
    small = ss["Normal"].clone("small", fontSize=7.5, leading=9)
    head = small.clone("head", textColor=th["head_text"], fontName="Helvetica-Bold")
    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=f"{code} {v['label']} {v['name']}")

    def grid(cols, rows):
        t = Table([[Paragraph(_esc(c), head) for c in cols]] + [[Paragraph(_esc(c)[:900], small) for c in r] for r in rows],
                  colWidths=[doc.width / len(cols)] * len(cols), repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), th["head"]), ("GRID", (0, 0), (-1, -1), 0.3, th["border"]), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t
    facts = [("State", f"{MARK}, replaced by {v['replaced_by']['name']} ({v['replaced_by']['change']})" if v["obsolete"] else "Current"),
             ("Result", f"{v['result']}: {v['detail']}"), ("What changed", v["change"]), ("Made from", ", ".join(v["made_from"])),
             ("Part revision", v["part_rev"]), ("By / on", f"{v['by']} {v['at'].replace('T', ' ')}"), ("Risk", v["risk"]), ("Note", v["note"]),
             *v["numbers"]]
    out = [Paragraph(f"<b>{_esc(v['label'])} {v['name']}</b> · {_esc(code)}", ss["Title"]), grid(("Item", "Value"), [f for f in facts if f[1]]), Spacer(1, 4 * mm)]
    for t in v["tables"]:
        if t["rows"]:
            out += [Paragraph(f"<b>{_esc(t['title'])}</b>", ss["Normal"]), Spacer(1, 1.5 * mm), grid(t["columns"], t["rows"]), Spacer(1, 4 * mm)]
    doc.build(out)
    data = bio.getvalue()
    return (_stamp_pdf(data, f"{MARK} {v['name']}") if v["obsolete"] else data), f"{code}_{step}_{v['name']}{'_' + MARK if v['obsolete'] else ''}.pdf"
