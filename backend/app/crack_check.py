"""Crack checks per feature (roadmap stage 76): the strain at every bend, draw wall, box corner, flange and hole edge
against the material's limit, red / amber / green.

    features    from the flat pattern (station_plan.flanges: each bend's radius, angle and flange; the holes and their
                distance to the nearest bend line) and from the 3D model (drawn part: draw ratio, the vertical corner
                radii of a box)
    rules       Mould & die database → Crack rules: per feature a value formula and a limit formula (same unit)
    material    Sheet materials (min bend radius, LDR, strengths) + Sheet formability (n-value, r-value, elongation,
                hole expansion) of the part's material, Parameters (sheet_metal) for the factors
    status      utilisation = value ÷ limit: red above 100 %, amber from Parameters → crack_amber_pct, else green

An analytical strain estimate from master-data rules, not a finite-element forming simulation: a red feature needs a
design change (bigger radius, shallower draw, hole further from the bend) or a CAE run to prove it.
"""

from __future__ import annotations

import math

from shapely.geometry import LineString, Point, Polygon

from . import formula, master_data, mould_db, station_plan

GREEN, AMBER, RED = "green", "amber", "red"
FEATURES = ("bend", "draw", "corner", "flange", "hole", "lip")

# ---------- master data (seeded once, every row EXAMPLE and editable) ----------

PARAMETERS = {
    "crack_amber_pct": (80, "%", "Crack check: amber from this utilisation of the material limit (red above 100 %)"),
    "corner_relief": (1.25, "", "Crack check: a box corner draws deeper than a round cup (side walls carry metal): corner limit = this × cup limit"),
    "flange_min_t_factor": (2.5, "", "Crack check: shortest flange that forms cleanly = this × t + inside radius"),
    "hole_kt": (2, "", "Crack check: strain concentration at a hole edge inside the bend zone"),
    "hole_zone_t_factor": (2, "", "Crack check: a hole closer than this × t + inside radius to a bend line is in the bend zone"),
}
RULES = [
    {"feature": "bend", "label": "Bend: outer-fibre strain",
     "value_formula": "100 * t / (2 * R + t)",
     "limit_formula": "max(100 / (2 * min_bend_r_factor + 1), (23.3 + 14.13 * min(t, 3)) * n_value / 0.21)", "unit": "%",
     "message": "Outer fibre of the bend stretches {value:.1f} % (limit {limit:.1f} %: the larger of the strain at the "
                "datasheet minimum bend radius and the plane-strain forming limit FLC0). Raise the inside radius R."},
    {"feature": "draw", "label": "Draw wall: radial strain of the cup",
     "value_formula": "100 * log(draw_ratio)", "limit_formula": "100 * log(ldr)", "unit": "%",
     "message": "Draw ratio {draw_ratio:.2f} strains the wall {value:.1f} % (limit {limit:.1f} % at the limiting draw ratio). "
                "Add a redraw stage or make the part shallower."},
    {"feature": "corner", "label": "Box corner: corner draw strain",
     "value_formula": "100 * log(sqrt(1 + 2 * draw_depth / corner_r))", "limit_formula": "100 * log(ldr) * corner_relief", "unit": "%",
     "message": "Corner R{corner_r:.1f} drawn {draw_depth:.1f} mm deep strains {value:.1f} % (limit {limit:.1f} %). Raise the "
                "corner radius or draw in two stages."},
    {"feature": "flange", "label": "Flange: length to form cleanly",
     "value_formula": "flange_min_t_factor * t + R", "limit_formula": "flange_mm", "unit": "mm",
     "message": "Flange {flange_mm:.1f} mm; it needs {value:.1f} mm to form without cracking or twisting at the radius. "
                "Lengthen the flange or trim after forming."},
    {"feature": "hole", "label": "Hole edge near a bend: edge strain",
     "value_formula": "hole_kt * 100 * t / (2 * R + t) * max(0, 1 - edge_dist / (hole_zone_t_factor * t + R))",
     "limit_formula": "hole_expansion_pct", "unit": "%",
     "message": "Hole Ø{hole_d:.1f} is {edge_dist:.1f} mm from bend {bend_no:.0f}: its edge stretches {value:.1f} % (hole "
                "expansion limit {limit:.1f} %). Move the hole away from the bend or pierce it after bending."},
    {"feature": "lip", "label": "Turned-up edge of a slot or hole: edge stretch",
     "value_formula": "100 * (lip_to / lip_from - 1)", "limit_formula": "hole_expansion_pct", "unit": "%",
     "message": "The edge turned up {lip_h:.1f} mm opens from {lip_from:.1f} mm to {lip_to:.1f} mm: it stretches {value:.0f} % at the round ends "
                "(hole expansion limit {limit:.0f} %). Make the edge lower, the end radius bigger or relieve the ends, and prove it in a trial."},
]
# typical values (EXAMPLE - check the mill certificate / datasheet): n-value, r-value, total elongation A80 %, hole expansion λ %
FORMABILITY = {
    "Mild steel CRCA / HR": (0.20, 1.2, 36, 80), "Galvanised steel GI": (0.20, 1.3, 34, 80), "Stainless steel 304": (0.45, 1.0, 50, 60),
    "Aluminium 5052": (0.12, 0.7, 12, 40), "Copper": (0.45, 0.9, 40, 90), "CRCA D513 EDD (deep drawing)": (0.23, 1.6, 40, 100),
    "Stainless steel 430": (0.20, 1.2, 25, 60), "GI D (IS 277 GP, DX51D)": (0.18, 1.0, 26, 70), "GI DD (drawing, DX52D)": (0.19, 1.3, 30, 80),
    "GI EDD (deep drawing, DX53D)": (0.20, 1.5, 34, 90), "GI IF (interstitial free, DX54D / DX56D)": (0.22, 1.8, 39, 110),
    "Aluminium 1100 / 1050 (commercially pure)": (0.25, 0.8, 30, 70), "Aluminium 3003 (Al-Mn)": (0.22, 0.7, 25, 60),
    "Aluminium 5083 (Al-Mg)": (0.15, 0.7, 16, 40), "Aluminium 6061-T6 sheet": (0.08, 0.7, 10, 25),
    "Brass CuZn37 (CW508L) sheet": (0.40, 0.9, 45, 80), "Brass CuZn30 (CW505L, cartridge) sheet": (0.45, 0.9, 50, 90),
    "Stainless steel 201 (J1)": (0.45, 1.0, 45, 55), "Stainless steel 202 (J4)": (0.42, 1.0, 45, 55),
    "Stainless steel 304L (1.4307)": (0.45, 1.0, 50, 65), "Stainless steel 316 (1.4401)": (0.42, 1.0, 45, 60),
    "Stainless steel 316L (1.4404)": (0.42, 1.0, 45, 60), "Stainless steel 409L (1.4512)": (0.22, 1.3, 25, 70),
    "Stainless steel 410 (1.4006)": (0.18, 1.1, 20, 50), "Stainless steel 441 (1.4509)": (0.20, 1.4, 25, 70),
    "Stainless steel 310S (1.4845)": (0.40, 1.0, 40, 55), "CRCA IS 513 CR1 / D (DC01)": (0.18, 1.0, 28, 75),
    "CRCA IS 513 CR2 / DD (DC03)": (0.20, 1.3, 34, 85), "CRCA IS 513 CR4 / IF (DC05 / DC06)": (0.22, 1.8, 40, 110),
    "HR IS 1079 HR2 / D (DD11)": (0.17, 1.0, 28, 70), "HRPO pickled & oiled (DD12)": (0.18, 1.0, 30, 75),
    "HR IS 2062 E250 (S235)": (0.17, 1.0, 23, 65), "HR IS 2062 E350 (S355)": (0.15, 0.9, 20, 55),
    "HSLA IS 5986 Fe 410 (S315MC)": (0.15, 1.0, 24, 70), "HSLA S420MC": (0.13, 1.0, 19, 60),
    "Electro-galvanised EG (DC01+ZE, SECC)": (0.18, 1.1, 28, 75), "Galvannealed GA (DX51D+ZF)": (0.18, 1.0, 26, 65),
    "CRNO electrical steel M400-50A": (0.20, 1.0, 30, 60),
}
EX_NOTE = "EXAMPLE typical value - check the mill certificate / datasheet"


def seed() -> dict:
    """Add the Crack rules, Sheet formability rows and crack Parameters that are missing (existing rows are never changed)."""
    out = {"parameters": 0, "rules": 0, "materials": 0}
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in PARAMETERS.items():
        if ("sheet_metal", k) not in have:
            sheets["Parameters"].append({"part_type": "sheet_metal", "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            out["parameters"] += 1
    if out["parameters"]:
        master_data.write(sheets)
    d = mould_db.tables()
    have_r = {r["feature"] for r in d.get("crack_rules") or []}
    d.setdefault("crack_rules", [])
    for r in RULES:
        if r["feature"] not in have_r:
            d["crack_rules"].append(r | {"is_example": True, "notes": "EXAMPLE rule - replace with your forming practice"})
            out["rules"] += 1
    d.setdefault("sheet_formability", [])
    have_m = {r["material"] for r in d["sheet_formability"]}
    known = {r["material"] for r in d["sheet_materials"]}
    for m, (n, rv, el, lam) in FORMABILITY.items():
        if m in known and m not in have_m:
            d["sheet_formability"].append({"material": m, "n_value": n, "r_value": rv, "elongation_pct": el,
                                           "hole_expansion_pct": lam, "is_example": True, "notes": EX_NOTE})
            out["materials"] += 1
    if out["rules"] or out["materials"]:
        mould_db.write(d)
    return out


# ---------- features ----------

def _corners(shape, depth: float, t: float = 0.0) -> list[float]:
    """Vertical corner radii of a drawn box: cylinder faces whose axis runs along the draw (the shortest box side)."""
    if shape is None or depth <= 0:
        return []
    bb = shape.BoundingBox()
    ext = (bb.xlen, bb.ylen, bb.zlen)
    ax = min(range(3), key=lambda i: ext[i])
    out = []
    for f in shape.Faces():
        if f.geomType() != "CYLINDER":
            continue
        try:
            a = f._geomAdaptor().Cylinder().Axis().Direction()
            r = f._geomAdaptor().Cylinder().Radius()
        except Exception:  # noqa: BLE001 - not a plain cylinder
            continue
        d = (a.X(), a.Y(), a.Z())
        if abs(d[ax]) > 0.95 and r < 0.25 * max(ext):
            fb = f.BoundingBox()
            if (fb.xlen, fb.ylen, fb.zlen)[ax] > 0.3 * depth:       # a corner wall, not a small fillet at the bottom
                out.append(round(r, 2))
    merged = []
    for r in sorted(set(out)):                 # inside and outside face of one corner (t apart): one corner, the smaller radius
        if merged and r - merged[-1] <= 1.5 * t + 0.01:
            continue
        merged.append(r)
    return merged


def _holes(fp: dict, fl: list[dict]) -> list[dict]:
    """Each hole: equivalent Ø, centre, nearest bend line and the edge distance to it."""
    out = []
    for k, h in enumerate(fp.get("holes") or []):
        p = Polygon(h)
        if p.area <= 0:
            continue
        d = 2 * math.sqrt(p.area / math.pi)
        c = p.centroid
        near = None
        for f in fl:
            dist = LineString(f["line"]).distance(p)
            if near is None or dist < near[0]:
                near = (dist, f)
        out.append({"no": k + 1, "d": d, "x": c.x, "y": c.y, "edge": near[0] if near else None, "bend": near[1] if near else None})
    return out


def _lip_sizes(shape, t: float) -> list[dict]:
    """The kinds of turned-up slot and hole edges: narrow width when pierced, inside the formed edge, height, how many."""
    if shape is None:
        return []
    from .tool_design import flatten_ribs
    return flatten_ribs(shape, t)[1].get("lip_sizes") or []


def material_env(material: str) -> tuple[dict, bool, list]:
    d = mould_db.tables()
    sm = next((r for r in d["sheet_materials"] if r["material"] == material), None)
    sf = next((r for r in d.get("sheet_formability") or [] if r["material"] == material), None)
    missing = []
    if not sm:
        missing.append(f"Sheet materials has no row for {material}")
    if not sf:
        missing.append(f"Sheet formability has no row for {material}")
    env = {k: float(v) for k, v in (sm or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    env |= {k: float(v) for k, v in (sf or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    example = bool((sm or {}).get("is_example")) or bool((sf or {}).get("is_example"))
    return env, example, missing


def run(fp: dict, res: dict, shape=None) -> dict:
    """{rows: [{feature, item, label, value, limit, unit, util_pct, status, message, at}], worst, counts, material, notes}."""
    t = float(res["features"]["t"])
    params = {k: float(v) for k, v in master_data.parameters("sheet_metal").items() if isinstance(v, (int, float))}
    amber = params.get("crack_amber_pct", 80.0)
    menv, mat_example, missing = material_env(res["material"])
    rules = {r["feature"]: r for r in mould_db.tables().get("crack_rules") or []}
    base = params | menv | {"t": t}
    rows, notes = [], list(missing)

    def add(feature, item, extra, at=None):
        r = rules.get(feature)
        if not r:
            return
        env = base | extra
        try:
            v = float(formula.evaluate(r["value_formula"], env))
            lim = float(formula.evaluate(r["limit_formula"], env))
        except formula.FormulaError as exc:
            notes.append(f"Crack rules → {feature}: {exc}")
            return
        util = 100 * v / lim if lim > 0 else (0.0 if v <= 0 else 999.0)
        st = RED if util > 100 else AMBER if util >= amber else GREEN
        try:
            msg = r["message"].format(value=v, limit=lim, **{k: (round(x, 3) if isinstance(x, float) else x) for k, x in env.items()})
        except (KeyError, ValueError, IndexError):
            msg = r["message"]
        rows.append({"feature": feature, "item": item, "label": r["label"], "value": round(v, 2), "limit": round(lim, 2),
                     "unit": r["unit"], "util_pct": round(util, 1), "status": st, "message": msg if st != GREEN else "",
                     "formula": {"value": r["value_formula"], "limit": r["limit_formula"]}, "at": at,
                     "inputs": {k: round(x, 3) for k, x in extra.items()}, "is_example": bool(r.get("is_example")) or mat_example,
                     "calc": {"value": formula.calc_fields(r["value_formula"], env), "limit": formula.calc_fields(r["limit_formula"], env)}})

    fl = station_plan.flanges(fp) if fp.get("bends") else []
    if res["features"].get("bends") and not fl:
        notes.append("The flat pattern has no bend lines: the bends are checked with the part's inside radius only.")
        R = float(res["features"].get("bend_radius") or 0)
        add("bend", "all bends", {"R": R, "angle_deg": 90.0})
    for f in fl:
        R = f["radius_mm"]
        add("bend", f"bend {f['i'] + 1}", {"R": R, "angle_deg": f["angle_deg"]}, {"bend": f["i"]})
        add("flange", f"flange of bend {f['i'] + 1}", {"R": R, "flange_mm": f["length_mm"]}, {"bend": f["i"]})
    clear = 0
    for h in _holes(fp, fl):
        if h["bend"] is None:
            continue
        if h["edge"] > 2 * (params.get("hole_zone_t_factor", 2.0) * t + h["bend"]["radius_mm"]):
            clear += 1                       # far from every bend: no bend strain at its edge
            continue
        add("hole", f"hole {h['no']} (Ø{h['d']:.1f})", {"R": h["bend"]["radius_mm"], "edge_dist": h["edge"], "hole_d": h["d"],
                                                       "bend_no": float(h["bend"]["i"] + 1)}, {"hole": h["no"] - 1})
    if clear:
        notes.append(f"{clear} hole(s) lie well clear of every bend zone: no bend strain at their edge.")
    for q in _lip_sizes(shape, t):
        if q["to"] is None:
            notes.append(f"{q['qty']} turned-up edge(s) could not be measured at their end: look at the stretch by hand.")
            continue
        add("lip", f"turned-up edge {q['from']:g} to {q['to']:g} mm ({q['qty']} pcs)", {"lip_from": q["from"], "lip_to": q["to"], "lip_h": q["h"]})
    feat = res["features"]
    depth = float(feat.get("draw_depth") or 0)
    if depth > 0:
        ratio = float(feat.get("blank_dia") or 0) / max(float(feat.get("draw_dia") or 0), 0.001)
        add("draw", "draw wall", {"draw_ratio": ratio, "draw_depth": depth})
        for r_ in _corners(shape, depth, t):
            add("corner", f"corner R{r_:g}", {"corner_r": r_, "draw_depth": depth})
    order = {RED: 0, AMBER: 1, GREEN: 2}
    rows.sort(key=lambda r: (order[r["status"]], -r["util_pct"]))
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in (RED, AMBER, GREEN)}
    worst = rows[0]["status"] if rows else GREEN
    return {"rows": rows, "counts": counts, "worst": worst, "material": res["material"], "t": t, "amber_pct": amber,
            "notes": notes, "is_example": any(r["is_example"] for r in rows),
            "method": "Analytical strain per feature from Mould & die database → Crack rules, Sheet materials and Sheet "
                      "formability; not a finite-element forming simulation."}


def colours(check: dict) -> dict:
    """{('bend', i) | ('hole', i): status} - the worst status per bend / hole, for the part picture."""
    out, order = {}, {RED: 0, AMBER: 1, GREEN: 2}
    for r in check["rows"]:
        for k in ("bend", "hole"):
            if r.get("at") and k in r["at"]:
                key = (k, r["at"][k])
                if key not in out or order[r["status"]] < order[out[key]]:
                    out[key] = r["status"]
    return out


__all__ = ["run", "seed", "colours", "material_env", "FEATURES", "Point"]
