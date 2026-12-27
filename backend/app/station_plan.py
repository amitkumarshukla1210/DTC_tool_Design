"""Station plan of a sheet-metal die (roadmap stage 75): which operation is made where, so the die can make every feature.

    flat pattern (outline, holes, bend lines)  ->  flanges (the side of each bend line that turns), the web (what stays flat)
    bend groups      bends formed in one station: parallel bends whose flanges do not hold another bend; a bend that lies
                     on another bend's flange is formed first (outer flange first), in its own station
    progressive      1 pierce (part holes + pilot holes in the carrier)
                     2 notch (formed parts: the scrap around the part is cut, the part stays on a tab to the carrier)
                       idle stations (Parameters → idle_stations)
                       one forming station per bend group (wipe bending with a pressure pad)
                       draw station(s) (drawn parts: one per draw of the Sheet-metal tools)
                     n cut-off (formed: the tab is cut) or blank-through (flat part: the outline is cut, the part drops)
    stage tools      one die per operation, and one bending die per bend group

The station count of the plan is the station count of the tool cost (stage 75: the design drives the cost).
Geometry only - every size of the tools comes from Design rules; nothing is priced here.
"""

from __future__ import annotations

import math

from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

BIG = 1e5


def _poly(pts) -> Polygon:
    p = Polygon(pts)
    return p if p.is_valid else p.buffer(0)


def flanges(fp: dict) -> list[dict]:
    """One row per bend: {i, line, orient ('x' = line along the feed, 'y' = across), at (line position), span (a0, a1),
    side (+1 / −1: where the flange is), flange (polygon), length_mm (bend line to flange end), angle_deg, radius_mm}."""
    out = []
    outline = _poly(fp["outline"])
    for i, b in enumerate(fp.get("bends") or []):
        if not b.get("line"):
            continue
        (x1, y1), (x2, y2) = b["line"]
        orient = "x" if abs(x2 - x1) >= abs(y2 - y1) else "y"
        fx, fy = b.get("far_side") or (x1, y1)
        if orient == "x":
            at = (y1 + y2) / 2
            side = 1 if fy > at else -1
            half = box(-BIG, at, BIG, BIG) if side > 0 else box(-BIG, -BIG, BIG, at)
            a0, a1 = sorted((x1, x2))
        else:
            at = (x1 + x2) / 2
            side = 1 if fx > at else -1
            half = box(at, -BIG, BIG, BIG) if side > 0 else box(-BIG, -BIG, at, BIG)
            a0, a1 = sorted((y1, y2))
        fl = outline.intersection(half)
        if b.get("region"):                              # turns only its own tab, not all the metal behind its line
            fl = fl.intersection(_poly(b["region"]))
        bx = fl.bounds if not fl.is_empty else (at, at, at, at)
        if orient == "x":
            length = (bx[3] - at) if side > 0 else (at - bx[1])
            a0, a1 = max(a0, outline.bounds[0]), min(a1, outline.bounds[2])
        else:
            length = (bx[2] - at) if side > 0 else (at - bx[0])
            a0, a1 = max(a0, outline.bounds[1]), min(a1, outline.bounds[3])
        out.append({"i": i, "line": b["line"], "orient": orient, "at": at, "span": (a0, a1), "side": side, "flange": fl,
                    "length_mm": max(length, 0.0), "angle_deg": float(b.get("angle_deg") or 90),
                    "radius_mm": float(b.get("inner_radius_mm") or 0), "up": 1 if float(b.get("up") or -1) > 0 else -1})
    return out


def web(fp: dict, fl: list[dict] | None = None) -> Polygon:
    """What stays flat: the outline without the flanges."""
    fl = flanges(fp) if fl is None else fl
    w = _poly(fp["outline"])
    if fl:
        w = w.difference(unary_union([f["flange"] for f in fl]))
    if w.geom_type == "MultiPolygon":
        w = max(w.geoms, key=lambda g: g.area)
    return w


def bend_levels(fl: list[dict]) -> dict:
    """{bend: level}: 1 = on the web, higher = its line lies on another bend's flange, so it is formed before that one."""
    # a bend whose line lies on another bend's flange is the outer one: formed before that one
    inner = {}
    for f in fl:
        mid = LineString(f["line"]).interpolate(0.5, normalized=True)
        inner[f["i"]] = [g["i"] for g in fl if g["i"] != f["i"] and g["flange"].buffer(-1e-6).contains(mid)]
    level = {}

    def depth(i, seen=()):
        if i in level:
            return level[i]
        level[i] = 1 + max((depth(j, seen + (i,)) for j in inner[i] if j not in seen), default=0)
        return level[i]
    for f in fl:
        depth(f["i"])
    return level


def bend_groups(fp: dict, fl: list[dict] | None = None) -> list[list[int]]:
    """Bends formed together, in forming order (outer flanges first). Stage dies: die_club joins groups of one direction."""
    fl = flanges(fp) if fl is None else fl
    if not fl:
        return []
    level = bend_levels(fl)
    groups = []
    for lv in sorted(set(level.values()), reverse=True):        # the deepest (outer) first
        for orient in ("x", "y"):
            # one press stroke wipes one way: flanges that go the other way need their own die (the part is turned over)
            for up in sorted({f["up"] for f in fl}, reverse=True):
                g = [f["i"] for f in fl if level[f["i"]] == lv and f["orient"] == orient and f["up"] == up]
                if g:
                    groups.append(g)
    return groups


def face_down(fp: dict) -> dict:
    """The flat pattern turned over (seen from its other face): every bend changes its direction. The bending steels of a die
    push down, so a part whose bends go up is laid in with its other face up - without this the part comes out as its mirror image."""
    W = fp["width_mm"]
    m = lambda p: [round(p[0], 3), round(W - p[1], 3)]
    formed = {}
    if fp.get("formed"):
        from . import die_forms
        formed = {"formed": die_forms.over(fp["formed"], W)}
    flip = lambda bs: [dict(b, up=-(b.get("up") or -1), **({"line": [m(p) for p in b["line"]], "far_side": m(b["far_side"])} if b.get("line") else {}),
                       **{k: [m(p) for p in b[k]] for k in ("own", "region") if b.get(k)})
                       for b in bs or []]
    return dict(fp, outline=[m(p) for p in fp["outline"]][::-1], holes=[[m(p) for p in h][::-1] for h in fp.get("holes") or []],
                bends=flip(fp.get("bends")), **({"prior": flip(fp["prior"])} if fp.get("prior") else {}), over=True, **formed)


def goes_up(bends: list) -> bool:
    return bool(bends) and all(b.get("line") and float(b.get("up") or -1) > 0 for b in bends)


def carrier_side(fp: dict, w: Polygon | None = None) -> int:
    """−1: carrier along the low-y edge of the part, +1: high-y edge, 0: the web reaches neither edge (centre carrier)."""
    w = web(fp) if w is None else w
    # slivers left along the edges by the flange cut (outline minus flanges) are not web: opened by 0.25 mm first
    w2 = w.buffer(-0.25).buffer(0.25)
    w = w2 if not w2.is_empty else w
    y0, y1 = _poly(fp["outline"]).bounds[1], _poly(fp["outline"]).bounds[3]
    lo, hi = w.bounds[1] <= y0 + 0.5, w.bounds[3] >= y1 - 0.5
    return -1 if lo else (1 if hi else 0)


def progressive(fp: dict, ops: list[str], idle: int = 0, draws: int = 0) -> dict:
    """The stations of a progressive die: {stations: [{no, ops, name}], count, groups, formed, carrier_side}."""
    from .sheet_tools import after_draw
    late = after_draw(list(ops)) and "drawn" in fp    # bottom holes of a drawn part: pierced after the draw
    trim, cam = "trim" in ops, "cam_pierce" in ops
    ops = set(ops)
    fl = flanges(fp) if "bend" in ops else []
    groups = bend_groups(fp, fl) if fl else []
    formed = bool(groups) or ("draw" in ops) or bool(ops & {"form", "flange", "emboss"})
    side = carrier_side(fp, web(fp, fl)) if formed else -1
    # stage 77c: a part flanged on both strip sides (the flat web reaches neither strip edge: a panel flanged all round)
    # hangs on a tab at the free edge of its carrier-side flange (lower edge). That flange cannot be wiped down while
    # the tab holds it, so it is formed at the last station, after the tab is cut ("cut-off and form").
    last_bends, prog = [], groups                   # groups stay the bend groups of the stage dies (one die per group)
    if side == 0 and groups:
        last_bends = [f["i"] for f in fl if f["orient"] == "x" and f["side"] < 0]
        prog = [g2 for g2 in ([i for i in g if i not in last_bends] for g in groups) if g2]
    st = [{"ops": ["pierce", "pilot_holes"], "name": "Pierce" + (" holes + pilot holes" if fp.get("holes") and not late else " pilot holes")}]
    if formed:
        st.append({"ops": ["notch"], "name": "Notch: scrap cut, part on a tab to the carrier"})
    st += [{"ops": ["idle"], "name": "Idle"} for _ in range(max(int(idle), 0))]
    # stage 77b: ribs / beads / embosses are stretch-formed while the sheet is still flat, before any flange is bent
    for extra in sorted(ops & {"form", "emboss"}):
        st.append({"ops": [extra], "name": "Form ribs / beads (punch + pad)" if extra == "form" else extra.title()})
    for k, g in enumerate(prog, start=1):
        st.append({"ops": ["bend"], "bends": g, "name": f"Form bend{'s' if len(g) > 1 else ''} {', '.join(str(i + 1) for i in g)} (wipe + pad)"})
    if "draw" in ops:
        for k in range(max(int(draws), 1)):
            st.append({"ops": ["draw"], "name": "Draw" if k == 0 else f"Redraw {k}"})
        if late:
            st.append({"ops": ["pierce_drawn"], "name": "Pierce the holes of the drawn bottom"})
        if cam:
            st.append({"ops": ["cam_pierce"], "name": "Cam pierce the holes of the drawn wall"})
    for extra in sorted(ops & {"flange"}):
        st.append({"ops": [extra], "name": extra.title()})
    if last_bends:
        st.append({"ops": ["cutoff", "bend"], "bends": last_bends,
                   "name": f"Cut-off and form bend{'s' if len(last_bends) > 1 else ''} {', '.join(str(i + 1) for i in last_bends)}: "
                           "tab cut, then the carrier-side flange wiped (part drops)"})
    else:
        drawn = formed and "draw" in ops and trim
        st.append({"ops": ["cutoff", "trim"] if drawn else ["cutoff"] if formed else ["blank"],
                   "name": "Trim the rim and part off: part drops" if drawn else
                           "Cut-off: tab cut, part drops" if formed else "Blank through: part drops"})
    for n, s_ in enumerate(st, start=1):
        s_["no"] = n
    return {"stations": st, "count": len(st), "groups": groups, "formed": formed,
            "carrier_side": side, "flange_tab": bool(last_bends), "last_bends": last_bends}


def stage_dies(ops: list[str], groups: list[list[int]]) -> list[dict]:
    """Stage tools: the operations in order, the bending operation split into one die per bend group."""
    out = []
    for code in ops:
        if code == "bend" and len(groups) > 1:
            out += [{"code": "bend", "bends": g, "group": k} for k, g in enumerate(groups, start=1)]
        else:
            out.append({"code": code})
    return out


def tab_width(t: float, rules) -> float:
    return max(rules("tab_w_min_mm"), rules("tab_w_t_factor") * t)


def angle_note(f: dict) -> str:
    return f"bend {f['i'] + 1}: {f['angle_deg']:g}° R{f['radius_mm']:g}, flange {f['length_mm']:.1f} mm"


__all__ = ["face_down", "goes_up", "flanges", "web", "bend_groups", "carrier_side", "progressive", "stage_dies", "tab_width", "angle_note", "math"]
