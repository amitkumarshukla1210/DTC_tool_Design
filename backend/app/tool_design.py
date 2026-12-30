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
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union as _union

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
    if p.area < 0.9 * math.pi * r * r:      # a long strip with rounded corners: also all points at one distance
        return None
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


def _slope(f: dict, r_in: float, dev: float, t: float) -> dict | None:
    """A bend of less than 90°: the flange lies on a sloped die steel and the punch has the same slope (a straight wiping punch
    would stand in the metal). Section in (v from the bend edge outwards, z from the die top): under = the inside of the bend
    (the die steel's face), over = the outside (the punch's face), tip = how far the flange reaches out, deep = how far down."""
    a = math.radians(float(f.get("angle_deg") or 90))
    if a > math.radians(88) or a < math.radians(1):
        return None
    flat = max(f["length_mm"] - dev / 2, 0.0)
    arc = lambda r, end: [(r * math.sin(a * j / 12), -r_in + r * math.cos(a * j / 12)) for j in range(13)] + [
        (r * math.sin(a) + end * math.cos(a), -r_in + r * math.cos(a) - end * math.sin(a))]
    under, over = arc(r_in, flat), arc(r_in + t, flat)
    # both steels end where the flange ends, plus 1 mm along the slope
    def more(q):
        q = q + [(q[-1][0] + math.cos(a), q[-1][1] - math.sin(a))]
        return [p_ for j, p_ in enumerate(q) if j == 0 or math.dist(p_, q[j - 1]) > 1e-6]        # a sharp bend has no arc
    return {"under": more(under), "over": more(over), "tip": over[-1][0], "deep": -under[-1][1]}


def _profile(section, u0, u1, v_e, s, o):
    """A steel with the given (v, z) section along the bend line u0-u1, placed at the bend edge v_e on side s."""
    w = cq.Workplane("XZ" if o == "y" else "YZ").polyline([(v_e + s * v, z) for v, z in section]).close()
    solid = w.extrude(u1 - u0)
    b = solid.val().BoundingBox()
    return (solid.translate((0, u0 - b.ymin, 0)) if o == "y" else solid.translate((u0 - b.xmin, 0, 0))).val()


def _prior(fp: dict, t: float, gap: float) -> dict:
    """What the bends made by earlier dies mean for this bending die, in the coordinates of the flat pattern:
    up / down      [(band, height)] flanges standing on the web, against / with this stroke: openings in the upper plates and the
                   pad, or in the die plate and the die steels
    lips           {own bend index: {start, length, against}} a bent lip on the flange that is formed now
    nest           outline of the part as it is laid in"""
    out = {"up": [], "down": [], "lips": {}, "nest": None}
    prior = fp.get("prior") or []
    if not prior:
        return out
    own = len(fp["bends"])
    fl = station_plan.flanges(fp | {"bends": list(fp["bends"]) + list(prior)})
    nest, tabs = Polygon(fp["outline"]).buffer(0), []
    for f in [q for q in fl if q["i"] >= own]:
        b, s, o = prior[f["i"] - own], f["side"], f["orient"]
        dev = float(b.get("developed_mm") or 0)
        v0 = f["at"] - s * dev / 2                                       # where the bend starts
        band = Polygon(_rect(f["span"][0], f["span"][1], v0, v0 + s * (f["radius_mm"] + t), o))
        if not b.get("region"):
            nest = nest.difference(Polygon(_rect(f["span"][0] - 0.5, f["span"][1] + 0.5, v0, v0 + s * 1e4, o))).union(band)
        high = f["radius_mm"] + t + max(f["length_mm"] - dev / 2, 0)
        host = next((g for g in fl if g["i"] < own and g["flange"].contains(Point(LineString(f["line"]).interpolate(0.5, normalized=True)))), None)
        # a tab on a wall that is folded already stands out of that wall: the wall's own opening needs the room for it
        on = next((g for g in fl if g["i"] >= own and g["i"] != f["i"] and g["flange"].buffer(-1e-6).contains(Point(LineString(f["line"]).interpolate(0.5, normalized=True)))), None)
        if host is None and on is not None:
            if on["orient"] == o:
                away = 1 if f["up"] != on["up"] else -1                          # outwards / inwards over the web
                dw = float(prior[on["i"] - own].get("developed_mm") or 0) / 2
                face = on["at"] + on["side"] * (on["radius_mm"] + (t if away > 0 else 0.0) - dw)
                room = Polygon(_rect(f["span"][0], f["span"][1], face, face + on["side"] * away * high, o))
                out["up" if on["up"] > 0 else "down"].append((room.buffer(gap, join_style=2), on["radius_mm"] + t + max(on["length_mm"] - dw, 0)))
                tabs.append(room)
            continue
        if host is not None:
            out["lips"][host["i"]] = {"start": v0, "length": high, "against": f["up"] > 0, "same_line": o == host["orient"]}
        else:
            out["up" if f["up"] > 0 else "down"].append((band.buffer(gap, join_style=2), high))
    nest = _union([nest] + tabs) if tabs else nest
    out["nest"] = max(_pieces(nest, 1), key=lambda g: g.area) if not nest.is_empty else None
    return out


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
        if b.get("region"):                                      # a tab lanced out of a wall: the punch stays inside its window
            ww = min(ww, Lf + dev / 2 - (r_in + t * (1 + wc)) - max(0.5 * t, rules("tab_punch_gap_mm", 0.2)))
            if ww < rules("wiper_w_min_mm"):
                notes.append(f"Designer review needed: the wiping punch of the tab (bend {i + 1}) is only {ww:.1f} mm thick, because it works inside the "
                             "tab's own window. Its edges also cut the tab free on three sides (lancing): keep it short and guided.")
            ww = max(ww, rules("tab_punch_min_mm", 0.5))
        ds_w = rules("forming_steel_w_mm")
        for q in fl:                                             # the opposite flange is formed in the same stroke: half the web for each steel
            if q["i"] in bend_ids and q["i"] != i and q["orient"] == o and q["side"] == -s and min(q["span"][1], f["span"][1]) > max(q["span"][0], f["span"][0]):
                ds_w = min(ds_w, (abs(q["at"] - f["at"]) - dev / 2 - float(k["fp"]["bends"][q["i"]].get("developed_mm") or 0) / 2) / 2)
        sl = _slope(f, r_in, dev, t)
        reach = (sl["tip"] + 1) if sl else r_in + t * (1 + wc)   # how far the formed flange stands out from the bend edge
        if f.get("up", -1) > 0:
            notes.append(f"Designer review needed: bend {i + 1} goes the other way than the rest: this station must form it upwards (die steel in the upper "
                         "half, wiping punch in the lower half); the steels shown are for a downward bend. Stage dies turn the part over instead.")
        steel = _rect(u0, u1, v_e - s * ds_w, v_e + s * (sl["over"][-1][0] + gap if sl else 0.0), o)
        wiper = _rect(u0, u1, v_e + s * 0.5, v_e + s * sl["over"][-1][0], o) if sl else _rect(u0, u1, v_face, v_face + s * ww, o)
        if not sl:                                               # bends along x and y in one die: the steels meet at the corners of the web
            clear = Polygon(steel)
            for x_k, other in k.setdefault("steels", []):
                clear = clear.difference(other) if abs(x_k - x_st) < 1e-6 else clear
            clear = max(_pieces(clear, 0.0), key=lambda g_: g_.area, default=None)
            if clear is not None and clear.area > 0:
                steel = _pts_of(clear)
            for q in fl:                                          # and stop where the web ends at the bend of the other steel
                if q["i"] in bend_ids and q["orient"] != o:
                    dq, qv = float(k["fp"]["bends"][q["i"]].get("developed_mm") or 0), q["at"] + (k["oy"] if o == "y" else k["ox"] + x_st)
                    e_, qu = qv - q["side"] * dq / 2, (k["ox"] + x_st) if o == "y" else k["oy"]
                    zone = _rect(q["span"][0] + qu - 5, q["span"][1] + qu + 5, e_, e_ + q["side"] * (q["length_mm"] + dq + 5), q["orient"])
                    rest = max(_pieces(Polygon(steel).difference(Polygon(zone)), 0.0), key=lambda g_: g_.area, default=None)
                    steel = _pts_of(rest) if rest is not None else steel
        k.setdefault("steels", []).append((x_st, Polygon(steel)))
        lip = (k.get("prior") or {}).get("lips", {}).get(i)
        straight = None
        if lip and lip["same_line"]:
            straight = abs(lip["start"] + (k["oy"] if o == "x" else k["ox"] + x_st) - v_e) - dev      # flat part of the flange up to the lip
            if lip["against"]:                              # the lip stands up beside the wiping punch
                ww = max(min(ww, straight + dev - (r_in + t * (1 + wc)) - gap), 2.0)
                if not sl:
                    wiper = _rect(u0, u1, v_face, v_face + s * ww, o)
                    k.setdefault("lip_rooms", []).append(_rect(u0 - gap, u1 + gap, v_e, v_face + s * (gap + math.hypot(straight + dev, lip["length"])), o))
                    k["st"].opening(_move(_rect(u0 - gap, u1 + gap, v_face + s * ww, v_face + s * (ww + 2 * gap + math.hypot(straight + dev, lip["length"])), o), DL / 2, DW / 2),
                                    f"Room for the lip bent before (bend {i + 1})")
            else:
                notes.append(f"Designer review needed: the lip bent before turns in under the web when bend {i + 1} closes: the part cannot be lifted "
                             "off, it must slide out along the bend line (slim die steel), or the lip is closed last with a cam.")
        if float(f.get("angle_deg") or 90) > 92:
            notes.append(f"Designer review needed: bend {i + 1} is {f['angle_deg']:.0f}°, more than 90°: a straight press stroke bends only to 90°. "
                         "It needs one more operation (cam bending or a rotary bender) after this one; the steels shown bend it to 90°.")
        for x_k, ko in k.get("keep_out") or []:                 # stage 77c: relieved round the cut-off punch at this station
            if abs(x_k - x_st) < 1e-6 and Polygon(wiper).intersects(ko):
                rest = max(_pieces(Polygon(wiper).difference(ko)), key=lambda g_: g_.area, default=None)
                if rest is not None:
                    wiper = _pts_of(rest)
        relief = _rect(u0 - gap, u1 + gap, v_e, max(v_e + s * (Lf + dev / 2 + gap), v_face + s * (ww + gap), key=lambda v: s * v), o)
        lift = (sl["deep"] if sl else Lf - dev / 2 + r_in) + t  # depth of the formed flange below the die top
        k["dp"].opening(_move(steel, DL / 2, DW / 2), f"Pocket for the forming die steel (bend {i + 1})", rules.text("fit_insert", "H7"))
        for pl, (ox_, oy_), lab in ((k["dp"], (DL, DW), "die plate"), (k["bp"], (DL, DW), "backing plate")) if not sl else ():
            pl.opening(_move(relief, ox_ / 2, oy_ / 2), f"Flange relief (bend {i + 1}): the flange swings down here")
        if sl and sl["deep"] > k["DH"] - 10:
            notes.append(f"Designer review needed: the sloped flange of bend {i + 1} is {sl['deep']:.0f} mm deep, the die plate {k['DH']:.0f} mm: "
                         "choose a thicker die plate.")
        if lift + gap > deep and not sl:
            k["bshoe"].opening(_move(relief, SL / 2, SW / 2), f"Flange relief (bend {i + 1}) through the bottom shoe")
            if lift + gap > deep + k["shoe_h"]:
                notes.append(f"Bend {i + 1}: the {lift:.0f} mm flange goes below the bottom shoe: the press bolster needs an "
                             "opening under it (or bend it up with a cam).")
        # the formed flange travels on to the cut-off: a channel (bend line along the feed) or a pocket at each later station
        wall = lambda d_: _rect(u0 - gap, u1 + gap, v_e, v_e + s * (reach + gap), o) if o == "x" else \
            _rect(u0 - gap, u1 + gap, v_e + d_, v_e + d_ + s * (reach + gap), o)
        if later:
            if o == "x":
                ch = _rect(u1 + gap if sl else u0 - gap, DL / 2 + 1, v_e, v_e + s * (reach + gap), "x")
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
        for band, _h in (k.get("prior") or {}).get("down", []):
            bb_ = _move(_pts_of(band), k["ox"] + x_st - x0, k["oy"] - y0)
            blk = blk.cut(_prism(bb_, -0.01, k["DH"] + 0.02))
        if len(blk.val().Solids()) > 1:                                # thin leftovers beside a flange bent before
            blk = cq.Workplane(obj=max(blk.val().Solids(), key=lambda q: q.Volume()))
        if sl:
            sec = [(-ds_w, 0.0)] + sl["under"] + [(sl["over"][-1][0] + gap, sl["under"][-1][1]), (sl["over"][-1][0] + gap, -k["DH"]), (-ds_w, -k["DH"])]
            blk = cq.Workplane(obj=_profile(sec, u0, u1, v_e, s, o).translate(cq.Vector(-x0, -y0, k["DH"])))
        comps.append(Comp(f"Forming die steel (bend {i + 1})", blk.val(), [(x0, y0, k["z_die"])], material=sm, hardness=sh, color="hard",
                          size=(sp_.bounds[2] - x0, sp_.bounds[3] - y0, k["DH"]), drawing="solid",
                          notes=[f"Bend edge radius R{r_in:g} = inside radius of the part; {f['angle_deg']:g}° bend",
                                 "Pocketed in the die plate, on the backing plate; 2 screws from below + 2 dowels",
                                 rules.text("heat_treat_note"), f"Working faces {rules.text('finish_working')}"]))
        z_tip = k["die_top"] - min(lift + 1, r_in + t + rules("wipe_past_mm", 10))
        if straight is not None and lip["against"] and not sl:
            z_tip = k["die_top"] - (r_in + straight) + 1       # stops above the lip
        wl = k["z_pback"] - z_tip
        wp_ = Polygon(wiper)
        x0, y0 = wp_.bounds[0], wp_.bounds[1]
        body = _prism(_move(wiper, -x0, -y0), 0, wl)
        if sl:
            over = [q for q in sl["over"] if q[0] > 0.5]
            first = next(q for q in sl["over"] if q[0] > 0.5)
            low = min(z for _, z in over)
            top_ = k["z_pback"] - k["die_top"]
            z_tip, wl = k["die_top"] + low, top_ - low
            sec = [(0.5, top_), (0.5, max(first[1], t if first is sl["over"][0] else first[1]) + 0.02)] + over + [(over[-1][0], top_)]
            body = cq.Workplane(obj=_profile(sec, u0, u1, v_e, s, o).translate(cq.Vector(-x0, -y0, -low)))
        k["hp"].opening(_move(wiper, DL / 2, DW / 2), f"Wiping punch seat (bend {i + 1})", rules.text("fit_punch"))
        k["st"].opening(_move(_offset(wiper, gap), DL / 2, DW / 2), f"Wiping punch opening + gap (bend {i + 1})")
        wm, wh = _mat(rules, _line(k["lines"], "Bending punch"), k["die_mat"])
        comps.append(Comp(f"Wiping punch (bend {i + 1})", body.val(), [(x0, y0, z_tip)], material=wm, hardness=wh, color="hard",
                          size=(wp_.bounds[2] - x0, wp_.bounds[3] - y0, wl), drawing="solid",
                          notes=[f"Sloped face for the {f['angle_deg']:g}° bend, R{r_in + t:g} at the bend; bottoms the flange on the die steel" if sl else
                                 f"Face {r_in + t * (1 + wc):.2f} mm from the die edge = R{r_in:g} + t × (1 + {wc * 100:g} %)",
                                 f"Wipes the {Lf:.1f} mm flange down: tip {k['die_top'] - z_tip:.1f} mm below the die top",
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
    clamp_area = unary_union(pads)
    for band, _h in (k.get("prior") or {}).get("up", []):
        clamp_area = clamp_area.difference(Polygon(_move(_pts_of(band), k["ox"] + x_st, k["oy"])))
    if (k.get("prior") or {}).get("nest") is not None:
        clamp_area = clamp_area.intersection(Polygon(_move(_pts_of(k["prior"]["nest"]), k["ox"] + x_st, k["oy"])))
    x_f, pressed = k.get("pressed_at") or (None, Polygon())           # rib forming steels of the same stroke: the pad and its springs stand beside them
    pressed = pressed if x_f is not None and abs(x_f - x_st) < 1e-6 else Polygon()
    if not pressed.is_empty:
        clamp_area = clamp_area.difference(pressed.buffer(gap, join_style=2)).buffer(-1.5, join_style=2).buffer(1.5, join_style=2)
    sod_all = sod
    for n_, pad in enumerate(_pieces(clamp_area), start=1):
        sod = sod_all
        pts = _pts_of(pad)
        x0, y0, x1, y1 = pad.bounds
        solid_ = _prism(_move(pts, -x0, -y0), 0, pad_top - pad_bot)
        frame = [list(r_.coords) for r_ in pad.interiors if Polygon(r_).area > 100]           # bends all round: a frame along them, open over the web
        for r_ in frame:
            solid_ = solid_.cut(_prism(_move(r_, -x0, -y0), -1, pad_top - pad_bot + 2))
        comps.append(Comp(f"Pressure pad (station {no}" + (f", {n_})" if len(_pieces(clamp_area)) > 1 else ")"),
                          solid_.val(), [(x0, y0, pad_bot)], material=pm, hardness=ph,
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
        if frame or len({f_["orient"] for f_ in fl if f_["i"] in bend_ids}) > 1:              # clamps along x and y: springs all round
            spots = _spread(Polygon(pts).buffer(-(sod / 2 + 0.6)).intersection(pad.buffer(-0.2 * sod)), max(4, 2 * int(rules("pad_springs"))), sod + 6) or spots
        if any(Point(p).buffer(sod / 2 + 1).intersects(pressed) for p in spots):
            boxes = [(c_w.locs[0], c_w.size) for c_w in comps if c_w.name.startswith("Wiping punch")]
            away = unary_union([pressed] + [Polygon(_rect(q[0], q[0] + s_[0], q[1], q[1] + s_[1], "x")) for q, s_ in boxes])
            for sod in [d_ for d_ in (sod_all, 20, 16, 12.5, 10) if d_ <= sod_all]:
                spots = _spread(Polygon(pts).buffer(-0.2 * sod).difference(away.buffer(sod / 2 + 1)), n_sp, sod + 5)
                if spots:
                    break
        for (x, y) in spots:
            k["hp"].hole(x + DL / 2, y + DW / 2, sod + 1, "thru", f"Ø{sod + 1:g} spring pocket (pressure pad)")
        comps.append(Comp(f"Die spring Ø{sod:g} × {sl_:g} (pad, station {no})",
                          cq.Workplane("XY").circle(sod / 2).circle(sod / 2 - min(4, sod / 4)).extrude(k["z_pback"] - pad_top).val(),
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

def die_design(part: dict, fp: dict, t: float, die: dict, lines: list, strip: dict | None = None, post: dict | None = None) -> dict:
    """3D design of one die stage: {components, name, notes, stack, rules_are_examples}.
    post (drawn_pierce_design): the drawn part stands on a die post of its inside shape {solid, part, h}; the holes of its bottom
    are pierced into the post, a spring stripper on the punches holds the part and strips it."""
    from . import die_forms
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
    if ops & {"blank", "trim"}:
        # both stock guides stand on the die plate and hold their screws: a thick sheet's carrier moves the strip to one side
        prog = bool(die.get("progressive"))
        e_ = float((strip or {}).get("edge_mm") or max(2.0, 1.5 * t))
        s_ = float(die["strip_w"]) if prog and die.get("strip_w") else fp["width_mm"] + 2 * e_
        need = 2 * ((float((strip or {}).get("carrier_mm") or 0) / 2 if prog else 0.0) + s_ / 2 + gap + 2 * (sd + 1))
        if need > DW + 0.5:
            notes.append(f"Die plate {_round_up(need, 5):g} mm wide instead of {DW:g} mm: both stock guides and their M{sd:g} screws must stand on it.")
            DW = float(_round_up(need, 5))
    prior = _prior(fp, t, gap)
    pressed = fp.get("formed") or {"items": [], "missed": 1 if "form" in ops else 0, "flat": None}          # ribs, beads, turned-up edges (die_forms): formed here or before
    features = pressed["items"] if pressed["items"] and ("form" in ops or pressed.get("before")) else []
    if "bend" in ops:
        deep = max((sl["deep"] for f in station_plan.flanges(fp) if (sl := _slope(f, f["radius_mm"], float(fp["bends"][f["i"]].get("developed_mm") or 0), t))), default=0)
        if deep + 10 > DH:
            notes.append(f"Die plate {_round_up(deep + 10, 5):g} mm thick instead of {DH:g} mm: the sloped flange is {deep:.0f} mm deep.")
            DH = float(_round_up(deep + 10, 5))
    if fp.get("over"):
        notes.append("Lay the part in with its other face up: the bends of this die go down." if not die.get("progressive") else
                     "The strip runs with the other face up than on the strip layout (seen from below): the bends go down.")
    if "bend" in ops and not fp.get("bends") and not die.get("progressive"):
        raise DesignError("The flat pattern has no bend line for the bending die.")
    if ops & {"draw"}:
        notes.append("Drawing operation: punch, die ring and blank holder are sized in the tool cost only - model them from the part.")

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
    die_top = z_die + DH + (post["h"] if post else 0.0)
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
    sx = [] if post else [(DL / 2, se), (DL / 2, DW - se)]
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
    if post:
        comps += _post_comps(post, holes, c, rules, lines, die_mat, tol, dp, bp, sd, se, z_back, z_die, DH, back_h, DL, DW, notes)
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
    elif post:
        loc_note = "the drawn part located on its inside by the die post, its rim on the die plate"
    else:
        nest = Plate(DL, DW, guide_h)
        laid = _move(_pts_of(prior["nest"]), ox, oy) if prior["nest"] is not None else outline
        nest.opening(_move(_offset(laid, gap), DL / 2, DW / 2), "Nest pocket = blank + gap", f"+{gap:g} per side")
        for (x, y) in sx:
            nest.hole(x, y, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        comps.append(nest.comp("Nest plate", [(-DL / 2, -DW / 2, die_top)], live=True, material=gm, hardness=gh, color="plate",
                               notes=plate_notes))
        loc_note = "blank located in the nest plate"
    # fixed stripper on the guides / nest
    z_str = die_top + (t if post else guide_h)          # drawn part: the spring stripper lies on the part
    st = Plate(DL, DW, strip_h)
    for kind, pts in punch_pts:
        st.opening(_move(_offset(pts, rules("stripper_opening_mm")), DL / 2, DW / 2), "Punch opening + gap")
    for (x, y, pdia) in pilots:
        st.hole(x + DL / 2, y + DW / 2, pdia + 2 * rules("stripper_opening_mm"), "thru", "Pilot opening + gap")
    # a formed part stands up to its flange height in the die: a stripper fixed on the lower half would lock it in (audit of
    # 25 Dec 2026), so it is spring loaded on the upper half and goes up with the punches
    spring = bool(post or forms or features)
    for (x, y) in ([] if spring else sx):
        st.hole(x, y, sd + 1, "cbore", f"M{sd:g}", cb_d=1.6 * sd + 1, cb_h=sd + 1)
    sm, shd = _mat(rules, _line(lines, "Stripper plate"), base_mat)
    comps.append(st.comp("Stripper plate (spring)" if spring else "Stripper plate (fixed)", [(-DL / 2, -DW / 2, z_str)], live=True, material=sm, hardness=shd, color="plate",
                         notes=plate_notes + [f"Punch openings + {rules('stripper_opening_mm'):g} mm per side"]
                              + (["Spring loaded, held by stripper bolts in the punch holder: goes up with the punches so the part can be "
                                  "lifted " + ("off the post" if post else "out of the flange reliefs")] if spring else [])))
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
    comps.append(pb.comp("Backing plate (punch)", [(-DL / 2, -DW / 2, z_pback)], live=True, material=g, hardness=hd, color="hard",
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
    if post:
        comps += _stripper_springs(rules, [pts for _, pts in punch_pts], corners, hp, z_str + strip_h, z_pback, DL, DW, notes)
        ring = Polygon(_rim_outline(post["part"], t)).buffer(0)
        comps += _part_lifters(rules, _rim_spots(ring, Polygon(_outline_at(post["solid"], 0.0) or list(ring.exterior.coords)), rules("lifter_pin_d_mm", 10)),
                               post["h"] + 2, die_top - post["h"], [(dp, z_die), (bp, z_back), (bshoe, z_bshoe)], z_bshoe + 10, DL, DW, SL, SW, notes)
    if forms or features or ("form" in ops and pressed["missed"]):
        k = {"rules": rules, "t": t, "fp": fp, "flanges": station_plan.flanges(fp), "web": station_plan.web(fp | {"bends": list(fp["bends"]) + list(fp.get("prior") or [])}), "prior": prior, "DL": DL, "DW": DW,
             "SL": SL, "SW": SW, "DH": DH, "back_h": back_h, "shoe_h": shoe_h, "z_die": z_die, "die_top": die_top, "z_pback": z_pback, "edge": edge,
             "z_str_top": z_str + strip_h, "ox": ox, "oy": oy, "keep_out": keep_out, "dp": dp, "bp": bp, "bshoe": bshoe, "st": st, "hp": hp, "lines": lines, "die_mat": die_mat,
             "ts": ts, "pb": pb, "z_str": z_str, "strip_h": strip_h, "pback_h": pback_h, "z_bshoe": z_bshoe, "z_tshoe": z_tshoe,
             "mat": lambda name: _mat(rules, _line(lines, name), base_mat if "pad" in name else die_mat)}
        x_form = next((xs[i] for i, s_ in enumerate(sp["stations"]) if "form" in s_["ops"]), None) if sp else 0.0 if "form" in ops else None
        flat_ = Polygon(pressed["flat"]).buffer(0) if pressed["flat"] else None
        steels_at, lift_ = ((), ()), 0.0
        if x_form is not None and "form" in ops:                 # the punches and inserts that press the ribs and turn the edges up
            from shapely.geometry import LineString
            own_ = [list(LineString(b["line"]).buffer(float(b.get("developed_mm") or 0) / 2 + rules("pad_w_mm") + 1, cap_style=2).exterior.coords) for _x, ids, _n in ([] if sp else forms) for b in (fp["bends"][i] for i in ids)]
            fc, fn, steels_at = die_forms.tool(k, features, x_form, flat_ if flat_ is not None else k["web"], [_move(p, ox + x_form, oy) for p in own_], pressed["missed"])
            comps += fc
            notes += fn
            k["pressed_at"] = x_form, _union([Polygon(p) for p in steels_at[1]])
            lift_ = max([q["h"] + t + max(1.0, q["h"]) if q["up"] > 0 else q["h"] for q in features] or [0.0])
        elif features:
            lift_ = max(q["h"] if q["up"] < 0 else 0.0 for q in features)
        rooms_at = [x for x in xs if x > x_form + 1e-6] if x_form is not None else [0.0]
        for x_ in rooms_at if features else []:
            die_forms.rooms(k, features, x_)
        k["no_lift"] = [_move(o, DL / 2, DW / 2) for o in steels_at[0]] + [_move(q["area"], ox + x_ + DL / 2, oy + DW / 2) for q in features for x_ in (xs if sp else [0.0])]
        for x_st, ids, no in forms:
            fc, fn = _wipe_station(k, x_st, ids, [x for x in xs if x > x_st + 1e-6], no)
            comps += fc
            notes += fn
        for x_ in ([x_form] if x_form is not None else []) + rooms_at if features else []:
            die_forms.relieve(comps, features, (ox + x_, oy, die_top), t, rules("stripper_opening_mm"), steels_at if x_ == x_form else ())
        # flanges bent by an earlier die: they stand up through the upper plates, or hang down into the die plate
        for band, high in prior["up"]:
            pts = _move(_pts_of(band), ox, oy)
            for pl_, z_ in ((st, z_str), (hp, z_holder), (pb, z_pback)):
                if die_top + high + gap > z_:
                    pl_.opening(_move(pts, DL / 2, DW / 2), "Room for the flange bent before")
            if die_top + high + gap > z_tshoe:
                notes.append(f"Designer review needed: a flange bent before stands {high:.0f} mm up and reaches the top shoe: longer punches are needed.")
        for band, high in prior["down"]:
            pts = _move(_pts_of(band), ox, oy)
            for pl_, z_, L_, W_ in ((dp, die_top, DL, DW), (bp, z_back + back_h, DL, DW), (bshoe, z_bshoe + shoe_h, SL, SW)):
                if die_top - high - gap < z_:
                    pl_.opening(_move(pts, L_ / 2, W_ / 2), "Room for the flange bent before")
        for c_ in comps:                                     # the nest is open where a punch or a pad comes down beside the part
            if c_.name == "Nest plate":
                for r_ in k.get("lip_rooms") or []:
                    nest.opening(_move(r_, DL / 2, DW / 2), "Room for the lip bent before")
                for q_ in comps:
                    if q_.name.startswith(("Wiping punch", "Pressure pad")):
                        b_ = q_.shape.BoundingBox()
                        r_ = _rect(b_.xmin + q_.locs[0][0], b_.xmax + q_.locs[0][0], b_.ymin + q_.locs[0][1], b_.ymax + q_.locs[0][1], "x")
                        nest.opening(_move(_offset(r_, gap), DL / 2, DW / 2), "Room for the " + q_.name.split(" (")[0].lower())
        used = [_move(o["pts"], -DL / 2, -DW / 2) for o in st.openings] + \
               [[[h["x"] - DL / 2 + h["d"] / 2 * a, h["y"] - DW / 2 + h["d"] / 2 * b] for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))] for h in st.holes]
        comps += _stripper_springs(rules, used, corners, hp, z_str + strip_h, z_pback, DL, DW, notes)
        comps += _part_lifters(rules, _web_spots(k, [x for x in xs if x >= min([f_[0] for f_ in forms] + ([x_form] if x_form is not None else [])) - 1e-6] if sp else [0.0], used), max(_flange_lift(k, forms), lift_) + 2,
                               die_top, [(dp, z_die), (bp, z_back), (bshoe, z_bshoe)], z_bshoe + 10, DL, DW, SL, SW, notes, strip=bool(sp))
        if comps[-1].name.startswith("Part lifter"):           # a pin under a narrow web goes through the die steel
            for c_ in comps:
                if c_.name.startswith("Forming die steel"):
                    b_ = c_.shape.BoundingBox()
                    x0_, y0_ = c_.locs[0][:2]
                    bores = [cq.Solid.makeCylinder(comps[-1].size[0] / 2 + 0.1, b_.zlen + 2, cq.Vector(x - x0_, y - y0_, -1)) for x, y, _z in comps[-1].locs
                             if -20 < x - x0_ < c_.size[0] + 20 and -20 < y - y0_ < c_.size[1] + 20]
                    if bores:
                        c_.shape = c_.shape.cut(*bores)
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
    elif post:
        pb_ = post["part"].BoundingBox()
        comps.append(Comp("Drawn part (reference)", post["part"], [(0.0, 0.0, z_die + DH)], kind="ref",
                          size=(pb_.xlen, pb_.ylen, pb_.zlen), color="ref", drawing="none"))
    elif not features and (not fp.get("bends") or ops & {"blank", "pierce", "trim"}):
        # the sheet as it leaves this die: the holes are in it when this die or one before it pierces them (it was the other way round)
        from .stage_parts import _plate                      # all holes in one step: one cut per hole took a minute with 45 slots
        with_holes = "pierce" in ops or "pierce" in (die.get("made_before") or ()) or not ops & {"blank", "trim"}
        comps.append(Comp("Workpiece (reference: blank)", _plate(outline, holes if with_holes else [], t), [(0.0, 0.0, die_top)], kind="ref", size=(fp["length_mm"], fp["width_mm"], t),
                          color="ref", drawing="none"))
    else:
        if forms:                                    # the part as it stands in the closed die (every flange of this die down)
            from .stage_parts import fold
            try:
                own = [b | {"up": -1, "angle_deg": min(float(b.get("angle_deg") or 90), 90.0)} for b in fp["bends"]]
                ids_ = {i for _, ids, _ in forms for i in ids} | set(range(len(own), len(own) + len(fp.get("prior") or [])))
                bent = die_forms.on_sheet(fold(fp | {"bends": own + list(fp.get("prior") or [])}, t, ids_), pressed if features else {"items": []}, t)
                bb_ = bent.BoundingBox()
                comps.append(Comp("Bent part (reference)", bent.translate(cq.Vector(ox, oy, 0)), [(0.0, 0.0, die_top)], kind="ref",
                                  size=(bb_.xlen, bb_.ylen, bb_.zlen), color="ref", drawing="none"))
            except Exception as exc:                 # noqa: BLE001 - a shape the kernel cannot fold: said, not hidden
                notes.append(f"Designer review needed: the bent part could not be placed in the die for the motion check ({exc}).")
        else:
            from .stage_parts import _plate
            flat = _plate(outline, holes, t)
            if features:                             # the sheet with its ribs and turned-up edges, as it leaves this die
                try:
                    flat = die_forms.on_sheet(_plate(fp["outline"], fp["holes"], t), pressed, t).translate(cq.Vector(ox, oy, 0))
                except Exception as exc:             # noqa: BLE001 - said, not hidden
                    notes.append(f"Designer review needed: the ribs / turned-up edges could not be shown on the sheet ({exc}).")
            bb_ = flat.BoundingBox()
            comps.append(Comp("Formed part (reference)" if features else "Workpiece (reference: blank before bending)", flat, [(0.0, 0.0, z_sheet)], kind="ref",
                              size=(bb_.xlen, bb_.ylen, bb_.zlen), color="ref", drawing="none"))
    refresh(comps)
    from .mould_seats import loose_blocks
    loose_blocks(comps, sd, notes)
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
           "rules_are_examples": rules.is_example, "punch_len": plen, "form_want": len(pressed["items"]) + pressed["missed"] if "form" in ops else 0}
    out["review"] = review(out, fp, die)
    bad = [r for r in out["review"] if not r["ok"]]
    out["notes"].insert(0, f"Design review: {len(out['review']) - len(bad)} of {len(out['review'])} checks passed"
                        + (": " + "; ".join(r["check"] for r in bad) if bad else "."))
    return out


def _post_comps(post, holes, c, rules, lines, die_mat, tol, dp, bp, sd, se, z_back, z_die, DH, back_h, DL, DW, notes) -> list:
    """The die post of a piercing die for a drawn part: inside shape of the part, cutting edges of every bottom hole on its top,
    screwed from below through the die plate (screws kept clear of the holes)."""
    solid, h = post["solid"], post["h"]
    bb = solid.BoundingBox()
    cuts = [_prism(_offset(o, c), bb.zmin - 1, bb.zlen + 2).val() for o in holes]
    foot = _outline_at(solid, max(bb.zmin, 0.0)) or [[bb.xmin, bb.ymin], [bb.xmax, bb.ymin], [bb.xmax, bb.ymax], [bb.xmin, bb.ymax]]
    room, taken = Polygon(foot).buffer(-(sd + 2)), [Polygon(o).buffer(c + sd) for o in holes]
    grip = min(1.5 * sd, h - 3.0)
    spots = []
    if grip >= 0.6 * sd and not room.is_empty:
        x0, y0, x1, y1 = room.bounds
        for ax, ay in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            best = None
            for i in range(41):
                for j in range(41):
                    p = Point(ax + (x1 + x0 - 2 * ax) / 2 * i / 40, ay + (y1 + y0 - 2 * ay) / 2 * j / 40)
                    if (best is None or i + j < best[0]) and room.buffer(1e-6).contains(p) and not any(q.contains(p) for q in taken):
                        best = (i + j, p)
            if best and all(best[1].distance(Point(s)) > 3 * sd for s in spots):
                spots.append((best[1].x, best[1].y))
    out = []
    if len(spots) >= 2:
        for x, y in spots:
            cuts.append(cq.Workplane("XY").workplane(offset=bb.zmin - 0.01).center(x, y).circle(sd * 0.85 / 2).extrude(grip + 1).val())
            dp.hole(x + DL / 2, y + DW / 2, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance (die post)")
            bp.hole(x + DL / 2, y + DW / 2, sd + 1, "cbore", f"M{sd:g} (die post)", from_top=False, cb_d=1.6 * sd + 1, cb_h=min(sd + 1, back_h - 2))
        head = min(sd + 1, back_h - 2)
        L = math.floor(back_h - head + DH + grip)
        body = cq.Workplane("XY").circle(sd / 2).extrude(L).union(cq.Workplane("XY").workplane(offset=-min(sd, head)).circle(0.75 * sd)
                                                                 .extrude(min(sd, head))).val()
        sline = _line(lines, "Screws")
        out.append(Comp(f"Socket head cap screw M{sd:g} × {L:g} (die post)", body, [(x, y, z_back + head) for x, y in spots], kind="std",
                        make=sline.get("make") or "", std=f"ISO 4762 M{sd:g} × {L:g} - 12.9", size=(1.5 * sd, 1.5 * sd, L + sd),
                        color="screw", drawing="none"))
    else:
        notes.append("Die post: no room for screws between the holes: hold it in a pocket of the die plate with a heel (die designer).")
    pm, ph = _mat(rules, _line(lines, "Piercing post", "Die plate"), die_mat)
    body = solid.cut(*cuts) if cuts else solid
    out.insert(0, Comp("Die post (drawn part)", body, [(0.0, 0.0, z_die + DH)], material=pm, hardness=ph, color="hard",
                       size=(bb.xlen, bb.ylen, bb.zlen), drawing="solid",
                       notes=[f"Outside = inside of the drawn part, {rules('nest_gap_mm'):g} mm clearance per side ground in: locates the part",
                              f"{len(holes)} die opening(s) on the top = hole + {c:.3f} mm per side, {tol['die_opening_tol']}; land "
                              f"{rules('die_land_mm'):g} mm then {rules('die_relief_deg'):g}° relief", tol["heat_treat_note"]]))
    notes.append(f"Piercing after the draw: the drawn part stands open side down on a {h:.1f} mm high die post of its inside shape; the holes "
                 "are pierced through the flat bottom into the post, so the draw does not stretch them.")
    return out


def _flange_lift(k: dict, forms: list) -> float:
    """How deep the formed flanges stand in the die: the part must be lifted this far to come out."""
    ids = {i for _, b, _ in forms for i in b}
    return max([f["length_mm"] - float(k["fp"]["bends"][f["i"]].get("developed_mm") or 0) / 2 + f["radius_mm"] + k["t"]
                for f in k["flanges"] if f["i"] in ids] or [0.0])


def _web_spots(k: dict, stations: list, used: list) -> list:
    """Places for lifter pins under the web of the part, clear of every opening of the die plate (die steels, reliefs, slugs)."""
    from shapely.ops import unary_union
    d = k["rules"]("lifter_pin_d_mm", 10)
    dp = k["dp"]
    taken = unary_union([Polygon(o["pts"]).buffer(d / 2 + 2) for o in dp.openings if not o["label"].startswith("Pocket for the forming die steel")]
                        + [Polygon(p).buffer(d / 2 + 2) for p in k.get("no_lift") or []]
                        + [Point(h["x"], h["y"]).buffer(h["d"] / 2 + d / 2 + 2) for h in dp.holes])
    out = []
    for x_st in stations:
        room = Polygon(k["web"]).buffer(-d / 2 - 1) if k["web"].geom_type == "Polygon" else k["web"].buffer(-d / 2 - 1)
        from shapely.affinity import translate
        room = translate(room, k["ox"] + x_st + k["DL"] / 2, k["oy"] + k["DW"] / 2).difference(taken)
        for g in sorted(_pieces(room, 0.5), key=lambda q: -q.area)[:2]:
            x0, y0, x1, y1 = g.bounds
            for q in (((x0, y0), (x1, y1)) if max(x1 - x0, y1 - y0) > 3 * d else (g.representative_point().coords[0],)):
                n = g.exterior.interpolate(g.exterior.project(Point(q))) if not g.contains(Point(q)) else Point(q)
                if all(math.dist((n.x, n.y), o) > 1.5 * d for o in out):
                    out.append((n.x, n.y))
    return [(x - k["DL"] / 2, y - k["DW"] / 2) for x, y in out]


def _rim_spots(ring, inside, d: float) -> list:
    """Four places under the rim of a drawn part standing open side down: in the flange, or just outside the wall."""
    band = ring.difference(inside)
    mid = band.buffer(-(d / 2 + 0.3))
    line = inside.buffer(d / 2 + 0.3, join_style=2).exterior
    if not mid.is_empty:
        line = max((g for g in getattr(mid, "geoms", [mid])), key=lambda g: g.area).exterior
    return [(p.x, p.y) for p in (line.interpolate(f, normalized=True) for f in (0.125, 0.375, 0.625, 0.875))]


def _part_lifters(rules, spots: list, stroke: float, z_top: float, plates: list, z_low: float, DL, DW, SL, SW, notes: list, strip: bool = False) -> list:
    """Spring lifter pins, flush with the lower steel in the closed die: they lift the part (or the strip) when the press opens."""
    d = rules("lifter_pin_d_mm", 10)
    what = "strip" if strip else "part"
    if len(spots) < (1 if strip else 2):
        notes.append(f"Designer review needed: no room for lifter pins under the {what}: it has to be lifted {stroke:.1f} mm to come out of the die.")
        return []
    for x, y in spots:
        for pl, z in plates:
            if z < z_top - 0.01:
                deep = pl.H if z >= z_low else None
                off = (pl.L / 2, pl.W / 2)
                if deep is None:
                    pl.hole(x + off[0], y + off[1], d + 0.2, "blind", f"Ø{d + 0.2:g} pocket for the {what} lifter and its spring", depth=z + pl.H - z_low)
                else:
                    pl.hole(x + off[0], y + off[1], d + 0.2, "thru", f"Ø{d + 0.2:g} {what} lifter")
    L = z_top - z_low
    notes.append(f"{len(spots)} spring lifter pins Ø{d:g} lift the {what} {stroke:.1f} mm when the press opens, so nothing stays in the die.")
    return [Comp(f"Part lifter Ø{d:g}" if not strip else f"Part lifter Ø{d:g} (strip)", cq.Workplane("XY").circle(d / 2).extrude(L).val(), [(x, y, z_low) for x, y in spots], kind="std",
                 std=f"Spring lifter pin Ø{d:g}, stroke ≥ {stroke:.1f} mm", size=(d, d, L), color="std", drawing="none",
                 notes=[f"Stroke {stroke:.1f} mm; head and spring in the bottom shoe"])]


def _stripper_springs(rules, punches: list, corners: list, hp, z0: float, z1: float, DL: float, DW: float, notes: list) -> list:
    """Die springs between the spring stripper and the punch backing plate, clear of the punches and the corner screws."""
    sod, sl = rules("spring_od_mm"), rules("spring_len_mm")
    polys = [Polygon(p).buffer(sod / 2 + 4) for p in punches]
    keep = [Point(x - DL / 2, y - DW / 2).buffer(sod) for x, y in corners]
    spots, m = [], sod / 2 + 4
    for sx_, sy_ in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        for k in range(0, 60):
            f = 1 - k / 60
            found = next((p for p in ((sx_ * (DL / 2 - m) * f, sy_ * (DW / 2 - m)), (sx_ * (DL / 2 - m), sy_ * (DW / 2 - m) * f))
                          if not any(q.contains(Point(p)) for q in polys + keep)
                          and all(math.dist(p, s) > sod + 4 for s in spots)), None)
            if found:
                spots.append(found)
                break
    if len(spots) < 2:
        notes.append("Spring stripper: no room for the die springs beside the punches: choose a bigger die plate or gas springs.")
        return []
    for x, y in spots:
        hp.hole(x + DL / 2, y + DW / 2, sod + 1, "thru", f"Ø{sod + 1:g} spring pocket (stripper)")
    if z1 - z0 < 0.5 * sl:
        notes.append(f"Stripper springs closed to {z1 - z0:.1f} mm of {sl:g} mm: use shorter springs or a longer punch (Sizing rules → punch_len_mm).")
    return [Comp(f"Die spring Ø{sod:g} × {sl:g} (stripper)", cq.Workplane("XY").circle(sod / 2).circle(sod / 2 - 4).extrude(z1 - z0).val(),
                 [(x, y, z0) for x, y in spots], kind="std", std=f"Die spring ISO 10243 Ø{sod:g} × {sl:g}", size=(sod, sod, sl),
                 color="std", drawing="none", notes=[f"Closed length {z1 - z0:.1f} mm of {sl:g}"])]


def press_shape(shape):
    """A drawn part turned so its long side runs along the die's length (X) - the die plate is sized long side with long side.
    The same shape when it lies that way already."""
    from .mould_design import _orient
    s = _orient(shape, draw_axis(shape))
    bb = s.BoundingBox()
    return s.rotate((0, 0, 0), (0, 0, 1), 90) if bb.ylen > bb.xlen + 0.1 else shape


def in_frame(shape, ops: list):
    """The shape moved the way split_core_cavity moved the part (its `ops`): press direction Z, centred, open side down."""
    from .mould_design import _orient
    for name, v in ops:
        if name == "orient":
            shape = _orient(shape, v)
        elif name == "move":
            shape = shape.translate(cq.Vector(*v))
        elif name == "flip":
            shape = shape.rotate((0, 0, 0), (1, 0, 0), 180).translate(cq.Vector(0, 0, v))
        elif name == "scale":
            shape = shape.scale(v)
    return shape


def drawn_pierce_design(part: dict, shape, t: float, die: dict, lines: list, strip: dict | None = None) -> dict:
    """Piercing die of a drawn part whose bottom holes are made after the draw and trim (owner's decision, 25 Dec 2026)."""
    from shapely.geometry import MultiPoint

    from .mould_design import split_core_cavity
    from .sheet_layout import _drawn_bottom_holes
    DL, DW = float(die["die_plate"]["die_l"]), float(die["die_plate"]["die_w"])
    filled, _ = close_pierced_holes(shape, t)
    sp = split_core_cavity(filled, draw_axis(shape), 0.0, DL, DW, 20.0, shut_top=False)
    s, bb = sp["part"], sp["bb"]
    inside = sp["enclosed"] or _outline_punch(s, bb, sp["pl"], t)
    if inside is None:
        raise DesignError("The drawn shape encloses no punch region (is the part open on one side?).")
    if len(inside.Solids()) > 1:                       # one post: small pockets of the inside are not part of it
        inside = max(inside.Solids(), key=lambda x: x.Volume())
    L, W = bb.xlen, bb.ylen
    holes = _drawn_bottom_holes(in_frame(shape, sp["ops"]), L, W, t)
    if not holes:
        raise DesignError("No hole found in the flat bottom of the drawn part.")
    hull = MultiPoint([(v.X + L / 2, v.Y + W / 2) for v in s.Vertices()]).convex_hull
    fp = {"outline": [list(q) for q in hull.exterior.coords], "holes": holes, "length_mm": L, "width_mm": W, "drawn": True}
    return die_design(part, fp, t, die, lines, strip, post={"solid": inside, "part": s, "h": inside.BoundingBox().zmax})


def _module(des: dict, x_st: float, y_mid: float, no: int, turn: bool, dz: float = 0.0) -> list:
    """The working parts of one die as a station of a long die: shoes, pillars and bushes taken off, turned as the strip feeds
    ((x, y) -> (y, -x), sheet_layout.turned) and put at the station."""
    refresh(des["components"])
    out = []
    for c in des["components"]:
        if c.name.startswith(("Guide pillar", "Guide bush", "Bottom shoe", "Top shoe")):
            continue
        shape, locs, size, holes, opens = c.shape, c.locs, c.size, c.holes, c.openings
        if turn:
            w = c.size[0] if c.drawing == "plate" else 0.0                 # a plate keeps its corner at 0,0 (its hole table)
            shape = shape.rotate(cq.Vector(), cq.Vector(0, 0, 1), -90).translate(cq.Vector(0, w, 0))
            locs = [(y, -x - w, z) for x, y, z in locs]
            size = (c.size[1], c.size[0], c.size[2])
            if c.drawing == "plate":
                holes = [h | {"x": h["y"], "y": round(w - h["x"], 3)} for h in holes]
                opens = [o | {"pts": [[q[1], round(w - q[0], 3)] for q in o["pts"]]} for o in opens]
        name = c.name if c.kind != "made" else f"{c.name} (station {no})"
        out.append(Comp(name, shape, [(x + x_st, y + y_mid, z + dz) for x, y, z in locs], kind=c.kind, material=c.material, hardness=c.hardness,
                        make=c.make, std=c.std, notes=list(c.notes), holes=holes, openings=opens, size=size, color=c.color, drawing=c.drawing))
    return out


def drawn_progressive_design(part: dict, shape, t: float, die: dict, lines: list, fp: dict, fp_flat: dict, strip: dict, codes: list) -> dict:
    """Progressive die of a drawn part, every station (audit of 25 Dec 2026: before, only the draw station was designed): pilot
    holes, notch (blank on tabs between two carriers of the strip), draw, piercing on the drawn part, cam piercing, trim and part off.
    The strip rides on lifter rails, high enough to pass over the punches and posts."""
    from shapely.geometry import box as _sbox

    from . import station_plan
    rules = Rules("sheet_metal")
    pitch, sw = float(strip["pitch_mm"]), float(strip["strip_width_mm"])
    turn = bool(fp.get("turned"))
    plan = station_plan.progressive(fp, codes)
    n = int(strip.get("stations") or plan["count"])
    if n > plan["count"]:
        plan = station_plan.progressive(fp, codes, idle=n - plan["count"])
    sts = plan["stations"]
    n = len(sts)
    xs = [(i - (n - 1) / 2) * pitch for i in range(n)]
    base = die["base"]
    SL, SW = float(base["length_mm"]), float(base["width_mm"])
    if die.get("base_turned"):
        SL, SW = SW, SL
    shoe_h = float(base.get("clamp_plates_mm") or rules("die_plate_min_mm"))
    edge, carrier, bridge = float(strip["edge_mm"]), float(strip.get("carrier_mm") or 0), float(strip["bridge_mm"])
    side = plan["carrier_side"] or -1
    y_c = side * carrier / 2                                                # strip centre; the parts run along y = 0
    y_car = side * (fp["width_mm"] / 2 + edge + carrier / 2)
    mw = pitch - 2.0                                                        # one module per pitch, 1 mm free each side
    ml = fp["width_mm"] + 2 * rules("module_over_mm", 1)                    # across the strip: the rails carry the strip edges
    sub = die | {"die_plate": {"die_l": ml if turn else mw, "die_w": mw if turn else ml, "die_h": die["die_plate"].get("die_h") or 25},
                 "base_turned": False, "base": base | {"length_mm": (ml if turn else mw) + 400, "width_mm": (mw if turn else ml) + 400},
                 "progressive": 0, "stations": 1}
    dm, dh = _mat(rules, _line(lines, "Draw die ring", "Die plate"), "")
    c = rules("cut_clearance_pct") / 100 * t
    comps, notes, low_cut, cams, motion_parts = [], [], [], [], []
    lift = 0.0
    bshoe, tshoe = Plate(SL, SW, shoe_h), Plate(SL, SW, shoe_h)
    cut_run = []                                                           # cutting stations side by side
    ph_d = float(strip.get("pilot_dia_mm") or max(3.0, 2 * t))
    ring = lambda x: [[x + ph_d / 2 * math.cos(2 * math.pi * j / 48), y_car + ph_d / 2 * math.sin(2 * math.pi * j / 48)] for j in range(49)]
    cut_h, entry = 25.0, max(1.0, 2 * t)
    mods = {}
    for x, s_ in zip(xs, sts):
        ops, no = s_["ops"], s_["no"]
        if "draw" in ops:
            des = draw_die_design(part, shape, t, sub | {"ops": ["draw"], "key": "draw"}, lines)
        elif "pierce_drawn" in ops:
            des = drawn_pierce_design(part, shape, t, sub | {"ops": ["pierce"], "key": "pierce"}, lines)
        elif "cam_pierce" in ops:
            des = cam_pierce_die_design(part, shape, t, sub | {"ops": ["cam_pierce"], "key": "cam_pierce"}, lines)
        elif "trim" in ops:
            des = draw_die_design(part, shape, t, sub | {"ops": ["trim"], "key": "trim"}, lines, trim=True)
        else:
            des = None
        if des is not None:
            ref = next(q for q in des["components"] if q.kind == "ref")
            rb = ref.shape.BoundingBox()
            lift = max(lift, rb.zlen)
            mods[no] = (des, -(rb.zmin + ref.locs[0][2]))                    # the rim of the part on the strip line z = 0
    z_low = min([-50.0] + [q.locs[0][2] + q.size[2] + dz for d_, dz in mods.values() for q in d_["components"] if q.name.startswith("Bottom shoe")])
    z_top = max([80.0] + [q.locs[0][2] + dz for d_, dz in mods.values() for q in d_["components"] if q.name.startswith("Top shoe")])
    for x, s_ in zip(xs, sts):
        ops, no = s_["ops"], s_["no"]
        if no in mods:
            des, dz = mods[no]
            got = _module(des, x, 0.0, no, turn, dz)
            shoe = next(q for q in des["components"] if q.name.startswith("Bottom shoe"))
            z_s = shoe.locs[0][2] + shoe.size[2] + dz
            tops = next(q for q in des["components"] if q.name.startswith("Top shoe")).locs[0][2] + dz
            wx, wy = (mw, ml)
            passes = [(h["x"] + shoe.locs[0][0], h["y"] + shoe.locs[0][1], h["d"]) for h in shoe.holes if "pillar" not in h["label"]]
            passes = [((y, -x_, d) if turn else (x_, y, d)) for x_, y, d in passes]
            slugs = [[[q[0] + shoe.locs[0][0], q[1] + shoe.locs[0][1]] for q in o["pts"]] for o in shoe.openings]
            slugs = [[[q[1], -q[0]] if turn else q for q in o] for o in slugs]
            for a_, b_, d in passes:
                if abs(a_ + x) < SL / 2 and abs(b_) < SW / 2:
                    bshoe.hole(a_ + x + SL / 2, b_ + SW / 2, d, "thru", f"Ø{d:g} (station {no})")
            for o in slugs:
                bshoe.opening(_move(o, x + SL / 2, SW / 2), f"Slug escape (station {no})")
            for z0, z1, what in ((z_low, z_s, "Riser (lower"), (tops, z_top, "Riser (upper")):
                if z1 - z0 > 0.5:
                    r_ = Plate(wx, wy, z1 - z0)
                    if what.endswith("lower"):
                        for a_, b_, d in passes:
                            if abs(a_) + d / 2 < wx / 2 and abs(b_) + d / 2 < wy / 2:
                                r_.hole(a_ + wx / 2, b_ + wy / 2, d, "thru", f"Ø{d:g}")
                        for o in slugs:
                            r_.opening(_move(o, wx / 2, wy / 2), "Slug escape")
                    comps.append(r_.comp(f"{what}, station {no})", [(x - wx / 2, -wy / 2, z0)], material="C45 / S50C", color="plate",
                                         notes=["Brings the station to the strip line"]))
            comps += got
            cams += [c_ | {"station": no} for c_ in des.get("cams") or []]
            notes += [f"Station {no}: {q}" for q in des["notes"] if q.startswith(("Designer review", "Air vent", "Die post", "Order of the stroke", "Cam piercing"))]
            motion_parts.append((no, s_["name"], des))
            continue
        if "idle" in ops:
            continue
        cuts = []
        if "pierce" in ops:
            cuts.append(("Pilot-hole punch", ring(x)))
        if "notch" in ops:
            W2, L2 = fp["width_mm"] / 2, fp["length_mm"] / 2
            tw = station_plan.tab_width(t, rules)
            tabs = [Polygon(_rect(x - tw / 2, x + tw / 2, k_ * (W2 - 0.5), k_ * (W2 + edge + 0.01), "x")) for k_ in (side,)]
            scrap = _sbox(x - L2 - bridge, -W2 - edge, x + L2, W2 + edge).difference(Polygon(_move(fp["outline"], x - L2, -W2)))
            for tb in tabs:
                scrap = scrap.difference(tb)
            scrap = scrap.buffer(-0.05, join_style=2).buffer(0.05, join_style=2).simplify(0.005)      # no hair-thin points on the punch
            cuts += [("Notching punch", _pts_of(pc)) for pc in _pieces(scrap, 0.5)]
            notes.append(f"Station {no}: the scrap round the blank is cut; the blank hangs on a {tw:.1f} mm tab on the carrier.")
        if cut_run and cut_run[-1]["no"] == no - 1:
            cut_run[-1]["no"], cut_run[-1]["x1"] = no, x
            cut_run[-1]["cuts"] += [(no, *q) for q in cuts]
        else:
            cut_run.append({"first": no, "no": no, "x0": x, "x1": x, "cuts": [(no, *q) for q in cuts]})
    # cutting stations side by side share one die plate, punch holder and stripper: the notch is as wide as the pitch, so a plate
    # of one pitch would fall apart; the wall stands over the idle station behind it
    full = min(sw + 2 * rules("stock_guide_w_mm"), SW - 2 * abs(y_c))         # steel round the openings on both strip edges
    by_no = {s_["no"]: s_ for s_ in sts}
    rail_from = []
    for run in cut_run:
        wall = rules("stock_guide_w_mm")
        idle = run["no"] + 1 not in by_no or "idle" in by_no[run["no"] + 1]["ops"]
        xa = run["x0"] - pitch / 2 + 1 - (min(wall, SL / 2 + run["x0"] - pitch / 2) if run["first"] == 1 else 0)
        xb = run["x1"] + pitch / 2 - 1 + (min(wall, pitch - 2) if idle else 0)
        rail_from.append(xb + 1)
        if not idle:
            notes.append(f"Designer review needed: station {run['no'] + 1} stands directly behind the notch: add an idle station, the cutting die plate has no wall there.")
        pw, cx_ = xb - xa, (xa + xb) / 2
        name_ = f"station {run['no']}" if run["first"] == run["no"] else f"stations {run['first']}-{run['no']}"
        z_die = -cut_h
        dp = Plate(pw, full, cut_h)
        riser = Plate(pw, full, -cut_h - z_low) if -cut_h - z_low > 0.5 else None
        hold = Plate(pw, full, 20.0)
        strp = Plate(pw, full, 15.0)
        z_hold = z_top - 20.0
        local = lambda p_: _move(p_, -xa, -y_c + full / 2)
        for no, nm, pts in run["cuts"]:
            same = [q for q in run["cuts"] if q[0] == no]
            dp.opening(local(_offset(pts, c)), "Die opening = scrap + clearance", rules.text("die_opening_tol"))
            if riser is not None:
                riser.opening(local(_offset(pts, c + 1)), "Slug escape")
            bshoe.opening(_move(_offset(pts, c + 2), SL / 2, SW / 2), f"Slug escape (station {no})")
            hold.opening(local(pts), "Punch seat", rules.text("fit_punch"))
            near = min((Polygon(pts).distance(Polygon(q[2])) for q in run["cuts"] if q[2] is not pts), default=99.0)
            hd_ = min(rules("punch_head_extra_mm") / 2, near / 2 - 0.5)          # head: the punch cannot be pulled out of its holder
            head = max(_pieces(Polygon(_offset(pts, hd_)).intersection(_sbox(xa + 1, y_c - full / 2 + 1, xb - 1, y_c + full / 2 - 1)), 0.5),
                       key=lambda g: g.area, default=None) if hd_ >= 1 else None
            if head is not None:
                hold.pocket(local(_pts_of(head)), 1.5 * rules("punch_head_extra_mm"), "Pocket for the punch head")
            strp.opening(local(_offset(pts, rules("stripper_opening_mm"))), "Punch opening + gap")
            b_ = Polygon(pts).bounds
            nth = next(k_ for k_, q in enumerate(same, start=1) if q[2] is pts)
            body = _prism(_move(pts, -b_[0], -b_[1]), 0, z_top + entry)
            if head is not None:
                hh_ = 1.5 * rules("punch_head_extra_mm")
                body = body.union(_prism(_move(_pts_of(head), -b_[0], -b_[1]), z_top + entry - hh_, hh_))
            comps.append(Comp(f"{nm} (station {no}{'' if len(same) == 1 else ', ' + str(nth)})", body.val(),
                              [(b_[0], b_[1], -entry)], material=dm, hardness=dh, color="hard", size=(b_[2] - b_[0], b_[3] - b_[1], z_top + entry),
                              drawing="solid", notes=(["Head held between the punch holder and the top shoe"] if head is not None else []) + [rules.text("heat_treat_note")]))
        at = [(xa, y_c - full / 2)]
        comps.append(dp.comp(f"Cutting die plate ({name_})", [(*at[0], z_die)], material=dm, hardness=dh, color="hard",
                             notes=[f"Cutting clearance {c:.3f} mm per side"]))
        if riser is not None:
            comps.append(riser.comp(f"Riser (lower, {name_})", [(*at[0], z_low)], material="C45 / S50C", color="plate"))
        comps.append(hold.comp(f"Punch holder plate ({name_})", [(*at[0], z_hold)], material="C45 / S50C", color="plate"))
        stc = strp.comp(f"Stripper plate (spring, {name_})", [(*at[0], t)], live=True, material="C45 / S50C", color="plate",
                        notes=["Spring loaded, on the upper half"])
        comps.append(stc)
        free = _sbox(xa, y_c - full / 2, xb, y_c + full / 2)
        for _no, _nm, pts in run["cuts"]:
            free = free.difference(Polygon(pts).buffer(3))
        room = max(_pieces(free, 1), key=lambda g: g.area)
        if room.buffer(-(rules("spring_od_mm") / 2 + 2)).is_empty is False:
            comps.append(_pad_springs(rules, max(_pieces(room.buffer(-1), 1), key=lambda g: g.area), t + 15, z_hold, f"stripper, {name_}"))
    # the strip runs on spring rails along both edges; it is lifted over the highest punch / post before each feed
    rw = rules("stock_guide_w_mm")
    cut_x = [x for x, s_ in zip(xs, sts) if s_["no"] not in mods and "idle" not in s_["ops"]]
    x_a = max(rail_from) if cut_x else -SL / 2
    rail_l = xs[-1] + pitch / 2 - x_a
    if rail_l > 1:
        for k_ in (-1, 1):
            y_e = y_c + k_ * sw / 2
            y_in = k_ * (ml / 2 + 0.3)
            wide = max(abs(y_e - y_in) + rw / 2, 18.0)                         # wide enough for its springs and stop bolts
            w_ = rules("cam_unit_w_mm", 80) + 10                            # a rail stops at each cam that works through its line
            gaps = sorted({x for x, _s in zip(xs, sts) for cm in cams if cm["station"] == _s["no"] and abs((cm["n"][0] if turn else cm["n"][1])) > 0.5})
            ends = [x_a] + [e_ for x in gaps for e_ in (x - w_ / 2, x + w_ / 2)] + [x_a + rail_l]
            runs = [(a_, b_) for a_, b_ in zip(ends[::2], ends[1::2]) if b_ - a_ > 15]
            for n_, (a_, b_) in enumerate(runs, start=1):
                comps.append(Plate(b_ - a_, wide, 25.0).comp(f"Lifter rail (strip, {'upper' if k_ > 0 else 'lower'} edge" + (f", {n_})" if len(runs) > 1 else ")"),
                                                             [(a_, y_in if k_ > 0 else y_in - wide, -25.0)], material="C45 / S50C", color="plate",
                                                             notes=[f"On springs: lifts the strip {lift + 5:.0f} mm, over the punches and posts, before each feed", "Hook over the strip edge"]))
    pd = _pillar_d(rules, SW)
    pe = rules("pillar_edge_factor") * pd
    pillars = [(a * (SL / 2 - pe), b * (SW / 2 - pe)) for a in (-1, 1) for b in (-1, 1)]
    bush_od, bush_len = rules("bush_od_factor") * pd, rules("bush_len_factor") * pd
    for x, y in pillars:
        bshoe.hole(x + SL / 2, y + SW / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush', 'H7')} pillar seat")
        tshoe.hole(x + SL / 2, y + SW / 2, bush_od, "fit", f"Ø{bush_od:g} {rules.text('fit_bush', 'H7')} bush seat")
    mat, make = base.get("material") or "", base.get("make") or ""
    comps = [bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, z_low - shoe_h)], material=mat, make=make, color="shoe"),
             tshoe.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, z_top)], material=mat, make=make, color="shoe")] + comps
    plen = z_top + shoe_h - (z_low - shoe_h) - 5
    comps.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(plen).val(), [(x, y, z_low - shoe_h) for x, y in pillars], kind="std",
                      make=make, std=f"Guide pillar Ø{pd:g} {rules.text('fit_pillar')} × {_round_up(plen, 5):g}", size=(pd, pd, plen), color="std", drawing="none"))
    comps.append(Comp(f"Guide bush Ø{pd:g}", cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(bush_len).val(),
                      [(x, y, z_top + shoe_h - bush_len) for x, y in pillars], kind="std", make=make,
                      std=f"Guide bush Ø{pd:g} {rules.text('fit_bush')} × OD {bush_od:g} × {bush_len:g}", size=(bush_od, bush_od, bush_len), color="std", drawing="none"))
    order = [q for q in comps if q.kind == "made"] + [q for q in comps if q.kind == "std"] + [q for q in comps if q.kind == "ref"]
    for i, q in enumerate(order, start=1):
        q.no = f"{i:02d}" if q.kind != "ref" else "REF"
    shut = z_top + shoe_h - (z_low - shoe_h)
    notes = ["Progressive die stations: " + "; ".join(f"{s_['no']} {s_['name']}" for s_ in sts) + "."] + notes + [
        f"The strip is lifted {lift + 5:.0f} mm on spring rails before each feed ({pitch:.1f} mm); the feeder must hold it at that height.",
        "Last station: the knock-out pad pushes the trimmed part out of the trim steel; it is blown or slid off the post before the next feed.",
        f"Closed: shut height {shut:.1f} mm.", f"Press {((die.get('press') or {}).get('machine_id')) or '-'} for {die.get('force_t') or 0:.1f} t."]
    rows = []
    want = {"pierce": "Pilot-hole punch", "notch": "Notching punch", "draw": "Draw punch", "pierce_drawn": "Die post", "cam_pierce": "Cam unit", "trim": "Trim steel"}
    for s_ in sts:
        for o in s_["ops"]:
            if o in want:
                ok = any(q.name.startswith(want[o]) for q in order)
                rows.append({"check": f"Station {s_['no']} tooled", "ok": ok, "detail": s_["name"]})
    hits = clashes(order)
    if hits is not None:
        rows.append({"check": "No parts clash", "ok": not hits, "detail": "; ".join(f"{a} / {b} {v:g} mm³" for v, a, b in hits[:5]) or "no overlap between tool parts"})
    fits = max(abs(xs[0]) + pitch / 2, 0) <= SL / 2 and all(q.locs[0][1] >= -SW / 2 - 0.1 and q.locs[0][1] + q.size[1] <= SW / 2 + 0.1
                                                           for q in order if q.name.startswith("Cam base"))
    rows.append({"check": "Stations and cams stand on the die set", "ok": fits, "detail": f"{n} stations × {pitch:.1f} mm on {SL:.0f} × {SW:.0f} mm"})
    return {"name": die["name"], "key": die["key"], "components": order, "notes": notes, "shut_height": round(shut, 1), "review": rows, "stations": motion_parts,
            "die_set": f"{base.get('series', '')} {base.get('size_code', '')} {SL:.0f} × {SW:.0f}", "rules_are_examples": rules.is_example, "punch_len": z_top}


def review(des: dict, fp: dict, die: dict) -> list[dict]:
    """Tool designer's check (stage 74c): can this die make every feature of the part? One row per check."""
    from . import die_forms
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
        n, post = count("Blanking punch"), count("Die plate (cutting post")
        add("Outline cut", n + post >= 1, "cutting post and cutting ring (compound die)" if post else f"{n} blanking punch(es)")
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
    rows += die_forms.checks(des)
    made = [c for c in comps if c.name.startswith(("Rib forming punch", "Blanking punch", "Piercing punch", "Pilot", "Forming punch", "Bending punch",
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
        if c.kind == "ref" or c.name.startswith(("Socket head cap screw", "Countersunk screw", "Stop bolt", "Knock-out rod", "Dowel pin", "Guide pillar", "Guide bush")):
            continue
        for i, l in enumerate(c.locs[:2] if c.name.startswith("Rib forming") else c.locs):       # the same steel at the same feature: two say it for all
            inst.append((f"{c.name}" + (f" #{i + 1}" if len(c.locs) > 1 else ""), c.shape.translate(cq.Vector(*l))))
    if len(inst) > limit:
        return None
    out, bounds = [], [s.BoundingBox() for _n, s in inst]              # measured once, not once for every pair
    for i, (a, sa) in enumerate(inst):
        ba = bounds[i]
        for (b, sb), bb in zip(inst[i + 1:], bounds[i + 1:]):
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
    asm, used = cq.Assembly(name=name), {name}
    for c in design["components"]:
        col = cq.Color(*COLORS.get(c.color, COLORS["plate"]))
        for k, (x, y, z) in enumerate(c.locs, start=1):
            label = f"{c.no}_{c.name}" + (f"_{k}" if c.qty > 1 else "")
            label = "".join(ch if ch.isalnum() or ch in "_-." else "_" for ch in label)
            n = 2
            while label in used:                       # two parts of one name (a reference part at two stations) stopped the STEP file
                label = f"{label.rsplit('__', 1)[0]}__{n}"
                n += 1
            used.add(label)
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
    "rib_max_share": (0.35, "", "Pressed rib / emboss: its opening is at most this share of the sheet round it; a bigger one that is deeper than draw_height_ratio × t is a drawn cup or tray"),
    "lip_min_t_factor": (1.5, "x t", "Opening with its edge turned out of the sheet (lip, collar): formed when it stands more than this x t from the far skin"),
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
            out.append((w, walls) if not formed else (w, walls, None, t))
        elif formed:
            circles = [e for g in walls for e in cq.Face(g).Edges()          # circles round the hole axis (not the
                       if e.geomType() == "CIRCLE" and abs(e.normal().dot(n)) > 0.99]   # small radii of the rounded edge)
            depth = max((abs((e.Center() - o).dot(n)) for e in circles), default=0.0)
            if circles and depth <= deep:
                e = min(circles, key=lambda x: x.radius())
                out.append((w, walls, (e.arcCenter(), 2 * e.radius()), depth))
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
    rib_h (highest rib above the sheet)}; the shape is returned unchanged when there is no rib.

    A slot or hole whose edge is turned out of the sheet (a lip, a collar) is formed too: it is pierced smaller in the flat sheet
    and its edge is turned up by the same 'form' operation. Its rounded ends are curved both ways: taken for the corners of a
    drawn part they gave a folded tray a drawing and a trimming die (26 Dec 2026). The flat sheet gets the opening that leaves the
    same metal (_lipped). info lips / forms: how many, and where (stage 3D). A part that is still drawn with its lips flattened
    keeps the rules of drawn parts."""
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
    none = {"ribs": 0, "rib_len": 0.0, "rib_area": 0.0, "rib_h": 0.0, "collars": 0, "collar_len": 0.0, "collar_area": 0.0, "lips": 0, "forms": [], "lip_h": 0.0, "form_h": 0.0, "lip_sizes": []}
    res = (shape, none)
    faces = _sheet_faces(shape, t) if shape is not None and len(shape.Solids()) == 1 else []
    if faces:
        main = max(faces, key=lambda f: f.Area())
        holes = through_holes(main, edge_face_map(shape), t, formed=True)
        ribs = [w for w in main.innerWires() if not any(w.wrapped.IsSame(h[0].wrapped) for h in holes) and _closed_over(shape, w, main)]
        # a cup or tray with a rim flange: its open mouth is no rib (audit of 25 Dec 2026: a deep cup was costed as a flat
        # ring with a "rib", its blank and its material were far too small)
        foot = cq.Face.makeFromWires(main.outerWire()).Area()
        from . import master_data
        deep = float(master_data.parameters("sheet_metal").get("draw_height_ratio") or 5) * t
        n0 = main.normalAt()

        def cup(w):
            f0 = cq.Face.makeFromWires(w)
            if f0.Area() <= hole_rule("rib_max_share") * foot:
                return False
            far = 2 * max(shape.BoundingBox().xlen, shape.BoundingBox().ylen, shape.BoundingBox().zlen)
            zs = [v.Center().dot(n0) for v in shape.intersect(cq.Solid.extrudeLinear(f0, n0 * far).fuse(cq.Solid.extrudeLinear(f0, n0 * -far))).Vertices()] or [0.0]
            return max(zs) - min(zs) > deep
        ribs = [w for w in ribs if not cup(w)]
        formed = [h for h in holes if h[2] is not None]      # countersunk / extruded: flat, pierced at the smallest Ø
        lips = _lipped(shape, faces, main, [h[0] for h in holes] + ribs, t)
        collars = [h for h in formed if h[3] > hole_rule("lip_min_t_factor") * t]     # a countersink stays inside the sheet: no forming
        if lips:
            got = _fill(shape, t, main, ribs, formed, lips, collars, none)
            if got is not None and not _still_drawn(got[0], t):
                return _keep(shape, t, got)
        if ribs or formed:
            got = _fill(shape, t, main, ribs, formed, [], collars, none)
            if got is not None and collars and _still_drawn(got[0], t):
                got = _fill(shape, t, main, ribs, formed, [], [], none)
            res = got or res
    return _keep(shape, t, res)


def _still_drawn(flat, t: float) -> bool:
    from . import master_data
    from .geometry import drawn_share
    p, bb = master_data.parameters("sheet_metal"), flat.BoundingBox()
    return drawn_share(flat) > (p.get("drawn_min_share") or 0.001) and min(bb.xlen, bb.ylen, bb.zlen) > (p.get("draw_height_ratio") or 5) * t


def _lipped(shape, faces: list, main, known: list, t: float) -> list:
    """Openings whose edge is turned out of the sheet: [{f, n, wide (face), pre (face: the opening in the flat sheet), len, area, h, on}].
    The lip stands at most hole_form_depth_t_factor x t out of the sheet. The opening before forming is the edge moved inwards until the
    flat sheet holds the metal of the lip: weight in = weight out."""
    from shapely.geometry import Polygon as _P
    from .unfold import _wire_pts
    deep, low = hole_rule("hole_form_depth_t_factor") * t, hole_rule("lip_min_t_factor") * t
    out, sizes, places = [], {}, []
    for f in sorted(faces, key=lambda x: (not x.wrapped.IsSame(main.wrapped), -x.Area())):
        wires = f.innerWires()
        if not wires:
            continue
        n, at = f.normalAt(), f.Center()
        base = f.wrapped.IsSame(main.wrapped)
        plain = [] if base else through_holes(f, edge_face_map(shape), t, formed=True)
        top = hole_rule("rib_max_share") * cq.Face.makeFromWires(f.outerWire()).Area()
        for w in wires:
            if any(w.wrapped.IsSame(x.wrapped) for x in (known if base else [h[0] for h in plain])):
                continue
            f0 = cq.Face.makeFromWires(w)
            c = f0.Center()
            # the other skin of an opening already taken; steel across the opening is a rib, not a lip
            if any((c - p).Length < 1.5 * t and abs(n.dot(q)) > 0.99 for p, q in places) or f0.Area() > top or _closed_over(shape, w, f):
                continue
            key = (base, round(w.Length(), 2), round(f0.Area(), 2))
            wide = _widened(w, 1.5 * t)
            if key not in sizes:
                cell = shape.intersect(cq.Solid.extrudeLinear(wide, n * (2 * deep)).fuse(cq.Solid.extrudeLinear(wide, n * (-2 * deep))))
                zs = [(v.Center() - at).dot(n) for v in cell.Vertices()] or [0.0]
                up, down = max(zs), -min(zs) - t               # out of the sheet on this side / on the other side
                keep = wide.Area() - cell.Volume() / t          # the opening that leaves this metal in the flat sheet
                sizes[key] = (max(up, down), keep, _edge_width(cell, at, n, up - 0.3 * t if up > down else -(down + 0.7 * t))) if low - t < max(up, down) <= deep - t and min(up, down) < 0.1 * t else None
            if sizes[key] is None:
                continue
            h, keep, inside = sizes[key]
            keep = max(keep, math.pi / 4 * t * t)            # more metal in the edge than the opening gives: a real one is thinner; pilot hole only
            p = _P([(q[0], q[1]) for q in _plane_pts(_wire_pts(w), n)]).buffer(0)
            lo, hi = 0.0, math.sqrt(p.area)
            for _ in range(40):
                m = (lo + hi) / 2
                lo, hi = (m, hi) if p.buffer(-m, 32).area > keep else (lo, m)
            pre = _narrowed(w, lo) if lo > 0 else None
            if pre is None or pre.Area() > f0.Area():
                continue
            places.append((c, n))
            out.append({"f": f, "n": n, "wide": wide, "pre": pre, "len": w.Length(), "area": f0.Area(), "h": h, "on": base, "deep": deep,
                        "from": _short(_plane_pts(_wire_pts(pre.outerWire()), n)), "to": inside})
    return out


def _short(pts) -> float:
    """Short side of an opening (the diameter of a round one)."""
    c = _circle_of(pts)
    if c:
        return 2 * c[2]
    q = list(Polygon(pts).minimum_rotated_rectangle.exterior.coords)
    return min(math.dist(q[0], q[1]), math.dist(q[1], q[2]))


def _edge_width(cell, at, n, z: float) -> float | None:
    """Short side of the opening inside a turned-up edge, just below its end; None when it cannot be read."""
    from .unfold import _wire_pts
    try:
        cut = cq.Face.makePlane(None, None, at + n * z, n).intersect(cell)
        rings = [w for f in cut.Faces() for w in f.innerWires()]
        return _short(_plane_pts(_wire_pts(max(rings, key=lambda w: w.Length())), n)) if rings else None
    except Exception:                                      # noqa: BLE001 - no clean section: its stretch is not checked, and that is said
        return None


def _plane_pts(pts, n):
    a = n.cross(cq.Vector(0, 0, 1) if abs(n.z) < 0.9 else cq.Vector(1, 0, 0)).normalized()
    b = n.cross(a)
    return [(cq.Vector(*p).dot(a), cq.Vector(*p).dot(b)) for p in pts]


def _narrowed(w, d: float):
    """The face of opening w made d smaller all round, None when nothing is left."""
    b, faces, own = _baked(w), [], cq.Face.makeFromWires(w).Area()
    for k in (d, -d):
        try:
            faces.append(cq.Face.makeFromWires(max(b.offset2D(k, "arc"), key=lambda x: x.Length())))
        except Exception:                              # noqa: BLE001 - the other direction does it
            pass
    faces = [f for f in faces if 0 < f.Area() < own]
    return min(faces, key=lambda f: f.Area()) if faces else None


def _fill(shape, t, main, ribs, formed, lips, collars, none):
    """(flat part, info) with its ribs filled, its formed holes at their smallest diameter and its lips as pierced openings."""
    if ribs or formed or lips:
        # all openings in ONE cut / fuse / cut (stage 77g): one boolean per opening on the whole part took minutes on
        # a perforated panel (hundreds of formed holes) and the part page hung on "Loading the part..."
        n = main.normalAt()
        from .geometry import _bounds
        bb = _bounds(shape, exact=False)      # only a length that is surely enough: the exact box takes 3 s here
        through = lambda f, m, up, down: cq.Solid.extrudeLinear(f.translate(m * -down), m * (up + down))      # one prism, both ways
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
                prism = through(f, n, big, big)
                prisms.append(prism)
                patches.append(cq.Solid.extrudeLinear(f, n * -t))        # the sheet under the rib, one thickness thick
                if is_rib or any(w is h[0] for h in collars):
                    info["forms"] = info["forms"] + [(f, n)]
                if not is_rib and any(w is h[0] for h in collars):      # its own punch and insert in the forming die
                    info["collars"] += 1
                    info["collar_len"] += w.Length()
                    info["collar_area"] += f0.Area()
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
            # a formed hole is no rib (its place and Ø are pierced, its edge is dimpled): counted apart, as a collar
            info["form_h"] = max([info["rib_h"]] + [h - t for *_, h in collars])
            info["lip_h"] = max([0.0] + [h - t for *_, h in collars])
            for x in lips:
                m = x["n"]
                prisms.append(through(x["wide"], m, x["deep"], x["deep"] + t))
                patches.append(cq.Solid.extrudeLinear(x["wide"], m * -t))
                pierce.append(through(x["pre"], m, t, 2 * t))
                _count(info, x["len"], x["area"], x["h"])
                k = (round(x["from"], 2), None if x["to"] is None else round(x["to"], 2), round(x["h"], 2))
                old = next((q for q in info["lip_sizes"] if (q["from"], q["to"], q["h"]) == k), None)
                if old:
                    old["qty"] += 1
                else:
                    info["lip_sizes"] = info["lip_sizes"] + [{"from": k[0], "to": k[1], "h": k[2], "qty": 1}]
                if x["on"]:
                    info["forms"] = info["forms"] + [(x["wide"], m)]
            out = shape.cut(*prisms).fuse(*patches)
            if pierce:
                out = out.cut(*pierce)
            out = out.clean()
        except Exception:                        # noqa: BLE001 (OCC boolean failed: keep the part as it is)
            return None
        sol = out.Solids()
        if len(sol) == 1 and sol[0].isValid():
            return sol[0], info
    return None


def _count(info: dict, length: float, area: float, h: float) -> None:
    info["ribs"] += 1
    info["lips"] += 1
    info["rib_len"] += length
    info["rib_area"] += area
    info["rib_h"], info["lip_h"], info["form_h"] = (max(info[k], h) for k in ("rib_h", "lip_h", "form_h"))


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
    solids = sorted(shape.Solids(), key=lambda x: -x.Volume()) if hasattr(shape, "Solids") else []
    if not solids or sum(x.Volume() for x in solids[1:]) > 0.05 * solids[0].Volume():
        return shape, 0                     # small loose bodies in the CAD file do not stop it: the sheet is the large one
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
        if len(sol) == 1 and (sol[0].isValid() or not s.isValid()) and sol[0].Volume() >= s.Volume() * 0.999:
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


def _rim_outline(s, t: float):
    """Outline of the finished part at its rim (the trim line), seen along the press: the lowest flat face, else the section."""
    from .unfold import _wire_pts
    z0 = s.BoundingBox().zmin
    low = [f for f in s.Faces() if f.geomType() == "PLANE" and f.normalAt().z < -0.99 and f.BoundingBox().zmax < z0 + 1e-3]
    if low:
        return [[p[0], p[1]] for p in _wire_pts(max(low, key=lambda f: Polygon([(p[0], p[1]) for p in _wire_pts(f.outerWire())]).area).outerWire())]
    return _outline_at(s, z0)


def _flat_bottom(s, margin: float):
    """The flat of the drawn bottom (on top in the die, open side down) less a margin: where a pad may push on the part."""
    from .unfold import _wire_pts
    z1 = s.BoundingBox().zmax
    top = [f for f in s.Faces() if f.geomType() == "PLANE" and f.normalAt().z > 0.99 and f.BoundingBox().zmin > z1 - 1e-3]
    if not top:
        return None
    p = Polygon([(q[0], q[1]) for q in _wire_pts(max(top, key=lambda f: f.Area()).outerWire())]).buffer(-margin, join_style=2)
    if p.is_empty:
        return None
    p = p if p.geom_type == "Polygon" else max(p.geoms, key=lambda g: g.area)
    return [list(c) for c in p.exterior.coords] if min(p.bounds[2] - p.bounds[0], p.bounds[3] - p.bounds[1]) >= margin else None


def _spread(room, want: int, gap: float) -> list:
    """Places for springs inside an area, spread as far from each other as they can be."""
    if room.is_empty:
        return []
    pts = []
    for g in getattr(room, "geoms", [room]):
        n = max(8, int(g.exterior.length / 15))
        pts += [g.exterior.interpolate(i / n, normalized=True) for i in range(min(n, 200))]
    c = room.centroid
    pts.sort(key=lambda p: -p.distance(c))
    got = []
    while pts and len(got) < want:
        best = pts[0] if not got else max(pts, key=lambda p: min(p.distance(q) for q in got))
        if got and min(best.distance(q) for q in got) < gap:
            break
        got.append(best)
        pts.remove(best)
    return [(p.x, p.y) for p in got]


def _pad_springs(rules, pts, z0: float, z1: float, name: str) -> Comp:
    """Springs over a pad between z0 and z1 (closed), placed inside its outline (pts: its points, or a polygon with its openings)."""
    sod, sl = rules("spring_od_mm"), rules("spring_len_mm")
    area = pts if hasattr(pts, "bounds") else Polygon(pts)
    pts = _pts_of(area)
    room = area.buffer(-(sod / 2 + 1))
    if room.geom_type == "MultiPolygon":
        room = max(room.geoms, key=lambda g: g.area)
    if room.is_empty:                                  # a small pad: one slim spring in the middle
        sod = max(6.0, min(sod, 0.6 * min(Polygon(pts).bounds[2] - Polygon(pts).bounds[0], Polygon(pts).bounds[3] - Polygon(pts).bounds[1])))
        spots = [Polygon(pts).representative_point().coords[0]]
    else:
        x0, y0, x1, y1 = room.bounds
        spots = []
        for q in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            n = room.exterior.interpolate(room.exterior.project(Point(q))) if room.geom_type == "Polygon" else room.representative_point()
            if all(math.dist((n.x, n.y), o) > sod + 2 for o in spots):
                spots.append((n.x, n.y))
    return Comp(f"Die spring Ø{sod:g} × {sl:g} ({name})", cq.Workplane("XY").circle(sod / 2).circle(sod / 4).extrude(z1 - z0).val(),
                [(x, y, z0) for x, y in spots], kind="std", std=f"Die spring ISO 10243 Ø{sod:g} × {sl:g}", size=(sod, sod, sl), color="std",
                drawing="none", notes=[f"Closed length {z1 - z0:.1f} mm of {sl:g}"])


def draw_die_design(part: dict, shape, t: float, die: dict, lines: list, trim: bool = False, cam: bool = False) -> dict:
    """Drawing die: punch (inside of the part) on the bottom shoe, blank holder round it on cushion pins, die (outside of
    the part) on the top shoe with a spring knock-out pad, guide pillars and bushes. Closed position.
    trim=True: trimming die of the drawn part - the trim post holds the part from inside and under its flange up to the trim line,
    the upper trim steel cuts past the edge of the post, a shaped knock-out pad pushes the part out of the steel and a stripper ring
    on cushion pins lifts the trimmed rim off the post.
    cam=True: only the nest and a spring pressure pad (cam piercing die, add_cams)."""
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
    sp = split_core_cavity(filled if closed else shape, axis, 0.0, DL, DW, back, shut_top=False)   # the split is the slow step: done once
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
                     "they are made by the piercing die (holes of the bottom) or the cam piercing die after the draw (holes in a drawn wall).")
    if sp["enclosed"] is None:
        raise DesignError("The drawn shape encloses no punch region (is the part open on one side?).")
    outline = _outline_at(sp["enclosed"], pl)
    if not outline:
        raise DesignError("Could not find the punch outline at the parting plane.")
    hb = rules("draw_holder_h_mm", 50)
    clear = t * (1 + rules("draw_clearance_pct", 10) / 100)
    punch_base = cq.Workplane("XY").workplane(offset=pl - hb).polyline(_ring(outline)).close().extrude(hb).val()
    punch = sp["enclosed"].fuse(punch_base).clean()
    rim = _rim_outline(s, t) or outline                       # the trim line of the finished part
    top_pad = _flat_bottom(s, rules("knockout_margin_mm", 5))
    pad_gap, pad_t = rules("knockout_gap_mm", 0.5), rules("knockout_pad_h_mm", 25)
    vent = rules("draw_vent_d_mm", 6)
    entry = max(rules("trim_entry_mm", 1), 2 * t)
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
    ob = Polygon(rim if trim else outline).bounds
    cush = [(x, y) for x in (ob[0] - clear - 1.5 * cpd, ob[2] + clear + 1.5 * cpd) for y in (ob[1] / 2, ob[3] / 2)]
    cush = [(x, y) for x, y in cush if abs(x) + cpd < DL / 2 and abs(y) + cpd < DW / 2]
    for (x, y) in cush:
        bshoe.hole(x + SL / 2, y + SW / 2, cpd + 1, "thru", f"Ø{cpd + 1:g} cushion pin")
    dm, dh = _mat(rules, _line(lines, "Draw die ring", "Die plate"), "")
    pm, ph = _mat(rules, _line(lines, "Draw punch"), dm)
    hm, hh = _mat(rules, _line(lines, "Blank holder"), dm)
    tol_ = {k: rules.text(k) for k in ("finish_working", "heat_treat_note", "plate_thk_tol", "plate_flatness", "fit_pillar", "fit_bush")}
    pnotes = [f"Thickness {tol_['plate_thk_tol']} mm", f"Flatness {tol_['plate_flatness']}"]
    top = pl + bb.zlen                                        # outside of the part's bottom in the closed die
    if trim or cam:                                           # the post also carries the flange: the trim line is its edge
        flanged = Polygon(rim).area > Polygon(outline).area + Polygon(outline).length * 2.5 * t
        base_ = rim if flanged else outline
        post = sp["enclosed"].fuse(cq.Workplane("XY").workplane(offset=pl - hb).polyline(_ring(base_)).close().extrude(hb).val()).clean()
        pb = Polygon(base_).bounds
        ha = bb.zlen + back                                   # top shoe above the trim steel / the pad springs
        nest_ = Comp("Trim post" if trim else "Nest (part locator)", post.translate(cq.Vector(DL / 2, DW / 2, -(pl - hb))),
                     [(-DL / 2, -DW / 2, pl - hb)], material=pm, hardness=ph, color="hard", size=(pb[2] - pb[0], pb[3] - pb[1], bb.zlen + hb),
                     drawing="solid", notes=[("Holds the drawn part (inside shape" + (", flange carried to the trim line" if flanged else "")
                                              + "); cutting edge at the trim line") if trim else
                                             "Holds the drawn part on its inside; die buttons for the cam punches in its wall", tol_["heat_treat_note"]])
        shoes = [bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, z_shoe_top - shoe_h)], live=True, material=base.get("material") or "",
                            make=base.get("make") or "", color="shoe", notes=pnotes),
                 tshoe.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, pl + ha)], live=True, material=base.get("material") or "",
                            make=base.get("make") or "", color="shoe", notes=pnotes)]
    kom, koh = _mat(rules, _line(lines, "Knock-out pad", "Pressure pad"), dm)
    if trim:
        c_cut = rules("cut_clearance_pct") / 100 * t
        cut_line = _offset(rim, c_cut)
        steel = Plate(DL, DW, ha + entry)
        steel.opening(_move(cut_line, DL / 2, DW / 2), f"Trim steel opening = outside of the part at the trim line + {c_cut:.3f}", "")
        kpts = _offset(cut_line, -pad_gap)
        kpad = cavity.intersect(_prism(kpts, pl + (t if flanged else 0.0), top + pad_t - pl - (t if flanged else 0.0)).val())
        kpad = max(kpad.Solids(), key=lambda q: q.Volume())
        kb = kpad.BoundingBox()
        ring_h = hb - entry - t - (rules("cushion_ring_gap_mm", 5))
        holder = Plate(DL, DW, ring_h)
        holder.opening(_move(_offset(base_, pad_gap), DL / 2, DW / 2), f"Stripper ring opening = post + {pad_gap:g} mm per side", "")
        comps = shoes + [nest_,
            steel.comp("Trim steel (upper)", [(-DL / 2, -DW / 2, pl - entry)], material=dm, hardness=dh, color="hard",
                       notes=pnotes + [f"Cutting edge {tol_['finish_working']}; goes {entry:g} mm past the edge of the trim post", tol_["heat_treat_note"]]),
            Comp("Knock-out pad (upper)", kpad.translate(cq.Vector(-kb.xmin, -kb.ymin, -kb.zmin)), [(kb.xmin, kb.ymin, kb.zmin)], material=kom,
                 hardness=koh, color="plate", size=(kb.xlen, kb.ylen, kb.zlen), drawing="solid",
                 notes=[f"Outside shape of the part, {pad_gap:g} mm gap to the trim steel; spring loaded, held by stripper bolts",
                        f"Clamps the part before the cut and pushes it out of the trim steel (stroke {entry + t + 2:.1f} mm)"]),
            _pad_springs(rules, top_pad or kpts, top + pad_t, pl + ha, "knock-out pad"),
            holder.comp("Stripper ring (trimmed rim)", [(-DL / 2, -DW / 2, pl - entry - t - ring_h)], material=hm, hardness=hh, color="plate",
                        notes=pnotes + [f"On the press cushion: lifts the trimmed rim {entry + t:.1f} mm up to the edge of the post, so it can be taken away"])]
        notes.append(f"Trimming of the drawn part at its rim: the trim steel goes {entry:g} mm past the post; the knock-out pad pushes the part "
                     "out of the steel, the stripper ring lifts the trimmed rim off the post"
                     + ("." if flanged else "; the wall is pinched off on the edge of the post (pinch trim)."))
    elif cam:
        cush = []
        comps = shoes + [nest_]
        kpts = top_pad or [[ob[0] / 2, ob[1] / 2], [ob[2] / 2, ob[1] / 2], [ob[2] / 2, ob[3] / 2], [ob[0] / 2, ob[3] / 2]]
        kp = Polygon(kpts).bounds
        comps += [Comp("Pressure pad (upper)", _prism(_move(kpts, -kp[0], -kp[1]), 0, pad_t).val(), [(kp[0], kp[1], top)], material=kom, hardness=koh,
                       color="plate", size=(kp[2] - kp[0], kp[3] - kp[1], pad_t), drawing="solid",
                       notes=["Spring loaded, held by stripper bolts: on the part before the cams move in, off it after they are back out"]),
                  _pad_springs(rules, kpts, top + pad_t, pl + ha, "pressure pad")]
    else:
        # the face of the die lies on the metal, not on the blank holder: room for the sheet over the whole face
        cavity = cavity.cut(cq.Solid.makeBox(DL + 2, DW + 2, t, cq.Vector(-DL / 2 - 1, -DW / 2 - 1, pl)))
        cavity = max(cavity.Solids(), key=lambda q: q.Volume())
        if vent and bb.zlen > 0:
            vx, vy = Polygon(outline).representative_point().coords[0]
            punch = punch.cut(cq.Solid.makeCylinder(vent / 2, bb.zlen + hb + 2, cq.Vector(vx, vy, pl - hb - 1)))
            bshoe.hole(vx + SL / 2, vy + SW / 2, vent, "thru", f"Ø{vent:g} air vent")
            notes.append(f"Air vent Ø{vent:g} mm through the punch and the bottom shoe: without it the part is held on the punch by vacuum.")
        kcomps = []
        if top_pad:
            cavity = cavity.cut(_prism(_offset(top_pad, pad_gap), top - 0.5, ha).val())
            kp = Polygon(top_pad).bounds
            kcomps = [Comp("Knock-out pad (upper)", _prism(_move(top_pad, -kp[0], -kp[1]), 0, pad_t).val(), [(kp[0], kp[1], top)], material=kom,
                           hardness=koh, color="plate", size=(kp[2] - kp[0], kp[3] - kp[1], pad_t), drawing="solid",
                           notes=["Spring loaded, held by stripper bolts: pushes the drawn part out of the die when the press opens",
                                  f"Flush with the bottom of the cavity when closed; {pad_gap:g} mm gap per side"]),
                      _pad_springs(rules, top_pad, top + pad_t, pl + ha, "knock-out pad")]
        else:
            notes.append("Designer review needed: the bottom of the part has no flat for a knock-out pad: ejector pins to be placed in the draw die.")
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
                        notes=pnotes + ["Rides on the press cushion through the cushion pins; strips the drawn part off the punch on the way up",
                                        tol_["heat_treat_note"]]),
        ] + kcomps
    plen = (pl + ha + shoe_h) - (z_shoe_top - shoe_h) - 5
    comps.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(plen).val(),
                      [(x, y, z_shoe_top - shoe_h) for x, y in pillars], kind="std", make=base.get("make") or "",
                      std=f"Guide pillar Ø{pd:g} {tol_['fit_pillar']} × {_round_up(plen, 5):g}", size=(pd, pd, plen), color="std", drawing="none"))
    comps.append(Comp(f"Guide bush Ø{pd:g}", cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(bush_len).val(),
                      [(x, y, pl + ha + shoe_h - bush_len) for x, y in pillars], kind="std", make=base.get("make") or "",
                      std=f"Guide bush Ø{pd:g} {tol_['fit_bush']} × OD {bush_od:g} × {bush_len:g}", size=(bush_od, bush_od, bush_len),
                      color="std", drawing="none"))
    if cush:
        z_cush = pl - entry - t - ring_h if trim else z_shoe_top              # under the ring / the blank holder
        cl = z_cush - z_shoe_top + shoe_h + max(rules("cushion_stroke_mm", 50), bb.zlen + 5 if not trim else 0)
        comps.append(Comp(f"Cushion pin Ø{cpd:g} × {cl:g}", cq.Workplane("XY").circle(cpd / 2).extrude(cl).val(),
                          [(x, y, z_cush - cl) for x, y in cush], kind="std", std=f"Cushion pin Ø{cpd:g} × {cl:g}",
                          size=(cpd, cpd, cl), color="std", drawing="none"))
    comps.append(Comp("Drawn part (reference)", s, [(0.0, 0.0, 0.0)], kind="ref", size=(bb.xlen, bb.ylen, bb.zlen), color="ref", drawing="none"))
    order = [c for c in comps if c.kind == "made"] + [c for c in comps if c.kind == "std"] + [c for c in comps if c.kind == "ref"]
    for i, c in enumerate(order, start=1):
        c.no = f"{i:02d}" if c.kind != "ref" else "REF"
    shut = (pl + ha + shoe_h) - (z_shoe_top - shoe_h)
    notes += ([f"Closed: shut height {shut:.1f} mm."] if trim or cam else
              [f"Draw depth {bb.zlen:.1f} mm; punch–die clearance {clear:.2f} mm per side (t + {rules('draw_clearance_pct', 10):g} %).",
               f"Closed: shut height {shut:.1f} mm; blank holder on the press cushion ({len(cush)} cushion pins)."]) + [
        f"Press {((die.get('press') or {}).get('machine_id')) or '-'} for {die.get('force_t') or 0:.1f} t."]
    return {"name": die["name"], "key": die["key"], "components": order, "notes": notes, "shut_height": round(shut, 1), "travel": bb.zlen,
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


def _cam_reach(rules, rim_out: float, wall_out: float, t: float) -> tuple[float, float]:
    """(wall to cam unit, stroke) of one cam: the unit stays outside the rim of the part, also when it is pushed in."""
    clear = rules("cam_retract_clear_mm", 5)
    stroke = 3 * t + clear                                                   # wall + 2 x t past it + clearance
    return max(rules("cam_unit_l_mm", 120) * 0.6, rim_out - wall_out + 2 * clear + stroke), stroke


def cam_space(shape, t: float) -> tuple[float, float]:
    """Length and width of die set the cams of a drawn part need (part turned as press_shape), 0 where no cam stands."""
    from .mould_design import _orient
    rules = Rules("sheet_metal")
    s = _orient(press_shape(shape), draw_axis(press_shape(shape)))
    bb = s.BoundingBox()
    s = s.translate(cq.Vector(-bb.center.x, -bb.center.y, -bb.zmin))
    need = [0.0, 0.0]
    for g in _cam_groups(_wall_holes_in(press_shape(shape), s, t), rules("cam_unit_w_mm", 80)):
        n = g[0]["n"]
        rim = max(cq.Vector(x, y, 0).dot(n) for x in (-bb.xlen / 2, bb.xlen / 2) for y in (-bb.ylen / 2, bb.ylen / 2))
        wall = max(r["c"].dot(n) for r in g)
        reach, stroke = _cam_reach(rules, rim, wall, t)
        far = wall + reach + rules("cam_unit_l_mm", 120) + stroke
        mid = (max(r["u"] for r in g) + min(r["u"] for r in g)) / 2
        half = (rules("cam_unit_w_mm", 80) + max(r["u"] for r in g) - min(r["u"] for r in g)) / 2
        for k, (a, b) in enumerate(((n.x, -n.y), (n.y, n.x))):
            need[k] = max(need[k], 2 * (abs(a * far + b * mid) + abs(b) * half))
    return need[0], need[1]


def _cam_groups(holes: list, cam_w: float) -> list[list]:
    """Holes one cam unit can pierce together: same direction, side by side closer than two units would need."""
    out = []
    for h in holes:
        c, n = cq.Vector(*h["at"]), cq.Vector(*h["normal"]).normalized()
        n = n if c.x * n.x + c.y * n.y >= 0 else n * -1                       # from the part's centre outwards
        side = cq.Vector(-n.y, n.x, 0)
        row = {"d": (4 * h["area_mm2"] / math.pi) ** 0.5, "c": c, "n": n, "u": c.dot(side), "side": side}
        g = next((g for g in out if g[0]["n"].dot(n) > 0.9998 and any(abs(r["u"] - row["u"]) < cam_w + 10 for r in g)), None)
        if g is None:
            out.append([row])
        else:
            g.append(row)
    return out


def add_cams(des: dict, shape, t: float, lines: list) -> dict:
    """Cam units and cam piercing punches for the holes in the drawn wall (stage 78d), added to the nest and pressure pad of
    draw_die_design(cam=True). Every cam slides on a base on the bottom shoe, is pushed in by a driver on the top shoe and pulled out by
    its return spring; the slug leaves through a drop hole in the nest and the bottom shoe."""
    rules = Rules("sheet_metal")
    comps = des["components"]
    ref = next(c for c in comps if c.kind == "ref")
    holes = _wall_holes_in(shape, ref.shape, t)
    nest = next(c for c in comps if c.name.startswith("Nest"))
    bshoe = next(c for c in comps if c.name.startswith("Bottom shoe"))
    tshoe = next(c for c in comps if c.name.startswith("Top shoe"))
    cam_l, cam_w, cam_h = rules("cam_unit_l_mm", 120), rules("cam_unit_w_mm", 80), rules("cam_unit_h_mm", 70)
    land = rules("die_land_mm")
    pierce_in = 2 * t                                                        # the punch goes this far past the inside of the wall
    stroke = _cam_reach(rules, 0, 0, t)[1]                                   # way back until the punch is clear of the part
    down = stroke / math.tan(math.radians(rules("cam_driver_deg", 45)))      # press travel in which the cam makes its stroke
    rb, z_floor, z_top = ref.shape.BoundingBox(), bshoe.locs[0][2] + bshoe.size[2], tshoe.locs[0][2]
    lx, ly, lz = nest.locs[0]
    here = cq.Vector(-lx, -ly, -lz)
    added, cuts, cams = [], [], []

    def put(name, solid, **k):
        b = solid.BoundingBox()
        added.append(Comp(name, solid.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(b.xmin, b.ymin, b.zmin)], size=(b.xlen, b.ylen, b.zlen),
                          drawing="none", **({"kind": "std", "color": "std"} | k)))
    for i, g in enumerate(_cam_groups(holes, cam_w), start=1):
        n, side = g[0]["n"], g[0]["side"]
        rim_out = max(cq.Vector(x, y, 0).dot(n) for x in (rb.xmin, rb.xmax) for y in (rb.ymin, rb.ymax))
        wall_out = max(r["c"].dot(n) for r in g)
        reach = _cam_reach(rules, rim_out, wall_out, t)[0]
        for r in g:
            c, d = r["c"], r["d"]
            punch = cq.Solid.makeCylinder(d / 2, reach + t / 2 + pierce_in, c + n * reach, n * -1)
            r["punch"] = punch
            put(f"Cam piercing punch Ø{d:.2f}", punch, std=f"Piercing punch Ø{d:.2f} (cam)",
                notes=[f"Moves along the hole axis ({n.x:+.2f}, {n.y:+.2f}, {n.z:+.2f}); {stroke:.1f} mm back when open"])
            put("Cam stripper (urethane)", cq.Solid.makeCylinder(d / 2 + 5, 0.4 * reach, c + n * (t / 2 + 0.05), n).cut(
                cq.Solid.makeCylinder(d / 2 + 0.1, 0.4 * reach + 2, c + n * (t / 2 - 1), n)), std=f"Urethane stripper for Ø{d:.1f}",
                notes=["Holds the wall on the nest while the punch pulls out"])
            btn = max(0.05 * t, 0.02)
            deep = land + max(d, 4) + 4
            inside = c - n * (t / 2)
            cuts.append(cq.Solid.makeCylinder(d / 2 + btn, land + 1, inside + n * 1, n * -1))
            cuts.append(cq.Solid.makeCylinder(d / 2 + 1, deep - land + 0.01, inside - n * land, n * -1))
            drop_d = d + 3
            q = inside - n * (deep - drop_d / 2)
            cuts.append(cq.Solid.makeCylinder(drop_d / 2, q.z - lz + 1, cq.Vector(q.x, q.y, lz - 1)))
            r["drop"] = (q.x, q.y, drop_d)
            if bshoe.plate is not None:
                bshoe.plate.hole(q.x - bshoe.locs[0][0], q.y - bshoe.locs[0][1], drop_d + 1, "thru", f"Ø{drop_d + 1:.1f} slug drop (cam {i})")
        width = cam_w + max(r["u"] for r in g) - min(r["u"] for r in g)
        zc = sum(r["c"].z for r in g) / len(g)
        mid = n * (wall_out + reach + cam_l / 2) + side * ((max(r["u"] for r in g) + min(r["u"] for r in g)) / 2)
        turn = math.degrees(math.atan2(n.y, n.x))
        high = max(cam_h, max(r["c"].z + r["d"] for r in g) - min(r["c"].z - r["d"] for r in g) + 20)

        def block(l_, w_, z0, z1, off=0.0):
            return cq.Solid.makeBox(l_, w_, z1 - z0, cq.Vector(-l_ / 2, -w_ / 2, 0)).rotate(cq.Vector(), cq.Vector(0, 0, 1), turn).translate(
                cq.Vector(mid.x + n.x * off, mid.y + n.y * off, z0))
        z0 = max(zc - high / 2, z_floor + 10)
        put(f"Cam unit {i}", block(cam_l, width, z0, z0 + high), std=f"Die-mount cam unit, {len(g)} punch(es), stroke ≥ {stroke:.1f} mm",
            notes=[f"Driver on the top shoe turns {down:.1f} mm of press stroke into {stroke:.1f} mm sideways; return spring + positive return"])
        put(f"Cam base {i}", block(cam_l + stroke, width, z_floor, z0, stroke / 2), kind="made", color="plate", material="C45 / S50C",
            notes=["Slide base of the cam on the bottom shoe, screwed and dowelled; heel block behind the cam"])
        if z_top - (z0 + high) > 1:
            put(f"Cam driver {i}", block(cam_l / 3, width * 0.6, z0 + high, z_top, cam_l / 3), kind="made", color="hard", material="D2 (1.2379)",
                notes=[f"{rules('cam_driver_deg', 45):g}° driver on the top shoe"])
        cams.append({"no": i, "n": (n.x, n.y, n.z), "stroke": stroke, "punches": [(r["punch"], r["d"], (r["c"].x, r["c"].y, r["c"].z)) for r in g],
                     "drops": [r["drop"] for r in g]})
    ld = rules("lifter_pin_d_mm", 10)
    ring = Polygon(_rim_outline(ref.shape, t)).buffer(0)
    inner = Polygon(_outline_at(nest.shape, nest.shape.BoundingBox().zmax - rb.zlen + max(3 * t, 0.15 * rb.zlen))).buffer(0)
    inner = Polygon([(x + lx, y + ly) for x, y in inner.exterior.coords])
    note = []
    if bshoe.plate is not None:
        lift = _part_lifters(rules, _rim_spots(ring, inner, ld), rb.zlen + 2, rb.zmin, [(bshoe.plate, bshoe.locs[0][2])], z_floor - 0.5 * bshoe.size[2],
                             0, 0, 0, 0, note)
        cuts += [cq.Solid.makeCylinder(ld / 2 + 0.1, rb.zmin - z_floor + 1, cq.Vector(x, y, z_floor - 0.5)) for c in lift for x, y, _z in c.locs]
        added += lift
    if cuts:
        nest.shape = nest.shape.cut(*[c.translate(here) for c in cuts])
    comps = [x for x in comps + added if x.kind == "made"] + [x for x in comps + added if x.kind == "std"] + [x for x in comps if x.kind == "ref"]
    refresh(comps)
    for i, x in enumerate(comps, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    lead = down + 2
    notes = [n for n in des["notes"] if not n.startswith("Perforated part")] + [
        f"Cam piercing: {len(holes)} hole(s) in the drawn wall pierced after the draw by {len(cams)} cam unit(s), each punch along the hole's own "
        "axis into a die button in the nest (stage 78d); the slugs fall through the nest and the bottom shoe.",
        f"Order of the stroke: the pressure pad holds the part {lead:.1f} mm before the bottom, then the cams pierce; on the way up the cams are "
        f"fully back ({stroke:.1f} mm) before the pad lets the part go."] + note
    if not holes:
        notes.append("Designer review needed: no hole across the press direction found in the drawn wall for the cam piercing.")
    return des | {"components": comps, "notes": notes, "cam_holes": len(holes), "cams": cams, "cam_down": down, "pad_travel": lead}


def cam_pierce_die_design(part: dict, shape, t: float, die: dict, lines: list) -> dict:
    """Cam piercing die of a drawn part (stage 78d): the drawn part on a nest, cam units for the holes in the wall, a spring
    pressure pad. Before, the wall holes were 'pierced' in the flat blank before the draw (stretched out of shape)
    and the piercing die had no punch for them."""
    des = draw_die_design(part, shape, t, die, lines, cam=True)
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
    in_holder, hold_h = punch_h - 15, rules("punch_plate_h_mm")
    punch_h = in_holder + hold_h                              # up to the top shoe: it carries the bending force (there was a gap of 7 mm)
    pnch = cq.Workplane("XY").box(u["length"], w_in, punch_h, centered=False)
    if r > 0.3:
        pnch = pnch.edges("|X and <Z").fillet(min(r, w_in / 2 - 0.1))
    bm, bh = _mat(rules, _line(lines, "Bending punch"), dm)
    comps.append(Comp("U-bending punch", pnch.val(), [(-u["length"] / 2, -w_in / 2, z_pad + pad_h + t)], material=bm, hardness=bh,
                      color="hard", size=(u["length"], w_in, punch_h), drawing="solid",
                      notes=[f"Width {w_in:.2f} = inside width of the channel; nose radius R{r:g}", rules.text("heat_treat_note")]))
    z_holder = z_pad + pad_h + t + in_holder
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
        u_die = next(c_ for c_ in comps if c_.name == "U-bending die")
        bx_, by_, bz_ = u_die.locs[0]
        u_die.shape = u_die.shape.cut(*[cq.Solid.makeCylinder(gpd / 2, 1.5 * gpd + 1, cq.Vector(x - bx_, y - by_, z_top - 1.5 * gpd - bz_)) for x, y in pins])
        u_die.notes = list(u_die.notes) + [f"{len(pins)} holes Ø{gpd:g} {rules.text('fit_dowel')} for the gauge pins, {1.5 * gpd:g} deep"]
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

OPERATION_RULES = [            # audit of 25 Dec 2026: the part must come out of every die (die_motion.py checks it)
    ("knockout_gap_mm", 0.5, "mm", "Gap round a knock-out pad / stripper ring, per side"),
    ("knockout_margin_mm", 5, "mm", "Knock-out pad: this far inside the flat of the drawn bottom"),
    ("knockout_pad_h_mm", 25, "mm", "Knock-out pad thickness"),
    ("trim_entry_mm", 1, "mm", "Trim steel goes past the edge of the trim post (at least this, and 2 x t)"),
    ("cushion_ring_gap_mm", 5, "mm", "Stripper ring of the trimming die: gap to the bottom shoe when closed"),
    ("draw_vent_d_mm", 6, "mm", "Air vent through the draw punch"),
    ("module_over_mm", 1, "mm", "Progressive die of a drawn part: station steel beyond the blank, per side"),
    ("lifter_pin_d_mm", 10, "mm", "Spring lifter pin that lifts the part / the strip out of the lower die"),
    ("cam_retract_clear_mm", 5, "mm", "Cam punch goes back this far past the outside of the wall"),
    ("cam_driver_deg", 45, "deg", "Cam driver angle to the press direction"),
]
PILOT_RULES = OPERATION_RULES + [
    ("pilot_clearance_mm", 0.02, "mm", "Pilot Ø = pierced hole Ø − 2 × this (progressive die)"),
    ("pilot_die_relief_mm", 0.5, "mm", "Relief per side of the hole in the die plate under a pilot"),
    ("pilot_lead_t_factor", 1.5, "", "Pilot tip below the punch faces = this × sheet thickness (pilot enters before the punches cut)"),
    # stage 75: stations of every operation (notch / carrier tab / cut-off, wipe forming with a pressure pad)
    ("tab_w_min_mm", 4, "mm", "Carrier tab (part to carrier through the forming stations): width = max(this, tab_w_t_factor × t)"),
    ("tab_w_t_factor", 2, "", "Carrier tab width factor × sheet thickness"),
    ("pilot_ligament_t_factor", 0.75, "", "Carrier steel left each side of a pilot hole must be at least this × t"),
    ("notch_wall_t_factor", 1.0, "", "Thinnest wall of a notching punch (strip edge / bridge) = at least this × t"),
    ("wipe_clearance_pct", 10, "%", "Wiping punch face = inside radius + t × (1 + this %) from the die edge"),
    ("wipe_past_mm", 10, "mm", "Wiping punch goes this far past the end of the bend: the flange is straight then, a longer stroke only needs longer pads and springs"),
    ("wiper_w_mm", 20, "mm", "Wiping punch width across the bend line"),
    ("wiper_w_min_mm", 6, "mm", "Narrowest wiping punch / pressure pad"),
    ("forming_steel_w_mm", 25, "mm", "Forming die steel width (under the web, along the bend line)"),
    ("pad_w_mm", 40, "mm", "Pressure pad width on the web next to the bend line"),
    ("pad_h_min_mm", 12, "mm", "Thinnest pressure pad"),
    # 26 Dec 2026: a tab lanced out of a wall is wiped by a punch that works inside the tab's own window
    ("tab_punch_gap_mm", 0.2, "mm", "Tab lanced out of a wall: the wiping punch stays this far from the end of the tab's window (at least this, and 0.5 x t)"),
    ("tab_punch_min_mm", 0.5, "mm", "Tab lanced out of a wall: thinnest wiping punch that is still drawn; below wiper_w_min_mm the designer is asked to look at it"),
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
