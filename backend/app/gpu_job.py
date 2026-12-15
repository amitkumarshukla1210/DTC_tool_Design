"""One job on the remote GPU engine: the part's STEP file and its settings in, the Tool / Mould pack ZIP out.

The GPU server (Google Cloud) and the free Colab notebook run this same code (the same app, pulled from GitHub): the part is
imported into the worker's own project database exactly as on the laptop, the pack is made with the same steps, and its ZIP
is sent back. Nothing here runs on the laptop unless the GPU engine is used.

settings (JSON, made by gpu_engine.job_settings on the laptop):
    {"part_code": "...", "fields": {material, process, annual_volume, sheet_inputs, tool_inputs, ...}, "file_name": "x.step"}
"""
from __future__ import annotations

import time
from pathlib import Path

from . import register


class JobError(RuntimeError):
    pass


def run(step_file: Path, settings: dict, progress=lambda pct, text: None, timeout_s: float = 6 * 3600) -> tuple[bytes, str]:
    """(zip bytes, zip name) of the Tool / Mould pack of the part in step_file with the laptop's settings."""
    from fastapi.testclient import TestClient

    from . import output_pack
    from .main import app
    c = TestClient(app)
    fields = dict(settings.get("fields") or {})
    code = str(settings.get("part_code") or "GPU-PART")[:40]
    progress(2, "Reading the 3D file")
    with open(step_file, "rb") as fh:
        r = c.post("/api/import/step", files={"file": (settings.get("file_name") or Path(step_file).name, fh)})
    if r.status_code != 200:
        raise JobError(f"STEP import: {r.text[:300]}")
    m = r.json()
    proc = fields.get("process") or ""
    key = next((k for k, v in m["defs"].items() if not v["is_assembly"] and (v.get("suggestion") or {}).get("process") == proc),
               m["root"])
    pr = c.post("/api/projects", json={"code": f"GPU-{int(time.time())}"[:18], "name": f"GPU job {code}"})
    if pr.status_code != 200:
        raise JobError(f"project: {pr.text[:300]}")
    item = {"material": fields.get("material"), "process": proc, "part_code": code}
    r = c.post(f"/api/import/{m['token']}/commit", json={"project_id": pr.json()["id"], "items": {key: item}})
    if r.status_code != 200:
        raise JobError(f"part: {r.text[:300]}")
    rows = c.get("/api/parts", params={"q": code, "limit": 50}).json()["rows"]
    pid = next(x["id"] for x in rows if x["part_code"] == code)
    keep = {k: v for k, v in fields.items() if k in register.PART_FIELDS and k not in ("material", "process") and v is not None}
    if keep:
        r = c.put(f"/api/parts/{pid}", json=keep)
        if r.status_code != 200:
            raise JobError(f"part settings: {r.text[:300]}")
    progress(5, "Making the Tool / Mould pack")
    r = c.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    if r.status_code != 200:
        raise JobError(f"pack: {r.text[:300]}")
    pack_id = r.json()["id"]
    end = time.time() + timeout_s
    while time.time() < end:
        cur = output_pack.get_pack(pid, pack_id)
        progress(5 + 0.93 * float(cur.get("progress") or 0), cur.get("step") or "Working")
        if cur.get("status") not in ("queued", "running"):
            break
        time.sleep(2)
    p = output_pack.wait(pid, pack_id, 5)
    if p.get("status") != "done":
        raise JobError(f"the pack stopped: {p.get('status')} {p.get('step') or ''}")
    z = c.get(f"/api/parts/{pid}/output-packs/{pack_id}/pack.zip")
    if z.status_code != 200:
        raise JobError("the pack ZIP could not be read")
    progress(100, "Done")
    return z.content, p.get("zip_name") or f"{code}_output_pack.zip"

