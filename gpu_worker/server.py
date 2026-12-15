"""GPU engine API (Google Cloud server). Every call needs the header  X-API-Key: <key>.

    GET  /health               {"ok", "busy", "engine": "gpu"/"cpu", "version", "stops_in_s", "job"}
    POST /run-job              form: file=<STEP>, settings=<JSON>   -> {"job_id"}
    GET  /progress/{job_id}    {"status": queued/running/done/failed, "pct", "text", "error"}
    GET  /result/{job_id}      the Tool / Mould pack ZIP
    POST /heartbeat            the laptop is still open (sent every minute)

Start:  DTC_GPU_API_KEY=<key> python -m gpu_worker.server     (setup_gcp.sh does this at every boot, after git pull)
The key comes from the environment (or the file named by DTC_GPU_API_KEY_FILE), never from GitHub. Jobs run one at a time;
results stay in DTC_GPU_WORK (default ~/dtc_gpu_jobs). The server stops the machine by itself (autooff.py)."""
from __future__ import annotations

import hmac
import json
import os
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from . import autooff

app = FastAPI(title="DTC GPU engine")
WORK = Path(os.environ.get("DTC_GPU_WORK") or Path.home() / "dtc_gpu_jobs")
_LOCK = threading.Lock()
STATE = {"started": time.time(), "last_heartbeat": time.time(), "last_activity": time.time(), "jobs": {}, "stopping": ""}


def api_key() -> str:
    f = os.environ.get("DTC_GPU_API_KEY_FILE")
    if f and Path(f).exists():
        return Path(f).read_text().strip()
    return os.environ.get("DTC_GPU_API_KEY", "").strip()


def check_key(x_api_key: str = Header(default="")) -> None:
    want = api_key()
    if not want:
        raise HTTPException(503, "The GPU engine has no API key set (DTC_GPU_API_KEY).")
    if not hmac.compare_digest(x_api_key.encode(), want.encode()):
        raise HTTPException(401, "Wrong API key.")


def _busy() -> dict | None:
    return next((j for j in STATE["jobs"].values() if j["status"] in ("queued", "running")), None)


def _version() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5,
                              cwd=Path(__file__).resolve().parents[1]).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


@app.get("/health", dependencies=[Depends(check_key)])
def health():
    from backend.app import simulation
    j = _busy()
    now = time.time()
    left = min(autooff.HEARTBEAT_OFF_S - (now - STATE["last_heartbeat"]), autooff.IDLE_OFF_S - (now - STATE["last_activity"]))
    return {"ok": True, "busy": bool(j), "engine": simulation.engine(), "version": _version(),
            "stops_in_s": None if j else max(0, round(left)), "job": j and {k: j[k] for k in ("id", "pct", "text")}}


@app.post("/heartbeat", dependencies=[Depends(check_key)])
def heartbeat():
    STATE["last_heartbeat"] = time.time()
    return {"ok": True}


@app.post("/run-job", dependencies=[Depends(check_key)])
async def run_job(file: UploadFile = File(...), settings: str = Form("{}")):
    try:
        st = json.loads(settings or "{}")
    except ValueError:
        raise HTTPException(400, "settings is not JSON") from None
    jid = uuid.uuid4().hex[:12]
    folder = WORK / jid
    folder.mkdir(parents=True, exist_ok=True)
    name = Path(file.filename or "part.step").name
    (folder / name).write_bytes(await file.read())
    job = {"id": jid, "status": "queued", "pct": 0.0, "text": "Waiting", "error": "", "folder": str(folder), "file": name,
           "settings": st, "zip": "", "zip_name": "", "created": time.time()}
    with _LOCK:
        STATE["jobs"][jid] = job
        STATE["last_activity"] = time.time()
    threading.Thread(target=_work, args=(jid,), daemon=True).start()
    return {"job_id": jid}


def _work(jid: str) -> None:
    from backend.app import gpu_job
    with _LOCK:                                       # one job at a time: the next waits here
        job = STATE["jobs"][jid]
        job["status"] = "running"

        def progress(pct, text):
            job["pct"], job["text"] = round(float(pct), 1), str(text)[:200]
        try:
            data, name = gpu_job.run(Path(job["folder"]) / job["file"], job["settings"], progress)
            out = Path(job["folder"]) / "result.zip"
            out.write_bytes(data)
            job |= {"status": "done", "zip": str(out), "zip_name": name, "pct": 100.0, "text": "Done"}
        except Exception as exc:  # noqa: BLE001 - the laptop is told and runs the job itself
            job |= {"status": "failed", "error": str(exc)[:500], "text": "Failed"}
        STATE["last_activity"] = time.time()


@app.get("/progress/{jid}", dependencies=[Depends(check_key)])
def progress(jid: str):
    j = STATE["jobs"].get(jid)
    if not j:
        raise HTTPException(404, "No such job.")
    return {k: j[k] for k in ("id", "status", "pct", "text", "error", "zip_name")}


@app.get("/result/{jid}", dependencies=[Depends(check_key)])
def result(jid: str):
    j = STATE["jobs"].get(jid)
    if not j or j["status"] != "done":
        raise HTTPException(404, "No result (yet).")
    return FileResponse(j["zip"], media_type="application/zip", filename=j["zip_name"] or "result.zip")


# ---------- auto-off ----------

def shutdown_machine(reason: str) -> None:
    """Stop the server (Google Cloud stops billing the GPU when the machine is stopped)."""
    STATE["stopping"] = reason
    cmd = os.environ.get("DTC_GPU_SHUTDOWN_CMD", "sudo shutdown -h now")
    subprocess.run(cmd, shell=True, check=False)  # noqa: S602 - the command is the server owner's setting


def watch_once(now: float | None = None) -> str:
    reason = autooff.should_stop(now or time.time(), STATE["last_heartbeat"], STATE["last_activity"], bool(_busy()))
    if reason and not STATE["stopping"]:
        shutdown_machine(reason)
    return reason


def _watch() -> None:
    while True:
        time.sleep(30)
        watch_once()


@app.on_event("startup")
def _start_watch():
    if os.environ.get("DTC_GPU_AUTOOFF", "1") != "0":
        threading.Thread(target=_watch, daemon=True).start()


def main() -> None:
    import uvicorn
    WORK.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DTC_STORAGE_FOLDER", str(Path(tempfile.gettempdir()) / "dtc_gpu_storage"))
    uvicorn.run(app, host=os.environ.get("DTC_GPU_HOST", "127.0.0.1"), port=int(os.environ.get("DTC_GPU_PORT", "8200")))


if __name__ == "__main__":
    main()
