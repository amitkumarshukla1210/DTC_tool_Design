"""DTC_Move_Projects.bat on a laptop whose rates are still in the file (owner, 27 Dec 2026: "STOPPED: Your rates are not on PostgreSQL yet").

Needs initdb of PostgreSQL (a server of its own, with a password for postgres as on Windows); skipped without it."""
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from tests.test_projects_pg import filled  # noqa: F401
from tests.test_windows_kit import REPO, kit  # noqa: F401

BIN = next(iter(sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)), None)
pytestmark = pytest.mark.skipif(not BIN or not (BIN / "initdb").exists() or os.name == "nt", reason="needs the PostgreSQL server programs")
PW = "Owner's pass-1 ₹"


@pytest.fixture(scope="module")
def server():
    d = Path(tempfile.mkdtemp(prefix="dtcpgpw."))
    (d / "pw").write_text(PW + "\n", encoding="utf-8")
    root = os.geteuid() == 0
    if root:
        subprocess.run(["chown", "-R", "postgres", str(d)], check=True)
    run = (lambda *a: subprocess.run(["setpriv", "--reuid=postgres", "--regid=postgres", "--clear-groups", *a], check=True, cwd=d, stdout=subprocess.DEVNULL)) if root else \
        (lambda *a: subprocess.run(a, check=True, stdout=subprocess.DEVNULL))
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # an older code page as on a Windows server: the app's own database must be UTF-8 all the same
    run(str(BIN / "initdb"), "-D", str(d / "d"), "-U", "postgres", "-A", "scram-sha-256", f"--pwfile={d / 'pw'}", "-E", "LATIN1", "--locale=C")
    run(str(BIN / "pg_ctl"), "-D", str(d / "d"), "-o", f"-p {port} -k {d} -c listen_addresses=127.0.0.1", "-l", str(d / "log"), "-w", "start")
    yield port
    run(str(BIN / "pg_ctl"), "-D", str(d / "d"), "-m", "fast", "-w", "stop")
    shutil.rmtree(d)


@pytest.fixture
def laptop(kit, filled, monkeypatch, server):  # noqa: F811
    app_ = kit.app_dir()
    for d in ("backend", "scripts", "frontend", "theme"):
        shutil.copytree(REPO / d, app_ / d, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(REPO / "VERSION", app_ / "VERSION")
    shutil.copytree(REPO / "master_data", kit.DATA / "master_data")
    (kit.DATA / "data").mkdir()
    shutil.copy2(filled[0], kit.DATA / "data" / "projects.sqlite")
    monkeypatch.setattr(kit, "ask", lambda q, default="": str(server) if "port" in q else default)
    kit.typed = [PW]
    monkeypatch.setattr(kit, "ask_hidden", lambda q: kit.typed.pop(0) if kit.typed else "", raising=False)
    return kit


def files(k):
    return (k.DATA / "master_data" / "costing_db.sqlite").read_bytes(), (k.DATA / "data" / "projects.sqlite").read_bytes()


def test_rates_and_projects_move_in_one_run_and_come_back(laptop, capfd, monkeypatch):
    k, before = laptop, files(laptop)
    assert k.main(["move-projects"]) == 0
    out = capfd.readouterr().out
    assert "STEP 1 of 2" in out and "STEP 2 of 2" in out and "every row compared: the same" in out and "DONE" in out
    assert files(k) == before and k.projects_switch().exists()
    url = k.pg_url()
    assert url.startswith("postgresql://dtc_tool_design")
    # the password of postgres is nowhere, the app's own only in its key file
    own = url.split(":")[2].split("@")[0]
    assert PW not in out and own not in out
    for f in (f for f in k.BASE.rglob("*") if f.is_file() and f.name != "costing_database_url"):
        b = f.read_bytes()
        assert PW.encode() not in b and own.encode() not in b, f
    import psycopg
    with psycopg.connect(url) as c:
        assert c.execute("SHOW server_encoding").fetchone()[0] == "UTF8"
        assert c.execute("SELECT name FROM projects.projects").fetchone()[0] == "Kühlschrank ₹ Ø12"
    # the app itself, started as the kit starts it, reads its rates and projects there
    code = ("from fastapi.testclient import TestClient; from backend.app.main import app; from backend.app import costing_db; c = TestClient(app); "
            "print(costing_db.url().startswith('postgresql'), [p['code'] for p in c.get('/api/projects').json()], len(c.get('/api/register-meta').json()['materials']) > 50)")
    env = {**k.app_env(), "DTC_AUTO_RATES": "0", "DTC_OUTPUT_PACKS": "0", "DTC_MODE": "local"}
    r = subprocess.run([str(k.venv_python()), "-c", code], cwd=k.app_dir(), env=env, capture_output=True, text=True)
    assert r.stdout.strip().endswith("True ['MV1'] True"), r.stdout + r.stderr[-1500:]
    assert k.from_postgresql(k.backup(parts=("master_data", "data")), "master_data")
    # and everything back into the files
    assert k.main(["move-projects"]) == 0
    assert not k.pg_url() and not k.projects_switch().exists() and k.app_env()["DATABASE_URL"].startswith("sqlite:///")
    with closing(sqlite3.connect(k.DATA / "master_data" / "costing_db.sqlite")) as c, closing(sqlite3.connect(REPO / "master_data" / "costing_db.sqlite")) as o:
        q = "SELECT count(*) FROM processes"
        assert c.execute(q).fetchone() == o.execute(q).fetchone()
    # a second move finds the database of the first one; "no" changes nothing
    k.typed = [PW]
    monkeypatch.setattr(k, "yes", lambda q, default=True: default)
    assert k.main(["move-projects"]) == 0
    assert "already" in capfd.readouterr().out and not k.pg_url()


def _admin(server, db="postgres", **kw):
    import psycopg
    return psycopg.connect(**({"host": "127.0.0.1", "port": server, "user": "postgres", "password": PW, "dbname": db, "autocommit": True} | kw))


@pytest.mark.parametrize("name", ["design_to_cost", "dtc_tool_design"])
def test_a_database_and_login_of_another_program_are_never_touched(laptop, server, capfd, name):
    """Owner's laptop, 27 Dec 2026: "permission denied for database design_to_cost" - a database of that name was there already, not made by the kit."""
    with _admin(server) as c:
        for x in ("DATABASE", "ROLE"):
            c.execute(f"DROP {x} IF EXISTS {name}")
        c.execute(f"CREATE ROLE {name} LOGIN PASSWORD 'their own'")
        c.execute(f"CREATE DATABASE {name} ENCODING 'UTF8' TEMPLATE template0")
    with _admin(server, name) as c:
        c.execute("CREATE TABLE theirs (v int)")
        c.execute("INSERT INTO theirs VALUES (7)")
    try:
        assert laptop.main(["move-projects"]) == 0, capfd.readouterr().out
        assert laptop.projects_switch().exists() and not laptop.pg_url().endswith("/" + name)
        with _admin(server, name) as c:
            assert c.execute("SELECT v FROM theirs").fetchall() == [(7,)]
            assert c.execute("SELECT count(*) FROM information_schema.schemata WHERE schema_name IN ('costing', 'projects')").fetchone()[0] == 0
        _admin(server, name, user=name, password="their own").close()                # its login still works with its own password
    finally:
        with _admin(server) as c:
            c.execute(f"DROP DATABASE {name}")
            c.execute(f"DROP ROLE {name}")


def test_a_wrong_password_changes_nothing(laptop, capfd):
    k, before = laptop, files(laptop)
    k.typed = ["wrong-1", "wrong-2", "wrong-3"]
    assert k.main(["move-projects"]) == 1
    out = capfd.readouterr().out
    assert "did not accept the password. Nothing was changed" in out and "wrong-" not in out
    assert not k.pg_url() and files(k) == before and not k.projects_switch().exists()


def test_no_server_says_what_to_install(laptop, capfd, monkeypatch):
    k = laptop
    monkeypatch.setattr(k, "ask", lambda q, default="": "1" if "port" in q else default)
    assert k.main(["move-projects"]) == 1
    out = capfd.readouterr().out
    assert "postgresql.org/download/windows" in out and "Nothing was changed" in out and not k.pg_url()


def test_a_copy_that_fails_leaves_the_rates_in_the_file(laptop, capfd, monkeypatch):
    k = laptop

    def broken(*a, **kw):
        raise k.KitError("cut off")
    monkeypatch.setattr(k, "pg_copy", broken)
    assert k.main(["move-projects"]) == 1
    assert not k.pg_url() and not (k.DATA / "keys" / "costing_database_url").exists()


def test_lost_address_with_projects_on_the_server_stops(laptop, capfd):
    k = laptop
    (k.DATA / "keys").mkdir(exist_ok=True)
    k.projects_switch().write_text("x")
    assert k.main(["move-projects"]) == 1 and "address is missing" in capfd.readouterr().out
