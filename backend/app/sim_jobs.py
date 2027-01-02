"""Long simulation work (flow simulation, videos) runs in the background with a progress bar (roadmap stage 39).

The browser starts a job and asks for its progress every 2 s, so a large part never leaves the page waiting without a word
(before: "Analysing the 3D model…" for half an hour). One job runs at a time (they use every core); the others wait their turn
and say so. The finished result is saved as a simulation run (projects_db.sim_runs) with its PDF and video, so it can be
downloaded again later without calculating again. Jobs live in the server process: a restart forgets the running ones,
never the saved runs.
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dtc-sim")
_JOBS: dict[str, dict] = {}
# RLock: start() holds the lock and gives back the job already queued / running through _public(), which takes the lock too.
# With a plain Lock that second start of the same part and kind (e.g. the FEA asked for while the auto re-run of out-of-date
# steps had queued it) waited for itself for ever, and every later job with it (stage 78c R3 flow check, since stage 39)
_LOCK = threading.RLock()
KEEP_S = 6 * 3600
_HERE = threading.local()                # the job this thread works on (apart.call asks it whether to stop)


class Stopped(Exception):
    """The user pressed Stop: what was finished before is kept."""


def stopping() -> bool:
    """Has the job this thread works on been asked to stop?"""
    return bool((getattr(_HERE, "job", None) or {}).get("_stop"))


def _public(job: dict) -> dict:
    out = {k: v for k, v in job.items() if not k.startswith("_")}
    out["elapsed_s"] = round((job["finished"] or time.time()) - job["started"], 1)
    # owner, 2 Jan 2027: "FEA shows a live sign that it's still working" - how long ago the progress last moved (the solver of one
    # line can work 10-20 minutes without a new percent: the page shows it still works, with the time on this line)
    out["moved_s"] = round(time.time() - (job.get("moved") or job["started"]), 1) if job["status"] == "running" else None
    with _LOCK:
        ahead = sum(1 for j in _JOBS.values() if j["status"] in ("queued", "running") and j["created"] < job["created"])
    if job["status"] == "queued":
        out["text"] = f"Waiting for {ahead} other simulation(s) to finish" if ahead else "Starting"
    return out


def start(part_id: int, kind: str, fn, user: str = "") -> dict:
    """Run fn(progress) in the background; progress(pct, text). fn returns the saved run's id. The same part and kind
    already queued or running: that job is returned instead of starting a second one."""
    with _LOCK:
        now = time.time()
        for k in [k for k, j in _JOBS.items() if j["finished"] and now - j["finished"] > KEEP_S]:
            del _JOBS[k]
        for j in _JOBS.values():
            if j["part_id"] == part_id and j["kind"] == kind and j["status"] in ("queued", "running"):
                return _public(j)
        job = {"id": uuid.uuid4().hex[:12], "part_id": part_id, "kind": kind, "status": "queued", "pct": 0, "text": "Starting",
               "run_id": None, "error": None, "user": user, "created": now, "started": now, "finished": None}
        _JOBS[job["id"]] = job

    def progress(pct: float, text: str) -> None:
        if job.get("_stop"):
            raise Stopped("Stopped")
        new = max(job["pct"], min(99, int(pct)))
        if new != job["pct"] or text != job["text"]:
            job["moved"] = time.time()
        job["pct"] = new
        job["text"] = text

    def work():
        from . import auth
        with _LOCK:
            if job["status"] == "stopped":                  # stopped while it waited for its turn
                return
            job["status"], job["started"] = "running", time.time()
            job["moved"] = job["started"]
        _HERE.job = job
        token = auth.set_current(job["_user"]) if job.get("_user") else None
        try:
            job["run_id"] = fn(progress)
            if kind in ("flow", "fea", "fea_fix"):          # stage 78b: the new Simulation 2 / FEA result is a step revision at once
                from . import step_revs
                step_revs.record_quiet(part_id)
            job["status"], job["pct"], job["text"] = "done", 100, "Done"
        except Stopped:
            _ended_stopped(job)
        except Exception as exc:  # shown to the user on the page
            job["status"], job["error"] = "failed", str(exc) or exc.__class__.__name__
            job["_trace"] = traceback.format_exc()
        finally:
            _HERE.job = None
            job["finished"] = time.time()
            if token is not None:
                auth.reset(token)
    from . import auth
    job["_user"] = auth.current()
    _POOL.submit(work)
    return _public(job)


def _ended_stopped(job: dict) -> None:
    job["status"], job["text"], job["finished"] = "stopped", f"Stopped by {job.get('_stop') or 'the user'}", time.time()


def stop(job_id: str, part_id: int, user: str = "") -> dict | None:
    """Stop a waiting or running job. A running one ends within about a second (its own process is ended, apart.call); what it had
    stored stays. None = not known."""
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["part_id"] != part_id:
            return None
        if job["status"] in ("queued", "running"):
            job["_stop"] = user or "the user"
            job["text"] = "Stopping"
            if job["status"] == "queued":
                _ended_stopped(job)
        return _public(job)


def get(job_id: str, part_id: int | None = None) -> dict | None:
    j = _JOBS.get(job_id)
    if not j or (part_id is not None and j["part_id"] != part_id):
        return None
    return _public(j)


def latest(part_id: int, kind: str) -> dict | None:
    """The newest job of this part and kind still kept (stage 77l: the FEA tab says that one runs or why it stopped)."""
    with _LOCK:
        mine = [j for j in _JOBS.values() if j["part_id"] == part_id and j["kind"] == kind]
    return _public(max(mine, key=lambda j: j["created"])) if mine else None


def wait(job_id: str, timeout: float = 600) -> dict | None:
    """Wait until the job ends (tests, scripts)."""
    end = time.time() + timeout
    while time.time() < end:
        j = _JOBS.get(job_id)
        if not j or j["status"] in ("done", "failed", "stopped"):
            return _public(j) if j else None
        time.sleep(0.2)
    return get(job_id)
