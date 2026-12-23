"""R6-4a end to end in a real browser, on a real app process with logins on (server mode): the owner limits a project on
the project dashboard (Access) and picks one person with View; someone not picked does not find it; the View person
finds it and cannot change who sees it."""

import shutil
import subprocess
import time

import httpx
import pytest

from tests.test_restart_pages_show_kept import ROOT, _env, _free_port

PW = "correct horse battery"


@pytest.fixture
def app(tmp_path):
    shutil.copytree(ROOT / "master_data", tmp_path / "master_data")
    port = _free_port()
    env = _env(tmp_path, port) | {"DTC_MODE": "server", "DTC_ADMIN_PASSWORD": PW}
    log = open(tmp_path / "app.log", "w")
    p = subprocess.Popen(["python", "-m", "uvicorn", "backend.app.main:app", "--port", str(port)], cwd=ROOT, env=env,
                         stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(240):
        try:
            if httpx.get(base + "/api/server/health").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    yield base
    p.terminate()
    p.wait(30)
    log.close()


def test_owner_limits_a_project_on_the_dashboard(app):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    c = httpx.Client(base_url=app, timeout=300)
    assert c.post("/api/auth/login", json={"username": "admin", "password": PW}).status_code == 200
    for u in ("ownb", "vwb", "othb"):
        assert c.post("/api/users", json={"username": u, "password": PW, "role": "engineer", "name": u}).status_code == 200
    c.post("/api/auth/logout")
    assert c.post("/api/auth/login", json={"username": "ownb", "password": PW}).status_code == 200
    p = c.post("/api/projects", json={"code": "BRSEC", "name": "Browser secret"}).json()
    c.post("/api/auth/logout")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "project_access_check.js"), app, str(p["id"]), "BRSEC", PW],
                       cwd=ROOT, capture_output=True, text=True, timeout=300)
    print(r.stdout, r.stderr)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr
