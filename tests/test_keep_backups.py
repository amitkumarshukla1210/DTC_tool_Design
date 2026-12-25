"""Owner's report 25 Dec 2026: many backup files; only the last 3 should stay. Rule: the newest 3, and the newest full backup
(projects + CAD files) is always one of them; an unfinished backup never shows as a ZIP."""
import os
import zipfile

import pytest

from backend.app import backup_tools
from tests.test_windows_kit import kit  # noqa: F401 - fixture


def make(folder, name, age_h, full):
    folder.mkdir(exist_ok=True)
    f = folder / f"{name}.zip"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("master_data/a", "x")
        if full:
            z.writestr("data/projects.sqlite", "p")
            z.writestr("storage/a.step", "s")
    t = f.stat().st_mtime - age_h * 3600
    os.utime(f, (t, t))
    return f


def owners_list(folder):
    """The owner's screen: one full backup, the others are small copies of before updates."""
    make(folder, "dtc-admin-half", 1, False).write_bytes(b"PK half a file")
    os.utime(folder / "dtc-admin-half.zip", (os.stat(folder).st_mtime - 3600,) * 2)
    for i, h in enumerate((2, 30, 40, 50, 60)):
        make(folder, f"dtc-before-update-master-data-{i}", h, False)
    make(folder, "dtc-backup-full", 45, True)
    make(folder, "dtc-backup-older-full", 99, True)


def names(folder):
    return sorted(f.stem for f in folder.iterdir())


@pytest.mark.parametrize("rule", ["kit", "app"])
def test_three_stay_and_the_only_full_one_is_never_lost(kit, rule):  # noqa: F811
    m = kit if rule == "kit" else backup_tools
    owners_list(kit.BACKUPS)
    gone = {f.stem for f in m.to_prune(list(kit.BACKUPS.glob("*.zip")), 3)}
    assert set(names(kit.BACKUPS)) - gone == {"dtc-admin-half", "dtc-before-update-master-data-0", "dtc-backup-full"}
    assert not m.is_full(kit.BACKUPS / "dtc-admin-half.zip")


def test_old_setting_30_becomes_3_and_an_own_number_stays(kit):  # noqa: F811
    kit.SETTINGS.write_text("[dtc]\nkeep_backups = 30\n")
    assert kit.keep_backups() == 3 and kit.app_env()["DTC_KEEP_BACKUPS"] == "3"
    kit.SETTINGS.write_text("[dtc]\nkeep_backups = 7\n")
    assert kit.keep_backups() == 7


def test_cleanup_lists_and_deletes_the_old_backups(kit, monkeypatch, capsys):  # noqa: F811
    owners_list(kit.BACKUPS)
    (kit.DATA / "master_data").mkdir(parents=True)
    (kit.DATA / "master_data" / "costing_db.sqlite").write_bytes(b"x")
    monkeypatch.setattr(kit, "yes", lambda q, default=True: False)
    kit.cmd_cleanup([])
    assert len(names(kit.BACKUPS)) == 8 and "old backup" in capsys.readouterr().out          # only listed until yes
    kit.cmd_cleanup(["--yes"])
    assert "dtc-backup-full" in names(kit.BACKUPS) and len(names(kit.BACKUPS)) == 3


def test_restoring_the_oldest_kept_backup_does_not_delete_it(kit):  # noqa: F811
    (kit.DATA / "master_data").mkdir(parents=True)
    (kit.DATA / "data").mkdir()
    (kit.DATA / "data" / "projects.sqlite").write_bytes(b"now")
    z = make(kit.BACKUPS, "dtc-backup-c", 9, True)
    make(kit.BACKUPS, "dtc-backup-b", 5, True)
    make(kit.BACKUPS, "dtc-backup-a", 1, True)
    kit.restore(z)
    assert z.exists() and (kit.DATA / "data" / "projects.sqlite").read_bytes() == b"p"


def test_admin_backup_keeps_three_skips_the_cache_and_never_shows_half_a_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DTC_KEEP_BACKUPS", "3")
    folder, store = tmp_path / "backups", tmp_path / "storage"
    (store / "kept").mkdir(parents=True)
    (store / "kept" / "cache.bin").write_bytes(b"c")
    (store / "a.step").write_bytes(b"s")
    owners_list(folder)
    seen = []
    real = zipfile.ZipFile.writestr
    monkeypatch.setattr(zipfile.ZipFile, "writestr", lambda self, *a, **k: (seen.append(len(list(folder.glob("dtc-admin-2*.zip")))), real(self, *a, **k))[1])
    z = backup_tools.make_backup(tmp_path, "dtc-admin")
    assert seen == [0] and len(list(folder.iterdir())) == 3 and z.exists()
    with zipfile.ZipFile(z) as a:
        assert "storage/a.step" in a.namelist() and "storage/kept/cache.bin" not in a.namelist()
    monkeypatch.setattr(zipfile.ZipFile, "writestr", lambda *a, **k: 1 / 0)
    before = names(folder)
    with pytest.raises(ZeroDivisionError):
        backup_tools.make_backup(tmp_path, "dtc-admin")
    assert names(folder) == before                                   # nothing half made, nothing deleted
