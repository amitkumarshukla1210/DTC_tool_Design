"""Sheet-metal tools I (roadmap stage 9): operation sequence, die type, forces, tonnage, press, formability.

    3D model          -> thickness, blank, holes, bends (geometry.sheet_features)
    Sheet metal       -> material strengths and limits (Mould & die database → Sheet materials)
    Sheet operations  -> suggested operation sequence: which operations apply, and the force of each (formulas)
    Sheet rules       -> derived values and the progressive / multi-stage choice (formulas)
    Sheet checks      -> formability checks (bend radius, hole size, draw ratio, springback)
    Machines          -> the smallest press (Parameters → press_machine_process) that takes the tonnage

You can edit the sequence (add / remove operations from the library), the die type and the draw depth / bend radius per
part. Every formula is a master-data row; this is a proposal to check, not a die design.
"""

from __future__ import annotations

import math

from . import costing_setup, formula, master_data, mould_db, register_setup

N_PER_T = 9806.65
FEATURES = {
    "t": "Sheet thickness (mm)", "blank_l": "Blank length (mm)", "blank_w": "Blank width (mm)",
    "blank_perimeter": "Blank perimeter = 2 × (blank_l + blank_w) (mm)", "blank_dia": "Equivalent blank diameter (mm)",
    "hole_count": "Pierced holes", "hole_perimeter": "Total hole perimeter (mm)", "hole_area": "Total hole area (mm²)",
    "min_hole_d": "Smallest hole, equivalent diameter (mm)", "bends": "Bends", "bend_len": "Total bend length (mm)",
    "bend_radius": "Inside bend radius (mm)", "draw_depth": "Draw depth (mm), 0 = not drawn", "draw_dia": "Equivalent punch diameter (mm)",
    "part_l": "Part length (mm)", "part_w": "Part width (mm)", "part_h": "Part height (mm)", "weight_g": "Net part weight (g)",
    "annual_volume": "Annual volume (parts/yr)", "programme_years": "Programme years",
    "ribs": "Pressed ribs / beads / embosses (stage 77b)", "rib_len": "Total rib outline length (mm)",
    "rib_area": "Total rib area on the sheet (mm²)", "rib_h": "Highest rib above the sheet (mm)",
    "form_count": "Ribs, turned-up edges and collars: each has a forming punch and a die insert", "form_len": "Their total outline length (mm)", "form_area": "Their total area on the sheet (mm²)",
    "cam_hole_count": "Holes in a drawn wall, pierced after the draw by a cam (stage 78d)",
    "cam_hole_perimeter": "Total perimeter of the cam-pierced holes (mm)",
    "pierce_drawn": "1 = the bottom holes are pierced after the draw, on the drawn part",
}
MATERIAL_VARS = ("shear_mpa", "tensile_mpa", "yield_mpa", "e_gpa", "min_bend_r_factor", "min_hole_factor", "ldr")


def sample_env() -> dict:
    return ({k: 1.0 for k in FEATURES | {m: 0 for m in MATERIAL_VARS}}
            | {k: float(v) for k, v in master_data.parameters("sheet_metal").items() if isinstance(v, (int, float))})


def _check_formula(text: str, env: dict) -> float:
    try:
        return float(formula.evaluate(text, env))
    except ArithmeticError:
        return 0.0


def validate(clean: dict) -> None:
    """Used by the Mould & die database check: formulas and messages must use known names."""
    env = sample_env()
    for i, r in enumerate(sorted(clean["sheet_rules"], key=lambda r: r["step"]), start=2):
        if not r["name"].isidentifier():
            raise mould_db.MouldDbError(f"Sheet rules '{r['name']}' must be one word (letters, digits and _).")
        try:
            env[r["name"]] = _check_formula(r["formula"], env)
        except formula.FormulaError as exc:
            raise mould_db.MouldDbError(f"Sheet rules ({r['name']}): {exc}") from None
    for i, r in enumerate(clean["sheet_operations"], start=2):
        for c in ("condition", "force_t"):
            try:
                formula.evaluate(r[c], env)
            except formula.FormulaError as exc:
                raise mould_db.MouldDbError(f"Sheet operations row {i}, {c}: {exc}") from None
            except ArithmeticError:
                pass
    for i, r in enumerate(clean["sheet_checks"], start=2):
        try:
            formula.evaluate(r["condition"], env)
            r["message"].format(**env)
        except formula.FormulaError as exc:
            raise mould_db.MouldDbError(f"Sheet checks row {i}, condition: {exc}") from None
        except (KeyError, IndexError, ValueError) as exc:
            raise mould_db.MouldDbError(f"Sheet checks row {i}, message: unknown name {exc} (use {{name}} of a feature, rule or material value).") from None
        except ArithmeticError:
            pass


def features(shape, geometry: dict, blank: dict, typed: dict, density: float, annual_volume, years) -> dict:
    from .geometry import drawn_share, sheet_features
    from .tool_design import flatten_ribs
    t = geometry.get("wall_mm") or 1.0
    # stage 77b: pressed ribs / beads and formed holes are formed, not bent: holes, bends and the drawn check are read on
    # the part with them filled flat (formed holes as pierced at their smallest Ø); the ribs go to the 'form' operation
    flat, rib = flatten_ribs(shape, t)
    f = sheet_features(flat, t)
    holes, bends = f["holes"], f["bends"]
    b = geometry["bbox_mm"]
    params = master_data.parameters("sheet_metal")
    radius = typed.get("bend_radius_mm")
    if radius is None:
        radius = min((x["inner_radius_mm"] for x in bends), default=None)
    if radius is None:
        radius = params.get("default_bend_radius_factor", 1.0) * t
    n_bends = max(len(bends), 0 if flat is not shape else (geometry.get("bend_count") or 0), blank.get("bends") or 0)
    # bend line length: from the bend cylinders, else bends × strip width of the developed blank
    strip_w = blank["width"] if str(blank.get("method", "")).startswith("Developed") else b["width"]
    bend_len = sum(x["length_mm"] for x in bends) or n_bends * strip_w
    depth = typed.get("draw_depth_mm")
    drawn = drawn_share(flat) > params.get("drawn_min_share", 0.001)        # corners curved both ways: a drawn part
    if depth is None:
        depth = (b["height"] - t) if (b["height"] > params.get("draw_height_ratio", 5) * t and (not n_bends or drawn)) else 0.0
    if depth and drawn and typed.get("bend_radius_mm") is None:
        n_bends, bend_len = 0, 0.0      # wall / floor radii of a drawn part are formed in the draw, not bent
    foot = b["length"] * b["width"]
    dims = (b["length"], b["width"])
    if depth and drawn and typed.get("draw_depth_mm") is None:
        # deeper than wide: the draw runs along the press axis, not along the smallest size of the part
        from .tool_design import draw_axis
        bb = flat.BoundingBox()
        size = dict(zip("xyz", (bb.xlen, bb.ylen, bb.zlen)))
        up = size.pop(draw_axis(flat))
        if up > b["height"] + 0.5:
            depth, dims, foot = up - t, tuple(sorted(size.values(), reverse=True)), math.prod(size.values())
    # stage 78d: a hole in the wall of a DRAWN part (its axis across the press direction) cannot be pierced in the flat
    # blank - the draw would stretch it out of shape and place - so it is pierced after the draw by a cam (side action).
    # Holes in the flanges of a bent part are pierced flat before bending, as before.
    cam = []
    if depth:
        from .tool_design import draw_axis
        k = "xyz".index(draw_axis(flat))
        cam = [h for h in holes if abs((h.get("normal") or (0, 0, 1))[k]) < 0.5]
        holes = [h for h in holes if h not in cam]
    hole_area = sum(h["area_mm2"] for h in holes)
    return {
        "t": t, "blank_l": blank["length"], "blank_w": blank["width"], "blank_perimeter": 2 * (blank["length"] + blank["width"]),
        "blank_dia": math.sqrt(4 * blank["length"] * blank["width"] / math.pi),
        "hole_count": len(holes), "hole_perimeter": sum(h["perimeter_mm"] for h in holes), "hole_area": hole_area,
        "min_hole_d": min((math.sqrt(4 * h["area_mm2"] / math.pi) for h in holes), default=0.0),
        "bends": n_bends, "bend_len": bend_len, "bend_radius": radius, "draw_depth": depth,
        "draw_dia": math.sqrt(4 * foot / math.pi) if depth else 0.0,
        "part_l": dims[0], "part_w": dims[1], "part_h": b["height"],
        "weight_g": geometry["volume_mm3"] / 1000 * density,
        "annual_volume": annual_volume or params.get("annual_volume", 0), "programme_years": years or params.get("programme_years", 0),
        "density": density,
        "ribs": rib["ribs"], "rib_len": rib["rib_len"], "rib_area": rib["rib_area"], "rib_h": rib["rib_h"],
        "form_count": rib["ribs"] + rib["collars"], "form_len": rib["rib_len"] + rib["collar_len"], "form_area": rib["rib_area"] + rib["collar_area"],
        "cam_hole_count": len(cam), "cam_hole_perimeter": sum(h["perimeter_mm"] for h in cam),
        "cam_hole_area": sum(h["area_mm2"] for h in cam), "drawn": 1.0 if depth and drawn else 0.0, "pierce_drawn": 0.0,
        **dict(zip(("cam_set_l", "cam_set_w"), _cam_space(shape, t) if cam else (0.0, 0.0))),
    }


def _cam_space(shape, t: float) -> tuple[float, float]:
    from .tool_design import DesignError, cam_space
    try:
        return cam_space(shape, t)
    except (DesignError, ValueError):
        return 0.0, 0.0


def after_draw(codes: list[str]) -> bool:
    """The bottom holes are pierced after the draw in this order of operations."""
    return "pierce" in codes and "draw" in codes and codes.index("pierce") > codes.index("draw")


def pierce_last(chosen: list[dict], feat: dict) -> list[dict]:
    """Suggested order of a drawn part: blank, draw, trim, then pierce (owner's decision, 25 Dec 2026: "Pierce after drawing").
    A hole pierced in the flat blank is stretched out of round and out of place by the draw. Parameters pierce_after_draw = 0
    keeps the old order; a sequence typed on the part is never changed."""
    codes = [r["code"] for r in chosen]
    rule = master_data.parameters("sheet_metal").get("pierce_after_draw")
    if not feat.get("drawn") or "draw" not in codes or "pierce" not in codes or (rule is not None and not rule):
        return chosen
    p = next(r for r in chosen if r["code"] == "pierce")
    rest = [r for r in chosen if r is not p]
    at = max(i for i, r in enumerate(rest) if r["code"] in ("draw", "trim", "form")) + 1
    return rest[:at] + [p] + rest[at:]


def weights(feat: dict, codes: list[str]) -> list[dict]:
    """Weight in, weight out and scrap of every operation (g): from the blank to the finished part nothing is lost - what
    goes in is what comes out plus the scrap. Blanking starts at the sheet of one part on the strip (added by the register)."""
    g = lambda mm2: mm2 * feat["t"] * feat["density"] / 1000
    slug, cam, net = g(feat["hole_area"]), g(feat.get("cam_hole_area") or 0), feat["weight_g"]
    blank = net + slug + cam                          # the blank follows the part's outline ...
    trim = max(0.0, g(feat["blank_l"] * feat["blank_w"]) - blank) if feat.get("drawn") else 0.0    # ... a drawn blank is a rectangle
    w, out = blank + trim, []
    lose = {"pierce": slug, "cam_pierce": cam, "trim": trim}
    for c in codes:
        s = lose.pop(c, 0.0)
        out.append({"in_g": w, "out_g": w - s, "scrap_g": s})
        w -= s
    return out


def library() -> list[dict]:
    return sorted(mould_db.tables()["sheet_operations"], key=lambda r: r["seq"])


def press_for(force_t: float) -> dict:
    process = master_data.parameters("sheet_metal").get("press_machine_process")
    ms = [m for m in costing_setup.tables()["machines"] if m["process"] == process]
    fits = sorted((m for m in ms if (m["tonnage_t"] or 0) >= force_t), key=lambda m: m["tonnage_t"])
    if fits:
        return {"machine_id": fits[0]["machine_id"], "name": fits[0]["name"], "tonnage_t": fits[0]["tonnage_t"]}
    return {"machine_id": None, "biggest_t": max((m["tonnage_t"] or 0 for m in ms), default=0), "process": process}


def run(feat: dict, material: str, typed: dict, default_mode: str = "") -> dict:
    mats = {r["material"]: r for r in mould_db.tables()["sheet_materials"]}
    if material not in mats:
        raise ValueError(f"Mould & die database → Sheet materials has no row for '{material or '(no material)'}'. "
                         "Add the material there (shear, tensile, yield strength, E, bend and hole factors, LDR) or choose another sheet material.")
    m = mats[material]
    env = sample_env() | {k: 0.0 for k in FEATURES} | feat | {k: m[k] for k in MATERIAL_VARS}
    steps = []
    for r in sorted(mould_db.tables()["sheet_rules"], key=lambda r: r["step"]):
        env[r["name"]] = _check_formula(r["formula"], env)
        steps.append({"name": r["name"], "label": r["label"], "formula": r["formula"], "unit": r["unit"], "value": env[r["name"]],
                      "is_example": r["is_example"]} | formula.calc_fields(r["formula"], env))
    lib = library()
    codes = {r["code"] for r in lib}
    if typed.get("operations") is not None:
        bad = [c for c in typed["operations"] if c not in codes]
        if bad:
            raise ValueError(f"Operation '{bad[0]}' is not in Sheet operations ({', '.join(sorted(codes))}).")
        chosen = [next(r for r in lib if r["code"] == c) for c in typed["operations"]]
        source = "your sequence"
    else:
        chosen = [r for r in lib if formula.evaluate(r["condition"], env)]
        chosen = pierce_last(chosen, feat)
        source = "suggested from the part features and Sheet operations"
    order = [r["code"] for r in chosen]
    feat["pierce_drawn"] = env["pierce_drawn"] = 1.0 if feat.get("drawn") and after_draw(order) else 0.0
    mode = typed.get("mode") or default_mode or ("progressive" if env.get("progressive_ok") else "multi_stage")
    safety = env.get("press_safety_factor", 1.0)
    ops, wt = [], weights(feat, order)
    for i, r in enumerate(chosen, start=1):
        force = _check_formula(r["force_t"], env)
        ops.append({"n": i, "code": r["code"], "name": r["name"], "force_t": force, "stage_weight_g": wt[i - 1]["out_g"],
                    "in_weight_g": wt[i - 1]["in_g"], "scrap_g": wt[i - 1]["scrap_g"], "force_formula": r["force_t"]}
                   | {("force_" + k): v for k, v in formula.calc_fields(r["force_t"], env).items()})
    if mode == "progressive":
        total = sum(o["force_t"] for o in ops)
        press = {"all stations": press_for(total * safety)}
        design = total * safety
    else:
        for o in ops:
            o["press"] = press_for(o["force_t"] * safety)
        total, design, press = sum(o["force_t"] for o in ops), max((o["force_t"] for o in ops), default=0) * safety, {}
    problems, checks = [], []
    for r in mould_db.tables()["sheet_checks"]:
        failed = bool(formula.evaluate(r["condition"], env))
        try:
            text = r["message"].format(**env)
        except (KeyError, IndexError, ValueError):
            text = r["message"]
        cf = formula.calc_fields(r["condition"], env)
        checks.append({"check": r["name"], "condition": r["condition"], "passed": not failed, "message": text}
                      | ({"calc": f"{cf['calc']} is {'true' if failed else 'false'}"} if cf else {}))
        if failed:
            problems.append({"check": r["name"], "message": text, "is_example": r["is_example"]})
    biggest = [x for x in press.values() if not x["machine_id"]] + [o["press"] for o in ops if "press" in o and not o["press"]["machine_id"]]
    for x in biggest:
        problems.append({"check": "press", "message": f"No press takes this tonnage (largest {x['biggest_t']:g} t): split the operations or use a larger press.",
                         "is_example": False})
    return {"material": material, "mode": mode, "recommended": "progressive" if env.get("progressive_ok") else "multi_stage",
            "sequence_source": source, "features": feat, "values": {s["name"]: s["value"] for s in steps}, "steps": steps,
            "operations": ops, "available_operations": [{"code": r["code"], "name": r["name"]} for r in lib],
            "total_force_t": total, "design_force_t": design, "press": press, "problems": problems, "checks": checks,
            "safety_factor": safety, "is_example": m["is_example"] or any(s["is_example"] for s in steps),
            "material_values": {k: m[k] for k in MATERIAL_VARS}}
