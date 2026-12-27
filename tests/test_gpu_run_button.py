"""Bug 1 and 4 (Dec 2026): the button "Make all outputs" with the GPU mode on, clicked in a real browser.

Root cause 1: frontend/parts.js had two functions runJob; the second replaced the first, so the click asked for the address
"[object Object]" and the page said nothing. Root cause 4: the status said "made on this laptop" before the laptop had made
anything. The app runs in this process on a free port; the GPU server is a small stand-in that answers its real addresses."""

import json
import re
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"
KEY = "fake-gpu-key"


# ---------- no page may load two functions of the same name ----------

def _scripts(html: Path) -> list[str]:
    return re.findall(r'<script src="/static/([\w.-]+\.js)"', html.read_text(encoding="utf-8"))


def duplicates(html: Path) -> dict[str, list[str]]:
    """Names defined twice at the top level of the scripts of one page (they share one global scope: the last one wins)."""
    seen: dict[str, list[str]] = {}
    for s in _scripts(html):
        for n, line in enumerate((FRONT / s).read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"(?:async\s+)?function\s*\*?\s*(\w+)|(?:const|let|var|class)\s+(\w+)", line)
            if m:
                seen.setdefault(m[1] or m[2], []).append(f"{s}:{n}")
    return {k: v for k, v in seen.items() if len(v) > 1}


@pytest.mark.parametrize("page", sorted(p.name for p in FRONT.glob("*.html")))
def test_no_name_is_defined_twice_on_a_page(page):
    assert duplicates(FRONT / page) == {}


# ---------- the click in a browser ----------

class FakeGpu(BaseHTTPRequestHandler):
    fail = False
    asked = 0
    got: list = []

    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype="application/json", code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, d):
        self._send(json.dumps(d).encode())

    def do_GET(self):
        c = type(self)
        if self.headers.get("X-API-Key") != KEY:
            return self._send(b"{}", code=401)
        if self.path == "/health":
            return self._json({"ok": True, "busy": False, "engine": "gpu", "version": "fake"})
        if self.path == "/progress/job1":
            c.asked += 1
            if c.fail:
                return self._json({"status": "failed", "pct": 5, "text": "Failed", "error": "GPU out of memory"})
            done = c.asked > 4
            return self._json({"status": "done" if done else "running", "pct": min(100, c.asked * 20), "text": f"step {c.asked}"})
        if self.path == "/result/job1":
            return self._send(b"PK\x05\x06" + b"\0" * 18, "application/zip")
        return self._send(b"{}", code=404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/run-job":
            type(self).got.append(body)
            return self._json({"job_id": "job1"})
        return self._json({"ok": True})


def _browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    if subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("playwright for node not installed")
    return node


@pytest.fixture
def site(tmp_path, monkeypatch):
    """(address of the app, its test client, the fake GPU): own settings folder, own Results folder, a new part."""
    import uvicorn
    from fastapi.testclient import TestClient

    from backend.app import gpu_engine
    from backend.app.main import app
    monkeypatch.setenv("DTC_GPU_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("DTC_STORAGE_FOLDER", str(tmp_path / "storage"))
    gpu_engine._STATUS.clear()
    FakeGpu.fail, FakeGpu.asked, FakeGpu.got = False, 0, []
    gpu = ThreadingHTTPServer(("127.0.0.1", 0), FakeGpu)
    threading.Thread(target=gpu.serve_forever, daemon=True).start()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    c = TestClient(app)
    c.put("/api/admin/gpu", json={"mode": "gcloud", "url": f"http://127.0.0.1:{gpu.server_address[1]}", "api_key": KEY})
    yield f"http://127.0.0.1:{port}", c
    srv.should_exit = True
    th.join(10)
    gpu.shutdown()
    gpu_engine._STATUS.clear()


def _part(code):
    from tests.test_rm_cost import add_part, project
    return add_part(project("GPUBTN"), code=code)


def _click(base, pid, mode):
    r = subprocess.run([_browser(), str(ROOT / "tests" / "js" / "gpu_run_check.js"), base, str(pid), mode],
                       capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr


def test_click_sends_the_job_shows_progress_and_the_new_version(site):
    base, c = site
    pid = _part("GPUBTN-1")
    assert c.get(f"/api/parts/{pid}/results").json()["versions"] == []
    _click(base, pid, "ok")
    assert len(FakeGpu.got) == 1 and b"GPUBTN-1" in FakeGpu.got[0]                      # one job reached the GPU server
    v = c.get(f"/api/parts/{pid}/results").json()["versions"]
    assert [(x["version"], x["where"]) for x in v] == [(1, "GPU (gcloud)")]


def test_click_shows_both_reasons_when_gpu_and_laptop_fail(site, monkeypatch):
    from backend.app import output_pack, step_revs
    base, c = site
    pid = _part("GPUBTN-2")
    FakeGpu.fail = True

    def blocked(*a, **k):
        raise step_revs.Blocked({"message": "Blocked: Simulation 1 is Fail"})
    monkeypatch.setattr(output_pack, "start", blocked)
    _click(base, pid, "fail")
    assert c.get(f"/api/parts/{pid}/results").json()["versions"] == []
