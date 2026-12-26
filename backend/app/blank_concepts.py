"""Large blank: three concepts for a bottom shoe that the FEA correction can no longer fix (roadmap stage 80, round R5).

What the flow check found (samples sheet_drawn_large, a 1637 × 1137 mm blank, and sheet_channel_large): the blanking die
cuts the whole blank and the blank falls through the die plate, the backing plate and the bottom shoe (the slug escape).
The opening in the bottom shoe is as large as the blank, so no parallel can stand under the loaded area: the shoe spans the
opening (span 1162 mm) and bends 0.083 mm against 0.05 mm even at shoe_fix_max_mm. die_support.propose then says "a larger
die set, a design rule change or Go with risk is needed" - no fix was offered.

Owner's decision (19 Dec 2026, "Show all 3, I pick"): the FEA page shows three concepts side by side, each with its FEA
result and its cost impact; the user ticks one and approves (any logged-in user, name and date kept) = tool design Rev n+1:
    blank_return   (a) the blank is pushed back up into the strip by a spring ejector in the die opening and taken off on top:
                   no slug escape for the blank in the backing plate and the bottom shoe (pierced slugs still fall). Offered when
                   the blank's longer side is at least blank_return_min_mm. FEA result: a real FEA of the closed bottom shoe
                   (worked out in the background before the approval). Cost: the ejector plate and its springs (Tool BOM).
    shear_line     (b) the blank is cut on a shear / blanking line before the press: the blanking die is taken out of the die
                   set (sheet operations without 'blank'), the part cost gets the post process 'Shear / blanking line' per stroke
                   (Rates, EXAMPLE) and one press stroke less. FEA result: the blanking die is not there to check.
    span_limit     (c) the bottom shoe of that die may bend span / shoe_bend_span_ratio (EXAMPLE 10000: 1162 mm → 0.116 mm)
                   when that is more than fea_max_deflection_mm; the stress limit stays. FEA result: exact, from the latest run.
All rules are Mould & die database → Design rules (sheet_metal, EXAMPLE values). The concept is stored on the part with the
shoe corrections (sheet_inputs.die_support.concepts) so both share one tool design revision."""

from __future__ import annotations

import copy
import threading
import time

from . import mould_db

KINDS = ("blank_return", "shear_line", "span_limit")
TITLES = {"blank_return": "(a) Blank returned on top", "shear_line": "(b) Shear / blanking line",
          "span_limit": "(c) Shoe bend limit by span"}
EX = "EXAMPLE - replace with your die-shop practice"
RULES = (
    ("blank_return_min_mm", 500.0, "mm", "Large blank (stage 80 R5): the concept 'blank returned on top' (no drop-through opening) is "
                                         "offered when the blank's longer side is at least this"),
    ("blank_ejector_h_mm", 30.0, "mm", "Large blank (stage 80 R5): height of the blank ejector plate in the die opening"),
    ("blank_ejector_springs", 8.0, "pcs", "Large blank (stage 80 R5): springs under the blank ejector"),
    ("shoe_bend_span_ratio", 10000.0, "-", "Large blank (stage 80 R5): concept 'bend limit by span': the bottom shoe may bend "
                                           "span / this when that is more than fea_max_deflection_mm"),
)
BOM = [
    {"element": "Blank ejector (blank returned on top)", "category": "made", "quantity_rule": "bc_return",
     "material_code": "C45 / S50C", "weight_rule": "blank_l * blank_w * blank_ejector_h_mm * density / 1e6", "operations": "blank",
     "notes": EX + " Stage 80 R5: the ejector plate in the die opening pushes the blank back up (0 until the concept is chosen)."},
    {"element": "Ejector springs (blank returned on top)", "category": "bought_out", "quantity_rule": "bc_return * blank_ejector_springs",
     "unit_cost_rule": "350", "weight_rule": "0", "operations": "blank",
     "notes": EX + " Stage 80 R5: die springs under the blank ejector (0 until the concept is chosen)."},
]
SHEAR = "shear_blank"            # Mould & die database → Post processes row of concept (b) (post_process.PROCESSES)
_LAST: dict[int, dict] = {}
_LOCK = threading.Lock()


class ConceptError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules and BOM rows of stage 80 R5 when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for name, value, unit, desc in RULES:
        if ("sheet_metal", name) not in have:
            d["design_rules"].append({"part_type": "sheet_metal", "parameter": name, "value": value, "text": "", "unit": unit,
                                      "description": desc, "is_example": True})
            added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for n in BOM:
        if ("sheet_metal", n["element"]) not in have:
            d["bom_elements"].append({"part_type": "sheet_metal", "unit_cost_rule": "0", "process_code": "", "hours_rule": "0",
                                      "amount_rule": "0", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True} | n)
            added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules() -> dict:
    r = mould_db.design_rules("sheet_metal")
    out, example = {}, False
    for name, value, *_ in RULES:
        row = r.get(name) or {}
        v = row.get("value")
        out[name] = float(v) if v not in (None, "") else float(value)
        example = example or bool(row.get("is_example", True))
    out["is_example"] = example
    return out


def current(sheet_inputs: dict | None) -> dict:
    """{die key: concept} stored with the shoe corrections."""
    return dict(((sheet_inputs or {}).get("die_support") or {}).get("concepts") or {})


# ---------- the tool design with the chosen concept ----------

def _area(pts) -> float:
    from shapely.geometry import Polygon
    try:
        return float(Polygon(pts).buffer(0).area)
    except Exception:  # noqa: BLE001
        return 0.0


def _fill(c, labels: tuple) -> bool:
    """Close the largest opening of part c with one of the labels (the blank's): steel put back over its whole height."""
    import cadquery as cq

    from .tool_design import _offset, _prism
    ops = [o for o in (c.openings or []) if o.get("label") in labels]
    if not ops:
        return False
    big = max(ops, key=lambda o: _area(o["pts"]))
    H = float(c.size[2])
    # 0.05 mm over: the listed points are rounded, a plug cut from them leaves hair-thin gaps round it that no mesh can follow
    c.shape = c.shape.fuse(_prism(_offset(big["pts"], 0.05), 0.0, H).val()).clean()
    if not isinstance(c.shape, cq.Shape):
        c.shape = cq.Shape.cast(c.shape.wrapped)
    c.openings = [o for o in c.openings if o is not big]
    c.notes = list(c.notes) + ["Blank returned on top (stage 80 R5): the blank's opening is closed; the blank does not fall through"]
    return True


def apply_design(des: dict, concept: str | None, sup: dict | None = None, R: dict | None = None) -> dict:
    """The die design with the chosen concept: (a) the blank's slug relief / escape closed and the blank ejector drawn in the die
    opening; (c) the bottom shoe's deflection limit by its span (used by the FEA). (b) takes the die away (no design)."""
    if concept not in ("blank_return", "span_limit"):
        return des
    R = R or rules()
    notes = list(des.get("notes") or [])
    if concept == "span_limit":
        from . import fea
        span = float((sup or {}).get("span_mm") or 0)
        if span <= 0:
            from .die_support import _score, blocked, shoe_of
            c = shoe_of(des)
            if c is None:
                return des
            axis, _l, across, block = blocked(c, 0.0)
            span = across - 2 * float(fea.rules("sheet_metal")["fea_support_strip_mm"])
        lim = span / R["shoe_bend_span_ratio"]
        text = (f"Large-blank concept (c): span {span:.0f} mm / shoe_bend_span_ratio {R['shoe_bend_span_ratio']:g} (Design rules, "
                f"EXAMPLE) = {lim:.3f} mm, when more than fea_max_deflection_mm")
        notes.append(f"Bottom shoe: {text} (tool design Rev{int(des.get('design_rev') or 0):02d}, stage 80 R5).")
        return des | {"notes": notes, "span_limit": {"span_mm": round(span, 1), "limit_mm": round(lim, 4), "text": text},
                      "blank_concept": concept}
    # (a) blank returned on top
    import cadquery as cq
    from shapely.geometry import Polygon

    from .tool_design import Comp, _prism
    comps = list(des["components"])
    shoe = next((c for c in comps if c.name.lower().startswith("bottom shoe")), None)
    back = next((c for c in comps if c.name.lower().startswith("backing plate (die)")), None)
    dp = next((c for c in comps if c.name.lower() == "die plate"), None)
    closed = []
    if shoe is not None and _fill(shoe, ("Slug escape",)):
        closed.append("bottom shoe")
    if back is not None and _fill(back, ("Slug relief",)):
        closed.append("backing plate")
    if not closed:
        return des | {"notes": notes + ["Large-blank concept (a): no blank opening found in the backing plate / bottom shoe."]}
    eh = R["blank_ejector_h_mm"]
    if dp is not None:
        cut = [o for o in (dp.openings or []) if "die opening" in str(o.get("label", "")).lower()]
        if cut:
            big = max(cut, key=lambda o: _area(o["pts"]))
            poly = Polygon(big["pts"]).buffer(-0.5, join_style=2)          # 0.5 mm free in the die opening
            if not poly.is_empty and poly.geom_type == "Polygon":
                pts = [(round(x, 3), round(y, 3)) for x, y in list(poly.exterior.coords)[:-1]]
                x0, y0, z0 = dp.locs[0]
                h = min(eh, float(dp.size[2]))
                solid = _prism(pts, 0.0, h).val()
                bx = poly.bounds
                ej = Comp("Blank ejector (blank returned on top)", solid, [(x0, y0, z0 + float(dp.size[2]) - h)], kind="made",
                          size=(round(bx[2] - bx[0], 1), round(bx[3] - bx[1], 1), h), material="C45 / S50C", color="plate",
                          notes=[f"In the die opening, {h:g} mm high, 0.5 mm free each side; {int(R['blank_ejector_springs'])} die "
                                 "springs under it push the cut blank back up into the strip; it is taken off on top",
                                 f"Large-blank concept (a) (tool design Rev{int(des.get('design_rev') or 0):02d}, stage 80 R5)"])
                last_made = max(i for i, x in enumerate(comps) if x.kind == "made")
                comps.insert(last_made + 1, ej)
    order = [x for x in comps if x.kind == "made"] + [x for x in comps if x.kind == "std"] + [x for x in comps if x.kind == "ref"]
    for i, x in enumerate(order, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    notes.append(f"Large-blank concept (a), blank returned on top (stage 80 R5): the blank's opening is closed in the "
                 f"{' and '.join(closed)}; a spring ejector in the die opening pushes the blank back up and it is taken off on top "
                 "(pierced slugs still fall through).")
    del cq
    return des | {"components": order, "notes": notes, "blank_concept": concept}


# ---------- the three concepts (worked out, nothing stored) ----------

def _stopped(part_id: int) -> list:
    from . import die_support
    p = die_support.propose(part_id)
    return list(p.get("stopped") or [])


def _blank_die(tr: dict) -> dict | None:
    return next((d for d in tr.get("dies") or [] if "blank" in d.get("ops", []) and not d.get("progressive")), None)


def _patch(d: dict, key: str, concept: str) -> dict:
    """The part's inputs with the concept chosen for die `key` (as approve() stores them)."""
    from . import die_support
    si = dict(d.get("sheet_inputs") or {})
    cur = die_support.current(si)
    ds = dict(si.get("die_support") or {})
    ds = {"rev": cur["rev"] + 1, "dies": cur["dies"], "history": cur["history"],
          "concepts": current(si) | {key: concept}}
    out = {"sheet_inputs": si | {"die_support": ds}}
    if concept == "shear_line":
        from . import register
        ops = [o["code"] for o in register.sheet_tools_result(d["id"]).get("operations") or []]
        out["sheet_inputs"]["operations"] = [o for o in ops if o != "blank"]
    return out


def _cost_if(part_id: int, patch: dict, now: float) -> dict:
    from . import register
    try:
        after = register.tool_cost_if(part_id, patch)
    except Exception as exc:  # noqa: BLE001 - shown as the reason
        return {"tool_before_inr": round(now, 2), "tool_after_inr": None, "error": str(exc)}
    return {"tool_before_inr": round(now, 2), "tool_after_inr": round(after, 2), "tool_change_inr": round(after - now, 2),
            "tool_change_pct": round((after / now - 1) * 100, 2) if now else None}


def _shear_rate(part_id: int) -> dict:
    """Concept (b): the price per stroke of the shear / blanking line (Rates, process_unit) and the press strokes per part."""
    from . import post_process, rates, register
    row = next((r for r in post_process.table() if r["code"] == SHEAR), None)
    if not row:
        return {"error": f"Mould & die database → Post processes has no '{SHEAR}' row (run the master-data update)."}
    d = register.part_detail(part_id, with_rm=False)
    try:
        rate = rates.lookup(post_process.RATE_CAT, row["rate_item"], d.get("country") or "IN", rates.current_month())
        val, cur, ex = float(rate["value"]), rate.get("currency") or "INR", bool(rate.get("is_example"))
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    res = register.sheet_tools_result(part_id)
    dies = res.get("stage_dies") or res.get("operations") or []
    n = len(dies)
    # a die that only blanks is gone with the shear line; a compound die keeps its piercing stroke
    gone = 0 if any(len(x.get("ops") or []) > 1 and "blank" in x["ops"] for x in dies) else 1
    prog = res.get("mode") == "progressive"
    return {"rate": val, "currency": cur, "rate_item": row["rate_item"], "is_example": ex,
            "strokes_before": 1 if prog else n, "strokes_after": 1 if prog else max(n - gone, 1)}


def plan(part_id: int) -> dict:
    """The three concepts for every die stopped by die_support (nothing stored). The FEA result of (a) comes from the
    background preview (start_preview); (c) is exact from the latest run; (b) has no die left to check."""
    from . import fea, register
    from .die_support import current as ds_current
    d, rev, designs = register.tool_designs(part_id)
    if not any(des.get("part_type") == "sheet_metal" for _, des in designs):
        raise ConceptError("The large-blank concepts are for sheet-metal dies.")
    R = rules()
    lim0 = float(fea.rules("sheet_metal")["fea_max_deflection_mm"])
    tr = register.tool_trace(part_id)
    stopped = _stopped(part_id)
    sup = ds_current(d.get("sheet_inputs"))
    runs = fea.latest(part_id, rev["rev"])
    now = register.tool_cost_if(part_id, {}) if stopped else 0.0
    bd = _blank_die(tr)
    feat = register.sheet_tools_result(part_id).get("features") or {}
    blank_long = max(float(feat.get("blank_l") or 0), float(feat.get("blank_w") or 0))
    prev = _LAST.get(part_id) or {}
    out = []
    for s in stopped:
        des = next((x for _, x in designs if x["key"] == s["key"]), None)
        run = runs.get((s["key"], s["item"])) or {}
        span = float((sup["dies"].get(s["key"]) or {}).get("span_mm") or 0)
        cons = []
        # (a) blank returned on top
        a = {"kind": "blank_return", "title": TITLES["blank_return"]}
        if not bd or bd["key"] != s["key"]:
            a |= {"offered": False, "why": "This die does not cut the blank (no blank falls through its bottom shoe)."}
        elif blank_long < R["blank_return_min_mm"]:
            a |= {"offered": False, "why": f"Blank {blank_long:.0f} mm is below blank_return_min_mm {R['blank_return_min_mm']:g} mm "
                                           "(Design rules, EXAMPLE)."}
        else:
            pv = (prev.get("previews") or {}).get(s["key"])
            # the same tool design revision and part revision; not the same FEA run (flow check R5, sheet_drawn_large: the
            # background re-run made a second, equal FEA run of the same design while the preview ran - run 13 against the
            # preview's run 9 - and the finished preview showed as 'Not worked out')
            same = pv and pv.get("design_rev") == sup["rev"] and pv.get("part_rev", rev["rev"]) == rev["rev"]
            a |= {"offered": True,
                  "what": (f"The blank ({blank_long:.0f} mm) is pushed back up into the strip by a spring ejector in the die opening "
                           "and taken off on top: the blank's slug relief / escape in the backing plate and the bottom shoe are "
                           "closed (pierced slugs still fall). The shoe keeps its parallels; with no opening, more can be placed."),
                  "fea": (pv["fea"] if same else None), "fea_state": (pv.get("state") if same else "Not worked out"),
                  "cost": _cost_if(part_id, _patch(d, s["key"], "blank_return"), now)}
        cons.append(a)
        # (b) shear / blanking line
        b = {"kind": "shear_line", "title": TITLES["shear_line"]}
        if not bd or bd["key"] != s["key"]:
            b |= {"offered": False, "why": "This die is not the blanking die: taking the blank out of the press does not remove it."}
        else:
            sh = _shear_rate(part_id)
            others = [r for (k, _i), r in runs.items() if k != s["key"] and not r.get("ok") and not r.get("failed")]
            b |= {"offered": True,
                  "what": (f"The blank is cut on a shear / blanking line before the press: {s['name']} is taken out of the die set; "
                           "the part cost gets the shear line per stroke (Post processes, Rates EXAMPLE) and one press stroke less."),
                  "fea": {"text": f"{s['name']} is not in the die set any more: its bottom shoe is not checked. "
                                  + (f"{len(others)} other part(s) still over a limit." if others else
                                     "The other dies keep their latest results (all within the limits).")},
                  "fea_state": "Pass" if not others else "Fail",
                  "shear": sh, "cost": _cost_if(part_id, _patch(d, s["key"], "shear_line"), now)}
        cons.append(b)
        # (c) bend limit by span
        c = {"kind": "span_limit", "title": TITLES["span_limit"], "offered": bool(run)}
        if run:
            if span <= 0:
                span = float(run.get("span_mm") or 0) or float((run.get("loaded_area_mm") or [0, 0])[0])
            lim = max(lim0, span / R["shoe_bend_span_ratio"])
            dfl, st, al = float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"]), float(run.get("limit_stress_mpa") or 0)
            ok = dfl <= lim and (not al or st <= al)
            c |= {"what": (f"The bottom shoe of {s['name']} may bend span {span:.0f} mm / shoe_bend_span_ratio "
                           f"{R['shoe_bend_span_ratio']:g} = {span / R['shoe_bend_span_ratio']:.3f} mm (Design rules, EXAMPLE) instead "
                           f"of {lim0:g} mm; the stress limit stays."),
                  "fea": {"deflection_mm": dfl, "limit_mm": round(lim, 4), "limit_before_mm": lim0, "stress_mpa": st,
                          "stress_limit_mpa": al, "run_id": run.get("id"),
                          "text": f"Latest FEA (run {run.get('id')}): {dfl:.3f} mm against {lim:.3f} mm, {st:.0f} MPa against {al:.0f} MPa."},
                  "fea_state": "Pass" if ok else "Fail",
                  "cost": {"tool_before_inr": round(now, 2), "tool_after_inr": round(now, 2), "tool_change_inr": 0.0,
                           "tool_change_pct": 0.0}}
        else:
            c["why"] = "No FEA result of this bottom shoe on the current tool design."
        cons.append(c)
        out.append({"key": s["key"], "name": s["name"], "item": s["item"], "why_stopped": s["why"], "span_mm": round(span, 1),
                    "run_id": run.get("id"), "concepts": cons})
    return {"part_id": part_id, "design_rev": sup["rev"], "next_rev": sup["rev"] + 1, "dies": out,
            "rules_are_examples": R["is_example"], "preview": {k: v for k, v in prev.items() if k != "previews"} if prev else None}


# ---------- (a) FEA preview in the background ----------

def _preview_one(part_id: int, key: str, item: str) -> dict:
    """A real FEA of the bottom shoe of die `key` with the blank's opening closed (nothing stored on the part)."""
    from . import fea, register
    from .die_support import current as ds_current
    d, rev, designs = register.tool_designs(part_id, key)
    sup = ds_current(d.get("sheet_inputs"))
    # a copy of each part: apply_design cuts / closes the parts in place, and `designs` shares them with the kept tool design
    # (flow check R5, sheet_drawn_large: after this preview the kept design had the closed shoe, so the FEA correction offered
    # parallels again and the three concepts were gone)
    designs = [(k, apply_design(dict(des, components=[copy.copy(c) for c in des["components"]], notes=list(des.get("notes") or [])),
                                "blank_return", sup["dies"].get(key))) for k, des in designs]
    tr = register.tool_trace(part_id)
    jobs = fea.make_jobs(part_id, d, rev, designs, tr, only=lambda des, c: des["key"] == key and c.name.lower().startswith("bottom shoe"))
    if not jobs:
        raise ConceptError("No bottom shoe to check in this die.")
    if jobs[0][11] is not None:
        raise jobs[0][11]
    res = fea._solve_one(jobs[0])
    res.pop("_raw", None)
    res.pop("png", None)
    return res


def start_preview(part_id: int) -> dict:
    """Work out the FEA of concept (a) for every stopped blanking die, in the background (sim job 'blank_concepts')."""
    from . import register, sim_jobs
    from .die_support import current as ds_current
    stopped = _stopped(part_id)
    if not stopped:
        raise ConceptError("No die is stopped: the FEA correction still has a fix (or the FEA passes).")
    d = register.part_detail(part_id, with_rm=False)
    rev = ds_current(d.get("sheet_inputs"))["rev"]
    from . import fea
    part_rev = register.tool_designs(part_id)[1]["rev"]
    runs = fea.latest(part_id, part_rev)
    bd = _blank_die(register.tool_trace(part_id))
    todo = [s for s in stopped if bd and s["key"] == bd["key"]]
    if not todo:
        raise ConceptError("No stopped die cuts the blank: concept (a) does not apply.")
    state = {"status": "running", "started": time.strftime("%Y-%m-%d %H:%M"), "previews": {}}
    with _LOCK:
        _LAST[part_id] = state

    def work(progress):
        for i, s in enumerate(todo):
            progress(5 + 90 * i / len(todo), f"{s['name']}: FEA of the bottom shoe with the blank's opening closed")
            run = runs.get((s["key"], s["item"])) or {}
            try:
                res = _preview_one(part_id, s["key"], s["item"])
                st = "Pass" if res.get("ok") else "Fail"
                fea_ = {"deflection_mm": res["max_deflection_mm"], "limit_mm": res["limit_deflection_mm"],
                        "stress_mpa": res["max_von_mises_mpa"], "stress_limit_mpa": res["limit_stress_mpa"],
                        "support": res.get("support"), "seconds": res.get("seconds"),
                        "before_deflection_mm": run.get("max_deflection_mm"), "before_stress_mpa": run.get("max_von_mises_mpa"),
                        "text": (f"FEA of the closed bottom shoe: {res['max_deflection_mm']:.3f} mm against {res['limit_deflection_mm']:g} mm, "
                                 f"{res['max_von_mises_mpa']:.0f} MPa against {res['limit_stress_mpa']:.0f} MPa (now "
                                 f"{float(run.get('max_deflection_mm') or 0):.3f} mm, {float(run.get('max_von_mises_mpa') or 0):.0f} MPa).")}
            except Exception as exc:  # noqa: BLE001 - shown as the reason
                st, fea_ = "Not checked", {"text": f"The preview FEA could not be made: {exc}"}
            state["previews"][s["key"]] = {"design_rev": rev, "part_rev": part_rev, "run_id": run.get("id"), "state": st, "fea": fea_}
        state["status"] = "done"
        state["finished"] = time.strftime("%Y-%m-%d %H:%M")
        return None

    job = sim_jobs.start(part_id, "blank_concepts", work, register.user())
    state["job_id"] = job["id"]
    return {"job": job}


# ---------- the approval ----------

def approve(part_id: int, key: str, concept: str, note: str = "") -> dict:
    """Store the chosen concept as the next tool design revision (any logged-in user; name and date kept), work the tool and
    part cost out again and log it; the out-of-date steps (FEA ...) run again."""
    from . import auth, register
    if concept not in KINDS:
        raise ConceptError(f"Choose one of {', '.join(KINDS)}.")
    if auth.server_mode() and not auth.current():
        raise ConceptError("Log in to approve a concept.")
    p = plan(part_id)
    die = next((x for x in p["dies"] if x["key"] == key), None)
    if not die:
        raise ConceptError("No stopped die with this key on the current tool design.")
    con = next(c for c in die["concepts"] if c["kind"] == concept)
    if not con.get("offered"):
        raise ConceptError(f"{con['title']} is not offered for {die['name']}: {con.get('why', '')}")
    d = register.part_detail(part_id, with_rm=False)
    patch = _patch(d, key, concept)
    si = patch["sheet_inputs"]
    new_rev = si["die_support"]["rev"]
    who = register.user()
    rec = {"by": who, "at": time.strftime("%Y-%m-%d %H:%M"), "design_rev": new_rev, "from_design_rev": p["design_rev"],
           "die": key, "die_name": die["name"], "concept": concept, "title": con["title"], "what": con.get("what", ""),
           "fea_state": con.get("fea_state"), "fea": con.get("fea"), "cost": con.get("cost"), "note": str(note or "").strip()[:500]}
    si["die_support"]["history"] = list(si["die_support"]["history"]) + [{"rev": new_rev, "by": who, "note": rec["note"],
                                                                          "concept": rec, "dies": []}]
    register.update_part(part_id, {"sheet_inputs": si}, refresh=False)
    if concept == "shear_line":
        pi = dict(d.get("piece_inputs") or {})
        pps = [x for x in pi.get("post_processes") or [] if x.get("code") != SHEAR] + [{"code": SHEAR}]
        register.set_piece_inputs(part_id, pi | {"post_processes": pps}, f"tool design Rev{new_rev:02d}: {con['title']}")
    why = f"tool design Rev{new_rev:02d}: large-blank concept {con['title']} ({die['name']})"
    cost = register.compute_tool(part_id, why)
    try:
        register.compute_piece(part_id, why)
    except Exception:  # noqa: BLE001 - the part cost follows on its own when it cannot be made now
        pass
    rec["tool_cost_version"] = cost.get("version")
    with register.db.engine().begin() as conn:
        register._log(conn, "part", part_id, "blank_concept_approved", rec)
    try:
        from . import step_runner
        step_runner.start(part_id, why)
    except Exception:  # noqa: BLE001 - the steps can be run by hand
        pass
    return {"part_id": part_id, "design_rev": new_rev, "concept": concept, "die": key, "tool_cost_version": cost.get("version"),
            "record": rec}


def history(part_id: int) -> list:
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    from .die_support import current as ds_current
    return [h["concept"] for h in ds_current(d.get("sheet_inputs"))["history"] if h.get("concept")]
