"""Move the projects database (projects, parts, costs, results, users) between its SQLite file and PostgreSQL, both ways.

    python -m backend.app.projects_copy check-file --file projects.sqlite       is the file ready to be copied?
    python -m backend.app.projects_copy to-pg      --file projects.sqlite [--replace]
    python -m backend.app.projects_copy to-file    --file projects.sqlite

The PostgreSQL address comes from DATABASE_URL (it holds a password: never on the command line). The file is never changed:
the work is done on a temporary copy of it. A copy into PostgreSQL is one transaction (all or nothing), is refused when
there are projects there already (unless --replace), and is read back and compared row by row, value by value, before it
counts. CAD files are not in the database: they stay in the storage folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path

from sqlalchemy import JSON, Boolean, Column, Float, Integer, LargeBinary, MetaData, String, Table, func, null, select, text
from sqlalchemy.engine import Engine, make_url

from . import projects_db as db

BATCH = 500


class CopyError(Exception):
    pass


class NoTables(CopyError):
    pass


def _tables():
    return db.meta.sorted_tables


# ---------- the file: a temporary copy, brought to this version's tables ----------

@contextmanager
def _working_copy(file: Path):
    """-> (path, engine) of a copy of the file with every table and column of this version. The file itself is only read."""
    file = Path(file)
    if not file.is_file():
        raise CopyError(f"The projects file {file} does not exist.")
    with tempfile.TemporaryDirectory(prefix="dtc-projects-") as tmp:
        work = Path(tmp) / "work.sqlite"
        try:
            with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True)) as src, closing(sqlite3.connect(work)) as dst:
                src.backup(dst)
                bad = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if bad != "ok":
                raise CopyError(f"The projects file is damaged: {bad}")
            engine = db.make_engine(f"sqlite:///{work.as_posix()}")
        except sqlite3.DatabaseError as exc:
            raise CopyError(f"{file} is not a readable projects file: {exc}") from None
        try:
            yield work, engine
        finally:
            engine.dispose()


def _look(work: Path) -> dict:
    """What PostgreSQL would refuse or change. fix = small things put right in the copy (listed); stop = needs a person."""
    fix, stop = [], []
    with closing(sqlite3.connect(work)) as c:
        c.create_function("no_nul", 1, lambda v: v.replace("\x00", "") if isinstance(v, str) else v)     # SQLite's replace() cannot
        for t in _tables():
            pk = ", ".join(k.name for k in t.primary_key)

            def rows(where, sql_args=()):
                return c.execute(f"SELECT {pk} FROM {t.name} WHERE {where}", sql_args).fetchall()

            def say(found, what):
                if found:
                    stop.append(f"{t.name}: {what} in {len(found)} row(s), for example {pk} = {', '.join(map(str, found[0]))}")
            for col in t.columns:
                q = f'"{col.name}"'
                kind = col.type
                if isinstance(kind, Boolean):
                    say(rows(f"{q} IS NOT NULL AND (typeof({q}) <> 'integer' OR {q} NOT IN (0, 1))"), f"{col.name} is not yes / no")
                elif isinstance(kind, Integer):
                    say(rows(f"{q} IS NOT NULL AND typeof({q}) <> 'integer'"), f"{col.name} is not a whole number")
                elif isinstance(kind, Float):
                    say(rows(f"{q} IS NOT NULL AND typeof({q}) NOT IN ('integer', 'real')"), f"{col.name} is not a number")
                elif isinstance(kind, String):
                    say(rows(f"typeof({q}) = 'blob'"), f"{col.name} is not text")
                    n = c.execute(f"UPDATE {t.name} SET {q} = no_nul({q}) WHERE instr({q}, char(0)) > 0").rowcount
                    if n:
                        fix.append(f"{t.name}: hidden bad characters removed from {col.name} in {n} row(s)")
                elif not isinstance(kind, LargeBinary) and isinstance(kind, JSON):
                    n = 0
                    for *key, v in c.execute(f"SELECT {pk}, {q} FROM {t.name} WHERE {q} LIKE '%NaN%' OR {q} LIKE '%Infinity%'").fetchall():
                        try:
                            clean = json.dumps(db.no_nan(json.loads(v)))
                        except (ValueError, TypeError):
                            continue                    # not JSON at all: found when the rows are read
                        if clean != json.dumps(json.loads(v)):
                            c.execute(f"UPDATE {t.name} SET {q} = ? WHERE " + " AND ".join(f"{k.name} = ?" for k in t.primary_key), (clean, *key))
                            n += 1
                    if n:
                        fix.append(f"{t.name}: impossible numbers (NaN) in {col.name} made empty in {n} row(s)")
                if col.nullable is False and not col.primary_key:
                    say(rows(f"{q} IS NULL"), f"{col.name} is empty")
        n = c.execute("DELETE FROM sessions WHERE user_id NOT IN (SELECT id FROM users)").rowcount
        if n:
            fix.append(f"sessions: {n} old login record(s) of deleted users left out")
        lost: dict = {}
        for tab, rowid, parent, _ in c.execute("PRAGMA foreign_key_check").fetchall():
            lost.setdefault((tab, parent), []).append(rowid)
        for (tab, parent), ids in lost.items():
            stop.append(f"{tab}: {len(ids)} row(s) belong to a record of '{parent}' that no longer exists, for example row {ids[0]}")
        c.commit()
    return {"fix": fix, "stop": stop}


# ---------- comparing ----------

def _value(v):
    if v is JSON.NULL:
        return ["json null"]
    if isinstance(v, (bytes, bytearray, memoryview)):
        return hashlib.sha256(bytes(v)).hexdigest()
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, (bool, int, str)) or v is None:
        return v
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return str(v)


def _row_hash(row) -> str:
    return hashlib.sha256(json.dumps([_value(v) for v in row]).encode()).hexdigest()


def _is_json(c) -> bool:
    return isinstance(c.type, JSON)


@lru_cache(maxsize=None)
def _writer(t):
    """The table for writing, where an empty JSON value stays what it was: no value (NULL) or the JSON word null. Both read
    as None, but the app's "is empty" searches tell them apart."""
    return Table(t.name, MetaData(), *[Column(c.name, JSON(none_as_null=True) if _is_json(c) else c.type) for c in t.columns])


def _read(conn, t):
    """The table's rows in key order, in batches; a JSON null is given as JSON.NULL, no value as None."""
    js = [i for i, c in enumerate(t.columns) if _is_json(c)]
    res = conn.execute(
        select(*t.columns, *[t.columns[i].is_(null()).label(f"none_{i}") for i in js]).order_by(*t.primary_key),
        execution_options={"yield_per": BATCH})
    n = len(t.columns)
    try:
        for part in res.partitions(BATCH):
            out = []
            for r in part:
                v = list(r[:n])
                for i, no_value in zip(js, r[n:]):
                    if v[i] is None and not no_value:
                        v[i] = JSON.NULL
                out.append(tuple(v))
            yield out
    except (ValueError, TypeError) as exc:          # a date or JSON text that cannot be read
        raise CopyError(f"{t.name}: a value cannot be read ({exc})") from None


def _pour(src, dst, t) -> tuple[int, str]:
    """Copy one table -> (rows, hash of all rows as they were read)."""
    n, h = 0, hashlib.sha256()
    names = [c.name for c in t.columns]
    for part in _read(src, t):
        dst.execute(_writer(t).insert(), [dict(zip(names, r)) for r in part])
        for r in part:
            h.update(_row_hash(r).encode())
        n += len(part)
    return n, h.hexdigest()


def _digest(conn, t) -> tuple[int, str]:
    n, h = 0, hashlib.sha256()
    for part in _read(conn, t):
        for r in part:
            h.update(_row_hash(r).encode())
        n += len(part)
    return n, h.hexdigest()


# ---------- both ways ----------

def _safe(exc: Exception) -> str:
    """The first line of a database message, without a password."""
    line = (str(getattr(exc, "orig", None) or exc).strip().splitlines() or ["no message"])[0]
    return re.sub(r"//([^:@/\s]+):[^@/\s]*@", r"//\1:***@", line)[:400]


def _pg_engine(url: str) -> Engine:
    """Opens the server; makes the schema named in the address (options=-csearch_path=...) when it is not there yet."""
    import psycopg
    if not url.startswith("postgres"):
        raise CopyError("The PostgreSQL address is missing (DATABASE_URL).")
    try:
        u = make_url(url)
        args = {**u.query, **u.translate_connect_args(username="user", database="dbname")}
        with psycopg.connect(**{"connect_timeout": 10, **args}, autocommit=True) as c:
            enc = c.execute("SHOW server_encoding").fetchone()[0]
            if enc != "UTF8":
                raise CopyError(f"The PostgreSQL database stores text as {enc}, it must be UTF8 (₹, Ø and ° would be lost).")
            schema = c.execute("SHOW search_path").fetchone()[0].split(",")[0].strip().strip('"')
            if re.fullmatch(r"\w+", schema):
                c.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        return db.make_engine(url)
    except CopyError:
        raise
    except Exception as exc:  # noqa: BLE001 - every database message is shown in one line, without the password
        raise CopyError(_safe(exc)) from None


def _filled(conn) -> int:
    return sum(conn.execute(select(func.count()).select_from(t)).scalar() for t in _tables())


def look(file: Path) -> dict:
    """Is the file ready? -> {fix, stop, rows, projects, parts}. Nothing is changed."""
    with _working_copy(file) as (work, engine):
        out = _look(work)
        with engine.connect() as c:
            if not out["stop"]:
                try:
                    out["rows"] = sum(_digest(c, t)[0] for t in _tables())
                except CopyError as exc:
                    out["stop"].append(str(exc))
            out["projects"] = c.execute(select(func.count()).select_from(db.projects)).scalar()
            out["parts"] = c.execute(select(func.count()).select_from(db.parts)).scalar()
    return out


def to_pg(file: Path, url: str, replace: bool = False) -> dict:
    """The file onto PostgreSQL. -> {tables: {name: rows}, fix}. Any problem: CopyError, and PostgreSQL is as before."""
    with _working_copy(file) as (work, src):
        seen = _look(work)
        if seen["stop"]:
            raise CopyError("The projects file has problems that must be put right first: " + "; ".join(seen["stop"]))
        pg = _pg_engine(url)
        try:
            with src.connect() as s, pg.begin() as d:
                d.execute(text("LOCK TABLE " + ", ".join(t.name for t in _tables()) + " IN ACCESS EXCLUSIVE MODE"))
                if _filled(d):
                    if not replace:
                        raise CopyError("There are projects on PostgreSQL already.")
                    d.execute(text("TRUNCATE " + ", ".join(t.name for t in _tables())))
                counts = {}
                for t in _tables():
                    counts[t.name], want = _pour(s, d, t)
                    if _digest(d, t) != (counts[t.name], want):
                        raise CopyError(f"{t.name}: the rows on PostgreSQL are not the same as in the file.")
                    if "id" in t.c:                          # the next new row gets the next number
                        d.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), "
                                       f"(SELECT coalesce(max(id), 0) + 1 FROM {t.name}), false)"))
        except CopyError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CopyError(_safe(exc)) from None
        finally:
            pg.dispose()
    return {"tables": counts, "fix": seen["fix"]}


def to_file(url: str, file: Path) -> dict:
    """PostgreSQL into a file (an existing one is replaced only when the copy is whole). The app may be running: everything
    is read as it was at one moment."""
    file = Path(file)
    part = file.with_name(file.name + ".part")
    part.unlink(missing_ok=True)
    pg = _pg_engine(url)
    try:
        with pg.connect().execution_options(isolation_level="REPEATABLE READ") as s:
            if not _filled(s):
                raise NoTables("PostgreSQL holds no projects tables with data.")
            dst = db.make_engine(f"sqlite:///{part.as_posix()}")
            try:
                counts, want = {}, {}
                with dst.begin() as d:
                    for t in _tables():
                        counts[t.name], want[t.name] = _pour(s, d, t)
                with dst.connect() as d:
                    for t in _tables():
                        if _digest(d, t) != (counts[t.name], want[t.name]):
                            raise CopyError(f"{t.name}: the rows in the file are not the same as on PostgreSQL.")
            finally:
                dst.dispose()
        part.replace(file)
    except CopyError:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        part.unlink(missing_ok=True)
        raise CopyError(_safe(exc)) from None
    finally:
        pg.dispose()
    return {"tables": counts}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.app.projects_copy")
    ap.add_argument("action", choices=("check-file", "to-pg", "to-file"))
    ap.add_argument("--file", required=True, type=Path)
    ap.add_argument("--replace", action="store_true", help="to-pg: replace the projects that are on PostgreSQL now")
    a = ap.parse_args(argv)
    url = os.environ.get("DATABASE_URL", "")
    try:
        if a.action == "check-file":
            r = look(a.file)
            print(f"{r['projects']} project(s), {r['parts']} part(s) in the projects file.")
            for x in r["fix"]:
                print(f"  put right in the copy: {x}")
            for x in r["stop"]:
                print(f"  PROBLEM: {x}")
            return 1 if r["stop"] else 0
        r = to_pg(a.file, url, a.replace) if a.action == "to-pg" else to_file(url, a.file)
    except CopyError as exc:
        print(f"Not copied: {exc}")
        return 1
    n = r["tables"]
    print(f"{n['projects']} project(s), {n['parts']} part(s), {n['users']} user(s): {sum(n.values())} rows in {len(n)} tables copied, "
          "every row compared: the same.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
