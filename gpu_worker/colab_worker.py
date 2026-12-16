"""GPU engine in a free Google Colab notebook: no server, no URL - a Google Drive folder is the post box.

The laptop (Google Drive for desktop syncs the folder) writes          the notebook writes back
    <folder>/jobs/<job id>/job.json   {"status": "new", "settings"}     <folder>/worker.json     {"time", "busy", "engine"}
    <folder>/jobs/<job id>/<part>.step                                  <folder>/jobs/<id>/progress.json {"status", "pct", "text"}
    <folder>/laptop.json              {"time"}   (heartbeat)           <folder>/jobs/<id>/result.zip
    <folder>/stop.flag                (Stop GPU)
The notebook stops by itself with the same rule as the server (autooff.py): no laptop heartbeat for 10 min, or no job for
30 min, never during a job.

    python -m gpu_worker.colab_worker "/content/drive/MyDrive/DTC_GPU_jobs"
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from . import autooff


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except Exception:  # noqa: BLE001 - half-synced or missing file: try again next round
        return {}


def _write(p: Path, d: dict) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(p)


def _engine() -> str:
    try:
        from backend.app import simulation
        return simulation.engine()
    except Exception:  # noqa: BLE001
        return "cpu"


def run_one(job_dir: Path, beat=lambda busy: None) -> str:
    """Run the job in job_dir; 'done' or 'failed'."""
    from backend.app import gpu_job
    meta = _read(job_dir / "job.json")
    prog = job_dir / "progress.json"
    step = next((p for p in job_dir.iterdir() if p.suffix.lower() in (".step", ".stp")), None)
    if not step:
        _write(prog, {"status": "failed", "pct": 0, "text": "Failed", "error": "no STEP file in the job folder"})
        return "failed"

    def progress(pct, text):
        _write(prog, {"status": "running", "pct": round(float(pct), 1), "text": str(text)[:200], "error": ""})
        beat(True)
    try:
        data, name = gpu_job.run(step, meta.get("settings") or {}, progress)
        (job_dir / "result.zip").write_bytes(data)
        _write(prog, {"status": "done", "pct": 100, "text": "Done", "error": "", "zip_name": name})
        return "done"
    except Exception as exc:  # noqa: BLE001 - the laptop runs the job itself
        _write(prog, {"status": "failed", "pct": 0, "text": "Failed", "error": str(exc)[:500]})
        return "failed"


def loop(folder: Path, poll_s: float = 10, max_rounds: int | None = None, now=time.time) -> str:
    """Watch the folder until the auto-off rule or the stop flag says stop; returns the reason."""
    folder = Path(folder)
    (folder / "jobs").mkdir(parents=True, exist_ok=True)
    started = now()
    last_activity = started
    (folder / "stop.flag").unlink(missing_ok=True)
    rounds = 0

    def beat(busy: bool):
        _write(folder / "worker.json", {"time": now(), "busy": busy, "engine": _engine()})
    while True:
        beat(False)
        if (folder / "stop.flag").exists():
            return "Stop GPU was pressed on the laptop"
        for d in sorted(p for p in (folder / "jobs").iterdir() if p.is_dir()):
            meta = _read(d / "job.json")
            if meta.get("status") == "new" and not (d / "progress.json").exists():
                _write(d / "progress.json", {"status": "running", "pct": 0, "text": "Starting", "error": ""})
                run_one(d, beat)
                last_activity = now()
        hb = float(_read(folder / "laptop.json").get("time") or started)
        reason = autooff.should_stop(now(), max(hb, started), last_activity, False)
        if reason:
            _write(folder / "worker.json", {"time": now(), "busy": False, "engine": _engine(), "stopped": reason})
            return reason
        rounds += 1
        if max_rounds is not None and rounds >= max_rounds:
            return ""
        time.sleep(poll_s)


if __name__ == "__main__":
    print("GPU engine stopped:", loop(Path(sys.argv[1])))
