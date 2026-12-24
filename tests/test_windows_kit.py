"""The Windows kit (windows/dtc_manager.py) on a fake laptop: old install -> update from a ZIP -> backup / restore -> rollback."""
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def kit(tmp_path, monkeypatch):
    base = tmp_path / "DTC"
    base.mkdir()
    shutil.copy2(REPO / "windows" / "dtc_manager.py", base / "dtc_manager.py")
    spec = importlib.util.spec_from_file_location("dtc_manager_test", base / "dtc_manager.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    # no real venv / pip in the test: the venv "python" is this Python, and the smoke test is run for real
    monkeypatch.delenv("COSTING_DATABASE_URL", raising=False)   # the kit works on its own data folder's file (the PostgreSQL
    monkeypatch.delenv("COSTING_DATABASE_SCHEMA", raising=False)  # test run must not send its update merge to the test server)
    monkeypatch.setattr(m, "venv_python", lambda: Path(sys.executable))
    monkeypatch.setattr(m, "ensure_venv", lambda: None)
    monkeypatch.setattr(m, "pip_install", lambda app: None)
    monkeypatch.setattr(m, "yes", lambda q, default=True: "Start" not in q)
    monkeypatch.setattr(m, "running", lambda p=None: False)
    return m


def release_zip(tmp_path, name="Tool_part_cost_estimator-main", change=None):
    """A GitHub-style ZIP of this working copy (code + master_data, no data/storage)."""
    src = tmp_path / "rel" / name
    files = subprocess.run(["git", "-C", str(REPO), "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, check=True).stdout.split("\n")
    for f in filter(None, files):
        if (REPO / f).is_file() and not f.startswith(("tests/", "samples/")):
            (src / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / f, src / f)
    if change:
        change(src)
    z = tmp_path / f"{name}.zip"
    shutil.make_archive(str(z.with_suffix("")), "zip", src.parent, name)
    shutil.rmtree(tmp_path / "rel")
    return z


def old_install(base):
    """What the laptop has today: an app folder from a ZIP with data/, storage/ and edited master data inside."""
    app = base / "Tool_part_cost_estimator-main" / "Tool_part_cost_estimator-main"
    for f in ("backend/app/main.py", "requirements.txt"):
        (app / f).parent.mkdir(parents=True, exist_ok=True)
        (app / f).write_text("old")
    shutil.copytree(REPO / "master_data", app / "master_data")
    con = sqlite3.connect(app / "master_data" / "costing_db.sqlite")
    con.execute("UPDATE countries SET notes = 'my note' WHERE code = 'IN'")
    con.commit()
    con.close()
    (app / "data").mkdir()
    (app / "data" / "projects.sqlite").write_bytes(b"my projects")
    (app / "storage" / "files" / "ab").mkdir(parents=True)
    (app / "storage" / "files" / "ab" / "abc.step").write_bytes(b"STEP")
    return app


def test_first_update_moves_data_out_installs_and_merges(kit, tmp_path):
    base = kit.BASE
    old = old_install(base)
    z = release_zip(tmp_path)
    kit.cmd_update([str(z)])
    app = base / "Tool_part_cost_estimator"
    assert kit.is_app(app) and not (base / "Tool_part_cost_estimator-main").exists()             # old folder retired to DTC_Old
    assert any(p.name.startswith(old.name) for p in (base / "DTC_Old").iterdir())
    assert (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"my projects"
    assert (kit.DATA / "storage" / "files" / "ab" / "abc.step").read_bytes() == b"STEP"
    con = sqlite3.connect(kit.DATA / "master_data" / "costing_db.sqlite")
    assert con.execute("SELECT notes FROM countries WHERE code = 'IN'").fetchone()[0] == "my note"           # my edit survived
    con.close()
    names = [f.name for f in kit.backup_list()]
    assert any(n.startswith("dtc-before-migration") for n in names) and any(n.startswith("dtc-before-update") for n in names)
    assert (base / "DTC_Update.bat").exists() and (base / "dtc_settings.ini").exists()                      # kit copied itself up
    v = json.loads(kit.VERSION.read_text())
    assert v["zip"] == z.name and Path(v["previous_app"]).exists()
    env = kit.app_env()
    assert env["DATABASE_URL"].endswith("DTC_Data/data/projects.sqlite") and env["DTC_STORAGE_FOLDER"] == str(kit.DATA / "storage")
    assert env["DTC_KIT_MANAGER"] == str(base / "dtc_manager.py") and env["DTC_PORT"] == "8100"


def test_update_wait_runs_noninteractive_download_after_server_stops(kit, monkeypatch):
    calls = []
    monkeypatch.setattr(kit, "cmd_update", lambda args: calls.append(args))
    monkeypatch.setattr(kit, "running", lambda p=None: False)
    kit.cmd_update_wait([])
    assert calls == [["download", "--start", "--no-browser"]]


def test_next_update_backup_restore_and_rollback(kit, tmp_path):
    base = kit.BASE
    kit.cfg()                                                             # settings file with the defaults
    kit.SETTINGS.write_text(kit.SETTINGS.read_text().replace("auto_backup = no", "auto_backup = yes"))
    kit.cmd_update([str(release_zip(tmp_path, "v1"))])
    (kit.DATA / "data").mkdir(exist_ok=True)
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"v1 projects")

    def v2(src):
        con = sqlite3.connect(src / "master_data" / "costing_db.sqlite")
        con.execute("INSERT INTO countries (code, name, currency) VALUES ('ZZ', 'Newland', 'ZZD')")
        con.commit()
        con.close()
        (src / "VERSION2").write_text("2")
    kit.cmd_update([str(release_zip(tmp_path, "v2", v2))])
    app = base / "Tool_part_cost_estimator"
    assert (app / "VERSION2").exists() and (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"v1 projects"
    con = sqlite3.connect(kit.DATA / "master_data" / "costing_db.sqlite")
    assert con.execute("SELECT name FROM countries WHERE code = 'ZZ'").fetchone() == ("Newland",)               # new row merged in
    con.close()
    log = sorted((kit.DATA / "logs").glob("update-*.txt"))[-1].read_text()
    assert "countries: 1 new row(s) added" in log

    # backup -> damage -> restore
    b = kit.backup()
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"damaged")
    kit.restore(b, ("data", "storage"))
    assert (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"v1 projects"

    # rollback to v1 with the data of before the v2 update
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"after v2")
    kit.cmd_rollback([])
    assert not (app / "VERSION2").exists() and kit.is_app(app)
    assert (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"v1 projects"


def test_refuses_bad_zip_and_running_app(kit, tmp_path, monkeypatch):
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("readme.txt", "x")
    with pytest.raises(kit.KitError, match="not a ZIP of this app"):
        kit.cmd_update([str(bad)])
    monkeypatch.setattr(kit, "running", lambda p=None: True)
    with pytest.raises(kit.KitError, match="app is running"):
        kit.cmd_update([])


def test_update_ignores_leftover_legacy_staging_folder(kit, tmp_path):
    kit.STAGING.mkdir()
    (kit.STAGING / "locked.tmp").write_text("in use")

    kit.cmd_update([str(release_zip(tmp_path, "fresh"))])

    assert (kit.STAGING / "locked.tmp").read_text() == "in use"
    assert kit.is_app(kit.BASE / "Tool_part_cost_estimator")


def test_a_broken_new_version_changes_nothing(kit, tmp_path):
    kit.cmd_update([str(release_zip(tmp_path, "v1"))])
    before = (kit.DATA / "master_data" / "costing_db.sqlite").read_bytes()
    broken = release_zip(tmp_path, "broken", lambda src: (src / "backend" / "app" / "main.py").write_text("raise SystemExit('boom')\nimport nothing_here"))
    with pytest.raises(kit.KitError, match="does not start"):
        kit.cmd_update([str(broken)])
    assert not list(kit.BASE.glob("_dtc_new_*")) and kit.is_app(kit.BASE / "Tool_part_cost_estimator")
    assert (kit.DATA / "master_data" / "costing_db.sqlite").read_bytes() == before


def test_update_copies_every_new_bat_of_the_new_version(kit, tmp_path):
    """A .bat that the old dtc_manager.py does not list yet (e.g. DTC_Install_FEA.bat of stage 45) still comes with the update."""
    old_install(kit.BASE)
    z = release_zip(tmp_path, change=lambda src: (src / "windows" / "DTC_Brand_New.bat").write_text("@echo off\n"))
    kit.cmd_update([str(z)])
    assert (kit.BASE / "DTC_Brand_New.bat").exists() and (kit.BASE / "DTC_Install_FEA.bat").exists()


def test_fea_command_takes_the_solver_that_starts(kit, monkeypatch, capsys):
    """ccx_dynamic.exe without its .dll does not start: the static build is used and the broken one is named."""
    folder = kit.DATA / "tools" / "calculix" / "calculix_2.22_4win"
    folder.mkdir(parents=True)
    for name, body in (("ccx_dynamic.exe", "exit 1"), ("ccx_static.exe", "echo 'This is Version 2.22'")):
        (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)
    monkeypatch.setattr(kit, "app_dir", lambda: kit.BASE / "Tool_part_cost_estimator")
    monkeypatch.setattr(kit.subprocess, "run", _real_run_except_pip(kit.subprocess.run))
    kit.cmd_fea([])
    out = capsys.readouterr().out
    assert "CalculiX found:" in out and "ccx_static.exe" in out.split("CalculiX found:")[1].splitlines()[0]
    assert any(line.startswith("Not used") and line.rstrip().endswith("ccx_dynamic.exe") for line in out.splitlines())


def _real_run_except_pip(run):
    def fake(cmd, *a, **k):
        if "pip" in cmd:
            return subprocess.CompletedProcess(cmd, 0)
        return run(cmd, *a, **k)
    return fake


def test_old_repository_name_in_the_settings_is_read_as_the_new_one(kit):
    assert kit.cfg()["github_repo"] == kit.NEW_REPO                          # default of a new install
    kit.SETTINGS.write_text(kit.DEFAULT_SETTINGS.replace(kit.NEW_REPO, kit.OLD_REPO), encoding="utf-8")
    assert kit.cfg()["github_repo"] == kit.NEW_REPO                          # a PC set up before the rename
    kit.SETTINGS.write_text(kit.DEFAULT_SETTINGS.replace(kit.NEW_REPO, "someone/fork"), encoding="utf-8")
    assert kit.cfg()["github_repo"] == "someone/fork"                        # any other repository stays


def test_backup_skips_the_rebuildable_cache_and_says_what_it_does(kit, tmp_path, capsys):
    kit.cmd_update([str(release_zip(tmp_path, "v1"))])
    (kit.DATA / "storage" / "files").mkdir(parents=True, exist_ok=True)
    (kit.DATA / "storage" / "files" / "a.step").write_bytes(b"STEP")
    (kit.DATA / "storage" / "kept" / "fea").mkdir(parents=True, exist_ok=True)
    (kit.DATA / "storage" / "kept" / "fea" / "x.pkl").write_bytes(b"cache" * 1000)
    capsys.readouterr()
    b = kit.backup()
    out = capsys.readouterr().out
    assert "Backing up your data" in out and "backing up storage" in out
    with zipfile.ZipFile(b) as z:
        names = z.namelist()
    assert "storage/files/a.step" in names and not any(n.startswith("storage/kept/") for n in names)


def test_cleanup_deletes_leftovers_and_keeps_data_backups_app_and_rollback(kit, tmp_path, capsys):
    """A kit folder like Amit's PC: many _dtc_new_* leftovers, a stray app copy, old ZIPs, old versions."""
    base = kit.BASE
    kit.cmd_update([str(release_zip(tmp_path, "v1"))])
    kit.cmd_update([str(release_zip(tmp_path, "v2"))])                    # DTC_Old: v1 = the rollback version
    prev = kit.read_version()["previous_app"]
    (kit.OLD / "Tool_part_cost_estimator-older").mkdir()
    for n in ("_dtc_new", "_dtc_new_0wbrrpvk", "_dtc_new_3iqmgus8"):
        (base / n / "Tool_part_cost_estimator-main" / "backend" / "app").mkdir(parents=True)
        (base / n / "Tool_part_cost_estimator-main" / "backend" / "app" / "main.py").write_text("x" * 1000)
    (base / "__pycache__").mkdir(exist_ok=True)
    stray = base / "Tool_part_cost_estimator (1)"
    (stray / "backend" / "app").mkdir(parents=True)
    (stray / "backend" / "app" / "main.py").write_text("copy")
    with_data = base / "Old_with_data"
    (with_data / "backend" / "app").mkdir(parents=True)
    (with_data / "backend" / "app" / "main.py").write_text("old")
    (with_data / "data").mkdir()
    (with_data / "data" / "projects.sqlite").write_bytes(b"projects")
    kit.DOWNLOADS.mkdir(exist_ok=True)
    import os, time
    for i, n in enumerate(("a.zip", "b.zip", "newest.zip")):
        (kit.DOWNLOADS / n).write_bytes(b"zip")
        os.utime(kit.DOWNLOADS / n, (time.time() + i, time.time() + i))
    (kit.DATA / "data").mkdir(exist_ok=True)
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"my projects")
    backups = sorted(kit.BACKUPS.glob("*.zip"))

    kit.cmd_cleanup(["--yes"])

    assert not any(base.glob("_dtc_new*")) and not (base / "__pycache__").exists() and not stray.exists()
    assert with_data.exists()                                            # an app copy holding projects is never deleted
    assert [f.name for f in kit.DOWNLOADS.glob("*.zip")] == ["newest.zip"]
    assert [str(d) for d in kit.OLD.iterdir()] == [prev]                 # rollback still works
    assert kit.is_app(kit.app_dir())
    assert (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"my projects"
    assert sorted(kit.BACKUPS.glob("*.zip")) == backups and (base / "dtc_manager.py").exists()
    out = capsys.readouterr().out
    assert "Old_with_data" in out and "CLEANED" in out
    kit.cmd_cleanup(["--yes"])
    assert "Nothing to clean" in capsys.readouterr().out


def test_cleanup_refuses_while_the_app_runs_or_before_the_first_update(kit, monkeypatch):
    with pytest.raises(kit.KitError):
        kit.cmd_cleanup(["--yes"])                                       # no DTC_Data yet
    monkeypatch.setattr(kit, "running", lambda p=None: True)
    with pytest.raises(kit.KitError):
        kit.cmd_cleanup(["--yes"])


def test_cleanup_bat_is_shipped_and_copied_by_the_update():
    bat = (REPO / "windows" / "DTC_Cleanup.bat").read_bytes()
    assert b"dtc_manager.py\" cleanup" in bat and b"\r\n" in bat


def test_default_update_and_start_make_no_full_backup(kit, tmp_path, monkeypatch):
    """Amit, 13 Dec 2026: backups only when he makes one (Admin -> Backups or DTC_Backup.bat); an update is a software update.
    The update still keeps a small copy of the master data (it adds the new version's rows to it), for DTC_Rollback.bat."""
    kit.cmd_update([str(release_zip(tmp_path, "v1"))])
    (kit.DATA / "data").mkdir(exist_ok=True)
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"v1 projects")
    (kit.DATA / "storage" / "files").mkdir(parents=True, exist_ok=True)
    (kit.DATA / "storage" / "files" / "a.step").write_bytes(b"STEP")
    kit.cmd_update([str(release_zip(tmp_path, "v2", lambda src: (src / "VERSION2").write_text("2")))])
    zips = sorted(kit.BACKUPS.glob("*.zip"))
    assert zips and all("master-data" in z.name or "migration" in z.name for z in zips)
    import zipfile
    with zipfile.ZipFile([z for z in zips if "master-data" in z.name][-1]) as z:
        assert {n.split("/")[0] for n in z.namelist()} == {"master_data", "manifest.json"}
    # DTC_Start: no daily backup
    monkeypatch.setattr(kit.subprocess, "run", lambda *a, **k: None)
    n = len(list(kit.BACKUPS.glob("*.zip")))
    kit.cmd_start(["--no-browser"])
    assert len(list(kit.BACKUPS.glob("*.zip"))) == n
    # rollback: the old app + the master data of before the update; projects and CAD files stay as they are
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"after v2")
    kit.cmd_rollback([])
    assert not (kit.app_dir() / "VERSION2").exists()
    assert (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"after v2"
    assert (kit.DATA / "storage" / "files" / "a.step").read_bytes() == b"STEP"
    # a backup you make yourself is still a full one
    with zipfile.ZipFile(kit.backup()) as z:
        assert {"master_data", "data", "storage"} <= {n.split("/")[0] for n in z.namelist()}
