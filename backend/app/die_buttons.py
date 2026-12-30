"""Separate die buttons in press dies (owner's request, 30 Dec 2026, Step 2 of separate_inserts.py).

The punches, forming steels and pads of our press dies are parts of their own already. The openings the piercing punches enter are cut
straight into the die plate: one chipped edge, and the whole plate is made again. Here every small opening (hole, pilot hole, slot, small
notch) gets its own button, held by a shoulder from below, on the backing plate. Several openings too close for two buttons, large openings
and those next to a screw or the edge stay in the plate, with the reason.

Page, button, cost variables ins_* and "0 cost until used" are those of separate_inserts.py; this module only knows the press die."""

from __future__ import annotations

import copy
import math

EX = "EXAMPLE - replace with your press-tool practice"
MARK = "(separate inserts)"
STD_OD = (6, 8, 10, 13, 16, 20, 25, 32, 40, 50)          # outside diameters round buttons are usually sold in
LABELS = ("Piercing die opening", "Pilot-hole piercing die opening", "Notching die opening", "Cut-off die opening", "Die opening = scrap")

RULES = (      # name, value, unit, description
    ("ins_small_mm", 25.0, "mm", "Die buttons: a die opening up to this width gets its own button"),
    ("ins_len_max_mm", 60.0, "mm", "Die buttons: a longer opening stays in the die plate"),
    ("ins_button_wall_mm", 3.0, "mm", "Die buttons: least steel between the opening and the outside of the button"),
    ("ins_button_t_factor", 1.5, "× t", "Die buttons: that steel is also at least this many times the sheet thickness"),
    ("ins_wall_mm", 3.0, "mm", "Die buttons: least steel of the die plate between a button and a hole, another button or the edge"),
    ("ins_shoulder_mm", 1.5, "mm", "Die buttons: the shoulder is this much wider than the button on every side"),
    ("ins_shoulder_h_mm", 5.0, "mm", "Die buttons: height of the shoulder"),
    ("ins_spares", 1.0, "pcs", "Die buttons: spare buttons and spare piercing punches of each kind delivered with the die"),
    ("ins_stop_solid_h", 0.0, "h", "Die buttons: hours the die stands when the die plate has to be made again (0 = not given yet)"),
    ("ins_stop_separate_h", 0.0, "h", "Die buttons: hours the die stands when one button is changed from the spare (0 = not given yet)"),
)
_P = {"category": "process", "material_code": "", "operations": "blank,pierce"}
_S = {"category": "made", "material_code": "D2 (1.2379)", "operations": "blank,pierce"}
_O = {"category": "bought_out", "material_code": "", "operations": "blank,pierce", "unit_cost_rule": "350 + 40 * t"}
BOM = (
    _O | {"element": f"Round die button {MARK}", "quantity_rule": "ins_round"},
    _S | {"element": f"Shaped die button, steel and wire cut {MARK}", "quantity_rule": "ins_shape", "weight_rule": "ins_shape_cm3 * density / 1000",
          "process_code": "Wire cut", "hours_rule": "2"},
    _P | {"element": f"Die button hardening {MARK}", "quantity_rule": "min(1, ins_shape)", "process_code": "Heat treatment (per kg)",
          "amount_rule": "(ins_shape * ins_shape_cm3 + ins_spare_cm3) * 7.85 / 1000"},
    _P | {"element": f"Seat for a round die button {MARK}", "quantity_rule": "ins_round", "process_code": "CNC milling", "hours_rule": "0.5"},
    _P | {"element": f"Seat for a shaped die button {MARK}", "quantity_rule": "ins_shape", "process_code": "Wire cut", "hours_rule": "1.5"},
    _P | {"element": f"Die button fitting {MARK}", "quantity_rule": "ins_round + ins_shape", "process_code": "Fitting & assembly", "hours_rule": "0.5"},
    _O | {"element": f"Spare round die button {MARK}", "quantity_rule": "ins_spare_round"},
    _S | {"element": f"Spare shaped die button {MARK}", "quantity_rule": "ins_spare_shape", "weight_rule": "ins_shape_cm3 * density / 1000",
          "process_code": "Wire cut", "hours_rule": "2"},
    _O | {"element": f"Spare piercing punch {MARK}", "quantity_rule": "ins_spare_punch"},
)


def _has_openings(c) -> bool:
    return c.kind == "made" and any(str(o.get("label") or "").startswith(LABELS) for o in c.openings or [])


def _shank(pts, wall: float) -> tuple[dict, float]:
    """(outline of the button, diameter of a round opening or 0)."""
    from shapely.geometry import Polygon

    from .tool_design import _circle_of
    round_ = _circle_of(pts)
    if round_:
        x, y, r = round_
        need = 2 * r + 2 * wall
        return {"d": float(next((s for s in STD_OD if s >= need - 0.01), math.ceil(need))), "x": x, "y": y, "pts": None}, 2 * r
    p = Polygon(pts)
    box = p.minimum_rotated_rectangle.buffer(wall, join_style=2)
    return {"d": 0.0, "x": p.centroid.x, "y": p.centroid.y, "pts": [[round(a, 3), round(b, 3)] for a, b in list(box.exterior.coords)[:-1]]}, 0.0


def _outline(sh: dict, grow: float = 0.0):
    from shapely.geometry import Point, Polygon
    return Point(sh["x"], sh["y"]).buffer(sh["d"] / 2 + grow, 64) if sh["d"] else Polygon(sh["pts"]).buffer(grow, join_style=2)


def find(des: dict, t: float, R: dict) -> dict:
    """{"inserts", "solid", "cells"} of one press die, in the coordinates of its die plate."""
    from shapely.geometry import Polygon

    from .separate_inserts import _kinds, _size, _solid
    out = {"inserts": [], "solid": [], "cells": 1, "punches": 0}
    wall = max(R["ins_button_wall_mm"], R["ins_button_t_factor"] * t)
    for c in des["components"]:
        if not _has_openings(c) or len(c.locs) != 1:
            continue
        body, bb = c.shape, c.shape.BoundingBox()
        polys = [(o, Polygon(o["pts"]).buffer(0)) for o in c.openings]
        taken = []
        for i, (o, poly) in enumerate(polys):
            if not str(o.get("label") or "").startswith(LABELS):
                continue
            w, l = _size(poly)
            sh, d = _shank(o["pts"], wall)
            row = {"half": des["name"], "die": des["key"], "plate": c.name, "opening": i, "x": round(sh["x"], 2), "y": round(sh["y"], 2), "w": round(d or w, 2),
                   "l": round(d or l, 2), "h": round(bb.zlen, 1), "round": bool(d), "visible": False, "what": str(o["label"]).split(" die opening")[0].split(" =")[0]}
            why = ""
            if (d or w) > R["ins_small_mm"]:
                why = f"Large opening ({d or w:.1f} mm wide)."
            elif l > R["ins_len_max_mm"]:
                why = f"Longer than {R['ins_len_max_mm']:g} mm."
            else:
                own = _solid({"d": d, "x": sh["x"], "y": sh["y"], "pts": o["pts"]}, bb.zmin, bb.zmax, 0.02)      # a round one is cut as a true circle
                head = R["ins_shoulder_mm"]
                probes = (_solid(sh, bb.zmin, bb.zmax, R["ins_wall_mm"]).cut(own), _solid(sh, bb.zmin, bb.zmin + R["ins_shoulder_h_mm"], head + R["ins_wall_mm"]).cut(own))
                if any(body.intersect(p).Volume() < p.Volume() * 0.999 - 0.05 for p in probes):
                    ring = _outline(sh, head + R["ins_wall_mm"])
                    near = next((q for q, (_, p) in enumerate(polys) if q != i and p.intersects(ring) and not p.contains(poly)), None)
                    why = ("Another opening is too near: there is no steel for two buttons." if near is not None else
                           "A screw or dowel hole is too near." if any(math.hypot(h["x"] - sh["x"], h["y"] - sh["y"]) > 0.01 and ring.distance(_point(h)) < (h.get("cb_d") or h["d"]) / 2 for h in c.holes or [])
                           else f"Less than {R['ins_wall_mm']:g} mm steel to a pocket or the edge.")
                elif any(_outline(sh, head + R["ins_wall_mm"]).intersects(_outline(q["shank"], head)) for q in taken):
                    why = "Another button is too near: there is no steel for two buttons."
            if not why:
                row |= {"id": f"B{len(out['inserts']) + 1}", "shank": sh, "shank_text": f"Ø{sh['d']:g}" if sh["d"] else "%.1f × %.1f mm" % _size(_outline(sh)),
                        "why": "Small", "stress_mpa": 0, "weak": False, "std": bool(sh["d"]) and sh["d"] in STD_OD}
                got = _cut(body, bb, row, R)
                if got is None:
                    why = "It could not be cut out as one piece."
            if why:
                out["solid"].append({k: v for k, v in row.items() if k not in ("id", "shank")} | {"why": why + " It stays in the die plate."})
                continue
            row["cm3"] = round(got[0].Volume() / 1000, 3)
            taken.append(row)
            out["inserts"].append(row)
    _kinds(out["inserts"])
    out["punches"] = len({c.name for c in des["components"] if c.name.startswith("Piercing punch")}) if out["inserts"] else 0
    return out


def _point(h: dict):
    from shapely.geometry import Point
    return Point(h["x"], h["y"])


def _cut(body, bb, row: dict, R: dict):
    """(button, plate without it) or None. Together they are the plate as it was: the opening and the cutting edge stay the same."""
    from .separate_inserts import _solid
    sh = row["shank"]
    seat = _solid(sh, bb.zmin, bb.zmax).fuse(_solid(sh, bb.zmin, bb.zmin + R["ins_shoulder_h_mm"], R["ins_shoulder_mm"]))
    pin, rest = body.intersect(seat).clean(), body.cut(seat)
    main = max(rest.Solids(), key=lambda s: s.Volume(), default=None)
    if len(pin.Solids()) != 1 or main is None or abs(rest.Volume() - main.Volume()) > 1e-3 or abs(pin.Volume() + rest.Volume() - body.Volume()) > 0.5:
        return None
    return pin.Solids()[0], main


def counts(found: dict, R: dict) -> dict:
    """{die key: BOM variables} and the sum over the dies, from the buttons found in every die."""
    from .separate_inserts import VARS
    dies = {}
    for key in dict.fromkeys(r["die"] for r in found["inserts"]):
        v = dict.fromkeys(VARS, 0.0)
        for name, is_round in (("round", True), ("shape", False)):
            rows = [r for r in found["inserts"] if r["die"] == key and bool(r["shank"]["d"]) == is_round]
            kinds = {r["kind"]: r for r in rows}
            v[f"ins_{name}"] = float(len(rows))
            v[f"ins_{name}_cm3"] = round(sum(r["cm3"] for r in rows) / len(rows), 3) if rows else 0.0
            v[f"ins_spare_{name}"] = float(len(kinds) * R["ins_spares"])
            if not is_round:                       # round ones are bought hardened
                v["ins_spare_cm3"] = round(sum(r["cm3"] for r in kinds.values()) * R["ins_spares"], 3)
        v["ins_spare_punch"] = float((found.get("punches") or {}).get(key, 0) * R["ins_spares"])
        dies[key] = v
    total = {k: round(sum(v[k] for v in dies.values()), 3) for k in VARS}
    return {"vars": total, "dies": dies}


def split(des: dict, found: dict, R: dict) -> dict:
    """The die with its buttons as parts of their own."""
    from .tool_design import Comp
    comps, made = [copy.copy(c) for c in des["components"]], {}
    for c in comps:
        rows = [r for r in found["inserts"] if r["plate"] == c.name]
        if not rows or not _has_openings(c):
            continue
        body, bb, at = c.shape, c.shape.BoundingBox(), c.locs[0]
        c.openings, c.holes, c.notes, c.plate = list(c.openings), list(c.holes or []), list(c.notes or []), None
        for r in rows:
            got = _cut(body, bb, r, R)
            if got is None:
                raise ValueError(f"Die button {r['id']} could not be cut out of the {c.name.lower()}.")
            pin, body = got
            pb = pin.BoundingBox()
            org = (pb.xmin, pb.ymin, pb.zmin)
            loc = tuple(at[k] + org[k] for k in range(3))
            sh, o = r["shank"], c.openings[r["opening"]]
            if r["kind"] in made and abs(made[r["kind"]].shape.Volume() - pin.Volume()) < 0.01 * pin.Volume():
                made[r["kind"]].locs.append(loc)
            else:
                size = f"Ø{r['w']:.2f}" if r["round"] else f"{r['w']:.2f} × {r['l']:.2f}"
                made[r["kind"]] = Comp(
                    f"Separate insert {r['kind']} (die button)", pin.translate(tuple(-v for v in org)), [loc], material=c.material, hardness=c.hardness, color="hard",
                    size=(pb.xlen, pb.ylen, pb.zlen), drawing="solid",
                    openings=[] if r["round"] else [{"pts": [[round(x - org[0], 3), round(y - org[1], 3)] for x, y in o["pts"]], "label": o["label"], "tol": o.get("tol") or ""}],
                    holes=[{"x": round(sh["x"] - org[0], 3), "y": round(sh["y"] - org[1], 3), "d": r["w"], "kind": "fit", "label": o["label"], "depth": None, "top": True,
                            "cb_d": None, "cb_h": None}] if r["round"] else [],
                    notes=[f"Opening {size} mm {o.get('tol') or ''}: {o['label']}".strip(),
                           f"Outside {r['shank_text']}, fit H7/m6 in the die plate, held by its shoulder on the backing plate; to change it take the die plate off",
                           "Top face ground flush with the die plate, hardened. Drawn without clearance",
                           "Round: it may turn" if r["round"] else "Its shape keeps it from turning"] + ([f"Usual outside size {r['shank_text']}"] if r["std"] else [])
                    + [n for n in c.notes if "relief" in str(n)])
            text = f"Seat H7 for die button {r['kind']}"
            if sh["d"]:
                c.holes.append({"x": round(sh["x"], 3), "y": round(sh["y"], 3), "d": sh["d"], "kind": "fit", "depth": None, "top": False, "cb_d": sh["d"] + 2 * R["ins_shoulder_mm"],
                                "cb_h": R["ins_shoulder_h_mm"], "label": f"{text}: Ø{sh['d']:g} thru, counterbore Ø{sh['d'] + 2 * R['ins_shoulder_mm']:g} × {R['ins_shoulder_h_mm']:g} from below"})
                c.openings[r["opening"]] = None
            else:
                c.openings[r["opening"]] = {"pts": sh["pts"] + sh["pts"][:1], "label": f"{text}, shoulder seat {R['ins_shoulder_mm']:g} mm wider, {R['ins_shoulder_h_mm']:g} deep from below", "tol": "H7"}
        c.openings = [o for o in c.openings if o is not None]
        c.shape = body
        c.notes.append(f"{len(rows)} separate die button(s): seats H7, shoulder seats from below")
    order = [c for c in comps if c.kind == "made"] + list(made.values()) + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    return des | {"components": order, "notes": list(des.get("notes") or []) + [f"Separate inserts in use: {len(found['inserts'])} die button(s), held by a shoulder from below."]}


def design(dies: list, d: dict, t: float) -> list:
    """[(stage, design)] of a press die set with what can be a button (des["inserts"]); cut out only when "Use separate inserts" was pressed."""
    from . import separate_inserts as si
    used, out = (si.applied(d) or {}).get("dies") or {}, []
    for k, des in dies:
        try:
            R = si.rules("sheet_metal")
            found = find(des, t, R)
            des = des | {"inserts": found}
            if des["key"] in used and found["inserts"]:
                des = split(des, found, R)
        except Exception as exc:  # noqa: BLE001 - the die design itself must not fail for this; the page and the notes say it
            des = des | {"inserts": {"inserts": [], "solid": [], "cells": 1, "punches": 0, "error": str(exc) or exc.__class__.__name__},
                         "notes": list(des.get("notes") or []) + [f"Designer review needed: the die buttons could not be worked out ({exc})."]}
        out.append((k, des))
    return out


def merged(dies: list) -> dict:
    """The buttons of all dies in one list, numbered on."""
    out = {"inserts": [], "solid": [], "cells": 1, "error": "", "punches": {}}
    for k, des in dies:
        f = des.get("inserts") or {}
        name = lambda x: f"{k}-{x}"
        out["inserts"] += [r | {"id": name(r["id"]), "kind": name(r["kind"])} for r in f.get("inserts") or []]
        out["solid"] += f.get("solid") or []
        out["error"] = out["error"] or f.get("error") or ""
        out["punches"][des["key"]] = f.get("punches") or 0
    return out


def repair(lines: list, dies: dict) -> dict:
    """One chipped edge: a new die plate against a new button, for the die whose plate costs most."""
    best = {"repair_solid_inr": None, "repair_separate_inr": None, "repair_die": ""}
    for key, v in dies.items():
        own = [x for x in lines if x["die_key"] == key]
        plate = sum(x["inr"] for x in own if x["element"].startswith(("Die plate (cutting)", "Die plate extra height", "Wire cut - die profile")))
        new = [x for x in own if MARK in x["element"] and x["qty"]]
        n = v["ins_round"] + v["ins_shape"]
        each = [x["inr"] / x["qty"] for x in new if x["element"].startswith(("Round die button", "Shaped die button"))]
        fit = sum(x["inr"] for x in new if x["element"].startswith("Die button fitting")) / n if n else 0.0
        hard = sum(x["inr"] for x in new if x["element"].startswith("Die button hardening"))
        if n and each and (best["repair_solid_inr"] is None or plate > best["repair_solid_inr"]):
            best = {"repair_solid_inr": plate, "repair_separate_inr": max(each) + fit + (hard if v["ins_shape"] else 0.0), "repair_die": own[0]["die"] if own else key}
    return best
