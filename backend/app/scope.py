"""Data access by tool group (roadmap stage 30).

Each login ID has tool groups (part types: plastic, die casting, foundry, sheet metal, EPS, blow moulding) that the admin
sets on Admin → Users & roles (machined parts since stage 37 as the group Machining) and can change at any time (people change responsibility, the data stays where it is).

    viewer / engineer / approver   see and work on the parts whose process belongs to one of their groups, and the projects
                                   that hold such parts (or that they created, or that have no tool-group part yet)
    head (head of department)      sees and works on everything, like admin, without managing users
    admin                          everything
A user with no group ticked sees everything (as before this stage), so existing IDs keep working until the admin sets them.
Parts without a tool group (assemblies, bought-out, machined) are visible to everyone. Logins off (DTC_MODE=local): no limits.

Project access (R6-4a): every project is open to everyone, as before. The admin or the project's owner (who made it) can mark
a project 'limited' and pick people, each with View (see only) or Edit (change, as far as their role allows). A limited
project is seen only by admin, head, its owner and the picked people: by everyone else it is treated as if it did not
exist (lists, search, dashboards, output packs, part pages, files). The tool groups above still apply inside it.
"""

from __future__ import annotations

import re

from sqlalchemy import and_, func, not_, or_, select

from . import auth, register_setup
from . import projects_db as db

GROUPS = ("plastic", "die_casting", "foundry", "sheet_metal", "eps", "blow", "machined", "fin", "forging")
LABELS = {"plastic": "Plastic moulding", "die_casting": "Die casting", "foundry": "Foundry", "sheet_metal": "Sheet metal",
          "eps": "EPS (thermocole)", "blow": "Blow moulding", "machined": "Machining", "fin": "Fin dies (heat exchanger)", "forging": "Forging"}


class Limit(frozenset):
    """What a user may see: the tool groups (the set itself) and the limited projects kept from them (.hidden).
    .by_group is False when the user has no tool group ticked (the set then holds every group)."""
    hidden: frozenset = frozenset()
    by_group: bool = True


def _limit(g: set, hidden: frozenset, by_group: bool) -> Limit:
    out = Limit(g)
    out.hidden, out.by_group = frozenset(hidden), by_group
    return out


def _me(u: dict) -> list:
    return [x for x in (u.get("username"), u.get("name")) if x]


def owner_condition(u: dict):
    """SQL: the project was made by this login (older projects without a login ID: by the user's name or login)."""
    pr = db.projects.c
    no_login = or_(pr.owner_login.is_(None), pr.owner_login == "")
    return or_(pr.owner_login == (u.get("username") or "\0"), and_(no_login, pr.created_by.in_(_me(u))))


def _sees_all(u: dict | None) -> bool:
    return not auth.server_mode() or not u or auth.has_role("head", u)


def hidden_projects(user: dict | None = None) -> frozenset:
    """Ids of the limited projects this user is not picked for and does not own (admin / head / logins off: none)."""
    u = user or auth.current()
    if _sees_all(u):
        return frozenset()
    pr, m = db.projects.c, db.project_members.c
    picked = select(m.project_id).where(m.user_id == u.get("id"))
    with db.engine().connect() as conn:
        return frozenset(conn.execute(select(pr.id).where(pr.limited.is_(True), not_(owner_condition(u)),
                                                          not_(pr.id.in_(picked)))).scalars())


def view_only_projects(user: dict | None = None) -> frozenset:
    """Ids of the limited projects this user was picked for with View only (sees, does not change)."""
    u = user or auth.current()
    if _sees_all(u):
        return frozenset()
    pr, m = db.projects.c, db.project_members.c
    with db.engine().connect() as conn:
        return frozenset(conn.execute(select(pr.id).join(db.project_members, m.project_id == pr.id)
                                      .where(pr.limited.is_(True), m.user_id == u.get("id"), m.level != "edit",
                                             not_(owner_condition(u)))).scalars())


def groups(user: dict | None = None) -> set | None:
    """What the user is limited to (tool groups and limited projects, see Limit); None = no limit."""
    if not auth.server_mode():
        return None
    u = user or auth.current()
    if not u or auth.has_role("head", u):
        return None
    g = {x for x in (u.get("groups") or []) if x in GROUPS}
    hidden = hidden_projects(u)
    if not g and not hidden:
        return None
    return _limit(g or set(GROUPS), hidden, bool(g))


def _hidden(g) -> frozenset:
    return getattr(g, "hidden", frozenset())


def _by_group(g) -> bool:
    return getattr(g, "by_group", True)


def _typed() -> dict:
    """process code -> tool group, for the processes that belong to a group."""
    return {code: p.get("part_type") for code, p in register_setup.processes().items() if p.get("part_type") in GROUPS}


def part_condition(g: set | None):
    """SQL condition on parts: visible to a user limited to the groups g (None = everything)."""
    if g is None:
        return None
    conds = []
    if _by_group(g):
        typed = _typed()
        mine = [c for c, pt in typed.items() if pt in g]
        conds.append(or_(db.parts.c.process.in_(mine), not_(db.parts.c.process.in_(list(typed))), db.parts.c.process.is_(None)))
    if _hidden(g):
        conds.append(not_(db.parts.c.project_id.in_(list(_hidden(g)))))
    return and_(*conds) if conds else db.parts.c.id.is_not(None)


def project_condition(g: set | None):
    """SQL condition on projects: has one of my parts, was created by me, or has no tool-group part."""
    if g is None:
        return None
    conds = []
    if _by_group(g):
        typed = _typed()
        mine = [c for c, pt in typed.items() if pt in g]
        has_mine = select(db.parts.c.id).where(and_(db.parts.c.project_id == db.projects.c.id, db.parts.c.process.in_(mine))).exists()
        has_typed = select(db.parts.c.id).where(and_(db.parts.c.project_id == db.projects.c.id, db.parts.c.process.in_(list(typed)))).exists()
        conds.append(or_(has_mine, not_(has_typed), db.projects.c.created_by.in_(_me(auth.current() or {}))))
    if _hidden(g):
        conds.append(not_(db.projects.c.id.in_(list(_hidden(g)))))
    return and_(*conds) if conds else db.projects.c.id.is_not(None)


def part_ok(conn, part_id: int, g: set | None) -> bool:
    if g is None:
        return True
    row = conn.execute(select(db.parts.c.process, db.parts.c.project_id).where(db.parts.c.id == part_id)).first()
    if not row:
        return True                     # the endpoint itself says "does not exist"
    if row[1] in _hidden(g):
        return False
    pt = _typed().get(row[0])
    return not _by_group(g) or pt is None or pt in g


def project_ok(conn, project_id: int, g: set | None) -> bool:
    if g is None:
        return True
    if project_id in _hidden(g):
        return False
    exists = conn.execute(select(db.projects.c.id).where(db.projects.c.id == project_id)).first()
    if not exists:
        return True
    return conn.execute(select(func.count()).select_from(db.projects).where(and_(db.projects.c.id == project_id, project_condition(g)))).scalar() > 0


def _names(g: set) -> str:
    return ", ".join(LABELS[x] for x in GROUPS if x in g)


def check_process(process: str | None) -> None:
    """A user limited to groups may only give a part a process of one of them."""
    g = groups()
    pt = _typed().get(process or "")
    if g is not None and _by_group(g) and pt is not None and pt not in g:
        raise auth.AuthError(f"Process '{process}' belongs to the tool group {LABELS[pt]}; your tool groups are {_names(g)} "
                             "(Admin → Users & roles).", 403)


PART_PATH = re.compile(r"^/api/parts/(\d+)(/|$)")
PROJECT_PATH = re.compile(r"^/api/projects/(\d+)(/|$)")
FILE_PATH = re.compile(r"^/api/files/(\d+)$")
VARIANT_PATH = re.compile(r"^/api/variants/(\d+)(/|$)")
# R6-4a: records that belong to one project (project access only; tool groups do not apply to them)
OWNED_PATHS = ((re.compile(r"^/api/bom-extracts/(\d+)(/|$)"), "bom_extracts"), (re.compile(r"^/api/fin-dies/(\d+)(/|$)"), "fin_dies"),
               (re.compile(r"^/api/capex/(\d+)(/|$)"), "capex_items"))


def _owned(conn, path: str) -> list | None:
    """The project of a BOM extract / fin die / CAPEX line URL; None if the path is none of them."""
    for rx, table in OWNED_PATHS:
        mm = rx.match(path)
        if mm:
            t = getattr(db, table)
            return [x for x in conn.execute(select(t.c.project_id).where(t.c.id == int(mm.group(1)))).scalars() if x is not None]
    return None


def filter_rows(rows: list[dict], key: str = "project_id") -> list[dict]:
    """Rows of a list (BOM extracts, fin dies) without those of limited projects the user is not picked for."""
    hidden = hidden_projects()
    return [r for r in rows if r.get(key) not in hidden] if hidden else rows


def guard(path: str) -> str | None:
    """None if the logged-in user may open this part / project URL, else the reason."""
    g = groups()
    if g is None:
        return None
    m, p = PART_PATH.match(path), PROJECT_PATH.match(path)
    f, v = FILE_PATH.match(path), VARIANT_PATH.match(path)
    if not (m or p or f or v):
        if _hidden(g) and any(rx.match(path) for rx, _ in OWNED_PATHS):
            with db.engine().connect() as conn:
                pids = _owned(conn, path)
            if pids and all(x in _hidden(g) for x in pids):
                return NOT_PICKED
        return None
    with db.engine().connect() as conn:
        if _hidden(g):
            pids = _projects_of(conn, m, p, f, v)
            if pids and all(x in _hidden(g) for x in pids):
                return NOT_PICKED
        if not _by_group(g):
            return None
        if f:                       # a 3D file or thumbnail of a part revision: the part's tool group decides
            r = db.revisions
            owners = conn.execute(select(r.c.part_id).where((r.c.file_id == int(f.group(1))) | (r.c.thumbnail_file_id == int(f.group(1))))).scalars().all()
            owners += conn.execute(select(db.saved_files.c.part_id).where(db.saved_files.c.file_id == int(f.group(1)))).scalars().all()
            if owners and not any(part_ok(conn, pid, g) for pid in owners):
                return f"This file belongs to a part of a tool group that is not yours ({_names(g)})."
            return None
        if v:
            row = conn.execute(select(db.variants.c.project_id).where(db.variants.c.id == int(v.group(1)))).first()
            if row and not project_ok(conn, row[0], g):
                return f"This variant's project has no parts of your tool groups ({_names(g)})."
            return None
        if m and not part_ok(conn, int(m.group(1)), g):
            return f"This part belongs to a tool group that is not yours ({_names(g)}). The admin sets the tool groups on Admin → Users & roles."
        if p and not project_ok(conn, int(p.group(1)), g):
            return f"This project has no parts of your tool groups ({_names(g)})."
    return None


NOT_PICKED = ("This project is limited: only the people its owner or the admin picked can open it "
              "(project dashboard → Access).")


def _projects_of(conn, m, p, f, v) -> list:
    """The project(s) a part / project / file / variant URL belongs to."""
    if p:
        return [int(p.group(1))]
    if m:
        return list(conn.execute(select(db.parts.c.project_id).where(db.parts.c.id == int(m.group(1)))).scalars())
    if v:
        return list(conn.execute(select(db.variants.c.project_id).where(db.variants.c.id == int(v.group(1)))).scalars())
    fid = int(f.group(1))
    r = db.revisions
    parts = list(conn.execute(select(r.c.part_id).where((r.c.file_id == fid) | (r.c.thumbnail_file_id == fid))).scalars())
    parts += list(conn.execute(select(db.saved_files.c.part_id).where(db.saved_files.c.file_id == fid)).scalars())
    if not parts:
        return []
    return list(conn.execute(select(db.parts.c.project_id).where(db.parts.c.id.in_(parts))).scalars())


def write_guard(method: str, path: str) -> str | None:
    """None if the user may change this part / project / variant, else the reason (picked with View only)."""
    if method in ("GET", "HEAD", "OPTIONS"):
        return None
    m, p, v = PART_PATH.match(path), PROJECT_PATH.match(path), VARIANT_PATH.match(path)
    owned = any(rx.match(path) for rx, _ in OWNED_PATHS)
    if not (m or p or v or owned):
        return None
    ro = view_only_projects()
    if not ro:
        return None
    with db.engine().connect() as conn:
        pids = _owned(conn, path) if owned else _projects_of(conn, m, p, None, v)
    if pids and all(x in ro for x in pids):
        return VIEW_ONLY
    return None


VIEW_ONLY = ("You were given View access to this limited project: you can see it but not change it. "
             "Its owner or the admin can give you Edit (project dashboard → Access).")


def check_project_edit(project_id: int) -> None:
    """For changes that name the project in the request body (e.g. a new part): hidden or View only -> refused."""
    if project_id in hidden_projects():
        raise auth.AuthError(NOT_PICKED, 403)
    if project_id in view_only_projects():
        raise auth.AuthError(VIEW_ONLY, 403)


# ---------- project totals per tool group (stage 40) ----------

def project_view(conn, project_id: int) -> dict:
    """What the project dashboard / leader view of the logged-in user covers: {limited, visible (part ids or None = all),
    hidden (count), note}."""
    g = groups()
    if g is None or not _by_group(g):      # limited projects never reach here for a user not picked (guard)
        return {"limited": False, "visible": None, "hidden": 0, "note": ""}
    all_ids = set(conn.execute(select(db.parts.c.id).where(db.parts.c.project_id == project_id)).scalars())
    vis = set(conn.execute(select(db.parts.c.id).where(and_(db.parts.c.project_id == project_id, part_condition(g)))).scalars())
    hidden = len(all_ids - vis)
    note = (f"Your tool groups only ({_names(g)}): {hidden} part(s) of other tool groups are not counted in these figures."
            if hidden else f"Your tool groups: {_names(g)}.")
    return {"limited": True, "visible": vis, "hidden": hidden, "note": note}
