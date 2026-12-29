"""Mould / die tables in the costing database.

Holds the data that sizes a mould or die and builds its BOM:

    mould_bases     standard mould base / die holder sizes, plates, weight, cost
    tool_materials  tool steels and other tool materials: type, grade, density, rate per kg (India)
    bom_elements    BOM lines with formula rules for quantity, cost, weight, hours
    process_rates   machining and other process rates per hour (India values; other countries are in the rate library)
    process_unit_rates  heat treatment per kg, wire cut per cm², polishing per cm², painting per m², transport per kg, ...
    concept_rules   gate / runner / cooling / ejection / insert proposals (first rule that applies), and\n                    sizing_rules undercut_* thresholds for the concept analysis\n    simulation_rules  cooling / cycle, pressure / clamp formulas and map thresholds (roadmap stage 6)
    sizing_rules    walls and gaps that turn part size into insert size
    tool_processes  how each tool process is priced: machine hours (MHR + operators × labour rate), labour hours,
                    or a rate per unit (kg, cm², ...); its machine, labour grade, operators and cost group
    design_rules    detailed 3D tool design: clearances, fits, plate / pillar / screw sizes, tolerances, finish, shrinkage
    general_tolerances  ISO 2768-1 linear and angular general tolerances by class, printed on the tool drawings (stage 31)
    review_checklist  toolmaker review before the tool design is frozen (stage 43)
    process_windows / process_parameters  material temperature windows and the formulas of the process setting sheet (stage 34)
    flow_materials / flow_rules  material data and rules of the flow simulation (stage 39)
    mould_systems   gate, runner, overflow, ejection and cooling of the mould design worked out by formulas (stage 46)
    fit_tolerances  ISO 286 limits of the fits (H7, g6 …) by size: the tolerance of every fitted dimension (stage 32)
    time_parameters removal rates, set-up hours and shares that the BOM hour / amount rules use

Every row has an is_example flag: seeded placeholder values are 1 until you
replace them. The whole database can be exported to Excel and imported back.
"""

from __future__ import annotations

from . import costing_db, formula
from .table_set import TableSet, col

DEFAULT_PATH = costing_db.DEFAULT_PATH
PART_TYPES = ("plastic", "die_casting", "foundry", "sheet_metal", "eps", "blow", "machined", "fin", "forging")   # fin: heat-exchanger fin dies (stage 57)
CATEGORIES = ("made", "bought_out", "process")
# What a process rate is charged per (the unit of the rate in the library is "<currency>/<basis>").
BASES = ("kg", "cm²", "mm", "m²", "unit")
# How a tool process is priced (tool cost engine, roadmap stage 4).
PRICING = ("machine_hour", "labour_hour", "unit")
# Concept rules (roadmap stage 5): one proposal per topic, the first rule that applies.
TOPICS = ("gate", "runner", "cooling", "ejection", "insert")
COST_GROUPS = ("cutting", "machining", "polishing", "treatment", "assembly", "design", "trial")
# Bar stock shapes of machined parts (roadmap stage 37).
STOCK_SHAPES = ("round", "hex", "square", "flat", "plate")
# Machine of the try-out process: the smallest moulding / die-casting machine whose tonnage takes the clamp force.
BY_TONNAGE = "by tonnage"


class MouldDbError(ValueError):
    pass


def path():
    return costing_db.path()


TABLES = {
    "mould_bases": {"title": "Mould bases", "unique": ("part_type", "series", "size_code"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("series", "Series"),
        col("size_code", "Size code"),
        col("length_mm", "Length (mm)", "number"),
        col("width_mm", "Width (mm)", "number"),
        col("max_insert_length_mm", "Insert pocket L (mm)", "number"),
        col("max_insert_width_mm", "Insert pocket W (mm)", "number"),
        col("a_plate_mm", "A plate (mm)", "number"),
        col("b_plate_mm", "B plate (mm)", "number"),
        col("clamp_plates_mm", "Clamp plates, each (mm)", "number"),
        col("support_plate_mm", "Support plate (mm)", "number"),
        col("spacer_block_mm", "Spacer blocks (mm)", "number"),
        col("ejector_plates_mm", "Ejector plates (mm)", "number"),
        col("stack_height_mm", "Stack height (mm)", "number"),
        col("weight_kg", "Weight (kg)", "number"),
        col("cost", "Cost", "number"),
        col("material", "Plate material (grade from Tool materials)", "material", required=False),
        col("make", "Make", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "tool_materials": {"title": "Tool materials", "unique": ("code",), "columns": [
        col("code", "Steel / material"),
        col("material_type", "Material type", required=False),
        col("application", "Used for"),
        col("density_g_cm3", "Density (g/cm³)", "number"),
        col("rate_per_kg", "First set-up rate / kg (copy, not used: live price → Price master)", "number"),
        col("hardness", "Hardness"),
        col("make", "Make / mill (suggested)", required=False),
        col("allow_stress_mpa", "FEA allowed stress (MPa; blank = Design rules fea_allow_stress_mpa)", "number", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "bom_elements": {"title": "BOM elements", "unique": ("part_type", "element"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("element", "Element"),
        col("category", "Category", "category", CATEGORIES),
        col("quantity_rule", "Quantity rule", "formula"),
        col("unit_cost_rule", "Bought-out cost each (rule)", "formula"),
        col("material_code", "Material", "material"),
        col("weight_rule", "Weight each, kg (rule)", "formula"),
        col("process_code", "Process", "process"),
        col("hours_rule", "Hours each (rule)", "formula"),
        col("amount_rule", "Amount each, in the process unit (rule)", "formula", required=False),
        col("make", "Make (suggested brand / supplier)", required=False),
        col("std_part", "Standard part (default, code from Standard parts)", required=False),
        col("price_each_inr", "Price each, INR (default; replaces the calculated line)", "number", required=False),
        col("operations", "Sheet-metal dies: operations it belongs to (codes, comma-separated; blank = every die)", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    # Standard parts catalogue (roadmap stage 23): pick one on a BOM line; its price, currency and make are used.
    "standard_parts": {"title": "Standard parts", "unique": ("code",), "columns": [
        col("code", "Code"),
        col("part_number", "Part number (maker's catalogue no.)"),
        col("description", "Description"),
        col("element", "BOM element it fits (blank = any bought-out line)", required=False),
        col("make", "Make"),
        col("country", "Country of the price", required=False),
        col("currency", "Currency"),
        col("price", "Price each", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    # Grade suggestion (roadmap stage 23): the first rule (lowest order) of an element that applies gives its steel grade.
    "grade_rules": {"title": "Grade rules", "unique": ("part_type", "element", "step"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("element", "BOM element"),
        col("step", "Order", "number"),
        col("condition", "Applies when (rule)", "formula"),
        col("material_contains", "Part material contains (comma-separated; blank = any)", required=False),
        col("material_code", "Suggested grade", "material"),
        col("reason", "Reason shown"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "process_rates": {"title": "Process rates", "unique": ("code",), "columns": [
        col("code", "Process"),
        col("description", "Description"),
        col("rate_per_hour", "First set-up rate / hour (copy, not used: live price → Rates)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "process_unit_rates": {"title": "Process rates by unit", "unique": ("code",), "columns": [
        col("code", "Process"),
        col("description", "Description"),
        col("basis", "Charged per", "basis", BASES),
        col("india_rate", "First set-up rate (copy, not used: live price → Rates)", "number"),
        col("min_charge", "Minimum charge per job (India)", "number", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "sizing_rules": {"title": "Sizing rules", "unique": ("part_type", "parameter"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("parameter", "Parameter"),
        col("value", "Value", "number"),
        col("unit", "Unit"),
        col("description", "Description"),
        col("is_example", "Example", "bool"),
    ]},
    "concept_rules": {"title": "Concept rules", "unique": ("part_type", "topic", "step"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("topic", "Topic", "topic", TOPICS),
        col("step", "Order", "number"),
        col("condition", "Applies when (rule)", "formula"),
        col("proposal", "Proposal"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "simulation_rules": {"title": "Simulation rules", "unique": ("part_type", "name"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("step", "Order", "number"),
        col("name", "Name"),
        col("formula", "Formula", "formula"),
        col("unit", "Unit"),
        col("label", "Meaning"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "sheet_materials": {"title": "Sheet materials", "unique": ("material",), "columns": [
        col("material", "Material (Materials sheet)"),
        col("shear_mpa", "Shear strength (MPa)", "number"),
        col("tensile_mpa", "Tensile strength (MPa)", "number"),
        col("yield_mpa", "Yield strength (MPa)", "number"),
        col("e_gpa", "Young's modulus (GPa)", "number"),
        col("min_bend_r_factor", "Min inside bend radius (× thickness)", "number"),
        col("min_hole_factor", "Min hole diameter (× thickness)", "number"),
        col("ldr", "Limiting drawing ratio", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "sheet_operations": {"title": "Sheet operations", "unique": ("code",), "columns": [
        col("seq", "Order", "number"),
        col("code", "Code"),
        col("name", "Operation"),
        col("condition", "Applies when (rule)", "formula"),
        col("force_t", "Force, tonnes (rule)", "formula"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "sheet_rules": {"title": "Sheet rules", "unique": ("name",), "columns": [
        col("step", "Order", "number"),
        col("name", "Name"),
        col("formula", "Formula", "formula"),
        col("unit", "Unit"),
        col("label", "Meaning"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "sheet_checks": {"title": "Sheet checks", "unique": ("name",), "columns": [
        col("name", "Check"),
        col("condition", "Problem when (rule)", "formula"),
        col("message", "Message ({name} fills in a value)"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    # crack checks per feature (roadmap stage 76, crack_check.py)
    "sheet_formability": {"title": "Sheet formability", "unique": ("material",), "columns": [
        col("material", "Material (Sheet materials)"),
        col("n_value", "Strain-hardening exponent n", "number"),
        col("r_value", "Plastic anisotropy r (Lankford)", "number"),
        col("elongation_pct", "Total elongation A80 (%)", "number"),
        col("hole_expansion_pct", "Hole expansion limit λ (%)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "crack_rules": {"title": "Crack rules", "unique": ("feature",), "columns": [
        col("feature", "Feature: bend, draw, corner, flange, hole or lip", "text", ("bend", "draw", "corner", "flange", "hole", "lip")),
        col("label", "What is checked"),
        col("value_formula", "Value (strain or length needed)", "formula"),
        col("limit_formula", "Limit (same unit)", "formula"),
        col("unit", "Unit"),
        col("message", "Message when amber / red ({value}, {limit} and the inputs fill in)", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "strip_rules": {"title": "Strip rules", "unique": ("name",), "columns": [
        col("step", "Order", "number"),
        col("name", "Name"),
        col("formula", "Formula", "formula"),
        col("unit", "Unit"),
        col("label", "Meaning"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "hs_codes": {"title": "HS codes", "unique": ("scope", "part_type"), "columns": [
        col("scope", "Of", "scope_of", ("tool", "part")),
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("hs_code", "HS code (duty and IGST rates use it)"),
        col("description", "Description"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "import_sources": {"title": "Imported items", "unique": ("kind", "item"), "columns": [   # R6 part 3
        col("kind", "What (raw material, tool steel, standard part, mould base)", "import_kind",
            ("raw_material", "tool_steel", "standard_part", "mould_base")),
        col("part_type", "Part type (raw material only: only for this part type; blank = any)", "part_type", ("",) + PART_TYPES, required=False),
        col("item", "Item (material / steel code / standard part code / mould base series)"),
        col("bought_from", "Bought from (country code; IN = local)"),
        col("supplier", "Supplier (for its own anti-dumping rate; blank = all suppliers)", required=False),
        col("hs_code", "HS code (duty, anti-dumping duty and IGST rates use it)"),
        col("weight_kg", "Weight each, kg (standard parts: freight and per-kg duty; blank = 0)", "number", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "update_rules": {"title": "Update rules", "unique": ("category",), "columns": [
        col("category", "Rate category (rate library)"),
        col("series", "Index series"),
        col("enabled", "Propose each month", "bool"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "tool_processes": {"title": "Tool processes", "unique": ("code",), "columns": [
        col("code", "Process"),
        col("pricing", "Priced by", "pricing", PRICING),
        col("cost_group", "Cost group", "cost_group", COST_GROUPS),
        col("machine_id", "Machine (Machines sheet)", required=False),
        col("labour_grade", "Labour grade", required=False),
        col("operators", "Operators per machine", "number", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes"),
    ]},
    "time_parameters": {"title": "Process time parameters", "unique": ("part_type", "parameter"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("parameter", "Parameter"),
        col("value", "Value", "number"),
        col("unit", "Unit"),
        col("description", "Description"),
        col("is_example", "Example", "bool"),
    ]},
    "design_rules": {"title": "Design rules", "unique": ("part_type", "parameter"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("parameter", "Parameter"),
        col("value", "Value (number)", "number", required=False),
        col("text", "Value (text: fit, tolerance, finish, note)", required=False),
        col("unit", "Unit", required=False),
        col("description", "Description"),
        col("is_example", "Example", "bool"),
    ]},
    "general_tolerances": {"title": "General tolerances", "unique": ("tol_class", "kind", "from_mm"), "columns": [
        col("tol_class", "Class (f, m, c, v of ISO 2768-1)", "text", ("f", "m", "c", "v")),
        col("kind", "linear (± mm by nominal size) or angular (± arc minutes by shorter leg)", "text", ("linear", "angular")),
        col("from_mm", "From size (mm, over)", "number"),
        col("to_mm", "To size (mm, up to and including)", "number"),
        col("value", "± value (mm for linear, arc minutes for angular)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "review_checklist": {"title": "Review checklist", "unique": ("part_type", "item"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("step", "Order", "number"),
        col("item", "Checklist point"),
        col("rule", "Check formula (blank = signed by the toolmaker)", "formula", required=False),
        col("message", "Message when the check fails", required=False),
        col("blocking", "Blocks freezing the tool design", "bool"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "process_windows": {"title": "Process windows", "unique": ("material",), "columns": [
        col("material", "Material (Master data → Materials)"),
        col("melt_c", "Melt / metal / pour / preform temperature (°C)", "number"),
        col("melt_min_c", "Lowest (°C)", "number"),
        col("melt_max_c", "Highest (°C)", "number"),
        col("mould_c", "Mould / die / water temperature (°C)", "number"),
        col("mould_min_c", "Lowest (°C)", "number"),
        col("mould_max_c", "Highest (°C)", "number"),
        col("eject_c", "Part temperature at ejection (°C)", "number"),
        col("dry_c", "Drying temperature (°C, 0 = none)", "number"),
        col("dry_h", "Drying time (h)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "process_parameters": {"title": "Process parameters", "unique": ("part_type", "name"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("step", "Order", "number"),
        col("name", "Name"),
        col("formula", "Value (formula)", "formula"),
        col("min_formula", "Lowest (formula)", "formula", required=False),
        col("max_formula", "Highest (formula)", "formula", required=False),
        col("unit", "Unit", required=False),
        col("label", "Setting (or the warning text of a risk row)"),
        col("why", "Why", required=False),
        col("kind", "Kind (parameter or risk)", "text", ("parameter", "risk")),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "fit_tolerances": {"title": "Fit tolerances", "unique": ("fit", "from_mm"), "columns": [
        col("fit", "Tolerance class of ISO 286 (H7, H6, g6, h6, k6, m6 …)"),
        col("from_mm", "From size (mm, over)", "number"),
        col("to_mm", "To size (mm, up to and including)", "number"),
        col("upper_um", "Upper deviation (µm, with sign: +15, -7, 0)"),
        col("lower_um", "Lower deviation (µm, with sign)"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # machined parts (roadmap stage 37)
    "stock_sizes": {"title": "Stock sizes", "unique": ("shape", "size_mm", "width_mm"), "columns": [
        col("shape", "Shape (round, hex, square, flat bar; plate = cut to the part's width)", "text", STOCK_SHAPES),
        col("size_mm", "Size (mm): diameter, across flats, side or thickness", "number"),
        col("width_mm", "Width (mm): flat bar width; 0 for round, hex, square and plate", "number"),
        col("section_factor", "Section factor: cross-section ÷ (size × width); round 0.7854, hex 0.866, others 1", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "machining_data": {"title": "Machining data", "unique": ("material",), "columns": [
        col("material", "Material (Master data → Materials, machined)"),
        col("turn_rough_cm3_min", "Rough turning removal (cm³/min)", "number"),
        col("mill_rough_cm3_min", "Rough milling removal (cm³/min)", "number"),
        col("finish_cm2_min", "Finish machining (cm² of surface / min)", "number"),
        col("drill_mm_min", "Drilling feed (mm / min)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # forged parts (roadmap stage 71a)
    "forging_processes": {"title": "Forging processes", "unique": ("process",), "columns": [
        col("process", "Process code (Part register setup → Processes, part type forging)"),
        col("name", "Name"),
        col("heated", "Billet heated (1) or cold (0)", "number"),
        col("flash", "Die makes flash (1) or not (0)", "number"),
        col("shape_factor", "Shape factor of the forging force (closed die 6-10, cold 2.5-3.5, open die 1.2-2)", "number"),
        col("sequence", "Press stations in order, comma separated (blocker, fullering and piercing are added by the rules)"),
        col("pierce_station", "Holes through along the stroke are pierced (1) or not (0)", "number"),
        col("blocker_fill_max", "Blocker die when the fill ratio is below this (0 = never)", "number"),
        col("fuller_ld_min", "Fullering / rolling when L/D is at least this (0 = never)", "number"),
        col("stroke_s", "Time per press station (s)", "number"),
        col("handling_s", "Handling per part (s): transfer, lubrication, inspection", "number"),
        col("machine_process", "Machines process of the presses (Master data → Machines)"),
        col("die_life_factor", "Die life × this (the Forging data die life is for hot closed dies)", "number"),
        col("impression_dies", "Impression dies (1) or flat dies (0)", "number"),
        col("machining_allowance_mm", "Machining stock on machined faces (mm)", "number"),
        col("draft_allowance_pct", "Draft and radius allowance (% of the machined part volume)", "number"),
        col("flash_overfill_pct", "Flash gutter overfill (% of the forging weight)", "number"),
        col("oee_pct", "OEE of the forging line (%)", "number"),
        col("min_web_mm", "Thinnest wall / web the process forges (mm)", "number"),
        col("stroke_axis", "Press stroke: largest_area (across the largest projected area, parting plane) or length (along the part)",
            "text", ("largest_area", "length")),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "forging_data": {"title": "Forging data", "unique": ("material",), "columns": [
        col("material", "Material (Master data → Materials, forging)"),
        col("hot_flow_mpa", "Flow stress at forging temperature (MPa)", "number"),
        col("cold_flow_mpa", "Flow stress cold (MPa)", "number"),
        col("forging_temp_c", "Forging temperature (°C)", "number"),
        col("scale_loss_pct", "Scale loss when heated (% of the billet)", "number"),
        col("heating_kwh_kg", "Heating energy (kWh per kg of billet, induction)", "number"),
        col("die_life_parts", "Die life of a hot closed die (parts per die, before resinking)", "number"),
        col("forgeability", "Forgeability 1 (easy) - 5 (hard)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # post processes of a part (roadmap stage 71c): trimming, deflashing, drilling, tapping, heat treatment, plating ... (post_process.py)
    "post_processes": {"title": "Post processes", "unique": ("code",), "columns": [
        col("code", "Code"), col("name", "Name"),
        col("part_types", "Part types it is offered for (comma list, or all)"),
        col("basis", "Cost basis: machine_time, per_kg_net, per_dm2 or per_piece", "text", ("machine_time", "per_kg_net", "per_dm2", "per_piece")),
        col("machine_id", "Machine (Master data → Machines) for machine_time", required=False),
        col("cycle_s", "Cycle (s) per part, per hole or per batch", "number"),
        col("parts_per_cycle", "Parts per cycle (batch processes; else 1)", "number"),
        col("operators", "Operators per machine", "number"),
        col("qty_from", "Quantity: one, or holes (drilled holes of the 3D)", "text", ("one", "holes")),
        col("rate_item", "Rate library item (category process_unit) for per kg / dm² / piece", required=False),
        col("description", "What it is", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # welding and assembly (roadmap stage 72a): joining processes and the rules that pick them for a joint (assembly.py)
    "joining_processes": {"title": "Joining processes", "unique": ("code",), "columns": [
        col("code", "Code"), col("name", "Name"),
        col("process_group", "Group: welding, assembly or final", "text", ("welding", "assembly", "final")),
        col("mode", "manual or robotic", "text", ("manual", "robotic")),
        col("basis", "Cost basis: length (mm ÷ speed), count (per joint), per_part, per_assembly", "text",
            ("length", "count", "per_part", "per_assembly")),
        col("machine_id", "Machine (Master data → Machines)"),
        col("speed_mm_min", "Travel speed (mm/min) for basis length", "number"),
        col("time_per_joint_s", "Time per joint / spot / fastener / part (s)", "number"),
        col("handling_s", "Handling per joint row (s)", "number"),
        col("operators", "Operators at the machine (a robot cell may need 0.5)", "number"),
        col("consumable_item", "Consumable (Rates → process_unit item), per m or per joint", required=False),
        col("description", "What it is", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "joint_rules": {"title": "Joint rules", "unique": ("rule_no",), "columns": [
        col("rule_no", "Rule no (first matching rule wins)", "number"),
        col("materials", "Material pair: metal_metal, metal_plastic, plastic_plastic or any", "text",
            ("metal_metal", "metal_plastic", "plastic_plastic", "any")),
        col("contact", "Contact from the 3D: seam, butt, lap or fastener", "text", ("seam", "butt", "lap", "fastener")),
        col("fastener", "Fastener kind: screw, rivet, pin, clip (blank = any)", required=False),
        col("process", "Joining process (code)"),
        col("pitch_mm", "Pitch (mm) for count processes on a seam / lap (count = length ÷ pitch); 0 = one per instance", "number"),
        col("sides", "Sides welded", "number"),
        col("description", "What it means", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # Shrinkage per material (shrinkage.py): part value > this table > Design rules
    "material_shrinkage": {"title": "Material shrinkage", "unique": ("part_type", "material"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("material", "Material (Master data → Materials)"),
        col("shrinkage_pct", "Shrinkage % (blank = the Design rule of the process is used)", "optnumber", required=False),
        col("min_pct", "Min %", "optnumber", required=False),
        col("max_pct", "Max %", "optnumber", required=False),
        col("flow_pct", "Along the flow % (optional, shown only)", "optnumber", required=False),
        col("cross_pct", "Across the flow % (optional, shown only)", "optnumber", required=False),
        col("source", "Source (datasheet, trial)", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # Flow simulation (roadmap stage 39): material data of the solver and its rules per part type
    "flow_materials": {"title": "Flow materials", "unique": ("material",), "columns": [
        col("material", "Material (Master data → Materials)"),
        col("family", "Family (plastic, metal, eps, pet)", "text", ("plastic", "metal", "eps", "pet")),
        col("viscosity_pa_s", "Plastic: viscosity at the melt temperature and the reference shear rate (Pa·s)", "number", required=False),
        col("shear_index_n", "Plastic: power-law index n (shear thinning, 0.2–1)", "number", required=False),
        col("ref_shear_1_s", "Plastic: reference shear rate (1/s)", "number", required=False),
        col("diffusivity_mm2_s", "Thermal diffusivity (mm²/s)", "number", required=False),
        col("no_flow_c", "No-flow (plastic) / minimum flow (metal) temperature (°C)", "number", required=False),
        col("solidus_c", "Metal: solidus (°C)", "number", required=False),
        col("liquidus_c", "Metal: liquidus (°C)", "number", required=False),
        col("chvorinov_s_mm2", "Metal: Chvorinov B, t = B·M² (s/mm²); EPS: cooling s per mm² of wall", "number", required=False),
        col("nadca_k_s_mm", "Die casting: NADCA fill-time factor K (s/mm)", "number", required=False),
        col("nadca_z_c_pct", "Die casting: NADCA Z (°C per % solid)", "number", required=False),
        col("shrinkage_pct", "Shrinkage (%) - not used, see Material shrinkage", "number", required=False),
        col("modulus_mpa", "Elastic modulus (MPa)", "number", required=False),
        col("max_shear_1_s", "Plastic: highest shear rate allowed (1/s)", "number", required=False),
        col("bead_mm", "EPS: bead diameter (mm)", "number", required=False),
        col("stretch_max", "PET: highest total stretch ratio", "number", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "flow_rules": {"title": "Flow rules", "unique": ("part_type", "name"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("step", "Order", "number"),
        col("name", "Name"),
        col("formula", "Formula", "formula"),
        col("unit", "Unit", required=False),
        col("label", "Meaning"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # Mould systems (roadmap stage 46): gate, runner, overflow, ejection and cooling worked out by formulas, in order
    "mould_systems": {"title": "Mould systems", "unique": ("part_type", "name"), "columns": [
        col("part_type", "Part type", "part_type", PART_TYPES),
        col("step", "Order", "number"),
        col("system", "System (gate, overflow, ejection, cooling, feed)", "text", ("gate", "overflow", "ejection", "cooling", "feed")),
        col("name", "Name (used by the rows after it)"),
        col("formula", "Value (formula); a check row: ok when true", "formula"),
        col("unit", "Unit", required=False),
        col("label", "Meaning (or the warning of a check row)"),
        col("why", "Why", required=False),
        col("kind", "Kind (value or check)", "text", ("value", "check")),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    # Fin dies (roadmap stage 57): the stations each fin pattern adds, and the fin press line data per fin press
    "fin_patterns": {"title": "Fin patterns", "unique": ("pattern",), "columns": [
        col("pattern", "Pattern (plain, louver, slit, wavy, ...)"),
        col("name", "Name"),
        col("draw_steps", "Draw steps", "number"),
        col("iron_stations", "Ironing stations", "number"),
        col("louver_stations", "Louver stations", "number"),
        col("slit_stations", "Slit stations", "number"),
        col("wave_stations", "Wave stations", "number"),
        col("rippled_cutoff", "Rippled cut-off (1 = yes)", "number"),
        col("spm_factor", "Press speed factor (× plain)", "number"),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
    "fin_presses": {"title": "Fin presses", "unique": ("machine_id",), "columns": [
        col("machine_id", "Machine ID / model (Machines)"),
        col("default_press", "Default press (yes for one)", "bool"),
        col("capacity_kn", "Capacity (kN)", "number"),
        col("stroke_mm", "Slide stroke (mm)", "number"),
        col("spm_min", "SPM min", "number"),
        col("spm_max", "SPM max", "number"),
        col("die_height_min_mm", "Die height min (mm)", "number"),
        col("die_height_max_mm", "Die height max (mm)", "number"),
        col("slide_lift_mm", "Slide lifting height (mm)", "number", required=False),
        col("slide_l_mm", "Slide size L (mm)", "number", required=False),
        col("slide_w_mm", "Slide size W (mm)", "number", required=False),
        col("table_l_mm", "Table size L (mm)", "number"),
        col("table_w_mm", "Table size W (mm)", "number"),
        col("max_foil_width_mm", "Max material (foil) width (mm)", "number"),
        col("feed_length_mm", "Sucking / feed length (mm)", "number", required=False),
        col("coil_id_min_mm", "Coil inner Ø min (mm)", "number", required=False),
        col("coil_id_max_mm", "Coil inner Ø max (mm)", "number", required=False),
        col("coil_od_max_mm", "Coil outer Ø max (mm)", "number"),
        col("motor_kw", "Main motor (kW)", "number", required=False),
        col("machine_l_mm", "Machine length (mm)", "number", required=False),
        col("machine_w_mm", "Machine width (mm)", "number", required=False),
        col("machine_h_mm", "Machine height (mm)", "number", required=False),
        col("variants", "Stroke / SPM variants", required=False),
        col("source", "Source (spec sheet, URL)", required=False),
        col("is_example", "Example", "bool"),
        col("notes", "Notes", required=False),
    ]},
}


def _check(clean: dict) -> None:
    from . import dim_tolerances, drawing_data, fin_die, flow_sim, mould_systems, process_params, tool_review
    mould_systems.validate(clean)
    fin_die.validate(clean)
    flow_sim.validate(clean)
    drawing_data.validate(clean)
    dim_tolerances.validate(clean)
    process_params.validate(clean)
    tool_review.validate(clean)
    from . import imported_items, shrinkage
    shrinkage.validate(clean)
    imported_items.validate(clean)
    for i, r in enumerate(clean.get("stock_sizes", []), start=2):
        if r["size_mm"] <= 0 or r["width_mm"] < 0 or not 0 < r["section_factor"] <= 1:
            raise MouldDbError(f"Stock sizes row {i}: size must be more than 0, width 0 or more and the section factor between 0 and 1.")
        if r["shape"] == "flat" and r["width_mm"] < r["size_mm"]:
            raise MouldDbError(f"Stock sizes row {i}: a flat bar's width must be at least its thickness.")
    for i, r in enumerate(clean.get("machining_data", []), start=2):
        if min(r["turn_rough_cm3_min"], r["mill_rough_cm3_min"], r["finish_cm2_min"], r["drill_mm_min"]) <= 0:
            raise MouldDbError(f"Machining data row {i} ({r['material']}): every rate must be more than 0.")
    from . import concept
    for i, r in enumerate(clean["concept_rules"], start=2):
        try:
            formula.evaluate(r["condition"], {k: 1.0 for k in concept.CONCEPT_VARS})
        except formula.FormulaError as exc:
            raise MouldDbError(f"Concept rules row {i}, condition: {exc}") from None
    from . import sheet_tools
    sheet_tools.validate(clean)
    senv = sheet_tools.sample_env() | {k: 1.0 for k in ("feed_len", "across_w", "part_area", "operation_count", "progressive")}
    for r in sorted(clean["strip_rules"], key=lambda r: r["step"]):
        if not r["name"].isidentifier():
            raise MouldDbError(f"Strip rules '{r['name']}' must be one word (letters, digits and _).")
        try:
            senv[r["name"]] = float(formula.evaluate(r["formula"], senv))
        except formula.FormulaError as exc:
            raise MouldDbError(f"Strip rules ({r['name']}): {exc}") from None
        except ArithmeticError:
            senv[r["name"]] = 1.0
    from . import simulation
    for pt in PART_TYPES:
        env = simulation.sample_env(pt)
        for i, r in sorted(((i, r) for i, r in enumerate(clean["simulation_rules"], start=2) if r["part_type"] == pt),
                           key=lambda x: x[1]["step"]):
            if not r["name"].isidentifier():
                raise MouldDbError(f"Simulation rules row {i}: '{r['name']}' must be one word (letters, digits and _).")
            try:
                env[r["name"]] = formula.evaluate(r["formula"], env)
            except formula.FormulaError as exc:
                raise MouldDbError(f"Simulation rules row {i} ({r['name']}): {exc}") from None
            except (ArithmeticError, ValueError):
                env[r["name"]] = 1.0  # e.g. log of a sample value; checked again with the real part
    from . import costing_setup
    materials = {r["code"] for r in clean["tool_materials"]}
    unit_rates = {r["code"] for r in clean["process_unit_rates"]}
    tool_processes = {r["code"]: r for r in clean["tool_processes"]}
    try:
        setup = costing_setup.tables()
    except Exception:  # first set-up: the setup tables are checked when they are saved
        setup = None
    machines = {m["machine_id"] for m in setup["machines"]} if setup else None
    grades = {g["grade"] for g in setup["labour_grades"]} if setup else None
    for i, r in enumerate(clean["tool_processes"], start=2):
        where = f"Tool processes row {i}"
        if r["pricing"] == "unit" and r["code"] not in unit_rates:
            raise MouldDbError(f"{where}: a process priced per unit must be a row of Process rates by unit "
                               f"('{r['code']}' is not).")
        if r["pricing"] == "machine_hour":
            if not r["machine_id"]:
                raise MouldDbError(f"{where}: a process priced by machine hours needs a machine.")
            if r["machine_id"] == BY_TONNAGE and r["cost_group"] != "trial":
                raise MouldDbError(f"{where}: machine '{BY_TONNAGE}' is only for the try-out (cost group trial).")
            if machines is not None and r["machine_id"] not in machines | {BY_TONNAGE}:
                raise MouldDbError(f"{where}: machine '{r['machine_id']}' is not in Countries, machines & formulas → Machines.")
        if r["pricing"] in ("machine_hour", "labour_hour") and (r["operators"] or r["pricing"] == "labour_hour"):
            if not r["labour_grade"]:
                raise MouldDbError(f"{where}: give the labour grade of the operators.")
            if grades is not None and r["labour_grade"] not in grades:
                raise MouldDbError(f"{where}: labour grade '{r['labour_grade']}' is not in Labour grades.")
        if r["pricing"] == "labour_hour" and not r["operators"]:
            raise MouldDbError(f"{where}: a process priced by labour hours needs at least one person (operators).")
    reserved = set(formula.VARIABLE_HELP)
    for i, r in enumerate(clean["time_parameters"], start=2):
        if not r["parameter"].isidentifier():
            raise MouldDbError(f"Process time parameters row {i}: '{r['parameter']}' must be one word "
                               "(letters, digits and _), so the rules can use it.")
        if r["parameter"] in reserved:
            raise MouldDbError(f"Process time parameters row {i}: '{r['parameter']}' is already a rule variable.")
    env = formula.SAMPLE | {r["parameter"]: 1.0 for r in clean["time_parameters"]} \
        | {r["parameter"]: 1.0 for r in clean["sizing_rules"]} | {f"op_{r['code']}": 1.0 for r in clean["sheet_operations"]} \
        | {r["parameter"]: 1.0 for r in clean.get("design_rules", []) if r.get("parameter", "").isidentifier()}
    for i, r in enumerate(clean["bom_elements"], start=2):
        where = f"BOM elements row {i}"
        if r["material_code"] and r["material_code"] not in materials:
            raise MouldDbError(f"{where}: material '{r['material_code']}' is not in Tool materials.")
        if r["process_code"]:
            tp = tool_processes.get(r["process_code"])
            if not tp:
                raise MouldDbError(f"{where}: process '{r['process_code']}' is not in Tool processes.")
            if tp["cost_group"] == "trial":
                raise MouldDbError(f"{where}: the try-out is costed by the tool formulas (trial cost), not as a BOM line.")
        for c in ("quantity_rule", "unit_cost_rule", "weight_rule", "hours_rule", "amount_rule"):
            if r[c] == "":
                r[c] = "0"
            try:
                formula.evaluate(r[c], env)
            except formula.FormulaError as exc:
                raise MouldDbError(f"{where}, {c}: {exc}") from None
    ops = {r["code"] for r in clean.get("sheet_operations", [])}
    for i, r in enumerate(clean["bom_elements"], start=2):
        bad = [c for c in (r.get("operations") or "").replace(" ", "").split(",") if c and c not in ops]
        if bad:
            raise MouldDbError(f"BOM elements row {i}: operation '{bad[0]}' is not in Sheet operations ({', '.join(sorted(ops))}).")
    known_sheet = {r["material"] for r in clean.get("sheet_materials", [])}
    for i, r in enumerate(clean.get("sheet_formability", []), start=2):
        if r["material"] not in known_sheet:
            raise MouldDbError(f"Sheet formability row {i}: '{r['material']}' is not in Sheet materials.")
    cenv = formula.SAMPLE | {k: 1.0 for k in ("R", "angle_deg", "flange_mm", "edge_dist", "hole_d", "bend_no", "draw_ratio",
                                              "draw_depth", "corner_r", "lip_from", "lip_to", "lip_h", "n_value", "r_value", "elongation_pct",
                                              "hole_expansion_pct", "min_bend_r_factor", "min_hole_factor", "ldr",
                                              "shear_mpa", "tensile_mpa", "yield_mpa", "e_gpa")}
    from . import master_data as _md
    cenv |= {k: 1.0 for k, v in _md.parameters("sheet_metal").items() if isinstance(v, (int, float))}
    for i, r in enumerate(clean.get("crack_rules", []), start=2):
        for c in ("value_formula", "limit_formula"):
            try:
                formula.evaluate(r[c], cenv)
            except formula.FormulaError as exc:
                raise MouldDbError(f"Crack rules row {i}, {c}: {exc}") from None
    std = {r["code"] for r in clean.get("standard_parts", [])}
    for i, r in enumerate(clean["bom_elements"], start=2):
        if r.get("std_part") and r["std_part"] not in std:
            raise MouldDbError(f"BOM elements row {i}: standard part '{r['std_part']}' is not in Standard parts.")
    elements = {(r["part_type"], r["element"]) for r in clean["bom_elements"]}
    for i, r in enumerate(clean.get("grade_rules", []), start=2):
        where = f"Grade rules row {i}"
        if (r["part_type"], r["element"]) not in elements:
            raise MouldDbError(f"{where}: '{r['element']}' is not a BOM element of {r['part_type']}.")
        if r["material_code"] not in materials:
            raise MouldDbError(f"{where}: grade '{r['material_code']}' is not in Tool materials.")
        try:
            formula.evaluate(r["condition"], env)
        except formula.FormulaError as exc:
            raise MouldDbError(f"{where}, condition: {exc}") from None
    for i, r in enumerate(clean["mould_bases"], start=2):
        if r.get("material") and r["material"] not in materials:
            raise MouldDbError(f"Mould bases row {i}: plate material '{r['material']}' is not in Tool materials.")
        if r["max_insert_length_mm"] > r["length_mm"] or r["max_insert_width_mm"] > r["width_mm"]:
            raise MouldDbError(f"Mould bases row {i}: insert pocket is larger than the mould base.")


def _help() -> list:
    rows = [["Design to Cost — Mould & die database: formula help"], [], ["variable", "meaning"]]
    rows += [[k, v] for k, v in formula.VARIABLE_HELP.items()]
    rows += [["(Process time parameters)", "every parameter name of the part type, e.g. cnc_rough_cm3_per_h"]]
    rows += [[], ["Tool processes", "machine_hour: hours × (MHR of the machine + operators × labour rate of the grade), "
                                    "country rates; labour_hour: hours × operators × labour rate; unit: amount × the "
                                    "process rate by unit, at least the minimum charge per job"]]
    rows += [[], ["functions", "ceil, floor, round, min, max, abs, sqrt; 'a if condition else b'; and, or, not"]]
    return rows


SET = TableSet("Mould & die database", TABLES, error=MouldDbError, check=_check, help_sheet=_help)


def schema() -> dict:
    return SET.schema() | {"formula_variables": formula.VARIABLE_HELP}


def tables() -> dict:
    return SET.read()


def write(data: dict) -> None:
    SET.write(data)


def to_excel() -> bytes:
    return SET.to_excel()


def from_excel(content: bytes) -> None:
    SET.from_excel(content)


def sizing_rules(part_type: str) -> dict:
    return {r["parameter"]: r for r in tables()["sizing_rules"] if r["part_type"] == part_type}


def design_rules(part_type: str) -> dict:
    """Detailed tool design rules (roadmap stage 27): clearances, fits, plate and standard-part sizes, tolerances."""
    return {r["parameter"]: r for r in tables()["design_rules"] if r["part_type"] == part_type}


def machining_data(material: str) -> dict | None:
    return next((r for r in tables()["machining_data"] if r["material"] == material), None)


def time_parameters(part_type: str) -> dict:
    return {r["parameter"]: r for r in tables()["time_parameters"] if r["part_type"] == part_type}
