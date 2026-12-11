"""Joints of an assembly found in its 3D model (roadmap stage 72a).

Every pair of parts placed in the assembly is checked for contact:
    plane faces touching (opposite normals, gap ≤ contact_tol_mm)      → contact patch (area, length, width, perimeter)
        narrow patch (width < lap_min_width_mm): an edge standing on a face  → "seam"  (fillet weld along its length)
        the whole end face of a part on a face (a tube or bar end)          → "butt"  (welded all round: length = perimeter)
        wide patch: two faces lying on each other                            → "lap"   (spot welds / bead along its length)
    a small part through a hole (cylinders within hole_clearance_mm) or a
    fastener name (bolt, screw, rivet, pin, stud, nut, washer, clip)         → "fastener" (one joint per instance)
The tolerances are Master data → Parameters (part type assembly). The joints only propose: the joint list can be typed or
uploaded (Excel) instead, and the joining process of each joint comes from Mould & die database → Joint rules.
"""

from __future__ import annotations

import re

import cadquery as cq
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepExtrema import BRepExtrema_DistShapeShape

from . import cad_import

FASTENER_NAME = re.compile(r"(?<![a-z])(bolt|screw|rivet|pin|stud|nut|washer|clip|dowel)s?(?![a-z])", re.I)


class JointError(ValueError):
    pass


def _dist(a, b) -> float:
    e = BRepExtrema_DistShapeShape(a.wrapped, b.wrapped)
    e.Perform()
    return e.Value() if e.IsDone() else 1e9


def _near(b1, b2, tol) -> bool:
    return not (b1.xmax + tol < b2.xmin or b2.xmax + tol < b1.xmin or b1.ymax + tol < b2.ymin or b2.ymax + tol < b1.ymin
                or b1.zmax + tol < b2.zmin or b2.zmax + tol < b1.zmin)


def fastener_kind(name: str) -> str:
    n = name.lower()
    m = FASTENER_NAME.search(n)
    w = m.group(1) if m else ""
    return "rivet" if w == "rivet" else "pin" if w in ("pin", "dowel") else "clip" if w == "clip" else "screw"


def contacts(a: cq.Shape, b: cq.Shape, tol: float, clearance: float) -> dict:
    """Plane contact patches and hole contacts between two placed parts."""
    out = {"patches": [], "holes": 0}
    if not _near(a.BoundingBox(), b.BoundingBox(), max(tol, clearance)) or _dist(a, b) > max(tol, clearance):
        return out
    fb_all = [(f, f.BoundingBox()) for f in b.Faces()]
    area_a, area_b = a.Area() or 1.0, b.Area() or 1.0
    for fa in a.Faces():
        ba, ta = fa.BoundingBox(), fa.geomType()
        for fb, bb in fb_all:
            tb = fb.geomType()
            if ta == tb == "PLANE":
                if not _near(ba, bb, tol) or _dist(fa, fb) > tol or fa.normalAt().dot(fb.normalAt()) > -0.99:
                    continue
                c = cq.Shape.cast(BRepAlgoAPI_Common(fa.wrapped, fb.wrapped).Shape())
                area = c.Area()
                if area < 1.0:
                    continue
                box = c.BoundingBox()
                dims = sorted([box.xlen, box.ylen, box.zlen])[1:]
                # an end face: the patch covers a whole face that is a small share of its part's surface
                end = any(area >= 0.9 * f.Area() and f.Area() <= 0.2 * tot for f, tot in ((fa, area_a), (fb, area_b)))
                out["patches"].append({"area_mm2": area, "width_mm": dims[0], "length_mm": dims[1], "end": end,
                                       "perimeter_mm": sum(e.Length() for e in c.Edges())})
            elif ta == tb == "CYLINDER" and _near(ba, bb, clearance) and _dist(fa, fb) <= clearance:
                out["holes"] += 1
    return out


def find(step_path: str, names: dict | None, params: dict, assembly: str | None = None) -> dict:
    """Joints between the parts placed directly in the assembly of a STEP file.

    assembly: name of a sub-assembly inside the file to look in (a sub-assembly has no 3D file of its own); None = the top.
    names: optional {STEP part name: (part id, registered part name, material)} to tie the joints to registered parts.
    Returns {"joints": [...], "parts": [...], "note": ...}; joints with the same parts and contact are added up (count, length).
    """
    tol = float(params.get("contact_tol_mm", 0.05))
    clear = float(params.get("hole_clearance_mm", 1.0))
    lap_w = float(params.get("lap_min_width_mm", 10))
    small = float(params.get("fastener_max_volume_pct", 5))
    try:
        s = cad_import.read_structure(step_path, "assembly")
    except cad_import.ImportError_ as exc:
        raise JointError(str(exc)) from None
    d = s["defs"]
    root = d[s["root"]]
    if assembly and root["name"] != assembly:
        root = next((x for x in d.values() if x["is_assembly"] and x["name"] == assembly), None)
        if root is None:
            raise JointError(f"The 3D file has no sub-assembly '{assembly}': type the joints or upload the Excel joint list.")
    if not root["is_assembly"] or len(root.get("placed", [])) < 2:
        raise JointError("The 3D file of this assembly holds fewer than 2 parts: type the joints or upload the Excel joint list.")
    placed = []
    for k, sh in root["placed"]:
        if sh is None:
            continue
        name = re.sub(r"[_\-\s]+\d+$", "", d[k]["name"]) if d[k]["name"] not in (names or {}) else d[k]["name"]
        placed.append((k, name, cq.Shape.cast(sh)))
    vol = {i: (p[2].Volume() or 0.0) for i, p in enumerate(placed)}
    merged: dict = {}
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            (_ka, na, a), (_kb, nb, b) = placed[i], placed[j]
            c = contacts(a, b, tol, clear)
            if not c["patches"] and not c["holes"]:
                continue
            vi, vj = vol[i], vol[j]
            smaller, bigger = (na, nb) if vi <= vj else (nb, na)
            fast = FASTENER_NAME.search(smaller) or (c["holes"] and min(vi, vj) <= small / 100 * max(vi, vj))
            if fast:
                key = (bigger, smaller, "fastener", fastener_kind(smaller))
                m = merged.setdefault(key, {"count": 0, "length_mm": 0.0, "area_mm2": 0.0, "perimeter_mm": 0.0})
                m["count"] += 1
                continue
            for p in c["patches"]:
                contact = "seam" if p["width_mm"] < lap_w else "butt" if p.get("end") else "lap"
                key = (bigger, smaller, contact, "")
                m = merged.setdefault(key, {"count": 0, "length_mm": 0.0, "area_mm2": 0.0, "perimeter_mm": 0.0})
                m["count"] += 1
                m["length_mm"] += p["perimeter_mm"] if contact == "butt" else p["length_mm"]
                m["area_mm2"] += p["area_mm2"]
                m["perimeter_mm"] += p["perimeter_mm"]
    joints = []
    for n, ((a, b, contact, kind), m) in enumerate(sorted(merged.items(), key=lambda x: (("seam", "butt", "lap", "fastener").index(x[0][2]), x[0])), start=1):
        joints.append({"id": f"J{n}", "a": a, "b": b, "contact": contact, "fastener": kind, "instances": m["count"],
                       "length_mm": round(m["length_mm"], 1), "area_mm2": round(m["area_mm2"], 1),
                       "perimeter_mm": round(m["perimeter_mm"], 1), "source": "3d"})
    return {"joints": joints, "parts": sorted({p[1] for p in placed}),
            "note": f"{len(placed)} parts placed in the 3D; contact gap ≤ {tol:g} mm, holes ≤ {clear:g} mm clearance, lap from "
                    f"{lap_w:g} mm wide"}
