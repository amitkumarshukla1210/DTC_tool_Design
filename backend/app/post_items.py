"""Values a post process (stage 71c) gives to its formulas: scope post_process (source = post_process).
Kept apart from post_process.py so costing_setup can list them."""

POST_ITEMS = {
    "is_machine": "1 if the basis is machine_time, else 0 (Post processes → basis)",
    "is_per_kg": "1 if the basis is per_kg_net, else 0",
    "is_per_dm2": "1 if the basis is per_dm2, else 0",
    "is_per_piece": "1 if the basis is per_piece, else 0",
    "mhr": "Machine hour rate of the process's machine (full MHR trace); 0 for bought-in treatments",
    "labour_rate": "Labour rate of Parameters → operator_grade (full trace); 0 for bought-in treatments",
    "operators": "Operators per machine (Post processes)",
    "cycle_s": "Cycle per part, per hole or per batch (s): typed on the part, else Post processes",
    "parts_per_cycle": "Parts per cycle (batch processes), Post processes",
    "qty": "Quantity: 1, or the holes (drilled holes of the 3D or typed on the part)",
    "net_kg": "Net part weight (kg) from the 3D model",
    "area_dm2": "Part surface (dm²) from the 3D model",
    "rate": "Price per kg / dm² / piece from the rate library (process_unit); 0 for machine processes",
}
