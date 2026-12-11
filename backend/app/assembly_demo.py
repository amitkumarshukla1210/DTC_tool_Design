"""Complete assembly examples (roadmap stage 72a): a DC motor and a 3-seater couch, imported from 3D and costed to the landed cost.

    DC motor   rotor sub-assembly (machined shaft, pressed laminations, bought commutator and copper winding wire),
               brush holder sub-assembly (moulded holder, bought carbon brushes and lead wire, pressed brass terminals),
               die-cast housing and pulley, pressed end cover, moulded gear, bought ferrite magnets, bearings and screws
    Couch      welded steel frame sub-assembly (joints found in the 3D), moulded legs, bought foam, cushions, springs, fabric

Every buy price below is an EXAMPLE (price source says so) and every made part runs its own RM, tool and part-cost engine.
The joint lists of the motor are typed (a motor's joints are press-fits, windings and solder joints, not touching faces);
the couch frame's joints come from the 3D. Run: POST /api/assembly-examples or `python -m backend.app.assembly_demo`.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import register

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
EX = "EXAMPLE price (stage 72a assembly example) - replace with your quotation"

MAKE = lambda material, process: {"material": material, "process": process, "sourcing": "make"}  # noqa: E731
BUY = lambda price, unit="pc": {"process": "bought_out", "sourcing": "bought_out", "unit_price": price}  # noqa: E731


def _j(jid, a, b, process, count=0, length=0.0, sides=1, contact=""):
    return {"id": jid, "a": a, "b": b, "contact": contact, "process": process, "count": count, "length_mm": length, "sides": sides,
            "source": "typed"}


EXAMPLES = {
    "motor": {
        "file": "dc_motor.step", "project": ("EX-MOTOR", "Example – DC motor (stage 72a)"), "variant": ("STD", "Standard", 500000),
        "parts": {
            "motor_housing": MAKE("Aluminium ADC12 / A383", "die_casting"),
            "end_cover": MAKE("Mild steel CRCA / HR", "sheet_metal_progressive"),
            "ferrite_magnet": BUY(18.0),
            "shaft": MAKE("Carbon steel EN8 (C45) bar", "machined"),
            "lamination": MAKE("Mild steel CRCA / HR", "sheet_metal_progressive"),
            "commutator": BUY(22.0),
            "winding_wire": BUY(45.0),
            "brush_holder": MAKE("PA66 GF30", "injection_moulding"),
            "carbon_brush": BUY(6.0),
            "terminal": MAKE("Brass CuZn37 (CW508L) sheet", "sheet_metal_progressive"),
            "lead_wire": BUY(4.0),
            "ball_bearing": BUY(35.0),
            "pulley": MAKE("Zinc Zamak 3", "die_casting"),
            "drive_gear": MAKE("POM (acetal)", "injection_moulding"),
            "screw_m4": BUY(1.2),
        },
        "joints": {
            "rotor_assy": [
                _j("J1", "shaft", "lamination", "press_fit", 1), _j("J2", "lamination", "winding_wire", "coil_winding", 12),
                _j("J3", "shaft", "commutator", "press_fit", 1), _j("J4", "winding_wire", "commutator", "soldering", 12),
                _j("J5", "rotor_assy", "", "loading", 33, contact="part"), _j("J6", "rotor_assy", "", "balancing", 1, contact="assembly")],
            "brush_holder_assy": [
                _j("J1", "terminal", "lead_wire", "crimping", 2), _j("J2", "carbon_brush", "terminal", "soldering", 2),
                _j("J3", "carbon_brush", "brush_holder", "snap_fit", 2), _j("J4", "terminal", "brush_holder", "press_fit", 2),
                _j("J5", "brush_holder_assy", "", "loading", 7, contact="part")],
            "dc_motor": [
                _j("J1", "ferrite_magnet", "motor_housing", "adhesive_m", 0, 80), _j("J2", "ball_bearing", "motor_housing", "press_fit", 1),
                _j("J3", "ball_bearing", "end_cover", "press_fit", 1), _j("J4", "end_cover", "motor_housing", "screw", 2),
                _j("J5", "pulley", "shaft", "press_fit", 1), _j("J6", "drive_gear", "shaft", "press_fit", 1),
                _j("J7", "dc_motor", "", "loading", 12, contact="part"), _j("J8", "dc_motor", "", "labelling", 1, contact="assembly"),
                _j("J9", "dc_motor", "", "eol_test", 1, contact="assembly")],
        },
    },
    "couch": {
        "file": "sofa_3_seater.step", "project": ("EX-COUCH", "Example – 3-seater couch (stage 72a)"),
        "variant": ("STD", "Standard", 5000),
        "parts": {
            "frame_rail": BUY(420.0), "cross_member": BUY(180.0),
            "leg_plate": MAKE("Mild steel CRCA / HR", "sheet_metal_multistage"),
            "sofa_leg": MAKE("PP (polypropylene)", "injection_moulding"),
            "seat_foam": BUY(650.0), "back_cushion": BUY(520.0), "zigzag_spring": BUY(25.0), "fabric_cover": BUY(2200.0),
        },
        "joints": {                       # the frame (sofa_frame_assy): joints from the 3D (welds)
            "sofa_3_seater": [
                _j("J1", "sofa_leg", "leg_plate", "screw", 4), _j("J2", "zigzag_spring", "sofa_frame_assy", "snap_fit", 24),
                _j("J3", "sofa_3_seater", "", "loading", 23, contact="part"), _j("J4", "fabric_cover", "sofa_frame_assy", "stapling", 160),
                _j("J5", "sofa_3_seater", "", "upholstery", 1, contact="assembly"),
                _j("J6", "sofa_3_seater", "", "final_inspection", 1, contact="assembly"),
                _j("J7", "sofa_3_seater", "", "labelling", 1, contact="assembly")],
        },
    },
}


def _base(name: str) -> str:
    return re.sub(r"[_\-\s]+\d+$", "", name)


def build(which: str) -> dict:
    """Create the example project (once), import the 3D, cost every part bottom-up and store the assembly costs."""
    ex = EXAMPLES[which]
    code, pname = ex["project"]
    proj = next((p for p in register.list_projects() if p["code"] == code), None)
    if proj is None:
        proj = register.create_project({"code": code, "name": pname})
    pid = proj["id"]
    full = register.get_project(pid)
    var = next((v for v in full["variants"] if v["code"] == ex["variant"][0]), None)
    if var is None:
        full = register.create_variant(pid, {"code": ex["variant"][0], "name": ex["variant"][1], "annual_volume": ex["variant"][2]})
        var = next(v for v in full["variants"] if v["code"] == ex["variant"][0])      # create_variant returns the project
    data = (SAMPLES / ex["file"]).read_bytes()
    m = register.import_preview(data, ex["file"])
    items = {}
    for key, d in m["defs"].items():
        spec = ex["parts"].get(_base(d["name"]))
        pc = {"part_code": f"{code}-{_base(d['name']).upper().replace('_', '-')}"[:40]}     # fixed codes: a re-run updates the same parts
        if d["is_assembly"]:
            items[key] = {"process": "assembly"} | pc
        elif spec:
            items[key] = {k: spec[k] for k in ("material", "process", "sourcing") if k in spec} | pc
    r = register.import_commit(m["token"], pid, var["id"], items)
    by_key = r["part_ids_by_key"]
    rows, problems = [], []
    order = sorted(by_key.items(), key=lambda kv: m["defs"][kv[0]]["is_assembly"])      # parts first
    # assemblies: deepest first (a sub-assembly before the assembly that holds it)
    depth: dict = {}

    def deep(k):
        if k not in depth:
            kids = m["defs"][k]["children"]
            depth[k] = 1 + max([deep(c) for c in kids], default=0) if m["defs"][k]["is_assembly"] else 0
        return depth[k]
    order.sort(key=lambda kv: deep(kv[0]))
    for key, part_id in order:
        d = m["defs"][key]
        spec = ex["parts"].get(_base(d["name"])) or {}
        if not d["is_assembly"] and spec.get("unit_price") is not None:
            register.update_part(part_id, {"unit_price": spec["unit_price"], "price_currency": "INR", "price_source": EX,
                                           "price_is_example": True}, refresh=False)
        elif not d["is_assembly"]:
            for step in (register.compute_rm, register.compute_tool):
                try:
                    step(part_id, "assembly example")
                except Exception as exc:  # noqa: BLE001 - reported, the example goes on
                    problems.append(f"{d['name']}: {exc}")
        if d["is_assembly"] and d["name"] in ex["joints"]:
            inputs = dict(register.part_detail(part_id, with_rm=False).get("piece_inputs") or {})
            inputs["joints"] = ex["joints"][d["name"]]
            register.update_part(part_id, {"piece_inputs": inputs}, refresh=False)
        if d["is_assembly"] or spec.get("unit_price") is None:
            try:
                register.compute_piece(part_id, "assembly example")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{d['name']}: {exc}")
        p = register.part_detail(part_id, with_rm=False)
        rows.append({"part_id": part_id, "part_code": p["part_code"], "name": p["name"], "is_assembly": p["is_assembly"],
                     "process": p["process"], "cost_inr": p["piece_cost_inr"] if p["unit_price"] is None else p["unit_price"]})
    root = by_key[m["root"]]
    return {"project_id": pid, "project": code, "root_part_id": root, "rows": rows, "problems": problems,
            "summary": summary(root) if not problems else None}


def summary(part_id: int) -> dict:
    """The landed-cost build-up of an assembly: child groups, value-add, R&D, overhead, profit, packing, logistics."""
    tr = register.piece_trace(part_id)
    n = tr["nodes"]
    v = lambda k: n[k]["value"] if k in n else 0.0  # noqa: E731
    a = tr["assembly"]
    lines = [("Child parts (bought + made + sub-assemblies)", v("children_cost")),
             ("Joining / assembly line", v("joining_cost")), ("Consumables", v("consumables_cost")),
             ("Fixture amortisation", v("calc:fixture_amortisation")), ("Rejection", v("calc:rejection_cost")),
             ("Overhead", v("calc:overhead")), ("R&D / engineering", v("calc:rd_cost")), ("Profit", v("calc:profit")),
             ("Packing", v("calc:packing")), ("Logistics", v("calc:logistics"))]
    return {"value_inr": tr["value_inr"], "currency": tr["currency"], "lines": lines, "figures": a["figures"],
            "children": a["children"], "stations": a["stations"], "takt_s": a["takt_s"], "cycle_s": a["cycle_s"],
            "is_example": tr["is_example"]}


if __name__ == "__main__":
    import json
    import sys
    for w in sys.argv[1:] or list(EXAMPLES):
        print(json.dumps(build(w), indent=1, default=str))
