"""The app's own database on a PostgreSQL server (DTC_Move_Projects.bat, first run; 27 Dec 2026).

    python -m backend.app.pg_setup state | create      with DTC_PG_ADMIN = {"host", "port", "user", "password"} in the environment

The Windows kit asks for the PostgreSQL user (postgres) and its password once. They are used here to make the database and a login of the app's own
(both named design_to_cost, UTF-8, with a long random password), and are never written anywhere. Only the app's own address is kept, in
DTC_Data\\keys\\costing_database_url. Passwords come and go through the environment and the pipe to the kit: never on a command line, never printed
in a message."""
from __future__ import annotations

import json
import os
import secrets
import sys

import psycopg
from psycopg import sql

NAME = "design_to_cost"


def _connect(a: dict, dbname: str):
    return psycopg.connect(host=a["host"], port=int(a["port"]), user=a["user"], password=a["password"], dbname=dbname, connect_timeout=10, autocommit=True)


def state(a: dict) -> dict:
    """{exists, tables}: is the app's database there already, and does it hold tables?"""
    with _connect(a, "postgres") as c:
        there = c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (NAME,)).fetchone() is not None
    n = 0
    if there:
        with _connect(a, NAME) as c:
            n = c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema IN ('costing', 'projects')").fetchone()[0]
    return {"exists": there, "tables": n}


def create(a: dict) -> dict:
    """The database and the app's login; what is there already stays, only the login gets a new password. -> {url}"""
    pw, me = secrets.token_hex(24), sql.Identifier(NAME)
    with _connect(a, "postgres") as c:
        verb = "ALTER" if c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (NAME,)).fetchone() else "CREATE"
        c.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(me, sql.Literal(pw)))
        if c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (NAME,)).fetchone() is None:
            # UTF-8 always: a server set up on Windows can start with an older code page, which has no rupee sign
            c.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(me, me))
    url = f"postgresql://{NAME}:{pw}@{a['host']}:{int(a['port'])}/{NAME}"
    with psycopg.connect(url, connect_timeout=10) as c:         # the new login works before anybody relies on it
        if c.execute("SHOW server_encoding").fetchone()[0] != "UTF8":
            raise ValueError(f"the database {NAME} is not UTF-8")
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
