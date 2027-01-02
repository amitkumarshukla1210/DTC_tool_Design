"""Out-of-date steps run again by themselves (roadmap stage 78b, part A; owner's decision 3, 16 Dec 2026).

When a step of a part's flow gets a new revision (new part 3D, tool design Rev n+1, machine changed …) every later step whose
result was made on the older data is 'Out of date'. start() runs them again in the background, in the flow's order (design
analysis, strip layout, stage drawings, Simulation 1, tool design, gross weight from the shot, Simulation 2, FEA, tool cost), with progress,
and stops at the first check that fails: Fix or Go with risk is then your choice (step_revs). The output pack follows by
itself (output_pack auto, 2 minutes after the data stopped changing) and is blocked while a check is Fail.

The watcher looks every WATCH_S seconds at the parts that have step revisions: when a part's data changed and stayed so for
SETTLE_S seconds, its steps are refreshed and the out-of-date ones run. DTC_AUTO_RERUN=0 switches the automatic runs off
(the tests do; the 'Run out-of-date steps now' button still works).
"""

from __future__ import annotations

import os
import threading
import time
import traceback

from sqlalchemy import distinct, select

from . import projects_db as db

WATCH_S = 30
SETTLE_S = 60
MAX_STEPS = 24                       # steps run in one go at most (a step that keeps changing cannot loop for ever)
_LOCK = threading.Lock()
_RUNS: dict[int, dict] = {}
_SEEN: dict[int, tuple[str, float]] = {}
_WATCHER: threading.Thread | None = None


def enabled() -> bool:
    return os.environ.get("DTC_AUTO_RERUN", "1").strip() != "0"


def state(part_id: int) -> dict:
    with _LOCK:
        r = dict(_RUNS.get(part_id) or {})
    r.pop("thread", None)
    return r or {"running": False}


def _say(part_id: int, **vals) -> None:
    with _LOCK:
        _RUNS.setdefault(part_id, {}).update(vals)


def _user() -> str:
    from . import register
    return register.user()


def _job(part_id: int, kind: str, work, timeout: float) -> None:
    from . import sim_jobs
    j = sim_jobs.start(part_id, kind, work, "auto re-run")
    j = sim_jobs.wait(j["id"], timeout) or {}
    if j.get("status") == "stopped":
        raise sim_jobs.Stopped(j.get("text") or "Stopped")
    if j.get("status") != "done":
        raise RuntimeError(f"{kind} job {j.get('status')}: {j.get('error') or ''}"[:300])


def _run_step(part_id: int, step: str, why: str) -> None:
    from . import apart, fea
    reason = f"auto re-run ({why})"[:280]
    if step == "design_analysis":
        from . import design_analysis
        if not design_analysis.wait_own(part_id):          # the page works it out already: that one is used, not a second run
            apart.call("design_analysis", "run", part_id)
    elif step == "strip_layout":
        apart.call("register", "sheet_layout_result", part_id)
    elif step == "stage_drawings":
        apart.call("stage_parts", "made", part_id)
    elif step == "gross_weight":
        apart.call("register", "compute_rm", part_id, reason)
    elif step == "sim1":
        apart.call("register", "simulation_result", part_id)
    elif step == "tool_design":
        apart.call("register", "tool_design_summary", part_id)
    elif step == "sim2":
        _job(part_id, "flow", lambda progress: apart.call("register", "flow_run_apart", part_id, 1, None, False, "design", progress=progress), 1800)
    elif step == "fea":
        av = fea.available()
        if not av["available"]:
            raise RuntimeError(av["message"])
        _job(part_id, "fea", lambda progress: apart.call("fea", "run_last_id", part_id, progress=progress), 3600)
    elif step == "tool_cost":
        apart.call("register", "compute_tool", part_id, reason)
    else:
        raise RuntimeError(f"{step}: nothing to run")


RUNNABLE = ("design_analysis", "strip_layout", "stage_drawings", "sim1", "tool_design", "gross_weight", "sim2", "fea", "tool_cost")


def _stopped_by_user(part_id: int, step: str) -> bool:
    """The user pressed Stop on this calculation: it is not started again by itself, only when the user asks for it."""
    from . import sim_jobs
    mine = [j for j in (sim_jobs.latest(part_id, k) for k in {"fea": ("fea", "fea_fix"), "sim2": ("flow",)}.get(step, ())) if j]
    return bool(mine) and max(mine, key=lambda j: j["created"])["status"] == "stopped"


def _next(st: dict, tried: set) -> tuple[str | None, dict | None]:
    """(step to run next, step that stops the run). Owner, 2 Jan 2027, rule 1: "step should run one by one, example sim1 done then
    after next step should start". A step with points to decide (Watch or Fail, decision table not applied) stops the run: the
    steps after it wait. Before, only a Fail stopped it, so Tool design and Simulation 2 ran while Simulation 1 had points to check."""
    from . import step_decide
    # in the order of the process flow (RUNNABLE), not the order of the Revisions tab: the gross weight from the shot 3D comes after the
    # tool design (with the tab's order it ran before the tool design decision: Gross weight Rev.01 by itself, Rear Cover 2 Jan 2027)
    order = {k: i for i, k in enumerate(RUNNABLE)}
    for s in sorted(st["steps"], key=lambda x: order.get(x["step"], len(order))):
        if s["state"] == "Fail" or (s["state"] == "Watch" and s["step"] in step_decide.DECIDE):
            return None, s
        if s["state"] in ("Out of date", "Not run") and s["step"] in RUNNABLE and s["step"] not in tried:
            return s["step"], None
    return None, None


def run_now(part_id: int, why: str = "data changed", asked: bool = False) -> dict:
    """Run the out-of-date steps of the part here (the background thread calls this); returns the final state."""
    from . import sim_jobs, step_revs
    t0 = time.time()
    _say(part_id, running=True, started=time.strftime("%Y-%m-%d %H:%M:%S"), why=why, step="Checking the steps", done=[],
         errors=[], stopped_at=None, message="")
    done, errors, tried = [], [], set()
    try:
        st = step_revs.refresh(part_id)
        for _ in range(MAX_STEPS):
            step, failed = _next(st, tried)
            if failed:
                rev = (failed.get("latest") or {}).get("rev")
                msg = (f"Waits for your decision on {failed['label']} Rev{rev:02d} ({failed['state']}): the decision table on its page."
                       if rev is not None else f"Stopped at {failed['label']} {failed['state']}.")
                _say(part_id, stopped_at=failed["step"], message=msg)
                break
            if step is None:
                _say(part_id, message="All steps up to date" if not errors else "Done; some steps could not run (see errors)")
                break
            if not asked and _stopped_by_user(part_id, step):
                _say(part_id, stopped_at=step, message=f"{step_revs.LABEL[step]} was stopped by you: press Start again on its page.")
                break
            tried.add(step)
            _say(part_id, step=step_revs.LABEL[step])
            s0 = time.time()
            try:
                _run_step(part_id, step, why)
                done.append({"step": step, "s": round(time.time() - s0, 1)})
            except sim_jobs.Stopped as exc:
                _say(part_id, stopped_at=step, message=f"{step_revs.LABEL[step]}: {exc}. Press Start again on its page.")
                break
            except Exception as exc:  # noqa: BLE001 - one step that cannot run never stops the rest
                errors.append({"step": step, "error": str(exc)[:300] or traceback.format_exc().splitlines()[-1][:300]})
            _say(part_id, done=list(done), errors=list(errors))
            st = step_revs.refresh(part_id, ran=(step,), user="auto re-run")
    except Exception as exc:  # noqa: BLE001
        errors.append({"step": "", "error": str(exc)[:300]})
        _say(part_id, message=f"Stopped: {exc}"[:300])
    _say(part_id, running=False, step="", done=done, errors=errors, seconds=round(time.time() - t0, 1),
         finished=time.strftime("%Y-%m-%d %H:%M:%S"), ended=time.time())
    return state(part_id)


COOLDOWN_S = 600                     # an automatic run that ended (all done, a step that cannot run, a Fail) is not started
                                     # again for this long unless a step got a new revision


def start(part_id: int, why: str = "data changed", force: bool = False, fresh: bool = True) -> dict:
    """Run the out-of-date steps in the background (once per part at a time). Without force only when automatic runs are on;
    fresh=False (only out-of-date steps seen, no new revision): not within COOLDOWN_S of the last run."""
    if not force and not enabled():
        return state(part_id)
    with _LOCK:
        r = _RUNS.get(part_id) or {}
        if r.get("running"):
            return {k: v for k, v in r.items() if k != "thread"}
        if not force and not fresh and r.get("ended") and time.time() - r["ended"] < COOLDOWN_S:
            return {k: v for k, v in r.items() if k != "thread"}
        th = threading.Thread(target=run_now, args=(part_id, why, force), name=f"step-rerun-{part_id}", daemon=True)
        _RUNS[part_id] = {"running": True, "why": why, "step": "Starting", "thread": th}
    th.start()
    return state(part_id)


# ---------------------------------------------------------------- watcher ----------

def watch_once(now: float | None = None) -> list[int]:
    """Parts with step revisions whose data changed and then stayed the same for SETTLE_S: run their out-of-date steps."""
    from . import saved_files
    now = now or time.time()
    started = []
    with db.engine().connect() as conn:
        ids = [r[0] for r in conn.execute(select(distinct(db.step_revisions.c.part_id)))]
    for pid in ids:
        try:
            st = saved_files.part_state(pid)
        except Exception:  # noqa: BLE001 - a deleted part
            continue
        h = saved_files.state_hash({k: v for k, v in st.items() if k not in ("software",)})
        seen = _SEEN.get(pid)
        if seen is None:
            _SEEN[pid] = (h, 0.0)                 # first look after a start: nothing to do until it changes
            continue
        if seen[0] != h:
            _SEEN[pid] = (h, now)
            continue
        if seen[1] and now - seen[1] >= SETTLE_S:
            _SEEN[pid] = (h, 0.0)
            if not state(pid).get("running"):
                start(pid, "the part's data changed")
                started.append(pid)
    return started


def _watch_loop() -> None:
    while True:
        time.sleep(WATCH_S)
        if not enabled():
            continue
        try:
            watch_once()
        except Exception:  # noqa: BLE001 - the watcher keeps going
            pass


def ensure_watcher() -> None:
    global _WATCHER
    if not enabled():
        return
    with _LOCK:
        if _WATCHER is None or not _WATCHER.is_alive():
            _WATCHER = threading.Thread(target=_watch_loop, name="step-rerun-watch", daemon=True)
            _WATCHER.start()
