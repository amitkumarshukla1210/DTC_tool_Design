"""Owner's report 22 Dec 2026: "data was already made (tool design, Sim 1, Sim 2 and other data); after I close the software and
open it again it starts from zero"; asked what he sees: "Pages are empty, must click Run".

End to end, as he works: a real app process (uvicorn) on its own data folder; a sample part gets its design analysis, tool
design, Simulation 1 and Simulation 2; the app is closed; the monthly rate update of the next start writes its records into
the master data database (what the Windows kit does at every start); the app is opened again and a real browser opens the
part's tabs.

Root causes found (each checked on the code before the fix):
1. the update's records made the kept results look made on other master data (tests/test_restart_keeps_results.py);
2. the part page started a tab's blocks only on a click of the tab, never when the page opened on it (?tab=design / sim);
   the Tool design tab asked the cavities before it showed the kept design; the Simulation tab showed the kept Sim 1 result
   only after "Analyse" and the Sim 2 runs only after opening "Flow simulation";
3. every request read the master data tables again from the file (no memory between calls): right after a start the part
   page's 25 requests at once took 30-60 s, so the tabs stayed empty that long.
"""

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "plastic_cover.step"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _env(data: Path, port: int) -> dict:
    e = dict(os.environ)
    e.update({"COSTING_DB_PATH": str(data / "master_data" / "costing_db.sqlite"),
              "MASTER_DATA_PATH": str(data / "master_data" / "master_data.xlsx"),
              "DATABASE_URL": "sqlite:///" + (data / "data" / "projects.sqlite").as_posix(),
              "DTC_STORAGE_FOLDER": str(data / "storage"), "DTC_BACKUP_FOLDER": str(data / "backups"),
              "DTC_DATA_FOLDER": str(data), "DTC_PASSWORD_KEY_FILE": str(data / "keys" / "k.key"),
              "DTC_MODE": "local", "DTC_AUTO_RATES": "0", "PYTHONUTF8": "1", "DTC_PORT": str(port)})
    for k in ("DTC_NO_DISK_KEEP", "DTC_AUTO_RERUN", "DTC_PACK_PROCESS", "DTC_FEA_PARALLEL"):
        e.pop(k, None)                                    # as the app runs, not as the in-process tests run it
    return e


class App:
    """The app in its own process, as DTC_Start runs it."""

    def __init__(self, data: Path):
        self.data, self.port = data, _free_port()
        self.log = open(data / f"app-{self.port}.log", "w")
        self.p = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app", "--port", str(self.port)],
                                  cwd=ROOT, env=_env(data, self.port), stdout=self.log, stderr=subprocess.STDOUT)
        self.base = f"http://127.0.0.1:{self.port}"
        self.c = httpx.Client(base_url=self.base, timeout=900)
        for _ in range(240):
            try:
                if self.c.get("/api/projects").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("the app did not start: " + (data / f"app-{self.port}.log").read_text()[-2000:])

    def close(self):
        self.c.close()
        self.p.terminate()
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.log.close()


def _make_results(app: App) -> int:
    c = app.c
    proj = c.post("/api/projects", json={"code": "RESTART", "name": "Restart check"}).json()
    with open(SAMPLE, "rb") as fh:
        m = c.post("/api/import/step", files={"file": (SAMPLE.name, fh)}).json()
    key = next(k for k, v in m["defs"].items() if not v["is_assembly"])
    r = c.post(f"/api/import/{m['token']}/commit", json={"project_id": proj["id"], "items": {
        key: {"material": "ABS", "process": "injection_moulding", "part_code": "RESTART-1"}}})
    assert r.status_code == 200, r.text
    pid = next(x["id"] for x in c.get("/api/parts", params={"q": "RESTART-1"}).json()["rows"] if x["part_code"] == "RESTART-1")
    assert c.get(f"/api/parts/{pid}/design-analysis").status_code == 200
    assert c.get(f"/api/parts/{pid}/simulation").status_code == 200                      # Simulation 1
    assert c.get(f"/api/parts/{pid}/tool-design").status_code == 200                     # tool design (made and kept)
    j = c.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "design", "video": False}).json()
    for _ in range(600):                                                                 # Simulation 2
        j = c.get(f"/api/parts/{pid}/sim-jobs/{j['id']}").json()
        if j.get("status") in ("done", "failed", "error"):
            break
        time.sleep(1)
    assert j.get("status") == "done", j
    for url in ("", "/tool-cost", "/rm-cost", "/piece-cost", "/steps"):          # the results looked at once, as on the page
        assert c.get(f"/api/parts/{pid}{url}").status_code == 200
    return pid


def _next_start_rate_update(data: Path):
    """What the Windows kit's start does first (DTC_AUTO_RATES=1): the monthly rate update. Its sources cannot be reached
    (as on a PC without internet or behind a proxy), so it writes only its own records, as at every start."""
    code = ("from backend.app import auto_rates\n"
            "def no_net(url, accept=None):\n    raise OSError('no internet (test)')\n"
            f"r = auto_rates.run(http=no_net, out_dir=r'{data / 'country_rates'}', build=False)\n"
            "assert r['status'] == 'ok', r\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=_env(data, 0), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr


def _states(app: App, pid: int) -> dict:
    return {s["step"]: (s["state"], (s.get("latest") or {}).get("rev")) for s in app.c.get(f"/api/parts/{pid}/steps").json()["steps"]}


def _browser(node, app: App, pid: int):
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "restart_pages_check.js"), app.base, str(pid), "45"],
                       capture_output=True, text=True, timeout=600)
    if "Executable doesn't exist" in r.stderr:
        pytest.skip("no browser for playwright on this PC")
    print(r.stdout)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr


@pytest.mark.skipif(bool(os.environ.get("DTC_TEST_COSTING_PG")), reason="checks the SQLite file is written at start; the "
                    "restart on PostgreSQL is checked by test_costing_pg")
def test_after_close_and_open_the_part_pages_show_the_kept_results(tmp_path):
    node = shutil.which("node")
    if not node or subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("node with playwright not installed")
    data = tmp_path / "DTC_Data"
    (data / "master_data").mkdir(parents=True)
    (data / "data").mkdir()
    for f in ("costing_db.sqlite", "master_data.xlsx"):
        shutil.copy(ROOT / "master_data" / f, data / "master_data" / f)
    _next_start_rate_update(data)               # the first start ever (fills the 24-month rate history once)

    app = App(data)
    try:
        pid = _make_results(app)
        before = _states(app, pid)
        made_at = app.c.get(f"/api/parts/{pid}/tool-design", params={"wait": 0}).json()["kept"]
        assert made_at, "no kept tool design"
    finally:
        app.close()                               # the owner closes the software

    db = data / "master_data" / "costing_db.sqlite"
    stamp = db.stat().st_mtime_ns
    _next_start_rate_update(data)
    assert db.stat().st_mtime_ns != stamp         # the start wrote into the master data database (the cause)

    app = App(data)                               # ... and opens it again
    try:
        assert app.c.get(f"/api/parts/{pid}/tool-design", params={"wait": 0}).json()["kept"] == made_at   # the same design
        after = _states(app, pid)
        assert after == before, (before, after)   # no step out of date, no new revision
        assert after["design_analysis"][0] != "Out of date"
        _browser(node, app, pid)                  # the tabs show the kept results by themselves
        now = _states(app, pid)
        if now != before:                         # which step got a new revision, and why (its change note)
            steps = {s["step"]: s for s in app.c.get(f"/api/parts/{pid}/steps").json()["steps"]}
            print({k: [(r.get("rev"), r.get("change"), r.get("detail"), r.get("made_from")) for r in steps[k]["revisions"]]
                   for k in now if now[k] != before[k]})
            import sqlite3
            con = sqlite3.connect(data / "data" / "projects.sqlite")
            print(con.execute("SELECT id, action, substr(detail, 1, 160), at FROM history ORDER BY id").fetchall())
        assert now == before                      # opening the pages made nothing again
    finally:
        app.close()
