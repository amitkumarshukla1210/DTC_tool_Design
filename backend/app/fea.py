"""Structural check of the load-carrying tool parts with real FEA (roadmap stage 45): Gmsh meshes the part, CalculiX solves it.

    parts     moulds: cavity insert, core insert and B plate; sheet-metal dies: die plate and bottom shoe (the tool parts whose name
              starts with one of the names in fea_parts of Mould & die database → Design rules, per part type)
    load      the clamp / press force of the tool cost (try-out machine force) ÷ cavities, as a pressure on the outside faces of the
              moulding / forming faces seen from that side inside the part's outline (the workpiece size in the tool design), its
              clamp-direction part (side pressures on opposite walls cancel); total force = that force
    support   inserts and the die plate sit in their pocket on their flat back face (found from the geometry), held there; the B plate and the bottom shoe rest
              on two strips along their long edges, as wide as the spacer blocks (moulds) or fea_support_strip_mm (dies)
    result    largest deflection (mm) and largest von Mises stress (MPa) against fea_max_deflection_mm and fea_allow_stress_mpa;
              steel stiffness fea_e_mpa and fea_poisson; element size fea_mesh_mm (all Design rules, EXAMPLE)
    programs  Gmsh (Python package `gmsh`) and CalculiX (`ccx`: on the PATH, in DTC_CCX, or ccx*.exe in <data folder>/tools/calculix
              or <app>/tools/calculix). Without them the check says it is not available and how to install them; nothing is
              estimated instead.
Every run is stored (tool_fea_runs, append only) with its picture; the toolmaker review reads the latest run of the revision.

Stage 77n (speed, every die checked): one part that cannot be checked no longer stops the others (it is stored with its reason);
a solve that takes longer than SOLVE_SECONDS is solved again on a coarser mesh (it goes on when no coarser mesh is possible); through openings closer to each other than half
of fea_mesh_mm are taken as one opening in the check (the thin webs between them made meshes of 150,000+ elements; the plate is
then a little weaker in the check than in the tool: on the safe side); a part that is the same as one already solved in the
same check (same shape, outline and support: e.g. the bottom shoe of every die of a multi-stage tool) is not solved again, its
result is scaled to its own force (a linear elastic check: deflection and stress grow in proportion to the force).
"""

from __future__ import annotations

from . import timing  # noqa: E402 - speed work: seconds per step (no result changes)

import datetime
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from sqlalchemy import select

from . import auth, mould_db
from . import projects_db as db

EXAMPLE = "EXAMPLE - replace with your toolroom's limits and steel data"
PART_TYPES = ("plastic", "die_casting", "foundry", "eps", "blow", "sheet_metal", "forging")
NUM = (("fea_e_mpa", 210000.0, "MPa", "FEA: Young's modulus of the tool steel"),
       ("fea_poisson", 0.3, "-", "FEA: Poisson's ratio of the tool steel"),
       ("fea_mesh_mm", 10.0, "mm", "FEA: largest element size of the mesh"),
       ("fea_max_deflection_mm", 0.05, "mm", "FEA: largest allowed deflection of a load-carrying tool part"),
       ("fea_allow_stress_mpa", 300.0, "MPa", "FEA: largest allowed von Mises stress (yield ÷ safety factor)"),
       ("fea_support_strip_mm", 60.0, "mm", "FEA: width of the support strips under a plate that spans (when no spacer block gives it)"),
       ("fea_max_elements", 250000.0, "elements", "FEA: largest mesh the solver may get (memory of the PC: about 1 GB per 130,000 "
        "second-order elements with the iterative solver); a bigger mesh stops with a message instead of filling the memory"),
       ("fea_mesh_per_circle", 12.0, "elements", "FEA: elements around a full circle of a curved face (holes, core pins): a slender "
        "core pin gets several elements across instead of one, which made it bend sideways (0 = element size fea_mesh_mm only)"),
       ("fea_melt_load_factor", 1.2, "-", "FEA (moulds): safety factor on the melt load inside the part outline - the clamp force the "
        "flow simulation needs (Simulation 2, else the tool cost clamp) x this factor; the rest of the machine force is spread over "
        "the whole parting face of the B plate (stage 78c, owner's decision 'Real split')"))
# stage 78c: not needed by every check (fins, press tools): missing = no split, the whole force on the part outline as before
OPTIONAL = ("fea_melt_load_factor",)
PARTS = {"sheet_metal": "Die plate, Bottom shoe", "forging": "Finisher top die, Finisher bottom die"}
DEFAULT_PARTS = "Cavity insert, Core insert, B plate (core side)"
SPANNING = ("b plate", "bottom shoe")
INSTALL = ("Install the free programs: Gmsh (in the app's Python: pip install gmsh; Windows kit: DTC_Install_FEA.bat) and CalculiX "
           "(ccx, from the official CalculiX site; on Windows put ccx.exe in DTC_Data\\tools\\calculix, or set DTC_CCX to its path).")


class FeaError(ValueError):
    pass


class SolverStopped(FeaError):
    """CalculiX ended without a result and without an *ERROR line of its own (stage 77l): it was stopped from outside, most often
    because the PC ran out of memory while solving (its last line is then a normal progress line such as "alpha=0.000000")."""
    why = "most likely not enough memory"

    def __init__(self, msg: str, elements: int):
        super().__init__(msg)
        self.elements = elements


class TooSlow(SolverStopped):
    """Stage 77n: Gmsh or CalculiX took longer than the time allowed for one attempt: solved again on a coarser mesh (elements = 0:
    the mesher was too slow, the element size is made larger)."""
    why = "too slow"


# Stage 77n: time allowed for one Gmsh mesh / one CalculiX solve. Slower: meshed coarser and solved again (at most twice), so one
# part takes at most about three times this, and a full check of a multi-stage tool finishes instead of stopping after 10 minutes.
MESH_SECONDS = 300
SOLVE_SECONDS = 300
# 25 Dec 2026: a part whose mesh cannot be made with half the elements (hundreds of holes in a thick shoe) goes on up to this long
# instead: stopping it left the part without any result.
SOLVE_LONGEST = 1800


# Windows exit codes of a program that crashed, in words (stage 77l)
_EXIT_WORDS = {3221225477: "access violation", 3221225495: "not enough memory", 3221225725: "stack overflow",
               3221226505: "stopped by Windows", 3221225786: "stopped (Ctrl+C / closed)", -9: "stopped (killed)", 137: "stopped (killed)",
               -11: "crashed (segmentation fault)", 139: "crashed (segmentation fault)"}


# ---------- master data ----------

# Stage 78c R3 (owner's decision "Limit per steel grade", 17 Dec 2026): the allowed von Mises stress of each steel in
# Tool materials (column allow_stress_mpa), about yield / 3 in the delivered (hardened / pre-hardened) state - the same safety
# as the old single rule fea_allow_stress_mpa 300 MPa for P20. EXAMPLE values: replace with your steel supplier's data.
# Blank (0) = not set: the part is checked against Design rules fea_allow_stress_mpa as before.
STEEL_ALLOW = {
    "P20 (1.2311)": 300, "1.2311 + S (P20 free-machining)": 300, "PX-5 (Daido pre-hardened)": 300, "2738 (1.2738)": 320,
    "718H (P20+Ni)": 320, "NAK80": 330, "1.2316 ESR (stainless)": 280, "1.2085 (stainless pre-hardened)": 270,
    "SS 420 (1.2083) plates": 270, "S136 / 1.2083 ESR": 500, "1.2767 (45NiCrMo16)": 530, "440C (1.4125) stainless wear parts": 600,
    "SS 304 (non-magnetic parts)": 70, "H13 (1.2344)": 450, "1.2343 ESR": 450, "H11 (1.2343)": 450, "1.2344 ESR (H13 premium)": 470,
    "1.2714 (55NiCrMoV7) die block": 370, "D2 (1.2379)": 650, "1.2379 ESR (D2 premium)": 650, "SKD11 (JIS)": 650,
    "D3 (1.2080)": 650, "O1 (1.2510)": 600, "A2 (1.2363)": 620, "DC53 (Daido)": 680, "M2 (1.3343) HSS": 800,
    "SKH51 (JIS, = M2 HSS)": 800, "ASP 23 (powder HSS)": 800, "Vanadis 4E (powder)": 750, "HAP40 (Hitachi powder HSS)": 850,
    "SK3 (JIS carbon tool steel)": 580, "EN31 (100Cr6) punches / guides": 650, "C45 / S50C": 120, "EN8 (080M40)": 130,
    "Mould base steel (4140 / 1.7225)": 220, "EN24 (34CrNiMo6) plates": 220, "EN19 (42CrMo4) plates": 220,
    "EN36 (case hardening) guides / pins": 200, "EN353 (case hardening) pins": 200, "Aluminium 7075-T6": 170,
    "Aluminium 6061-T6": 90, "BeCu": 330, "Beryllium copper C17200": 330, "Beryllium copper C17510": 200,
    "Ampcoloy 940 (CuNiSiCr)": 220}


def seed_steels() -> int:
    """Fill allow_stress_mpa of the delivered Tool materials rows where it is blank (a value you set is never changed)."""
    d = mould_db.tables()
    n = 0
    for r in d["tool_materials"]:
        if not r.get("allow_stress_mpa") and r["code"] in STEEL_ALLOW:
            r["allow_stress_mpa"] = STEEL_ALLOW[r["code"]]
            n += 1
    if n:
        mould_db.write(d)
    return n


def steel_limit(material: str, R: dict) -> tuple[float, str]:
    """(allowed stress MPa, where from) for a tool part of this steel: its Tool materials allow_stress_mpa, else the
    Design rules fea_allow_stress_mpa."""
    row = next((r for r in mould_db.tables()["tool_materials"] if r["code"] == (material or "")), None)
    v = float((row or {}).get("allow_stress_mpa") or 0)
    if v > 0:
        return v, f"steel {material} (Tool materials allow_stress_mpa)"
    return float(R["fea_allow_stress_mpa"]), ("Design rules fea_allow_stress_mpa" + (f" (no allowed stress for {material})"
                                                                                     if material else ""))

def seed() -> int:
    """Add the FEA Design rules rows that are missing (existing rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    new = []
    for pt in PART_TYPES:
        for name, value, unit, desc in NUM:
            if (pt, name) not in have:
                new.append({"part_type": pt, "parameter": name, "value": value, "text": "", "unit": unit, "description": desc, "is_example": True})
        if (pt, "fea_parts") not in have:
            new.append({"part_type": pt, "parameter": "fea_parts", "value": None, "text": PARTS.get(pt, DEFAULT_PARTS), "unit": "",
                        "description": "FEA: tool parts checked (names as in the tool design, comma separated)", "is_example": True})
    if new:
        d["design_rules"] += new
        mould_db.write(d)
    return len(new)


def rules(part_type: str) -> dict:
    r = mould_db.design_rules(part_type)
    has = lambda k: k in r and r[k].get("value") not in (None, "")
    missing = [k for k, *_ in NUM if k not in OPTIONAL and not has(k)] + ([] if "fea_parts" in r else ["fea_parts"])
    if missing:
        raise FeaError(f"Mould & die database → Design rules has no {', '.join(missing)} for '{part_type}'.")
    out = {k: float(r[k]["value"]) if has(k) else None for k, *_ in NUM}
    out["parts"] = [x.strip().lower() for x in str(r["fea_parts"].get("text") or "").split(",") if x.strip()]
    out["is_example"] = any(bool(r[k].get("is_example")) for k in [*(n for n, *_ in NUM), "fea_parts"] if k in r)
    return out


# ---------- programs ----------

_RUNS: dict = {}


def _quiet_windows_errors() -> None:
    """Windows: a solver that misses a .dll must fail quietly, not open a "System Error" box on the server (the started program
    inherits this error mode)."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)   # FAILCRITICALERRORS | NOGPFAULTERRORBOX | NOOPENFILEERRORBOX
        except Exception:
            pass


def _runs(path: str) -> bool:
    """True when the solver starts and answers `ccx -v` (a Windows build may miss a .dll, e.g. mkl_rt.2.dll of the dynamic build).
    Kept per file and its time stamp, so a replaced file is tried again."""
    try:
        st = Path(path).stat()
    except OSError:
        return False
    k = (path, st.st_size, st.st_mtime_ns)
    if k not in _RUNS:
        _quiet_windows_errors()
        try:
            r = subprocess.run([path, "-v"], capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _RUNS[k] = "version" in (r.stdout + r.stderr).lower()
        except (OSError, subprocess.SubprocessError):
            _RUNS[k] = False
    return _RUNS[k]


def candidates() -> list[str]:
    """Every CalculiX solver found, best first: DTC_CCX, then the PATH, then <data folder>/tools/calculix and <app>/tools/calculix
    (any ccx*.exe / ccx in any sub-folder; a static build before the others, as it needs no extra .dll files)."""
    out = []
    env = os.environ.get("DTC_CCX", "").strip()
    if env and Path(env).exists():
        out.append(env)
    for name in ("ccx", "ccx.exe", "ccx_static", "ccx_2.21", "ccx_2.22"):
        p = shutil.which(name)
        if p:
            out.append(p)
    roots = [Path(os.environ[k]) / "tools" / "calculix" for k in ("DTC_DATA_FOLDER",) if os.environ.get(k)]
    roots.append(Path(__file__).resolve().parents[2] / "tools" / "calculix")
    for root in roots:
        if root.exists():
            hits = [h for h in list(root.rglob("ccx*.exe")) + list(root.rglob("ccx")) if h.is_file()]
            hits.sort(key=lambda h: (0 if "static" in h.name.lower() else 1, str(h)))
            out += [str(h) for h in hits]
    seen = set()
    return [p for p in out if not (p in seen or seen.add(p))]


def ccx_path() -> str | None:
    """The first solver found that runs."""
    return next((p for p in candidates() if _runs(p)), None)


def available() -> dict:
    try:
        import gmsh  # noqa: F401
        g = True
    except Exception:          # not installed, or its graphics libraries are missing
        g = False
    c = ccx_path()
    ok = g and bool(c)
    broken = [p for p in candidates() if p != c and not _runs(p)] if not c else []
    return {"available": ok, "gmsh": g, "ccx": c, "message": "" if ok else
            "Real FEA is not available on this computer: " + ", ".join(x for x, have in (("Gmsh", g), ("CalculiX", bool(c))) if not have)
            + " missing. " + ("Found but does not start (a .dll is missing; use the static build ccx_static.exe): " + "; ".join(broken) + ". " if broken else "")
            + INSTALL}


# ---------- one part ----------

_MESHER = r"""
import json, sys
import gmsh
step, size, algo, out, most, curv = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), sys.argv[4], int(float(sys.argv[5])), float(sys.argv[6])
spread = int(sys.argv[7]) if len(sys.argv) > 7 else 1
gmsh.initialize(["-noenv"])
gmsh.option.setNumber("General.Terminal", 0)
gmsh.model.add("part")
gmsh.model.occ.importShapes(step)
gmsh.model.occ.synchronize()
gmsh.option.setNumber("Mesh.MeshSizeMax", size)
gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", spread)  # 0: the fine size of small holes stays at the holes
gmsh.option.setNumber("Mesh.Algorithm", algo)
gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", curv)  # elements per full circle: a slender core pin (Ø3) gets several elements
gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)       # mid-side nodes on straight edges: no inverted elements on curved faces
gmsh.model.mesh.generate(3)
count = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
if count > most:                                         # too big for the PC: stop before the second-order step and the solver
    print(f"TOO_MANY {count}")
    gmsh.finalize()
    sys.exit(3)
gmsh.model.mesh.setOrder(2)
tags, coords, _ = gmsh.model.mesh.getNodes()
etypes, etags, enodes = gmsh.model.mesh.getElements(3)
elems = []
for et, tg, nd in zip(etypes, etags, enodes):
    if et == 11:                                         # 10-node tetrahedron
        elems += [[int(e)] + [int(x) for x in nd[10 * i:10 * i + 10]] for i, e in enumerate(tg)]
json.dump({"tags": [int(t) for t in tags], "coords": [float(c) for c in coords], "elems": elems}, open(out, "w"))
gmsh.finalize()
"""
# Attempts, each in a fresh Gmsh process (a failed mesh leaves Gmsh unusable): element size factor and surface method
# (6 Frontal-Delaunay, 1 MeshAdapt). Small features (cooling holes next to faces) need a finer mesh.
ATTEMPTS = ((1.0, 6), (1.0, 1), (0.5, 6), (0.5, 1), (0.25, 6))


def _mesh(shape, size: float, start: int = 0, used: list | None = None, most: float = 250000, curv: float = 12, coarsen: int = 0,
          spread: int = 1):
    """Second-order tetrahedra of a CadQuery shape: (nodes {id: (x, y, z)}, elements [(id, [10 node ids])], element size used).
    Gmsh runs in its own Python process: it needs the main thread (signals) and keeps one global model.
    start: the first of ATTEMPTS to try; used (a list) gets the number of the attempt that meshed. most: the largest number of
    elements (Design rules → fea_max_elements); a bigger mesh stops the check (a finer attempt would only be bigger). curv: elements
    around a full circle of a curved face (Design rules → fea_mesh_per_circle). spread 1: Gmsh carries the element size of the
    edges across each face (as before); 0: the fine size of small holes stays near the holes (used when a mesh is too big)."""
    import json
    import sys
    import cadquery as cq
    last = "no message"
    with tempfile.TemporaryDirectory() as tmp:
        step, out = Path(tmp) / "part.step", Path(tmp) / "mesh.json"
        with _OCC_LOCK:                      # stage 77o: parts are checked side by side; OpenCascade writes one at a time
            cq.exporters.export(cq.Workplane("XY").add(shape), str(step), exportType="STEP")
        for k, (factor, algo) in enumerate(ATTEMPTS):
            if k < start:
                continue
            out.unlink(missing_ok=True)
            try:
                r = subprocess.run([sys.executable, "-c", _MESHER, str(step), str(size * factor), str(algo), str(out), str(most), str(curv),
                                    str(spread)],
                                   capture_output=True, text=True, timeout=MESH_SECONDS)
            except subprocess.TimeoutExpired:
                raise TooSlow(f"Gmsh took more than {MESH_SECONDS // 60} minutes to mesh the part at {size * factor:g} mm.", 0) from None
            if r.returncode == 3 and "TOO_MANY" in (r.stdout or ""):
                n = int(r.stdout.split("TOO_MANY")[1].split()[0])
                # stage 74: a large die is meshed coarser by itself (elements grow with 1 / size³) instead of failing;
                # the size used is in the result and the report. Only when even that is too big does the check stop.
                # small round features keep their fine elements, so the curvature setting is halved on each try too
                # stage 78c (real 1000 t mould, B plate 1000 x 1000 x 230 with 7 mm ejector pin holes): Gmsh carried the
                # fine size of the small holes across the whole 1 m face - 6 million elements even at 43 mm, 213,000 at
                # 3,794 mm. First the same size with the fine size kept at the holes (52,740 elements at 43 mm), then coarser.
                if spread:
                    return _mesh(shape, size, k, used, most, curv, coarsen, 0)
                if coarsen < 5:
                    coarser = size * factor * max(1.3, (n / most) ** (1 / 2) * 1.2)
                    return _mesh(shape, coarser / ATTEMPTS[0][0], 0, used, most, max(4.0, curv / 2) if curv else 0, coarsen + 1, 0)
                raise FeaError(f"The mesh at {size * factor:g} mm would have {n:,} elements, more than fea_max_elements ({most:,.0f}, "
                               "Mould & die database → Design rules): the solver would need more memory than allowed. Make fea_mesh_mm "
                               "larger, or raise fea_max_elements if this PC has the memory (about 1 GB per 130,000 elements).")
            if r.returncode == 0 and out.exists():
                m = json.loads(out.read_text())
                if m["elems"]:
                    if used is not None:
                        used.append(k)
                    c = m["coords"]
                    nodes = {t: (c[3 * i], c[3 * i + 1], c[3 * i + 2]) for i, t in enumerate(m["tags"])}
                    return nodes, [(e[0], e[1:]) for e in m["elems"]], size * factor
            last = ((r.stderr or r.stdout).strip().splitlines() or ["no volume mesh"])[-1][:300]
    raise FeaError(f"Gmsh could not mesh the part (also with a finer mesh): {last}")


# Gmsh 10-node tetra order -> CalculiX C3D10 order (Gmsh swaps the last two edge nodes)
_ORDER = (0, 1, 2, 3, 4, 5, 6, 7, 9, 8)


def _inp(nodes, elems, fixed_z, pins, loads, E, nu, held: bool = False) -> str:
    """held = the support nodes are held in x, y and z (an insert in its pocket); else only z, plus two pins against sliding."""
    out = ["*NODE"] + [f"{i},{x:.6f},{y:.6f},{z:.6f}" for i, (x, y, z) in nodes.items()]
    out += ["*ELEMENT, TYPE=C3D10, ELSET=EALL"] + [f"{e}," + ",".join(str(n[k]) for k in _ORDER) for e, n in elems]
    out += ["*NSET, NSET=NALL"] + [",".join(str(i) for i in list(nodes)[k:k + 12]) for k in range(0, len(nodes), 12)]
    out += ["*MATERIAL, NAME=STEEL", "*ELASTIC", f"{E:g},{nu:g}", "*SOLID SECTION, ELSET=EALL, MATERIAL=STEEL", "*BOUNDARY"]
    out += [f"{i},1,3,0" if held else f"{i},3,3,0" for i in fixed_z]
    if not held:
        out += [f"{pins[0]},1,2,0", f"{pins[1]},2,2,0"]
    # iterative solver: the same result as the direct one (B plate 250 x 230 x 60, 132,000 elements: 0.15239 vs 0.15243 mm,
    # 348.6 MPa both) in about 1 GB instead of 6 GB and a quarter of the time
    out += ["*STEP", "*STATIC, SOLVER=ITERATIVE CHOLESKY", "*CLOAD"] + [f"{i},3,{f:.6f}" for i, f in sorted(loads.items())]
    out += ["*NODE PRINT, NSET=NALL", "U", "*EL PRINT, ELSET=EALL", "S", "*END STEP"]
    return "\n".join(out) + "\n"


def _vm(sx, sy, sz, txy, txz, tyz) -> float:
    return math.sqrt(0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) + 3 * (txy ** 2 + txz ** 2 + tyz ** 2))


def _parse_dat(text: str) -> tuple[dict, float]:
    """(displacement {node: (ux, uy, uz)}, largest element-average von Mises stress) from the CalculiX .dat file.
    The stress of an element is the average of its integration points: a sharp inside corner gives a single-point peak
    that is a property of the mesh, not of the steel."""
    disp, acc, mode = {}, {}, None
    for line in text.splitlines():
        low = line.strip().lower()
        if low.startswith("displacements"):
            mode = "u"
            continue
        if low.startswith("stresses"):
            mode = "s"
            continue
        parts = line.split()
        if not parts:
            continue
        try:
            nums = [float(x) for x in parts]
        except ValueError:
            continue
        if mode == "u" and len(nums) == 4:
            disp[int(nums[0])] = tuple(nums[1:])
        elif mode == "s" and len(nums) == 8:
            a = acc.setdefault(int(nums[0]), [0.0] * 7)
            for k in range(6):
                a[k] += nums[2 + k]
            a[6] += 1
    vm = max((_vm(*(a[k] / a[6] for k in range(6))) for a in acc.values() if a[6]), default=0.0)
    return disp, vm


# mid-side node of each edge of a 10-node tetrahedron, in Gmsh's order (positions 4-9)
_MID = {frozenset((0, 1)): 4, frozenset((1, 2)): 5, frozenset((0, 2)): 6, frozenset((0, 3)): 7, frozenset((2, 3)): 8, frozenset((1, 3)): 9}
# faces of a tetrahedron (corner positions 0-3) as CalculiX numbers them: P1 = 1-2-3, P2 = 1-4-2, P3 = 2-4-3, P4 = 3-4-1
_FACES = ((1, (0, 1, 2), 3), (2, (0, 3, 1), 2), (3, (1, 3, 2), 0), (4, (2, 3, 0), 1))


def _visible(faces, nodes, toward: float, cell: float) -> list:
    """The faces seen from the moulding / forming side: a face is hidden when another face nearer to that side covers its centre
    (seen along z). The melt or the sheet touches the visible faces; hidden ones (the lower half of a cooling bore, a floor under an
    overhang) carry no cavity pressure."""
    grid = {}
    for k, f in enumerate(faces):
        xs, ys = [c[0] for c in f[5]], [c[1] for c in f[5]]
        for gx in range(int(min(xs) // cell), int(max(xs) // cell) + 1):
            for gy in range(int(min(ys) // cell), int(max(ys) // cell) + 1):
                grid.setdefault((gx, gy), []).append(k)

    def covers(f, x, y):
        (ax, ay, _), (bx, by, _), (cx, cy, _) = f[5]
        d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(d) < 1e-12:
            return False
        l1 = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / d
        l2 = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / d
        return l1 >= -1e-9 and l2 >= -1e-9 and 1 - l1 - l2 >= -1e-9

    out = []
    for k, f in enumerate(faces):
        x, y, z = f[4]
        h = -z * toward
        hidden = any(j != k and -faces[j][4][2] * toward > h + 1e-3 and covers(faces[j], x, y)
                     for j in grid.get((int(x // cell), int(y // cell)), ()))
        if not hidden:
            out.append(f)
    return out


def _boundary_faces(nodes, elems):
    """[(element, face no, area, outward normal, centroid)] of the faces on the outside of the mesh."""
    seen = {}
    for e, n in elems:
        for face, idx, opp in _FACES:
            key = tuple(sorted(n[k] for k in idx))
            mids = [n[_MID[frozenset((idx[0], idx[1]))]], n[_MID[frozenset((idx[1], idx[2]))]], n[_MID[frozenset((idx[2], idx[0]))]]]
            seen.setdefault(key, []).append((e, face, [n[k] for k in idx], n[opp], mids))
    out = []
    for hits in seen.values():
        if len(hits) != 1:
            continue
        e, face, corners, opp, mids = hits[0]
        a, b, c = (nodes[k] for k in corners)
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        nx, ny, nz = u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln == 0:
            continue
        cen = tuple((a[k] + b[k] + c[k]) / 3 for k in range(3))
        o = nodes[opp]
        if (o[0] - cen[0]) * nx + (o[1] - cen[1]) * ny + (o[2] - cen[2]) * nz > 0:     # make the normal point outwards
            nx, ny, nz = -nx, -ny, -nz
        out.append((e, face, ln / 2, (nx / ln, ny / ln, nz / ln), cen, (a, b, c), mids))
    return out


def _picture(nodes, disp, top, title) -> bytes:
    with _PLOT_LOCK:                         # pyplot is not safe in two threads at once (stage 77o)
        return _picture_now(nodes, disp, top, title)


def _picture_now(nodes, disp, top, title) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    xs = [nodes[i][0] for i in top]
    ys = [nodes[i][1] for i in top]
    uz = [math.sqrt(sum(v * v for v in disp.get(i, (0, 0, 0)))) * 1000 for i in top]           # total movement, as in the table
    fig, ax = plt.subplots(figsize=(6.4, 4.2), dpi=110)
    sc = ax.tricontourf(xs, ys, uz, levels=14, cmap="viridis") if len(set(uz)) > 1 else ax.scatter(xs, ys, c=uz, s=6)
    fig.colorbar(sc, ax=ax, label="Deflection of the loaded (moulding / forming) face (µm)")
    ax.set_aspect("equal")
    ax.set_xlabel("x (mm)")
    ax.set_ylabel("y (mm)")
    ax.set_title(title, fontsize=10)
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def check_part(shape, size, force_n: float, patch: tuple, strip: float | None, R: dict, title: str = "", face_n: float = 0.0) -> dict:
    """FEA of one part (see _check_part). A mesh CalculiX refuses (a distorted element: "nonpositive jacobian", e.g. next to a
    cooling hole close to a face) is made again with the next Gmsh attempt (other method / finer), so no result is estimated."""
    start, last = 0, None
    stops = []
    most, whole = R.get("_start_elements"), R
    if most:
        R = dict(R, fea_max_elements=min(float(most), R["fea_max_elements"]))
    while start < len(ATTEMPTS):
        used = []
        try:
            out = _check_part(shape, size, force_n, patch, strip, R, title, start, used, **({"face_n": face_n} if face_n else {}))
            if stops:          # stage 77l: say that a finer mesh stopped the solver and the result is on a coarser one
                n0, why = stops[0]
                first = (f"CalculiX stopped on the finer mesh ({n0:,} elements, {why})" if why != TooSlow.why else
                         f"CalculiX took longer than {SOLVE_SECONDS // 60} minutes on the finer mesh ({n0:,} elements)" if n0 else
                         f"Gmsh took longer than {MESH_SECONDS // 60} minutes on the finer mesh")
                out["mesh_note"] = (f"{first}: solved again on a coarser mesh of {out['elements']:,} elements; "
                                    "stresses are less fine. " + out.get("mesh_note", "")).strip()
                if why == TooSlow.why and n0:
                    out["too_slow_elements"] = n0
            elif most:
                out["mesh_note"] = (f"Started with at most {most:,.0f} elements: a finer mesh of this part took too long on this PC before. "
                                    + out.get("mesh_note", "")).strip()
            return out
        except SolverStopped as exc:
            # stage 77l: CalculiX was stopped from outside (memory) - mesh coarser by itself, at most twice, instead of failing;
            # stage 77n: the same when Gmsh / CalculiX took too long (TooSlow)
            smaller = int(exc.elements * 0.5)
            if len(stops) >= (2 if R.get("_spread", 1) else 3) or (exc.elements and smaller < MIN_RETRY_ELEMENTS):
                raise FeaError(f"{exc}" + (f" Tried again with coarser meshes ({', '.join(f'{n:,}' for n, _ in stops if n)} elements "
                                           "before)." if stops else "")) from None
            stops.append((exc.elements, exc.why))
            if exc.elements:
                R, start = dict(R, fea_max_elements=float(smaller)), 0
            elif R.get("_spread", 1):
                # stage 78c (sample plastic_large, B plate): Gmsh was too slow for the same reason a mesh gets too big -
                # the fine size of small holes carried across the faces: first the same size with it kept at the holes
                R, start = dict(R, _spread=0), 0
            else:              # the mesher itself was too slow: larger elements, fewer around holes
                R, start = dict(R, fea_mesh_mm=R["fea_mesh_mm"] * 1.6,
                                fea_mesh_per_circle=max(4.0, R["fea_mesh_per_circle"] / 2) if R["fea_mesh_per_circle"] else 0.0), 0
        except FeaError as exc:
            if most and not stops and "more than fea_max_elements" in str(exc):
                R, start, most = whole, 0, None                      # this part cannot be meshed that coarse: at full size, as before
                continue
            if "jacobian" not in str(exc).lower() or not used:
                raise
            # stage 78c (real EPS PKDGR001): a finer attempt too big for fea_max_elements was meshed coarser from the first
            # attempt again (used[0] = 0), so the next try went back to an attempt already refused - for ever. Always onward.
            last, start = exc, max(start, used[0]) + 1
    raise FeaError(f"{last} (also with every finer mesh)")


BENDING_ONLY = "bending of the moulding face (its even squeeze and tilt taken out)"
BENDING_B_PLATE = "bending of the B plate under the insert and the parting face (its even squeeze and tilt taken out)"


def _bending(nodes: dict, disp: dict, face: list) -> float:
    """Largest bending of the loaded (moulding) face: each displacement component minus its best fit a + b·x + c·y + d·z over
    the face - the even part (uniform squeeze along the height, the bulge that goes with it, a tilt) - then the largest
    length of what is left."""
    import numpy as np
    ids = [i for i in face if i in disp]
    if len(ids) < 4:
        return max(math.sqrt(sum(c * c for c in disp[i])) for i in ids) if ids else 0.0
    X = np.array([[1.0, *nodes[i]] for i in ids])
    U = np.array([disp[i] for i in ids], dtype=float)
    coef, *_ = np.linalg.lstsq(X, U, rcond=None)
    rest = U - X @ coef
    return float(np.sqrt((rest ** 2).sum(axis=1)).max())


def _drop_flat(nodes: dict, elems: list) -> tuple:
    """(nodes, elements, how many left out): elements without volume left out, and the nodes only they used.
    Stage 78c (real EPS packaging PKDGR001, cavity insert): Gmsh left 1,862 tetrahedra with all four corners on the flat
    parting face - no volume, so no steel - and CalculiX refused the whole mesh ("nonpositive jacobian"). They carry nothing,
    so the result is the same without them."""
    import numpy as np
    if not elems:
        return nodes, elems, 0
    ids = list(nodes)
    idx = {t: j for j, t in enumerate(ids)}
    P = np.array([nodes[t] for t in ids], dtype=float)
    E = np.array([[idx[n] for n in e[1][:4]] for e in elems])
    a, b, c, d = (P[E[:, k]] for k in range(4))
    vol = np.abs(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a)) / 6
    keep = vol > FLAT_VOLUME * float(np.median(vol))
    n = int((~keep).sum())
    if not n:
        return nodes, elems, 0
    elems = [e for e, k in zip(elems, keep) if k]
    used = {m for e in elems for m in e[1]}
    return {t: q for t, q in nodes.items() if t in used}, elems, n


FLAT_VOLUME = 1e-6                 # an element below this share of the usual (median) element volume has none to speak of
MIN_RETRY_ELEMENTS = 5000          # below this a coarser mesh would not say much any more


def _solver_stop_text(returncode: int, lines: list, elements: int) -> str:
    """Why CalculiX stopped, in words: its own *ERROR line, else the exit code and what it most likely means (stage 77l:
    before, the last output line was shown, e.g. "CalculiX stopped: alpha=0.000000", which says nothing)."""
    err = next((m for m in lines if "ERROR" in m), None)
    if err:
        return "CalculiX stopped: " + err.strip()[:300]
    words = _EXIT_WORDS.get(returncode, "")
    last = (lines[-1].strip() if lines else "")[:80]
    return (f"CalculiX stopped while solving a mesh of {elements:,} elements, without an error message of its own (exit code {returncode}"
            f"{', ' + words if words else ''}{'; last line: ' + last if last else ''}). Most likely this PC ran out of memory: "
            "close other programs or run the strength check when no output pack is being made, or make fea_mesh_mm larger / "
            "fea_max_elements smaller (Mould & die database → Design rules).")


def _check_part(shape, size, force_n: float, patch: tuple, strip: float | None, R: dict, title: str = "", start: int = 0,
                used: list | None = None, face_n: float = 0.0) -> dict:
    """FEA of one part. size = (L, W, H); patch = (l, w) of the part's outline, centred; strip = support strip width along the two
    long edges of the bottom face (a plate that spans), None = the part sits on its flat back face.

    Support: a spanning plate rests on its bottom face strips; any other part on whichever of its two end faces (bottom / top) is the
    larger flat face - its back; the moulding or forming side is the other one. Load: a pressure on the outside faces of the
    loaded side inside the outline, scaled so that its total force along z is the clamp / press force (cavity pressure).
    face_n (stage 78c, 'Real split'): a second force spread evenly over every outside face of the loaded side (the whole parting
    face of a B plate): the part of the machine force the melt does not take, which the mould halves take where they touch."""
    av = available()
    if not av["available"]:
        raise FeaError(av["message"])
    nodes, elems, mesh_mm = _mesh(shape, R["fea_mesh_mm"], start, used, R["fea_max_elements"], R["fea_mesh_per_circle"],
                                  spread=int(R.get("_spread", 1)))
    nodes, elems, flat = _drop_flat(nodes, elems)
    zmin = min(p[2] for p in nodes.values())
    zmax = max(p[2] for p in nodes.values())
    xmin, xmax = min(p[0] for p in nodes.values()), max(p[0] for p in nodes.values())
    ymin, ymax = min(p[1] for p in nodes.values()), max(p[1] for p in nodes.values())
    tol = max(1e-3, mesh_mm * 1e-3)
    faces = _boundary_faces(nodes, elems)
    on = lambda f, z: abs(f[4][2] - z) < tol and abs(abs(f[3][2]) - 1) < 1e-6
    area_bottom = sum(f[2] for f in faces if on(f, zmin) and f[3][2] < 0)
    area_top = sum(f[2] for f in faces if on(f, zmax) and f[3][2] > 0)
    back_top = not strip and area_top > area_bottom * 1.05           # cavity-side insert: its flat back is the top face
    zs = zmax if back_top else zmin
    sup = [i for i, p in nodes.items() if abs(p[2] - zs) < tol]
    long_x = (xmax - xmin) >= (ymax - ymin)
    pillars = strip[2] if isinstance(strip, tuple) and strip and strip[0] == "pillars" else None
    if pillars:
        # stage 78c: the B plate rests on the two spacer-block strips and on its support pillars (plate coordinates)
        w_ = strip[1]
        edge = (lambda p: p[1] - ymin <= w_ or ymax - p[1] <= w_) if long_x else (lambda p: p[0] - xmin <= w_ or xmax - p[0] <= w_)
        on_pil = lambda p: any((p[0] - xmin - px) ** 2 + (p[1] - ymin - py) ** 2 <= (r + tol) ** 2 for px, py, r in pillars)
        sup = [i for i in sup if edge(nodes[i]) or on_pil(nodes[i])]
        strip = w_
    bands = tuple(strip) if isinstance(strip, (tuple, list)) else None
    if bands:
        # stage 78a: the bottom shoe rests on its parallels: bands across the shoe (shoe coordinates, along its long side)
        k_ = 1 if long_x else 0
        lo_ = ymin if long_x else xmin
        sup = [i for i in sup if any(a - tol <= nodes[i][k_] - lo_ <= b + tol for a, b in bands)]
    elif strip and not pillars:
        edge = (lambda p: p[1] - ymin <= strip or ymax - p[1] <= strip) if long_x else (lambda p: p[0] - xmin <= strip or xmax - p[0] <= strip)
        sup = [i for i in sup if edge(nodes[i])]
    if len(sup) < 3:
        raise FeaError("Too few support nodes: make fea_mesh_mm smaller.")
    cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
    toward = 1.0 if back_top else -1.0                               # the load pushes toward the support
    # the part's outline; a blanking die plate is open there, the cutting force then sits on the ring around the opening:
    # the area grows until it holds faces to load
    for grow in (1.0, 1.25, 1.5, 2.0, 1e9):
        pl, pw = min(patch[0] * grow, xmax - xmin), min(patch[1] * grow, ymax - ymin)
        inside = lambda c: abs(c[0] - cx) <= pl / 2 + tol and abs(c[1] - cy) <= pw / 2 + tol
        cand = [f for f in faces if inside(f[4]) and f[3][2] * toward < -0.3 and not abs(f[4][2] - zs) < tol]
        loaded = _visible(cand, nodes, toward, mesh_mm / 2)
        if loaded:
            break
    proj = sum(f[2] * abs(f[3][2]) for f in loaded)
    if not loaded or proj <= 0:
        raise FeaError("No face to load inside the part outline.")
    p = force_n / proj                                               # MPa (N/mm²): total z force = force_n
    # the clamp-direction part of the pressure only (side pressures on opposite walls cancel in the mould): per face
    # p × projected area, on its three mid-side nodes (the consistent load of a 6-node triangle puts nothing on the corners)
    loads = {}
    for f in loaded:
        share = p * f[2] * abs(f[3][2]) / 3 * toward
        for m in f[6]:
            loads[m] = loads.get(m, 0.0) + share
    p_face = 0.0
    if face_n > 0:
        cand = [f for f in faces if f[3][2] * toward < -0.3 and not abs(f[4][2] - zs) < tol]
        whole = _visible(cand, nodes, toward, mesh_mm / 2)
        proj_w = sum(f[2] * abs(f[3][2]) for f in whole)
        if proj_w > 0:
            p_face = face_n / proj_w
            for f in whole:
                share = p_face * f[2] * abs(f[3][2]) / 3 * toward
                for m in f[6]:
                    loads[m] = loads.get(m, 0.0) + share
    pins = sorted(sup, key=lambda i: (nodes[i][0], nodes[i][1]))
    pins = (pins[0], pins[-1])
    with tempfile.TemporaryDirectory() as tmp:
        job = Path(tmp) / "job"
        job.with_suffix(".inp").write_text(_inp(nodes, elems, sup, pins, loads, R["fea_e_mpa"], R["fea_poisson"],
                                                  held=not strip))
        try:
            run = _solve(job, tmp, lambda: _smaller_mesh(shape, R, len(elems)))
        except subprocess.TimeoutExpired as exc:
            if exc.timeout > SOLVE_SECONDS:                          # no coarser mesh to try: this is the end
                raise FeaError(f"CalculiX took more than {int(exc.timeout) // 60} minutes to solve a mesh of {len(elems):,} elements, and "
                               "the part cannot be meshed coarser.") from None
            raise TooSlow(f"CalculiX took more than {SOLVE_SECONDS // 60} minutes to solve a mesh of {len(elems):,} elements.",
                          len(elems)) from None
        dat = job.with_suffix(".dat")
        msg = (run.stdout + run.stderr).strip().splitlines()
        if run.returncode != 0 or not dat.exists() or any("*ERROR" in m for m in msg):
            text = _solver_stop_text(run.returncode, msg, len(elems))
            if any("ERROR" in m for m in msg):
                raise FeaError(text)
            raise SolverStopped(text, len(elems))
        disp, vm = _parse_dat(dat.read_text(errors="replace"))
    if not disp:
        raise FeaError("CalculiX gave no displacements.")
    total = max(math.sqrt(u[0] ** 2 + u[1] ** 2 + u[2] ** 2) for u in disp.values())
    held = not strip
    # stage 78c (sample plastic_large, core insert 446 mm tall, solid): an insert held in its pocket gets evenly shorter under
    # the cavity pressure (46 MPa: 0.109 mm), which is no bending and moves the moulding face as a whole - the 0.05 mm limit
    # could never be met by a tall insert. The user's decision: count only bending. For an insert the deflection checked is
    # the moulding face's movement with the even part (uniform squeeze and bulge along the height, tilt) taken out.
    bend = (held or bool(R.get("_bending_only"))) and bool(loads)
    defl = _bending(nodes, disp, list(loads)) if bend else total
    ok_d, ok_s = defl <= R["fea_max_deflection_mm"], vm <= R["fea_allow_stress_mpa"]
    face_nodes = [i for i, q in nodes.items() if abs(q[2] - (zmin if back_top else zmax)) < tol] or list(nodes)
    return {"max_deflection_mm": round(defl, 5), "total_movement_mm": round(total, 5),
            "deflection_is": (BENDING_ONLY if held else BENDING_B_PLATE) if bend else "largest movement", "max_von_mises_mpa": round(vm, 2),
            "limit_deflection_mm": R["fea_max_deflection_mm"],
            "limit_deflection_from": R.get("_defl_from") or "Design rules fea_max_deflection_mm",
            "limit_stress_mpa": R["fea_allow_stress_mpa"], "steel": R.get("_steel") or "",
            "limit_stress_from": R.get("_limit_from") or "Design rules fea_allow_stress_mpa",
            "ok_deflection": ok_d, "ok_stress": ok_s, "ok": ok_d and ok_s,
            "force_n": round(force_n + face_n, 1), "outline_force_n": round(force_n, 1), "face_force_n": round(face_n, 1),
            "face_pressure_mpa": round(p_face, 3), "pressure_mpa": round(p, 3), "loaded_area_mm": [round(pl, 1), round(pw, 1)],
            "support": (f"two spacer-block strips + {len(pillars)} support pillars (tool design correction)" if pillars
                        else _support_text(strip, back_top)), "strip_mm": None if bands else strip,
            "bands": [list(b) for b in bands] if bands else None, "nodes": len(nodes), "elements": len(elems), "mesh_mm": mesh_mm, "mesh_note": ((f"Mesh made coarser by itself to {mesh_mm:.1f} mm (fea_mesh_mm {R['fea_mesh_mm']:g} mm) to stay within "
                                     f"fea_max_elements {R['fea_max_elements']:,.0f}: a large part; stresses are less fine." if mesh_mm > R["fea_mesh_mm"] * 1.001 else "")
            + (f" {flat:,} flat elements (no volume, on a flat face) left out: they hold no steel." if flat else "")).strip(), "is_example": R["is_example"],
            "flat_dropped": flat,
            "png": _picture(nodes, disp, face_nodes, title or "FEA"), "_raw": (defl, vm, p, nodes, disp, face_nodes)}


def _smaller_mesh(shape, R: dict, n: int) -> bool:
    """Can the part be meshed with half of n elements (what the next try would take)?"""
    if n * 0.5 < MIN_RETRY_ELEMENTS:
        return False
    try:
        _mesh(shape, R["fea_mesh_mm"], 0, None, n * 0.5, R["fea_mesh_per_circle"], spread=int(R.get("_spread", 1)))
        return True
    except FeaError:
        return False


def _solve(job, tmp: str, smaller) -> subprocess.CompletedProcess:
    """CalculiX on one job. Longer than SOLVE_SECONDS: stopped (TimeoutExpired) when smaller() says a coarser mesh is possible, else it
    goes on up to SOLVE_LONGEST. Cause (owner's perforated part, corrected Die 2 shoe, 25 Dec 2026): 360 holes through a 90 mm shoe
    need 132,357 elements at the coarsest; the solve was stopped after 5 minutes, half of its 142,780 elements could not be meshed,
    and the shoe stayed "not checked" - it passes when the solver may finish (0.047 mm, 93 MPa)."""
    cmd = [available()["ccx"], "-i", str(job)]
    with subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_solver_env()) as p:
        try:
            try:
                out, err = p.communicate(timeout=SOLVE_SECONDS)
            except subprocess.TimeoutExpired:
                if smaller():
                    raise
                try:
                    out, err = p.communicate(timeout=max(1, SOLVE_LONGEST - SOLVE_SECONDS))
                except subprocess.TimeoutExpired:
                    raise subprocess.TimeoutExpired(cmd, SOLVE_LONGEST) from None
        except BaseException:
            p.kill()
            raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _support_text(strip, back_top: bool = False) -> str:
    if isinstance(strip, (tuple, list)) and strip:
        return f"{len(strip)} parallels under the shoe (tool design correction)"
    if strip:
        return "two edge strips"
    return "full back face (top)" if back_top else "full back face (bottom)"


# ---------- a tool design ----------

def _basis(part_id: int, tr: dict, rev: dict) -> dict:
    """The machine the tool runs on (stage 78b, process_basis): chosen, else from Simulation 2, else none (tool cost force)."""
    from . import process_basis
    try:
        return process_basis.basis(part_id, tr.get("part_type") or "", rev["rev"])
    except Exception:  # noqa: BLE001 - no simulation possible: the chosen machine only
        try:
            ch = process_basis._chosen(part_id)
        except Exception:  # noqa: BLE001
            ch = None
        return {"machine": {"tonnage_t": float(ch["tonnage_t"]), "why": f"production machine you chose ({float(ch['tonnage_t']):g} t)"}
                if ch else None}


def _force_n(tr: dict, des: dict, basis: dict | None = None) -> tuple[float, str]:
    """Force on one cavity / die (N) and where it comes from. Stage 78b (owner's decision): the full force of the machine the
    tool runs on - the production machine you chose, else the next machine above the Simulation 2 clamp force; without
    either (provisional): the tool cost's try-out machine force, as before."""
    m = (basis or {}).get("machine") or {}
    mt = float(m.get("tonnage_t") or 0)
    if mt > 0 and tr.get("part_type") != "forging":
        src = f"full force of the machine {mt:g} t ({m.get('why') or ''})"
        if tr.get("dies"):
            return mt * 9806.65, f"press force: {src}"
        cav = max(1, int(tr.get("cavities") or 1))
        return mt * 9806.65 / cav, f"clamp force: {src} ÷ {cav} cavit{'y' if cav == 1 else 'ies'}"
    if tr.get("dies"):
        die = next((d for d in tr["dies"] if d["key"] == des["key"]), None)
        t = float((die or {}).get("force_t") or 0)
        return t * 9806.65, f"press force of {des['name']} {t:.1f} t (tool cost)"
    t = float((tr.get("trial") or {}).get("force_t") or 0)
    if tr.get("part_type") == "forging":
        return t * 9806.65, f"forging force {t:,.0f} t (forging cost)"
    cav = max(1, int(tr.get("cavities") or 1))
    return t * 9806.65 / cav, f"clamp force {t:.1f} t ÷ {cav} cavit{'y' if cav == 1 else 'ies'} (tool cost)"


def _split(tr: dict, des: dict, basis: dict | None, R: dict, force: float, source: str) -> tuple[float | None, str]:
    """Stage 78c (owner's decision 'Real split'): the force inside the part outline of a mould (N per cavity) and the load text.
    Root cause (sample diecast_low): the full 250 t machine force pressed only on the 120 x 80 mm outline (about 252 MPa), so a
    thicker B plate squeezed more and the fix could never pass. In a real mould the melt pushes only inside the outline - the
    clamp force the flow simulation needs; the rest of the machine force goes through the touching parting faces.
    Outline: the Simulation 2 clamp force (else the tool cost clamp force) x fea_melt_load_factor / cavities, at most the
    machine force. None = no split (dies, forging, or no machine: the whole force on the outline as before)."""
    m = (basis or {}).get("machine") or {}
    if tr.get("dies") or tr.get("part_type") == "forging" or not float(m.get("tonnage_t") or 0) > 0:
        return None, source
    cav = max(1, int(tr.get("cavities") or 1))
    ct = (basis or {}).get("clamp_t")
    where = "Simulation 2 clamp force"
    if not ct:
        ct, where = float((tr.get("trial") or {}).get("force_t") or 0), "tool cost clamp force"
    k = float(R.get("fea_melt_load_factor") or 0)
    if not ct or ct <= 0 or not k:
        return None, source
    outline = min(force, float(ct) * k * 9806.65 / cav)
    rest = max(0.0, force - outline)
    return outline, (f"{source}. Split: inside the part outline the melt load {float(ct):.1f} t ({where}) × {k:g} "
                     f"(fea_melt_load_factor) ÷ {cav} = {outline / 9806.65:.1f} t; the B plate also takes the rest "
                     f"{rest / 9806.65:.1f} t over its whole parting face")


def _parts_of(c, force: float, R: dict) -> tuple[float, float]:
    """(outline force, whole-face force) of one tool part: inserts only the melt load, the B plate also the rest."""
    outline = R.get("_outline_n")
    if outline is None:
        return force, 0.0
    if c.name.lower().startswith("b plate"):
        return outline, max(0.0, force - outline)
    return outline, 0.0


def targets(des: dict, part_type: str) -> list:
    R = rules(part_type)
    return [c for c in des["components"] if c.kind == "made" and any(c.name.lower().startswith(x) for x in R["parts"])]


LAYERS = 8       # flat layers of the safe-side shape when the part as designed cannot be meshed


def _solve_one(job) -> dict:
    """Mesh and solve one part of a run (job as built in run()); a part Gmsh cannot mesh is checked on its layered shape."""
    des, c, force, source, strip, patch, R, title, shape, note, key, err = job
    outline, face = _parts_of(c, force, R)
    t0 = time.time()
    # a net of webs (perforated part): begun with the mesh the coarser tries come to (check_part: elements x 1.6, half as many round
    # a hole, twice; the fine size kept at the holes) - 68,000 elements instead of 958,000, deflection within 2 % of a finer mesh
    Rm = R if not R.get("_net_web") else dict(R, _spread=0, fea_mesh_mm=R["fea_mesh_mm"] * 1.6 ** 2, fea_mesh_per_circle=(
        max(4.0, R["fea_mesh_per_circle"] / 4) if R["fea_mesh_per_circle"] else 0.0))
    try:
        res = check_part(shape, c.size, outline, patch, strip, Rm, title, **({"face_n": face} if face else {}))
    except FeaError as exc:
        if R.get("_net_web"):
            res = _net_joined(c, outline, face, patch, strip, R, title, exc)
        elif not str(exc).startswith(("Gmsh could not mesh", "Gmsh took more than")):
            raise
        else:
            res = _by_layers(c, shape, outline, face, patch, strip, R, title)
            if res is None:
                raise
    if note:
        res["mesh_note"] = (note + " " + (res.get("mesh_note") or "")).strip()
    res["seconds"] = round(time.time() - t0, 1)
    return res


def _net_joined(c, outline, face, patch, strip, R, title, exc) -> dict:
    """The net of webs could not be solved as designed: solved with its openings as one. That plate can bend less than the real one,
    so the result counts only when it is over a limit; within the limits nothing is proven and the part stays not checked."""
    with _OCC_LOCK:
        shape, _ = _fea_shape(c, R["_net_web"], join_nets=True)
    res = check_part(shape, c.size, outline, patch, strip, R, title, **({"face_n": face} if face else {}))
    if res["ok"]:
        raise FeaError(f"{exc} With the openings taken as one the part is within the limits, but the real part bends more: not proven.")
    res["mesh_note"] = ("As designed the part could not be solved, so its openings were taken as one: over the limit already this way, the "
                        "real part bends more. " + (res.get("mesh_note") or "")).strip()
    return res


def _by_layers(c, shape, outline, face, patch, strip, R, title) -> dict | None:
    """A part Gmsh cannot mesh, checked on its layered shape (None = no layered shape)."""
    # stage 79 (flow sample insert_moulding after Fix part 3D): where three fillets meet, the corner patch of the core
    # insert has a zero-length edge; Gmsh never finished meshing it (rev A without fillets: 0.6 s). Same fallback.
    # stage 78c (real PP tub cover, cavity insert): cutting the moulded part out of the block left faces Gmsh cannot
    # mesh ("Impossible to mesh periodic surface"); the check runs on the insert built from flat layers instead
    with _OCC_LOCK:
        layered, lnote = _layered(shape, LAYERS)
    if layered is None:
        return None
    res = check_part(layered, c.size, outline, patch, strip, R, title, **({"face_n": face} if face else {}))
    res["mesh_note"] = (lnote + " " + (res.get("mesh_note") or "")).strip()
    return res


LAYER_NOTE = "Simplified model: the stress can be higher in reality, check with your tool designer."
_LAYER_OLD = " of the steel): weaker than the real part, so the result is on the safe side."


def _true_note(res: dict) -> dict:
    """A result stored before 30 Dec 2026 called the flat-layer model the safe side; its numbers stay, the note says what is true."""
    note = res.get("mesh_note") or ""
    return res | {"mesh_note": note.replace(_LAYER_OLD, f" of the steel). {LAYER_NOTE}")} if _LAYER_OLD in note else res


def _layered(shape, n: int = LAYERS) -> tuple:
    """(shape, note), or (None, why): the part built from n flat layers, each holding only the steel found at both its
    bottom and its top (sections through the part). Steel is only taken away, never added: it bends more, but its peak
    stress can be lower than in the real part (core insert, 30 Dec 2026: 181 against 294 MPa)
    (real PP tub cover cavity insert: 76 % of the steel kept, 83,000 elements). Used only when Gmsh cannot mesh the part as
    designed (stage 78c)."""
    import cadquery as cq
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    try:
        bb = shape.BoundingBox()
        if bb.zlen <= 0:
            return None, "flat part"

        def ring(w):
            m = max(16, int(w.Length() / 2))
            return [(p.x, p.y) for p in (w.positionAt(i / m) for i in range(m))]

        def section(z):
            sl = cq.Workplane("XY").box(bb.xlen + 20, bb.ylen + 20, 1e-3, centered=(True, True, False)) \
                .translate((bb.center.x, bb.center.y, z)).val()
            polys = [Polygon(ring(f.outerWire()), [ring(w) for w in f.innerWires()]).buffer(0)
                     for f in shape.intersect(sl).Faces() if abs(f.normalAt().z) > 0.9]
            return unary_union(polys)

        zs = [bb.zmin + bb.zlen * k / n for k in range(n + 1)]
        secs = [section(min(max(z, bb.zmin + 0.01), bb.zmax - 0.01)) for z in zs]
        solids = []
        for k in range(n):
            reg = secs[k].intersection(secs[k + 1]).buffer(-0.05).buffer(0)
            for g in (reg.geoms if reg.geom_type == "MultiPolygon" else [reg]):
                if g.area < 1:
                    continue
                g = g.simplify(0.2, preserve_topology=True)
                wp = cq.Workplane("XY").workplane(offset=zs[k]).polyline(list(g.exterior.coords)[:-1]).close().extrude(zs[k + 1] - zs[k])
                for h in g.interiors:
                    wp = wp.cut(cq.Workplane("XY").workplane(offset=zs[k] - 1).polyline(list(h.coords)[:-1]).close()
                                .extrude(zs[k + 1] - zs[k] + 2))
                solids.append(wp.val())
        if not solids:
            return None, "no section"
        out = solids[0].fuse(*solids[1:]).clean() if len(solids) > 1 else solids[0]
        kept = out.Volume() / shape.Volume() * 100 if shape.Volume() else 0
        return out, (f"Gmsh could not mesh this part as designed, so it was checked built from {n} flat layers, each with only "
                     f"the steel found at both its top and bottom ({kept:.0f} % of the steel). {LAYER_NOTE}")
    except Exception as exc:  # noqa: BLE001 - the original meshing error is reported
        return None, str(exc)


def _is_net(region, opening, members: list) -> bool:
    """The steel between the openings of a group is a net (a perforated field), not single webs: some piece of it lies between more
    than two openings, or would hang loose in the joined opening. region: the group closed to one outline; opening: what would be cut
    out (region made simple and grown); members: the openings as designed."""
    from shapely.ops import unary_union
    if any(g.interiors for g in (opening.geoms if hasattr(opening, "geoms") else [opening])):
        return True
    webs = region.difference(unary_union(members)).buffer(-0.05)       # pieces that only touch at a point are apart
    pieces = list(webs.geoms) if hasattr(webs, "geoms") else [webs]
    return any(sum(q.distance(w) < 0.2 for q in members) > 2 for w in pieces if w.area > 0.1)


def _fea_shape(c, min_web: float, nets: list | None = None, join_nets: bool = False) -> tuple:
    """(shape, note) for the check (stage 77n): through openings of a plate closer to each other than min_web are taken as one
    opening - the thin webs between them (e.g. slug escapes of a slotted part) would need tiny elements everywhere and made
    meshes of 150,000+ elements that took CalculiX over 10 minutes. The plate is then a little weaker in the check than in the
    tool, so the result is on the safe side. Blind pockets and round holes are kept as they are.

    Only single webs in a row are left out. A net of webs (perforated part: 360 slug escapes 12 mm apart, 25 Dec 2026) is kept as
    designed: joined, 322 steel pieces between the holes hung loose in the opening and CalculiX never came to an end; with them
    taken out the shoe bent 1.92 mm instead of 2.22 mm, because the net carries load that then sat at the edge of the opening - not
    on the safe side. nets (a list) gets the number of openings of each net; join_nets: joined all the same, loose pieces taken
    out (_solve_one's last way, used only to show that a part is over a limit)."""
    # the outside profile of a punch or a cutting post is listed for its drawing: it is no opening (26 Dec 2026: joined with the slots of
    # a compound die's post it cut the whole post away, and there was nothing left to mesh)
    ops = [o for o in (getattr(c, "openings", None) or []) if not any(w in str(o.get("label", "")) for w in ("deep from the top", "profile"))
           and not o.get("clamp")]
    smooth = str(getattr(c, "name", "")).lower().startswith("bottom shoe")
    if len(ops) < (1 if smooth else 2) or min_web <= 0:
        return c.shape, ""
    import cadquery as cq
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    polys = []
    for o in ops:
        try:
            q = Polygon(o["pts"]).buffer(0)
        except Exception:  # noqa: BLE001 - an odd outline is left as it is
            continue
        if q.geom_type == "Polygon" and q.area > 0:
            polys.append(q)
    grown = [q.buffer(min_web / 2, join_style=2, mitre_limit=5) for q in polys]
    joined = unary_union(grown)
    groups = list(joined.geoms) if joined.geom_type == "MultiPolygon" else [joined]
    H = float(c.size[2]) if c.size else 1000.0
    tools, merged, plain = [], 0, 0

    def through(ext):
        return cq.Workplane("XY").workplane(offset=-1.0).polyline(ext).close().extrude(H + 2.0).val()

    def simple(q):
        """26 Dec 2026 (45 slug slots through a 120 mm shoe): each round slot end is drawn with 16 flats of 0.7 mm; over the height of
        the shoe they became needle elements (40,000 of 154,000), CalculiX did not settle in 5 minutes and the needles showed false
        stress. The outline with fewer flats, grown so that it holds the whole opening. Round holes are true cylinders already."""
        from .tool_design import _circle_of
        ring = [tuple(map(float, xy)) for xy in q.exterior.coords]
        short = sum(math.dist(a, b) < min_web / 4 for a, b in zip(ring, ring[1:]))
        if short < 4 or _circle_of(ring[:-1]):
            return None
        t = min_web / 20
        r = q.simplify(t, preserve_topology=True).buffer(t + 0.05, join_style=2, mitre_limit=2)
        return [tuple(map(float, xy)) for xy in r.exterior.coords][:-1] if r.geom_type == "Polygon" else None

    for g in groups:
        inside = [i for i, gr in enumerate(grown) if gr.intersects(g)]
        members = [grown[i] for i in inside]
        if len(members) < 2:
            ext = simple(polys[inside[0]]) if smooth and inside else None
            if ext:
                tools.append(through(ext))
                plain += 1
            continue
        # closing (grow, join, shrink back), then the outline made simple (its many short edges along the slot ends would
        # still need tiny elements) and grown by the same amount, so it holds every opening of the group (+0.05 mm: no face
        # of the tool lies exactly on a face of the plate)
        region = unary_union(members).buffer(-min_web / 2, join_style=2, mitre_limit=5)
        tol = min_web / 4
        opening = region.simplify(tol, preserve_topology=True).buffer(tol + 0.05, join_style=2, mitre_limit=2)
        if _is_net(region, opening, [polys[i] for i in inside]):
            if nets is not None:
                nets.append(len(members))
            if not join_nets:
                continue
        region = opening
        for part in (region.geoms if region.geom_type == "MultiPolygon" else [region]):
            ext = [tuple(map(float, xy)) for xy in part.exterior.coords][:-1]
            tools.append(through(ext))           # steel the opening goes round is out too: held by nothing (join_nets only)
        merged += len(members)
    if not tools:
        return c.shape, ""
    try:
        shape = c.shape.cut(*tools).clean()
    except Exception:  # noqa: BLE001 - the plate as designed
        return c.shape, ""
    few = (f"The round ends of {plain} opening(s) were taken with fewer flats, up to {min_web / 20 + 0.05:g} mm larger than in the tool "
           "(on the safe side).") if plain else ""
    if not merged:
        return shape, few
    return shape, (few + " " if few else "") + (f"{merged} openings closer than {min_web:g} mm to each other were taken as {len(tools) - plain} larger opening(s) in this "
                   "check (the thin webs between them left out): the plate is a little weaker here than in the tool, so the result is "
                   "on the safe side; the webs themselves are not checked here.")


def _same_key(c, shape, patch, strip, R) -> tuple:
    """Parts with the same shape, outline and support give the same FEA up to the force (stage 77n)."""
    try:
        bb = shape.BoundingBox()
        geo = (round(shape.Volume(), 0), round(shape.Area(), 0), round(bb.xlen, 2), round(bb.ylen, 2), round(bb.zlen, 2))
    except Exception:  # noqa: BLE001 - not comparable: solved on its own
        return (id(c),)
    return geo + (tuple(round(float(v), 2) for v in patch), strip, R["fea_mesh_mm"], R["fea_mesh_per_circle"], R["fea_max_elements"],
                  R["fea_e_mpa"], R["fea_poisson"])


def _scaled(base: dict, force_n: float, R: dict, title: str, src: str) -> dict:
    """The result of the same part solved for another force, scaled to force_n (linear elastic)."""
    defl, vm, p, nodes, disp, face = base["_raw"]
    f = force_n / base["force_n"] if base["force_n"] else 0.0
    d, s = defl * f, vm * f
    ok_d, ok_s = d <= R["fea_max_deflection_mm"], s <= R["fea_allow_stress_mpa"]
    out = {k: v for k, v in base.items() if k not in ("_raw", "png", "seconds")}
    if base.get("total_movement_mm") is not None:
        out["total_movement_mm"] = round(base["total_movement_mm"] * f, 5)
    out |= {"limit_stress_mpa": R["fea_allow_stress_mpa"], "steel": R.get("_steel") or "",
            "limit_stress_from": R.get("_limit_from") or "Design rules fea_allow_stress_mpa",
            "limit_deflection_mm": R["fea_max_deflection_mm"],
            "limit_deflection_from": R.get("_defl_from") or "Design rules fea_max_deflection_mm"}
    out |= {"max_deflection_mm": round(d, 5), "max_von_mises_mpa": round(s, 2), "ok_deflection": ok_d, "ok_stress": ok_s,
            "ok": ok_d and ok_s, "force_n": round(force_n, 1), "pressure_mpa": round(p * f, 3), "seconds": 0.0,
            "outline_force_n": round(float(base.get("outline_force_n") or base["force_n"]) * f, 1),
            "face_force_n": round(float(base.get("face_force_n") or 0) * f, 1),
            "face_pressure_mpa": round(float(base.get("face_pressure_mpa") or 0) * f, 3),
            "same_as": src, "mesh_note": (f"Same part, outline and support as {src}: not solved again, its result is scaled to this "
                                         f"force (× {f:.3f}, a linear check). " + (base.get("mesh_note") or "")).strip()}
    out["png"] = _picture(nodes, {i: tuple(u * f for u in v) for i, v in disp.items()}, face, title or "FEA")
    return out


# ---------- stage 77o: the parts of a strength check are checked side by side ----------
# The solver (CalculiX, iterative Cholesky) and the mesher work on one CPU core: on Amit's PC (8 cores) one part after the
# other took about 10 minutes for OM00123's 7 parts while 7 cores waited. Now up to 3 parts are meshed and solved at the same
# time - the same meshes, the same solver, the same results - as far as the cores and the free memory allow (a solve needs
# about 1 GB per 130,000 elements). DTC_FEA_PARALLEL sets the number (1 = one after the other, as before).
_OCC_LOCK = threading.Lock()
_PLOT_LOCK = threading.Lock()
_SIDE = {"n": 1}                          # parts checked side by side by the check running now


def _free_gb() -> float | None:
    """Free memory of this PC in GB (None = not known)."""
    try:
        if os.name == "nt":
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = _MS()
            m.dwLength = ctypes.sizeof(_MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullAvailPhys / 1e9
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1e6
    except Exception:  # noqa: BLE001 - unknown: the number of cores decides
        return None
    return None


def side_by_side(max_elements: float = 250000) -> int:
    """How many parts are checked at the same time: half the cores (the other half for the app and the PC), at most 3,
    and only as many as the free memory holds at fea_max_elements each."""
    env = os.environ.get("DTC_FEA_PARALLEL", "").strip()
    if env.isdigit() and int(env) >= 1:
        return int(env)
    n = max(1, min(3, (os.cpu_count() or 2) // 2))
    free = _free_gb()
    if free is not None:
        n = max(1, min(n, int(free // max(1.0, max_elements / 130000 + 0.5))))
    return n


def _solver_env() -> dict:
    """CalculiX may use the cores the parts checked side by side leave free (matrix set-up, stresses)."""
    share = str(max(1, (os.cpu_count() or 1) // max(1, _SIDE["n"])))
    return dict(os.environ, OMP_NUM_THREADS=share, CCX_NPROC_EQUATION_SOLVER=share, CCX_NPROC_STIFFNESS=share,
                CCX_NPROC_RESULTS=share)


@timing.timed("FEA (all tool parts)", lambda a, k: {"part_id": a[0] if a else k.get("part_id")})

def _patch_of(des: dict) -> tuple:
    ref = next((c for c in des["components"] if c.kind == "ref"), None)
    return (ref.size[0], ref.size[1]) if ref else (1e9, 1e9)


def _rests_on(des: dict, c, R: dict):
    """What a spanning part rests on (None = its flat back face)."""
    if not any(c.name.lower().startswith(s) for s in SPANNING):
        return None
    spacer = next((x for x in des["components"] if x.name.lower().startswith("spacer block")), None)
    strip = min(spacer.size[0], spacer.size[1]) if spacer else R["fea_support_strip_mm"]
    if des.get("support_pillars") and c.name.lower().startswith("b plate"):
        from . import mould_support                                                  # stage 78c: and on its pillars
        strip = mould_support.fea_support(des, strip)
    if des.get("support_bands") and c.name.lower().startswith("bottom shoe"):
        strip = tuple(tuple(float(v) for v in b) for b in des["support_bands"])     # stage 78a: on its parallels
    return strip


# ---------- one line of the FEA table: is its result still that of the present design? ----------
# Before, every line counted as out of date when any die of the tool was corrected, so a correction of 2 of 12 lines calculated all
# 12 again (owner, 25 Dec 2026). Each result now keeps what it was made on, and is compared line by line.

def line_of(des: dict, c, R: dict) -> dict:
    """What the result of this part depends on in the tool design: its shape, steel, support, the outline loaded, its own bend limit."""
    geo = getattr(c.shape, "_dtc_geo", None)
    if geo is None:
        with _OCC_LOCK:
            geo = [round(float(c.shape.Volume()), 1), round(float(c.shape.Area()), 1)]
        try:
            c.shape._dtc_geo = geo                  # the kept design is asked for by every page
        except AttributeError:
            pass
    flat = lambda v: [y for x in v for y in flat(x)] if isinstance(v, (tuple, list)) else [v if isinstance(v, str) else round(float(v), 2)]
    return {"geo": geo, "size": flat(c.size), "steel": getattr(c, "material", "") or "", "rests_on": flat([_rests_on(des, c, R) or 0]),
            "outline": flat(_patch_of(des)), "bend_limit": round(float((des.get("span_limit") or {}).get("limit_mm") or 0), 4)
            if c.name.lower().startswith("bottom shoe") else 0}


def _same_line(a: dict, b: dict) -> bool:
    if (a.get("steel"), a.get("bend_limit")) != (b.get("steel"), b.get("bend_limit")):
        return False
    for k, tol in (("geo", 1e-5), ("size", 1e-6), ("rests_on", 1e-6), ("outline", 1e-6)):
        x, y = a.get(k) or [], b.get(k) or []
        if len(x) != len(y) or any((p != q) if isinstance(p, str) or isinstance(q, str) else abs(p - q) > max(0.011, abs(p) * tol)
                                   for p, q in zip(x, y)):
            return False
    return True


OLD_DESIGN = -1


def to_correct(runs: dict, part_id: int, only: set | None = None) -> dict:
    """The results a correction looks at: only these runs (the lines the user marked), else every line that does not go with risk."""
    from . import fea_decisions
    if only is not None:
        return {k: r for k, r in runs.items() if r["id"] in only}
    chosen = fea_decisions.of(part_id)
    return {k: r for k, r in runs.items() if (chosen.get(r["id"]) or {}).get("decision") != "risk"}


def runs_now(part_id: int, rev: str, designs: list, design_rev: int) -> dict:
    """latest() with each run set against the present design: a line whose part did not change counts as checked on it (design_rev),
    one whose part changed as checked on an older one (OLD_DESIGN); checked_on = the tool design revision it was really made on."""
    runs = latest(part_id, rev)
    for _, des in designs:
        pt = des.get("part_type", "")
        R = rules(pt)
        for c in targets(des, pt):
            r = runs.get((des["key"], c.no))
            if r is None:
                continue
            r["checked_on"] = int(r.get("design_rev") or 0)
            if r.get("line"):
                r["design_rev"] = design_rev if _same_line(r["line"], line_of(des, c, R)) else OLD_DESIGN
    return runs


_SLOW = re.compile(r"longer than \d+ minutes on the finer mesh \(([\d,]+) elements\)")
SLOW_DAYS, SLOW_RUNS = 30, 60


def _too_slow_before(names: set) -> dict:
    """{part name: elements} that ran into the time limit on this PC lately, with no run of that name solved at that size or more: such a
    part starts with half of it, the mesh the second try takes anyway. Cause (owner's part, 25 Dec 2026): every check of the Die 1
    shoe first lost 5 minutes on a 120,439-element mesh, then solved 29,635 elements."""
    t = db.tool_fea_runs
    since = db.now() - datetime.timedelta(days=SLOW_DAYS)
    slow, solved = {}, {}
    with db.engine().connect() as conn:
        rows = conn.execute(select(t.c.name, t.c.result).where(t.c.name.in_(names or {""}), t.c.at >= since)
                            .order_by(t.c.id.desc()).limit(SLOW_RUNS)).all()
    for name, r in rows:
        r = r or {}
        if r.get("same_as"):
            continue
        if r.get("elements"):
            solved[name] = max(solved.get(name, 0), int(r["elements"]))
        m = _SLOW.search(r.get("mesh_note") or "")
        n = int(r.get("too_slow_elements") or (m.group(1).replace(",", "") if m else 0))
        if n:
            slow[name] = min(slow.get(name, n), n)
    return {k: n for k, n in slow.items() if solved.get(k, 0) < n}


NOT_SPLIT = ("Not checked: core and cavity are not split. Split them first (Design rules: close side holes up to, or split "
             "the shut-offs by hand), then run the FEA again.")
UNSPLIT_NOTE = "Core and cavity could not be separated"


def _not_split(des: dict, c, pt: str) -> bool:
    """A cavity or core insert of a mould whose core and cavity could not be split (mould_design.split_core_cavity note)."""
    return (pt in ("plastic", "die_casting") and c.name.lower().split(" (")[0] in ("cavity insert", "core insert")
            and any(str(n).startswith(UNSPLIT_NOTE) for n in des.get("notes") or []))


def make_jobs(part_id: int, d: dict, rev: dict, designs: list, tr: dict, only=None) -> list:
    """The parts to check: (des, part, force, source, strip, patch, R, title, shape, note, key, error) in page order.
    only(des, part) -> bool picks some of them (stage 80 R5: the preview of a large-blank concept checks one bottom shoe)."""
    basis = _basis(part_id, tr, rev)
    jobs = []
    for _, des in designs:
        pt = des.get("part_type", "")
        R = rules(pt)
        force, source = _force_n(tr, des, basis)
        if force <= 0:
            raise FeaError(f"{des['name']}: the tool cost has no clamp / press force to load the parts with.")
        outline, source = _split(tr, des, basis, R, force, source)
        R = dict(R, _outline_n=outline)
        patch = _patch_of(des)
        for c in targets(des, pt):
            if only is not None and not only(des, c):
                continue
            strip = _rests_on(des, c, R)
            title = f"{d['part_code']} rev {rev['rev']} · {c.name}"
            # owner 18 Dec 2026: forging dies keep their own Design rule (700 MPa EXAMPLE) - the steel limits (about yield / 3)
            # are for moulds and press tools; found by the flow check (finisher dies 1.2714 at 496 MPa passed before, failed at 370)
            lim_s, lim_from = (steel_limit(getattr(c, "material", "") or "", R) if pt != "forging"
                               else (float(R["fea_allow_stress_mpa"]), "Design rules fea_allow_stress_mpa (forging dies)"))
            Rc = dict(R, fea_allow_stress_mpa=lim_s, _steel=getattr(c, "material", "") or "", _limit_from=lim_from)
            if c.name.lower().startswith("b plate") and pt != "forging":
                # stage 80 R5 (owner 19 Dec 2026, "Bending only", sample diecast_low): the B plate is checked like the inserts.
                # Root cause: under the core insert its pocket floor moved 0.051 mm, of which only 0.018 mm was bending - the
                # rest is the plate squeezed evenly by the clamp force; a thicker B plate squeezes more, so 'B plate made
                # thicker' made the check worse and Fix until pass ended on a bigger mould base (+135 %).
                Rc["_bending_only"] = True
            sl = des.get("span_limit")
            if sl and c.name.lower().startswith("bottom shoe"):
                # stage 80 R5, large-blank concept (c) chosen by the user: the bottom shoe may bend span / shoe_bend_span_ratio
                # (EXAMPLE) when that is more than fea_max_deflection_mm; the stress limit stays
                Rc |= {"fea_max_deflection_mm": max(float(R["fea_max_deflection_mm"]), float(sl["limit_mm"])),
                       "_defl_from": sl["text"]}
            shape = note = key = err = None
            if _not_split(des, c, pt):
                # owner 2 Jan 2027 (option 1, Rear Cover): with core and cavity not split, the cavity insert keeps steel of the core
                # hanging on a thin bridge; the FEA bent that like a diving board (12.29 mm / 16,194 MPa). No numbers until split.
                jobs.append((des, c, force, source, strip, patch, Rc, title, None, None, ("not_split", des["key"], c.no),
                             FeaError(NOT_SPLIT)))
                continue
            try:
                nets = []
                shape, note = _fea_shape(c, R["fea_mesh_mm"] / 2, nets)
                if nets:
                    note = (note + f" {sum(nets)} openings close to each other are a net of webs: checked as designed.").strip()
                    Rc["_net_web"] = R["fea_mesh_mm"] / 2
                o, f_ = _parts_of(c, force, R)
                key = _same_key(c, shape, patch, strip, R) + (round(f_ / o, 4) if o else 0.0,)   # the same split only
            except FeaError as exc:
                err = exc
            jobs.append((des, c, force, source, strip, patch, Rc, title, shape, note, key, err))
    return jobs


def run_last_id(part_id: int, everything: bool = False, progress=None) -> int | None:
    """run() for a job in its own process (apart.py): only the last run's id comes back."""
    return ((run(part_id, progress, True) if everything else run(part_id, progress))["runs"] or [{}])[-1].get("id")


def open_lines(s: dict) -> list[tuple]:
    """(tool key, item) of the lines of summary() still to be calculated: never checked, changed since, or could not be checked and not
    accepted as a risk."""
    return [(t["key"], p["item"]) for t in s["tools"] for p in t["parts"]
            if not p.get("run") or p.get("out_of_date") or (p["run"].get("failed") and p["decision"].get("decision") != "risk")]


def run(part_id: int, progress=None, everything: bool = False) -> dict:
    """FEA of the load-carrying parts of every tool of the part; each result stored with its picture as soon as it is there. Only the
    lines still open are calculated (after a Stop: the rest; after a correction: the corrected parts); when none is open, or with
    everything=True, all of them.
    progress(pct, text) when it runs as a background job. Stage 77n: a part that cannot be checked is stored with its reason
    and the others are still checked; the check stops only when no part could be checked."""
    import time
    from . import register
    av = available()
    if not av["available"]:
        raise FeaError(av["message"])
    say = _Steady(progress)
    say(2, "Designing the tool(s)")
    d, rev, designs = register.tool_designs(part_id)
    tr = register.tool_trace(part_id)
    todo_keys = set() if everything else set(open_lines(summary(part_id)))
    jobs = make_jobs(part_id, d, rev, designs, tr, only=(lambda des, c: (des["key"], c.no) in todo_keys) if todo_keys else None)
    todo = len(jobs)
    slow = _too_slow_before({j[1].name for j in jobs})
    for j in jobs:
        n = slow.get(j[1].name)
        if n and not j[6].get("_net_web") and n * 0.5 >= MIN_RETRY_ELEMENTS:
            j[6]["_start_elements"] = n * 0.5
    # stage 77o: every different part is meshed and solved in its own worker, up to side_by_side() at a time; the results are
    # stored in page order as they come (the same part in another die is reused and scaled, as before)
    from concurrent.futures import ThreadPoolExecutor
    n_side = max(1, min(side_by_side(max((j[6]["fea_max_elements"] for j in jobs), default=250000)), todo or 1))
    _SIDE["n"] = n_side
    first = {}                     # key -> index of the job that solves it

    def solve(i):
        return _solve_one(jobs[i])

    at_once = f" ({n_side} parts at a time)" if n_side > 1 else _one_at_a_time(max((j[6]["fea_max_elements"] for j in jobs), default=250000))
    say(5, f"{jobs[0][0]['name']}: {jobs[0][1].name} - meshing (Gmsh) and solving (CalculiX), part 1 of {todo}{at_once}"
        if jobs else "Nothing to check")
    pool = ThreadPoolExecutor(max_workers=n_side, thread_name_prefix="fea")
    say.go(90 / max(1, todo), [_usual_s(j[1].name) for j in jobs])
    try:
        futures = {}
        for i, j in enumerate(jobs):
            if j[11] is None and j[10] not in first:
                first[j[10]] = i
                futures[i] = pool.submit(solve, i)
        done = 0
        out, errors, solved = [], [], {}
        for i in _as_ready(futures, jobs, first):
            des, c, force, source, strip, patch, R, title, shape, note, key, err = jobs[i]
            t0 = time.time()
            try:
                if err is not None:
                    raise err
                if first[key] == i:
                    res = futures[i].result()
                    solved[key] = (dict(res), f"{c.name} of {des['name']}")
                elif key in solved:
                    res = _scaled(solved[key][0], force, R, title, solved[key][1])
                else:                  # the first of the same part could not be checked: this one tries by itself
                    res = solve(i)
                    solved[key] = (dict(res), f"{c.name} of {des['name']}")
                res.pop("_raw", None)
                png = res.pop("png")
            except FeaError as exc:
                # stage 77n: stored with its reason; the next parts are still checked (before, the whole check stopped here)
                errors.append(f"{des['name']}: {c.name}: {exc}")
                res, png = {"ok": False, "failed": True, "error": str(exc), "force_n": round(force, 1),
                            "support": _support_text(strip), "seconds": round(time.time() - t0, 1)}, None
                if str(exc) == NOT_SPLIT:
                    res["not_split"] = True
            done += 1
            res |= {"load_source": source, "design_rev": int(des.get("design_rev") or 0),     # stage 78a: checked on this tool design
                    "line": line_of(des, c, R)}
            with db.engine().begin() as conn:
                rid = conn.execute(db.tool_fea_runs.insert().values(part_id=part_id, rev=rev["rev"], tool_key=des["key"], item=c.no, name=c.name,
                                                                    result=res, png=png, by=auth.username() or "local user")).inserted_primary_key[0]
                auth.log(conn, "part", part_id, "fea_run", {"tool": des["key"], "item": c.no, "ok": res["ok"]})
            out.append({"id": rid, "tool_key": des["key"], "tool": des["name"], "item": c.no, "name": c.name, "_i": i} | res)
            left = [j for k, j in enumerate(jobs) if k not in {x["_i"] for x in out}]
            say.part(done)
            if left:                                           # after the result is stored: a Stop keeps it
                say(5 + 90 * done / max(1, todo), f"{left[0][0]['name']}: {left[0][1].name} - meshing (Gmsh) and solving (CalculiX), "
                                                  f"part {done + 1} of {todo}{at_once}")
        out.sort(key=lambda x: x.pop("_i"))
    finally:
        say.end()
        pool.shutdown(wait=True, cancel_futures=True)
        _SIDE["n"] = 1
    if errors and len(errors) == len(out) and len(out) == _all_lines(designs):      # a few lines checked again: the others keep their results
        raise FeaError("No part could be checked. " + " | ".join(errors))
    return {"part_id": part_id, "rev": rev["rev"], "runs": out, "failed": len(errors)}


def _usual_s(name: str) -> float:
    """Seconds the last strength checks of this tool part took on this PC (300 when it was never checked)."""
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.tool_fea_runs.c.result).where(db.tool_fea_runs.c.name == name).order_by(db.tool_fea_runs.c.id.desc()).limit(3)).all()
    took = sorted(float(r[0].get("seconds") or 0) for r in rows if r[0] and not r[0].get("failed"))
    return max(5.0, took[len(took) // 2]) if took and took[len(took) // 2] else 300.0


class _Steady:
    """The progress of a check. 30 Dec 2026 (owner: "not able to see progress in %"): it moved only when a whole part was finished, so a
    part of 11 minutes stood at 35 % all the time. Between two parts it now goes on by the time the part took before, never past its share."""

    def __init__(self, progress):
        self._to, self._lock, self._stop, self._text = progress, threading.Lock(), threading.Event(), ""
        self._base, self._share, self._since, self._usual, self._thread = 5.0, 0.0, 0.0, [300.0], None

    def __call__(self, pct, text):
        self._text = text
        self._send(pct, text)

    def _send(self, pct, text):
        if self._to:
            with self._lock:
                self._to(pct, text)

    def go(self, share: float, usual: list) -> None:
        if not self._to or not usual:
            return
        self._share, self._usual, self._since = share, usual, time.time()
        self._thread = threading.Thread(target=self._tick, name="fea-progress", daemon=True)
        self._thread.start()

    def part(self, done: int) -> None:
        self._base, self._since = 5 + self._share * done, time.time()
        self._usual = self._usual[1:] or self._usual

    def now(self, s: float) -> float:
        u = self._usual[0]
        return self._base + self._share * (0.9 * s / u if s <= u else 0.98 - 0.08 * u / s)

    def _tick(self):
        while not self._stop.wait(3):
            s = time.time() - self._since
            if s > max(1800, 3 * self._usual[0]):
                continue                                       # far too long: it stands still again, so an output pack can end it
            try:
                self._send(self.now(s), f"{self._text}, {s / 60:.0f} min on this part" if s >= 60 else self._text)
            except Exception:  # noqa: BLE001 - Stop was pressed: the check itself is told at its next part
                return

    def end(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)


def _all_lines(designs: list) -> int:
    return sum(len(targets(des, des.get("part_type", ""))) for _, des in designs)


def _as_ready(futures: dict, jobs: list, first: dict):
    """The jobs in the order they can be stored: each solved part with the lines that take its result as soon as it is solved (before:
    page order, so a part solved early was lost when the check stopped during a long one before it)."""
    from concurrent.futures import as_completed
    same: dict = {}
    for i, j in enumerate(jobs):
        same.setdefault(first.get(j[10]) if j[11] is None else None, []).append(i)
    yield from same.pop(None, [])                              # no shape to check: only their reason is stored
    back = {f: i for i, f in futures.items()}
    for f in as_completed(back):
        yield from same[back[f]]


def _one_at_a_time(max_elements: float) -> str:
    """Why this PC checks one part at a time, when it is the memory (cores: nothing to say)."""
    free = _free_gb()
    if min(3, (os.cpu_count() or 2) // 2) < 2 or free is None or os.environ.get("DTC_FEA_PARALLEL", "").strip():
        return ""
    return f" (one part at a time: {free:.1f} GB memory free, two need {2 * (max_elements / 130000 + 0.5):.1f} GB)"


def latest(part_id: int, rev: str | None = None) -> dict:
    """{(tool key, item): latest stored run} of the revision (None = any)."""
    with db.engine().connect() as conn:
        q = select(db.tool_fea_runs.c.id, db.tool_fea_runs.c.rev, db.tool_fea_runs.c.tool_key, db.tool_fea_runs.c.item, db.tool_fea_runs.c.name,
                   db.tool_fea_runs.c.result, db.tool_fea_runs.c.by, db.tool_fea_runs.c.at).where(db.tool_fea_runs.c.part_id == part_id)
        if rev:
            q = q.where(db.tool_fea_runs.c.rev == rev)
        rows = conn.execute(q.order_by(db.tool_fea_runs.c.id)).mappings().all()
    return {(r["tool_key"], r["item"]): {"id": r["id"], "rev": r["rev"], "name": r["name"], "by": r["by"],
                                         "at": r["at"].isoformat(timespec="seconds") if r["at"] else None} | _true_note(dict(r["result"] or {})) for r in rows}


def picture(part_id: int, run_id: int) -> bytes:
    with db.engine().connect() as conn:
        r = conn.execute(select(db.tool_fea_runs.c.png).where((db.tool_fea_runs.c.id == run_id) & (db.tool_fea_runs.c.part_id == part_id))).first()
    if not r or not r[0]:
        raise FeaError("No such FEA run.")
    return r[0]


def summary(part_id: int) -> dict:
    """What the page shows: programs, rules, the parts to check per tool and their latest run on the current revision."""
    from . import fea_decisions, register
    d, rev, designs = register.tool_designs(part_id)
    design_rev = max((int(des.get("design_rev") or 0) for _, des in designs), default=0)
    runs = runs_now(part_id, rev["rev"], designs, design_rev)
    chosen = fea_decisions.of(part_id)
    try:                                    # stage 78b: a run made with another load (machine changed) is out of date
        tr, basis = register.tool_trace(part_id), None
        basis = _basis(part_id, tr, rev)
    except Exception:  # noqa: BLE001
        tr = None
    tools = []
    fix = False
    for _, des in designs:
        pt = des.get("part_type", "")
        R = rules(pt)
        parts = []
        for c in targets(des, pt):
            run = runs.get((des["key"], c.no))
            # stage 78a: a run made on an older tool design revision (before a correction) is out of date
            old = bool(run) and int(run.get("design_rev") or 0) != design_rev
            if run and not old and tr is not None and run.get("load_source"):
                try:
                    f_, s_ = _force_n(tr, des, basis)
                    old = _split(tr, des, basis, R, f_, s_)[1] != run["load_source"]
                except Exception:  # noqa: BLE001
                    pass
            line = {"item": c.no, "name": c.name, "run": run, "out_of_date": old, "decision": chosen.get(run["id"], {}) if run else {},
                    "can_correct": False}
            parts.append(line)
            if run and not old and not run.get("failed") and not run.get("ok") and (
                    (c.name.lower().startswith("bottom shoe") and pt == "sheet_metal")
                    or (c.name.lower().startswith("b plate") and pt in ("plastic", "die_casting") and des.get("ejector_box"))
                    or (c.name.lower().split(" (")[0] in ("cavity insert", "core insert") and pt in ("plastic", "die_casting")
                        and not run.get("ok_stress", True))):
                line["can_correct"] = True
                fix = fix or line["decision"].get("decision") != "risk"           # stage 78a (bottom shoe) / 78c (B plate; R3: an insert over its steel's stress - stronger steel)
        tools.append({"key": des["key"], "name": des["name"], "parts": parts, "design_rev": int(des.get("design_rev") or 0),
                      "rules": {k: R[k] for k, *_ in NUM}, "is_example": R["is_example"]})
    from . import die_support, mould_support
    hist = die_support.current(d.get("sheet_inputs"))["history"] or mould_support.current(d.get("tool_inputs"))["history"]
    return {"part_id": part_id, "rev": rev["rev"], "design_rev": design_rev, "programs": available(), "tools": tools,
            "last_job": last_job(part_id), "fix_offered": fix, "corrections": hist, "undecided": len(fea_decisions.undecided(tools)),
            "to_correct": sum(1 for t in tools for p in t["parts"] if p["can_correct"] and p["decision"].get("decision") == "correct")}


def last_job(part_id: int) -> dict | None:
    """Stage 77l: the strength check running now or the reason the last one stopped, for the FEA tab - from the job kept in
    memory, else from the newest output pack whose FEA output failed (a restart forgets jobs, not packs)."""
    from . import sim_jobs
    j = max(filter(None, (sim_jobs.latest(part_id, k) for k in ("fea", "fea_fix"))), key=lambda x: x["created"], default=None)
    if j and j["status"] in ("queued", "running", "failed", "stopped"):
        return {"id": j["id"], "kind": j["kind"], "status": j["status"], "pct": j.get("pct") or 0, "text": j.get("text") or "", "error": j.get("error") or "",
                "source": "job"}
    if j:
        return None                     # the newest check finished: its results are in the table
    try:
        from . import output_pack
        newest_run = max((r.get("at") or "" for r in latest(part_id).values()), default="")
        for p in output_pack.packs(part_id)[:1]:
            for it in p.get("items") or []:
                if it.get("kind") == "job" and it.get("path") == "fea" and it.get("status") == "failed":
                    if newest_run and newest_run > _iso(p.get("finished_at") or p.get("started_at") or p.get("created_at")):
                        return None     # stage 77o: a check ran after the pack stopped - its results are in the table
                    return {"status": "failed", "pct": 0, "text": "", "error": it.get("reason") or "", "source": f"output pack {p.get('rev')}"}
                if it.get("kind") == "job" and it.get("path") == "fea" and it.get("status") == "running" and p.get("status") == "running":
                    # stage 77m: a pack makes its FEA in its own process, so the job is not in this one
                    return {"status": "running", "pct": it.get("pct") or 0, "text": f"made by output pack {p.get('rev')}" + (f": {it['text']}" if it.get("text") else ""),
                            "error": "", "source": f"output pack {p.get('rev')}"}
    except Exception:  # noqa: BLE001 - the tab still shows the table
        return None
    return None


def _iso(v) -> str:
    """A pack time as 'YYYY-MM-DDTHH:MM:SS' to compare with a run's time ('' = not known)."""
    if not v:
        return ""
    return (v.isoformat(timespec="seconds") if hasattr(v, "isoformat") else str(v)).replace(" ", "T")[:19]


def facts(part_id: int, rev: str, des: dict) -> dict:
    """For the toolmaker review: parts to check, parts checked on this revision, parts over a limit."""
    try:
        want = targets(des, des.get("part_type", ""))
    except FeaError:
        return {"fea_targets": 0.0, "fea_checked": 0.0, "fea_bad": 0.0}
    runs = latest(part_id, rev)
    got = [runs[(des["key"], c.no)] for c in want if (des["key"], c.no) in runs and not runs[(des["key"], c.no)].get("failed")]
    return {"fea_targets": float(len(want)), "fea_checked": float(len(got)), "fea_bad": float(sum(1 for r in got if not r.get("ok")))}
