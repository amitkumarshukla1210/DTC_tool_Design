"""Forged parts (roadmap stage 71a): forging weight, flash, scale, press tonnage, die sequence, heating and the forging die,
fully traced.

    processes   Mould & die database → Forging processes, one row per process code of part type forging: hot closed-die steel,
                hot closed-die aluminium / brass, cold / warm forging, open-die / ring rolling. A row says whether the billet is
                heated, whether the die makes flash, the shape factor of the forging force, the press stations (sequence), stroke
                and handling time, the machines process (Master data → Machines) and the die life factor.
    material    Mould & die database → Forging data, one row per material: flow stress hot and cold, forging temperature,
                scale loss, heating energy, die life of a hot closed die and a forgeability rating.
    3D input    the finished (machined) part, or the forging itself (tool input 'model'): from a machined 3D the forging is
                the part + draft allowance + machining stock on the machined share of the surface (all from master data).
    weight      formulas of scope rm_forging: forging + flash (land t = flash_t_factor × √projected area) + pierced web +
                scale + bar end loss = gross weight; flash, web and bar ends sold as scrap.
    press       formulas of scope forging: force = shape factor × flow stress × (projected area + flash land); the press is
                the smallest machine of the process' machines process whose tonnage takes force × (1 + press_reserve_pct).
                Only this search and the 3D outline are code.
    die         die blocks from the part size + die walls, sinking hours (CNC + EDM share), heat treatment, design, trim and
                pierce dies, margin; die life × (1 + resinks); die sets over the programme → CAPEX.
    part cost   cycle = stations × stroke + handling; heating (kWh/kg × power rate), heat treatment and shot blasting per kg
                go to the part cost as process_extra_cost.

Stored like a tool cost version (part panel → Forging & die). All seeded rows are EXAMPLE values.
"""

from __future__ import annotations

import math
from contextlib import closing

from . import costing_setup, forging_items, master_data, mould_db, rate_engine, rates, register_setup
from .trace import Trace

PART_TYPE = "forging"
SCOPE = "forging"                       # process + die formulas (source = forging)
RM_SCOPE = "rm_forging"
EXAMPLE = "EXAMPLE - typical value: replace with your forging supplier's data or shop experience"
SEED_SOURCE = "EXAMPLE seed (stage 71a)"
HT_ITEM, BLAST_ITEM = "Forging heat treatment (per kg)", "Shot blasting (per kg)"
DIE_STEEL = "1.2714 (55NiCrMoV7) die block"
MODELS = ("machined", "forging")


class ForgingError(ValueError):
    pass


# ---------- master data (only added, never changed) ----------

# process code, name, heated, flash, shape factor, press stations (sequence), pierce station, blocker if fill ratio <,
# fuller if L/D ≥, stroke s, handling s, machines process, die life factor, impression dies, machining allowance mm,
# draft allowance %, flash overfill %, OEE %, smallest web / wall mm, press stroke (across the largest area or along the length)
PROCESSES = [
    ("forging_hot_closed", "Forging, hot closed-die (steel)", 1, 1, 8.0, "Bust / upset, Finisher, Trim", 1, 0.5, 3.0, 4.0, 10.0,
     "Forging press", 1.0, 1, 2.0, 7.0, 8.0, 70, 3.0, "largest_area"),
    ("forging_hot_nonferrous", "Forging, hot closed-die (aluminium / brass)", 1, 1, 6.0, "Bust / upset, Finisher, Trim", 1, 0.4, 4.0,
     4.0, 8.0, "Forging press", 2.5, 1, 1.5, 5.0, 6.0, 75, 2.0, "largest_area"),
    ("forging_cold", "Forging, cold / warm (heading, extrusion)", 0, 0, 3.0, "Cut-off, Upset, Form / extrude, Head", 1, 0.0, 0.0,
     0.6, 0.0, "Cold former", 10.0, 1, 0.5, 1.0, 0.0, 75, 1.0, "length"),
    ("forging_open", "Forging, open-die / ring rolling", 1, 0, 1.5, "Upset, Draw / cog, Finish / ring roll", 1, 0.0, 0.0, 6.0, 40.0,
     "Open-die press", 5.0, 0, 6.0, 0.0, 0.0, 60, 10.0, "largest_area"),
]
PROC_COLS = ("process", "name", "heated", "flash", "shape_factor", "sequence", "pierce_station", "blocker_fill_max", "fuller_ld_min",
             "stroke_s", "handling_s", "machine_process", "die_life_factor", "impression_dies", "machining_allowance_mm",
             "draft_allowance_pct", "flash_overfill_pct", "oee_pct", "min_web_mm", "stroke_axis")

# material, material type, density, hot flow MPa, cold flow MPa, forging °C, scale %, heating kWh/kg, die life (hot closed die),
# forgeability 1 (easy) - 5 (hard), price reference (machined bar of the same steel family), price factor
MATERIALS = [
    ("C45 (EN8) forging steel", "Carbon steel", 7.85, 80, 750, 1200, 2.5, 0.40, 10000, 1, "Carbon steel EN8 (C45) bar", 0.95),
    ("42CrMo4 (EN19) forging steel", "Alloy steel", 7.85, 100, 850, 1200, 2.5, 0.40, 8000, 2, "Alloy steel EN19 (42CrMo4) bar", 0.95),
    ("20MnCr5 (EN353) forging steel", "Case-hardening steel", 7.85, 90, 800, 1180, 2.5, 0.40, 9000, 2, "Alloy steel EN19 (42CrMo4) bar", 0.95),
    ("16MnCr5 forging steel", "Case-hardening steel", 7.85, 85, 700, 1180, 2.5, 0.40, 9000, 2, "Alloy steel EN19 (42CrMo4) bar", 0.92),
    ("SAE 1010 cold heading wire", "Cold heading steel", 7.85, 60, 450, 1150, 2.0, 0.38, 12000, 1, "Carbon steel EN8 (C45) bar", 0.9),
    ("Stainless steel 304 forging", "Stainless steel", 7.93, 160, 1000, 1150, 1.0, 0.42, 5000, 3, "Stainless steel 304 bar", 0.95),
    ("Aluminium 6082 forging", "Aluminium", 2.70, 40, 200, 480, 0.0, 0.25, 25000, 1, "Aluminium 6061-T6 bar", 0.95),
    ("Brass CW617N forging", "Brass", 8.43, 50, 400, 700, 0.5, 0.12, 20000, 1, "Brass CW614N (free-cutting) bar", 0.97),
]
DATA_COLS = ("material", "hot_flow_mpa", "cold_flow_mpa", "forging_temp_c", "scale_loss_pct", "heating_kwh_kg", "die_life_parts",
             "forgeability")

# machine id, name, process, kW, t, L, W, price INR, consumables INR/h
MACHINES = [
    ("FP-400", "Hot forging press 400 t", "Forging press", 45, 400, 1200, 1000, 20000000, 250),
    ("FP-630", "Hot forging press 630 t", "Forging press", 55, 630, 1400, 1100, 30000000, 300),
    ("FP-1000", "Hot forging press 1000 t", "Forging press", 75, 1000, 1600, 1300, 50000000, 400),
    ("FP-1600", "Hot forging press 1600 t", "Forging press", 110, 1600, 1900, 1500, 80000000, 500),
    ("FP-2500", "Hot forging press 2500 t", "Forging press", 160, 2500, 2200, 1800, 120000000, 650),
    ("FP-4000", "Hot forging press 4000 t", "Forging press", 250, 4000, 2600, 2200, 200000000, 900),
    ("CF-100", "Cold former 100 t (multi-station)", "Cold former", 30, 100, 1000, 800, 15000000, 200),
    ("CF-250", "Cold former 250 t (multi-station)", "Cold former", 55, 250, 1400, 1000, 30000000, 300),
    ("CF-400", "Cold former 400 t (multi-station)", "Cold former", 90, 400, 1800, 1200, 50000000, 400),
    ("OD-1000", "Open-die press 1000 t", "Open-die press", 110, 1000, 2500, 1500, 40000000, 450),
    ("OD-2500", "Open-die press 2500 t", "Open-die press", 200, 2500, 3500, 2000, 90000000, 700),
]
RECOMMENDED = {"C45 (EN8) forging steel", "42CrMo4 (EN19) forging steel", "20MnCr5 (EN353) forging steel",
               "SAE 1010 cold heading wire", "Stainless steel 304 forging", "Aluminium 6082 forging", "Brass CW617N forging"}
MACHINE_REF = "PRESS-200"     # other countries: the INR value × (that country's PRESS-200 price ÷ its India price)

P = lambda v, u, d: (v, u, d)  # noqa: E731
PARAMETERS = {
    "forging_model_default": P(0, "", "EXAMPLE: 3D model of a forged part, when not chosen on the part: 0 = machined part, 1 = the forging"),
    "machined_share": P(0.6, "share", "EXAMPLE: share of the surface machined after forging (machining stock is added on it)"),
    "flash_t_factor": P(0.015, "", "EXAMPLE: flash land thickness = factor × √projected area (mm); 0.015 is the usual closed-die rule"),
    "flash_width_ratio": P(5, "× t", "EXAMPLE: flash land width ÷ flash thickness"),
    "web_t_ratio": P(1.5, "× t", "EXAMPLE: web left in a pierced hole ÷ flash thickness"),
    "web_min_mm": P(3, "mm", "EXAMPLE: thinnest web left in a pierced hole"),
    "bar_end_loss_pct": P(2, "%", "EXAMPLE: bar ends and saw kerf on the billet weight"),
    "flash_recovery_pct": P(95, "%", "EXAMPLE: share of flash, webs and bar ends sold as scrap"),
    "press_reserve_pct": P(20, "%", "EXAMPLE: press tonnage above the forging force"),
    "heat_treat_on": P(1, "", "EXAMPLE: forged parts are heat treated (1) or not (0), when not set on the part"),
    "shot_blast_on": P(1, "", "EXAMPLE: forged parts are shot blasted (1) or not (0), when not set on the part"),
    "die_wall_mm": P(50, "mm", "EXAMPLE: die block wall around the impression (each side)"),
    "die_backing_mm": P(60, "mm", "EXAMPLE: die block thickness below the impression (each half)"),
    "die_steel_density": P(7.85, "g/cm³", "EXAMPLE: density of the die steel"),
    "die_mill_cm3_h": P(60, "cm³/h", "EXAMPLE: rough sinking of the impression in hardened die steel"),
    "die_finish_cm2_h": P(150, "cm²/h", "EXAMPLE: finish sinking / polishing of the impression surface"),
    "edm_share_pct": P(30, "%", "EXAMPLE: EDM hours as % of the CNC sinking hours (sharp corners, ribs)"),
    "die_design_h": P(16, "h", "EXAMPLE: design hours of a forging die set"),
    "trim_die_pct": P(35, "%", "EXAMPLE: trim die cost as % of the impression dies"),
    "pierce_die_pct": P(15, "%", "EXAMPLE: pierce punch and die as % of the impression dies"),
    "die_margin_pct": P(15, "%", "EXAMPLE: toolroom overhead and profit on the forging die"),
    "die_resinks": P(2, "resinks", "EXAMPLE: times a die is re-sunk before it is scrapped"),
    "resink_cost_pct": P(30, "%", "EXAMPLE: cost of one resink as % of the die set"),
    "operators_per_machine": P(3, "persons", "EXAMPLE: crew per forging line (heater, press, trim press) for the part cost"),
    "secondary_ops_pct": P(0, "%", "EXAMPLE: other operations as % of the process cost (heating, heat treatment and shot blasting "
                                   "are costed on their own)"),
    "tool_life_shots": P(10000, "parts", "EXAMPLE: only used when the forging die life is not worked out"),
}
FORGING_ITEMS, PART_ITEMS = forging_items.FORGING_ITEMS, forging_items.FORGING_PART_ITEMS

RM_FORMULAS = [  # name, label, formula, unit, result, description
    ("forging_cm3", "Forging volume",
     "forge_volume_cm3 * (1 + (1 - is_forging_model) * draft_allowance_pct / 100) + (1 - is_forging_model) * forge_surface_cm2 * machined_share * machining_allowance_mm / 10",
     "cm³", 0, "Forging 3D: its volume. Machined 3D: part + draft allowance + machining stock on the machined share of the surface"),
    ("forged_g", "Forging weight", "forging_cm3 * density_g_cm3", "g", 0, "Forging volume × density"),
    ("flash_t_mm", "Flash land thickness", "has_flash * flash_t_factor * forge_projected_mm2 ** 0.5", "mm", 0,
     "flash_t_factor × √projected area (closed die); 0 without flash"),
    ("flash_g", "Flash", "has_flash * (forge_perimeter_mm * flash_width_ratio * flash_t_mm ** 2 / 1000 * density_g_cm3 + forged_g * flash_overfill_pct / 100)",
     "g", 0, "Flash land (outline × width × thickness) + gutter overfill"),
    ("web_g", "Pierced webs", "forge_hole_area_mm2 * max(web_min_mm, web_t_ratio * flash_t_mm) / 1000 * density_g_cm3", "g", 0,
     "Web left in the holes, punched out"),
    ("heated_g", "Billet before scale", "forged_g + flash_g + web_g", "g", 0, ""),
    ("scale_g", "Scale loss", "heated * heated_g * scale_loss_pct / 100", "g", 0, "Oxide scale burnt off when heated"),
    ("gross_g", "Gross weight", "(heated_g + scale_g) * (1 + bar_end_loss_pct / 100)", "g", 0, "Billet + bar ends and saw kerf"),
    ("returns_g", "Flash, webs, scale, bar ends and machining stock", "gross_g - net_weight_g", "g", 0, ""),
    ("input_g", "Material used per part", "gross_g", "g", 0, ""),
    ("material_yield_pct", "Material yield", "100 * net_weight_g / gross_g", "%", 0, ""),
    ("rm_cost", "RM cost", "gross_g / 1000 * material_rate", "{cur}", 0, "Gross weight × billet rate"),
    ("scrap_credit", "Scrap credit", "0 - (gross_g - heated_g - scale_g + flash_g + web_g) / 1000 * scrap_rate * flash_recovery_pct / 100",
     "{cur}", 0, "Flash, webs and bar ends sold as scrap (scale is lost)"),
    ("net_rm_cost", "Net RM cost per part", "rm_cost + scrap_credit", "{cur}", 1, ""),
]
RM_INPUTS = [  # variable, label, source, category, item, money, unit
    ("net_weight_g", "Net part weight", "part", "", "net_weight_g", 0, "g"),
    ("density_g_cm3", "Density", "part", "", "density_g_cm3", 0, "g/cm³"),
] + [(k, PART_ITEMS[k].split(": ", 1)[1].split(" (")[0].capitalize(), "part", "", k, 0, u) for k, u in (
    ("forge_volume_cm3", "cm³"), ("forge_surface_cm2", "cm²"), ("forge_projected_mm2", "mm²"), ("forge_perimeter_mm", "mm"),
    ("forge_hole_area_mm2", "mm²"), ("is_forging_model", ""), ("has_flash", ""), ("heated", ""), ("scale_loss_pct", "%"),
    ("machining_allowance_mm", "mm"), ("draft_allowance_pct", "%"), ("flash_overfill_pct", "%"))] + [
    (k, PARAMETERS[k][2].split(": ", 1)[1].split(" (")[0].split(";")[0].capitalize(), "parameter", "", k, 0, PARAMETERS[k][1])
    for k in ("machined_share", "flash_t_factor", "flash_width_ratio", "web_t_ratio", "web_min_mm", "bar_end_loss_pct",
              "flash_recovery_pct")] + [
    ("material_rate", "Billet rate", "rate", "material", "{material}", 1, ""),
    ("scrap_rate", "Flash scrap rate", "rate", "material_scrap", "{material}", 1, ""),
]
FORMULAS = [  # name, label, formula, unit, result, description
    ("flow_stress_mpa", "Flow stress", "hot_flow_mpa if heated > 0 else cold_flow_mpa", "MPa", 0, "At forging temperature, or cold"),
    ("force_area_mm2", "Area under load", "projected_mm2 + has_flash * perimeter_mm * flash_width_ratio * flash_t_mm", "mm²", 0,
     "Projected area + flash land"),
    ("forging_force_t", "Forging force", "shape_factor * flow_stress_mpa * force_area_mm2 / 9806.65", "t", 0,
     "Shape factor × flow stress × area (N ÷ 9806.65 = t)"),
    ("press_t_needed", "Press tonnage needed", "forging_force_t * (1 + press_reserve_pct / 100)", "t", 0, "Force + press reserve"),
    ("needs_blocker", "Blocker die", "1 if fill_ratio < blocker_fill_max else 0", "", 0, "Complex shape: a blocker impression first"),
    ("needs_fuller", "Fullering / rolling", "(1 if slenderness >= fuller_ld_min else 0) if fuller_ld_min > 0 else 0", "", 0,
     "Long part: metal moved along the length first"),
    ("stations", "Press stations", "stations_base + needs_blocker + needs_fuller + has_holes * pierce_station", "stations", 0,
     "Process sequence + blocker + fullering + piercing"),
    ("cycle_s", "Forging time per part", "stations * stroke_s + handling_s", "s", 0, "The cycle time of the part cost"),
    ("heating_kwh", "Heating energy per part", "heated * gross_g / 1000 * heating_kwh_kg", "kWh", 0, "Billet weight × kWh/kg"),
    ("heating_cost", "Heating per part", "heating_kwh * power_rate", "{cur}", 0, ""),
    ("ht_cost", "Heat treatment per part", "heat_treat_on * forged_g / 1000 * part_ht_rate", "{cur}", 0, ""),
    ("blast_cost", "Shot blasting per part", "shot_blast_on * forged_g / 1000 * blast_rate", "{cur}", 0, ""),
    ("process_extra_cost", "Heating, heat treatment and shot blasting", "heating_cost + ht_cost + blast_cost", "{cur}", 0,
     "Goes to the part cost (utility_cost)"),
    ("hours_per_year", "Press hours per year", "annual_volume * cycle_s / 3600 / (oee_pct / 100)", "h", 0, ""),
    ("available_h", "Hours one press runs per year", "working_days * shifts_per_day * hours_per_shift", "h", 0, ""),
    ("presses_needed", "Forging lines needed", "max(1, ceil(hours_per_year / available_h))", "lines", 0, ""),
    ("die_l_mm", "Die block length", "part_l + 2 * die_wall_mm", "mm", 0, ""),
    ("die_w_mm", "Die block width", "part_w + 2 * die_wall_mm", "mm", 0, ""),
    ("die_h_mm", "Die block height (both halves)", "part_h + 2 * die_backing_mm", "mm", 0, ""),
    ("impressions", "Impressions sunk", "impression_dies * (1 + needs_blocker + needs_fuller)", "", 0,
     "Finisher + blocker + fuller; 0 for flat dies"),
    ("die_steel_kg", "Die steel", "max(impressions, 1) * die_l_mm * die_w_mm * die_h_mm * die_steel_density / 1000000", "kg", 0,
     "One block pair per impression (flat dies: one pair)"),
    ("sinking_h", "Sinking hours (CNC)", "impressions * (forging_cm3 / die_mill_cm3_h + surface_cm2 / die_finish_cm2_h)", "h", 0, ""),
    ("edm_h", "EDM hours", "sinking_h * edm_share_pct / 100", "h", 0, ""),
    ("die_material_cost", "Die steel cost", "die_steel_kg * die_steel_rate", "{cur}", 0, ""),
    ("die_machining_cost", "Die sinking cost", "sinking_h * cnc_rate + edm_h * edm_rate", "{cur}", 0, ""),
    ("die_ht_cost", "Die heat treatment", "die_steel_kg * die_ht_rate", "{cur}", 0, ""),
    ("die_design_cost", "Die design", "die_design_h * design_rate", "{cur}", 0, ""),
    ("impression_cost", "Impression dies", "die_material_cost + die_machining_cost + die_ht_cost + die_design_cost", "{cur}", 0, ""),
    ("trim_die_cost", "Trim and pierce dies",
     "has_flash * impression_cost * trim_die_pct / 100 + has_holes * pierce_station * impression_cost * pierce_die_pct / 100", "{cur}", 0, ""),
    ("die_set_cost", "Forging die set", "(impression_cost + trim_die_cost) * (1 + die_margin_pct / 100)", "{cur}", 1,
     "Impression dies + trim / pierce dies + margin"),
    ("die_life_set", "Parts per die set", "die_life_parts * die_life_factor * (1 + die_resinks)", "parts", 0,
     "Die life × process factor × (1 + resinks)"),
    ("die_sets_life", "Die sets for the programme", "max(1, ceil(annual_volume * programme_years / die_life_set))", "sets", 0, ""),
    ("die_sets", "Die sets over the programme", "max(die_sets_life, presses_needed)", "sets", 0, ""),
    ("die_capex", "Forging die CAPEX", "die_sets * die_set_cost * (1 + die_resinks * resink_cost_pct / 100)", "{cur}", 0,
     "Die sets + their resinks"),
]
INPUTS = [(k, FORGING_ITEMS[k].split(" (")[0], "forging", "", k, 0, u) for k, u in (
    ("forged_g", "g"), ("forging_cm3", "cm³"), ("gross_g", "g"), ("flash_t_mm", "mm"), ("projected_mm2", "mm²"), ("perimeter_mm", "mm"),
    ("surface_cm2", "cm²"), ("has_holes", ""), ("fill_ratio", ""), ("slenderness", ""), ("part_l", "mm"), ("part_w", "mm"),
    ("part_h", "mm"), ("hot_flow_mpa", "MPa"), ("cold_flow_mpa", "MPa"), ("heating_kwh_kg", "kWh/kg"), ("die_life_parts", "parts"),
    ("heated", ""), ("has_flash", ""), ("shape_factor", ""), ("stations_base", "stations"), ("pierce_station", ""),
    ("blocker_fill_max", ""), ("fuller_ld_min", ""), ("stroke_s", "s"), ("handling_s", "s"), ("die_life_factor", ""),
    ("impression_dies", ""), ("oee_pct", "%"), ("heat_treat_on", ""), ("shot_blast_on", ""), ("annual_volume", "parts/yr"),
    ("programme_years", "years"))] + [
    (k, PARAMETERS[k][2].split(": ", 1)[1].split(" (")[0].capitalize() if k in PARAMETERS else label, "parameter", "", k, 0, u)
    for k, label, u in (
        ("flash_width_ratio", "", "× t"), ("press_reserve_pct", "", "%"), ("die_wall_mm", "", "mm"), ("die_backing_mm", "", "mm"),
        ("die_steel_density", "", "g/cm³"), ("die_mill_cm3_h", "", "cm³/h"), ("die_finish_cm2_h", "", "cm²/h"),
        ("edm_share_pct", "", "%"), ("die_design_h", "", "h"), ("trim_die_pct", "", "%"), ("pierce_die_pct", "", "%"),
        ("die_margin_pct", "", "%"), ("die_resinks", "", "resinks"), ("resink_cost_pct", "", "%"),
        ("working_days", "Working days", "days/yr"), ("shifts_per_day", "Shifts per day", "shifts"),
        ("hours_per_shift", "Hours per shift", "h"))] + [
    ("power_rate", "Electricity rate", "rate", "power", "electricity_industrial", 1, ""),
    ("part_ht_rate", "Heat treatment of forgings per kg", "rate", "process_unit", HT_ITEM, 1, ""),
    ("blast_rate", "Shot blasting per kg", "rate", "process_unit", BLAST_ITEM, 1, ""),
    ("die_steel_rate", "Die steel rate", "rate", "tool_material", DIE_STEEL, 1, ""),
    ("cnc_rate", "CNC milling rate", "rate", "process_hour", "CNC milling", 1, ""),
    ("edm_rate", "EDM rate", "rate", "process_hour", "EDM", 1, ""),
    ("die_ht_rate", "Die heat treatment per kg", "rate", "process_unit", "Heat treatment (per kg)", 1, ""),
    ("design_rate", "Design rate", "rate", "process_hour", "Design", 1, ""),
]
HS = [("part", "7326", "Articles of iron or steel, forged (aluminium 7616, brass 7419: change per part type if needed)"),
      ("tool", "8207", "Interchangeable tools: forging dies (8207 20 / 30)")]
PIECE_OLD = "total_weight_kg * steam_kg_per_kg_part * steam_rate"
PIECE_NEW = "total_weight_kg * steam_kg_per_kg_part * steam_rate + process_extra_cost"


def _scaled(cat: str, item: str, inr: float, per: str, month: str) -> int:
    """Rates of a new item in every country: INR value × (country value ÷ India value) of the reference machine."""
    from .material_grades import _approved, _has_rate
    refs = {r["country"]: r for r in _approved(cat, MACHINE_REF)}
    base = refs.get("IN")
    made = 0
    for c, r in refs.items():
        if _has_rate(cat, item, c) or not base or not base["value"]:
            continue
        v = inr if c == "IN" else round(inr * r["value"] / base["value"], 2)
        rates.create({"category": cat, "item": item, "country": c, "value": v, "unit": r["unit"], "currency": r["currency"],
                      "month": r["month"], "source": f"EXAMPLE: INR {inr:g} {per} scaled like {MACHINE_REF} - replace with your price",
                      "is_example": True}, approve=True, origin="seed", approver="Example seed", system=True)
        made += 1
    return made


def _seed_rates() -> int:
    from .material_grades import _approved, _has_rate
    n = 0
    for name, *_rest, ref, factor in MATERIALS:
        for cat in ("material", "material_scrap"):
            for r in _approved(cat, ref):
                if _has_rate(cat, name, r["country"]):
                    continue
                rates.create({"category": cat, "item": name, "country": r["country"], "value": round(r["value"] * factor, 4),
                              "unit": r["unit"], "currency": r["currency"], "month": r["month"],
                              "source": f"EXAMPLE: {factor:g} × {ref} until you enter your billet price", "is_example": True},
                             approve=True, origin="seed", approver="Example seed", system=True)
                n += 1
    for mid, *_r, price, cons in MACHINES:
        n += _scaled("machine_price", mid, price, "machine price", rates.current_month())
        n += _scaled("consumables", mid, cons, "per hour", rates.current_month())
    # heat treatment and shot blasting of forgings: like the tool heat treatment per kg (ratio between countries kept)
    for item, inr in ((HT_ITEM, 25), (BLAST_ITEM, 5)):
        refs = {r["country"]: r for r in _approved("process_unit", "Heat treatment (per kg)")}
        base = refs.get("IN")
        for c, r in refs.items():
            if _has_rate("process_unit", item, c) or not base:
                continue
            v = inr if c == "IN" else round(inr * r["value"] / base["value"], 3)
            rates.create({"category": "process_unit", "item": item, "country": c, "value": v, "unit": r["unit"], "currency": r["currency"],
                          "month": r["month"], "source": f"EXAMPLE: INR {inr}/kg scaled like 'Heat treatment (per kg)' - replace with your price",
                          "is_example": True}, approve=True, origin="seed", approver="Example seed", system=True)
            n += 1
    return n


def _seed_duty() -> int:
    from . import machining
    from .material_grades import _has_rate
    if _has_rate("duty", "bcd_pct:7326", "CN"):
        return 0
    from . import country_rates
    month = rates.current_month()
    base = country_rates.base_country()["code"]
    others = [c["code"] for c in costing_setup.tables()["countries"] if c["code"] != base]
    made = 0
    for item, c, v in ([("bcd_pct:7326", c, 7.5) for c in others] + [("bcd_pct_fta:7326", c, v) for c, v in
                       {"JP": 0, "KR": 0, "TH": 5, "VN": 5}.items() if c in others] + [("igst_pct:7326", base, machining.IGST_PCT)]):
        if _has_rate("duty", item, c):
            continue
        rates.create({"category": "duty", "item": item, "country": c, "value": v, "unit": "%", "currency": "INR", "month": month,
                      "source": "EXAMPLE placeholder - replace with your market rate", "comment": SEED_SOURCE, "is_example": True},
                     approve=True, origin="seed", approver="Example seed", system=True)
        made += 1
    return made


def seed() -> dict:
    """Add the forging master data that is missing; existing rows are never changed. The part-cost row utility_cost gets
    '+ process_extra_cost' only while it is still the shipped text. Idempotent."""
    out = {"materials": 0, "parameters": 0, "processes": 0, "forging_processes": 0, "forging_data": 0, "machines": 0,
           "hs_codes": 0, "formulas": 0, "inputs": 0, "piece": 0, "rates": 0}
    md = master_data.tables()
    sheets = {k: [dict(r) for r in v] for k, v in md.items()}
    have = {(r["part_type"], r["material"]) for r in sheets["Materials"]}
    for name, mtype, dens, *_ in MATERIALS:
        if (PART_TYPE, name) not in have:
            sheets["Materials"].append({"part_type": PART_TYPE, "material": name, "material_type": mtype,
                                        "recommended": "yes" if name in RECOMMENDED else "",
                                        "density_g_cm3": dens, "notes": "EXAMPLE density and rates (stage 71a). Rates: Rates page "
                                                                       "(material / material_scrap); forging data: Mould & die database"})
            out["materials"] += 1
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in PARAMETERS.items():
        if (PART_TYPE, k) not in have:
            sheets["Parameters"].append({"part_type": PART_TYPE, "parameter": k, "value": v, "unit": u, "description": desc})
            out["parameters"] += 1
    if out["materials"] or out["parameters"]:
        master_data.write(sheets)

    d = mould_db.tables()
    have = {r["process"] for r in d["forging_processes"]}
    for row in PROCESSES:
        if row[0] not in have:
            d["forging_processes"].append(dict(zip(PROC_COLS, row)) | {"is_example": True, "notes": EXAMPLE})
            out["forging_processes"] += 1
    have = {r["material"] for r in d["forging_data"]}
    for name, _t, _d, *vals in MATERIALS:
        if name not in have:
            d["forging_data"].append(dict(zip(DATA_COLS, (name, *vals[:7]))) | {"is_example": True, "notes": EXAMPLE})
            out["forging_data"] += 1
    have = {(r["scope"], r["part_type"]) for r in d["hs_codes"]}
    for scope, code, desc in HS:
        if (scope, PART_TYPE) not in have:
            d["hs_codes"].append({"scope": scope, "part_type": PART_TYPE, "hs_code": code, "description": desc, "is_example": True,
                                  "notes": "EXAMPLE - check the tariff heading with your customs broker"})
            out["hs_codes"] += 1
    if out["forging_processes"] or out["forging_data"] or out["hs_codes"]:
        mould_db.write(d)

    s = costing_setup.tables()
    have = {r["machine_id"] for r in s["machines"]}
    for mid, name, proc, kw, ton, ln, wd, *_ in MACHINES:
        if mid not in have:
            s["machines"].append({"machine_id": mid, "name": name, "process": proc, "power_kw": kw, "load_factor_pct": 60,
                                  "floor_area_m2": round(ln * wd / 1e6 * 6, 1), "life_years": 20, "residual_pct": 10,
                                  "maintenance_pct": 5, "tonnage_t": ton, "length_mm": ln, "width_mm": wd, "is_example": True,
                                  "notes": "EXAMPLE machine data (stage 71a) - replace with your machine"})
            out["machines"] += 1
    have = {(r["scope"], r["name"]) for r in s["cost_formulas"]}
    for scope, rows in ((RM_SCOPE, RM_FORMULAS), (SCOPE, FORMULAS)):
        for name, label, f, unit, res, desc in rows:
            if (scope, name) not in have:
                s["cost_formulas"].append({"scope": scope, "name": name, "label": label, "formula": f, "unit": unit,
                                           "is_result": bool(res), "description": desc})
                out["formulas"] += 1
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    for scope, rows in ((RM_SCOPE, RM_INPUTS), (SCOPE, INPUTS),
                        ("piece", [("process_extra_cost", "Heating, heat treatment, shot blasting per part (forging)", "piece", "",
                                    "process_extra_cost", 1, "")])):
        for var, label, source, cat, item, money, unit in rows:
            if (scope, var) not in have:
                s["formula_inputs"].append({"scope": scope, "variable": var, "label": label, "source": source, "category": cat,
                                            "item": item, "is_money": bool(money), "unit": unit})
                out["inputs"] += 1
    for r in s["cost_formulas"]:
        if r["scope"] == "piece" and r["name"] == "utility_cost" and r["formula"] == PIECE_OLD:
            r["formula"] = PIECE_NEW
            r["description"] = ((r.get("description") or "").rstrip(". ") + ". + heating, heat treatment and shot blasting of forged "
                                "parts (stage 71a; 0 for other parts)").lstrip(". ")
            out["piece"] += 1
    if out["machines"] or out["formulas"] or out["inputs"] or out["piece"]:
        costing_setup.write(s)

    r = register_setup.tables()
    have = {p["code"] for p in r["processes"]}
    order = max((p["sort_order"] for p in r["processes"]), default=0)
    for code, name, *_ in PROCESSES:
        if code not in have:
            order += 1
            r["processes"].append({"code": code, "name": name, "part_type": PART_TYPE, "is_assembly": False, "is_insert_moulding": False,
                                   "suggest_rule": "0", "sort_order": order,
                                   "notes": "Stage 71a: choose it for forged parts (Forging processes in the Mould & die database)"})
            out["processes"] += 1
    if out["processes"]:
        register_setup.write(r)
    out["rates"] = _seed_rates() + _seed_duty()
    return out


# ---------- master data lookups ----------

def params() -> dict:
    return master_data.parameters(PART_TYPE)


def process_row(code: str) -> dict:
    row = next((r for r in mould_db.tables()["forging_processes"] if r["process"] == code), None)
    if not row:
        raise ForgingError(f"Mould & die database → Forging processes has no row for the process '{code}'. Add it there.")
    return row


def material_row(material: str) -> dict:
    row = next((r for r in mould_db.tables()["forging_data"] if r["material"] == material), None)
    if not row:
        raise ForgingError(f"Mould & die database → Forging data has no row for '{material}'. Add its flow stress, scale loss, "
                           "heating energy and die life there.")
    return row


def sequence(proc: dict) -> list[str]:
    return [s.strip() for s in str(proc.get("sequence") or "").split(",") if s.strip()]


def _num(p: dict, key: str) -> float:
    v = p.get(key)
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise ForgingError(f"Master data → Parameters has no number '{key}' for forged parts.")
    return float(v)


# ---------- the 3D model ----------

def outline(path: str, axis: str) -> dict:
    """Outline of the part on the parting plane (normal to the press stroke `axis`): area, flash line length, through holes."""
    from .geometry import AXES, load_step, tessellate, union_all
    from shapely.geometry import Polygon
    verts, tris = tessellate(load_step(path))
    keep = [i for i, a in enumerate(AXES) if a != axis]
    flat = []
    for tri in tris:
        pts = [(verts[i][keep[0]], verts[i][keep[1]]) for i in tri]
        (x1, y1), (x2, y2), (x3, y3) = pts
        if (x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1) > 1e-9:
            flat.append(Polygon(pts))
    shadow = union_all(flat).buffer(0)
    polys = list(getattr(shadow, "geoms", [shadow]))
    holes = [Polygon(r) for p in polys for r in p.interiors if Polygon(r).area > 1.0]
    return {"axis": axis, "area_mm2": round(sum(p.area for p in polys), 3),
            "perimeter_mm": round(sum(p.exterior.length for p in polys), 3),
            "holes": len(holes), "hole_area_mm2": round(sum(h.area for h in holes), 3)}


def parting(path: str, axis: str) -> dict:
    """Parting plane of the dies (stage 71b): square to the press stroke, through the largest cross-section of the part (the middle
    of the band of sections within 2 % of the largest). parting_mm from the lower end, deep_half_mm = the deeper die half."""
    from .geometry import load_step
    from .mould_design import _orient, _section_area
    s = _orient(load_step(path), axis)
    bb = s.BoundingBox()
    zs = [bb.zmin + bb.zlen * (k + 0.5) / 9 for k in range(9)]
    areas = [_section_area(s, z) for z in zs]
    top = max(areas) or 1.0
    band = [z for z, a in zip(zs, areas) if a >= 0.98 * top]
    pz = sum(band) / len(band) - bb.zmin
    return {"parting_mm": round(pz, 3), "height_mm": round(bb.zlen, 3), "deep_half_mm": round(max(pz, bb.zlen - pz), 3)}


def stroke_axis(g: dict, proc: dict) -> str:
    """Press stroke: across the largest projected area (closed / open die, parting plane), or along the part's length
    (cold heading, extrusion, upsetting: Forging processes → stroke_axis = length)."""
    if str(proc.get("stroke_axis") or "").strip().lower() == "length":
        return max(g["bbox_axes_mm"], key=g["bbox_axes_mm"].get)
    return g["pull_direction"]


def features_of(rev: dict, proc: dict) -> dict:
    """Forging outline of a revision along the process' press stroke, worked out once and kept in its geometry."""
    from sqlalchemy import select

    from . import file_store
    from . import projects_db as db
    g = rev["geometry"] or {}
    axis = stroke_axis(g, proc)
    key = f"v2:{axis}"
    cached = (g.get("forging") or {}).get(key)
    if cached:
        return cached
    with db.engine().connect() as conn:
        row = conn.execute(select(db.files).where(db.files.c.id == rev["file_id"])).mappings().first()
    path = file_store.path_of(dict(row)) if row else None
    if not path or not path.exists():
        raise ForgingError("The 3D file of this revision is not in the storage folder, so the forging cannot be measured.")
    f = outline(str(path), axis) | parting(str(path), axis)
    geo = dict(g)
    geo["forging"] = dict(g.get("forging") or {}) | {key: f}
    with db.engine().begin() as conn:
        conn.execute(db.revisions.update().where(db.revisions.c.id == rev["id"]).values(geometry=geo))
    rev["geometry"] = geo
    return f


def _model(typed: dict) -> tuple[int, dict]:
    if typed.get("model") in MODELS:
        return (1 if typed["model"] == "forging" else 0), {"type": "user", "note": f"3D model chosen on the part: the {typed['model']} part"}
    v = int(_num(params(), "forging_model_default"))
    return v, {"type": "master", "sheet": "Parameters", "row": "forging / forging_model_default",
               "note": "the forging" if v else "the machined part (machining stock and draft are added)"}


def rm_part_items(d: dict, rev: dict) -> tuple[dict, dict]:
    """The part values of the RM formulas (rm_forging) and what they came from."""
    proc, mat = process_row(d["process"]), material_row(d["material"])
    f = features_of(rev, proc)
    g = rev["geometry"]
    cad = {"type": "cad", "file": rev["original_name"], "rev": rev["rev"], "sha256": rev["sha256"]}
    psrc = lambda c: {"type": "master", "sheet": "Mould & die database → Forging processes", "row": f"{proc['process']} / {c}",  # noqa: E731
                      "is_example": proc.get("is_example")}
    is_forging, msrc = _model(d["tool_inputs"] or {})
    axis = f["axis"].upper()
    items = {
        "forge_volume_cm3": {"value": g["volume_cm3"], "unit": "cm³", "source": cad | {"note": "Measured from the STEP file"}},
        "forge_surface_cm2": {"value": g["surface_area_mm2"] / 100, "unit": "cm²", "source": cad | {"note": "Measured from the STEP file"}},
        "forge_projected_mm2": {"value": f["area_mm2"], "unit": "mm²", "source": cad | {
            "note": f"Shadow across the press stroke ({axis}: " + ("along the part's length" if str(proc.get("stroke_axis")).lower() == "length"
                                                                   else "the largest projected area, parting plane") + ")"}},
        "forge_perimeter_mm": {"value": f["perimeter_mm"], "unit": "mm", "source": cad | {"note": f"Outline of the shadow along {axis}: the flash line"}},
        "forge_hole_area_mm2": {"value": f["hole_area_mm2"], "unit": "mm²", "source": cad | {
            "note": f"{f['holes']} hole(s) through along {axis}, pierced" if f["holes"] else f"no hole through along {axis}"}},
        "is_forging_model": {"value": is_forging, "unit": "", "source": msrc},
        "has_flash": {"value": float(proc["flash"]), "unit": "", "source": psrc("flash")},
        "heated": {"value": float(proc["heated"]), "unit": "", "source": psrc("heated")},
        "scale_loss_pct": {"value": float(mat["scale_loss_pct"]), "unit": "%", "source": {
            "type": "master", "sheet": "Mould & die database → Forging data", "row": f"{mat['material']} / scale_loss_pct",
            "is_example": mat.get("is_example")}},
        "machining_allowance_mm": {"value": float(proc["machining_allowance_mm"]), "unit": "mm", "source": psrc("machining_allowance_mm")},
        "draft_allowance_pct": {"value": float(proc["draft_allowance_pct"]), "unit": "%", "source": psrc("draft_allowance_pct")},
        "flash_overfill_pct": {"value": float(proc["flash_overfill_pct"]), "unit": "%", "source": psrc("flash_overfill_pct")},
    }
    return items, {"process": proc["process"], "model": "forging" if is_forging else "machined", "outline": f}


def checks(d: dict, rev: dict, proc: dict, mat: dict, f: dict, named: dict) -> list[dict]:
    """Forgeability: what makes the part hard or impossible to forge with this process (warnings, not cost)."""
    g = rev["geometry"]
    out = []
    add = lambda ok, what, detail: out.append({"ok": ok, "check": what, "detail": detail})  # noqa: E731
    wall, web = g.get("wall_mm") or 0, float(proc.get("min_web_mm") or 0)
    if wall:
        add(wall >= web, "Thinnest wall / web", f"{wall:g} mm (process needs ≥ {web:g} mm, Forging processes → min_web_mm)")
    rating = int(mat.get("forgeability") or 1)
    add(rating <= 3, "Material forgeability", f"{rating} of 5 (1 = easy; Forging data → forgeability)")
    fill = g.get("fill_ratio") or 0
    add(fill >= 0.2, "Shape complexity", f"fill ratio {fill:.2f}" + (" – blocker die added" if named.get("needs_blocker") else "")
        + ("; below 0.20: consider a preform or machining" if fill < 0.2 else ""))
    sl = named.get("_slenderness", 0)
    add(sl <= 8, "Slenderness L/D", f"{sl:.1f}" + (" – fullering / rolling added" if named.get("needs_fuller") else "")
        + ("; above 8: upsetter or cross-wedge rolling" if sl > 8 else ""))
    if f["holes"]:
        add(bool(proc["pierce_station"]), "Holes along the stroke", f"{f['holes']} hole(s), "
            + ("pierced after forging" if proc["pierce_station"] else "the process cannot pierce: drilled later"))
    if proc["heated"] and mat.get("forging_temp_c"):
        add(True, "Forging temperature", f"{mat['forging_temp_c']:g} °C (Forging data)")
    return out


def pick_press(proc: dict, need_t: float) -> dict:
    machines = [m for m in costing_setup.tables()["machines"] if m["process"] == proc["machine_process"]]
    if not machines:
        raise ForgingError(f"Master data → Machines has no machine of process '{proc['machine_process']}' (Forging processes → "
                           f"{proc['process']} / machine_process).")
    ok = sorted((m for m in machines if (m["tonnage_t"] or 0) >= need_t), key=lambda m: m["tonnage_t"])
    if not ok:
        big = max(machines, key=lambda m: m["tonnage_t"] or 0)
        raise ForgingError(f"The part needs a {need_t:,.0f} t press; the largest '{proc['machine_process']}' in Master data → Machines "
                           f"is {big['machine_id']} ({big['tonnage_t']:g} t). Add a bigger press there.")
    return ok[0]


def run(part_id: int, country: str | None = None, patch: dict | None = None) -> dict:
    """Forging line, press, heating and die of a forged part, traced; shaped like a tool cost result so it is stored as one."""
    from . import forging_inserts, register
    from .piece_cost import graft
    from .tool_cost import examples
    d = register.part_detail(part_id, with_rm=False) | (patch or {})      # patch = what-if, nothing stored
    rev = d["revisions"][0] if d["revisions"] else None
    if not rev or not rev["file_id"]:
        raise ForgingError("This part has no 3D file yet. Upload a revision.")
    typed = d["tool_inputs"] or {}
    try:
        rm = register._rm_compute(part_id, (country or d["tool_country"] or None))
    except (register.RegisterError, register.RMNotApplicable) as exc:
        raise ForgingError(str(exc)) from None
    proc, mat = process_row(d["process"]), material_row(d["material"])
    f = features_of(rev, proc)
    p = params()
    country = (country or d["tool_country"] or d["country"] or register_setup.settings()["default_country"]).upper()
    as_of = d["costing_month"] or rates.current_month()
    setup = costing_setup.tables()
    cur = {c["code"]: c for c in setup["countries"]}[country]["currency"]
    t = Trace(cur, (d.get("trace_overrides") or {}).get("tool"))
    you = {"type": "user", "note": f"Typed in the part register for {d['part_code']}"}
    cad = {"type": "cad", "file": rev["original_name"], "rev": rev["rev"], "sha256": rev["sha256"]}
    g = rev["geometry"]
    pull = f["axis"]
    across = sorted((v for a, v in g["bbox_axes_mm"].items() if a != pull), reverse=True)
    dims = sorted(g["bbox_axes_mm"].values(), reverse=True)
    slender = dims[0] / max(dims[1], 1e-9)
    psrc = lambda c: {"type": "master", "sheet": "Mould & die database → Forging processes", "row": f"{proc['process']} / {c}",  # noqa: E731
                      "is_example": proc.get("is_example")}
    dsrc = lambda c: {"type": "master", "sheet": "Mould & die database → Forging data", "row": f"{mat['material']} / {c}",  # noqa: E731
                      "is_example": mat.get("is_example")}
    seq = sequence(proc)
    if not seq:
        raise ForgingError(f"Forging processes → {proc['process']} has no sequence (press stations, comma separated).")
    volume, vnote = register._annual_volume(d)
    years = d.get("programme_life_years") or p.get("programme_years") or master_data.parameters("all").get("programme_years") or 5
    graft(t, rm, "rm:")
    flag = lambda k: ((float(typed[k]), "", you) if k in typed else  # noqa: E731
                      (_num(p, k), "", {"type": "master", "sheet": "Parameters", "row": f"forging / {k}"}))
    items = {
        "forged_g": "rm:calc:forged_g", "forging_cm3": "rm:calc:forging_cm3", "gross_g": "rm:calc:gross_g",
        "flash_t_mm": "rm:calc:flash_t_mm",
        "projected_mm2": (f["area_mm2"], "mm²", cad | {"note": f"Shadow on the parting plane (stroke along {pull.upper()})"}),
        "perimeter_mm": (f["perimeter_mm"], "mm", cad | {"note": "Outline of the shadow: the flash line"}),
        "surface_cm2": (g["surface_area_mm2"] / 100, "cm²", cad | {"note": "Measured from the STEP file"}),
        "has_holes": (1.0 if f["holes"] else 0.0, "", cad | {"note": f"{f['holes']} hole(s) through along the stroke"}),
        "fill_ratio": (g.get("fill_ratio") or 0, "", cad | {"note": "Part volume ÷ bounding box"}),
        "slenderness": (round(slender, 4), "", cad | {"note": f"Longest {dims[0]:g} ÷ second size {dims[1]:g} mm"}),
        "part_l": (across[0], "mm", cad | {"note": f"Bounding box across the stroke ({pull.upper()})"}),
        "part_w": (across[1], "mm", cad | {"note": f"Bounding box across the stroke ({pull.upper()})"}),
        "part_h": (g["bbox_axes_mm"][pull], "mm", cad | {"note": f"Bounding box along the stroke ({pull.upper()})"}),
        "deep_half_mm": (f["deep_half_mm"], "mm", cad | {"note": f"Parting plane through the largest section, {f['parting_mm']:g} mm "
                                                               f"from the lower end of {f['height_mm']:g} mm: the deeper die half"}),
        "hot_flow_mpa": (float(mat["hot_flow_mpa"]), "MPa", dsrc("hot_flow_mpa")),
        "cold_flow_mpa": (float(mat["cold_flow_mpa"]), "MPa", dsrc("cold_flow_mpa")),
        "heating_kwh_kg": (float(mat["heating_kwh_kg"]), "kWh/kg", dsrc("heating_kwh_kg")),
        "die_life_parts": (float(mat["die_life_parts"]), "parts", dsrc("die_life_parts")),
        "heated": (float(proc["heated"]), "", psrc("heated")), "has_flash": (float(proc["flash"]), "", psrc("flash")),
        "shape_factor": (float(proc["shape_factor"]), "", psrc("shape_factor")),
        "stations_base": (float(len(seq)), "stations", psrc("sequence") | {"note": " → ".join(seq)}),
        "pierce_station": (float(proc["pierce_station"]), "", psrc("pierce_station")),
        "blocker_fill_max": (float(proc["blocker_fill_max"]), "", psrc("blocker_fill_max")),
        "fuller_ld_min": (float(proc["fuller_ld_min"]), "", psrc("fuller_ld_min")),
        "stroke_s": (float(proc["stroke_s"]), "s", psrc("stroke_s")), "handling_s": (float(proc["handling_s"]), "s", psrc("handling_s")),
        "die_life_factor": (float(proc["die_life_factor"]), "", psrc("die_life_factor")),
        "impression_dies": (float(proc["impression_dies"]), "", psrc("impression_dies")),
        "oee_pct": (float(proc["oee_pct"]), "%", psrc("oee_pct")),
        "heat_treat_on": flag("heat_treat_on"), "shot_blast_on": flag("shot_blast_on"),
        "annual_volume": ((volume or p.get("annual_volume") or 0), "parts/yr", {"type": "register", "note": vnote}),
        "programme_years": (float(years), "years", {"type": "register", "note": "Programme years of the part, else Parameters"}),
    } | forging_inserts.items(d)
    names, missing = {}, []
    inputs = [r for r in setup["formula_inputs"] if r["scope"] == SCOPE]
    if not inputs:
        raise ForgingError("Master data has no Formula inputs for scope 'forging'.")
    allp = master_data.parameters("all")
    for inp in inputs:
        var, label, nid = inp["variable"], inp["label"] or inp["variable"], f"in:{inp['variable']}"
        if inp["source"] == "forging":
            v = items.get(inp["item"])
            if v is None:
                raise ForgingError(f"{label}: forging value '{inp['item']}' is not known.")
            if isinstance(v, str):
                nid = v
            else:
                t.add_input(nid, label, float(v[0]), v[1], v[2])
        elif inp["source"] == "parameter":
            val, where = p.get(inp["item"]), PART_TYPE
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                val, where = allp.get(inp["item"]), "all"
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                raise ForgingError(f"{label}: Master data → Parameters has no number '{inp['item']}' for forged parts.")
            t.add_input(nid, label, val, inp["unit"], {"type": "master", "sheet": "Parameters", "row": f"{where} / {inp['item']}"})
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
            raise ForgingError(f"Formula input '{var}' of scope forging has source '{inp['source']}', which forging cannot use.")
        names[var] = nid
    try:
        result, components, order = rate_engine.evaluate_scope(t, setup, SCOPE, names, cur, as_of)
    except (rate_engine.EngineError, rates.RateMissing) as exc:
        raise ForgingError(str(exc)) from None
    except ZeroDivisionError:
        raise ForgingError("A forging formula divides by zero: check Forging data, Forging processes and Parameters.") from None
    named = {r["name"]: t.value(f"calc:{r['name']}") for r in order}
    press = pick_press(proc, named.get("press_t_needed", 0))
    t.add_input("press", f"Press: {press['machine_id']} {press['name']}", float(press["tonnage_t"] or 0), "t",
                {"type": "master", "sheet": "Machines", "row": press["machine_id"], "is_example": press.get("is_example"),
                 "note": f"Smallest '{proc['machine_process']}' with ≥ {named.get('press_t_needed', 0):,.0f} t"})
    capex_node = "calc:die_capex" if "calc:die_capex" in t.nodes else None
    capex_inr = None
    if capex_node:
        capex_inr = t.compute("capex:inr", "Forging die CAPEX in INR", "value * fx", "INR", money=True,
                              names={"value": capex_node, "fx": rate_engine.fx_to_inr(t, cur, as_of)},
                              description=f"Converted with the INR per {cur} forex rate of {as_of}.")
    if "calc:die_steel_kg" in t.nodes:
        t.compute("tool_weight", "Die weight", "value", "kg", names={"value": "calc:die_steel_kg"})
    stations = list(seq)
    extra = [("Fullering / rolling", named.get("needs_fuller")), ("Blocker", named.get("needs_blocker"))]
    for name, on in extra:
        if on:
            stations.insert(max(len(stations) - 2, 1) if len(stations) > 1 else 1, name)
    if f["holes"] and proc["pierce_station"]:
        stations.append("Pierce")
    pre = (["Shear / saw billet", f"Induction heat to {mat['forging_temp_c']:g} °C"] if proc["heated"] else ["Cut billet / wire"])
    post = (["Heat treatment"] if items["heat_treat_on"][0] else []) + (["Shot blasting"] if items["shot_blast_on"][0] else [])
    out = t.to_dict(result)
    sets = int(round(named.get("die_sets", 1)))
    lines = int(round(named.get("presses_needed", 1)))
    out |= {"part_type": PART_TYPE, "country": country, "currency": cur, "as_of": as_of, "material": d["material"],
            "value": t.value(result), "value_inr": t.value("result:inr"), "capex": t.value(capex_node) if capex_node else None,
            "capex_inr": capex_inr, "capex_node": capex_node, "tools_count": sets, "cavities": 1, "components": components,
            "named": named, "process_code": proc["process"], "process_name": next(
                (x[1] for x in PROCESSES if x[0] == proc["process"]), proc["process"]),
            "sequence": {"before": pre, "press": stations, "after": post},
            "checks": checks(d, rev, proc, mat, f, named | {"_slenderness": slender}),
            "outline": f, "press": press, "model": "forging" if t.value("rm:in:is_forging_model") else "machined",
            "cycle_node": "calc:cycle_s", "life_node": "calc:die_life_set", "extra_node": "calc:process_extra_cost",
            "forging_lines": lines,
            "steps": [{"name": r["name"], "node": f"calc:{r['name']}", "is_result": bool(r["is_result"])} for r in order],
            "inputs": [{"variable": k, "node": v} for k, v in names.items()],
            "trial": {"machine": press, "machine_node": "press", "force_node": "calc:forging_force_t",
                      "force_t": named.get("forging_force_t", 0), "process": press["process"]},
            "missing": missing + rm["missing"], "priced": not (missing or rm["missing"])}
    out["warnings"] = [c["check"] + ": " + c["detail"] for c in out["checks"] if not c["ok"]]
    out["example"] = examples(out)
    return out
