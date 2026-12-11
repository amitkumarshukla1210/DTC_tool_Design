"""Values the joining and assembly formulas can use (stage 72a): source "joining" for scope joining (one run per joint) and
source "piece" for scope assembly (the assembly cost)."""

JOINING_ITEMS = {
    "is_length": "1 if the process is costed by length (seam weld, brazing, adhesive bead), else 0",
    "is_count": "1 if the process is costed per joint, spot, fastener, part or assembly, else 0",
    "length_mm": "Joint length (mm): seam / bead length from the 3D contact, typed or from the Excel joint list",
    "sides": "Sides welded (a T-joint is usually welded on both sides): Joint rules, typed or Excel",
    "count": "Joints, spots or fasteners: instances in the 3D (fasteners), length ÷ pitch (spots), typed or Excel",
    "speed_mm_min": "Travel speed of the process (mm/min): Mould & die database → Joining processes",
    "time_per_joint_s": "Time per joint, spot or fastener (s): Joining processes",
    "handling_s": "Handling per joint (s): positioning, torch / gun in and out (Joining processes)",
    "mhr": "Machine hour rate of the process machine (full MHR trace)",
    "labour_rate": "Labour rate of Parameters → operator_grade (full labour-rate trace)",
    "operators": "Operators at the machine (Joining processes); a robot cell may need 0.5",
    "consumable_rate": "Consumable price per metre or per joint (Rates → process_unit, Joining: …); 0 when none",
}

ASSEMBLY_ITEMS = {
    "children_cost": "Σ child part cost × quantity: each child's latest part cost version, its buy price if bought, or its "
                     "assembly cost (sub-assembly)",
    "joining_cost": "Σ station cost of the line: (MHR + operators × labour rate) × stations in parallel × line cycle (or station "
                    "time) ÷ 3600",
    "consumables_cost": "Σ consumables of the joints: wire, gas, filler, electrodes, adhesive, labels",
    "fixture_cost": "Weld / assembly fixtures: typed on the assembly (stage 72b adds the fixture rules); 0 when none",
    "lifetime_volume": "Annual volume × programme years (assemblies over the fixture's programme)",
    "total_weight_kg": "Assembly weight = Σ child weight × quantity (kg)",
}
