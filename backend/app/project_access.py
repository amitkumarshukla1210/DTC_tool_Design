"""Project access (R6-4a): mark a project 'limited' and pick people with View or Edit.

Every project is open to everyone, as before. The admin or the project's owner (the login that made it) can mark it
limited and pick people. A limited project is seen only by admin, head, its owner and the picked people (scope.py).
View = see only; Edit = change, as far as the person's role allows (a viewer stays a viewer).
Every change is written to the project's history.
"""

from __future__ import annotations

from sqlalchemy import select

from . import auth
from . import projects_db as db

LEVELS = ("view", "edit")


class AccessError(Exception):
    pass


def _project(conn, pid: int) -> dict:
    p = conn.execute(select(db.projects).where(db.projects.c.id == pid)).mappings().first()
    if not p:
        raise AccessError(f"Project {pid} does not exist.")
    return dict(p)


def _is_owner(p: dict, u: dict | None) -> bool:
    """Made by this login. Projects made before R6-4a have no login ID: their display name (created_by) decides."""
    if not u:
        return False
    if p.get("owner_login"):
        return p["owner_login"] == u.get("username")
    return p.get("created_by") in [x for x in (u.get("username"), u.get("name")) if x]


def can_manage(p: dict, u: dict | None = None) -> bool:
    """Admin or the project's owner. With logins off (one user on one computer) there is no one else."""
    if not auth.server_mode():
        return True
    u = u or auth.current()
    return bool(u) and (auth.has_role("admin", u) or _is_owner(p, u))


def _members(conn, pid: int) -> list[dict]:
    m, us = db.project_members.c, db.users.c
    rows = conn.execute(select(m.user_id, m.level, m.added_by, m.added_at, us.username, us.name, us.role, us.active)
                        .join(db.users, us.id == m.user_id).where(m.project_id == pid).order_by(us.username)).mappings()
    return [dict(r) | {"added_at": str(r["added_at"] or "")} for r in rows]


def get(pid: int) -> dict:
    with db.engine().connect() as conn:
        p = _project(conn, pid)
        members = _members(conn, pid)
        manage = can_manage(p)
        people = []
        if manage:
            us = db.users.c
            people = [dict(r) for r in conn.execute(select(us.id, us.username, us.name, us.role, us.active)
                                                    .order_by(us.username)).mappings()]
    return {"project_id": pid, "code": p["code"], "limited": bool(p.get("limited")), "owner": p.get("created_by") or "", "owner_login": p.get("owner_login") or "",
            "members": members, "can_manage": manage, "people": people, "logins_on": auth.server_mode(),
            "rule": "Limited: only admin, head, the owner and the people below see this project. "
                    "View = see only; Edit = change, as far as the person's role allows."}


def save(pid: int, data: dict) -> dict:
    """data = {limited: bool, members: [{user_id, level}]} -> the new access. Only admin or the owner."""
    u = auth.current()
    with db.engine().begin() as conn:
        p = _project(conn, pid)
        if not can_manage(p, u):
            raise auth.AuthError(f"Only the admin or the project's owner ({p.get('created_by') or 'unknown'}) can change "
                                 "who sees this project.", 403)
        limited = bool(data.get("limited", p.get("limited")))
        rows = data.get("members")
        new: dict[int, str] = {}
        if rows is not None:
            known = set(conn.execute(select(db.users.c.id)).scalars())
            for r in rows:
                try:
                    uid = int(r.get("user_id"))
                except (TypeError, ValueError):
                    raise AccessError("Each person needs a user_id.") from None
                level = str(r.get("level") or "view").lower()
                if level not in LEVELS:
                    raise AccessError(f"Access level '{level}' is not known: use View or Edit.")
                if uid not in known:
                    raise AccessError(f"User {uid} does not exist.")
                new[uid] = level
        old_members = {m["user_id"]: m["level"] for m in _members(conn, pid)}
        who = (u or {}).get("username") or "local user"
        detail = {}
        if limited != bool(p.get("limited")):
            conn.execute(db.projects.update().where(db.projects.c.id == pid).values(limited=limited))
            detail["limited"] = {"old": bool(p.get("limited")), "new": limited}
        if rows is not None and new != old_members:
            conn.execute(db.project_members.delete().where(db.project_members.c.project_id == pid))
            for uid, level in new.items():
                conn.execute(db.project_members.insert().values(project_id=pid, user_id=uid, level=level, added_by=who))
            names = dict(conn.execute(select(db.users.c.id, db.users.c.username)).all())
            show = lambda d: ", ".join(f"{names.get(k, k)} ({v})" for k, v in sorted(d.items(), key=lambda x: str(names.get(x[0])))) or "none"
            detail["people"] = {"old": show(old_members), "new": show(new)}
        if detail:
            auth.log(conn, "project", pid, "access_changed", detail)
    return get(pid)
