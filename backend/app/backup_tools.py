"""Backup, restore and safe update (standard library only; run from the project folder).

    python backup.py                       zip master_data/, data/ and the CAD storage folder into backups/dtc-backup-<time>.zip
    python backup.py --restore latest      put a backup back (a safety backup of what is there now is made first)
    python backup.py --restore FILE --only data,storage
    python update.py                       backup, then git pull; master_data/ edited by you is never overwritten silently
    python update.py --keep-mine | --take-new     what to do when you AND the new version both changed master_data/

Project data lives in data/ (SQLite) and the storage folder. Projects and costing tables that are on PostgreSQL are copied into
the backup as the same SQLite files, and a restore puts them back on PostgreSQL.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKUPS = "backups"
PARTS = ("master_data", "data", "storage")


class BackupError(Exception):
    pass


def storage_dir(root: Path = ROOT) -> Path:
    """The CAD storage folder: Register settings → storage_folder / DTC_STORAGE_FOLDER, else root/storage."""
    try:
        sys.path.insert(0, str(root))
        from backend.app import register_setup
        p = register_setup.storage_root()
        return p if p.is_absolute() else root / p
    except Exception:
        return root / "storage"


def locations(root: Path = ROOT) -> dict[str, Path]:
    """Where the three parts live. The Windows kit (DTC_Start.bat) keeps them outside the app folder through
    COSTING_DB_PATH / MASTER_DATA_PATH, DATABASE_URL (sqlite) and DTC_STORAGE_FOLDER."""
    md = os.environ.get("COSTING_DB_PATH") or os.environ.get("MASTER_DATA_PATH")
    url = os.environ.get("DATABASE_URL", "")
    return {"master_data": Path(md).parent if md else root / "master_data",
            "data": Path(url.removeprefix("sqlite:///")).parent if url.startswith("sqlite:///") else
            Path(os.environ["DTC_DATA_FOLDER"]) / "data" if url and os.environ.get("DTC_DATA_FOLDER") else root / "data",
            "storage": storage_dir(root)}


def backups_dir(root: Path = ROOT) -> Path:
    return Path(os.environ["DTC_BACKUP_FOLDER"]) if os.environ.get("DTC_BACKUP_FOLDER") else root / BACKUPS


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


def prune(folder: Path, protect: Path | None = None) -> None:
    """Only the newest backups stay (DTC_KEEP_BACKUPS, set by the Windows kit from dtc_settings.ini; not set = keep all)."""
    keep = os.environ.get("DTC_KEEP_BACKUPS", "").strip()
    if not keep.isdigit():
        return
    for f in to_prune(list(folder.glob("*.zip")), int(keep)):
        if protect and f.resolve() == protect.resolve():
            continue
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass                                    # in use (a download, OneDrive): next time


def make_backup(root: Path = ROOT, label: str = "dtc-backup", protect: Path | None = None) -> Path:
    out_dir = backups_dir(root)
    out_dir.mkdir(exist_ok=True)
    target = out_dir / f"{label}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
    # written as .part and named .zip only when it is whole: an unfinished backup showed in the list as a small ZIP
    tmp = target.with_suffix(".part")
    manifest = {"created": datetime.now().isoformat(timespec="seconds"), "parts": {}}
    pg_file = projects_file = None
    try:
        pg_file = _costing_export(out_dir)          # R6-4b: the costing tables on PostgreSQL, as a file in the backup
        projects_file = _projects_export(out_dir)   # the projects on PostgreSQL, the same way
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for part, folder in locations(root).items():
                n = 0
                cache = (folder / "kept").resolve()          # the app's re-buildable cache: not needed in a backup
                if folder.exists():
                    for f in sorted(folder.rglob("*")):
                        if pg_file and part == "master_data" and f.name == "costing_db.sqlite" and f.parent == folder:
                            continue                     # the server's tables replace the (unused) file
                        if projects_file and part == "data" and f.name == "projects.sqlite" and f.parent == folder:
                            continue
                        if part == "storage" and cache in f.resolve().parents:
                            continue
                        if f.is_file() and out_dir.resolve() not in f.resolve().parents:      # never zip the backups themselves
                            z.write(f, f"{part}/{f.relative_to(folder).as_posix()}")
                            n += 1
                if pg_file and part == "master_data":
                    z.write(pg_file, "master_data/costing_db.sqlite")
                    n += 1
                    manifest["costing_db"] = "PostgreSQL: " + _costing_where() + " (exported into master_data/costing_db.sqlite)"
                if projects_file and part == "data":
                    z.write(projects_file, "data/projects.sqlite")
                    n += 1
                    manifest["projects_db"] = "PostgreSQL (copied into data/projects.sqlite)"
                manifest["parts"][part] = {"files": n, "from": str(folder)}
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
        for f in (pg_file, projects_file):
            if f:
                f.unlink(missing_ok=True)
    prune(out_dir, protect)
    return target


def _projects_export(out_dir: Path) -> Path | None:
    from . import projects_db
    if not projects_db.is_pg():
        return None
    from . import projects_copy
    f = out_dir / f".projects-export-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.sqlite"
    try:
        projects_copy.to_file(projects_db.database_url(), f)
    except projects_copy.NoTables:
        return None                      # nothing there yet (a new server): there is nothing to save, and a restore must go on
    except projects_copy.CopyError as exc:
        raise BackupError(f"The projects on PostgreSQL could not be copied for the backup: {exc}") from None
    return f


def _costing_where() -> str:
    from . import costing_db
    return costing_db.where()


def _costing_export(out_dir: Path) -> Path | None:
    """With the costing database on PostgreSQL: its tables copied into a temporary SQLite file (else None)."""
    from . import costing_db
    if not costing_db.is_pg():
        return None
    from . import costing_copy
    f = out_dir / f".costing-export-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.sqlite"
    rep = costing_copy.to_sqlite(costing_db._pg_url(), costing_db.schema(), f)
    if not rep["check"]["ok"]:
        raise BackupError("The costing tables on PostgreSQL could not be copied whole for the backup: " + json.dumps(rep["check"]))
    return f


def latest(root: Path = ROOT) -> Path:
    files = sorted(backups_dir(root).glob("*.zip"), key=lambda f: f.stat().st_mtime) if backups_dir(root).exists() else []
    if not files:
        raise BackupError("There is no backup in the backups folder yet. Run: python backup.py")
    return files[-1]


def restore(archive: Path, root: Path = ROOT, only: tuple[str, ...] = PARTS) -> dict:
    """Put (part of) a backup back. What is there now is zipped first as dtc-before-restore-*.zip."""
    bad = [p for p in only if p not in PARTS]
    if bad:
        raise BackupError(f"--only takes {', '.join(PARTS)} (got '{bad[0]}').")
    if not archive.exists():
        raise BackupError(f"Backup file not found: {archive}")
    safety = make_backup(root, "dtc-before-restore", protect=archive)
    from . import projects_db
    projects_pg = projects_db.is_pg()
    loc = locations(root)
    done = {}
    with zipfile.ZipFile(archive) as z:
        for part in only:
            names = [n for n in z.namelist() if n.startswith(part + "/") and not n.endswith("/")]
            if not names:
                done[part] = 0
                continue
            folder = loc[part].resolve()
            if projects_pg and part == "data" and "data/projects.sqlite" in names:
                _projects_back(z, safety.parent)                     # onto the server; the unused file here is left alone
                names.remove("data/projects.sqlite")
            elif folder.exists():
                shutil.rmtree(folder)
            for n in names:
                dest = (folder / n[len(part) + 1:]).resolve()
                if folder not in dest.parents:                       # never write outside the target folder
                    raise BackupError(f"The backup contains an unsafe path: {n}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(n))
            done[part] = len(names) + (1 if projects_pg and part == "data" else 0)
    out = {"restored": done, "safety_backup": str(safety)}
    from . import costing_db
    if costing_db.is_pg() and done.get("master_data") and (loc["master_data"] / "costing_db.sqlite").exists():
        from . import costing_copy          # R6-4b: the costing tables go back onto the server
        rep = costing_copy.to_pg(loc["master_data"] / "costing_db.sqlite", costing_db._pg_url(), costing_db.schema())
        out["costing_db"] = {"to": costing_db.where(), "check_ok": rep["check"]["ok"]}
    return out


def _projects_back(z: zipfile.ZipFile, work: Path) -> None:
    import tempfile

    from . import projects_copy, projects_db
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=work) as tmp:
        f = Path(tmp) / "projects.sqlite"
        f.write_bytes(z.read("data/projects.sqlite"))
        try:
            projects_copy.to_pg(f, projects_db.database_url(), replace=True)
        except projects_copy.CopyError as exc:
            raise BackupError(f"The projects could not be put back on PostgreSQL (nothing was changed there): {exc}") from None


# ---------- update ----------

def _git(root: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise BackupError(f"git {' '.join(args)} failed: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout.rstrip("\n")


def update(root: Path = ROOT, mode: str = "ask") -> dict:
    """Backup, then pull. mode: ask (stop if both sides changed master_data/), keep-mine, take-new."""
    if not (root / ".git").exists():
        raise BackupError("This folder is not a git clone (it came from a ZIP). On Windows use DTC_Update.bat from the update kit "
                          "(README: Install and update on Windows): it backs up, installs the new ZIP and merges your master data.")
    backup = make_backup(root, "dtc-before-update")
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    _git(root, "fetch", "origin", branch)
    mine = bool(_git(root, "status", "--porcelain", "--", "master_data").strip())
    theirs = bool(_git(root, "diff", "--name-only", "HEAD", f"origin/{branch}", "--", "master_data").strip())
    other = [l for l in _git(root, "status", "--porcelain").splitlines() if not l[3:].startswith(("master_data", BACKUPS))]
    if other:
        raise BackupError("Other files in this folder were changed (" + ", ".join(l[3:] for l in other[:5]) + "). Commit or undo them first; your backup is " + str(backup))
    keep = None
    if mine and theirs:
        if mode == "ask":
            raise BackupError("You changed master_data/ AND the new version changes it too (new example rows, formulas or machines). Nothing was changed. "
                              f"Your backup: {backup}. Choose: --keep-mine (keep your master data; new example rows will be missing) or --take-new "
                              "(use the new master data; your own edits stay only in the backup). Best: send me the backup and I merge the new rows into your file.")
        if mode == "keep-mine":
            keep = {f: f.read_bytes() for f in (root / "master_data").rglob("*") if f.is_file()}
        _git(root, "checkout", "--", "master_data")                 # the pull may now take the new files
    _git(root, "pull", "--ff-only", "origin", branch)
    for f, data in (keep or {}).items():
        f.write_bytes(data)
    state = ("kept yours" if keep else "new version (yours is in the backup)" if mine and theirs else "kept yours" if mine else "unchanged by you")
    return {"backup": str(backup), "master_data": state, "new_master_data_in_update": theirs,
            "next": "pip install -r requirements.txt, then restart the app"}


def main(argv=None, root: Path = ROOT, prog: str = "backup") -> int:
    ap = argparse.ArgumentParser(prog=prog)
    if prog == "update":
        g = ap.add_mutually_exclusive_group()
        g.add_argument("--keep-mine", action="store_true")
        g.add_argument("--take-new", action="store_true")
    else:
        ap.add_argument("--restore", metavar="FILE|latest")
        ap.add_argument("--only", default=",".join(PARTS), help="comma list of master_data,data,storage")
    a = ap.parse_args(argv)
    try:
        if prog == "update":
            res = update(root, "keep-mine" if a.keep_mine else "take-new" if a.take_new else "ask")
            print(json.dumps(res, indent=2))
        elif a.restore:
            archive = latest(root) if a.restore == "latest" else Path(a.restore)
            print(json.dumps(restore(archive, root, tuple(x.strip() for x in a.only.split(",") if x.strip())), indent=2))
        else:
            p = make_backup(root)
            print(f"Backup written: {p}  ({p.stat().st_size / 1e6:.1f} MB). Keep a copy outside this folder.")
    except BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
