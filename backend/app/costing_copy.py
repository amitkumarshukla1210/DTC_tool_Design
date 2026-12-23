"""Copy the costing database between the SQLite file and PostgreSQL (R6-4b), both ways, and check the copy.

    file -> PostgreSQL   to_pg(sqlite_path, url, schema)     the day the company moves the rates to its server
    PostgreSQL -> file   to_sqlite(url, schema, sqlite_path) a backup, or going back to the file

Every table is copied whole (its layout, keys, indexes and rows); the copy is then checked table by table: the same rows,
value by value. A copy into PostgreSQL replaces the tables of that schema (one transaction: all or nothing); a copy into
a file writes a new file. The command line: python scripts/costing_db_copy.py --help.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg

from . import costing_pg

BATCH = 2000


class CopyError(Exception):
    pass


def _sqlite_tables(con: sqlite3.Connection) -> dict[str, str]:
    return {n: s for n, s in con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' "
                                         "AND name NOT LIKE 'sqlite_%' ORDER BY name")}


def _norm(v):
    """A value as both databases give it back: 5 and 5.0 are the same number, bytes as hex."""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    return v


def _rows_key(rows, cols) -> list[str]:
    return sorted(json.dumps([_norm(r[c]) for c in cols], default=str) for r in rows)


# ---------- file -> PostgreSQL ----------

def to_pg(sqlite_path, url: str, schema: str = costing_pg.SCHEMA_DEFAULT, verify: bool = True) -> dict:
    """Copy every table of the file into the schema (tables of the same name there are replaced). -> report."""
    sqlite_path = Path(sqlite_path)
    if not sqlite_path.exists():
        raise CopyError(f"The file {sqlite_path} does not exist.")
    report = {"from": str(sqlite_path), "to": f"{_safe(url)} (schema {schema})", "tables": {}}
    with closing(sqlite3.connect(f"file:{sqlite_path.as_posix()}?mode=ro", uri=True)) as src, \
            psycopg.connect(url, autocommit=False) as pg:
        src.row_factory = sqlite3.Row
        pg.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        pg.execute(f'SET search_path TO "{schema}"')
        tables = _sqlite_tables(src)
        indexes = [s for (s,) in src.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")]
        for t, ddl in tables.items():
            pg.execute(f'DROP TABLE IF EXISTS "{t}" CASCADE')
            create = costing_pg._types(re.sub(r"^\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?", "CREATE TABLE ", ddl, flags=re.I))
            pg.execute(create)
            cur = src.execute(f'SELECT * FROM "{t}"')
            cols = [d[0] for d in cur.description]
            names = ", ".join(f'"{c}"' for c in cols)
            sql = f'INSERT INTO "{t}" ({names}) VALUES ({", ".join(["%s"] * len(cols))})'
            n = 0
            with pg.cursor() as w:
                while True:
                    chunk = cur.fetchmany(BATCH)
                    if not chunk:
                        break
                    w.executemany(sql, [tuple(costing_pg._plain(v) for v in r) for r in chunk])
                    n += len(chunk)
            if "id" in cols:                         # the next new row gets the next number, as in the file
                seq = pg.execute("SELECT pg_get_serial_sequence(%s, 'id')", (f'"{schema}"."{t}"',)).fetchone()[0]
                if seq:
                    pg.execute(f"SELECT setval('{seq}', COALESCE((SELECT MAX(id) FROM \"{t}\"), 0) + 1, false)")
            report["tables"][t] = {"rows": n}
        for s in indexes:
            pg.execute(re.sub(r"^\s*CREATE\s+(UNIQUE\s+)?INDEX\s+(IF\s+NOT\s+EXISTS\s+)?", lambda m: f"CREATE {m.group(1) or ''}INDEX IF NOT EXISTS ", s, flags=re.I))
        pg.execute("CREATE TABLE IF NOT EXISTS dtc_changes (id BIGINT PRIMARY KEY, n BIGINT NOT NULL)")
        pg.execute("INSERT INTO dtc_changes (id, n) VALUES (1, 0) ON CONFLICT (id) DO UPDATE SET n = dtc_changes.n + 1")
        pg.commit()
    costing_pg.reset_pool()
    if verify:
        report["check"] = check(sqlite_path, url, schema)
    return report


# ---------- PostgreSQL -> file ----------

_BACK = {"bigint": "INTEGER", "integer": "INTEGER", "smallint": "INTEGER", "double precision": "REAL", "real": "REAL",
         "numeric": "REAL", "text": "TEXT", "character varying": "TEXT", "bytea": "BLOB", "boolean": "INTEGER"}


def _pg_layout(pg, schema: str, table: str) -> str:
    cols = pg.execute("SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                      "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position", (schema, table)).fetchall()
    cons = pg.execute(
        "SELECT tc.constraint_type, tc.constraint_name, array_agg(ku.column_name::text ORDER BY ku.ordinal_position) "
        "FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage ku "
        "ON ku.constraint_name = tc.constraint_name AND ku.table_schema = tc.table_schema "
        "WHERE tc.table_schema = %s AND tc.table_name = %s AND tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE') "
        "GROUP BY tc.constraint_type, tc.constraint_name ORDER BY tc.constraint_type DESC, tc.constraint_name",
        (schema, table)).fetchall()
    pk = next((c[2] for c in cons if c[0] == "PRIMARY KEY"), [])
    single_pk = pk[0] if len(pk) == 1 else None
    parts = []
    for name, typ, nullable, default in cols:
        t = _BACK.get(typ, "TEXT")
        d = f'"{name}" {t}'
        if name == single_pk:
            d += " PRIMARY KEY"
        if nullable == "NO" and name != single_pk:
            d += " NOT NULL"
        if default is not None and not str(default).startswith("nextval("):
            d += " DEFAULT " + re.sub(r"::[\w\s\"]+$", "", str(default))
        parts.append(d)
    if pk and not single_pk:
        parts.append("PRIMARY KEY (" + ", ".join(f'"{c}"' for c in pk) + ")")
    for typ, _name, keycols in cons:
        if typ == "UNIQUE":
            parts.append("UNIQUE (" + ", ".join(f'"{c}"' for c in keycols) + ")")
    return f'CREATE TABLE "{table}" (' + ", ".join(parts) + ")"


def to_sqlite(url: str, schema: str, sqlite_path) -> dict:
    """Copy every table of the schema into a new SQLite file (an existing file is replaced only when the copy is whole)."""
    sqlite_path = Path(sqlite_path)
    tmp = sqlite_path.with_name(sqlite_path.name + ".part")
    tmp.unlink(missing_ok=True)
    report = {"from": f"{_safe(url)} (schema {schema})", "to": str(sqlite_path), "tables": {}}
    with psycopg.connect(url) as pg, closing(sqlite3.connect(tmp)) as dst:
        tables = [r[0] for r in pg.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = %s "
                                           "AND table_type = 'BASE TABLE' ORDER BY table_name", (schema,)).fetchall()]
        if not tables:
            raise CopyError(f"The schema {schema} holds no tables.")
        for t in tables:
            if t == "dtc_changes":
                continue
            dst.execute(_pg_layout(pg, schema, t))
            with pg.cursor(name=f"copy_{t}") as cur:          # read in batches, not all rows at once
                cur.execute(f'SELECT * FROM "{schema}"."{t}"')
                n = 0
                cols = None
                while True:
                    chunk = cur.fetchmany(BATCH)
                    if cols is None and cur.description:
                        cols = [d.name for d in cur.description]
                    if not chunk:
                        break
                    dst.executemany(f'INSERT INTO "{t}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES '
                                    f'({", ".join("?" * len(cols))})', [tuple(_back(v) for v in r) for r in chunk])
                    n += len(chunk)
            report["tables"][t] = {"rows": n}
        for (idx,) in pg.execute("SELECT indexdef FROM pg_indexes WHERE schemaname = %s AND indexname NOT IN "
                                 "(SELECT constraint_name FROM information_schema.table_constraints WHERE table_schema = %s)",
                                 (schema, schema)).fetchall():
            m = re.match(r"CREATE (UNIQUE )?INDEX (\w+) ON [\w.\"]+?\.?\"?(\w+)\"? USING \w+ \((.*)\)$", idx)
            if m:
                cols = ", ".join(re.sub(r'\s+COLLATE\s+"?\w+"?', "", c).strip() for c in m.group(4).split(","))
                dst.execute(f'CREATE {m.group(1) or ""}INDEX IF NOT EXISTS "{m.group(2)}" ON "{m.group(3)}" ({cols})')
        dst.commit()
    tmp.replace(sqlite_path)
    report["check"] = check(sqlite_path, url, schema)
    return report


def _back(v):
    if isinstance(v, memoryview):
        return bytes(v)
    return v


# ---------- check ----------

def check(sqlite_path, url: str, schema: str) -> dict:
    """Both databases hold the same tables with the same rows (value by value). -> {ok, tables: {t: ok/why}}."""
    out, ok = {}, True
    with closing(sqlite3.connect(f"file:{Path(sqlite_path).as_posix()}?mode=ro", uri=True)) as src, \
            psycopg.connect(url) as pg:
        src.row_factory = sqlite3.Row
        lite = set(_sqlite_tables(src))
        pgt = {r[0] for r in pg.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = %s "
                                        "AND table_type = 'BASE TABLE'", (schema,)).fetchall()} - {"dtc_changes"}
        for t in sorted(lite | pgt):
            if t not in lite or t not in pgt:
                out[t] = "only in " + ("the file" if t in lite else "PostgreSQL")
                ok = False
                continue
            a = src.execute(f'SELECT * FROM "{t}"')
            cols = [d[0] for d in a.description]
            ra = _rows_key([dict(r) for r in a.fetchall()], cols)
            cur = pg.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{schema}"."{t}"')
            rb = _rows_key([dict(zip(cols, r)) for r in cur.fetchall()], cols)
            if ra == rb:
                out[t] = f"same ({len(ra)} rows)"
            else:
                ok = False
                out[t] = f"different: file {len(ra)} rows, PostgreSQL {len(rb)} rows"
    return {"ok": ok, "tables": out}


def _safe(url: str) -> str:
    return re.sub(r"//([^:@/]+):[^@/]*@", r"//\1:***@", url)
