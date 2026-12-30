"""Fix mould design from Simulation 2 (roadmap stage 80, round R5).

Owner's decisions (19 Dec 2026):
  1. The defects of the flow simulation on the mould design - gas porosity / blow hole, shrinkage porosity, cold shut, air
     trap, sink mark / void - are a Fail of Simulation 2 like the hard limits (they stop the Tool BOM and cost until they are
     fixed or accepted with Go with risk); 'Fix mould design' offers a fix for the hard limits and for these defects.
  2. Five kinds of fix, each drawn in the mould design, in the tool BOM and the tool cost:
       vent          a vent plug at an air trap (plastic, EPS steam vent), or a parting-line vent slot where nothing is above
                     or below the trap; also at a weak weld line of a plastic part
       overflow      die casting: an overflow with its vent on the parting line at the part edge nearest the gas porosity or
                     the cold shut (the last, cold and gassy metal goes into it)
       vacuum        die casting: one vacuum valve (chill block) when the gas porosity is larger than fix_vacuum_min_cm2
       cooler        a bubbler (plastic) / jet cooler (die casting) under a sink mark / shrinkage porosity
       squeeze       die casting: a squeeze pin into a shrinkage porosity no larger than fix_squeeze_max_cm2
       gate          an added edge gate (with its runner round the part) at the part edge nearest a short shot / misrun
                     or, plastic, the last-filled area when the injection pressure is too high
  3. Simulation 2 models each fix (flow_sim.run, fixes): the added gate fills the part, the overflow takes the last metal
     at its mouth, a vent / vacuum lets the air out within its reach, a cooler makes the steel colder (cooling time worked
     out again), a squeeze pin feeds the hot spot under it. The reaches are Flow rules (fix_*, EXAMPLE).
  4. One draft with ticks; one approval by any logged-in user (name and date kept) = tool design Rev n+1; Simulation 2 and
     the later steps run again by themselves; a defect still there is shown (stop and show), nothing is fixed again.
  6. EPS walls too thin for the beads: no mould fix - the part designer changes the wall, or Go with risk.
  7. The sizes are Mould & die database → Design rules (EXAMPLE) and BOM elements (EXAMPLE prices).
  8. (19 Dec 2026, flow check sample diecast_low: 4 squeeze pin bores took the core insert from 403 to 585 MPa, 470 allowed)
     "Check FEA in draft": a ticked squeeze pin needs the FEA of the core insert with its bores before the approval; when it
     fails, the draft shows it and offers a jet cooler at that place instead. The user still ticks and approves.

Round R6, part 1 (owner's decisions 20 Dec 2026):
  1. Foundry and blow moulds get a Simulation 2 on their design (foundry: poured through the designed ingate, fed by the
     designed riser; blow: the blow mould with its fixes); a problem blocks the Tool BOM and cost like the other moulds.
  2. Foundry fixes: riser (a bigger riser where a designed one is, else an extra riser, sized by the modulus method, on a
     shrinkage porosity above the parting plane), chill (a shrinkage porosity below the parting plane, where no riser
     reaches), added ingate (cold shut / misrun), vent (gas porosity).
  3. Blow fixes: a larger preform (thin wall / over-stretch: diameter and length × fix_preform_factor), mould vent (air
     trapped at a corner), base cooling (a slow, thick area at the base end); sharp corners: a part change ('Fix part 3D').
  4. Sink marks / porosity left after a mould fix: the draft only shows the 'Fix part 3D' button (no draft of its own).
  5. Insert moulding: the insert check (plastic freezing at a cold insert, weak weld line at an insert, insert moving)
     blocks like the other defects; fixes: added gate (weld line), holding pins / magnet (insert moving), pre-heating the
     insert (freezing) - no part change.
  6. Approval and prices as R5 (one draft with ticks, any logged-in user, EXAMPLE prices in master data).

The fixes are stored on the part (tool_inputs.mould_fix: rev, items, history), next to the FEA corrections of stage 78c
(tool_inputs.mould_support): both count the same tool design revision."""

from __future__ import annotations

import copy
import math
import threading
import time

from . import mould_db

EX = "EXAMPLE - replace with your mould-shop practice"
TYPES = ("plastic", "die_casting", "eps", "foundry", "blow")
KINDS = ("vent", "overflow", "vacuum", "cooler", "squeeze", "gate", "riser", "chill", "preform", "base_cooler", "pin", "preheat")
KEEP = ("id", "kind", "defect", "label", "area_cm2", "run_id", "rev", "d_mm", "factor", "insert")   # stored with each fix
FEA_KINDS = ("squeeze",)          # decision 8: fixes whose bores go through the core insert get its FEA in the draft
_FEA: dict[int, dict] = {}        # part id -> the last FEA check of the draft {design_rev, run_id, ids, status, result}
_FEA_LOCK = threading.Lock()
# Design rules (part type, parameter): value, unit, description - added by seed() when missing, never changed
RULES = {
    "plastic": (("fix_vent_d_mm", 6.0, "mm", "Fix mould design (stage 80): vent plug diameter at an air trap / weld line"),
                ("fix_vent_len_mm", 10.0, "mm", "Fix mould design (stage 80): vent plug length"),
                ("fix_cooler_d_mm", 8.0, "mm", "Fix mould design (stage 80): bubbler bore diameter under a sink mark / void"),
                ("fix_cooler_gap_mm", 6.0, "mm", "Fix mould design (stage 80): steel left between the bubbler tip and the moulding face"),
                ("fix_max_per_defect", 4.0, "-", "Fix mould design (stage 80): most fixes offered for one kind of defect")),
    "die_casting": (("fix_vent_d_mm", 6.0, "mm", "Fix mould design (stage 80): vent plug diameter (where no overflow fits)"),
                    ("fix_vent_len_mm", 10.0, "mm", "Fix mould design (stage 80): vent plug length"),
                    ("fix_cooler_d_mm", 6.0, "mm", "Fix mould design (stage 80): jet cooler bore diameter under a shrinkage porosity"),
                    ("fix_cooler_gap_mm", 5.0, "mm", "Fix mould design (stage 80): steel left between the jet cooler tip and the casting"),
                    ("fix_squeeze_d_mm", 10.0, "mm", "Fix mould design (stage 80): squeeze pin diameter"),
                    ("fix_squeeze_max_cm2", 3.0, "cm²", "Fix mould design (stage 80): a shrinkage porosity up to this area gets a squeeze "
                                                         "pin, a larger one a jet cooler"),
                    ("fix_vacuum_min_cm2", 2.0, "cm²", "Fix mould design (stage 80): gas porosity above this (all areas together) adds a "
                                                        "vacuum valve"),
                    ("fix_max_per_defect", 4.0, "-", "Fix mould design (stage 80): most fixes offered for one kind of defect")),
    "eps": (("fix_vent_d_mm", 8.0, "mm", "Fix mould design (stage 80): steam vent diameter at an air trap"),
            ("fix_vent_len_mm", 6.0, "mm", "Fix mould design (stage 80): steam vent length"),
            ("fix_max_per_defect", 6.0, "-", "Fix mould design (stage 80): most fixes offered for one kind of defect")),
    # round R6 (owner 20 Dec 2026)
    "foundry": (("fix_vent_d_mm", 6.0, "mm", "Fix mould design (R6): vent pin / whistler diameter at a gas porosity"),
                ("fix_chill_l_mm", 60.0, "mm", "Fix mould design (R6): chill block length and width"),
                ("fix_chill_t_mm", 25.0, "mm", "Fix mould design (R6): chill block thickness"),
                ("fix_riser_round_mm", 10.0, "mm", "Fix mould design (R6): a riser diameter is rounded up to this"),
                ("fix_riser_margin", 1.1, "-", "Fix mould design (R6): riser diameter × this over the modulus method"),
                ("fix_max_per_defect", 4.0, "-", "Fix mould design (R6): most fixes offered for one kind of defect")),
    "blow": (("fix_vent_d_mm", 6.0, "mm", "Fix mould design (R6): vent insert diameter at an air trap"),
             ("fix_vent_len_mm", 10.0, "mm", "Fix mould design (R6): vent insert length"),
             ("fix_base_cool_d_mm", 6.0, "mm", "Fix mould design (R6): base cooling channel diameter"),
             ("fix_base_cool_gap_mm", 8.0, "mm", "Fix mould design (R6): steel between the base cooling channel and the bottle"),
             ("fix_max_per_defect", 12.0, "-", "Fix mould design (R6): most fixes offered for one kind of defect")),
}
RULES["plastic"] = RULES["plastic"] + (
    ("fix_pin_d_mm", 4.0, "mm", "Fix mould design (R6): insert holding pin diameter"),)
_BOM_BASE = {"unit_cost_rule": "0", "weight_rule": "0", "hours_rule": "0", "amount_rule": "0", "process_code": "", "material_code": "",
             "operations": "", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True,
             "notes": EX + " Stage 80: added by Fix mould design (0 until a fix adds it)."}
BOM = {
    "plastic": ({"element": "Vent plug (mould fix)", "category": "bought_out", "quantity_rule": "mf_vents * cavities", "unit_cost_rule": "450"},
                {"element": "Bubbler (mould fix)", "category": "bought_out", "quantity_rule": "mf_coolers * cavities", "unit_cost_rule": "1500"},
                {"element": "Bubbler drilling (mould fix)", "category": "process", "quantity_rule": "mf_coolers * cavities", "hours_rule": "1",
                 "process_code": "Deep-hole drilling"},
                {"element": "Added gate & runner machining (mould fix)", "category": "process", "quantity_rule": "mf_gates * cavities",
                 "hours_rule": "2", "process_code": "CNC milling"}),
    "die_casting": ({"element": "Vent plug (mould fix)", "category": "bought_out", "quantity_rule": "mf_vents * cavities", "unit_cost_rule": "600"},
                    {"element": "Overflow & vent machining (mould fix)", "category": "process", "quantity_rule": "mf_overflows * cavities",
                     "hours_rule": "1.5", "process_code": "CNC milling"},
                    {"element": "Vacuum valve / chill block (mould fix)", "category": "bought_out", "quantity_rule": "mf_vacuum",
                     "unit_cost_rule": "180000"},
                    {"element": "Jet cooler (mould fix)", "category": "bought_out", "quantity_rule": "mf_coolers * cavities", "unit_cost_rule": "12000"},
                    {"element": "Jet cooler drilling (mould fix)", "category": "process", "quantity_rule": "mf_coolers * cavities", "hours_rule": "1",
                     "process_code": "Deep-hole drilling"},
                    {"element": "Squeeze pin with cylinder (mould fix)", "category": "bought_out", "quantity_rule": "mf_squeeze * cavities",
                     "unit_cost_rule": "60000"},
                    {"element": "Added gate & runner machining (mould fix)", "category": "process", "quantity_rule": "mf_gates * cavities",
                     "hours_rule": "2", "process_code": "CNC milling"}),
    "eps": ({"element": "Steam vent (mould fix)", "category": "bought_out", "quantity_rule": "mf_vents * cavities", "unit_cost_rule": "250"},),
    # round R6 (owner 20 Dec 2026), EXAMPLE prices
    "foundry": ({"element": "Riser pattern (mould fix)", "category": "process", "quantity_rule": "mf_risers * cavities", "hours_rule": "3",
                 "process_code": "CNC milling"},
                {"element": "Chill block (mould fix)", "category": "bought_out", "quantity_rule": "mf_chills * cavities", "unit_cost_rule": "2500"},
                {"element": "Added ingate pattern (mould fix)", "category": "process", "quantity_rule": "mf_gates * cavities", "hours_rule": "1.5",
                 "process_code": "CNC milling"},
                {"element": "Vent pin / whistler (mould fix)", "category": "bought_out", "quantity_rule": "mf_vents * cavities", "unit_cost_rule": "300"}),
    "blow": ({"element": "Mould vent insert (mould fix)", "category": "bought_out", "quantity_rule": "mf_vents * cavities", "unit_cost_rule": "800"},
             {"element": "Base cooling channel drilling (mould fix)", "category": "process", "quantity_rule": "mf_base_cool * cavities",
              "hours_rule": "2", "process_code": "Deep-hole drilling"},
             {"element": "Preform change - preform mould core / cavity (mould fix)", "category": "bought_out", "quantity_rule": "mf_preform",
              "unit_cost_rule": "150000"}),
}
BOM["plastic"] = BOM["plastic"] + (
    {"element": "Insert holding pin / magnet (mould fix)", "category": "bought_out", "quantity_rule": "mf_pins * cavities", "unit_cost_rule": "1200"},
    {"element": "Insert pre-heater (mould fix)", "category": "bought_out", "quantity_rule": "min(mf_preheat, 1)", "unit_cost_rule": "85000"})
VARS = {"mf_vents": ("vent", "Vent plugs / steam vents added by Fix mould design"),
        "mf_overflows": ("overflow", "Overflows with vent added by Fix mould design"),
        "mf_vacuum": ("vacuum", "Vacuum valves added by Fix mould design"),
        "mf_coolers": ("cooler", "Bubblers / jet coolers added by Fix mould design"),
        "mf_squeeze": ("squeeze", "Squeeze pins added by Fix mould design"),
        "mf_gates": ("gate", "Gates added by Fix mould design"),
        # round R6
        "mf_risers": ("riser", "Risers added / made bigger by Fix mould design (foundry)"),
        "mf_chills": ("chill", "Chills added by Fix mould design (foundry)"),
        "mf_preform": ("preform", "Preform changes by Fix mould design (blow moulding)"),
        "mf_base_cool": ("base_cooler", "Base cooling channels added by Fix mould design (blow moulding)"),
        "mf_pins": ("pin", "Insert holding pins / magnets added by Fix mould design (insert moulding)"),
        "mf_preheat": ("preheat", "Inserts pre-heated by Fix mould design (insert moulding)")}
# the defect maps of the flow simulation, by part type: what it is called, and its fix
DEFECTS = {
    "plastic": {"air_trap": ("Air trap", "vent"), "weak_weld": ("Weak / visible weld line", "vent"),
                "porosity": ("Sink mark / void", "cooler"), "short_shot": ("Short shot / hesitation", "gate"),
                # round R6: the insert moulding check
                "insert_weld": ("Weak weld line at an insert", "gate"), "insert_flow": ("Plastic freezes at a cold insert", "preheat"),
                "insert_shift": ("Insert can move", "pin")},
    "foundry": {"air_trap": ("Gas porosity / blow hole", "vent"), "weak_weld": ("Cold shut", "gate"),
                "porosity": ("Shrinkage porosity", "riser"), "short_shot": ("Misrun", "gate")},
    "blow": {"thin": ("Thin wall after stretching", "preform"), "over_stretch": ("Over-stretched wall", "preform"),
             "air_trap": ("Air trapped at a corner", "vent"), "hot_spot": ("Thick area cools slowly", "base_cooler")},
    "die_casting": {"air_trap": ("Gas porosity / blow hole", "overflow"), "weak_weld": ("Cold shut", "overflow"),
                    "porosity": ("Shrinkage porosity", "squeeze"), "short_shot": ("Misrun", "gate")},
    "eps": {"air_trap": ("Air trap", "vent"), "short_shot": ("Walls too thin for the beads", None)},
}
NAMES = {"vent": "Vent", "overflow": "Overflow with vent", "vacuum": "Vacuum valve", "cooler": "Cooler", "squeeze": "Squeeze pin",
         "gate": "Added gate", "riser": "Riser", "chill": "Chill", "preform": "Larger preform", "base_cooler": "Base cooling",
         "pin": "Holding pins", "preheat": "Pre-heat the insert"}
PART_FIX = ("porosity",)          # R6 decision 4: a sink mark / porosity left after a mould fix shows the 'Fix part 3D' button


class FixError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules and BOM rows of stage 80 when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for pt, rows in RULES.items():
        for name, value, unit, desc in rows:
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": value, "text": "", "unit": unit,
                                          "description": desc, "is_example": True})
                added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for pt, rows in BOM.items():
        for row in rows:
            if (pt, row["element"]) not in have:
                d["bom_elements"].append({"part_type": pt} | _BOM_BASE | row)
                added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules(part_type: str) -> dict:
    r = mould_db.design_rules(part_type)
    out, example = {}, False
    for name, value, *_ in RULES.get(part_type, ()):
        row = r.get(name) or {}
        v = row.get("value")
        out[name] = float(v) if v not in (None, "") else float(value)
        example = example or bool(row.get("is_example", True))
    out["is_example"] = example
    return out


# ---------- on the part ----------

def current(tool_inputs: dict | None) -> dict:
    s = (tool_inputs or {}).get("mould_fix") or {}
    return {"rev": int(s.get("rev") or 0), "items": [dict(i) for i in s.get("items") or []], "history": list(s.get("history") or [])}


def validate(v) -> dict | None:
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict):
        raise FixError("mould_fix must be an object.")
    items = []
    for i in v.get("items") or []:
        if not isinstance(i, dict) or i.get("kind") not in KINDS:
            raise FixError(f"mould_fix: a fix must be one of {', '.join(KINDS)}.")
        at = [float(x) for x in i.get("at_mm") or []]
        if len(at) != 3:
            raise FixError("mould_fix: a fix needs its place at_mm [x, y, z].")
        items.append({k: i[k] for k in KEEP if k in i} | {"at_mm": at})
    return {"rev": int(v.get("rev") or 0), "items": items, "history": list(v.get("history") or [])[-50:]}


def design_rev(tool_inputs: dict | None) -> int:
    """The tool design revision of a mould: FEA corrections (stage 78c) and mould fixes (stage 80) count the same revision."""
    ti = tool_inputs or {}
    return max(int(((ti.get("mould_support") or {}).get("rev")) or 0), int(((ti.get("mould_fix") or {}).get("rev")) or 0),
               int(((ti.get("gate_place") or {}).get("rev")) or 0))


def counts(fix: dict | None) -> dict:
    """mf_* variables of the tool cost: fixes per kind (per cavity; the vacuum valve per mould)."""
    items = (fix or {}).get("items") or []
    return {v: float(sum(1 for i in items if i.get("kind") == kind)) for v, (kind, _) in VARS.items()}


# ---------- the mould design with its fixes ----------

def _geom(des: dict):
    """(part solid in cavity coordinates, its bounding box, cells, parting z, insert size)."""
    ref = next((c for c in des["components"] if c.kind == "ref"), None)
    core = next((c for c in des["components"] if c.name.startswith("Core insert")), None)
    if ref is None or core is None:
        return None
    s = ref.shape
    cells = [(x, y) for x, y, _ in ref.locs]
    pl = float((des.get("motion") or {}).get("parting_z") or 0.0)
    return s, s.BoundingBox(), cells, pl, (float(core.size[0]), float(core.size[1]))


def _edge(bb, x: float, y: float):
    """The part edge nearest (x, y) seen from the cavity centre: (ux, uy, ex, ey) - outward direction and the edge point."""
    hx, hy = max(bb.xlen / 2, 1e-6), max(bb.ylen / 2, 1e-6)
    cx, cy = (bb.xmin + bb.xmax) / 2, (bb.ymin + bb.ymax) / 2
    if abs(x - cx) / hx >= abs(y - cy) / hy:
        ux = 1.0 if x >= cx else -1.0
        return ux, 0.0, cx + ux * hx, min(max(y, bb.ymin + 1), bb.ymax - 1)
    uy = 1.0 if y >= cy else -1.0
    return 0.0, uy, min(max(x, bb.xmin + 1), bb.xmax - 1), cy + uy * hy


def apply_design(des: dict, fix: dict | None, ops, part_type: str) -> dict:
    """The mould design with its stored fixes drawn in every cavity; des['mould_fixes'] = where Simulation 2 models each
    one (part model coordinates); added gates join des['gates']. The design revision is the larger of the two corrections."""
    import cadquery as cq

    from . import mould_design, mould_systems
    from .mould_features import _bar, _box, _hits, cut
    from .tool_design import Comp
    items = (fix or {}).get("items") or []
    rev = max(int(des.get("design_rev") or 0), int((fix or {}).get("rev") or 0))
    if not items:
        return des | {"design_rev": rev, "mould_fixes": []}
    if part_type == "foundry":
        return _apply_foundry(des, items, ops, rev)
    g = _geom(des)
    if g is None or not ops:
        return des | {"design_rev": rev, "mould_fixes": [], "notes": list(des.get("notes") or [])
                      + ["Fix mould design: the fixes could not be placed (no inserts / part in this design)."]}
    s, bb, cells, pl, (il, iw) = g
    R = rules(part_type)
    dr = mould_db.design_rules(part_type)
    rv = lambda k, d: float((dr.get(k) or {}).get("value") or d)                       # noqa: E731
    comps = list(des["components"])
    notes = list(des.get("notes") or [])
    gates = list(des.get("gates") or [])
    sim, std, unplaced = [], {}, []

    def add_std(key, name, solid, loc, spec, size):
        c = std.get(key)
        if c is None:
            c = std[key] = Comp(name, solid, [], kind="std", std=spec, size=size, color="std", drawing="none",
                                notes=[f"Fix mould design (tool design Rev{rev:02d}, stage 80)"])
        c.locs.append(loc)

    zmid = (bb.zmin + bb.zmax) / 2
    sv = lambda k, d: mould_systems.value(des.get("systems"), k, d)                     # noqa: E731
    for it in items:
        kind = it["kind"]
        x, y, z = mould_design.to_design(tuple(it["at_mm"]), ops)
        zs = _hits(s, x, y)
        at_model = list(it["at_mm"])
        drawn = False
        for k, (cx, cy) in enumerate(cells):
            if kind == "preform":                        # R6 blow: the preform is not in the blow mould (its own mould)
                drawn = True
                break
            if kind == "preheat":                        # R6 insert moulding: a pre-heating station beside the mould
                if "preheat" not in std:
                    add_std("preheat", "Insert pre-heater (mould fix)", _box(0, 0, 0, 120, 80, 60), (il / 2 + 150, -40, pl),
                            "Insert pre-heating station (induction / hot plate) beside the mould, loading the hot inserts", (120, 80, 60))
                drawn = True
                break
            if kind == "pin":                            # R6 insert moulding: a holding pin from the nearer side into the insert
                d = R.get("fix_pin_d_mm", 4.0)
                up = z >= pl
                half = next((c for c in comps if c.name.startswith("Cavity insert" if up else "Core insert")), None)
                if half is None:
                    continue
                z_end = (half.locs[0][2] + half.size[2] + 1) if up else (half.locs[0][2] - 1)
                cut(comps, ("Cavity insert", "A plate") if up else ("Core insert", "B plate"),
                    _bar((cx + x, cy + y, z_end), (cx + x, cy + y, z), d + 0.02), f"Insert holding pin bore Ø{d:g} (Fix mould design)")
                add_std("pin", f"Insert holding pin / magnet Ø{d:g} (mould fix)", cq.Solid.makeCylinder(d / 2, abs(z - z_end)),
                        (cx + x, cy + y, min(z, z_end)), f"Insert holding pin Ø{d:g} with magnet, holds the insert against the melt",
                        (d, d, abs(z - z_end)))
                drawn = True
                continue
            if kind == "base_cooler":                    # R6 blow: a cooling channel through the base insert, near the bottle
                d, gap = R.get("fix_base_cool_d_mm", 6.0), R.get("fix_base_cool_gap_mm", 8.0)
                above = z >= pl
                zc = (max(zs) + gap + d / 2) if (zs and above) else (min(zs) - gap - d / 2) if zs else (pl + (gap if above else -gap))
                ch = _bar((cx + x, cy - iw / 2 - 1, zc), (cx + x, cy + iw / 2 + 1, zc), d)
                if not cut(comps, ("Base (push-up) insert", "Cavity insert" if above else "Core insert"), ch,
                           f"Base cooling channel Ø{d:g} (Fix mould design)"):
                    continue
                drawn = True
                continue
            if kind in ("vent", "cooler", "squeeze"):
                below = z < zmid
                if kind == "vent" and not zs:            # nothing above / below: a vent slot on the parting line to the insert edge
                    ux, uy, ex, ey = _edge(bb, x, y)
                    x1 = cx + (ux * il / 2 if ux else ex)
                    y1 = cy + (uy * iw / 2 if uy else ey)
                    slot = _box(min(cx + ex, x1) - (0 if ux else 4), min(cy + ey, y1) - (4 if ux else 0), pl - 0.3,
                                max(cx + ex, x1) + (0 if ux else 4), max(cy + ey, y1) + (4 if ux else 0), pl + 0.01)
                    cut(comps, ("Core insert",), slot, "Vent slot on the parting line (Fix mould design)")
                    drawn = True
                    continue
                if not zs:
                    continue
                if kind == "vent":
                    d, ln = R["fix_vent_d_mm"], R["fix_vent_len_mm"]
                    z0, z1 = (min(zs) - ln, min(zs) + 0.01) if below else (max(zs) - 0.01, max(zs) + ln)
                    cut(comps, ("Core insert",) if below else ("Cavity insert",), _bar((cx + x, cy + y, z0), (cx + x, cy + y, z1), d),
                        f"Vent plug bore Ø{d:g} (Fix mould design)")
                    add_std("vent", f"{'Steam vent' if part_type == 'eps' else 'Vent plug'} Ø{d:g} (mould fix)",
                            cq.Solid.makeCylinder(d / 2, ln), (cx + x, cy + y, z0),
                            ("Steam vent plug (slotted, stainless)" if part_type == "eps" else "Vent plug (porous / slotted)") + f" Ø{d:g} × {ln:g}",
                            (d, d, ln))
                    drawn = True
                elif kind == "cooler":
                    d, gap = R["fix_cooler_d_mm"], R["fix_cooler_gap_mm"]
                    z_top = min(zs) - gap
                    core = next((c for c in comps if c.name.startswith("Core insert")), None)
                    z_bot = (core.locs[0][2] if core else pl - 60) - 1
                    if z_top - z_bot < 5:
                        continue
                    cut(comps, ("Core insert", "B plate"), _bar((cx + x, cy + y, z_bot - 30), (cx + x, cy + y, z_top), d),
                        f"{'Jet cooler' if part_type == 'die_casting' else 'Bubbler'} bore Ø{d:g} (Fix mould design)")
                    h = z_top - z_bot
                    nm = "Jet cooler" if part_type == "die_casting" else "Bubbler"
                    add_std("cooler", f"{nm} Ø{d:g} (mould fix)", cq.Solid.makeCylinder(d / 2 - 1, h), (cx + x, cy + y, z_bot),
                            f"{nm} tube for a Ø{d:g} bore, {h:.0f} mm, {gap:g} mm under the moulding face", (d, d, h))
                    drawn = True
                else:                                    # squeeze pin: from the ejector side into the hot spot
                    d = R["fix_squeeze_d_mm"]
                    core = next((c for c in comps if c.name.startswith("Core insert")), None)
                    z_bot = (core.locs[0][2] if core else pl - 60) - 1
                    z_top = min(zs) + 0.01
                    cut(comps, ("Core insert", "B plate"), _bar((cx + x, cy + y, z_bot - 30), (cx + x, cy + y, z_top), d + 0.05),
                        f"Squeeze pin bore Ø{d:g} H7 (Fix mould design)")
                    add_std("squeeze", f"Squeeze pin Ø{d:g} (mould fix)", cq.Solid.makeCylinder(d / 2, z_top - z_bot),
                            (cx + x, cy + y, z_bot), f"Squeeze pin Ø{d:g} with hydraulic cylinder (local squeeze after the fill)",
                            (d, d, z_top - z_bot))
                    drawn = True
            elif kind in ("overflow", "gate", "vacuum"):
                ux, uy, ex, ey = _edge(bb, x, y)
                if kind == "overflow":
                    ow, oh, olen = rv("overflow_w_mm", 12), rv("overflow_h_mm", 6), sv("overflow_len", rv("overflow_l_mm", 20))
                    px, py = cx + ex + ux * (2 + olen / 2), cy + ey + uy * (2 + olen / 2)
                    if ux:
                        ov = _box(px - olen / 2, py - ow / 2, pl - oh, px + olen / 2, py + ow / 2, pl + 0.01)
                        link = _box(min(cx + ex, px), py - 2, pl - 1, max(cx + ex, px), py + 2, pl + 0.01)
                        vent = _box(min(px, cx + ux * il / 2), py - 4, pl - 0.3, max(px, cx + ux * il / 2), py + 4, pl + 0.01)
                    else:
                        ov = _box(px - ow / 2, py - olen / 2, pl - oh, px + ow / 2, py + olen / 2, pl + 0.01)
                        link = _box(px - 2, min(cy + ey, py), pl - 1, px + 2, max(cy + ey, py), pl + 0.01)
                        vent = _box(px - 4, min(py, cy + uy * iw / 2), pl - 0.3, px + 4, max(py, cy + uy * iw / 2), pl + 0.01)
                    cut(comps, ("Core insert",), ov.fuse(link).fuse(vent), "Overflow with vent (Fix mould design)")
                    des.setdefault("feed", []).append(("Overflow (mould fix)", ov.fuse(link)))
                    drawn = True
                    if k == 0:
                        at_model = [round(v, 2) for v in mould_design.to_model((ex, ey, pl - oh / 2), ops)]
                elif kind == "vacuum":
                    if k == 0:                           # one valve per mould, at the insert edge on the side of the gas
                        vx = cx + (ux * (il / 2 + 30) if ux else ex)
                        vy = cy + (uy * (iw / 2 + 30) if uy else ey)
                        if ux:
                            chan = _box(min(cx + ex, vx), vy - 3, pl - 0.5, max(cx + ex, vx), vy + 3, pl + 0.01)
                        else:
                            chan = _box(vx - 3, min(cy + ey, vy), pl - 0.5, vx + 3, max(cy + ey, vy), pl + 0.01)
                        cut(comps, ("Core insert",), chan, "Vacuum channel to the valve (Fix mould design)")
                        add_std("vacuum", "Vacuum valve / chill block (mould fix)", _box(0, 0, 0, 60, 60, 40), (vx - 30, vy - 30, pl - 40),
                                "Vacuum valve with chill block, connected to the die vacuum unit", (60, 60, 40))
                    drawn = True
                else:                                    # added edge gate + runner round the part from the nearest gate
                    gw, gh, rd = sv("gate_width", rv("gate_w_mm", 3)), sv("gate_thk", rv("gate_h_mm", 1.2)), sv("runner_dia", rv("runner_d_mm", 6))
                    out = (cx + ex + ux * 3, cy + ey + uy * 3)
                    gx0, gx1 = sorted((cx + ex - ux * 0.5, out[0]))
                    gy0, gy1 = sorted((cy + ey - uy * 0.5, out[1]))
                    gate = (_box(gx0, cy + ey - gw / 2, pl, gx1, cy + ey + gw / 2, pl + gh) if ux else
                            _box(cx + ex - gw / 2, gy0, pl, cx + ex + gw / 2, gy1, pl + gh))
                    cut(comps, ("Cavity insert", "Core insert"), gate, f"Added edge gate {gw:.1f} × {gh:.1f} (Fix mould design)")
                    des.setdefault("feed", []).append((f"Added edge gate {gw:.1f} × {gh:.1f}", gate))
                    mine = [q for q in gates if tuple(q.get("cell") or ()) == (cx, cy) and q.get("kind") != "added edge (mould fix)"]
                    if mine:
                        q = min(mine, key=lambda q: math.hypot(q["x"] - ex, q["y"] - ey))
                        path = _around(bb, (q["x"], q["y"]), (ex, ey), rd + 3)
                        for (a0, b0), (a1, b1) in zip(path, path[1:]):
                            if math.hypot(a1 - a0, b1 - b0) > 0.5:
                                bar = _bar((cx + a0, cy + b0, pl), (cx + a1, cy + b1, pl), rd)
                                cut(comps, ("A plate", "B plate", "Cavity insert", "Core insert"), bar, f"Runner Ø{rd:.1f} to the added gate")
                                des.setdefault("feed", []).append((f"Runner Ø{rd:.1f} (added gate)", bar))
                    gates.append({"cell": (cx, cy), "x": ex, "y": ey, "z": pl + gh / 2, "kind": "added edge (mould fix)"})
                    drawn = True
                    if k == 0:
                        at_model = [round(v, 2) for v in mould_design.to_model((ex, ey, pl + gh / 2), ops)]
        if drawn:
            sim.append({"kind": kind, "at_mm": at_model, "id": it.get("id"), "defect": it.get("defect")}
                       | {k: it[k] for k in ("factor", "d_mm", "insert") if it.get(k) is not None})
        else:                                            # not drawn = not in the simulation either (the defect stays)
            unplaced.append(it.get("id"))
            notes.append(f"Fix mould design: {NAMES[kind].lower()} at ({', '.join(f'{v:g}' for v in it['at_mm'])}) could not be "
                         "placed (no steel under / over that point): for the mould designer.")
    comps += list(std.values())
    order = [x for x in comps if x.kind == "made"] + [x for x in comps if x.kind == "std"] + [x for x in comps if x.kind == "ref"]
    for i, x in enumerate(order, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    by = {}
    for it in items:
        by[it["kind"]] = by.get(it["kind"], 0) + 1
    notes.append(f"Fix mould design (tool design Rev{rev:02d}, stage 80): " + ", ".join(f"{n} × {NAMES[k].lower()}" for k, n in by.items())
                 + " per cavity" + (" (vacuum valve per mould)" if "vacuum" in by else "") + ", from Simulation 2.")
    if "preform" in by:
        f = next(i.get("factor") for i in items if i["kind"] == "preform")
        notes.append(f"Fix mould design: the preform is larger (diameter and length × {float(f or 0):g}) - its preform mould "
                     "core / cavity changes (Tool BOM).")
    return des | {"components": order, "notes": notes, "gates": gates, "design_rev": rev, "mould_fixes": sim,
                  "mould_fix_unplaced": unplaced}


def _apply_foundry(des: dict, items: list[dict], ops, rev: int) -> dict:
    """R6: the fixes of a foundry pattern design - a riser pattern on the casting top over the hot spot (bigger where the
    designed riser is), a chill block against the casting face, an added ingate pattern on the parting plane at the nearest
    casting edge, a vent pin / whistler from the casting up through the cope; des['mould_fixes'] = where Simulation 2 models
    each one (part model coordinates), an added ingate joins des['gates']."""
    import cadquery as cq

    from . import mould_design
    from .mould_features import _bar, _box, _hits
    from .tool_design import Comp
    ref = next((c for c in des["components"] if c.kind == "ref"), None)
    if ref is None or not ops or des.get("pl") is None:
        return des | {"design_rev": rev, "mould_fixes": [], "notes": list(des.get("notes") or [])
                      + ["Fix mould design: the fixes could not be placed (no casting in this design)."]}
    s, bb, pl = ref.shape, ref.shape.BoundingBox(), float(des["pl"])
    cells = [(x, y) for x, y, _ in ref.locs]
    R = rules("foundry")
    comps = list(des["components"])
    notes = list(des.get("notes") or [])
    gates = list(des.get("gates") or [])
    pat = next((c for c in comps if c.name.startswith("Cope pattern")), None)
    pm = pat.material if pat else ""
    sim, unplaced, made = [], [], {}
    for it in items:
        kind = it["kind"]
        x, y, z = mould_design.to_design(tuple(it["at_mm"]), ops)
        zs = _hits(s, x, y)
        at_model = list(it["at_mm"])
        drawn = False
        if kind == "riser" and zs:
            d = float(it.get("d_mm") or 0) or 60.0
            h = max(1.5 * d, 40.0)
            top = max(zs)
            key = f"Riser pattern Ø{d:g} (mould fix)"
            c = made.get(key) or Comp(key, cq.Solid.makeCylinder(d / 2, h), [], material=pm, color="std", size=(d, d, h), drawing="solid",
                                      notes=[f"Fix mould design (tool design Rev{rev:02d}): riser on the casting top over the hot spot, "
                                             "modulus method (Simulation 2)"])
            made[key] = c
            c.locs += [(cx + x, cy + y, top) for cx, cy in cells]
            at_model = [round(v, 2) for v in mould_design.to_model((x, y, top), ops)]
            drawn = True
        elif kind == "chill" and zs:
            L, T = R["fix_chill_l_mm"], R["fix_chill_t_mm"]
            zb = min(zs)
            key = "Chill block (mould fix)"
            c = made.get(key) or Comp(key, _box(0, 0, 0, L, L, T), [], kind="std", std=f"Chill block {L:g} × {L:g} × {T:g} (cast iron, "
                                      "rammed against the casting face)", size=(L, L, T), color="std", drawing="none")
            made[key] = c
            c.locs += [(cx + x - L / 2, cy + y - L / 2, zb - T) for cx, cy in cells]
            drawn = True
        elif kind == "vent" and zs:
            dv = R["fix_vent_d_mm"]
            top = max(zs)
            h = max(float(des.get("shut_height") or 200) / 2 - top, 20.0)
            key = f"Vent pin / whistler Ø{dv:g} (mould fix)"
            c = made.get(key) or Comp(key, cq.Solid.makeCylinder(dv / 2, h), [], kind="std", std=f"Vent pin / whistler Ø{dv:g} × {h:.0f}",
                                      size=(dv, dv, h), color="std", drawing="none")
            made[key] = c
            c.locs += [(cx + x, cy + y, top) for cx, cy in cells]
            drawn = True
        elif kind == "gate":
            ux, uy, ex, ey = _edge(bb, x, y)
            w = float(mould_db.design_rules("foundry").get("ingate_w_mm", {}).get("value") or 30)
            t = max(w * 0.3, 6.0)
            g = (_box(0, 0, 0, 40, w, t) if ux else _box(0, 0, 0, w, 40, t))
            key = "Added ingate pattern (mould fix)"
            c = made.get(key) or Comp(key, g, [], material=pm, color="std", size=((40, w, t) if ux else (w, 40, t)), drawing="solid",
                                      notes=[f"Fix mould design (tool design Rev{rev:02d}): a second ingate at the casting edge nearest the "
                                             "cold shut / misrun, joined to the runner bar by the pattern maker"])
            made[key] = c
            for cx, cy in cells:
                c.locs.append((cx + ex + (0 if ux > 0 else -40) if ux else cx + ex - w / 2,
                               cy + ey - w / 2 if ux else cy + ey + (0 if uy > 0 else -40), pl))
                gates.append({"cell": (cx, cy), "x": ex, "y": ey, "z": pl, "kind": "added ingate (mould fix)"})
            at_model = [round(v, 2) for v in mould_design.to_model((ex, ey, pl), ops)]
            drawn = True
        if drawn:
            sim.append({"kind": kind, "at_mm": at_model, "id": it.get("id"), "defect": it.get("defect")}
                       | {k: it[k] for k in ("d_mm",) if it.get(k) is not None})
        else:
            unplaced.append(it.get("id"))
            notes.append(f"Fix mould design: {NAMES[kind].lower()} at ({', '.join(f'{v:g}' for v in it['at_mm'])}) could not be "
                         "placed (no casting face under / over that point): for the pattern maker.")
    comps += list(made.values())
    order = [x for x in comps if x.kind == "made"] + [x for x in comps if x.kind == "std"] + [x for x in comps if x.kind == "ref"]
    for i, x in enumerate(order, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    by = {}
    for it in items:
        by[it["kind"]] = by.get(it["kind"], 0) + 1
    notes.append(f"Fix mould design (tool design Rev{rev:02d}, R6): " + ", ".join(f"{n} × {NAMES[k].lower()}" for k, n in by.items())
                 + " per casting, from Simulation 2.")
    return des | {"components": order, "notes": notes, "gates": gates, "design_rev": rev, "mould_fixes": sim,
                  "mould_fix_unplaced": unplaced}


def _around(bb, a, b, margin):
    """A runner path on the parting plane from gate a to gate b (cavity coordinates) that goes round the part's box."""
    x0, x1, y0, y1 = bb.xmin - margin, bb.xmax + margin, bb.ymin - margin, bb.ymax + margin

    def snap(p):
        x, y = p
        dx = min(abs(x - x0), abs(x - x1))
        dy = min(abs(y - y0), abs(y - y1))
        return (x0 if abs(x - x0) < abs(x - x1) else x1, y) if dx <= dy else (x, y0 if abs(y - y0) < abs(y - y1) else y1)
    pa, pb = snap(a), snap(b)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    def pos(p):                                           # distance along the perimeter from (x0, y0), anticlockwise
        x, y = p
        w, h = x1 - x0, y1 - y0
        if abs(y - y0) < 1e-6:
            return x - x0
        if abs(x - x1) < 1e-6:
            return w + y - y0
        if abs(y - y1) < 1e-6:
            return w + h + x1 - x
        return 2 * w + h + y1 - y
    per = 2 * ((x1 - x0) + (y1 - y0))
    sa, sb = pos(pa), pos(pb)
    fwd = (sb - sa) % per
    cpos = [(pos(c), c) for c in corners]
    if fwd <= per / 2:
        mid = sorted(((p - sa) % per, c) for p, c in cpos if 0 < (p - sa) % per < fwd)
    else:
        mid = sorted(((sa - p) % per, c) for p, c in cpos if 0 < (sa - p) % per < per - fwd)
    return [a, pa] + [c for _, c in mid] + [pb, b]


# ---------- the draft from Simulation 2 ----------

def _summary(part_id: int, part_type: str, rev: str) -> tuple[dict, dict] | None:
    """(run, summary) of the Simulation 2 that counts for the current part and tool design, else the latest on the mould
    design's gates (it may be older: the draft then says so)."""
    from sqlalchemy import select

    from . import process_basis
    from . import projects_db as db
    run = process_basis._sim2_run(part_id, part_type, rev, check=True)
    with db.engine().connect() as conn:
        if run:
            row = conn.execute(select(db.sim_runs.c.id, db.sim_runs.c.rev, db.sim_runs.c.summary).where(
                db.sim_runs.c.id == run["id"])).mappings().first()
            return {"id": row["id"], "rev": row["rev"], "current": True}, row["summary"] or {}
        for row in conn.execute(select(db.sim_runs.c.id, db.sim_runs.c.rev, db.sim_runs.c.summary).where(
                db.sim_runs.c.part_id == part_id, db.sim_runs.c.kind == "flow").order_by(db.sim_runs.c.id.desc())).mappings():
            if ((row["summary"] or {}).get("settings") or {}).get("gate_from") == "design":
                return {"id": row["id"], "rev": row["rev"], "current": False}, row["summary"] or {}
    return None


def _not_mould(part_type: str, summ: dict) -> list[dict]:
    """Fails of Simulation 2 a mould change does not fix (shown with what does)."""
    out = []
    for c in summ.get("corrections") or []:
        if "is not connected to the gate" in c:
            out.append({"what": "Part not connected to the gate", "why": "A separate body in the 3D file: check the model."})
        elif c.startswith("No '") or c.startswith("The production machine"):
            out.append({"what": "Machine", "why": c[:220]})
        elif c.startswith("Walls too thin to fill") and part_type == "eps":
            out.append({"what": "Walls too thin for the beads", "why": "No mould fix (owner's decision): the part designer makes the "
                        "wall thicker, or a smaller bead grade, or Go with risk. " + c[:200]})
        elif c.startswith("Sharp corners on") and part_type == "blow":     # R6 decision 3: a part change
            out.append({"what": "Sharp corners", "why": "Round the base and shoulder in the part 3D ('Fix part 3D'). " + c[:200],
                        "part_fix": True})
        elif c.startswith("Insert check not made"):
            out.append({"what": "Insert place not known", "why": c[:240]})
    return out


def _flow_rule(summ: dict, name: str, wall: float = 2.0) -> float:
    """A Flow rules value of the run (its steps), else the built-in default of the simulation."""
    from . import flow_sim
    for st in summ.get("steps") or []:
        if isinstance(st, dict) and st.get("name") == name and st.get("value") is not None:
            return float(st["value"])
    return float(flow_sim.FIX_DEFAULTS[name](wall))


def propose(part_id: int) -> dict:
    """The draft of 'Fix mould design': one fix per defect area of the latest Simulation 2 (largest first, at most
    fix_max_per_defect per defect), a fix already in the design at the same place is not offered again (its defect is
    shown as left after the fix)."""
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    from . import output_pack
    pt = output_pack.part_type(part_id)
    if pt not in TYPES:
        raise FixError("Fix mould design is for plastic, die-casting, EPS, foundry and blow moulds (Simulation 2).")
    rev = d["revisions"][0]["rev"] if d.get("revisions") else ""
    got = _summary(part_id, pt, rev)
    if not got:
        raise FixError("Run Simulation 2 first (flow simulation with the mould design's gates).")
    run, summ = got
    R = rules(pt)
    cur = current(d.get("tool_inputs"))
    cl = summ.get("clusters") or {}
    items, left = [], []
    env = {st["name"]: st.get("value") for st in summ.get("steps") or [] if isinstance(st, dict) and st.get("name")}
    reach = {k: float(env.get(f"fix_{k}_reach_mm") or 0) for k in ("vent", "overflow", "cooler", "squeeze")}
    wall = float(summ.get("wall_mm") or 2.0)
    if pt == "foundry":                                   # R6: the reach of each new kind of fix
        reach |= {"chill": _flow_rule(summ, "fix_chill_reach_mm", wall), "riser": 50.0, "gate": 15.0}
    elif pt == "blow":
        reach |= {"vent": _flow_rule(summ, "fix_blow_vent_reach_mm", wall), "base_cooler": _flow_rule(summ, "fix_base_cool_reach_mm", wall)}
    elif pt == "plastic":
        reach |= {"pin": _flow_rule(summ, "fix_insert_reach_mm", wall), "preheat": _flow_rule(summ, "fix_insert_reach_mm", wall)}
    gd = None
    if pt in ("foundry", "blow"):
        try:
            gd = register.design_gates(part_id) or {}
        except Exception:  # noqa: BLE001 - without the design the draft still offers the defaults (riser / no base filter)
            gd = {}

    def placed(kind, at):
        for f in cur["items"]:
            if f["kind"] == kind and math.dist(f["at_mm"], at) <= max(5.0, reach.get(kind, 15.0)):
                return f
        return None
    preform_done = False
    for key, (label, kind) in DEFECTS.get(pt, {}).items():
        if key.startswith("insert_"):
            continue                                      # R6: the insert moulding check is offered per insert (below)
        cls = cl.get(key) or []
        for n, c in enumerate(cls[:int(R["fix_max_per_defect"])], start=1):
            at = [float(v) for v in c["centre_mm"]]
            where = f"{c['area_cm2']:.1f} cm² at ({', '.join(f'{v:g}' for v in c['centre_mm'])})"
            if kind is None:
                continue
            k = kind
            extra = {}
            if pt == "die_casting" and key == "porosity" and c["area_cm2"] > R["fix_squeeze_max_cm2"]:
                k = "cooler"
            if pt == "foundry" and key == "porosity":
                # R6 decision 2: a riser on top for a hot spot above the parting plane, a chill below it (no riser reaches it)
                par = (gd or {}).get("parting")
                below = bool(par) and sum((a - b) * u for a, b, u in zip(at, par["at_mm"], par["up"])) < 0
                if below:
                    k = "chill"
                else:
                    rec = min(summ.get("risers") or [{"centre_mm": at, "riser_d_mm": 60.0}],
                              key=lambda r: math.dist(r["centre_mm"], at))
                    near_designed = [r for r in (gd or {}).get("risers") or [] if math.dist(r["at_mm"], at) <= 2 * float(r["d_mm"])]
                    base = max([float(rec.get("riser_d_mm") or 0)] + [float(r["d_mm"]) for r in near_designed])
                    rnd = R["fix_riser_round_mm"]
                    extra["d_mm"] = math.ceil(base * R["fix_riser_margin"] / rnd) * rnd
                    if near_designed:
                        extra["bigger"] = f"Ø{float(near_designed[0]['d_mm']):g} → Ø{extra['d_mm']:g}"
            if pt == "blow" and k == "preform":
                if preform_done:
                    continue
                preform_done = True
                extra["factor"] = _flow_rule(summ, "fix_preform_factor", wall)
            if pt == "blow" and k == "base_cooler" and gd and gd.get("base_at_mm") and gd.get("neck_at_mm"):
                if math.dist(at, gd["base_at_mm"]) > math.dist(at, gd["neck_at_mm"]):
                    continue                              # a thick neck / shoulder comes from the preform: no base cooling
            old = placed(k, at) if k != "preform" else next((f for f in cur["items"] if f["kind"] == "preform"), None)
            if old:
                left.append({"defect": label, "where": where, "fix": f"{NAMES[k]} of tool design Rev{cur['rev']:02d}",
                             "why": ("Still there after the mould fix: a part change ('Fix part 3D') or Go with risk."
                                     if key in PART_FIX else
                                     "Still there after the fix: the mould designer decides (bigger fix, another place) or Go with risk."),
                             "part_fix": key in PART_FIX})
                continue
            items.append({"id": f"{k}-{key}-{n}", "kind": k, "defect": key, "label": label, "area_cm2": round(c["area_cm2"], 2),
                          "at_mm": at, "where": where, "fix": NAMES[k] + (f" Ø{extra['d_mm']:g}" if extra.get("d_mm") else "")
                          + (f" ({extra['bigger']})" if extra.get("bigger") else "")
                          + (f" (× {extra['factor']:g})" if extra.get("factor") else ""),
                          "why": _why(pt, k, label), "run_id": run["id"]} | {x: v for x, v in extra.items() if x != "bigger"})
    for row in summ.get("inserts") or [] if pt == "plastic" else []:     # R6 decision 5: per insert
        if not row.get("checked"):
            continue
        at = [float(v) for v in row["at_mm"]]
        name = f"insert {row.get('part_code') or row['no']}"
        where = f"{name} at ({', '.join(f'{v:g}' for v in at)})"
        for key, flag in (("insert_weld", row.get("weak_weld_faces")), ("insert_flow", row.get("frozen_cm2")), ("insert_shift", row.get("moves"))):
            if not flag:
                continue
            label, k = DEFECTS["plastic"][key]
            old = placed(k, at)
            if old and key == "insert_weld" and not placed("preheat", at):
                k, old = "preheat", None                  # the added gate did not move the weld line: pre-heat that insert
                left.append({"defect": label, "where": where, "fix": f"{NAMES[k]} of tool design Rev{cur['rev']:02d}",
                             "why": "Still there after the fix: the mould designer decides or Go with risk.", "part_fix": False})
                continue
            items.append({"id": f"{k}-{key}-{row['no']}", "kind": k, "defect": key, "label": label, "area_cm2": float(row.get("frozen_cm2") or 0),
                          "at_mm": at, "where": where, "fix": NAMES[k], "why": _why(pt, k, label), "run_id": run["id"],
                          "insert": row.get("part_code")})
    chk = _fea_state(part_id, design_rev(d.get("tool_inputs")), run["id"])
    if chk and chk.get("status") == "done" and not chk["result"].get("ok"):          # decision 8: a jet cooler instead
        bad = set(chk["ids"])
        swapped = []
        for i in items:
            if i["id"] not in bad:
                swapped.append(i)
                continue
            r = chk["result"]
            alt = {**i, "id": i["id"].replace("squeeze-", "cooler-", 1), "kind": "cooler", "fix": NAMES["cooler"],
                   "replaces": i["id"],
                   "why": (f"{i['label']}: a squeeze pin here would weaken the {r['insert']} (FEA with the pin bores "
                           f"{r['stress_mpa']:.0f} MPa over the {r['limit_mpa']:.0f} MPa allowed for {r['steel']}) - a jet "
                           "cooler under it cools the steel there harder instead.")}
            if placed("cooler", i["at_mm"]):
                left.append({"defect": i["label"], "where": i["where"], "fix": f"{NAMES['cooler']} of tool design Rev{cur['rev']:02d}",
                             "why": "Squeeze pin refused by its FEA and a cooler is already there: the mould designer decides "
                                    "or Go with risk."})
                continue
            swapped.append(alt)
        items = swapped
    if pt == "die_casting":
        gas = sum(c["area_cm2"] for c in cl.get("air_trap") or [])
        if gas > R["fix_vacuum_min_cm2"] and not any(f["kind"] == "vacuum" for f in cur["items"]) and cl.get("air_trap"):
            c = cl["air_trap"][0]
            items.append({"id": "vacuum-air_trap-1", "kind": "vacuum", "defect": "air_trap", "label": "Gas porosity / blow hole",
                          "area_cm2": round(gas, 2), "at_mm": [float(v) for v in c["centre_mm"]],
                          "where": f"{gas:.1f} cm² in all (more than fix_vacuum_min_cm2 {R['fix_vacuum_min_cm2']:g})",
                          "fix": NAMES["vacuum"], "why": _why(pt, "vacuum", "Gas porosity"), "run_id": run["id"]})
    return {"part_id": part_id, "part_type": pt, "rev": rev, "run": run, "design_rev": design_rev(d.get("tool_inputs")),
            "next_design_rev": design_rev(d.get("tool_inputs")) + 1, "items": items, "left": left,
            "not_mould": _not_mould(pt, summ), "rules_are_examples": bool(R["is_example"])}


# ---------- decision 8: the FEA of the core insert with the squeeze pin bores, in the draft ----------

def _fea_state(part_id: int, rev: int, run_id) -> dict | None:
    """The last FEA check of the draft when it belongs to this tool design revision, Simulation 2 run and part data."""
    s = _FEA.get(part_id)
    if not s or s["design_rev"] != rev or s["run_id"] != run_id:
        return None
    from . import register                 # the same part data (a part number used again by a new part is not the same)
    return s if s.get("fp") == register._design_fingerprint(part_id, files=False) else None


def _fea_now(part_id: int, pick: list[dict]) -> dict:
    """The real FEA of the core insert(s) of the current tool design with the picked fixes drawn in (nothing stored)."""
    from . import fea, register
    from . import output_pack
    pt = output_pack.part_type(part_id)
    d, rev, designs = register.tool_designs(part_id)
    nxt = design_rev(d.get("tool_inputs")) + 1
    out = []
    for k, des in designs:
        des = dict(des, components=[copy.copy(c) for c in des["components"]], notes=list(des.get("notes") or []))
        out.append((k, apply_design(des, {"rev": nxt, "items": pick}, des.get("ops"), pt)))
    tr = register.tool_trace(part_id)
    jobs = fea.make_jobs(part_id, d, rev, out, tr, only=lambda des, c: c.name.startswith("Core insert"))
    if not jobs:
        raise FixError("No core insert to check in this mould design.")
    worst = None
    for job in jobs:
        if job[11] is not None:
            raise job[11]
        r = fea._solve_one(job)
        r.pop("_raw", None)
        r.pop("png", None)
        if worst is None or (not r.get("ok"), r["max_von_mises_mpa"]) > (not worst.get("ok"), worst["max_von_mises_mpa"]):
            worst = r
    return worst


def start_fea_check(part_id: int, ids: list[str] | None = None) -> dict:
    """Decision 8: the FEA of the core insert with the ticked squeeze pins drawn in, as a background job (sim job
    'mould_fix_fea'); the draft then shows it, and a failing squeeze pin is offered as a jet cooler instead."""
    from . import apart, register, sim_jobs
    p = propose(part_id)
    chosen = {i["id"] for i in p["items"]} if ids is None else set(ids)
    pick = [i for i in p["items"] if i["id"] in chosen and i["kind"] in FEA_KINDS]
    if not pick:
        raise FixError("No squeeze pin is ticked: no FEA needed in the draft.")
    state = {"design_rev": p["design_rev"], "run_id": p["run"]["id"], "ids": sorted(i["id"] for i in pick),
             "fp": register._design_fingerprint(part_id, files=False),
             "status": "running", "started": time.strftime("%Y-%m-%d %H:%M")}
    with _FEA_LOCK:
        _FEA[part_id] = state

    def work(progress):
        progress(5, f"FEA of the core insert with {len(pick)} squeeze pin bore(s)")
        try:
            r = apart.call("mould_fix", "_fea_now", part_id, pick)
            state["result"] = {"ok": bool(r.get("ok")), "insert": "core insert", "stress_mpa": r["max_von_mises_mpa"],
                               "limit_mpa": r["limit_stress_mpa"], "steel": r.get("steel") or "the insert steel",
                               "deflection_mm": r["max_deflection_mm"], "limit_mm": r["limit_deflection_mm"],
                               "seconds": r.get("seconds")}
            state["status"] = "done"
        except Exception as exc:  # noqa: BLE001 - shown in the draft; the approval stays blocked
            state["status"], state["error"] = "error", f"The FEA could not be made: {exc}"[:300]
        state["finished"] = time.strftime("%Y-%m-%d %H:%M")
        return None

    job = sim_jobs.start(part_id, "mould_fix_fea", work, register.user())
    state["job_id"] = job["id"]
    return {"job": job}


def _fea_view(part_id: int, p: dict, pick: list[dict]) -> dict:
    """What the draft shows of decision 8."""
    sq = sorted(i["id"] for i in pick if i["kind"] in FEA_KINDS)
    chk = _fea_state(part_id, p["design_rev"], p["run"]["id"])
    swapped = [i["id"] for i in p["items"] if i.get("replaces")]
    view = {"needed": bool(sq), "status": "not run", "ids": sq, "swapped": swapped}
    if chk:
        view |= {"status": chk["status"], "checked_ids": chk["ids"], "result": chk.get("result"), "error": chk.get("error"),
                 "job_id": chk.get("job_id")}
        if chk["status"] == "done" and chk["result"]["ok"] and set(sq) <= set(chk["ids"]):
            view["needed"] = False
        if chk["status"] == "done" and chk["result"]["ok"] is False:
            view["needed"] = bool(sq)
    if chk and chk["status"] == "done":
        r = chk["result"]
        view["text"] = (f"FEA of the core insert with the squeeze pin bores: {r['stress_mpa']:.0f} MPa against "
                        f"{r['limit_mpa']:.0f} MPa ({r['steel']}), bending {r['deflection_mm']:.3f} mm against {r['limit_mm']:g} mm - "
                        + ("Pass." if r["ok"] else "Fail: the squeeze pins are offered as jet coolers instead."))
    elif view["needed"]:
        view["text"] = "Squeeze pins are ticked: work out the FEA of the core insert with their bores before the approval."
    return view


def _why(pt: str, kind: str, label: str) -> str:
    return {
        "vent": f"{label}: the air has no way out here - a vent lets it out (no burn mark, the area fills).",
        "overflow": f"{label}: the last, cold and gassy metal arrives here - an overflow at the part edge takes it out of the casting.",
        "vacuum": "Gas porosity over a large area: a vacuum valve empties the die cavity of air before the shot.",
        "cooler": f"{label}: this thick area cools last - a {'jet cooler' if pt == 'die_casting' else 'bubbler'} under it cools the "
                  "steel there harder.",
        "squeeze": f"{label}: the hot spot solidifies after its feed path - a squeeze pin pushes metal into it after the fill.",
        "gate": (f"{label}: the metal fronts meet cold here - a second ingate at the nearest casting edge brings hot metal to it."
                 if pt == "foundry" else
                 f"{label}: the fronts meet round the insert - a gate at the part edge nearest the insert moves the meeting line."
                 if label.startswith("Weak weld line at an insert") else
                 f"{label}: the melt does not reach this area in time - a gate at the nearest part edge fills it."),
        # round R6
        "riser": f"{label}: the hot spot sets after its feed path - a riser on the casting top over it feeds it (modulus method).",
        "chill": f"{label}: below the parting plane no riser reaches this hot spot - a chill against the casting face sets it faster.",
        "preform": f"{label}: the preform is stretched too far here - a larger preform (diameter and length) stretches less.",
        "base_cooler": f"{label}: the thick base cools last and sets the cycle - a cooling channel in the base insert cools it faster.",
        "pin": f"{label}: the melt pressure on one side pushes the insert off its seat - holding pins / a magnet hold it.",
        "preheat": f"{label}: the cold insert freezes the melt round it - a pre-heated insert keeps the front hot.",
    }[kind]


def with_items(tool_inputs: dict | None, new: list[dict], by: str = "", note: str = "") -> dict:
    """The tool inputs with the new fixes added as the next tool design revision."""
    ti = dict(tool_inputs or {})
    cur = current(ti)
    rev = design_rev(ti) + 1
    keep = [{k: i[k] for k in KEEP + ("at_mm",) if k in i} | {"rev": rev} for i in new]
    hist = cur["history"] + [{"rev": rev, "by": by, "note": note.strip(), "fixes": [
        {k: i.get(k) for k in ("id", "kind", "label", "where", "area_cm2", "run_id")} for i in new]}]
    ti["mould_fix"] = {"rev": rev, "items": cur["items"] + keep, "history": hist[-50:]}
    return ti


# ---------- the panel: draft, cost impact, approval ----------

def plan(part_id: int, ids: list[str] | None = None) -> dict:
    """What the 'Fix mould design' panel shows: the draft (ticked = in the new revision), what is left after earlier fixes,
    what a mould change does not fix, and the tool cost before / after (the same calculation as the stored tool cost)."""
    from . import register
    p = propose(part_id)
    chosen = {i["id"] for i in p["items"]} if ids is None else set(ids)
    for i in p["items"]:
        i["ticked"] = i["id"] in chosen
    pick = [i for i in p["items"] if i["ticked"]]
    cost = {"basis": "Tool cost worked out with and without the ticked fixes (Mould & die database → BOM elements, EXAMPLE prices)."}
    if pick:
        d = register.part_detail(part_id, with_rm=False)
        try:
            before = register.tool_cost_if(part_id, {})
            after = register.tool_cost_if(part_id, {"tool_inputs": with_items(d.get("tool_inputs"), pick)})
            cost |= {"tool_before_inr": round(before, 2), "tool_after_inr": round(after, 2), "tool_change_inr": round(after - before, 2),
                     "tool_change_pct": round(100 * (after - before) / before, 2) if before else None}
        except Exception as exc:  # noqa: BLE001 - the draft is still shown; the cost follows after the approval
            cost["error"] = str(exc)[:200]
    return p | {"cost": cost, "changed": bool(pick), "fea_check": _fea_view(part_id, p, pick)}


def approve(part_id: int, ids: list[str] | None, note: str = "") -> dict:
    """Owner's decision 4: any logged-in user approves; the ticked fixes become tool design Rev n+1 (who / when / what kept
    for ever); the tool and part cost are worked out again; Simulation 2 and the later steps run again by themselves."""
    import time as _time

    from . import auth, register
    from . import projects_db as db
    if auth.server_mode() and not auth.current():
        raise FixError("Log in to approve a mould fix.")
    p = plan(part_id, ids)
    pick = [i for i in p["items"] if i["ticked"]]
    if not pick:
        raise FixError("Nothing ticked: no new tool design revision." + (" " + "; ".join(x["what"] + ": " + x["why"] for x in p["not_mould"])
                                                                         if p["not_mould"] else ""))
    if p["fea_check"]["needed"]:
        raise FixError("Squeeze pins are ticked: work out the FEA of the core insert with their bores first ('Check the FEA "
                       "of the squeeze pins'), or untick them.")
    d = register.part_detail(part_id, with_rm=False)
    who = register.user()
    ti = with_items(d.get("tool_inputs"), pick, who, note)
    new_rev = ti["mould_fix"]["rev"]
    register.update_part(part_id, {"tool_inputs": ti}, refresh=False)
    what = ", ".join(f"{i['fix'].lower()} ({i['label'].lower()})" for i in pick)
    try:
        cost = register.compute_tool(part_id, f"tool design Rev{new_rev:02d}: Fix mould design ({what})"[:300])
    except register.RegisterError as exc:
        cost = {"error": str(exc)}
    try:
        register.compute_piece(part_id, f"tool design Rev{new_rev:02d}: Fix mould design")
    except Exception:  # noqa: BLE001 - the part cost follows on its own when it cannot be made now
        pass
    record = {"by": who, "at": _time.strftime("%Y-%m-%d %H:%M"), "design_rev": new_rev, "from_design_rev": p["design_rev"],
              "run_id": p["run"]["id"], "fixes": [{k: i[k] for k in ("id", "fix", "label", "where", "area_cm2")} for i in pick],
              "unticked": [i["id"] for i in p["items"] if not i["ticked"]], "tool_before_inr": p["cost"].get("tool_before_inr"),
              "tool_after_inr": p["cost"].get("tool_after_inr"), "tool_cost_version": cost.get("version"), "note": note[:1000]}
    with db.engine().begin() as conn:
        register._log(conn, "part", part_id, "mould_fix_approved", record)
    try:                                   # decision 4: Simulation 2 and the later steps run again (stops at the first Fail)
        from . import step_runner
        step_runner.start(part_id, f"tool design Rev{new_rev:02d} (Fix mould design)")
    except Exception:  # noqa: BLE001 - the steps still show Out of date and run on the next look
        pass
    return {"approval": record}


def history(part_id: int) -> list[dict]:
    from sqlalchemy import and_, select

    from . import projects_db as db
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.history.c.detail).where(and_(db.history.c.entity == "part", db.history.c.entity_id == part_id,
                                                                   db.history.c.action == "mould_fix_approved"))
                            .order_by(db.history.c.id.desc())).all()
    return [dict(r[0] or {}) for r in rows]
