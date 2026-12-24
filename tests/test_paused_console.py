"""Owner's report 23 Dec 2026: "Still part is taking too much time for loading" - every page (part, dashboard, parts list)
stayed on "Loading" for over 2 minutes or for ever, CPU low. Root cause: the app wrote a line into its console window for every
page, from the thread that answers all pages, and a paused Windows console (a click in it: 'Select' mode) makes that write
wait - the whole app waited. Here the console is paused the same way (the app's output is a pipe nobody reads) and the app
started as the Windows kit starts it (python -m backend.app.server_runner): pages keep answering, and every line is in
DTC_Data/logs/server-<date>.txt."""

import os
import shutil
import subprocess
import sys
import time

import httpx

from backend.app import server_runner
from tests.test_restart_pages_show_kept import ROOT, _env, _free_port

PW = "correct horse battery"


def test_pages_keep_answering_while_the_console_window_is_paused(tmp_path):
    shutil.copytree(ROOT / "master_data", tmp_path / "master_data")
    port = _free_port()
    env = _env(tmp_path, port) | {"DTC_MODE": "server", "DTC_ADMIN_PASSWORD": PW, "DTC_PORT": str(port),
                                  "DTC_AUTO_RATES": "0", "DTC_AUTO_RERUN": "0"}
    p = subprocess.Popen([sys.executable, "-m", "backend.app.server_runner"], cwd=ROOT, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)          # never read: the paused window
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(240):
            try:
                if httpx.get(base + "/api/server/health", timeout=5).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        c = httpx.Client(base_url=base, timeout=20)                                 # a page that waits 20 s fails the test
        assert c.post("/api/auth/login", json={"username": "admin", "password": PW}).status_code == 200
        # before the fix the app stopped after about 1,000 pages here (the pipe of 64 KB was full; a paused Windows
        # console stops it at once); 3,000 pages write over 250 KB of lines
        for i in range(750):
            for url in ("/api/parts?limit=5", "/dashboard", "/api/projects", "/api/server/health"):
                assert c.get(url).status_code < 500, url
        logs = list((tmp_path / "logs").glob("server-*.txt"))
        assert logs and logs[0].read_text(encoding="utf-8").count('"GET /dashboard') >= 750      # every line in the file
    finally:
        p.kill()
        p.wait(30)


def test_a_line_never_waits_for_the_console(tmp_path):
    """The stream itself: a console that never takes text does not hold up the writer; the file gets every line."""
    r, w = os.pipe()                                         # nobody reads r: writes to w block once 64 KB are in it
    stuck = os.fdopen(w, "w")
    (tmp_path / "logs").mkdir()
    out = server_runner.ConsoleWriter(stuck, tmp_path / "logs", "out")
    t = time.time()
    for i in range(20000):
        out.write(f"line {i} {'x' * 60}\n")
    assert time.time() - t < 10                             # 1.3 MB of lines: none waited for the console
    assert out.dropped > 0                                  # the window missed lines while paused ...
    assert next((tmp_path / "logs").glob("server-*.txt")).read_text(encoding="utf-8").count("\n") == 20000   # ... the file has all
    os.close(r)
