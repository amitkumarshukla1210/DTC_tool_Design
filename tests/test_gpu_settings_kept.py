"""Bug 3 (Dec 2026): updating the app removed the GPU settings and the key.

Root cause: they were saved inside the app folder (config/), which every update moves to DTC_Old, and DTC_Old keeps only the
last versions. They now live in DTC_Data/config. The first update is still run by the OLD updater, so the new app itself takes
the settings over, once. The updates here are the kit's real cmd_update on a fake laptop; the app is the real installed one,
in its own process with the kit's own settings, as DTC_Start runs it."""

import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from backend.app import gpu_engine
from tests.test_windows_kit import kit, release_zip  # noqa: F401 - fixture

KEY = "k-" + "q" * 30 + "7777"
SET = {"mode": "gcloud", "url": "https://1-2-3-4.sslip.io", "api_key": KEY, "password": "pw-secret-1"}
SA = json.dumps({"type": "service_account", "client_email": "dtc@p.iam", "private_key": "-----BEGIN x", "project_id": "p1"})
OLD_CONFIG = '''    return Path(os.environ.get("DTC_GPU_CONFIG_DIR") or ROOT / "config")
'''


def _app(kit, code: str) -> str:  # noqa: F811
    """Run code in the installed app (its files, its Python path, the environment the kit gives it)."""
    env = kit.app_env()
    env.pop("DTC_GPU_CONFIG_DIR", None)
    r = subprocess.run([sys.executable, "-c", "import json, sys\nfrom backend.app import gpu_engine as g\n" + code],
                       cwd=kit.app_dir(), env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-1500:]
    return r.stdout.strip()


def _save(kit):  # noqa: F811
    _app(kit, f"g.save({SET!r}); g.save_service_account({SA!r})")


def _kept(kit) -> bool:  # noqa: F811
    d = json.loads(_app(kit, "d = g.load(); d['sa'] = (g._service_account() or {}).get('client_email', ''); print(json.dumps(d))"))
    return {k: d[k] for k in SET} == SET and d["sa"] == "dtc@p.iam" and d["gcp_project"] == "p1"


def _next_second():
    time.sleep(1.1)                     # DTC_Old names carry the second


def _old_version(src: Path):
    """The version before this fix: settings in the app folder, nothing taken over."""
    f = src / "backend" / "app" / "gpu_engine.py"
    s = f.read_text(encoding="utf-8")
    i = s.index("def config_dir() -> Path:")
    f.write_text(s[:i] + "def config_dir() -> Path:\n" + OLD_CONFIG + "\n\n" + "def _bring_over():\n    pass\n\n\nCFG_FILE, SA_FILE = 'gpu_settings.json', 'gpu_service_account.json'\n\n\n" + s[s.index("def _cfg_path() -> Path:"):], encoding="utf-8")
    (src / "VERSION2").write_text("old")


def test_settings_and_key_are_still_there_after_four_updates(kit, tmp_path):  # noqa: F811
    kit.cmd_update([str(release_zip(tmp_path, "v1"))])
    _save(kit)
    assert _kept(kit)
    for n in range(2, 6):                                                  # 4 updates: more than DTC_Old keeps (3)
        _next_second()
        kit.cmd_update([str(release_zip(tmp_path, f"v{n}", lambda src, n=n: (src / "VERSION2").write_text(str(n))))])
        assert _kept(kit), f"lost after update {n - 1}"
    assert not (kit.app_dir() / "config" / "gpu_settings.json").exists()    # not in the app folder any more
    if os.name != "nt":
        assert (kit.DATA / "config" / "gpu_settings.json").stat().st_mode & 0o077 == 0
    # the key is in no backup: the kit's full one, and the app's own (Admin -> Backups)
    kit.cmd_backup([])
    zips = list(kit.BACKUPS.glob("*.zip"))
    assert zips
    for z in zips:
        with zipfile.ZipFile(z) as f:
            assert not [n for n in f.namelist() if "gpu_" in n]
            assert not any(KEY.encode() in f.read(n) for n in f.namelist() if n.endswith((".json", ".txt")))


def test_first_update_by_the_old_updater_takes_the_settings_over(kit, tmp_path, monkeypatch):  # noqa: F811
    """The version of today with settings in its app folder -> the updater installs the new version -> the new app has them. The
    updater on the laptop knows nothing of these files, so it does here what the old one does on the laptop."""
    monkeypatch.setattr(kit, "keep_gpu_settings", lambda: None)               # the updater has it since PR 157; the old one did not
    kit.cmd_update([str(release_zip(tmp_path, "old", _old_version))])
    _save(kit)
    assert (kit.app_dir() / "config" / "gpu_settings.json").exists() and not (kit.DATA / "config").exists()
    _next_second()
    kit.cmd_update([str(release_zip(tmp_path, "new"))])
    assert not (kit.app_dir() / "config" / "gpu_settings.json").exists()     # the update took them away, as reported
    assert _kept(kit)
    for n in range(4):                                                       # the old version leaves DTC_Old: still there
        _next_second()
        kit.cmd_update([str(release_zip(tmp_path, f"n{n}", lambda src, n=n: (src / "VERSION2").write_text(f"n{n}")))])
    assert _kept(kit)


# ---------- the rule itself ----------

@pytest.fixture
def folders(tmp_path, monkeypatch):
    monkeypatch.delenv("DTC_GPU_CONFIG_DIR", raising=False)
    monkeypatch.setenv("DTC_DATA_FOLDER", str(tmp_path / "DTC" / "DTC_Data"))
    monkeypatch.setattr(gpu_engine, "ROOT", tmp_path / "DTC" / "app")
    return tmp_path / "DTC"


def _put(folder: Path, url: str, sa: bool = False):
    folder.mkdir(parents=True)
    (folder / "gpu_settings.json").write_text(json.dumps({"mode": "gcloud", "url": url, "api_key": KEY}))
    if sa:
        (folder / "gpu_service_account.json").write_text(SA)


def test_the_apps_own_config_wins_over_dtc_old(folders):
    _put(folders / "app" / "config", "https://app")
    _put(folders / "DTC_Old" / "app-20261227-100000" / "config", "https://old", sa=True)
    assert gpu_engine.load()["url"] == "https://app"
    assert gpu_engine._service_account() is None                            # both files from one place: never a mix of two servers


def test_newest_old_version_that_has_settings_is_used(folders):
    _put(folders / "DTC_Old" / "app-20261220-100000" / "config", "https://older")
    _put(folders / "DTC_Old" / "app-20261225-100000" / "config", "https://newer", sa=True)
    (folders / "DTC_Old" / "app-20261226-100000").mkdir()                    # the newest one has none
    os.utime(folders / "DTC_Old" / "app-20261220-100000")                    # the date in the name counts, not the folder's time
    assert gpu_engine.load()["url"] == "https://newer" and gpu_engine._service_account()


def test_copied_once_only_and_never_over_saved_settings(folders):
    _put(folders / "app" / "config", "https://app")
    gpu_engine.save({"mode": "off", "url": "https://mine", "clear_api_key": True})
    assert gpu_engine.load()["url"] == "https://mine" and gpu_engine.load()["api_key"] == ""
    assert gpu_engine.load()["mode"] == "off"                                # what you saved stays, the old file does not come back


def test_the_environment_folder_still_wins(folders, tmp_path, monkeypatch):
    _put(folders / "app" / "config", "https://app")
    monkeypatch.setenv("DTC_GPU_CONFIG_DIR", str(tmp_path / "own"))
    assert gpu_engine.config_dir() == tmp_path / "own" and gpu_engine.load()["url"] == ""
    monkeypatch.delenv("DTC_GPU_CONFIG_DIR")
    monkeypatch.delenv("DTC_DATA_FOLDER")
    assert gpu_engine.config_dir() == folders / "app" / "config"             # without the Windows kit: as before


def test_the_key_files_are_kept_out_of_git_wherever_they_are():
    root = Path(__file__).resolve().parents[1]
    for p in ("config/gpu_settings.json", "DTC_Data/config/gpu_settings.json", "DTC_Data/config/gpu_service_account.json",
              "DTC_Data/config/gpu_settings.tmp"):
        assert subprocess.run(["git", "check-ignore", "-q", p], cwd=root).returncode == 0, p
