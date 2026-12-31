"""Separate die buttons in fin dies (owner's request, 30 Dec 2026, Step 3 of separate_inserts.py).

Punches, pierce die buttons, louver / slit sets and blades of our fin dies are parts of their own already. The holes of the draw, ironing
and reflare stations are cut straight into the sub-die plate: one worn hole, and the whole plate is made again. Here every such hole gets
its own button, pressed in and held by a shoulder from below on the backing plate. Where the holes are too close for two buttons they stay
in the plate, with the reason.

The numbers come from the fin spec (no 3D search), so the page needs no finished tool design. 0 cost until "Use separate inserts"."""

from __future__ import annotations

import math

PART_TYPE = "fin"
EX = "EXAMPLE - replace with your fin-die maker's practice"
MARK = "(separate inserts)"
RULES = (      # name, value, unit, description
    ("ins_button_wall_mm", 2.0, "mm", "Fin die buttons: least steel between the hole and the outside of the button"),
    ("ins_wall_mm", 1.5, "mm", "Fin die buttons: least steel of the sub-die plate between two buttons or to its edge"),
    ("ins_shoulder_mm", 0.5, "mm", "Fin die buttons: the shoulder is this much wider than the button on every side"),
    ("ins_shoulder_h_mm", 4.0, "mm", "Fin die buttons: height of the shoulder"),
    ("ins_stop_solid_h", 0.0, "h", "Fin die buttons: hours the press stands when a sub-die plate has to be made again (0 = not given yet)"),
    ("ins_stop_separate_h", 0.0, "h", "Fin die buttons: hours the press stands when one button is changed from the spare (0 = not given yet)"),
)
KINDS = {"draw": ("Draw punch", "Draw sub-die plate"), "iron": ("Ironing punch", "Pierce holder"), "reflare": ("Reflare punch", "Draw sub-die plate")}
BUTTON = "Die button of the draw, ironing and reflare stations"
_S = {"category": "made", "material_code": "HAP40 (Hitachi powder HSS)", "weight_rule": "ins_round_cm3 * density / 1000", "process_code": "Grinding",
      "hours_rule": "jig_grind_h_per_hole"}
BOM = (
    _S | {"element": f"{BUTTON} {MARK}", "quantity_rule": "ins_round"},
    {"element": f"Die button hardening {MARK}", "quantity_rule": "min(1, ins_round)", "process_code": "Vacuum heat treatment (per kg)",
     "amount_rule": "(ins_round * ins_round_cm3 + ins_spare_cm3) * 8.1 / 1000"},
    {"element": f"Shoulder seat for a die button {MARK}", "quantity_rule": "ins_round", "process_code": "Grinding", "hours_rule": "jig_grind_h_per_hole"},
    {"element": f"Die button fitting {MARK}", "quantity_rule": "ins_round", "process_code": "Fitting & assembly", "hours_rule": "assy_h_per_punch"},
    _S | {"element": f"Spare die button {MARK}", "quantity_rule": "ins_spare_round"},
    _S | {"element": f"Spare draw, ironing and reflare punch {MARK}", "quantity_rule": "ins_spare_punch", "material_code": "SKH51 (JIS, = M2 HSS)",
          "weight_rule": "(hole_d + 3) ** 2 * punch_len_mm * density / 1e6", "hours_rule": "punch_grind_h_each"},
)


def _plates(des: dict) -> list:
    """[(station, punch Ø, holes on the plate)] of the stations whose holes are cut into the plate."""
    dia = {p["name"]: p["dims"][0] for p in des["parts"] if p["name"] in [v[0] for v in KINDS.values()]}
    return [(st, dia[KINDS[st["kind"]][0]] + 0.01) for st in des["stations"] if st["kind"] in KINDS]


def size(d: float, R: dict) -> float:
    """Outside diameter of the button round a hole, to the next half millimetre."""
    return math.ceil(2 * (d + 2 * R["ins_button_wall_mm"]) - 1e-6) / 2


def room(pts: list, od: float, st_len: float, die_w: float, R: dict) -> str:
    """Why the buttons do not fit side by side; "" when they do."""
    head = od + 2 * R["ins_shoulder_mm"]
    need = max(od + R["ins_wall_mm"], head + 0.2)
    near = min((math.dist(a[:2], b[:2]) for i, a in enumerate(pts) for b in pts[i + 1:i + 1 + 2 * max(8, int(math.sqrt(len(pts))) * 4)]), default=1e9)
    if near < need - 1e-6:
        return f"The holes are {near:.1f} mm apart; buttons Ø{od:g} need {need:.1f} mm."
    edge = min(min(x, st_len - x, y, die_w - y) for x, y, *_ in pts)
    if edge < head / 2 + R["ins_wall_mm"] - 1e-6:
        return f"A hole is {edge:.1f} mm from the edge of the plate; a button Ø{od:g} needs {head / 2 + R['ins_wall_mm']:.1f} mm."
    return ""


def find_in(des: dict) -> dict:
    from . import separate_inserts as si
    R, dd = si.rules(PART_TYPE), des["dims"]
    out = {"inserts": [], "solid": [], "cells": 1, "error": ""}
    first = {}
    for st, d in _plates(des):
        pts = des["grid"](d)
        od = size(d, R)
        row = {"half": f"Station {st['no']} {st['name']}", "station": st["no"], "what": "hole", "w": round(d, 2), "l": round(d, 2), "h": dd["subdie_h"], "round": True,
               "visible": False, "pcs": len(pts)}
        why = room(pts, od, dd["station_len"], dd["die_w"], R)
        if why:
            out["solid"].append(row | {"why": why + " They stay in the sub-die plate."})
            continue
        kind = first.setdefault((round(d, 2), od), f"F{len(out['inserts']) + 1}")          # named after its first station
        head = od + 2 * R["ins_shoulder_mm"]
        out["inserts"].append(row | {"id": f"F{len(out['inserts']) + 1}", "kind": kind, "od": od, "head": head, "head_h": R["ins_shoulder_h_mm"], "shank_text": f"Ø{od:g}",
                                     "why": "Wears", "std": False, "weak": False, "stress_mpa": 0, "cm3": round(head ** 2 * dd["subdie_h"] / 1000, 3)})
    for st in des["stations"]:
        if st["kind"] == "wave":
            out["solid"].append({"half": f"Station {st['no']} {st['name']}", "what": "wave form", "w": dd["foil_w"], "l": dd["die_w"], "h": dd["subdie_h"], "round": False, "visible": False,
                                 "pcs": 1, "why": "One wave over the whole strip: a joint would mark the fin. It stays one piece."})
    return out


def find(part_id: int) -> dict:
    from . import fin_part
    return find_in(fin_part.design(part_id))


def counts(found: dict) -> dict:
    from . import mould_db
    from .separate_inserts import VARS
    v = dict.fromkeys(VARS, 0.0)
    pct = float(mould_db.sizing_rules(PART_TYPE)["fin_spare_pct"]["value"])
    rows = found["inserts"]
    n = sum(r["pcs"] for r in rows)
    spare = {}
    for r in rows:
        spare.setdefault(r["kind"], [0, r["cm3"]])[0] += r["pcs"]
    spares = {k: (math.ceil(c * pct / 100 - 1e-9), cm3) for k, (c, cm3) in spare.items()}
    v["ins_round"] = float(n)
    v["ins_round_cm3"] = round(sum(r["pcs"] * r["cm3"] for r in rows) / n, 3) if n else 0.0
    v["ins_spare_round"] = float(sum(q for q, _ in spares.values()))
    v["ins_spare_cm3"] = round(sum(q * c for q, c in spares.values()), 3)
    v["ins_spare_punch"] = v["ins_spare_round"]
    return v


def apply_design(des: dict) -> dict:
    """The fin die design with the buttons as parts of their own: seats in the sub-die plates, one drawing per kind of button."""
    from . import separate_inserts as si
    R, found = si.rules(PART_TYPE), find_in(des)
    if not found["inserts"]:
        return des
    by_no = {p["no"]: p for p in des["parts"]}
    hard = next((p for p in des["parts"] if p["name"] == "Pierce die button"), {})
    grade = next((l["grade"] for l in des["die"]["lines"] if l["element"].startswith(BUTTON)), "") or hard.get("material", "")
    for r in found["inserts"]:
        st = next(s for s in des["stations"] if s["no"] == r["station"])
        p = by_no[st["subdie"]]
        p["holes"] = des["grid"](r["od"])
        p["notes"] = [f"{len(p['holes'])} seats Ø{r['od']:g} H7 for die buttons {r['kind']}, counterbore Ø{r['head']:g} × {r['head_h']:g} from below; "
                      f"pitch {des['spec']['hole_pitch_mm']:g} × {des['spec']['row_pitch_mm']:g} as the strip layout"]
    from .fin_die_draw import _hardness
    for kind in dict.fromkeys(r["kind"] for r in found["inserts"]):
        rows = [r for r in found["inserts"] if r["kind"] == kind]
        r, no = rows[0], len(des["parts"]) + 1
        des["parts"].append({"no": f"{no:02d}", "drawing": f"{des['prefix']}-{no:02d}", "name": f"Separate die button {kind}", "bom": f"{BUTTON} {MARK}", "shape": "round",
                             "dims": (r["od"], r["h"]), "bore": r["w"], "fit": "m5", "qty": sum(x["pcs"] for x in rows), "material": grade, "hardness": _hardness().get(grade, ""), "std": "", "holes": [],
                             "notes": [f"Opening Ø{r['w']:.2f}, outside Ø{r['od']:g} m5, shoulder Ø{r['head']:g} × {r['head_h']:g} at the lower end",
                                       "Stations " + ", ".join(str(x["station"]) for x in rows) + "; held by the shoulder on the backing plate; to change it take the sub-die plate off",
                                       "Top face ground flush with the sub-die plate"]})
    return des | {"buttons": found["inserts"]}


def bodies(des: dict, st: dict, z: float) -> tuple:
    """(sub-die plate with the seats, the buttons of the station) in 3D; (None, None) when the station has none."""
    import cadquery as cq
    r = next((x for x in des.get("buttons") or [] if x["station"] == st["no"]), None)
    if not r:
        return None, None
    dd = des["dims"]
    pts = [(st["x0"] + x, y) for x, y, _ in des["grid"](r["od"])]
    wp = lambda z0: cq.Workplane("XY").workplane(offset=z0).pushPoints(pts)
    head, shank = wp(z).circle(r["head"] / 2).extrude(r["head_h"], combine=False), wp(z + r["head_h"]).circle(r["od"] / 2).extrude(dd["subdie_h"] - r["head_h"], combine=False)
    box = cq.Workplane("XY").box(dd["station_len"] - 1, dd["die_w"], dd["subdie_h"], centered=False).translate((st["x0"], 0, z)).val()
    plate = box.cut(*head.vals(), *shank.vals())
    ring = lambda z0, h, od: wp(z0).circle(od / 2).circle(r["w"] / 2).extrude(h, combine=False).vals()
    return plate, cq.Compound.makeCompound([a.fuse(b) for a, b in zip(ring(z, r["head_h"], r["head"]), ring(z + r["head_h"], dd["subdie_h"] - r["head_h"], r["od"]))])


def view(part_id: int) -> list:
    """The first station with buttons for the 3D view of the page, before or after they are used."""
    from . import fin_part
    from .tool_design import Comp
    des = fin_part.design(part_id)
    if not des.get("buttons"):
        des = apply_design(des)
    out = []
    for st in des["stations"]:
        plate, buttons = bodies(des, st, 0.0)
        if plate is not None:
            for name, s, color in ((f"Sub-die plate, station {st['no']}", plate, "plate"), (f"Separate insert: die buttons, station {st['no']}", buttons, "hard")):
                b = s.BoundingBox()
                out.append(Comp(name, s, [(0.0, 0.0, 0.0)], size=(b.xlen, b.ylen, b.zlen), color=color))
            break
    return out


def money(part_id: int, was: dict, now: dict, lines: list) -> dict:
    """Part cost, and one worn hole: a new sub-die plate against one button (INR, toolroom cost before overheads)."""
    from . import fin_die, fin_part
    get = lambda name: next((x for x in lines if x["element"].startswith(name)), {"inr": 0.0, "qty": 0.0})
    own = [st["kind"] for st in fin_part.design(part_id)["stations"]]
    draw, iron = own.count("draw"), own.count("iron")
    plate = get("Draw sub-die plate")
    b, hard, fit, spare = get(BUTTON), get("Die button hardening"), get("Die button fitting"), get("Spare die button")
    out = {"repair_solid_inr": plate["inr"] / max(plate["qty"], 1) + get("Wire cut - die buttons & holders")["inr"] / (draw + 2 + iron) + get("Jig grinding")["inr"] / (draw + 3 + iron),
           "repair_separate_inr": (b["inr"] + fit["inr"]) / b["qty"] + hard["inr"] / (b["qty"] + spare["qty"]) if b["qty"] else None}
    try:
        f = fin_part.spec_for(part_id)
        out |= {"part_now_inr": fin_part._part(f, was)[0]["value_inr"], "part_new_inr": fin_part._part(f, now)[0]["value_inr"]}
    except (fin_part.FinPartError, fin_die.FinDieError) as exc:
        out["note"] = f"The part cost could not be worked out: {exc}"
    return out
