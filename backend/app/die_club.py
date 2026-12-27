"""Clubbing rule of the stage dies: which operations are made together in one die (owner's request, 26 Dec 2026).

Before, every operation and every bend direction had its own die: a folded tray needed five dies and five press strokes. Fewer
dies = less tool cost and fewer strokes. The rule, for every sheet-metal part on stage dies:

    blanking + piercing          one compound die, when the walls hole-edge and hole-hole are strong enough
    bends in the same direction  one die, also when they lie in two directions of the sheet (x and y), when no flange lies over another
    ribs + tabs                  already one die (die_cost.plan)
    never                        bends of opposite direction, a bend on another bend's flange, holes pierced after the draw,
                                 drawing with any other operation
    always checked               force of the club x press safety factor fits a press, and that press costs less per hour than the presses
                                 of the separate dies together

The limits are Parameters (sheet_metal, club_*), EXAMPLE until replaced. A part can be switched off (sheet_inputs.club = "off").
A progressive die is not changed: all its stations already share one die and one stroke."""

from __future__ import annotations

from . import master_data

PARAMETERS = {
    "club_on": (1, "", "Clubbing of stage dies: 1 = operations that can be made together share one die, 0 = one die per operation"),
    "club_wall_t_factor": (2.0, "x t", "Blanking + piercing in one die: wall hole to edge and hole to hole at least this x t (cutting post of the compound die)"),
    "club_wall_min_mm": (3.0, "mm", "Blanking + piercing in one die: wall hole to edge and hole to hole at least this"),
    "club_flange_gap_mm": (0.2, "mm", "Bends in one die: gap between neighbouring flanges in the flat pattern at least this (open corner)"),
}
_EX = "EXAMPLE die BOM rule - replace with your die-shop practice. Compound die (blanking + piercing in one stroke): "
_BOTH = "op_blank * op_pierce * max(1 - progressive, 0)"
BOM = [
    {"element": "Knock-out pad (compound die)", "category": "made", "quantity_rule": _BOTH, "material_code": "C45 / S50C",
     "weight_rule": "blank_l * blank_w * knockout_pad_h_mm * density / 1e6", "operations": "blank,pierce",
     "notes": _EX + "pushes the blank out of the upper die plate."},
    {"element": "Die plate extra height (compound die)", "category": "made", "quantity_rule": _BOTH, "material_code": "D2 (1.2379)",
     "weight_rule": "die_l * die_w * max(trim_entry_mm + t + knockout_pad_h_mm + spring_closed_factor * spring_len_mm - punch_plate_h_mm "
                    "- punch_backing_h_mm - die_h, 0) * density / 1e6", "operations": "blank,pierce",
     "notes": _EX + "the upper die plate also holds the knock-out pad and its springs."},
    {"element": "Stripper springs and stop bolts (compound die)", "category": "bought_out", "quantity_rule": f"4 * {_BOTH}",
     "unit_cost_rule": "650", "weight_rule": "0", "operations": "blank,pierce", "notes": _EX + "carry the lower strip stripper."},
]


def seed() -> dict:
    """Adds the missing Parameters and BOM elements; existing values are never changed."""
    from . import mould_db
    out = {"parameters": 0, "bom": 0}
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in PARAMETERS.items():
        if ("sheet_metal", k) not in have:
            sheets["Parameters"].append({"part_type": "sheet_metal", "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            out["parameters"] += 1
    if out["parameters"]:
        master_data.write(sheets)
    d = mould_db.tables()
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for r in BOM:
        if ("sheet_metal", r["element"]) not in have:
            d["bom_elements"].append({"part_type": "sheet_metal", "unit_cost_rule": "0"} | r | {"is_example": True})
            out["bom"] += 1
    old = "(multi-stage: one stroke per operation)"                       # the stroke is per die now: only while it is the shipped text
    for r in d["design_rules"]:
        if (r["part_type"], r["parameter"]) == ("sheet_metal", "press_spm_manual") and old in (r.get("description") or ""):
            r["description"] = r["description"].replace(old, "(multi-stage: one stroke per die)")
            out["text"] = 1
    if out["bom"] or out.get("text"):
        mould_db.write(d)
    return out


def rule(name: str) -> float:
    v = master_data.parameters("sheet_metal").get(name)
    return float(v) if isinstance(v, (int, float)) else PARAMETERS[name][0]


def facts(fp: dict) -> dict:
    """What the rule needs of the flat pattern: thinnest walls round the holes, level and direction of every bend, flange gaps."""
    from shapely.geometry import Polygon

    from .station_plan import bend_levels, flanges
    holes = [Polygon(h).buffer(0) for h in fp.get("holes") or []]
    edge = Polygon(fp["outline"]).exterior
    out = {"holes": len(holes), "hole_edge_mm": min((edge.distance(h) for h in holes), default=None),
           "hole_hole_mm": min((a.distance(b) for i, a in enumerate(holes) for b in holes[:i]), default=None)}
    # the window of a tab that fills it in the flat sheet is sheared when the tab is formed: no opening to pierce, no wall to check
    tabs = [Polygon(b["region"]).buffer(0) for b in fp.get("bends") or [] if b.get("region")]
    out["lanced"] = sum(1 for r in tabs if not any(h.distance(r) < 0.5 for h in holes))
    fl = flanges(fp)
    level = bend_levels(fl)
    out["bends"] = {f["i"]: {"up": f["up"], "level": level[f["i"]], "orient": f["orient"]} for f in fl}
    out["gaps"] = [[a["i"], b["i"], round(a["flange"].distance(b["flange"]), 3), round(a["flange"].intersection(b["flange"]).area, 3)]
                   for i, a in enumerate(fl) for b in fl[:i]]
    for k in ("hole_edge_mm", "hole_hole_mm"):
        out[k] = None if out[k] is None else round(out[k], 3)
    return out


def _rate(machine_id: str) -> float | None:
    """Press hour rate, for the comparison of presses only (default country, this month)."""
    from . import rate_engine, rates, register_setup
    try:
        settings = register_setup.settings()
        t = rate_engine.mhr(machine_id, settings.get("default_country") or "IN", rates.current_month())
        return float(t["nodes"][t["root"]]["value"])
    except Exception:  # noqa: BLE001 - no rate yet: the tonnage decides alone, and the row says so
        return None


def _press_ok(rows: list[dict], sheet: dict) -> tuple[bool, str]:
    from .sheet_tools import press_for
    sf = float(sheet.get("safety_factor") or 1.0)
    force = sum(r["force_t"] for r in rows)
    big = press_for(force * sf)
    text = f"{' + '.join(format(r['force_t'], '.1f') for r in rows)} t × {sf:g} = {force * sf:.1f} t"
    if not big["machine_id"]:
        return False, f"{text}: no press takes it (largest {big['biggest_t']:g} t)"
    ids = [press_for(r["force_t"] * sf)["machine_id"] for r in rows]
    one, apart = _rate(big["machine_id"]), [_rate(m) for m in ids if m]
    if one is None or None in apart:
        return True, f"{text} on {big['machine_id']} (press hour rate not known, not compared)"
    if one > sum(apart):
        return False, f"{text} needs {big['machine_id']} at ₹{one:,.0f}/h, dearer than {' + '.join(ids)} together at ₹{sum(apart):,.0f}/h"
    return True, f"{text} on {big['machine_id']}: ₹{one:,.0f}/h for one stroke instead of ₹{sum(apart):,.0f}/h for {len(rows)}"


def _merge(rows: list[dict]) -> dict:
    codes = list(dict.fromkeys(c for r in rows for c in (r.get("codes") or [r["code"]])))
    bends = sorted(b for r in rows for b in r.get("bends") or [])
    base = rows[0]
    if codes == ["bend"]:
        name = f"{base['name'].split(' (bend')[0]} (bends {', '.join(str(b + 1) for b in bends)})"
    else:
        name = " + ".join(r["name"] for r in rows)
    return base | {"name": name, "key": "_".join(r["key"] for r in rows if r.get("key")), "codes": codes, "force_t": sum(r["force_t"] for r in rows), "clubbed": len(rows),
                   "op_names": [r["name"] for r in rows]} | ({"bends": bends} if bends else {})


def club(rows: list[dict], sheet: dict, strip: dict | None) -> tuple[list[dict], list[dict]]:
    """(the die rows after clubbing, what was decided and why). rows = one die per operation / bend direction, in order."""
    f, told = (strip or {}).get("club_facts"), []

    def tell(what, ok, why):
        told.append({"what": what, "ok": bool(ok), "result": "one die" if ok else "separate dies", "why": why})
    if (sheet.get("typed") or {}).get("club") == "off":
        return rows, [{"what": "Clubbing of operations", "ok": False, "result": "switched off", "why": "switched off for this part"}]
    if not rule("club_on"):
        return rows, [{"what": "Clubbing of operations", "ok": False, "result": "switched off", "why": "Parameters club_on = 0"}]
    rows = list(rows)
    codes = [r["code"] for r in rows]
    if "blank" in codes and "pierce" in codes:
        k, what = codes.index("blank"), "Blanking + piercing"
        need = max(rule("club_wall_min_mm"), rule("club_wall_t_factor") * sheet["features"]["t"])
        n = int(sheet["features"].get("hole_count") or 0)
        walls = [w for w in ((f or {}).get("hole_edge_mm"), (f or {}).get("hole_hole_mm")) if w is not None]
        if sheet["features"].get("pierce_drawn") or codes[k + 1:k + 2] != ["pierce"]:
            tell(what, False, "the holes are pierced after another operation (a draw would pull them out of shape)")
        elif not f or f["holes"] + f.get("lanced", 0) < n or not walls:
            tell(what, False, "the places of the holes are not known in the flat pattern, so the walls cannot be checked")
        elif min(walls) < need - 1e-6:
            tell(what, False, f"thinnest wall {min(walls):.1f} mm (hole to edge or hole to hole), at least {need:g} mm is needed: the cutting post would break")
        else:
            ok, why = _press_ok(rows[k:k + 2], sheet)
            tell(what, ok, f"thinnest wall {min(walls):.1f} mm ≥ {need:g} mm; {why}")
            if ok:
                rows[k:k + 2] = [_merge(rows[k:k + 2])]
    bend = [r for r in rows if r["code"] == "bend" and r.get("bends")]
    if len(bend) > 1 and f:
        info = {int(k): v for k, v in f["bends"].items()}
        side = lambda r: {(info[b]["level"], info[b]["up"]) for b in r["bends"]}  # noqa: E731
        gap = rule("club_flange_gap_mm")
        near = {frozenset(g[:2]): g[2:] for g in f["gaps"]}
        words = lambda rs: "Bends " + " + ".join(", ".join(str(b + 1) for b in r["bends"]) for r in rs)  # noqa: E731
        sets = []
        for r in bend:
            for s in sets:
                if side(s[0]) != side(r):
                    continue
                bad = [(a, b, *near[frozenset((a, b))]) for x in s for a in x["bends"] for b in r["bends"]
                       if near.get(frozenset((a, b)), [1e9, 0])[0] < gap]
                if bad:
                    tell(words(s + [r]), False, f"the flanges of bends {bad[0][0] + 1} and {bad[0][1] + 1} have no open corner between them "
                                                f"(gap {bad[0][2]:.2f} mm, at least {gap:g} mm)")
                    continue
                ok, why = _press_ok(s + [r], sheet)
                tell(words(s + [r]), ok, f"same direction, open corners; {why}")
                if ok:
                    s.append(r)
                    break
            else:
                sets.append([r])
        for i, s in enumerate(sets):
            for q in sets[:i]:
                (lv, up), (lq, uq) = next(iter(side(s[0]))), next(iter(side(q[0])))
                if lv != lq:
                    tell(words([q[0], s[0]]), False, "one of these bends lies on the flange of the other: it is formed first")
                elif up != uq:
                    tell(words([q[0], s[0]]), False, "opposite directions: one press stroke folds one way")
        done = {id(r): _merge(s) for s in sets for r in s[:1] if len(s) > 1}
        gone = {id(r) for s in sets for r in s[1:]}
        rows = [done.get(id(r), r) for r in rows if id(r) not in gone]
    for r in rows:
        if "form" in (r.get("codes") or []) and "bend" in r["codes"]:
            told.append({"what": "Rib forming + tabs", "ok": True, "result": "one die", "why": "the tabs are bent while the sheet is still flat; "
                         "they stand on a flange, so they cannot wait for the bending die"})
        if r["code"] in ("draw", "trim", "cam_pierce"):
            told.append({"what": r["name"], "ok": False, "result": "own die", "why": "drawing, trimming and side piercing are not clubbed"})
    return rows, told


def annotate(sheet: dict, strip: dict | None) -> dict:
    """The dies of the plan and the clubbing decisions beside the operations: {stage_dies, clubbing} for every page and report."""
    from . import die_cost
    from .sheet_tools import press_for
    told: list = []
    try:
        plan = die_cost.plan(sheet, {"strip": strip}, told=told)
    except Exception:  # noqa: BLE001 - no operation yet: the pages say so themselves
        return {"stage_dies": [], "clubbing": []}
    sf = float(sheet.get("safety_factor") or 1.0)
    dies = [{"no": i, "key": p["key"], "name": p["name"], "ops": p["ops"], "bends": p.get("bends"), "force_t": p["force_t"],
             "design_force_t": p["force_t"] * sf, "press": press_for(p["force_t"] * sf), "clubbed": p.get("clubbed") or 1}
            for i, p in enumerate(plan, start=1)]
    out = {"stage_dies": dies, "clubbing": told}
    if sheet["mode"] != "progressive" and dies:                       # the largest die, not the largest single operation
        out["design_force_t"] = max(d["design_force_t"] for d in dies)
        lack = [d for d in dies if d["clubbed"] == 1 and len(d["ops"]) > 1 and not d["press"]["machine_id"]]
        if lack:
            out["problems"] = list(sheet.get("problems") or []) + [{"check": "press", "is_example": False, "message":
                f"No press takes {d['name']} ({d['design_force_t']:.1f} t, largest {d['press']['biggest_t']:g} t)."} for d in lack]
    return out
