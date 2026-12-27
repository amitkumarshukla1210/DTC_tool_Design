"""The app's own database on a PostgreSQL server (DTC_Move_Projects.bat, first run; 27 Dec 2026).

    python -m backend.app.pg_setup state | create      with DTC_PG_ADMIN = {"host", "port", "user", "password"} in the environment

The Windows kit asks for the PostgreSQL user (postgres) and its password once. They are used here to make the database and a login of the app's own
(both named dtc_tool_design, UTF-8, with a long random password), and are never written anywhere. Only the app's own address is kept, in
DTC_Data\\keys\\costing_database_url. Passwords come and go through the environment and the pipe to the kit: never on a command line, never printed
in a message."""
from __future__ import annotations

import json
import os
import secrets
import sys

import psycopg
from psycopg import sql

NAME = "dtc_tool_design"
# Owner's laptop, 27 Dec 2026: a database design_to_cost was there already, of another program, and the move stopped with "permission denied".
# What this tool makes carries this mark; a database or login without it belongs to somebody else and is never used or changed.
MARK = "Made by DTC_Move_Projects.bat (Design to Cost, tool design)"


def _place(c) -> tuple[str, bool, bool]:
    """(name, database there, login there): ours from an earlier run, else the first free name."""
    for i in range(1, 50):
        name = NAME if i == 1 else f"{NAME}_{i}"
        d = c.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s", (name,)).fetchone()
        r = c.execute("SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
        if all(x is None or x[0] == MARK for x in (d, r)):
            return name, d is not None, r is not None
    raise ValueError(f"no free database name ({NAME} … {NAME}_49)")


def _connect(a: dict, dbname: str):
    return psycopg.connect(host=a["host"], port=int(a["port"]), user=a["user"], password=a["password"], dbname=dbname, connect_timeout=10, autocommit=True)


def state(a: dict) -> dict:
    """{name, exists, tables}: is the app's database there already, and does it hold tables?"""
    with _connect(a, "postgres") as c:
        name, there, _ = _place(c)
    n = 0
    if there:
        with _connect(a, name) as c:
            n = c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema IN ('costing', 'projects')").fetchone()[0]
    return {"name": name, "exists": there, "tables": n}


def create(a: dict) -> dict:
    """The database and the app's login; what an earlier run made stays, only the login gets a new password. -> {url}"""
    pw = secrets.token_hex(24)
    with _connect(a, "postgres") as c:
        name, there, login = _place(c)
        me = sql.Identifier(name)
        with c.transaction():
            c.execute(sql.SQL(("ALTER" if login else "CREATE") + " ROLE {} LOGIN PASSWORD {}").format(me, sql.Literal(pw)))
            c.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(me, sql.Literal(MARK)))
        if not there:
            # UTF-8 always: a server set up on Windows can start with an older code page, which has no rupee sign
            c.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(me, me))
            c.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(me, sql.Literal(MARK)))
    url = f"postgresql://{name}:{pw}@{a['host']}:{int(a['port'])}/{name}"
    with psycopg.connect(url, connect_timeout=10) as c:         # the new login works, and may write, before anybody relies on it
        if c.execute("SHOW server_encoding").fetchone()[0] != "UTF8":
            raise ValueError(f"the database {name} is not UTF-8")
        if not c.execute("SELECT has_database_privilege(current_database(), 'CREATE')").fetchone()[0]:
            raise ValueError(f"the login {name} may not write in the database {name}")
    return {"url": url}


def why(exc: Exception) -> str:
    t = " ".join(str(exc).split())
    if "password authentication failed" in t or "no password supplied" in t:
        return "PASSWORD"
    if "permission denied" in t or "must be superuser" in t or "must be able to" in t:
        return "this PostgreSQL user may not make a database. Use the user postgres."
    return t[:300]


def main(argv=None) -> int:
    act = (argv if argv is not None else sys.argv[1:])[0]
    a = json.loads(os.environ["DTC_PG_ADMIN"])
    try:
        out = {"state": state, "create": create}[act](a)
    except (psycopg.Error, ValueError) as exc:
        out = {"error": why(exc).replace(a["password"] or "\0", "***")}
    print(json.dumps(out))
    return 1 if "error" in out else 0


if __name__ == "__main__":
    sys.exit(main())
