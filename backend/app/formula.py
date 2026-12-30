"""Safe evaluation of the small formulas stored in the mould database.

A rule is a one-line Excel-like expression, for example
    max(4, ceil(cavities * projected_area_cm2 / 8))
    cavities if hot_runner else 0
Only arithmetic, comparisons, 'a if c else b', and/or/not, the functions
below and the variables in VARIABLE_HELP are allowed, so a rule can never
run other code.
"""

from __future__ import annotations

import ast
import math
import operator

FUNCTIONS = {
    "ceil": math.ceil, "floor": math.floor, "round": round,
    "min": min, "max": max, "abs": abs, "sqrt": math.sqrt, "log": math.log, "exp": math.exp,
}

VARIABLE_HELP = {
    "cavities": "Cavities per mould / die (from Stage C)",
    "layout_rows": "Rows of cavities in the layout",
    "layout_cols": "Columns of cavities in the layout",
    "part_l": "Part length across the parting plane (mm)",
    "part_w": "Part width across the parting plane (mm)",
    "part_h": "Part height along the opening direction (mm)",
    "projected_area_cm2": "Projected area of one part (cm²)",
    "part_weight_g": "Net weight of one part (g)",
    "insert_each_l": "Core/cavity insert length per cavity = part_l + 2 × insert_wall_mm",
    "insert_each_w": "Core/cavity insert width per cavity = part_w + 2 × insert_wall_mm",
    "insert_half_h": "Insert height per half (core or cavity) = part_h / 2 + insert_backing_mm",
    "pocket_l": "Insert pocket length for all cavities (mm)",
    "pocket_w": "Insert pocket width for all cavities (mm)",
    "base_l": "Selected mould base length (mm)",
    "base_w": "Selected mould base width (mm)",
    "base_stack_h": "Selected mould base stack height (mm)",
    "base_weight_kg": "Selected mould base weight (kg)",
    "hot_runner": "1 if a hot runner is used, else 0",
    "slides_per_cavity": "Slides (side actions) per cavity",
    "lifters_per_cavity": "Lifters per cavity",
    "inserts_per_cavity": "Extra small inserts per cavity",
    "density": "Density of the row's material (g/cm³), for weight rules",
    "part_volume_cm3": "Volume of one part (cm³), from the 3D file",
    "part_surface_cm2": "Surface area of one part (cm²), from the 3D file: the moulding surface of core + cavity",
    "part_box_cm3": "Bounding box of one part = part_l × part_w × part_h ÷ 1000 (cm³): basis of the steel removed per cavity",
    "annual_volume": "Annual volume of the part (parts/yr)",
    "programme_years": "Programme life (years)",
    "programme_shots": "Shots / strokes per tool over the programme = annual_volume × programme_years ÷ cavities",
    # sheet-metal dies (roadmap stage 23)
    "t": "Sheet-metal dies: sheet thickness (mm)",
    "blank_l": "Sheet-metal dies: blank length (mm)",
    "blank_w": "Sheet-metal dies: blank width (mm)",
    "blank_perimeter": "Sheet-metal dies: blank perimeter (mm)",
    "hole_count": "Sheet-metal dies: pierced holes",
    "hole_perimeter": "Sheet-metal dies: total hole perimeter (mm)",
    "bends": "Sheet-metal dies: bends",
    "bend_len": "Sheet-metal dies: total bend length (mm)",
    "die_bends": "Sheet-metal dies: bends formed in this die (stage 75: its bend group)",
    "die_bend_len": "Sheet-metal dies: total bend-line length of the bends in this die (mm)",
    "flange_len": "Sheet-metal dies: longest flange formed in this die, bend line to flange end (mm)",
    "par_count": "Sheet-metal dies: parallels under the bottom shoe from the FEA correction (stage 78a; 0 = none)",
    "par_len_mm": "Sheet-metal dies: length of a parallel under the bottom shoe (stage 78a, mm)",
    "pil_count": "Moulds: support pillars under the B plate from the FEA correction (stage 78c; 0 = none)",
    "pil_d_mm": "Moulds: diameter of a support pillar under the B plate (stage 78c, mm)",
    "pil_h_mm": "Moulds: length of a support pillar = spacer block height (stage 78c, mm)",
    "bplate_extra_mm": "Moulds: B plate made thicker than the mould base's by the FEA correction (stage 78c R3, mm)",
    "bc_return": "Sheet-metal dies: 1 when the large-blank concept 'blank returned on top' is chosen for this die (stage 80 R5; 0 = no)",
    "ins_round": "Separate inserts: round inserts in the mould (pcs; 0 = not in use)",
    "ins_round_cm3": "Separate inserts: average steel of a round insert (cm³; 0 = not in use)",
    "ins_shape": "Separate inserts: shaped inserts in the mould (pcs; 0 = not in use)",
    "ins_shape_cm3": "Separate inserts: average steel of a shaped insert (cm³; 0 = not in use)",
    "ins_spare_round": "Separate inserts: spare round inserts (pcs; 0 = not in use)",
    "ins_spare_shape": "Separate inserts: spare shaped inserts (pcs; 0 = not in use)",
    "ins_spare_cm3": "Separate inserts: steel of all spares (cm³; 0 = not in use)",
    "ins_spare_punch": "Separate inserts: spare piercing punches of a press die (pcs; 0 = not in use)",
    "cl_extra_lines": "Cooling design: lines more than the mould has today (pcs; 0 = not in use)",
    "cl_crosses": "Cooling design: cross channels (pcs; 0 = not in use)",
    "cl_baffles": "Cooling design: baffles and bubblers (pcs; 0 = not in use)",
    "cl_extra_fittings": "Cooling design: connectors and plugs more than today (pcs; 0 = not in use)",
    "cl_inserts": "Cooling design: high-conductivity inserts (pcs; 0 = not in use)",
    "cl_insert_cm3": "Cooling design: volume of a high-conductivity insert (cm³; 0 = not in use)",
    "cl_insert_inr": "Cooling design: your price to machine and fit one insert (INR; 0 = not in use)",
    "cl_hoses": "Cooling design: hoses (pcs; 0 = not in use)",
    "cl_hose_inr": "Cooling design: your price of one hose (INR; 0 = not in use)",
    "cl_conformal": "Cooling design: conformal inserts (pcs; 0 = not in use)",
    "cl_conformal_inr": "Cooling design: your price of one conformal insert (INR; 0 = not in use)",
    "cl_leak_inr": "Cooling design: your price of the leak test (INR; 0 = not in use)",
    "mf_vents": "Moulds: vent plugs / steam vents per cavity added by Fix mould design (stage 80; 0 = none)",
    "mf_overflows": "Die casting: overflows with vent per cavity added by Fix mould design (stage 80)",
    "mf_vacuum": "Die casting: vacuum valves per mould added by Fix mould design (stage 80)",
    "mf_coolers": "Moulds: bubblers / jet coolers per cavity added by Fix mould design (stage 80)",
    "mf_squeeze": "Die casting: squeeze pins per cavity added by Fix mould design (stage 80)",
    "mf_gates": "Moulds: gates per cavity added by Fix mould design (stage 80)",
    "gp_nozzles": "Plastic, hot runner: nozzles per cavity added by Next Rev. of Simulation 2 (0 = one nozzle per cavity)",
    "mf_risers": "Foundry: risers per casting added / made bigger by Fix mould design (R6)",
    "mf_chills": "Foundry: chills per casting added by Fix mould design (R6)",
    "mf_preform": "Blow moulding: preform changes by Fix mould design (R6; 0 or 1)",
    "mf_base_cool": "Blow moulding: base cooling channels per cavity added by Fix mould design (R6)",
    "mf_pins": "Insert moulding: insert holding pins / magnets per cavity added by Fix mould design (R6)",
    "mf_preheat": "Insert moulding: inserts pre-heated by Fix mould design (R6; one pre-heater per mould)",
    "pl_steps": "Plastic moulds and die-casting dies: steps of the parting line per cavity (stepped parting line under a bump or recess of the part, R6 stage 82d; 0 = flat)",
    "us_cores": "Plastic moulds: unscrewing cores per cavity, one per thread inside the part (R6 stage 82b; 0 = none)",
    "us_turns": "Plastic moulds: turns of the unscrewing core (thread length / pitch + unscrew_extra_turns; R6)",
    "us_rack": "Plastic moulds: 1 when the unscrewing cores are driven by a rack and gear (R6)",
    "us_servo": "Plastic moulds: 1 when the unscrewing cores are driven by an electric servo motor (R6)",
    "us_hyd": "Plastic moulds: 1 when the unscrewing cores are driven by a hydraulic motor (R6)",
    "shoe_extra_mm": "Sheet-metal dies: bottom shoe made thicker than the die set's by the FEA correction (stage 78a, mm)",
    "draw_depth": "Sheet-metal dies: draw depth (mm)",
    "ribs": "Sheet-metal dies: pressed ribs / beads / embosses of the part (stage 77b)",
    "rib_len": "Sheet-metal dies: total outline length of the ribs on the sheet (mm)",
    "rib_area": "Sheet-metal dies: total area of the ribs on the sheet (mm²)",
    "rib_h": "Sheet-metal dies: highest rib above the sheet (mm)",
    "form_count": "Sheet-metal dies: ribs, turned-up edges and collars of the part (one forming punch and die insert each)",
    "form_len": "Sheet-metal dies: total outline length of ribs, turned-up edges and collars (mm)",
    "form_area": "Sheet-metal dies: total area of ribs, turned-up edges and collars on the sheet (mm²)",
    "draw_dia": "Sheet-metal dies: equivalent draw punch diameter (mm)",
    "die_ops": "Sheet-metal dies: operations in this die",
    "progressive": "Sheet-metal dies: 1 for a progressive die, else 0",
    "stations": "Sheet-metal dies: stations (progressive), else 1",
    "pitch": "Sheet-metal dies: pitch, feed per stroke (mm)",
    "strip_w": "Sheet-metal dies: strip width (mm)",
    "die_force_t": "Sheet-metal dies: force of this die (t)",
    "work_l": "Sheet-metal dies: work area length (blank, or strip for a progressive die) (mm)",
    "work_w": "Sheet-metal dies: work area width (mm)",
    "die_l": "Sheet-metal dies: die plate length = work_l + 2 × die_wall_mm",
    "die_w": "Sheet-metal dies: die plate width = work_w + 2 × die_wall_mm",
    "die_h": "Sheet-metal dies: die plate height = max(die_plate_min_mm, die_plate_t_factor × t)",
    "cut_len": "Sheet-metal dies: cutting length in this die (blank / trim outline + hole perimeters) (mm)",
    "punches": "Sheet-metal dies: cutting punches in this die",
    "op_blank": "Sheet-metal dies: 1 when the die blanks (op_<code> for every Sheet operation code)",
    "op_pierce": "Sheet-metal dies: piercing operations in the die",
    "op_bend": "Sheet-metal dies: bending operations in the die",
    "op_draw": "Sheet-metal dies: drawing operations in the die",
    "op_trim": "Sheet-metal dies: trimming operations in the die",
    "op_cam_pierce": "Sheet-metal dies: cam piercing (holes in a drawn wall, after the draw) in the die",
    "cam_hole_count": "Holes in a drawn wall, pierced after the draw by a cam",
    "pierce_drawn": "1 when the holes of the drawn bottom are pierced after the draw, else 0",
    "cam_hole_perimeter": "Total perimeter of the cam-pierced holes (mm)",
    # heat-exchanger fin dies (stage 57); stations, die_l, die_w and die_h above are the fin die's for part type fin
    "die_rows": "Fin dies: rows across the strip",
    "progressions": "Fin dies: progressions (holes per row) per stroke",
    "holes_per_stroke": "Fin dies: holes per stroke = die_rows × progressions",
    "row_pitch": "Fin dies: row pitch across the strip (mm)",
    "hole_pitch": "Fin dies: hole pitch in a row, along the feed (mm)",
    "hole_d": "Fin dies: fin hole (collar) diameter (mm)",
    "foil_t": "Fin dies: foil thickness (mm), also t",
    "foil_w": "Fin dies: foil width (mm)",
    "feed": "Fin dies: feed per stroke = progressions × hole_pitch (mm)",
    "draw_steps": "Fin dies: draw steps of the pattern (Fin patterns)",
    "iron_st": "Fin dies: ironing stations of the pattern",
    "louver_st": "Fin dies: louver stations of the pattern",
    "slit_st": "Fin dies: slit stations of the pattern",
    "wave_st": "Fin dies: wave stations of the pattern",
    "rippled": "Fin dies: 1 when the pattern needs a rippled cut-off",
    "oil_stations": "Fin dies: stations with mist oil (stage 62)",
    "oil_nozzles": "Fin dies: mist oil nozzles",
    "air_stations": "Fin dies: stations with air blow for the slugs",
    "air_nozzles": "Fin dies: air blow nozzles",
    "pipe_m": "Fin dies: oil + air piping (m)",
}
# The rules may also use the names in Mould & die database → Process time parameters of the part type
# (removal rates, set-up hours, shares), e.g. setup_h + part_box_cm3 / 2 / cnc_rough_cm3_per_h.

_BINOPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_CMPOPS = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
    ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne,
}


class FormulaError(ValueError):
    pass


def _eval(node, env):
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        allowed = [k for k in env if not k.startswith("_")]
        raise FormulaError(f"unknown name '{node.id}'. Allowed: {', '.join(allowed)}")
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        if isinstance(node.op, ast.Pow):
            exp = _eval(node.right, env)
            if abs(exp) > 6:
                raise FormulaError("powers above 6 are not allowed")
            return _eval(node.left, env) ** exp
        return _BINOPS[type(node.op)](_eval(node.left, env), _eval(node.right, env))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
        v = _eval(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else +v if isinstance(node.op, ast.UAdd) else int(not v)
    if isinstance(node, ast.BoolOp):
        values = [_eval(v, env) for v in node.values]
        return int(all(values)) if isinstance(node.op, ast.And) else int(any(values))
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            if type(op) not in _CMPOPS:
                raise FormulaError("unsupported comparison")
            right = _eval(comp, env)
            if not _CMPOPS[type(op)](left, right):
                return 0
            left = right
        return 1
    if isinstance(node, ast.IfExp):
        return _eval(node.body, env) if _eval(node.test, env) else _eval(node.orelse, env)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords:
        return FUNCTIONS[node.func.id](*[_eval(a, env) for a in node.args])
    raise FormulaError("only numbers, variables, + - * / ( ), comparisons, 'if ... else', and "
                       f"{', '.join(FUNCTIONS)} are allowed")


def _parse(text: str):
    text = str(text).strip().lstrip("=")  # allow an Excel-style leading '='
    if not text:
        raise FormulaError("is empty")
    if len(text) > 500:
        raise FormulaError("is too long (max 500 characters)")
    try:
        return ast.parse(text, mode="eval")
    except SyntaxError:
        raise FormulaError(f"'{text}' is not a valid formula") from None


def evaluate(text: str, env: dict) -> float:
    try:
        value = _eval(_parse(text), env)
    except FormulaError:
        raise
    except ZeroDivisionError:
        raise FormulaError(f"'{text}' divides by zero") from None
    except (TypeError, ValueError, OverflowError) as exc:
        raise FormulaError(f"'{text}': {exc}") from None
    return float(value)


# Typical values used only to check a rule when it is saved.
SAMPLE = {name: 1.0 for name in VARIABLE_HELP} | {
    "cavities": 4, "layout_rows": 2, "layout_cols": 2, "part_l": 100, "part_w": 60, "part_h": 30,
    "projected_area_cm2": 60, "part_weight_g": 50, "insert_each_l": 150, "insert_each_w": 110,
    "insert_half_h": 40, "pocket_l": 310, "pocket_w": 230, "base_l": 400, "base_w": 350,
    "base_stack_h": 350, "base_weight_kg": 300, "hot_runner": 1, "density": 7.85,
    "part_volume_cm3": 40, "part_surface_cm2": 400, "part_box_cm3": 180,
    "annual_volume": 100000, "programme_years": 5, "programme_shots": 125000, "t": 2, "blank_l": 120, "blank_w": 60,
    "gp_nozzles": 1, "blank_perimeter": 360, "hole_count": 2, "hole_perimeter": 60, "bend_len": 60, "die_bends": 1, "die_bend_len": 60, "flange_len": 20, "par_count": 2, "par_len_mm": 600, "shoe_extra_mm": 20, "pil_count": 4, "pil_d_mm": 40, "pil_h_mm": 100, "bplate_extra_mm": 10, "ins_round": 4, "ins_round_cm3": 5, "ins_shape": 2, "ins_shape_cm3": 15, "ins_spare_round": 1, "ins_spare_shape": 1, "ins_spare_cm3": 20, "ins_spare_punch": 1, "cl_extra_lines": 4, "cl_crosses": 4, "cl_baffles": 4, "cl_extra_fittings": 8, "cl_inserts": 1, "cl_insert_cm3": 75, "cl_insert_inr": 1, "cl_hoses": 8, "cl_hose_inr": 1, "cl_conformal": 1, "cl_conformal_inr": 1, "cl_leak_inr": 1, "mf_vents": 1, "mf_overflows": 1, "mf_vacuum": 1, "mf_coolers": 1, "mf_squeeze": 1, "mf_gates": 1, "mf_risers": 1, "mf_chills": 1, "mf_preform": 1, "mf_base_cool": 1, "mf_pins": 1, "mf_preheat": 1, "pl_steps": 1, "us_cores": 1, "us_turns": 4, "us_rack": 1, "us_servo": 0, "us_hyd": 0, "bc_return": 1, "ribs": 2, "rib_len": 400, "rib_area": 2000, "rib_h": 3, "form_count": 3, "form_len": 430, "form_area": 2100, "cam_hole_count": 1, "cam_hole_perimeter": 25, "pierce_drawn": 1, "die_l": 200, "die_w": 140,
    "die_h": 25, "work_l": 120, "work_w": 60, "cut_len": 420, "punches": 3, "die_force_t": 40, "pitch": 125, "strip_w": 70,
    "die_rows": 66, "progressions": 4, "holes_per_stroke": 264, "row_pitch": 12.7, "hole_pitch": 16, "hole_d": 5.2, "foil_t": 0.095,
    "foil_w": 848, "feed": 64, "draw_steps": 3, "oil_stations": 6, "oil_nozzles": 36, "air_stations": 2, "air_nozzles": 18, "pipe_m": 6.4,
}


def names(text: str) -> set[str]:
    """Variable names a formula uses (function names excluded)."""
    tree = _parse(text)
    funcs = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in funcs}


def check(text: str) -> None:
    evaluate(text, SAMPLE)


def _num(v) -> str:
    """A number as the Calculation column shows it: whole numbers plain, others to 3 decimals (1 above 1000), no trailing 0."""
    if isinstance(v, bool):
        return str(int(v))
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    s = f"{v:.1f}" if abs(v) >= 1000 else f"{v:.3f}" if abs(v) >= 0.001 else f"{v:.3g}"
    return s.rstrip("0").rstrip(".") if "." in s and "e" not in s else s


def explain(text: str, env: dict) -> tuple[str, float]:
    """Stage 77n (the Design analysis "Calculation" column): the formula with this part's numbers put in, and its value.
    blank_dia / max(draw_dia, 0.001) if draw_depth > 0 else 0  ->
        "draw_depth 4 > 0 is true, so blank_dia 54.9 ÷ max(draw_dia 50, 0.001)", 1.098
    An "a if c else b" shows which side applied and why; the value is worked out from the same numbers as the text."""
    tree = _parse(text)
    value = evaluate(text, env)
    reasons: list[str] = []

    def put(node):
        """A copy of the tree with every name written as "name value" (functions keep their names)."""
        if isinstance(node, ast.Name):
            return ast.Name(id=f"{node.id} {_num(env[node.id])}" if node.id in env else node.id, ctx=ast.Load())
        if isinstance(node, ast.Call):
            return ast.Call(func=node.func, args=[put(a) for a in node.args], keywords=[])
        new = type(node)(**{f: ([put(x) if isinstance(x, ast.AST) else x for x in v] if isinstance(v, list)
                                else put(v) if isinstance(v, ast.AST) and not isinstance(v, (ast.operator, ast.cmpop, ast.boolop, ast.unaryop))
                                else v) for f, v in ast.iter_fields(node)})
        return new

    def chosen(node):
        """The branches that applied: each 'a if c else b' replaced by the side its test chose (the test kept as a reason)."""
        if isinstance(node, ast.IfExp):
            ok = bool(_eval(node.test, env))
            reasons.append(f"{_words(put(node.test))} is {'true' if ok else 'false'}")
            return chosen(node.body if ok else node.orelse)
        for f, v in ast.iter_fields(node):
            if isinstance(v, ast.AST):
                setattr(node, f, chosen(v))
            elif isinstance(v, list):
                setattr(node, f, [chosen(x) if isinstance(x, ast.AST) else x for x in v])
        return node

    body = chosen(tree.body)
    calc = _words(put(body))
    if reasons:
        calc = f"{'; '.join(reasons)}, so {calc}"
    return calc, value


def _words(node) -> str:
    s = ast.unparse(node)
    return s.replace(" * ", " × ").replace(" / ", " ÷ ").replace(" ** ", "^").replace(" >= ", " ≥ ").replace(" <= ", " ≤ ")


def calc_fields(text: str, env: dict) -> dict:
    """{"calc": the formula with the numbers, "calc_value": its value} for a step of a result, or {} when it cannot be shown."""
    try:
        calc, value = explain(text, env)
    except Exception:  # noqa: BLE001 - the Calculation column is an explanation; it never stops a result
        return {}
    return {"calc": calc, "calc_value": value}
