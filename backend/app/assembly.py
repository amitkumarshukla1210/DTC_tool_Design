"""Welded and assembled parts (roadmap stage 72a): joints, joining cost, line balancing and the assembly cost roll-up.

Every value is traceable:
    3D model of the assembly        joints found where parts touch (joint_detect.py): seams, laps, fasteners
    Typed / Excel joint list        replaces the 3D joints (each value traced as typed or as the Excel file)
    Mould & die database            Joining processes (speed, time per joint, machine, operators, consumable) and
                                    Joint rules (material pair + contact → process, pitch, sides)
    Master data → Machines, Rates   MHR (full trace), labour rate, consumable prices (process_unit / Joining: …)
    Master data → Parameters        part type assembly: tolerances, OEE, shifts, mark-ups, markup_on_children
    Cost formulas                   scope joining (one run per joint) and scope assembly (the roll-up)

The line: joints in sequence, a new station when the machine changes or the takt time is full; a joint longer than the takt
runs on stations in parallel. Cycle = slowest station. Station cost = (MHR + operators × labour rate) × parallel stations ×
line cycle ÷ 3600 (Parameters charge_idle_time = 1, a dedicated line), or × its own time (0, a shared shop).

Fixtures (stage 72b, fixture.py): one per station that holds parts, designed and costed from its BOM; a typed fixture
cost replaces them.

The assembly cost shows three figures: value-add (joining + consumables + fixture), roll-up (children + value-add) and the
full should-cost (roll-up + rejection, overhead, profit, packing, logistics; overhead and profit on the value-add only unless
markup_on_children = 1).
"""

from __future__ import annotations

import hashlib
import io
import json
import math

from . import costing_setup, master_data, mould_db, rate_engine, rates, register_setup
from .joining_items import ASSEMBLY_ITEMS, JOINING_ITEMS
from .trace import Trace

PART_TYPE = "assembly"
JOIN_SCOPE, ASSY_SCOPE = "joining", "assembly"
PROC_TABLE, RULE_TABLE = "joining_processes", "joint_rules"
EXAMPLE = "EXAMPLE (stage 72a) - replace with your shop's value"
RATE_CAT, RATE_REF = "process_unit", "Heat treatment (per kg)"
CONTACTS = ("seam", "butt", "lap", "fastener", "part", "assembly")
BASES = ("length", "count", "per_part", "per_assembly")
MATERIALS = ("metal_metal", "metal_plastic", "plastic_plastic", "any")

# code, name, group, mode, basis, machine, speed mm/min, s per joint, handling s, operators, consumable item, INR, description
PROCESSES = [
    ("mig_m", "MIG/MAG welding – manual", "welding", "manual", "length", "WELD-MIG-M", 350, 0, 20, 1,
     "Joining: MIG wire + gas (per m)", 14, "Fillet / butt seam, manual torch"),
    ("mig_r", "MIG/MAG welding – robotic", "welding", "robotic", "length", "WELD-MIG-R", 900, 0, 8, 0.5,
     "Joining: MIG wire + gas (per m)", 14, "Robot cell with positioner; one operator loads two cells"),
    ("tig_m", "TIG welding – manual", "welding", "manual", "length", "WELD-TIG-M", 150, 0, 25, 1,
     "Joining: TIG filler + argon (per m)", 22, "Thin sheet, stainless, aluminium"),
    ("tig_r", "TIG welding – robotic", "welding", "robotic", "length", "WELD-TIG-R", 350, 0, 10, 0.5,
     "Joining: TIG filler + argon (per m)", 22, "Robot TIG cell"),
    ("braze_m", "Brazing – manual torch", "welding", "manual", "length", "BRAZE-M", 200, 0, 20, 1,
     "Joining: brazing alloy + flux (per m)", 35, "Copper / brass joints, torch brazing"),
    ("braze_r", "Brazing – robotic / induction", "welding", "robotic", "length", "BRAZE-R", 500, 0, 8, 0.5,
     "Joining: brazing alloy + flux (per m)", 35, "Induction or robot torch brazing cell"),
    ("spot_m", "Spot welding – pedestal", "welding", "manual", "count", "WELD-SPOT-M", 0, 3, 15, 1,
     "Joining: spot electrode wear (per spot)", 0.12, "Resistance spot welds on laps; count = length ÷ pitch"),
    ("spot_r", "Spot welding – robotic", "welding", "robotic", "count", "WELD-SPOT-R", 0, 1.2, 8, 0.5,
     "Joining: spot electrode wear (per spot)", 0.12, "Robot spot gun"),
    ("proj_m", "Projection welding – manual", "welding", "manual", "count", "WELD-PROJ-M", 0, 4, 10, 1,
     "Joining: projection electrode wear (per weld)", 0.2, "Weld nuts / studs on a projection press"),
    ("proj_r", "Projection welding – robotic", "welding", "robotic", "count", "WELD-PROJ-R", 0, 2, 5, 0.5,
     "Joining: projection electrode wear (per weld)", 0.2, "Robot with nut feeder"),
    ("screw", "Screw / bolt (nutrunner)", "assembly", "manual", "count", "ASSY-SCREW", 0, 8, 2, 1, "", 0,
     "Fit and tighten; the screw itself is a bought-out BOM child"),
    ("rivet", "Riveting", "assembly", "manual", "count", "ASSY-RIVET", 0, 6, 2, 1, "", 0, "Blind / solid rivets"),
    ("clinch", "Clinching", "assembly", "manual", "count", "ASSY-CLINCH", 0, 4, 2, 1, "", 0, "Press clinch points on laps"),
    ("press_fit", "Press-fit", "assembly", "manual", "count", "ASSY-PRESS", 0, 10, 3, 1, "", 0, "Pins, bushes, bearings"),
    ("snap_fit", "Snap-fit / clip", "assembly", "manual", "count", "ASSY-BENCH", 0, 4, 1, 1, "", 0, "Plastic snaps and clips"),
    ("ultrasonic", "Ultrasonic welding (plastic)", "assembly", "manual", "count", "ASSY-US", 0, 3, 4, 1, "", 0,
     "Weld points on plastic seams; count = length ÷ pitch"),
    ("adhesive_m", "Adhesive / sealant bead – manual", "assembly", "manual", "length", "ASSY-BENCH", 150, 0, 10, 1,
     "Joining: adhesive / sealant (per m)", 18, "Bead from a hand gun"),
    ("adhesive_r", "Adhesive / sealant bead – robotic", "assembly", "robotic", "length", "ASSY-GLUE-R", 600, 0, 5, 0.3,
     "Joining: adhesive / sealant (per m)", 18, "Dispensing robot"),
    ("coil_winding", "Coil winding (armature / stator)", "assembly", "robotic", "count", "ASSY-WINDER", 0, 25, 5, 0.5, "", 0,
     "Automatic winder; count = coils; the copper wire itself is a BOM child"),
    ("crimping", "Wire crimping (terminal)", "assembly", "manual", "count", "ASSY-CRIMP", 0, 4, 2, 1, "", 0, "Crimp a terminal on a wire"),
    ("soldering", "Soldering / hot fusing", "assembly", "manual", "count", "ASSY-BENCH", 0, 6, 2, 1,
     "Joining: solder (per joint)", 0.3, "Wire to terminal / commutator hook"),
    ("balancing", "Rotor balancing", "final", "manual", "per_assembly", "BAL-M", 0, 20, 5, 1, "", 0,
     "Dynamic balancing of the rotor"),
    ("eol_test", "End-of-line test", "final", "manual", "per_assembly", "TEST-EOL", 0, 25, 5, 1, "", 0,
     "Electrical / functional test of the finished product"),
    ("stapling", "Upholstery stapling", "assembly", "manual", "count", "ASSY-BENCH", 0, 2, 0, 1,
     "Joining: staple (per staple)", 0.05, "Fabric / foam stapled to the frame"),
    ("upholstery", "Upholstery – fit cover and cushions", "final", "manual", "per_assembly", "ASSY-BENCH", 0, 900, 60, 2, "", 0,
     "Fit foam, fabric cover and cushions (two upholsterers)"),
    ("loading", "Load / position the parts", "assembly", "manual", "per_part", "ASSY-BENCH", 0, 5, 0, 1, "", 0,
     "Each child part picked and placed in the fixture (count = child part instances)"),
    ("labelling", "Labelling / marking", "final", "manual", "per_assembly", "ASSY-BENCH", 0, 6, 0, 1,
     "Joining: label (per piece)", 1.5, "Part label with code and date"),
    ("final_inspection", "Final inspection", "final", "manual", "per_assembly", "INSP-FINAL", 0, 30, 0, 1, "", 0,
     "Visual + gauge check of the assembly"),
]
PROC_COLS = ("code", "name", "process_group", "mode", "basis", "machine_id", "speed_mm_min", "time_per_joint_s", "handling_s",
             "operators", "consumable_item")
AUTO_ADD = ("loading", "labelling", "final_inspection")      # added to every 3D joint list (one row each)
# rule no, materials, contact, fastener kind, process, pitch mm (0 = by length / instances), sides, description
RULES = [
    (1, "metal_metal", "seam", "", "mig_m", 0, 2, "Steel edge on a face (T-joint): fillet seam both sides"),
    (2, "metal_metal", "lap", "", "spot_m", 40, 1, "Two sheets on each other: spot welds every 40 mm"),
    (3, "metal_plastic", "seam", "", "screw", 100, 1, "Metal to plastic: screws every 100 mm"),
    (4, "metal_plastic", "lap", "", "screw", 100, 1, "Metal to plastic: screws every 100 mm"),
    (5, "plastic_plastic", "seam", "", "ultrasonic", 30, 1, "Plastic seam: ultrasonic weld points every 30 mm"),
    (6, "plastic_plastic", "lap", "", "snap_fit", 60, 1, "Plastic faces: snaps every 60 mm"),
    (7, "any", "fastener", "rivet", "rivet", 0, 1, "Rivet: one per instance"),
    (8, "any", "fastener", "pin", "press_fit", 0, 1, "Pin / dowel: press-fit, one per instance"),
    (9, "any", "fastener", "clip", "snap_fit", 0, 1, "Clip: snap, one per instance"),
    (10, "any", "fastener", "", "screw", 0, 1, "Bolt / screw / stud: one per instance"),
    (11, "any", "seam", "", "mig_m", 0, 2, "Material not known: fillet seam both sides"),
    (12, "any", "lap", "", "spot_m", 40, 1, "Material not known: spot welds every 40 mm"),
    (13, "metal_metal", "butt", "", "mig_m", 0, 1, "Tube / bar end on a face: fillet weld all round (length = perimeter)"),
    (14, "plastic_plastic", "butt", "", "ultrasonic", 30, 1, "Plastic end on a face: ultrasonic weld points every 30 mm"),
    (15, "metal_plastic", "butt", "", "screw", 100, 1, "Metal to plastic end: screws every 100 mm"),
    (16, "any", "butt", "", "mig_m", 0, 1, "Material not known: fillet weld all round"),
]
RULE_COLS = ("rule_no", "materials", "contact", "fastener", "process", "pitch_mm", "sides", "description")
# machine id, name, process, kW, price INR, consumables INR/h
MACHINES = [
    ("WELD-MIG-M", "MIG/MAG welding set 400 A", "Welding", 12, 350000, 20),
    ("WELD-MIG-R", "Robotic MIG cell (robot + positioner)", "Welding", 18, 4500000, 60),
    ("WELD-TIG-M", "TIG welding set (AC/DC)", "Welding", 8, 250000, 20),
    ("WELD-TIG-R", "Robotic TIG cell", "Welding", 12, 5000000, 70),
    ("BRAZE-M", "Brazing torch station", "Welding", 2, 80000, 30),
    ("BRAZE-R", "Induction / robotic brazing cell", "Welding", 25, 3500000, 60),
    ("WELD-SPOT-M", "Pedestal spot welder 75 kVA", "Welding", 40, 600000, 20),
    ("WELD-SPOT-R", "Robotic spot welding cell", "Welding", 60, 6000000, 60),
    ("WELD-PROJ-M", "Projection welding press 100 kVA", "Welding", 50, 900000, 25),
    ("WELD-PROJ-R", "Robotic projection cell with nut feeder", "Welding", 60, 4000000, 50),
    ("ASSY-SCREW", "Assembly bench with DC nutrunner", "Assembly", 1, 300000, 10),
    ("ASSY-RIVET", "Riveting machine", "Assembly", 1.5, 250000, 10),
    ("ASSY-CLINCH", "Clinching press", "Assembly", 4, 600000, 15),
    ("ASSY-PRESS", "Servo press-fit press 5 t", "Assembly", 3, 800000, 12),
    ("ASSY-BENCH", "Manual assembly bench", "Assembly", 0.3, 50000, 3),
    ("ASSY-US", "Ultrasonic welder 20 kHz", "Assembly", 3, 700000, 15),
    ("ASSY-GLUE-R", "Dispensing robot (adhesive / sealant)", "Assembly", 3, 2500000, 40),
    ("INSP-FINAL", "Final inspection bench with gauges", "Assembly", 0.5, 150000, 5),
    ("ASSY-WINDER", "Automatic armature winding machine", "Assembly", 5, 1200000, 20),
    ("ASSY-CRIMP", "Bench crimping press with applicator", "Assembly", 0.75, 200000, 8),
    ("BAL-M", "Dynamic rotor balancing machine", "Assembly", 2, 800000, 10),
    ("TEST-EOL", "End-of-line motor test bench", "Assembly", 2, 1500000, 15),
]
PARAMETERS = {  # name: (value, unit, description)
    "contact_tol_mm": (0.05, "mm", "Joints from the 3D: faces closer than this touch"),
    "hole_clearance_mm": (1.0, "mm", "Joints from the 3D: a part in a hole with this clearance or less is a fastener"),
    "lap_min_width_mm": (10, "mm", "Joints from the 3D: a contact patch at least this wide is a lap, a narrower one a seam"),
    "fastener_max_volume_pct": (5, "%", "Joints from the 3D: a part in a hole up to this % of the other part's volume is a fastener"),
    "metal_min_density_g_cm3": (2.0, "g/cm³", "Joint rules: a material this dense or more is metal, else plastic"),
    "oee_pct": (85, "%", "Line OEE: share of the shift time the line makes good assemblies (takt time)"),
    "charge_idle_time": (1, "1 = yes", "1: every station is paid for the line cycle (dedicated line); 0: each station its own time"),
    "markup_on_children": (0, "1 = yes", "1: overhead and profit also on the child parts (their cost already holds their profit)"),
    "rejection_pct": (0.5, "%", "Assemblies scrapped (children included)"),
    "part_overhead_pct": (8, "%", "Overhead on the assembly value-add"),
    "rd_pct": (2, "%", "R&D / engineering recovered per piece, % of the cost before profit"),
}
FORMULAS = [  # scope, name, label, formula, unit, result, description
    (JOIN_SCOPE, "joint_time_s", "Joint time", "is_length * length_mm * sides / max(speed_mm_min, 1) * 60 + is_count * count * "
     "time_per_joint_s + handling_s", "s", 0, "Length ÷ speed (seams, beads) or count × time per joint, + handling"),
    (JOIN_SCOPE, "consumable_qty", "Consumable quantity", "is_length * length_mm * sides / 1000 + is_count * count", "", 0,
     "Metres of seam / bead, or joints / spots"),
    (JOIN_SCOPE, "consumable_cost", "Consumables", "consumable_qty * consumable_rate", "{cur}", 0, "Wire, gas, filler, electrodes, adhesive"),
    (JOIN_SCOPE, "work_cost", "Machine + operator for the joint time", "(mhr + operators * labour_rate) * joint_time_s / 3600",
     "{cur}", 0, "Work content of the joint (the line cost is per station)"),
    (JOIN_SCOPE, "joint_cost", "Joint cost (work content)", "work_cost + consumable_cost", "{cur}", 1, "Machine + operator + consumables"),
    (ASSY_SCOPE, "fixture_amortisation", "Fixture amortisation", "fixture_cost / max(lifetime_volume, 1)", "{cur}", 0,
     "Fixture cost ÷ assemblies over the programme"),
    (ASSY_SCOPE, "value_add", "Value-add (joining + consumables + fixture)", "joining_cost + consumables_cost + fixture_amortisation",
     "{cur}", 0, "Figure 1: the welding / assembly value-add"),
    (ASSY_SCOPE, "rollup_cost", "Roll-up (children + value-add)", "children_cost + value_add", "{cur}", 0,
     "Figure 2: child parts + value-add, no mark-up on the assembly"),
    (ASSY_SCOPE, "markup_base", "Base for overhead and profit", "value_add + markup_on_children * children_cost", "{cur}", 0,
     "Value-add (and the children when markup_on_children = 1)"),
    (ASSY_SCOPE, "rejection_cost", "Rejection", "rollup_cost * rejection_pct / (100 - rejection_pct)", "{cur}", 0,
     "Scrapped assemblies lose their children too"),
    (ASSY_SCOPE, "overhead", "Overhead", "markup_base * part_overhead_pct / 100", "{cur}", 0, "On the value-add"),
    (ASSY_SCOPE, "rd_cost", "R&D / engineering", "(rollup_cost + rejection_cost + overhead) * rd_pct / 100", "{cur}", 0,
     "R&D, design and validation recovered per piece (Parameters assembly / rd_pct)"),
    (ASSY_SCOPE, "before_profit", "Cost before profit", "rollup_cost + rejection_cost + overhead + rd_cost", "{cur}", 0, ""),
    (ASSY_SCOPE, "profit", "Profit", "(markup_base + overhead) * profit_pct / 100", "{cur}", 0, "On the value-add and its overhead"),
    (ASSY_SCOPE, "packing", "Packing", "before_profit * packing_pct / 100", "{cur}", 0, "Packing of the assembly"),
    (ASSY_SCOPE, "ex_works", "Ex-works price", "before_profit + profit + packing", "{cur}", 0, "Price at the supplier's gate"),
    (ASSY_SCOPE, "logistics", "Logistics to the plant", "total_weight_kg * transport_rate", "{cur}", 0, "Assembly weight × transport per kg"),
    (ASSY_SCOPE, "assembly_cost", "Landed cost per assembly", "ex_works + logistics", "{cur}", 1,
     "Figure 3: the full should-cost of the assembly, landed at the plant"),
]


class AssemblyError(ValueError):
    pass


# ---------- master data ----------

def _seed_rates() -> int:
    from .forging import _scaled
    from .material_grades import _approved, _has_rate
    refs = {r["country"]: r for r in _approved(RATE_CAT, RATE_REF)}
    base = refs.get("IN")
    n, done = 0, set()
    for *_x, item, inr, _desc in PROCESSES:
        if not item or not base or item in done:
            continue
        done.add(item)
        per = ("m" if "per m)" in item else "pc" if "per piece" in item else "spot" if "per spot" in item else
               "staple" if "per staple" in item else "joint" if "per joint" in item else "weld")
        for c, r in refs.items():
            if _has_rate(RATE_CAT, item, c):
                continue
            v = inr if c == "IN" else round(inr * r["value"] / base["value"], 3)
            rates.create({"category": RATE_CAT, "item": item, "country": c, "value": v, "unit": f"{r['currency']}/{per}",
                          "currency": r["currency"], "month": r["month"],
                          "source": f"EXAMPLE: INR {inr:g}/{per} scaled like '{RATE_REF}' - replace with your price", "is_example": True},
                         approve=True, origin="seed", approver="Example seed", system=True)
            n += 1
    for mid, _n, _p, _kw, price, cons in MACHINES:
        n += _scaled("machine_price", mid, price, "machine price", rates.current_month())
        n += _scaled("consumables", mid, cons, "per hour", rates.current_month())
    return n


def seed() -> dict:
    """Add the joining / assembly master data that is missing; existing rows are never changed. Idempotent."""
    out = {"parameters": 0, "processes": 0, "rules": 0, "machines": 0, "formulas": 0, "inputs": 0, "rates": 0}
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in PARAMETERS.items():
        if (PART_TYPE, k) not in have:
            sheets["Parameters"].append({"part_type": PART_TYPE, "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            out["parameters"] += 1
    if out["parameters"]:
        master_data.write(sheets)
    d = mould_db.tables()
    have = {r["code"] for r in d.get(PROC_TABLE, [])}
    rows = list(d.get(PROC_TABLE, []))
    for row in PROCESSES:
        if row[0] not in have:
            rows.append(dict(zip(PROC_COLS, row[:11])) | {"description": row[12], "is_example": True, "notes": EXAMPLE})
            out["processes"] += 1
    d[PROC_TABLE] = rows
    have = {r["rule_no"] for r in d.get(RULE_TABLE, [])}
    rows = list(d.get(RULE_TABLE, []))
    for row in RULES:
        if row[0] not in have:
            rows.append(dict(zip(RULE_COLS, row)) | {"is_example": True, "notes": EXAMPLE})
            out["rules"] += 1
    d[RULE_TABLE] = rows
    if out["processes"] or out["rules"]:
        mould_db.write(d)
    s = costing_setup.tables()
    have = {r["machine_id"] for r in s["machines"]}
    for mid, name, proc, kw, *_ in MACHINES:
        if mid not in have:
            s["machines"].append({"machine_id": mid, "name": name, "process": proc, "power_kw": kw, "load_factor_pct": 50,
                                  "floor_area_m2": 12 if "-R" in mid else 4, "life_years": 10, "residual_pct": 5, "maintenance_pct": 3,
                                  "tonnage_t": 0, "length_mm": 0, "width_mm": 0, "is_example": True,
                                  "notes": "EXAMPLE machine data (stage 72a welding / assembly) - replace with your machine"})
            out["machines"] += 1
    have = {(r["scope"], r["name"]) for r in s["cost_formulas"]}
    for scope, name, label, f, unit, res, desc in FORMULAS:
        if (scope, name) not in have:
            s["cost_formulas"].append({"scope": scope, "name": name, "label": label, "formula": f, "unit": unit, "is_result": bool(res),
                                       "description": desc})
            out["formulas"] += 1
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    money = ("mhr", "labour_rate", "consumable_rate", "children_cost", "joining_cost", "consumables_cost", "fixture_cost")
    rows = [(JOIN_SCOPE, k, v.split(" (")[0].split(":")[0], JOIN_SCOPE, "", k, k in money) for k, v in JOINING_ITEMS.items()]
    rows += [(ASSY_SCOPE, k, v.split(" (")[0].split(":")[0], "piece", "", k, k in money) for k, v in ASSEMBLY_ITEMS.items()]
    plabel = {"markup_on_children": ("Overhead and profit also on the children", "1 = yes"), "rejection_pct": ("Rejection", "%"),
              "part_overhead_pct": ("Overhead", "%"), "rd_pct": ("R&D / engineering", "%"), "packing_pct": ("Packing", "%")}
    rows += [(ASSY_SCOPE, k, lab, "parameter", "", k, False, unit) for k, (lab, unit) in plabel.items()]
    piece_rates = {r["variable"]: r for r in s["formula_inputs"] if r["scope"] == "piece" and r["source"] == "rate"}
    for k in ("profit_pct", "transport_rate"):
        if k in piece_rates:
            r = piece_rates[k]
            rows.append((ASSY_SCOPE, k, r["label"], "rate", r["category"], r["item"], bool(r["is_money"]), r.get("unit", "")))
    for row in rows:
        scope, var, label, source, cat, item, is_money = row[:7]
        unit = row[7] if len(row) > 7 else ""
        if (scope, var) not in have:
            s["formula_inputs"].append({"scope": scope, "variable": var, "label": label, "source": source, "category": cat,
                                        "item": item, "is_money": bool(is_money), "unit": unit})
            out["inputs"] += 1
    if out["machines"] or out["formulas"] or out["inputs"]:
        costing_setup.write(s)
    out["rates"] = _seed_rates()
    return out


def processes() -> dict:
    return {r["code"]: r for r in mould_db.tables().get(PROC_TABLE, [])}


def rules() -> list[dict]:
    return sorted(mould_db.tables().get(RULE_TABLE, []), key=lambda r: r["rule_no"])


def params() -> dict:
    return master_data.parameters(PART_TYPE)


def master_hash() -> str:
    setup = costing_setup.tables()
    data = {"formulas": [r for k in ("cost_formulas", "formula_inputs") for r in setup[k]
                         if r["scope"] in (JOIN_SCOPE, ASSY_SCOPE, "fixture", "mhr", "labour")],
            "fixture_parts": [r for r in mould_db.tables()["standard_parts"] if str(r.get("element") or "").startswith("Fixture")],
            "machines": setup["machines"], "grades": setup["labour_grades"], "parameters": params(),
            "processes": processes(), "rules": rules()}
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:12]


# ---------- children and joints ----------

def _density(material: str) -> float | None:
    for r in master_data.tables()["Materials"]:
        if r["material"] == material and r.get("density_g_cm3"):
            return float(r["density_g_cm3"])
    return None


def material_class(material: str, p: dict) -> str:
    rho = _density(material or "")
    if rho is None:
        return ""
    return "metal" if rho >= float(p.get("metal_min_density_g_cm3", 2.0)) else "plastic"


def children(d: dict) -> tuple[list[dict], str]:
    """Child parts with quantity: the BOM lines of one variant (most lines), else the 3D structure of the revision matched
    by name to the parts of the project."""
    by_var: dict = {}
    for c in d.get("children") or []:
        by_var.setdefault(c["variant"], {})
        by_var[c["variant"]][c["id"]] = by_var[c["variant"]].get(c["id"], 0) + c["quantity"]
    if by_var:
        var = max(by_var, key=lambda v: len(by_var[v]))
        return [{"part_id": pid, "quantity": q} for pid, q in by_var[var].items()], f"BOM of variant {var}"
    rev = next((r for r in d["revisions"] if r["id"] == d["current_revision_id"]), None) or {}
    struct = (rev.get("geometry") or {}).get("children") or []
    if not struct:
        return [], "no BOM lines and no 3D structure"
    from sqlalchemy import select

    from . import projects_db as db
    with db.engine().connect() as conn:
        parts = conn.execute(select(db.parts.c.id, db.parts.c.name).where(db.parts.c.project_id == d["project_id"])
                             .order_by(db.parts.c.id)).all()
    by_name: dict = {}
    for pid, name in parts:
        if pid != d["id"]:
            by_name.setdefault(name, pid)
    out, lost = [], []
    for name, q in struct:
        pid = by_name.get(name)
        if pid:
            out.append({"part_id": pid, "quantity": q})
        else:
            lost.append(name)
    note = f"3D structure of rev {d['rev']} (child names matched to the parts of project {d['project_code']})"
    if lost:
        note += f"; not registered: {', '.join(lost)}"
    return out, note


def _own_step(d: dict) -> str | None:
    from sqlalchemy import select

    from . import file_store
    from . import projects_db as db
    rev = next((r for r in d["revisions"] if r["id"] == d["current_revision_id"]), None)
    if not rev or not rev.get("file_id"):
        return None
    with db.engine().connect() as conn:
        row = conn.execute(select(db.files).where(db.files.c.id == rev["file_id"])).mappings().first()
    path = file_store.path_of(dict(row)) if row else None
    return str(path) if path and path.exists() else None


def _assembly_step(d: dict) -> tuple[str | None, str | None, str]:
    """(STEP file, sub-assembly name inside it or None, where it comes from). A sub-assembly has no 3D file of its own: the
    file of the assembly above it (up the where-used chain) holds it."""
    from sqlalchemy import select

    from . import projects_db as db
    from . import register
    own = _own_step(d)
    if own:
        return own, None, f"3D file of {d['part_code']} rev {d['rev']}"
    seen, todo = {d["id"]}, [d]
    while todo:
        cur = todo.pop(0)
        with db.engine().connect() as conn:
            ids = [r[0] for r in conn.execute(select(db.bom_lines.c.parent_part_id).where(db.bom_lines.c.child_part_id == cur["id"]))
                   if r[0] and r[0] not in seen]
            if not ids:             # no BOM lines: the assemblies of the project whose 3D structure names it
                q = (select(db.parts.c.id, db.revisions.c.geometry)
                     .join(db.revisions, db.revisions.c.id == db.parts.c.current_revision_id)
                     .where(db.parts.c.project_id == cur["project_id"], db.parts.c.is_assembly.is_(True)))
                ids = [pid for pid, g in conn.execute(q) if pid not in seen
                       and any(c[0] == cur["name"] for c in ((g or {}).get("children") or []))]
        for pid in dict.fromkeys(ids):
            seen.add(pid)
            up = register.part_detail(pid, with_rm=False)
            path = _own_step(up)
            if path:
                return path, d["name"], f"3D file of {up['part_code']} rev {up['rev']} (sub-assembly {d['name']} inside it)"
            todo.append(up)
    return None, None, ""


def _rule(materials: str, contact: str, fastener: str) -> dict | None:
    for r in rules():
        if r["contact"] != contact:
            continue
        if r["materials"] not in (materials, "any"):
            continue
        if r.get("fastener") and r["fastener"] != fastener:
            continue
        return r
    return None


def detected(d: dict, kids: list[dict] | None = None) -> dict:
    """Joints proposed from the assembly's 3D, with the process, count, length and sides from the Joint rules."""
    from . import joint_detect, register
    p = params()
    path, sub, where = _assembly_step(d)
    if not path:
        return {"joints": [], "note": "No 3D file holds this assembly: type the joints or upload the Excel joint list.",
                "error": True}
    try:
        found = joint_detect.find(path, None, p, sub)
    except joint_detect.JointError as exc:
        return {"joints": [], "note": str(exc), "error": True}
    kids = kids if kids is not None else children(d)[0]
    info = {}
    for k in kids:
        c = register.part_detail(k["part_id"], with_rm=False)
        info[c["name"]] = c
    procs = processes()
    out = []
    for j in found["joints"]:
        ma = material_class((info.get(j["a"]) or {}).get("material", ""), p)
        mb = material_class((info.get(j["b"]) or {}).get("material", ""), p)
        mats = "_".join(sorted([ma, mb])) if ma and mb else ""
        mats = {"metal_plastic": "metal_plastic", "metal_metal": "metal_metal", "plastic_plastic": "plastic_plastic"}.get(mats, "")
        r = _rule(mats, j["contact"], j["fastener"])
        if not r:
            out.append(j | {"process": "", "count": 0, "sides": 1, "rule": None})
            continue
        proc = procs.get(r["process"]) or {}
        if j["contact"] == "fastener":
            count = j["instances"]
        elif proc.get("basis") == "count" and r["pitch_mm"]:
            per = j["length_mm"] / max(j["instances"], 1)
            count = j["instances"] * max(1, math.ceil(per / r["pitch_mm"]))
        else:
            count = j["instances"]
        out.append(j | {"process": r["process"], "count": count, "sides": r["sides"] or 1, "rule": r["rule_no"],
                        "materials": mats or "not known"})
    n = len(out)
    instances = sum(k["quantity"] for k in kids) or len(found["parts"])
    for code in AUTO_ADD:
        if code in procs:
            n += 1
            basis = procs[code]["basis"]
            out.append({"id": f"J{n}", "a": d["name"], "b": "", "contact": "part" if basis == "per_part" else "assembly",
                        "fastener": "", "instances": 1, "length_mm": 0, "area_mm2": 0, "perimeter_mm": 0, "source": "3d",
                        "process": code, "count": instances if basis == "per_part" else 1, "sides": 1, "rule": None})
    return {"joints": out, "note": f"{where}: {found['note']}", "error": False}


def joints(d: dict, kids: list[dict] | None = None) -> tuple[list[dict], str]:
    """The joint list used: saved on the assembly (typed / Excel), else the 3D proposal."""
    saved = (d.get("piece_inputs") or {}).get("joints")
    if saved:
        return saved, "saved joint list (Joints tab)"
    det = detected(d, kids)
    return det["joints"], det["note"]


# ---------- the line ----------

def _child_cost(c: dict, cur: str, as_of: str, fx_cur: float) -> tuple[float | None, str, bool, float]:
    """(cost per piece in cur, where it comes from, is example, weight kg) of one child part."""
    from . import register
    sourcing = register_setup.sourcing().get(c["sourcing"] or "", {})
    weight = 0.0
    try:
        gt = register._geometry_trace(c["id"])[0]
        weight = (gt.value("total_weight") if "total_weight" in gt.nodes else gt.value("weight")) / 1000
    except Exception:  # noqa: BLE001 - no 3D / no density: weight 0, said in the trace
        weight = 0.0
    if c["is_assembly"] or (sourcing.get("is_costed", True) and c.get("piece_cost_inr") is not None and c["unit_price"] is None):
        vs = register.piece_versions(c["id"])
        if not vs:
            return None, f"{c['part_code']}: no part cost version", False, weight
        v = vs[0]
        tr = register.piece_trace(c["id"], v["version"])
        if c["is_assembly"]:
            weight = (tr.get("assembly") or {}).get("weight_kg", weight)
        return (v["piece_cost_inr"] / fx_cur, f"{c['part_code']} part cost version {v['version']} (rev {v['rev']}): INR "
                f"{v['piece_cost_inr']:,.4f}", bool(tr.get("is_example")), weight)
    if c["unit_price"] is not None:
        f_in = 1.0
        if (c["price_currency"] or "INR") != "INR":
            f_in = rates.lookup("forex", c["price_currency"], "", as_of)["value"]
        extra = ", ".join(x for x in (c.get("price_source"), c.get("price_month")) if x)
        return (c["unit_price"] * f_in / fx_cur, f"{c['part_code']} buy price {c['unit_price']:g} {c['price_currency'] or 'INR'}"
                + (f" ({extra})" if extra else ""), bool(c.get("price_is_example")), weight)
    return None, f"{c['part_code']}: no part cost and no buy price", False, weight


def run(part_id: int, country: str | None = None) -> dict:
    from . import register
    from .piece_cost import graft
    d = register.part_detail(part_id, with_rm=False)
    if not d["is_assembly"]:
        raise AssemblyError(f"{d['part_code']} is not an assembly.")
    p = params()
    country = (country or d["country"] or register_setup.settings()["default_country"]).upper()
    as_of = d["costing_month"] or rates.current_month()
    cur = next((c["currency"] for c in costing_setup.tables()["countries"] if c["code"] == country), "INR")
    fx_cur = 1.0 if cur == "INR" else rates.lookup("forex", cur, "", as_of)["value"]
    setup = costing_setup.tables()
    t = Trace(cur, (d.get("trace_overrides") or {}).get("piece"))
    typed = d.get("piece_inputs") or {}
    you = {"type": "user", "note": f"Typed on the assembly {d['part_code']} (Joints tab)"}
    reg = lambda note: {"type": "register", "note": note}  # noqa: E731
    mrow = lambda k: {"type": "master", "sheet": "Parameters", "row": f"assembly / {k}"}  # noqa: E731
    grade = p.get("operator_grade")
    if not grade:
        raise AssemblyError("Master data → Parameters has no 'operator_grade' (part type all or assembly).")

    # children
    kids, kid_note = children(d)
    if not kids:
        raise AssemblyError(f"{d['part_code']} has no child parts ({kid_note}): import the assembly into a variant BOM.")
    child_rows, missing_children, example_kids, weight = [], [], False, 0.0
    expr, kid_names = [], {}
    for i, k in enumerate(kids, start=1):
        c = register.part_detail(k["part_id"], with_rm=False)
        try:
            cost, where, ex, w = _child_cost(c, cur, as_of, fx_cur)
        except rates.RateMissing as exc:
            raise AssemblyError(str(exc)) from None
        if cost is None:
            missing_children.append(where)
            continue
        example_kids = example_kids or ex
        weight += w * k["quantity"]
        t.add_input(f"ch{i}:cost", f"{c['part_code']} · {c['name']}", cost, cur, reg(where) | ({"is_example": True} if ex else {}), money=True)
        t.add_input(f"ch{i}:qty", f"Quantity of {c['part_code']}", float(k["quantity"]), "pcs", reg(kid_note))
        expr.append(f"c{i} * q{i}")
        kid_names |= {f"c{i}": f"ch{i}:cost", f"q{i}": f"ch{i}:qty"}
        child_rows.append({"part_id": c["id"], "part_code": c["part_code"], "name": c["name"], "quantity": k["quantity"],
                           "process": c["process"] or "",
                           "cost": cost, "source": where, "is_example": ex, "weight_kg": w, "is_assembly": c["is_assembly"]})
    if missing_children:
        raise AssemblyError("Cost the child parts first: " + "; ".join(missing_children) + ".")
    t.compute("children_cost", "Child parts (Σ cost × quantity)", " + ".join(expr), cur, money=True,
              description=f"Children from the {kid_note}", names=kid_names)

    # joints: one formula run each (scope joining)
    jl, jnote = joints(d, kids)
    if not jl:
        raise AssemblyError(f"No joints: {jnote}")
    procs = processes()
    machines_used: dict = {}
    jrows, cons_names, missing = [], {}, []
    for i, j in enumerate(jl, start=1):
        proc = procs.get(j.get("process") or "")
        if not proc:
            raise AssemblyError(f"Joint {j.get('id', i)} ({j.get('a')} – {j.get('b')}): choose a joining process (Joints tab); "
                                f"'{j.get('process') or '(none)'}' is not in Mould & die database → Joining processes.")
        sub = Trace(cur)
        src_j = (you if j.get("source") == "typed" else
                 {"type": "user", "note": f"Excel joint list {j.get('file', '')}".strip()} if j.get("source") == "excel" else
                 {"type": "cad", "file": d.get("rev") and f"rev {d['rev']} 3D", "note": f"{j.get('contact')} between {j.get('a')} and "
                  f"{j.get('b')}" + (f" · Joint rule {j['rule']}" if j.get("rule") else "")})
        psrc = lambda c, proc=proc: {"type": "master", "sheet": "Mould & die database → Joining processes",  # noqa: E731
                                     "row": f"{proc['code']} / {c}", "is_example": proc.get("is_example")}
        names = {}
        add = lambda k, label, v, unit, src, money=False, sub=sub, names=names: (sub.add_input(f"in:{k}", label, float(v), unit, src, money),  # noqa: E731
                                                                                 names.__setitem__(k, f"in:{k}"))
        add("is_length", "Costed by length", 1.0 if proc["basis"] == "length" else 0.0, "", psrc("basis"))
        add("is_count", "Costed per joint", 0.0 if proc["basis"] == "length" else 1.0, "", psrc("basis"))
        add("length_mm", "Joint length", j.get("length_mm") or 0, "mm", src_j)
        add("sides", "Sides", j.get("sides") or 1, "", src_j)
        add("count", "Joints / spots / fasteners", j.get("count") or 0, "", src_j)
        add("speed_mm_min", "Travel speed", proc.get("speed_mm_min") or 0, "mm/min", psrc("speed_mm_min"))
        add("time_per_joint_s", "Time per joint", proc.get("time_per_joint_s") or 0, "s", psrc("time_per_joint_s"))
        add("handling_s", "Handling", proc.get("handling_s") or 0, "s", psrc("handling_s"))
        add("operators", "Operators", proc.get("operators") or 0, "", psrc("operators"))
        try:
            names["mhr"] = graft(sub, rate_engine.mhr(proc["machine_id"], country, as_of), "mhr:")
            names["labour_rate"] = graft(sub, rate_engine.labour_rate(grade, country, as_of), "lab:")
        except (rate_engine.EngineError, rates.RateError) as exc:
            raise AssemblyError(f"Joint {j.get('id', i)} ({proc['name']}): {exc}") from None
        if proc.get("consumable_item"):
            try:
                rate = rates.lookup(RATE_CAT, proc["consumable_item"], country, as_of)
                sub.add_rate("in:consumable_rate", f"Consumable: {proc['consumable_item']}", rate, money=True)
                names["consumable_rate"] = rate_engine._convert(sub, "in:consumable_rate", "Consumable", rate["currency"], cur, as_of)
            except rates.RateMissing as exc:
                missing.append(str(exc))
                add("consumable_rate", f"Consumable: {proc['consumable_item']}", 0, cur, {"type": "missing", "note": str(exc)}, True)
        else:
            add("consumable_rate", "Consumable", 0, cur, psrc("consumable_item") | {"note": "no consumable"}, True)
        try:
            res, _c, _o = rate_engine.evaluate_scope(sub, setup, JOIN_SCOPE, names, cur, as_of, inr=False)
        except rate_engine.EngineError as exc:
            raise AssemblyError(str(exc)) from None
        root = graft(t, sub.to_dict(res), f"j{i}:")
        t.nodes[root]["label"] = f"{j.get('id', f'J{i}')} {proc['name']}"
        cons_names[f"k{i}"] = f"j{i}:calc:consumable_cost"
        machines_used[proc["machine_id"]] = names["mhr"]
        jrows.append(j | {"n": i, "node": root, "time_node": f"j{i}:calc:joint_time_s", "time_s": t.value(f"j{i}:calc:joint_time_s"),
                          "cost": t.value(root), "consumable": t.value(f"j{i}:calc:consumable_cost"), "machine_id": proc["machine_id"],
                          "operators": float(proc.get("operators") or 0), "process_name": proc["name"],
                          "mhr_node": f"j{i}:{names['mhr']}", "lab_node": f"j{i}:{names['labour_rate']}",
                          "is_example": bool(proc.get("is_example"))})
    t.compute("consumables_cost", "Consumables of the joints", " + ".join(cons_names) or "0", cur, money=True, names=cons_names)

    # the line: takt, stations, cycle
    volume, vnote = register._annual_volume(d)
    vsrc = reg(vnote)
    if not volume:
        volume, vsrc = p.get("annual_volume"), mrow("annual_volume")
    years = d["programme_life_years"] or p.get("programme_years")
    for k in ("working_days", "shifts_per_day", "hours_per_shift", "oee_pct"):
        if not isinstance(p.get(k), (int, float)):
            raise AssemblyError(f"Master data → Parameters has no number '{k}' (part type all or assembly).")
        t.add_input(f"line:{k}", k.replace("_", " ").capitalize(), p[k], "%" if k == "oee_pct" else "", mrow(k))
    t.add_input("line:volume", "Annual volume", float(volume or 0), "pcs/year", vsrc)
    t.compute("line:takt_s", "Takt time", "working_days * shifts_per_day * hours_per_shift * 3600 * oee_pct / 100 / max(volume, 1)",
              "s", names={k: f"line:{k}" for k in ("working_days", "shifts_per_day", "hours_per_shift", "oee_pct", "volume")},
              description="Available seconds per year × OEE ÷ annual volume")
    takt = t.value("line:takt_s")
    stations: list[dict] = []
    for j in jrows:
        st = stations[-1] if stations else None
        if not st or st["machine_id"] != j["machine_id"] or st["time"] + j["time_s"] > takt:
            st = {"no": len(stations) + 1, "machine_id": j["machine_id"], "joints": [], "time": 0.0, "operators": 0.0,
                  "mhr_node": j["mhr_node"], "lab_node": j["lab_node"]}
            stations.append(st)
        st["joints"].append(j)
        st["time"] += j["time_s"]
        st["operators"] = max(st["operators"], j["operators"])
        j["station"] = st["no"]
    cyc_names = {}
    for st in stations:
        n = st["no"]
        tn = {f"t{x['n']}": x["time_node"] for x in st["joints"]}
        t.compute(f"st{n}:time", f"Station {n} work time", " + ".join(tn), "s", names=tn)
        t.compute(f"st{n}:parallel", f"Station {n} in parallel", "max(1, ceil(time / takt))", "",
                  names={"time": f"st{n}:time", "takt": "line:takt_s"}, description="A station longer than the takt runs in parallel")
        t.compute(f"st{n}:cycle", f"Station {n} cycle", "time / parallel", "s", names={"time": f"st{n}:time", "parallel": f"st{n}:parallel"})
        cyc_names[f"s{n}"] = f"st{n}:cycle"
    t.compute("line:cycle_s", "Line cycle (slowest station)", "max(" + ", ".join(cyc_names) + ")" if len(cyc_names) > 1 else
              next(iter(cyc_names)), "s", names=cyc_names)
    t.add_input("line:charge_idle", "Charge the line cycle at every station", float(p.get("charge_idle_time", 1)), "1 = yes",
                mrow("charge_idle_time"))
    cost_names = {}
    for st in stations:
        n = st["no"]
        t.add_input(f"st{n}:operators", f"Station {n} operators", st["operators"], "",
                    {"type": "master", "sheet": "Mould & die database → Joining processes", "row": "operators of its processes (largest)"})
        t.compute(f"st{n}:cost", f"Station {n} cost per assembly ({st['machine_id']})",
                  "(mhr + operators * labour_rate) * parallel * (charge * line_cycle + (1 - charge) * own_cycle) / 3600", cur, money=True,
                  names={"mhr": st["mhr_node"], "labour_rate": st["lab_node"], "operators": f"st{n}:operators",
                         "parallel": f"st{n}:parallel", "charge": "line:charge_idle", "line_cycle": "line:cycle_s",
                         "own_cycle": f"st{n}:cycle"})
        cost_names[f"s{n}"] = f"st{n}:cost"
    t.compute("joining_cost", "Joining (Σ station cost)", " + ".join(cost_names), cur, money=True, names=cost_names)
    t.compute("line:balance_pct", "Line balance", "(" + " + ".join(f"w{st['no']}" for st in stations) + ") / ("
              + " + ".join(f"p{st['no']}" for st in stations) + ") / cycle * 100", "%",
              names={**{f"w{st['no']}": f"st{st['no']}:time" for st in stations}, **{f"p{st['no']}": f"st{st['no']}:parallel" for st in stations},
                     "cycle": "line:cycle_s"}, description="Work time ÷ (stations × line cycle)")

    # the fixtures: one per station that holds parts (fixture.py), unless a fixture cost is typed
    from . import fixture as fixture_mod
    try:
        fixtures = fixture_mod.for_assembly(t, d, stations, child_rows, country, cur, as_of, setup, fx_cur)
    except (fixture_mod.FixtureError, rates.RateError) as exc:
        raise AssemblyError(f"Fixtures: {exc}") from None
    for f in fixtures:
        missing += f["missing"]
    fixture = typed.get("fixture_cost")
    if fixture is not None:
        fix_item = (float(fixture), cur, you | {"note": you["note"] + " - replaces the fixture rules"}, True)
    elif fixtures:
        fn = {f"f{f['no']}": f["node"] for f in fixtures}
        t.compute("fixtures_cost", "Fixtures (Σ station fixtures)", " + ".join(fn), cur, money=True, names=fn,
                  description="One fixture per station that holds parts, × copies for stations in parallel (Fixture tab)")
        fix_item = "fixtures_cost"
    else:
        fix_item = (0.0, cur, reg("No station holds parts (no welding / assembly joint between two parts): no fixture"), True)

    # the roll-up (scope assembly)
    items = {
        "children_cost": "children_cost", "joining_cost": "joining_cost", "consumables_cost": "consumables_cost",
        "fixture_cost": fix_item,
        "lifetime_volume": ((volume or 0) * (years or 0), "pcs", reg(f"{vnote} × {years} programme years"), False),
        "total_weight_kg": (weight, "kg", reg("Σ child weight × quantity (3D volume × density; sub-assemblies: their weight)"), False),
    }
    names = {}
    for inp in [r for r in setup["formula_inputs"] if r["scope"] == ASSY_SCOPE]:
        var, label, nid = inp["variable"], inp["label"] or inp["variable"], f"in:{inp['variable']}"
        if inp["source"] == "piece":
            v = items.get(inp["item"])
            if v is None:
                raise AssemblyError(f"{label}: '{inp['item']}' is not an assembly value.")
            if isinstance(v, str):
                nid = v
            else:
                t.add_input(nid, label, float(v[0]), v[1], v[2], money=v[3])
        elif inp["source"] == "parameter":
            if not isinstance(p.get(inp["item"]), (int, float)):
                raise AssemblyError(f"{label}: Master data → Parameters has no number '{inp['item']}' (part type assembly or all).")
            t.add_input(nid, label, p[inp["item"]], inp["unit"], mrow(inp["item"]))
        elif inp["source"] == "rate":
            try:
                rate = rates.lookup(inp["category"], inp["item"], country, as_of)
            except rates.RateMissing as exc:
                missing.append(str(exc))
                t.add_input(nid, label, 0, inp["unit"], {"type": "missing", "note": str(exc)}, money=bool(inp["is_money"]))
            else:
                t.add_rate(nid, label, rate, money=bool(inp["is_money"]))
                if inp["is_money"]:
                    nid = rate_engine._convert(t, nid, label, rate["currency"], cur, as_of)
        else:
            raise AssemblyError(f"Formula input '{var}' of scope assembly has source '{inp['source']}', which it cannot use.")
        names[var] = nid
    try:
        result, _components, order = rate_engine.evaluate_scope(t, setup, ASSY_SCOPE, names, cur, as_of)
    except (rate_engine.EngineError, rates.RateMissing) as exc:
        raise AssemblyError(str(exc)) from None
    except ZeroDivisionError:
        raise AssemblyError("An assembly formula divides by zero.") from None
    out = t.to_dict(result)
    first = stations[0]["machine_id"] if stations else ""
    out |= {"part_type": PART_TYPE, "country": country, "currency": cur, "as_of": as_of, "value": t.value(result),
            "value_inr": t.value("result:inr"), "missing": missing, "machine": first, "grade": grade,
            "revision": {"id": d["current_revision_id"], "rev": d["rev"]}, "rm_version": None, "tool_version": None,
            "steps": [{"name": r["name"], "node": f"calc:{r['name']}", "is_result": bool(r["is_result"])} for r in order],
            "inputs": [{"variable": k, "node": v} for k, v in names.items()], "post_processes": [], "core_out": None,
            "tool_summary": None}
    out["assembly"] = {
        "children": child_rows, "children_note": kid_note, "joints_note": jnote, "weight_kg": weight,
        "joints": [{k: v for k, v in j.items() if k not in ("mhr_node", "lab_node")} for j in jrows],
        "stations": [{"no": st["no"], "machine_id": st["machine_id"], "joints": [x["id"] for x in st["joints"]],
                      "time_s": t.value(f"st{st['no']}:time"), "parallel": t.value(f"st{st['no']}:parallel"),
                      "cycle_s": t.value(f"st{st['no']}:cycle"), "operators": st["operators"], "cost": t.value(f"st{st['no']}:cost"),
                      "node": f"st{st['no']}:cost"} for st in stations],
        "fixtures": [{k: f[k] for k in ("no", "node", "each", "total", "copies", "inr", "plate_kg", "is_example", "layout", "bom")}
                     for f in fixtures],
        "fixture_typed": fixture is not None, "fixture_cost": t.value(names["fixture_cost"]) if "fixture_cost" in names else None,
        "takt_s": takt, "cycle_s": t.value("line:cycle_s"), "balance_pct": t.value("line:balance_pct"), "annual_volume": volume,
        "figures": {"value_add": t.value("calc:value_add"), "rollup": t.value("calc:rollup_cost"), "ex_works": t.value("calc:ex_works"),
                    "full": t.value(result)},
    }
    jkey = [{k: j.get(k) for k in ("a", "b", "contact", "process", "length_mm", "count", "sides")} for j in jl]
    out["key"] = {"revision_id": d["current_revision_id"], "inputs": typed, "children": [[c["part_id"], c["quantity"],
                  round(c["cost"], 6)] for c in child_rows], "joints": hashlib.sha1(json.dumps(jkey, sort_keys=True).encode()).hexdigest()[:12],
                  "overrides": (d.get("trace_overrides") or {}).get("piece") or {}, "volume": volume,
                  "rates": sorted(x["id"] for x in out["rates_used"]), "as_of": as_of, "master": master_hash()}
    out["is_example"] = (any(x.get("is_example") for x in out["rates_used"]) or example_kids
                         or any(j["is_example"] for j in jrows) or any(f["is_example"] for f in fixtures))
    return out


# ---------- Excel joint list ----------

XL_COLS = ("Joint", "Part A", "Part B", "Contact", "Process", "Length mm", "Count", "Sides")


def excel_template(d: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    jl, _note = joints(d)
    wb = Workbook()
    ws = wb.active
    ws.title = "Joints"
    ws.append(XL_COLS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F2A44")
    for j in jl:
        ws.append([j.get("id"), j.get("a"), j.get("b"), j.get("contact"), j.get("process"), j.get("length_mm") or 0,
                   j.get("count") or 0, j.get("sides") or 1])
    dv = DataValidation(type="list", formula1='"' + ",".join(processes()) + '"', allow_blank=False)
    ws.add_data_validation(dv)
    dv.add(f"E2:E{max(len(jl) + 200, 200)}")
    for col, w in zip("ABCDEFGH", (8, 24, 24, 10, 16, 10, 8, 6)):
        ws.column_dimensions[col].width = w
    ws2 = wb.create_sheet("Processes")
    ws2.append(["Code", "Name", "Basis", "Machine", "Speed mm/min", "s per joint"])
    for r in processes().values():
        ws2.append([r["code"], r["name"], r["basis"], r["machine_id"], r["speed_mm_min"], r["time_per_joint_s"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def excel_read(content: bytes, file_name: str) -> list[dict]:
    from openpyxl import load_workbook
    try:
        ws = load_workbook(io.BytesIO(content), data_only=True)["Joints"]
    except Exception as exc:  # noqa: BLE001
        raise AssemblyError(f"The Excel file has no readable sheet 'Joints' ({exc}).") from None
    head = [str(c.value or "").strip() for c in ws[1]]
    if [h.lower() for h in head[:len(XL_COLS)]] != [h.lower() for h in XL_COLS]:
        raise AssemblyError(f"Sheet 'Joints' needs the columns {', '.join(XL_COLS)} (download the template).")
    procs = processes()
    out = []
    for i, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not any(v not in (None, "") for v in row[:8]):
            continue
        jid, a, b, contact, proc, length, count, sides = (list(row) + [None] * 8)[:8]
        if proc not in procs:
            raise AssemblyError(f"Joints row {i}: process '{proc}' is not in Mould & die database → Joining processes.")
        try:
            length, count, sides = float(length or 0), float(count or 0), float(sides or 1)
        except (TypeError, ValueError):
            raise AssemblyError(f"Joints row {i}: length, count and sides must be numbers.") from None
        if length < 0 or count < 0 or sides <= 0:
            raise AssemblyError(f"Joints row {i}: length and count must be 0 or more, sides more than 0.")
        out.append({"id": str(jid or f"J{len(out) + 1}"), "a": str(a or ""), "b": str(b or ""), "contact": str(contact or ""),
                    "process": proc, "length_mm": length, "count": count, "sides": sides, "source": "excel", "file": file_name})
    if not out:
        raise AssemblyError("The Excel joint list has no rows.")
    return out


# ---------- Joints tab ----------

def joints_view(part_id: int) -> dict:
    """The joint list used (saved, else the 3D proposal), the 3D proposal, the processes to choose from and the fixture cost."""
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    if not d["is_assembly"]:
        raise AssemblyError(f"{d['part_code']} is not an assembly.")
    kids = children(d)[0]
    det = detected(d, kids)
    saved = (d.get("piece_inputs") or {}).get("joints")
    procs = [{k: r.get(k) for k in ("code", "name", "process_group", "mode", "basis", "machine_id", "speed_mm_min", "time_per_joint_s",
                                     "is_example")} for r in processes().values()]
    return {"joints": saved or det["joints"], "saved": bool(saved), "detected": det["joints"], "detected_note": det["note"],
            "detect_error": det["error"], "processes": procs, "fixture_cost": (d.get("piece_inputs") or {}).get("fixture_cost"),
            "contacts": list(CONTACTS)}
