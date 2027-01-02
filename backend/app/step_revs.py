"""Design loop in revisions (roadmap stage 78b, part A; owner's decisions 16 Dec 2026).

Every step of a part's tool / mould flow has its own revisions, and every revision its own result, kept for ever:

    Design analysis → Strip layout → Stage drawings → Gross weight → Simulation 1 (part) → Tool design → Simulation 2 (mould / die)
    → Process parameters → FEA → Tool BOM → Tool / mould cost → Output

observe()   the step's result on the part's CURRENT data, read from what is already worked out and kept (kept design analysis,
            kept simulation, kept tool design, stored simulation / FEA runs, stored cost versions, output packs); nothing heavy
            is worked out here. 'Not run' = nothing kept for the current data.
refresh()   records a new step revision only when the step's own input changed (its signature) or its result changed; the
            revision keeps the revisions of the earlier steps it was made from (made_from), what changed and why, the numbers,
            who and when. A step whose last revision was made on older data shows 'Out of date' until it is run again.
            Parts made before this stage get Rev00 of every step from their saved results (owner's decision 4).
gate()      Tool BOM, tool / part cost files and the output pack are blocked while a check (Simulation 1, Simulation 2, FEA)
            is Fail on its latest revision, until you choose Fix (back into the loop) or Go with risk (any logged-in user,
            with a reason, kept for ever; owner's decisions 1 and 2). A check not run yet does not block: the outputs say
            'Made without check: … not run' (decision 6). Fail = a hard limit only (decision 7): sheet crack (red), short
            shot / misrun / not filled, injection pressure above the machine, no machine big enough, forging fill below the
            rule, FEA over its limit; other corrections are Watch.
A risk closes by itself when a later revision of that check is not Fail.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import func, select

from . import projects_db as db

STEPS = (("design_analysis", "Design analysis"), ("strip_layout", "Strip layout"),
         ("stage_drawings", "Stage drawings"), ("gross_weight", "Gross weight"),
         ("sim1", "Simulation 1 (part)"), ("tool_design", "Tool design"), ("sim2", "Simulation 2 (mould / die)"),
         ("process_params", "Process parameters"), ("fea", "FEA"), ("tool_bom", "Tool BOM"), ("tool_cost", "Tool / mould cost"),
         ("output", "Output (Tool / Mould pack)"))
LABEL = dict(STEPS)
ORDER = [k for k, _ in STEPS]
# Observed and recorded in this order: the Tool BOM is the tool cost's BOM, so the cost is read first (shown after it)
OBS_ORDER = ORDER[:ORDER.index("tool_bom")] + ["tool_cost", "tool_bom", "output"]
USES = {"tool_bom": ("tool_cost",)}                     # made from, besides the steps before it
CHECKS = ("sim1", "sim2", "fea")                       # a Fail here stops the Tool BOM, cost and output
FEA_TYPES = ("plastic", "die_casting", "sheet_metal", "forging", "eps")
SIM2_TYPES = ("plastic", "die_casting", "eps", "foundry", "blow")   # stage 80 R6: foundry and blow moulds checked on their design
MOULD_TYPES = ("plastic", "die_casting", "foundry", "eps", "blow")
DIE_TYPE = {"multi_stage": "Stage type", "progressive": "Progressive"}      # as the page calls them
RESULTS = ("Pass", "Watch", "Fail", "Not run", "N/A")
# Hard limits of the flow simulation (Simulation 2), from the start of its correction texts (flow_sim._corrections, register
# flow_simulation_run): the part cannot be made this way. The other corrections (air trap, weld line, sink, corner …) = Watch.
SIM2_HARD = ("Short shot", "Misrun", "Walls too thin to fill", "Injection pressure", "No '", "The production machine",
             "Thin wall after stretching", "Stretch ratio")              # stage 80 R6: blow moulding (owner: block like moulds)
SIM2_HARD_IN = ("is not connected to the gate",)
# Stage 80 (owner 19 Dec 2026, R5 decision 1): the defects of the flow simulation on the mould design are a Fail too - gas
# porosity / blow hole, air trap, cold shut, weak weld line, shrinkage porosity, sink mark / void - fixed by 'Fix mould
# design' or accepted with Go with risk. Weld lines with hot fronts, thick sections, sharp corners and stress stay Watch.
SIM2_DEFECTS = ("Gas porosity", "Air traps", "Cold-shut", "Weak / visible weld", "Shrinkage porosity", "Sink mark",
                # stage 80 R6 (owner 20 Dec 2026): the insert moulding check blocks like the other defects
                "Plastic freezes at the cold insert", "Weak weld line at the insert", "Insert can move")
SIM1_HARD = ("No '",)                                  # Simulation 1: no machine takes the clamp force
OLDER = "made on an older tool design"                  # how the detail of a check starts that is out of date (Simulation 2, FEA)
_LOCK = threading.Lock()


class StepError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _h(x) -> str:
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _r(result, detail="", sig="", numbers=None, source=None, files=None, stale=False) -> dict:
    """stale: a saved result made on older data (recorded - parts made before get their Rev00 from it - and shown Out of date)."""
    return {"result": result, "detail": str(detail or "")[:600], "sig": sig, "numbers": numbers or {}, "source": source or {},
            "files": files or [], "stale": bool(stale)}


def part_type(part_id: int) -> str:
    from . import output_pack
    return output_pack.part_type(part_id)


# ---------------------------------------------------------------- observers ----------
# Each returns _r(...) for the part's current data. They read kept results only.

def _part(part_id):
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    rev = d["revisions"][0] if d["revisions"] else None
    return d, rev


def _design_analysis(part_id, pt, ctx):
    from . import design_analysis
    if pt == "assembly":
        return _r("N/A", "assemblies: the fixtures of each station")
    got = design_analysis.kept(part_id)
    if not got:
        return _r("Not run", "design analysis not worked out for the current data")
    rows = [r for s in got.get("sections") or [] for r in (s.get("rows") or [])]
    bad = [r["name"] for r in rows if r.get("status") == "bad"]
    warn = [r["name"] for r in rows if r.get("status") == "warn"]
    sig = _h(design_analysis.key(part_id))
    if bad or warn:
        return _r("Watch", ("not OK: " + ", ".join(bad) + "; " if bad else "") + ("watch: " + ", ".join(warn) if warn else ""),
                  sig, {"checks": len(rows), "bad": len(bad), "watch": len(warn)})
    return _r("Pass", f"{len(rows)} checks OK", sig, {"checks": len(rows)})


def _strip_layout(part_id, pt, ctx):
    from . import register
    if pt != "sheet_metal":
        return _r("N/A", "strip layout is for sheet metal")
    got = register.peek_live("sheet_layout", part_id)
    if not got:
        return _r("Not run", "strip layout not worked out for the current data")
    fp = got.get("flat_pattern") or {}
    probs = (got.get("strip") or {}).get("problems") or []
    num = {"blank_l_mm": fp.get("length_mm"), "blank_w_mm": fp.get("width_mm"), "mode": got.get("mode")}
    if fp.get("holes_after_draw"):              # the order changed what the blank is (no holes): said in the revision
        num["order"] = ", ".join(got.get("operations") or [])
    if got.get("clubbed"):                      # which operations share a die is decided here: a change is a revision
        num["dies"] = "; ".join(got["clubbed"])
    sig = _h([ctx["rev_id"], num])
    if probs:
        return _r("Watch", "; ".join(probs), sig, num)
    return _r("Pass", f"blank {fp.get('length_mm', 0):.1f} × {fp.get('width_mm', 0):.1f} mm ({got.get('mode')})", sig, num)


def _stage_drawings(part_id, pt, ctx):
    from . import stage_parts
    if pt != "sheet_metal":
        return _r("N/A", "stage drawings are for sheet metal")
    b = stage_parts.kept(part_id)
    if not b:
        return _r("Not run", "stage drawings not made for the current data")
    t, prog = b["total"], b["mode"] == "progressive"
    num = {"stages": len(b["stages"]), "mode": DIE_TYPE.get(b["mode"], b["mode"]), "in_g": t["in_g"], "out_g": t["out_g"], "scrap_g": t["scrap_g"]}
    return _r("Pass", f"{len(b['stages'])} {'stations' if prog else 'stages'}: in {t['in_g']:g} g, part {t['out_g']:g} g, scrap {t['scrap_g']:g} g",
              _h([ctx["rev_id"], b]), num)


def _gross_weight(part_id, pt, ctx):
    from . import shot
    with db.engine().connect() as conn:
        r = conn.execute(select(db.rm_costs.c.id, db.rm_costs.c.version, db.rm_costs.c.revision_id, db.rm_costs.c.gross_weight_g,
                                db.rm_costs.c.net_weight_g, db.rm_costs.c.net_rm_cost_inr, db.rm_costs.c.key)
                         .where(db.rm_costs.c.part_id == part_id).order_by(db.rm_costs.c.version.desc()).limit(1)).mappings().first()
    if not r or not r["net_rm_cost_inr"]:
        return _r("Not run", "RM cost not stored")
    key = r["key"] if isinstance(r["key"], dict) else {}
    used_shot = (key.get("feed") or {}).get("shot_id")
    num = {"rm_version": r["version"], "gross_g": r["gross_weight_g"], "net_g": r["net_weight_g"],
           "rm_inr": round(float(r["net_rm_cost_inr"]), 4), "shot_id": used_shot}
    src = "shot 3D" if used_shot else "formula"
    txt = f"gross {r['gross_weight_g'] or 0:g} g ({src}), RM ₹{float(r['net_rm_cost_inr']):,.2f} (version {r['version']})"
    stale = ""
    if r["revision_id"] and ctx["rev_id"] and r["revision_id"] != ctx["rev_id"]:
        stale = "RM cost stored for an earlier part revision"
    now_shot = shot.latest(part_id, ctx["rev_id"]) if ctx["rev_id"] and pt in MOULD_TYPES else None
    if not stale and now_shot and used_shot != now_shot["id"]:
        stale = f"the shot 3D #{now_shot['id']} of the tool design is newer than the stored RM cost"
    return _r("Pass", f"{stale}: {txt}" if stale else txt, _h([r["id"]]), num, {"rm_cost_id": r["id"]}, stale=bool(stale))


def _sim1(part_id, pt, ctx):
    from . import register
    if pt == "sheet_metal":
        try:
            c = register.crack_check_result(part_id)
        except Exception as exc:  # noqa: BLE001
            return _r("Not run", f"crack check: {exc}"[:300])
        n = c.get("counts") or {}
        sig = _h([ctx["rev_id"], ctx["sheet"], n, c.get("worst")])
        red = [f"{x.get('feature')} {x.get('item') or ''}".strip() for x in c.get("rows") or [] if x.get("status") == "red"]
        if n.get("red"):
            return _r("Fail", f"crack check: {n.get('red')} red ({', '.join(red[:4])})", sig, n)
        return _r("Watch" if n.get("amber") else "Pass", f"crack check: {n.get('green', 0)} green, {n.get('amber', 0)} amber", sig, n)
    if pt == "forging":
        from . import forging_sim
        try:
            f = forging_sim.public(forging_sim.run(part_id))
        except Exception as exc:  # noqa: BLE001
            return _r("Not run", f"fill check: {exc}"[:300])
        fill = f.get("fill_pct")
        limit = (f.get("rules") or {}).get("underfill_pct") or 99
        sig = _h([ctx["rev_id"], fill, f.get("summary")])
        num = {"fill_pct": fill, "limit_pct": limit}
        if fill is None or fill < limit:
            return _r("Fail", f"fill {fill}% below {limit:g}%: under-fill", sig, num)
        return _r("Pass", f"fill {fill}%", sig, num)
    if pt in ("machined", "assembly", "fin", ""):
        return _r("N/A", "no part simulation for this process")
    got = register.simulation_kept(part_id)
    if not got:
        return _r("Not run", "Simulation 1 not worked out for the current data")
    res = got[2]
    corr = res.get("corrections") or []
    env = res.get("results") or {}
    num = {"cycle_s": env.get("cycle_s"), "clamp_t": env.get("clamp_t"), "corrections": len(corr),
           "machine": (res.get("machine") or {}).get("machine_id")}
    sig = register._simulation_key(part_id) or ""
    hard = [c for c in corr if c.startswith(SIM1_HARD)]
    if hard:
        return _r("Fail", "; ".join(hard), sig, num)
    return _r("Watch" if corr else "Pass", "; ".join(corr)[:500] if corr else "no correction needed", sig, num)


def _tool_design(part_id, pt, ctx):
    from . import design_check, register
    if pt in ("", "fin"):
        return _r("N/A", "no tool design for this process")
    if register.tool_design_kept(part_id) is None:
        return _r("Not run", "tool design not made for the current data")
    try:
        s = register.tool_design_summary(part_id)
        _, _, designs = register.tool_designs(part_id)
    except Exception as exc:  # noqa: BLE001
        return _r("Not run", f"tool design: {exc}"[:300])
    drev = max((int(des.get("design_rev") or 0) for _, des in designs), default=0)
    ctx["design_rev"] = drev
    review = [n for t in s["tools"] for n in (t.get("notes") or []) if str(n).startswith(design_check.PREFIX)]
    num = {"tools": len(s["tools"]), "design_rev": drev, "parts": sum(len(t.get("components") or []) for t in s["tools"]),
           "review_needed": len(review)}
    sig = _h([register._design_fingerprint(part_id, files=False), drev])
    if review:
        return _r("Watch", f"Rev{drev:02d}: " + "; ".join(review)[:400], sig, num)
    return _r("Pass", f"Rev{drev:02d}: {num['tools']} tool(s), {num['parts']} parts", sig, num)


def _sim2(part_id, pt, ctx):
    from . import process_basis, register
    if pt not in SIM2_TYPES:
        return _r("N/A", "no mould simulation for this process")
    if register.tool_design_kept(part_id) is None:
        return _r("Not run", "no tool design for the current data")
    run = process_basis._sim2_run(part_id, pt, ctx["rev"], check=True)
    stale = False
    if not run:                                 # a Simulation 2 on an older tool design / part revision: recorded, out of date
        with db.engine().connect() as conn:
            old = [r for r in conn.execute(select(db.sim_runs.c.id, db.sim_runs.c.rev, db.sim_runs.c.summary).where(
                db.sim_runs.c.part_id == part_id, db.sim_runs.c.kind == "flow").order_by(db.sim_runs.c.id.desc())).mappings()
                if ((r["summary"] or {}).get("settings") or {}).get("gate_from") == "design"]
        if not old:
            return _r("Not run", "no Simulation 2 (flow simulation with the mould design's gates) on the current tool design")
        run, stale = {"id": old[0]["id"], "rev": old[0]["rev"]}, True
    with db.engine().connect() as conn:
        summ = conn.execute(select(db.sim_runs.c.summary).where(db.sim_runs.c.id == run["id"])).scalar() or {}
    corr = summ.get("corrections") or []
    res = summ.get("results") or {}
    hard = [c for c in corr if c.startswith(SIM2_HARD + SIM2_DEFECTS) or any(x in c for x in SIM2_HARD_IN)]
    num = {"run_id": run["id"], "cycle_s": res.get("cycle_s"), "clamp_t": res.get("clamp_t"),
           "injection_bar": res.get("injection_bar"), "corrections": len(corr)}
    sig = _h([run.get("rev", ctx["rev"]) if stale else ctx["rev"], (summ.get("settings") or {}).get("design_sig")])
    src = {"sim_run": run["id"]}
    pre = OLDER + " / part revision: " if stale else ""
    if hard:
        return _r("Fail", f"{pre}run #{run['id']}: " + "; ".join(hard), sig, num, src, stale=stale)
    return _r("Watch" if corr else "Pass", f"{pre}run #{run['id']}: " + ("; ".join(corr)[:450] if corr else "no correction needed"),
              sig, num, src, stale=stale)


def _process_params(part_id, pt, ctx):
    from . import process_basis, register
    if pt not in ("plastic", "die_casting", "eps", "blow", "foundry", "sheet_metal", "forging"):
        return _r("N/A", "no process parameters for this process")
    if pt in process_basis.SIM2_TYPES and register.tool_design_kept(part_id) is None:
        b = {"source": "sim1", "provisional": True, "run_id": None, "machine": None, "label": process_basis.PROVISIONAL}
    else:
        try:
            b = process_basis.basis(part_id, pt, ctx["rev"], sim1={})
        except Exception as exc:  # noqa: BLE001
            return _r("Not run", f"process basis: {exc}"[:300])
    m = b.get("machine") or {}
    k = process_basis.key(b)
    num = {"source": b["source"], "run_id": b.get("run_id"), "machine": m.get("machine_id"), "machine_t": m.get("tonnage_t")}
    sig = _h([ctx["rev"], k])
    txt = (f"from {b.get('label')}" if not b.get("provisional") else "PROVISIONAL (Simulation 1)") + (
        f"; machine {m.get('machine_id') or ''} {float(m.get('tonnage_t') or 0):g} t" if m else "")
    return _r("Watch" if b.get("provisional") else "Pass", txt, sig, num)


def _fea(part_id, pt, ctx):
    from . import fea, register
    if pt not in FEA_TYPES:
        return _r("N/A", "no FEA for this tool type")
    if register.tool_design_kept(part_id) is None:
        return _r("Not run", "no tool design for the current data")
    try:
        s = fea.summary(part_id)
    except Exception as exc:  # noqa: BLE001
        return _r("Not run", f"FEA: {exc}"[:300])
    parts = [(t["name"], p) for t in s["tools"] for p in t["parts"]]
    cur = [(tn, p) for tn, p in parts if p.get("run") and not p.get("out_of_date")]
    if not parts:
        return _r("N/A", "no load-carrying tool part to check")
    stale = False
    if not cur:
        cur = [(tn, p) for tn, p in parts if p.get("run")]
        if not cur:
            return _r("Not run", f"FEA not run on tool design Rev{s['design_rev']:02d} with the current load")
        stale = True                            # runs on an older tool design / another load: recorded, out of date
    bad = [(tn, p) for tn, p in cur if p["run"].get("failed") or not p["run"].get("ok")]
    worst = max((p["run"].get("max_deflection_mm") or 0 for _, p in cur), default=0)
    loads = sorted({str(p["run"].get("load_source") or "") for _, p in cur})
    drev = s["design_rev"] if not stale else max(int(p["run"].get("checked_on", p["run"].get("design_rev")) or 0) for _, p in cur)
    num = {"design_rev": drev, "checked": len(cur), "of": len(parts), "over": len(bad), "max_defl_mm": worst}
    sig = _h([ctx["rev"], drev, loads])
    src = {"fea_runs": [p["run"]["id"] for _, p in cur]}
    pre = OLDER + " / load: " if stale else ""
    from . import fea_decisions
    failed = fea_decisions.lines(s["tools"])
    # lines that failed at their last check and do not go with risk: they block the outputs also while the FEA is to be run again
    more = {"open_lines": [f"{x['tool']} / {x['name']}" for x in failed if x["decision"] != "risk"]}
    if not stale and len(cur) < len(parts):
        # one check gives one revision, when all its lines are there: read while it ran, every finished die made a Fail revision of its own
        # (owner's part, 25 Dec 2026: Rev.06); the same after a Stop, or when only the corrected lines are still to be checked
        return _r("Not run", ("FEA running" if _fea_running(part_id, s) else "FEA to be run") + f": {len(cur)} of {len(parts)} parts checked"
                  + (f", {len(bad)} over the limit so far" if bad else "")) | more
    if bad:
        why = ", ".join(f"{tn} / {p['name']} ({_fea_why(p['run'])})" for tn, p in bad[:4])
        return _r("Fail", f"{pre}tool design Rev{drev:02d}: over the limit: {why}", sig, num, src, stale=stale) | more | (
            {} if stale else {"lines": failed})
    if stale:
        return _r("Pass", f"{pre}{len(cur)} parts within the limits on tool design Rev{drev:02d}", sig, num, src, stale=True)
    return _r("Pass", f"{len(cur)} parts within the limits on tool design Rev{s['design_rev']:02d}", sig, num, src)


def _fea_running(part_id: int, s: dict) -> bool:
    from . import sim_jobs
    return (s.get("last_job") or {}).get("status") in ("queued", "running") or (
        (sim_jobs.latest(part_id, "fea_fix") or {}).get("status") in ("queued", "running"))


def _fea_why(r: dict) -> str:
    if r.get("failed"):
        return "run failed: " + str(r.get("error") or "")[:100]
    out = []
    if not r.get("ok_deflection", True):
        out.append(f"bend {r.get('max_deflection_mm')} > {r.get('limit_deflection_mm')} mm")
    if not r.get("ok_stress", True):
        out.append(f"stress {r.get('max_von_mises_mpa')} > {r.get('limit_stress_mpa')} MPa")
    return "; ".join(out) or "not OK"


def _latest_tool_cost(part_id):
    with db.engine().connect() as conn:
        return conn.execute(select(db.tool_costs.c.id, db.tool_costs.c.version, db.tool_costs.c.revision_id,
                                   db.tool_costs.c.tool_capex_inr, db.tool_costs.c.created_at)
                            .where(db.tool_costs.c.part_id == part_id).order_by(db.tool_costs.c.version.desc()).limit(1)).mappings().first()


def _tool_cost(part_id, pt, ctx):
    if pt in ("", "fin"):
        return _r("N/A", "no tool cost for this process")
    r = _latest_tool_cost(part_id)
    if not r or not r["tool_capex_inr"]:
        return _r("Not run", "tool cost not stored")
    stale = bool(r["revision_id"] and ctx["rev_id"] and r["revision_id"] != ctx["rev_id"])
    num = {"tool_version": r["version"], "tool_inr": round(float(r["tool_capex_inr"]), 2)}
    if "design_rev" in ctx:
        num["design_rev"] = ctx["design_rev"]
    return _r("Pass", ("stored for an earlier part revision: " if stale else "") + f"tool ₹{float(r['tool_capex_inr']):,.0f} (version {r['version']})",
              _h([r["id"]]), num, {"tool_cost_id": r["id"]}, stale=stale)


def _tool_bom(part_id, pt, ctx):
    tc, td = ctx["obs"].get("tool_cost") or {}, ctx["obs"].get("tool_design") or {}
    if tc.get("result") == "N/A":
        return _r("N/A", tc.get("detail"))
    if tc.get("stale"):
        return _r("Not run", "the tool cost is out of date")
    if tc.get("result") not in ("Pass", "Watch") or td.get("result") not in ("Pass", "Watch"):
        miss = [LABEL[k] for k, o in (("tool_design", td), ("tool_cost", tc)) if o.get("result") not in ("Pass", "Watch")]
        return _r("Not run", "needs " + " and ".join(miss))
    num = {"tool_version": (tc.get("numbers") or {}).get("tool_version"), "design_rev": (td.get("numbers") or {}).get("design_rev"),
           "tool_inr": (tc.get("numbers") or {}).get("tool_inr")}
    return _r("Pass", f"tool design Rev{num['design_rev'] or 0:02d} with tool cost version {num['tool_version']}",
              _h([td.get("sig"), tc.get("sig")]), num)


def _output(part_id, pt, ctx):
    from . import output_pack
    try:
        ov = output_pack.overview(part_id)
    except Exception as exc:  # noqa: BLE001
        return _r("Not run", f"output packs: {exc}"[:300])
    done = [p for p in ov["packs"] if p["status"] == "done"]
    if not done:
        return _r("Not run", "no output pack made yet")
    p = done[0]
    stale = bool(ov["out_of_date"] and p is ov["packs"][0])
    num = {"pack_id": p["id"], "pack_rev": p["rev"], "items": len(p.get("items") or [])}
    with db.engine().connect() as conn:
        g = conn.execute(select(db.output_packs.c.gate).where(db.output_packs.c.id == p["id"])).scalar()
    risk = (g or {}).get("warnings") if isinstance(g, dict) else None
    return _r("Watch" if risk else "Pass", ("the part's data changed since " if stale else "") + f"{p['rev']}: {p.get('zip_name') or ''}",
              _h([p["id"]]), num, {"pack_id": p["id"]}, stale=stale)


OBSERVE = {"design_analysis": _design_analysis, "strip_layout": _strip_layout, "stage_drawings": _stage_drawings,
           "gross_weight": _gross_weight, "sim1": _sim1,
           "tool_design": _tool_design, "sim2": _sim2, "process_params": _process_params, "fea": _fea, "tool_bom": _tool_bom,
           "tool_cost": _tool_cost, "output": _output}


def observe(part_id: int, only: tuple | None = None) -> dict:
    """{step: _r(...)} on the part's current data (only: these steps and what they need)."""
    d, rev = _part(part_id)
    pt = part_type(part_id)
    ctx = {"rev": rev["rev"] if rev else "", "rev_id": rev["id"] if rev else None, "obs": {},
           "sheet": d.get("sheet_inputs"), "pt": pt}
    want = set(only or ORDER)
    if "tool_bom" in want:
        want |= {"tool_design", "tool_cost"}
    if "tool_cost" in want:
        want.add("tool_design")
    for k in OBS_ORDER:
        if k not in want:
            continue
        try:
            o = OBSERVE[k](part_id, pt, ctx) if rev or k == "output" else _r("Not run", "no 3D revision")
        except Exception as exc:  # noqa: BLE001 - one step that cannot be read never stops the others
            o = _r("Not run", f"could not be read: {exc}"[:300])
        ctx["obs"][k] = o
    return ctx["obs"] | {"_ctx": {"rev": ctx["rev"], "rev_id": ctx["rev_id"], "part_type": pt}}


# ---------------------------------------------------------------- records ----------

def _rows(part_id: int) -> dict:
    """{step: [revision rows, oldest first]}"""
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.step_revisions).where(db.step_revisions.c.part_id == part_id)
                            .order_by(db.step_revisions.c.step, db.step_revisions.c.rev)).mappings().all()
    out: dict = {k: [] for k in ORDER}
    for r in rows:
        out.setdefault(r["step"], []).append(dict(r))
    return out


def _change(old: dict | None, new: dict, ctx: dict) -> str:
    """What changed and why, in plain words."""
    if old is None:
        return "first revision" + (" (from the results saved before stage 78b)" if ctx.get("backfill") else "")
    on, nn = old.get("numbers") or {}, new.get("numbers") or {}
    bits = []
    if old.get("part_rev") != ctx["rev"]:
        bits.append(f"part revision {old.get('part_rev')} → {ctx['rev']}")
    for k, label in (("design_rev", "tool design"), ("tool_version", "tool cost version"), ("rm_version", "RM cost version")):
        if on.get(k) is not None and nn.get(k) is not None and on.get(k) != nn.get(k):
            bits.append(f"{label} {('Rev%02d' % on[k]) if k == 'design_rev' else on[k]} → "
                        f"{('Rev%02d' % nn[k]) if k == 'design_rev' else nn[k]}")
    for k, label in (("machine", "machine"), ("source", "process basis"), ("run_id", "simulation run"),
                     ("pack_rev", "output pack"), ("gross_g", "gross weight g"), ("tool_inr", "tool ₹"), ("fill_pct", "fill %"), ("mode", "die type"),
                     ("stages", "stages"), ("in_g", "goes in g"), ("scrap_g", "scrap g")):
        if on.get(k) != nn.get(k) and (on.get(k) is not None or nn.get(k) is not None):
            say = lambda v: DIE_TYPE.get(v, v)                 # noqa: E731
            bits.append(f"{label} {say(on.get(k))} → {say(nn.get(k))}")
    if old.get("result") != new["result"]:
        bits.append(f"result {old.get('result')} → {new['result']}")
    return "; ".join(bits) or "own inputs changed (part data, rules or master data)"


def refresh(part_id: int, ran: tuple = (), user: str | None = None, only: tuple | None = None) -> dict:
    """Record new step revisions where a step's own input or result changed; returns status() of the part.
    ran: steps that were just run again (their made_from is brought up to date even when nothing in them changed).
    only: observe and record these steps only (the gate: the checks); the others keep their stored revisions."""
    from . import register
    who = user or register.user()
    new_revs = []
    with _LOCK:
        obs = observe(part_id, only)
        ctx = obs.pop("_ctx")
        rows = _rows(part_id)
        backfill = not any(rows.values())
        cur: dict = {}
        unchanged = _unchanged(part_id, obs, rows, ctx["rev"])
        cost_ok = _cost_is_current(part_id, obs, rows)
        with db.engine().begin() as conn:
            for k in OBS_ORDER:
                hist = rows.get(k) or []
                last = hist[-1] if hist else None
                o = obs.get(k)
                if o is not None:
                    made_from = {s: cur[s] for s in ORDER[:ORDER.index(k)] + list(USES.get(k, ())) if s in cur}
                    if o["result"] in ("Pass", "Watch", "Fail"):
                        if last is not None and last["sig"] != o["sig"] and k in unchanged:      # same content: no new revision
                            conn.execute(db.step_revisions.update().where(db.step_revisions.c.id == last["id"]).values(sig=o["sig"]))
                            last["sig"] = o["sig"]
                        if last is None or last["sig"] != o["sig"] or last["result"] != o["result"]:
                            vals = dict(part_id=part_id, step=k, rev=(last["rev"] + 1) if last else 0, part_rev=ctx["rev"],
                                        result=o["result"], sig=o["sig"], made_from=made_from,
                                        change=_change(last, o, ctx | {"backfill": backfill})[:500], detail=o["detail"],
                                        numbers=o["numbers"], source=o["source"], created_by=who, created_at=_now(),
                                        confirmed_at=_now())
                            vals["id"] = conn.execute(db.step_revisions.insert().values(**vals)).inserted_primary_key[0]
                            hist.append(vals)
                            rows[k] = hist
                            if last is not None:
                                new_revs.append(k)
                                register._log(conn, "part", part_id, "step_revision",
                                              {"step": k, "rev": vals["rev"], "result": o["result"], "change": vals["change"]})
                            last = vals
                        elif k in ran or (last.get("detail") or "").startswith(OLDER) != o["detail"].startswith(OLDER) or ((last.get("made_from") or {}) != made_from and (
                                not _derived_stale(k, last, made_from) or (k == "tool_cost" and cost_ok))):
                            conn.execute(db.step_revisions.update().where(db.step_revisions.c.id == last["id"])
                                         .values(made_from=made_from, confirmed_at=_now(), detail=o["detail"]))
                            last["made_from"] = made_from
                if last is not None:
                    cur[k] = last["rev"]
                if k == "tool_cost" and last is not None and "tool_bom" in obs and obs["tool_bom"]["result"] != "N/A" and _derived_stale(k, last, cur):
                    obs["tool_bom"] = _r("Not run", "the tool cost is of an earlier tool design: run it again")     # the BOM is that cost's BOM
            _close_risks(conn, part_id, rows, who)
            if (obs.get("fea") or {}).get("lines") and rows.get("fea"):
                from . import fea_decisions
                fea_decisions.sync_risk(conn, part_id, obs["fea"]["lines"], rows["fea"][-1])
        _keep(part_id, obs, rows)
    _GATE_MEMO.pop(part_id, None)
    if user not in ("auto re-run", "output pack"):
        from . import step_runner                    # owner's decision 3: out-of-date steps run again by themselves
        stale = [k for k, o in obs.items() if k in step_runner.RUNNABLE and rows.get(k)
                 and (o["result"] == "Not run" or o.get("stale"))]
        if new_revs or stale:
            step_runner.start(part_id, ("new revision of " + ", ".join(LABEL[k] for k in new_revs)) if new_revs
                              else "out of date: " + ", ".join(LABEL[k] for k in stale), fresh=bool(new_revs))
    return status(part_id, obs, rows)


def _unchanged(part_id: int, obs: dict, rows: dict, part_rev: str) -> set:
    """Steps about the part itself whose data moved but whose content is the same as in their kept latest revision. Cause (25 Dec
    2026): an FEA correction of the die is stored with the part's sheet inputs, so Simulation 1 got a Rev01 with nothing in it changed; a
    stored tool cost is part of the tool design's fingerprint, so the design got one more revision and its cost 'Run again'."""
    from . import step_view
    out = set()
    for k in step_view.SNAPSHOT:
        o, last = obs.get(k), (rows.get(k) or [None])[-1]
        if o and last and o["result"] == last["result"] and o["sig"] != last["sig"] and last["part_rev"] == part_rev:
            try:
                if step_view.same_content(part_id, k, last["rev"]):
                    out.add(k)
            except Exception:  # noqa: BLE001 - cannot be compared: a new revision, as before
                pass
    return out


def _keep(part_id: int, obs: dict, rows: dict) -> None:
    """Store what each step shows with its latest revision, once (step_view.keep): an earlier revision can be opened later."""
    from . import step_view
    pt = part_type(part_id)
    for k in step_view.SNAPSHOT:
        o, last = obs.get(k), (rows.get(k) or [None])[-1]
        if not o or not last or o.get("stale") or o["result"] not in ("Pass", "Watch", "Fail") or last["sig"] != o["sig"]:
            continue
        def still(k=k, sig=o["sig"]):
            d, rev = _part(part_id)
            ctx = {"rev": rev["rev"] if rev else "", "rev_id": rev["id"] if rev else None, "obs": {}, "sheet": d.get("sheet_inputs"), "pt": pt}
            return OBSERVE[k](part_id, pt, ctx)["sig"] == sig
        try:
            step_view.keep(part_id, k, last["rev"], still)
        except Exception:  # noqa: BLE001 - keeping must not break the page; tried again when the steps are read next
            import logging
            logging.getLogger(__name__).exception("step revision %s %s of part %s was not kept", k, last["rev"], part_id)


def record_quiet(part_id: int) -> None:
    """Record what a step just made (after a page / job made it); never raises - recording must not break the page."""
    try:
        refresh(part_id)
    except Exception:  # noqa: BLE001
        pass


# Steps whose own signature does not hold the earlier steps they are made from: out of date when an earlier step it uses moved on
DERIVED = {"tool_cost": ("tool_design",), "tool_bom": ("tool_design", "tool_cost")}


def _derived_stale(k: str, last: dict, made_from: dict) -> bool:
    mf = last.get("made_from") or {}
    return any(s in made_from and mf.get(s) is not None and made_from[s] > mf[s] for s in DERIVED.get(k, ()))


def stored_stale(k: str, last: dict, now_revs: dict) -> bool:
    """Out of date as far as the stored revisions tell (parts list: nothing is worked out): a check of an older tool design too."""
    mf = last.get("made_from") or {}
    older = k in ("sim2", "fea") and ((last.get("detail") or "").startswith(OLDER) or mf.get("tool_design", 10**6) < now_revs.get("tool_design", 0))
    return older or _derived_stale(k, last, now_revs)


def _cost_is_current(part_id: int, obs: dict, rows: dict) -> bool:
    """The latest stored tool cost is what the present data gives: working it out again would store nothing. A correction stores its
    cost before the new 3D is made, so the cost was noted with the earlier design and said 'Run again' (owner's part, 25 Dec 2026)."""
    last, design = (rows.get("tool_cost") or [None])[-1], (rows.get("tool_design") or [None])[-1]
    o = obs.get("tool_design") or {}
    if last is None or design is None or "tool_cost" not in obs or o.get("result") not in ("Pass", "Watch"):
        return False
    if o["sig"] == design["sig"] and (last.get("made_from") or {}).get("tool_design") == design["rev"]:
        return True                                  # nothing moved: not asked
    from . import register
    try:
        with db.engine().connect() as conn:
            key = conn.execute(select(db.tool_costs.c.key).where(db.tool_costs.c.part_id == part_id)
                               .order_by(db.tool_costs.c.version.desc()).limit(1)).scalar()
        return bool(key) and register._same_key(key, register._tool_compute(part_id)["key"])
    except Exception:  # noqa: BLE001 - cannot be worked out: it is run again
        return False


def _close_risks(conn, part_id: int, rows: dict, who: str) -> None:
    open_ = conn.execute(select(db.risk_acceptances).where(db.risk_acceptances.c.part_id == part_id,
                                                           db.risk_acceptances.c.closed_at.is_(None))).mappings().all()
    for r in open_:
        hist = rows.get(r["step"]) or []
        later = [h for h in hist if h["rev"] > r["step_rev"]]
        # owner, 30 Dec 2026: a new revision of Simulation 1 / 2 that fails too needs its own decision (the FEA decides line by line)
        if later and (later[-1]["result"] != "Fail" or r["step"] in ("sim1", "sim2")):
            conn.execute(db.risk_acceptances.update().where(db.risk_acceptances.c.id == r["id"]).values(
                closed_at=_now(), closed_note=f"{LABEL[r['step']]} Rev{later[-1]['rev']:02d} {later[-1]['result']}"))


def _public(r: dict | None) -> dict | None:
    if not r:
        return None
    out = {k: r.get(k) for k in ("id", "step", "rev", "part_rev", "result", "made_from", "change", "detail", "numbers", "source",
                                 "created_by")}
    for k in ("created_at", "confirmed_at"):
        v = r.get(k)
        out[k] = v.isoformat(timespec="seconds") if hasattr(v, "isoformat") else v
    return out


def risks(part_id: int, open_only: bool = False) -> list[dict]:
    with db.engine().connect() as conn:
        q = select(db.risk_acceptances).where(db.risk_acceptances.c.part_id == part_id)
        if open_only:
            q = q.where(db.risk_acceptances.c.closed_at.is_(None))
        rows = conn.execute(q.order_by(db.risk_acceptances.c.id.desc())).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("accepted_at", "closed_at"):
            if d.get(k):
                d[k] = d[k].isoformat(timespec="seconds")
        d["label"] = LABEL.get(d["step"], d["step"])
        out.append(d)
    return out


def _states(obs: dict, rows: dict, keys) -> list[dict]:
    open_risks = {r["step"]: r for r in risks(rows.get("_part_id") or 0, open_only=True)} if rows.get("_part_id") else {}
    cur = {k: (rows.get(k) or [None])[-1] for k in ORDER}
    from . import step_decide
    decided = step_decide.current(rows["_part_id"], cur) if rows.get("_part_id") else {}
    now_revs = {s: cur[s]["rev"] for s in ORDER if cur.get(s)}
    out = []
    for k in keys:
        o, last = obs.get(k), cur[k]
        hist = rows.get(k) or []
        if o is None:                                   # not observed now (gate): its stored state
            state = last["result"] if last else "Not run"
            now = (last or {}).get("detail") or ""
        else:
            now = o["detail"]
            if o["result"] == "N/A":
                state = "N/A"
            elif o["result"] == "Not run":
                state = "Out of date" if last else "Not run"
            elif o.get("stale"):
                state = "Out of date"
            elif last and _derived_stale(k, last, now_revs):
                state = "Out of date"
            else:
                state = last["result"] if last else o["result"]
        risk = open_risks.get(k)
        dec = decided.get(k)
        if risk and state in ("Fail", "Watch") and (k in CHECKS or risk["step_rev_id"] == (last or {}).get("id")):
            state = "Risk"
        # owner, 2 Jan 2027 (rule 2): the decision table closes a Watch or Fail step: every point OK -> "OK" (done), one or more
        # Go with risk -> "Risk" (done, risk accepted). A change on a row leaves the step open for its next revision.
        if dec and dec["closed"] and state in ("Fail", "Watch", "Risk"):
            state = "Risk" if dec["risk"] else "OK"
        out.append({"step": k, "label": LABEL[k], "state": state, "now": now, "check": k in CHECKS,
                    "open_lines": (o or {}).get("open_lines") or [], "latest": _public(last), "revisions": [_public(h) for h in reversed(hist)], "risk": risk,
                    "decision": dec})
    # owner, 2 Jan 2027 (Rear Cover run): "no tick until final". Tool / mould cost and Gross weight were a green Pass right after the
    # upload: a cost from the estimate (Stage C, gross weight by formula) counted as done. While the tool design is not done (Pass, OK
    # or Go with risk) they are an estimate: same state and numbers, marked so the page shows them without the done colour and tick.
    by = {x["step"]: x for x in out}
    td = by.get("tool_design")
    final = td is None or td["state"] in ("Pass", "OK", "Risk", "N/A")
    for k in ("tool_cost", "gross_weight"):
        if k in by:
            by[k]["estimate"] = by[k]["state"] == "Pass" and not final
    return out


def status(part_id: int, obs: dict | None = None, rows: dict | None = None) -> dict:
    """The Revisions tab: per step its state now, its latest revision and its history; the set revisions (output packs)."""
    if obs is None:
        return refresh(part_id)
    rows = dict(rows if rows is not None else _rows(part_id), _part_id=part_id)
    steps = _states(obs, rows, ORDER)
    from . import step_runner
    return {"part_id": part_id, "steps": steps, "sets": sets(part_id), "gate": _gate_from(steps),
            "runner": step_runner.state(part_id), "risks": risks(part_id), "part_cost": part_cost_state(part_id, steps)}


def part_cost_state(part_id: int, steps: list | None = None) -> dict:
    """Owner, 2 Jan 2027 ("first process step and output pickup data"): Part costing is a step of its own in the list, after Tool /
    mould cost and Gross weight. Root cause of "Rev.00, no green tick" with a saved part cost: the step had no result at all (only its
    version number), and the pack made the part cost files from whatever cost there was.
    {state: Pass | Out of date | Waits | None, word, version}: Pass = the saved part cost is the one worked out now, and the tool
    cost and gross weight it is made from are done; Out of date = something it is made from changed since it was saved (save it
    again); Waits = the tool cost or gross weight is not done."""
    from . import register
    versions = register.piece_versions(part_id)
    if not versions:
        return {"state": None, "word": "", "version": None}
    v = versions[0]
    if steps is None:                                 # pages and the pack: the stored revisions only (nothing is worked out)
        rows = _rows(part_id)
        last = {k: h[-1] for k, h in rows.items() if h and not k.startswith("_")}
        now_revs = {k: r["rev"] for k, r in last.items()}
        from . import step_decide
        final = "tool_design" not in last or last["tool_design"]["result"] in ("Pass", "N/A") or bool(
            (step_decide.current(part_id, last).get("tool_design") or {}).get("closed"))
        steps = [{"step": k, "state": "Out of date" if stored_stale(k, last[k], now_revs) else last[k]["result"],
                  "estimate": not final} for k in ("tool_cost", "gross_weight") if k in last]
    by = {x["step"]: x for x in steps}
    done = ("Pass", "OK", "Risk", "N/A")
    for k in ("tool_cost", "gross_weight"):
        st = by.get(k)
        if st and (st["state"] not in done or st.get("estimate")):
            return {"state": "Waits", "word": f"waits for {LABEL[k]}", "version": v["version"]}
    try:                                              # the saved cost against the cost worked out now (same key = up to date)
        why = register.piece_summary(part_id)["outdated"]
    except Exception:  # noqa: BLE001
        why = ""
    if why:
        return {"state": "Out of date", "word": "save the part cost again: " + why[0].lower() + why[1:], "version": v["version"]}
    return {"state": "Pass", "word": "Pass", "version": v["version"]}


def sets(part_id: int) -> list[dict]:
    """Set revisions (owner's decision 5): every output pack Rev.00, Rev.01 … with the step revisions it was made from."""
    from . import output_pack
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.output_packs.c.id, db.output_packs.c.rev_no, db.output_packs.c.status, db.output_packs.c.steps,
                                   db.output_packs.c.gate, db.output_packs.c.created_by, db.output_packs.c.created_at)
                            .where(db.output_packs.c.part_id == part_id).order_by(db.output_packs.c.rev_no.desc())).mappings().all()
    out = []
    for r in rows:
        out.append({"pack_id": r["id"], "rev": output_pack.rev_label(r["rev_no"]), "status": r["status"],
                    "steps": r["steps"] or {}, "gate": r["gate"],
                    "created_by": r["created_by"], "created_at": r["created_at"].isoformat(timespec="seconds") if r["created_at"] else None})
    return out


# ---------------------------------------------------------------- gate ----------

def _gate_from(steps: list[dict]) -> dict:
    blocked, risky, not_run = [], [], []
    for s in steps:
        if not s["check"]:
            continue
        last = s["latest"] or {}
        if s.get("open_lines"):                          # FEA: every failed line needs a pass or a Go with risk (owner, 25 Dec 2026)
            n = len(s["open_lines"])
            blocked.append({"step": s["step"], "label": s["label"], "rev": last.get("rev"), "lines": s["open_lines"],
                            "detail": f"{n} failed line{'' if n == 1 else 's'} without a pass or a Go with risk: {', '.join(s['open_lines'][:4])}"
                                      + (f" and {n - 4} more" if n > 4 else "")})
        elif s["state"] == "OK" and last.get("result") == "Fail" and s.get("decision"):
            d = s["decision"]
            risky.append({"step": s["step"], "label": s["label"], "rev": last.get("rev"), "detail": last.get("detail") or s["now"],
                          "reason": "decided OK", "by": d["by"], "at": d["at"] or ""})
        elif s["state"] == "Fail":
            blocked.append({"step": s["step"], "label": s["label"], "rev": last.get("rev"), "detail": last.get("detail") or s["now"]})
        elif s["state"] == "Risk" and s.get("risk"):
            r = s["risk"]
            risky.append({"step": s["step"], "label": s["label"], "rev": r["step_rev"], "detail": r["detail"], "reason": r["reason"],
                          "by": r["accepted_by"], "at": r["accepted_at"]})
        elif s["state"] in ("Not run", "Out of date"):
            not_run.append({"step": s["step"], "label": s["label"], "state": s["state"], "detail": s["now"]})
    warn = [f"RISK ACCEPTED: {x['label']} Rev{x['rev']:02d} Fail ({x['detail'][:160]}) - accepted by {x['by']} on {x['at'][:10]}: "
            f"{x['reason']}" for x in risky]
    warn += [f"Made without check: {x['label']} {x['state'].lower()}" for x in not_run]
    where = [t for on, t in ((any(not x.get("lines") for x in blocked), "Choose Fix (back into the loop) or Go with risk (with a reason) on the "
                              "part's Revisions tab."), (any(x.get("lines") for x in blocked), "On the FEA page choose Do correction or Go with "
                              "risk for each failed line; a corrected line must pass its new check.")) if on]
    msg = ("Blocked: " + "; ".join(x["label"] + (f" Rev{x['rev']:02d}" if x["rev"] is not None else "") + f" Fail ({x['detail'][:200]})"
                                   for x in blocked) + ". " + " ".join(where)) if blocked else ""
    return {"blocked": blocked, "risks": risky, "not_run": not_run, "warnings": warn, "message": msg}


_GATE_MEMO: dict = {}
GATE_MEMO_S = 120


def gate(part_id: int, user: str | None = None) -> dict:
    """The checks (Simulation 1, Simulation 2, FEA) on the part's current data, recorded: {blocked, risks, not_run, warnings,
    message}. Kept for GATE_MEMO_S while the part's data (runs included) and its risks are the same: the output pack asks for
    it before each cost file."""
    from . import saved_files
    with db.engine().connect() as conn:
        nr = list(conn.execute(select(db.risk_acceptances.c.id, db.risk_acceptances.c.closed_at)
                               .where(db.risk_acceptances.c.part_id == part_id)))
        nr.append(conn.execute(select(func.max(db.fea_decisions.c.id)).where(db.fea_decisions.c.part_id == part_id)).scalar())
        nr.append(conn.execute(select(func.max(db.step_decisions.c.id)).where(db.step_decisions.c.part_id == part_id)).scalar())
    key = (saved_files.state_hash(saved_files.part_state(part_id)), str(nr))
    hit = _GATE_MEMO.get(part_id)
    if hit and hit[0] == key and time.time() - hit[1] < GATE_MEMO_S:
        return hit[2]
    st = refresh(part_id, user=user, only=CHECKS)
    g = _gate_from([s for s in st["steps"] if s["check"]])
    _GATE_MEMO[part_id] = (key, time.time(), g)
    return g


class Blocked(Exception):
    """Not a ValueError: the pages' error wrappers must not turn it into a plain 400 (main answers 409 with the choices)."""
    def __init__(self, g: dict):
        super().__init__(g["message"])
        self.gate = g


def require(part_id: int) -> dict:
    """The gate of the Tool BOM, tool / part cost files and the output pack: raises Blocked while a check is Fail without an
    accepted risk; else the gate (its warnings go on the outputs)."""
    g = gate(part_id)
    if g["blocked"]:
        raise Blocked(g)
    return g


# ---------------------------------------------------------------- Fix / Go with risk ----------

def go_with_risk(part_id: int, step: str, reason: str, user: dict | None) -> dict:
    """Owner's decisions 1-2: any logged-in user; kept for ever (who, when, which check, the numbers). The reason may stay empty
    (owner, 2 Jan 2027: "reason is option - i may type or not")."""
    from . import register
    if step not in CHECKS:
        raise StepError(f"Go with risk is for a failed check ({', '.join(LABEL[k] for k in CHECKS)}).")
    reason = (reason or "").strip()                 # owner, 2 Jan 2027: the reason is optional
    st = refresh(part_id)
    s = next(x for x in st["steps"] if x["step"] == step)
    if s["state"] == "Risk":
        raise StepError(f"{LABEL[step]} Rev{s['risk']['step_rev']:02d}: the risk is already accepted.")
    if s["state"] != "Fail":
        raise StepError(f"{LABEL[step]} is {s['state']}, not Fail: there is no risk to accept.")
    last = s["latest"]
    who = (user or {}).get("name") or (user or {}).get("username") or register.user()
    if step == "fea":                                # the same choice for every line that has none yet (FEA page: line by line)
        from . import fea, fea_decisions
        rows = [x for x in fea_decisions.lines(fea.summary(part_id)["tools"]) if not x["out_of_date"] and x["decision"] != "risk"]
        fea_decisions.save(part_id, [{"run_id": x["run_id"], "decision": "risk", "reason": reason} for x in rows], who)
        st = refresh(part_id)
        risk = next(x for x in st["steps"] if x["step"] == step)["risk"] or {}
        with db.engine().begin() as conn:
            register._log(conn, "part", part_id, "risk_accepted", {"step": step, "rev": last["rev"], "reason": reason[:300],
                                                                   "detail": (last["detail"] or "")[:300]})
        return {"risk_id": risk.get("id")} | st
    with db.engine().begin() as conn:
        rid = conn.execute(db.risk_acceptances.insert().values(
            part_id=part_id, step=step, step_rev_id=last["id"], step_rev=last["rev"], part_rev=last["part_rev"], reason=reason[:1000],
            detail=last["detail"], numbers=last["numbers"], accepted_by=who, accepted_at=_now())).inserted_primary_key[0]
        register._log(conn, "part", part_id, "risk_accepted",
                      {"step": step, "rev": last["rev"], "reason": reason[:300], "detail": (last["detail"] or "")[:300]})
    return {"risk_id": rid} | status(part_id)


FIX = {"sim1": ("simulation", "Fix part 3D (stage 79): the Simulation page's 'Fix part 3D' makes one corrected draft (corners, "
                               "holes, box corners, ribs, walls, coring, draft, bend radius) to approve as a new part revision, "
                               "and lists for CAD what the rules do not change; or upload a corrected part revision."),
       "sim2": ("simulation", "Fix mould design (stage 80): the Simulation page's 'Fix mould design' makes one draft of the "
                               "fixes (vent, overflow, vacuum valve, bubbler / jet cooler, squeeze pin, added gate) to approve as "
                               "tool design Rev n+1; Simulation 2 then runs again by itself. Walls too thin for EPS beads: the part "
                               "designer, or Go with risk."),
       "fea": ("fea", "Fix the tool design: on the FEA page press 'Fix until pass' - one approval (with a cost ceiling), then "
                      "the corrections (parallels / pillars, thicker plate or shoe, bigger mould base) run as tool design Rev n+1, "
                      "n+2 ... with the FEA after each, until it passes.")}


def fix(part_id: int, step: str, note: str, user: dict | None) -> dict:
    """Owner's decision 1: Fix = no output; the part goes back into the loop. The choice is recorded; the answer says where the
    fix is made."""
    from . import register
    if step not in CHECKS:
        raise StepError("Fix is for a failed check.")
    st = refresh(part_id)
    s = next(x for x in st["steps"] if x["step"] == step)
    if s["state"] not in ("Fail", "Risk"):
        raise StepError(f"{LABEL[step]} is {s['state']}, not Fail: nothing to fix.")
    who = (user or {}).get("username") or (user or {}).get("name") or register.user()
    with db.engine().begin() as conn:
        register._log(conn, "part", part_id, "fix_chosen",
                      {"step": step, "rev": (s["latest"] or {}).get("rev"), "note": (note or "")[:300], "by": who})
    tab, how = FIX[step]
    return {"step": step, "tab": tab, "how": how}
