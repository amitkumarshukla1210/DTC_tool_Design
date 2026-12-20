"""Side actions shaped from the part (round R6 part 2, roadmap stage 82; owner's decisions 20 Dec 2026).

Before, a slide or lifter was only counted (in the tool cost) and drawn as a plain block: its moulding face was "cut by
the designer", and a snap bump on the outside wall was not counted at all (the mould concept sees it from below). Now each
place where a mould half cannot come off the part (release check: a part face looking down with cavity steel under it,
or looking up with core steel over it) is worked out from the part itself:

    locked steel    the steel of that half in the column under (cavity) / over (core) the place: cavity or core ∩ a box
                    round the place, so its faces are the part's own faces
    clear           the part is pushed off the core (+Z): steel is in the way while some part material lies under it in
                    the same column (plan view overlap of the steel and the part below the steel's top)
    stepped         locked cavity steel that is already clear on the parting plane goes with the core half: a step in
                    the parting line (stage 82d), not a slide
    slide           else the steel moves out sideways (±X / ±Y) by the smallest stroke that clears it, without cutting
                    through the part on the way; a ring round the part (outside groove, outside thread) is split in two
                    halves that move apart
    lifter          locked core steel (plastic moulds) moves inwards while the ejectors push: stroke s needs the angle
                    atan((s + lifter_clearance_mm) / ejector stroke), at most lifter_angle_max_deg
    not shaped      none of these frees it: the slide / lifter stays in the cost and the design self-check says which
                    place and where ("Designer review needed"; owner's decision: the design cannot be released until a
                    designer clears it)

Die-casting dies have no lifters (as before): their locked core steel is a review note.
All sizes are Design rules (Mould & die database), shipped as EXAMPLE values."""

from __future__ import annotations

import math

import cadquery as cq

from . import mould_db

RULES = {pt: [
    ("slide_clearance_mm", 2.0, "mm", "Shaped slide (R6): it moves this far past the undercut before the part is pushed off"),
    ("slide_stroke_max_mm", 80.0, "mm", "Shaped slide (R6): longest slide stroke tried; more is a review note"),
    ("slide_scrape_max_pct", 0.1, "%", "Shaped slide (R6): part material the slide may scrape on its way out, % of the "
     "slide steel (a thread is flattened there by the designer); more is not a way out"),
    ("slide_split_stroke_ratio", 5.0, "-", "Shaped slide (R6): a ring round the part is made of 2 halves rather than 4 "
     "pieces when the halves' stroke is at most this × the 4 pieces' stroke"),
] for pt in ("plastic", "die_casting")}
RULES["plastic"] += [
    ("lifter_clearance_mm", 1.0, "mm", "Shaped lifter (R6): it moves this far past the undercut while ejecting"),
    ("lifter_angle_max_deg", 12.0, "°", "Shaped lifter (R6): steepest lifter angle; a deeper undercut is a review note"),
    # stage 82b: unscrewing core for a thread inside the part (owner's decision: 3 drives, suggested by a rule, switchable)
    ("unscrew_extra_turns", 1.0, "turns", "Unscrewing core (R6): turns past the thread length before the part is free"),
    ("unscrew_rack_max_cavities", 4.0, "cavities", "Unscrewing core (R6): up to this many cavities the rack and gear "
     "(driven by the mould opening) is suggested; more cavities: electric servo motor"),
    ("unscrew_rpm", 60.0, "rpm", "Unscrewing core (R6): turning speed of a motor-driven unscrewing core"),
    ("unscrew_rack_extra_s", 1.0, "s", "Unscrewing core (R6): slower mould opening with a rack and gear, per cycle"),
    ("unscrew_gear_factor", 1.6, "-", "Unscrewing core (R6): gear pitch diameter = this × the threaded core diameter"),
    ("unscrew_gear_t_mm", 20.0, "mm", "Unscrewing core (R6): gear thickness"),
    ("unscrew_pinion_d_mm", 30.0, "mm", "Unscrewing core (R6): pinion the rack drives (on the step-up gear shaft)"),
    ("unscrew_step_up", 3.0, "-", "Unscrewing core (R6): step-up ratio of the gear train (drive gear Ø / core gear Ø)"),
    ("unscrew_rack_travel_max_mm", 150.0, "mm", "Unscrewing core (R6): longest rack travel; the rule suggests a servo "
     "motor when the rack would travel more"),
]
DRIVES = {"rack": "Rack and gear (driven by the mould opening)", "servo": "Electric servo motor with gears",
          "hydraulic": "Hydraulic motor with gears"}
_EX = "EXAMPLE placeholder - replace with your supplier / catalogue value."
_BOM_BASE = {"unit_cost_rule": "0", "weight_rule": "0", "hours_rule": "0", "amount_rule": "0", "process_code": "", "material_code": "",
             "operations": "", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True,
             "notes": _EX + " R6 stage 82b: unscrewing core (0 until a thread inside the part is found)."}
BOM = {"plastic": (
    {"element": "Unscrewing core (threaded, turned and ground)", "category": "made", "quantity_rule": "us_cores * cavities",
     "material_code": "H13 (1.2344)", "weight_rule": "1.5", "process_code": "Grinding", "hours_rule": "6 + 2 * us_turns"},
    {"element": "Unscrewing gear train (gear, bearings, gear plate)", "category": "bought_out",
     "quantity_rule": "us_cores * cavities", "unit_cost_rule": "18000"},
    {"element": "Rack and rack guide (unscrewing drive)", "category": "bought_out", "quantity_rule": "us_rack",
     "unit_cost_rule": "45000"},
    {"element": "Electric servo motor and drive (unscrewing)", "category": "bought_out", "quantity_rule": "us_servo",
     "unit_cost_rule": "350000"},
    {"element": "Hydraulic motor and valve (unscrewing)", "category": "bought_out", "quantity_rule": "us_hyd",
     "unit_cost_rule": "220000"},
    {"element": "Unscrewing mechanism fitting", "category": "process", "quantity_rule": "min(us_cores, 1)",
     "process_code": "Fitting & assembly", "hours_rule": "16"},
)}
DIRS = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
TYPES = ("plastic", "die_casting")


def seed() -> dict:
    """Add the Design rules of stage 82 when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for pt, rows in RULES.items():
        for name, value, unit, desc in rows:
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": value, "text": "", "unit": unit,
                                          "description": desc, "is_example": True})
                added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for pt, rows in BOM.items():
        for row in rows:
            if (pt, row["element"]) not in have:
                d["bom_elements"].append({"part_type": pt} | _BOM_BASE | row)
                added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules(part_type: str) -> dict:
    r = mould_db.design_rules(part_type)
    out = {}
    for name, value, *_ in RULES.get(part_type, ()):
        v = (r.get(name) or {}).get("value")
        out[name] = float(v) if v not in (None, "") else float(value)
    return out


class _Plan:
    """Plan views (XY) of the part below a height and of solids, from triangle meshes (shapely)."""

    def __init__(self, part):
        import numpy as np
        verts, tris = part.copy().tessellate(0.1, 0.2)
        v = np.array([(p.x, p.y, p.z) for p in verts], float)
        self.tri = v[np.array(tris, dtype=np.int64)]
        self._below: dict = {}

    @staticmethod
    def _union(tri):
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        polys = []
        for t in tri:
            p = Polygon([(float(a[0]), float(a[1])) for a in t])
            if p.area > 1e-6:
                polys.append(p)
        return unary_union(polys).buffer(0) if polys else Polygon()

    def below(self, z: float):
        """Plan view of the part material below height z (its faces lower than z)."""
        k = round(z, 2)
        if k not in self._below:
            low = self.tri[self.tri[:, :, 2].min(axis=1) < z - 0.05]
            self._below[k] = self._union(low)
        return self._below[k]

    def of(self, solid):
        import numpy as np
        verts, tris = solid.tessellate(0.1, 0.3)
        v = np.array([(p.x, p.y, p.z) for p in verts], float)
        return self._union(v[np.array(tris, dtype=np.int64)]) if len(tris) else None


def _vol(s) -> float:
    try:
        return float(s.Volume())
    except Exception:  # noqa: BLE001
        return 0.0


def _clear(plan: _Plan, steel_plan, ztop: float, dx: float = 0.0, dy: float = 0.0) -> bool:
    from shapely import affinity
    moved = affinity.translate(steel_plan, dx, dy)
    return moved.intersection(plan.below(ztop)).area < 0.5


def _path_cut(steel, part, d, stroke: float) -> float:
    """Part material the steel cuts on its way out (largest of a third, two thirds and the full stroke), mm³."""
    cut = 0.0
    for f in (1 / 3, 2 / 3, 1.0):
        t = stroke * f
        cut = max(cut, _vol(steel.translate(cq.Vector(d[0] * t, d[1] * t, 0)).intersect(part)))
    return cut


def _stroke(plan, part, steel, steel_plan, ztop, d, clear_mm, max_mm, scrape_pct=0.0):
    """(stroke, scraped mm³) along d: the smallest stroke (0.5 mm steps) that clears the steel, plus the clearance; the
    steel may scrape at most scrape_pct % of its volume on the way. None when no stroke does."""
    t = 0.5
    while t <= max_mm:
        if _clear(plan, steel_plan, ztop, d[0] * t, d[1] * t):
            s = t + clear_mm
            cut = _path_cut(steel, part, d, s)
            ok = cut <= max(0.05, scrape_pct / 100 * _vol(steel))
            return (s, cut if cut > 0.05 else 0.0) if ok else None
        t += 0.5
    return None


def _box(x0, y0, z0, x1, y1, z1):
    return cq.Solid.makeBox(max(x1 - x0, 0.01), max(y1 - y0, 0.01), max(z1 - z0, 0.01), cq.Vector(x0, y0, z0))


def _prism(pts, z0, z1):
    w = cq.Workplane("XY").workplane(offset=z0).polyline(pts).close().extrude(z1 - z0)
    return w.val()


def _rings(steel):
    """Ways to split steel all round the part: two halves (across X, across Y) and four quarters cut on the diagonals
    of its plan box, each piece with the direction it moves out."""
    b = steel.BoundingBox()
    z0, z1 = b.zmin - 1, b.zmax + 1
    big = 10 * max(b.xlen, b.ylen, 10.0)
    cx, cy = b.center.x, b.center.y
    out = []
    for d in (DIRS[0], DIRS[2]):
        if d[0]:
            pos, neg = _box(cx, cy - big, z0, cx + big, cy + big, z1), _box(cx - big, cy - big, z0, cx, cy + big, z1)
        else:
            pos, neg = _box(cx - big, cy, z0, cx + big, cy + big, z1), _box(cx - big, cy - big, z0, cx + big, cy, z1)
        out.append([(d, steel.intersect(pos)), ((-d[0], -d[1]), steel.intersect(neg))])
    k = big / max(b.xlen, b.ylen, 1.0)
    c = [(cx + (b.xmax - cx) * k, cy + (b.ymax - cy) * k), (cx + (b.xmin - cx) * k, cy + (b.ymax - cy) * k),
         (cx + (b.xmin - cx) * k, cy + (b.ymin - cy) * k), (cx + (b.xmax - cx) * k, cy + (b.ymin - cy) * k)]
    o = (cx, cy)
    quarters = [((1.0, 0.0), [o, c[3], c[0]]), ((0.0, 1.0), [o, c[0], c[1]]), ((-1.0, 0.0), [o, c[1], c[2]]),
                ((0.0, -1.0), [o, c[2], c[3]])]
    out.append([(d, steel.intersect(_prism(pts, z0, z1))) for d, pts in quarters])
    return out


def analyse(sp: dict, part_type: str, eject_stroke: float | None = None, grow: float = 1.0) -> dict:
    """Side actions of one cavity (design coordinates of split_core_cavity).

    Returns {"slides": [{"dir", "core" (solid), "centre", "stroke", "kind": "hole" | "shaped"}], "lifters": [{"head",
    "dir", "stroke", "angle_deg", "at"}], "stepped": [{"steel", "at"}], "open": [{"half", "at", "why"}]}."""
    out = {"slides": [], "lifters": [], "stepped": [], "open": [], "threads": []}
    for h in sp.get("side_holes") or []:
        out["slides"].append({"dir": tuple(h["dir"]), "core": h["core"], "centre": tuple(h["centre"]), "stroke": None,
                              "kind": "hole"})
    places = (sp.get("release") or {}).get("places") or []
    if part_type not in TYPES or not places:
        return out
    R = rules(part_type)
    s, pl, cavity, core = sp["part"], sp["pl"], sp["cavity"], sp["core"]
    plan = _Plan(s)
    for p in places:
        x0, y0, z0, x1, y1, z1 = p["box"]
        at = p.get("at") or [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1), round(z1, 1)]
        try:
            if p["half"] == "cavity":
                steel = cavity.intersect(_box(x0 - grow, y0 - grow, pl, x1 + grow, y1 + grow, z1))
                if _vol(steel) < 1.0:
                    out["open"].append({"half": "cavity", "at": at, "why": "no steel found under the place"})
                    continue
                sb = steel.BoundingBox()
                sp_plan = plan.of(steel)
                if sb.zmin <= pl + 0.05 and _clear(plan, sp_plan, sb.zmax):
                    out["stepped"].append({"steel": steel, "at": at})       # stage 82d: a step of the parting line
                    continue
                best = None
                for d in DIRS:
                    st = _stroke(plan, s, steel, sp_plan, sb.zmax, d, R["slide_clearance_mm"], R["slide_stroke_max_mm"])
                    if st is not None and (best is None or st[0] < best[1]):
                        best = (d, st[0])
                if best:
                    out["slides"].append({"dir": best[0], "core": steel, "centre": (sb.center.x, sb.center.y, sb.center.z),
                                          "stroke": round(best[1], 1), "kind": "shaped", "at": at})
                    continue
                # a ring round the part (outside groove / thread): two halves moving apart, or four quarters (one per
                # side) when the halves would have to slide along a straight groove; the one with the shortest stroke
                options = []
                for option in _rings(steel):
                    got = []
                    for d, piece in option:
                        if _vol(piece) < 1.0:
                            continue
                        st = _stroke(plan, s, piece, plan.of(piece), piece.BoundingBox().zmax, d, R["slide_clearance_mm"],
                                     R["slide_stroke_max_mm"], R["slide_scrape_max_pct"])
                        if st is None:
                            got = None
                            break
                        got.append((d, piece, st[0], st[1]))
                    if got:
                        options.append(got)
                split = None
                if options:
                    shortest = min(max(g[2] for g in o) for o in options)
                    fit = [o for o in options if max(g[2] for g in o) <= R["slide_split_stroke_ratio"] * shortest]
                    split = min(fit, key=lambda o: (len(o), max(g[2] for g in o)))
                if split:
                    for d, half, st, cut in split:
                        hb = half.BoundingBox()
                        out["slides"].append({"dir": d, "core": half, "centre": (hb.center.x, hb.center.y, hb.center.z),
                                              "stroke": round(st, 1), "kind": "shaped", "at": at, "ring": len(split),
                                              "scrape_mm3": round(cut, 2)})
                    continue
                out["open"].append({"half": "cavity", "at": at, "why": "no side movement frees the steel under it"})
            else:
                ring = p.get("ring")
                if ring and ring.get("helix"):
                    # stage 82b: a thread inside the part - an unscrewing core turns out of it
                    if part_type != "plastic":
                        out["open"].append({"half": "core", "at": at, "why": "a thread inside a die-cast part: machine it, "
                                            "or an unscrewing core by the designer"})
                        continue
                    out["threads"].append(_thread(p, ring, core, R))
                    continue
                if ring:
                    out["open"].append({"half": "core", "at": at, "why": "a groove or rib all round the inside: it needs a "
                                        "collapsible core"})
                    continue
                if part_type != "plastic":
                    out["open"].append({"half": "core", "at": at, "why": "dies have no lifters"})
                    continue
                cb = core.BoundingBox()
                head = core.intersect(_box(x0 - grow, y0 - grow, z0 - 0.01, x1 + grow, y1 + grow, cb.zmax))
                if _vol(head) < 1.0:
                    out["open"].append({"half": "core", "at": at, "why": "no steel found over the place"})
                    continue
                # only the column part of the core that sits over the place (the core above the part's own inside)
                pieces = sorted(head.Solids(), key=lambda q: -q.Volume())
                head = pieces[0] if pieces else head
                hb = head.BoundingBox()
                h_plan = plan.of(head)
                best = None
                for d in DIRS:
                    st = _stroke(plan, s, head, h_plan, hb.zmax, d, R["lifter_clearance_mm"], 40.0)
                    if st is not None and (best is None or st[0] < best[1]):
                        best = (d, st[0])
                if not best:
                    out["open"].append({"half": "core", "at": at, "why": "no inward movement frees the core steel over it"})
                    continue
                es = float(eject_stroke or 0.0)
                ang = math.degrees(math.atan(best[1] / es)) if es > 0 else 0.0     # no stroke known (tool cost): not checked
                if ang > R["lifter_angle_max_deg"]:
                    out["open"].append({"half": "core", "at": at, "why": f"the lifter would need {ang:.1f}° (more than "
                                        f"lifter_angle_max_deg {R['lifter_angle_max_deg']:g}°) for a {best[1]:.1f} mm stroke"})
                    continue
                out["lifters"].append({"head": head, "dir": best[0], "stroke": round(best[1], 1),
                                       "angle_deg": round(max(ang, 1.0), 1), "at": at, "box": p["box"]})
        except Exception as exc:  # noqa: BLE001 - one place that cannot be worked out is a review note, not a stopped design
            out["open"].append({"half": p["half"], "at": at, "why": f"could not be worked out ({exc})"})
    return out


def _thread(p: dict, ring: dict, core, R: dict) -> dict:
    """The threaded core: the core steel inside the thread's outer radius (+0.5 mm) from the parting plane up, turned out
    by thread length / pitch + unscrew_extra_turns turns."""
    cx, cy = ring["centre"]
    x0, y0, z0, x1, y1, z1 = p["box"]
    r_out = max(x1 - x0, y1 - y0) / 2 + 0.5
    cb = core.BoundingBox()
    cyl = cq.Solid.makeCylinder(r_out, cb.zmax - cb.zmin + 2, cq.Vector(cx, cy, cb.zmin - 1))
    steel = core.intersect(cyl)
    pieces = sorted(steel.Solids(), key=lambda q: -q.Volume()) if _vol(steel) > 0 else []
    steel = pieces[0] if pieces else steel
    length = z1 - z0
    pitch = float(ring.get("pitch") or length)
    turns = length / pitch + R["unscrew_extra_turns"]
    return {"steel": steel, "centre": (cx, cy), "r_out": round(r_out, 2), "z0": z0, "z1": z1, "pitch": round(pitch, 2),
            "length": round(length, 1), "turns": round(turns, 2), "at": p.get("at")}


def rack_travel(turns: float, part_type: str = "plastic") -> float:
    """Rack travel (mm) for the turns: the rack drives a pinion on the step-up gear shaft."""
    R = rules(part_type)
    return turns * math.pi * R["unscrew_pinion_d_mm"] / max(R["unscrew_step_up"], 1e-6)


def drive(cavities: int, typed: str | None, turns: float = 0.0, part_type: str = "plastic") -> tuple[str, str]:
    """(drive, why) of an unscrewing core: what you chose under Tool features, else the rule (owner's decision): a rack
    and gear up to unscrew_rack_max_cavities when its travel fits unscrew_rack_travel_max_mm, else an electric servo motor."""
    if typed in DRIVES:
        return typed, "your choice under Tool features"
    R = rules(part_type)
    lim, tmax = R["unscrew_rack_max_cavities"], R["unscrew_rack_travel_max_mm"]
    travel = rack_travel(turns, part_type)
    if cavities > lim:
        return "servo", f"{cavities} cavities > unscrew_rack_max_cavities {lim:g} (EXAMPLE rule)"
    if travel > tmax:
        return "servo", (f"the rack would travel {travel:.0f} mm > unscrew_rack_travel_max_mm {tmax:g} (EXAMPLE rule)")
    return "rack", (f"{cavities} cavit{'y' if cavities == 1 else 'ies'} ≤ unscrew_rack_max_cavities {lim:g} and rack travel "
                    f"{travel:.0f} mm ≤ {tmax:g} mm (EXAMPLE rules)")


def counts(res: dict, merge: float) -> dict:
    """Slides per cavity (side holes and shaped slides on the same side within merge mm are one slide) and lifters."""
    groups: list = []
    for a in res["slides"]:
        g = next((g for g in groups if g["dir"] == a["dir"]
                  and any(math.dist(a["centre"][:2], q["centre"][:2]) <= merge for q in g["items"])), None)
        if g is None:
            groups.append({"dir": a["dir"], "items": [a]})
        else:
            g["items"].append(a)
    return {"slides": len(groups), "lifters": len(res["lifters"]), "groups": groups}


_FOUND: dict = {}


def found(shape, part_type: str, axis: str, key=None) -> dict:
    """Slides and lifters per cavity worked out from the part for the tool cost (same analysis as the mould design;
    cached by key, e.g. the file's content hash). {"slides", "lifters", "stepped", "open"}."""
    from .tool_design import Rules
    from . import mould_design
    if key is not None and key in _FOUND:
        return _FOUND[key]
    R = Rules(part_type)
    bb = mould_design._orient(shape, axis).BoundingBox()
    sp = mould_design.split_core_cavity(shape, axis, R("shrinkage_pct") / 100, bb.xlen + 50, bb.ylen + 50,
                                        R("cavity_wall_mm"), close_mm=R("side_hole_close_mm", 0.0),
                                        step_mm=R("side_hole_step_mm", 1.0))
    res = analyse(sp, part_type)
    merge = float((mould_db.sizing_rules(part_type).get("undercut_merge_mm") or {}).get("value") or 120.0)
    c = counts(res, merge)
    out = {"slides": c["slides"], "lifters": c["lifters"], "stepped": len(res["stepped"]), "open": len(res["open"]),
           "threads": [{k: t[k] for k in ("pitch", "length", "turns", "r_out")} for t in res.get("threads") or []]}
    if key is not None:
        _FOUND[key] = out
    return out
