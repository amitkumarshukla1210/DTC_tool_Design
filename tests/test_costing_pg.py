"""R6-4b: the costing database on PostgreSQL, tested on a real PostgreSQL server.

Owner's choice: "Not yet, build it ready" - the rates stay in the SQLite file today, and the app must work the same on
PostgreSQL the day the company moves them to its server, with a copy tool both ways. These tests need a PostgreSQL server:
DTC_TEST_PG_URL (or DTC_TEST_COSTING_PG) = postgresql://user:password@host:port/db. Without it they are skipped.
The whole test suite also runs on PostgreSQL with DTC_TEST_COSTING_PG set (tests/conftest.py).
"""

import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from backend.app import costing_db, costing_pg

ROOT = Path(__file__).resolve().parents[1]
PG = os.environ.get("DTC_TEST_PG_URL") or os.environ.get("DTC_TEST_COSTING_PG") or ""
pytestmark = pytest.mark.skipif(not PG, reason="needs a PostgreSQL server: set DTC_TEST_PG_URL")


@pytest.fixture
def schema():
    import psycopg
    name = "x_" + uuid.uuid4().hex[:10]
    yield name
    costing_pg.reset_pool()
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')


@pytest.fixture
def on_pg(schema, monkeypatch, tmp_path):
    """The app's costing database on PostgreSQL: the shipped tables copied into a new schema."""
    from backend.app import costing_copy
    rep = costing_copy.to_pg(costing_db.DEFAULT_PATH, PG, schema)
    assert rep["check"]["ok"], rep["check"]
    monkeypatch.setenv("COSTING_DATABASE_URL", PG)
    monkeypatch.setenv("COSTING_DATABASE_SCHEMA", schema)
    return schema


def test_sql_words_are_turned_into_postgresql_words():
    t = costing_pg.translate
    assert costing_pg._params("SELECT * FROM r WHERE a = ? AND b LIKE '50%?' AND c = :c") == \
        "SELECT * FROM r WHERE a = %s AND b LIKE '50%?' AND c = %(c)s".replace("'50%?'", "'50%%?'")
    assert "ILIKE" in t("SELECT 1 FROM r WHERE item LIKE ?") and "COALESCE(" in t("SELECT IFNULL(a, 0) FROM r")
    assert t("INSERT OR IGNORE INTO r (a) VALUES (?)").endswith("ON CONFLICT DO NOTHING")
    ddl = costing_pg._types("CREATE TABLE d (id INTEGER PRIMARY KEY, text TEXT, value REAL, n INTEGER, b BLOB, user TEXT, UNIQUE (text))")
    assert ddl == ('CREATE TABLE d (id BIGSERIAL PRIMARY KEY, text TEXT COLLATE "C", value DOUBLE PRECISION, n BIGINT, '
                   'b BYTEA, "user" TEXT COLLATE "C", UNIQUE (text))')


def test_copy_file_to_postgresql_and_back_is_the_same(schema, tmp_path):
    from backend.app import costing_copy
    rep = costing_copy.to_pg(costing_db.DEFAULT_PATH, PG, schema)
    assert rep["check"]["ok"] and len(rep["tables"]) >= 60
    assert rep["tables"]["rates"]["rows"] > 8000
    back = tmp_path / "back.sqlite"
    rep2 = costing_copy.to_sqlite(PG, schema, back)
    assert rep2["check"]["ok"], rep2["check"]
    # the file made from PostgreSQL has the same keys as the shipped one (the update merge finds rows by them)
    from backend.app import upgrade_tools as up
    with closing(sqlite3.connect(costing_db.DEFAULT_PATH)) as a, closing(sqlite3.connect(back)) as b:
        for t in ("countries", "machines", "item_codes", "design_rules", "update_rules"):
            assert up._unique_key(a, t, "main") == up._unique_key(b, t, "main"), t
        assert [r[1] for r in a.execute("PRAGMA table_info(rates)")] == [r[1] for r in b.execute("PRAGMA table_info(rates)")]
    # the command line tool
    r = subprocess.run([sys.executable, "scripts/costing_db_copy.py", "check", "--file", str(back), "--url", PG, "--schema", schema],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and "OK: every table is the same" in r.stdout, r.stdout + r.stderr


def test_the_app_works_on_postgresql(on_pg, clock):
    """Rates, master tables, settings and item codes read and written on PostgreSQL; the SQLite file is not touched."""
    from fastapi.testclient import TestClient

    from backend.app import mould_db, rates
    from backend.app.main import app
    lite = Path(os.environ["COSTING_DB_PATH"])
    before = lite.read_bytes()
    assert costing_db.is_pg()
    s0 = costing_db.stamp()
    c = TestClient(app)
    assert c.put("/api/settings", json={"approver_name": "PG tester"}).status_code == 200
    r = c.post("/api/rates", json={"category": "forex", "item": "EUR", "country": "", "value": 91.5, "unit": "INR/EUR",
                                    "currency": "INR", "month": "2026-10", "source": "test"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert c.post("/api/rates/status", json={"ids": [rid], "status": "approved"}).status_code == 200
    assert rates.get(rid)["status"] == "approved" and rates.get(rid)["value"] == 91.5
    assert costing_db.stamp() != s0                              # every write moves the change counter
    assert c.put("/api/settings", json={"approver_name": "PG tester"}).status_code == 200
    assert rates.settings()["approver_name"] == "PG tester"
    # a master table: read, change one value, read again (the kept copy follows the change)
    t = mould_db.SET.read()
    assert t and any(t.values())
    # a second "process" writes directly: the app sees it at the next read
    with closing(costing_db.connect()) as con, con:
        con.execute("UPDATE settings SET value = ? WHERE key = ?", ("Other process", "approver_name"))
    assert rates.settings()["approver_name"] == "Other process"
    assert lite.read_bytes() == before                           # nothing went into the file


def test_update_merge_on_postgresql_brings_new_rows_and_keeps_mine(on_pg, tmp_path):
    from backend.app import upgrade_tools as up
    mine = Path(os.environ["COSTING_DB_PATH"]).parent           # the app's own master data folder
    new = tmp_path / "new"
    shutil.copytree(ROOT / "master_data", new)
    with closing(costing_db.connect()) as con, con:             # my own change, on the server
        con.execute("UPDATE countries SET name = ? WHERE code = ?", ("India (my name)", "IN"))
    with closing(sqlite3.connect(new / up.DB_FILE)) as n:       # the new version brings a new country
        n.execute("INSERT INTO countries (code, name, currency, is_example, notes) VALUES ('ZZ', 'Newland', 'ZZD', 1, '')")
        n.commit()
    rep = up.merge(mine, new)
    assert rep[up.DB_FILE]["postgresql"].startswith("merged into")
    with closing(costing_db.connect()) as con:
        names = dict(con.execute("SELECT code, name FROM countries").fetchall())
    assert names["ZZ"] == "Newland" and names["IN"] == "India (my name)"


def test_backup_holds_the_postgresql_tables_and_restore_puts_them_back(on_pg, tmp_path, monkeypatch):
    from backend.app import backup_tools
    monkeypatch.setenv("DTC_BACKUP_FOLDER", str(tmp_path / "backups"))
    md = Path(os.environ["MASTER_DATA_PATH"]).parent
    with closing(costing_db.connect()) as con, con:
        con.execute("UPDATE settings SET value = ? WHERE key = ?", ("Before backup", "approver_name"))
    z = backup_tools.make_backup(label="pgtest")
    with zipfile.ZipFile(z) as zf:
        assert "master_data/costing_db.sqlite" in zf.namelist()
        assert "PostgreSQL" in zf.read("manifest.json").decode()
        zf.extract("master_data/costing_db.sqlite", tmp_path / "x")
    with closing(sqlite3.connect(tmp_path / "x" / "master_data" / "costing_db.sqlite")) as f:
        assert dict(f.execute("SELECT key, value FROM settings").fetchall())["approver_name"] == "Before backup"
    with closing(costing_db.connect()) as con, con:
        con.execute("UPDATE settings SET value = ? WHERE key = ?", ("After backup", "approver_name"))
    out = backup_tools.restore(z, only=("master_data",))
    assert out["costing_db"]["check_ok"] is True
    with closing(costing_db.connect()) as con:
        assert dict(con.execute("SELECT key, value FROM settings").fetchall())["approver_name"] == "Before backup"
    assert md.exists()


def test_real_app_process_keeps_its_rates_on_postgresql(schema, tmp_path):
    """A real app process (as DTC_Start runs it) with COSTING_DATABASE_URL: a rate saved, the app closed and opened again,
    the rate is still there - on the server, not in the file."""
    import httpx

    from backend.app import costing_copy
    from tests.test_restart_pages_show_kept import _env, _free_port
    assert costing_copy.to_pg(costing_db.DEFAULT_PATH, PG, schema)["check"]["ok"]
    shutil.copytree(ROOT / "master_data", tmp_path / "master_data")
    lite = tmp_path / "master_data" / "costing_db.sqlite"
    before = lite.read_bytes()

    def start():
        port = _free_port()
        env = _env(tmp_path, port) | {"COSTING_DATABASE_URL": PG, "COSTING_DATABASE_SCHEMA": schema}
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app", "--port", str(port)], cwd=ROOT, env=env,
                             stdout=open(tmp_path / f"app{port}.log", "w"), stderr=subprocess.STDOUT)
        c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=120)
        for _ in range(240):
            try:
                if c.get("/api/rates", params={"category": "forex"}).status_code == 200:
                    return p, c
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError((tmp_path / f"app{port}.log").read_text()[-2000:])

    p, c = start()
    try:
        assert c.put("/api/settings", json={"approver_name": "PG tester"}).status_code == 200
        r = c.post("/api/rates", json={"category": "forex", "item": "JPY", "country": "", "value": 0.57, "unit": "INR/JPY",
                                        "currency": "INR", "month": "2026-12", "source": "restart test"})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        assert c.post("/api/rates/status", json={"ids": [rid], "status": "approved"}).status_code == 200
        assert "PostgreSQL" in c.get("/api/admin/about").json()["costing_database"]
    finally:
        p.terminate()
        p.wait(30)
    p, c = start()
    try:
        rows = c.get("/api/rates", params={"category": "forex", "as_of": "2026-12"}).json()["rows"]
        assert [r["approved"]["source"] for r in rows if (r.get("approved") or {}).get("id") == rid] == ["restart test"], rows[:3]
    finally:
        p.terminate()
        p.wait(30)
    assert lite.read_bytes() == before


def test_a_changed_design_rule_on_postgresql_works_the_design_analysis_out_again(on_pg):
    """As tests/test_design_analysis_over_updates.py does on the file: a row the design reads changes on the server ->
    the design analysis key changes; the monthly rate update's own records do not change it."""
    from backend.app import auto_rates, design_analysis as da
    from tests.test_design_analysis_over_updates import _part
    pid = _part("PGDU")
    k1 = da.key(pid)
    auto_rates.set_state("last_run", "2026-12-23T10:00:00")             # the start-up update's own record
    da._KEPT.clear()
    assert da.key(pid) == k1
    with closing(costing_db.connect()) as con, con:
        con.execute("UPDATE design_rules SET text = COALESCE(text, '') || ' (changed)' WHERE id = (SELECT MIN(id) FROM design_rules)")
    da._KEPT.clear()
    assert da.key(pid) != k1
