"""Design analysis of a part (stage 77): what the 3D model holds and which rules the tool / mould design will use.

One page before the tool design (part page → Design analysis):

    part        size, volume, weight, surface, projected area and press / opening direction (stored geometry)
    features    per part type, measured on the 3D model or taken from the analyses the tool already makes:
                  sheet metal   thickness, holes (plain / formed, by diameter), pressed ribs, bends (folds), bend radii,
                                flanges and their corners (closed / open), draw depth, box-corner radii, crack check
                  moulds        wall, opening direction, undercuts -> slides / lifters, low draft, thin / thick areas,
                  (plastic, die  holes and pins / bosses by diameter, corner radii
                  casting, ...)
                  machined      turned or milled, drilled holes; forging: outline along the stroke
    logic       how the tool will be designed: every rule row with its formula and the value for this part
                  (Sheet rules / Sheet checks / Sheet operations, Simulation rules, Concept rules, Crack rules, Sizing
                  rules, Design rules, BOM rules of the tool cost trace), with the master-data sheet and EXAMPLE flag
    rules       the Design rules of the part type (the 3D tool design reads them)

Every limit used to read the model is a Parameters row (ANALYSIS_PARAMETERS, EXAMPLE until replaced); nothing here
changes a cost or a design: it only explains them. PDF: pdf().
"""
from __future__ import annotations

import copy
import hashlib
import io
import math
import threading
from pathlib import Path

from . import costing_db, formula, master_data, register, register_setup

# Parameters (part type sheet_metal / general), added by seed() when missing; the value here is only the fall-back
ANALYSIS_PARAMETERS = {
    ("sheet_metal", "analysis_flange_min_t_factor"): (
        3.0, "x t", "Design analysis: a flat face of the sheet square to the main face, at least this x t high, is a flange"),
    ("sheet_metal", "analysis_corner_near_mm"): (
        25.0, "mm", "Design analysis: two flanges at right angles whose ends are at most this far apart meet at a corner"),
    ("sheet_metal", "analysis_corner_closed_t_factor"): (
        4.0, "x t", "Design analysis: the corner is closed (bent, drawn or joined) when the flanges are at most this x t apart; "
                    "farther = open corner (relief / notch in the blank)"),
    ("plastic", "analysis_round_min_span_deg"): (
        320.0, "deg", "Design analysis: a cylinder going at least this far round is a hole (inside) or a pin / boss (outside); "
                      "less is a corner radius"),
}


def seed() -> int:
    """Add the design-analysis Parameters that are missing (existing rows are never changed)."""
    sheets = master_data.tables()
    have = {(r["part_type"], r["parameter"]) for r in sheets["Parameters"]}
    n = 0
    for (pt, k), (v, u, desc) in ANALYSIS_PARAMETERS.items():
        if (pt, k) not in have:
            sheets["Parameters"].append({"part_type": pt, "parameter": k, "value": v, "unit": u, "description": desc + " (EXAMPLE)"})
            n += 1
    if n:
        master_data.write(sheets)
    return n


def _param(part_type: str, name: str) -> float:
    v = master_data.parameters(part_type).get(name)
    return float(v) if isinstance(v, (int, float)) else ANALYSIS_PARAMETERS[(part_type, name)][0]


def _r(v, d=1):
    return None if v is None else round(float(v), d)


def _row(name, value, unit="", note="", status=None):
    return {"name": name, "value": value, "unit": unit, "note": note, "status": status}


def _count(values) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def _groups(values, unit="mm", d=1) -> str:
    """'2 × Ø6.5, 4 × Ø8.4' from a list of diameters."""
    cnt: dict = {}
    for v in values:
        k = round(float(v), d)
        cnt[k] = cnt.get(k, 0) + 1
    return ", ".join(f"{n} × Ø{k:g}" for k, n in sorted(cnt.items())) or "none"


# ---------- 3D measurements that are not made anywhere else ----------

def round_faces(shape, min_span_deg: float) -> dict:
    """Holes (inside cylinders all round), pins / bosses (outside cylinders all round) and corner radii (part cylinders,
    tori) of a model. A cylinder split in several faces counts once (same axis line and radius)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Torus
    from OCP.gp import gp_Pnt, gp_Vec

    def dot(a, b):
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

    cyl, radii = [], []
    for f in shape.Faces():
        s = BRepAdaptor_Surface(f.wrapped)
        kind = s.GetType()
        if kind == GeomAbs_Torus:
            radii.append(s.Torus().MinorRadius())
            continue
        if kind != GeomAbs_Cylinder:
            continue
        c = s.Cylinder()
        ax = c.Axis()
        d = (ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z())
        loc = (ax.Location().X(), ax.Location().Y(), ax.Location().Z())
        u0, u1, v0, v1 = BRepTools.UVBounds_s(f.wrapped)
        p, n = gp_Pnt(), gp_Vec()
        BRepGProp_Face(f.wrapped).Normal((u0 + u1) / 2, (v0 + v1) / 2, p, n)
        rel = (p.X() - loc[0], p.Y() - loc[1], p.Z() - loc[2])
        t = dot(rel, d)
        radial = (rel[0] - t * d[0], rel[1] - t * d[1], rel[2] - t * d[2])
        cyl.append({"r": c.Radius(), "d": d, "loc": loc, "span": u1 - u0, "inside": dot((n.X(), n.Y(), n.Z()), radial) < 0})

    def same_line(a, b):
        if abs(abs(dot(a["d"], b["d"])) - 1) > 1e-4 or abs(a["r"] - b["r"]) > 1e-3:
            return False
        rel = tuple(x - y for x, y in zip(b["loc"], a["loc"]))
        t = dot(rel, a["d"])
        return math.dist((rel[0] - t * a["d"][0], rel[1] - t * a["d"][1], rel[2] - t * a["d"][2]), (0, 0, 0)) < 0.01

    merged: list = []
    for c in cyl:
        g = next((m for m in merged if m["inside"] == c["inside"] and same_line(m, c)), None)
        if g:
            g["span"] += c["span"]
        else:
            merged.append(dict(c))
    full = math.radians(min_span_deg)
    holes = [2 * m["r"] for m in merged if m["span"] >= full and m["inside"]]
    pins = [2 * m["r"] for m in merged if m["span"] >= full and not m["inside"]]
    radii += [m["r"] for m in merged if m["span"] < full]
    return {"holes": holes, "pins": pins, "radii": radii}


def sheet_shape_features(shape, t: float) -> dict:
    """Holes (plain / formed), pressed ribs on the main face, flanges and their corners of a sheet part (rules: Parameters
    hole_* of stage 76c and analysis_* above)."""
    from .geometry import _sheet_faces
    from .tool_design import draw_axis, edge_face_map, through_holes
    faces = _sheet_faces(shape, t)
    out = {"press_axis": draw_axis(shape), "plain": [], "formed": [], "ribs": 0, "flanges": [], "corners_closed": 0,
           "corners_open": 0}
    if not faces:
        return out
    m = edge_face_map(shape)
    main = max(faces, key=lambda f: f.Area())
    nm = main.normalAt()
    seen: list = []
    for f in faces:
        if abs(f.normalAt().dot(nm)) < 0.99:
            continue
        found = through_holes(f, m, t, formed=True)
        if f is main:                                    # stage 77b: an opening closed over by steel (a rib top)
            from .tool_design import _closed_over
            out["ribs"] = sum(1 for w in f.innerWires() if not any(w.wrapped.IsSame(x[0].wrapped) for x in found)
                              and _closed_over(shape, w, f))
        for w, _walls, formed, _depth in found:
            c, dia = w.Center(), _wire_d(w)
            same = next((h for h in seen if (c - h["at"]).Length < 3 * t), None)
            if same:                                     # the same hole seen from the other skin: the smaller opening
                same["d"] = min(same["d"], dia)
                continue
            seen.append({"at": c, "d": dia, "pierce_d": formed[1] if formed else None})
    out["plain"] = [h["d"] for h in seen if h["pierce_d"] is None]
    out["formed"] = [{"top_d": h["d"], "pierce_d": h["pierce_d"]} for h in seen if h["pierce_d"] is not None]
    # flanges: sheet faces square to the main face, at least analysis_flange_min_t_factor x t high, at the outer edge of
    # the part along their normal (the walls of a rib or emboss inside the panel are not flanges); one per skin pair
    hmin = _param("sheet_metal", "analysis_flange_min_t_factor") * t
    pts = [v.Center() for v in shape.Vertices()]
    side = []
    for f in faces:
        n = f.normalAt()
        if abs(n.dot(nm)) > 0.01:
            continue
        bb = f.BoundingBox()
        if sorted((bb.xlen, bb.ylen, bb.zlen))[1] < hmin:
            continue
        at = f.Center().dot(n)
        ext = [p.dot(n) for p in pts]
        if min(abs(at - max(ext)), abs(at - min(ext))) > 3 * t:
            continue
        side.append((f, n, bb, at))
    flanges: list = []                                    # [normal, [skin bboxes]]
    for f, n, bb, at in side:
        g = next((x for x in flanges if abs(n.dot(x[0])) > 0.99 and abs(at * n.dot(x[0]) - x[1]) <= 1.5 * t), None)
        if g:
            g[2].append(bb)
        else:
            flanges.append([n, at * 1.0, [bb]])
    length = lambda bb: max(bb.xlen, bb.ylen, bb.zlen)              # noqa: E731
    height = lambda bb: sorted((bb.xlen, bb.ylen, bb.zlen))[1]       # noqa: E731
    out["flanges"] = [{"length_mm": round(max(length(bb) for bb in fl[2]), 1), "height_mm": round(max(height(bb) for bb in fl[2]), 1)}
                      for fl in flanges]
    # corners: the inner skin (shorter face) of each flange; the outer skin can be one face with the panel edge
    near = _param("sheet_metal", "analysis_corner_near_mm")
    closed = _param("sheet_metal", "analysis_corner_closed_t_factor") * t
    inner = [(fl[0], min(fl[2], key=length)) for fl in flanges]
    for i, (n1, b1) in enumerate(inner):
        for n2, b2 in inner[i + 1:]:
            if abs(n1.dot(n2)) > 0.01:
                continue                                # parallel flanges never meet at a corner
            gap = _box_gap(b1, b2)
            if gap <= closed:
                out["corners_closed"] += 1
            elif gap <= near:
                out["corners_open"] += 1
    return out


def _wire_d(w) -> float:
    circles = [e for e in w.Edges() if e.geomType() == "CIRCLE"]
    if len(circles) == len(w.Edges()) and circles:
        return 2 * circles[0].radius()
    import cadquery as cq
    return math.sqrt(4 * cq.Face.makeFromWires(w).Area() / math.pi)


def _box_gap(a, b) -> float:
    dx = max(0.0, max(a.xmin, b.xmin) - min(a.xmax, b.xmax))
    dy = max(0.0, max(a.ymin, b.ymin) - min(a.ymax, b.ymax))
    dz = max(0.0, max(a.zmin, b.zmin) - min(a.zmax, b.zmax))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


# ---------- logic: the rule rows of the tool cost trace that size the tool ----------

DESIGN_SHEETS = ("Sizing rules", "Design rules", "Mould bases", "Parameters", "Fin")


def trace_logic(tr: dict) -> list[dict]:
    """Groups of rule rows (formula + value for this part) from a tool cost trace: tool sizes (Sizing / Design rules,
    mould base / die set, layout), tool parts and quantities (BOM rules), press / machine. Money nodes are left out:
    they are the tool cost tab."""
    if not tr:
        return []
    nodes = tr.get("nodes") or {}
    dies = {d.get("key") for d in tr.get("dies") or [] if d.get("key")}
    sizes, bom, machine = [], [], []
    for k, n in nodes.items():
        if n.get("money") or any(x in k for x in ("mhr:", "lab:", "den:", "steel:")) or n.get("unit") in ("h", "INR", "INR/h"):
            continue                     # money and machining / labour hours are the tool cost tab, not the design
        src = n.get("source") or {}
        sheet = src.get("sheet") or ""
        row = {"label": n.get("label"), "formula": n.get("formula") or "", "value": n.get("value"), "unit": n.get("unit") or "",
               "source": f"{sheet} → {src['row']}" if sheet and src.get("row") else sheet or n.get("description") or
               ("calculated from " + ", ".join(i.get("name") or "" for i in n.get("inputs") or []) if n.get("inputs") else "tool cost engine"),
               "is_example": bool(src.get("is_example")), "node": k, "kind": n.get("kind"),
               "dies": [k.split(":", 1)[0]] if k.split(":", 1)[0] in dies else []} | _node_calc(n, nodes)
        if ":bom:" in f":{k}" and k.endswith(":qty"):
            if isinstance(n.get("value"), (int, float)) and n["value"] > 0:
                row["source"] = n.get("description") or row["source"]
                bom.append(row)
        elif "trial:" in k or "clamp_force" in k or k.endswith("force_t"):
            machine.append(row)
        elif n.get("kind") == "calculated" or any(s in sheet for s in DESIGN_SHEETS):
            if "programme_shots" in k or k.endswith("tool_weight") or k.endswith("shot_weight") or "trial_hours" in k:
                continue
            sizes.append(row)
    sizes, bom, machine = _merge(sizes), _merge(bom), _merge(machine)
    out = []
    if sizes:
        out.append({"key": "sizes", "title": "Tool sizes: steel, plates, inserts, layout",
                    "note": "Each size of the tool from its rule (Mould & die database → Sizing rules / Design rules) and the "
                            "part's features; the 3D tool design is built to the same sizes.", "rows": sizes})
    if bom:
        out.append({"key": "bom", "title": "Tool parts and quantities (BOM rules)",
                    "note": "How many of each tool part: the quantity rule of each BOM element for this part.", "rows": bom})
    if machine:
        out.append({"key": "machine", "title": "Force and machine",
                    "note": "Force / clamp needed and the smallest machine that fits it (Master data → Machines).", "rows": machine})
    base = tr.get("base") or {}
    if base.get("size_code"):
        out.insert(0, {"key": "base", "title": "Mould base / die set chosen", "note": "Smallest catalogue base that takes the "
                       "inserts / work area (Mould & die database → Mould bases).", "rows": [
                           {"label": "Base", "formula": "smallest base whose insert area ≥ pocket", "value": f"{base.get('series', '')} "
                            f"{base['size_code']} · {base.get('length_mm')} × {base.get('width_mm')} mm", "unit": "",
                            "source": "Mould & die database → Mould bases", "is_example": bool(tr.get("sizing_rules_are_examples")),
                            "node": None, "kind": "input"}]})
    return out


def _node_calc(n: dict, nodes: dict) -> dict:
    """Stage 77n: the Calculation column of a trace row - its formula with the values of its inputs put in."""
    if n.get("kind") != "calculated" or not n.get("formula"):
        return {}
    env = {i["name"]: nodes[i["node"]]["value"] for i in n.get("inputs") or [] if i.get("node") in nodes}
    if n.get("method"):                                  # a value found by a search in code: say what it used
        return {"calc": "worked out from " + ", ".join(f"{k} {formula._num(v)}" for k, v in env.items()
                                                       if isinstance(v, (int, float)))} if env else {}
    cf = formula.calc_fields(n["formula"], env)
    ov = n.get("override") or {}
    if cf and ov:                                        # your value for this part replaces the rule's
        return {"calc": f"changed for this part ({ov.get('note') or 'your value'}); the rule gives {cf['calc']} = "
                        f"{formula._num(cf['calc_value'])}"}
    return cf


def _merge(rows: list) -> list:
    """Rows that are the same in several dies (same rule, formula and value) shown once, with the dies named."""
    out, at = [], {}
    for r in rows:
        v = round(r["value"], 4) if isinstance(r["value"], float) else r["value"]
        key = (r["label"], r["formula"], str(v), r["unit"])
        if key in at:
            at[key]["dies"] += r["dies"]
            continue
        at[key] = r
        out.append(r)
    for r in out:
        if len(r["dies"]) > 1:
            r["label"] = f"{r['label']} · {len(r['dies'])} dies ({', '.join(r['dies'][:4])}{' …' if len(r['dies']) > 4 else ''})"
        elif r["dies"]:
            r["label"] = f"{r['label']} · die {r['dies'][0]}"
    return out


def _steps_group(key, title, note, steps, sheet):
    return {"key": key, "title": title, "note": note, "rows": [
        {"label": s.get("label") or s.get("name"), "formula": s.get("formula") or "", "value": s.get("value"),
         "unit": s.get("unit") or "", "source": sheet, "is_example": bool(s.get("is_example")), "node": None, "kind": "calculated"}
        | {k: s[k] for k in ("calc", "calc_value") if k in s} for s in steps]}


# ---------- the analysis ----------

# Stage 77n: the design analysis is kept. Before, every opening of the tab read the 3D model again and went over every face
# (about 8 s for a sheet part with many slots, longer while an output pack runs) inside the app, where OpenCascade holds
# Python's lock: the tab stayed on "Reading the 3D model…" and other pages waited too. Now the result is kept (in memory and
# on disk) until the part's own data or the master data changes (stage 77p: a software update keeps it, see
# ANALYSIS_FORMAT), and a result not kept yet is worked out in its own process while the tab shows "Working…".
_KEPT: dict = {}
_KEPT_LOCK = threading.RLock()                # now() looks at the kept result while it holds it
_STAMPS: dict = {}
_BUILDS: dict = {}


# Stage 77p: a kept analysis stays valid over a software update. Raise ANALYSIS_FORMAT only when an update changes
# what the analysis works out or how it is kept, so every part is worked out again once after that update.
ANALYSIS_FORMAT = 2

# Tables of the master data database that no design rule reads: the rate library (money is the tool cost tab, not the
# design; an update adds the new month's rates) and the app's own settings.
# 22 Dec 2026: and the monthly rate update's own records (costing_db.BOOKKEEPING), written at every app start, and the item
# codes (labels like RM-STL-023, given to a material the first time a page lists it; no design rule reads them).
_NOT_DESIGN = {"rates", "settings", "item_codes", "code_prefixes"} | set(costing_db.BOOKKEEPING)


def _content(path) -> str:
    """What a master data file holds (worked out once per file time and size). Stage 77p: the data itself, not the file's
    bytes: an update merges the master data and writes both files again, so their bytes change although no row did."""
    try:
        st = Path(path).stat()
    except OSError:
        return ""
    k = (str(path), st.st_size, st.st_mtime_ns)
    if k not in _STAMPS:
        _STAMPS.clear() if len(_STAMPS) > 32 else None
        try:
            _STAMPS[k] = _rows_hash(Path(path))
        except Exception:  # noqa: BLE001 - an unreadable file: its bytes (never stops the tab)
            _STAMPS[k] = "b" + hashlib.sha1(Path(path).read_bytes()).hexdigest()[:16]
    return _STAMPS[k]


def _rows_hash(path: Path) -> str:
    """Hash of the rows a master data file holds, in a fixed order (row order, file layout and dates of the file left out)."""
    import json
    if path.suffix.lower() == ".sqlite":
        return costing_db.rows_hash(path, _NOT_DESIGN)
    h = hashlib.sha1()
    tables = master_data._read_workbook(path)
    h.update(json.dumps({s: sorted(json.dumps(r, sort_keys=True, default=str) for r in rows)
                         for s, rows in sorted(tables.items())}, sort_keys=True).encode())
    return h.hexdigest()[:16]


def key(part_id: int) -> tuple:
    from . import costing_db
    return (ANALYSIS_FORMAT, part_id, register._design_fingerprint(part_id, files=False, costs=False), _content(master_data.path()),
            _pg_content() if costing_db.is_pg() else _content(costing_db.path()))


def _pg_content() -> str:
    """R6-4b: the costing tables on PostgreSQL, worked out again only when their change counter moved."""
    k = costing_db.stamp()
    if k not in _STAMPS:
        _STAMPS.clear() if len(_STAMPS) > 32 else None
        _STAMPS[k] = costing_db.content_hash(_NOT_DESIGN)
    return _STAMPS[k]


def kept(part_id: int) -> dict | None:
    """The kept design analysis of the part's current data, else None."""
    from . import saved_files
    k = key(part_id)
    with _KEPT_LOCK:
        if k in _KEPT:
            return copy.deepcopy(_KEPT[k])
    got = saved_files.disk_get("design_analysis", k, over_updates=True)
    if isinstance(got, dict):
        with _KEPT_LOCK:
            _KEPT[k] = got
        return copy.deepcopy(got)
    return None


def run(part_id: int) -> dict:
    """The design analysis of the part: kept, else worked out now (and kept)."""
    from . import saved_files
    got = kept(part_id)
    if got is not None:
        return got
    k = key(part_id)
    out = _work_out(part_id)
    with _KEPT_LOCK:
        if len(_KEPT) > 64:
            _KEPT.clear()
        _KEPT[k] = out
    saved_files.disk_put("design_analysis", k, out, over_updates=True)
    return copy.deepcopy(out)


def _child(part_id: int, err_file: str) -> None:
    """Its own process: work the analysis out and keep it on disk; an error is written for the app."""
    try:
        run(part_id)
    except BaseException as exc:  # noqa: BLE001 - the app shows the reason
        Path(err_file).write_text(str(exc) or exc.__class__.__name__, encoding="utf-8")
        raise SystemExit(2) from None


def now(part_id: int, again: bool = False) -> dict:
    """What the Design analysis tab shows now: the analysis when it is kept (or worked out here: DTC_PACK_PROCESS=0 or no
    disk keep), else {"working": ...} while its own process works it out, or {"failed": reason} (again = try again)."""
    import multiprocessing
    import os
    import tempfile
    import time
    if os.environ.get("DTC_PACK_PROCESS", "1").strip() == "0" or os.environ.get("DTC_NO_DISK_KEEP"):
        return run(part_id)
    got = kept(part_id)
    if got is not None:
        return got
    from . import step_runner
    r = step_runner.state(part_id)
    if r.get("running") and r.get("step") == "Design analysis":
        # owner, 2 Jan 2027: "Design analysis doesn't run twice by itself" - the background run works it out now: the page waits for
        # that one instead of starting a second one of its own
        return {"part_id": part_id, "working": True, "seconds": 0}
    with _KEPT_LOCK:
        b = _BUILDS.get(part_id)
        if b and not b["proc"].is_alive():
            b["proc"].join(0)
            try:
                err = Path(b["err"]).read_text(encoding="utf-8").strip()
            except OSError:
                err = ""
            Path(b["err"]).unlink(missing_ok=True)
            if err or b["proc"].exitcode:
                b["failed"] = err or (f"The design analysis' own process ended before it was ready (exit code {b['proc'].exitcode}; "
                                      "most likely the PC ran out of memory).")
            else:
                _BUILDS.pop(part_id, None)
                b = None
        if b and b.get("failed") and not again:
            return {"part_id": part_id, "failed": b["failed"]}
        if b and (b.get("failed") or b.get("key") != key(part_id)):
            _BUILDS.pop(part_id, None)
            b = None
        if b is None:
            got = kept(part_id)                       # ready meanwhile (its process ended between the two looks)
            if got is not None:
                return got
            err = Path(tempfile.gettempdir()) / f"dtc-analysis-{os.getpid()}-{part_id}.txt"
            err.unlink(missing_ok=True)
            proc = multiprocessing.get_context("spawn").Process(target=_child, args=(part_id, str(err)),
                                                                name=f"design-analysis-{part_id}", daemon=True)
            proc.start()
            b = _BUILDS[part_id] = {"proc": proc, "err": str(err), "started": time.time(), "key": key(part_id)}
    return {"part_id": part_id, "working": True, "seconds": round(time.time() - b["started"])}


def _work_out(part_id: int) -> dict:
    d, rev, shape = register._revision_shape(part_id)
    proc = register_setup.processes().get(d["process"]) or {}
    part_type = proc.get("part_type") or ""
    g = rev["geometry"] or {}
    b = g.get("bbox_mm") or {}
    density = register._density(d["material"])[0] if d["material"] else None
    out = {"part_id": part_id, "part_code": d["part_code"], "name": d["name"], "rev": rev["rev"], "process": d["process"],
           "process_name": proc.get("name") or d["process"], "part_type": part_type, "material": d["material"],
           "sections": [], "logic": [], "notes": [], "rules": []}
    if d["is_assembly"]:
        raise register.ToolNotApplicable("An assembly has no tool of its own: see its Joints, Line balancing and Fixtures tabs.")
    out["sections"].append({"key": "part", "title": "Part from the 3D model", "rows": [
        _row("Size L × W × H", f"{_r(b.get('length'))} × {_r(b.get('width'))} × {_r(b.get('height'))}", "mm"),
        _row("Volume", _r(g.get("volume_cm3"), 2), "cm³"),
        _row("Net weight", _r((g.get("volume_cm3") or 0) * density, 1) if density else None, "g",
             f"volume × density {density:g} g/cm³ of {d['material']}" if density else "set the material (with its density)"),
        _row("Surface area", _r((g.get("surface_area_mm2") or 0) / 100, 1), "cm²"),
        _row("Projected area", _r((g.get("projected_area_mm2") or {}).get(g.get("pull_direction"), 0) / 100, 1), "cm²",
             f"seen along {str(g.get('pull_direction', '')).upper()} (stored pull direction)"),
        _row("Wall / sheet thickness", _r(g.get("wall_mm"), 2), "mm"),
        _row("Solids in the file", g.get("solid_count")),
    ]})
    tr = None
    try:
        tr = register.tool_trace(part_id)
    except (register.RegisterError, register.ToolNotApplicable, ValueError) as exc:
        out["notes"].append(f"Tool cost not worked out yet: {exc}")
    if part_type == "sheet_metal":
        _sheet(part_id, shape, out)
    elif part_type in ("plastic", "die_casting", "foundry", "eps", "blow"):
        _mould(part_id, shape, part_type, out)
    elif part_type == "machined":
        _machined(rev, shape, out)
    elif part_type == "forging":
        _forging(rev, proc, shape, out)
    else:
        rf = round_faces(shape, _param("plastic", "analysis_round_min_span_deg"))
        out["sections"].append({"key": "features", "title": "Features", "rows": _round_rows(rf)})
    out["logic"] += trace_logic(tr)
    out["rules"] = [{"parameter": r["parameter"], "value": r["text"] or r["value"], "unit": r.get("unit") or "",
                     "description": r.get("description") or "", "is_example": bool(r.get("is_example"))}
                    for r in _design_rules(part_type)]
    out["is_example"] = any(r["is_example"] for grp in out["logic"] for r in grp["rows"]) or any(r["is_example"] for r in out["rules"])
    return out


def _design_rules(part_type):
    from . import mould_db
    return [r for r in mould_db.tables()["design_rules"] if r["part_type"] == part_type]


def _round_rows(rf) -> list:
    return [
        _row("Holes (round, through or blind)", len(rf["holes"]), "", _groups(rf["holes"])),
        _row("Pins / bosses (round, outside)", len(rf["pins"]), "", _groups(rf["pins"])),
        _row("Corner radii (fillets)", len(rf["radii"]), "",
             f"smallest R{min(rf['radii']):.2g} · largest R{max(rf['radii']):.3g}" if rf["radii"] else "sharp corners"),
    ]


def _sheet(part_id, shape, out):
    from . import crack_check, sheet_layout, station_plan
    d, rev, _shape, blank, res = register._sheet_context(part_id)
    res |= {k: v for k, v in register.sheet_tools_result(part_id).items() if k in ("stage_dies", "clubbing", "design_force_t")}     # die_club
    f = res["features"]
    t = f["t"]
    sf = sheet_shape_features(shape, t)
    fp = sheet_layout.flat_pattern(shape, rev["geometry"], blank, t)
    bends = fp.get("bends") or []
    try:
        fl = station_plan.flanges(fp)
    except Exception:                                    # noqa: BLE001 (a drawn part has no flat-pattern flanges)
        fl = []
    corners = crack_check._corners(shape, f["draw_depth"], t) if f["draw_depth"] else []
    holes = sf["plain"] + [h["pierce_d"] for h in sf["formed"]]
    min_hole = min(holes, default=None)
    hole_lim = res["material_values"]["min_hole_factor"] * t
    bend_r = [x["inner_radius_mm"] for x in bends] or ([f["bend_radius"]] if f["bends"] else [])
    from .tool_design import flatten_ribs
    lip = flatten_ribs(shape, t)[1]
    rows = [
        _row("Sheet thickness t", _r(t, 2), "mm", d["material"]),
        _row("Press direction", sf["press_axis"].upper(), "", "square to the largest flat face"),
        _row("Developed blank", f"{_r(blank['length'])} × {_r(blank['width'])}", "mm", blank.get("method") or ""),
        _row("Holes - total", len(holes), "", f"plain {len(sf['plain'])} · formed {len(sf['formed'])}"),
        _row("Plain holes (pierced)", len(sf["plain"]), "", _groups(sf["plain"], d=2)),
        _row("Formed holes (countersunk / extruded)", len(sf["formed"]), "",
             ", ".join(f"{n} × Ø{a[0]:g} at the face, pierced Ø{a[1]:g}" for a, n in
                       sorted(_count((round(h["top_d"], 2), round(h["pierce_d"], 2)) for h in sf["formed"]).items())) or "none"),
        _row("Smallest hole", _r(min_hole, 2), "mm", f"limit {hole_lim:.2f} mm (min hole factor × t)",
             None if min_hole is None else ("ok" if min_hole >= hole_lim else "bad")),
        _row("Pressed ribs / beads / embosses", f.get("ribs", sf["ribs"]), "",
             (f"highest {f['rib_h']:.1f} mm, outline {f['rib_len']:.0f} mm: formed in the Rib / bead forming operation, "
              "not bent (stage 77b)") if f.get("ribs") else "none"),
        _row("Slots / holes with a turned-up edge", lip["lips"], "",
             f"highest {lip['lip_h']:.1f} mm; pierced smaller, then the edge is formed up: not drawn, not trimmed" if lip["lips"] else "none"),
        _row("Tabs cut out of a wall", sum(1 for x in bends if x.get("region")), "", "bent in the forming die while the sheet is flat"
             if any(x.get("region") for x in bends) else "none"),
        _row("Bends (folds)", len(bends) or f["bends"], "",
             ", ".join(f"{n} × {a:g}°" for a, n in sorted(_count(round(x["angle_deg"]) for x in bends).items())) if bends else ""),
        _row("Bend inside radius", _r(min(bend_r), 2) if bend_r else None, "mm",
             f"limit {res['material_values']['min_bend_r_factor'] * t:.2f} mm (min bend radius factor × t)",
             None if not bend_r else ("ok" if min(bend_r) >= res["material_values"]["min_bend_r_factor"] * t - 1e-6 else "warn")),
        _row("Bend line length", _r(f["bend_len"]), "mm"),
        _row("Flanges at the part edge", len(sf["flanges"]), "",
             (", ".join(f"{x['length_mm']:g} × {x['height_mm']:g}" for x in sf["flanges"]) or "none") +
             (f" · flat pattern: {len(fl)} bend flanges" if len(fl) != len(sf["flanges"]) else "")),
        _row("Flange corners", f"{sf['corners_closed']} closed · {sf['corners_open']} open", "",
             "open corners: forming punch from the part outline (stage 76c)" if sf["corners_open"] else ""),
        _row("Draw depth", _r(f["draw_depth"]), "mm", "drawn part" if f["draw_depth"] else "not drawn"),
        _row("Box-corner radii", len(corners), "", f"smallest R{min(corners):.2g}" if corners else ""),
        _row("Hole area (scrap)", _r(f["hole_area"]), "mm²"),
    ]
    out["sections"].append({"key": "features", "title": "Sheet-metal features", "rows": rows})
    try:
        cc = crack_check.run(fp, res, shape)
        rank = {"red": 3, "amber": 2, "green": 1}
        kinds: dict = {}
        for r in cc["rows"]:
            k = kinds.setdefault(r["label"], {"n": 0, "worst": r, "count": {"red": 0, "amber": 0, "green": 0}})
            k["n"] += 1
            k["count"][r.get("status") or "green"] = k["count"].get(r.get("status") or "green", 0) + 1
            if (rank.get(r.get("status"), 0), r.get("util_pct") or 0) > (rank.get(k["worst"].get("status"), 0), k["worst"].get("util_pct") or 0):
                k["worst"] = r
        out["sections"].append({"key": "crack", "title": "Crack check per feature (worst of each kind)", "rows": [
            _row(f"{lab} · {k['n']} feature{'s' if k['n'] > 1 else ''}", f"{_r(k['worst']['value'], 1)} of {_r(k['worst']['limit'], 1)}",
                 k["worst"].get("unit") or "", f"red {k['count']['red']} · amber {k['count']['amber']} · green {k['count']['green']}. "
                 f"Worst {k['worst']['item']}: {k['worst'].get('message') or ''}",
                 {"red": "bad", "amber": "warn", "green": "ok"}.get(k["worst"].get("status"))) for lab, k in kinds.items()]})
        out["logic"].append({"key": "crack", "title": "Crack rules (strain per feature against the material limit)",
                             "note": cc.get("method") or "", "rows": [
                                 {"label": f"{lab} · worst {k['worst']['item']}", "formula":
                                  f"{k['worst']['formula'].get('value')}  ≤  {k['worst']['formula'].get('limit')}"
                                  if isinstance(k["worst"].get("formula"), dict) else str(k["worst"].get("formula") or ""),
                                  "value": k["worst"]["value"], "unit": k["worst"].get("unit") or "",
                                  "source": "Mould & die database → Crack rules, Sheet formability",
                                  "is_example": bool(cc.get("is_example")), "node": None, "kind": "check"} | _crack_calc(k["worst"])
                                 for lab, k in kinds.items()]})
    except Exception as exc:                             # noqa: BLE001
        out["notes"].append(f"Crack check not possible: {exc}")
    out["sections"].append({"key": "process", "title": "Operations and press", "rows": [
        _row(f"{o['n']}. {o['name']}", _r(o["force_t"], 2), "t", o.get("force_formula") or "") for o in res["operations"]] + [
        _row("Die type", res["mode"], "", f"recommended {res['recommended']} · {res['sequence_source']}"),
        _row("Design force", _r(res["design_force_t"], 2), "t", _design_force_calc(res))]})
    if res["mode"] != "progressive" and res.get("stage_dies"):
        out["sections"].append({"key": "clubbing", "title": "Dies: which operations are made together", "rows": [
            _row(d["name"], _r(d["design_force_t"], 1), "t", f"{d['force_t']:.1f} t × {res['safety_factor']:g} on {d['press'].get('machine_id') or 'no press large enough'}",
                 None if d["press"].get("machine_id") else "bad") for d in res["stage_dies"]] + [
            _row(c["what"], c["result"], "", c["why"]) for c in res.get("clubbing") or []]})
        from . import die_club
        cp = master_data.parameters("sheet_metal")
        out["logic"].append({"key": "clubbing", "title": "Clubbing rule: operations made together in one stage die",
                             "note": "Blanking + piercing share one compound die when the walls round the holes are strong enough. Bends that go the same way share one die "
                                     "when their flanges do not touch. Never together: opposite bends, a bend on another bend's flange, piercing after a draw, a draw with "
                                     "anything else. The force of the club × safety must fit a press, and its hour rate must be below the presses of the separate dies.",
                             "rows": [{"label": k, "formula": desc, "value": cp.get(k, v), "unit": u, "source": "Master data → Parameters (sheet_metal)",
                                       "is_example": True, "node": None, "kind": "input"} for k, (v, u, desc) in die_club.PARAMETERS.items()]})
    out["logic"].append(_steps_group("sheet_rules", "Sheet rules (formability and die type)",
                                     "Worked out in order from the part's features and the material row.", res["steps"],
                                     "Mould & die database → Sheet rules"))
    out["logic"].append({"key": "sheet_checks", "title": "Sheet checks", "note": "A check that fails asks for a design change.",
                         "rows": [{"label": c["check"], "formula": c["condition"], "value": "ok" if c["passed"] else "FAILS",
                                   "unit": "", "source": "Mould & die database → Sheet checks" + ("" if c["passed"] else f" · {c['message']}"),
                                   "is_example": False, "node": None, "kind": "check"} | ({"calc": c["calc"]} if c.get("calc") else {})
                                  for c in res["checks"]]})
    out["logic"].append({"key": "operations", "title": "Operations and their force", "note": res["sequence_source"],
                         "rows": [{"label": f"{o['n']}. {o['name']}", "formula": o.get("force_formula") or "", "value": o["force_t"],
                                   "unit": "t", "source": "Mould & die database → Sheet operations", "is_example": bool(res["is_example"]),
                                   "node": None, "kind": "calculated"} | {k[6:]: o[k] for k in ("force_calc", "force_calc_value") if k in o}
                                  for o in res["operations"]]})
    hp = master_data.parameters("sheet_metal")
    out["logic"].append({"key": "hole_rules", "title": "How holes, ribs and flanges are read from the 3D (Parameters)",
                         "note": "A hole goes through the sheet to the other skin; a formed hole is pierced at its smallest "
                                 "diameter; an opening whose wall leads to a rib top is a pressed rib, never pierced. A slot "
                                 "whose edge is turned up is pierced smaller and then formed: the part is folded, not drawn.",
                         "rows": [{"label": k, "formula": "", "value": hp.get(k), "unit": "",
                                   "source": "Master data → Parameters (sheet_metal)", "is_example": True, "node": None, "kind": "input"}
                                  for k in sorted(hp) if k.startswith(("hole_skin", "hole_wall", "hole_form", "lip_", "rib_max", "draw_", "analysis_"))]})


def _design_force_calc(res: dict) -> str:
    """Design force row: how the number was made (stage 77n), with this part's forces."""
    ops, sf = res["operations"], res["safety_factor"]
    if res["mode"] == "progressive":
        return (f"all stations together: total {' + '.join(formula._num(round(o['force_t'], 2)) for o in ops)} = "
                f"{formula._num(round(res['total_force_t'], 2))} t × safety factor {sf:g} = {_r(res['design_force_t'], 2)} t")
    dies = res.get("stage_dies") or []
    if dies:
        d = max(dies, key=lambda x: x["force_t"])
        return (f"one press per die: largest {d['name']} {formula._num(round(d['force_t'], 2))} t × safety factor {sf:g} = {_r(res['design_force_t'], 2)} t")
    big = max(ops, key=lambda o: o["force_t"], default=None)
    if not big:
        return f"no operation × safety factor {sf:g}"
    return (f"one stage per press: largest stage {big['n']}. {big['name']} {formula._num(round(big['force_t'], 2))} t × safety factor "
            f"{sf:g} = {_r(res['design_force_t'], 2)} t")


def _crack_calc(r: dict) -> dict:
    """Crack row: the limit worked out, then the value (the Value column is the value, rounded as the crack check shows it)."""
    c = r.get("calc") or {}
    v, lim = c.get("value") or {}, c.get("limit") or {}
    if not v.get("calc"):
        return {}
    head = f"limit {lim['calc']} = {formula._num(round(lim['calc_value'], 2))}; value " if lim.get("calc") else ""
    return {"calc": head + v["calc"], "calc_value": round(v["calc_value"], 2)}


def _mould(part_id, shape, part_type, out):
    rf = round_faces(shape, _param("plastic", "analysis_round_min_span_deg"))
    rows = []
    try:
        c = register.mould_concept(part_id)
        rows += [_row("Opening direction", str(c["opening_axis"]).upper(), "",
                      "axis with the least undercut area: " + ", ".join(f"{r['axis'].upper()} {r['undercut_area_mm2'] / 100:.1f} cm²"
                                                                       for r in c["ranking"])),
                 _row("Undercut regions", len(c["regions"]), "", f"{c['undercut_area_cm2']:.1f} cm²",
                      "warn" if c["regions"] else "ok"),
                 _row("Slides needed", c["slides"]), _row("Lifters needed", c["lifters"])]
        out["logic"].append({"key": "concept", "title": "Concept rules: gate, runner, cooling, ejection",
                             "note": "First Concept rules row that applies to the part's facts.", "rows": [
                                 {"label": p["topic"], "formula": p["rule"], "value": p["proposal"], "unit": "",
                                  "source": "Mould & die database → Concept rules", "is_example": bool(p["is_example"]), "node": None,
                                  "kind": "input"} for p in c["proposals"]]})
    except (register.RegisterError, register.ToolNotApplicable, ValueError) as exc:
        out["notes"].append(f"Undercut / concept analysis not possible: {exc}")
    try:
        s = register.simulation_result(part_id)
        mp = s.get("maps") or {}
        rows += [_row("Low-draft wall area", _r(mp.get("draft_low_cm2"), 1), "cm²", "below the minimum draft (Simulation rules)",
                      "warn" if mp.get("draft_low_cm2") else "ok"),
                 _row("Thin wall area", _r(mp.get("thin_cm2"), 1), "cm²", "fill risk", "warn" if mp.get("thin_cm2") else "ok"),
                 _row("Thick section area", _r(mp.get("sink_risk_cm2"), 1), "cm²", "sink / porosity risk: core out",
                      "warn" if mp.get("sink_risk_cm2") else "ok")]
        out["logic"].append(_steps_group("simulation", "Simulation rules: fill, cooling, cycle, clamp force",
                                         "Worked out in order; the tool cost uses the same cycle and force.", s.get("steps") or [],
                                         "Mould & die database → Simulation rules"))
        if s.get("corrections"):
            out["notes"] += [f"Correction: {x}" for x in s["corrections"]]
    except (register.RegisterError, register.ToolNotApplicable, ValueError) as exc:
        out["notes"].append(f"Draft / wall analysis not possible: {exc}")
    rows += _round_rows(rf)
    out["sections"].append({"key": "features", "title": "Moulding features", "rows": rows})


def _machined(rev, shape, out):
    from . import machining
    f = machining.features_of(rev)
    holes = f.get("holes") or []
    out["sections"].append({"key": "features", "title": "Machining features", "rows": [
        _row("Route", "turned" if f.get("turn_axis") else "milled", "", f"turned share of the surface {f.get('round_share', 0) * 100:.0f} %"),
        _row("Turned Ø × length", f"{f['turn_dia_mm']:.1f} × {f['turn_length_mm']:.1f}" if f.get("turn_axis") else None, "mm"),
        _row("Stock sizes", " × ".join(f"{x:.1f}" for x in f.get("sizes_mm") or []), "mm"),
        _row("Drilled holes", len(holes), "", _groups([h["dia_mm"] for h in holes], d=2)),
    ] + _round_rows(round_faces(shape, _param("plastic", "analysis_round_min_span_deg")))[1:]})


def _forging(rev, proc, shape, out):
    from . import forging
    f = forging.features_of(rev, proc)
    rows = [_row(k.replace("_", " "), _r(v, 2) if isinstance(v, (int, float)) else v) for k, v in f.items()
            if isinstance(v, (int, float, str)) and not k.startswith("_")]
    out["sections"].append({"key": "features", "title": "Forging features", "rows": rows + _round_rows(
        round_faces(shape, _param("plastic", "analysis_round_min_span_deg")))})


# ---------- PDF ----------

def pdf(part_id: int) -> tuple[bytes, str]:
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    from . import drawing_style
    from .drawings import _doc, _styles
    a = run(part_id)
    theme, _ss, st = _styles()
    P = lambda t: Paragraph(_esc(t), st["c"])  # noqa: E731

    def table(head, rows, widths):
        t = Table([[P(h) for h in head]] + [[P(x) for x in r] for r in rows], colWidths=[w * mm for w in widths], repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, theme["grey"]), ("BACKGROUND", (0, 0), (-1, 0), theme["alt"]),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t
    story = [drawing_style.pdf_header(st, "DESIGN ANALYSIS", f"{a['part_code']} · rev {a['rev']}"),
             Paragraph(_esc(f"{a['name']} · {a['process_name']} · {a['material'] or 'material not set'}"), st["n"])]
    for s in a["sections"]:
        story += [Spacer(1, 3 * mm), Paragraph(f"<b>{_esc(s['title'])}</b>", st["c"]),
                  table(["Feature", "Value", "Unit", "Note", "Check"],
                        [[r["name"], _fmt(r["value"]), r["unit"], r["note"], {"ok": "ok", "warn": "watch", "bad": "NOT OK"}.get(r["status"], "")]
                         for r in s["rows"]], [70, 40, 16, 130, 18])]
    if a["notes"]:
        story += [Spacer(1, 3 * mm), Paragraph("<b>Notes</b>", st["c"])] + [Paragraph(_esc(n), st["n"]) for n in a["notes"]]
    story += [Spacer(1, 5 * mm), Paragraph("<b>How the tool will be designed: rules, formulas and values for this part</b>", st["c"])]
    for grp in a["logic"]:
        story += [Spacer(1, 2 * mm), Paragraph(f"<b>{_esc(grp['title'])}</b> · {_esc(grp.get('note') or '')}", st["c"]),
                  table(["Step", "Formula / rule", "Calculation", "Value", "Unit", "Source"],
                        [[r["label"], r["formula"], calc_text(r, _fmt), _fmt(r["value"]), r["unit"],
                          (r["source"] or "") + (" · EXAMPLE" if r["is_example"] else "")]
                         for r in grp["rows"]], [46, 66, 70, 24, 14, 54])]
    if a["rules"]:
        story += [Spacer(1, 4 * mm), Paragraph(f"<b>Design rules of the 3D tool design ({len(a['rules'])})</b>", st["c"]),
                  table(["Parameter", "Value", "Unit", "Meaning"],
                        [[r["parameter"], _fmt(r["value"]) + (" · EXAMPLE" if r["is_example"] else ""), r["unit"], r["description"]]
                         for r in a["rules"]], [60, 40, 16, 158])]
    buf = io.BytesIO()
    _doc(buf, f"Design analysis {a['part_code']}").build(story)
    return buf.getvalue(), f"{a['part_code']}_rev{a['rev']}_design_analysis.pdf"


def calc_text(r: dict, fmt) -> str:
    """The Calculation cell: the formula with the numbers, ending on the Value column's own number (stage 77n)."""
    c = r.get("calc") or ""
    if not c:
        return ""
    v = r.get("value")
    return f"{c} = {fmt(v)}" if isinstance(v, (int, float)) and not isinstance(v, bool) else c


def _fmt(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:,.3f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.1f}"
    return str(v)


def _esc(s) -> str:
    return str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def wait_own(part_id: int, limit_s: float = 1200.0) -> bool:
    """The page's own process works out the analysis of the present data: wait for it (True = it is kept now), so the background run
    does not work out the same analysis a second time (owner, 2 Jan 2027)."""
    import time
    t0 = time.time()
    while time.time() - t0 < limit_s:
        with _KEPT_LOCK:
            b = _BUILDS.get(part_id)
            alive = bool(b) and b["proc"].is_alive() and b.get("key") == key(part_id)
        if not alive:
            return kept(part_id) is not None
        time.sleep(2)
    return kept(part_id) is not None
