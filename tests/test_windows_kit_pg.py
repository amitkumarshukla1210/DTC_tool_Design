"""The Windows kit when the rates and master data are on PostgreSQL (address in DTC_Data/keys/costing_database_url).

Root cause (found 25 Dec 2026): dtc_manager.py copied only files, so DTC_Backup.bat saved the old, unused costing_db.sqlite
instead of the live rates, and restore / rollback put back only that file. The tests with a server need DTC_TEST_PG_URL (or
DTC_TEST_COSTING_PG) = postgresql://user:password@host:port/db and are skipped without it.
"""
import json
import os
import shutil
import sqlite3
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from tests.test_windows_kit import REPO, kit, release_zip  # noqa: F401 - kit is a fixture

PG = os.environ.get("DTC_TEST_PG_URL") or os.environ.get("DTC_TEST_COSTING_PG") or ""
needs_pg = pytest.mark.skipif(not PG, reason="needs a PostgreSQL server: set DTC_TEST_PG_URL")
OLD_RATES, LIVE = "old file", "live on PostgreSQL"


def lay_out(kit, url):  # noqa: F811
    """The laptop: installed app, data folder with the OLD rates file, the PostgreSQL address in the keys folder."""
    app = kit.app_dir()
    for d in ("backend", "scripts"):
        shutil.copytree(REPO / d, app / d, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "master_data", kit.DATA / "master_data")
    (kit.DATA / "data").mkdir()
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"my projects")
    (kit.DATA / "keys").mkdir()
    (kit.DATA / "keys" / "costing_database_url").write_text(url + "\n", encoding="utf-8")
    with closing(sqlite3.connect(kit.DATA / "master_data" / "costing_db.sqlite")) as c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('probe', ?)", (OLD_RATES,))
        c.commit()


@pytest.fixture
def pg(kit, monkeypatch):  # noqa: F811
    """-> value(new=None): reads (or sets) the probe value in the live tables on the server."""
    import psycopg
    from backend.app import costing_copy
    schema = "k_" + uuid.uuid4().hex[:10]
    lay_out(kit, PG)
    monkeypatch.setenv("COSTING_DATABASE_SCHEMA", schema)
    costing_copy.to_pg(kit.DATA / "master_data" / "costing_db.sqlite", PG, schema)

    def value(new=None):
        with psycopg.connect(PG) as c:
            if new:
                c.execute(f"UPDATE \"{schema}\".settings SET value = %s WHERE key = 'probe'", (new,))
            return c.execute(f"SELECT value FROM \"{schema}\".settings WHERE key = 'probe'").fetchone()[0]
    value(LIVE)
    value.schema = schema
    yield value
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def in_zip(z, tmp_path):
    with zipfile.ZipFile(z) as f:
        assert f.namelist().count("master_data/costing_db.sqlite") == 1
        f.extract("master_data/costing_db.sqlite", tmp_path / "x")
    with closing(sqlite3.connect(tmp_path / "x" / "master_data" / "costing_db.sqlite")) as c:
        return c.execute("SELECT value FROM settings WHERE key = 'probe'").fetchone()[0]


def old_backup(kit):  # noqa: F811
    """A ZIP as DTC_Backup.bat made it before the fix: only files, no mark in the manifest."""
    kit.BACKUPS.mkdir(exist_ok=True)
    return kit._zip_parts(kit.BACKUPS / "dtc-backup-20261224-100000.zip", kit.locations(), None)


@needs_pg
def test_backup_holds_the_live_rates(kit, pg, tmp_path, capsys):  # noqa: F811
    kit.cmd_backup([])
    z = kit.backup_list()[0]
    assert in_zip(z, tmp_path) == LIVE and kit.from_postgresql(z)
    with zipfile.ZipFile(z) as f:
        assert {"master_data/master_data.xlsx", "data/projects.sqlite"} <= set(f.namelist())
        assert not any("costing_database_url" in n for n in f.namelist())              # the password is never in a backup
        assert PG not in f.read("manifest.json").decode()
    assert PG not in capsys.readouterr().out
    assert [f.name for f in kit.BACKUPS.iterdir()] == [z.name]                         # no temporary file left


@needs_pg
def test_restore_puts_the_rates_back_on_postgresql(kit, pg, tmp_path):  # noqa: F811
    z = kit.backup()
    pg("damaged")
    kit.restore(z, ("data",))                                  # projects only: the rates are not touched
    assert pg() == "damaged"
    safety = kit.restore(z)
    assert pg() == LIVE and in_zip(safety, tmp_path) == "damaged"                      # what was there before is kept


@needs_pg
def test_an_old_file_backup_never_silently_replaces_the_live_rates(kit, pg, monkeypatch, capsys):  # noqa: F811
    z = old_backup(kit)
    kit.restore(z)
    assert pg() == LIVE and "stay as they are" in capsys.readouterr().out
    asked = []
    monkeypatch.setattr(kit, "yes", lambda q, default=True: (asked.append((q, default)), "Replace your live" not in q)[1])
    kit.cmd_restore([str(z)])
    assert pg() == LIVE and any("Replace your live" in q and d is False for q, d in asked)
    monkeypatch.setattr(kit, "yes", lambda q, default=True: True)                      # the owner says yes
    kit.cmd_restore([str(z)])
    assert pg() == OLD_RATES


@needs_pg
def test_restore_onto_an_empty_server(kit, pg):  # noqa: F811
    """A new laptop: PostgreSQL is installed, but holds no tables yet."""
    import psycopg
    z = kit.backup()
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f'DROP SCHEMA "{pg.schema}" CASCADE')
    with pytest.raises(kit.KitError, match="no rates and master data on PostgreSQL yet"):
        kit.backup()
    kit.restore(z)
    assert pg() == LIVE


@needs_pg
def test_update_then_rollback_brings_the_live_rates_back(kit, pg, tmp_path):  # noqa: F811
    import psycopg

    def v2(src):
        with closing(sqlite3.connect(src / "master_data" / "costing_db.sqlite")) as c:
            c.execute("INSERT INTO countries (code, name, currency) VALUES ('ZZ', 'Newland', 'ZZD')")
            c.commit()

    def has_new():
        with psycopg.connect(PG) as c:
            return c.execute(f"SELECT count(*) FROM \"{pg.schema}\".countries WHERE code = 'ZZ'").fetchone()[0] == 1
    shutil.rmtree(kit.app_dir() / "scripts")                   # the installed version is too old to have the copy tool
    kit.cmd_update([str(release_zip(tmp_path, "v2", v2))])
    assert has_new() and pg() == LIVE
    before = Path(json.loads(kit.VERSION.read_text())["backup_before_update"])
    assert before.name.startswith("dtc-before-update-master-data") and in_zip(before, tmp_path) == LIVE
    pg("changed after the update")
    kit.cmd_rollback([])
    assert pg() == LIVE and not has_new()


def test_server_not_answering_stops_with_a_clear_message_and_changes_nothing(kit, capsys):  # noqa: F811
    lay_out(kit, "postgresql://dtc:TopSecret1@127.0.0.1:1/dtc")
    z = old_backup(kit)
    assert kit.main(["backup"]) == 1
    out = capsys.readouterr().out
    assert "STOPPED" in out and "PostgreSQL service is running" in out and "TopSecret1" not in out
    with pytest.raises(kit.KitError):
        kit.restore(z)
    prev = kit.OLD / "v1"
    (prev / "backend" / "app").mkdir(parents=True)
    (prev / "backend" / "app" / "main.py").write_text("v1")
    kit.write_version({"previous_app": str(prev), "backup_before_update": str(z)})
    with pytest.raises(kit.KitError):
        kit.cmd_rollback([])
    assert kit.is_app(prev) and (kit.app_dir() / "scripts").exists()                   # the app was not swapped
    assert (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"my projects"
    assert [f.name for f in kit.BACKUPS.iterdir()] == [z.name]                         # no half backup left


def test_without_postgresql_the_kit_works_on_the_file_as_before(kit, tmp_path, monkeypatch):  # noqa: F811
    lay_out(kit, "")
    monkeypatch.setattr(kit, "pg_copy", lambda *a, **k: pytest.fail("no PostgreSQL here"))
    z = kit.backup()
    assert in_zip(z, tmp_path) == OLD_RATES and not kit.from_postgresql(z)
    (kit.DATA / "master_data" / "costing_db.sqlite").write_bytes(b"damaged")
    kit.restore(z)
    with closing(sqlite3.connect(kit.DATA / "master_data" / "costing_db.sqlite")) as c:
        assert c.execute("SELECT value FROM settings WHERE key = 'probe'").fetchone()[0] == OLD_RATES
