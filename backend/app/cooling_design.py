"""Cooling line design of an injection mould (owner's request, 28-29 Dec 2026): shown for every injection mould, used in the
cost only after "Use this cooling design".

    layout      straight drilled lines per half at the depth and gap of the Design rules (cl_*), each line at the height of the part
                above / below it, moved sideways when a pin or screw is in its way; the hot-runner gate has its own circuit; a deep core
                gets baffles from lines that pass under the part's walls; the hot spots of Simulation 2 (without a run: the thick
                areas of Simulation 1) get a baffle, a bubbler, a high-conductivity or a conformal insert
    clashes     every line and baffle against the parts of the tool design. What the design does not have is "not checked"
    circuits    flow, Reynolds number, pressure drop (Blasius), water temperature rise: pass / watch / fail with the reason
    mould       steel temperature of each half (row of holes in a half space, Holman), Dittus-Boelter for the water side, the cycle for
                which heat in = heat out. The cooling time of the simulation in use is kept and scaled with the mould temperature
    cost        optional BOM lines (cl_*), 0 until the design is used; existing rates only, a missing price stays blank and is named

An estimate for the first design. It does not replace Moldflow. The result is kept in `cooling_designs`; the design in use is the
tool input `cooling` of the part, so the tool cost, the part cost and their traces see it like every other tool input."""

from __future__ import annotations

import hashlib
import io
import json
import math

import numpy as np
from sqlalchemy import select

from . import formula, mould_db
from . import projects_db as db

TYPE = "plastic"
EX = "EXAMPLE - replace with your mould-shop practice"
NOT_MOLDFLOW = ("This is an estimate from formulas for the first mould design. It does not replace a Moldflow (or similar) cooling and "
                "warpage analysis.")
SIDES = ("cavity", "core")
OTHER_LINES = "Other cooling lines"
KINDS = {"baffle": "Baffle", "bubbler": "Bubbler", "insert": "High-conductivity insert", "conformal": "Conformal cooling insert", "none": "No local cooling"}

RULES = (
    ("cl_line_d_mm", 10.0, "mm", "Cooling design: line diameter (usual 10 to 12)"),
    ("cl_depth_mm", 22.0, "mm", "Cooling design: line centre to the part surface (usual 20 to 25)"),
    ("cl_depth_max_mm", 25.0, "mm", "Cooling design: deeper than this the line cools badly; baffles are placed on it"),
    ("cl_gap_mm", 40.0, "mm", "Cooling design: gap between line centres"),
    ("cl_steel_min_mm", 5.0, "mm", "Cooling design: least steel between a line and any hole, pin or the part"),
    ("cl_fitting_gap_mm", 25.0, "mm", "Cooling design: least distance between two lines, so that two nipples and a spanner fit at the plate edge"),
    ("cl_dt_ok_c", 3.0, "°C", "Cooling design: water temperature rise of a circuit, pass up to this"),
    ("cl_dt_fail_c", 5.0, "°C", "Cooling design: water temperature rise of a circuit, fail above this"),
    ("cl_re_fail", 4000.0, "-", "Cooling design: Reynolds number below this is not turbulent: the circuit fails (pass from reynolds_min)"),
    ("cl_dp_watch_pct", 80.0, "%", "Cooling design: pressure drop above this share of tcu_pressure_bar is 'watch'"),
    ("cl_halves_ok_c", 5.0, "°C", "Cooling design: temperature difference between the halves, low warpage risk up to this"),
    ("cl_halves_bad_c", 10.0, "°C", "Cooling design: temperature difference between the halves, high warpage risk above this"),
    ("cl_steel_k_w_mk", 29.0, "W/m·K", "Cooling design: heat conductivity of the mould steel (P20 about 29)"),
    ("cl_insert_k_w_mk", 208.0, "W/m·K", "Cooling design: heat conductivity of the high-conductivity insert (copper alloy)"),
    ("cl_water_k_w_mk", 0.63, "W/m·K", "Cooling design: heat conductivity of the water"),
    ("cl_water_pr", 4.6, "-", "Cooling design: Prandtl number of the water at about 40 °C"),
    ("cl_core_heat_pct", 50.0, "%", "Cooling design: share of the heat that goes into the core side"),
    ("cl_baffle_d_mm", 12.0, "mm", "Cooling design: diameter of a baffle / bubbler hole"),
    ("cl_baffle_tip_mm", 15.0, "mm", "Cooling design: end of a baffle / bubbler hole to the part surface"),
    ("cl_baffle_pitch_mm", 80.0, "mm", "Cooling design: distance between baffles along a line under a deep core"),
    ("cl_baffle_len_factor", 3.0, "×", "Cooling design: a baffle counts as this many times its height of line in the pressure drop"),
    ("cl_insert_d_mm", 40.0, "mm", "Cooling design: diameter of a high-conductivity / conformal insert"),
    ("cl_insert_h_mm", 60.0, "mm", "Cooling design: height of a high-conductivity / conformal insert"),
    ("cl_conformal_depth_mm", 10.0, "mm", "Cooling design: depth of a conformal channel under the surface"),
    ("cl_spot_min_cm2", 0.5, "cm²", "Cooling design: smaller hot spots get no local cooling"),
    ("cl_side_wall_mm", 80.0, "mm", "Cooling design: a part higher than this needs own cooling lines round its side walls in the cavity (not laid out here)"),
    ("cl_range_x", 3.0, "×", "Cooling design: a cooling time above this many times the simulated one is outside the range of the formulas"),
    ("cl_cycle_gap_pct", 10.0, "%", "Cooling design: a message when the costing cycle and Simulation 2 differ by more than this"),
)

_B = {"category": "bought_out", "material_code": "", "weight_rule": "0", "operations": "", "process_code": "", "hours_rule": "0",
      "amount_rule": "0", "unit_cost_rule": "0", "make": "", "std_part": "", "price_each_inr": 0}
_D = {"category": "process", "process_code": "Deep-hole drilling"}
BOM = (
    {"element": "Extra cooling lines (cooling design)", "quantity_rule": "cl_extra_lines", "hours_rule": "1.5", **_D},
    {"element": "Cooling cross channels (cooling design)", "quantity_rule": "cl_crosses", "hours_rule": "1", **_D},
    {"element": "Baffle / bubbler drilling (cooling design)", "quantity_rule": "cl_baffles", "hours_rule": "1", **_D},
    {"element": "Baffle / bubbler (cooling design)", "quantity_rule": "cl_baffles", "unit_cost_rule": "1500"},
    {"element": "Extra connectors & plugs (cooling design)", "quantity_rule": "cl_extra_fittings", "unit_cost_rule": "250"},
    {"element": "High-conductivity insert (cooling design)", "quantity_rule": "cl_inserts", "category": "made", "material_code": "BeCu",
     "weight_rule": "cl_insert_cm3 * density / 1000"},
    {"element": "High-conductivity insert machining (cooling design)", "quantity_rule": "min(cl_inserts, cl_inserts * cl_insert_inr)",
     "unit_cost_rule": "cl_insert_inr"},
    {"element": "Cooling hose (cooling design)", "quantity_rule": "min(cl_hoses, cl_hoses * cl_hose_inr)", "unit_cost_rule": "cl_hose_inr"},
    {"element": "Conformal cooling insert (cooling design)", "quantity_rule": "min(cl_conformal, cl_conformal * cl_conformal_inr)",
     "unit_cost_rule": "cl_conformal_inr"},
    {"element": "Leak test and circuit check (cooling design)", "quantity_rule": "min(1, cl_leak_inr)", "unit_cost_rule": "cl_leak_inr"},
)
VARS = {      # name: (label, unit, sample)
    "cl_extra_lines": ("Cooling design: lines more than the mould has today", "pcs", 4), "cl_crosses": ("Cooling design: cross channels", "pcs", 4),
    "cl_baffles": ("Cooling design: baffles and bubblers", "pcs", 4), "cl_extra_fittings": ("Cooling design: connectors and plugs more than today", "pcs", 8),
    "cl_inserts": ("Cooling design: high-conductivity inserts", "pcs", 1), "cl_insert_cm3": ("Cooling design: volume of a high-conductivity insert", "cm³", 75),
    "cl_insert_inr": ("Cooling design: your price to machine and fit one insert", "INR", 1), "cl_hoses": ("Cooling design: hoses", "pcs", 8),
    "cl_hose_inr": ("Cooling design: your price of one hose", "INR", 1), "cl_conformal": ("Cooling design: conformal inserts", "pcs", 1),
    "cl_conformal_inr": ("Cooling design: your price of one conformal insert", "INR", 1), "cl_leak_inr": ("Cooling design: your price of the leak test", "INR", 1),
}
PRICES = ("hose_inr", "insert_inr", "conformal_inr", "leak_inr")
PRICE_NAMES = {"hose_inr": "Cooling hose, ₹ each", "insert_inr": "Machine and fit one high-conductivity insert, ₹",
               "conformal_inr": "Conformal cooling insert, ₹ each", "leak_inr": "Leak test of the mould, ₹"}


class CoolingError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules and BOM rows that are missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    n = 0
    for name, value, unit, desc in RULES:
        if (TYPE, name) not in have:
            d["design_rules"].append({"part_type": TYPE, "parameter": name, "value": value, "text": "", "unit": unit, "description": desc, "is_example": True})
            n += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for row in BOM:
        if (TYPE, row["element"]) not in have:
            d["bom_elements"].append(_B | {"part_type": TYPE, "is_example": True, "notes": EX + ". 0 until 'Use this cooling design' is pressed."} | row)
            n += 1
    if n:
        mould_db.write(d)
    return {"added": n}


def rules() -> dict:
    r = mould_db.design_rules(TYPE)
    want = [k for k, *_ in RULES] + ["reynolds_min", "tcu_pressure_bar", "coolant_cp_kj_kgk", "coolant_density_kg_l", "coolant_visc_mm2_s",
                                     "fittings_loss_pct", "dew_point_c", "water_heat_share", "cooling_cross_extra_mm", "cooling_d_mm"]
    missing = [k for k in want if k not in r or r[k].get("value") in (None, "")]
    if missing:
        raise CoolingError(f"Mould & die database → Design rules (plastic) has no {', '.join(missing)}.")
    return {k: float(r[k]["value"]) for k in want}


# ---------- the inputs ----------

def _n(v, what, lo, hi, whole=False):
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise CoolingError(f"{what}: type a number.") from None
    if not math.isfinite(x) or not lo <= x <= hi or (whole and x != int(x)):
        raise CoolingError(f"{what}: must be {'a whole number ' if whole else ''}from {lo:g} to {hi:g}.")
    return int(x) if whole else x


SIDE_FIELDS = {"d_mm": ("line diameter", 4, 30, False), "depth_mm": ("line centre to part surface", 8, 150, False), "gap_mm": ("gap between lines", 12, 300, False),
               "circuits": ("number of circuits", 1, 40, True), "water_in_c": ("water inlet temperature", 1, 140, False),
               "flow_l_min": ("flow per circuit", 0.05, 200, False)}


def clean(v: dict | None) -> dict:
    """The typed inputs, checked. A blank stays the starting value of the rules."""
    v = v or {}
    if not isinstance(v, dict):
        raise CoolingError("Cooling inputs are not readable.")
    out = {}
    for side in SIDES:
        s, o = v.get(side) or {}, {}
        for k, (label, lo, hi, whole) in SIDE_FIELDS.items():
            x = _n(s.get(k), f"{side.capitalize()} side, {label}", lo, hi, whole)
            if x is not None:
                o[k] = x
        if s.get("direction") not in (None, "", "auto"):
            if s["direction"] not in ("length", "width"):
                raise CoolingError(f"{side.capitalize()} side: the lines run along the length or along the width.")
            o["direction"] = s["direction"]
        if s.get("lines_at"):
            at = s["lines_at"] if isinstance(s["lines_at"], list) else [x for x in str(s["lines_at"]).replace(";", ",").split(",") if x.strip()]
            o["lines_at"] = sorted({_n(x, f"{side.capitalize()} side, line positions", -3000, 3000) for x in at})
            if len(o["lines_at"]) > 60:
                raise CoolingError(f"{side.capitalize()} side: at most 60 line positions.")
        if s.get("deep_baffles") is not None:
            o["deep_baffles"] = bool(s["deep_baffles"])
        if o:
            out[side] = o
    pins = v.get("fixed_pins") or []
    if isinstance(pins, str):
        pins = [[x for x in p.replace(",", " ").split()] for p in pins.split(";") if p.strip()]
    rows = []
    for p in pins:
        if len(p) not in (2, 3):
            raise CoolingError("Ejector pins in the fixed half: type x y diameter for each pin, with ; between pins.")
        rows.append([_n(p[0], "Fixed-half pin x", -3000, 3000), _n(p[1], "Fixed-half pin y", -3000, 3000),
                     _n(p[2] if len(p) == 3 else 8, "Fixed-half pin diameter", 1, 60)])
    if len(rows) > 200:
        raise CoolingError("At most 200 ejector pins in the fixed half.")
    if rows:
        out["fixed_pins"] = rows
    loc = {}
    for k, kind in (v.get("local") or {}).items():
        if kind in (None, "", "auto"):
            continue
        if kind not in KINDS:
            raise CoolingError(f"Local cooling must be one of {', '.join(KINDS)}.")
        loc[str(k)[:40]] = kind
    if loc:
        out["local"] = loc
    prices = {k: _n(v.get(k), PRICE_NAMES[k], 0, 1e8) for k in PRICES}
    return out | {k: x for k, x in prices.items() if x}


# ---------- one circuit, one half ----------

def circuit(flow, length_mm, d_mm, heat_kw, R) -> dict:
    """Water side of one circuit. flow L/min, length mm (baffles included as equivalent length), heat kW."""
    v = flow / 60000 / (math.pi * (d_mm / 1000) ** 2 / 4)
    re = v * d_mm / 1000 / (R["coolant_visc_mm2_s"] * 1e-6)
    f = 64 / max(re, 1e-9) if re < 2300 else 0.316 * re ** -0.25
    rho = R["coolant_density_kg_l"] * 1000
    dp = f * length_mm / d_mm * rho * v * v / 2 / 1e5 * (1 + R["fittings_loss_pct"] / 100)
    dt = heat_kw / (R["coolant_cp_kj_kgk"] * R["coolant_density_kg_l"] * flow / 60)
    nu = 0.023 * re ** 0.8 * R["cl_water_pr"] ** 0.4 if re >= R["cl_re_fail"] else 4.36
    h = nu * R["cl_water_k_w_mk"] / (d_mm / 1000)
    state, why = "pass", []

    def put(s, text):
        nonlocal state
        state = "fail" if "fail" in (s, state) else "watch" if "watch" in (s, state) else "pass"
        why.append(text)
    if re < R["cl_re_fail"]:
        put("fail", f"Reynolds {re:,.0f} is below {R['cl_re_fail']:,.0f}: the water is not turbulent and takes little heat. Give more flow.")
    elif re < R["reynolds_min"]:
        put("watch", f"Reynolds {re:,.0f} is below {R['reynolds_min']:,.0f}: more flow is better.")
    if dt > R["cl_dt_fail_c"]:
        put("fail", f"The water gets {dt:.1f} °C warmer (limit {R['cl_dt_fail_c']:g} °C): more flow or more circuits.")
    elif dt > R["cl_dt_ok_c"] + 1e-6:
        put("watch", f"The water gets {dt:.1f} °C warmer (rule {R['cl_dt_ok_c']:g} °C).")
    p = R["tcu_pressure_bar"]
    if dp > p:
        put("fail", f"Pressure drop {dp:.2f} bar is above the pump ({p:g} bar): split the circuit or use a larger line.")
    elif dp > p * R["cl_dp_watch_pct"] / 100:
        put("watch", f"Pressure drop {dp:.2f} bar is close to the pump ({p:g} bar).")
    return {"flow_l_min": flow, "velocity_m_s": v, "reynolds": re, "friction": f, "pressure_bar": dp, "dt_c": dt, "h_w_m2k": h,
            "heat_kw": heat_kw, "status": state, "why": why}


def flow_needed(d_mm, heat_kw, R) -> float:
    """L/min for turbulent water and for the allowed temperature rise, rounded up to 0.5."""
    turb = R["reynolds_min"] * R["coolant_visc_mm2_s"] * math.pi * d_mm / 4 * 6e-5
    heat = heat_kw / (R["coolant_cp_kj_kgk"] * R["coolant_density_kg_l"] * R["cl_dt_ok_c"]) * 60
    return math.ceil(max(turb, heat) * 2 - 1e-9) / 2


def resistance(d_mm, depth_mm, gap_mm, h, k) -> float:
    """m²K/W from the part surface to the water for a row of lines: steel (row of holes in a half space) + water film."""
    d, z, w = d_mm / 1000, max(depth_mm, d_mm / 2 + 1) / 1000, gap_mm / 1000
    x = 2 * math.pi * z / w
    ln = math.log(2 * w / (math.pi * d)) + (x - math.log(2) + math.log1p(-math.exp(-2 * x)))        # ln(2w/πd · sinh x), no overflow
    return w * max(ln, 0.05) / (2 * math.pi * k) + w / (h * math.pi * d)


def with_baffles(r_row, height_mm, tip_mm, d_mm, cell_mm2, h, k) -> float:
    """The row of lines with baffles standing on it, side by side (vertical cylinder in a half space, Incropera)."""
    H, D, A = max(height_mm, d_mm) / 1000, d_mm / 1000, cell_mm2 / 1e6
    r = math.log(max(4 * H / D, 1.5)) / (2 * math.pi * H * k) + tip_mm / 1000 / (k * A) + 1 / (h * math.pi * D * H)
    return 1 / (1 / r_row + 1 / (r * A))


def log_term(tm, te, tw, k) -> float | None:
    return None if tw >= te - 0.5 else math.log(k * (tm - tw) / (te - tw))


def cycle_of(case: dict, base: dict, R: dict) -> dict:
    """The cycle at which the heat of a shot leaves through both halves, and the steel temperatures then."""
    def temps(c):
        t = {}
        for s in SIDES:
            x = case[s]
            q = base["heat_kj"] * 1000 * R["water_heat_share"] * base["share"][s] / (base["area_m2"] * c)
            t[s] = x["water_in_c"] + x["dt_c"] / 2 + q * x["r"]
        return t

    def left(c):
        t = temps(c)
        lt = log_term(base["melt_c"], base["eject_c"], (t["cavity"] + t["core"]) / 2, base["k"])
        return 1e9 if lt is None else base["other_s"] + base["cooling_s"] * lt / base["log0"] - c
    lo, hi = max(base["other_s"], 0.5), 20000.0
    for _ in range(90):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if left(mid) > 0 else (lo, mid)
    t = temps(hi)
    return {"cycle_s": hi, "cooling_s": hi - base["other_s"], "cavity_c": t["cavity"], "core_c": t["core"], "mould_c": (t["cavity"] + t["core"]) / 2,
            "halves_dt_c": abs(t["cavity"] - t["core"]), "heat_kw": base["heat_kj"] / hi * R["water_heat_share"]}


# ---------- the layout ----------

SKIP = ("cooling ", "o-ring", "top clamp", "a plate", "b plate", "support plate", "spacer", "ejector retainer", "ejector plate", "bottom clamp",
        "cavity insert", "core insert", "manifold plate", "locating ring", "moulded part")
GROUPS = (("Ejector pins", ("ejector pin", "return pin")), ("Hot runner / sprue", ("hot runner", "sprue")), ("Slides", ("slide", "heel block", "angle pin")),
          ("Lifters", ("lifter",)), ("Guide pillars and bushes", ("guide",)), ("Screws", ("socket head", "screw")), ("Inserts and core pins", ("insert", "core pin")))


def _group(name: str) -> str:
    low = name.lower()
    return next((g for g, keys in GROUPS if any(low.startswith(k) or (g.startswith("Inserts") and k in low) for k in keys)), "Other parts of the mould")


class _Obstacles:
    def __init__(self, comps, fixed_pins):
        import cadquery as cq
        self.cq, self.rows, self.groups = cq, [], {}
        for c in comps:
            if c.kind == "ref" or c.name.lower().startswith(SKIP):
                continue
            b = c.shape.BoundingBox()
            g = _group(c.name)
            for loc in c.locs:
                self.groups[g] = self.groups.get(g, 0) + 1
                box = (b.xmin + loc[0], b.xmax + loc[0], b.ymin + loc[1], b.ymax + loc[1], b.zmin + loc[2], b.zmax + loc[2])
                self.rows.append({"name": c.name, "group": g, "box": box, "shape": c.shape, "loc": tuple(loc[:3]), "moved": None})
        for x, y, z0, z1, d in fixed_pins:
            g = "Ejector pins in the fixed half"
            self.groups[g] = self.groups.get(g, 0) + 1
            self.rows.append({"name": f"Fixed-half ejector pin Ø{d:g}", "group": g, "box": (x - d / 2, x + d / 2, y - d / 2, y + d / 2, z0, z1),
                              "shape": cq.Solid.makeCylinder(d / 2, z1 - z0), "loc": (x, y, z0), "moved": None})

    def near(self, a, b, reach) -> list:
        """[(row, distance axis to part)] of the parts nearer than reach to the axis a-b (axis-parallel)."""
        out, edge = [], None
        for o in self.rows:
            q = o["box"]
            gaps = [max(q[2 * i] - max(a[i], b[i]), min(a[i], b[i]) - q[2 * i + 1], 0.0) for i in range(3)]
            if math.hypot(*gaps) >= reach:
                continue
            if edge is None:
                edge = self.cq.Edge.makeLine(self.cq.Vector(*a), self.cq.Vector(*b))
            if o["moved"] is None:
                o["moved"] = o["shape"].translate(self.cq.Vector(*o["loc"]))
            dist = o["moved"].distance(edge)
            if dist < reach - 1e-6:
                out.append((o, dist))
        return out


def _surface(ref, step=5.0) -> np.ndarray:
    """Points on the part's surface (one cavity), at most `step` apart."""
    v, t = ref.shape.copy().tessellate(0.3, 0.4)
    p = np.array([[a.x, a.y, a.z] for a in v])
    tri = p[np.array(t)]
    out = [tri.reshape(-1, 3)]
    e = np.stack([np.linalg.norm(tri[:, 1] - tri[:, 0], axis=1), np.linalg.norm(tri[:, 2] - tri[:, 0], axis=1), np.linalg.norm(tri[:, 2] - tri[:, 1], axis=1)])
    n = np.minimum(np.ceil(e.max(0) / step).astype(int), 200)
    for k in np.unique(n):
        s = tri[n == k]
        i, j = np.meshgrid(np.arange(k + 1), np.arange(k + 1), indexing="ij")
        m = i + j <= k
        u, w = i[m] / k, j[m] / k
        out.append((s[:, None, 0] * (1 - u - w)[None, :, None] + s[:, None, 1] * u[None, :, None] + s[:, None, 2] * w[None, :, None]).reshape(-1, 3))
    q = np.concatenate(out)
    return np.unique(np.round(q, 1), axis=0)


def _spots(sim2: dict | None, sim1: dict, ops, R) -> tuple[list, str]:
    """The hot / thick areas in part coordinates: [{id, at, area_cm2, thk_mm, from}] largest first, and where they come from."""
    from scipy import sparse
    from scipy.sparse import csgraph
    from scipy.spatial import cKDTree
    f = sim1.get("_faces") or {}
    tri = np.asarray(f.get("tri", np.zeros((0, 3, 3))), float)
    th = np.asarray(f.get("thickness", np.zeros(len(tri))), float)
    cen = tri.mean(1) if len(tri) else np.zeros((0, 3))
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2 if len(tri) else np.zeros(0)
    rows = []
    for key, label in (("hot_spot", "hot spot"), ("porosity", "sink / void area")):
        for c in ((sim2 or {}).get("clusters") or {}).get(key) or []:
            rows.append({"at": [float(x) for x in c["centre_mm"]], "area_cm2": float(c["area_cm2"]), "from": f"Simulation 2, {label}"})
    source = "Simulation 2 (flow simulation of this revision)"
    if sim2 is None:
        source = "Simulation 1 (thick areas); Simulation 2 was not run yet for this revision"
        idx = np.nonzero(np.asarray(f.get("thick", np.zeros(len(tri), bool)), bool))[0]
        if len(idx):
            pairs = cKDTree(cen[idx]).query_pairs(15.0, output_type="ndarray")
            g = sparse.coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(idx), len(idx)))
            n, lab = csgraph.connected_components(g, directed=False)
            for k in range(n):
                m = idx[lab == k]
                rows.append({"at": [float(x) for x in np.average(cen[m], axis=0, weights=np.maximum(area[m], 1e-9))],
                             "area_cm2": float(area[m].sum() / 100), "from": "Simulation 1, thick area"})
    rows = sorted((r for r in rows if r["area_cm2"] >= R["cl_spot_min_cm2"]), key=lambda r: -r["area_cm2"])
    out = []
    for r in rows:
        if any(math.dist(r["at"], o["at"]) < 15 for o in out):
            continue
        near = np.linalg.norm(cen - np.array(r["at"]), axis=1) < max(8.0, math.sqrt(r["area_cm2"] * 100 / math.pi)) if len(cen) else np.zeros(0, bool)
        r["thk_mm"] = float(np.quantile(th[near], 0.9)) if near.any() else None
        r["shape"] = _shape(tri, area, th, np.nonzero(near)[0], r["thk_mm"])
        r["at"] = [round(x, 1) for x in r["at"]]
        r["id"] = "_".join(f"{x:.0f}" for x in r["at"])
        out.append(r)
    return out[:12], source


def _shape(tri, area, th, near, thk) -> dict | None:
    """Round post or flat wall? Measured as in Simulation 1 (but by the smaller width: a tall post is round too) and decided by its rules in Master data (thick_is_rod, cool_shape_factor,
    cool_log_factor): a post cools from all round, a wall from two faces only."""
    from . import simulation
    if not thk:
        return None
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal = normal / np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    env = {"thick_width_ratio": simulation.thick_width_ratio(tri, normal, near, th[near], area[near], thk, width=np.minimum)}
    rows = {x["name"]: x for x in mould_db.tables()["simulation_rules"] if x["part_type"] == TYPE}
    for name in ("thick_is_rod", "cool_shape_factor", "cool_log_factor"):
        env[name] = float(formula.evaluate(rows[name]["formula"], env)) if name in rows else {"thick_is_rod": 0.0, "cool_shape_factor": math.pi ** 2}.get(name, 4 / math.pi)
    return {"round": env["thick_is_rod"] > 0, "factor": env["cool_shape_factor"], "log": env["cool_log_factor"]}


def _even(width, gap) -> int:
    """An even number of lines (they go in pairs: in and back) whose gap is nearest to the wanted one."""
    if width < gap * 0.75:
        return 0
    return min((n for n in range(2, 80, 2)), key=lambda n: abs(width / n - gap))


class _Half:
    """The lines of one half in mould coordinates. u = along the lines, w = across (0 = x, 1 = y)."""

    def __init__(self, side, inp, ctx, R):
        self.side, self.inp, self.c, self.R = side, inp, ctx, R
        self.up = 1 if side == "cavity" else -1
        self.d = inp.get("d_mm") or R["cl_line_d_mm"]
        self.gap = inp.get("gap_mm") or R["cl_gap_mm"]
        self.depth = inp.get("depth_mm") or R["cl_depth_mm"]
        lx, ly = ctx["part_l"], ctx["part_w"]
        long_x = lx >= ly
        self.u = 0 if long_x == (inp.get("direction", "length") == "length") else 1
        self.w = 1 - self.u
        self.clear = self.d / 2 + R["cl_steel_min_mm"]
        P = ctx["points"]
        self.pw, self.pz, self.pu = P[:, self.w], P[:, 2], P[:, self.u]
        self.lines, self.clashes, self.moved, self.dropped = [], [], 0, []

    def height(self, v) -> tuple[float, float]:
        """(z of a line at v relative to the cavity centre, its depth under the surface)."""
        near = np.abs(self.pw - v) <= max(self.gap / 2, 6)
        if not near.any():
            near = np.abs(self.pw - v) <= np.abs(self.pw - v).min() + 6
        cell = np.floor(self.pu[near] / 6).astype(int) * 10000 + np.floor(self.pw[near] / 6).astype(int)
        z = self.pz[near] * self.up
        _, k = np.unique(cell, return_inverse=True)
        tops = np.full(k.max() + 1, -1e9)
        np.maximum.at(tops, k, z)
        face = float(np.median(tops))                              # the face the line cools (half of the squares over it), along `up`
        zz = face + self.depth
        reach = np.abs(self.pw - v) < self.clear
        if reach.any():                                            # a straight line passes every wall and rib with enough steel
            dw = self.pw[reach] - v
            zz = max(zz, float((self.pz[reach] * self.up + np.sqrt(np.maximum(self.clear ** 2 - dw ** 2, 0))).max()))
        z = zz * self.up
        for f in self.c["insert_faces"][self.side]:                # not along the joint between insert and plate
            if abs(z - f) < self.clear:
                nearer, further = f - self.up * self.clear, f + self.up * self.clear
                z = nearer if (nearer * self.up >= zz - 4 and abs(nearer * self.up - face) >= self.clear and
                               not (reach.any() and nearer * self.up < zz - 1e-6 and zz > face + self.depth + 1e-6)) else further
        return z, abs(z * self.up - face)

    def axis(self, v, z, cell):
        a, b = [0.0, 0.0, z], [0.0, 0.0, z]
        a[self.u], b[self.u] = -self.c["base"][self.u] / 2, self.far
        a[self.w] = b[self.w] = v + cell[self.w]
        return tuple(a), tuple(b)

    def crowded(self, v, z, but=None) -> list:
        """Lines of this half too near to a line at (v, z): the nipples at the plate edge would touch."""
        return [x for x in self.lines if x is not but and math.hypot(x["v"] - v, x["z"] - z) < self.R["cl_fitting_gap_mm"] - 1e-6]

    def free(self, v, cell, z_min=None, but=None, reach=0.5) -> tuple:
        """The nearest place for the line without a clash: (v, z, depth, free?). z_min = at least as deep as this height."""
        first = None
        for s in [0] + [k * m for k in range(2, int(self.gap * reach) + 1, 2) for m in (1, -1)]:
            z, dep = self.height(v + s)
            if z_min is not None and z * self.up < z_min * self.up:
                z, dep = z_min, dep + (z_min - z) * self.up
            if not self.crowded(v + s + cell[self.w], z, but) and not self.c["obstacles"].near(*self.axis(v + s, z, cell), self.clear):
                return v + s, z, dep, True
            first = first or (v, z, dep, False)
        return first

    def place(self):
        rows = sorted({round(c[self.w], 2) for c in self.c["cells"]})
        ends = max(c[self.u] for c in self.c["cells"]) + (self.c["part_l"], self.c["part_w"])[self.u] / 2
        self.far = min(ends + self.R["cl_steel_min_mm"] + self.d, self.c["base"][self.u] / 2 - self.d)
        half = (self.c["part_l"], self.c["part_w"])[self.w] / 2
        for r in rows:
            cell = [0.0, 0.0]
            cell[self.w] = r
            typed = self.inp.get("lines_at")
            if typed:
                for x in typed:
                    v = self.c["typed_v"](x, self.w)
                    self.add(v, *self.height(v), cell, "main")
                continue
            gates = sorted({round(g[self.w], 1) for g in self.c["gates"]}) if self.side == "cavity" else []
            edges, lo = [], -half
            for g in gates:
                off = self.c["gate_r"] + self.clear + 1
                at = [self.free(v0, cell, reach=2)[:3] for v0 in (g - off, g + off)]      # a manifold is wide: look further out
                for p in at:
                    self.add(*p, cell, f"gate {g:g}")
                edges.append((lo, min(at)[0] - self.gap / 2))
                lo = max(at)[0] + self.gap / 2
            edges.append((lo, half))
            for a, b in edges:
                for v0, v in self.spread(a, b, cell):
                    self.moved += abs(v - v0) > 0.5
                    self.add(v, *self.height(v), cell, "main")
        if not self.lines:                                         # a part narrower than the gap: the lines pass beside or over it
            for _, v in self.spread(-self.gap, self.gap, cell):
                self.add(v, *self.height(v), cell, "main")
        self.join()
        main = sorted((x["v"] for x in self.lines))
        gaps = [b - a for a, b in zip(main, main[1:]) if b - a < self.gap * 3]
        self.mean_gap = 2 * half * len(rows) / max(len(self.lines), 1) if self.lines else self.gap
        self.min_gap, self.max_gap = (min(gaps), max(gaps)) if gaps else (0.0, 0.0)

    def spread(self, a, b, cell) -> list:
        """[(wanted, placed)] of the lines between a and b, all found together: each on a free place, with room for the fittings
        between them, together as near to the even spacing as possible. No such set: two lines less (at last one line, drilled through). None at all: the even places,
        and the clash is reported."""
        n = want = _even(b - a, self.gap)
        near = self.R["cl_fitting_gap_mm"]
        ok = []
        for v in np.arange(math.ceil(a), math.floor(b) + 1, 2.0):
            z, _ = self.height(v)
            if not self.crowded(v + cell[self.w], z) and not self.c["obstacles"].near(*self.axis(v, z, cell), self.clear):
                ok.append(float(v))
        while n >= 1 and ok:
            goal = [a + (b - a) * (i + 0.5) / n for i in range(n)]
            best = [(abs(v - goal[0]), [v]) for v in ok]           # the cheapest set that ends at each free place
            for g in goal[1:]:
                step, k, top = [], 0, None
                for v in ok:
                    while k < len(ok) and ok[k] <= v - near:
                        if best[k] and (top is None or best[k][0] < top[0]):
                            top = best[k]
                        k += 1
                    step.append((top[0] + abs(v - g), top[1] + [v]) if top else None)
                best = step
            done = [x for x in best if x]
            if done:
                self.dropped += [0.0] * (want - n)
                return list(zip(goal, min(done)[1]))
            n = n - 2 if n > 2 else n - 1                          # one line alone is drilled through
        return [(v, v) for v in (a + (b - a) * (i + 0.5) / want for i in range(want))]

    def pairs(self) -> list:
        """The lines joined at their far end, as _circuits joins them: neighbours of the same use, in and back."""
        out = []
        for role in dict.fromkeys(x["role"] for x in self.lines):
            row = sorted((x for x in self.lines if x["role"] == role), key=lambda x: x["v"])
            out += [row[i:i + 2] for i in range(0, len(row), 2)]
        return out

    def join(self):
        """Two joined lines get the same height (one straight cross drill meets both) and a cross channel clear of the mould parts;
        a line without a partner is drilled through, so its outlet is at the plate edge. Then every line and channel is checked."""
        O, crosses = self.c["obstacles"], []
        edge = self.c["base"][self.u] / 2
        for p in self.pairs():
            if len(p) == 1:
                p[0]["b"][self.u] = edge
                continue
            hi, lo = sorted(p, key=lambda x: x["z"] * self.up)
            if abs(hi["z"] - lo["z"]) > 0.1:
                v, z, dep, _ = ((hi["v"] - hi["cell"][self.w], lo["z"], hi["depth_mm"] + abs(lo["z"] - hi["z"]), True) if self.inp.get("lines_at")
                                else self.free(hi["v"] - hi["cell"][self.w], hi["cell"], lo["z"], hi))
                self.set(hi, v, z, dep)
                if abs(z - lo["z"]) > 0.1:                         # it had to go deeper still where it is free
                    self.set(lo, lo["v"] - lo["cell"][self.w], z, lo["depth_mm"] + abs(z - lo["z"]))
            if hi["z"] != lo["z"]:                                 # a rest of up to 0.1 mm: the deeper height for both, exactly
                hi, lo = sorted(p, key=lambda x: x["z"] * self.up)
                self.set(hi, hi["v"] - hi["cell"][self.w], lo["z"], hi["depth_mm"] + abs(lo["z"] - hi["z"]))

            def cross(u):
                a = [0.0, 0.0, lo["z"]]
                b = a[:]
                a[self.u] = b[self.u] = u - self.d / 2
                a[self.w], b[self.w] = p[0]["v"], p[1]["v"]
                return O.near(tuple(a), tuple(b), self.clear)
            tries = [self.far + k for k in range(0, 61, 4) if self.far + k <= edge - self.d] or [self.far]
            at = next((u for u in tries if not cross(u)), self.far)
            for x in p:
                x["b"][self.u] = at
            crosses += [(p, o, dist) for o, dist in cross(at)]
        for i, ln in enumerate(self.lines, 1):
            ln["no"] = f"{'A' if self.side == 'cavity' else 'B'}{i}"
            ln["len_mm"] = ln["b"][self.u] - ln["a"][self.u]
        for ln in self.lines:
            for o, dist in O.near(tuple(ln["a"]), tuple(ln["b"]), self.clear):
                self.clash(ln, o["name"], o["group"], dist - self.d / 2, o["loc"])
            for x in self.crowded(ln["v"], ln["z"], ln):
                if x["no"] > ln["no"]:
                    self.clash(ln, f"line {x['no']}", OTHER_LINES, math.hypot(x["v"] - ln["v"], x["z"] - ln["z"]) - self.d, x["a"])
        for p, o, dist in crosses:
            self.clash({"no": f"{p[0]['no']} to {p[1]['no']}, cross channel"}, o["name"], o["group"], dist - self.d / 2, o["loc"])

    def clash(self, ln, part, group, steel, at):
        self.clashes.append({"line": ln, "part": part, "group": group, "steel_mm": round(steel, 1), "at": at})

    def set(self, ln, v, z, dep):
        a, b = self.axis(v, z, ln["cell"])
        ln.update(v=v + ln["cell"][self.w], z=z, depth_mm=dep, a=list(a), b=list(b))

    def add(self, v, z, dep, cell, role):
        ln = {"role": role, "baffles": [], "cell": cell}
        self.set(ln, v, z, dep)
        self.lines.append(ln)

    def baffle(self, ln, u, kind, spot=None) -> bool:
        """A baffle / bubbler from the line ln up to the part at position u, moved along the line when a pin is in its way."""
        r, tip = self.R["cl_baffle_d_mm"] / 2, self.R["cl_baffle_tip_mm"]
        for s in [0] + [k * m for k in range(3, 22, 3) for m in (1, -1)]:
            p = [0.0, 0.0]
            p[self.u], p[self.w] = u + s, ln["v"]
            near = np.hypot(self.c["all"][:, 0] - p[0], self.c["all"][:, 1] - p[1]) < r + self.R["cl_steel_min_mm"]
            if not near.any():
                continue
            z = self.c["all"][near, 2] * self.up
            top = (float(z.max()) + tip) * self.up                 # stops `tip` before the nearest steel face of the part
            h = (ln["z"] - top) * self.up
            if h < self.d / 2 + 4 or not ln["a"][self.u] + 20 < p[self.u] < ln["b"][self.u] - 5:
                continue
            if any(math.dist(p, (q["x"], q["y"])) < 2 * r + self.R["cl_steel_min_mm"] for x in self.lines for q in x["baffles"]):
                continue
            if self.c["obstacles"].near((p[0], p[1], ln["z"]), (p[0], p[1], top), r + self.R["cl_steel_min_mm"]):
                continue
            ln["baffles"].append({"x": p[0], "y": p[1], "z0": ln["z"], "z1": top, "h_mm": h, "kind": kind, "spot": spot})
            return True
        return False


def _circuits(half: _Half, wanted, flow_typed, heat_half, R) -> list:
    """The lines in circuits: pairs (in and back); as few circuits as pass every limit, or the number you typed."""
    groups = {}
    for ln in half.lines:
        groups.setdefault(ln["role"] if ln["role"] != "main" else "main", []).append(ln)
    total = max(len(half.lines), 1)

    def build(chunk, role):
        d, crosses, length = half.d, 0, 0.0
        for i, ln in enumerate(chunk):
            length += ln["len_mm"] + sum(R["cl_baffle_len_factor"] * b["h_mm"] for b in ln["baffles"])
            if i:
                length += abs(ln["v"] - chunk[i - 1]["v"]) + abs(ln["z"] - chunk[i - 1]["z"])
                crosses += i % 2
        heat = heat_half * len(chunk) / total
        flow = flow_typed or flow_needed(d, heat, R)
        w = circuit(flow, length, d, heat, R)
        if not flow_typed and w["status"] == "fail":               # too much pressure for a rise of cl_dt_ok_c: less water, a warmer outlet
            for part in (0.9, 0.8, 0.7, 0.62):
                x = circuit(math.ceil(flow * part * 2) / 2, length, d, heat, R)
                if x["status"] != "fail":
                    w = x
                    break
        return {"side": half.side, "role": role, "lines": chunk, "len_mm": length, "d_mm": d, "crosses": crosses, "jumpers": max(len(chunk) - 1 - crosses, 0),
                "eq_note": "baffles counted as extra length" if any(x["baffles"] for x in chunk) else ""} | w
    out = []
    for role, lines in groups.items():
        lines = sorted(lines, key=lambda x: x["v"])
        if role != "main":
            out.append(build(lines, "hot runner gate"))
            continue
        pairs = [lines[i:i + 2] for i in range(0, len(lines), 2)]
        counts = [min(int(wanted), len(pairs))] if wanted else range(1, len(pairs) + 1)
        for n in counts:
            size = [len(pairs) // n + (k < len(pairs) % n) for k in range(n)]
            made, at = [], 0
            for s in size:
                made.append(build([x for p in pairs[at:at + s] for x in p], "main"))
                at += s
            if wanted or all(c["status"] == "pass" for c in made):
                break
        out += made
    return out


def _today(des, half_in, R, base) -> dict:
    """The cooling the mould design has today, worked out with the same formulas."""
    vals = {r["name"]: r["value"] for r in (des.get("systems") or {}).get("rows") or []}
    out, d = {}, R["cooling_d_mm"]
    for side in SIDES:
        cs = [c for c in des.get("cooling") or [] if c["half"] == side]
        if not cs or not vals.get("flow_set"):
            return {}
        heat = base["heat_kj"] / base["cycle_s"] * R["water_heat_share"] * base["share"][side] / len(cs)
        w = circuit(vals["flow_set"], max(c["len_mm"] for c in cs), d, heat, R)
        n = sum(len(c["ys"]) for c in cs)
        gap = half_in["part_w"] * len({round(c["row_y"], 1) for c in cs}) / max(n, 1)
        face = half_in["face"][side]
        depth = abs(cs[0]["z"] - face)
        out[side] = {"lines": n, "circuits": len(cs), "d_mm": d, "gap_mm": gap, "depth_mm": depth, "water_in_c": vals["water_in"], "dt_c": w["dt_c"],
                     "r": resistance(d, depth, gap, w["h_w_m2k"], R["cl_steel_k_w_mk"]), "water": w}
    return out


# ---------- the calculation ----------

def _sim2(part_id, rev) -> dict | None:
    """The newest flow simulation of this revision (also one with the gates found by the solver)."""
    with db.engine().connect() as conn:
        row = conn.execute(select(db.sim_runs.c.id, db.sim_runs.c.summary).where(db.sim_runs.c.part_id == part_id, db.sim_runs.c.kind == "flow",
                           db.sim_runs.c.rev == rev).order_by(db.sim_runs.c.id.desc()).limit(1)).mappings().first()
    return dict(row["summary"] or {}, run_id=row["id"]) if row else None


def _plastic(part_id) -> dict:
    from . import register, register_setup
    d = register.part_detail(part_id, with_rm=False)
    if d["is_assembly"] or (register_setup.processes().get(d.get("process") or "") or {}).get("part_type") != TYPE:
        raise CoolingError("The cooling design is for injection moulds only.")
    return d


def part_sig(d: dict) -> str:
    """What a design in use was made for; another 3D revision, material or number of cavities: it is not used any more."""
    ti = d.get("tool_inputs") or {}
    return hashlib.sha1(json.dumps([d["current_revision_id"], d["material"], ti.get("cavities"), ti.get("hot_runner")], default=str).encode()).hexdigest()[:16]


def basis_sig(d: dict, inputs: dict, sim2_id) -> str:
    """What a result depends on: part, tool inputs, inputs of this page, Simulation 2 run, rules and the material's process window."""
    from . import process_params
    ti = {k: v for k, v in (d.get("tool_inputs") or {}).items() if k not in ("cooling", "bom")}
    data = [d["current_revision_id"], d["material"], d.get("annual_volume"), ti, inputs, sim2_id, rules(), process_params.window(d["material"])]
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def applied(d: dict) -> dict:
    """The cooling design in use for the cost, else {}: {cycle_s, vars, sig, at, by}."""
    a = (d.get("tool_inputs") or {}).get("cooling") or {}
    return a if a and a.get("sig") == part_sig(d) else {}


def run(part_id: int, inputs: dict | None = None, progress=None) -> int:
    """Work out the cooling design and keep it (table cooling_designs); returns its row id."""
    from . import process_basis, register
    say = progress or (lambda p, t: None)
    d = _plastic(part_id)
    inp, R = clean(inputs), rules()
    say(5, "Reading the tool design")
    d, rev, designs = register.tool_designs(part_id)
    des = next((x for _, x in designs if x.get("key") == "mould"), None)
    if des is None:
        raise CoolingError("The mould design could not be made, so no cooling lines can be placed.")
    say(30, "Reading Simulation 1 and Simulation 2")
    sim1 = register._simulate(part_id)[2]
    r1 = sim1["results"]
    s2 = _sim2(part_id, rev["rev"])
    basis = process_basis.basis(part_id, TYPE, rev["rev"], r1)
    ref = next(c for c in des["components"] if c.kind == "ref")
    base_l, base_w = next((c.size[0], c.size[1]) for c in des["components"] if c.name.lower().startswith("a plate"))
    ops = des["ops"]
    say(38, "Reading the shape of the part")
    pts = _surface(ref)
    cells = [tuple(map(float, loc[:3])) for loc in ref.locs]
    lo, hi = pts.min(0), pts.max(0)
    from .mould_design import to_design, to_model
    faces = {"cavity": [], "core": []}
    zc = cells[0][2]
    for c in des["components"]:
        if c.name.lower().startswith(("cavity insert", "core insert")):
            b = c.shape.BoundingBox()
            z0, z1 = b.zmin + c.locs[0][2] - zc, b.zmax + c.locs[0][2] - zc
            faces["cavity" if c.name.lower().startswith("cavity") else "core"].append(z1 if c.name.lower().startswith("cavity") else z0)
    a_top = max(c.shape.BoundingBox().zmax + c.locs[0][2] for c in des["components"] if c.name.lower().startswith("a plate"))
    pins = []
    for x, y, dia in inp.get("fixed_pins") or []:
        for c in cells:
            q = to_design((x, y, 0.0), ops)
            near = np.hypot(pts[:, 0] - q[0], pts[:, 1] - q[1]) < 15
            z0 = float(pts[near, 2].max()) if near.any() else float(hi[2])
            pins.append((q[0] + c[0], q[1] + c[1], z0 + c[2], a_top, dia))
    centre = to_model(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2), ops)

    def typed_v(x, w):
        """A typed position (part coordinates, across the lines) in the mould."""
        base = to_design(centre, ops)
        for i in range(3):
            p = list(centre)
            p[i] += 1
            q = to_design(p, ops)
            if abs(q[w] - base[w]) > 0.5:
                p[i] = x
                return to_design(p, ops)[w]
        return x
    ctx = {"points": pts, "part_l": float(hi[0] - lo[0]), "part_w": float(hi[1] - lo[1]), "cells": cells, "base": (base_l, base_w), "insert_faces": faces,
           "all": np.concatenate([pts + np.array(c) for c in cells]), "obstacles": _Obstacles(des["components"], pins), "typed_v": typed_v,
           "gates": [(g["x"], g["y"]) for g in des.get("gates") or [] if "hot" in str(g.get("kind", "")).lower()],
           "gate_r": max([c.size[0] / 2 for c in des["components"] if c.name.lower().startswith("hot runner nozzle")] or [15.0])}
    halves = {}
    for i, side in enumerate(SIDES):
        say(45 + 15 * i, f"Placing the lines, {side} side")
        mine = inp.get(side) or {}
        halves[side] = h = _Half(side, mine, ctx, R)
        h.place()
        if (h.clashes or h.dropped) and not mine.get("direction") and not mine.get("lines_at"):      # the pins leave more room the other way?
            o = _Half(side, mine | {"direction": "width"}, ctx, R)
            o.place()
            if o.lines and (len(o.clashes), len(o.dropped)) < (len(h.clashes), len(h.dropped)):
                halves[side] = o
    core, cav = halves["core"], halves["cavity"]
    # the deep core: baffles along the lines that pass under the walls
    deep = [ln for ln in core.lines if ln["depth_mm"] > R["cl_depth_max_mm"] + 0.5]
    want_deep = (inp.get("core") or {}).get("deep_baffles", True)
    say(72, "Local cooling at the hot spots")
    spots, spot_source = _spots(s2, sim1, ops, R)
    local = []
    for s in spots:
        q = to_design(tuple(s["at"]), ops)
        kind = (inp.get("local") or {}).get(s["id"], "auto")
        why = f"{s['from']}, {s['area_cm2']:.1f} cm²" + (f", {'round post, ' if s['shape']['round'] else ''}{s['thk_mm']:.1f} mm thick (wall {r1['wall_mm']:.1f} mm)" if s["thk_mm"] else "")
        done, note = kind, ""
        if kind in ("auto", "baffle", "bubbler"):
            done = "baffle" if kind == "auto" else kind
            placed = 0
            for c in cells:
                v, u = q[core.w] + c[core.w], q[core.u] + c[core.u]
                for ln in sorted(core.lines, key=lambda x: abs(x["v"] - v)):
                    if abs(ln["v"] - v) > core.gap * 0.75:
                        break
                    if core.baffle(ln, u, done, s["id"]):
                        placed += 1
                        break
            if placed < len(cells):
                if kind == "auto":
                    done, note = "insert", "no room for a baffle between the pins and lines here"
                    for ln in core.lines:
                        ln["baffles"] = [b for b in ln["baffles"] if b["spot"] != s["id"]]
                else:
                    note = f"only {placed} of {len(cells)} could be placed: pins or lines are in the way"
        at = next((b for ln in core.lines for b in ln["baffles"] if b["spot"] == s["id"]), None)
        local.append(s | {"kind": done, "auto": kind == "auto", "side": "core", "why": why, "note": note, "mould_at": [round(q[0] + cells[0][0], 1), round(q[1] + cells[0][1], 1)],
                          "placed_at": None if at is None else [round(x, 1) for x in to_model((at["x"] - cells[0][0], at["y"] - cells[0][1], at["z1"] - zc), ops)]})
    n_deep = 0
    if deep and want_deep:
        for ln in deep:
            n = max(int((ctx["part_l"], ctx["part_w"])[core.u] // R["cl_baffle_pitch_mm"]), 1)
            for c in sorted({c[core.u] for c in cells}):
                span = (ctx["part_l"], ctx["part_w"])[core.u]
                for i in range(n):
                    u = c - span / 2 + span * (i + 0.5) / n
                    if not any(abs((b["x"], b["y"])[core.u] - u) < R["cl_baffle_pitch_mm"] / 2 for b in ln["baffles"]):
                        n_deep += core.baffle(ln, u, "baffle")
    say(80, "Water, heat and cycle")
    vals = {r["name"]: r["value"] for r in (des.get("systems") or {}).get("rows") or []}
    s2_used = basis["source"] == "sim2"
    cycle0 = float(basis["cycle_s"] or r1["cycle_s"])
    cool0 = float(s2["results"]["cooling_s"]) if s2_used and s2 else float(r1["cooling_s"])
    k = float(r1.get("cool_log_factor") or 4 / math.pi)
    base = {"heat_kj": float(vals["heat_kj"]), "area_m2": float(r1["projected_area_cm2"]) * len(cells) / 1e4, "cycle_s": cycle0, "cooling_s": cool0,
            "other_s": cycle0 - cool0, "melt_c": float(r1["melt_c"]), "eject_c": float(r1["eject_c"]), "diffusivity_mm2_s": float(r1["diffusivity_mm2_s"]), "mould_c": float(r1["mould_c"]), "k": k,
            "share": {"core": R["cl_core_heat_pct"] / 100, "cavity": 1 - R["cl_core_heat_pct"] / 100}}
    base["log0"] = log_term(base["melt_c"], base["eject_c"], base["mould_c"], k)
    if not base["log0"] or not base["area_m2"] or cool0 <= 0:
        raise CoolingError("The simulation gave no cooling time for this part, so the cooling cannot be worked out.")
    case, circuits, top = {}, [], {}
    for side, h in halves.items():
        if not h.lines:
            raise CoolingError(f"No line fits on the {side} side with these values: make the gap or the diameter smaller.")
        typed = inp.get(side) or {}
        cs = _circuits(h, typed.get("circuits"), typed.get("flow_l_min"), base["heat_kj"] / cycle0 * R["water_heat_share"] * base["share"][side], R)
        circuits += cs
        hw = sum(c["h_w_m2k"] * len(c["lines"]) for c in cs) / len(h.lines)
        dep = float(np.mean([ln["depth_mm"] for ln in h.lines]))
        r = resistance(h.d, dep, h.mean_gap, hw, R["cl_steel_k_w_mk"])
        bs = [b for ln in h.lines for b in ln["baffles"]]
        if n_deep and side == "core":
            cell_mm2 = base["area_m2"] * 1e6 / len(bs)
            r = with_baffles(r, float(np.mean([b["h_mm"] for b in bs])), R["cl_baffle_tip_mm"], R["cl_baffle_d_mm"], cell_mm2, hw, R["cl_steel_k_w_mk"])
        case[side] = {"r": r, "dt_c": float(np.mean([c["dt_c"] for c in cs])), "water_in_c": typed.get("water_in_c")}
        top[side] = {"depth_mm": dep, "h": hw}
    # the starting inlet temperature keeps the steel at the mould temperature the costing counts with, never below the dew point
    q0 = base["heat_kj"] * 1000 * R["water_heat_share"] / (base["area_m2"] * cycle0)
    for side in SIDES:
        x = case[side]
        x["auto_c"] = max(math.floor(base["mould_c"] - x["dt_c"] / 2 - q0 * base["share"][side] * x["r"]), math.ceil(R["dew_point_c"]))
        x["water_in_c"] = x["water_in_c"] if x["water_in_c"] is not None else float(x["auto_c"])
    new = cycle_of(case, base, R)
    cold = cycle_of({s: case[s] | {"water_in_c": R["dew_point_c"]} for s in SIDES}, base, R) | {"water_in_c": R["dew_point_c"]}
    face = {"cavity": float(np.median([ln["z"] - ln["depth_mm"] for ln in cav.lines])), "core": float(np.median([ln["z"] + ln["depth_mm"] for ln in core.lines]))}
    today_in = _today(des, {"part_w": ctx["part_w"], "face": face}, R, base)
    today = cycle_of(today_in, base, R) if today_in else None
    if today:
        today["beyond"] = today["cooling_s"] > R["cl_range_x"] * cool0        # too little cooling for these formulas: said, not used for a saving
    cored = None
    if r1.get("cooling_cored_s") and float(r1["cooling_cored_s"]) < float(r1["cooling_s"]) - 0.05:
        cored = cycle_of(case, base | {"cooling_s": cool0 * float(r1["cooling_cored_s"]) / float(r1["cooling_s"])}, R)
    # the hot areas: thickness, steel temperature and time to freeze, today and with the local cooling
    ks = R["cl_steel_k_w_mk"]
    for s in local:
        if not s["thk_mm"]:
            continue
        r_loc = {"insert": case["core"]["r"] * ks / R["cl_insert_k_w_mk"], "conformal": R["cl_conformal_depth_mm"] / 1000 / ks + 1 / top["core"]["h"],
                 "baffle": R["cl_baffle_tip_mm"] / 1000 / ks + 1 / top["core"]["h"], "none": case["core"]["r"]}.get("baffle" if s["kind"] == "bubbler" else s["kind"])

        def alone(xcore, r):
            """The cycle this area would need by itself: its own thickness and heat, the same balance as for the mould."""
            f = s["shape"]                                         # heat per surface: a wall s / 2, a round post d / 4 (all round), so half of it
            slab = base | {"heat_kj": base["heat_kj"] * s["thk_mm"] / r1["wall_mm"] * (0.5 if f["round"] else 1.0), "k": f["log"], "log0": 1.0,
                           "cooling_s": s["thk_mm"] ** 2 / (f["factor"] * float(r1["diffusivity_mm2_s"]))}
            c = cycle_of({"core": xcore | {"r": r}, "cavity": case["cavity"]}, slab, R)
            return {"steel_c": c["core_c"], "other_c": c["cavity_c"], "cycle_s": c["cycle_s"]}
        s["today"] = alone(today_in["core"], today_in["core"]["r"]) if today_in else None
        s["before"] = alone(case["core"], case["core"]["r"])
        s["after"] = alone(case["core"], min(r_loc, case["core"]["r"]))
    say(88, "Mould cost and part cost")
    counts = _counts(halves, circuits, local, len(cells), inp, R)
    out = {"part_code": d["part_code"], "part_name": d["name"], "rev": rev["rev"], "material": d["material"], "inputs": inp,
           "base": base, "source": basis["label"], "today": today, "today_in": today_in, "new": new, "cored": cored, "coldest": cold,
           "costing_cycle_s": cycle0, "spot_source": spot_source, "local": local, "counts": counts,
           "sides": {s: {"d_mm": h.d, "depth_mm": h.depth, "gap_mm": h.gap, "direction": "length" if (h.u == 0) == (ctx["part_l"] >= ctx["part_w"]) else "width",
                         "lines": len(h.lines), "circuits": sum(c["side"] == s for c in circuits), "water_in_c": case[s]["water_in_c"], "water_auto_c": case[s]["auto_c"],
                         "flow_l_min": max(c["flow_l_min"] for c in circuits if c["side"] == s), "real_depth_mm": top[s]["depth_mm"], "moved": h.moved,
                         "real_gap_mm": h.mean_gap, "r": case[s]["r"], "h": top[s]["h"], "baffles": sum(len(x["baffles"]) for x in h.lines)} for s, h in halves.items()},
           "circuits": [], "base_mm": [base_l, base_w], "part_box": [[float(x) for x in lo], [float(x) for x in hi]], "cells": cells,
           "gates": [list(g) for g in ctx["gates"]], "rules": R}
    for n, c in enumerate(circuits, 1):
        hw = halves[c["side"]]
        lines = []
        for ln in c["lines"]:
            m = [round(x, 1) for x in to_model((ln["a"][0] - ln["cell"][0], ln["a"][1] - ln["cell"][1], ln["z"] - zc), ops)]
            lines.append({k2: ln[k2] for k2 in ("no", "v", "z", "depth_mm", "a", "b", "len_mm")} | {"part_at": m, "baffles": ln["baffles"]})
        out["circuits"].append({k2: v for k2, v in c.items() if k2 != "lines"} | {"no": n, "lines": lines, "water_in_c": case[c["side"]]["water_in_c"],
                               "across": "xy"[hw.w], "in": list(lines[0]["a"]), "out": list(lines[-1]["b"] if len(lines) % 2 else lines[-1]["a"])})
    out["checks"] = _checks(ctx, halves, inp)
    out["warnings"] = _warnings(out, halves, deep, n_deep, want_deep, local, R)
    out["halves_risk"] = _risk(new["halves_dt_c"], R)
    out["money"] = _money(part_id, d, out)
    out["making"] = _making(out)
    say(97, "Saving")
    sig = basis_sig(d, inp, (s2 or {}).get("run_id"))
    with db.engine().begin() as conn:
        t = db.cooling_designs
        conn.execute(t.delete().where(t.c.part_id == part_id))
        return conn.execute(t.insert().values(part_id=part_id, rev=rev["rev"], sig=sig, inputs=inp, result=json.loads(json.dumps(out, default=float)),
                                              hidden=False, created_by=register.user())).inserted_primary_key[0]


def _counts(halves, circuits, local, n_cells, inp, R) -> dict:
    """What the design adds to the mould, in the variables of its BOM rows."""
    lines, crosses = sum(len(h.lines) for h in halves.values()), sum(c["crosses"] for c in circuits)
    baffles = sum(len(ln["baffles"]) for h in halves.values() for ln in h.lines)
    today_lines = 2 + 2 * math.ceil(n_cells / 2)
    fittings = 2 * lines + crosses                                   # a nipple or plug at both ends of a line, one plug per cross channel
    return {"lines": lines, "today_lines": today_lines, "fittings": fittings, "today_fittings": 4 * today_lines, "metres": sum(ln["len_mm"] for h in halves.values() for ln in h.lines) / 1000,
            "vars": {"cl_extra_lines": max(lines - today_lines, 0), "cl_crosses": crosses, "cl_baffles": baffles,
                     "cl_extra_fittings": max(fittings - 4 * today_lines, 0), "cl_inserts": sum(s["kind"] == "insert" for s in local) * n_cells,
                     "cl_insert_cm3": round(math.pi / 4 * R["cl_insert_d_mm"] ** 2 * R["cl_insert_h_mm"] / 1000, 3), "cl_insert_inr": inp.get("insert_inr") or 0,
                     "cl_hoses": sum(c["jumpers"] + 2 for c in circuits), "cl_hose_inr": inp.get("hose_inr") or 0,
                     "cl_conformal": sum(s["kind"] == "conformal" for s in local) * n_cells, "cl_conformal_inr": inp.get("conformal_inr") or 0,
                     "cl_leak_inr": inp.get("leak_inr") or 0}}


def _checks(ctx, halves, inp) -> list:
    """Line against every group of mould parts: clash / clear / not checked. A group the tool design does not have is never a pass."""
    rows = []
    for g in [x for x, _ in GROUPS] + ["Ejector pins in the fixed half", "Other parts of the mould", OTHER_LINES]:
        n = sum(len(h.lines) for h in halves.values()) if g == OTHER_LINES else ctx["obstacles"].groups.get(g, 0)
        hits = [(s, c) for s, h in halves.items() for c in h.clashes if c["group"] == g]
        if not n:
            if g == "Other parts of the mould":
                continue
            rows.append({"group": g, "state": "not checked", "text": "None typed below." if "fixed" in g else "The tool design has none, so there is nothing to check against."})
        elif hits:
            rows.append({"group": g, "state": "clash", "count": len(hits),
                         "text": "; ".join(f"line {c['line']['no']} ({s} side) and {c['part']} at x {c['at'][0]:.0f}, y {c['at'][1]:.0f}: "
                                           + (f"{c['steel_mm']:.1f} mm steel left" if c["steel_mm"] > 0 else "the line cuts it") for s, c in hits[:6])
                                 + (f"; and {len(hits) - 6} more" if len(hits) > 6 else "")})
        else:
            rows.append({"group": g, "state": "clear", "text": f"{n} checked: room for the fittings between all of them." if g == OTHER_LINES else
                         f"{n} checked against every line and cross channel: enough steel left everywhere."})
    return rows


def _warnings(out, halves, deep, n_deep, want_deep, local, R) -> list:
    w = []
    for c in out["checks"]:
        if c["state"] == "clash":
            w.append(f"Clash with {c['group'].lower()}: {c['text']}.")
    for c in out["circuits"]:
        if c["status"] == "fail":
            w.append(f"Circuit {c['no']} fails: {' '.join(c['why'])}")
    if deep:
        lo, hi = (round(fn(x["depth_mm"] for x in deep)) for fn in (min, max))
        w.append(f"Core side: {'1 line lies' if len(deep) == 1 else f'{len(deep)} lines lie'} {lo if lo == hi else f'{lo} to {hi}'} mm under the surface "
                 f"(rule {R['cl_depth_max_mm']:g} mm), because a straight line must pass under the walls and ribs of the part. "
                 + (f"{'1 baffle brings' if n_deep == 1 else f'{n_deep} baffles bring'} the water up to the part." if n_deep else
                    "Baffles are switched off." if not want_deep else "No baffle fits: a designer must look at this."))
    h = out["part_box"][1][2] - out["part_box"][0][2]
    if h > R["cl_side_wall_mm"]:
        w.append(f"The part is {h:.0f} mm high. This layout cools its bottom on the cavity side; the cooling lines round its side walls are NOT laid out and not in "
                 "the cost. A mould designer must add them.")
    for s in SIDES:
        x = halves[s]
        if x.dropped:
            w.append(f"{s.capitalize()} side: {len(x.dropped)} {'line' if len(x.dropped) == 1 else 'lines'} less than the even spacing needs: no free place between the pins, screws and pillars.")
        t = out["sides"][s]["water_in_c"]
        if t < R["dew_point_c"]:
            w.append(f"{s.capitalize()} side: water of {t:g} °C is below the dew point ({R['dew_point_c']:g} °C): the mould sweats.")
    miss = out["counts"]["vars"]
    no_price = [n for n, need, k in (("hoses", miss["cl_hoses"], "cl_hose_inr"), ("machining of the high-conductivity inserts", miss["cl_inserts"], "cl_insert_inr"),
                                     ("conformal inserts", miss["cl_conformal"], "cl_conformal_inr"), ("leak test", 1, "cl_leak_inr")) if need and not miss[k]]
    if no_price:
        w.append(f"No price in Master data for: {', '.join(no_price)}. They are left blank and are NOT in the mould cost. Type your price below.")
    return w


def _risk(dt, R) -> dict:
    level = "low" if dt <= R["cl_halves_ok_c"] else "watch" if dt <= R["cl_halves_bad_c"] else "high"
    return {"level": level, "text": f"{dt:.1f} °C between the halves: {level} warpage risk (low up to {R['cl_halves_ok_c']:g} °C, high above {R['cl_halves_bad_c']:g} °C)."}


def _money(part_id, d, out) -> dict:
    """Mould cost and part cost with this design: the software's own calculations with the new values, nothing stored."""
    from . import piece_cost, register, tool_cost
    ti = {k: v for k, v in (d.get("tool_inputs") or {}).items() if k != "cooling"}
    use = {"cooling": {"vars": out["counts"]["vars"], "cycle_s": out["new"]["cycle_s"], "sig": part_sig(d)}}
    res = {"note": "", "lines": []}
    try:
        was = register._tool_compute_live(part_id, patch={"tool_inputs": ti})
        now = register._tool_compute_live(part_id, patch={"tool_inputs": ti | use})
    except (tool_cost.ToolCostError, register.ToolNotApplicable, register.RegisterError) as exc:
        return res | {"note": f"The mould cost could not be worked out: {exc}"}
    res |= {"tool_now_inr": was["value_inr"], "tool_new_inr": now["value_inr"], "tool_add_inr": now["value_inr"] - was["value_inr"], "tools": now.get("tools_count") or 1}
    fx = now["value_inr"] / now["value"] if now["value"] else 1.0
    for ln in now["lines"]:
        if "(cooling design)" in ln["element"]:
            res["lines"].append({"element": ln["element"], "qty": ln["quantity"], "process": ln["process"], "hours": ln["hours"], "inr": ln["total"] * fx,
                                 "is_example": ln["is_example"]})
    res["direct_inr"] = sum(x["inr"] for x in res["lines"])
    try:
        p = piece_cost.run(part_id)
    except (piece_cost.PieceError, register.RegisterError) as exc:
        return res | {"note": f"The part cost could not be worked out: {exc}"}
    env0 = {x["variable"]: p["nodes"][x["node"]]["value"] for x in p["inputs"]}
    in_use = bool(applied(d))
    ratio = res["tool_new_inr"] / res["tool_now_inr"] if res["tool_now_inr"] else 1.0

    def cost(cycle, factor):
        env = env0 | {"cycle_s": round(cycle, 3), "tool_cost": env0["tool_cost"] * factor, "tool_capex": env0["tool_capex"] * factor}
        for r in p["steps"]:
            env[r["name"]] = formula.evaluate(p["nodes"][r["node"]]["formula"], env)
        return env[next(r["name"] for r in p["steps"] if r["is_result"])] * (p["value_inr"] / p["value"] if p["value"] else 1.0)
    typed = (d.get("piece_inputs") or {}).get("cycle_s")
    old_factor = 1 / ratio if in_use else 1.0
    cyc_now = float(typed) if typed else out["costing_cycle_s"]
    year = float(d.get("annual_volume") or 0)
    res |= {"cycle_typed": typed, "annual": year, "part_now_inr": cost(cyc_now, old_factor), "part_new_inr": cost(out["new"]["cycle_s"], old_factor * ratio)}
    today = out["today"] if out["today"] and not out["today"].get("beyond") else None
    res["part_today_inr"] = cost(today["cycle_s"], old_factor) if today else None
    res["part_cored_inr"] = cost(out["cored"]["cycle_s"], old_factor * ratio) if out["cored"] else None
    res["part_cold_inr"] = cost(out["coldest"]["cycle_s"], old_factor * ratio)
    res["save_part_inr"] = res["part_now_inr"] - res["part_new_inr"]
    res["save_year_inr"] = res["save_part_inr"] * year if year else None
    res["save_today_part_inr"] = res["part_today_inr"] - res["part_new_inr"] if today else None
    res["save_today_year_inr"] = res["save_today_part_inr"] * year if today and year else None
    return res


def _making(out) -> list:
    """How the lines are made in the toolroom, step by step, with the machine, hours and money of the BOM lines."""
    by = {x["element"].split(" (cooling")[0]: x for x in out["money"].get("lines", [])}
    v, c = out["counts"]["vars"], out["counts"]
    R = out["rules"]

    def row(step, how, qty, *names, blank=""):
        ls = [by[n] for n in names if n in by]
        return {"step": step, "how": how, "qty": qty, "machine": next((x["process"] for x in ls if x["process"]), ""), "hours": sum(x["hours"] for x in ls),
                "inr": sum(x["inr"] for x in ls) if ls else None, "blank": "" if ls else blank}
    rows = [row("Drill the lines", f"Gun drill Ø{out['sides']['cavity']['d_mm']:g} / Ø{out['sides']['core']['d_mm']:g} from the plate edge through plate and insert, {c['metres']:.1f} m in all. "
                f"{c['today_lines']} lines are in the mould cost already; the rest is extra.", c["lines"], "Extra cooling lines", blank="no more lines than the mould cost has today"),
            row("Drill the cross channels", "Short drill from the side, joins two lines at the far end; closed with a plug.", v["cl_crosses"], "Cooling cross channels", blank="none"),
            row("Drill the baffle holes", f"Ø{R['cl_baffle_d_mm']:g} from the back of the core, through the line, stops {R['cl_baffle_tip_mm']:g} mm before the part.", v["cl_baffles"],
                "Baffle / bubbler drilling", blank="none"),
            row("Fit baffles / bubblers", "Screwed in from the back with a plug.", v["cl_baffles"], "Baffle / bubbler", blank="none"),
            row("Threads, plugs, nipples, O-rings", "Tap the ends, fit nipples at the plate and plugs inside, O-ring where a line goes from plate to insert.", c["fittings"],
                "Extra connectors & plugs", blank="no more than the mould cost has today")]
    if v["cl_inserts"]:
        rows.append(row("High-conductivity inserts", f"Copper alloy Ø{R['cl_insert_d_mm']:g} × {R['cl_insert_h_mm']:g} mm: material from the steel rate; machining only with your price.", v["cl_inserts"],
                        "High-conductivity insert", "High-conductivity insert machining"))
    if v["cl_conformal"]:
        rows.append(row("Conformal inserts", "3D-printed steel insert.", v["cl_conformal"], "Conformal cooling insert", blank="no price: not in the cost"))
    rows.append(row("Hoses", "From line to line at the mould edge and to the water unit.", v["cl_hoses"], "Cooling hose", blank="no price: not in the cost"))
    rows.append(row("Leak test and flow check", "Pressure test of every circuit before the first trial.", len(out["circuits"]), "Leak test and circuit check", blank="no price: not in the cost"))
    return rows


# ---------- the page, use / undo ----------

def _row(part_id) -> dict | None:
    with db.engine().connect() as conn:
        r = conn.execute(select(db.cooling_designs).where(db.cooling_designs.c.part_id == part_id)).mappings().first()
    return dict(r) if r else None


def cycle_message(part_id, d, R=None) -> dict | None:
    """The costing cycle against Simulation 2: a message when they differ by more than the rule. Nothing is changed."""
    from . import piece_cost
    R = R or rules()
    s2 = _sim2(part_id, d["rev"])
    if not s2 or not (s2.get("results") or {}).get("cycle_s"):
        return None
    typed = (d.get("piece_inputs") or {}).get("cycle_s")
    cost = float(typed) if typed else piece_cost.calculated_cycle(part_id, TYPE)[0]
    sim = float(s2["results"]["cycle_s"])
    if not cost or abs(cost - sim) / sim * 100 <= R["cl_cycle_gap_pct"]:
        return None
    auto = (s2.get("settings") or {}).get("gate_from") != "design"
    return {"costing_s": cost, "sim2_s": sim, "text": f"The costing uses a cycle of {cost:.1f} s, Simulation 2 says {sim:.1f} s ({(sim - cost) / cost * 100:+.0f} %). "
            + ("You typed the cycle of the costing. " if typed else "Simulation 2 was run with gates found by the solver, so the costing does not take it: run it with the gates of the mould design. " if auto else "")
            + "The cost was not changed."}


def state(part_id: int) -> dict:
    """What the page shows: the kept design, whether it is still current, whether the cost uses it."""
    from . import sim_jobs
    try:
        d = _plastic(part_id)
    except CoolingError:
        return {"applies": False}
    row, R = _row(part_id), rules()
    s2 = _sim2(part_id, d["rev"])
    use = (d.get("tool_inputs") or {}).get("cooling") or {}
    out = {"applies": True, "shown": not (row and row["hidden"]), "result": None, "current": False, "used": bool(applied(d)), "used_old": bool(use) and not applied(d),
           "used_cycle_s": use.get("cycle_s"), "used_by": use.get("by"), "used_at": use.get("at"), "note": NOT_MOLDFLOW, "kinds": KINDS,
           "defaults": {k: R[k] for k in ("cl_line_d_mm", "cl_depth_mm", "cl_gap_mm")}, "message": cycle_message(part_id, d, R),
           "job": (lambda j: j if j and j["status"] in ("queued", "running") else None)(sim_jobs.latest(part_id, "cooling"))}
    if row and row["result"]:
        out |= {"result": row["result"], "inputs": row["inputs"] or {}, "current": row["sig"] == basis_sig(d, row["inputs"] or {}, (s2 or {}).get("run_id")),
                "same_as_used": bool(use) and abs(float(use.get("cycle_s") or 0) - row["result"]["new"]["cycle_s"]) < 1e-6 and use.get("vars") == row["result"]["counts"]["vars"]}
    return out


def validate(v) -> dict:
    """The tool input `cooling`: numbers of the BOM variables and the cycle only."""
    if not v:
        return {}
    if not isinstance(v, dict):
        raise CoolingError("The cooling design is not readable.")
    out = {"cycle_s": _n(v.get("cycle_s"), "Cycle of the cooling design", 0.5, 20000), "sig": str(v.get("sig") or "")[:40], "by": str(v.get("by") or "")[:100],
           "at": str(v.get("at") or "")[:40], "vars": {k: _n((v.get("vars") or {}).get(k) or 0, VARS[k][0], 0, 1e8) for k in VARS}}
    if out["cycle_s"] is None:
        raise CoolingError("The cooling design has no cycle.")
    return out


def _save_use(part_id, value, reason) -> None:
    from . import register
    d = _plastic(part_id)
    ti = {k: v for k, v in (d.get("tool_inputs") or {}).items() if k != "cooling"}
    register.set_tool_inputs(part_id, ti | {"cooling": value}, None, reason)


def use(part_id: int) -> dict:
    """'Use this cooling design': its cycle and its mould cost lines go into the costing (new versions, the old ones stay)."""
    from datetime import datetime

    from . import register
    st = state(part_id)
    if not st.get("result"):
        raise CoolingError("Work out the cooling design first.")
    if not st["current"]:
        raise CoolingError("The part, the mould or the rules changed after this cooling design was made. Calculate it again first.")
    r = st["result"]
    bad = [f"Clash with {c['group'].lower()}: {c['text']}" for c in r["checks"] if c["state"] == "clash"] + \
          [f"Circuit {c['no']}: {' '.join(c['why'])}" for c in r["circuits"] if c["status"] == "fail"]
    if bad:
        raise CoolingError("This cooling design cannot be used yet. " + " ".join(bad[:4]))
    d = _plastic(part_id)
    _save_use(part_id, {"cycle_s": r["new"]["cycle_s"], "vars": r["counts"]["vars"], "sig": part_sig(d), "by": register.user(),
                        "at": datetime.now().isoformat(timespec="minutes")}, "cooling design used")
    return state(part_id)


def undo(part_id: int) -> dict:
    """The costing goes back to what it was without the cooling design."""
    _save_use(part_id, {}, "cooling design taken out of the cost")
    return state(part_id)


def show(part_id: int, on: bool) -> dict:
    """Switch the add-on on / off for this part. Off also takes it out of the cost, so the cost is as without the add-on."""
    d = _plastic(part_id)
    if not on and (d.get("tool_inputs") or {}).get("cooling"):
        undo(part_id)
    t = db.cooling_designs
    with db.engine().begin() as conn:
        if not conn.execute(t.update().where(t.c.part_id == part_id).values(hidden=not on)).rowcount:
            conn.execute(t.insert().values(part_id=part_id, rev=d["rev"], sig="", inputs={}, result=None, hidden=not on, created_by=""))
    return state(part_id)


# ---------- 3D, STEP, Excel, PDF ----------

COLOURS = {"cavity": (0.10, 0.42, 0.85), "core": (0.05, 0.62, 0.50), "baffle": (0.45, 0.30, 0.75), "spot": (0.96, 0.65, 0.10), "in": (0.20, 0.30, 0.55), "out": (0.45, 0.80, 0.95),
           "steel": (0.62, 0.66, 0.72)}


def _need(part_id) -> dict:
    _plastic(part_id)
    row = _row(part_id)
    if not row or not row["result"]:
        raise CoolingError("Work out the cooling design first.")
    return row["result"]


def comps(part_id: int, r: dict, mould=True) -> list:
    """The lines, baffles, inlets, outlets and hot spots as solids in the mould (Comp of the tool design), grouped by side."""
    import cadquery as cq

    from . import register
    from .tool_design import Comp
    V, out = cq.Vector, []

    def cyl(a, b, d):
        n = V(*b) - V(*a)
        return cq.Solid.makeCylinder(d / 2, n.Length, V(*a), n)
    n = 0

    def put(name, shape, color, size, note=""):
        nonlocal n
        n += 1
        out.append(Comp(name, shape, [(0.0, 0.0, 0.0)], kind="made", std=note, size=size, color=color, no=f"C{n:02d}"))
    for c in r["circuits"]:
        s, d = c["side"], c["d_mm"]
        side = "Cavity side" if s == "cavity" else "Core side"
        solids, u = [], 1 if c["across"] == "x" else 0
        for i, ln in enumerate(c["lines"]):
            solids.append(cyl(ln["a"], ln["b"], d))
            if i:
                p = c["lines"][i - 1]
                end = "b" if i % 2 else "a"
                a, b = list(p[end]), list(ln[end])
                if end == "b":                          # inside, a little before the end of the drill
                    a[u] -= d / 2
                    b[u] -= d / 2
                    solids.append(cyl(a, b, d)) if math.dist(a, b) > 1 else None
                else:                                   # hose at the plate edge
                    a[u] -= 12
                    b[u] -= 12
                    if math.dist(a, b) > 1:
                        solids.append(cyl(a, b, d * 0.7))
        put(f"{side} · circuit {c['no']}" + (" (hot runner gate)" if "gate" in c["role"] else ""), cq.Compound.makeCompound(solids), s, (round(c["len_mm"]), d, d),
            f"{len(c['lines'])} lines, {c['flow_l_min']:g} L/min, {c['status']}")
        bs = [cyl((b["x"], b["y"], b["z0"]), (b["x"], b["y"], b["z1"]), r["rules"]["cl_baffle_d_mm"]) for ln in c["lines"] for b in ln["baffles"]]
        if bs:
            put(f"{side} · baffles of circuit {c['no']}", cq.Compound.makeCompound(bs), "baffle", (r["rules"]["cl_baffle_d_mm"],) * 2 + (0,), f"{len(bs)} pcs")
        for what, p in (("IN", c["in"]), ("OUT", c["out"])):
            q, e = list(p), list(p)
            e[u] += -45 if p[u] < 0 else 45
            put(f"{side} · {what} of circuit {c['no']}", cyl(q, e, d * 1.8), what.lower(), (45, d * 1.8, d * 1.8))
    for s in r["local"]:
        x, y = s["mould_at"]
        z = r["part_box"][0][2] + r["cells"][0][2]
        top = r["part_box"][1][2] + r["cells"][0][2]
        put(f"Hot spot at x {s['at'][0]:.0f}, y {s['at'][1]:.0f}", cq.Solid.makeCylinder(6, top - z + 6, V(x, y, z), V(0, 0, 1)), "spot", (12, 12, round(top - z)), KINDS[s["kind"]])
        if s["kind"] in ("insert", "conformal"):
            h, dd = r["rules"]["cl_insert_h_mm"], r["rules"]["cl_insert_d_mm"]
            put(f"Core side · {KINDS[s['kind']].lower()} at x {s['at'][0]:.0f}, y {s['at'][1]:.0f}", cq.Solid.makeCylinder(dd / 2, h, V(x, y, z - h), V(0, 0, 1)), "baffle", (dd, dd, h))
    if mould:
        d, rev, designs = register.tool_designs(part_id)
        des = next(x for _, x in designs if x.get("key") == "mould")
        out += [c for c in des["components"] if c.kind == "ref"]
        for c in des["components"]:
            if c.name.lower().startswith(("ejector pin", "hot runner", "slide", "lifter", "guide pillar", "return pin")):
                out.append(c)
    return out


_BAR = """<label><input type="checkbox" class="grp" data-g="Cavity side" checked /> Cavity side</label>
  <label><input type="checkbox" class="grp" data-g="Core side" checked /> Core side</label>
  <label><input type="checkbox" class="grp" data-g="Hot spot" checked /> Hot spots</label>
  <label><input type="checkbox" class="grp" data-g="*" checked /> Pins and hot runner</label>
"""


def view_html(part_id: int) -> str:
    from . import outputs3d, tool_design
    r = _need(part_id)
    des = {"name": "Cooling lines", "components": comps(part_id, r), "motion": None}
    data = outputs3d.viewer_data({"part_code": r["part_code"]}, des, r["rev"])
    for p, c in zip(data["parts"], des["components"]):
        p["rgb"] = list(COLOURS.get(c.color) or ((0.80, 0.83, 0.87) if c.kind == "ref" else tool_design.COLORS.get("shoe")))
    page = outputs3d.viewer_html(data)
    page = page.replace('<label>Explode', _BAR + '<label hidden>Explode', 1).replace('id="showref" />', 'id="showref" checked />', 1)
    page = page.replace("const one = (p, k, alpha) => {", """const off = [...document.querySelectorAll(".grp")].filter((b) => !b.checked).map((b) => b.dataset.g);
  const one = (p, k, alpha) => {
    const g = ["Cavity side", "Core side", "Hot spot"].find((x) => p.name.startsWith(x)) || (p.kind === "ref" ? "" : "*");
    if (off.includes(g)) return;
    if (p.kind === "ref" && !pick && k !== sel && alpha === 1.0) {
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
      alpha = 0.35;
    } else if (!ghost) { gl.disable(gl.BLEND); gl.depthMask(true); }""", 1)
    page = page.replace('document.getElementById("showref").addEventListener("change", () => draw(false));',
                        'document.getElementById("showref").addEventListener("change", () => draw(false));\n'
                        'document.querySelectorAll(".grp").forEach((b) => b.addEventListener("change", () => draw(false)));', 1)
    # the part is drawn last, see-through, so the lines behind it are seen
    return page.replace("parts.forEach((p, k) => one(p, k, 1.0)); return; }",
                        'parts.forEach((p, k) => p.kind === "ref" || one(p, k, 1.0)); parts.forEach((p, k) => p.kind === "ref" && one(p, k, 1.0)); gl.disable(gl.BLEND); gl.depthMask(true); return; }', 1)


def step(part_id: int) -> tuple[bytes, str]:
    import cadquery as cq

    from .tool_design import step_bytes
    r = _need(part_id)
    a = cq.Assembly(name="cooling_lines")
    for c in comps(part_id, r):
        if c.kind == "ref" or c.color in COLOURS:
            for i, loc in enumerate(c.locs):
                rgb = COLOURS.get(c.color) or (0.8, 0.83, 0.87)
                a.add(c.shape, name=f"{c.no}_{i}_" + "".join(x if x.isalnum() and x.isascii() else "_" for x in c.name), loc=cq.Location(cq.Vector(*loc)), color=cq.Color(*rgb))
    return step_bytes(a), f"{r['part_code']}_cooling_lines.step"


HEAD = ["Circuit", "Line", "Side", "Ø mm", "Position across, mm", "Height z, mm", "Depth under part, mm", "Drilled length, mm", "Baffles"]


def line_rows(r) -> list:
    return [[c["no"], ln["no"], "Cavity" if c["side"] == "cavity" else "Core", c["d_mm"], f"{c['across']} = {ln['v']:.1f}", round(ln["z"], 1), round(ln["depth_mm"], 1),
             round(ln["len_mm"]), len(ln["baffles"])] for c in r["circuits"] for ln in c["lines"]]


def formulas(r) -> list:
    """Every calculation with its formula, the numbers of this part and its source."""
    R, b, n = r["rules"], r["base"], r["new"]
    c = max(r["circuits"], key=lambda x: x["pressure_bar"])
    s = r["sides"]["cavity"]
    q = b["heat_kj"] * 1000 * R["water_heat_share"] * b["share"]["cavity"] / (b["area_m2"] * n["cycle_s"])
    cs = [x["dt_c"] for x in r["circuits"] if x["side"] == "cavity"]
    dt = sum(cs) / len(cs)
    no = f"circuit {c['no']}"
    return [
        ["Heat of one shot", "weight × (cp × (melt − ejection temperature) + latent heat)", f"{b['heat_kj']:.1f} kJ", "Master data → Mould systems, heat_kj"],
        ["Heat the water takes", "heat ÷ cycle × coolant share", f"{b['heat_kj']:.1f} ÷ {n['cycle_s']:.1f} × {R['water_heat_share']:g} = {n['heat_kw']:.2f} kW", "Mould systems, heat_kw; Design rules water_heat_share"],
        [f"Water speed, {no}", "v = Q ÷ (π d² ÷ 4)", f"{c['flow_l_min']:g} L/min in Ø{c['d_mm']:g} mm = {c['velocity_m_s']:.3f} m/s", "Continuity"],
        [f"Reynolds number, {no}", "Re = v × d ÷ ν", f"{c['velocity_m_s']:.3f} × {c['d_mm'] / 1000:g} ÷ {R['coolant_visc_mm2_s']:g}e-6 = {c['reynolds']:,.0f}", "Design rules coolant_visc_mm2_s, reynolds_min"],
        [f"Pressure drop, {no}", "Δp = f × L ÷ d × ρ v² ÷ 2 × (1 + fittings); f = 0.316 ÷ Re^0.25", f"f {c['friction']:.4f}, L {c['len_mm']:.0f} mm = {c['pressure_bar']:.3f} bar", "Blasius; Design rules fittings_loss_pct"],
        [f"Water temperature rise, {no}", "ΔT = P ÷ (cp × ρ × Q)", f"{c['heat_kw']:.3f} kW ÷ ({R['coolant_cp_kj_kgk']:g} × {c['flow_l_min']:g} ÷ 60) = {c['dt_c']:.2f} °C", "Heat balance; Design rules cl_dt_ok_c"],
        ["Heat transfer to the water", "h = 0.023 Re^0.8 Pr^0.4 × k ÷ d", f"cavity side {s['h']:,.0f} W/m²K", "Dittus-Boelter; Design rules cl_water_*"],
        ["Steel between part and lines, cavity side", "R = w × ln(2w ÷ πd × sinh(2πz ÷ w)) ÷ (2πk) + w ÷ (h π d)", f"d {s['d_mm']:g}, z {s['real_depth_mm']:.1f}, w {s['real_gap_mm']:.1f} mm = {s['r'] * 1e4:.2f} cm²K/W", "Row of holes in a half space (Holman, Heat Transfer, conduction shape factors)"],
        ["Steel temperature, cavity side", "T = water in + rise ÷ 2 + heat flow × R", f"{s['water_in_c']:g} + {dt:.2f} ÷ 2 + {q:,.0f} × {s['r']:.6f} = {n['cavity_c']:.1f} °C", "Average over the cycle"],
        ["Cooling time", "t = t(simulation) × ln(k (Tm − Tw) ÷ (Te − Tw)) ÷ ln(k (Tm − T0) ÷ (Te − T0))", f"{b['cooling_s']:.2f} s at T0 {b['mould_c']:g} °C → {n['cooling_s']:.2f} s at Tw {n['mould_c']:.1f} °C", f"Plate cooling equation of the software; {r['source']}"],
        ["Cycle", "cooling + filling, holding, opening", f"{n['cooling_s']:.2f} + {b['other_s']:.2f} = {n['cycle_s']:.2f} s", r["source"]],
    ]


def xlsx(part_id: int) -> tuple[bytes, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    r = _need(part_id)
    wb = Workbook()

    def sheet(title, head, rows, widths, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(head)
        for x in rows:
            ws.append(x)
        for c in ws[1]:
            c.font = Font(bold=True)
        for i, w in enumerate(widths):
            ws.column_dimensions["ABCDEFGHIJKLMNOP"[i]].width = w
    sheet("Lines", HEAD, line_rows(r), [9, 8, 10, 8, 20, 14, 20, 20, 10], True)
    sheet("Circuits", ["Circuit", "Side", "Used for", "Lines", "Length, mm", "Flow, L/min", "Water in, °C", "Reynolds", "Pressure drop, bar", "Water rise, °C", "Result", "Reason"],
          [[c["no"], c["side"], c["role"], len(c["lines"]), round(c["len_mm"]), c["flow_l_min"], c["water_in_c"], round(c["reynolds"]), round(c["pressure_bar"], 3), round(c["dt_c"], 2), c["status"],
            " ".join(c["why"])] for c in r["circuits"]], [9, 10, 18, 8, 12, 12, 13, 12, 18, 14, 9, 60])
    sheet("Baffles", ["Circuit", "Line", "Kind", "x, mm", "y, mm", "From z, mm", "To z, mm", "Height, mm"],
          [[c["no"], ln["no"], b["kind"], round(b["x"], 1), round(b["y"], 1), round(b["z0"], 1), round(b["z1"], 1), round(b["h_mm"], 1)] for c in r["circuits"] for ln in c["lines"] for b in ln["baffles"]],
          [9, 8, 12, 10, 10, 12, 12, 12])
    sheet("Local cooling", ["x, mm", "y, mm", "z, mm", "Side", "Cooling", "Reason", "Note"], [[*s["at"], s["side"], KINDS[s["kind"]], s["why"], s["note"]] for s in r["local"]], [10, 10, 10, 10, 26, 60, 50])
    m = r["money"]
    sheet("How it is made and cost", ["Step", "How", "Quantity", "Machine", "Hours", "Cost, INR", "Note"],
          [[x["step"], x["how"], x["qty"], x["machine"], round(x["hours"], 2), None if x["inr"] is None else round(x["inr"], 2), x["blank"]] for x in r["making"]]
          + [["Direct cost of the cooling lines", "", None, "", None, round(m.get("direct_inr") or 0, 2), ""],
             ["Added to the mould cost (with overhead, profit)", "", None, "", None, round(m.get("tool_add_inr") or 0, 2), ""]], [36, 70, 10, 22, 10, 16, 40])
    sheet("Clash check", ["Mould parts", "Result", "Detail"], [[c["group"], c["state"], c["text"]] for c in r["checks"]], [32, 14, 90])
    sheet("Formulas", ["Calculation", "Formula", "Numbers of this part", "Source"], formulas(r) + [["Note", NOT_MOLDFLOW, "", ""]], [38, 70, 60, 60])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"{r['part_code']}_cooling_lines.xlsx"


def _plan(r, side, width, height):
    """Plan view of one half: mould plate, part, lines with number, baffles, pins of clashes, inlets and outlets."""
    from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
    from reportlab.lib.colors import Color, HexColor
    dw = Drawing(width, height)
    L, W = r["base_mm"]
    k = min((width - 60) / (L + 120), (height - 40) / (W + 120))
    X, Y = (lambda x: width / 2 + x * k), (lambda y: height / 2 - 6 + y * k)
    ink, grey = HexColor("#0E1A2C"), HexColor("#9AA5B1")
    dw.add(Rect(X(-L / 2), Y(-W / 2), L * k, W * k, fillColor=HexColor("#F5F7FA"), strokeColor=grey, strokeWidth=0.8))
    (x0, y0, _), (x1, y1, _) = r["part_box"]
    for c in r["cells"]:
        dw.add(Rect(X(c[0] + x0), Y(c[1] + y0), (x1 - x0) * k, (y1 - y0) * k, fillColor=HexColor("#E3E8EE"), strokeColor=grey, strokeWidth=0.6))
    col = Color(*COLOURS[side])
    for c in r["circuits"]:
        if c["side"] != side:
            continue
        u = 1 if c["across"] == "x" else 0
        for i, ln in enumerate(c["lines"]):
            dw.add(Line(X(ln["a"][0]), Y(ln["a"][1]), X(ln["b"][0]), Y(ln["b"][1]), strokeColor=col, strokeWidth=max(c["d_mm"] * k, 1.2)))
            if i:
                p, e = c["lines"][i - 1], "b" if i % 2 else "a"
                off = [0, 0]
                off[u] = -10 if e == "a" else -c["d_mm"] / 2
                dw.add(Line(X(p[e][0] + off[0]), Y(p[e][1] + off[1]), X(ln[e][0] + off[0]), Y(ln[e][1] + off[1]), strokeColor=col, strokeWidth=1.2,
                            strokeDashArray=[3, 2] if e == "a" else None))
            lx, ly = X(ln["b"][0]) + (4 if u == 0 else -5), Y(ln["b"][1]) + (-2.5 if u == 0 else 4)
            dw.add(String(lx, ly, f"{ln['no']}  {c['across']} {ln['v']:.0f}", fontSize=6, fillColor=ink))
            for b in ln["baffles"]:
                dw.add(Circle(X(b["x"]), Y(b["y"]), max(r["rules"]["cl_baffle_d_mm"] * k / 2, 1.8), fillColor=Color(*COLOURS["baffle"]), strokeColor=HexColor("#FFFFFF"), strokeWidth=0.4))
        for what, p in (("IN", c["in"]), ("OUT", c["out"])):
            left = p[u] < 0
            q = [X(p[0]), Y(p[1])]
            q[u] += (-26 if u == 0 else -10) if left else 6
            dw.add(String(q[0], q[1] - 2, f"{what} {c['no']}", fontSize=6, fillColor=ink))
    for s in r["local"]:
        dw.add(Circle(X(s["mould_at"][0]), Y(s["mould_at"][1]), 5, fillColor=None, strokeColor=Color(*COLOURS["spot"]), strokeWidth=1.6))
    for g in r["gates"]:
        dw.add(Circle(X(g[0]), Y(g[1]), 3, fillColor=ink, strokeColor=ink))
    dw.add(String(4, height - 10, f"{'Cavity side (fixed half)' if side == 'cavity' else 'Core side (moving half)'}: mould plate {L:.0f} × {W:.0f} mm, sizes from the mould centre",
                  fontSize=8, fillColor=ink, fontName="Helvetica-Bold"))
    return dw


def pdf(part_id: int) -> tuple[bytes, str]:
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .design_analysis import _esc
    from .drawings import _doc, _styles
    r = _need(part_id)
    theme, _ss, st = _styles()

    def table(head, rows, widths):
        t = Table([[Paragraph(f"<b>{_esc(str(h))}</b>", st["c"]) for h in head]] + [[Paragraph(_esc(str(x)), st["c"]) for x in row] for row in rows],
                  colWidths=[w * mm for w in widths], repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
        return t

    def head(t):
        return [Spacer(1, 3 * mm), Paragraph(f"<b>{_esc(t)}</b>", st["c"]), Spacer(1, 1 * mm)]
    n = r["new"]
    story = []
    for side in SIDES:
        story += [drawing_style.pdf_header(st, "COOLING LINES", f"{r['part_code']} · rev {r['rev']}"), Spacer(1, 2 * mm), _plan(r, side, 390 * mm, 205 * mm),
                  Paragraph("Full line = drilled. Dashed = hose at the plate edge. Purple dot = baffle. Orange ring = hot spot. Black dot = hot runner gate.", st["n"]), PageBreak()]
    story += [drawing_style.pdf_header(st, "COOLING LINES: SIZES AND RESULTS", f"{r['part_code']} · rev {r['rev']}")]
    story += head("Lines (positions from the mould centre; z from the parting plane)") + [table(HEAD, line_rows(r), [18, 16, 20, 16, 44, 32, 44, 40, 20])]
    story += head("Circuits") + [table(["Circuit", "Side", "Used for", "Length, mm", "Flow, L/min", "Water in, °C", "Reynolds", "Pressure, bar", "Rise, °C", "Result", "Reason"],
              [[c["no"], c["side"], c["role"], f"{c['len_mm']:.0f}", f"{c['flow_l_min']:g}", f"{c['water_in_c']:g}", f"{c['reynolds']:,.0f}", f"{c['pressure_bar']:.2f}", f"{c['dt_c']:.2f}", c["status"], " ".join(c["why"])]
               for c in r["circuits"]], [18, 20, 34, 26, 26, 28, 26, 30, 22, 20, 130])]
    story += head("Local cooling") + ([table(["x, y, z, mm", "Cooling", "Reason", "Note"], [[", ".join(f"{x:g}" for x in s["at"]), KINDS[s["kind"]], s["why"], s["note"]] for s in r["local"]], [50, 60, 140, 110])]
                                      if r["local"] else [Paragraph(f"No hot spot found. Source: {_esc(r['spot_source'])}.", st["n"])])
    story += head("Clash check") + [table(["Mould parts", "Result", "Detail"], [[c["group"], c["state"], c["text"]] for c in r["checks"]], [70, 30, 260])]
    story += head("How the lines are made and what they cost") + [table(["Step", "How", "Quantity", "Machine", "Hours", "INR"],
              [[x["step"], x["how"], x["qty"], x["machine"], f"{x['hours']:.1f}" if x["hours"] else "", x["blank"] if x["inr"] is None else f"{x['inr']:,.0f}"] for x in r["making"]], [62, 150, 22, 44, 20, 62])]
    if r["money"].get("tool_add_inr") is not None:
        story.append(Paragraph(_esc(f"Added to the mould cost with overhead and profit: INR {r['money']['tool_add_inr']:,.0f}."), st["n"]))
    story += head("Result") + [table(["", "Cooling, s", "Cycle, s", "Cavity side, °C", "Core side, °C", "Heat, kW"],
              [[name, f"{x['cooling_s']:.1f}", f"{x['cycle_s']:.1f}", f"{x['cavity_c']:.0f}", f"{x['core_c']:.0f}", f"{x['heat_kw']:.2f}"] for name, x in
               (("Cooling of the mould today", r["today"]), ("New layout", n), ("New layout and thick areas cored out", r["cored"])) if x], [90, 30, 30, 40, 40, 30]),
              Paragraph(_esc(r["halves_risk"]["text"]), st["n"])]
    story += head("Formulas and sources") + [table(["Calculation", "Formula", "Numbers of this part", "Source"], formulas(r), [66, 100, 110, 100])]
    story += [Spacer(1, 3 * mm)] + [Paragraph(_esc(w), st["n"]) for w in r["warnings"]] + [Paragraph(f"<b>{_esc(NOT_MOLDFLOW)}</b>", st["n"])]
    buf = io.BytesIO()
    _doc(buf, f"{r['part_code']} cooling lines").build(story)
    return buf.getvalue(), f"{r['part_code']}_cooling_lines.pdf"
