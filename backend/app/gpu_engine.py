"""Optional remote GPU engine, laptop side (Admin → GPU Settings). With the mode Off (the default) nothing here runs and the
app works exactly as before.

Modes
    off      the laptop does every job (as before)
    colab    a free Google Colab notebook (gpu_worker/colab_worker.py) watches a Google Drive folder that Google Drive for
             desktop syncs to this laptop: jobs are files in it
    gcloud   a Google Cloud GPU server (gpu_worker/server.py) at a URL, protected by an API key; with a service-account
             JSON the Start / Stop buttons switch the server's machine on and off

Secrets (API key, password, service-account JSON) are kept only in gpu_settings.json and gpu_service_account.json on this
laptop, in DTC_Data/config (config/ of the app without the Windows kit), never in GitHub, a backup or the project database;
the page only ever shows the last 4 characters of the key.

Results: every job's ZIP is saved in the Results folder (storage folder → Results → <part code>) as <part code>_v1.zip,
_v2.zip, ... - one more version per run, never overwritten."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODES = ("off", "colab", "gcloud")
SECRET_KEYS = ("api_key", "password")
FIELDS = ("mode", "url", "api_key", "user_id", "password", "drive_folder", "gcp_project", "gcp_zone", "gcp_instance")
TIMEOUT_S = 8


class GpuError(RuntimeError):
    pass


# ---------- settings (local file only) ----------

CFG_FILE, SA_FILE = "gpu_settings.json", "gpu_service_account.json"


def config_dir() -> Path:
    """DTC_GPU_CONFIG_DIR, else DTC_Data/config (Windows kit), else config/ of the app. The app folder itself is replaced by
    every update: settings kept there were gone after it."""
    if os.environ.get("DTC_GPU_CONFIG_DIR"):
        return Path(os.environ["DTC_GPU_CONFIG_DIR"])
    data = os.environ.get("DTC_DATA_FOLDER")
    return Path(data) / "config" if data else ROOT / "config"


def _bring_over() -> None:
    """Settings saved by a version before Dec 2026: copied once into DTC_Data/config, from the app's config folder, else from the
    newest DTC_Old version that has them. Done here and not by the kit, because the first update is run by the old kit."""
    data = os.environ.get("DTC_DATA_FOLDER")
    if os.environ.get("DTC_GPU_CONFIG_DIR") or not data or (config_dir() / CFG_FILE).exists():
        return
    when = lambda p: (re.findall(r"(\d{8}-\d{6})$", p.parent.name) or [""])[0]                # noqa: E731 - <app>-<date>-<time>
    old = sorted((Path(data).parent / "DTC_Old").glob("*/config"), key=when, reverse=True)
    src = next((d for d in [ROOT / "config", *old] if (d / CFG_FILE).exists() or (d / SA_FILE).exists()), None)
    if src is None:
        return
    try:
        config_dir().mkdir(parents=True, exist_ok=True)
        for name in (SA_FILE, CFG_FILE):                    # the settings last: once they are there, nothing is copied again
            if (src / name).exists() and not (config_dir() / name).exists():
                tmp = config_dir() / f"{name}.{uuid.uuid4().hex}.tmp"
                shutil.copyfile(src / name, tmp)
                os.chmod(tmp, 0o600)
                tmp.replace(config_dir() / name)
    except OSError:                                         # tried again at the next call
        pass


def _cfg_path() -> Path:
    return config_dir() / CFG_FILE


def _sa_path() -> Path:
    return config_dir() / SA_FILE


def load() -> dict:
    _bring_over()
    try:
        d = json.loads(_cfg_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    out = {k: str(d.get(k) or "") for k in FIELDS}
    out["mode"] = out["mode"] if out["mode"] in MODES else "off"
    return out


def _mask(v: str) -> str:
    return ("•" * 8 + v[-4:]) if v else ""


def settings() -> dict:
    """What the page shows: secrets masked, never sent back in clear."""
    d = load()
    sa = _service_account()
    return {**{k: v for k, v in d.items() if k not in SECRET_KEYS},
            "api_key_masked": _mask(d["api_key"]), "has_api_key": bool(d["api_key"]), "has_password": bool(d["password"]),
            "service_account": {"saved": bool(sa), "email": (sa or {}).get("client_email", "")},
            "config_file": str(_cfg_path())}


def save(data: dict) -> dict:
    d = load()
    mode = str(data.get("mode") or d["mode"])
    if mode not in MODES:
        raise GpuError(f"Mode must be one of {', '.join(MODES)}.")
    for k in FIELDS:
        if k in data and data[k] is not None:
            v = str(data[k]).strip()
            if k in SECRET_KEYS and not v:
                continue                                    # empty = keep the saved secret
            d[k] = v
    d["mode"] = mode
    if data.get("clear_api_key"):
        d["api_key"] = ""
    if d["url"] and not re.match(r"^https?://", d["url"]):
        raise GpuError("The GPU server URL must start with https:// (or http:// for a test on this PC).")
    d["url"] = d["url"].rstrip("/")
    config_dir().mkdir(parents=True, exist_ok=True)
    tmp = _cfg_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(_cfg_path())
    try:
        os.chmod(_cfg_path(), 0o600)
    except OSError:
        pass
    _STATUS.clear()
    return settings()


def save_service_account(text: str) -> dict:
    try:
        sa = json.loads(text)
    except ValueError:
        raise GpuError("The service-account file is not JSON.") from None
    if sa.get("type") != "service_account" or not sa.get("private_key") or not sa.get("client_email"):
        raise GpuError("This is not a Google Cloud service-account key (type, client_email, private_key are needed).")
    config_dir().mkdir(parents=True, exist_ok=True)
    _sa_path().write_text(json.dumps(sa), encoding="utf-8")
    try:
        os.chmod(_sa_path(), 0o600)
    except OSError:
        pass
    d = load()
    if not d["gcp_project"] and sa.get("project_id"):
        save({"gcp_project": sa["project_id"]})
    return settings()


def _service_account() -> dict | None:
    _bring_over()
    try:
        return json.loads(_sa_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------- talking to the server (gcloud) ----------

def _call(method: str, path: str, body: bytes | None = None, ctype: str = "", timeout: float = TIMEOUT_S, raw: bool = False):
    d = load()
    if not d["url"]:
        raise GpuError("No GPU server URL is saved.")
    req = urllib.request.Request(d["url"] + path, data=body, method=method)
    req.add_header("X-API-Key", d["api_key"])
    if d["user_id"]:
        import base64
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{d['user_id']}:{d['password']}".encode()).decode())
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - the URL is the admin's own server
            data = r.read()
    except urllib.error.HTTPError as exc:
        msg = exc.read().decode(errors="replace")[:300]
        raise GpuError({401: "The API key is wrong.", 503: "The server has no API key set."}.get(exc.code, f"HTTP {exc.code}: {msg}")) from None
    except (urllib.error.URLError, OSError) as exc:
        raise GpuError(f"The GPU server does not answer ({getattr(exc, 'reason', exc)}).") from None
    return data if raw else json.loads(data or b"{}")


def _multipart(fields: dict, file_name: str, file_bytes: bytes) -> tuple[bytes, str]:
    b = "----dtc" + uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out += [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()]
    out += [f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_name}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n".encode(), file_bytes, f"\r\n--{b}--\r\n".encode()]
    return b"".join(out), f"multipart/form-data; boundary={b}"


# ---------- the Drive folder (colab) ----------

def _folder() -> Path:
    d = load()
    if not d["drive_folder"]:
        raise GpuError("No Google Drive job folder is saved.")
    p = Path(d["drive_folder"]).expanduser()
    if not p.exists():
        raise GpuError(f"The Google Drive job folder does not exist on this laptop: {p} (is Google Drive for desktop running?)")
    return p


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _write_json(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(p)


COLAB_FRESH_S = 300          # the notebook writes worker.json every 10 s; Drive sync to the laptop (Othercomputers) often lags 2-3 min


# ---------- status / test / start / stop / heartbeat ----------

_STATUS: dict = {}


def status(fresh: bool = False) -> dict:
    """{'state': off/starting/ready/busy/error, 'text', 'mode', 'engine'} - the status light. Cached for 20 s."""
    d = load()
    if d["mode"] == "off":
        return {"state": "off", "mode": "off", "text": "GPU engine is off: every job runs on this laptop."}
    if not fresh and _STATUS.get("t", 0) > time.time() - 20 and _STATUS.get("mode") == d["mode"]:
        return _STATUS["v"]
    try:
        v = _status_gcloud() if d["mode"] == "gcloud" else _status_colab()
    except GpuError as exc:
        v = {"state": "error", "text": str(exc)}
    v["mode"] = d["mode"]
    _STATUS.update(t=time.time(), mode=d["mode"], v=v)
    return v


def _status_gcloud() -> dict:
    try:
        h = _call("GET", "/health", timeout=5)
        return {"state": "busy" if h.get("busy") else "ready", "engine": h.get("engine"), "version": h.get("version"),
                "stops_in_s": h.get("stops_in_s"),
                "text": ("Working on a job" if h.get("busy") else "Ready") + f" ({h.get('engine', '?').upper()}, code {h.get('version') or '?'})"}
    except GpuError as exc:
        if "API key" in str(exc):
            raise
        vm = _vm_state() if _service_account() else ""
        if vm in ("PROVISIONING", "STAGING", "RUNNING", "REPAIRING"):
            return {"state": "starting", "text": f"The server is starting ({vm.lower()}); the app on it answers in a few minutes."}
        if vm in ("STOPPING", "SUSPENDING", "TERMINATED", "SUSPENDED", "STOPPED"):
            return {"state": "off", "text": f"The server is stopped ({vm.lower()}). Press Start GPU."}
        return {"state": "off", "text": str(exc)}


def _status_colab() -> dict:
    w = _read_json(_folder() / "worker.json")
    age = time.time() - float(w.get("time") or 0)
    if w.get("stopped") or age > COLAB_FRESH_S:
        why = f" (it stopped: {w['stopped']})" if w.get("stopped") else ""
        return {"state": "off", "text": "The Colab notebook is not running" + why + ". Open DTC_GPU_Worker.ipynb in Colab and press Run all."}
    return {"state": "busy" if w.get("busy") else "ready", "engine": w.get("engine"),
            "text": ("Working on a job" if w.get("busy") else "Ready") + f" ({str(w.get('engine', '?')).upper()}, Colab)"}


def test_connection() -> dict:
    d = load()
    if d["mode"] == "off":
        return {"ok": True, "text": "Mode is Off: nothing to test. Jobs run on this laptop."}
    s = status(fresh=True)
    return {"ok": s["state"] in ("ready", "busy"), "state": s["state"], "text": s["text"]}


def heartbeat() -> dict:
    """The page sends this every minute while it is open: the engine stops itself 10 min after the last one."""
    d = load()
    if d["mode"] == "off":
        return {"ok": True, "mode": "off"}
    try:
        if d["mode"] == "gcloud":
            _call("POST", "/heartbeat", b"", timeout=5)
        else:
            _write_json(_folder() / "laptop.json", {"time": time.time()})
        return {"ok": True, "mode": d["mode"]}
    except GpuError as exc:
        return {"ok": False, "mode": d["mode"], "text": str(exc)}


def start() -> dict:
    d = load()
    if d["mode"] == "colab":
        p = _folder()
        (p / "stop.flag").unlink(missing_ok=True)
        return {"ok": True, "text": "Open DTC_GPU_Worker.ipynb in Google Colab (Runtime → Change runtime type → T4 GPU) and "
                                    "press Run all. The light turns green when the notebook is watching the folder."}
    if d["mode"] != "gcloud":
        raise GpuError("Choose Free Colab or Google Cloud first.")
    _vm_action("start")
    _STATUS.clear()
    return {"ok": True, "text": "Start sent: the server needs 2-4 minutes, then the light turns green."}


def stop() -> dict:
    d = load()
    if d["mode"] == "colab":
        (_folder() / "stop.flag").write_text(str(time.time()))
        return {"ok": True, "text": "Stop sent: the notebook stops after its current job."}
    if d["mode"] != "gcloud":
        raise GpuError("Choose Free Colab or Google Cloud first.")
    if status(fresh=True)["state"] == "busy":
        raise GpuError("The server is working on a job: it is not stopped now (it stops by itself after the job).")
    _vm_action("stop")
    _STATUS.clear()
    return {"ok": True, "text": "Stop sent: the server shuts down in about a minute (no GPU cost while stopped)."}


# ---------- Google Cloud machine on / off (service account) ----------

def _token() -> str:
    """OAuth token from the service-account JSON (JWT signed with its private key; needs the 'cryptography' package)."""
    import base64
    sa = _service_account()
    if not sa:
        raise GpuError("Upload the service-account JSON to use Start / Stop (or start the server in the Google Cloud console).")
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError:
        raise GpuError("Start / Stop needs the Python package 'cryptography' (pip install cryptography).") from None
    now = int(time.time())
    enc = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")              # noqa: E731
    head = enc(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claim = enc(json.dumps({"iss": sa["client_email"], "scope": "https://www.googleapis.com/auth/compute",
                            "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3000}).encode())
    key = serialization.load_pem_private_key(sa["private_key"].encode(), password=None)
    sig = enc(key.sign(head + b"." + claim, padding.PKCS1v15(), hashes.SHA256()))
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": (head + b"." + claim + b"." + sig).decode()}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=15) as r:
            return json.loads(r.read())["access_token"]
    except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
        raise GpuError(f"Google did not accept the service account ({exc}).") from None


def _vm_url(action: str = "") -> str:
    d = load()
    if not (d["gcp_project"] and d["gcp_zone"] and d["gcp_instance"]):
        raise GpuError("Fill in the Google Cloud project, zone and server (instance) name for Start / Stop.")
    base = (f"https://compute.googleapis.com/compute/v1/projects/{d['gcp_project']}/zones/{d['gcp_zone']}"
            f"/instances/{d['gcp_instance']}")
    return base + (f"/{action}" if action else "")


def _vm_state() -> str:
    try:
        req = urllib.request.Request(_vm_url(), headers={"Authorization": f"Bearer {_token()}"})
        with urllib.request.urlopen(req, timeout=10) as r:                  # noqa: S310
            return json.loads(r.read()).get("status", "")
    except (GpuError, urllib.error.URLError, OSError, ValueError):
        return ""


def _vm_action(action: str) -> None:
    req = urllib.request.Request(_vm_url(action), data=b"", method="POST", headers={"Authorization": f"Bearer {_token()}"})
    try:
        with urllib.request.urlopen(req, timeout=20):                         # noqa: S310
            pass
    except urllib.error.HTTPError as exc:
        raise GpuError(f"Google Cloud refused {action}: HTTP {exc.code} {exc.read().decode(errors='replace')[:200]}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise GpuError(f"Google Cloud could not be reached ({exc}).") from None


# ---------- one job: send, follow, fetch ----------

def results_folder(part_code: str) -> Path:
    from . import register_setup
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", part_code or "part")
    return register_setup.storage_root() / "Results" / safe


def versions(part_code: str) -> list[dict]:
    f = results_folder(part_code)
    out = []
    for p in sorted(f.glob("*_v*.zip"), key=lambda p: _vno(p)):
        meta = _read_json(p.with_suffix(".json"))
        out.append({"version": _vno(p), "file": p.name, "size": p.stat().st_size, "at": meta.get("at", ""),
                    "where": meta.get("where", ""), "seconds": meta.get("seconds")})
    return out


def _vno(p: Path) -> int:
    m = re.search(r"_v(\d+)\.zip$", p.name)
    return int(m.group(1)) if m else 0


def save_result(part_code: str, data: bytes, where: str, seconds: float | None = None) -> Path:
    """Save as the next version: <code>_v1.zip, _v2.zip, ... (a short .json next to it says where it was made)."""
    f = results_folder(part_code)
    f.mkdir(parents=True, exist_ok=True)
    with _SAVE_LOCK:
        n = max((_vno(p) for p in f.glob("*_v*.zip")), default=0) + 1
        out = f / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', part_code)}_v{n}.zip"
        out.write_bytes(data)
    _write_json(out.with_suffix(".json"), {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "where": where, "seconds": seconds})
    return out


_SAVE_LOCK = threading.Lock()


def job_settings(part_id: int) -> tuple[dict, str, bytes]:
    """(settings, file name, STEP bytes) of a part for the GPU engine: its STEP and the fields that change the result."""
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    rev = d["revisions"][0] if d.get("revisions") else None
    if not rev or not rev.get("file_id"):
        raise GpuError("This part has no 3D file yet.")
    data = register.revision_file_bytes(rev)
    fields = {k: d.get(k) for k in register.PART_FIELDS if d.get(k) is not None}
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", d.get("part_code") or "part") + ".step"
    return {"part_code": d.get("part_code"), "fields": fields, "file_name": name}, name, data


def run_remote(part_id: int, progress=lambda pct, text: None, poll_s: float = 3, timeout_s: float = 6 * 3600) -> Path:
    """Send the part to the GPU engine, follow its progress, save the ZIP as the next version; GpuError when the engine is not
    ready or the job fails (the caller then runs the job on this laptop)."""
    d = load()
    st = status(fresh=True)
    if st["state"] not in ("ready", "busy"):
        raise GpuError(f"GPU engine not ready: {st['text']}")
    settings_, name, data = job_settings(part_id)
    t0 = time.time()
    progress(1, "Sending the part to the GPU engine")
    if d["mode"] == "gcloud":
        body, ctype = _multipart({"settings": json.dumps(settings_)}, name, data)
        jid = _call("POST", "/run-job", body, ctype, timeout=120)["job_id"]
        get = lambda: _call("GET", f"/progress/{jid}", timeout=20)                      # noqa: E731
        fetch = lambda: _call("GET", f"/result/{jid}", timeout=600, raw=True)           # noqa: E731
    else:
        jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        jd = _folder() / "jobs" / jid
        jd.mkdir(parents=True)
        (jd / name).write_bytes(data)
        _write_json(jd / "job.json", {"status": "new", "settings": settings_, "sent": time.time()})
        get = lambda: _read_json(jd / "progress.json") or {"status": "queued", "pct": 0, "text": "Waiting for Colab"}  # noqa: E731
        fetch = lambda: (jd / "result.zip").read_bytes()                                 # noqa: E731
    end = time.time() + timeout_s
    while time.time() < end:
        p = get()
        progress(float(p.get("pct") or 0), "GPU engine: " + str(p.get("text") or p.get("status") or ""))
        if p.get("status") == "done":
            break
        if p.get("status") == "failed":
            raise GpuError(f"The GPU job failed: {p.get('error') or 'no reason given'}")
        time.sleep(poll_s)
    else:
        raise GpuError("The GPU job took too long.")
    out = save_result(settings_["part_code"], fetch(), f"GPU ({d['mode']})", round(time.time() - t0, 1))
    progress(100, f"Saved {out.name}")
    return out


# ---------- the Run button with the GPU engine on ----------

def run_job(part_id: int, progress=lambda pct, text: None, user=None, poll_s: float = 3) -> dict:
    """GPU engine first (when Ready); when it is not ready or the job fails, this laptop makes the pack as before. Either way
    the ZIP is saved as the next version in the Results folder. Returns {where, file, version, note}."""
    from . import sim_jobs
    why = ""
    if load()["mode"] != "off":
        try:
            out = run_remote(part_id, progress, poll_s=poll_s)
            return {"where": "gpu", "file": out.name, "version": _vno(out), "note": ""}
        except GpuError as exc:
            why = f"GPU engine not used ({str(exc).rstrip('.')})"
            progress(1, f"{why}. Now making it on this laptop.")
    try:
        # "made on this laptop" is said only with the finished pack (before, it was said here, also when the laptop then failed)
        return _run_local(part_id, progress, f"{why}: made on this laptop." if why else "", user)
    except sim_jobs.Stopped:
        raise
    except Exception as exc:
        if not why:
            raise
        raise GpuError(f"Nothing was made. {why}. The laptop did not make it either: {exc}") from exc


def _run_local(part_id: int, progress, note: str, user=None) -> dict:
    from . import output_pack, register
    t0 = time.time()
    p = output_pack.start(part_id, user or {"username": register.user()}, force=True)
    while True:
        cur = output_pack.get_pack(part_id, p["id"])
        progress(float(cur.get("progress") or 0), "This laptop: " + str(cur.get("step") or "Working"))
        if cur.get("status") not in ("queued", "running"):
            break
        time.sleep(2)
    if cur.get("status") != "done" or not cur.get("zip_file_id"):
        raise GpuError(f"The pack was not made: {cur.get('status')} {cur.get('error') or cur.get('step') or ''}")
    from . import file_store
    data = output_pack.zip_bytes(part_id, p["id"]) if hasattr(output_pack, "zip_bytes") else _pack_zip(part_id, p["id"])
    code = register.part_detail(part_id, with_rm=False).get("part_code") or f"part{part_id}"
    out = save_result(code, data, "laptop", round(time.time() - t0, 1))
    return {"where": "laptop", "file": out.name, "version": _vno(out), "note": note}


def _pack_zip(part_id: int, pack_id: int) -> bytes:
    from fastapi.testclient import TestClient

    from .main import app
    r = TestClient(app).get(f"/api/parts/{part_id}/output-packs/{pack_id}/pack.zip")
    if r.status_code != 200:
        raise GpuError("The pack ZIP could not be read.")
    return r.content
