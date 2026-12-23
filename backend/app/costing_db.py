"""The costing database: one SQLite file for all costing data.

    master_data/costing_db.sqlite
        mould & die tables     (mould_db.py)
        setup tables           (costing_setup.py: countries, machines, labour grades, cost formulas)
        rate library           (rates.py: versioned country rates and forex)
        settings               (approver name, review threshold)

Set COSTING_DB_PATH to use another file (the tests use a temporary copy).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "master_data" / "costing_db.sqlite"


def path() -> Path:
    return Path(os.environ.get("COSTING_DB_PATH", DEFAULT_PATH))


# Tables the app writes for its own record keeping, not costing data: the monthly rate update's state (last run, last
# message) and its log of runs. Owner's report 22 Dec 2026 ("after I close and open the software, the tool design,
# Sim 1 and Sim 2 start from zero"). Root cause: every app start the monthly update writes these two tables (when a
# source cannot be reached it runs again at the next start), the file changed, and the results kept for the master data
# (design analysis, the tool cost and tool design pages) counted that as new master data and were worked out again.
BOOKKEEPING = frozenset({"auto_rate_state", "update_runs"})


def rows_hash(p: Path, skip=frozenset()) -> str:
    """Hash of the rows the database file holds, table by table in a fixed order (row order, file layout, empty tables and
    the tables in skip left out), so writing the same data again, or only the app's own records, gives the same hash."""
    import hashlib
    import json
    from contextlib import closing
    h = hashlib.sha1()
    with closing(sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)) as con:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        for t in names:
            if t in skip or t.startswith("sqlite_"):
                continue
            cur = con.execute(f'SELECT * FROM "{t}"')
            names_in = [d[0] for d in cur.description]
            cols = sorted(names_in)
            at = [names_in.index(c) for c in cols]                  # the same columns in a fixed order
            rows = sorted(json.dumps([r[i] for i in at], default=str) for r in cur.fetchall())
            if rows:                       # an empty table holds no data (the app makes some at its first use)
                h.update(json.dumps([t, cols, rows]).encode())
    return h.hexdigest()[:16]


def stamp() -> tuple | None:
    """What identifies the database's current content without reading it: file, size, time and SQLite's own change
    counter (header bytes 24-27, raised by every committed write, also by another process). None = no file."""
    p = path()
    try:
        st = p.stat()
        with open(p, "rb") as fh:
            fh.seek(24)
            counter = fh.read(4)
    except OSError:
        return None
    return (str(p), st.st_size, st.st_mtime_ns, counter)


def connect() -> sqlite3.Connection:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    return con
