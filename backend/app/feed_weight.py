"""Gross weight from the actual tool design (roadmap stage 69): no runner % or casting yield %.

    moulds and casting tools   gross = net weight + feed system per part
                               feed system = sprue + runner + gates (plastic; nothing with a hot runner),
                               biscuit + runner + gates + overflows (die casting),
                               sprue + runner + ingates + risers (foundry), none (EPS, PET stretch blow)
                               worked out by the Mould systems rows of system 'feed' (Mould & die database), from the
                               gate / runner / overflow / riser sizes of the same rows (stage 46) and the facts of the
                               part's own tool design: cavities, cavity layout, mould base plates, hot runner.
    sheet metal                gross = strip pitch × strip width × thickness × density, from the strip rules
                               (Mould & die database → Strip rules): stage dies cut a blank strip (no carrier),
                               a progressive tool keeps its carrier.
    process / melt loss        stays a separate traced line (Parameters → process_loss_pct) in the RM formulas.

Every step is a traced formula: each opens to its inputs (design facts of the tool, Design rules, Parameters, flow data of
the material). seed() only ADDS master-data rows (idempotent); the gross_g Cost formulas are moved to the design-based
formula only where they are still the formula that shipped before stage 69 (your own formulas are never changed).
"""

from __future__ import annotations

from . import costing_setup, formula, master_data, mould_db, mould_systems

MOULD_TYPES = ("plastic", "die_casting", "foundry", "eps", "blow")
EXAMPLE = mould_systems.EXAMPLE
TOOL_NOTE = "Tool design of this part (the same cavities, layout and mould base as its tool cost)"

# new Design rules rows: part type, parameter, value, unit, description (EXAMPLE values)
RULES = [
    ("plastic", "sprue_top_d_mm", 4, "mm", "Sprue small end diameter at the nozzle (the sprue opens to the runner Ø) (stage 69)"),
    ("plastic", "runner_min_len_mm", 15, "mm", "Shortest runner to a cavity (one cavity, edge gate) (stage 69)"),
    ("die_casting", "runner_min_len_mm", 40, "mm", "Shortest runner from the biscuit to a cavity (stage 69)"),
    ("die_casting", "gate_land_mm", 2, "mm", "Gate land length (stage 69)"),
    ("die_casting", "sleeve_fill_pct", 50, "%", "Shot sleeve filled with metal before the shot (40 - 60 % is usual) (stage 69)"),
    ("die_casting", "sleeve_len_d_ratio", 6, "-", "Shot sleeve length / diameter (stage 69)"),
    ("die_casting", "sleeve_d_min_mm", 40, "mm", "Smallest shot sleeve diameter (stage 69)"),
    ("foundry", "runner_min_len_mm", 50, "mm", "Shortest runner from the sprue to a cavity (stage 69)"),
    ("foundry", "ingate_len_mm", 20, "mm", "Ingate length from the runner to the casting (stage 69)"),
    ("foundry", "risers_per_cavity", 1, "pcs", "Risers (feeders) per casting (stage 69)"),
]

V = "value"
# part type, name, formula, unit, label, why
ROWS = [
    ("plastic", "feed_sprue_len", "0 if hot_runner_on else a_plate_mm + clamp_plates_mm / 2", "mm", "Sprue length",
     "through the top clamp plate and the A plate to the parting plane; none with a hot runner (the nozzle is in the manifold)"),
    ("plastic", "feed_sprue_cm3", "3.1416 / 12 * feed_sprue_len * (sprue_top_d_mm ** 2 + sprue_top_d_mm * runner_dia + runner_dia ** 2) / 1000",
     "cm³", "Sprue volume", "cone from sprue_top_d_mm at the nozzle to the runner Ø at the parting plane"),
    ("plastic", "feed_runner_len", "0 if hot_runner_on else cavities * gates * max(runner_len_mm, runner_min_len_mm)", "mm",
     "Runner length, all cavities", "one branch from the sprue to each gate of each cavity, as the 3D mould design draws it"),
    ("plastic", "feed_runner_cm3", "3.1416 / 4 * runner_dia ** 2 * feed_runner_len / 1000", "cm³", "Runner volume", "round runner"),
    ("plastic", "feed_gate_cm3", "0 if hot_runner_on else cavities * gates * gate_thk * gate_width * gate_land / 1000", "cm³",
     "Gate volume", "gates × thickness × width × land"),
    ("plastic", "feed_cm3", "feed_sprue_cm3 + feed_runner_cm3 + feed_gate_cm3", "cm³", "Feed system per shot",
     "sprue + runner + gates: cut off and returned (regrind)"),
    ("die_casting", "feed_runner_len", "cavities * max(runner_len_mm, runner_min_len_mm)", "mm", "Runner length, all cavities",
     "one branch from the biscuit to each cavity"),
    ("die_casting", "feed_runner_cm3", "3.1416 / 4 * runner_dia ** 2 * feed_runner_len / 1000", "cm³", "Runner volume",
     "runner section from the gate area"),
    ("die_casting", "feed_gate_cm3", "cavities * gate_thk * gate_width * gate_land_mm / 1000", "cm³", "Gate volume",
     "thickness × width × land"),
    ("die_casting", "feed_overflow_cm3", "cavities * overflows * overflow_vol", "cm³", "Overflow volume", "overflows of the die"),
    ("die_casting", "feed_shot_cm3", "cavities * part_volume_cm3 + feed_runner_cm3 + feed_gate_cm3 + feed_overflow_cm3", "cm³",
     "Metal poured into the shot sleeve (without the biscuit)", "parts + runner + gates + overflows"),
    ("die_casting", "feed_sleeve_d", "max(sleeve_d_min_mm, min(shot_sleeve_d_mm, (4000 * feed_shot_cm3 / (3.1416 * sleeve_fill_pct / 100 * sleeve_len_d_ratio)) ** (1 / 3)))",
     "mm", "Shot sleeve diameter", "sleeve filled sleeve_fill_pct % over a length of sleeve_len_d_ratio × Ø; "
     "between sleeve_d_min_mm and the largest sleeve (shot_sleeve_d_mm)"),
    ("die_casting", "feed_biscuit_cm3", "3.1416 / 4 * feed_sleeve_d ** 2 * biscuit_mm / 1000", "cm³", "Biscuit volume",
     "shot sleeve Ø × biscuit thickness"),
    ("die_casting", "feed_cm3", "feed_biscuit_cm3 + feed_runner_cm3 + feed_gate_cm3 + feed_overflow_cm3", "cm³",
     "Feed system per shot", "biscuit + runner + gates + overflows: trimmed off and remelted"),
    ("foundry", "feed_sprue_cm3", "3.1416 / 4 * sprue_dia ** 2 * cope_h_mm / 1000", "cm³", "Sprue volume", "sprue Ø × cope height"),
    ("foundry", "feed_runner_len", "cavities * max(runner_len_mm, runner_min_len_mm)", "mm", "Runner length, all cavities",
     "one branch from the sprue to each casting"),
    ("foundry", "feed_runner_cm3", "runner_side ** 2 * feed_runner_len / 1000", "cm³", "Runner volume", "square runner"),
    ("foundry", "feed_ingate_cm3", "cavities * ingate_thk * ingate_width * ingate_len_mm / 1000", "cm³", "Ingate volume",
     "thickness × width × length"),
    ("foundry", "feed_riser_cm3", "cavities * risers_per_cavity * 3.1416 / 4 * riser_dia ** 3 / 1000", "cm³", "Riser volume",
     "riser H = Ø"),
    ("foundry", "feed_cm3", "feed_sprue_cm3 + feed_runner_cm3 + feed_ingate_cm3 + feed_riser_cm3", "cm³", "Feed system per mould",
     "sprue + runner + ingates + risers: knocked off and remelted"),
    ("eps", "feed_cm3", "0", "cm³", "Feed system per shot",
     "EPS: the beads fill the cavity through the fill guns, nothing is cut off; bead and steam loss is the process loss %"),
    ("blow", "feed_cm3", "0", "cm³", "Feed system per shot",
     "PET stretch blow: the bottle is blown from a preform of its own weight, nothing is cut off"),
] + [(pt, "feed_g", "feed_cm3 * density_g_cm3 / cavities", "g", "Feed system per part",
      "feed system per shot × density, shared by the cavities") for pt in MOULD_TYPES]

# Cost formulas: the formula each gross_g had before stage 69 -> the design-based one
OLD_GROSS = {"rm_plastic": "net_weight_g * (1 + runner_pct / 100)", "rm_eps": "net_weight_g * (1 + runner_pct / 100)",
             "rm_blow": "net_weight_g * (1 + runner_pct / 100)", "rm_die_casting": "net_weight_g / (yield_pct / 100)",
             "rm_foundry": "net_weight_g / (yield_pct / 100)",
             "rm_sheet_metal": "(blank_length_mm + gap_mm) * (blank_width_mm + gap_mm) * thickness_mm / 1000 * density_g_cm3"}
NEW_GROSS = {s: ("strip_pitch_mm * strip_width_mm * thickness_mm / 1000 * density_g_cm3" if s == "rm_sheet_metal"
                 else "net_weight_g + feed_g") for s in OLD_GROSS}
GROSS_DESC = {"rm_sheet_metal": "Gross weight = one pitch of the strip: strip pitch × strip width × thickness × density "
                                "(strip rules of the tool design; stage 69)"}
OLD_INPUTS = {"rm_plastic": "runner_pct", "rm_eps": "runner_pct", "rm_blow": "runner_pct",
              "rm_die_casting": "yield_pct", "rm_foundry": "yield_pct"}
NEW_INPUTS = [(f"rm_{pt}", "feed_g", "Feed system per part (sprue, runner, gates, biscuit, overflows, risers)", "g")
              for pt in MOULD_TYPES] + [
    ("rm_sheet_metal", "strip_pitch_mm", "Strip pitch (blank along the feed + bridge)", "mm"),
    ("rm_sheet_metal", "strip_width_mm", "Strip width (blank across + 2 × edge, + carrier on a progressive tool)", "mm")]


class FeedError(ValueError):
    pass


# stage 74c: the carrier of a progressive strip follows the thickness (your rule, editable): Parameters + one Strip rule
CARRIER_PARAMETERS = {"carrier_min_mm": (5, "mm", "Carrier of a progressive strip: smallest width"),
                      "carrier_t_factor": (3.5, "", "Carrier of a progressive strip: width = this × sheet thickness (at least carrier_min_mm)")}
CARRIER_RULE = {"step": 3.5, "name": "carrier_mm", "formula": "progressive * max(carrier_min_mm, carrier_t_factor * t)", "unit": "mm",
                "label": "Carrier (progressive die; 0 for a stage die)", "is_example": True,
                "notes": "EXAMPLE rule: carrier = max(carrier_min_mm, carrier_t_factor × t) on a progressive die; edit the rule or the Parameters"}


def seed_carrier() -> dict:
    """Add the carrier Parameters and Strip rule when missing (existing rows are never changed). Idempotent."""
    out = {"parameters": 0, "rules": 0}
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in CARRIER_PARAMETERS.items():
        if ("sheet_metal", k) not in have:
            sheets["Parameters"].append({"part_type": "sheet_metal", "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            out["parameters"] += 1
    if out["parameters"]:
        master_data.write(sheets)
    d = mould_db.tables()
    if not any(r["name"] == "carrier_mm" for r in d["strip_rules"]):
        d["strip_rules"].append(dict(CARRIER_RULE))
        mould_db.write(d)
        out["rules"] = 1
    return out


# stage 78b: the shipped plastic runner row before it counted one branch per gate (moved only while it is still this formula)
OLD_RUNNER = {("plastic", "feed_runner_len"): "0 if hot_runner_on else cavities * max(runner_len_mm, runner_min_len_mm)"}


def seed() -> dict:
    """Add the Design rules, the Mould systems 'feed' rows and the Formula inputs; move gross_g to the design-based formula
    where it is still the one shipped before stage 69. Idempotent."""
    out = {"rules": 0, "rows": 0, "inputs": 0, "formulas": 0, "inputs_removed": 0}
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    for pt, k, v, u, desc in RULES:
        if (pt, k) not in have:
            d["design_rules"].append({"part_type": pt, "parameter": k, "value": v, "text": "", "unit": u, "description": desc,
                                      "is_example": True})
            out["rules"] += 1
    have = {(r["part_type"], r["name"]) for r in d["mould_systems"]}
    for pt, name, f, unit, label, why in ROWS:
        if (pt, name) in have:
            continue
        step = max((r["step"] for r in d["mould_systems"] if r["part_type"] == pt), default=0) + 10
        d["mould_systems"].append({"part_type": pt, "step": step, "system": "feed", "name": name, "formula": f, "unit": unit,
                                   "label": label, "why": why, "kind": V, "is_example": True, "notes": EXAMPLE})
        out["rows"] += 1
    new = {(pt, name): (f, why) for pt, name, f, unit, label, why in ROWS}
    for r in d["mould_systems"]:
        k = (r["part_type"], r["name"])
        if k in OLD_RUNNER and r["formula"] == OLD_RUNNER[k]:
            r["formula"], r["why"] = new[k]
            out["rows"] += 1
    if out["rules"] or out["rows"]:
        mould_db.write(d)
    s = costing_setup.tables()
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    for scope, var, label, unit in NEW_INPUTS:
        if (scope, var) not in have:
            s["formula_inputs"].append({"scope": scope, "variable": var, "label": label, "source": "part", "category": "",
                                        "item": var, "is_money": False, "unit": unit})
            out["inputs"] += 1
    for r in s["cost_formulas"]:
        if r["name"] == "gross_g" and OLD_GROSS.get(r["scope"]) == r["formula"]:
            r["formula"] = NEW_GROSS[r["scope"]]
            r["description"] = GROSS_DESC.get(r["scope"], "Gross weight = net weight + feed system per part, from the tool "
                                                          "design (Mould systems → feed; stage 69)")
            out["formulas"] += 1
    used = {(r["scope"], n) for r in s["cost_formulas"] for n in formula.names(r["formula"])}
    keep = []
    for r in s["formula_inputs"]:
        if OLD_INPUTS.get(r["scope"]) == r["variable"] and (r["scope"], r["variable"]) not in used:
            out["inputs_removed"] += 1
            continue
        keep.append(r)
    s["formula_inputs"] = keep
    if out["inputs"] or out["formulas"] or out["inputs_removed"]:
        costing_setup.write(s)
    return out


# ---------- tracing helpers ----------

def _trace_rows(t, rows: list[dict], targets: list[str], leaf, prefix: str, typed: dict | None = None) -> dict:
    """Trace the rows (name, formula, unit, label, why) the targets need, in order; leaf(name) -> node id of an input."""
    by = {r["name"]: r for r in rows}
    need, stack = set(), list(targets)
    while stack:
        n = stack.pop()
        if n in need or n not in by:
            continue
        need.add(n)
        stack += list(formula.names(by[n]["formula"]))
    done, typed = {}, typed or {}
    for r in rows:
        if r["name"] not in need:
            continue
        nid = f"{prefix}{r['name']}"
        if r["name"] in typed:
            t.add_input(nid, r["label"], float(typed[r["name"]]), r["unit"],
                        {"type": "user", "note": "Typed under Tool design → Mould systems for this part"})
        else:
            names = {}
            for n in sorted(formula.names(r["formula"])):
                names[n] = done.get(n) or leaf(n)
            lack = sorted(n for n, v in names.items() if v is None)
            if lack:
                raise FeedError(f"{r['label']} needs {', '.join(lack)} (no data for this part / material).")
            try:
                t.compute(nid, r["label"], r["formula"], r["unit"], names=names,
                          description=(r.get("why") or "") + (" · EXAMPLE rule" if r.get("is_example") else ""))
            except (formula.FormulaError, ArithmeticError, ValueError) as exc:
                raise FeedError(f"{r['label']}: {exc}") from None
        done[r["name"]] = nid
    return done


def mould_feed(t, part_type: str, facts: dict, material: str, typed: dict | None = None, fixed: dict | None = None) -> str:
    """Trace the feed system of a mould into `t`; returns the node id of 'feed_g' (feed system per part, g).

    facts: name -> {"value", "unit", "label", "source"} (or a formula node: {"formula", "names", "label", "unit", "why"})
    fixed: name -> node id already in the trace (e.g. part_weight_g -> "weight")."""
    rows = mould_systems.rows_for(part_type)
    if not any(r["name"] == "feed_g" for r in rows):
        raise FeedError(f"Mould & die database → Mould systems has no 'feed_g' row for {part_type.replace('_', ' ')}.")
    rows = [r for r in rows if r["kind"] == V]
    fixed = dict(fixed or {})
    design = mould_db.design_rules(part_type)
    sizing = mould_db.sizing_rules(part_type)
    params = master_data.parameters(part_type)
    menv = mould_systems.material_env(material)

    def leaf(n):
        nid = f"feed:{n}"
        if n in fixed:
            return fixed[n]
        if nid in t.nodes:
            return nid
        if n in facts:
            f = facts[n]
            if "formula" in f:
                t.compute(nid, f["label"], f["formula"], f.get("unit", ""), names={k: leaf(k) for k in formula.names(f["formula"])},
                          description=f.get("why", ""))
            else:
                t.add_input(nid, f["label"], float(f["value"]), f.get("unit", ""), f.get("source"))
            return nid
        r = design.get(n)
        if r and r.get("value") not in (None, ""):
            t.add_input(nid, r.get("description") or n, float(r["value"]), r.get("unit") or "",
                        {"type": "master", "sheet": "Mould & die database → Design rules", "row": f"{part_type} / {n}",
                         "is_example": bool(r.get("is_example"))})
            return nid
        r = sizing.get(n)
        if r and r.get("value") not in (None, ""):
            t.add_input(nid, r.get("description") or n, float(r["value"]), r.get("unit") or "",
                        {"type": "master", "sheet": "Mould & die database → Sizing rules", "row": f"{part_type} / {n}",
                         "is_example": bool(r.get("is_example"))})
            return nid
        if isinstance(params.get(n), (int, float)) and not isinstance(params.get(n), bool):
            t.add_input(nid, n, float(params[n]), "", {"type": "master", "sheet": "Parameters", "row": f"{part_type} / {n}"})
            return nid
        if n in menv:
            t.add_input(nid, n, float(menv[n]), "", {"type": "master", "sheet": "Process windows / Flow materials",
                                                     "row": f"{material} / {n}"})
            return nid
        return None

    done = _trace_rows(t, rows, ["feed_g"], leaf, "feed:", typed)
    return done["feed_g"]


def mould_facts(tool: dict, geometry: dict, wall_mm: float, hot_runner: bool) -> dict:
    """Design facts of the part's tool for the feed rows: from the tool cost dry run (cavities, layout, inserts, mould base)."""
    n = tool["nodes"]
    val = lambda k, d=0.0: float(n[f"v:{k}"]["value"]) if f"v:{k}" in n else d
    lay, base = tool.get("layout") or {}, tool.get("base") or {}
    src = {"type": "register", "note": TOOL_NOTE}
    pull = geometry.get("pull_direction")
    across = sorted((v for a, v in (geometry.get("bbox_axes_mm") or {}).items() if a != pull), reverse=True) or [0, 0]
    part_l, part_w = val("part_l", across[0]), val("part_w", across[1] if len(across) > 1 else 0)
    vol = float(geometry.get("volume_cm3") or 0)
    surf = float(geometry.get("surface_area_mm2") or 0) / 100
    sizing = mould_db.sizing_rules(tool.get("part_type") or "plastic")
    wall_rule = float((sizing.get("insert_wall_mm") or {}).get("value") or 0)
    gap_rule = float((sizing.get("insert_gap_mm") or {}).get("value") or 0)
    f = lambda v, unit, label, note=None: {"value": v, "unit": unit, "label": label, "source": src | ({"note": note} if note else {})}
    cav = int(tool.get("cavities") or val("cavities", 1) or 1)
    facts = {
        "part_l": f(part_l, "mm", "Part length across the parting plane"),
        "part_w": f(part_w, "mm", "Part width across the parting plane"),
        "part_h": f(val("part_h", (geometry.get("bbox_axes_mm") or {}).get(pull, 0)), "mm", "Part height along the opening"),
        "part_volume_cm3": {"value": vol, "unit": "cm³", "label": "Volume of one part",
                            "source": {"type": "cad", "note": "Volume of the 3D model"}},
        "part_surface_cm2": {"value": surf, "unit": "cm²", "label": "Surface of one part",
                             "source": {"type": "cad", "note": "Surface of the 3D model"}},
        "projected_area_cm2": {"value": float((geometry.get("projected_area_mm2") or {}).get(pull, 0)) / 100, "unit": "cm²",
                               "label": "Projected area of one part", "source": {"type": "cad", "note": "Projected area of the 3D model"}},
        "wall_mm": {"value": wall_mm or 2.0, "unit": "mm", "label": "Typical wall of the part",
                    "source": {"type": "cad", "note": "Most common wall of the 3D model" if wall_mm else "No wall found: 2 mm assumed"}},
        "part_modulus_mm": {"formula": "part_volume_cm3 * 10 / max(part_surface_cm2, 0.000001)", "unit": "mm",
                            "label": "Casting modulus = volume / surface", "why": "volume (mm³) / surface (mm²)"},
        "flow_len_mm": {"formula": "sqrt(part_l ** 2 + part_w ** 2)", "unit": "mm", "label": "Longest flow path ≈ part diagonal",
                        "why": "diagonal of the part across the parting plane"},
        "cavities": f(cav, "", "Cavities of the tool"),
        "layout_rows": f(float(lay.get("rows") or 1), "", "Rows of cavities"),
        "layout_cols": f(float(lay.get("cols") or cav), "", "Columns of cavities"),
        "insert_each_l": f(val("insert_each_l", part_l + 2 * wall_rule), "mm", "Insert length per cavity"),
        "insert_each_w": f(val("insert_each_w", part_w + 2 * wall_rule), "mm", "Insert width per cavity"),
        "insert_gap_mm": f(val("insert_gap_mm", gap_rule), "mm", "Gap between the inserts"),
        # stage 78b (owner's decision 16 Dec 2026, as the 3D mould design draws it): the runner ends 3 mm outside the part edge
        # that faces the sprue, where the gate is - not at the middle of the part (it over-counted the runner ~3 ×)
        "runner_len_mm": {"formula": "(sqrt(max(0, (layout_cols - 1) / 2 * (insert_each_l + insert_gap_mm) - part_l / 2 + 3) ** 2 "
                                     "+ ((layout_rows - 1) / 2 * (insert_each_w + insert_gap_mm)) ** 2) "
                                     "if (layout_cols - 1) * (insert_each_l + insert_gap_mm) >= (layout_rows - 1) * (insert_each_w + insert_gap_mm) "
                                     "else sqrt(((layout_cols - 1) / 2 * (insert_each_l + insert_gap_mm)) ** 2 "
                                     "+ max(0, (layout_rows - 1) / 2 * (insert_each_w + insert_gap_mm) - part_w / 2 + 3) ** 2)) "
                                     "if cavities > 1 else 0",
                          "unit": "mm", "label": "Runner length from the sprue to the gate of the farthest cavity",
                          "why": "from the centre of the cavity layout to the edge of the farthest cavity that faces the sprue + 3 mm "
                                 "(the gate), as the 3D mould design draws it"},
        "hot_runner_on": f(1.0 if hot_runner else 0.0, "", "Hot runner (1 = yes)", "Tool inputs of this part: hot runner"),
        "a_plate_mm": f(float(base.get("a_plate_mm") or 0), "mm",
                        f"A plate of the mould base {base.get('series', '')} {base.get('size_code', '')}".strip()),
        "clamp_plates_mm": f(float(base.get("clamp_plates_mm") or 0), "mm", "Clamp plates of the mould base"),
        "cope_h_mm": f(float(base.get("a_plate_mm") or 200), "mm", "Cope flask height = sprue head"),
    }
    return facts


# ---------- sheet metal: the strip of the tool ----------

def _strip_env(rules, params, tv, feed_len, across, lv, wv, progressive, ops, part_area):
    """The Strip rules for one feed direction (stage dies: no carrier)."""
    env = {k: float(v) for k, v in params.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    env |= {"t": tv, "feed_len": feed_len, "across_w": across, "part_area": part_area, "operation_count": ops,
            "blank_l": lv, "blank_w": wv, "progressive": 1.0 if progressive else 0.0}
    if not progressive:
        env["carrier_mm"] = 0.0
    for r in rules:
        try:
            env[r["name"]] = float(formula.evaluate(r["formula"], env))
        except (formula.FormulaError, ArithmeticError, ValueError):
            env[r["name"]] = 0.0
    return env


def strip_plan(blank_l: float, blank_w: float, t: float, progressive: bool, net_area: float, ops: int = 1) -> dict:
    """Stage 74: the strip per part exactly as the RM cost works it out (strip() below, same rules and feed choice), untraced,
    for the Blank table: pitch, strip width, area per part and material yield = part net area / strip area
    (= net weight / gross weight of the RM cost)."""
    rules = sorted(mould_db.tables()["strip_rules"], key=lambda r: r["step"])
    params = master_data.parameters("sheet_metal")
    a, b = (_strip_env(rules, params, t, x, y, blank_l, blank_w, progressive, ops, net_area)
            for x, y in ((blank_l, blank_w), (blank_w, blank_l)))
    along = a["pitch_mm"] * a["strip_width_mm"] <= b["pitch_mm"] * b["strip_width_mm"]
    e = a if along else b
    area = e["pitch_mm"] * e["strip_width_mm"]
    return {"progressive": progressive, "feed": "blank length along the feed" if along else "blank width along the feed (turned 90°)",
            "pitch_mm": round(e["pitch_mm"], 2), "strip_width_mm": round(e["strip_width_mm"], 2), "area_mm2": round(area, 1),
            "bridge_mm": round(e.get("bridge_mm", 0), 2), "edge_mm": round(e.get("edge_mm", 0), 2),
            "carrier_mm": round(e.get("carrier_mm", 0), 2), "net_area_mm2": round(net_area, 1),
            "material_yield_pct": round(100 * net_area / area, 1) if area > 0 else None}


def strip(t, thickness: str, blank_l: str, blank_w: str, progressive: bool, ops: int = 1) -> dict:
    """Trace the strip of the die from the blank (node ids) with the Strip rules; both feed directions are tried, the one
    with the smaller strip area per part wins. Returns {"strip_pitch_mm": node, "strip_width_mm": node, "feed": ...}."""
    rules = sorted(mould_db.tables()["strip_rules"], key=lambda r: r["step"])
    params = master_data.parameters("sheet_metal")
    tv, lv, wv = (t.value(x) for x in (thickness, blank_l, blank_w))

    a, b = (_strip_env(rules, params, tv, x, y, lv, wv, progressive, ops, lv * wv) for x, y in ((lv, wv), (wv, lv)))
    along_length = a["pitch_mm"] * a["strip_width_mm"] <= b["pitch_mm"] * b["strip_width_mm"]
    t.add_derived("strip:feed_len", "Blank size along the feed", lv if along_length else wv, "mm",
                  "both ways tried (blank length or width along the feed); the smaller strip area per part (pitch × strip width) wins",
                  {"blank_length_mm": blank_l, "blank_width_mm": blank_w},
                  description="blank length along the feed" if along_length else "blank width along the feed (blank turned 90°)")
    t.add_derived("strip:across_w", "Blank size across the strip", wv if along_length else lv, "mm",
                  "the other side of the blank", {"blank_length_mm": blank_l, "blank_width_mm": blank_w})

    def leaf(n):
        nid = f"strip:{n}"
        if n == "t":
            return thickness
        if n in ("feed_len", "across_w"):
            return nid
        if nid in t.nodes:
            return nid
        if n == "carrier_mm" and not progressive:
            t.add_input(nid, "Carrier", 0.0, "mm", {"type": "base", "note": "Stage (multi-stage) dies cut a blank strip: no carrier"})
            return nid
        if n == "operation_count":
            t.add_input(nid, "Operations", float(ops), "", {"type": "register", "note": TOOL_NOTE})
            return nid
        if n == "progressive":
            t.add_input(nid, "Progressive die (1) / stage die (0)", 1.0 if progressive else 0.0, "",
                        {"type": "register", "note": "The part's process: progressive die keeps a carrier, a stage die cuts a blank strip"})
            return nid
        v = params.get(n)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            t.add_input(nid, n, float(v), "", {"type": "master", "sheet": "Parameters", "row": f"sheet_metal / {n}"})
            return nid
        return None

    rows = [{"name": r["name"], "formula": r["formula"], "unit": r["unit"], "label": r["label"],
             "why": "Mould & die database → Strip rules", "is_example": r["is_example"]} for r in rules]
    try:
        done = _trace_rows(t, rows, ["pitch_mm", "strip_width_mm"], leaf, "strip:")
    except FeedError as exc:
        raise FeedError(f"Strip of the tool: {exc}") from None
    return {"strip_pitch_mm": done["pitch_mm"], "strip_width_mm": done["strip_width_mm"],
            "feed": "length" if along_length else "width", "progressive": progressive}


def per_part_values(t, nodes: dict) -> dict:
    return {k: round(t.value(v), 6) for k, v in nodes.items() if isinstance(v, str) and v in t.nodes}

