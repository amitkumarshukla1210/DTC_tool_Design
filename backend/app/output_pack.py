"""Output packs (roadmap stage 66): every output of a part in one ZIP, made in the background, saved with revisions.

One click on a part (part panel → Output packs, or the Output packs page) makes pack Rev.00: the simulation and FEA jobs of
the part's tool type, then every download of the part (tool design pack, 2D drawings, 3D, strip layout, simulation reports
and videos, FEA, tool / RM / part cost of all countries, BOM, PO pack …), each saved in the database (files + output_packs),
and one ZIP of all of them with an index. It runs in the app, not in the browser: close the part window or the page and it
goes on; open the part again and the progress (0-100 %) is there. Stop ends it after the output being made.

After the first pack, every saved change of the part starts the next revision by itself (Rev.01, Rev.02 …) once the part
has not changed for AUTO_DELAY_S seconds (auto, switch off per part). Every revision stays downloadable (each file and
the ZIP). A pack that was running when the app stopped is started again when the app starts.

The packs run one at a time, in this order (stage 77j): a pack you moved to the front ("Make this pack next", newest press
first), then the packs a person asked for, then the automatic revisions; oldest first within each. The same order holds
after a restart. A waiting pack says where it is in the line and which pack is being made now.

The pack makes its files through the app's own download addresses, logged in as the user who started it (a short service
session), so permissions and tool groups apply as everywhere; a download that does not apply to the part (e.g. a strip
layout for a mould) is listed as "not applicable" with the reason.
"""

from __future__ import annotations

from . import timing  # noqa: E402 - speed work: seconds per step (no result changes)

import copy
import io
import json
import os
import re
import threading
import time
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy import select

from . import projects_db as db

AUTO_DELAY_S = float(os.environ.get("DTC_PACK_DELAY_S", "120"))     # auto: start after the part has not changed this long
WATCH_S = float(os.environ.get("DTC_PACK_WATCH_S", "30"))           # how often the auto watcher looks
JOB_TIMEOUT_S = 3600                  # a simulation / FEA that says nothing new for this long is ended
ITEM_MAX_S = float(os.environ.get("DTC_PACK_ITEM_MAX_S", "1800"))     # an output that is not ready after this is left out
STOP_WAIT_S = 20                      # Stop: the output being made may finish within this, then the pack is ended
# Tables the pack's own jobs write (simulation and FEA runs): not a change of the part for the auto start.
JOB_TABLES = {"sim_runs", "tool_fea_runs", "fin_fea_part_runs", "fin_fea_runs"}
MOULDS = {"plastic", "die_casting", "foundry", "eps", "blow"}

# Columns of the output table (and folders of the ZIP), in order
GROUPS = [("design", "Tool design pack"), ("2d", "2D drawings (PDF, DXF)"), ("3d", "3D (STEP, STL, viewer)"),
          ("strip", "Strip layout"), ("sim", "Simulation"), ("fea", "FEA"), ("tool_cost", "Tool cost – all countries"),
          ("rm", "Tool breakdown & raw material"), ("part_cost", "Part cost – all countries"), ("po", "PO pack & production")]
GROUP_LABEL = dict(GROUPS)


def _get(group, path, label, weight=1.0):
    return {"group": group, "kind": "get", "path": path, "label": label, "weight": weight}


def _job(group, path, label, body=None, weight=8.0):
    return {"group": group, "kind": "job", "path": path, "label": label, "body": body or {}, "weight": weight}


COSTS = [_get("tool_cost", "tool-cost/export.xlsx", "Tool cost (Excel)"), _get("tool_cost", "tool-cost/export.pdf", "Tool cost (PDF)"),
         _get("tool_cost", "country-comparison/export.xlsx", "All countries: part and tool landed (Excel)"),
         _get("tool_cost", "country-comparison/export.pdf", "All countries: part and tool landed (PDF)"),
         _get("rm", "rm-cost/export.xlsx", "RM cost (Excel)"), _get("rm", "rm-cost/export.pdf", "RM cost (PDF)"),
         _get("part_cost", "piece-cost/export.xlsx", "Part cost (Excel)"), _get("part_cost", "piece-cost/export.pdf", "Part cost (PDF)"),
         _get("part_cost", "part-costing.pdf", "Part costing report – should-cost (PDF)"),
         _get("part_cost", "vs-country/export.xlsx", "Part / tool / RM cost by country, line by line (Excel)"),
         _get("part_cost", "vs-country/export.pdf", "Part / tool / RM cost by country, line by line (PDF)")]
PART_2D = [_get("2d", "drawing.pdf", "Part drawing (PDF)"), _get("2d", "drawing.dxf", "Part drawing (DXF)")]
# stage 79 (R4, owner's decision 6): what the part 3D correction rules do not change, for the CAD team
CAD_LIST = [_get("sim", "part-fix/cad.pdf", "List for CAD: part problems the rules do not change (PDF)"),
            _get("sim", "part-fix/cad.xlsx", "List for CAD: part problems the rules do not change (Excel)")]

CATALOGUE = {
    "mould": [_job("sim", "flow-simulation", "Flow simulation", {"gate_from": "design", "video": True}),
              _job("fea", "fea", "FEA of the tool parts", weight=10.0),
              _get("design", "tool-design.zip", "Tool design release pack (ZIP)", 3),
              _get("design", "tool-design.pdf", "Tool design drawing set (PDF)", 2), _get("design", "tool-design.png", "Tool picture (PNG)"),
              _get("2d", "tool-drawing.pdf", "Tool drawing (PDF)"), _get("2d", "tool-drawing.dxf", "Tool drawing (DXF)"), *PART_2D,
              _get("3d", "tool-design.step", "3D tool (STEP)", 2), _get("3d", "tool-design.stl", "3D tool (STL)", 2),
              _get("3d", "tool-design.html", "3D viewer (HTML)", 2),
              _get("3d", "shot.step", "Shot 3D: parts of every cavity + sprue, runner, gates, overflows / risers (STEP)", 2),
              _get("sim", "simulation/report.pdf", "Simulation report (PDF)", 2), _get("sim", "simulation/video", "Simulation video", 2),
              _get("sim", "process-parameters.pdf", "Process parameters, first trial (PDF)"), *CAD_LIST,
              _get("sim", "process-parameters.xlsx", "Process parameters, first trial (Excel)"),
              {"group": "sim", "kind": "runs", "label": "Saved simulation runs (PDF, video)", "weight": 1.0},
              {"group": "fea", "kind": "fea", "path": "fea", "label": "FEA results (Excel, pictures)", "weight": 1.0},
              *COSTS, _get("po", "po-pack.zip", "PO pack (ZIP)", 2), _get("po", "production-data.xlsx", "Production data (Excel)"),
              _get("po", "drawing-data.xlsx", "Drawing data (Excel)")],
    "sheet_metal": [_job("fea", "fea", "FEA of the die parts", weight=10.0),
                    _get("design", "sheet-layout/tool-pack.pdf", "Die design pack (PDF)", 2),
                    _get("design", "tool-design.zip", "Tool design release pack (ZIP)", 3), _get("design", "tool-design.pdf", "Die drawing set (PDF)", 2),
                    _get("2d", "tool-drawing.pdf", "Tool drawing (PDF)"), _get("2d", "tool-drawing.dxf", "Tool drawing (DXF)"), *PART_2D,
                    _get("3d", "tool-design.step", "3D die (STEP)", 2), _get("3d", "tool-design.stl", "3D die (STL)", 2),
                    _get("3d", "tool-design.html", "3D viewer (HTML)", 2),
                    _get("strip", "sheet-layout/strip.dxf", "Strip layout (DXF)"), _get("strip", "sheet-layout/blank.dxf", "Developed blank (DXF)"),
                    _get("strip", "stage-drawings/all.pdf", "Stage drawings with inspection sheets (PDF)", 2),
                    _get("strip", "stage-drawings/all.zip", "Stage drawings: 3D STEP, DXF, PDF of every stage (ZIP)", 3),
                    _get("sim", "forming-simulation.pdf", "Forming simulation (PDF)", 2), _get("sim", "forming-simulation.video", "Forming simulation video", 2),
                    *CAD_LIST,
                    {"group": "fea", "kind": "fea", "path": "fea", "label": "FEA results (Excel, pictures)", "weight": 1.0},
                    *COSTS, _get("po", "po-pack.zip", "PO pack (ZIP)", 2), _get("po", "production-data.xlsx", "Production data (Excel)"),
                    _get("po", "drawing-data.xlsx", "Drawing data (Excel)")],
    "fin": [_job("fea", "fin-fea", "FEA of the fin die at the full press capacity", weight=10.0),
            _job("sim", "fin-sim", "Fin simulation (collar forming FEA, strip video)", weight=10.0),
            _get("design", "fin-design/all.zip", "Fin die release pack (ZIP)", 3), _get("design", "fin-design/po-pack.pdf", "Fin die PO pack (PDF)", 2),
            _get("2d", "fin-design/drawings.pdf", "All die part drawings (PDF)", 2), _get("2d", "fin-design/drawings-dxf.zip", "Die part drawings (DXF, ZIP)", 2),
            _get("2d", "fin-design/fin.pdf", "Fin drawing (PDF)"), _get("2d", "fin-design/fin.dxf", "Fin drawing (DXF)"),
            _get("3d", "fin-design/die.step", "3D fin die (STEP)", 2), _get("3d", "fin-design/die.stl", "3D fin die (STL)", 2),
            _get("3d", "fin-design/viewer.html", "3D viewer (HTML)", 2), _get("3d", "fin-design/fin.step", "Fin (STEP)"),
            _get("strip", "fin-design/strip.pdf", "Strip layout (PDF)"), _get("strip", "fin-design/strip.dxf", "Strip layout (DXF)"),
            {"group": "sim", "kind": "runs", "label": "Saved simulation runs (PDF, video)", "weight": 1.0},
            {"group": "fea", "kind": "fea", "path": "fin-fea", "label": "FEA results (Excel)", "weight": 1.0},
            _get("rm", "fin-design/bom.xlsx", "Fin die BOM (Excel)"), *COSTS],
    "machined": [*PART_2D, _get("design", "tool-design.zip", "Fixture release pack (ZIP)", 2),
                 _get("3d", "tool-design.step", "3D fixture (STEP)", 2), *COSTS,
                 _get("po", "production-data.xlsx", "Production data (Excel)"), _get("po", "drawing-data.xlsx", "Drawing data (Excel)")],
    "forging": [_job("fea", "fea", "FEA of the finisher dies", weight=10.0),                       # stage 71a cost, 71b die design
                _get("design", "tool-design.zip", "Forging die release pack (ZIP)", 3), _get("design", "tool-design.png", "Finisher die picture (PNG)"),
                _get("2d", "forging/drawing.pdf", "Forging drawing (PDF)"), _get("2d", "forging/sequence.pdf", "Forging sequence (PDF)"), *PART_2D,
                _get("3d", "tool-design.step", "3D finisher die (STEP)", 2), _get("3d", "tool-design.stl", "3D finisher die (STL)", 2),
                _get("3d", "tool-design.html", "3D viewer (HTML)", 2),
                _get("sim", "forging/fill.pdf", "Fill check (PDF)"), _get("sim", "forging/fill.video", "Fill check video", 2), *CAD_LIST,
                {"group": "fea", "kind": "fea", "path": "fea", "label": "FEA results (Excel, pictures)", "weight": 1.0},
                *COSTS, _get("po", "po-pack.zip", "PO pack (ZIP)", 2), _get("po", "production-data.xlsx", "Production data (Excel)"),
                _get("po", "drawing-data.xlsx", "Drawing data (Excel)")],
    "assembly": [_get("design", "fixtures/pack.zip", "Fixture release pack: 3D, drawings, BOM per station (ZIP)", 3),   # stage 72b
                 _get("rm", "fixtures/bom.xlsx", "Fixture BOM and cost (Excel)"),
                 _get("part_cost", "part-costing.pdf", "Assembly costing report – landed cost (PDF)"),
                 _get("part_cost", "piece-cost/export.xlsx", "Assembly cost (Excel)")],
}

_LOCK = threading.Lock()
_QUEUE: list[int] = []                 # pack ids waiting, first = next
_STOP: set[int] = set()
_WORKER: threading.Thread | None = None
_WATCHER: threading.Thread | None = None
_PENDING: dict[int, tuple[str, float]] = {}   # auto: part id → (state seen, since)
_WAKE = threading.Event()
_STOP_FLAG: Path | None = None         # in a pack's own process: the file the app makes when you press Stop (stage 77m)


class PackError(Exception):
    pass


def rev_label(n: int) -> str:
    return f"Rev.{n:02d}"


def part_type(part_id: int) -> str:
    from . import register, register_setup
    d = register.part_detail(part_id, with_rm=False)
    if d.get("is_assembly"):                        # stage 72b: assemblies have a pack of their own (costing + fixtures)
        return "assembly"
    proc = register_setup.processes().get(d.get("process") or "")
    return (proc or {}).get("part_type") or ""


def catalogue(pt: str) -> list[dict]:
    key = "mould" if pt in MOULDS else pt
    return [dict(x) for x in CATALOGUE.get(key, [*PART_2D, *COSTS])]


def columns(pt: str | None = None) -> list[dict]:
    used = {x["group"] for x in catalogue(pt)} if pt else {g for g, _ in GROUPS}
    return [{"key": g, "label": lab} for g, lab in GROUPS if g in used]


# ---------------------------------------------------------------- state ----------

def _states(part_id: int) -> tuple[dict, str, str]:
    """(state groups, full hash, auto hash without the pack's own job tables)."""
    from . import saved_files
    st = saved_files.part_state(part_id)
    return st, saved_files.state_hash(st), saved_files.state_hash({k: v for k, v in st.items() if k not in JOB_TABLES})


def _same_auto(latest: dict, st: dict, auto_h: str) -> bool:
    """The part's own data (without the pack's job tables) is as at the latest pack: software / master data alone do not
    count (stage 74c; packs made before keep their old hash, so their stored state is compared)."""
    from . import saved_files
    return latest.get("auto_hash") == auto_h or saved_files.same_data(latest.get("state"), st, JOB_TABLES)


def blocked_items(pack: dict) -> list:
    """Files the pack could not make because a failed check waited for a decision. Such a pack is not complete: a decision (Go with
    risk) is a record, not a change of the part's data, so the data alone would say "nothing changed" for ever."""
    return [it for it in pack.get("items") or [] if it.get("status") == "n/a" and str(it.get("reason") or "").startswith("Blocked:")]


def _decided(part_id: int, pack: dict) -> bool:
    """The checks blocked files of this pack to its end, and block nothing now. (A pack that ended with open checks is not made again
    by itself: that could go round for ever.)"""
    if pack["status"] != "done" or not blocked_items(pack) or not (pack.get("gate") or {}).get("blocked"):
        return False
    from . import step_revs
    return not step_revs.gate(part_id, user="output pack")["blocked"]


def person(who: str | None) -> str:
    """The name of the person behind a user name ("admin1" -> "Pat Kumar"), else as stored (owner, 2 Jan 2027: "the output pack
    shows your name, not admin1"). Packs made before kept the user name: they show the name too."""
    who = who or ""
    if not who:
        return who
    with db.engine().connect() as conn:
        n = conn.execute(select(db.users.c.name).where(db.users.c.username == who)).scalar()
    return (n or "").strip() or who


def _row(r) -> dict:
    d = dict(r)
    for k in ("created_at", "started_at", "finished_at"):
        if d.get(k):
            d[k] = d[k].isoformat(timespec="seconds")
    d["rev"] = rev_label(d["rev_no"])
    d["items"] = d.get("items") or []
    if "created_by" in d:
        d["created_by"] = person(d["created_by"])
    return d


def _order_key(row) -> tuple:
    """Stage 77j: which waiting pack runs first - moved to the front (newest press first), then asked for by a person, then
    automatic revisions; oldest first within each."""
    return (-(row.get("priority") or 0), bool(row.get("auto")), row["id"])


def line(groups=None) -> dict:
    """The packs being made now and the waiting ones in the order they will run (stage 77j). Part codes of parts outside
    the user's tool groups are not shown (groups = scope.groups())."""
    from . import scope
    c = db.output_packs.c
    with db.engine().connect() as conn:
        rows = [dict(r) for r in conn.execute(
            select(c.id, c.part_id, c.rev_no, c.status, c.progress, c.step, c.auto, c.priority, db.parts.c.part_code)
            .join(db.parts, db.parts.c.id == c.part_id).where(c.status.in_(("queued", "running")))).mappings()]
        for r in rows:
            r["rev"] = rev_label(r["rev_no"])
            if not scope.part_ok(conn, r["part_id"], groups):
                r["part_code"] = "another part"
    running = sorted((r for r in rows if r["status"] == "running"), key=lambda r: r["id"])
    waiting = sorted((r for r in rows if r["status"] == "queued"), key=_order_key)
    return {"running": running, "waiting": waiting}


def _line_text(pack_id: int, ln: dict) -> tuple[int | None, str]:
    """(place in the line, 1 = next; the words the page shows) of a waiting pack."""
    ids = [r["id"] for r in ln["waiting"]]
    if pack_id not in ids:
        return None, ""
    place = ids.index(pack_id) + 1
    now = "; ".join(f"{r['part_code']} {r['rev']} ({round(r['progress'] or 0)} %)" for r in ln["running"])
    before = place - 1
    if before:
        text = f"Waiting in line: {before} pack{'s' if before > 1 else ''} before this one"
    else:
        text = "Next in line"
    text += f". Now making {now}." if now else ": starts in a moment."
    return place, text


def _with_line(d: dict, ln: dict) -> dict:
    if d.get("status") == "queued":
        d["place"], d["line_text"] = _line_text(d["id"], ln)
    return d


def _public(d: dict) -> dict:
    out = {k: v for k, v in d.items() if k not in ("state",)}
    by = {}
    for i, it in enumerate(out["items"]):
        it = dict(it)
        it["n"] = i
        it.pop("body", None)
        by.setdefault(it["group"], []).append(it)
    out["groups"] = by
    return out


def packs(part_id: int) -> list[dict]:
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.output_packs).where(db.output_packs.c.part_id == part_id)
                            .order_by(db.output_packs.c.rev_no.desc())).mappings().all()
    return [_row(r) for r in rows]


def get_pack(part_id: int, pack_id: int) -> dict:
    with db.engine().connect() as conn:
        r = conn.execute(select(db.output_packs).where((db.output_packs.c.id == pack_id) & (db.output_packs.c.part_id == part_id))).mappings().first()
    if not r:
        raise PackError("No such output pack.")
    return _row(r)


def auto_on(part_id: int) -> bool:
    with db.engine().connect() as conn:
        r = conn.execute(select(db.output_pack_auto.c.enabled).where(db.output_pack_auto.c.part_id == part_id)).first()
    return bool(r and r[0])


def set_auto(part_id: int, enabled: bool) -> dict:
    with db.engine().begin() as conn:
        conn.execute(db.output_pack_auto.delete().where(db.output_pack_auto.c.part_id == part_id))
        conn.execute(db.output_pack_auto.insert().values(part_id=part_id, enabled=bool(enabled)))
    _PENDING.pop(part_id, None)
    return overview(part_id)


def overview(part_id: int) -> dict:
    """What the part panel shows: the columns, every revision (newest first), auto on / off, out of date."""
    from . import scope
    pt = part_type(part_id)
    ln = line(scope.groups())
    ps = [_with_line(p, ln) for p in packs(part_id)]
    st, _full, auto_h = _states(part_id)
    latest = ps[0] if ps else None
    out_of_date = bool(latest and latest["status"] in ("done", "failed", "stopped") and not _same_auto(latest, st, auto_h))
    waiting = _PENDING.get(part_id)
    return {"part_id": part_id, "part_type": pt, "columns": columns(pt), "auto": auto_on(part_id), "out_of_date": out_of_date,
            "auto_in_s": max(0, round(AUTO_DELAY_S - (time.time() - waiting[1]))) if waiting and auto_on(part_id) else None,
            "packs": [_public(p) for p in ps],
            "catalogue": [{"group": x["group"], "label": x["label"], "kind": x["kind"]} for x in catalogue(pt)],
            "steps_files": _safe_step_files(part_id, pt)}


def _safe_step_files(part_id: int, pt: str) -> dict:
    try:
        return step_files(part_id, pt)
    except Exception:  # noqa: BLE001 - the pages stay as they were when the steps cannot be read
        return {}


# ---------------------------------------------------------------- files from the steps ----------
# Owner, 2 Jan 2027, rule 3: "as i completed process step output and file should have data". The Files tab, the Output pack page and the
# Output packs page said "not checked yet · Make the output pack" / "not made yet" / "..." although Simulation 2, the Tool BOM and the
# tool cost were done: they only knew the files of a made pack. Now each output shows its file as soon as the step that makes it has
# its result: ready when that step is done (Pass, OK or Go with risk), "waits for your decision" while its decision table is open. The
# pack puts these same files in its ZIP (it takes the simulation and FEA results from the steps and runs nothing again).

def source_step(item: dict) -> str | None:
    """The step whose result an output is made from; "" = the part itself (always there); None = made by the pack only."""
    path, g, kind = item.get("path") or "", item["group"], item["kind"]
    if path in ("drawing.pdf", "drawing.dxf"):
        return ""
    if path.startswith(("simulation/", "part-fix/", "forming-simulation", "forging/fill")):
        return "sim1"
    if kind == "runs" or path in ("flow-simulation", "shot.step", "fin-sim") or path.startswith("process-parameters"):
        return "sim2"
    if g == "fea":
        return "fea"
    if g in ("design", "2d", "3d"):
        return "tool_design"
    if g == "strip":
        return "stage_drawings" if path.startswith("stage-drawings") else "strip_layout"
    if g == "tool_cost":
        return "tool_cost"
    if g == "rm":
        return "gross_weight"
    if g == "part_cost":
        return "part_cost"                     # its own step (owner, 2 Jan 2027), made from the tool cost and the gross weight
    return None


_EXT = {"simulation/video": "mp4", "forming-simulation.video": "mp4", "forging/fill.video": "mp4"}


def step_files(part_id: int, pt: str | None = None, keep: dict | None = None) -> dict:
    """{output label: {step, step_label, rev, state (ready | decide), files: [{filename, url, label}], note}} from the stored step results."""
    from . import step_decide, step_revs
    pt = pt if pt is not None else part_type(part_id)
    rows = step_revs._rows(part_id)
    last = {k: h[-1] for k, h in rows.items() if h and not k.startswith("_")}
    decided = step_decide.current(part_id, last)
    with db.engine().connect() as conn:
        risky = {(r["step"], r["step_rev_id"]) for r in conn.execute(select(db.risk_acceptances.c.step, db.risk_acceptances.c.step_rev_id).where(
            (db.risk_acceptances.c.part_id == part_id) & db.risk_acceptances.c.closed_at.is_(None))).mappings()}

    pc = None

    def state(k: str) -> str | None:
        nonlocal pc
        if k == "part_cost":                   # Part costing: done when its saved part cost is up to date (step_revs.part_cost_state)
            pc = pc or step_revs.part_cost_state(part_id)
            return "ready" if pc["state"] == "Pass" else None
        r = last.get(k)
        if not r or r["result"] in ("Not run", "N/A"):
            return None
        if r["result"] == "Pass":
            return "ready"
        d = decided.get(k)
        if (d and d["closed"]) or (k, r["id"]) in risky:
            return "ready"
        return "decide"

    # a mould with no tool design yet: its tool cost and gross weight are an estimate (no tick, no files), as on the step list
    td = state("tool_design") if "tool_design" in last else None if step_revs.part_type(part_id) in step_revs.MOULD_TYPES else "ready"
    from .step_runner import RUNNABLE
    waits = {}                                         # rule 1: steps go one by one, so a step after an undecided one has no files yet
    undecided = False
    for k in RUNNABLE:
        waits[k] = undecided
        if state(k) == "decide":
            undecided = True
    if keep is not None:                               # step_downloads: the same states for the step list
        keep.update(state=state, waits=waits, td=td, last=last)
    base = f"/api/parts/{part_id}/"
    out = {}
    for x in catalogue(pt):
        k = source_step(x)
        if k is None:
            continue
        st = "ready" if k == "" else state(k)
        if k in ("tool_cost", "gross_weight") and st == "ready" and td != "ready":
            st = None                                  # an estimate until the tool design is done: no file yet (no early tick)
        if st and k and (waits.get(k) or (k == "part_cost" and any(waits.get(x) or state(x) == "decide" for x in ("tool_cost", "gross_weight")))):
            st = None
        if not st:
            continue
        r = last.get(k) or {}
        files = []
        if x["kind"] == "get":
            name = x["path"].replace("/", "_")
            if x["path"] in _EXT:
                name = f"{x['path'].split('/')[0].split('.')[0]}.{_EXT[x['path']]}"
            files = [{"filename": name, "url": base + x["path"], "label": x["label"]}]
        elif x["kind"] == "runs":
            run = (r.get("source") or {}).get("sim_run") or (r.get("numbers") or {}).get("run_id")
            if run:
                files = [{"filename": f"simulation_run_{run}.pdf", "url": f"{base}sim-runs/{run}/pdf", "label": "Simulation 2 report"},
                         {"filename": f"simulation_run_{run}.mp4", "url": f"{base}sim-runs/{run}/video", "label": "Simulation 2 video"}]
        elif x["kind"] == "fea" and r:
            files = [{"filename": f"FEA_Rev{r['rev']:02d}.pdf", "url": f"{base}steps/fea/{r['rev']}/report.pdf", "label": "FEA result"}]
        label = step_revs.LABEL.get(k, "Part costing" if k == "part_cost" else "Input data") if k else "Input data"
        rev = f"Rev.{r['rev']:02d}" if r else f"Rev.{pc['version'] - 1:02d}" if k == "part_cost" and pc else ""
        out[x["label"]] = {"step": k or "input", "step_label": label, "rev": rev, "state": st, "files": files,
                           "note": f"from {label} {rev}".strip() if st == "ready" else f"made by {label} {rev}: waits for your decision (box 4)"}
    return out


def step_downloads(part_id: int) -> dict:
    """Owner, 2 Jan 2027: "in process step, after done green tick, I should be able to [download] from there: all file, video, pdf,
    step and cad file, excel which are applicable for the process step". {step: [{label, filename, url, kind}]} for each step that is
    done (the files of rule 3, plus the step's own report, the design analysis PDF and the tool BOM); nothing for a step without a tick."""
    from . import step_revs
    keep: dict = {}
    made = step_files(part_id, keep=keep)
    state, waits, td, last = keep["state"], keep["waits"], keep["td"], keep["last"]
    base = f"/api/parts/{part_id}/"
    out: dict = {}

    def add(k, label, filename, url):
        if url not in {f["url"] for f in out.setdefault(k, [])}:
            out[k].append({"label": label, "filename": filename, "url": url, "kind": filename.rsplit(".", 1)[-1].upper()})

    def done(k) -> bool:
        if k in ("tool_cost", "gross_weight") and td != "ready":
            return False                                   # an estimate until the tool design is done: no tick, no files
        if state(k) != "ready" or waits.get(k):
            return False
        order = list(step_revs.ORDER)                      # rule 1: nothing after a step that still waits for a decision
        return not any(state(x) == "decide" for x in order[:order.index(k)]) if k in order else True

    for k, r in last.items():                          # the step's own report of its latest revision
        if k in step_revs.LABEL and k != "output" and done(k):
            add(k, f"{step_revs.LABEL[k]} Rev.{r['rev']:02d} report (PDF)", f"{k}_Rev{r['rev']:02d}_report.pdf",
                f"{base}steps/{k}/{r['rev']}/report.pdf")
    if done("design_analysis"):
        add("design_analysis", "Design analysis (PDF)", "design_analysis.pdf", base + "design-analysis.pdf")
    if done("tool_bom"):
        add("tool_bom", "Tool BOM (Excel)", "tool_bom.xlsx", base + "tool-bom.xlsx")
        add("tool_bom", "Tool BOM (PDF)", "tool_bom.pdf", base + "tool-bom.pdf")
    for label, it in made.items():
        if it["state"] == "ready" and it["step"] != "input":
            for f in it["files"]:
                add(it["step"], f.get("label") or label, f["filename"], f["url"])
    return {k: v for k, v in out.items() if v}


# ---------------------------------------------------------------- start / stop ----------

def start(part_id: int, user: dict | None, auto: bool = False, force: bool = False) -> dict:
    """Queue the next revision of the part's output pack (the latest one is returned when it is still running or queued,
    or already done on the same data, unless force)."""
    from . import saved_files
    pt = part_type(part_id)
    st, full, auto_h = _states(part_id)
    ps = packs(part_id)
    latest = ps[0] if ps else None
    if latest and latest["status"] in ("queued", "running"):
        return _public(latest)
    if latest and not force and latest["status"] == "done" and _same_auto(latest, st, auto_h) and not blocked_items(latest):
        return _public(latest)
    g = _gate(part_id, pt)                  # stage 78b: a failed check without Go with risk blocks the pack (step_revs.Blocked)
    items = [dict(x, status="waiting") for x in catalogue(pt)]
    d = _detail(part_id)
    with db.engine().begin() as conn:
        res = conn.execute(db.output_packs.insert().values(
            part_id=part_id, rev_no=(latest["rev_no"] + 1) if latest else 0, status="queued", progress=0.0, step="Waiting to start",
            items=items, state=st, state_hash=full, auto_hash=auto_h, design_stage=d.get("status") or "",
            changed=saved_files.what_changed(latest.get("state") if latest else None, st) if latest else "first pack",
            auto=bool(auto), part_type=pt, user_id=(user or {}).get("id"), gate=g, steps=_step_revs(part_id),
            created_by=(user or {}).get("name") or (user or {}).get("username") or "local user"))
        pid = res.inserted_primary_key[0]
        if not auto:                            # your click switches auto on for this part (switch it off on the panel)
            conn.execute(db.output_pack_auto.delete().where(db.output_pack_auto.c.part_id == part_id))
            conn.execute(db.output_pack_auto.insert().values(part_id=part_id, enabled=True))
    _PENDING.pop(part_id, None)
    with _LOCK:
        _QUEUE.append(pid)
    _ensure_threads()
    _WAKE.set()
    return _public(get_pack(part_id, pid))


def _gate(part_id: int, pt: str) -> dict | None:
    """Stage 78b: the gate of the step revisions (raises step_revs.Blocked); assemblies and fin dies have no such checks."""
    if pt in ("assembly", "fin"):
        return None
    from . import step_revs
    return step_revs.require(part_id)


def _step_revs(part_id: int) -> dict:
    """Set revision (owner's decision 5): {step: its latest revision and result} this pack is made from."""
    from . import step_revs
    try:
        rows = step_revs._rows(part_id)
    except Exception:  # noqa: BLE001
        return {}
    return {k: {"rev": h[-1]["rev"], "result": h[-1]["result"]} for k, h in rows.items() if h}


def stop(part_id: int, pack_id: int) -> dict:
    p = get_pack(part_id, pack_id)
    if p["status"] in ("queued", "running"):
        with _LOCK:
            if pack_id in _QUEUE:
                _QUEUE.remove(pack_id)
                _update(pack_id, status="stopped", step="Stopped before it started", finished_at=datetime.utcnow())
            else:
                _STOP.add(pack_id)
    return _public(get_pack(part_id, pack_id))


def make_next(part_id: int, pack_id: int) -> dict:
    """Stage 77j: a waiting pack runs next, right after the one being made now (the newest press goes first)."""
    p = get_pack(part_id, pack_id)
    if p["status"] != "queued":
        raise PackError(f"{p['rev']} is {p['status']}: only a waiting pack can be moved to the front of the line.")
    _update(pack_id, priority=time.time_ns() // 1_000_000)
    with _LOCK:
        if pack_id not in _QUEUE:           # waiting in the database but not in the line (e.g. the line was lost): put it back
            _QUEUE.append(pack_id)
    _ensure_threads()
    _WAKE.set()
    return _public(_with_line(get_pack(part_id, pack_id), line()))


def _detail(part_id: int) -> dict:
    from . import register
    return register.part_detail(part_id, with_rm=False)


def _update(pack_id: int, **values) -> None:
    with db.engine().begin() as conn:
        conn.execute(db.output_packs.update().where(db.output_packs.c.id == pack_id).values(**values))


# ---------------------------------------------------------------- the worker ----------

def _ensure_threads() -> None:
    global _WORKER, _WATCHER
    with _LOCK:
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_work_loop, name="output-packs", daemon=True)
            _WORKER.start()
        if _WATCHER is None or not _WATCHER.is_alive():
            _WATCHER = threading.Thread(target=_watch_loop, name="output-pack-auto", daemon=True)
            _WATCHER.start()


def _take_next() -> int | None:
    """The waiting pack that runs now, by _order_key (stage 77j; before: always the oldest, so a pack you asked for waited
    behind every older automatic revision and every pack started again after a restart)."""
    with _LOCK:
        ids = list(_QUEUE)
    if not ids:
        return None
    try:
        with db.engine().connect() as conn:
            rows = {r["id"]: dict(r) for r in conn.execute(
                select(db.output_packs.c.id, db.output_packs.c.auto, db.output_packs.c.priority)
                .where(db.output_packs.c.id.in_(ids))).mappings()}
    except Exception:  # noqa: BLE001 - the line still moves (oldest first)
        rows = {}
    with _LOCK:
        for pid in sorted(ids, key=lambda i: _order_key(rows.get(i) or {"id": i})):
            if pid in _QUEUE:                 # not stopped meanwhile
                _QUEUE.remove(pid)
                return pid
    return None


def _work_loop() -> None:
    while True:
        pid = _take_next()
        if pid is None:
            _WAKE.wait(5)
            _WAKE.clear()
            continue
        try:
            _run_isolated(pid)
        except Exception as exc:  # noqa: BLE001 - a pack never stops the worker
            _update(pid, status="failed", error=str(exc)[:500], finished_at=datetime.utcnow())


# stage 77m: a pack is made in its own process. The 3D work (CadQuery / OpenCascade) holds Python's GIL for seconds at a
# time, so a pack made inside the app froze every page and the log in while it redrew a tool design (after an update the
# kept designs are made again, and the pack waiting at the restart started at once: "Log in" did not answer for minutes).
# DTC_PACK_PROCESS=0 makes packs in the app's own process again (the tests do; a PC that cannot start a second process).

def _own_process() -> bool:
    return os.environ.get("DTC_PACK_PROCESS", "1").strip() != "0"


def _stop_file(pack_id: int) -> Path:
    return Path(tempfile.gettempdir()) / f"dtc-pack-stop-{os.getpid()}-{pack_id}"


def _child(pack_id: int, stop_flag: str) -> None:
    """The pack's own process: make the pack; an error is written to the pack, as the worker does."""
    global _STOP_FLAG
    _STOP_FLAG = Path(stop_flag)
    try:
        _run(pack_id)
    except Exception as exc:  # noqa: BLE001
        _update(pack_id, status="failed", error=str(exc)[:500], finished_at=datetime.utcnow())


def _row_of(pack_id: int) -> dict:
    with db.engine().connect() as conn:
        return dict(conn.execute(select(db.output_packs).where(db.output_packs.c.id == pack_id)).mappings().first() or {})


def _run_isolated(pack_id: int, target=None) -> None:
    """Make the pack in its own process and wait for it; Stop is passed on with a file; a process that ends without
    finishing the pack (e.g. Windows ended it for lack of memory) leaves the pack failed with the reason, not "running".
    An output that never ends (30 Dec 2026: a pack stood at 33 % for a day) is left out and the pack goes on with the others."""
    if not _own_process():
        return _run(pack_id)
    while _make_apart(pack_id, target):
        pass


def _leave_out(pack_id: int) -> bool:
    """The output being made took too long: say so in the pack. False = no output is being made (the pack ends here)."""
    p = _row_of(pack_id)
    items = [dict(x) for x in p.get("items") or []]
    now = [x for x in items if x.get("status") == "running"]
    for x in now:
        x |= {"status": "failed", "gave_up": True, "reason": f"left out: not ready after {round(_longest(x) / 60)} min. The other outputs are made."}
    if now:
        _update(pack_id, items=items, step="Going on with the next output")
    return bool(now)


def _longest(item: dict) -> float:
    return JOB_TIMEOUT_S + ITEM_MAX_S if item.get("kind") == "job" else ITEM_MAX_S     # a job says itself when it is too late


def _make_apart(pack_id: int, target=None) -> bool:
    """One process of the pack; True = it was ended because an output never came: start again, without that output."""
    import multiprocessing
    from . import apart
    flag = _stop_file(pack_id)
    flag.unlink(missing_ok=True)
    proc = multiprocessing.get_context("spawn").Process(target=target or _child, args=(pack_id, str(flag)),
                                                        name=f"output-pack-{pack_id}", daemon=True)
    proc.start()
    seen, since, asked, again = None, time.time(), None, False
    try:
        while proc.is_alive():
            proc.join(1.0)
            if pack_id in _STOP and not flag.exists():
                flag.touch()
                asked = time.time()
            if asked and time.time() - asked > STOP_WAIT_S and proc.is_alive():      # it hangs, or its simulation goes on
                apart._end(proc)
                p = _row_of(pack_id)
                if p.get("status") in ("queued", "running"):
                    _update(pack_id, status="stopped", step="Stopped by you", finished_at=datetime.utcnow(),
                            items=[x | {"status": "stopped"} if x.get("status") == "running" else x for x in p.get("items") or []])
                break
            if asked or time.time() - since < min(5.0, ITEM_MAX_S):
                continue
            p = _row_of(pack_id)
            news = (p.get("status"), p.get("step"), p.get("progress"), [(x.get("status"), x.get("pct")) for x in p.get("items") or []])
            if news != seen:
                seen, since = news, time.time()
            elif time.time() - since > max([_longest(x) for x in p.get("items") or [] if x.get("status") == "running"] or [ITEM_MAX_S]):
                apart._end(proc)
                again = _leave_out(pack_id)
                break
    finally:
        flag.unlink(missing_ok=True)
        if not again:                       # Stop pressed just now reaches the next process
            _STOP.discard(pack_id)
    if again:
        return True
    status = _row_of(pack_id).get("status")
    if status in ("queued", "running"):
        _update(pack_id, status="failed", finished_at=datetime.utcnow(),
                error=f"The pack's own process ended before the pack was made (exit code {proc.exitcode}; most likely the PC "
                      "ran out of memory). Make the pack again.")
    return False


def _service_cookie(user_id: int | None) -> dict:
    """A short login of the user who started the pack (server mode), so the downloads see that user's permissions."""
    from . import auth
    if not auth.server_mode() or not user_id:
        return {}
    import secrets
    from datetime import timedelta
    token = secrets.token_urlsafe(32)
    with db.engine().begin() as conn:
        conn.execute(db.sessions.insert().values(token_hash=auth._hash(token), user_id=user_id,
                                                 expires_at=datetime.utcnow() + timedelta(hours=6)))
    return {auth.COOKIE: token}


def _end_session(cookies: dict) -> None:
    from . import auth
    tok = cookies.get(auth.COOKIE)
    if tok:
        with db.engine().begin() as conn:
            conn.execute(db.sessions.delete().where(db.sessions.c.token_hash == auth._hash(tok)))


def _filename(resp, path: str) -> str:
    cd = resp.headers.get("content-disposition") or ""
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
    if m:
        return unquote(m.group(1)).strip()
    tail = path.rsplit("/", 1)[-1]
    ext = {"video/mp4": ".mp4", "image/gif": ".gif", "application/pdf": ".pdf"}.get((resp.headers.get("content-type") or "").split(";")[0], "")
    return tail + ("" if "." in tail else ext)


def _detail_text(resp) -> str:
    try:
        d = resp.json().get("detail")
    except Exception:  # noqa: BLE001
        d = None
    return str(d or resp.text[:200] or f"HTTP {resp.status_code}")[:300]


def _store(content: bytes, name: str) -> int:
    from . import file_store
    with db.engine().begin() as conn:
        return file_store.put(content, name, "output_pack", conn)["id"]


def _fea_excel(data: dict, title: str) -> bytes:
    """The FEA results of the part (JSON of …/fea or …/fin-fea) as an Excel table: one row per stored run."""
    from openpyxl import Workbook
    rows: list[dict] = []

    def walk(x, path=""):
        if isinstance(x, dict):
            if ("ok" in x or "max_stress_mpa" in x or "result" in x) and any(k in x for k in ("name", "item", "key", "kind")):
                flat = {k: v for k, v in x.items() if not isinstance(v, (dict, list))}
                res = x.get("result") if isinstance(x.get("result"), dict) else {}
                flat |= {f"result {k}": v for k, v in res.items() if not isinstance(v, (dict, list))}
                rows.append({"where": path} | flat)
                return
            for k, v in x.items():
                walk(v, f"{path}/{k}" if path else str(k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")
    walk(data)
    wb = Workbook()
    ws = wb.active
    ws.title = "FEA results"
    ws.append([title])
    if not rows:
        ws.append(["No FEA run stored for this part yet (FEA programs missing, or nothing to check)."])
    else:
        keys = []
        for r in rows:
            keys += [k for k in r if k not in keys]
        ws.append(keys)
        for r in rows:
            ws.append([json.dumps(r.get(k)) if isinstance(r.get(k), (dict, list)) else r.get(k) for k in keys])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _run(pack_id: int) -> None:
    from fastapi.testclient import TestClient
    from .main import app
    with db.engine().connect() as conn:
        p = conn.execute(select(db.output_packs).where(db.output_packs.c.id == pack_id)).mappings().first()
    if not p or p["status"] not in ("queued", "running"):
        return
    part_id = p["part_id"]
    items = [dict(x) for x in (p["items"] or [])]
    total = sum(float(x.get("weight") or 1) for x in items) or 1.0
    done_w = 0.0
    _update(pack_id, status="running", started_at=datetime.utcnow(), step="Starting")
    cookies = _service_cookie(p["user_id"])
    client = TestClient(app, cookies=cookies)
    base = f"/api/parts/{part_id}/"
    t_start = time.time()

    def progress(extra=0.0, step=None):
        pct = min(99.0, 100.0 * (done_w + extra) / total)
        vals = {"progress": round(pct, 1), "items": items}
        if step:
            vals["step"] = step
        _update(pack_id, **vals)

    def stopped() -> bool:
        return pack_id in _STOP or (_STOP_FLAG is not None and _STOP_FLAG.exists())

    key_box: dict = {}

    def design_key():
        if "k" not in key_box:
            key_box["k"] = job_key(part_id, p["part_type"] or "")
        return key_box["k"]

    def do(it):
        nonlocal done_w
        w = float(it.get("weight") or 1)
        if it.get("status") == "done":              # a pack started again after a restart: what is made stays
            done_w += w
            return
        if it.get("gave_up"):                       # it never ended: not tried again in this pack
            done_w += w
            return
        before = it.get("status")
        it["status"] = "running"
        it["pct"] = 0                                # stage 77i: every output shows how far it is
        # stage 77l: an output made again (pack started again after a restart) drops the reason of its last try - the
        # card said "running · 5 % · CalculiX stopped: …" while it was running again
        for k in ("reason", "note"):
            it.pop(k, None)
        if before in ("failed", "running"):
            it["reason"] = "trying again" + (" (the last try stopped)" if before == "failed" else " after the app restarted")
        progress(step=it["label"])
        t0 = time.time()
        try:
            if it["kind"] == "job":
                took = _from_step(part_id, p["part_type"] or "", it)
                prev = None if took else _reusable(part_id, pack_id, it, design_key())
                if took and took.get("missing"):   # owner, 1 Jan 2027: data from the steps only, never run by the pack
                    it |= {"status": "n/a", "from_step": took["step"], "reason": took["missing"]}
                elif took:
                    it |= {"status": "done", "from_step": took["step"], "step_rev": took["rev"], "run_id": took["run_id"],
                           "note": f"taken from {took['label']} {took['rev']} ({took['result']}): not run again"}
                elif prev:                            # stage 66b: the tool design has not changed since that run
                    it |= {"status": "done", "reused": prev["rev"], "design_key": design_key(),
                           "note": f"tool design unchanged since {prev['rev']}: its result is used", "run_id": prev.get("run_id")}
                else:
                    def job_progress(f):
                        it["pct"] = round(100 * max(0.0, min(1.0, f)))
                        progress(w * f, it["label"])
                    _do_job(client, base, it, job_progress, stopped)
                    if it.get("status") == "done":
                        it["design_key"] = design_key()
            elif (it["kind"] == "get" and it.get("group") == "part_cost" and (p["part_type"] or "") not in ("assembly", "fin")
                  and (pcs := _part_cost_done(part_id))):
                it |= {"status": "n/a", "reason": pcs}    # owner, 2 Jan 2027: the step first, then its files; the pack never makes them
            elif it["kind"] == "get":
                r = client.get(base + it["path"])
                if r.status_code == 200 and r.content:
                    name = _filename(r, it["path"])
                    it |= {"status": "done", "file_id": _store(r.content, name), "filename": name, "size": len(r.content)}
                else:
                    it |= {"status": "n/a", "reason": _detail_text(r)}
            elif it["kind"] == "runs":
                _do_runs(client, base, it, p["started_at"] or p["created_at"])
            elif it["kind"] == "fea":
                r = client.get(base + it["path"])
                if r.status_code == 200:
                    res, old = _final_fea(r.json())
                    if old and not any(x.get("run") for t in res.get("tools", []) for x in t["parts"]):
                        it |= {"status": "n/a", "reason": "FEA not made on the final tool design: the saved results are on an earlier (Obsolete) one."}
                    else:
                        for x in [x for t in res.get("tools") or [] for x in t["parts"] if old and not x.get("run")]:
                            x["run"] = {"name": x.get("name"), "result": "not checked on the final tool design yet"}
                        content = _fea_excel(res, f"{it['label']} · part {part_id}")
                        it |= {"status": "done", "file_id": _store(content, "FEA_results.xlsx"), "filename": "FEA_results.xlsx",
                               "size": len(content)}
                else:
                    it |= {"status": "n/a", "reason": _detail_text(r)}
        except Exception as exc:  # noqa: BLE001 - one output failing never stops the pack
            it |= {"status": "failed", "reason": str(exc)[:300]}
        if it.get("status") != "failed" and str(it.get("reason", "")).startswith("trying again"):
            it.pop("reason")
        it["seconds"] = round(time.time() - t0, 1)
        timing.record(f"Output: {it.get('group', '')}", time.time() - t0, label=it.get("label"), part_id=part_id,
                      status=it.get("status"), reused=bool(it.get("reused")))
        done_w += w
        progress()

    try:
        # 1) the files (drawings, 3D, costs, PO pack …): quick, then a first ZIP to download at once
        files = [x for x in items if x["kind"] == "get"]
        later = [x for x in items if x["kind"] != "get"]     # simulation / FEA jobs, then their results
        for it in files:
            if stopped():
                break
            do(it)
        jobs_left = [x for x in later if x["kind"] == "job" and x.get("status") != "done"]
        if not stopped() and jobs_left and not p["zip_file_id"]:
            progress(step="Making the first ZIP (files)")
            zid, zname, zsize = _zip(part_id, pack_id, items, quick=True)
            _update(pack_id, zip_file_id=zid, zip_name=zname, zip_size=zsize, zip_stage="quick",
                    step="ZIP of the files ready; simulation and FEA running")
        # 2) simulation and FEA (reused when the tool design has not changed), then their results
        for it in sorted(later, key=lambda x: x["kind"] != "job"):
            if stopped():
                break
            do(it)
        if stopped():
            _STOP.discard(pack_id)
            _update(pack_id, status="stopped", step="Stopped by you", items=items, finished_at=datetime.utcnow())
            return
        progress(step="Making the ZIP")
        if (p["part_type"] or "") not in ("assembly", "fin"):    # stage 78b: the checks as they are after the pack's own runs
            try:
                from . import step_revs
                step_revs.refresh(part_id, user="output pack")
                g = step_revs.gate(part_id)
                _update(pack_id, steps=_step_revs(part_id), gate=g)
            except Exception:  # noqa: BLE001 - the pack is still made
                pass
        zid, zname, zsize = _zip(part_id, pack_id, items)
        _st, full, auto_h = _states(part_id)
        n_ok = sum(1 for x in items if (x.get("status") == "done" and x["kind"] != "job") or x.get("files"))
        reused = sorted({x["reused"] for x in items if x.get("reused")})
        took = [STEP_JOBS[x["path"]][1] + " " + x["step_rev"] for x in items if x.get("step_rev") and x.get("path") in STEP_JOBS]
        _update(pack_id, status="done", progress=100.0, zip_stage="full",
                step=f"Ready: {n_ok} outputs in {round(time.time() - t_start)} s"
                     + (f" (simulation / FEA of {', '.join(reused)} used: design unchanged)" if reused else "")
                     + (f" ({', '.join(took)} taken from the steps, not run again)" if took else ""),
                items=items, zip_file_id=zid, zip_name=zname, zip_size=zsize, finished_at=datetime.utcnow(),
                end_hash=full, auto_hash=auto_h)
    finally:
        _end_session(cookies)


def _rounded(x, nd=2):
    if isinstance(x, float):
        return round(x, nd)
    if isinstance(x, (list, tuple)):
        return [_rounded(v, nd) for v in x]
    if isinstance(x, dict):
        return {str(k): _rounded(v, nd) for k, v in x.items()}
    return x


def job_key(part_id: int, pt: str) -> str | None:
    """What the simulation and FEA of the part depend on: the designed tool itself (parts, sizes, places, materials, gates,
    cooling, die set), the part's 3D revision, material, process and machine, the flow / FEA rules of master data and the
    software. A change of volume, rates or costs that leaves the tool as it was keeps the key: the results are reused."""
    import hashlib
    from . import fin_part, mould_db, register, saved_files
    try:
        d = register.part_detail(part_id, with_rm=False)
        part = {k: d.get(k) for k in ("material", "process", "current_revision_id", "fin_inputs")}
        part |= {k: v for k, v in d.items() if "machine" in k or k in ("cavity_check", "mould_typed")}
        db_ = mould_db.tables()
        mat = d.get("material")
        rules = {"design_rules": [r for r in db_.get("design_rules", []) if r.get("part_type") == pt],
                 "flow_rules": [r for r in db_.get("flow_rules", []) if r.get("part_type") == pt],
                 "flow_materials": [r for r in db_.get("flow_materials", []) if r.get("material") == mat],
                 "process_windows": [r for r in db_.get("process_windows", []) if r.get("material") == mat]}
        from . import shrinkage
        rules |= {"shrinkage": x} if (x := shrinkage.stamp(pt, d)) else {}
        if pt == "fin":
            design = {"spec": fin_part.spec_for(part_id)["spec"],
                      "sizing": [r for r in db_.get("sizing_rules", []) if r.get("part_type") == pt]}
        else:
            _d, rev, designs = register.tool_designs(part_id)
            design = {"rev": rev.get("rev")}
            for k, des in designs:
                comps = []
                for c in des.get("components", []):
                    try:
                        bb = c.shape.BoundingBox()
                        size = [bb.xlen, bb.ylen, bb.zlen]
                    except Exception:  # noqa: BLE001
                        size = []
                    comps.append([c.name, getattr(c, "kind", ""), getattr(c, "material", ""), _rounded(list(getattr(c, "locs", []) or [])),
                                  _rounded(size)])
                design[k] = {"comps": comps, **{f: _rounded(des.get(f)) for f in
                                               ("die_set", "shut_height", "gates", "cooling", "internals", "motion", "systems", "name")}}
        blob = json.dumps(_rounded([part, rules, design]), default=str, sort_keys=True)     # no software stamp (74c)
        return hashlib.sha1(blob.encode()).hexdigest()
    except Exception:  # noqa: BLE001 - no key = no reuse, the job simply runs
        return None


def _reusable(part_id: int, pack_id: int, it: dict, key: str | None) -> dict | None:
    """An earlier finished pack of the part whose same job ran (not reused from even earlier) on the same design key."""
    if not key:
        return None
    for p in packs(part_id):
        if p["id"] == pack_id or p["status"] != "done":
            continue
        for x in p["items"]:
            if x.get("kind") == "job" and x.get("path") == it.get("path") and x.get("status") == "done" and x.get("design_key") == key:
                return {"rev": x.get("reused") or p["rev"], "run_id": x.get("run_id")}
    return None


# Owner, 1 Jan 2027 ("in output pack FEA still running?? it should pick up data from step only"): a simulation / FEA job of the pack
# whose step already has its result on the part's current data (SIM2 run on the current tool design, every FEA line checked on it) takes
# that result. Before, the pack reused only an earlier PACK: the first pack (Rev.00) ran Simulation 2 and FEA again, stored new runs
# next to the approved ones, and the new FEA results had no decision, so the owner's Go with risk was lost and FEA blocked again.
STEP_JOBS = {"flow-simulation": ("sim2", "Simulation 2"), "fea": ("fea", "FEA")}


def step_result(part_id: int, step: str) -> dict | None:
    """The step's final revision when it holds the result on the part's current data: {rev, result, source, run_ids}, else None.
    Nothing is run: what the step already shows is recorded (a revision the page had not stored yet) and its latest revision read."""
    from . import step_revs
    try:
        step_revs.refresh(part_id, user="output pack", only=(step,))
        o = step_revs.observe(part_id, only=(step,)).get(step)
        hist = step_revs._rows(part_id).get(step) or []
    except Exception:  # noqa: BLE001 - the step cannot be read: nothing to take
        return None
    last = hist[-1] if hist else None
    if not o or not last or o["result"] not in ("Pass", "Watch", "Fail") or o.get("stale") or last["sig"] != o["sig"]:
        return None
    src = last.get("source") or {}
    ids = [int(x) for x in (src.get("fea_runs") or [])] if step == "fea" else ([int(src["sim_run"])] if src.get("sim_run") else [])
    return {"rev": rev_label(int(last["rev"])), "result": last["result"], "source": src, "run_ids": ids}


def _from_step(part_id: int, pt: str, it: dict) -> dict | None:
    """A Simulation 2 / FEA job of the pack: {step, label, rev, result, run_id} of the step's final revision on the current data, or
    {step, label, missing: why} when the step has none (the pack does not run it: run it in its step). None = not a step job."""
    if it.get("kind") != "job" or it.get("path") not in STEP_JOBS or pt in ("fin", "assembly", ""):
        return None
    step, label = STEP_JOBS[it["path"]]
    if step == "sim2" and (it.get("body") or {}).get("gate_from", "design") != "design":
        return None
    got = step_result(part_id, step)
    if not got:
        return {"step": step, "label": label, "missing": f"{label} has no revision on the part's current data. Run {label} in its "
                                                       f"step (left side of the part page); the pack takes its final revision and never runs it itself."}
    return {"step": step, "label": label, "rev": got["rev"], "result": got["result"], "run_id": max(got["run_ids"], default=None)}


def _part_cost_done(part_id: int) -> str:
    """"" when Part costing is done (its saved part cost is up to date), else why its files are not made."""
    from . import step_revs
    try:
        pc = step_revs.part_cost_state(part_id)
    except Exception:  # noqa: BLE001
        return ""
    if pc["state"] == "Pass":
        return ""
    if pc["state"] is None:
        return "Waits for Part costing: save the part cost in its step (left side of the part page) first."
    return f"Waits for Part costing: {pc['word']}."


def _do_job(client, base, it, progress, stopped) -> None:
    r = client.post(base + it["path"], json=it.get("body") or {})
    if r.status_code != 200:
        it |= {"status": "n/a", "reason": _detail_text(r)}
        return
    job = r.json()
    jid = job.get("id") or job.get("job_id")
    if not jid:
        it |= {"status": "done", "note": "finished at once"}
        return
    t0, last = time.time(), None
    while time.time() - t0 < JOB_TIMEOUT_S:
        j = client.get(f"{base}sim-jobs/{jid}")
        if j.status_code != 200:
            it |= {"status": "failed", "reason": _detail_text(j)}
            return
        j = j.json()
        if last != (last := (j.get("status"), j.get("pct"), j.get("text"))):
            t0 = time.time()                             # it moves: only a job that stands still is ended
        progress(float(j.get("pct") or 0) / 100.0)
        if j.get("status") == "done":
            it |= {"status": "done", "note": j.get("text") or "", "run_id": j.get("run_id")}
            return
        if j.get("status") in ("failed", "error"):
            it |= {"status": "failed", "reason": str(j.get("error") or j.get("text") or "job failed")[:300]}
            return
        if stopped():
            it |= {"status": "stopped"}
            client.post(f"{base}sim-jobs/{jid}/stop")
            return
        time.sleep(1.0)
    client.post(f"{base}sim-jobs/{jid}/stop")            # else the next simulation would wait behind it for ever
    it |= {"status": "failed", "reason": f"no progress for {JOB_TIMEOUT_S // 60} min"}


def _current_rev(part_id: int) -> dict | None:
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    return next((r for r in d["revisions"] if r["id"] == d.get("current_revision_id")), None)


def _final_fea(res: dict) -> tuple[dict, int]:
    """The FEA results without the runs on an earlier tool design (Obsolete), and how many those were."""
    res, old = copy.deepcopy(res), 0
    for t in res.get("tools") or []:
        for x in t.get("parts") or []:
            if x.get("run") and x.get("out_of_date"):
                x["run"] = None
                old += 1
    return res, old


def _do_runs(client, base, it, since) -> None:
    """The saved simulation runs of the part: the newest of each kind (PDF and video)."""
    r = client.get(base + "sim-runs")
    if r.status_code != 200:
        it |= {"status": "n/a", "reason": _detail_text(r)}
        return
    # owner, 25 Dec 2026: only the final revision's data is in the pack - a run on an earlier tool design / part revision is not
    steps = client.get(base + "steps")
    now = {s["step"]: s["state"] for s in steps.json()["steps"]} if steps.status_code == 200 else {}
    rev = (_current_rev(int(base.rstrip("/").rsplit("/", 1)[1])) or {}).get("rev")
    seen, files, old = set(), [], 0
    runs = r.json()
    # owner, 1 Jan 2027: the flow run in the pack is the run of the final revision of Simulation 2, not just the newest flow run; the
    # Simulation & analysis video run is the same video as the pack's "Simulation video" (not twice)
    pid = int(base.rstrip("/").rsplit("/", 1)[1])
    pt = part_type(pid)
    sim2 = step_result(pid, "sim2") if pt not in ("fin", "assembly", "") else None
    sim2_id = (sim2 or {}).get("run_ids", [None])[0] if sim2 else None
    for run in runs:
        if run["kind"] in seen or run["kind"] in ("external", "analysis_video"):
            continue
        if run["kind"] == "flow" and pt not in ("fin", "assembly", ""):
            if run["id"] != sim2_id:
                old += 1
                continue
        seen.add(run["kind"])
        if (rev is not None and run["rev"] != rev) or (run["kind"] == "flow" and now.get("sim2") == "Out of date"):
            old += 1
            continue
        for what in ("pdf", "video"):
            if not run.get(what):
                continue
            f = client.get(f"{base}sim-runs/{run['id']}/{what}")
            if f.status_code == 200 and f.content:
                name = _filename(f, f"{run['kind']}_{what}")
                files.append({"file_id": _store(f.content, name), "filename": name, "size": len(f.content),
                              "label": f"{run['title'] or run['kind']} ({what})"})
    if files:
        it |= {"status": "done", "files": files}
    else:
        it |= {"status": "n/a", "reason": "Not made on the final revision: the saved run is on an earlier (Obsolete) one." if old
               else "No saved simulation run with a report or video."}


def _bytes(file_id: int) -> bytes:
    from . import file_store
    with db.engine().connect() as conn:
        row = conn.execute(select(db.files).where(db.files.c.id == file_id)).mappings().first()
    return file_store.path_of(dict(row)).read_bytes()


def _safe(text: str) -> str:
    """A file or folder name every PC and ZIP program takes (only the characters Windows forbids are replaced)."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", text).replace("–", "-").strip(" .") or "file"


STORED = (".zip", ".mp4", ".gif", ".png", ".jpg", ".jpeg", ".xlsx", ".docx")   # already compressed: stored as they are


def _zip(part_id: int, pack_id: int, items: list[dict], quick: bool = False) -> tuple[int, str, int]:
    d = _detail(part_id)
    p = get_pack(part_id, pack_id)
    root = _safe(f"{d['part_code']}_{p['rev']}_output_pack")
    bio = io.BytesIO()
    lines = [f"Output pack {p['rev']} of {d['part_code']} · {d['name']}", f"Made {datetime.now():%Y-%m-%d %H:%M} by {p['created_by']}",
             f"Design stage: {p['design_stage']}; changed: {p['changed']}",
             *(["FIRST ZIP: the files only; simulation and FEA are still running (the full ZIP replaces this one)."] if quick else []), ""]
    g = p.get("gate") or {}
    if g.get("blocked"):                    # stage 78b: a check failed while this pack was made
        lines[3:3] = ["!!! CHECK FAILED WHILE THIS PACK WAS MADE: " + g.get("message", ""), ""]
    if g.get("warnings"):
        lines[3:3] = ["CHECKS AND RISKS:", *[f"   ! {w}" for w in g["warnings"]], ""]
    if p.get("steps"):
        lines += ["Made from the step revisions (set revision " + p["rev"] + "):",
                  *[f"   {k}: Rev{v['rev']:02d} {v['result']}" for k, v in p["steps"].items()], ""]
    used: set = set()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        for gi, (g, glab) in enumerate(GROUPS, 1):
            members = [x for x in items if x["group"] == g]
            if not members:
                continue
            folder = f"{root}/{gi:02d} {_safe(glab)}"
            lines.append(f"{gi:02d} {glab}")
            for it in members:
                files = it.get("files") or ([it] if it.get("file_id") else [])
                if not files:
                    why = it.get("note") if it.get("reused") else it.get("reason", "")
                    lines.append(f"   - {it['label']}: {it.get('status')} {('(' + why + ')') if why else ''}".rstrip())
                for f in files:
                    name = _safe(f["filename"])
                    arc = f"{folder}/{name}"
                    k = 1
                    while arc in used:
                        k += 1
                        stem, dot, ext = name.rpartition(".")
                        arc = f"{folder}/{stem or name}_{k}{dot}{ext if stem else ''}"
                    used.add(arc)
                    z.writestr(arc, _bytes(f["file_id"]),
                               compress_type=zipfile.ZIP_STORED if name.lower().endswith(STORED) else zipfile.ZIP_DEFLATED)
                    lines.append(f"   ✓ {f.get('label') or it['label']}: {arc.split('/', 1)[1]}")
        z.writestr(f"{root}/00 Index.txt", "\n".join(lines) + "\n")
        if not quick and (p.get("part_type") or "") not in ("assembly", "fin"):
            try:                                                  # stage 78b: the Revisions tab as a PDF, risks in red
                from . import step_report
                z.writestr(f"{root}/00 Revisions and checks.pdf", step_report.pdf(part_id, pack_rev=p["rev"])[0])
            except Exception:  # noqa: BLE001 - the pack is still made
                pass
    content = bio.getvalue()
    name = f"{root}.zip"
    return _store(content, name), name, len(content)


# ---------------------------------------------------------------- downloads ----------

def item_file(part_id: int, pack_id: int, n: int, k: int = 0) -> tuple[bytes, str]:
    p = get_pack(part_id, pack_id)
    if not 0 <= n < len(p["items"]):
        raise PackError("No such output in this pack.")
    it = p["items"][n]
    files = it.get("files") or ([it] if it.get("file_id") else [])
    if not 0 <= k < len(files):
        raise PackError(f"{it['label']}: {it.get('reason') or 'not made'}.")
    return _bytes(files[k]["file_id"]), files[k]["filename"]


FAMILY_GROUPS = ("design", "2d", "3d", "strip")     # what a family tool pack takes from each part's own pack


def design_files(part_id: int) -> tuple[str | None, list[tuple[str, str, int]]]:
    """Tool / mould design files (design pack, 2D, 3D, strip layout) of the part's newest finished output pack:
    (revision, [(folder, file name, file id)]); (None, []) when no pack of the part has finished yet."""
    done = next((p for p in packs(part_id) if p["status"] == "done"), None)
    if not done:
        return None, []
    out = []
    for it in done["items"]:
        if it["group"] in FAMILY_GROUPS:
            for f in it.get("files") or ([it] if it.get("file_id") else []):
                out.append((GROUP_LABEL[it["group"]], f["filename"], f["file_id"]))
    return done["rev"], out


def zip_file(part_id: int, pack_id: int) -> tuple[bytes, str]:
    p = get_pack(part_id, pack_id)
    if not p.get("zip_file_id"):
        raise PackError(f"The ZIP of {p['rev']} is not ready yet ({p['progress']:.0f} %).")
    return _bytes(p["zip_file_id"]), p["zip_name"]


def listing(project_id: int | None = None, group: str = "") -> dict:
    """Output packs page: every part (of the user's tool groups) with its newest pack and all revisions."""
    from . import register_setup, scope
    g = scope.groups()
    procs = register_setup.processes()
    with db.engine().connect() as conn:
        cur = db.revisions.alias("cur")                  # the picture of the current revision, as in the part list
        q = (select(db.parts.c.id, db.parts.c.part_code, db.parts.c.name, db.parts.c.process, db.parts.c.project_id,
                    db.parts.c.status, db.projects.c.code.label("project"), cur.c.thumbnail_file_id)
             .join(db.projects, db.projects.c.id == db.parts.c.project_id)
             .outerjoin(cur, cur.c.id == db.parts.c.current_revision_id))
        if project_id:
            q = q.where(db.parts.c.project_id == project_id)
        parts = [dict(r) for r in conn.execute(q.order_by(db.projects.c.code, db.parts.c.part_code)).mappings()]
        rows = conn.execute(select(db.output_packs).order_by(db.output_packs.c.rev_no.desc())).mappings().all()
        allowed = {p["id"] for p in parts if scope.part_ok(conn, p["id"], g)}
    ln = line(g)
    by: dict[int, list] = {}
    for r in rows:
        by.setdefault(r["part_id"], []).append(_public(_with_line(_row(r), ln)))
    out = []
    for p in parts:
        if p["id"] not in allowed:
            continue
        pt = (procs.get(p["process"] or "") or {}).get("part_type") or ""
        if group and pt != group:
            continue
        if (procs.get(p["process"] or "") or {}).get("is_assembly"):
            continue
        out.append(p | {"part_type": pt, "packs": by.get(p["id"], []), "steps_files": _safe_step_files(p["id"], pt),
                        "catalogue": [{"group": x["group"], "label": x["label"], "kind": x["kind"]} for x in catalogue(pt)]})
    return {"columns": columns(), "parts": out}


# ---------------------------------------------------------------- auto + restart ----------

def _watch_loop() -> None:
    while True:
        time.sleep(WATCH_S)
        try:
            watch_once()
        except Exception:  # noqa: BLE001 - the watcher keeps going
            pass


def watch_once(now: float | None = None) -> list[int]:
    """Auto: parts whose data changed since their newest pack and stayed unchanged for AUTO_DELAY_S get the next revision."""
    now = now or time.time()
    started = []
    with db.engine().connect() as conn:
        on = [r[0] for r in conn.execute(select(db.output_pack_auto.c.part_id).where(db.output_pack_auto.c.enabled.is_(True)))]
    for part_id in on:
        ps = packs(part_id)
        if not ps or ps[0]["status"] in ("queued", "running"):
            _PENDING.pop(part_id, None)
            continue
        try:
            st, _full, auto_h = _states(part_id)
        except Exception:  # noqa: BLE001 - a deleted part
            continue
        if _same_auto(ps[0], st, auto_h):
            if not _decided(part_id, ps[0]):
                _PENDING.pop(part_id, None)
                continue
            auto_h += ":decided"
        seen = _PENDING.get(part_id)
        if not seen or seen[0] != auto_h:
            _PENDING[part_id] = (auto_h, now)
            continue
        if now - seen[1] >= AUTO_DELAY_S:
            owner = {"id": ps[0].get("user_id"), "username": ps[0].get("created_by")}
            try:
                start(part_id, owner, auto=True, force=True)
            except Exception:  # noqa: BLE001 - stage 78b: blocked by a failed check (Fix or Go with risk first)
                _PENDING.pop(part_id, None)
                continue
            started.append(part_id)
    return started


def resume() -> int:
    """App start: packs that were queued or running when the app stopped run again (what was made stays)."""
    with db.engine().begin() as conn:
        found = [dict(r) for r in conn.execute(select(db.output_packs.c.id, db.output_packs.c.auto, db.output_packs.c.priority)
                                                   .where(db.output_packs.c.status.in_(("queued", "running")))).mappings()]
        rows = [(r["id"],) for r in sorted(found, key=_order_key)]       # stage 77j: same order as the line, not oldest first
        for (pid,) in rows:
            conn.execute(db.output_packs.update().where(db.output_packs.c.id == pid).values(status="queued", step="Started again after the app restarted"))
    with _LOCK:
        for (pid,) in rows:
            if pid not in _QUEUE:
                _QUEUE.append(pid)
    _ensure_threads()
    _WAKE.set()
    return len(rows)


def wait(part_id: int, pack_id: int, timeout: float = 1800) -> dict:
    """Tests / scripts: wait until the pack is no longer queued or running."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        p = get_pack(part_id, pack_id)
        if p["status"] not in ("queued", "running"):
            return p
        time.sleep(0.5)
    return get_pack(part_id, pack_id)
