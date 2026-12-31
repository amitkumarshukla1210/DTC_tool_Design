"""Forging die design (roadmap stage 71b): the die set of a forged part in 3D, built from the same numbers as its die cost.

    finisher    top and bottom die blocks; the impression is the forging (× hot shrinkage), split at the parting plane through
                the largest section; flash land (width = flash_width_ratio × flash thickness, flash t / 2 deep in each half) and
                gutter (gutter_w_ratio × land, gutter_d_ratio × flash t deep) around it; a web in every pierced hole; knock-out
                pin, dowels and clamp bolts; top and bottom die holders
    blocker     when the part needs one: same blocks, the impression spread in plan by blocker_spread_pct (volume kept), land only
    fuller      when the part is slender: blocks with a half-round fuller groove of the mean section along the part
    trim        trim die (opening = flash line + trim clearance), trim punch, pierce punch per pierced hole, die holder
    flat dies   open-die forging: flat top and bottom dies
    sizes       die block L × W × H of the forging die cost (Cost formulas die_l_mm, die_w_mm, die_h_mm: rounded up to
                die_block_step_mm) so the drawing and the cost are the same die; impression volume measured in 3D is shown
                beside the cost's impression_cm3
Every number comes from Master data (Parameters, Cost formulas, Design rules of part type 'forging'); new rows are EXAMPLE.
"""

from __future__ import annotations

import math

import cadquery as cq

from . import costing_setup, master_data, mould_db
from .tool_design import Comp, DesignError, Plate, Rules, _offset, _outline_at, _prism

PART_TYPE = "forging"
EXAMPLE = "EXAMPLE (stage 71b) - replace with your forge shop's value"

PARAMETERS = {  # forging die cost (Parameters, part type forging)
    "gutter_w_ratio": (2.0, "× land", "EXAMPLE: flash gutter width ÷ flash land width"),
    "gutter_d_ratio": (2.5, "× t", "EXAMPLE: flash gutter depth in each die half ÷ flash thickness"),
    "die_block_step_mm": (10, "mm", "EXAMPLE: die blocks are bought in sizes rounded up to this step"),
}
NEW_FORMULAS = [  # scope forging: name, label, formula, unit, result, description
    ("land_w_mm", "Flash land width", "has_flash * flash_width_ratio * flash_t_mm", "mm", 0, "Land around the impression (stage 71b)"),
    ("gutter_w_mm", "Flash gutter width", "has_flash * gutter_w_ratio * land_w_mm", "mm", 0, ""),
    ("gutter_d_mm", "Flash gutter depth (each half)", "has_flash * gutter_d_ratio * flash_t_mm", "mm", 0, ""),
    ("land_cm3", "Flash land sunk", "(perimeter_mm * land_w_mm + 3.1416 * land_w_mm ** 2) * flash_t_mm / 1000", "cm³", 0,
     "Ring around the flash line (offset area = P × w + π w²), flash t / 2 deep in each half"),
    ("gutter_cm3", "Flash gutter sunk",
     "((perimeter_mm + 2 * 3.1416 * land_w_mm) * gutter_w_mm + 3.1416 * gutter_w_mm ** 2) * 2 * gutter_d_mm / 1000", "cm³", 0,
     "Ring outside the land, gutter depth in both halves"),
    ("impression_cm3", "Impressions sunk (volume)", "impressions * forging_cm3 + land_cm3 + gutter_cm3", "cm³", 0,
     "Every impression of the die design (finisher, blocker, fuller) + land and gutter of the finisher"),
    ("impression_cm2", "Impressions sunk (surface)",
     "impressions * surface_cm2 + 2 * (perimeter_mm * (land_w_mm + gutter_w_mm) + 3.1416 * (land_w_mm + gutter_w_mm) ** 2) / 100",
     "cm²", 0, "Impression faces + land and gutter faces of both halves"),
]
CHANGED = {  # scope forging: name -> (stage 71a text, stage 71b text, label, description); changed only while still the 71a text
    "die_l_mm": ("part_l + 2 * die_wall_mm",
                 "die_block_step_mm * ceil((part_l + 2 * (land_w_mm + gutter_w_mm) + 2 * die_wall_mm) / die_block_step_mm)",
                 "Die block length", "Part + land + gutter + wall each side, rounded up to the block size step (= the die design)"),
    "die_w_mm": ("part_w + 2 * die_wall_mm",
                 "die_block_step_mm * ceil((part_w + 2 * (land_w_mm + gutter_w_mm) + 2 * die_wall_mm) / die_block_step_mm)",
                 "Die block width", "Part + land + gutter + wall each side, rounded up to the block size step (= the die design)"),
    "die_h_mm": ("part_h + 2 * die_backing_mm",
                 "2 * die_block_step_mm * ceil((deep_half_mm + die_backing_mm) / die_block_step_mm)",
                 "Die block height (both halves)", "Two equal halves: the deeper half from the parting plane + backing, rounded "
                                                   "up to the block size step (= the die design)"),
    "sinking_h": ("impressions * (forging_cm3 / die_mill_cm3_h + surface_cm2 / die_finish_cm2_h)",
                  "impression_cm3 / die_mill_cm3_h + impression_cm2 / die_finish_cm2_h",
                  "Sinking hours (CNC)", "Volume and surface sunk in the die design (impressions, land, gutter)"),
}
NEW_INPUTS = [  # scope forging: variable, label, source, category, item, money, unit
    ("deep_half_mm", "Deeper die half from the parting plane", "forging", "", "deep_half_mm", 0, "mm"),
    ("gutter_w_ratio", "Flash gutter width ÷ land width", "parameter", "", "gutter_w_ratio", 0, "× land"),
    ("gutter_d_ratio", "Flash gutter depth ÷ flash thickness", "parameter", "", "gutter_d_ratio", 0, "× t"),
    ("die_block_step_mm", "Die block size step", "parameter", "", "die_block_step_mm", 0, "mm"),
]
DIE_STEEL = "1.2714 (55NiCrMoV7) die block"
RULES = [  # Design rules, part type forging: parameter, value, text, unit, description
    ("hot_shrink_pct", 1.2, "", "%", "Die impression = forging × (1 + this): shrinkage from forging temperature (steel ~1.2, "
                                     "aluminium ~0.8; 0 for cold forming is set by the process: not heated)"),
    ("blocker_spread_pct", 4, "", "%", "Blocker impression: forging spread in plan by this (height lowered, volume kept)"),
    ("knockout_d_mm", 16, "", "mm", "Knock-out pin in the bottom die"),
    ("dowel_d_mm", 20, "", "mm", "Dowels locating a die block in its holder"),
    ("clamp_bolt_d_mm", 20, "", "mm", "Bolts clamping a die block to its holder"),
    ("screw_edge_mm", 30, "", "mm", "Bolt / dowel distance from the block edge"),
    ("holder_h_mm", 80, "", "mm", "Die holder (bolster plate) thickness"),
    ("holder_margin_mm", 60, "", "mm", "Die holder larger than the die block on every side"),
    ("trim_clear_mm", 0.5, "", "mm", "Trim die opening = flash line + this (each side)"),
    ("pierce_clear_mm", 0.3, "", "mm", "Pierce punch = hole − this (each side)"),
    ("trim_plate_mm", 50, "", "mm", "Trim die plate thickness"),
    ("trim_punch_mm", 90, "", "mm", "Trim punch height"),
    ("trim_wall_mm", 60, "", "mm", "Trim die plate wall around the opening"),
    ("die_material", 0, DIE_STEEL, "", "Impression dies (finisher, blocker, fuller): steel (Tool materials code)"),
    ("trim_material", 0, "D3 (1.2080)", "", "Trim die and punches: steel (Tool materials code)"),
    ("holder_material", 0, "EN19 (42CrMo4) plates", "", "Die holders: steel (Tool materials code)"),
    ("general_tolerance", 0, "ISO 2768-mK (dies); forging: EN 10243-1 grade E", "", "General tolerances"),
    ("finish_general", 0, "Ra 3.2", "", "Machined faces"),
    ("finish_working", 0, "Ra 0.8 polished", "", "Impression, land and gutter faces"),
    ("heat_treat_note", 0, "Harden and temper to the hardness in the BOM; nitride the impression after the try-out", "",
     "Heat treatment note"),
    ("fit_dowel", 0, "m6 / H7", "", "Dowel fit"),
    ("hole_clear_tol", 0, "general", "", "Through / counterbored holes: size tolerance"),
    ("plate_flatness", 0, "0.02", "mm", "Die block parting face flatness"),
    ("plate_parallelism", 0, "0.03", "mm", "Die block parallelism"),
    ("plate_thk_tol", 0, "±0.1", "mm", "Die block / holder thickness tolerance"),
    ("position_tol", 0, "±0.02", "mm", "Position of dowels and the impression"),
    ("stock_allowance_mm", 3, "", "mm", "Production data: stock allowance on every side of a made tool part"),
    ("stock_round_mm", 5, "", "mm", "Production data: stock sizes rounded up to this step"),
    ("production_cost_groups", None, "cutting, machining, polishing, treatment", "",
     "Production data: tool-cost groups shared over the made parts by stock weight (comma separated)"),
    ("rec_tonnage_margin_pct", 15, "", "%", "Recommended machine: tonnage above the forging force by this share"),
    ("rec_platen_margin_mm", 50, "", "mm", "Recommended machine: bolster larger than the die holder by this"),
    ("rec_height_margin_mm", 50, "", "mm", "Recommended machine: shut height range around the die height"),
    ("rec_stroke_factor", 2, "", "-", "Recommended machine: stroke = factor × part height + rec_stroke_extra_mm"),
    ("rec_stroke_extra_mm", 50, "", "mm", "Recommended machine: extra stroke for removing the part"),
    # fill check (stage 71b)
    ("fill_slices", 24, "", "slices", "Fill check: slices along the forging"),
    ("flow_reach_mm", 25, "", "mm", "Fill check: how far metal can flow along the part from a slice with surplus"),
    ("underfill_pct", 98, "", "%", "Fill check: a slice filled less than this is an under-fill risk"),
    ("lap_ratio", 1.6, "", "× section", "Fill check: preform section above this × forging section folds over (lap risk)"),
    ("billet_ld_ratio", 1.8, "", "L/D", "Sequence: billet length ÷ diameter"),
    ("bust_d_ratio", 0.85, "", "× D", "Sequence: bust (upset) diameter ÷ the circle of the forging's plan area"),
    # die self-check (R6 part 2)
    ("forge_undercut_min_mm2", 2, "", "mm²", "Self-check: faces that lock a die half (undercut) larger than this in total are a note"),
    ("forge_draft_min_deg", 3, "", "°", "Self-check: side walls of the impression need at least this draft (outside walls 3-5°, "
                                         "inside walls 5-7° are usual)"),
    ("forge_draft_area_pct", 2, "", "%", "Self-check: walls under the minimum draft are a note when more than this share of the "
                                          "impression surface"),
    ("forge_flash_t_min_mm", 0.8, "", "mm", "Self-check: flash thinner than this chills at once and needs too much force"),
    ("forge_gutter_fill_max_pct", 80, "", "%", "Self-check: the flash may fill at most this share of the gutter (both halves)"),
    ("forge_parting_section_pct", 95, "", "%", "Self-check: the section at the parting plane must be at least this share of the "
                                               "largest section of the forging"),
]
FEA_PARTS = "Finisher top die, Finisher bottom die"
FEA_VALUES = {  # forging dies differ from moulds: hot-work die steel at 38-44 HRC, forging tolerances of tenths of a mm
    "fea_allow_stress_mpa": (700.0, " (forging dies: 1.2714 at 38-44 HRC, yield ~1,100 MPa ÷ 1.6)"),
    "fea_max_deflection_mm": (0.2, " (forging dies: well inside the EN 10243-1 forging tolerance)"),
}


# ---------- master data ----------

def seed() -> dict:
    """Add the stage-71b master data that is missing (Parameters, Cost formulas, Formula inputs, Design rules); the four die
    formulas die_l_mm, die_w_mm, die_h_mm and sinking_h move to the die design only while they are still the stage-71a text.
    Idempotent."""
    out = {"parameters": 0, "formulas": 0, "changed": 0, "inputs": 0, "rules": 0}
    md = master_data.tables()
    sheets = {k: [dict(r) for r in v] for k, v in md.items()}
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in PARAMETERS.items():
        if (PART_TYPE, k) not in have:
            sheets["Parameters"].append({"part_type": PART_TYPE, "parameter": k, "value": v, "unit": u, "description": desc})
            out["parameters"] += 1
    if out["parameters"]:
        master_data.write(sheets)
    s = costing_setup.tables()
    have = {(r["scope"], r["name"]) for r in s["cost_formulas"]}
    for name, label, f, unit, res, desc in NEW_FORMULAS:
        if (PART_TYPE, name) not in have:
            s["cost_formulas"].append({"scope": PART_TYPE, "name": name, "label": label, "formula": f, "unit": unit,
                                       "is_result": bool(res), "description": desc})
            out["formulas"] += 1
    for r in s["cost_formulas"]:
        if r["scope"] == PART_TYPE and r["name"] in CHANGED and r["formula"] == CHANGED[r["name"]][0]:
            _old, new, label, desc = CHANGED[r["name"]]
            r |= {"formula": new, "label": label, "description": desc + " (stage 71b)"}
            out["changed"] += 1
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    for var, label, source, cat, item, money, unit in NEW_INPUTS:
        if (PART_TYPE, var) not in have:
            s["formula_inputs"].append({"scope": PART_TYPE, "variable": var, "label": label, "source": source, "category": cat,
                                        "item": item, "is_money": bool(money), "unit": unit})
            out["inputs"] += 1
    if out["formulas"] or out["changed"] or out["inputs"]:
        costing_setup.write(s)
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    rows = RULES + [(k, FEA_VALUES.get(k, (v,))[0], "", u, desc + (FEA_VALUES[k][1] if k in FEA_VALUES else ""))
                    for k, v, u, desc in _fea_num()] + [("fea_parts", None, FEA_PARTS, "",
                                                                             "FEA: tool parts checked (names as in the tool design, comma separated)")]
    for name, value, text, unit, desc in rows:
        if (PART_TYPE, name) not in have:
            d["design_rules"].append({"part_type": PART_TYPE, "parameter": name, "value": value, "text": text, "unit": unit,
                                      "description": desc, "is_example": True})
            out["rules"] += 1
    if out["rules"]:
        mould_db.write(d)
    return out


def _fea_num():
    from .fea import NUM
    return NUM


# ---------- geometry ----------

def _cut(solid, *tools):
    tools = [t for t in tools if t is not None]
    return solid.cut(*tools) if tools else solid


def _ring(outline, inner: float, outer: float, z0: float, h: float):
    """Prism of the ring between the outline grown by `inner` and by `outer` (mm), from z0, h high (h < 0: downwards)."""
    a = _prism(_offset(outline, outer), min(z0, z0 + h), abs(h)).val()
    if inner <= 0:
        return a.cut(_prism(outline, min(z0, z0 + h) - 0.01, abs(h) + 0.02).val())
    return a.cut(_prism(_offset(outline, inner), min(z0, z0 + h) - 0.01, abs(h) + 0.02).val())


def _holes_at(solid, z: float) -> list:
    """Inner loops (through holes) of the solid's section just above z."""
    from shapely.geometry import Polygon
    from .unfold import _wire_pts
    bb = solid.BoundingBox()
    slab = cq.Solid.makeBox(bb.xlen + 20, bb.ylen + 20, 0.2, cq.Vector(bb.xmin - 10, bb.ymin - 10, z + 0.5))
    out = []
    for f in solid.intersect(slab).Faces():
        if f.normalAt().z > 0.99:                    # the slab's upper face only (the lower one has the same loops)
            for w in f.innerWires():
                pts = [(p[0], p[1]) for p in _wire_pts(w)]
                if len(pts) >= 3 and Polygon(pts).area > 1.0:
                    out.append([list(c) for c in Polygon(pts).buffer(0).exterior.coords])
    return out


def forging_solid(shape, axis: str, parting_mm: float, forging_cm3: float, shrink_pct: float):
    """The forging in die position: stroke along Z, parting plane at z = 0, centred in plan; a machined-part model is scaled
    to the forging volume (machining stock and draft of the RM), then × (1 + hot shrinkage)."""
    from .mould_design import _orient
    s = _orient(shape, axis)
    bb = s.BoundingBox()
    s = s.translate(cq.Vector(-bb.center.x, -bb.center.y, -(bb.zmin + parting_mm)))
    vol = s.Volume() / 1000
    k = (forging_cm3 / vol) ** (1 / 3) if vol > 0 and forging_cm3 > 0 else 1.0
    return s.scale(k * (1 + shrink_pct / 100)), k


# ---------- the design ----------

class _Ctx:
    def __init__(self, d: dict, tr: dict):
        self.rules = Rules(PART_TYPE)
        self.d, self.tr = d, tr
        self.n = tr["named"]
        self.nodes = tr["nodes"]
        self.inputs = {x["variable"]: x["node"] for x in tr.get("inputs") or []}

    def v(self, name, default=0.0):
        if name in self.n:
            return float(self.n[name])
        node = self.nodes.get(self.inputs.get(name, "")) or self.nodes.get(f"in:{name}") or self.nodes.get(f"calc:{name}")
        return float(node["value"]) if node else default


def _grade(rules: Rules, key: str) -> tuple[str, str]:
    g = rules.text(key) or DIE_STEEL
    return g, rules.hardness(g)


def _die_pair(cx: _Ctx, title: str, key: str, impression, outline, land: float, gutter_w: float, gutter_d: float, flash_t: float,
              holes: list, web: float, extra_notes: list) -> dict:
    """Top and bottom die blocks of one impression with their holders, bolts, dowels and knock-out."""
    R = cx.rules
    L, W, H2 = cx.v("die_l_mm"), cx.v("die_w_mm"), cx.v("die_h_mm") / 2
    if min(L, W, H2) <= 0:
        raise DesignError("The forging die cost has no die block size (die_l_mm, die_w_mm, die_h_mm): calculate the forging & die first.")
    bb = impression.BoundingBox() if impression is not None else None
    if bb is not None and (bb.xlen > L or bb.ylen > W or max(bb.zmax, -bb.zmin) >= H2):
        raise DesignError(f"{title}: the impression ({bb.xlen:.0f} × {bb.ylen:.0f} mm, {max(bb.zmax, -bb.zmin):.0f} mm deep) does not fit the "
                          f"die block {L:.0f} × {W:.0f} × {H2:.0f} mm of the die cost.")
    grade, hard = _grade(R, "die_material")
    hgrade, hhard = _grade(R, "holder_material")
    bd, dd, ko, edge = R("clamp_bolt_d_mm"), R("dowel_d_mm"), R("knockout_d_mm"), R("screw_edge_mm")
    hh, hm = R("holder_h_mm"), R("holder_margin_mm")
    big = 10 * max(L, W, H2)
    kx, ky = _ko_point(outline, holes, ko) if impression is not None else (0.0, 0.0)
    comps = []
    sunk = 0.0
    for side in ("top", "bottom"):
        up = side == "top"
        pl = Plate(L, W, H2)
        z_face = 0.0 if up else H2                     # parting face in the block's own frame
        for x, y in ((edge, edge), (L - edge, edge), (edge, W - edge), (L - edge, W - edge)):
            pl.hole(x, y, bd * 0.85, "tap", f"M{bd:g} clamp bolt, tapped {1.5 * bd:g} deep", depth=1.5 * bd, from_top=up)
        for x, y in ((L / 2, edge), (L / 2, W - edge)):
            pl.hole(x, y, dd, "fit", f"Ø{dd:g} {R.text('fit_dowel') or 'H7'} dowel", depth=1.5 * dd, from_top=up)
        if not up:
            pl.hole(L / 2 + kx, W / 2 + ky, ko + 1, "thru", f"Ø{ko + 1:g} knock-out pin bore")
        if impression is not None:
            half = cq.Solid.makeBox(big, big, big, cq.Vector(-big / 2, -big / 2, 0 if up else -big))
            part = impression.intersect(half)
            # into the block frame: parting plane at z_face, top block upside down (its parting face is its bottom)
            pb = part.translate(cq.Vector(L / 2, W / 2, z_face))
            sgn = 1 if up else -1
            tools = [pb]
            if land > 0:
                tools.append(_ring(_move(outline, L / 2, W / 2), 0, land, z_face, sgn * flash_t / 2))
            if gutter_w > 0:
                tools.append(_ring(_move(outline, L / 2, W / 2), land, land + gutter_w, z_face, sgn * gutter_d))
            for h in holes:                            # web left in a pierced hole: recess web / 2 in each half
                tools.append(_prism(_move(h, L / 2, W / 2), min(z_face, z_face + sgn * web / 2), web / 2).val())
            sunk += cq.Compound.makeCompound(tools).fuse().Volume() / 1000 if len(tools) > 1 else pb.Volume() / 1000
            for t in tools:
                pl._cut(t)
        z0 = 0.0 if up else -H2
        comps.append(pl.comp(f"{title} {side} die", [(-L / 2, -W / 2, z0)], material=grade, hardness=hard, color="hard",
                             drawing="solid", notes=[f"Impression, land and gutter: {R.text('finish_working') or 'polished'}",
                                                     f"Parting face flatness {R.text('plate_flatness') or '0.02'} mm"]))
        hp = Plate(L + 2 * hm, W + 2 * hm, hh)
        for x, y in ((edge, edge), (L - edge, edge), (edge, W - edge), (L - edge, W - edge)):
            hp.hole(x + hm, y + hm, bd + 2, "thru", f"Ø{bd + 2:g} clamp bolt, counterbored", cb_d=1.6 * bd, cb_h=bd + 2, from_top=up)
        for x, y in ((L / 2, edge), (L / 2, W - edge)):
            hp.hole(x + hm, y + hm, dd, "fit", f"Ø{dd:g} dowel", depth=hh / 2, from_top=not up)
        if not up:
            hp.hole(L / 2 + hm + kx, W / 2 + hm + ky, ko + 2, "thru", f"Ø{ko + 2:g} knock-out bore")
        comps.append(hp.comp(f"{'Top' if up else 'Bottom'} die holder ({title.lower()})", [(-L / 2 - hm, -W / 2 - hm, H2 if up else -H2 - hh)],
                             material=hgrade, hardness=hhard, color="shoe",
                             notes=[f"Thickness {R.text('plate_thk_tol') or '±0.1'} mm", "Clamped to the press ram / bolster"]))
    comps.append(Comp(f"Clamp bolt M{bd:g}", cq.Solid.makeCylinder(bd / 2, hh + 1.5 * bd), [], kind="std",
                      std=f"Socket head cap screw M{bd:g} × {hh + 1.5 * bd:.0f} (ISO 4762, 12.9)", size=(bd, bd, hh + 1.5 * bd), color="screw",
                      drawing="none"))
    comps[-1].locs = [(x - L / 2, y - W / 2, z) for x, y in ((edge, edge), (L - edge, edge), (edge, W - edge), (L - edge, W - edge))
                      for z in (H2 + hh - (hh + 1.5 * bd), -H2 - hh)]
    comps.append(Comp(f"Dowel Ø{dd:g}", cq.Solid.makeCylinder(dd / 2, 2 * dd), [(L / 2 - L / 2, y - W / 2, z) for y in (edge, W - edge)
                                                                              for z in (H2 - dd, -H2 - dd)],
                      kind="std", std=f"Dowel pin Ø{dd:g} × {2 * dd:.0f} m6 (ISO 8734)", size=(dd, dd, 2 * dd), color="std", drawing="none"))
    comps.append(Comp(f"Knock-out pin Ø{ko:g}", cq.Solid.makeCylinder(ko / 2, H2 + hh), [(kx, ky, -H2 - hh)],
                      kind="std", std=f"Ejector pin Ø{ko:g} × {H2 + hh:.0f} (nitrided)", size=(ko, ko, H2 + hh), color="std", drawing="none"))
    if impression is not None:
        ib = impression.BoundingBox()
        comps.append(Comp("Forging (reference)", impression, [(0.0, 0.0, 0.0)], kind="ref", size=(ib.xlen, ib.ylen, ib.zlen),
                          color="ref", drawing="none"))
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    notes = [f"Die blocks {L:.0f} × {W:.0f} × {H2:.0f} mm each half (= the forging die cost: die_l_mm, die_w_mm, die_h_mm ÷ 2), "
             f"{grade} {hard}."] + extra_notes
    return {"name": title, "key": key, "components": order, "notes": notes, "shut_height": round(2 * (H2 + hh), 1),
            "die_set": f"Die holders {L + 2 * hm:.0f} × {W + 2 * hm:.0f} × {hh:g} mm", "rules_are_examples": R.is_example,
            "part_type": PART_TYPE, "sunk_cm3": round(sunk, 2), "block_mm": [L, W, H2]}


def _ko_point(outline, holes: list, ko: float) -> tuple[float, float]:
    """Knock-out pin position: inside the forging outline, clear of every pierced hole (centre first, then outwards)."""
    from shapely.geometry import Point, Polygon
    body = Polygon(outline).buffer(-ko)
    hs = [Polygon(h).buffer(ko) for h in holes]
    x0, y0, x1, y1 = Polygon(outline).bounds
    r = max(x1 - x0, y1 - y0) / 2
    for k in range(0, 9):
        for a in range(0, 360, 30):
            x, y = (k / 8) * r * math.cos(math.radians(a)), (k / 8) * r * math.sin(math.radians(a))
            pt = Point(x, y)
            if body.contains(pt) and not any(h.contains(pt) for h in hs):
                return round(x, 2), round(y, 2)
            if k == 0:
                break
    return 0.0, 0.0


def _move(pts, dx, dy):
    return [[x + dx, y + dy] for x, y in pts]


def designs(d: dict, rev: dict, shape, tr: dict) -> list[tuple[int, dict]]:
    """Every die of the forged part, designed in 3D: [(stage no, design)]."""
    from . import forging
    cx = _Ctx(d, tr)
    R = cx.rules
    proc = forging.process_row(d["process"])
    f = forging.features_of(rev, proc)
    p = forging.params()
    heated = bool(proc["heated"])
    flash = bool(proc["flash"])
    from . import shrinkage
    shr = shrinkage.need("forging", d) if heated else None        # cold forming: no shrinkage from heat
    shrink = shr["pct"] if shr else 0.0
    impression, k = forging_solid(shape, f["axis"], f["parting_mm"], cx.v("forging_cm3"), shrink)
    flash_t = cx.v("flash_t_mm")
    land, gw, gd = cx.v("land_w_mm"), cx.v("gutter_w_mm"), cx.v("gutter_d_mm")
    outline = _outline_at(impression, -0.6)
    if not outline:
        raise DesignError("The forging has no section at the parting plane.")
    holes = _holes_at(impression, -0.6) if proc["pierce_station"] else []
    web = max(float(p.get("web_min_mm") or 0), float(p.get("web_t_ratio") or 0) * flash_t) if holes else 0.0
    model = "machined part scaled to the forging volume (× {:.3f})".format(k) if abs(k - 1) > 1e-3 else "the forging"
    base_notes = [f"Impression = {model} × {1 + shrink / 100:g} (hot shrinkage {shr['label'] if shr else '0 %, not heated'}); parting plane through the "
                  f"largest section, {f['parting_mm']:g} mm from the lower end."]
    out, n = [], 0
    if int(round(cx.v("impressions"))) <= 0:          # open-die forging: flat dies
        n += 1
        out.append((n, _die_pair(cx, "Flat", "flat", None, outline, 0, 0, 0, 0, [], 0,
                                 ["Open-die forging: flat dies; the part is shaped by manipulating it between them."])))
        return out
    fin_notes = base_notes + ([f"Flash land {land:.1f} mm wide × {flash_t / 2:.2f} mm deep in each half (flash {flash_t:.2f} mm); "
                               f"gutter {gw:.1f} mm wide × {gd:.1f} mm deep."] if flash else ["Closed die without flash (cold / warm forming)."])
    if holes:
        fin_notes.append(f"{len(holes)} pierced hole(s): web {web:.1f} mm left in the die, pierced in the trim die.")
    n += 1
    fin = _die_pair(cx, "Finisher", "finisher", impression, outline, land if flash else 0, gw if flash else 0, gd if flash else 0, flash_t,
                    holes, web, fin_notes)
    fin["notes"].append(f"Sunk in 3D: {fin['sunk_cm3']:,.0f} cm³ incl. hot shrinkage (die cost: impression_cm3 "
                        f"{cx.v('impression_cm3'):,.0f} cm³ for all {int(round(cx.v('impressions')))} impression(s)).")
    fin["self_check"] = self_check(cx, impression, outline, flash, flash_t, abs(k - 1) > 1e-3)
    out.append((n, fin))
    if cx.v("needs_blocker") >= 1:
        sp = R("blocker_spread_pct") / 100
        blk = impression.scale(1.0)
        blk = blk.transformGeometry(cq.Matrix([[1 + sp, 0, 0, 0], [0, 1 + sp, 0, 0], [0, 0, 1 / (1 + sp) ** 2, 0]]))
        bo = _outline_at(blk, -0.6) or outline
        n += 1
        out.append((n, _die_pair(cx, "Blocker", "blocker", blk, bo, land if flash else 0, 0, 0, flash_t, [], 0,
                                 base_notes + [f"Blocker: the forging spread {sp * 100:g} % in plan and lowered (volume kept), "
                                               "land only; it pre-shapes the metal so the finisher fills."])))
    if cx.v("needs_fuller") >= 1:
        bb = impression.BoundingBox()
        length = max(bb.xlen, bb.ylen)
        dia = math.sqrt(4 * cx.v("forging_cm3") * 1000 / math.pi / max(length, 1))
        along_x = bb.xlen >= bb.ylen
        groove = cq.Solid.makeCylinder(dia / 2, length, cq.Vector(-length / 2 if along_x else 0, 0 if along_x else -length / 2, 0),
                                       cq.Vector(1, 0, 0) if along_x else cq.Vector(0, 1, 0))
        n += 1
        out.append((n, _die_pair(cx, "Fuller", "fuller", groove, outline, 0, 0, 0, 0, [], 0,
                                 [f"Fuller: half-round groove Ø{dia:.1f} mm (the mean section of the forging) along {length:.0f} mm, "
                                  "to gather metal for the slender part."])))
    if flash or holes:
        n += 1
        out.append((n, _trim_design(cx, outline, holes, impression)))
    for _, die in out:
        die["shrinkage"] = shr
    return out


def _at(box) -> str:
    return "x {:.0f} to {:.0f}, y {:.0f} to {:.0f}, z {:.0f} to {:.0f} mm".format(box[0], box[3], box[1], box[4], box[2], box[5])


def self_check(cx: _Ctx, impression, outline: list, flash: bool, flash_t: float, machined: bool) -> dict:
    """Die self-check (R6 part 2) of the finisher impression (parting plane at z = 0, the top die lifts along +Z):
        undercut   a face above the parting plane facing down (or below it facing up) has die steel under (over) it that
                   cannot come off the forging: the die half is locked
        draft      side walls with less than forge_draft_min_deg draft stick in the die
        flash      the flash is thick enough and the gutter holds it
        parting    the parting plane is at the largest section (else the die halves lock on the part)
    Facts only; every limit is a Design rule (part type forging). Each problem is one text, said as a
    'Designer review needed' note by the design self-check, which blocks the release until a designer clears it."""
    from shapely.geometry import Polygon
    R = cx.rules
    issues, facts = [], {}
    lock = {"top": [0.0, None], "bottom": [0.0, None]}
    total = low = walls = 0.0
    sin_d = math.sin(math.radians(R("forge_draft_min_deg")))
    for f in impression.Faces():
        vs, tris = f.tessellate(0.2, 0.3)
        for a, b, c in tris:
            p0, p1, p2 = vs[a], vs[b], vs[c]
            nrm = (p1 - p0).cross(p2 - p0)
            area = nrm.Length / 2
            if area < 1e-6:
                continue
            cen = (p0 + p1 + p2) * (1 / 3)
            nrm = f.normalAt(cen)                         # the surface's own outward normal (long thin triangles tilt)
            total += area
            if abs(cen.z) < 0.05 and abs(nrm.z) > 0.9:
                continue                                  # on the parting plane
            if abs(nrm.z) < 0.7:
                walls += area
                if abs(nrm.z) < sin_d:
                    low += area
            half = "top" if cen.z > 0.05 and nrm.z < -0.02 else "bottom" if cen.z < -0.05 and nrm.z > 0.02 else None
            if half:
                lk = lock[half]
                lk[0] += area
                bx = [min(p.x for p in (p0, p1, p2)), min(p.y for p in (p0, p1, p2)), min(p.z for p in (p0, p1, p2)),
                      max(p.x for p in (p0, p1, p2)), max(p.y for p in (p0, p1, p2)), max(p.z for p in (p0, p1, p2))]
                lk[1] = bx if lk[1] is None else [min(lk[1][i], bx[i]) for i in range(3)] + [max(lk[1][i], bx[i]) for i in range(3, 6)]
    for half, (area, box) in lock.items():
        facts[f"undercut_{half}_mm2"] = round(area, 1)
        if area > R("forge_undercut_min_mm2"):
            issues.append(f"Forging die: undercut, {area:,.0f} mm² of the forging lock the {half} die (it cannot lift off the part) at "
                          f"{_at(box)} from the impression centre: change the part or the parting line, or forge it in a split die.")
    facts |= {"surface_mm2": round(total, 1), "wall_mm2": round(walls, 1), "low_draft_mm2": round(low, 1)}
    pct = 100 * low / total if total else 0.0
    if pct > R("forge_draft_area_pct"):
        why = " (the 3D model is the machined part: its walls are straight)" if machined else ""
        issues.append(f"Forging die: draft, {low:,.0f} mm² of side walls ({pct:.0f} % of the impression) have less than "
                      f"{R('forge_draft_min_deg'):g}° draft{why}: add draft to the impression walls (Design rules forge_draft_min_deg).")
    if flash:
        fg = (cx.nodes.get("rm:calc:flash_g") or {}).get("value")
        rho = (cx.nodes.get("rm:density") or {}).get("value")
        gut = cx.v("gutter_cm3")
        facts["flash_t_mm"] = round(flash_t, 2)
        if flash_t < R("forge_flash_t_min_mm"):
            issues.append(f"Forging die: flash {flash_t:.2f} mm thick is under {R('forge_flash_t_min_mm'):g} mm: it chills at once and "
                          "needs too much force; check flash_t_factor or the press.")
        if fg and rho:
            fcm3 = float(fg) / float(rho)
            out = max(fcm3 - cx.v("land_cm3"), 0.0)       # the flash beyond the land runs into the gutter
            facts |= {"flash_cm3": round(fcm3, 2), "flash_in_gutter_cm3": round(out, 2), "gutter_cm3": round(gut, 2)}
            if out > gut * R("forge_gutter_fill_max_pct") / 100:
                issues.append(f"Forging die: the flash beyond the land ({out:,.1f} cm³) fills more than "
                              f"{R('forge_gutter_fill_max_pct'):g} % of the gutter ({gut:,.1f} cm³): the dies will not close; make the "
                              "gutter larger (gutter_w_ratio, gutter_d_ratio) or check flash_overfill_pct.")
    bb = impression.BoundingBox()
    best, best_z = 0.0, 0.0
    for i in range(24):
        z = bb.zmin + bb.zlen * (i + 0.5) / 24
        o = _outline_at(impression, z)
        a = Polygon(o).area if o else 0.0
        if a > best:
            best, best_z = a, z
    at_pl = Polygon(outline).area if outline else 0.0
    facts |= {"parting_section_mm2": round(at_pl, 1), "largest_section_mm2": round(best, 1)}
    if best > 0 and at_pl < best * R("forge_parting_section_pct") / 100:
        issues.append(f"Forging die: the parting plane cuts a section of {at_pl:,.0f} mm², but the largest section is {best:,.0f} mm² "
                      f"at {best_z:+.0f} mm: move the parting plane to the largest section.")
    return {"issues": issues, "facts": facts}


def _pocket(c, pts, z0: float, z1: float, label: str) -> None:
    """A pocket in a plate from height z0 to z1 (die coordinates), with its line on the drawing."""
    q = c.locs[0]
    own = [(x - q[0], y - q[1]) for x, y in pts]
    c.shape, c.plate = c.shape.cut(_prism(own, z0 - q[2], z1 - z0).val()), None
    c.openings = list(c.openings or []) + [{"pts": [list(p) for p in own], "label": f"{label}, {z0 - q[2]:.0f} to {z1 - q[2]:.0f} mm above the bottom face", "tol": "general"}]


def _trim_design(cx: _Ctx, outline: list, holes: list, impression) -> dict:
    """Trim die with the flash-line opening, trim punch, a pierce punch per pierced hole, die holder."""
    from shapely.geometry import Polygon
    R = cx.rules
    grade, hard = _grade(R, "trim_material")
    hgrade, hhard = _grade(R, "holder_material")
    tc, pc = R("trim_clear_mm"), R("pierce_clear_mm")
    tp, th, tw = R("trim_plate_mm"), R("trim_punch_mm"), R("trim_wall_mm")
    hh, hm, bd, edge = R("holder_h_mm"), R("holder_margin_mm"), R("clamp_bolt_d_mm"), R("screw_edge_mm")
    op = _offset(outline, tc)
    P = Polygon(op)
    x0, y0, x1, y1 = P.bounds
    step = cx.v("die_block_step_mm", 10) or 10
    L = step * math.ceil((x1 - x0 + 2 * tw) / step)
    W = step * math.ceil((y1 - y0 + 2 * tw) / step)
    comps = []
    die = Plate(L, W, tp)
    die.opening(_move(op, L / 2, W / 2), "Trim opening = flash line + trim clearance", f"+{tc:g} each side")
    for x, y in ((edge, edge), (L - edge, edge), (edge, W - edge), (L - edge, W - edge)):
        die.hole(x, y, bd + 2, "thru", f"Ø{bd + 2:g} clamp bolt, counterbored", cb_d=1.6 * bd, cb_h=bd + 2)
    comps.append(die.comp("Trim die", [(-L / 2, -W / 2, 0.0)], material=grade, hardness=hard, color="hard",
                          notes=[f"Cutting edge sharp, {R.text('finish_working') or 'polished'}"]))
    top = impression.BoundingBox().zmax
    punch = _prism(outline, 0, th).val()
    for h in holes:
        punch = punch.cut(_prism(_offset(h, 1.0), -0.01, th + 0.02).val())
    pb = punch.BoundingBox()
    comps.append(Comp("Trim punch", punch.translate(cq.Vector(-pb.xmin, -pb.ymin, 0)), [(pb.xmin, pb.ymin, tp + top + 1)], material=grade,
                      hardness=hard, color="hard", size=(pb.xlen, pb.ylen, pb.zlen), drawing="solid",
                      notes=["Pushes the forging through the trim die; follows the forging's top face where it sits"]))
    for i, h in enumerate(holes, start=1):
        hp = _offset(h, -pc)
        s = _prism(hp, 0, th + 20).val()
        sb = s.BoundingBox()
        comps.append(Comp(f"Pierce punch {i}" if len(holes) > 1 else "Pierce punch", s.translate(cq.Vector(-sb.xmin, -sb.ymin, 0)),
                          [(sb.xmin, sb.ymin, tp + top + 1)], material=grade, hardness=hard, color="hard", size=(sb.xlen, sb.ylen, sb.zlen),
                          drawing="solid", notes=[f"Hole − {pc:g} mm each side; the web falls through the trim die"]))
    hp_ = Plate(L + 2 * hm, W + 2 * hm, hh)
    hp_.opening(_move(_offset(outline, tc + 5), L / 2 + hm, W / 2 + hm), "Clearance for the forging falling through", "+5")
    for x, y in ((edge, edge), (L - edge, edge), (edge, W - edge), (L - edge, W - edge)):
        hp_.hole(x + hm, y + hm, 0.85 * bd, "tap", f"M{bd:g} tapped for the trim die", depth=hh / 2 + 2)
    comps.append(hp_.comp("Trim die holder", [(-L / 2 - hm, -W / 2 - hm, -hh)], material=hgrade, hardness=hhard, color="shoe",
                          notes=["Bolted to the trim press bolster"]))
    # the upper half (audit of 25 Dec 2026: the punches hung in the air, nothing to clamp to the ram)
    z_up = tp + top + 1 + th
    upper = Plate(L + 2 * hm, W + 2 * hm, hh).comp("Trim punch holder", [(-L / 2 - hm, -W / 2 - hm, z_up)], material=hgrade, hardness=hhard, color="shoe",
                                                   notes=["Bolted to the trim press ram; the punches are screwed to it"])
    for h in holes:
        _pocket(upper, _offset(h, -pc), z_up, z_up + 20, "Seat of a pierce punch")
    comps.append(upper)
    if holes:                                                       # the pierced forging sits tight on the punches: it is held back under the die
        ox0, oy0, ox1, oy1 = Polygon(outline).bounds
        ring = Polygon(outline).exterior.coords
        for i, (ax, s_) in enumerate(((0, 1), (0, -1), (1, 1), (1, -1)), start=1):
            far = (ox1 if s_ > 0 else ox0) if ax == 0 else (oy1 if s_ > 0 else oy0)
            at = [q[1 - ax] for q in ring if abs(q[ax] - far) < 0.5]
            mid, a, b = (min(at) + max(at)) / 2, far - 3 * s_, far + 40 * s_
            box = lambda a_, b_, half: [(min(a_, b_), mid - half), (max(a_, b_), mid - half), (max(a_, b_), mid + half), (min(a_, b_), mid + half)] if ax == 0 else [
                (mid - half, min(a_, b_)), (mid + half, min(a_, b_)), (mid + half, max(a_, b_)), (mid - half, max(a_, b_))]
            low = next(c for c in comps if c.name == "Trim die holder")
            _pocket(low, box(far, b + 12 * s_, 12.1), -20.0, 0.0, "Pocket of a stripper latch")
            pts = box(a, b, 12)
            lx, ly = min(q[0] for q in pts), min(q[1] for q in pts)
            comps.append(Comp(f"Stripper latch {i} (spring)", _prism([(x - lx, y - ly) for x, y in pts], 0, 17.5).val(), [(lx, ly, -18.5)], material=grade, hardness=hard,
                              color="hard", size=(max(q[0] for q in pts) - lx, max(q[1] for q in pts) - ly, 17.5), drawing="solid",
                              notes=["Nose 45° on top: the forging pushes it back on the way down, the spring (12 mm stroke) brings it over the forging, "
                                     "so the forging comes off the pierce punches when the ram goes up"]))
    comps.append(Comp(f"Clamp bolt M{bd:g}", cq.Solid.makeCylinder(bd / 2, tp + hh / 2), [
        (x - L / 2, y - W / 2, -hh / 2) for x, y in ((edge, edge), (L - edge, edge), (edge, W - edge), (L - edge, W - edge))],
        kind="std", std=f"Socket head cap screw M{bd:g} × {tp + hh / 2:.0f} (ISO 4762, 12.9)", size=(bd, bd, tp + hh / 2), color="screw",
        drawing="none"))
    from . import die_fixing
    loose = [c.name for c in comps if c.name.startswith(("Trim punch", "Pierce punch")) and c is not upper
             and die_fixing._screws(comps, upper, c, bd if c.name == "Trim punch" else 0.6 * bd, False, 4 if c.name == "Trim punch" else 1) < 1]
    ib = impression.BoundingBox()
    comps.append(Comp("Forging (reference)", impression, [(0.0, 0.0, tp)], kind="ref",
                      size=(ib.xlen, ib.ylen, ib.zlen), color="ref", drawing="none"))
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    notes = [f"Trim die {L:.0f} × {W:.0f} × {tp:g} mm, opening = flash line + {tc:g} mm."
             + (f" {len(holes)} pierce punch(es), hole − {pc:g} mm; spring latches under the die strip the forging off them." if holes else "")]
    if loose:
        notes.append("Designer review needed: no room for the usual screws, choose another holding (head in a retainer plate): " + ", ".join(loose) + ".")
    return {"name": "Trim & pierce die" if holes else "Trim die", "key": "trim", "components": order, "notes": notes,
            "shut_height": round(tp + hh + th + hh, 1), "die_set": f"Trim die holder {L + 2 * hm:.0f} × {W + 2 * hm:.0f} × {hh:g} mm",
            "rules_are_examples": R.is_example, "part_type": PART_TYPE}


def cost_lines(tr: dict, keys: list[str]) -> dict:
    """{die key: (lines, value)}: the forging die set of the cost (die_set_cost) split over the designed dies, for the production
    data. Impression dies share the die steel, sinking, heat treatment and design equally; the trim die takes trim_die_cost;
    die_margin_pct is the rest of each die's value."""
    n = tr["named"]
    ins = float(n.get("ins_cost", 0))
    margin = float(n.get("die_set_cost", 0)) / max(float(n.get("impression_cost", 0)) + float(n.get("trim_die_cost", 0)) + ins, 1e-9)
    pieces = {k: v.get("ins_round", 0) + v.get("ins_shape", 0) for k, v in ((((tr.get("key") or {}).get("inputs") or {}).get("inserts") or {}).get("dies") or {}).items() if k in keys}
    imp = [k for k in keys if k != "trim"]
    out = {}
    for k in imp:
        share = 1 / len(imp)
        lines = [{"element": "Die block steel", "category": "made", "is_base": True, "total": n.get("die_material_cost", 0) * share},
                 {"element": "Die sinking (CNC + EDM)", "category": "process", "cost_group": "machining",
                  "total": n.get("die_machining_cost", 0) * share},
                 {"element": "Die heat treatment", "category": "process", "cost_group": "treatment", "total": n.get("die_ht_cost", 0) * share},
                 {"element": "Die design", "category": "process", "cost_group": "design", "total": n.get("die_design_cost", 0) * share}]
        if ins and pieces.get(k):
            lines.append({"element": "Separate inserts", "category": "process", "cost_group": "machining", "total": ins * pieces[k] / sum(pieces.values())})
        out[k] = (lines, sum(x["total"] for x in lines) * margin)
    if "trim" in keys:
        lines = [{"element": "Trim and pierce dies", "category": "made", "is_base": True, "total": n.get("trim_die_cost", 0)}]
        out["trim"] = (lines, lines[0]["total"] * margin)
    return out


def context(part_id: int) -> dict:
    """Everything the forging drawing, the sequence drawing and the fill check need: the part, its revision, the forging cost
    trace and RM trace, the forging in die position at room temperature (no hot shrinkage), its flash line and holes."""
    from . import forging, register
    d, rev, shape = register._revision_shape(part_id)
    if (register_setup_part_type(d)) != PART_TYPE:
        raise DesignError("This part is not forged (its process is not one of the Forging processes).")
    tr = register.tool_trace(part_id)
    rm = register.rm_trace(part_id)
    cx = _Ctx(d, tr)
    proc = forging.process_row(d["process"])
    f = forging.features_of(rev, proc)
    solid, k = forging_solid(shape, f["axis"], f["parting_mm"], cx.v("forging_cm3"), 0.0)
    outline = _outline_at(solid, -0.6)
    holes = _holes_at(solid, -0.6) if proc["pierce_station"] else []
    return {"d": d, "rev": rev, "tr": tr, "rm": rm, "cx": cx, "proc": proc, "f": f, "solid": solid, "scale": k, "outline": outline,
            "holes": holes, "rules": cx.rules}


def register_setup_part_type(d: dict) -> str:
    from . import register_setup
    return (register_setup.processes().get(d["process"]) or {}).get("part_type") or ""
