"""Detailed 3D tool design (roadmap stage 27): every die stage as an assembly with every part modelled.

    inputs      the flat pattern of the part (unfold.py: real outline, holes, bend lines), the die of the stage from the
                tool cost (die set, die plate size, force, press, BOM lines with grade / make / standard part), the
                Design rules and Sizing rules of Mould & die database (clearances, fits, plate, pillar, screw sizes)
    blanking    die plate with the blank outline as the opening (die = part size), punch = outline − clearance,
                stock guides for the strip, fixed stripper, backing plates, punch holder, shoes, pillars, bushes
    piercing    die plate with every hole + clearance, a punch per hole (round holes: standard punches with a head),
                nest plate locating the blank, fixed stripper
    bending     V-die block (opening, angle with overbend) and punch blade with the part's inside radius, gauge pins
    progressive one die plate with the piercing and blanking stations at the strip pitch (forming stations: to be
                added by the die designer, listed in the notes)
    every part  a solid with its local origin at its lower-left-bottom corner (the datum of its detail drawing),
                its holes (kind, size, fit) for the hole table, material and hardness, quantity and positions

The result is a first-cut design made by rules for the die designer to check and complete; every number comes
from master data, nothing is fixed here.
"""

from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass, field

import cadquery as cq
from shapely.geometry import Point, Polygon

from . import station_plan

COLORS = {"shoe": (0.55, 0.6, 0.66), "plate": (0.35, 0.55, 0.8), "hard": (0.85, 0.45, 0.2), "std": (0.85, 0.75, 0.2),
          "ref": (0.2, 0.75, 0.35), "screw": (0.25, 0.25, 0.25)}


class DesignError(ValueError):
    pass


@dataclass
class Comp:
    name: str
    shape: cq.Shape
    locs: list
    kind: str = "made"                 # made | std | ref (workpiece, not in the BOM)
    material: str = ""
    hardness: str = ""
    make: str = ""
    std: str = ""                      # standard part description / catalogue number
    notes: list = field(default_factory=list)
    holes: list = field(default_factory=list)      # {x, y, d, kind, label, depth}
    openings: list = field(default_factory=list)   # {pts, label, tol}
    size: tuple = (0, 0, 0)
    color: str = "plate"
    drawing: str = "plate"             # plate | solid | none
    no: str = ""
    plate: object = None               # the Plate it was made from (see refresh)

    @property
    def qty(self) -> int:
        return len(self.locs)


def refresh(comps: list) -> None:
    """Every plate made of a Plate gets the holes and pockets added after it was listed (stage 74c: the stop-pin hole and
    the forming-station pocket were missing from the die plate)."""
    for c in comps:
        if c.plate is not None:
            c.shape = c.plate.wp.val()
            c.plate = None


# ---------- geometry helpers ----------

def _box(L, W, H):
    return cq.Workplane("XY").box(L, W, H, centered=False)


def _circle_of(pts):
    """(cx, cy, r) when a closed polyline is a circle (within 1 %), else None."""
    p = Polygon(pts)
    if p.area <= 0 or len(pts) < 12:        # a rectangle's corners are also all at one distance from its centre
        return None
    c = p.centroid
    rs = [math.hypot(x - c.x, y - c.y) for x, y in pts]
    r = sum(rs) / len(rs)
    return (c.x, c.y, r) if r > 0 and max(abs(x - r) for x in rs) < 0.01 * r + 0.01 else None


def _ring(pts, tol: float = 1e-3) -> list:
    """Stage 77r: an outline as an open list of (x, y) for a CAD profile, without points closer than tol to the one before
    (and without the closing point). Two such points make an edge of length ~0, which OpenCascade cannot build ("BRepAdaptor_Curve::
    No geometry" - RF220CRLRL002's punch outline had two points 6e-14 mm apart from the shapely union of its section faces)."""
    out = []
    for p in pts:
        q = (float(p[0]), float(p[1]))
        if not out or abs(q[0] - out[-1][0]) > tol or abs(q[1] - out[-1][1]) > tol:
            out.append(q)
    while len(out) > 1 and abs(out[0][0] - out[-1][0]) <= tol and abs(out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


def _prism(pts, z0, h):
    circ = _circle_of(pts)
    if circ:
        cx, cy, r = circ
        return cq.Workplane("XY").workplane(offset=z0).center(cx, cy).circle(r).extrude(h)
    return cq.Workplane("XY").workplane(offset=z0).polyline(_ring(pts)).close().extrude(h)


def _offset(pts, d):
    """Polygon grown (d > 0) or shrunk (d < 0) by d with sharp corners kept."""
    p = Polygon(pts).buffer(d, join_style=2, mitre_limit=5)
    if p.geom_type != "Polygon":
        p = max(p.geoms, key=lambda g: g.area)
    return [list(c) for c in p.exterior.coords]


def _move(pts, dx, dy):
    return [[x + dx, y + dy] for x, y in pts]


class Plate:
    """A plate with its holes and openings, origin at its lower-left-bottom corner. Holes and openings are collected and
    cut in one go (one boolean for all of them: fast on large plates with many holes)."""

    def __init__(self, L, W, H):
        self.L, self.W, self.H = L, W, H
        self._wp = _box(L, W, H)
        self._pending = []
        self.holes, self.openings = [], []

    @property
    def wp(self):
        if self._pending:
            tools = [t.val() if hasattr(t, "val") else t for t in self._pending]
            self._wp = cq.Workplane("XY").newObject([self._wp.val().cut(*tools)])     # one boolean, tools may overlap
            self._pending = []
        return self._wp

    @wp.setter
    def wp(self, value):
        self._pending = []
        self._wp = value

    def _cut(self, tool):
        self._pending.append(tool)

    def hole(self, x, y, d, kind="thru", label="", depth=None, from_top=True, cb_d=None, cb_h=None):
        h = depth or self.H
        z0 = self.H - h if from_top else 0
        self._cut(cq.Workplane("XY").workplane(offset=z0 - 0.01).center(x, y).circle(d / 2).extrude(h + 0.02))
        if cb_d:
            z1 = self.H - cb_h if from_top else 0
            self._cut(cq.Workplane("XY").workplane(offset=z1 - 0.01).center(x, y).circle(cb_d / 2).extrude(cb_h + 0.02))
            label = f"{label}: Ø{d:g} thru, counterbore Ø{cb_d:g} × {cb_h:g}" + ("" if from_top else " from below")
        self.holes.append({"x": round(x, 3), "y": round(y, 3), "d": round(d, 3), "kind": kind, "label": label,
                           "depth": None if depth is None else round(depth, 2), "top": from_top, "cb_d": cb_d, "cb_h": cb_h})

    def pocket(self, pts, depth, label, tol=""):
        """A blind pocket from the top face (e.g. the head of a profile punch)."""
        self._cut(_prism(pts, self.H - depth, depth + 0.02))
        self.openings.append({"pts": [[round(x, 3), round(y, 3)] for x, y in pts], "label": f"{label}, {depth:g} deep from the top",
                              "tol": tol})

    def opening(self, pts, label, tol=""):
        self._cut(_prism(pts, -0.01, self.H + 0.02))
        self.openings.append({"pts": [[round(x, 3), round(y, 3)] for x, y in pts], "label": label, "tol": tol})

    def comp(self, name, locs, live=False, **k) -> Comp:
        c = Comp(name, self.wp.val(), locs, holes=self.holes, openings=self.openings, size=(self.L, self.W, self.H), **k)
        if live:                        # holes / pockets added later (stop pin, forming station) are cut by refresh()
            c.plate = self
        return c


# ---------- rules ----------

class Rules:
    def __init__(self, part_type: str):
        from . import mould_db
        self.design = mould_db.design_rules(part_type)
        self.sizing = mould_db.sizing_rules(part_type)
        self.steels = {r["code"]: r for r in mould_db.tables()["tool_materials"]}
        self.is_example = any(r["is_example"] for r in self.design.values())

    def __call__(self, name, default=None):
        r = self.design.get(name) or self.sizing.get(name)
        if r is None or r.get("value") in (None, ""):
            if default is None:
                raise DesignError(f"Mould & die database → Design rules has no '{name}'.")
            return default
        return float(r["value"])

    def text(self, name, default=""):
        r = self.design.get(name)
        return (r or {}).get("text") or default

    def hardness(self, grade):
        return (self.steels.get(grade) or {}).get("hardness") or ""


def _rect(u0, u1, v0, v1, orient):
    """Closed rectangle; u along the bend line, v across it (orient 'x': u = x)."""
    u0, u1, v0, v1 = min(u0, u1), max(u0, u1), min(v0, v1), max(v0, v1)
    pts = [(u0, v0), (u1, v0), (u1, v1), (u0, v1), (u0, v0)]
    return [[u, v] if orient == "x" else [v, u] for u, v in pts]


def _pts_of(poly):
    return [[round(x, 4), round(y, 4)] for x, y in poly.exterior.coords]


def _pieces(geom, min_area=1.0):
    gs = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    return [g for g in gs if g.geom_type == "Polygon" and g.area > min_area]


def _wipe_station(k: dict, x_st: float, bend_ids: list, later: list, no: int) -> tuple[list, list]:
    """One wipe-forming station (stage 75) at x_st: per bend a hardened die steel under the web (bend edge with the inside
    radius), a wiping punch that pushes the flange down past it, a spring-loaded pressure pad that clamps the web first,
    and the relief for the flange (through the die plate, backing plate and, for a long flange, the bottom shoe) here and
    at every later station. Returns (components, notes)."""
    rules, t, fl = k["rules"], k["t"], k["flanges"]
    DL, DW, SL, SW = k["DL"], k["DW"], k["SL"], k["SW"]
    gap = rules("stripper_opening_mm")
    wc = rules("wipe_clearance_pct") / 100
    comps, notes, pads = [], [], []
    deep = k["DH"] + k["back_h"]
    for i in bend_ids:
        f = next(r for r in fl if r["i"] == i)
        o = f["orient"]
        b = k["fp"]["bends"][i]
        du, dv = (k["ox"] + x_st, k["oy"]) if o == "x" else (k["oy"], k["ox"] + x_st)
        at, s = f["at"] + dv, f["side"]
        u0, u1 = f["span"][0] + du, f["span"][1] + du
        r_in, dev, Lf = f["radius_mm"], float(b.get("developed_mm") or 0), f["length_mm"]
        v_e = at - s * dev / 2                                 # die edge: start of the bend zone on the web side
        v_face = v_e + s * (r_in + t * (1 + wc))               # wiping punch face: inside radius + t + wiping clearance
        room = Lf + k["edge"] + dev / 2 - (r_in + t * (1 + wc))  # the wiper stays inside the strip (clear of the stock guide)
        ww = max(min(rules("wiper_w_mm"), room), rules("wiper_w_min_mm"))
        ds_w = rules("forming_steel_w_mm")
        steel = _rect(u0, u1, v_e - s * ds_w, v_e, o)
        wiper = _rect(u0, u1, v_face, v_face + s * ww, o)
        for x_k, ko in k.get("keep_out") or []:                 # stage 77c: relieved round the cut-off punch at this station
            if abs(x_k - x_st) < 1e-6 and Polygon(wiper).intersects(ko):
                rest = max(_pieces(Polygon(wiper).difference(ko)), key=lambda g_: g_.area, default=None)
                if rest is not None:
                    wiper = _pts_of(rest)
        relief = _rect(u0 - gap, u1 + gap, v_e, max(v_e + s * (Lf + dev / 2 + gap), v_face + s * (ww + gap), key=lambda v: s * v), o)
        lift = Lf - dev / 2 + r_in + t                         # depth of the formed flange below the die top
        k["dp"].opening(_move(steel, DL / 2, DW / 2), f"Pocket for the forming die steel (bend {i + 1})", rules.text("fit_insert", "H7"))
        for pl, (ox_, oy_), lab in ((k["dp"], (DL, DW), "die plate"), (k["bp"], (DL, DW), "backing plate")):
            pl.opening(_move(relief, ox_ / 2, oy_ / 2), f"Flange relief (bend {i + 1}): the flange swings down here")
        if lift + gap > deep:
            k["bshoe"].opening(_move(relief, SL / 2, SW / 2), f"Flange relief (bend {i + 1}) through the bottom shoe")
            if lift + gap > deep + k["shoe_h"]:
                notes.append(f"Bend {i + 1}: the {lift:.0f} mm flange goes below the bottom shoe: the press bolster needs an "
                             "opening under it (or bend it up with a cam).")
        # the formed flange travels on to the cut-off: a channel (bend line along the feed) or a pocket at each later station
        wall = lambda d_: _rect(u0 - gap, u1 + gap, v_e, v_e + s * (r_in + t * (1 + wc) + gap), o) if o == "x" else \
            _rect(u0 - gap, u1 + gap, v_e + d_, v_e + d_ + s * (r_in + t * (1 + wc) + gap), o)
        if later:
            if o == "x":
                ch = _rect(u0 - gap, DL / 2 + 1, v_e, v_e + s * (r_in + t * (1 + wc) + gap), "x")
                chans = [ch]
            else:
                chans = [wall(xl - x_st) for xl in later]
            for c_ in chans:
                k["dp"].opening(_move(c_, DL / 2, DW / 2), f"Channel for the formed flange (bend {i + 1})")
                k["bp"].opening(_move(c_, DL / 2, DW / 2), f"Channel for the formed flange (bend {i + 1})")
                if lift + gap > deep:
                    k["bshoe"].opening(_move(c_, SL / 2, SW / 2), f"Channel for the formed flange (bend {i + 1})")
        sm, sh = _mat(rules, _line(k["lines"], "Forming die steel", "Bending die", "Die plate"), k["die_mat"])
        sp_ = Polygon(steel)
        x0, y0 = sp_.bounds[0], sp_.bounds[1]
        blk = _prism(_move(steel, -x0, -y0), 0, k["DH"])
        comps.append(Comp(f"Forming die steel (bend {i + 1})", blk.val(), [(x0, y0, k["z_die"])], material=sm, hardness=sh, color="hard",
                          size=(sp_.bounds[2] - x0, sp_.bounds[3] - y0, k["DH"]), drawing="solid",
                          notes=[f"Bend edge radius R{r_in:g} = inside radius of the part; {f['angle_deg']:g}° bend",
                                 "Pocketed in the die plate, on the backing plate; 2 screws from below + 2 dowels",
                                 rules.text("heat_treat_note"), f"Working faces {rules.text('finish_working')}"]))
        z_tip = k["die_top"] - lift - 1
        wl = k["z_pback"] - z_tip
        wp_ = Polygon(wiper)
        x0, y0 = wp_.bounds[0], wp_.bounds[1]
        body = _prism(_move(wiper, -x0, -y0), 0, wl)
        k["hp"].opening(_move(wiper, DL / 2, DW / 2), f"Wiping punch seat (bend {i + 1})", rules.text("fit_punch"))
        k["st"].opening(_move(_offset(wiper, gap), DL / 2, DW / 2), f"Wiping punch opening + gap (bend {i + 1})")
        wm, wh = _mat(rules, _line(k["lines"], "Bending punch"), k["die_mat"])
        comps.append(Comp(f"Wiping punch (bend {i + 1})", body.val(), [(x0, y0, z_tip)], material=wm, hardness=wh, color="hard",
                          size=(wp_.bounds[2] - x0, wp_.bounds[3] - y0, wl), drawing="solid",
                          notes=[f"Face {r_in + t * (1 + wc):.2f} mm from the die edge = R{r_in:g} + t × (1 + {wc * 100:g} %)",
                                 f"Wipes the {Lf:.1f} mm flange down {lift:.1f} mm: tip {lift + 1:.1f} mm below the die top",
                                 "Held in the punch holder seat, backed by the punch backing plate; 2 screws + 2 dowels",
                                 rules.text("heat_treat_note")]))
        web_room = max(abs(v - v_e) for v in (k["web"].bounds[1], k["web"].bounds[3])) if o == "x" else \
            max(abs(v - v_e) for v in (k["web"].bounds[0] + x_st, k["web"].bounds[2] + x_st))
        pw = max(min(rules("pad_w_mm"), web_room - gap), rules("wiper_w_min_mm"))
        pads.append(Polygon(_rect(u0, u1, v_e - s * 0.5, v_e - s * (0.5 + pw), o)))
        notes.append(f"Station {no}: bend {i + 1} wiped down {lift:.1f} mm (flange {Lf:.1f} mm, R{r_in:g})"
                     + ("" if not later else "; bend line along the feed: the formed flange runs in a channel to the cut-off"
                        if o == "x" else "; bend line across the feed: strip lifters lift the strip clear of the pockets"))
    # pressure pad(s): clamp the web on the die steel before the wiper touches the flange
    from shapely.ops import unary_union
    sod, sl_ = rules("spring_od_mm"), rules("spring_len_mm")
    pad_bot = k["die_top"] + t
    # pad top above the fixed stripper: the springs stand free between the pad and the punch holder
    pad_top = max(k["z_pback"] - rules("spring_closed_factor") * sl_, pad_bot + rules("pad_h_min_mm"), k["z_str_top"] + 1)
    if k["z_pback"] - pad_top < 0.5 * sl_:
        notes.append(f"Station {no}: pad springs closed to {k['z_pback'] - pad_top:.1f} mm of {sl_:g} mm: use shorter springs or a "
                     "longer punch (Sizing rules → punch_len_mm).")
    pm, ph = _mat(rules, _line(k["lines"], "Pressure pad", "Stripper plate"), k["die_mat"])
    for n_, pad in enumerate(_pieces(unary_union(pads)), start=1):
        pts = _pts_of(pad)
        x0, y0, x1, y1 = pad.bounds
        comps.append(Comp(f"Pressure pad (station {no}" + (f", {n_})" if len(pads) > 1 else ")"),
                          _prism(_move(pts, -x0, -y0), 0, pad_top - pad_bot).val(), [(x0, y0, pad_bot)], material=pm, hardness=ph,
                          color="plate", size=(x1 - x0, y1 - y0, pad_top - pad_bot), drawing="solid",
                          notes=["Spring loaded: clamps the web on the die steel before the wiping punch touches the flange",
                                 "Retained by stripper bolts in the punch holder"]))
        k["st"].opening(_move(_offset(pts, gap), DL / 2, DW / 2), f"Pressure pad opening + gap (station {no})")
        long_ = (x1 - x0) >= (y1 - y0)
        c_ = pad.representative_point()
        span = (x1 - x0) if long_ else (y1 - y0)
        n_sp = max(min(int(rules("pad_springs")), int(span // (sod + 5))), 1)      # springs side by side, not touching
        spots = [(x0 + span * (j + 0.5) / n_sp, c_.y) if long_ else (c_.x, y0 + span * (j + 0.5) / n_sp) for j in range(n_sp)]
        spots = [p for p in spots if pad.buffer(-0.2 * sod).contains(Point(p))] or [(c_.x, c_.y)]
        for (x, y) in spots:
            k["hp"].hole(x + DL / 2, y + DW / 2, sod + 1, "thru", f"Ø{sod + 1:g} spring pocket (pressure pad)")
        comps.append(Comp(f"Die spring Ø{sod:g} × {sl_:g} (pad, station {no})",
                          cq.Workplane("XY").circle(sod / 2).circle(sod / 2 - 4).extrude(k["z_pback"] - pad_top).val(),
                          [(x, y, pad_top) for x, y in spots], kind="std", std=f"Die spring ISO 10243 Ø{sod:g} × {sl_:g}",
                          size=(sod, sod, sl_), color="std", drawing="none",
                          notes=[f"Closed length {k['z_pback'] - pad_top:.1f} mm of {sl_:g}"]))
    return comps, notes


def _round_up(x, step):
    return math.ceil(x / step - 1e-9) * step


def _pillar_d(rules, width):
    return _round_up(max(rules("pillar_d_min_mm"), width * rules("pillar_d_width_factor")), rules("pillar_d_step_mm"))


def _line(lines, *names):
    for n in names:
        for l in lines:
            if l["element"].lower().startswith(n.lower()):
                return l
    return {}


def _mat(rules, line, fallback=""):
    g = line.get("grade") or fallback
    return g, rules.hardness(g)


def _screw_len(grip, d):
    return _round_up(grip + 1.5 * d, 5)


# ---------- the die of one stage ----------

def die_design(part: dict, fp: dict, t: float, die: dict, lines: list, strip: dict | None = None) -> dict:
    """3D design of one die stage: {components, name, notes, stack, rules_are_examples}."""
    rules = Rules("sheet_metal")
    ops = set(die["ops"])
    base = die["base"]
    SL, SW = float(base["length_mm"]), float(base["width_mm"])
    if die.get("base_turned"):
        SL, SW = SW, SL
    shoe_h = float(base.get("clamp_plates_mm") or rules("die_plate_min_mm"))
    DL, DW, DH = (float(die["die_plate"][k]) for k in ("die_l", "die_w", "die_h"))
    c = rules("cut_clearance_pct") / 100 * t
    pd = _pillar_d(rules, SW)
    pe = rules("pillar_edge_factor") * pd
    sd, se, dd = rules("screw_d_mm"), rules("screw_edge_mm"), rules("dowel_d_mm")
    back_h, holder_h, strip_h = rules("backing_h_mm"), rules("punch_plate_h_mm"), rules("stripper_h_mm")
    pback_h = rules("punch_backing_h_mm")
    guide_h = max(6.0, rules("stock_guide_h_factor") * t)
    entry = rules("punch_entry_mm")
    gap = rules("nest_gap_mm")
    tol = {k: rules.text(k) for k in ("plate_thk_tol", "plate_flatness", "plate_parallelism", "position_tol", "fit_pillar",
                                      "fit_bush", "fit_dowel", "fit_punch", "punch_tol", "die_opening_tol", "finish_working",
                                      "finish_general", "heat_treat_note")}
    plate_notes = [f"Thickness {tol['plate_thk_tol']} mm", f"Flatness {tol['plate_flatness']}, parallelism {tol['plate_parallelism']}",
                   f"Ground faces {tol['finish_general']}"]
    hard_notes = [tol["heat_treat_note"], f"Working faces {tol['finish_working']}"]
    comps: list[Comp] = []
    notes = []
    # flat pattern placed with its centre at the die centre
    ox, oy = -fp["length_mm"] / 2, -fp["width_mm"] / 2
    outline = _move(fp["outline"], ox, oy)
    holes = [_move(h, ox, oy) for h in fp["holes"]]
    if "bend" in ops and not fp.get("bends") and not die.get("progressive"):
        raise DesignError("The flat pattern has no bend line for the bending die.")
    if ops & {"draw"}:
        notes.append("Drawing operation: punch, die ring and blank holder are sized in the tool cost only - model them from the part.")
    if ops & {"form"}:
        notes.append("Rib / bead forming (stage 77b): the rib forming punches, die inserts and pressure pad are sized in the tool "
                     "cost (BOM: Rib forming punch / die insert) from the rib area and height - shape them to the part's ribs.")

    # ----- die set: shoes, pillars, bushes -----
    pillars = [(-SL / 2 + pe, -SW / 2 + pe), (SL / 2 - pe, -SW / 2 + pe), (-SL / 2 + pe, SW / 2 - pe), (SL / 2 - pe, SW / 2 - pe)]
    px_, py_ = pillars[3]
    if px_ - pd / 2 < DL / 2 and py_ - pd / 2 < DW / 2:
        notes.append("Die plate runs into the guide pillars: choose a bigger die set.")
    bush_od, bush_len = rules("bush_od_factor") * pd, rules("bush_len_factor") * pd
    die_mat, die_hard = _mat(rules, _line(lines, "Die plate", "Bending die"), "")
    base_mat = base.get("material") or ""

    # stack heights (closed position, bottom of stroke)
    z_bshoe = 0.0
    z_back = shoe_h
    z_die = z_back + back_h
    die_top = z_die + DH
    # ----- lower half -----
    bshoe = Plate(SL, SW, shoe_h)
    for (x, y) in pillars:
        bshoe.hole(x + SL / 2, y + SW / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush', 'H7')} pillar seat")
    lower_screws = []
    # die plate + backing screwed and doweled to the bottom shoe
    dp = Plate(DL, DW, DH)
    bp = Plate(DL, DW, back_h)
    corners = [(se, se), (DL - se, se), (se, DW - se), (DL - se, DW - se)]
    dowels = [(se, DW / 2), (DL - se, DW / 2)]
    for (x, y) in corners:
        dp.hole(x, y, sd + 1, "cbore", f"M{sd:g}", cb_d=1.6 * sd + 1, cb_h=sd + 1)
        bp.hole(x, y, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        bshoe.hole(x - DL / 2 + SL / 2, y - DW / 2 + SW / 2, sd * 0.85, "tap", f"M{sd:g} tapped", depth=2 * sd)
        lower_screws.append((x - DL / 2, y - DW / 2))
    for (x, y) in dowels:
        for p in (dp, bp):
            p.hole(x, y, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel")
        bshoe.hole(x - DL / 2 + SL / 2, y - DW / 2 + SW / 2, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel", depth=1.5 * dd)
    # stripper (fixed) screws into the die plate: tapped holes in the die plate between the corner screws
    sx = [(DL / 2, se), (DL / 2, DW - se)]
    for (x, y) in sx:
        dp.hole(x, y, sd * 0.85, "tap", f"M{sd:g} tapped (stripper)", depth=2 * sd)
    relief = rules("slug_relief_mm")
    cut_open, punch_pts = [], []
    # stations (stage 75, station_plan): progressive = pierce (+ pilot holes in the carrier), notch (formed part: the scrap is
    # cut, the part stays on a tab to the carrier), idle, one wipe-forming station per bend group, cut-off (formed) or
    # blank-through (flat); a stage die has its one station at the die centre
    sp, y_c, y_car, carrier = None, 0.0, 0.0, 0.0
    edge = float((strip or {}).get("edge_mm") or max(2.0, 1.5 * t))
    bridge = float((strip or {}).get("bridge_mm") or max(1.5, 1.2 * t))
    forms, xs = [], [0.0]
    if die.get("progressive"):
        n_st = max(int(die.get("stations") or 1), 1)
        pitch = float(die.get("pitch") or fp["length_mm"])
        sp = station_plan.progressive(fp, die["ops"])
        sp = station_plan.progressive(fp, die["ops"], idle=max(n_st - sp["count"], 0))
        if sp["count"] != n_st:
            notes.append(f"Progressive die: the station plan has {sp['count']} stations, the strip layout {n_st:g}: designed with "
                         f"{sp['count']}.")
        n_st = sp["count"]
        xs = [-(n_st - 1) * pitch / 2 + i * pitch for i in range(n_st)]
        st_pierce, st_blank = xs[0], xs[-1]
        forms = [(xs[i], s_["bends"], s_["no"]) for i, s_ in enumerate(sp["stations"]) if "bend" in s_["ops"] and s_.get("bends")]
        st_notch = next((xs[i] for i, s_ in enumerate(sp["stations"]) if "notch" in s_["ops"]), None)
        carrier = float((strip or {}).get("carrier_mm") or 0)
        side = sp["carrier_side"] or -1
        y_c = side * carrier / 2                    # strip centre: the carrier band lies beyond the part on one side
        y_car = side * (fp["width_mm"] / 2 + edge + carrier / 2)
        if "bend" in ops and not forms:
            notes.append("Progressive die: the flat pattern has no bend lines, so the forming station is not designed: "
                         "load the 3D model with its bends (unfold).")
        if sp.get("flange_tab"):
            notes.append("Progressive die (stage 77c): the part is flanged on both strip sides, so it hangs on a tab at the free "
                         "edge of its carrier-side flange; that flange is formed at the last station after the tab is cut "
                         "(cut-off and form): the cut-off punch leads, the wiping punch is relieved round it, no pilot there.")
        elif sp["carrier_side"] == 0 and sp["formed"]:
            notes.append("Progressive die: the flat web reaches neither strip edge: the carrier tab crosses a flange - check "
                         "the strip layout (centre carrier).")
        notes.append("Progressive die stations: " + "; ".join(f"{s_['no']} {s_['name']}" for s_ in sp["stations"]) + ".")
    else:
        st_pierce = st_blank = 0.0
        if "bend" in ops and fp.get("bends"):
            forms = [(0.0, list(range(len(fp["bends"]))), 1)]
    formed = bool(sp and sp["formed"])
    flange_tab = bool(sp and sp.get("flange_tab"))
    keep_out, cut_lead = [], 0.0
    if ops & {"blank", "trim"} and not formed:
        o = _move(outline, st_blank, 0)
        dp.opening(_move(o, DL / 2, DW / 2), "Die opening = blank outline (wire cut)", tol["die_opening_tol"])
        cut_open.append(o)
        punch_pts.append(("blank", _offset(o, -c)))
    if "pierce" in ops:
        for h in holes:
            h = _move(h, st_pierce, 0)
            dp.opening(_move(_offset(h, c), DL / 2, DW / 2), "Piercing die opening = hole + clearance", tol["die_opening_tol"])
            cut_open.append(_offset(h, c))
            punch_pts.append(("pierce", h))
    # pilots (progressive): bullet-nose pins at every station after the first, so each stroke sets the strip on the pitch
    # before the punches cut (the stop pin only gives the first position). A flat part is piloted in its own round holes;
    # a formed part (it hangs on a tab after the notch) or a part without a round hole in pilot holes pierced in the carrier.
    pilots = []
    if sp:
        part_pilot = not formed and "pierce" in ops and any(_circle_of(h) for h in holes)
        if part_pilot:
            for h in holes:
                circ = _circle_of(h)
                if circ:
                    hx, hy, hr = circ
                    pdia = 2 * hr - 2 * rules("pilot_clearance_mm")
                    pilots += [(hx + x, hy, pdia) for x in xs[1:]]
        else:
            ph_d = float((strip or {}).get("pilot_dia_mm") or max(3.0, 2 * t))
            ring = [[st_pierce + ph_d / 2 * math.cos(2 * math.pi * j / 48), y_car + ph_d / 2 * math.sin(2 * math.pi * j / 48)]
                    for j in range(49)]
            dp.opening(_move(_offset(ring, c), DL / 2, DW / 2), "Pilot-hole piercing die opening = hole + clearance", tol["die_opening_tol"])
            cut_open.append(_offset(ring, c))
            punch_pts.append(("pierce", ring))
            # cut-off and form (stage 77c): the part leaves the carrier at the last station, so no pilot there
            pilots = [(x, y_car, ph_d - 2 * rules("pilot_clearance_mm")) for x in (xs[1:-1] if flange_tab else xs[1:])]
            lig = (carrier - ph_d) / 2
            if lig < rules("pilot_ligament_t_factor") * t:
                notes.append(f"Carrier {carrier:g} mm holds a Ø{ph_d:g} pilot hole with {lig:.2f} mm each side (less than "
                             f"{rules('pilot_ligament_t_factor'):g} × t): widen the carrier (Parameters → carrier_t_factor).")
        for (x, y, pdia) in pilots:
            dp.hole(x + DL / 2, y + DW / 2, pdia + 2 * rules("pilot_die_relief_mm"), "thru", "Pilot relief")
    # notch and cut-off (formed part): the scrap round the part is cut at the notch station, the part rides on a tab to the
    # carrier through the forming stations, and the cut-off punch cuts the tab at the last station
    tab = None
    if formed and st_notch is not None:
        from shapely.geometry import box as _sbox
        W2, L2 = fp["width_mm"] / 2, fp["length_mm"] / 2
        side = sp["carrier_side"] or -1
        web = station_plan.web(fp)
        yy = fp["width_mm"] if side > 0 else 0.0                    # the part edge on the carrier side
        # stage 77c: flanged on both strip sides, the tab sits on the free edge (tip) of the carrier-side flange
        holder = Polygon(fp["outline"]).buffer(0) if flange_tab else web
        band = holder.intersection(_sbox(-1e5, yy - 0.5, 1e5, yy + 0.5))
        if band.is_empty:
            band = web
        a0, a1 = band.bounds[0] + ox, band.bounds[2] + ox
        tw = min(station_plan.tab_width(t, rules), a1 - a0)
        tx = (a0 + a1) / 2
        tab = (tx, tw)
        y_in, y_out = side * W2, side * (W2 + edge)
        tab_poly = Polygon(_rect(tx + st_notch - tw / 2, tx + st_notch + tw / 2, y_in - side * 0.5, y_out + side * 0.01, "x"))
        cell = _sbox(st_notch - L2 - bridge, -W2 - edge, st_notch + L2, W2 + edge)
        scrap = cell.difference(Polygon(_move(outline, st_notch, 0))).difference(tab_poly)
        for pc in _pieces(scrap, 0.5):
            pts = _pts_of(pc)
            dp.opening(_move(_offset(pts, c), DL / 2, DW / 2), "Notching die opening = scrap + clearance", tol["die_opening_tol"])
            cut_open.append(_offset(pts, c))
            punch_pts.append(("notch", _offset(pts, -0.0)))
        if min(edge, bridge) < rules("notch_wall_t_factor") * t:
            notes.append(f"Notching punch wall {min(edge, bridge):.2f} mm (edge / bridge of the strip) is thinner than "
                         f"{rules('notch_wall_t_factor'):g} × t: widen the bridge or edge (Parameters → bridge_t_factor, edge_t_factor).")
        cut = _rect(tx + st_blank - tw / 2 - 1, tx + st_blank + tw / 2 + 1, y_in, y_out, "x")
        dp.opening(_move(_offset(cut, c), DL / 2, DW / 2), "Cut-off die opening = tab + clearance", tol["die_opening_tol"])
        cut_open.append(_offset(cut, c))
        punch_pts.append(("cutoff", cut))
        notes.append(f"Carrier tab {tw:.1f} mm wide on the {'lower' if side < 0 else 'upper'} strip edge; the cut-off punch cuts it "
                     "at the last station and the part slides off the die (chute).")
        if flange_tab:
            # the cut-off punch must cut through the tab before the wiping punch touches the flange: it leads the wiper by
            # the flange lift + t + 1.5 mm (a longer punch); the wiper is relieved round the cut-off punch + the stripper gap
            fl_ = station_plan.flanges(fp)
            lifts = [f["length_mm"] - float(fp["bends"][f["i"]].get("developed_mm") or 0) / 2 + f["radius_mm"] + t
                     for f in fl_ if f["i"] in sp["last_bends"]]
            cut_lead = max(lifts or [0.0]) + 1.5 + t
            keep_out.append((st_blank, Polygon(cut).buffer(rules("punch_head_extra_mm") / 2 + rules("stripper_opening_mm"),
                                                            join_style=2)))      # the punch head + the stripper gap
            notes.append(f"Cut-off and form: the cut-off punch is {cut_lead:.1f} mm longer than the cutting punches, so the tab is cut "
                         "before the wiping punch reaches the flange; the pad / ejector lifts the formed part out of the relief.")
    for o in cut_open:
        bp.opening(_move(_offset(o, relief), DL / 2, DW / 2), "Slug relief")
        bshoe.opening(_move(_offset(o, 2 * relief), SL / 2, SW / 2), "Slug escape")
    comps.append(dp.comp("Die plate", [(-DL / 2, -DW / 2, z_die)], live=True, material=die_mat, hardness=die_hard, color="hard",
                         notes=plate_notes + hard_notes + [f"Die opening {tol['die_opening_tol']} mm, land "
                                                           f"{rules('die_land_mm'):g} mm then {rules('die_relief_deg'):g}° relief",
                                                           f"Cutting clearance {c:.3f} mm per side ({rules('cut_clearance_pct'):g} % of t)"]))
    g, hd = _mat(rules, _line(lines, "Backing plate"), die_mat)
    comps.append(bp.comp("Backing plate (die)", [(-DL / 2, -DW / 2, z_back)], live=True, material=g, hardness=hd, color="hard",
                         notes=plate_notes + [tol["heat_treat_note"]]))
    # strip / blank location
    guide_line = _line(lines, "Stock guides")
    gm, gh = _mat(rules, guide_line, base_mat)
    if ops & {"blank", "trim"}:
        sw = float(die.get("strip_w")) if die.get("progressive") and die.get("strip_w") else fp["width_mm"] + 2 * edge
        gw = min(rules("stock_guide_w_mm"), max(5.0, DW / 2 - abs(y_c) - sw / 2 - gap))
        gp = Plate(DL, gw, guide_h)
        for x in (se, DL - se):
            gp.hole(x, gw / 2, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        comps.append(gp.comp("Stock guide", [(-DL / 2, y_c + sw / 2 + gap, die_top), (-DL / 2, y_c - (sw / 2 + gap) - gw, die_top)],
                             material=gm, hardness=gh, color="plate",
                             notes=plate_notes + [f"Strip width {sw:.2f} mm + {gap:g} mm gap per side"]))
        loc_note = f"strip {sw:.1f} mm wide between the stock guides"
        # stop pin: the web of the strip comes against it after each stroke (sets the pitch)
        spd = rules("gauge_pin_d_mm")
        xs_ = max(q[0] for q in outline) + (st_blank if die.get("progressive") else 0) + bridge + spd / 2
        if formed:
            notes.append("Formed part on a carrier: the pilots set the pitch; the first stroke uses a manual starting stop.")
        elif xs_ + spd / 2 < DL / 2 - 2:
            dp.hole(xs_ + DL / 2, DW / 2, spd, "fit", f"Ø{spd:g} {tol['fit_dowel']} stop pin", depth=1.5 * spd)
            comps.append(Comp(f"Stop pin Ø{spd:g}", cq.Workplane("XY").circle(spd / 2).extrude(1.5 * spd + guide_h - 0.5).val(),
                              [(xs_, 0.0, die_top - 1.5 * spd)], kind="std",
                              std=f"Stop pin ISO 8734 Ø{spd:g} m6 × {_round_up(1.5 * spd + guide_h - 0.5, 1):g}",
                              size=(spd, spd, 1.5 * spd + guide_h), color="std", drawing="none",
                              notes=["The strip web stops against it: sets the pitch"]))
        else:
            notes.append("No room for a stop pin on the die plate: use a finger stop or a pitch notch.")
    else:
        nest = Plate(DL, DW, guide_h)
        nest.opening(_move(_offset(outline, gap), DL / 2, DW / 2), "Nest pocket = blank + gap", f"+{gap:g} per side")
        for (x, y) in sx:
            nest.hole(x, y, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        comps.append(nest.comp("Nest plate", [(-DL / 2, -DW / 2, die_top)], material=gm, hardness=gh, color="plate",
                               notes=plate_notes))
        loc_note = "blank located in the nest plate"
    # fixed stripper on the guides / nest
    z_str = die_top + guide_h
    st = Plate(DL, DW, strip_h)
    for kind, pts in punch_pts:
        st.opening(_move(_offset(pts, rules("stripper_opening_mm")), DL / 2, DW / 2), "Punch opening + gap")
    for (x, y, pdia) in pilots:
        st.hole(x + DL / 2, y + DW / 2, pdia + 2 * rules("stripper_opening_mm"), "thru", "Pilot opening + gap")
    for (x, y) in sx:
        st.hole(x, y, sd + 1, "cbore", f"M{sd:g}", cb_d=1.6 * sd + 1, cb_h=sd + 1)
    sm, shd = _mat(rules, _line(lines, "Stripper plate"), base_mat)
    comps.append(st.comp("Stripper plate (fixed)", [(-DL / 2, -DW / 2, z_str)], live=True, material=sm, hardness=shd, color="plate",
                         notes=plate_notes + [f"Punch openings + {rules('stripper_opening_mm'):g} mm per side"]))
    # ----- upper half: punch holder, punch backing, top shoe -----
    plen = rules("punch_len_mm")
    need = holder_h + rules("closed_gap_min_mm") + strip_h + guide_h + entry
    if plen < need:
        notes.append(f"Punch length {plen:g} mm (Sizing rules) is short for this stack: made {need:g} mm.")
        plen = need
    z_ptip = die_top - entry
    z_holder = z_ptip + plen - holder_h
    z_pback = z_holder + holder_h
    z_tshoe = z_pback + pback_h
    hp = Plate(DL, DW, holder_h)
    pb = Plate(DL, DW, pback_h)
    ts = Plate(SL, SW, shoe_h)
    punches = []
    ph_extra = rules("punch_head_extra_mm")
    pm, phd = _mat(rules, _line(lines, "Blanking", "Piercing punch"), die_mat)
    for kind, pts in punch_pts:
        circ = _circle_of(pts)
        hp.opening(_move(pts, DL / 2, DW / 2), "Punch seat", tol["fit_punch"])
        if circ and kind == "pierce":
            cx, cy, r = circ
            hd = 2 * r + ph_extra
            hp.hole(cx + DL / 2, cy + DW / 2, 2 * r, "cbore", "punch head", cb_d=hd, cb_h=ph_extra * 1.5)
            punches.append(("round", cx, cy, r))
        else:
            head = _offset(pts, ph_extra / 2)
            hp.pocket(_move(head, DL / 2, DW / 2), ph_extra * 1.5, "Punch head seat", tol["fit_punch"])
            punches.append(("profile", pts, head, kind))
    for (x, y, pdia) in pilots:
        hp.hole(x + DL / 2, y + DW / 2, pdia, "cbore", "pilot head", cb_d=pdia + ph_extra, cb_h=ph_extra * 1.5)
    for (x, y) in corners:
        ts.hole(x - DL / 2 + SL / 2, y - DW / 2 + SW / 2, sd + 1, "cbore", f"M{sd:g}", cb_d=1.6 * sd + 1, cb_h=sd + 1)
        pb.hole(x, y, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        hp.hole(x, y, sd * 0.85, "tap", f"M{sd:g} tapped", depth=2 * sd, from_top=True)
    for (x, y) in dowels:
        for p in (hp, pb):
            p.hole(x, y, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel")
    for (x, y) in pillars:
        ts.hole(x + SL / 2, y + SW / 2, bush_od, "fit", f"Ø{bush_od:g} {rules.text('fit_bush', 'H7')} bush seat")
    hm, hhd = _mat(rules, _line(lines, "Punch holder"), base_mat)
    comps.append(hp.comp("Punch holder plate", [(-DL / 2, -DW / 2, z_holder)], live=True, material=hm, hardness=hhd, color="plate",
                         notes=plate_notes + [f"Punch seats {tol['fit_punch']}"]))
    g, hd = _mat(rules, _line(lines, "Backing plate"), die_mat)
    comps.append(pb.comp("Backing plate (punch)", [(-DL / 2, -DW / 2, z_pback)], material=g, hardness=hd, color="hard",
                         notes=plate_notes + [tol["heat_treat_note"]]))
    # punches
    pline = _line(lines, "Piercing punch")
    for p in punches:
        if p[0] == "round":
            _, cx, cy, r = p
            hd = 2 * r + ph_extra
            body = cq.Workplane("XY").circle(r).extrude(plen).union(
                cq.Workplane("XY").workplane(offset=plen - ph_extra * 1.5).circle(hd / 2).extrude(ph_extra * 1.5))
            std = " ".join(x for x in (pline.get("std_part") or "", pline.get("part_number") or "") if x)
            name = f"Piercing punch Ø{2 * r:.2f}"
            same = next((k for k in comps if k.name == name), None)
            if same:
                same.locs.append((cx, cy, z_ptip))
                continue
            comps.append(Comp(name, body.val(), [(cx, cy, z_ptip)], kind="std" if std else "made",
                              material=pline.get("grade") or pm, hardness=rules.hardness(pline.get("grade") or pm),
                              make=pline.get("make") or "", std=(std + f" - order Ø{2 * r:.2f} × {plen:g}") if std else "",
                              size=(hd, hd, plen), color="hard", drawing="solid",
                              notes=[f"Ø{2 * r:.3f} {tol['punch_tol']} (piercing: punch = hole size)", tol["heat_treat_note"]]))
        else:
            pts, head, pkind = p[1], p[2], p[3]
            x0, y0 = min(q[0] for q in head), min(q[1] for q in head)
            local, hlocal = _move(pts, -x0, -y0), _move(head, -x0, -y0)
            hh = ph_extra * 1.5
            ext = cut_lead if pkind == "cutoff" else 0.0             # stage 77c: a leading cut-off punch (cut-off and form)
            body = _prism(local, -ext, plen + ext).union(_prism(hlocal, plen - hh, hh))
            # a pilot through the punch or next to its head (the head is wider than the profile): hole + counterbore
            bpil = [(x - x0, y - y0, d_) for (x, y, d_) in pilots
                    if Polygon(head).buffer((d_ + ph_extra) / 2 + rules("stripper_opening_mm")).contains(Point(x, y))]
            for (lx, ly, d_) in bpil:          # a pilot through the blanking punch (blank station), head in a counterbore
                body = body.cut(cq.Workplane("XY").workplane(offset=-0.5).center(lx, ly)
                                .circle(d_ / 2 + rules("stripper_opening_mm")).extrude(plen + 1))
                body = body.cut(cq.Workplane("XY").workplane(offset=plen - hh).center(lx, ly)
                                .circle((d_ + ph_extra) / 2 + rules("stripper_opening_mm")).extrude(hh + 1))
            pname = {"blank": "Blanking punch", "notch": "Notching punch", "cutoff": "Cut-off punch"}.get(
                pkind, f"Piercing punch (profile) {max(q[0] for q in local):.1f} × {max(q[1] for q in local):.1f}")
            if pkind == "notch" and any(k_.name == pname for k_ in comps):
                pname += f" {sum(1 for k_ in comps if k_.name.startswith('Notching punch')) + 1}"
            comps.append(Comp(pname, body.val(), [(x0, y0, z_ptip)], material=pm, hardness=phd,
                              size=(max(q[0] for q in hlocal), max(q[1] for q in hlocal), plen + ext), color="hard", drawing="solid",
                              openings=[{"pts": local, "label": {"blank": "Punch profile = blank − clearance",
                                                                 "notch": "Punch profile = scrap round the part",
                                                                 "cutoff": "Punch profile = carrier tab"}.get(pkind, "Punch profile = hole size"),
                                         "tol": tol["punch_tol"]},
                                        {"pts": hlocal, "label": f"Head {ph_extra / 2:g} mm per side × {hh:g} (held in the punch holder)",
                                         "tol": tol["punch_tol"]}],
                              notes=[{"blank": f"Profile = blank outline − {c:.3f} mm per side, {tol['punch_tol']} mm",
                                      "notch": f"Profile = scrap round the part (punch = scrap size; die + {c:.3f} mm per side), "
                                               f"{tol['punch_tol']} mm",
                                      "cutoff": f"Profile = carrier tab (die + {c:.3f} mm per side), {tol['punch_tol']} mm"}.get(
                                     pkind, f"Profile = hole outline (piercing: punch = hole size), {tol['punch_tol']} mm"),
                                     f"Head {ph_extra / 2:g} mm per side × {hh:g} mm: held between the punch holder and the backing plate",
                                     tol["heat_treat_note"], f"Working faces {tol['finish_working']}"]
                              + ([f"{len(bpil)} pilot(s) pass through the punch"] if bpil else [])
                              + ([f"Leads the wiping punch: {ext:.1f} mm longer (cut-off and form)"] if ext else [])))
    if pilots:
        lead = rules("pilot_lead_t_factor") * t
        pl_len = plen + lead
        for pdia in sorted({round(d_, 3) for *_, d_ in pilots}):
            r_ = pdia / 2
            nose = min(r_, max(1.0, 1.5 * t))
            body = (cq.Workplane("XY").workplane(offset=nose).circle(r_).extrude(pl_len - nose)
                    .union(cq.Workplane("XY").add(cq.Solid.makeCone(max(r_ * 0.3, 0.3), r_, nose)))
                    .union(cq.Workplane("XY").workplane(offset=pl_len - ph_extra * 1.5).circle((pdia + ph_extra) / 2).extrude(ph_extra * 1.5)))
            locs = [(x, y, z_ptip - lead) for (x, y, d_) in pilots if round(d_, 3) == pdia]
            comps.append(Comp(f"Pilot Ø{pdia:.2f}", body.val(), locs, kind="made", material=pm, hardness=phd, size=(pdia + ph_extra, pdia + ph_extra, pl_len),
                              color="hard", drawing="solid",
                              notes=[f"Ø{pdia:.3f} = pierced hole − {2 * rules('pilot_clearance_mm'):g} mm, bullet nose; "
                                     f"tip {lead:.1f} mm below the punch faces: enters the strip before the punches cut",
                                     tol["heat_treat_note"]]))
    if forms:
        k = {"rules": rules, "t": t, "fp": fp, "flanges": station_plan.flanges(fp), "web": station_plan.web(fp), "DL": DL, "DW": DW,
             "SL": SL, "SW": SW, "DH": DH, "back_h": back_h, "shoe_h": shoe_h, "z_die": z_die, "die_top": die_top, "z_pback": z_pback, "edge": edge,
             "z_str_top": z_str + strip_h, "ox": ox, "oy": oy, "keep_out": keep_out, "dp": dp, "bp": bp, "bshoe": bshoe, "st": st, "hp": hp, "lines": lines, "die_mat": die_mat}
        for x_st, ids, no in forms:
            fc, fn = _wipe_station(k, x_st, ids, [x for x in xs if x > x_st + 1e-6], no)
            comps += fc
            notes += fn
    top_screws = [(x - DL / 2, y - DW / 2) for x, y in corners]
    # ----- shoes, pillars, bushes -----
    comps.insert(0, bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, z_bshoe)], material=base_mat, kind="made",
                               make=base.get("make") or "", color="shoe",
                               notes=plate_notes + [f"Part of die set {base.get('series', '')} {base.get('size_code', '')}"]))
    comps.insert(1, ts.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, z_tshoe)], material=base_mat, make=base.get("make") or "",
                            color="shoe", notes=plate_notes + [f"Part of die set {base.get('series', '')} {base.get('size_code', '')}"]))
    plen_p = z_tshoe + shoe_h - 5
    comps.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(plen_p).val(),
                      [(x, y, 0.0) for x, y in pillars], kind="std", make=base.get("make") or "",
                      std=f"Guide pillar Ø{pd:g} {tol['fit_pillar']} × {_round_up(plen_p, 5):g} (die set {base.get('series', '')} {base.get('size_code', '')})",
                      size=(pd, pd, plen_p), color="std", drawing="none", notes=[f"Ø{pd:g} {tol['fit_pillar']}"]))
    bush = cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(bush_len)
    comps.append(Comp(f"Guide bush Ø{pd:g}", bush.val(), [(x, y, z_tshoe + shoe_h - bush_len) for x, y in pillars], kind="std",
                      make=base.get("make") or "", std=f"Guide bush Ø{pd:g} {tol['fit_bush']} × OD {bush_od:g} × {bush_len:g}",
                      size=(bush_od, bush_od, bush_len), color="std", drawing="none"))
    # ----- screws and dowels (ISO 4762 / ISO 8734) -----
    def screw(d, L):
        hd, hh = 1.5 * d, d
        return cq.Workplane("XY").circle(d / 2).extrude(L).union(cq.Workplane("XY").workplane(offset=L).circle(hd / 2).extrude(hh)).val()
    sline = _line(lines, "Screws")
    if lower_screws:
        grip = DH - (sd + 1) + back_h
        L = _screw_len(grip, sd)
        comps.append(Comp(f"Socket head cap screw M{sd:g} × {L:g}", screw(sd, L),
                          [(x, y, z_die + DH - (sd + 1) - L) for x, y in lower_screws], kind="std", make=sline.get("make") or "",
                          std=f"ISO 4762 M{sd:g} × {L:g} - 12.9", size=(1.5 * sd, 1.5 * sd, L + sd), color="screw", drawing="none"))
        dl = _round_up(DH + back_h + 1.5 * dd - 2, 5)
        comps.append(Comp(f"Dowel pin Ø{dd:g} × {dl:g}", cq.Workplane("XY").circle(dd / 2).extrude(dl).val(),
                          [(x - DL / 2, y - DW / 2, shoe_h - 1.5 * dd) for x, y in dowels], kind="std", make=sline.get("make") or "",
                          std=f"ISO 8734 Ø{dd:g} m6 × {dl:g}", size=(dd, dd, dl), color="screw", drawing="none"))
    if top_screws:
        grip = shoe_h - (sd + 1) + pback_h
        L = _screw_len(grip, sd)
        down = cq.Workplane("XY").workplane(offset=-L).circle(sd / 2).extrude(L).union(
            cq.Workplane("XY").circle(0.75 * sd).extrude(sd)).val()          # head up in the counterbore, shank down
        comps.append(Comp(f"Socket head cap screw M{sd:g} × {L:g} (top)", down,
                          [(x, y, z_tshoe + shoe_h - (sd + 1)) for x, y in top_screws], kind="std", make=sline.get("make") or "",
                          std=f"ISO 4762 M{sd:g} × {L:g} - 12.9", size=(1.5 * sd, 1.5 * sd, L + sd), color="screw", drawing="none"))
    # workpiece (reference)
    z_sheet = die_top
    if die.get("progressive"):
        sw_ = float(die.get("strip_w") or fp["width_mm"])
        comps.append(Comp("Workpiece (reference: strip)", _box(DL, sw_, t).val(), [(-DL / 2, y_c - sw_ / 2, die_top)], kind="ref",
                          size=(DL, sw_, t), color="ref", drawing="none"))
    elif not fp.get("bends") or ops & {"blank", "pierce", "trim"}:
        wp = _prism(outline, 0, t)
        for h in (holes if "pierce" not in ops else []):
            wp = wp.cut(_prism(h, -0.1, t + 0.2))
        comps.append(Comp("Workpiece (reference: blank)", wp.val(), [(0.0, 0.0, die_top)], kind="ref", size=(fp["length_mm"], fp["width_mm"], t),
                          color="ref", drawing="none"))
    else:
        flat = _prism(outline, 0, t)
        for h in holes:
            flat = flat.cut(_prism(h, -0.1, t + 0.2))
        comps.append(Comp("Workpiece (reference: blank before bending)", flat.val(), [(0.0, 0.0, z_sheet)], kind="ref",
                          size=(fp["length_mm"], fp["width_mm"], t), color="ref", drawing="none"))
    refresh(comps)
    # item numbers: made parts first, then standard parts
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    shut = z_tshoe + shoe_h
    notes += [f"Closed (bottom of stroke): shut height {shut:.1f} mm; {loc_note}.",
              f"Press {((die.get('press') or {}).get('machine_id')) or '-'} for {die.get('force_t') or 0:.1f} t."]
    name = die["name"].replace("Bending (V)", "Bending (wipe + pad)") if forms and not die.get("progressive") else die["name"]
    out = {"name": name, "key": die["key"], "components": order, "notes": notes, "shut_height": round(shut, 1),
           "die_set": f"{base.get('series', '')} {base.get('size_code', '')} {SL:.0f} × {SW:.0f}",
           "rules_are_examples": rules.is_example, "punch_len": plen}
    out["review"] = review(out, fp, die)
    bad = [r for r in out["review"] if not r["ok"]]
    out["notes"].insert(0, f"Design review: {len(out['review']) - len(bad)} of {len(out['review'])} checks passed"
                        + (": " + "; ".join(r["check"] for r in bad) if bad else "."))
    return out


def review(des: dict, fp: dict, die: dict) -> list[dict]:
    """Tool designer's check (stage 74c): can this die make every feature of the part? One row per check."""
    ops = set(die.get("ops") or [])
    comps = des.get("components") or []
    count = lambda pre: sum(len(c.locs) for c in comps if c.name.startswith(pre))
    rows = []

    def add(check, ok, detail):
        rows.append({"check": check, "ok": bool(ok), "detail": detail})
    holes = len(fp.get("holes") or [])
    if "pierce" in ops:
        n = count("Piercing punch")
        add("Every hole pierced", n >= holes and holes > 0, f"{holes} hole(s) in the flat part, {n} piercing punch(es)")
    formed = bool(die.get("progressive")) and any(c.name.startswith("Cut-off punch") for c in comps)
    if ops & {"blank", "trim"} and not formed:
        n = count("Blanking punch")
        add("Outline cut", n >= 1, f"{n} blanking punch(es)")
    if formed:
        n, m = count("Notching punch"), count("Cut-off punch")
        add("Outline cut (notch + cut-off)", n >= 1 and m >= 1, f"{n} notching punch(es), {m} cut-off punch(es): the part rides on a "
                                                               "carrier tab through the forming stations")
    if die.get("progressive"):
        n = count("Pilot")
        add("Strip located by pilots", n >= 1, f"{n} pilot(s)" if n else "no pilot: the strip drifts each stroke")
    if "bend" in ops:
        nb = len(fp.get("bends") or [])
        n = count("Forming punch") + count("Bending punch") + count("Wiping")
        pads = count("Pressure pad")
        add("Every bend formed", n >= max(nb, 1), f"{nb} bend(s), {n} bending / forming punch(es)")
        if count("Wiping"):
            add("Every bend clamped by a pad", pads >= 1, f"{pads} pressure pad(s) hold the web before the flange is wiped")
    if "draw" in ops:
        n = count("Draw punch")
        add("Draw tooled", n >= 1 or bool(fp.get("bends")), f"{n} draw punch(es)")
    made = [c for c in comps if c.name.startswith(("Blanking punch", "Piercing punch", "Pilot", "Forming punch", "Bending punch",
                                                    "Draw punch", "Wiping", "Notching punch", "Cut-off punch"))]
    held = [c for c in made if any("head" in (o.get("label") or "").lower() for o in (c.openings or []))
            or any("head" in str(x).lower() or "held" in str(x).lower() for x in (c.notes or []))
            or c.name.startswith(("Piercing punch Ø", "Pilot", "Forming punch", "Bending punch"))]
    add("Every punch held", len(held) == len(made), f"{len(held)} of {len(made)} punches have a head / seat")
    hits = clashes(comps)
    if hits is not None:
        add("No parts clash", not hits, "; ".join(f"{a} / {b} {v:g} mm³" for v, a, b in hits[:5]) or "no overlap between tool parts")
    return rows


def clashes(comps: list, limit: int = 120) -> list | None:
    """Tool parts that overlap in the closed die (volume > 1 mm³), biggest first. Screws and dowels in their tapped /
    fitted holes are left out (thread engagement). None when the die has too many parts to check quickly."""
    inst = []
    for c in comps:
        if c.kind == "ref" or c.name.startswith(("Socket head cap screw", "Dowel pin", "Guide pillar", "Guide bush")):
            continue
        for i, l in enumerate(c.locs):
            inst.append((f"{c.name}" + (f" #{i + 1}" if len(c.locs) > 1 else ""), c.shape.translate(cq.Vector(*l))))
    if len(inst) > limit:
        return None
    out = []
    for i, (a, sa) in enumerate(inst):
        ba = sa.BoundingBox()
        for b, sb in inst[i + 1:]:
            bb = sb.BoundingBox()
            if ba.xmax <= bb.xmin or bb.xmax <= ba.xmin or ba.ymax <= bb.ymin or bb.ymax <= ba.ymin or ba.zmax <= bb.zmin or bb.zmax <= ba.zmin:
                continue
            try:
                v = sa.intersect(sb).Volume()
            except Exception:  # noqa: BLE001 - a failed boolean is no finding
                continue
            if v > 1:
                out.append((round(v), a, b))
    return sorted(out, reverse=True)


# ---------- assembly output ----------

def assembly(design: dict, name: str):
    asm = cq.Assembly(name=name)
    for c in design["components"]:
        col = cq.Color(*COLORS.get(c.color, COLORS["plate"]))
        for k, (x, y, z) in enumerate(c.locs, start=1):
            label = f"{c.no}_{c.name}" + (f"_{k}" if c.qty > 1 else "")
            label = "".join(ch if ch.isalnum() or ch in "_-." else "_" for ch in label)
            asm.add(c.shape, name=label, color=col, loc=cq.Location(cq.Vector(x, y, z)))
    return asm


def step_bytes(obj) -> bytes:
    fd, path = tempfile.mkstemp(suffix=".step")
    os.close(fd)
    try:
        if isinstance(obj, cq.Assembly):
            obj.export(path, "STEP")
        else:
            cq.exporters.export(cq.Workplane("XY").add(obj), path, "STEP")
        with open(path, "rb") as fh:
            return fh.read()
    finally:
        os.remove(path)


# ---------- drawing die (deep drawing of trays, cups, panels) ----------

def _outline_at(solid, z: float):
    """Outer outline (list of x, y) of a solid's cross-section just above z, or None."""
    from shapely.geometry import MultiPolygon
    from shapely.ops import unary_union
    bb = solid.BoundingBox()
    slab = cq.Solid.makeBox(bb.xlen + 20, bb.ylen + 20, 0.2, cq.Vector(bb.xmin - 10, bb.ymin - 10, z + 0.5))
    sec = solid.intersect(slab)
    polys = []
    for f in sec.Faces():
        if abs(f.normalAt().z) > 0.99:
            from .unfold import _wire_pts
            pts = [(p[0], p[1]) for p in _wire_pts(f.outerWire())]
            if len(pts) >= 3:
                polys.append(Polygon(pts).buffer(0))
    if not polys:
        return None
    u = unary_union(polys)
    if isinstance(u, MultiPolygon):
        u = max(u.geoms, key=lambda g: g.area)
    ring = _ring(u.exterior.coords)
    return [list(c) for c in ring + ring[:1]] if len(ring) >= 3 else None


# stage 76c: what counts as a hole through the sheet (Master data -> Parameters, sheet_metal; EXAMPLE values)
HOLE_PARAMETERS = {
    "hole_skin_min_t_factor": (0.5, "x t", "Hole through the sheet: the other skin is at least this x t away (smaller = same face)"),
    "hole_skin_max_t_factor": (1.5, "x t", "Hole through the sheet: the other skin is at most this x t away (more = top of a pressed rib / bead, not a hole)"),
    "hole_wall_area_t_factor": (2.0, "x t", "Hole through the sheet: wall area at most opening length x this x t (a deeper wall is a formed hole, a flange or the open side of the part)"),
    "hole_form_depth_t_factor": (6.0, "x t", "Formed hole (countersunk / extruded / dimpled): wall at most this x t deep; pierced at its smallest diameter, then formed"),
}


def hole_rule(name: str) -> float:
    from . import master_data
    v = master_data.parameters("sheet_metal").get(name)
    return float(v) if isinstance(v, (int, float)) else HOLE_PARAMETERS[name][0]


def seed_hole_rules() -> int:
    """Add the hole-rule Parameters that are missing (existing rows are never changed)."""
    from . import master_data
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    n = 0
    for k, (v, u, desc) in HOLE_PARAMETERS.items():
        if ("sheet_metal", k) not in have:
            sheets["Parameters"].append({"part_type": "sheet_metal", "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            n += 1
    if n:
        master_data.write(sheets)
    return n


def through_holes(f, m, t: float, formed: bool = False) -> list:
    """[(inner wire, wall faces)] of face f that are holes through the sheet (rule: Parameters hole_*). formed=True: also the
    formed holes (countersunk / extruded / dimpled: wall deeper than a plain hole but at most hole_form_depth_t_factor x t)
    as (inner wire, wall faces, (centre, smallest diameter)) - the piercing die pierces the smallest diameter."""
    out = []
    wires = f.innerWires()
    if not wires:
        return out
    lim = hole_rule("hole_wall_area_t_factor")
    lo, hi = hole_rule("hole_skin_min_t_factor") * t, hole_rule("hole_skin_max_t_factor") * t
    deep = hole_rule("hole_form_depth_t_factor") * t
    n, o, seen = f.normalAt(), f.Center(), []
    for w in wires:
        walls = _hole_walls(f, w, m, lo, hi, n, o, seen)
        if not walls:
            continue
        if sum(cq.Face(g).Area() for g in walls) <= w.Length() * lim * t:
            out.append((w, walls) if not formed else (w, walls, None))
        elif formed:
            circles = [e for g in walls for e in cq.Face(g).Edges()          # circles round the hole axis (not the
                       if e.geomType() == "CIRCLE" and abs(e.normal().dot(n)) > 0.99]   # small radii of the rounded edge)
            depth = max((abs((e.Center() - o).dot(n)) for e in circles), default=0.0)
            if circles and depth <= deep:
                e = min(circles, key=lambda x: x.radius())
                out.append((w, walls, (e.arcCenter(), 2 * e.radius())))
    return out


def edge_face_map(shape):
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, m)
    return m


def _hole_walls(f, w, m, lo: float, hi: float, n=None, o=None, seen: list | None = None):
    """The wall faces of an opening w of face f when it is a hole through the sheet, else None. The wall is followed face by
    face (a hole wall may be split into several faces) until it meets a flat face parallel to f one sheet thickness away
    (the other skin). The rounded edge of an embossed rib or bead leads to the top of the rib, not the other skin.
    n, o: normal and centre of f, seen: what the faces met so far are, both from the caller: measuring the two perforated skins
    again for each of their holes took the square of the hole count (Dec 2026: 5 s for 360 holes, on every read of the steps)."""
    n, o = n or f.normalAt(), o or f.Center()
    seen = [] if seen is None else seen
    wire_edges = w.Edges()
    walls = []
    for e in wire_edges:
        for g in m.FindFromKey(e.wrapped):
            if not g.IsSame(f.wrapped) and not any(g.IsSame(x) for x in walls):
                walls.append(g)
    todo, skin = list(walls), 0
    while todo:
        g = todo.pop()
        for e in cq.Face(g).Edges():
            if any(e.wrapped.IsSame(x.wrapped) for x in wire_edges):
                continue
            for h in m.FindFromKey(e.wrapped):
                if h.IsSame(f.wrapped) or any(h.IsSame(x) for x in walls):
                    continue
                kind = next((k for x, k in seen if h.IsSame(x)), None)
                if kind is None:
                    hf, kind = cq.Face(h), "wall"
                    if hf.geomType() == "PLANE" and abs(hf.normalAt().dot(n)) > 0.99:
                        kind = "skin" if lo <= abs((hf.Center() - o).dot(n)) <= hi else "other"
                    if kind != "wall":          # few flat faces, many wall faces: only the flat ones are remembered
                        seen.append((h, kind))
                if kind != "wall":
                    if kind == "other":
                        return None             # a flat face at another height: top of a rib, not the other skin
                    skin += 1
                    continue
                walls.append(h)                # wall continues (split wall face)
                todo.append(h)
                if len(walls) > 12:
                    return None
    return walls if skin else None


_RIBS: "OrderedDict" = None          # id(shape) -> (shape, t, result): ribs filled once per 3D file (load_step keeps the shape)


def flatten_ribs(shape, t: float):
    """(shape with its pressed ribs / beads / embosses filled flat, rib info) - stage 77b.

    A rib is an opening of the part's main flat face that is not a hole through the sheet (through_holes, Parameters hole_*):
    its walls lead to the top of the rib. A rib is stretch-formed by a forming punch, not bent: its walls cannot be unfolded.
    Unfolded as bends they gave a ribbed panel one bending die per rib wall (37 dies for 3 ribs). So the flat pattern, the
    bend count and the bend groups are taken from the part with its ribs filled flat, and the ribs are formed by the
    'form' operation (Mould & die database → Sheet operations). info: {ribs, rib_len (Σ opening perimeter), rib_area,
    rib_h (highest rib above the sheet)}; the shape is returned unchanged when there is no rib."""
    global _RIBS
    import collections

    import cadquery as cq
    from .geometry import _sheet_faces
    if _RIBS is None:
        _RIBS = collections.OrderedDict()
    hit = _RIBS.get(id(shape))
    if hit is not None and hit[0] is shape and hit[1] == t:
        _RIBS.move_to_end(id(shape))
        return hit[2]
    none = {"ribs": 0, "rib_len": 0.0, "rib_area": 0.0, "rib_h": 0.0}
    res = (shape, none)
    faces = _sheet_faces(shape, t) if shape is not None and len(shape.Solids()) == 1 else []
    if faces:
        main = max(faces, key=lambda f: f.Area())
        holes = through_holes(main, edge_face_map(shape), t, formed=True)
        ribs = [w for w in main.innerWires() if not any(w.wrapped.IsSame(h[0].wrapped) for h in holes) and _closed_over(shape, w, main)]
        formed = [h for h in holes if h[2] is not None]      # countersunk / extruded: flat, pierced at the smallest Ø
        if ribs or formed:
            # all openings in ONE cut / fuse / cut (stage 77g): one boolean per opening on the whole part took minutes on
            # a perforated panel (hundreds of formed holes) and the part page hung on "Loading the part..."
            n = main.normalAt()
            bb = shape.BoundingBox()
            big = 2 * max(bb.xlen, bb.ylen, bb.zlen) + 10
            info = dict(none)
            prisms, patches, pierce = [], [], []
            try:
                for w in ribs + [h[0] for h in formed]:
                    is_rib = not any(w is h[0] for h in formed)
                    f0 = cq.Face.makeFromWires(w)
                    # the opening of one skin is a sheet thickness smaller or larger than the other's: widened by 1.5 x t
                    # so the whole rib wall / formed collar goes
                    f = _widened(w, 1.5 * t)
                    prism = cq.Solid.extrudeLinear(f, n * big).fuse(cq.Solid.extrudeLinear(f, n * -big))
                    prisms.append(prism)
                    patches.append(cq.Solid.extrudeLinear(f, n * -t))        # the sheet under the rib, one thickness thick
                    if not is_rib:                   # the formed hole as the pierced hole it starts from
                        c, d = next(h[2] for h in formed if h[0] is w)
                        at = c - n * (c - f0.Center()).dot(n)
                        pierce.append(cq.Solid.makeCylinder(d / 2, big, at - n * (big / 2), n))
                        continue
                    vs = [v.Center().dot(n) for v in shape.intersect(prism).Vertices()] or [0.0]
                    info["ribs"] += 1
                    info["rib_len"] += w.Length()
                    info["rib_area"] += f0.Area()
                    info["rib_h"] = max(info["rib_h"], max(vs) - min(vs) - t)
                out = shape.cut(*prisms).fuse(*patches)
                if pierce:
                    out = out.cut(*pierce)
                out = out.clean()
            except Exception:                        # noqa: BLE001 (OCC boolean failed: keep the part as it is)
                return _keep(shape, t, res)
            sol = out.Solids()
            if len(sol) == 1 and sol[0].isValid():
                res = (sol[0], info)
    return _keep(shape, t, res)


def _baked(w):
    """The wire with every location (of the wire and of its edges) built into its geometry. offset2D of a wire whose edges
    carry a location (a moved shape, a STEP assembly) put the offset at twice the position: the filling patch of a rib /
    formed hole landed beside it and the flattening was given up."""
    import cadquery as cq
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire, BRepBuilderAPI_Transform
    from OCP.TopLoc import TopLoc_Location
    if all(e.wrapped.Location().IsIdentity() for e in w.Edges()) and w.wrapped.Location().IsIdentity():
        return w
    mk = BRepBuilderAPI_MakeWire()
    for e in w.Edges():                      # edges in wire order, each with its full (wire + edge) location applied
        loc = e.wrapped.Location()
        mk.Add(cq.Edge(BRepBuilderAPI_Transform(e.wrapped.Located(TopLoc_Location()), loc.Transformation(), True).Shape()).wrapped)
    return cq.Wire(mk.Wire())


def _widened(w, d: float):
    """The face of opening w made d larger all round. offset2D grows or shrinks a wire by its direction (an inner wire of a
    face runs the other way round), so both are tried and the larger one is taken."""
    import cadquery as cq
    b, faces = _baked(w), []
    for k in (d, -d):
        try:
            faces.append(cq.Face.makeFromWires(b.offset2D(k, "intersection")[0]))
        except Exception:                              # noqa: BLE001 - a small opening cannot shrink by d
            pass
    return max(faces, key=lambda f: f.Area())


def _closed_over(shape, w, face) -> bool:
    """True when steel closes the opening w across its middle (the top of a rib / bead), False for an opening that is
    empty (a deep collar or flanged hole: it is pierced, never filled)."""
    import cadquery as cq
    try:
        f = cq.Face.makeFromWires(w)
        n = face.normalAt()
        c = f.Center()
        # a ray along the press direction through the middle of the opening (stage 77g: before, a 3D intersection per
        # opening): any face it meets is steel over / under the opening
        return bool(shape.facesIntersectedByLine(c, n, tol=1e-4))
    except Exception:                               # noqa: BLE001
        return False


def _keep(shape, t, res):
    _RIBS[id(shape)] = (shape, t, res)
    while len(_RIBS) > 8:
        _RIBS.popitem(last=False)
    return res


def draw_axis(shape) -> str:
    """Press direction of a drawn part: square to its largest flat face (the bottom of a tray, the panel of a filter)."""
    faces = [f for f in shape.Faces() if f.geomType() == "PLANE"]
    if not faces:
        return "z"
    v = max(faces, key=lambda f: f.Area()).normalAt()
    a = max((abs(v.x), "x"), (abs(v.y), "y"), (abs(v.z), "z"))
    return a[1] if a[0] > 0.99 else "z"


def close_pierced_holes(shape, t: float):
    """(shape with its pierced holes closed, number closed). A perforated drawn part (filter, grille) links inside and outside
    through its holes, so the punch region could not be found; the holes are made by the piercing die anyway. Only holes
    through the sheet are closed (through_holes: Parameters hole_*), so the open side of a cup or tray and pressed ribs stay."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepTools import BRepTools, BRepTools_ReShape
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    solids = shape.Solids() if hasattr(shape, "Solids") else []
    if len(solids) != 1:
        return shape, 0
    s = solids[0]
    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(s.wrapped, TopAbs_EDGE, TopAbs_FACE, m)
    rs, n, gone = BRepTools_ReShape(), 0, []
    for f in s.Faces():
        found = through_holes(f, m, t)
        holes = [walls for _, walls in found]
        keep = [w for w in f.innerWires() if not any(w.wrapped.IsSame(x.wrapped) for x, _ in found)]
        if not holes:
            continue
        fo = TopoDS.Face_s(f.wrapped.Oriented(TopAbs_FORWARD))
        mk = BRepBuilderAPI_MakeFace(BRep_Tool.Surface_s(fo), BRepTools.OuterWire_s(fo), True)
        for w in keep:
            mk.Add(TopoDS.Wire_s(w.wrapped))
        if not mk.IsDone():
            continue
        rs.Replace(f.wrapped, mk.Face().Oriented(f.wrapped.Orientation()))
        for walls in holes:
            for g in walls:
                if not any(g.IsSame(x) for x in gone):
                    rs.Remove(g)
                    gone.append(g)
            n += 1
    if not n:
        return shape, 0
    try:
        r = cq.Shape.cast(rs.Apply(s.wrapped)).fix()
        sol = r.Solids()
        if len(sol) == 1 and sol[0].isValid() and sol[0].Volume() >= s.Volume() * 0.999:
            return sol[0], n // 2 or n
    except Exception:                       # noqa: BLE001 - keep the part as it is
        pass
    return shape, 0


def _outline_punch(s, bb, pl: float, t: float):
    """Forming punch of a part that is open at its corners or sides (a panel with flanges, an open-corner tray): the space
    inside the part's outline seen along the press (convex hull of its corners), from the parting plane up to the part,
    less the part. None when there is no such space."""
    from shapely.geometry import MultiPoint
    pts = [(v.X, v.Y) for v in s.Vertices()]
    if len(pts) < 3:
        return None
    hull = MultiPoint(pts).convex_hull.buffer(-0.25 * t, join_style=2)   # edge inside the flange metal (no shared faces)
    if hull.geom_type != "Polygon" or hull.area < 1:
        return None
    ring = _ring(hull.exterior.coords)
    z0 = pl + 0.25 * t                             # no face shared with the flange ends or the panel (the cut fails on those)
    prism = cq.Workplane("XY").workplane(offset=z0).polyline(ring).close().extrude(bb.zmax - 0.25 * t - z0).val()
    pieces = sorted(prism.cut(s).Solids(), key=lambda x: -x.Volume())
    if not pieces or pieces[0].Volume() < 0.05 * prism.Volume():
        return None
    return pieces[0]


def draw_die_design(part: dict, shape, t: float, die: dict, lines: list, trim: bool = False) -> dict:
    """Drawing die: punch (inside of the part) on the bottom shoe, blank holder round it on cushion pins, die (outside of
    the part) on the top shoe, guide pillars and bushes. Closed position.
    trim=True: trimming die of the drawn part - trim post (the punch shape) holds the part, the upper trim steel cuts the rim
    (opening = outside of the part + cutting clearance), pressure pad in the trim steel; scrap cutters noted."""
    from .mould_design import split_core_cavity
    rules = Rules("sheet_metal")
    base = die["base"]
    SL, SW = float(base["length_mm"]), float(base["width_mm"])
    if die.get("base_turned"):
        SL, SW = SW, SL
    shoe_h = float(base.get("clamp_plates_mm") or rules("die_plate_min_mm"))
    DL, DW = float(die["die_plate"]["die_l"]), float(die["die_plate"]["die_w"])
    back = rules("draw_die_backing_mm", 60)
    axis = draw_axis(shape)
    filled, closed = close_pierced_holes(shape, t)    # perforated part: holes link inside and outside (piercing die makes them)
    sp = split_core_cavity(filled if closed else shape, axis, 0.0, DL, DW, back)   # the split is the slow step: done once
    s, bb, pl, cavity, ha = sp["part"], sp["bb"], sp["pl"], sp["cavity"], sp["ha"]
    notes = list(sp["notes"])
    if sp["enclosed"] is None and not trim:      # open corners / sides: forming punch = inside of the part within its outline
        sp["enclosed"] = _outline_punch(s, bb, pl, t)
        if sp["enclosed"] is not None:
            notes = [n for n in notes if not n.startswith("Core and cavity could not be separated")]
            notes.append("Open corners: forming die - punch = inside of the part within its outline (seen along the press), "
                         "die = outside of the part.")
    if closed and sp["enclosed"] is not None:
        notes.append(f"Perforated part: {closed} pierced holes are closed in the punch and die (they link inside and outside); "
                     "they are made by the piercing die (holes in the flat) or the cam piercing die after the draw (holes in a drawn wall).")
    if sp["enclosed"] is None:
        raise DesignError("The drawn shape encloses no punch region (is the part open on one side?).")
    outline = _outline_at(sp["enclosed"], pl)
    if not outline:
        raise DesignError("Could not find the punch outline at the parting plane.")
    hb = rules("draw_holder_h_mm", 50)
    clear = t * (1 + rules("draw_clearance_pct", 10) / 100)
    punch_base = cq.Workplane("XY").workplane(offset=pl - hb).polyline(_ring(outline)).close().extrude(hb).val()
    punch = sp["enclosed"].fuse(punch_base).clean()
    holder = Plate(DL, DW, hb)
    holder.opening(_move(_offset(outline, clear), DL / 2, DW / 2), f"Blank holder opening = punch + {clear:.2f} mm per side", "")
    pd = _pillar_d(rules, SW)
    pe = rules("pillar_edge_factor") * pd
    pillars = [(-SL / 2 + pe, -SW / 2 + pe), (SL / 2 - pe, -SW / 2 + pe), (-SL / 2 + pe, SW / 2 - pe), (SL / 2 - pe, SW / 2 - pe)]
    bush_od, bush_len = rules("bush_od_factor") * pd, rules("bush_len_factor") * pd
    z_shoe_top = pl - hb
    bshoe, tshoe = Plate(SL, SW, shoe_h), Plate(SL, SW, shoe_h)
    for (x, y) in pillars:
        bshoe.hole(x + SL / 2, y + SW / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush', 'H7')} pillar seat")
        tshoe.hole(x + SL / 2, y + SW / 2, bush_od, "fit", f"Ø{bush_od:g} {rules.text('fit_bush', 'H7')} bush seat")
    cpd = rules("cushion_pin_d_mm", 20)
    ob = Polygon(outline).bounds
    cush = [(x, y) for x in (ob[0] - clear - 1.5 * cpd, ob[2] + clear + 1.5 * cpd) for y in (ob[1] / 2, ob[3] / 2)]
    cush = [(x, y) for x, y in cush if abs(x) + cpd < DL / 2 and abs(y) + cpd < DW / 2]
    for (x, y) in cush:
        bshoe.hole(x + SL / 2, y + SW / 2, cpd + 1, "thru", f"Ø{cpd + 1:g} cushion pin")
    dm, dh = _mat(rules, _line(lines, "Draw die ring", "Die plate"), "")
    pm, ph = _mat(rules, _line(lines, "Draw punch"), dm)
    hm, hh = _mat(rules, _line(lines, "Blank holder"), dm)
    tol_ = {k: rules.text(k) for k in ("finish_working", "heat_treat_note", "plate_thk_tol", "plate_flatness", "fit_pillar", "fit_bush")}
    pnotes = [f"Thickness {tol_['plate_thk_tol']} mm", f"Flatness {tol_['plate_flatness']}"]
    if trim:
        c_cut = rules("cut_clearance_pct") / 100 * t
        steel = Plate(DL, DW, hb)
        steel.opening(_move(_offset(outline, t + c_cut), DL / 2, DW / 2), f"Trim steel opening = outside of the part + {c_cut:.3f}", "")
        pad_ = punch.translate(cq.Vector(0, 0, 0))
        comps = [
            bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, z_shoe_top - shoe_h)], material=base.get("material") or "",
                       make=base.get("make") or "", color="shoe", notes=pnotes),
            tshoe.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, pl + bb.zlen + hb)], material=base.get("material") or "",
                       make=base.get("make") or "", color="shoe", notes=pnotes),
            Comp("Trim post", pad_.translate(cq.Vector(DL / 2, DW / 2, -(pl - hb))), [(-DL / 2, -DW / 2, pl - hb)], material=pm, hardness=ph,
                 color="hard", size=(Polygon(outline).bounds[2] - Polygon(outline).bounds[0],
                                     Polygon(outline).bounds[3] - Polygon(outline).bounds[1], bb.zlen + hb), drawing="solid",
                 notes=["Holds the drawn part (inside shape); cutting edge at the trim line", tol_["heat_treat_note"]]),
            steel.comp("Trim steel (upper)", [(-DL / 2, -DW / 2, pl + bb.zlen)], material=dm, hardness=dh, color="hard",
                       notes=pnotes + [f"Cutting edge {tol_['finish_working']}", tol_["heat_treat_note"]]),
        ]
        notes.append("Trimming of the drawn part: trim line at the rim; scrap cutters and a pressure pad in the trim steel to be "
                     "detailed by the die designer.")
        shut0 = (pl + bb.zlen + hb + shoe_h) - (z_shoe_top - shoe_h)
        ha = bb.zlen + hb                      # top shoe above the trim steel
        cush = []
    else:
        shut0 = None
    if not trim:
        comps = [
            bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, z_shoe_top - shoe_h)], material=base.get("material") or "",
                       make=base.get("make") or "", color="shoe", notes=pnotes + ["Cushion pin holes for the blank holder"]),
            tshoe.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, pl + ha)], material=base.get("material") or "", make=base.get("make") or "",
                       color="shoe", notes=pnotes),
            Comp("Draw die (cavity)", cavity.translate(cq.Vector(DL / 2, DW / 2, -pl)), [(-DL / 2, -DW / 2, pl)], material=dm, hardness=dh,
                 color="hard", size=(DL, DW, ha), drawing="solid",
                 notes=["Cavity = outside of the part; draw radius as the part", tol_["heat_treat_note"], f"Drawing faces {tol_['finish_working']} (polish)"]),
            Comp("Draw punch", punch.translate(cq.Vector(DL / 2, DW / 2, -(pl - hb))), [(-DL / 2, -DW / 2, pl - hb)], material=pm, hardness=ph,
                 color="hard", size=(Polygon(outline).bounds[2] - Polygon(outline).bounds[0], Polygon(outline).bounds[3] - Polygon(outline).bounds[1],
                                     bb.zlen + hb), drawing="solid",
                 notes=["Punch = inside of the part", tol_["heat_treat_note"], f"Drawing faces {tol_['finish_working']}"]),
            holder.comp("Blank holder (binder)", [(-DL / 2, -DW / 2, pl - hb)], material=hm, hardness=hh, color="plate",
                        notes=pnotes + ["Rides on the press cushion through the cushion pins", tol_["heat_treat_note"]]),
        ]
    plen = (pl + ha + shoe_h) - (z_shoe_top - shoe_h) - 5
    comps.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(plen).val(),
                      [(x, y, z_shoe_top - shoe_h) for x, y in pillars], kind="std", make=base.get("make") or "",
                      std=f"Guide pillar Ø{pd:g} {tol_['fit_pillar']} × {_round_up(plen, 5):g}", size=(pd, pd, plen), color="std", drawing="none"))
    comps.append(Comp(f"Guide bush Ø{pd:g}", cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(bush_len).val(),
                      [(x, y, pl + ha + shoe_h - bush_len) for x, y in pillars], kind="std", make=base.get("make") or "",
                      std=f"Guide bush Ø{pd:g} {tol_['fit_bush']} × OD {bush_od:g} × {bush_len:g}", size=(bush_od, bush_od, bush_len),
                      color="std", drawing="none"))
    if cush:
        cl = shoe_h + rules("cushion_stroke_mm", 50)
        comps.append(Comp(f"Cushion pin Ø{cpd:g} × {cl:g}", cq.Workplane("XY").circle(cpd / 2).extrude(cl).val(),
                          [(x, y, z_shoe_top - cl) for x, y in cush], kind="std", std=f"Cushion pin Ø{cpd:g} × {cl:g}",
                          size=(cpd, cpd, cl), color="std", drawing="none"))
    comps.append(Comp("Drawn part (reference)", s, [(0.0, 0.0, 0.0)], kind="ref", size=(bb.xlen, bb.ylen, bb.zlen), color="ref", drawing="none"))
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    shut = shut0 or (pl + ha + shoe_h) - (z_shoe_top - shoe_h)
    notes += ([f"Closed: shut height {shut:.1f} mm."] if trim else
              [f"Draw depth {bb.zlen:.1f} mm; punch–die clearance {clear:.2f} mm per side (t + {rules('draw_clearance_pct', 10):g} %).",
               f"Closed: shut height {shut:.1f} mm; blank holder on the press cushion ({len(cush)} cushion pins)."]) + [
        f"Press {((die.get('press') or {}).get('machine_id')) or '-'} for {die.get('force_t') or 0:.1f} t."]
    return {"name": die["name"], "key": die["key"], "components": order, "notes": notes, "shut_height": round(shut, 1),
            **({"open_corners": True} if any(n.startswith("Open corners") for n in notes) else {}),
            "die_set": f"{base.get('series', '')} {base.get('size_code', '')} {SL:.0f} × {SW:.0f}",
            "rules_are_examples": rules.is_example, "punch_len": bb.zlen + hb}


# ---------- cam piercing die (stage 78d: holes in the wall of a drawn part, after the draw) ----------

def _wall_holes_in(shape, ref, t: float) -> list:
    """The holes across the press direction of the part model, in the coordinates of the die's reference part `ref` (the
    part turned to its press direction, centred, maybe turned over, with its pierced holes closed)."""
    from .geometry import sheet_features
    from .mould_design import _orient
    ax = draw_axis(shape)
    k = "xyz".index(ax)
    holes = [h for h in sheet_features(shape, t)["holes"] if abs(h["normal"][k]) < 0.5]
    if not holes:
        return []
    o = _orient(shape, ax)
    bb, rb = o.BoundingBox(), ref.BoundingBox()

    def place(p, flip):
        v = cq.Vertex.makeVertex(*p)
        v = _orient(v, ax)
        q = v.Center()
        x, y, z = q.x - bb.center.x, q.y - bb.center.y, q.z - bb.zmin
        if flip:
            y, z = -y, bb.zlen - z
        return cq.Vector(x + rb.center.x, y + rb.center.y, z + rb.zmin)

    def turn(nv, flip):
        q = _orient(cq.Vertex.makeVertex(*nv), ax).Center()
        return (q.x, -q.y if flip else q.y, -q.z if flip else q.z)
    best = None
    for flip in (False, True):
        pts = [place(h["at"], flip) for h in holes]
        err = sum(ref.distance(cq.Vertex.makeVertex(p.x, p.y, p.z)) for p in pts)
        if best is None or err < best[0]:
            best = (err, flip, pts)
    _, flip, pts = best
    return [h | {"at": (p.x, p.y, p.z), "normal": turn(h["normal"], flip)} for h, p in zip(holes, pts)]


def add_cams(des: dict, shape, t: float, lines: list, nest_names=("Trim post", "Draw punch"), rename: bool = True) -> dict:
    """Cam units and cam piercing punches for the holes in the drawn wall (stage 78d), added to a die design whose reference
    part is the drawn part: each cam on the bottom shoe pushes a punch along the hole's own axis into a die button in the
    nest (the part's inside: trim post or draw punch)."""
    rules = Rules("sheet_metal")
    comps = des["components"]
    ref = next(c for c in comps if c.kind == "ref")
    holes = _wall_holes_in(shape, ref.shape, t)
    nest = next((c for c in comps if c.name in nest_names), None)
    if rename:
        upper = next((c for c in comps if c.name.startswith("Trim steel")), None)
        if nest is not None and nest.name == "Trim post":
            nest.name = "Nest (part locator)"
            nest.notes = ["Holds the drawn part on its inside (trim post shape)", "Die buttons for the cam punches in its wall"]
        if upper is not None:
            upper.name = "Pressure pad (upper)"
            upper.notes = ["Holds the part down on the nest while the cams pierce"]
    cam_l, cam_w, cam_h = rules("cam_unit_l_mm", 120), rules("cam_unit_w_mm", 80), rules("cam_unit_h_mm", 70)
    added = []
    for i, h in enumerate(holes, start=1):
        d = (4 * h["area_mm2"] / 3.14159265) ** 0.5
        c = cq.Vector(*h["at"])
        flat = cq.Vector(*h["normal"]).normalized()
        outward = flat if (c.x * flat.x + c.y * flat.y) >= 0 else flat * -1      # from the part's centre outwards
        plen = cam_l * 0.6
        punch = cq.Solid.makeCylinder(d / 2, plen + 2 * t, c + outward * (plen + t), outward * -1)
        if nest is not None:              # die button bore in the nest wall behind the hole
            lx, ly, lz = nest.locs[0]
            bore = cq.Solid.makeCylinder(d / 2 + max(0.05 * t, 0.02), 4 * t + 10, c + outward * (2 * t) - cq.Vector(lx, ly, lz),
                                         outward * -1)
            nest.shape = nest.shape.cut(bore)
        cam = cq.Solid.makeBox(cam_l, cam_w, cam_h, cq.Vector(-cam_l / 2, -cam_w / 2, -cam_h / 2))
        if abs(outward.y) > abs(outward.x):
            cam = cam.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 90)
        cam = cam.translate(c + outward * (plen + t + cam_l / 2))
        pb, cb = punch.BoundingBox(), cam.BoundingBox()
        added += [Comp(f"Cam piercing punch Ø{d:.2f}", punch.translate(cq.Vector(-pb.xmin, -pb.ymin, -pb.zmin)), [(pb.xmin, pb.ymin, pb.zmin)],
                       kind="std", std=f"Piercing punch Ø{d:.2f} (cam)", size=(pb.xlen, pb.ylen, pb.zlen), color="std", drawing="none",
                       notes=[f"Moves along the hole axis ({outward.x:+.2f}, {outward.y:+.2f}, {outward.z:+.2f})"]),
                  Comp(f"Cam unit {i}", cam.translate(cq.Vector(-cb.xmin, -cb.ymin, -cb.zmin)), [(cb.xmin, cb.ymin, cb.zmin)],
                       kind="std", std=f"Die-mount cam unit for Ø{d:.1f} pierce", size=(cb.xlen, cb.ylen, cb.zlen), color="std",
                       drawing="none", notes=["Driver on the top shoe turns the press stroke sideways; return spring"])]
    comps = [x for x in comps if x.kind == "made"] + [x for x in comps if x.kind == "std"] + added + [x for x in comps if x.kind == "ref"]
    for i, x in enumerate(comps, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    notes = [n for n in des["notes"] if not (rename and n.startswith("Perforated part"))] + [
        f"Cam piercing: {len(holes)} hole(s) in the drawn wall pierced after the draw, each by a cam unit pushing a punch along "
        "the hole's own axis into a die button in the nest (stage 78d)."]
    if not holes:
        notes.append("Designer review needed: no hole across the press direction found in the drawn wall for the cam piercing.")
    return des | {"components": comps, "notes": notes, "cam_holes": len(holes)}


def cam_pierce_die_design(part: dict, shape, t: float, die: dict, lines: list) -> dict:
    """Cam piercing die of a drawn part (stage 78d): the drawn part on a nest (trim post shape), a cam unit per hole in the
    wall, a pressure pad. Before, the wall holes were 'pierced' in the flat blank before the draw (stretched out of shape)
    and the piercing die had no punch for them."""
    des = draw_die_design(part, shape, t, die, lines, trim=True)
    return add_cams(des, shape, t, lines) | {"name": die["name"]}


# ---------- U-bending die (channels: two parallel bends the same way, one hit) ----------

def u_shape(fp: dict):
    """The U of a channel: two parallel bends turning the same way with the base between them, else None."""
    bs = fp.get("bends") or []
    if len(bs) != 2:
        return None
    (a1, a2), (b1, _) = bs[0]["line"], bs[1]["line"]
    horiz = abs(a2[0] - a1[0]) > abs(a2[1] - a1[1])
    k = 1 if horiz else 0                       # coordinate across the bend lines
    ca, cb = a1[k], b1[k]
    if bs[0]["up"] != bs[1]["up"] or abs(bs[0]["angle_deg"] - 90) > 15 or abs(bs[1]["angle_deg"] - 90) > 15:
        return None
    fa, fb = bs[0]["far_side"][k], bs[1]["far_side"][k]
    if not ((fa - ca) * (cb - ca) < 0 and (fb - cb) * (ca - cb) < 0):
        return None                             # the far sides must point away from the base (flanges outside)
    r = max(bs[0]["inner_radius_mm"], bs[1]["inner_radius_mm"])
    dev = bs[0]["developed_mm"]
    lo, hi = min(ca, cb), max(ca, cb)
    flat_across = fp["width_mm"] if horiz else fp["length_mm"]
    flange_flat = min(lo, flat_across - hi) - dev / 2
    length = fp["length_mm"] if horiz else fp["width_mm"]
    return {"horizontal": horiz, "base_flat": hi - lo - dev, "flange_flat": flange_flat, "r": r, "length": length,
            "centre": (lo + hi) / 2}


def u_die_design(part: dict, fp: dict, t: float, die: dict, lines: list) -> dict:
    u = u_shape(fp)
    if not u:
        raise DesignError("Not a U channel.")
    rules = Rules("sheet_metal")
    base = die["base"]
    SL, SW = float(base["length_mm"]), float(base["width_mm"])
    if die.get("base_turned"):
        SL, SW = SW, SL
    shoe_h = float(base.get("clamp_plates_mm") or rules("die_plate_min_mm"))
    r = u["r"]
    w_out = u["base_flat"] + 2 * (r + t)
    h_out = u["flange_flat"] + r + t
    w_in = w_out - 2 * t
    gap = t * rules("draw_clearance_pct", 10) / 100            # slot = outside width + small clearance per side
    slot = w_out + 2 * gap
    blen = u["length"] + 40
    wall = rules("die_wall_mm", 35)
    pad_h = rules("u_die_pad_h_mm", 40)
    spring_l = rules("spring_len_mm")
    floor = 25.0
    Hb = floor + spring_l * 0.6 + pad_h + h_out
    Wb = slot + 2 * max(wall, 0.6 * h_out)
    z_die = shoe_h
    z_top = z_die + Hb
    z_pad = z_top - h_out - pad_h
    # die block with the slot
    die_blk = cq.Workplane("XY").box(blen, Wb, Hb, centered=False).cut(
        cq.Workplane("XY").workplane(offset=floor).center(blen / 2, Wb / 2).rect(blen + 2, slot).extrude(Hb))
    die_blk = die_blk.edges("|X and >Z").fillet(min(r + t, wall / 3)) if r + t > 0.5 else die_blk
    dm, dh = _mat(rules, _line(lines, "Bending die", "Die plate"), "")
    comps = []
    comps.append(Comp("U-bending die", die_blk.val(), [(-blen / 2, -Wb / 2, z_die)], material=dm, hardness=dh, color="hard",
                      size=(blen, Wb, Hb), drawing="solid",
                      notes=[f"Slot {slot:.2f} mm = outside width {w_out:.2f} + {gap:.2f} per side; entry radius R{r + t:g}",
                             rules.text("heat_treat_note"), f"Working faces {rules.text('finish_working')}"]))
    pad = Plate(blen, slot - 1.0, pad_h)
    pm, ph = _mat(rules, _line(lines, "Pressure pad"), dm)
    comps.append(pad.comp("Pressure pad (ejector)", [(-blen / 2, -(slot - 1) / 2, z_pad)], material=pm, hardness=ph, color="plate",
                          notes=["Holds the base flat and lifts the part out", f"Springs below: {rules('pad_springs', 4):g}"]))
    punch_h = h_out + 30
    pnch = cq.Workplane("XY").box(u["length"], w_in, punch_h, centered=False)
    if r > 0.3:
        pnch = pnch.edges("|X and <Z").fillet(min(r, w_in / 2 - 0.1))
    bm, bh = _mat(rules, _line(lines, "Bending punch"), dm)
    comps.append(Comp("U-bending punch", pnch.val(), [(-u["length"] / 2, -w_in / 2, z_pad + pad_h + t)], material=bm, hardness=bh,
                      color="hard", size=(u["length"], w_in, punch_h), drawing="solid",
                      notes=[f"Width {w_in:.2f} = inside width of the channel; nose radius R{r:g}", rules.text("heat_treat_note")]))
    z_holder = z_pad + pad_h + t + punch_h - 15
    hold_h = rules("punch_plate_h_mm")
    DL, DW = max(float(die["die_plate"]["die_l"]), blen + 2 * wall), max(float(die["die_plate"]["die_w"]), Wb)
    hp = Plate(DL, DW, hold_h)
    hp.opening([[DL / 2 - u["length"] / 2, DW / 2 - w_in / 2], [DL / 2 + u["length"] / 2, DW / 2 - w_in / 2],
                [DL / 2 + u["length"] / 2, DW / 2 + w_in / 2], [DL / 2 - u["length"] / 2, DW / 2 + w_in / 2],
                [DL / 2 - u["length"] / 2, DW / 2 - w_in / 2]], "Punch seat", rules.text("fit_punch"))
    hm, hhd = _mat(rules, _line(lines, "Punch holder"), base.get("material") or "")
    comps.append(hp.comp("Punch holder plate", [(-DL / 2, -DW / 2, z_holder)], material=hm, hardness=hhd, color="plate"))
    z_tshoe = z_holder + hold_h
    pd = _pillar_d(rules, SW)
    pe = rules("pillar_edge_factor") * pd
    pillars = [(-SL / 2 + pe, -SW / 2 + pe), (SL / 2 - pe, -SW / 2 + pe), (-SL / 2 + pe, SW / 2 - pe), (SL / 2 - pe, SW / 2 - pe)]
    bush_od, bush_len = rules("bush_od_factor") * pd, rules("bush_len_factor") * pd
    bshoe, tshoe = Plate(SL, SW, shoe_h), Plate(SL, SW, shoe_h)
    for (x, y) in pillars:
        bshoe.hole(x + SL / 2, y + SW / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush', 'H7')} pillar seat")
        tshoe.hole(x + SL / 2, y + SW / 2, bush_od, "fit", f"Ø{bush_od:g} {rules.text('fit_bush', 'H7')} bush seat")
    sod = rules("spring_od_mm")
    springs = [(x, 0.0) for x in (-blen / 3, blen / 3)] + [(x, 0.0) for x in (-blen / 8, blen / 8)]
    springs = springs[:int(rules("pad_springs", 4))]
    comps = [bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, 0.0)], material=base.get("material") or "", make=base.get("make") or "",
                        color="shoe"),
             tshoe.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, z_tshoe)], material=base.get("material") or "", make=base.get("make") or "",
                        color="shoe")] + comps
    comps.append(Comp(f"Die spring Ø{sod:g} × {spring_l:g}", cq.Workplane("XY").circle(sod / 2).circle(sod / 2 - 4).extrude(z_pad - z_die - floor).val(),
                      [(x, y, z_die + floor) for x, y in springs], kind="std",
                      std=f"Die spring ISO 10243 Ø{sod:g} × {spring_l:g}", size=(sod, sod, spring_l), color="std", drawing="none"))
    plen = z_tshoe + shoe_h - 5
    comps.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(plen).val(), [(x, y, 0.0) for x, y in pillars],
                      kind="std", make=base.get("make") or "", std=f"Guide pillar Ø{pd:g} {rules.text('fit_pillar')} × {_round_up(plen, 5):g}",
                      size=(pd, pd, plen), color="std", drawing="none"))
    comps.append(Comp(f"Guide bush Ø{pd:g}", cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(bush_len).val(),
                      [(x, y, z_tshoe + shoe_h - bush_len) for x, y in pillars], kind="std", make=base.get("make") or "",
                      std=f"Guide bush Ø{pd:g} {rules.text('fit_bush')} × OD {bush_od:g} × {bush_len:g}", size=(bush_od, bush_od, bush_len),
                      color="std", drawing="none"))
    gpd = rules("gauge_pin_d_mm")
    flat_w = u["base_flat"] + 2 * u["flange_flat"] + 2 * fp["bends"][0]["developed_mm"]
    pins = [(x, s_ * (flat_w / 2 + rules("nest_gap_mm") + gpd / 2)) for x in (-blen / 4, blen / 4) for s_ in (-1, 1)]
    pins = [(x, y) for x, y in pins if abs(y) < Wb / 2 - gpd]
    if pins:
        comps.append(Comp(f"Gauge pin Ø{gpd:g}", cq.Workplane("XY").circle(gpd / 2).extrude(1.5 * gpd + 3 * t).val(),
                          [(x, y, z_top - 1.5 * gpd) for x, y in pins], kind="std", std=f"Dowel / gauge pin ISO 8734 Ø{gpd:g} m6",
                          size=(gpd, gpd, 1.5 * gpd + 3 * t), color="std", drawing="none", notes=["Locate the flat blank across the slot"]))

    prof = [(-w_out / 2, 0), (w_out / 2, 0), (w_out / 2, h_out), (w_out / 2 - t, h_out), (w_out / 2 - t, t), (-w_out / 2 + t, t),
            (-w_out / 2 + t, h_out), (-w_out / 2, h_out)]
    ref = cq.Workplane("YZ").polyline(prof).close().extrude(u["length"]).translate((-u["length"] / 2, 0, z_pad + pad_h)).val()
    comps.append(Comp("Bent channel (reference)", ref, [(0.0, 0.0, 0.0)], kind="ref", size=(u["length"], w_out, h_out), color="ref",
                      drawing="none"))
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    shut = z_tshoe + shoe_h
    notes = [f"U channel in one hit: outside width {w_out:.1f} mm, flange height {h_out:.1f} mm, inside radius R{r:g}.",
             f"Closed: shut height {shut:.1f} mm; pressure pad on {len(springs)} die springs ejects the part.",
             f"Press {((die.get('press') or {}).get('machine_id')) or '-'} for {die.get('force_t') or 0:.1f} t + pad force."]
    if not pins:
        notes.append("Blank wider than the die block: locate it with gauge plates on the die set.")
    return {"name": die["name"].replace("Bending (V)", "Bending (U)"), "key": die["key"], "components": order, "notes": notes,
            "shut_height": round(shut, 1), "die_set": f"{base.get('series', '')} {base.get('size_code', '')} {SL:.0f} × {SW:.0f}",
            "rules_are_examples": rules.is_example, "punch_len": punch_h}


# ---------- master data (stage 74c: pilots) ----------

PILOT_RULES = [
    ("pilot_clearance_mm", 0.02, "mm", "Pilot Ø = pierced hole Ø − 2 × this (progressive die)"),
    ("pilot_die_relief_mm", 0.5, "mm", "Relief per side of the hole in the die plate under a pilot"),
    ("pilot_lead_t_factor", 1.5, "", "Pilot tip below the punch faces = this × sheet thickness (pilot enters before the punches cut)"),
    # stage 75: stations of every operation (notch / carrier tab / cut-off, wipe forming with a pressure pad)
    ("tab_w_min_mm", 4, "mm", "Carrier tab (part to carrier through the forming stations): width = max(this, tab_w_t_factor × t)"),
    ("tab_w_t_factor", 2, "", "Carrier tab width factor × sheet thickness"),
    ("pilot_ligament_t_factor", 0.75, "", "Carrier steel left each side of a pilot hole must be at least this × t"),
    ("notch_wall_t_factor", 1.0, "", "Thinnest wall of a notching punch (strip edge / bridge) = at least this × t"),
    ("wipe_clearance_pct", 10, "%", "Wiping punch face = inside radius + t × (1 + this %) from the die edge"),
    ("wiper_w_mm", 20, "mm", "Wiping punch width across the bend line"),
    ("wiper_w_min_mm", 6, "mm", "Narrowest wiping punch / pressure pad"),
    ("forming_steel_w_mm", 25, "mm", "Forming die steel width (under the web, along the bend line)"),
    ("pad_w_mm", 40, "mm", "Pressure pad width on the web next to the bend line"),
    ("pad_h_min_mm", 12, "mm", "Thinnest pressure pad"),
    ("spring_closed_factor", 0.75, "", "Pad spring length when the die is closed = this × free length"),
]


def seed() -> int:
    """Add the pilot Design rules rows that are missing (existing rows are never changed)."""
    from . import mould_db
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    new = [{"part_type": "sheet_metal", "parameter": n, "value": v, "text": "", "unit": u, "description": desc, "is_example": True}
           for n, v, u, desc in PILOT_RULES if ("sheet_metal", n) not in have]
    if new:
        d["design_rules"] += new
        mould_db.write(d)
    return len(new)
