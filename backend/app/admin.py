"""Admin page: activity log, backups, version and update reports.

User and permission management live in auth.py; this module reads what happened and what is installed.

    activity    every history record (projects, parts, suppliers, users, permissions, master data saves) plus the
                rate approvals of the rate library, newest first, with filters and an Excel export
    backups     the backup ZIPs (backup_tools.backups_dir), make one now, download one
    about       installed version (DTC_Data\\version.json from the Windows kit, else git), the latest update reports
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import and_, select

from . import backup_tools, rates
from . import projects_db as db
from .table_set import HEADER_FILL

ROOT = Path(__file__).resolve().parents[2]
_update_lock = threading.Lock()
_update_process = None


class AdminError(ValueError):
    pass


def _labels(conn, rows) -> dict:
    """(entity, id) -> readable name: project / part / supplier code, user name."""
    want = {}
    for r in rows:
        want.setdefault(r["entity"], set()).add(r["entity_id"])
    out = {}
    for entity, table, col in (("project", db.projects, "code"), ("part", db.parts, "part_code"),
                               ("supplier", db.suppliers, "code"), ("user", db.users, "username"),
                               ("variant", db.variants, "code")):
        ids = want.get(entity)
        if ids:
            for i, v in conn.execute(select(table.c.id, table.c[col]).where(table.c.id.in_(ids))):
                out[(entity, i)] = v
    return out


def _without_hidden(conn, recs) -> list:
    """R6-4a: no history lines of limited projects (and their parts, variants, BOM extracts) the user is not picked for."""
    from . import scope
    hidden = scope.hidden_projects()
    if not hidden:
        return list(recs)
    hid = list(hidden)
    gone = {("project", i) for i in hid}
    for entity, table in (("part", db.parts), ("variant", db.variants), ("bom_extract", db.bom_extracts)):
        gone |= {(entity, i) for i in conn.execute(select(table.c.id).where(table.c.project_id.in_(hid))).scalars()}
    vids = [i for (e, i) in gone if e == "variant"]
    if vids:
        gone |= {("bom", i) for i in conn.execute(select(db.bom_lines.c.id).where(db.bom_lines.c.variant_id.in_(vids))).scalars()}
    return [r for r in recs if (r["entity"], r["entity_id"]) not in gone]


def _summary(action: str, detail) -> str:
    if not isinstance(detail, dict):
        return str(detail or "")
    bits = []
    for k, v in detail.items():
        if isinstance(v, dict) and set(v) >= {"old", "new"}:
            bits.append(f"{k}: {v['old']!s} → {v['new']!s}")
        elif v not in (None, "", [], {}):
            bits.append(f"{k}: {v}")
    return "; ".join(bits)[:600]


def _rate_events(date_from: str, date_to: str) -> list[dict]:
    """Approvals in the rate library (it keeps approved_by / approved_date instead of history records)."""
    with closing(rates._connect()) as con:
        rows = con.execute("SELECT id, category, item, country, month, value, unit, approved_by, approved_date FROM rates "
                           "WHERE status = 'approved' AND approved_date IS NOT NULL AND approved_date != '' "
                           "AND COALESCE(origin, '') != 'seed'").fetchall()        # not the example seed of a fresh install
    out = []
    for r in rows:
        when = str(r["approved_date"])
        if (date_from and when < date_from) or (date_to and when[:10] > date_to):
            continue
        out.append({"id": f"rate-{r['id']}", "at": when, "user": r["approved_by"] or "", "entity": "rate", "entity_id": r["id"],
                    "name": f"{r['category']} / {r['item']}" + (f" · {r['country']}" if r["country"] else ""),
                    "action": "approved", "summary": f"{r['month']}: {r['value']:g} {r['unit'] or ''}".strip(), "detail": {}})
    return out


def activity(entity: str = "", user: str = "", q: str = "", date_from: str = "", date_to: str = "",
             limit: int = 200, offset: int = 0) -> dict:
    h = db.history
    cond = []
    if entity and entity != "rate":
        cond.append(h.c.entity == entity)
    if user:
        cond.append(h.c.user.ilike(f"%{user}%"))
    if date_from:
        cond.append(h.c.at >= datetime.fromisoformat(date_from))
    if date_to:
        cond.append(h.c.at < datetime.fromisoformat(date_to + "T23:59:59"))
    rows = []
    if entity != "rate":
        with db.engine().connect() as conn:
            recs = conn.execute(select(h).where(and_(*cond)) if cond else select(h)).mappings().all()
            recs = _without_hidden(conn, recs)
            names = _labels(conn, recs)
        for r in recs:
            d = r["detail"] or {}
            name = names.get((r["entity"], r["entity_id"])) or (d.get("code") or d.get("username") or d.get("table") or "") \
                if isinstance(d, dict) else ""
            rows.append({"id": r["id"], "at": r["at"].isoformat(timespec="seconds") if r["at"] else "", "user": r["user"] or "",
                         "entity": r["entity"], "entity_id": r["entity_id"], "name": name or "", "action": r["action"],
                         "summary": _summary(r["action"], d), "detail": d})
    if entity in ("", "rate"):
        rows += [e for e in _rate_events(date_from, date_to) if not user or user.lower() in e["user"].lower()]
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in f"{r['name']} {r['action']} {r['summary']} {r['user']}".lower()]
    rows.sort(key=lambda r: (r["at"], r["id"] if isinstance(r["id"], int) else 0), reverse=True)
    return {"total": len(rows), "rows": rows[offset:offset + limit],
            "entities": sorted({"project", "part", "variant", "supplier", "user", "permissions", "master_data", "rate", "bot"} |
                               {r["entity"] for r in rows})}


def activity_excel(**filters) -> bytes:
    res = activity(**filters, limit=100000)
    wb = Workbook()
    ws = wb.active
    ws.title = "Activity log"
    cols = ["When", "Who", "What", "Which", "Action", "Details"]
    ws.append(cols)
    for r in res["rows"]:
        ws.append([r["at"].replace("T", " "), r["user"], r["entity"], r["name"], r["action"], r["summary"]])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEADER_FILL
    for col, w in zip("ABCDEF", (20, 18, 14, 22, 18, 90)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- backups ----------

def backups() -> dict:
    folder = backup_tools.backups_dir()
    files = sorted(folder.glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True) if folder.exists() else []
    return {"folder": str(folder), "keep": os.environ.get("DTC_KEEP_BACKUPS", ""), "locations": {k: str(v) for k, v in backup_tools.locations().items()},
            "backups": [{"name": f.name, "size_mb": round(f.stat().st_size / 1e6, 2),
                         "created": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds")} for f in files]}


def make_backup(label: str = "dtc-admin") -> dict:
    p = backup_tools.make_backup(label=label)
    with db.engine().begin() as conn:
        from . import auth
        auth.log(conn, "backup", 0, "created", {"file": p.name})
    return {"name": p.name, "size_mb": round(p.stat().st_size / 1e6, 2)}


def start_windows_update() -> dict:
    """Start the Windows kit updater after the authenticated request is accepted."""
    global _update_process
    manager_value = os.environ.get("DTC_KIT_MANAGER", "")
    if os.name != "nt" or not manager_value:
        raise AdminError("App-launched updates are available only when this app is running from the Windows kit.")
    manager = Path(manager_value).resolve()
    expected = (ROOT.parent / "dtc_manager.py").resolve()
    if manager != expected or not manager.is_file():
        raise AdminError("The Windows kit updater was not found beside the app.")

    with _update_lock:
        if _update_process is not None and _update_process.poll() is None:
            raise AdminError("An app update is already running.")
        data_value = os.environ.get("DTC_DATA_FOLDER", "").strip()
        if not data_value:
            raise AdminError("The Windows kit data folder is unavailable.")
        data = Path(data_value).resolve()
        if not data.is_dir():
            raise AdminError("The Windows kit data folder is unavailable.")
        logs = data / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        log_path = logs / f"update-request-{datetime.now():%Y%m%d-%H%M%S-%f}.txt"
        try:
            with log_path.open("w", encoding="utf-8") as output:
                _update_process = subprocess.Popen(
                    [sys.executable, str(manager), "update-wait"],
                    cwd=manager.parent,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
        except OSError as exc:
            raise AdminError(f"Could not start the Windows kit updater: {exc}") from exc
        with db.engine().begin() as conn:
            from . import auth
            auth.log(conn, "software", 0, "update_requested", {"log": log_path.name})
        return {"status": "accepted", "message": "Update started. The app will stop, update, and restart automatically."}


def backup_file(name: str) -> Path:
    folder = backup_tools.backups_dir().resolve()
    p = (folder / name).resolve()
    if p.parent != folder or p.suffix.lower() != ".zip" or not p.exists():
        raise AdminError(f"There is no backup '{name}'.")
    return p


# ---------- version and update reports ----------

def about() -> dict:
    data = Path(os.environ["DTC_DATA_FOLDER"]) if os.environ.get("DTC_DATA_FOLDER") else None
    version = {}
    if data and (data / "version.json").exists():
        try:
            version = json.loads((data / "version.json").read_text(encoding="utf-8"))
        except ValueError:
            version = {}
    if not version and (ROOT / ".git").exists():
        r = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h %cs %s"], capture_output=True, text=True)
        if r.returncode == 0:
            version = {"commit": r.stdout.strip(), "source": "git"}
    reports = []
    if data and (data / "logs").exists():
        for f in sorted((data / "logs").glob("*"), key=lambda f: f.stat().st_mtime, reverse=True)[:5]:
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            reports.append({"name": f.name, "text": text[-6000:]})
    from . import auth
    release = (ROOT / "VERSION").read_text(encoding="utf-8").strip() if (ROOT / "VERSION").exists() else ""
    return {"version": version, "release": release, "data_folder": str(data) if data else "", "logins": auth.server_mode(),
            "database": db.where(), "costing_database": _costing_where(), "update_reports": reports}


def _costing_where() -> str:
    from . import costing_db
    return ("PostgreSQL " if costing_db.is_pg() else "SQLite file ") + costing_db.where()
