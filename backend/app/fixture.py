"""Weld / assembly fixtures (roadmap stage 72b): one fixture per station of the assembly line, designed from the parts it holds
and costed from its own bill of materials.

    Which stations    a station with a welding or assembly joint between two parts (Joining processes group welding /
                      assembly; loading, labelling, inspection, test and balancing stations have no fixture of their own)
    Parts held        both parts of each joint, fasteners (the smaller part of a fastener joint) excepted, every instance
                      placed in the 3D of the assembly; a part not in the 3D uses the bounding box of its own 3D, laid side by side
    The design        base plate (parts outline + margin), rest pads under the parts at the base level (3-2-1), locators on two
                      sides of each part, toggle clamps (pneumatic on robotic stations) on the outer side of each part plus one
                      per welded joint; clamp arms reach only fixture_clamp_reach_mm over the outer edge, so the joints between
                      the parts stay clear for the torch / gun
    The cost          scope "fixture" cost formulas on the design's own BOM: plate steel (kg × tool_material rate), machining,
                      standard parts (Mould & die database → Standard parts, element Fixture …), design / build / try-out
                      hours × process_hour rates, robotic factor, tool overhead and profit (tool_commercial), × copies for
                      stations running in parallel
    Outputs           3D (STEP), 2D drawing (PDF / DXF) and the fixture BOM per station

Every number comes from Master data → Parameters (part type assembly, fixture_*), Rates or the Mould & die database; the shipped
values are EXAMPLE values. A fixture cost typed on the assembly (Joints tab) replaces the sum of the station fixtures.
"""

from __future__ import annotations

import hashlib
import io
import re

from . import costing_setup, master_data, mould_db, rate_engine, rates
from .joining_items import FIXTURE_ITEMS

SCOPE = "fixture"
PART_TYPE = "assembly"
GROUPS = ("welding", "assembly")           # Joining processes groups whose stations get a fixture
SKIP = ("loading", "labelling", "final_inspection")
EXAMPLE = "EXAMPLE (stage 72b) - replace with your fixture maker's value"

PARAMETERS = {  # name: (value, unit, description)
    "fixture_margin_mm": (60, "mm", "Fixture base plate: margin around the parts outline (room for clamps and locators)"),
    "fixture_min_plate_mm": (300, "mm", "Fixture base plate: smallest length / width"),
    "fixture_plate_t_mm": (25, "mm", "Fixture base plate thickness"),
    "fixture_pad_h_mm": (30, "mm", "Fixture rest pad height (base plate top to the lowest part)"),
    "fixture_steel_density": (7.85, "g/cm³", "Fixture base plate steel density"),
    "fixture_pads_per_part": (3, "pcs", "Rest pads under each part at the base level (3-2-1 location)"),
    "fixture_locators_per_part": (2, "pcs", "Locators (pins / blocks) on the sides of each part held"),
    "fixture_clamps_per_part": (1, "pcs", "Toggle clamps on each part held"),
    "fixture_clamps_per_weld_joint": (1, "pcs", "Extra clamp for each welded joint (holds the gap closed while welding)"),
    "fixture_clamp_reach_mm": (15, "mm", "How far a clamp arm reaches over the outer edge of a part (weld access kept clear)"),
    "fixture_mach_base_h": (4, "h", "Fixture machining: set-up and plate faces"),
    "fixture_mach_h_per_m2": (6, "h/m²", "Fixture machining: hours per m² of base plate"),
    "fixture_mach_h_per_item": (0.5, "h", "Fixture machining: hours per pad / locator / clamp seat (holes, pockets)"),
    "fixture_design_base_h": (8, "h", "Fixture design: base hours"),
    "fixture_design_h_per_part": (2, "h", "Fixture design: hours per part held"),
    "fixture_build_base_h": (4, "h", "Fixture build: base fitting hours"),
    "fixture_build_h_per_item": (0.5, "h", "Fixture build: fitting hours per pad / locator / clamp"),
    "fixture_tryout_h": (4, "h", "Fixture try-out and first-off check"),
    "fixture_robot_factor": (1.6, "×", "Robotic station fixture: × direct cost (accuracy, pneumatics, sensors)"),
}
# code, part number, description, element, make, country, currency, price
STD_PARTS = [
    ("FIX-TGL-M", "GH-201-B", "Toggle clamp, horizontal, 230 kg hold", "Fixture clamp", "Generic", "IN", "INR", 1800),
    ("FIX-PNEU-CL", "PCL-40", "Pneumatic swing / toggle clamp Ø40 with sensor", "Fixture clamp (pneumatic)", "Generic", "IN", "INR", 9500),
    ("FIX-LOC-PIN", "LP-12", "Locating pin Ø12 with hardened bush", "Fixture locator", "Generic", "IN", "INR", 650),
    ("FIX-REST-PAD", "RP-25", "Rest pad 25 × 25, hardened and ground", "Fixture rest pad", "Generic", "IN", "INR", 450),
]
ELEMENTS = {"clamp": "Fixture clamp", "clamp_robotic": "Fixture clamp (pneumatic)", "locator": "Fixture locator",
            "pad": "Fixture rest pad"}
RATE_INPUTS = [  # variable, label, category, item, money
    ("plate_rate", "Base plate steel", "tool_material", "C45 / S50C", True),
    ("milling_rate", "CNC milling", "process_hour", "CNC milling", True),
    ("design_rate", "Design", "process_hour", "Design", True),
    ("fitting_rate", "Fitting & assembly", "process_hour", "Fitting & assembly", True),
    ("tryout_rate", "Try-out", "process_hour", "Tryout", True),
    ("tool_overhead_pct", "Tool overhead", "tool_commercial", "tool_overhead_pct", False),
    ("tool_profit_pct", "Tool profit", "tool_commercial", "tool_profit_pct", False),
]
FORMULAS = [  # name, label, formula, unit, result, description
    ("plate_l", "Base plate length", "max(parts_l_mm + 2 * fixture_margin_mm, fixture_min_plate_mm)", "mm", 0,
     "Parts outline + margin both sides (at least the smallest plate)"),
    ("plate_w", "Base plate width", "max(parts_w_mm + 2 * fixture_margin_mm, fixture_min_plate_mm)", "mm", 0, ""),
    ("plate_kg", "Base plate weight", "plate_l * plate_w * fixture_plate_t_mm * fixture_steel_density / 1000000", "kg", 0, ""),
    ("plate_cost", "Base plate steel", "plate_kg * plate_rate", "{cur}", 0, "Plate weight × tool steel rate"),
    ("items", "Pads + locators + clamps", "pads + locators + clamps", "pcs", 0, "From the fixture design (BOM)"),
    ("machining_h", "Machining hours", "fixture_mach_base_h + plate_l * plate_w / 1000000 * fixture_mach_h_per_m2 + items * "
     "fixture_mach_h_per_item", "h", 0, "Set-up + plate area + seats for each item"),
    ("machining_cost", "Machining", "machining_h * milling_rate", "{cur}", 0, ""),
    ("std_parts_cost", "Standard parts", "pads * pad_price + locators * locator_price + clamps * clamp_price", "{cur}", 0,
     "Rest pads, locators, clamps (Standard parts)"),
    ("design_h", "Design hours", "fixture_design_base_h + parts * fixture_design_h_per_part", "h", 0, ""),
    ("design_cost", "Design", "design_h * design_rate", "{cur}", 0, "3D, drawing and BOM"),
    ("build_h", "Build hours", "fixture_build_base_h + items * fixture_build_h_per_item", "h", 0, ""),
    ("build_cost", "Build (fitting)", "build_h * fitting_rate", "{cur}", 0, ""),
    ("tryout_cost", "Try-out", "fixture_tryout_h * tryout_rate", "{cur}", 0, "Try-out and first-off check"),
    ("direct_cost", "Direct cost", "plate_cost + machining_cost + std_parts_cost + design_cost + build_cost + tryout_cost", "{cur}",
     0, ""),
    ("factored_cost", "Direct cost × robotic factor", "direct_cost * (1 + is_robotic * (fixture_robot_factor - 1))", "{cur}", 0,
     "Robotic stations need a more accurate fixture with pneumatics and sensors"),
    ("overhead", "Overhead", "factored_cost * tool_overhead_pct / 100", "{cur}", 0, "Rates → tool_commercial"),
    ("profit", "Profit", "(factored_cost + overhead) * tool_profit_pct / 100", "{cur}", 0, "Rates → tool_commercial"),
    ("fixture_each", "Fixture price (one set)", "factored_cost + overhead + profit", "{cur}", 0, ""),
    ("station_fixture", "Station fixtures", "fixture_each * copies", "{cur}", 1,
     "One fixture per station; a station running in parallel needs a copy each"),
]


class FixtureError(ValueError):
    pass


# ---------- master data ----------

def seed() -> dict:
    """Add the fixture master data that is missing; existing rows are never changed. Idempotent."""
    out = {"parameters": 0, "standard_parts": 0, "formulas": 0, "inputs": 0}
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    for k, (v, u, desc) in PARAMETERS.items():
        if (PART_TYPE, k) not in have:
            sheets["Parameters"].append({"part_type": PART_TYPE, "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            out["parameters"] += 1
    if out["parameters"]:
        master_data.write(sheets)
    d = mould_db.tables()
    have = {r["code"] for r in d["standard_parts"]}
    for code, pn, desc, el, make, country, cur, price in STD_PARTS:
        if code not in have:
            d["standard_parts"].append({"code": code, "part_number": pn, "description": desc, "element": el, "make": make,
                                        "country": country, "currency": cur, "price": price, "is_example": True,
                                        "notes": "EXAMPLE catalogue price (stage 72b fixtures) - replace with your quote"})
            out["standard_parts"] += 1
    if out["standard_parts"]:
        mould_db.write(d)
    s = costing_setup.tables()
    have = {(r["scope"], r["name"]) for r in s["cost_formulas"]}
    for name, label, f, unit, res, desc in FORMULAS:
        if (SCOPE, name) not in have:
            s["cost_formulas"].append({"scope": SCOPE, "name": name, "label": label, "formula": f, "unit": unit, "is_result": bool(res),
                                       "description": desc})
            out["formulas"] += 1
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    rows = [(k, v.split(" (")[0].split(",")[0], SCOPE, "", k, k.endswith("_price"), "") for k, v in FIXTURE_ITEMS.items()]
    rows += [(k, desc.split(":")[-1].strip().split(" (")[0].capitalize(), "parameter", "", k, False, u)
             for k, (_v, u, desc) in PARAMETERS.items() if k not in ("fixture_pads_per_part", "fixture_locators_per_part",
                                                                     "fixture_clamps_per_part", "fixture_clamps_per_weld_joint",
                                                                     "fixture_clamp_reach_mm", "fixture_pad_h_mm")]
    rows += [(var, label, "rate", cat, item, money, "") for var, label, cat, item, money in RATE_INPUTS]
    for var, label, source, cat, item, money, unit in rows:
        if (SCOPE, var) not in have:
            s["formula_inputs"].append({"scope": SCOPE, "variable": var, "label": label, "source": source, "category": cat,
                                        "item": item, "is_money": bool(money), "unit": unit})
            out["inputs"] += 1
    if out["formulas"] or out["inputs"]:
        costing_setup.write(s)
    return out


def params() -> dict:
    return master_data.parameters(PART_TYPE)


def _num(p: dict, k: str) -> float:
    v = p.get(k)
    if not isinstance(v, (int, float)):
        raise FixtureError(f"Master data → Parameters has no number '{k}' (part type assembly or all).")
    return float(v)


def std_part(element: str, country: str) -> dict:
    rows = [r for r in mould_db.tables()["standard_parts"] if r.get("element") == element]
    if not rows:
        raise FixtureError(f"Mould & die database → Standard parts has no row with element '{element}'.")
    return next((r for r in rows if r.get("country") == country), None) or next((r for r in rows if r.get("country") == "IN"), rows[0])


# ---------- where the parts are ----------

_PLACED: dict = {}


def _norm(name: str) -> str:
    return re.sub(r"[_\-\s]+\d+$", "", name)


def placed(path: str | None, sub: str | None) -> dict:
    """{part name: [(xmin, ymin, zmin, xmax, ymax, zmax), ...]} of the parts placed directly in the (sub-)assembly of a STEP file."""
    if not path:
        return {}
    from pathlib import Path

    import cadquery as cq

    from . import cad_import
    key = (hashlib.sha1(Path(path).read_bytes()).hexdigest(), sub)
    if key not in _PLACED:
        if len(_PLACED) > 32:
            _PLACED.clear()
        out: dict = {}
        try:
            s = cad_import.read_structure(path, "assembly")
        except cad_import.ImportError_:
            _PLACED[key] = {}
            return {}
        d = s["defs"]
        root = d[s["root"]]
        if sub and root["name"] != sub:
            root = next((x for x in d.values() if x["is_assembly"] and x["name"] == sub), None)
        for k, sh in (root or {}).get("placed", []):
            if sh is None:
                continue
            b = cq.Shape.cast(sh).BoundingBox()
            out.setdefault(_norm(d[k]["name"]), []).append((b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax))
        _PLACED[key] = out
    return {k: list(v) for k, v in _PLACED[key].items()}


def _own_box(part_id: int | None) -> tuple | None:
    if not part_id:
        return None
    from . import register
    c = register.part_detail(part_id, with_rm=False)
    rev = next((r for r in c["revisions"] if r["id"] == c["current_revision_id"]), None) or {}
    bb = (rev.get("geometry") or {}).get("bbox_mm")
    if not bb:
        return None
    return (0.0, 0.0, 0.0, float(bb["length"]), float(bb["width"]), float(bb["height"]))


# ---------- the design (layout) ----------

def _overlap(a: tuple, b: tuple, gap: float = 0.5) -> bool:
    return all(a[i] < b[i + 3] - gap and b[i] < a[i + 3] - gap for i in range(3))


def _vol(b) -> float:
    return max(b[3] - b[0], 0) * max(b[4] - b[1], 0) * max(b[5] - b[2], 0)


def _inside(a, b) -> float:
    """Share of box a's volume inside box b."""
    ov = [max(0.0, min(a[i + 3], b[i + 3]) - max(a[i], b[i])) for i in range(3)]
    return ov[0] * ov[1] * ov[2] / max(_vol(a), 1e-9)


def _stacks(boxes: list) -> list[tuple]:
    """Pieces of one part touching each other (a lamination stack) merged into one box each."""
    groups: list[list] = []
    for b in boxes:
        hit = [g for g in groups if any(all(b[i] <= o[i + 3] + 0.05 and o[i] <= b[i + 3] + 0.05 for i in range(3)) for o in g)]
        merged = [b] + [x for g in hit for x in g]
        groups = [g for g in groups if g not in hit] + [merged]
    return [(min(x[0] for x in g), min(x[1] for x in g), min(x[2] for x in g), max(x[3] for x in g), max(x[4] for x in g),
             max(x[5] for x in g)) for g in groups]


def _free(box: tuple, others: list[tuple]) -> bool:
    return not any(_overlap(box, o) for o in others)


def needs_fixture(st: dict, procs: dict, boxes: dict | None = None) -> bool:
    """A station with a welding / assembly joint between parts, holding at least two part instances (one part with its
    fasteners alone needs no fixture)."""
    names = held_names(st, procs)
    return sum(len(_stacks((boxes or {}).get(n))) if (boxes or {}).get(n) else 1 for n in names) >= 2


def held_names(st: dict, procs: dict) -> list[str]:
    names: list[str] = []
    for j in st["joints"]:
        pr = procs.get(j.get("process") or "") or {}
        if pr.get("process_group") not in GROUPS or pr.get("code") in SKIP or not (j.get("a") and j.get("b")):
            continue
        for n in (j["a"], j["b"]):
            if n == j["b"] and j.get("contact") == "fastener":
                continue
            if n not in names:
                names.append(n)
    return names


def layout(st: dict, procs: dict, p: dict, boxes: dict, kid_ids: dict) -> dict:
    """The fixture of one station: parts held, base plate, pads, locators and clamps (positions in the assembly's frame)."""
    margin, min_plate = _num(p, "fixture_margin_mm"), _num(p, "fixture_min_plate_mm")
    t, pad_h, reach = _num(p, "fixture_plate_t_mm"), _num(p, "fixture_pad_h_mm"), _num(p, "fixture_clamp_reach_mm")
    n_pad, n_loc = int(_num(p, "fixture_pads_per_part")), int(_num(p, "fixture_locators_per_part"))
    n_clamp, n_weld = int(_num(p, "fixture_clamps_per_part")), int(_num(p, "fixture_clamps_per_weld_joint"))
    held, notes, from_3d, side = [], [], 0, 0.0
    names = held_names(st, procs)
    x_next = max((b[3] for n in names for b in boxes.get(n, [])), default=0.0) + margin
    for n in names:
        if boxes.get(n):
            from_3d += 1
            stacks = _stacks(boxes[n])
            if len(stacks) < len(boxes[n]):
                notes.append(f"{n}: {len(boxes[n])} pieces touching each other held as {len(stacks)} stack(s)")
            held += [{"name": n, "box": b} for b in stacks]
            continue
        own = _own_box(kid_ids.get(n))
        if own is None:
            notes.append(f"{n}: no 3D size found, shown as a {min_plate / 3:.0f} mm cube")
            own = (0.0, 0.0, 0.0, min_plate / 3, min_plate / 3, min_plate / 3)
        else:
            notes.append(f"{n}: not placed in the assembly 3D, its own 3D size laid beside the other parts")
        b = (x_next, side, 0.0, x_next + own[3], side + own[4], own[5])
        x_next = b[3] + margin
        held.append({"name": n, "box": b})
    if not held:
        raise FixtureError(f"Station {st['no']}: no parts to hold.")
    for h in held:                       # a part inside another (bearing in its housing) is located by that part
        host = next((o for o in held if o is not h and _vol(o["box"]) > _vol(h["box"]) and _inside(h["box"], o["box"]) >= 0.5), None)
        h["in"] = host["name"] if host else None
    inside = sorted({h["name"] for h in held if h["in"]})
    if inside:
        notes.append(f"located by the part they sit in (no pads, locators or clamps of their own): {', '.join(inside)}")
    xs0, ys0 = min(h["box"][0] for h in held), min(h["box"][1] for h in held)
    xs1, ys1 = max(h["box"][3] for h in held), max(h["box"][4] for h in held)
    z0 = min(h["box"][2] for h in held)
    parts_l, parts_w = xs1 - xs0, ys1 - ys0
    pl, pw = max(parts_l + 2 * margin, min_plate), max(parts_w + 2 * margin, min_plate)
    cx, cy = (xs0 + xs1) / 2, (ys0 + ys1) / 2
    top = z0 - pad_h
    plate = (cx - pl / 2, cy - pw / 2, top - t, cx + pl / 2, cy + pw / 2, top)
    solids = [h["box"] for h in held if not h["in"]]
    low = [h["box"] for h in held if h["box"][2] <= z0 + 1.0 and not h["in"]] or [h["box"] for h in held]
    ub = (min(b[0] for b in low), min(b[1] for b in low), max(b[3] for b in low), max(b[4] for b in low))
    pads, locs, clamps, clashes = [], [], [], 0
    for h in held:
        if h["in"]:
            continue
        x0, y0, hz0, x1, y1, hz1 = h["box"]
        L, W = x1 - x0, y1 - y0
        if hz0 <= z0 + 1.0 and n_pad > 0:            # parts at the base level sit on rest pads; the others on the parts below
            spots = [(x0 + 0.2 * L, y0 + 0.2 * W), (x1 - 0.2 * L, y0 + 0.2 * W), ((x0 + x1) / 2, y1 - 0.2 * W),
                     (x0 + 0.2 * L, y1 - 0.2 * W), (x1 - 0.2 * L, y1 - 0.2 * W), ((x0 + x1) / 2, y0 + 0.2 * W)]
            for k in range(n_pad):
                px, py = spots[k % len(spots)]
                a = min(25.0, max(L, 1) * 0.4, max(W, 1) * 0.4, 25.0)
                pads.append({"part": h["name"], "box": (px - a / 2, py - a / 2, top, px + a / 2, py + a / 2, hz0)})
        # sides in order of how far they face away from the centre of the parts (outer side first)
        faces = sorted([("-x", cx - x0), ("+x", x1 - cx), ("-y", cy - y0), ("+y", y1 - cy)], key=lambda f: -f[1])
        hz_loc = min(hz1, hz0 + max(min((hz1 - hz0) / 2, 20.0), 5.0))

        base = hz0 <= z0 + 1.0
        # a part at the base level is located next to its own outline; a part sitting on other parts from a post outside the
        # outline of the base-level parts, with an arm in to the part (above the parts below)
        bx0, by0, bx1, by1 = (x0, y0, x1, y1) if base else ub

        def at(face: str, frac: float, w: float, d: float, ztop: float, gap: float = 1.0) -> tuple:
            if face in ("-x", "+x"):
                y = y0 + frac * W
                xa = bx0 - gap - d if face == "-x" else bx1 + gap
                return (xa, y - w / 2, top, xa + d, y + w / 2, ztop)
            x = x0 + frac * L
            ya = by0 - gap - d if face == "-y" else by1 + gap
            return (x - w / 2, ya, top, x + w / 2, ya + d, ztop)

        def arm_to(face: str, post: tuple, z0_: float, z1_: float, over: float) -> tuple | None:
            """Arm from a post to over mm past the part's outer edge (None: the post stands at the part)."""
            ax = {"-x": (post[0], post[1] + 2, z0_, x0 + over, post[4] - 2, z1_), "+x": (x1 - over, post[1] + 2, z0_, post[3], post[4] - 2, z1_),
                  "-y": (post[0] + 2, post[1], z0_, post[3] - 2, y0 + over, z1_), "+y": (post[0] + 2, y1 - over, z0_, post[3] - 2, post[4], z1_)}
            return ax[face]

        others = [s_ for s_ in solids if s_ != h["box"]]
        taken = lambda: [x["box"] for x in locs] + [c["body"] for c in clamps]  # noqa: E731
        used: list[str] = []
        for k in range(n_loc):          # locators on two different sides (-x and -y first: X and Y located)
            order = ["-x", "-y", "+x", "+y"]
            ztop = hz_loc if base else hz0 - 0.5
            pick = next((f for f in order if f not in used and _free(at(f, 0.5, 12, 12, ztop, 0.0 if base else 10.0), others + taken())), None)
            if pick is None:
                pick = next((f for f in order if f not in used), order[k % 4])
                clashes += 1
            used.append(pick)
            post = at(pick, 0.5, 12, 12, ztop, 0.0 if base else 10.0)
            locs.append({"part": h["name"], "face": pick, "box": post,
                         "arm": None if base else arm_to(pick, post, hz0, hz_loc, 0.0)})
        want = n_clamp + n_weld * sum(1 for j in st["joints"] if j.get("b") == h["name"] and
                                      (procs.get(j.get("process") or "") or {}).get("process_group") == "welding"
                                      and h is next(x for x in held if x["name"] == h["name"]))
        for k in range(want):
            frac = (0.25, 0.75, 0.5)[k % 3]
            placed_ = None
            for f, _d in faces:
                if _free(at(f, frac, 40, 30, hz1 + 10, 10.0), others + taken()):
                    placed_ = f
                    break
            if placed_ is None:
                placed_ = faces[k % 4][0]
                clashes += 1
            body = at(placed_, frac, 40, 30, hz1 + 10, 10.0)
            clamps.append({"part": h["name"], "face": placed_, "body": body, "arm": arm_to(placed_, body, hz1, hz1 + 10, reach)})
    # elements past the costed plate: the plate is drawn bigger and the note says so
    els = [c["body"] for c in clamps] + [x["box"] for x in locs]
    need = (min([plate[0]] + [b[0] - 10 for b in els]), min([plate[1]] + [b[1] - 10 for b in els]),
            max([plate[3]] + [b[3] + 10 for b in els]), max([plate[4]] + [b[4] + 10 for b in els]))
    if need[0] < plate[0] - 0.5 or need[1] < plate[1] - 0.5 or need[2] > plate[3] + 0.5 or need[3] > plate[4] + 0.5:
        notes.append(f"clamps / locators reach past the margin: plate drawn {need[2] - need[0]:.0f} × {need[3] - need[1]:.0f} mm "
                     f"(costed {pl:.0f} × {pw:.0f} mm); raise fixture_margin_mm to cost it")
        plate = (need[0], need[1], plate[2], need[2], need[3], plate[5])
    if clashes:
        notes.append(f"{clashes} locator / clamp position(s) overlap the outline box of another part: check in the 3D")
    robotic = any((procs.get(j.get("process") or "") or {}).get("mode") == "robotic" for j in st["joints"])
    return {"no": st["no"], "machine_id": st["machine_id"], "robotic": robotic, "held": held, "names": names,
            "parts_l": parts_l, "parts_w": parts_w, "plate": plate, "plate_l": pl, "plate_w": pw, "pads": pads, "locators": locs,
            "clamps": clamps, "notes": notes, "from_3d": from_3d, "weld_access": f"clamp arms reach {reach:g} mm over the outer edge only"}


def bom(lay: dict, country: str, p: dict) -> list[dict]:
    """Bill of materials of one station fixture (what the cost is worked out on)."""
    cl = std_part(ELEMENTS["clamp_robotic" if lay["robotic"] else "clamp"], country)
    loc, pad = std_part(ELEMENTS["locator"], country), std_part(ELEMENTS["pad"], country)
    t = _num(p, "fixture_plate_t_mm")
    kg = lay["plate_l"] * lay["plate_w"] * t * _num(p, "fixture_steel_density") / 1e6
    rows = [{"item": 1, "name": "Base plate", "spec": f"{lay['plate_l']:.0f} × {lay['plate_w']:.0f} × {t:g} mm, C45 / S50C, "
             f"{kg:.1f} kg", "qty": 1, "kind": "made", "code": "", "make": ""}]
    for name, sp, n in (("Rest pad", pad, len(lay["pads"])), ("Locator", loc, len(lay["locators"])), ("Clamp", cl, len(lay["clamps"]))):
        if n:
            rows.append({"item": len(rows) + 1, "name": name, "spec": sp["description"], "qty": n, "kind": "standard part",
                         "code": sp["code"], "make": f"{sp['make']} {sp.get('part_number') or ''}".strip(),
                         "price": sp["price"], "currency": sp["currency"], "is_example": bool(sp.get("is_example"))})
    return rows


# ---------- the cost ----------

def cost(t, lay: dict, copies_node: str, country: str, cur: str, as_of: str, setup: dict, p: dict, prefix: str) -> dict:
    """Run scope fixture on one station's design; the sub-trace is grafted into t under prefix. Returns its nodes and values."""
    from .piece_cost import graft
    from .trace import Trace
    sub = Trace(cur)
    names, missing = {}, []
    lsrc = {"type": "cad", "note": f"Fixture design of station {lay['no']}: " + (f"{lay['from_3d']} of {len(lay['names'])} parts placed "
            "in the assembly 3D" if lay["from_3d"] else "parts' own 3D sizes")}
    bsrc = {"type": "register", "note": f"Fixture BOM of station {lay['no']} (Fixture tab)"}
    rob = std_part(ELEMENTS["clamp_robotic" if lay["robotic"] else "clamp"], country)
    sps = {"clamp_price": rob, "locator_price": std_part(ELEMENTS["locator"], country), "pad_price": std_part(ELEMENTS["pad"], country)}
    values = {"parts_l_mm": (lay["parts_l"], "mm", lsrc), "parts_w_mm": (lay["parts_w"], "mm", lsrc),
              "parts": (len(lay["held"]), "pcs", lsrc), "pads": (len(lay["pads"]), "pcs", bsrc),
              "locators": (len(lay["locators"]), "pcs", bsrc), "clamps": (len(lay["clamps"]), "pcs", bsrc),
              "is_robotic": (1.0 if lay["robotic"] else 0.0, "", {"type": "master", "sheet": "Mould & die database → Joining processes",
                                                                     "row": f"mode of the processes at station {lay['no']}"})}
    for inp in [r for r in setup["formula_inputs"] if r["scope"] == SCOPE]:
        var, label, nid = inp["variable"], inp["label"] or inp["variable"], f"in:{inp['variable']}"
        if inp["source"] == SCOPE:
            item = inp["item"]
            if item == "copies":
                sub.add_input(nid, label, t.value(copies_node), "pcs", {"type": "register", "note": f"Station {lay['no']} in parallel "
                              "(Line balancing)"})
            elif item in sps:
                sp = sps[item]
                sub.add_input(nid, f"{label}: {sp['code']} {sp['description']}", float(sp["price"]), sp["currency"],
                              {"type": "master", "sheet": "Mould & die database → Standard parts", "row": sp["code"],
                               "is_example": bool(sp.get("is_example"))}, money=True)
                try:
                    nid = rate_engine._convert(sub, nid, label, sp["currency"], cur, as_of)
                except rates.RateMissing as exc:
                    missing.append(str(exc))
            elif item in values:
                v, unit, src = values[item]
                sub.add_input(nid, label, float(v), unit, src)
            else:
                raise FixtureError(f"Formula input '{var}' of scope fixture: '{item}' is not a fixture value.")
        elif inp["source"] == "parameter":
            sub.add_input(nid, label, _num(p, inp["item"]), inp["unit"], {"type": "master", "sheet": "Parameters",
                                                                          "row": f"assembly / {inp['item']}"})
        elif inp["source"] == "rate":
            try:
                rate = rates.lookup(inp["category"], inp["item"], country, as_of)
            except rates.RateMissing as exc:
                missing.append(str(exc))
                sub.add_input(nid, label, 0, inp["unit"], {"type": "missing", "note": str(exc)}, money=bool(inp["is_money"]))
            else:
                sub.add_rate(nid, label, rate, money=bool(inp["is_money"]))
                if inp["is_money"]:
                    nid = rate_engine._convert(sub, nid, label, rate["currency"], cur, as_of)
        else:
            raise FixtureError(f"Formula input '{var}' of scope fixture has source '{inp['source']}', which it cannot use.")
        names[var] = nid
    try:
        res, _c, _o = rate_engine.evaluate_scope(sub, setup, SCOPE, names, cur, as_of, inr=False)
    except rate_engine.EngineError as exc:
        raise FixtureError(str(exc)) from None
    root = graft(t, sub.to_dict(res), prefix)
    t.nodes[root]["label"] = f"Station {lay['no']} fixture ({lay['machine_id']})"
    v = lambda k: t.value(f"{prefix}calc:{k}")  # noqa: E731
    return {"node": root, "missing": missing, "each": v("fixture_each"), "total": t.value(root), "copies": t.value(copies_node),
            "plate_kg": v("plate_kg"), "direct": v("direct_cost"), "is_example": any(x.get("is_example") for x in sub.to_dict(res)["rates_used"])
            or any(bool(sp.get("is_example")) for sp in sps.values())}


# ---------- 3D, drawing, BOM ----------

def _box(b: tuple):
    import cadquery as cq
    return cq.Solid.makeBox(max(b[3] - b[0], 0.1), max(b[4] - b[1], 0.1), max(b[5] - b[2], 0.1), cq.Vector(b[0], b[1], b[2]))


def _cyl(b: tuple):
    import cadquery as cq
    r = min(b[3] - b[0], b[4] - b[1]) / 2
    return cq.Solid.makeCylinder(r, max(b[5] - b[2], 0.1), cq.Vector((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, b[2]))


def solids(lay: dict) -> dict:
    """The fixture as solids: {"plate": s, "pads": [...], "locators": [...], "clamps": [...]}; parts as boxes for reference."""
    return {"plate": _box(lay["plate"]), "pads": [_box(x["box"]) for x in lay["pads"]],
            "locators": [_cyl(x["box"]) if not x.get("arm") else _cyl(x["box"]).fuse(_box(x["arm"])) for x in lay["locators"]],
            "clamps": [_box(c["body"]).fuse(_box(c["arm"])) for c in lay["clamps"]],
            "parts": [_box(h["box"]) for h in lay["held"]]}


def step_bytes(lay: dict, title: str) -> bytes:
    import tempfile
    from pathlib import Path

    import cadquery as cq
    s = solids(lay)
    a = cq.Assembly(name=re.sub(r"\W+", "_", title))
    a.add(s["plate"], name="base_plate", color=cq.Color(0.55, 0.6, 0.68))
    for i, x in enumerate(s["pads"], 1):
        a.add(x, name=f"rest_pad_{i}", color=cq.Color(0.9, 0.7, 0.2))
    for i, x in enumerate(s["locators"], 1):
        a.add(x, name=f"locator_{i}", color=cq.Color(0.2, 0.6, 0.3))
    for i, x in enumerate(s["clamps"], 1):
        a.add(x, name=f"clamp_{i}", color=cq.Color(0.8, 0.2, 0.2))
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "fixture.step"
        a.export(str(f), "STEP")
        return f.read_bytes()


def _png(lay: dict) -> bytes:
    from . import render3d
    s = solids(lay)
    items = []
    for shapes, rgb in (([s["plate"]], (150, 160, 175)), (s["pads"], (230, 180, 60)), (s["locators"], (60, 150, 80)),
                        (s["clamps"], (200, 60, 60)), (s["parts"], (200, 205, 215))):
        for sh in shapes:
            v, tr = render3d.mesh(sh, tol=0.8)
            items.append((v, tr, rgb))
    img = render3d.render(items, size=(560, 400), az=-50, el=30)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


_COL = {"plate": "#8f9aab", "pad": "#e0a92e", "locator": "#3c9650", "clamp": "#c83c3c", "part": "#9aa3b5"}


def _rects(lay: dict, view: str) -> list[tuple[str, tuple]]:
    """(kind, (u0, v0, u1, v1)) of every element in the top view (X-Y) or the front view (X-Z)."""
    a, b = (0, 1) if view == "top" else (0, 2)
    out = [("plate", lay["plate"])] + [("part", h["box"]) for h in lay["held"]] + [("pad", x["box"]) for x in lay["pads"]]
    out += [("locator", x["box"]) for x in lay["locators"]] + [("locator", x["arm"]) for x in lay["locators"] if x.get("arm")] + [(k, c[k2]) for c in lay["clamps"] for k, k2 in (("clamp", "body"), ("clamp", "arm"))]
    return [(k, (bx[a], bx[b], bx[a + 3], bx[b + 3])) for k, bx in out]


def drawing_pdf(d: dict, fx: dict, cur: str) -> tuple[bytes, str]:
    """A3 fixture drawing of one station: top and front view, overall sizes, the BOM and the cost."""
    from reportlab.graphics.shapes import Drawing, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .drawings import _dim, _doc, _meta_of, _scale_label, _styles
    lay = fx["layout"]
    theme, _ss, st = _styles()
    pl = lay["plate"]
    L, W, Hz = pl[3] - pl[0], pl[4] - pl[1], max(max(h["box"][5] for h in lay["held"]) + 10, max(c["arm"][5] for c in lay["clamps"]) if lay["clamps"] else 0) - pl[2]
    DW, DH = 250 * mm, 175 * mm
    gap = 18 * mm
    sc = min((DW - 2 * gap) / L, (DH - 3 * gap) / (W + Hz))
    dr = Drawing(DW, DH)
    dr.add(Rect(0, 0, DW, DH, strokeColor=theme["ink"], fillColor=None, strokeWidth=0.8))
    origin = {"front": (gap, gap), "top": (gap, gap + Hz * sc + gap)}
    for view, (ox, oy) in origin.items():
        u0, v0 = pl[0], pl[1] if view == "top" else pl[2]
        for kind, (a0, b0, a1, b1) in _rects(lay, view):
            col = colors.HexColor(_COL[kind])
            dr.add(Rect(ox + (a0 - u0) * sc, oy + (b0 - v0) * sc, (a1 - a0) * sc, (b1 - b0) * sc, strokeColor=col if kind != "part" else theme["grey"],
                        fillColor=None if kind == "part" else colors.Color(col.red, col.green, col.blue, alpha=0.25 if kind == "plate" else 0.6),
                        strokeWidth=0.5, strokeDashArray=[3, 2] if kind == "part" else None))
        dr.add(String(ox, oy - 12, f"{view.upper()} VIEW ({'X–Y' if view == 'top' else 'X–Z'}) · parts dashed", fontSize=8, fillColor=theme["grey"]))
    tx, ty = origin["top"]
    _dim(dr, tx, ty + W * sc + 6, tx + L * sc, ty + W * sc + 6, f"{L:.0f}", theme)
    _dim(dr, tx + L * sc + 8, ty, tx + L * sc + 8, ty + W * sc, f"{W:.0f}", theme)
    fx0, fy0 = origin["front"]
    _dim(dr, fx0 + L * sc + 8, fy0, fx0 + L * sc + 8, fy0 + Hz * sc, f"{Hz:.0f}", theme)
    rows = [["#", "Item", "Specification", "Code / make", "Qty"]] + [[str(r["item"]), r["name"], Paragraph(r["spec"], st["c"]),
                                                                       Paragraph(f"{r['code']} {r['make']}".strip() or "made", st["c"]), str(r["qty"])]
                                                                      for r in fx["bom"]]
    bt = Table(rows, colWidths=[7 * mm, 20 * mm, 52 * mm, 30 * mm, 10 * mm])
    bt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]),
                            ("FONTSIZE", (0, 0), (-1, -1), 7.5), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    crow = [["Parts held", ", ".join(lay["names"])], ["Station / machine", f"{lay['no']} · {lay['machine_id']}" + (" (robotic)" if lay["robotic"] else "")],
            ["Copies (parallel)", f"{fx['copies']:g}"], ["Price one set", f"{cur} {fx['each']:,.0f}"], ["Station fixtures", f"{cur} {fx['total']:,.0f}"],
            ["Weld access", lay["weld_access"]]]
    ct = Table([[Paragraph(f"<b>{a}</b>", st["c"]), Paragraph(b, st["c"])] for a, b in crow], colWidths=[30 * mm, 89 * mm])
    ct.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (0, -1), theme["alt"])]))
    right = [Image(io.BytesIO(_png(lay)), width=119 * mm, height=85 * mm), Spacer(1, 2 * mm), bt, Spacer(1, 2 * mm), ct]
    body = Table([[dr, right]], colWidths=[DW + 4 * mm, None])
    body.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    notes = ["CONCEPT fixture for quotation: base plate, rest pads at the base level (3-2-1), locators on two sides of each part, "
             "toggle clamps on the outer side; positions in the frame of the assembly 3D (Z up)."] + lay["notes"]
    buf = io.BytesIO()
    doc = _doc(buf, f"Design to Cost — Fixture drawing {d['part_code']} station {lay['no']}")
    fields = [("Assembly", f"{d['part_code']} {d['name']}"), ("Station", f"{lay['no']} · {lay['machine_id']}"),
              ("Plate", f"{L:.0f} × {W:.0f} mm"), ("Price one set", f"{cur} {fx['each']:,.0f}")]
    doc.build([drawing_style.pdf_header(st, "FIXTURE DRAWING", f"{d['part_code']} · {d['name']} · station {lay['no']}"), body,
               Spacer(1, 2 * mm), drawing_style.pdf_title_block(396 * mm, fields, "assembly", _scale_label(sc), "1 / 1",
                                                                f"{d['part_code']}-FX{lay['no']}", d.get("rev") or "", notes, *_meta_of(d))])
    return buf.getvalue(), f"{d['part_code']}_fixture_station{lay['no']}.pdf"


def drawing_dxf(d: dict, fx: dict) -> tuple[bytes, str]:
    import ezdxf

    from .drawings import _dxf_bytes, _dxf_frame
    lay = fx["layout"]
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for name, col in (("PLATE", 8), ("PADS", 2), ("LOCATORS", 3), ("CLAMPS", 1), ("PARTS", 9), ("TEXT", 5)):
        doc.layers.add(name, color=col)
    layer = {"plate": "PLATE", "pad": "PADS", "locator": "LOCATORS", "clamp": "CLAMPS", "part": "PARTS"}
    pl = lay["plate"]
    top_y = (pl[5] - pl[2]) + max(h["box"][5] for h in lay["held"]) - pl[2] + 60
    for view, dy in (("front", 0.0), ("top", top_y)):
        u0, v0 = pl[0], pl[1] if view == "top" else pl[2]
        for kind, (a0, b0, a1, b1) in _rects(lay, view):
            pts = [(a0 - u0, b0 - v0 + dy), (a1 - u0, b0 - v0 + dy), (a1 - u0, b1 - v0 + dy), (a0 - u0, b1 - v0 + dy)]
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer[kind]} | ({"linetype": "DASHED"} if kind == "part" else {}))
        msp.add_text(f"{view.upper()} VIEW", dxfattribs={"layer": "TEXT", "height": 6}).set_placement((0, dy - 14))
    _dxf_frame(doc, msp, f"Fixture station {lay['no']}", d, d.get("rev") or "",
               [("Station", f"{lay['no']} {lay['machine_id']}"), ("Plate", f"{pl[3] - pl[0]:.0f} x {pl[4] - pl[1]:.0f} mm")]
               + [(r["name"], f"{r['qty']} x {r['code'] or 'made'}") for r in fx["bom"]], "assembly")
    return _dxf_bytes(doc), f"{d['part_code']}_fixture_station{lay['no']}.dxf"


def bom_xlsx(d: dict, fixtures: list[dict], cur: str) -> tuple[bytes, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Fixture BOM"
    ws.append(["Station", "Machine", "Item", "Name", "Specification", "Code", "Make / part no.", "Qty", "Price each", "Currency",
               "EXAMPLE"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for fx in fixtures:
        for r in fx["bom"]:
            ws.append([fx["no"], fx["layout"]["machine_id"], r["item"], r["name"], r["spec"], r["code"], r["make"], r["qty"],
                       r.get("price"), r.get("currency"), "yes" if r.get("is_example") else ""])
    ws2 = wb.create_sheet("Fixture cost")
    ws2.append(["Station", "Machine", "Parts held", "Robotic", "Copies", f"Price one set ({cur})", f"Station fixtures ({cur})"])
    for c in ws2[1]:
        c.font = Font(bold=True)
    for fx in fixtures:
        ws2.append([fx["no"], fx["layout"]["machine_id"], ", ".join(fx["layout"]["names"]), "yes" if fx["layout"]["robotic"] else "",
                    fx["copies"], round(fx["each"], 2), round(fx["total"], 2)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"{d['part_code']}_fixture_bom.xlsx"


# ---------- the Fixture tab ----------

def stored(part_id: int) -> tuple[dict, dict]:
    """(part, assembly block of the latest part cost version); the fixtures come from that version so the drawings match its cost."""
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    if not d["is_assembly"]:
        raise FixtureError(f"{d['part_code']} is not an assembly.")
    vs = register.piece_versions(part_id)
    if not vs:
        raise FixtureError(f"{d['part_code']}: store a part cost version first (Part costing tab); the fixtures are designed there.")
    tr = register.piece_trace(part_id, vs[0]["version"])
    a = tr.get("assembly") or {}
    if "fixtures" not in a:
        raise FixtureError(f"{d['part_code']}: part cost version {vs[0]['version']} was stored before fixtures were designed (stage 72b); "
                           "store a new version.")
    return d, a | {"currency": tr.get("currency", "INR"), "version": vs[0]["version"]}


def station(part_id: int, no: int) -> tuple[dict, dict, str]:
    d, a = stored(part_id)
    fx = next((f for f in a["fixtures"] if f["no"] == no), None)
    if fx is None:
        raise FixtureError(f"Station {no} of {d['part_code']} has no fixture.")
    return d, fx, a["currency"]


def view(part_id: int) -> dict:
    """The Fixture tab: every station fixture with its BOM and cost (no geometry), the sum and whether a typed cost replaces it."""
    d, a = stored(part_id)
    rows = [{"no": f["no"], "machine_id": f["layout"]["machine_id"], "robotic": f["layout"]["robotic"], "parts": f["layout"]["names"],
             "instances": len(f["layout"]["held"]), "plate_mm": [round(f["layout"]["plate"][3] - f["layout"]["plate"][0]),
                                                                  round(f["layout"]["plate"][4] - f["layout"]["plate"][1])],
             "plate_kg": f["plate_kg"], "each": f["each"], "copies": f["copies"], "total": f["total"], "inr": f["inr"],
             "is_example": f["is_example"], "bom": f["bom"], "notes": f["layout"]["notes"], "weld_access": f["layout"]["weld_access"],
             "node": f["node"]} for f in a["fixtures"]]
    return {"part_code": d["part_code"], "version": a["version"], "currency": a["currency"], "fixtures": rows,
            "fixture_typed": a.get("fixture_typed", False), "fixture_cost": a.get("fixture_cost"),
            "rules_total": sum(r["total"] for r in rows)}


def output(part_id: int, no: int | None, kind: str) -> tuple[bytes, str, str]:
    """(content, file name, media type) of one fixture output: step / pdf / dxf of a station, or the BOM (xlsx) of all."""
    if kind == "zip":
        import zipfile
        d, a = stored(part_id)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            b, n = bom_xlsx(d, a["fixtures"], a["currency"])
            z.writestr(n, b)
            for fx in a["fixtures"]:
                folder = f"station_{fx['no']}_{fx['layout']['machine_id']}/"
                z.writestr(folder + f"{d['part_code']}_fixture_station{fx['no']}.step", step_bytes(fx["layout"], f"{d['part_code']}_fixture_{fx['no']}"))
                for fn in (drawing_pdf(d, fx, a["currency"]), drawing_dxf(d, fx)):
                    z.writestr(folder + fn[1], fn[0])
        return buf.getvalue(), f"{d['part_code']}_fixtures.zip", "application/zip"
    if kind == "bom":
        d, a = stored(part_id)
        b, n = bom_xlsx(d, a["fixtures"], a["currency"])
        return b, n, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    d, fx, cur = station(part_id, int(no or 0))
    if kind == "step":
        return step_bytes(fx["layout"], f"{d['part_code']}_fixture_{fx['no']}"), f"{d['part_code']}_fixture_station{fx['no']}.step", "application/step"
    if kind == "pdf":
        b, n = drawing_pdf(d, fx, cur)
        return b, n, "application/pdf"
    if kind == "dxf":
        b, n = drawing_dxf(d, fx)
        return b, n, "application/dxf"
    raise FixtureError(f"Unknown fixture output '{kind}' (step, pdf, dxf or bom).")


def for_assembly(t, d: dict, stations: list[dict], child_rows: list[dict], country: str, cur: str, as_of: str, setup: dict,
                 fx_cur: float) -> list[dict]:
    """Design and cost the fixture of every station that needs one; the costs go into the assembly trace as fx{n}: nodes."""
    from . import assembly
    procs, p = assembly.processes(), params()
    path, sub, _where = assembly._assembly_step(d)
    boxes = placed(path, sub)
    from sqlalchemy import select

    from . import projects_db as db
    with db.engine().connect() as conn:          # parts deeper in the BOM (a grandchild named in a joint) by name
        kid_ids = {n: pid for pid, n in conn.execute(select(db.parts.c.id, db.parts.c.name)
                                                     .where(db.parts.c.project_id == d["project_id"]).order_by(db.parts.c.id.desc()))}
    kid_ids |= {c["name"]: c["part_id"] for c in child_rows}
    out = []
    for st in stations:
        if not needs_fixture(st, procs, boxes):
            continue
        lay = layout(st, procs, p, boxes, kid_ids)
        c = cost(t, lay, f"st{st['no']}:parallel", country, cur, as_of, setup, p, f"fx{st['no']}:")
        out.append(c | {"no": st["no"], "inr": c["total"] * fx_cur, "layout": lay, "bom": bom(lay, country, p)})
    return out
