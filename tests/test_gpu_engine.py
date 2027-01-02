"""Optional remote GPU engine (Admin → GPU Settings). With the mode Off the app works exactly as before; with Google Cloud
or Free Colab the Run button sends the part to the engine, follows its progress, and saves the ZIP as v1, v2, ... in the
Results folder; when the engine is not ready or the job fails, the laptop makes the pack. Secrets stay in a local config
file (in .gitignore). The engine stops itself (no heartbeat 10 min, no job 30 min, never during a job).

The real engine runs on Google's machines; here the same server code runs on this PC (uvicorn on a free port) and the
Colab worker on a temporary folder. The pack itself (gpu_job.run) is replaced by a small stand-in in most tests: the real
pack is the app's own, tested elsewhere; test_real_job_on_the_worker runs one real part end to end."""
import base64
import json
import socket
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import gpu_engine, gpu_job
from backend.app.main import app
from gpu_worker import autooff, colab_worker, server

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)
KEY = "k-" + "x" * 30 + "WXYZ"


@pytest.fixture(autouse=True)
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("DTC_GPU_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("DTC_STORAGE_FOLDER", str(tmp_path / "storage"))
    gpu_engine._STATUS.clear()
    yield tmp_path


def _fake_pack(monkeypatch, fail=False, seconds=0.3):
    def run(step_file, settings, progress=lambda p, t: None, timeout_s=0):
        assert Path(step_file).read_bytes().startswith(b"ISO-10303") or Path(step_file).stat().st_size > 0
        for p in (10, 50, 90):
            progress(p, f"step {p}")
            time.sleep(seconds / 3)
        if fail:
            raise gpu_job.JobError("Gmsh crashed")
        return b"PK\x05\x06" + b"\0" * 18, f"{settings['part_code']}_output_pack.zip"
    monkeypatch.setattr(gpu_job, "run", run)


def _part():
    from tests.test_rm_cost import add_part, project
    return add_part(project("GPU"), code="GPU-1")


# ---------- A) settings: local file only, secrets masked, never in GitHub ----------

def test_off_is_the_default_and_changes_nothing():
    assert client.get("/api/gpu/status").json()["state"] == "off"
    assert client.post("/api/gpu/heartbeat").json() == {"ok": True, "mode": "off"}
    assert client.post("/api/admin/gpu/test").json()["ok"]


def test_secrets_are_saved_locally_masked_and_kept_out_of_git(cfg):
    s = client.put("/api/admin/gpu", json={"mode": "gcloud", "url": "https://1-2-3-4.sslip.io/", "api_key": KEY,
                                            "user_id": "amit", "password": "secret-pw"}).json()
    assert s["mode"] == "gcloud" and s["url"] == "https://1-2-3-4.sslip.io" and s["api_key_masked"].endswith("WXYZ")
    text = json.dumps(s)
    assert KEY not in text and "secret-pw" not in text and s["has_password"]
    assert KEY in (cfg / "config" / "gpu_settings.json").read_text()               # only in the local file
    s = client.put("/api/admin/gpu", json={"mode": "gcloud", "api_key": "", "password": ""}).json()
    assert s["has_api_key"] and s["has_password"]                                     # empty = keep
    assert client.put("/api/admin/gpu", json={"mode": "cloud"}).status_code == 400
    assert client.put("/api/admin/gpu", json={"url": "ftp://x"}).status_code == 400
    ign = (ROOT / ".gitignore").read_text()
    assert "config/gpu_settings.json" in ign and "config/gpu_service_account.json" in ign


def test_service_account_upload_is_checked(cfg):
    bad = client.post("/api/admin/gpu/service-account", files={"file": ("sa.json", b'{"type": "user"}')})
    assert bad.status_code == 400
    sa = {"type": "service_account", "client_email": "dtc@p.iam.gserviceaccount.com", "private_key": "-----BEGIN", "project_id": "p1"}
    s = client.post("/api/admin/gpu/service-account", files={"file": ("sa.json", json.dumps(sa).encode())}).json()
    assert s["service_account"] == {"saved": True, "email": "dtc@p.iam.gserviceaccount.com"} and s["gcp_project"] == "p1"
    assert "BEGIN" not in json.dumps(s)


def test_admin_page_has_the_gpu_tab():
    html = (ROOT / "frontend" / "admin.html").read_text()
    for x in ('data-tab="gpu"', 'id="gpuMode"', 'value="colab"', 'value="gcloud"', 'id="gpuTest"', 'id="gpuStart"',
              'id="gpuStop"', 'id="gpuLight"', 'type="password" name="api_key"', 'id="gpuFolder"', 'id="gpuSa"'):
        assert x in html, x


# ---------- B) the worker API ----------

@pytest.fixture
def worker(monkeypatch, tmp_path):
    monkeypatch.setenv("DTC_GPU_API_KEY", KEY)
    monkeypatch.setattr(server, "WORK", tmp_path / "work")
    server.STATE.update(jobs={}, stopping="", last_heartbeat=time.time(), last_activity=time.time())
    return TestClient(server.app)


def test_worker_api_needs_the_key(worker, monkeypatch):
    assert worker.get("/health").status_code == 401
    assert worker.get("/health", headers={"X-API-Key": "wrong"}).status_code == 401
    h = worker.get("/health", headers={"X-API-Key": KEY}).json()
    assert h["ok"] and h["busy"] is False and h["engine"] in ("cpu", "gpu")
    monkeypatch.delenv("DTC_GPU_API_KEY")
    assert worker.get("/health", headers={"X-API-Key": ""}).status_code == 503


def test_worker_runs_a_job_and_returns_the_zip(worker, monkeypatch):
    _fake_pack(monkeypatch)
    H = {"X-API-Key": KEY}
    r = worker.post("/run-job", headers=H, files={"file": ("p.step", b"ISO-10303-21;")},
                    data={"settings": json.dumps({"part_code": "P-1"})})
    jid = r.json()["job_id"]
    for _ in range(100):
        p = worker.get(f"/progress/{jid}", headers=H).json()
        if p["status"] == "done":
            break
        time.sleep(0.1)
    assert p["status"] == "done" and p["pct"] == 100 and p["zip_name"] == "P-1_output_pack.zip"
    z = worker.get(f"/result/{jid}", headers=H)
    assert z.status_code == 200 and z.content.startswith(b"PK")
    assert worker.get("/result/nope", headers=H).status_code == 404


# ---------- D) auto-off ----------

def test_auto_off_rule():
    t = 1_000_000.0
    assert autooff.should_stop(t, t - 60, t - 60, False) == ""
    assert "heartbeat" in autooff.should_stop(t, t - 601, t - 60, False)
    assert "no job" in autooff.should_stop(t, t - 60, t - 1801, False)
    assert autooff.should_stop(t, t - 9999, t - 9999, True) == ""                    # never during a job


def test_server_stops_itself_but_never_during_a_job(worker, monkeypatch):
    calls = []
    monkeypatch.setattr(server.subprocess, "run", lambda *a, **k: calls.append(a))
    now = time.time()
    server.STATE["jobs"] = {"a": {"status": "running"}}
    server.STATE["last_heartbeat"] = now - 3600
    assert server.watch_once(now) == "" and not calls
    server.STATE["jobs"] = {"a": {"status": "done"}}
    assert "heartbeat" in server.watch_once(now) and len(calls) == 1
    assert server.STATE["stopping"]
    server.watch_once(now)
    assert len(calls) == 1                                                               # asked once only


# ---------- C) laptop flow: GPU when ready, else this laptop; v1, v2, ... ----------

def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def live_worker(worker, monkeypatch):
    """The worker API really listening on this PC (as on the Google Cloud server, without HTTPS)."""
    import uvicorn
    port = _free_port()
    monkeypatch.setenv("DTC_GPU_AUTOOFF", "0")
    srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    th.join(5)


def test_run_button_sends_the_part_to_the_gpu_server_and_saves_versions(live_worker, monkeypatch):
    _fake_pack(monkeypatch)
    pid = _part()
    client.put("/api/admin/gpu", json={"mode": "gcloud", "url": live_worker, "api_key": KEY})
    st = client.get("/api/gpu/status").json()
    assert st["state"] == "ready", st
    assert client.post("/api/admin/gpu/test").json()["ok"]
    assert client.post("/api/gpu/heartbeat").json()["ok"]
    seen = []
    for n in (1, 2):
        out = gpu_engine.run_job(pid, lambda p, t: seen.append((p, t)), poll_s=0.02)
        assert out["where"] == "gpu" and out["version"] == n and out["file"] == f"GPU-1_v{n}.zip"
    assert any("GPU engine: step 50" in t for _, t in seen)                             # the same progress, from the server
    r = client.get(f"/api/parts/{pid}/results").json()
    assert [v["version"] for v in r["versions"]] == [1, 2] and r["versions"][0]["where"] == "GPU (gcloud)"
    assert client.get(f"/api/parts/{pid}/results/GPU-1_v2.zip").content.startswith(b"PK")
    assert client.get(f"/api/parts/{pid}/results/..%2F..%2Fsecret.zip").status_code == 404
    # through the page's route: a background job with progress
    j = client.post(f"/api/parts/{pid}/run-job").json()
    from backend.app import sim_jobs
    j = sim_jobs.wait(j["id"], 60)
    assert j["status"] == "done", j


def test_wrong_key_or_failed_job_falls_back_to_this_laptop(live_worker, monkeypatch):
    pid = _part()
    local = []
    monkeypatch.setattr(gpu_engine, "_run_local", lambda part_id, progress, note, user=None: local.append(note) or {"where": "laptop", "note": note})
    client.put("/api/admin/gpu", json={"mode": "gcloud", "url": live_worker, "api_key": "wrong-key"})
    assert client.get("/api/gpu/status").json()["state"] == "error"
    assert gpu_engine.run_job(pid)["where"] == "laptop" and "API key is wrong" in local[-1]
    client.put("/api/admin/gpu", json={"mode": "gcloud", "api_key": KEY})
    _fake_pack(monkeypatch, fail=True)
    assert gpu_engine.run_job(pid)["where"] == "laptop" and "Gmsh crashed" in local[-1]
    client.put("/api/admin/gpu", json={"mode": "gcloud", "url": "http://127.0.0.1:9"})   # server off
    gpu_engine._STATUS.clear()
    assert gpu_engine.run_job(pid)["where"] == "laptop" and "not ready" in local[-1]


def test_when_both_fail_both_reasons_are_shown_and_nothing_is_called_made(live_worker, monkeypatch):
    """Bug 4 (Dec 2026): the status said "made on this laptop", but the laptop was Blocked and made nothing."""
    from backend.app import output_pack, sim_jobs, step_revs
    pid = _part()
    client.put("/api/admin/gpu", json={"mode": "gcloud", "url": live_worker, "api_key": KEY})
    _fake_pack(monkeypatch, fail=True)
    monkeypatch.setattr(output_pack, "start", lambda *a, **k: (_ for _ in ()).throw(step_revs.Blocked({"message": "Blocked: FEA is Fail"})))
    said = []
    with pytest.raises(gpu_engine.GpuError) as e:
        gpu_engine.run_job(pid, lambda p, t: said.append(t), poll_s=0.02)
    assert "Gmsh crashed" in str(e.value) and "Blocked: FEA is Fail" in str(e.value)
    assert not any("made on this laptop" in t.lower() for t in [*said, str(e.value)]), said
    assert any("Now making it on this laptop" in t for t in said)
    j = sim_jobs.wait(client.post(f"/api/parts/{pid}/run-job").json()["id"], 60)          # what the page gets
    assert j["status"] == "failed" and "Gmsh crashed" in j["error"] and "Blocked: FEA is Fail" in j["error"]
    assert gpu_engine.versions("GPU-1") == []


def test_blocked_with_the_gpu_off_says_only_the_blocked_reason(monkeypatch):
    from backend.app import output_pack, step_revs
    pid = _part()
    monkeypatch.setattr(output_pack, "start", lambda *a, **k: (_ for _ in ()).throw(step_revs.Blocked({"message": "Blocked: FEA is Fail"})))
    with pytest.raises(step_revs.Blocked):
        gpu_engine.run_job(pid)


def test_mode_off_runs_on_this_laptop(monkeypatch):
    pid = _part()
    local = []
    monkeypatch.setattr(gpu_engine, "_run_local", lambda part_id, progress, note, user=None: local.append(note) or {"where": "laptop"})
    assert gpu_engine.run_job(pid)["where"] == "laptop" and local == [""]


def test_local_run_saves_the_pack_zip_as_a_version(monkeypatch):
    """The laptop path itself: the app's own pack, then its ZIP saved as v1 (pack replaced by a quick stand-in)."""
    from backend.app import output_pack
    pid = _part()
    monkeypatch.setattr(output_pack, "start", lambda part_id, user, force=False: {"id": 7})
    monkeypatch.setattr(output_pack, "get_pack", lambda part_id, pack_id: {"status": "done", "progress": 100, "zip_file_id": 1})
    monkeypatch.setattr(gpu_engine, "_pack_zip", lambda part_id, pack_id: b"PK\x05\x06" + b"\0" * 18)
    out = gpu_engine._run_local(pid, lambda p, t: None, "")
    assert out["where"] == "laptop" and out["file"] == "GPU-1_v1.zip"


# ---------- Colab: the Drive folder is the post box ----------

def test_colab_worker_takes_the_job_from_the_drive_folder(monkeypatch, tmp_path):
    _fake_pack(monkeypatch)
    folder = tmp_path / "DTC_GPU_jobs"
    folder.mkdir()
    pid = _part()
    client.put("/api/admin/gpu", json={"mode": "colab", "drive_folder": str(folder)})
    assert client.get("/api/gpu/status").json()["state"] == "off"                     # notebook not running yet
    stop = threading.Event()

    def notebook():
        while not stop.is_set():
            colab_worker.loop(folder, poll_s=0.1, max_rounds=1)
            time.sleep(0.1)
    th = threading.Thread(target=notebook, daemon=True)
    th.start()
    time.sleep(0.5)
    gpu_engine._STATUS.clear()
    assert gpu_engine.status(fresh=True)["state"] == "ready"
    assert client.post("/api/gpu/heartbeat").json()["ok"] and (folder / "laptop.json").exists()
    out = gpu_engine.run_remote(pid, poll_s=0.1)
    assert out.name == "GPU-1_v1.zip" and out.read_bytes().startswith(b"PK")
    stop.set()
    th.join(5)
    res = []
    th = threading.Thread(target=lambda: res.append(colab_worker.loop(folder, poll_s=0.05, max_rounds=200)), daemon=True)
    th.start()
    time.sleep(0.3)                                                   # the notebook is running; Stop GPU pressed now
    assert client.post("/api/admin/gpu/stop").json()["ok"] and (folder / "stop.flag").exists()
    th.join(10)
    assert res and "Stop GPU" in res[0]


def test_colab_notebook_stops_by_itself(tmp_path):
    t = [1000.0]
    reason = colab_worker.loop(tmp_path, poll_s=0, max_rounds=5, now=lambda: (t.__setitem__(0, t[0] + 700), t[0])[1])
    assert "heartbeat" in reason or "no job" in reason
    assert json.loads((tmp_path / "worker.json").read_text())["stopped"]
    nb = json.loads((ROOT / "gpu_worker" / "DTC_GPU_Worker.ipynb").read_text())
    src = "".join("".join(c["source"]) for c in nb["cells"])
    assert "colab_worker.loop(JOB_FOLDER)" in src and "runtime.unassign()" in src and "getpass" in src and "ghp_" not in src


# ---------- Google Cloud Start / Stop with the service account ----------

def test_start_stop_call_google_cloud_with_a_signed_token(monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    gpu_engine.save_service_account(json.dumps({"type": "service_account", "client_email": "dtc@p.iam", "private_key": pem}))
    gpu_engine.save({"mode": "gcloud", "url": "http://127.0.0.1:9", "gcp_project": "p1", "gcp_zone": "asia-south1-a",
                     "gcp_instance": "dtc-gpu"})
    sent = []

    class R:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else req
        if url.endswith("/health"):
            raise gpu_engine.urllib.error.URLError("connection refused")             # the app on the server is not up
        sent.append((url, getattr(req, "method", None), dict(req.header_items()) if hasattr(req, "header_items") else {}, req.data))
        if "oauth2" in url:
            jwt = dict(x.split("=", 1) for x in req.data.decode().split("&"))["assertion"]
            claim = json.loads(base64.urlsafe_b64decode(jwt.split(".")[1] + "=="))
            assert claim["iss"] == "dtc@p.iam" and claim["scope"].endswith("/compute")
            return R(b'{"access_token": "tok"}')
        return R(b'{"status": "TERMINATED"}')
    monkeypatch.setattr(gpu_engine.urllib.request, "urlopen", urlopen)
    assert gpu_engine.start()["ok"]
    assert any(u.endswith("/projects/p1/zones/asia-south1-a/instances/dtc-gpu/start") and m == "POST" for u, m, _, _ in sent)
    assert any(h.get("Authorization") == "Bearer tok" for *_, h, _ in [(s[0], s[1], s[2], s[3]) for s in sent if "compute" in s[0]])
    gpu_engine._STATUS.clear()
    assert gpu_engine.status(fresh=True)["state"] == "off"                               # TERMINATED = stopped
    assert gpu_engine.stop()["ok"] and any(u.endswith("/dtc-gpu/stop") for u, *_ in sent)


# ---------- the job itself on the worker (the real pack of a real sample part) ----------

@pytest.mark.skipif(not __import__("backend.app.fea", fromlist=["x"]).available()["available"], reason="Gmsh / CalculiX needed")
def test_real_job_on_the_worker():
    """gpu_job.run makes the real pack of a sample part as the worker does: import, settings, pack, ZIP."""
    import zipfile
    from io import BytesIO
    step = ROOT / "samples" / "machined_block.step"
    if not step.exists():
        step = next((ROOT / "samples").glob("*block*.step"))
    data, name = gpu_job.run(step, {"part_code": "GPU-REAL-1", "file_name": step.name,
                                    "fields": {"material": "Aluminium 6061-T6 bar", "process": "machined", "annual_volume": 5000}})
    z = zipfile.ZipFile(BytesIO(data))
    assert name.endswith(".zip") and len(z.namelist()) > 3


def test_real_sheet_metal_job_makes_the_die_files(monkeypatch):
    """Bug 2 (Dec 2026): a sheet-metal job on the GPU server. The files are looked at one by one: a pack is also "done" when its
    die files could not be made. (Run on Python 3.10 too: that is what the server has.) Without the FEA, which has its own tests."""
    import zipfile
    from io import BytesIO

    from backend.app import output_pack
    monkeypatch.setitem(output_pack.CATALOGUE, "sheet_metal", [x for x in output_pack.CATALOGUE["sheet_metal"] if x["group"] != "fea"])
    data, _ = gpu_job.run(ROOT / "samples" / "large_sheet_channel.step", {
        "part_code": "GPU-SHEET-1", "file_name": "large_sheet_channel.step",
        "fields": {"material": "CRCA IS 513 CR1 / D (DC01)", "process": "sheet_metal_multistage", "annual_volume": 100000}})
    z = zipfile.ZipFile(BytesIO(data))
    index = z.read(next(n for n in z.namelist() if n.endswith("00 Index.txt"))).decode()
    # owner 2 Jan 2027: part cost files wait for the Part costing step (no part cost is saved here), so they are not made
    bad = [ln.strip() for ln in index.splitlines() if ("n/a" in ln or "failed" in ln) and "Waits for Part costing" not in ln]
    assert not [b for b in bad if "part-fix" in b or "die" in b.lower() or "tool" in b.lower() or "stage" in b.lower()], bad
    names = " ".join(z.namelist()).lower()
    for ext in (".step", ".dxf", ".pdf", ".zip", ".xlsx"):
        assert ext in names, ext
    assert z.testzip() is None
