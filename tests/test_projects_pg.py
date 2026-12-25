"""The projects database on PostgreSQL: the same results as on the file, the checked copy both ways, the Windows kit's move.

Needs DTC_TEST_PG_URL (or DTC_TEST_PROJECTS_PG) = postgresql://user:password@host:port/db; skipped without it.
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
from fastapi.testclient import TestClient
from sqlalchemy import func, null, select

from backend.app import backup_tools, projects_copy
from backend.app import projects_db as db
from backend.app.main import app
from tests.test_windows_kit import REPO, kit, release_zip  # noqa: F401 - kit is a fixture

PG = os.environ.get("DTC_TEST_PG_URL") or os.environ.get("DTC_TEST_PROJECTS_PG") or ""
pytestmark = pytest.mark.skipif(not PG, reason="needs a PostgreSQL server: set DTC_TEST_PG_URL")


def pg_url(schema):
    return PG.replace("postgresql://", "postgresql+psycopg://") + f"?options=-csearch_path%3D{schema}"


@pytest.fixture
def schema():
    import psycopg
    name = "m_" + uuid.uuid4().hex[:10]
    yield name
    db._engine.cache_clear()
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')


@pytest.fixture
def filled(tmp_path, monkeypatch):
    """A projects file made by the app itself: a project with a real part, its costs, a user."""
    f = tmp_path / "mine" / "projects.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{f.as_posix()}")
    c = TestClient(app)
    p = c.post("/api/projects", json={"code": "MV1", "name": "Kühlschrank ₹ Ø12"}).json()
    from backend.app import auth
    auth.create_user("amit.t", "a long password 1", "admin", "Amit")
    from tests.test_rm_cost import add_part
    pid = add_part(p)
    assert c.post(f"/api/parts/{pid}/rm-cost", json={}).status_code == 200
    return f, p["id"], pid


def sha(f):
    return Path(f).read_bytes()


def test_the_same_app_answers_before_and_after_the_move_and_back(filled, schema, monkeypatch, tmp_path):
    from backend.app import saved_files
    f, prj, pid = filled
    c = TestClient(app)
    pages = ["/api/projects", f"/api/projects/{prj}", "/api/parts", "/api/parts?sort=rm_cost", f"/api/parts/{pid}",
             f"/api/parts/{pid}/rm-cost", f"/api/parts/{pid}/timeline", f"/api/parts/{pid}/tool-bom", "/api/dashboard"]
    pages = [u for u in pages if c.get(u).status_code == 200]
    assert len(pages) >= 7
    before = [c.get(u).json() for u in pages]
    state = saved_files.part_state(pid)
    raw = sha(f)
    rep = projects_copy.to_pg(f, pg_url(schema))
    assert rep["tables"]["parts"] >= 1 and rep["fix"] == [] and sha(f) == raw                   # the file is untouched
    monkeypatch.setenv("DATABASE_URL", pg_url(schema))
    assert db.engine().dialect.name == "postgresql"
    assert [c.get(u).json() for u in pages] == before
    assert saved_files.part_state(pid) == state                      # saved results stay "up to date" after the move
    new = c.post("/api/projects", json={"code": "MV2", "name": "Made on PostgreSQL"}).json()
    assert new["id"] == prj + 1                                       # numbering goes on
    back = tmp_path / "back.sqlite"
    projects_copy.to_file(pg_url(schema), back)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{back.as_posix()}")
    assert {p["code"] for p in c.get("/api/projects").json()} == {"MV1", "MV2"}
    assert c.get(f"/api/parts/{pid}").json() == before[4]


def test_a_filled_server_is_replaced_only_when_told(filled, schema):
    f, *_ = filled
    projects_copy.to_pg(f, pg_url(schema))
    with pytest.raises(projects_copy.CopyError, match="already"):
        projects_copy.to_pg(f, pg_url(schema))
    assert projects_copy.to_pg(f, pg_url(schema), replace=True)["tables"]["projects"] == 1


def test_bad_data_is_found_before_the_move(filled, schema):
    """What the file accepts and PostgreSQL refuses: small things are put right in the copy, the rest stops with a list."""
    f, prj, pid = filled
    with closing(sqlite3.connect(f)) as c:
        c.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES ('x', 999, '2027-01-01 00:00:00.000000')")
        c.execute("INSERT INTO history (entity, entity_id, action, detail) VALUES ('part', 1, 'a', '{\"v\": NaN, \"note\": \"NaN\"}')")
        c.execute("UPDATE projects SET customer = 'a' || char(0) || 'b', description = ?", ("L" * 5000,))
        c.execute("UPDATE parts SET part_code = ?", ("C" * 300,))                     # longer than the layout says
        c.commit()
    raw = sha(f)
    r = projects_copy.look(f)
    assert r["stop"] == [] and len(r["fix"]) == 3 and r["projects"] == 1
    projects_copy.to_pg(f, pg_url(schema))
    assert sha(f) == raw
    with db._engine(pg_url(schema)).connect() as c:
        assert c.execute(select(db.parts.c.part_code)).scalar() == "C" * 300
        assert c.execute(select(db.projects.c.customer)).scalar() == "ab"
        assert c.execute(select(db.history.c.detail).order_by(db.history.c.id.desc())).scalar() == {"v": None, "note": "NaN"}
    with closing(sqlite3.connect(f)) as c:
        c.execute("UPDATE parts SET annual_volume = 2.5")
        c.execute("INSERT INTO variants (project_id, code, name) VALUES (555, 'LOST', 'x')")
        c.commit()
    stop = projects_copy.look(f)["stop"]
    assert any("annual_volume is not a whole number" in x for x in stop) and any("'projects' that no longer exists" in x for x in stop)
    with pytest.raises(projects_copy.CopyError, match="put right first"):
        projects_copy.to_pg(f, pg_url(schema), replace=True)
    with db._engine(pg_url(schema)).connect() as c:                                    # what was there is still there
        assert c.execute(select(func.count()).select_from(db.parts)).scalar() == 1


def test_a_copy_that_breaks_half_way_changes_nothing(filled, schema, monkeypatch):
    f, *_ = filled
    projects_copy.to_pg(f, pg_url(schema))
    good, n = projects_copy._digest, []
    monkeypatch.setattr(projects_copy, "_digest", lambda c, t: (n.append(t.name), good(c, t))[1] if len(n) < 9 else (0, "x"))
    with pytest.raises(projects_copy.CopyError, match="not the same"):
        projects_copy.to_pg(f, pg_url(schema), replace=True)
    monkeypatch.setattr(projects_copy, "_digest", good)
    with db._engine(pg_url(schema)).connect() as c:
        assert c.execute(select(db.projects.c.code)).scalar() == "MV1"


def test_an_empty_json_value_stays_what_it_was(filled, schema, tmp_path):
    f, *_ = filled
    with closing(sqlite3.connect(f)) as c:
        c.execute("DELETE FROM history")
        c.execute("INSERT INTO history (id, entity, entity_id, action, detail) VALUES (1, 'x', 1, 'a', NULL), (2, 'x', 1, 'a', 'null')")
        c.commit()
    projects_copy.to_pg(f, pg_url(schema))
    q = select(db.history.c.id).where(db.history.c.detail.is_(null()))
    with db._engine(pg_url(schema)).connect() as c:
        assert [r[0] for r in c.execute(q)] == [1]
    projects_copy.to_file(pg_url(schema), tmp_path / "b.sqlite")
    with closing(sqlite3.connect(tmp_path / "b.sqlite")) as c:
        assert c.execute("SELECT id, detail FROM history ORDER BY id").fetchall() == [(1, None), (2, "null")]


def test_times_order_and_empty_values_are_as_on_the_file(schema, tmp_path):
    """A server set to Indian time and another sort language must give what the file gives."""
    import psycopg
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f'CREATE SCHEMA "{schema}"')
    lite, pg = db.make_engine(f"sqlite:///{(tmp_path / 'o.sqlite').as_posix()}"), db.make_engine(
        PG.replace("postgresql://", "postgresql+psycopg://") + f"?options=-csearch_path%3D{schema}%20-ctimezone%3DAsia/Kolkata")
    got = []
    for e in (lite, pg):
        with e.begin() as c:
            for i, (code, budget) in enumerate([("b", 5.0), ("B", None), ("a", 9.0), ("É", 5.0), ("_", None), ("10", 1.0), ("9", float(2))]):
                c.execute(db.projects.insert().values(code=code, name=f"n{i}", capex_budget_inr=budget))
            c.execute(db.projects.update().where(db.projects.c.code == "b").values(name="changed"))   # moves the row on PostgreSQL
            wrote = db.now()
            c.execute(db.app_settings.insert().values(key="t", value="x", updated_at=wrote))
        p = db.projects.c
        with e.connect() as c:
            got.append([[tuple(r) for r in c.execute(q)] for q in (
                select(p.id, p.name), select(p.code).order_by(p.code), select(p.code).order_by(p.capex_budget_inr.desc()),
                select(p.code).order_by(p.capex_budget_inr))])
            assert c.execute(select(db.app_settings.c.updated_at)).scalar() == wrote.replace(tzinfo=None)       # UTC, not 5:30 off
            assert c.execute(select(func.count()).select_from(db.projects)).scalar() == 7
        e.dispose()
    assert got[0] == got[1]


def test_admin_backup_and_restore_hold_the_projects(filled, schema, monkeypatch, tmp_path):
    f, prj, pid = filled
    projects_copy.to_pg(f, pg_url(schema))
    monkeypatch.setenv("DATABASE_URL", pg_url(schema))
    monkeypatch.setenv("DTC_DATA_FOLDER", str(tmp_path / "DTC_Data"))
    old = tmp_path / "DTC_Data" / "data" / "projects.sqlite"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"the unused file of before the move")
    c = TestClient(app)
    c.post("/api/projects", json={"code": "LIVE", "name": "x"})
    z = backup_tools.make_backup()
    with zipfile.ZipFile(z) as a:
        assert a.namelist().count("data/projects.sqlite") == 1 and "projects_db" in json.loads(a.read("manifest.json"))
        assert "://" not in json.loads(a.read("manifest.json"))["projects_db"]
        a.extract("data/projects.sqlite", tmp_path / "x")
    with closing(sqlite3.connect(tmp_path / "x" / "data" / "projects.sqlite")) as con:
        assert {r[0] for r in con.execute("SELECT code FROM projects")} == {"MV1", "LIVE"}
    assert c.request("DELETE", f"/api/projects/{prj}", params={"confirm": "MV1"}, json={"confirm": "MV1"}).status_code == 200
    db._engine(pg_url(schema)).dispose()
    backup_tools.restore(z, only=("data",))
    assert {p["code"] for p in c.get("/api/projects").json()} == {"MV1", "LIVE"}
    assert old.read_bytes().startswith(b"the unused") and not [x for x in z.parent.iterdir() if x.name.startswith(".")]


def test_admin_restore_onto_an_empty_server(filled, schema, monkeypatch, tmp_path):
    """Found by the full run: the safety backup before a restore stopped when PostgreSQL held no projects yet."""
    z = backup_tools.make_backup()                                      # made on the file
    monkeypatch.setenv("DATABASE_URL", pg_url(schema))
    monkeypatch.setenv("DTC_DATA_FOLDER", str(tmp_path / "DTC_Data"))
    backup_tools.restore(z, only=("data",))
    assert [p["code"] for p in TestClient(app).get("/api/projects").json()] == ["MV1"]


# ---------- the Windows kit ----------

@pytest.fixture
def laptop(kit, filled, schema, monkeypatch):  # noqa: F811
    """The kit's folder with the real projects file, and the rates on PostgreSQL."""
    from backend.app import costing_copy
    f, prj, pid = filled
    app_ = kit.app_dir()
    for d in ("backend", "scripts"):
        shutil.copytree(REPO / d, app_ / d, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "master_data", kit.DATA / "master_data")
    (kit.DATA / "data").mkdir()
    shutil.copy2(f, kit.DATA / "data" / "projects.sqlite")
    (kit.DATA / "keys").mkdir()
    (kit.DATA / "keys" / "costing_database_url").write_text(PG, encoding="utf-8")
    monkeypatch.setenv("COSTING_DATABASE_SCHEMA", schema + "_c")
    monkeypatch.setenv("DTC_PROJECTS_SCHEMA", schema)
    costing_copy.to_pg(kit.DATA / "master_data" / "costing_db.sqlite", PG, schema + "_c", verify=False)
    yield kit
    import psycopg
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{schema}_c" CASCADE')


def codes(schema, add=None):
    import psycopg
    with psycopg.connect(PG) as c:
        if add:
            c.execute(f'INSERT INTO "{schema}".projects (code, name) VALUES (%s, %s)', (add, add))
        return {r[0] for r in c.execute(f'SELECT code FROM "{schema}".projects')}


def test_kit_move_backup_restore_update_rollback_and_back(laptop, schema, tmp_path, capsys):
    k = laptop
    file = k.DATA / "data" / "projects.sqlite"
    raw = file.read_bytes()
    k.SETTINGS.write_text("[dtc]\nkeep_backups = 20\n")                      # this test goes back to its oldest backup
    old_zip = k.backup()                                                    # a backup of before the move
    assert k.main(["move-projects"]) == 0
    out = capsys.readouterr().out
    assert "every row compared: the same" in out and "DONE" in out and PG not in out
    assert file.read_bytes() == raw and k.projects_switch().exists() and codes(schema) == {"MV1"}
    assert any(f.name.startswith("dtc-before-projects-move") for f in k.backup_list())
    codes(schema, "AFTER")
    z = k.backup()
    assert k.from_postgresql(z, "data")
    codes(schema, "LATER")
    k.restore(z, ("data",))
    assert codes(schema) == {"MV1", "AFTER"} and file.read_bytes() == raw
    k.restore(old_zip, ("data",))                                           # an old file never silently replaces live projects
    assert codes(schema) == {"MV1", "AFTER"} and "stay as they are" in capsys.readouterr().out
    # update and rollback leave the projects alone
    k.cmd_update([str(release_zip(tmp_path, "v2"))])
    k.cmd_rollback([])
    assert codes(schema) == {"MV1", "AFTER"} and k.app_env()["DATABASE_URL"].startswith("postgresql+psycopg://")
    # and back into the file
    assert k.main(["move-projects"]) == 0
    assert not k.projects_switch().exists() and k.app_env()["DATABASE_URL"].startswith("sqlite:///")
    with closing(sqlite3.connect(file)) as c:
        assert {r[0] for r in c.execute("SELECT code FROM projects")} == {"MV1", "AFTER"}
    assert [f.read_bytes() for f in file.parent.glob("projects-before-*.sqlite")] == [raw]


def test_kit_lost_address_or_stopped_server_never_opens_the_old_file(laptop, schema, capsys, monkeypatch):
    k = laptop
    assert k.main(["move-projects"]) == 0
    key = k.DATA / "keys" / "costing_database_url"
    key.write_text("", encoding="utf-8")
    assert k.main(["start"]) == 1 and "address is missing" in capsys.readouterr().out
    key.write_text("postgresql://dtc:TopSecret1@127.0.0.1:1/dtc", encoding="utf-8")
    real = k.wait_for_pg
    monkeypatch.setattr(k, "wait_for_pg", lambda s=60: real(1))
    assert k.main(["start"]) == 1
    out = capsys.readouterr().out
    assert "PostgreSQL does not answer" in out and "TopSecret1" not in out


def test_kit_move_stops_on_bad_data_and_stays_on_the_file(laptop, schema, capsys):
    k = laptop
    with closing(sqlite3.connect(k.DATA / "data" / "projects.sqlite")) as c:
        c.execute("INSERT INTO variants (project_id, code, name) VALUES (555, 'LOST', 'x')")
        c.commit()
    assert k.main(["move-projects"]) == 1
    assert "PROBLEM" in capsys.readouterr().out and not k.projects_switch().exists()
    assert k.app_env()["DATABASE_URL"].startswith("sqlite:///")
