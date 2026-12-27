"""Design to Cost on Windows: start, update, back up, restore and roll back (standard library only).

This file and the DTC_*.bat files live in the folder ABOVE the app (the "base folder"), never inside it:

    <base folder>\\
        Tool_part_cost_estimator\\   the app: replaced by every update (the old one is moved to DTC_Old\\)
        DTC_Data\\                   YOUR data, never replaced: master_data\\ (rates, machines, formulas),
                                    data\\ (projects, parts, costs), storage\\ (CAD files), logs\\
        DTC_Backups\\                backup ZIPs (copy them to OneDrive / a pen drive too: backup_copy_to)
        DTC_Downloads\\              new version ZIPs (downloaded here, or put one here yourself)
        DTC_Old\\                    the last app versions, for DTC_Rollback.bat
        venv\\                       the Python libraries (kept between updates, so no 200 MB download each time)
        dtc_settings.ini            port, GitHub, backup copy folder, ...

    python dtc_manager.py start      backup once a day, then run the app on http://127.0.0.1:8100
    python dtc_manager.py update     backup, new version (GitHub or a ZIP), merge master data, install
    python dtc_manager.py backup     backup now
    python dtc_manager.py restore    put a backup back (yours now is backed up first)
    python dtc_manager.py rollback   back to the version before the last update, with the data of that moment
    python dtc_manager.py reset-password [user]   new password for a user (e.g. a forgotten admin password), from this PC only
    python dtc_manager.py status     where everything is, installed version, last backup
    python dtc_manager.py cleanup    delete leftovers: unpacked updates (_dtc_new_*), extra app copies without data,
                                     old version ZIPs, old versions not needed for rollback (asks first; DTC_Data is never touched)
    python dtc_manager.py fea        strength check: install Gmsh, show where CalculiX (ccx.exe) goes
    python dtc_manager.py move-projects   the rates and the projects onto a PostgreSQL server, or back into the files
    python dtc_manager.py country-rates   country rate book: one Excel per country, 24 months, with sources (monthly)
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "DTC_Data"
BACKUPS = BASE / "DTC_Backups"
DOWNLOADS = BASE / "DTC_Downloads"
OLD = BASE / "DTC_Old"
VENV = BASE / "venv"
STAGING = BASE / "_dtc_new"
SETTINGS = BASE / "dtc_settings.ini"
VERSION = DATA / "version.json"
MANAGED = {DATA.name, BACKUPS.name, DOWNLOADS.name, OLD.name, VENV.name, STAGING.name}
PARTS = ("master_data", "data", "storage")
KIT_FILES = ("dtc_manager.py", "DTC_Start.bat", "DTC_Update.bat", "DTC_Backup.bat", "DTC_Restore.bat", "DTC_Rollback.bat",
             "DTC_ResetPassword.bat", "DTC_Install_FEA.bat", "DTC_Cleanup.bat", "DTC_Move_Projects.bat")

OLD_REPO, NEW_REPO = "amitkumarshukla1210/Tool_part_cost_estimator", "amitkumarshukla1210/DTC_tool_Design"
DEFAULT_SETTINGS = """\
; Design to Cost: settings of the Windows kit (dtc_manager.py). Lines starting with ; are notes.
[dtc]
; the app folder next to this file
app_folder = Tool_part_cost_estimator
; the app runs on http://127.0.0.1:<port>
port = 8100
; where new versions come from
github_repo = amitkumarshukla1210/DTC_tool_Design
branch = main
; only for a PRIVATE repository: a read-only GitHub token (Settings > Developer settings > Fine-grained tokens,
; this repository only, permission Contents: Read-only). Leave empty when the repository is public.
github_token =
; a second copy of every backup, e.g. C:\\Users\\<you>\\OneDrive\\DTC_Backups (empty = only DTC_Backups)
backup_copy_to =
; backups kept in DTC_Backups: older ones are deleted after each new backup (the newest full one is always among those kept)
keep_backups = 3
; automatic backups: no = only when YOU make one (Admin -> Backups, or DTC_Backup.bat); yes = DTC_Start.bat makes one
; when the last is older than auto_backup_days, and DTC_Update.bat makes a full one before it updates
auto_backup = no
auto_backup_days = 1
; CAD storage folder (empty = DTC_Data\\storage)
storage_folder =
; the Python used to create venv\\ (empty = the one running this script); CadQuery needs 3.10 - 3.12
python =
"""


class KitError(Exception):
    pass


# ---------- small helpers ----------

def say(msg: str = "") -> None:
    print(msg, flush=True)


def quick_edit_off() -> bool:
    """Owner's report 23 Dec 2026 (all pages 'Loading' for ever, CPU low): a click in this window starts Windows 'Select'
    mode (QuickEdit), which pauses the window until Esc - and the app, which wrote its lines into it, waited too. QuickEdit is
    switched off for this window (the app also no longer waits for it: backend/app/server_runner.py). True when switched off."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)                       # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        new = (mode.value & ~0x0040) | 0x0080         # minus ENABLE_QUICK_EDIT_MODE, plus ENABLE_EXTENDED_FLAGS
        return bool(k.SetConsoleMode(h, new))
    except Exception:  # noqa: BLE001 - never stops the start
        return False


def ask(question: str, default: str = "") -> str:
    if not sys.stdin or not sys.stdin.isatty():
        return default
    try:
        a = input(f"{question} ").strip()
    except EOFError:
        return default
    return a or default


def ask_hidden(question: str) -> str:
    """A password: nothing shows while it is typed, and it is never kept."""
    if not sys.stdin or not sys.stdin.isatty():
        return ""
    import getpass
    return getpass.getpass(f"{question} ")


def yes(question: str, default: bool = True) -> bool:
    a = ask(f"{question} [{'Y/n' if default else 'y/N'}]", "y" if default else "n")
    return a.lower().startswith("y")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def cfg() -> configparser.SectionProxy:
    if not SETTINGS.exists():
        SETTINGS.write_text(DEFAULT_SETTINGS, encoding="utf-8")
    c = configparser.ConfigParser(inline_comment_prefixes=None)
    c.read_string(DEFAULT_SETTINGS)
    c.read(SETTINGS, encoding="utf-8")
    if c["dtc"].get("github_repo", "").strip().lower() == OLD_REPO.lower():     # the repository was renamed (Dec 2026)
        c["dtc"]["github_repo"] = NEW_REPO
    if c["dtc"].get("keep_backups", "").strip() == "30":        # the default until Dec 2026: the owner wants only the last 3
        c["dtc"]["keep_backups"] = "3"
    return c["dtc"]


def app_dir() -> Path:
    return BASE / (cfg().get("app_folder") or "Tool_part_cost_estimator")


GPU_FILES = ("gpu_settings.json", "gpu_service_account.json")


def keep_gpu_settings() -> None:
    """GPU settings (Admin -> GPU Settings: URL, API key, service account) live in DTC_Data\\config. Before they were in the
    app folder's config\\, which every update moved to DTC_Old: copy them from there once (newest first), never overwrite."""
    dest = DATA / "config"
    if any((dest / f).exists() for f in GPU_FILES):
        return
    olds = sorted((d for d in OLD.glob("*") if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True) if OLD.exists() else []
    for src in [app_dir() / "config"] + [d / "config" for d in olds]:
        found = [src / f for f in GPU_FILES if (src / f).exists()]
        if found:
            dest.mkdir(parents=True, exist_ok=True)
            for f in found:
                shutil.copy2(f, dest / f.name)
            say(f"GPU settings kept: copied from {src} to {dest}")
            return


def storage_dir() -> Path:
    s = cfg().get("storage_folder", "").strip()
    return Path(s) if s else DATA / "storage"


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def app_env() -> dict:
    env = dict(os.environ)
    env.update({
        "COSTING_DB_PATH": str(DATA / "master_data" / "costing_db.sqlite"),
        "MASTER_DATA_PATH": str(DATA / "master_data" / "master_data.xlsx"),
        "DATABASE_URL": projects_address(),
        "DTC_STORAGE_FOLDER": str(storage_dir()),
        "DTC_BACKUP_FOLDER": str(BACKUPS),
        "DTC_DATA_FOLDER": str(DATA),               # Admin page: version.json and the update reports in logs\
        "DTC_PASSWORD_KEY_FILE": str(DATA / "keys" / "password_view.key"),   # admin sees passwords; kept over updates, not in backups
        "DTC_KEEP_BACKUPS": str(keep_backups()),
        "DTC_KIT_MANAGER": str(BASE / "dtc_manager.py"),
        "DTC_GPU_CONFIG_DIR": str(DATA / "config"),  # GPU settings and key: outside the app folder, kept by every update
        "DTC_PORT": str(port()),
        "DTC_AUTO_RATES": "1",                    # stage 52: new month -> new approved country rates at app start
        "DTC_MODE": "server",                       # logins always on (the first start asks for the first admin)
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def port() -> int:
    return int(cfg().get("port") or 8100)


def running(p: int | None = None) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", p or port())) == 0


def need_stopped() -> None:
    if running():
        raise KitError(f"The app is running (http://127.0.0.1:{port()}). Close the DTC_Start window (or press Ctrl+C in it), then try again.")


def is_app(folder: Path) -> bool:
    return (folder / "backend" / "app" / "main.py").exists()


def read_version() -> dict:
    try:
        return json.loads(VERSION.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_version(info: dict) -> None:
    VERSION.parent.mkdir(parents=True, exist_ok=True)
    VERSION.write_text(json.dumps(info, indent=2), encoding="utf-8")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def move(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(src), str(dst))
    except OSError as exc:
        raise KitError(f"Could not move {src} -> {dst}: {exc}. Close every window, Explorer view or terminal that has this folder open "
                       "(and Excel files from it), then try again.") from exc


# ---------- backup / restore (same ZIP layout as backup.py inside the app) ----------

def locations() -> dict[str, Path]:
    return {"master_data": DATA / "master_data", "data": DATA / "data", "storage": storage_dir()}


# The rates and master data can be on PostgreSQL (address in DTC_Data\\keys\\costing_database_url). Root cause of a gap found on
# 25 Dec 2026: the kit copied only files, so DTC_Backup.bat saved the old, unused costing_db.sqlite and not the live rates, and
# restore / rollback put back only that file. The kit now asks the app's own copy tool (which checks every row) for the tables.
# The projects (parts, costs, results, users) can be there too: DTC_Move_Projects.bat.
COSTING_FILE = "costing_db.sqlite"
PROJECTS_FILE = "projects.sqlite"
FILE_OF = {"master_data": COSTING_FILE, "data": PROJECTS_FILE}
WHAT = {"master_data": "rates and master data", "data": "projects"}
MARK = {"master_data": "costing_db", "data": "projects_db"}      # in a backup's manifest: this part was copied from PostgreSQL
COPY_TOOL = Path("scripts") / "costing_db_copy.py"


class NoTables(KitError):
    pass


def pg_url() -> str:
    """The PostgreSQL address of the rates and master data, found as the app does it (costing_db.url); empty = the file."""
    v = os.environ.get("COSTING_DATABASE_URL")
    if v is None:
        try:
            v = (DATA / "keys" / "costing_database_url").read_text(encoding="utf-8").strip().splitlines()[0]
        except (OSError, IndexError):
            v = ""
    v = v.strip().replace("postgresql+psycopg://", "postgresql://")
    return v if v.startswith(("postgresql://", "postgres://")) else ""


def projects_switch() -> Path:
    """This file is there = the projects are on the PostgreSQL server of the rates (schema "projects")."""
    return DATA / "keys" / "projects_on_postgresql"


def projects_pg_address() -> str:
    url = pg_url()
    schema = os.environ.get("DTC_PROJECTS_SCHEMA") or "projects"
    return url and ("postgresql+psycopg://" + url.split("://", 1)[1] + ("&" if "?" in url else "?")
                    + f"options=-csearch_path%3D{schema}%20-ctimezone%3DUTC")


def projects_address() -> str:
    """DATABASE_URL of the app."""
    if not projects_switch().exists():
        return "sqlite:///" + (DATA / "data" / PROJECTS_FILE).as_posix()
    url = projects_pg_address()
    if not url:                                          # never open the old projects file as if nothing had happened
        raise KitError("Your projects are on PostgreSQL, but its address is missing: the file DTC_Data\\keys\\costing_database_url is "
                       "empty or gone. Put that file back, then try again.")
    return url


def projects_copy(action: str, file: Path, *more: str, app: Path | None = None) -> str:
    """check-file / to-pg / to-file with the app's checked copy tool (backend/app/projects_copy.py). -> its report."""
    app = next((a for a in (app, app_dir()) if a and (a / "backend" / "app" / "projects_copy.py").exists()), None)
    if not app or not venv_python().exists():
        raise KitError("The installed app has no tool to copy projects to or from PostgreSQL. Run DTC_Update.bat, then try again.")
    env = {**app_env(), "DATABASE_URL": projects_pg_address()}
    r = subprocess.run([str(venv_python()), "-m", "backend.app.projects_copy", action, "--file", str(file), *more], cwd=app, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (r.stdout or "").strip()
    if r.returncode:
        why = out or ((r.stderr or "").strip().splitlines() or ["no message"])[-1]
        if "holds no projects tables" in why:
            raise NoTables("There are no projects on PostgreSQL yet.")
        raise KitError(f"The projects could not be copied.\n{why}")
    return out


def wait_for_pg(seconds: int = 60) -> None:
    """The PostgreSQL service must answer before the app starts (just after Windows starts it can need a moment)."""
    url = pg_url()
    if not url:
        return
    from urllib.parse import urlsplit
    u = urlsplit(url)
    end = time.monotonic() + seconds
    told = False
    while True:
        try:
            socket.create_connection((u.hostname or "127.0.0.1", u.port or 5432), 2).close()
            return
        except OSError:
            if time.monotonic() >= end:
                raise KitError("PostgreSQL does not answer, and your data is on it. Open the Windows app 'Services', start the service "
                               "whose name begins with postgresql, then try again. Your data is not lost.") from None
            if not told:
                say("Waiting for PostgreSQL to start ...")
                told = True
            time.sleep(1)


def pg_copy(action: str, file: Path, app: Path | None = None, url: str = "") -> None:
    """to-file: the PostgreSQL tables into a file; to-pg: a file into PostgreSQL (all or nothing). Both are checked row by row."""
    app = next((a for a in (app, app_dir()) if a and (a / COPY_TOOL).exists()), None)
    if not app or not venv_python().exists():
        raise KitError("Your rates and master data are on PostgreSQL, but the installed app has no tool to copy them. "
                       "Run DTC_Update.bat, then try again.")
    env = {**app_env(), "COSTING_DATABASE_URL": url or pg_url()}       # the address holds a password: never on the command line
    r = subprocess.run([str(venv_python()), str(COPY_TOOL), action, "--file", str(file)], cwd=app, env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        why = ((r.stderr or "").strip() or (r.stdout or "").strip() or "no message").splitlines()[-1]
        if "holds no tables" in why:
            raise NoTables("There are no rates and master data on PostgreSQL yet.")
        raise KitError(f"The rates and master data on PostgreSQL could not be copied: {why}\n"
                       + ("Your data is still where it was." if "permission denied" in why or "InsufficientPrivilege" in why else
                          "Check that the PostgreSQL service is running, then try again."))


def zip_parts(target: Path, parts: dict[str, Path], app: Path | None = None, empty_pg_ok: bool = False) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    exports: dict[str, tuple[Path, str]] = {}            # part -> (the copy from PostgreSQL, the name it gets in the backup)
    jobs = []
    if "master_data" in parts and pg_url():
        jobs.append(("master_data", COSTING_FILE, "rates and master data", lambda f: pg_copy("to-file", f, app)))
    if "data" in parts and projects_switch().exists():
        jobs.append(("data", PROJECTS_FILE, "projects", lambda f: projects_copy("to-file", f, app=app)))
    try:
        for part, name, what, run in jobs:
            say(f"  copying the {what} from PostgreSQL ...")
            f = target.with_name(f".{target.stem}-{name}")
            exports[part] = (f, name)
            try:
                run(f)
            except NoTables:
                if not empty_pg_ok:
                    raise
                del exports[part]                        # an empty server (new laptop): nothing there to save before a restore
        return _zip_parts(target, parts, exports)
    finally:
        for f, _ in exports.values():
            f.unlink(missing_ok=True)


def _zip_parts(target: Path, parts: dict[str, Path], exports: dict | None = None) -> Path:
    manifest = {"created": datetime.now().isoformat(timespec="seconds"), "parts": {}}
    tmp = target.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for part, folder in parts.items():
            n = 0
            copy, name = (exports or {}).get(part, (None, ""))
            if folder.exists():
                say(f"  backing up {part} ({folder}) ...")
                cache = (folder / "kept").resolve()      # the app's re-buildable cache (3D, FEA, drawings): not needed in a backup
                for f in sorted(folder.rglob("*")):
                    if copy and f == folder / name:
                        continue                         # the PostgreSQL tables take the place of the unused file
                    if f.is_file() and not f.name.startswith(".write-test") and target.parent.resolve() not in f.resolve().parents \
                            and cache not in f.resolve().parents:
                        z.write(f, f"{part}/{f.relative_to(folder).as_posix()}")
                        n += 1
                        if n % 500 == 0:
                            say(f"    {n} files ...")
            if copy:
                z.write(copy, f"{part}/{name}")
                n += 1
                manifest[MARK[part]] = f"PostgreSQL (copied into {part}/{name})"
            manifest["parts"][part] = {"files": n, "from": str(folder)}
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
    tmp.replace(target)
    return target


def auto_backup() -> bool:
    return cfg().get("auto_backup", "no").strip().lower() in ("yes", "y", "true", "1", "on")


def backup(label: str = "dtc-backup", parts: tuple[str, ...] = PARTS, app: Path | None = None, empty_pg_ok: bool = False,
           protect: Path | None = None) -> Path:
    if not (DATA / "master_data").exists():
        raise KitError("There is no data to back up yet (DTC_Data is empty). Run DTC_Update.bat first.")
    say("Backing up your data (a large storage folder can take some minutes) ..." if "storage" in parts else
        f"Safety copy of {', '.join(parts)} (small, a few seconds) ...")
    z = zip_parts(BACKUPS / f"{label}-{stamp()}.zip", {k: v for k, v in locations().items() if k in parts}, app, empty_pg_ok)
    say(f"Backup written: {z}  ({z.stat().st_size / 1e6:.1f} MB)")
    copy_to = cfg().get("backup_copy_to", "").strip()
    if copy_to:
        try:
            Path(copy_to).mkdir(parents=True, exist_ok=True)
            shutil.copy2(z, Path(copy_to) / z.name)
            say(f"Copy written:   {Path(copy_to) / z.name}")
        except OSError as exc:
            say(f"WARNING: the copy to {copy_to} failed ({exc}). The backup in DTC_Backups is fine.")
    prune_backups(protect)
    return z


def backup_list() -> list[Path]:
    return sorted(BACKUPS.glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True) if BACKUPS.exists() else []


def keep_backups() -> int:
    return max(int(cfg().get("keep_backups") or 3), 1)


def is_full(archive: Path) -> bool:
    """A whole, readable backup with the projects AND the CAD files."""
    try:
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
        return any(n.startswith("data/") for n in names) and any(n.startswith("storage/") for n in names)
    except (OSError, zipfile.BadZipFile):
        return False


def to_prune(files: list[Path], keep: int) -> list[Path]:
    """The backups to delete, so that `keep` stay: the newest ones, and always the newest full backup among them (small
    copies made before updates must never push out the only backup of the projects and CAD files)."""
    files = sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)
    stay = files[:max(keep, 1)]
    if not any(is_full(f) for f in stay):
        full = next((f for f in files[len(stay):] if is_full(f)), None)
        if full:
            stay = stay[:max(keep, 1) - 1] + [full] if keep > 1 else [full]
    return [f for f in files if f not in stay]


def prune_backups(protect: Path | None = None) -> None:
    for f in to_prune(backup_list(), keep_backups()):
        if protect and f.resolve() == protect.resolve():
            continue                                             # the backup being restored right now
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass                                                 # in use (OneDrive, a download): next time


def from_postgresql(archive: Path, part: str = "master_data") -> bool:
    """This part of the backup was copied from PostgreSQL (else from the file: before the move, or before the fix of the kit)."""
    try:
        with zipfile.ZipFile(archive) as z:
            return str(json.loads(z.read("manifest.json")).get(MARK[part], "")).startswith("PostgreSQL")
    except (KeyError, ValueError, AttributeError):
        return False


def older_parts(archive: Path, only: tuple[str, ...]) -> list[str]:
    """Parts that live on PostgreSQL now, but are in this backup as an older file."""
    on_pg = [p for p, on in (("master_data", bool(pg_url())), ("data", projects_switch().exists())) if on and p in only]
    with zipfile.ZipFile(archive) as z:
        names = set(z.namelist())
    return [p for p in on_pg if f"{p}/{FILE_OF[p]}" in names and not from_postgresql(archive, p)]


def restore(archive: Path, only: tuple[str, ...] = PARTS, app: Path | None = None, older_ok: tuple[str, ...] = ()) -> Path | None:
    """older_ok: parts of the backup to put onto PostgreSQL although they were not copied from there (they can be out of date)."""
    if not zipfile.is_zipfile(archive):
        raise KitError(f"Not a backup ZIP: {archive}")
    with zipfile.ZipFile(archive) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if not any(n.startswith(p + "/") for p in PARTS for n in names):
            raise KitError(f"{archive.name} holds no master_data/, data/ or storage/ folder: it is not a Design to Cost backup.")
        # safety copy of what is about to be replaced (only those parts: a master-data restore does not copy all CAD files)
        hit = tuple(p for p in only if any(n.startswith(p + "/") for n in names))
        safety = backup("dtc-before-restore", hit, app, empty_pg_ok=True, protect=archive) if (DATA / "master_data").exists() and hit else None
        loc = locations()
        older = older_parts(archive, only)
        back = [p for p, on in (("master_data", bool(pg_url())), ("data", projects_switch().exists()))
                if on and p in only and f"{p}/{FILE_OF[p]}" in names]
        BACKUPS.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=BACKUPS) as tmp:      # first: when the server refuses, no file
            for part in back:                                                          # has been touched yet
                if part in older and part not in older_ok:
                    say(f"  NOTE: this backup does not hold the {WHAT[part]} of PostgreSQL (only an older file): your {WHAT[part]} on "
                        "PostgreSQL stay as they are.")
                    continue
                say(f"  putting the {WHAT[part]} back on PostgreSQL ...")
                f = Path(tmp) / FILE_OF[part]
                f.write_bytes(z.read(f"{part}/{FILE_OF[part]}"))
                if part == "data":
                    projects_copy("to-pg", f, "--replace", app=app)
                else:
                    pg_copy("to-pg", f, app)
        if "data" in back:                               # the unused projects file of before the move is left alone
            names = [n for n in names if n != f"data/{PROJECTS_FILE}"]
        for part in only:
            files = [n for n in names if n.startswith(part + "/")]
            if not files:
                continue
            folder = loc[part].resolve()
            if folder.exists() and not (part == "data" and "data" in back):
                shutil.rmtree(folder)
            for n in files:
                dest = (folder / n[len(part) + 1:]).resolve()
                if folder not in dest.parents:
                    raise KitError(f"The backup contains an unsafe path: {n}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(n))
            say(f"  {part}: {len(files)} file(s) restored")
    return safety


# ---------- first use: move the data out of an old app folder ----------

def find_old_apps() -> list[Path]:
    found = []
    for d in sorted(BASE.iterdir()):
        if not d.is_dir() or d.name in MANAGED:
            continue
        if is_app(d):
            found.append(d)
        else:
            found += [s for s in sorted(d.iterdir()) if s.is_dir() and is_app(s)] if os.access(d, os.R_OK) else []
    return found


def old_storage_setting(app: Path) -> str:
    import sqlite3
    db = app / "master_data" / "costing_db.sqlite"
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT value FROM register_settings WHERE key = 'storage_folder'").fetchone()
        finally:
            con.close()
        return (row[0] or "storage") if row else "storage"
    except Exception:
        return "storage"


def migrate_from(app: Path) -> None:
    """Copy master_data, data, storage and backups of an old app folder into DTC_Data / DTC_Backups (the old folder is not changed)."""
    raw = old_storage_setting(app)
    storage = Path(raw) if Path(raw).is_absolute() else app / raw
    parts = {"master_data": app / "master_data", "data": app / "data", "storage": storage}
    say(f"Your data is moved out of {app} into {DATA}.")
    z = zip_parts(BACKUPS / f"dtc-before-migration-{stamp()}.zip", parts)
    say(f"  safety backup of the old folder's data: {z}")
    for part in ("master_data", "data"):
        if parts[part].exists():
            shutil.copytree(parts[part], DATA / part, dirs_exist_ok=True)
    if Path(raw).is_absolute():
        say(f"  CAD files stay in {storage} (an absolute folder in your settings); written to dtc_settings.ini")
        text = SETTINGS.read_text(encoding="utf-8")
        SETTINGS.write_text(text.replace("\nstorage_folder =\n", f"\nstorage_folder = {storage}\n"), encoding="utf-8")
    elif storage.exists():
        shutil.copytree(storage, DATA / "storage", dirs_exist_ok=True)
    for f in (app / "backups").glob("*.zip") if (app / "backups").exists() else []:
        shutil.copy2(f, BACKUPS / f.name)
    for part in PARTS:
        src = parts[part] if part != "storage" else storage
        n = sum(1 for f in src.rglob("*") if f.is_file()) if src.exists() else 0
        say(f"  {part}: {n} file(s)")
    write_version({"migrated_from": str(app)})


def ensure_data() -> Path | None:
    """DTC_Data in place; on first use take the data of the old app folder. Returns the old app folder found (to retire), if any."""
    olds = find_old_apps()
    if (DATA / "master_data" / "costing_db.sqlite").exists():
        stray = app_dir() / "data" / "projects.sqlite"
        if stray.exists():
            say(f"NOTE: {stray} exists: the app was once started without DTC_Start.bat. Your real data is in {DATA}; "
                "that file is moved to DTC_Old with the old app folder.")
        return None
    if not olds:
        say("No earlier installation found: a fresh install (the new version's example master data is used).")
        return None
    app = olds[0]
    if len(olds) > 1:
        say("More than one app folder was found:")
        for i, d in enumerate(olds, 1):
            db = d / "data" / "projects.sqlite"
            say(f"  {i} = {d}   (projects last changed {datetime.fromtimestamp(db.stat().st_mtime):%d %b %Y %H:%M})" if db.exists() else f"  {i} = {d}   (no project data)")
        a = ask(f"Which one holds your current data? [1-{len(olds)}, default 1]", "1")
        app = olds[int(a) - 1] if a.isdigit() and 1 <= int(a) <= len(olds) else olds[0]
    migrate_from(app)
    return app


# ---------- getting a new version ----------

def zip_root(z: zipfile.ZipFile) -> str | None:
    for n in z.namelist():
        if n.endswith("backend/app/main.py"):
            return n[: -len("backend/app/main.py")]
    return None


def valid_zip(p: Path) -> bool:
    try:
        with zipfile.ZipFile(p) as z:
            r = zip_root(z)
            return r is not None and f"{r}requirements.txt" in z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def local_zips() -> list[Path]:
    places = [DOWNLOADS, BASE, Path.home() / "Downloads"]
    found = []
    for d in places:
        if d.exists():
            found += [f for f in d.glob("*.zip") if "tool_part_cost_estimator" in f.name.lower() or d == DOWNLOADS]
    return sorted({f.resolve() for f in found if valid_zip(f)}, key=lambda f: f.stat().st_mtime, reverse=True)


def _get(url: str, token: str, accept: str) -> urllib.request.Request:
    req = urllib.request.Request(url, headers={"User-Agent": "dtc-manager", "Accept": accept})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    return req


def latest_commit() -> dict:
    c = cfg()
    try:
        req = _get(f"https://api.github.com/repos/{c['github_repo']}/commits/{c['branch']}", c.get("github_token", "").strip(), "application/vnd.github+json")
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read())
        return {"commit": d["sha"][:12], "date": d["commit"]["committer"]["date"], "message": d["commit"]["message"].splitlines()[0]}
    except Exception:
        return {}


def download() -> Path:
    c = cfg()
    repo, branch, token = c["github_repo"], c["branch"], c.get("github_token", "").strip()
    url = (f"https://api.github.com/repos/{repo}/zipball/{branch}" if token else f"https://github.com/{repo}/archive/refs/heads/{branch}.zip")
    DOWNLOADS.mkdir(exist_ok=True)
    target = DOWNLOADS / f"Tool_part_cost_estimator-{branch}-{stamp()}.zip"
    say(f"Downloading {repo} ({branch}) from GitHub ...")
    errors = []
    try:
        with urllib.request.urlopen(_get(url, token, "application/vnd.github+json"), timeout=120) as r, open(target, "wb") as f:
            shutil.copyfileobj(r, f)
    except Exception as exc:
        errors.append(f"Python: {exc}")
        if os.name == "nt":                                             # PowerShell uses the Windows proxy and certificate settings
            hdr = f"@{{Authorization='Bearer {token}'}}" if token else "@{}"
            ps = f"$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Headers {hdr} -Uri '{url}' -OutFile '{target}'"
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], capture_output=True, text=True)
            if r.returncode != 0:
                errors.append(f"PowerShell: {(r.stderr or r.stdout).strip()[:300]}")
    if not valid_zip(target):
        target.unlink(missing_ok=True)
        hint = ("The repository looks private: put a read-only token in dtc_settings.ini (github_token), or download the ZIP yourself."
                if any("404" in e for e in errors) else "Check the internet / proxy, or download the ZIP yourself.")
        raise KitError("Download failed. " + hint + "\n  " + "\n  ".join(errors) +
                       f"\nBy hand: open https://github.com/{repo} (logged in), Code > Download ZIP, save the ZIP into {DOWNLOADS} "
                       "(or your Downloads folder) and run DTC_Update.bat again.")
    say(f"Downloaded: {target} ({target.stat().st_size / 1e6:.1f} MB)")
    return target


def choose_zip(arg: str | None) -> tuple[Path, dict]:
    if arg and arg != "download":
        p = Path(arg.strip('"'))
        if not valid_zip(p):
            raise KitError(f"{p} is not a ZIP of this app (it needs backend/app/main.py and requirements.txt).")
        return p, {}
    if arg == "download":
        return download(), latest_commit()
    installed = read_version()
    zips = [z for z in local_zips() if sha256(z) != installed.get("sha256")]
    say("Where does the new version come from?")
    say(f"  1 = download the newest version from GitHub ({cfg()['github_repo']}, branch {cfg()['branch']})")
    if zips:
        say(f"  2 = the ZIP {zips[0]}  ({datetime.fromtimestamp(zips[0].stat().st_mtime):%d %b %Y %H:%M})")
    say("  3 = type the full path of a ZIP")
    a = ask("Your choice [1]:", "1")
    if a == "2" and zips:
        return zips[0], {}
    if a == "3":
        return choose_zip(ask("Path of the ZIP:", "") or "download")
    return download(), latest_commit()


# ---------- python environment ----------

def preferred_python() -> str:
    """A Python CadQuery has wheels for (3.12, 3.11, 3.10) through the py launcher, else the one running this script."""
    if os.name == "nt" and shutil.which("py"):
        for v in ("3.12", "3.11", "3.10"):
            r = subprocess.run(["py", f"-{v}", "-c", "import sys; print(sys.executable)"], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
    return sys.executable


def ensure_venv() -> None:
    if venv_python().exists():
        return
    base_py = cfg().get("python", "").strip() or preferred_python()
    say(f"Creating the Python environment {VENV} with {base_py} (one time) ...")
    r = subprocess.run([base_py, "-m", "venv", str(VENV)])
    if r.returncode != 0 or not venv_python().exists():
        raise KitError("Could not create the Python environment. Install Python 3.12 from python.org (tick 'Add python.exe to PATH') "
                       "or set python = <path to python.exe> in dtc_settings.ini.")


def pip_install(app: Path) -> None:
    say("Installing / checking the libraries (first time: several minutes, CadQuery is about 200 MB) ...")
    py = str(venv_python())
    subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "--upgrade", "pip"])
    r = subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(app / "requirements.txt")], cwd=app)
    if r.returncode != 0:
        raise KitError("Installing the libraries failed (see the messages above). Nothing was changed: your app and data are as before. "
                       "Common causes: no internet / proxy, or a Python version CadQuery does not support (use Python 3.12; "
                       "set python = in dtc_settings.ini and delete the venv folder).")


def smoke_test(app: Path) -> None:
    r = subprocess.run([str(venv_python()), "-c", "import backend.app.main"], cwd=app, env=app_env(), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise KitError("The new version does not start (nothing was changed; your app and data are as before):\n"
                       + (r.stderr or r.stdout).strip()[-1500:])


# ---------- commands ----------

def cmd_backup(_args) -> None:
    backup()
    say("Keep a copy outside this laptop as well (OneDrive / pen drive): set backup_copy_to in dtc_settings.ini to do it automatically.")


def cmd_update(args) -> None:
    need_stopped()
    BACKUPS.mkdir(exist_ok=True)
    cfg()
    start_after = "--start" in args
    no_browser = "--no-browser" in args
    zip_arg = next((arg for arg in args if arg not in ("--start", "--no-browser")), None)
    old_app = ensure_data()
    v = read_version()
    if not old_app and v.get("migrated_from") and not v.get("installed") and is_app(Path(v["migrated_from"])):
        old_app = Path(v["migrated_from"])                         # data moved out earlier, the update did not finish then
    # an update is a software update: a full backup only with auto_backup = yes (make your own: Admin -> Backups or
    # DTC_Backup.bat). The update adds the new version's rows to your master data, so that (small) is always copied first.
    # (after the libraries are installed: copying from PostgreSQL needs them, also when the venv folder was deleted)
    before = None
    src, info = choose_zip(zip_arg)

    staging = Path(tempfile.mkdtemp(prefix=f"{STAGING.name}_", dir=BASE))
    with zipfile.ZipFile(src) as z:
        root = zip_root(z)
        say(f"Unpacking {src.name} ...")
        z.extractall(staging)
    new_app = staging / root.rstrip("/") if root else staging

    try:
        ensure_venv()
        pip_install(new_app)
        smoke_test(new_app)
        if (DATA / "master_data").exists():
            before = backup("dtc-before-update", app=new_app) if auto_backup() else \
                backup("dtc-before-update-master-data", ("master_data",), app=new_app)
    except KitError:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    # the swap: old app folder(s) to DTC_Old, the new one in place
    t = stamp()
    current, retired = app_dir(), []
    for d in [current] + ([old_app] if old_app and old_app.resolve() != current.resolve() else []):
        if d.exists():
            dest = OLD / f"{d.name}-{t}"
            move(d, dest)
            retired.append(dest)
            if d.parent != BASE and not any(d.parent.iterdir()):
                d.parent.rmdir()                                   # the empty outer folder of a double-unzipped ZIP
    move(new_app, current)
    shutil.rmtree(staging, ignore_errors=True)
    keep_gpu_settings()
    if staging.exists():
        say(f"NOTE: {staging.name} could not be deleted (OneDrive or an antivirus holds a file in it): DTC_Cleanup.bat removes it later.")

    # master data: yours + the new version's new rows
    log_dir = DATA / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    report = ""
    if not (DATA / "master_data" / "costing_db.sqlite").exists():
        shutil.copytree(current / "master_data", DATA / "master_data", dirs_exist_ok=True)
        report = "Fresh install: the example master data of this version was copied to DTC_Data\\master_data."
    elif (current / "backend" / "app" / "upgrade_tools.py").exists():
        say("Merging the new version's master data into yours ...")
        r = subprocess.run([str(venv_python()), "-m", "backend.app.upgrade_tools", "merge", "--mine", str(DATA / "master_data"),
                            "--new", str(current / "master_data")], cwd=current, env=app_env(), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise KitError("Merging the master data failed; your master data was not changed. Run DTC_Rollback.bat to go back, "
                           "and send this message:\n" + (r.stderr or r.stdout).strip()[-1500:])
        report = r.stdout.strip()
    else:
        report = "This version has no master-data merge tool: your master data was kept as it is."
    kit = set(KIT_FILES) | {f.name for f in (current / "windows").glob("DTC_*.bat")}     # a new .bat of a new version comes too
    for name in sorted(kit):                                        # the kit updates itself
        f = current / "windows" / name
        if f.exists() and (not (BASE / name).exists() or (BASE / name).read_bytes() != f.read_bytes()):
            shutil.copy2(f, BASE / name)
    for f in sorted(OLD.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)[3:] if OLD.exists() else []:
        shutil.rmtree(f, ignore_errors=True)                       # keep the last 3 old versions
    release = (current / "VERSION").read_text(encoding="utf-8").strip() if (current / "VERSION").exists() else ""
    write_version({"installed": datetime.now().isoformat(timespec="seconds"), "release": release, "zip": src.name, "sha256": sha256(src),
                   **info, "previous_app": str(retired[0]) if retired else "", "backup_before_update": str(before or "")})
    log = log_dir / f"update-{t}.txt"
    log.write_text(f"Update {t} from {src}\n{json.dumps(info)}\nBackup before the update: {before}\n\n{report}\n", encoding="utf-8")
    say("")
    say(report)
    say("")
    say(f"UPDATE DONE. Report: {log}")
    if before:
        what = "Your data" if auto_backup() else "Your master data"
        say(f"{what} before the update is in {before}. Something wrong? DTC_Rollback.bat puts the old version and that back.")
    if start_after:
        cmd_start(["--no-browser"] if no_browser else [])
    elif yes("Start the app now?"):
        cmd_start([])


def cmd_update_wait(_args) -> None:
    deadline = time.monotonic() + 120
    while running():
        if time.monotonic() >= deadline:
            raise KitError("The app did not stop after the update request. Start DTC_Update.bat after closing it.")
        time.sleep(0.5)
    try:
        cmd_update(["download", "--start", "--no-browser"])
    except KitError:
        if is_app(app_dir()) and not running():
            say("The update did not complete; restarting the installed app.")
            cmd_start(["--no-browser"])
        raise


def cmd_start(args) -> None:
    no_browser = "--no-browser" in args
    app = app_dir()
    if not is_app(app) or not venv_python().exists() or not (DATA / "master_data").exists():
        raise KitError("The app is not installed in this folder yet: run DTC_Update.bat first.")
    keep_gpu_settings()
    url = f"http://127.0.0.1:{port()}"
    if running():
        say(f"The app is already running: opening {url}")
        if not no_browser:
            webbrowser.open(url)
        return
    wait_for_pg()
    days = float(cfg().get("auto_backup_days") or 0) if auto_backup() else 0     # default: no automatic backup
    last = backup_list()
    if days and (not last or datetime.fromtimestamp(last[0].stat().st_mtime) < datetime.now() - timedelta(days=days)):
        say("Daily backup ...")
        try:
            backup("dtc-auto")
        except KitError as exc:
            say(f"WARNING: {exc}")

    def open_when_ready():
        for _ in range(120):
            if running():
                webbrowser.open(url)
                return
            time.sleep(1)
    if not no_browser:
        threading.Thread(target=open_when_ready, daemon=True).start()
    v = read_version()
    say(f"Design to Cost {v.get('commit', '')} {v.get('installed', '')[:10]} | data: {DATA}")
    say(f"Running on {url}  -  keep this window open; close it (or press Ctrl+C) to stop the app.")
    quick_edit_off()
    say(f"Messages of the app are also kept in {DATA / 'logs'}\\server-<date>.txt")
    try:
        subprocess.run([str(venv_python()), "-m", "backend.app.server_runner"],
                       cwd=app, env=app_env())
    except KeyboardInterrupt:
        pass


def cmd_restore(args) -> None:
    need_stopped()
    if args:
        archive = Path(args[0].strip('"'))
    else:
        items = backup_list()[:15]
        if not items:
            raise KitError(f"No backups in {BACKUPS}. To restore a backup from elsewhere, copy the ZIP into that folder first.")
        say("Backups (newest first):")
        for i, f in enumerate(items, 1):
            say(f"  {i:2} = {f.name}   {datetime.fromtimestamp(f.stat().st_mtime):%d %b %Y %H:%M}   {f.stat().st_size / 1e6:.1f} MB")
        a = ask("Number of the backup to put back (or the full path of a ZIP; Enter = cancel):", "")
        if not a:
            say("Cancelled.")
            return
        archive = items[int(a) - 1] if a.isdigit() and 1 <= int(a) <= len(items) else Path(a.strip('"'))
    a = ask("Restore everything (1), only projects + CAD files (2), or only master data (3)? [1]", "1")
    only = {"2": ("data", "storage"), "3": ("master_data",)}.get(a, PARTS)
    if not yes(f"Put {archive.name} back ({', '.join(only)})? What is there now is backed up first.", False):
        say("Cancelled.")
        return
    older_ok = []
    for part in older_parts(archive, only) if zipfile.is_zipfile(archive) else []:
        say(f"This backup does not hold the {WHAT[part]} of PostgreSQL, only an older file (it can be out of date).")
        if yes(f"Replace your live {WHAT[part]} on PostgreSQL with those older ones?", False):
            older_ok.append(part)
    safety = restore(archive, only, older_ok=tuple(older_ok))
    say(f"RESTORED. What was there before is in {safety}" if safety else "RESTORED.")


def pg_admin(action: str, who: dict) -> dict:
    """backend/app/pg_setup.py with the PostgreSQL user the person typed; the password goes through the environment only."""
    r = subprocess.run([str(venv_python()), "-m", "backend.app.pg_setup", action], cwd=app_dir(),
                       env={**os.environ, "PYTHONUTF8": "1", "DTC_PG_ADMIN": json.dumps(who)}, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": "the setup tool gave no answer"}


def move_rates() -> bool:
    """Step 1 of the move: the rates and master data onto PostgreSQL. The address is kept only when every row was compared.
    Before 27 Dec 2026 the kit had no such step: DTC_Move_Projects.bat stopped with "move them first"."""
    if not (app_dir() / "backend" / "app" / "pg_setup.py").exists() or not venv_python().exists():
        raise KitError("The installed app has no tool to set PostgreSQL up. Run DTC_Update.bat, then try again.")
    file = DATA / "master_data" / COSTING_FILE
    if not file.exists():
        raise KitError(f"There is no rates file to move ({file}).")
    say("STEP 1 of 2: your rates and master data go to PostgreSQL first (your projects follow in step 2).")
    host = ask("Computer PostgreSQL runs on (Enter = this laptop):", "127.0.0.1")
    port_ = ask("Its port (Enter = 5432):", "5432")
    try:
        socket.create_connection((host, int(port_)), 5).close()
    except (OSError, ValueError):
        raise KitError(f"No PostgreSQL answers at {host}, port {port_}. Nothing was changed.\n"
                       "- Is it installed? If not: get the Windows installer from https://www.postgresql.org/download/windows/ , install it, and "
                       "remember the password you choose for the user postgres.\n"
                       "- Is it installed already? Open the Windows app 'Services' and start the service whose name begins with postgresql.\n"
                       "Then run DTC_Move_Projects.bat again.") from None
    user = ask("PostgreSQL user (Enter = postgres):", "postgres")
    for left in (2, 1, 0):
        who = {"host": host, "port": port_, "user": user, "password": ask_hidden(f"Password of {user} (it does not show while you type; it is not saved):")}
        got = pg_admin("state", who)
        if got.get("error") != "PASSWORD":
            break
        say("PostgreSQL did not accept this password." + (" Try again." if left else ""))
    if got.get("error"):
        raise KitError("PostgreSQL did not accept the password. Nothing was changed." if got["error"] == "PASSWORD" else
                       f"PostgreSQL could not be used: {got['error']}\nNothing was changed.")
    if got["tables"]:
        say(f"There is a database {got['name']} with data on this PostgreSQL already (from an earlier move or another installation).")
        if not yes("Replace the rates and master data in it with those of this laptop?", False):
            say("Nothing was changed.")
            return False
    elif not yes("Move the rates and master data to PostgreSQL now?", True):
        say("Nothing was changed.")
        return False
    backup("dtc-before-rates-move", ("master_data",))
    new = pg_admin("create", who)
    if new.get("error"):
        raise KitError(f"The database could not be made: {new['error']}\nYour rates are still in the file.")
    say("Copying the rates and master data, then comparing every row ...")
    pg_copy("to-pg", file, url=new["url"])
    key = DATA / "keys" / "costing_database_url"
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text(new["url"] + "\n", encoding="utf-8")
    say("Rates and master data: moved, every row compared, the same. The file stays where it is, unchanged.")
    return True


def rates_back() -> None:
    """The rates and master data from PostgreSQL into the file again."""
    file, key = DATA / "master_data" / COSTING_FILE, DATA / "keys" / "costing_database_url"
    new = file.with_name("costing_db-from-postgresql.sqlite")
    pg_copy("to-file", new)
    if file.exists():
        old = file.with_name(f"costing_db-before-{stamp()}.sqlite")
        file.replace(old)
        say(f"The older rates file is kept as {old.name}.")
    new.replace(file)
    key.unlink()
    say("Your rates and master data are in the file again.")


def cmd_move_projects(_args) -> None:
    """The rates and the projects from the files onto a PostgreSQL server, or back into the files."""
    need_stopped()
    if not is_app(app_dir()):
        raise KitError("The app is not installed in this folder yet: run DTC_Update.bat first.")
    if not pg_url():
        projects_address()                              # projects there but the address lost: says so, and stops
        if not move_rates():
            return
        say("")
        say("STEP 2 of 2: your projects.")
    wait_for_pg(10)
    file = DATA / "data" / PROJECTS_FILE
    if projects_switch().exists():
        say("Your projects are on PostgreSQL now.")
        if not yes("Move them back into the file on this laptop?", False):
            say("Nothing was changed.")
            return
        new = file.with_name("projects-from-postgresql.sqlite")
        new.parent.mkdir(parents=True, exist_ok=True)
        say(projects_copy("to-file", new))
        if file.exists():
            old = file.with_name(f"projects-before-{stamp()}.sqlite")
            file.replace(old)
            say(f"The older file is kept as {old.name}.")
        new.replace(file)
        projects_switch().unlink()
        say("Your projects are in the file again.")
        if (DATA / "keys" / "costing_database_url").exists() and yes("Move the rates and master data back into the file too?", False):
            rates_back()
        say("DONE. Start the app with DTC_Start.bat.")
        return
    if not file.exists():
        raise KitError(f"There is no projects file to move ({file}).")
    say("Checking your projects file (nothing is changed) ...")
    say(projects_copy("check-file", file))
    say("CAD files stay in their folder. Your projects file stays where it is, unchanged.")
    if not yes("Move the projects to PostgreSQL now?", True):
        say("Nothing was changed.")
        return
    backup("dtc-before-projects-move", ("data",))
    try:
        report = projects_copy("to-pg", file)
    except KitError as exc:
        if "projects on PostgreSQL already" not in str(exc):
            raise
        say("There are projects on PostgreSQL already (from an earlier move).")
        if not yes("Replace them with the projects of your file?", False):
            say("Nothing was changed.")
            return
        report = projects_copy("to-pg", file, "--replace")
    say(report)
    projects_switch().write_text("The projects are on the PostgreSQL server of costing_database_url (schema projects).\n"
                                 "Do not delete this file: DTC_Move_Projects.bat moves them back.\n", encoding="utf-8")
    say("DONE. Your projects are on PostgreSQL. Start the app with DTC_Start.bat, and see Admin -> About: Projects database.")


def cmd_rollback(_args) -> None:
    need_stopped()
    v = read_version()
    prev, data_zip = Path(v.get("previous_app") or "-"), Path(v.get("backup_before_update") or "-")
    if not is_app(prev):
        raise KitError("There is no previous version to go back to (DTC_Old has none recorded).")
    say(f"Back to the version in {prev}")
    in_zip = set()
    if data_zip.exists() and zipfile.is_zipfile(data_zip):
        with zipfile.ZipFile(data_zip) as z:
            in_zip = {n.split("/", 1)[0] for n in z.namelist()} & set(PARTS)
    if in_zip >= {"data"}:
        say(f"with the data of the moment before the update: {data_zip}")
        say("Projects you changed AFTER the update are then in the safety backup only.")
    elif in_zip:
        say(f"with the master data of the moment before the update: {data_zip}")
        say("Your projects and CAD files stay as they are.")
    else:
        say("(no backup of before the update found: your data stays as it is)")
    if not yes("Go back?", False):
        say("Cancelled.")
        return
    app, newer = app_dir(), None
    if pg_url() and in_zip & {"master_data", "data"}:            # PostgreSQL must answer before anything is moved
        BACKUPS.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".check-", dir=BACKUPS) as tmp:
            try:
                pg_copy("to-file", Path(tmp) / COSTING_FILE)
            except NoTables:
                pass
    if app.exists():
        newer = OLD / f"{app.name}-rolled-back-{stamp()}"
        move(app, newer)
    move(prev, app)
    if data_zip.exists():
        restore(data_zip, app=newer)                            # the newer version's copy tool: an old version may have none
    write_version({**v, "installed": datetime.now().isoformat(timespec="seconds"), "previous_app": "", "rolled_back_from": v.get("commit", v.get("zip", ""))})
    say("ROLLED BACK. Start the app with DTC_Start.bat.")


def cmd_status(_args) -> None:
    v = read_version()
    last = backup_list()
    say(f"Base folder:    {BASE}")
    say(f"App:            {app_dir()} {'(installed)' if is_app(app_dir()) else '(NOT installed)'}")
    say(f"Version:        {v.get('release') or '-'} ({v.get('commit') or v.get('zip', '-')})  installed {v.get('installed', '-')}")
    say(f"Your data:      {DATA}")
    say(f"Rates:          {'on PostgreSQL (DTC_Backup.bat copies them into the backup)' if pg_url() else 'file in DTC_Data'}")
    say(f"Projects:       {'on PostgreSQL' if projects_switch().exists() else 'file in DTC_Data'}")
    say(f"CAD files:      {storage_dir()}")
    say(f"Backups:        {BACKUPS}  ({len(last)}; last {last[0].name if last else 'none'})")
    say(f"Backup copy to: {cfg().get('backup_copy_to') or '(not set)'}")
    say(f"Address:        http://127.0.0.1:{port()} ({'running' if running() else 'not running'})")


# ---------- cleanup ----------

def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    n = 0
    for f in p.rglob("*"):
        try:
            n += f.stat().st_size if f.is_file() else 0
        except OSError:
            pass
    return n


def _remove(p: Path) -> bool:
    """Delete a file or folder; read-only files (git, OneDrive) are made writable first. True when it is gone."""
    def again(func, path, *_):
        try:
            os.chmod(path, 0o700)
            func(path)
        except OSError:
            pass
    try:
        if p.is_dir():
            if sys.version_info >= (3, 12):
                shutil.rmtree(p, onexc=again)
            else:
                shutil.rmtree(p, onerror=again)
        else:
            p.unlink(missing_ok=True)
    except OSError:
        pass
    return not p.exists()


def _holds_data(app: Path) -> bool:
    """An app copy with projects or CAD files inside (the layout before DTC_Data): never deleted by the cleanup."""
    if (app / "data" / "projects.sqlite").exists():
        return True
    files = app / "storage" / "files"
    return files.exists() and any(f.is_file() for f in files.rglob("*"))


def leftovers() -> tuple[list[tuple[Path, str]], list[str]]:
    """What the cleanup may delete: (path, why) and notes on what it keeps. DTC_Data, the newest backups, venv, the app, the kit
    files and an app copy holding data are never in the list."""
    out, keep = [], []
    current = app_dir().resolve()
    for d in sorted(BASE.iterdir()):
        if not d.is_dir() or d.name in MANAGED - {STAGING.name}:
            continue
        if d.name.startswith(STAGING.name):
            out.append((d, "unpacked new version an update left behind"))
        elif d.name == "__pycache__":
            out.append((d, "Python cache, made again when needed"))
        elif d.resolve() != current:
            apps = [d] if is_app(d) else ([s for s in d.iterdir() if s.is_dir() and is_app(s)] if os.access(d, os.R_OK) else [])
            if not apps:
                continue
            if any(_holds_data(a) for a in apps):
                keep.append(f"{d.name}: an app copy WITH projects / CAD files inside - kept (move its data first if you need it)")
            else:
                out.append((d, "extra copy of the app, not used - your data is in DTC_Data"))
    zips = sorted(DOWNLOADS.glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True) if DOWNLOADS.exists() else []
    out += [(z, "old version ZIP (the newest one is kept)") for z in zips[1:]]
    out += [(z, f"old backup (the {keep_backups()} newest are kept, with the newest full one)") for z in to_prune(backup_list(), keep_backups())]
    prev = (read_version().get("previous_app") or "").strip()
    for d in sorted(OLD.iterdir()) if OLD.exists() else []:
        if prev and d.resolve() == Path(prev).resolve():
            keep.append(f"DTC_Old\\{d.name}: the version DTC_Rollback.bat goes back to - kept")
        else:
            out.append((d, "old app version, not needed for rollback"))
    return out, keep


def cmd_cleanup(args) -> None:
    need_stopped()
    if not (DATA / "master_data" / "costing_db.sqlite").exists():
        raise KitError(f"{DATA} has no master data yet: run DTC_Update.bat once first (it moves your data there), then the cleanup.")
    items, keep = leftovers()
    for k in keep:
        say(f"  keep    {k}")
    if not items:
        say("Nothing to clean: no leftover folders.")
        return
    sizes = {p: _size(p) for p, _ in items}
    for p, why in items:
        say(f"  delete  {p.relative_to(BASE)}   {sizes[p] / 1e6:,.0f} MB   ({why})")
    total = sum(sizes.values())
    say(f"Together {total / 1e9:.2f} GB. DTC_Data (your data), the newest backups, venv, the app and the kit files are not touched.")
    if "--yes" not in args and not yes("Delete these?", False):
        say("Cancelled.")
        return
    failed = [p for p, _ in items if not _remove(p)]
    freed = total - sum(_size(p) for p in failed if p.exists())
    say(f"CLEANED: {freed / 1e9:.2f} GB freed (deleted directly, not moved to the Recycle Bin).")
    if failed:
        say("Could not delete (a file is in use - OneDrive syncing, an Explorer window or an antivirus):")
        for p in failed:
            say(f"  {p}")
        say("Pause OneDrive (or restart the PC) and run DTC_Cleanup.bat again.")


def cmd_reset_password(args) -> None:
    """A forgotten password (also the admin's): set a new one from this PC. Only someone at this PC can do it."""
    app = app_dir()
    if not is_app(app) or not venv_python().exists():
        raise KitError("The app is not installed in this folder yet: run DTC_Update.bat first.")
    user = args[0] if args else ask("User name whose password to reset", "admin")
    r = subprocess.run([str(venv_python()), "-m", "backend.app.server_tools", "reset-password", user], cwd=app, env=app_env())
    if r.returncode:
        raise KitError("The password was not changed.")


def cmd_fea(_args) -> None:
    """Strength check (stage 45): Gmsh into the app's Python environment; CalculiX (ccx.exe) is placed by you in DTC_Data\\tools\\calculix."""
    ensure_venv()
    app = app_dir()
    req = app / "requirements-fea.txt"
    say("Installing Gmsh into the app's Python environment ...")
    what = ["-r", str(req)] if req.exists() else ["gmsh"]
    r = subprocess.run([str(venv_python()), "-m", "pip", "install", "--disable-pip-version-check", *what], cwd=app)
    if r.returncode != 0:
        raise KitError("Installing Gmsh failed (see the messages above): check the internet / proxy and run DTC_Install_FEA.bat again.")
    folder = DATA / "tools" / "calculix"
    folder.mkdir(parents=True, exist_ok=True)
    hits = sorted(folder.rglob("ccx*.exe"), key=lambda h: (0 if "static" in h.name.lower() else 1, str(h)))   # static build first
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)     # a missing .dll: no "System Error" box
        except Exception:
            pass

    def runs(p: Path) -> bool:
        try:
            r = subprocess.run([str(p), "-v"], capture_output=True, text=True, timeout=30)
            return "version" in (r.stdout + r.stderr).lower()
        except (OSError, subprocess.SubprocessError):
            return False
    good = next((h for h in hits if runs(h)), None)
    for h in hits:
        if h != good and not runs(h):
            say(f"Not used (does not start, a .dll is missing): {h}")
    if good:
        say(f"CalculiX found: {good}")
        say("The strength check is ready: restart the app (DTC_Start.bat) and open Tool design → Strength check.")
    elif hits:
        say("CalculiX was found but none of these starts (a .dll is missing). Use the static build (ccx_static.exe) of the")
        say(f"CalculiX Windows download in {folder}.")
    else:
        say(f"Gmsh is installed. CalculiX is still missing: download the Windows build of CalculiX (ccx) from the official CalculiX")
        say(f"site and copy ccx.exe (with the .dll files next to it) into {folder} - then restart the app.")


def cmd_country_rates(args) -> None:
    """Country rate book (stage 51): one Excel per country, 24 months of market data with sources, into DTC_Data\\country_rates."""
    app = app_dir()
    if not is_app(app) or not venv_python().exists():
        raise KitError("The app is not installed in this folder yet: run DTC_Update.bat first.")
    out = DATA / "country_rates"
    say(f"Downloading the official sources, writing this month's approved rates and building the workbooks into {out} ...")
    r = subprocess.run([str(venv_python()), "-m", "backend.app.auto_rates", "--out", str(out), *args], cwd=app, env=app_env())
    if r.returncode:
        raise KitError("The country rate book was not built (see the messages above).")
    say(f"Done: open the folder {out}")


COMMANDS = {"country-rates": cmd_country_rates, "fea": cmd_fea, "reset-password": cmd_reset_password, "start": cmd_start, "update": cmd_update, "update-wait": cmd_update_wait,
            "backup": cmd_backup, "restore": cmd_restore, "rollback": cmd_rollback, "status": cmd_status, "cleanup": cmd_cleanup,
            "move-projects": cmd_move_projects}


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in COMMANDS:
        say(__doc__)
        return 2
    if is_app(BASE):
        say("dtc_manager.py must be in the folder ABOVE the app folder, not inside it. Copy the files of the windows folder one level up.")
        return 2
    try:
        COMMANDS[argv[0]](argv[1:])
    except KitError as exc:
        say("")
        say(f"STOPPED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
