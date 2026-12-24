"""Copy the costing database (rates, master tables, settings) between the SQLite file and PostgreSQL (R6-4b).

    python scripts/costing_db_copy.py to-pg   --file master_data/costing_db.sqlite --url postgresql://user:pw@host:5432/db
    python scripts/costing_db_copy.py to-file --url postgresql://user:pw@host:5432/db --file costing_db_backup.sqlite
    python scripts/costing_db_copy.py check   --file master_data/costing_db.sqlite --url postgresql://...

--schema names the PostgreSQL schema (default: costing). Stop the app before a copy. After "to-pg", start the app with
COSTING_DATABASE_URL set to the same address (or the Windows kit's file DTC_Data\\keys\\costing_database_url). Every copy
is checked table by table, value by value; the report says "same" for each table. Without --url, COSTING_DATABASE_URL is used.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app import costing_copy  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python scripts/costing_db_copy.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("to-pg", "to-file", "check"))
    ap.add_argument("--file", required=True, help="the SQLite file")
    ap.add_argument("--url", default=os.environ.get("COSTING_DATABASE_URL", ""), help="postgresql://user:password@host:port/db")
    ap.add_argument("--schema", default=os.environ.get("COSTING_DATABASE_SCHEMA", "") or "costing")
    a = ap.parse_args(argv)
    if not a.url.startswith(("postgresql://", "postgres://")):
        ap.error("--url must be a postgresql:// address (or set COSTING_DATABASE_URL)")
    try:
        if a.action == "to-pg":
            rep = costing_copy.to_pg(a.file, a.url, a.schema)
        elif a.action == "to-file":
            rep = costing_copy.to_sqlite(a.url, a.schema, a.file)
        else:
            rep = {"check": costing_copy.check(a.file, a.url, a.schema)}
    except (costing_copy.CopyError, OSError) as exc:
        print(f"Not copied: {exc}")
        return 2
    ok = rep["check"]["ok"]
    for t, how in rep["check"]["tables"].items():
        print(f"  {t:28} {how}")
    print(("OK: every table is the same in both." if ok else "NOT THE SAME: see the tables above.") +
          (f"  ({rep.get('from')} -> {rep.get('to')})" if rep.get("from") else ""))
    if os.environ.get("DTC_COPY_JSON"):
        print(json.dumps(rep, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
