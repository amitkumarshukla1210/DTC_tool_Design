"""Separate pins in forging dies (owner's request, 30 Dec 2026, Step 3 of separate_inserts.py).

The pins and ribs that stand in the finisher and blocker impressions are cut from the die block: one broken pin, and the whole die half
is sunk again. Here the small, and the tall and thin ones, become parts of their own, held by a shoulder from the back of the die half,
on the die holder. The punches of the trim die are parts of their own already.

Finding and cutting out are those of separate_inserts.py. The forging die set is priced by Cost formulas, not by a tool BOM: ins_cost is
part of die_set_cost (owner's yes of 31 Dec 2026) and 0 until "Use separate inserts" is pressed."""

from __future__ import annotations

PART_TYPE = "forging"
EX = "EXAMPLE - replace with your forge-shop practice"
RULES = (      # name, value, unit, description
    ("ins_small_mm", 16.0, "mm", "Forging die pins: a pin or rib of the impression up to this width is made separate"),
    ("ins_tall_width_mm", 30.0, "mm", "Forging die pins: up to this width it is made separate when it is tall and thin"),
    ("ins_tall_ratio", 1.2, "×", "Forging die pins: tall and thin = height at least this many times the width"),
    ("ins_len_max_mm", 80.0, "mm", "Forging die pins: a longer rib stays solid"),
    ("ins_min_h_mm", 3.0, "mm", "Forging die pins: lower steps stay solid"),
    ("ins_wall_mm", 8.0, "mm", "Forging die pins: least steel between a pin and a screw, a dowel, the knock-out or the edge"),
    ("ins_shoulder_mm", 3.0, "mm", "Forging die pins: the shoulder is this much wider than the pin on every side"),
    ("ins_shoulder_h_mm", 12.0, "mm", "Forging die pins: height of the shoulder"),
    ("ins_spares", 1.0, "pcs", "Forging die pins: spare pins of each kind delivered with every die set"),
    ("ins_side_mpa", 100.0, "MPa", "Forging die pins: pressure on one side of a pin when the metal flows past it (bending check)"),
    ("ins_stress_mpa", 900.0, "MPa", "Forging die pins: allowed bending stress of the hardened pin"),
    ("ins_stop_solid_h", 0.0, "h", "Forging die pins: hours the press stands when a solid die half has to be sunk again (0 = not given yet)"),
    ("ins_stop_separate_h", 0.0, "h", "Forging die pins: hours the press stands when one pin is changed from the spare (0 = not given yet)"),
)
PARAMETERS = {
    "ins_round_h": (2.0, "h", "EXAMPLE: grinding of one round separate pin of a forging die"),
    "ins_shape_h": (3.0, "h", "EXAMPLE: wire cutting of one shaped separate insert of a forging die"),
    "ins_seat_round_h": (0.75, "h", "EXAMPLE: CNC work for the seat of one round separate pin"),
    "ins_seat_shape_h": (2.0, "h", "EXAMPLE: wire cutting of the seat of one shaped separate insert"),
    "ins_fit_h": (0.75, "h", "EXAMPLE: fitting of one separate insert"),
}
FORMULAS = (      # name, label, formula, unit, description
    ("ins_round_each", "One round separate pin", "ins_round_cm3 * die_steel_density / 1000 * (ins_steel_rate + ins_ht_rate) + ins_round_h * grinding_rate", "{cur}",
     "Steel, hardening and grinding of one pin"),
    ("ins_shape_each", "One shaped separate insert", "ins_shape_cm3 * die_steel_density / 1000 * (ins_steel_rate + ins_ht_rate) + ins_shape_h * wirecut_rate", "{cur}",
     "Steel, hardening and wire cutting of one insert"),
    ("ins_made_cost", "Separate inserts of the die set", "ins_round * ins_round_each + ins_shape * ins_shape_each", "{cur}", "0 until 'Use separate inserts' is pressed"),
    ("ins_seat_cost", "Seats and fitting of the separate inserts",
     "ins_round * ins_seat_round_h * cnc_rate + ins_shape * ins_seat_shape_h * wirecut_rate + (ins_round + ins_shape) * ins_fit_h * fitting_rate", "{cur}",
     "0 until 'Use separate inserts' is pressed"),
    ("ins_spare_cost", "Spare separate inserts", "ins_spare_round * ins_round_each + ins_spare_shape * ins_shape_each", "{cur}", "Delivered with every die set"),
    ("ins_cost", "Separate inserts, total", "ins_made_cost + ins_seat_cost + ins_spare_cost", "{cur}", "Part of the forging die set; 0 until 'Use separate inserts' is pressed"),
)
OLD = "(impression_cost + trim_die_cost) * (1 + die_margin_pct / 100)"
NEW = "(impression_cost + trim_die_cost + ins_cost) * (1 + die_margin_pct / 100)"
COUNTS = ("ins_round", "ins_round_cm3", "ins_shape", "ins_shape_cm3", "ins_spare_round", "ins_spare_shape")
RATES = (("ins_steel_rate", "Steel of the separate inserts per kg", "tool_material", "H13 (1.2344)"),
         ("ins_ht_rate", "Hardening of the separate inserts per kg", "process_unit", "Vacuum heat treatment (per kg)"),
         ("grinding_rate", "Grinding rate", "process_hour", "Grinding"), ("wirecut_rate", "Wire cut rate", "process_hour", "Wire cut"),
         ("fitting_rate", "Fitting rate", "process_hour", "Fitting & assembly"))
LINES = (("ins_made_cost", "Separate inserts (separate inserts)"), ("ins_seat_cost", "Seats and fitting (separate inserts)"),
         ("ins_spare_cost", "Spare inserts (separate inserts)"))


def seed() -> dict:
    """Add what is missing; die_set_cost takes the inserts in only while it is still the shipped text (idempotent)."""
    from . import costing_setup, master_data
    from .separate_inserts import VARS
    n = {"parameters": 0, "formulas": 0, "changed": 0, "inputs": 0}
    sheets = {k: [dict(r) for r in v] for k, v in master_data.tables().items()}
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, unit, desc) in PARAMETERS.items():
        if (PART_TYPE, k) not in have:
            sheets["Parameters"].append({"part_type": PART_TYPE, "parameter": k, "value": v, "unit": unit, "description": desc})
            n["parameters"] += 1
    if n["parameters"]:
        master_data.write(sheets)
    s = costing_setup.tables()
    have = {(r["scope"], r["name"]) for r in s["cost_formulas"]}
    for name, label, f, unit, desc in FORMULAS:
        if (PART_TYPE, name) not in have:
            s["cost_formulas"].append({"scope": PART_TYPE, "name": name, "label": label, "formula": f, "unit": unit, "is_result": False, "description": desc})
            n["formulas"] += 1
    for r in s["cost_formulas"]:
        if r["scope"] == PART_TYPE and r["name"] == "die_set_cost" and r["formula"] == OLD:
            r |= {"formula": NEW, "description": "Impression dies + trim / pierce dies + separate inserts in use + margin"}
            n["changed"] += 1
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    rows = [(k, VARS[k][0], "forging", "", k, False, VARS[k][1]) for k in COUNTS] + [(k, d.split(": ", 1)[1].capitalize(), "parameter", "", k, False, u) for k, (_v, u, d) in PARAMETERS.items()] \
        + [(k, label, "rate", cat, item, True, "") for k, label, cat, item in RATES]
    for var, label, source, cat, item, money, unit in rows:
        if (PART_TYPE, var) not in have:
            s["formula_inputs"].append({"scope": PART_TYPE, "variable": var, "label": label, "source": source, "category": cat, "item": item, "is_money": money, "unit": unit})
            n["inputs"] += 1
    if n["formulas"] or n["changed"] or n["inputs"]:
        costing_setup.write(s)
    return n


def items(d: dict) -> dict:
    """The numbers of the inserts in use for the forging formulas (0 = not in use)."""
    from . import separate_inserts as si
    a = si.applied(d)
    src = {"type": "register", "note": "Separate inserts in use" if a else "No separate inserts in use"}
    return {k: (float((a.get("vars") or {}).get(k) or 0), si.VARS[k][1], src) for k in COUNTS}


def halves(des: dict) -> dict:
    """The die halves whose impression can have pins; {} for the fuller, the flat dies and the trim die."""
    if des.get("key") not in ("finisher", "blocker"):
        return {}
    return {"core": (f"{des['name']} bottom die",), "cavity": (f"{des['name']} top die",)}


def find(des: dict) -> dict:
    from . import separate_inserts as si
    if not halves(des):
        out = {"inserts": [], "solid": [], "cells": 1}
        for c in des["components"] if des.get("key") == "trim" else []:
            if c.name == "Trim die":
                w, l_ = sorted(c.size[:2])
                out["solid"].append({"half": des["name"], "die": des["key"], "x": 0, "y": 0, "w": w, "l": l_, "h": c.size[2], "round": False, "visible": False,
                                     "why": "The trim die is one plate round the flash line: it stays one piece. Its punches are separate parts already."})
        return out
    found = si.find(des, PART_TYPE)
    for r in found["inserts"] + found["solid"]:
        r |= {"die": des["key"], "visible": False, "where": f"{des['name']}, {'bottom' if r['half'] == 'core' else 'top'} die"}
    return found


def design(dies: list, d: dict) -> list:
    """[(no, design)] of the forging die set with what can be separate; cut out only when "Use separate inserts" was pressed."""
    from . import separate_inserts as si
    used, out = (si.applied(d) or {}).get("dies") or {}, []
    for k, des in dies:
        try:
            found = find(des)
            des = des | {"inserts": found}
            if des["key"] in used and found["inserts"]:
                des = si.split(des, found, PART_TYPE)
        except Exception as exc:  # noqa: BLE001 - the die design itself must not fail for this; the page and the notes say it
            des = des | {"inserts": {"inserts": [], "solid": [], "cells": 1, "error": str(exc) or exc.__class__.__name__},
                         "notes": list(des.get("notes") or []) + [f"Designer review needed: the separate inserts could not be worked out ({exc})."]}
        out.append((k, des))
    return out


def merged(dies: list) -> dict:
    out = {"inserts": [], "solid": [], "cells": 1, "error": ""}
    for k, des in dies:
        f = des.get("inserts") or find(des)
        out["inserts"] += [r | {"id": f"{k}-{r['id']}", "kind": f"{k}-{r['kind']}"} for r in f["inserts"]]
        out["solid"] += f["solid"]
        out["error"] = out["error"] or f.get("error") or ""
    return out


def counts(found: dict) -> dict:
    """{"vars", "dies"}: the formula values of the whole set and die by die (the average steel is weighted by the pieces)."""
    from . import separate_inserts as si
    dies = {key: si.counts({"inserts": [r for r in found["inserts"] if r["die"] == key], "cells": 1}, PART_TYPE) for key in dict.fromkeys(r["die"] for r in found["inserts"])}
    total = {k: round(sum(v[k] for v in dies.values()), 3) for k in si.VARS}
    for name in ("round", "shape"):
        n = total[f"ins_{name}"]
        total[f"ins_{name}_cm3"] = round(sum(v[f"ins_{name}"] * v[f"ins_{name}_cm3"] for v in dies.values()) / n, 3) if n else 0.0
    return {"vars": total, "dies": dies}


def money(now: dict) -> dict:
    """The cost lines of the inserts, and one broken pin: a new die half against a new pin (INR, before the die margin)."""
    n, fx = now["named"], now["value_inr"] / now["value"] if now["value"] else 1.0
    pcs = {"ins_made_cost": n["ins_made_cost"] and _in(now, "ins_round") + _in(now, "ins_shape"), "ins_seat_cost": _in(now, "ins_round") + _in(now, "ins_shape"),
           "ins_spare_cost": _in(now, "ins_spare_round") + _in(now, "ins_spare_shape")}
    lines = [{"element": text, "qty": pcs[k], "inr": n[k] * fx, "is_example": True, "die": "", "die_key": ""} for k, text in LINES if n.get(k)]
    halves_ = 2 * max(1.0, n["impressions"])
    each = [n[f"ins_{k}_each"] for k in ("round", "shape") if _in(now, f"ins_{k}")]
    fit = _in(now, "ins_fit_h") * _in(now, "fitting_rate")
    out = {"lines": lines, "repair_solid_inr": (n["die_material_cost"] + n["die_machining_cost"] + n["die_ht_cost"]) / halves_ * fx,
           "repair_separate_inr": (max(each) + fit) * fx if each else None}
    if "ins_cost" not in now["nodes"]["calc:die_set_cost"]["formula"]:
        out["note"] = "The formula 'Forging die set' (Cost formulas, forging) was changed by you and has no ins_cost: the separate inserts are not in the die cost."
    return out


def _in(tr: dict, var: str) -> float:
    node = next((x["node"] for x in tr["inputs"] if x["variable"] == var), None)
    return float(tr["nodes"][node]["value"]) if node else 0.0
