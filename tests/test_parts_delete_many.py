"""Owner, 27 Dec 2026: "these parts were deleted by me" - they were still in the list; "admin selects several parts and deletes them
without typing the part code, but must enter the admin password".

Causes found: the backup before a delete can take minutes and the page said nothing, a refusal was written above the list, out of
sight; and after an update the browser went on using the page scripts of the old version."""
import shutil
import subprocess
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import backup_tools, projects_db as db, register
from backend.app.main import app
from tests.test_project_access_browser import ROOT, app as running  # noqa: F401  (fixture: the app in its own process, with logins)
from tests.test_rm_cost import add_part, project
from tests.test_server_mode import PW, login, make, server  # noqa: F401  (fixture)


def _parts(c, code, n=3):
    p = c.post("/api/projects", json={"code": code, "name": code}).json()
    ids = []
    for i in range(n):
        with open(ROOT / "samples" / "plastic_cover.step", "rb") as fh:
            m = c.post("/api/import/step", files={"file": ("plastic_cover.step", fh)}).json()
        r = c.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {
            m["root"]: {"material": "ABS", "process": "injection_moulding", "part_code": f"{code}-{i:02d}"}}})
        assert r.status_code == 200, r.text
        ids += r.json()["part_ids"]
    return ids


def _codes(c):
    return {r["part_code"]: r for r in c.get("/api/parts?limit=200").json()["rows"]}


def test_an_admin_deletes_several_parts_with_the_password_and_no_backup(server, monkeypatch):  # noqa: F811
    login(server, "admin")
    ids, made = _parts(server, "MANY", 4), []
    monkeypatch.setattr(backup_tools, "make_backup", lambda *a, **k: made.append(k["label"]))
    # MANY-01 is moulded into MANY-00 (both selected: works), MANY-03 into MANY-02 (only MANY-03 selected: stays, with the reason)
    with db.engine().begin() as conn:
        conn.execute(db.part_inserts.insert(), [{"part_id": ids[0], "insert_part_id": ids[1], "quantity": 1},
                                                {"part_id": ids[2], "insert_part_id": ids[3], "quantity": 1}])
    ask = {"part_ids": [ids[1], ids[0], ids[3]]}
    for bad in ("", "wrong password"):
        r = server.post("/api/parts/delete-many", json=ask | {"password": bad})
        assert r.status_code == 400 and "Wrong admin password" in r.json()["detail"]
    assert not made and len(_codes(server)) == 4
    r = server.post("/api/parts/delete-many", json=ask | {"password": PW})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["deleted"] == ["MANY-00", "MANY-01"] and made == [] and out["backup"] == ""
    assert [x["part_code"] for x in out["failed"]] == ["MANY-03"] and "MANY-02" in out["failed"][0]["reason"] and "NOT deleted" in out["message"]
    assert set(_codes(server)) == {"MANY-02", "MANY-03"} and register.deleting() == set()
    with db.engine().connect() as conn:
        kept = " ".join(str(tuple(x)) for t in (db.history,) for x in conn.execute(t.select()))
    assert "MANY-00" in kept and "deleted" in kept and PW not in kept              # traced, never with the password
    assert server.post("/api/parts/delete-many", json={"part_ids": [], "password": PW}).status_code == 400


def test_one_part_no_backup_for_an_admin_but_one_for_other_users(server, monkeypatch):  # noqa: F811
    login(server, "admin")
    ids, made, real = _parts(server, "ONE", 2), [], backup_tools.make_backup
    make(server, "anna", "approver")
    monkeypatch.setattr(backup_tools, "make_backup", lambda *a, **k: made.append(k["label"]) or real(*a, **k))
    login(server, "admin")
    r = server.delete(f"/api/parts/{ids[0]}?confirm=ONE-00")
    assert r.status_code == 200 and r.json()["backup"] == "" and "Backup" not in r.json()["message"] and made == []
    login(server, "anna")
    r = server.delete(f"/api/parts/{ids[1]}?confirm=ONE-01")
    assert r.status_code == 200 and "Backup:" in r.json()["message"] and made == ["dtc-before-delete-ONE-01"]


def test_only_an_admin_may_delete_several_parts(server):  # noqa: F811
    login(server, "admin")
    ids = _parts(server, "ROLE", 2)
    for name, role in (("anna", "approver"), ("hans", "head"), ("eric", "engineer")):
        make(server, name, role)
    for name in ("anna", "hans", "eric"):
        login(server, name)
        assert server.post("/api/parts/delete-many", json={"part_ids": ids, "password": PW}).status_code == 403
    login(server, "admin")
    assert len(_codes(server)) == 2


def test_without_logins_there_is_no_password_to_check():
    pid = add_part(project("NOLOG"))
    r = TestClient(app).post("/api/parts/delete-many", json={"part_ids": [pid], "password": "x"})
    assert r.status_code == 403 and "one by one" in r.json()["detail"]


@pytest.mark.parametrize("fails", [False, True])
def test_the_list_says_deleting_while_the_backup_runs(monkeypatch, fails):
    c, go = TestClient(app), threading.Event()
    pid = add_part(project("SLOW"), code="SLOW-1")

    def slow(*a, label="", **k):
        assert go.wait(20)
        if fails:
            raise OSError("disk full")
        from pathlib import Path
        return Path(label + ".zip")
    monkeypatch.setattr(backup_tools, "make_backup", slow)
    done = []
    t = threading.Thread(target=lambda: done.append(TestClient(app, raise_server_exceptions=False).delete(f"/api/parts/{pid}?confirm=SLOW-1").status_code))
    t.start()
    for _ in range(100):
        if register.deleting():
            break
        time.sleep(0.05)
    assert _codes(c)["SLOW-1"]["deleting"] is True
    r = c.delete(f"/api/parts/{pid}?confirm=SLOW-1")
    assert r.status_code == 400 and "being deleted already" in r.json()["detail"]
    go.set()
    t.join(20)
    assert register.deleting() == set() and (done == [500] and _codes(c)["SLOW-1"]["deleting"] is False if fails else done == [200] and not _codes(c))


def test_the_browser_asks_for_pages_and_scripts_again_after_an_update():
    c = TestClient(app)
    for path in ("/parts", "/part", "/static/parts.js", "/static/register.css"):
        assert c.get(path).headers["cache-control"] == "no-cache", path
    tag = c.get("/static/parts.js").headers["etag"]
    assert c.get("/static/parts.js", headers={"If-None-Match": tag}).status_code == 304      # unchanged: a short answer only


def test_the_parts_list_in_a_real_browser(running, tmp_path):  # noqa: F811
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    c = httpx.Client(base_url=running, timeout=300)
    login(c)
    ids = _parts(c, "ROW", 30)
    assert c.put(f"/api/parts/{ids[0]}", json={"name": "TL221PPTCR180_131_long_name", "material": "PA6 GF30"}).status_code == 200
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "parts_delete_check.js"), running, PW, str(tmp_path)], cwd=ROOT, capture_output=True,
                       text=True, timeout=300)
    print(r.stdout, r.stderr)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr
