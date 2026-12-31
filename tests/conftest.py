import os
import shutil
import uuid

import pytest

from backend.app import costing_db, master_data


@pytest.fixture(autouse=True)
def master_data_copy(tmp_path, monkeypatch, request):
    """Every test works on its own copies, so the real master data never changes."""
    copy = tmp_path / "master_data.xlsx"
    shutil.copy(master_data.DEFAULT_PATH, copy)
    monkeypatch.setenv("MASTER_DATA_PATH", str(copy))
    db = tmp_path / "costing_db.sqlite"
    shutil.copy(costing_db.DEFAULT_PATH, db)
    monkeypatch.setenv("COSTING_DB_PATH", str(db))
    # R6-4b: DTC_TEST_COSTING_PG=postgresql://... runs every test with the costing tables on PostgreSQL (its own schema,
    # copied from the shipped file); without it the tests use the file, as the app does by default
    pg = os.environ.get("DTC_TEST_COSTING_PG", "")
    monkeypatch.delenv("COSTING_DATABASE_URL", raising=False)
    if pg:
        from backend.app import costing_copy
        schema = "t_" + uuid.uuid4().hex[:12]
        costing_copy.to_pg(db, pg, schema, verify=False)
        monkeypatch.setenv("COSTING_DATABASE_URL", pg)
        monkeypatch.setenv("COSTING_DATABASE_SCHEMA", schema)
        request.addfinalizer(lambda: _drop_schema(pg, schema))
    # project data and CAD files of each test go to its own temporary folder
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'projects.sqlite'}")
    # DTC_TEST_PROJECTS_PG=postgresql://... runs every test with the projects on PostgreSQL (its own schema)
    ppg = os.environ.get("DTC_TEST_PROJECTS_PG", "")
    if ppg:
        import psycopg
        name = "p_" + uuid.uuid4().hex[:12]
        with psycopg.connect(ppg, autocommit=True) as c:
            c.execute(f'CREATE SCHEMA "{name}"')
        projects_url = ppg.replace("postgresql://", "postgresql+psycopg://") + f"?options=-csearch_path%3D{name}"
        monkeypatch.setenv("DATABASE_URL", projects_url)
        request.addfinalizer(lambda: _drop_projects(ppg, projects_url, name))
    monkeypatch.setenv("DTC_STORAGE_FOLDER", str(tmp_path / "storage"))
    monkeypatch.setenv("DTC_BACKUP_FOLDER", str(tmp_path / "backups"))
    monkeypatch.setenv("DTC_PASSWORD_KEY_FILE", str(tmp_path / "password_view.key"))
    # logins are on by default; the tests run without them unless a test turns them on (test_server_mode)
    monkeypatch.setenv("DTC_MODE", "local")
    # output packs are made in the test process (stage 77m makes them in their own process in the app; the tests that
    # check that turn it on themselves)
    monkeypatch.setenv("DTC_PACK_PROCESS", "0")
    # the parts of a strength check are checked one after the other (stage 77o checks them side by side in the app; the
    # test that checks that turns it on itself), so a test sees them in page order
    monkeypatch.setenv("DTC_FEA_PARALLEL", "1")
    # the costs of an imported part are worked out at once in the tests (tests/test_fast_import.py turns "behind" on itself)
    monkeypatch.setenv("DTC_COSTS_LATER", "0")
    # stage 78b: out-of-date steps are not run again by themselves in the tests (the test of that turns it on)
    monkeypatch.setenv("DTC_AUTO_RERUN", "0")
    # Root cause of a test that failed only after two others (test_step_revisions): every test has a new empty project
    # database, so part ids start again at 1, but the background re-run kept its memory per part id - the new part 1 was
    # "run 10 minutes ago" (COOLDOWN_S) and was not run again. Each test starts with that memory empty.
    from backend.app import fix_until_pass, sim_jobs, step_runner
    sim_jobs._JOBS.clear()          # the same for the background jobs (a job stopped by the user is not started again by itself)
    step_runner._RUNS.clear()
    step_runner._SEEN.clear()
    fix_until_pass._LAST.clear()
    return copy


class Clock:
    """The date the software sees as 'today'. Frozen in the tests so they pass in any real month."""

    def __init__(self, iso: str):
        self.iso = iso

    def set(self, iso: str) -> None:
        self.iso = iso


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Freeze 'today' at 2026-10-31 (the month the example rates start). A test moves the clock with clock.set('2026-11-05')."""
    import datetime

    from backend.app import rates

    state = Clock("2026-10-31")

    class FrozenDate(datetime.date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(state.iso)

    monkeypatch.setattr(rates, "date", FrozenDate)
    return state


def _drop_schema(url: str, schema: str) -> None:
    import psycopg

    from backend.app import costing_pg
    costing_pg.reset_pool()
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def _drop_projects(url: str, projects_url: str, schema: str) -> None:
    import psycopg

    from backend.app import projects_db
    projects_db._engine(projects_url).dispose()
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("SET lock_timeout = '20s'")
        c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
