"""The costing database on PostgreSQL (R6-4b): the same tables and the same code as the SQLite file.

Set COSTING_DATABASE_URL=postgresql://user:password@host:port/dbname to use it (COSTING_DATABASE_SCHEMA, default
"costing", is the schema the tables live in). Without it the app uses the SQLite file, as before.

The app's costing code is written for Python's sqlite3. This module gives it a connection that behaves the same way:
`?` and `:name` parameters, rows readable by number and by column name, `with con:` commits, PRAGMA table_info,
INSERT OR IGNORE / REPLACE, IFNULL, LIKE without case, lastrowid. SQLite's types become PostgreSQL's:
INTEGER -> BIGINT (INTEGER PRIMARY KEY -> BIGSERIAL), REAL -> DOUBLE PRECISION, TEXT -> TEXT COLLATE "C" (sorted as in
SQLite), BLOB -> BYTEA. Every committed change raises a counter (table dtc_changes), so stamp() sees a change from any
app process without reading the tables.
"""

from __future__ import annotations

import re
import threading

import psycopg

SCHEMA_DEFAULT = "costing"
_POOL: dict[tuple, list] = {}
_LAYOUT: dict[tuple, Cursor] = {}         # (url, schema, table) -> PRAGMA table_info rows, until a CREATE / ALTER here
_DONE_DDL: set = set()                    # (url, schema, CREATE ... IF NOT EXISTS) already run by this process
_POOL_LOCK = threading.Lock()
_DDL_LOCK = threading.Lock()
POOL_MAX = 8


class Row(tuple):
    """A row like sqlite3.Row: r[0], r["name"], dict(r), keys()."""

    def __new__(cls, values, names):
        r = super().__new__(cls, values)
        r._names = names
        return r

    def keys(self):
        return list(self._names)

    def __getitem__(self, k):
        if isinstance(k, str):
            try:
                return tuple.__getitem__(self, self._names.index(k))
            except ValueError:
                raise IndexError(f"No column named {k}") from None
        return tuple.__getitem__(self, k)


class Cursor:
    def __init__(self, rows=None, names=None, rowcount=-1, lastrowid=None, description=None):
        self._rows = rows or []
        self._names = names or []
        self.rowcount = rowcount
        self.lastrowid = lastrowid
        self.description = description

    def fetchall(self):
        out, self._rows = self._rows, []
        return out

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchmany(self, n=1):
        out, self._rows = self._rows[:n], self._rows[n:]
        return out

    def __iter__(self):
        return iter(self.fetchall())


# ---------- SQL: SQLite words -> PostgreSQL words ----------

_TOKEN = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|\?|:[A-Za-z_]\w*|%|[^'\"?:%]+|:", re.S)
_PRAGMA = re.compile(r"^\s*PRAGMA\s+(?:\w+\.)?table_info\s*\(\s*[\"']?(\w+)[\"']?\s*\)\s*;?\s*$", re.I)
_DDL = re.compile(r"^\s*(CREATE|ALTER|DROP)\b", re.I)
_WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.I)


def _params(sql: str) -> str:
    """? -> %s, :name -> %(name)s, % -> %% (outside quoted text)."""
    out = []
    for t in _TOKEN.findall(sql):
        if t[:1] in ("'", '"'):
            out.append(t.replace("%", "%%"))        # psycopg reads % inside quoted text too
        elif t == "?":
            out.append("%s")
        elif t == "%":
            out.append("%%")
        elif t.startswith(":") and len(t) > 1 and not t.startswith("::"):
            out.append(f"%({t[1:]})s")
        else:
            out.append(t)
    return "".join(out)


def _outside_quotes(sql: str, fn) -> str:
    return "".join(t if t[:1] in ("'", '"') else fn(t) for t in _TOKEN.findall(sql))


_TYPE = {"INTEGER": "BIGINT", "INT": "BIGINT", "REAL": "DOUBLE PRECISION", "FLOAT": "DOUBLE PRECISION",
         "DOUBLE": "DOUBLE PRECISION", "NUMERIC": "DOUBLE PRECISION", "BLOB": "BYTEA", "TEXT": 'TEXT COLLATE "C"'}
_RESERVED = {"user", "order", "group", "limit", "offset", "table", "check", "default", "references", "primary", "unique",
             "select", "where", "from", "to", "end", "desc", "asc", "all", "column", "constraint"}


def _split_top(s: str) -> list[str]:
    out, depth, cur, q = [], 0, [], None
    for ch in s:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur))
    return out


def _column(d: str) -> str:
    """One column of a CREATE TABLE / ALTER TABLE ADD COLUMN: SQLite type -> PostgreSQL type (the name is kept)."""
    m = re.match(r'^(\s*)("(?:[^"]|"")*"|\w+)(\s+)(\w+)(.*)$', d, re.S)
    if not m or m.group(2).upper() in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
        return d
    lead, name, sp, typ, rest = m.groups()
    if name.lower() in _RESERVED:
        name = f'"{name}"'
    t = typ.upper()
    if t == "INTEGER" and re.match(r"\s+PRIMARY\s+KEY", rest, re.I):
        rest = re.sub(r"\s+AUTOINCREMENT\b", "", rest, flags=re.I)
        return f"{lead}{name}{sp}BIGSERIAL{rest}"
    if t == "TEXT" and re.match(r"\s+COLLATE\b", rest, re.I):
        return d
    return f"{lead}{name}{sp}{_TYPE.get(t, typ)}{rest}"


def _types(sql: str) -> str:
    m = re.match(r"^(\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\w\"]+\s*\()(.*)(\)\s*;?\s*)$", sql, re.I | re.S)
    if m:
        return m.group(1) + ",".join(_column(d) for d in _split_top(m.group(2))) + m.group(3)
    m = re.match(r"^(\s*ALTER\s+TABLE\s+[\w\"]+\s+ADD\s+(?:COLUMN\s+)?)(.*)$", sql, re.I | re.S)
    if m:
        return m.group(1) + _column(m.group(2))
    return sql


def translate(sql: str) -> str:
    s = sql
    if _DDL.match(s):
        s = _types(s)
    s = _outside_quotes(s, lambda t: re.sub(r"\bIFNULL\s*\(", "COALESCE(", re.sub(r"\bLIKE\b", "ILIKE", t, flags=re.I), flags=re.I))
    m = re.match(r"^\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+", s, re.I)
    if m:
        s = "INSERT INTO " + s[m.end():]
        s = s.rstrip().rstrip(";") + (" ON CONFLICT DO NOTHING" if m.group(1).upper() == "IGNORE" else " __REPLACE__")
    return s


def _plain(v):
    return int(v) if isinstance(v, bool) else v


def _args(params):
    if params is None:
        return ()
    if isinstance(params, dict):
        return {k: _plain(v) for k, v in params.items()}
    return tuple(_plain(v) for v in params)


# ---------- connection ----------

class Connection:
    """sqlite3.Connection-like wrapper over a pooled psycopg connection."""

    def __init__(self, url: str, schema: str):
        self.url, self.schema = url, schema
        self.row_factory = None                   # set by callers for sqlite3; rows here are always Row
        key = (url, schema)
        with _POOL_LOCK:
            con = _POOL.get(key, []).pop() if _POOL.get(key) else None
        if con is not None and con.closed:
            con = None
        if con is None:
            con = psycopg.connect(url, autocommit=False)
            con.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"') if _schema_needed(key) else None
            con.execute(f'SET search_path TO "{schema}"')
            con.commit()
        self._con = con
        self._key = key
        self._wrote = False

    # sqlite3 API -------------------------------------------------------------------------------------------------
    def execute(self, sql: str, params=None) -> Cursor:
        m = _PRAGMA.match(sql)
        if m:
            return self._table_info(m.group(1))
        if _DDL.match(sql):
            return self._ddl(sql, params)
        q = translate(sql)
        if "__REPLACE__" in q:
            q = self._replace(q)
        if _WRITE.match(q):
            self._wrote = True
            if re.match(r"^\s*INSERT\b", q, re.I) and "RETURNING" not in q.upper():
                return self._insert(q, params)
        cur = self._con.execute(_params(q), _args(params))
        return self._result(cur)

    def executemany(self, sql: str, seq) -> Cursor:
        q = translate(sql)
        if "__REPLACE__" in q:
            q = self._replace(q)
        if _WRITE.match(q):
            self._wrote = True
        with self._con.cursor() as cur:
            cur.executemany(_params(q), [_args(p) for p in seq])
            return Cursor(rowcount=cur.rowcount)

    def commit(self):
        if self._wrote:
            self._con.execute("UPDATE dtc_changes SET n = n + 1 WHERE id = 1")
        self._con.commit()
        self._wrote = False

    def rollback(self):
        self._con.rollback()
        self._wrote = False

    def close(self):
        con, self._con = self._con, None
        if con is None:
            return
        try:
            con.rollback()                        # like sqlite3: what was not committed is not kept
        except psycopg.Error:
            con.close()
            return
        with _POOL_LOCK:
            idle = _POOL.setdefault(self._key, [])
            if len(idle) < POOL_MAX:
                idle.append(con)
                return
        con.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False

    @property
    def total_changes(self) -> int:
        return 0

    # helpers -----------------------------------------------------------------------------------------------------
    def _result(self, cur) -> Cursor:
        if cur.description is None:
            return Cursor(rowcount=cur.rowcount)
        names = [d.name for d in cur.description]
        desc = tuple((n, None, None, None, None, None, None) for n in names)
        return Cursor([Row(r, names) for r in cur.fetchall()], names, cur.rowcount, description=desc)

    def _insert(self, q: str, params) -> Cursor:
        cur = self._con.execute(_params(q), _args(params))
        rid = None
        try:
            with self._con.transaction():
                rid = self._con.execute("SELECT lastval()").fetchone()[0]
        except psycopg.Error:
            rid = None                            # a table without a serial id
        return Cursor(rowcount=cur.rowcount, lastrowid=rid)

    def _table_info(self, table: str) -> Cursor:
        k = (self.url, self.schema, table.lower())
        hit = _LAYOUT.get(k)
        if hit is not None:
            return Cursor(list(hit._rows), hit._names)
        cur = self._table_info_read(table)
        if cur._rows:
            _LAYOUT[k] = Cursor(list(cur._rows), cur._names)
        return cur

    def _table_info_read(self, table: str) -> Cursor:
        rows = self._con.execute(
            "SELECT c.ordinal_position - 1, c.column_name, c.data_type, c.is_nullable = 'NO', c.column_default, "
            "CASE WHEN k.column_name IS NULL THEN 0 ELSE 1 END "
            "FROM information_schema.columns c LEFT JOIN ("
            "  SELECT ku.column_name FROM information_schema.table_constraints tc "
            "  JOIN information_schema.key_column_usage ku ON ku.constraint_name = tc.constraint_name AND ku.table_schema = tc.table_schema "
            "  WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s AND tc.table_name = %s) k ON k.column_name = c.column_name "
            "WHERE c.table_schema = %s AND c.table_name = %s ORDER BY c.ordinal_position",
            (self.schema, table.lower(), self.schema, table.lower())).fetchall()
        names = ["cid", "name", "type", "notnull", "dflt_value", "pk"]
        return Cursor([Row(r, names) for r in rows], names)

    def _ddl(self, sql: str, params) -> Cursor:
        """CREATE / ALTER at once and for good (SQLite does not roll them back either); a second process doing the same
        at the same moment is not an error."""
        q = _params(translate(sql))
        once = re.search(r"\bIF\s+NOT\s+EXISTS\b", sql, re.I) and re.match(r"^\s*CREATE\b", sql, re.I)
        done_key = (self.url, self.schema, sql.strip())
        if once and done_key in _DONE_DDL:          # this process made it already: nothing to do (the hot path)
            return Cursor()
        m = re.match(r"^\s*(?:CREATE\s+TABLE|ALTER\s+TABLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(\w+)", sql, re.I)
        if m:
            _LAYOUT.pop((self.url, self.schema, m.group(1).lower()), None)
        with _DDL_LOCK:
            try:
                with self._con.transaction():
                    self._con.execute(q, _args(params))
            except (psycopg.errors.UniqueViolation, psycopg.errors.DuplicateTable, psycopg.errors.DuplicateObject,
                    psycopg.errors.DuplicateColumn) as exc:
                if "IF NOT EXISTS" not in sql.upper() and not isinstance(exc, psycopg.errors.DuplicateColumn):
                    raise
            if not self._wrote:
                self._con.commit()
        if once:
            _DONE_DDL.add(done_key)
        return Cursor()

    def _replace(self, q: str) -> str:
        """INSERT OR REPLACE: on a clash with the table's primary key (or unique key), the new row's values win."""
        m = re.match(r"^\s*INSERT\s+INTO\s+\"?(\w+)\"?\s*(\(([^)]*)\))?", q, re.I)
        table = m.group(1)
        cols = [c.strip().strip('"') for c in m.group(3).split(",")] if m.group(3) else \
            [r["name"] for r in self._table_info(table).fetchall()]
        keys = [r["name"] for r in self._table_info(table).fetchall() if r["pk"]]
        if not keys:
            raise psycopg.ProgrammingError(f"INSERT OR REPLACE into {table}: the table has no primary key")
        rest = [c for c in cols if c not in keys]
        tail = ("DO UPDATE SET " + ", ".join(f'"{c}" = excluded."{c}"' for c in rest)) if rest else "DO NOTHING"
        return q.replace("__REPLACE__", f"ON CONFLICT ({', '.join(keys)}) {tail}")


_READY: set = set()


def _schema_needed(key) -> bool:
    if key in _READY:
        return False
    _READY.add(key)
    return True


_COUNTER_READY: set = set()


def connect(url: str, schema: str = SCHEMA_DEFAULT) -> Connection:
    con = Connection(url, schema)
    if (url, schema) not in _COUNTER_READY:
        con.execute("CREATE TABLE IF NOT EXISTS dtc_changes (id INTEGER PRIMARY KEY, n INTEGER NOT NULL)")
        con._con.execute("INSERT INTO dtc_changes (id, n) VALUES (1, 0) ON CONFLICT DO NOTHING")
        con._con.commit()
        _COUNTER_READY.add((url, schema))
    return con


def change_count(url: str, schema: str = SCHEMA_DEFAULT) -> int | None:
    con = Connection(url, schema)
    try:
        r = con._con.execute("SELECT n FROM dtc_changes WHERE id = 1").fetchone()
        return r[0] if r else 0
    except psycopg.errors.UndefinedTable:
        return None
    finally:
        con.close()


def tables(con: Connection) -> list[str]:
    return [r[0] for r in con._con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s AND table_type = 'BASE TABLE' "
        "ORDER BY table_name", (con.schema,)).fetchall()]


def reset_pool() -> None:
    with _POOL_LOCK:
        for idle in _POOL.values():
            for c in idle:
                try:
                    c.close()
                except psycopg.Error:
                    pass
        _POOL.clear()
    _READY.clear()
    _LAYOUT.clear()
    _DONE_DDL.clear()
    _COUNTER_READY.clear()
