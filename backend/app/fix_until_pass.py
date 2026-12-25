"""FEA "Fix until pass" (roadmap stage 78c, round R3; owner's decisions 17 Dec 2026).

    1. One approval: any logged-in user approves once, with a cost ceiling (default fix_cost_ceiling_pct = 10 % of the tool
       cost at the approval, Design rules; changeable at each approval). Who, when, the ceiling and the note are kept for ever
       (History "fea_fix_approved").
    2. Then the software works by itself, in the background: FEA on the current tool design → if a part is over a limit, the
       next correction (moulds: support pillars, then a thicker B plate, then the next bigger mould base; sheet-metal dies:
       parallels, a thicker shoe up to shoe_max_mm, then beyond it up to shoe_fix_max_mm) → a new tool design revision with
       its tool and part cost → FEA again ... until Pass.
    3. It stops at: Pass; no correction left within the design rules (then Fix in the part 3D / design rules or Go with risk);
       the tool cost above the ceiling (the last revision is kept; FEA is not run on it; approve again with a higher ceiling,
       or go back); fix_max_steps corrections in one approval.
Each step is its own tool design revision (the Revisions tab shows them); every result is in History "fea_fix_until_pass".
Steel grade (owner's decision "Limit per steel grade"): every FEA part is checked against the allowed stress of its own steel
(Tool materials allow_stress_mpa); a mould insert still over it gets the next stronger steel of the same use (cheapest that
holds the stress). A better grade raises the allowed stress only; it does not reduce bending (all steels are about equally stiff)."""

from __future__ import annotations

import threading
import time

from . import mould_db

TYPES = ("plastic", "die_casting", "sheet_metal")
RULES = (
    ("fix_cost_ceiling_pct", 10.0, "%", "FEA Fix until pass (stage 78c R3): the fixes may add at most this share to the tool cost at "
                                        "the approval before the software stops and asks again"),
    ("fix_max_steps", 8.0, "steps", "FEA Fix until pass (stage 78c R3): most corrections made after one approval"),
)
_LAST: dict[int, dict] = {}
_LOCK = threading.Lock()


class FixError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules of round R3 when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for pt in TYPES:
        for name, value, unit, desc in RULES:
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": value, "text": "", "unit": unit,
                                          "description": desc, "is_example": True})
                added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules(part_type: str) -> dict:
    r = mould_db.design_rules(part_type)
    out = {}
    for k, default, *_ in RULES:
        v = (r.get(k) or {}).get("value")
        out[k] = float(v) if v not in (None, "") else default
    return out


def _part_type(part_id: int) -> str:
    from . import output_pack
    return output_pack.part_type(part_id)


def _module(part_id: int):
    from . import die_support, mould_support
    return mould_support if _part_type(part_id) in mould_support.TYPES else die_support


def _capex(part_id: int) -> float:
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    return float(d.get("tool_capex_inr") or d.get("tool_cost_inr") or 0)


def fea_state(part_id: int) -> dict:
    """{state: Pass | Fail | Not run, over: [...], design_rev} of the FEA on the current tool design and load."""
    from . import fea
    s = fea.summary(part_id)
    parts = [(t["name"], p) for t in s["tools"] for p in t["parts"]]
    cur = [(tn, p) for tn, p in parts if p.get("run") and not p.get("out_of_date")]
    if not parts:
        return {"state": "N/A", "over": [], "design_rev": s["design_rev"]}
    if len(cur) < len(parts):
        return {"state": "Not run", "over": [], "design_rev": s["design_rev"]}
    over = [{"tool": tn, "part": p["name"], "deflection_mm": p["run"].get("max_deflection_mm"),
             "stress_mpa": p["run"].get("max_von_mises_mpa"), "failed": bool(p["run"].get("failed"))}
            for tn, p in cur if (p["run"].get("failed") or not p["run"].get("ok")) and (p.get("decision") or {}).get("decision") != "risk"]
    return {"state": "Fail" if over else "Pass", "over": over, "design_rev": s["design_rev"]}


def proposal(part_id: int) -> dict:
    """What the approval screen shows: the FEA state, the first correction (before / after, why), the tool cost now and the
    default ceiling. Nothing is changed."""
    pt = _part_type(part_id)
    if pt not in TYPES:
        raise FixError("FEA Fix until pass is for moulds (plastic, die casting) and sheet-metal dies.")
    R = rules(pt)
    st = fea_state(part_id)
    first, stopped = None, []
    if st["state"] == "Fail":
        try:
            p = _module(part_id).propose(part_id)
            first, stopped = (p.get("dies") or [None])[0], p.get("stopped") or []
        except Exception as exc:  # noqa: BLE001 - shown on the screen
            stopped = [{"why": str(exc)}]
    cost = _capex(part_id)
    return {"part_id": part_id, "part_type": pt, "fea": st, "first_step": first, "stopped": stopped,
            "tool_cost_inr": round(cost, 2), "ceiling_pct": R["fix_cost_ceiling_pct"], "max_steps": int(R["fix_max_steps"]),
            "can_start": st["state"] in ("Fail", "Not run"), "last": last(part_id)}


def last(part_id: int) -> dict | None:
    with _LOCK:
        return _LAST.get(part_id)


def start(part_id: int, ceiling_pct: float | None = None, note: str = "") -> dict:
    """Owner's decision 4: one approval, then the steps run by themselves in a background job."""
    from . import auth, register, sim_jobs
    pt = _part_type(part_id)
    if pt not in TYPES:
        raise FixError("FEA Fix until pass is for moulds (plastic, die casting) and sheet-metal dies.")
    who = register.user()
    if auth.server_mode() and not auth.current():
        raise FixError("Log in to approve a fix.")
    R = rules(pt)
    pct = R["fix_cost_ceiling_pct"] if ceiling_pct in (None, "") else float(ceiling_pct)
    if pct < 0:
        raise FixError("The cost ceiling cannot be negative.")
    st = fea_state(part_id)
    if st["state"] == "Pass":
        raise FixError("Nothing to fix: every line of the FEA passes on the current tool design or goes with risk "
                       "(choose Do correction for a line on the FEA page to have it corrected).")
    if st["state"] == "N/A":
        raise FixError("No load-carrying tool part to check.")
    base = _capex(part_id)
    approval = {"by": who, "at": time.strftime("%Y-%m-%d %H:%M"), "ceiling_pct": pct, "tool_cost_inr": round(base, 2),
                "max_steps": int(R["fix_max_steps"]), "note": str(note or "").strip()[:500]}
    with register.db.engine().begin() as conn:
        register._log(conn, "part", part_id, "fea_fix_approved", approval)
    res = {"status": "running", "approval": approval, "steps": [], "result": None, "message": "Starting"}
    with _LOCK:
        _LAST[part_id] = res

    def work(progress):
        return _loop(part_id, res, base, pct, int(R["fix_max_steps"]), progress)

    job = sim_jobs.start(part_id, "fea_fix", work, who)
    res["job_id"] = job["id"]
    return {"job": job, "approval": approval}


def _loop(part_id: int, res: dict, base: float, pct: float, max_steps: int, progress) -> int | None:
    from . import apart, sim_jobs, step_revs
    mod = _module(part_id)
    ceiling = base * (1 + pct / 100.0)
    made = 0
    last_run = None
    try:
        while True:
            st = fea_state(part_id)
            if st["state"] == "Not run":
                progress(5 + min(90, made * 90 / max(1, max_steps)), f"FEA on tool design Rev{st['design_rev']:02d}")
                last_run = apart.call("fea", "run_last_id", part_id,
                                      progress=lambda p, t: progress(5 + min(90, made * 90 / max(1, max_steps)), t)) or last_run
                step_revs.record_quiet(part_id)
                st = fea_state(part_id)
            if res["steps"]:
                res["steps"][-1]["fea"] = st["state"]
                res["steps"][-1]["over"] = st["over"]
            if st["state"] == "Pass":
                return _end(part_id, res, "Pass", f"Pass on tool design Rev{st['design_rev']:02d} after {made} correction(s).", last_run)
            if st["state"] != "Fail":
                return _end(part_id, res, "Stopped", f"FEA {st['state']} on tool design Rev{st['design_rev']:02d}.", last_run)
            if made >= max_steps:
                return _end(part_id, res, "Stopped", f"{made} corrections made (fix_max_steps {max_steps}) and the FEA still fails: "
                                                      "approve again or Go with risk.", last_run)
            p = mod.propose(part_id)
            if not p.get("dies"):
                why = "; ".join(f"{x.get('name', '')}: {x['why']}" for x in p.get("stopped") or []) or \
                      "no correction offered for the part over the limit"
                return _end(part_id, res, "No fix left", f"No further correction within the design rules: {why}. "
                                                         "Choose a design rule change or Go with risk.", last_run)
            x = p["dies"][0]
            progress(5 + min(90, made * 90 / max(1, max_steps)), f"Correction {made + 1}: {x['why'][:120]}")
            note = f"Fix until pass, step {made + 1} (approved by {res['approval']['by']} {res['approval']['at']})"
            out = mod.apply(part_id, note) if mod.__name__.endswith("mould_support") else mod.apply(part_id, None, note)
            made += 1
            cost = _capex(part_id)
            res["steps"].append({"step": made, "design_rev": out["design_rev"], "what": x["why"], "lever": x.get("lever") or "support",
                                 "before": x["before"], "after": x["after"], "tool_cost_inr": round(cost, 2),
                                 "cost_change_pct": round((cost / base - 1) * 100, 2) if base else None, "fea": "Not run"})
            step_revs.record_quiet(part_id)
            if base and cost > ceiling + 1e-6:
                return _end(part_id, res, "Cost ceiling",
                            f"Tool cost {cost:,.0f} is {(cost / base - 1) * 100:+.1f}% against the approval ({base:,.0f}), above the "
                            f"ceiling of {pct:g}%: tool design Rev{out['design_rev']:02d} is kept, its FEA is not run. Approve again "
                            "with a higher ceiling, or Go with risk.", last_run)
    except sim_jobs.Stopped:
        _end(part_id, res, "Stopped", f"Stopped by you after {made} correction(s); the finished checks are kept.", last_run)
        raise
    except Exception as exc:
        _end(part_id, res, "Failed", str(exc) or exc.__class__.__name__, last_run)
        raise


def _end(part_id: int, res: dict, result: str, message: str, run_id):
    from . import register
    res.update(status="done", result=result, message=message)
    with register.db.engine().begin() as conn:
        register._log(conn, "part", part_id, "fea_fix_until_pass",
                      {"result": result, "message": message[:500], "steps": [
                          {k: s.get(k) for k in ("step", "design_rev", "lever", "tool_cost_inr", "cost_change_pct", "fea")}
                          for s in res["steps"]], "approved_by": res["approval"]["by"]})
    return run_id
