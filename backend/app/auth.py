"""Logins, roles, permissions and who-did-what (roadmap stages 17 and 22).

    logins            every page and API call needs a login (cookie session). The first start, with no user yet, shows
                      /setup to create the first admin. DTC_MODE=local turns logins off: only for the automated tests
                      and developers; the Windows kit always starts with logins.
    roles             viewer < engineer < approver < head < admin  (head = head of department: sees all data, stage 30)
    tool groups       each login ID has tool groups (scope.py): it sees the parts and projects of those groups
    permissions       the lowest role for each action (PERMISSIONS), with per-user allow / deny overrides; admins
                      manage both on Admin → Users, roles & permissions.
    who               the logged-in user is the author of every history record and the approver of every rate approval

Passwords: scrypt with a random salt (standard library) - the login check uses only this one-way copy. On the owner's
request (21 Dec 2026) an admin can also see the passwords: an encrypted copy (Fernet) is kept, readable only with the key file
(DTC_PASSWORD_KEY_FILE; Windows kit: DTC_Data/keys/password_view.key, kept over updates, not in the backup ZIPs; else
config/password_view.key) - never in the project database, its backups or GitHub. Passwords set before this exist only
one-way: the admin sees "not known" until one is set again. Sessions: a random token in an HttpOnly cookie; only its SHA-256 is stored.
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from . import projects_db as db

ROLES = ("viewer", "engineer", "approver", "head", "admin")
COOKIE = "dtc_session"
SESSION_HOURS = 12
MIN_PASSWORD = 10
PUBLIC_PREFIXES = ("/login", "/setup", "/static", "/theme", "/api/auth/login", "/api/auth/setup", "/api/server/health", "/favicon")
ADMIN_PREFIXES = ("/api/users", "/api/admin/users", "/api/admin/bot", "/api/admin/permissions")

# action -> (default lowest role, label, what it covers). Order = order on the Admin page.
PERMISSIONS = {
    "change_data": ("engineer", "Change project data", "Create and change projects, variants, parts, revisions, imports, costs, release of the tool design, CAPEX, BOM extracts"),
    "see_master_data": ("admin", "See master data and rates", "The pages Master data and Rates with all prices, design rules and formulas; without it the app does not give them out"),
    "edit_master_data": ("engineer", "Edit master data", "General master data, mould & die database, countries, machines & formulas, part register setup"),
    "edit_rates": ("engineer", "Edit rates", "Create, change, upload and fetch rate drafts; rate settings"),
    "approve_rates": ("approver", "Approve rates", "Approve rate drafts (only approved rates are used in costing)"),
    "manage_suppliers": ("engineer", "Manage suppliers", "Supplier master and the suppliers / quotes of parts"),
    "delete_part": ("approver", "Delete parts", "Delete a part from the register (a backup is made first); taking it out of a BOM is 'Change project data'"),
    "delete_project": ("admin", "Delete projects", "Delete a project with its parts and costs (a backup is made first)"),
    "view_activity": ("approver", "See the activity log", "Admin → Activity log: who changed what, when"),
    "backups": ("admin", "Backups", "Admin → Backups: list, make and download backups"),
    "update_app": ("admin", "Update the app", "Admin → Backups & update: start a Windows-kit update"),
    "open_traces": ("admin", "Open traces", "Click a value to see its formula, inputs, sources and rate table (others see the plain value)"),
}
# Pure calculations that change nothing: anyone logged in may run them.
CALC_PATHS = ("/api/analyze", "/api/gross-weight", "/api/capacity", "/api/mould/estimate", "/api/tool-cost", "/api/suggest-process",
              "/api/fin-dies/calculate", "/api/fin-dies/propose", "/api/viewer/")   # viewer: changes nothing (stage 74)
MASTER_PATHS = ("/api/master-data", "/api/mould-db", "/api/costing-setup", "/api/register-setup", "/api/examples",
                "/api/tool-materials", "/api/standard-parts", "/api/master-rows")
RATE_PATHS = ("/api/rates", "/api/settings", "/api/price-master")
# Owner, 27 Dec 2026: prices and design rules are not for everybody. Their pages and every address that gives them out (assistant included).
SECRET_PAGES = ("/master-data", "/rates")
SECRET_PATHS = MASTER_PATHS + RATE_PATHS + ("/api/master-codes", "/api/tool-bom/grade-prices", "/api/labour-rate")
OPEN_PATHS = ("/api/register-setup/drawing",)            # company name and logo of the drawings
# The AI assistant (bot.py): any logged-in user may ask; it only reads, with that user's own login.
BOT_PATHS = ("/api/bot/",)

_user: contextvars.ContextVar = contextvars.ContextVar("dtc_user", default=None)
_session: contextvars.ContextVar = contextvars.ContextVar("dtc_session", default=None)   # this request's login cookie


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


def server_mode() -> bool:
    """Logins on (the default). Only DTC_MODE=local turns them off (automated tests, developers)."""
    return os.environ.get("DTC_MODE", "server").lower() != "local"


def current() -> dict | None:
    return _user.get()


def username() -> str | None:
    u = current()
    return (u["name"] or u["username"]) if u else None


def set_current(user: dict | None):
    return _user.set(user)


def reset(token) -> None:
    _user.reset(token)


def set_session(cookie: str | None):
    """The login (cookie) of this request, so a change of one's own password or ID keeps this login and ends the others."""
    return _session.set(cookie)


def reset_session(token) -> None:
    _session.reset(token)


def has_role(minimum: str, user: dict | None = None) -> bool:
    u = user or current()
    return bool(u) and ROLES.index(u["role"]) >= ROLES.index(minimum)


def require(minimum: str) -> None:
    """With logins: the logged-in user must have at least this role. Local mode: always fine."""
    if server_mode() and not has_role(minimum):
        raise AuthError(f"This needs the role '{minimum}' (you are {current()['role'] if current() else 'not logged in'}).", 403)


# ---------- permissions ----------

def permissions() -> list[dict]:
    with db.engine().connect() as conn:
        saved = {r["action"]: r for r in conn.execute(select(db.role_permissions)).mappings()}
    return [{"action": a, "label": label, "covers": covers, "default": d,
             "min_role": saved[a]["min_role"] if a in saved else d,
             "updated_by": saved[a]["updated_by"] if a in saved else "",
             "updated_at": saved[a]["updated_at"].isoformat(timespec="seconds") if a in saved and saved[a]["updated_at"] else ""}
            for a, (d, label, covers) in PERMISSIONS.items()]


def min_role(action: str) -> str:
    return next(p["min_role"] for p in permissions() if p["action"] == action)


def user_overrides(uid: int) -> list[dict]:
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.user_permission_overrides).where(
            db.user_permission_overrides.c.user_id == uid
        ).order_by(db.user_permission_overrides.c.action)).mappings()
    return [{"action": r["action"], "effect": r["effect"], "updated_by": r["updated_by"] or "",
             "updated_at": r["updated_at"].isoformat(timespec="seconds") if r["updated_at"] else ""}
            for r in rows]


def save_user_overrides(uid: int, rows: list[dict], by: dict | None) -> list[dict]:
    """Replace a user's explicit allow/deny choices; omitted actions inherit their role default."""
    if not isinstance(rows, list):
        raise AuthError("Overrides must be a list.", 400)
    seen = set()
    overrides = []
    for row in rows:
        if not isinstance(row, dict):
            raise AuthError("Each permission override must be an object.", 400)
        action, effect = row.get("action"), row.get("effect")
        if not isinstance(action, str) or action not in PERMISSIONS:
            raise AuthError(f"Unknown permission '{action}'.", 400)
        if action in seen:
            raise AuthError(f"Permission '{action}' is listed more than once.", 400)
        if effect not in ("inherit", "allow", "deny"):
            raise AuthError("Permission effect must be inherit, allow, or deny.", 400)
        seen.add(action)
        if effect != "inherit":
            overrides.append({"action": action, "effect": effect})

    who = (by or {}).get("username") or "local user"
    with db.engine().begin() as conn:
        target = conn.execute(select(db.users.c.username).where(db.users.c.id == uid)).first()
        if not target:
            raise AuthError(f"User {uid} does not exist.", 404)
        old = {r["action"]: r["effect"] for r in conn.execute(
            select(db.user_permission_overrides).where(db.user_permission_overrides.c.user_id == uid)
        ).mappings()}
        new = {r["action"]: r["effect"] for r in overrides}
        changes = {action: {"old": old.get(action, "inherit"), "new": new.get(action, "inherit")}
                   for action in set(old) | set(new) if old.get(action) != new.get(action)}
        if changes:
            conn.execute(db.user_permission_overrides.delete().where(db.user_permission_overrides.c.user_id == uid))
            if overrides:
                conn.execute(db.user_permission_overrides.insert(), [
                    {"user_id": uid, **row, "updated_by": who} for row in overrides
                ])
            log(conn, "permissions", uid, "user_overrides_updated", {"username": target.username, **changes})
    return user_overrides(uid)


def may(action: str, user: dict | None = None) -> bool:
    if not server_mode():
        return True
    u = user or current()
    if not u:
        return False
    with db.engine().connect() as conn:
        override = conn.execute(select(db.user_permission_overrides.c.effect).where(
            (db.user_permission_overrides.c.user_id == u["id"]) &
            (db.user_permission_overrides.c.action == action)
        )).scalar_one_or_none()
    if override is not None:
        return override == "allow"
    return has_role(min_role(action), u)


def effective_permissions(user: dict | None) -> dict[str, bool]:
    if not server_mode():
        return {action: True for action in PERMISSIONS}
    if not user:
        return {action: False for action in PERMISSIONS}
    defaults = permissions()
    with db.engine().connect() as conn:
        overrides = {r["action"]: r["effect"] for r in conn.execute(
            select(db.user_permission_overrides.c.action, db.user_permission_overrides.c.effect)
            .where(db.user_permission_overrides.c.user_id == user["id"])
        ).mappings()}
    return {p["action"]: overrides[p["action"]] == "allow" if p["action"] in overrides
            else has_role(p["min_role"], user) for p in defaults}


def _permission_denial(action: str, user: dict | None) -> str:
    u = user or current()
    role = u["role"] if u else "no role"
    username = u["username"] if u else "unknown user"
    return (f"'{PERMISSIONS[action][1]}' is not allowed for user ID '{username}' "
            f"(role '{role}', role default '{min_role(action)}'; Admin → Users, roles & permissions).")


def require_perm(action: str) -> None:
    if not may(action):
        raise AuthError(_permission_denial(action, current()), 403)


def save_permissions(rows: list[dict], by: dict | None) -> list[dict]:
    """[{action, min_role}] -> saved; a history record per change."""
    old = {p["action"]: p["min_role"] for p in permissions()}
    changes = {}
    for r in rows:
        a, role = r.get("action"), r.get("min_role")
        if a not in PERMISSIONS:
            raise AuthError(f"Unknown permission '{a}'.", 400)
        if role not in ROLES:
            raise AuthError(f"Role must be one of {', '.join(ROLES)}.", 400)
        if old[a] != role:
            changes[a] = {"old": old[a], "new": role}
    who = (by or {}).get("username") or "local user"
    with db.engine().begin() as conn:
        for a, ch in changes.items():
            conn.execute(db.role_permissions.delete().where(db.role_permissions.c.action == a))
            conn.execute(db.role_permissions.insert().values(action=a, min_role=ch["new"], updated_by=who))
        if changes:
            log(conn, "permissions", 0, "updated", changes)
    return permissions()


def log(conn, entity: str, entity_id: int, action: str, detail: dict | None = None) -> None:
    conn.execute(db.history.insert().values(entity=entity, entity_id=entity_id, action=action, detail=detail or {},
                                            user=username() or "local user"))


# ---------- passwords ----------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def key_file() -> Path:
    return Path(os.environ.get("DTC_PASSWORD_KEY_FILE") or Path(__file__).resolve().parents[2] / "config" / "password_view.key")


def _fernet(create: bool):
    from cryptography.fernet import Fernet
    f = key_file()
    if not f.exists():
        if not create:
            return None
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(Fernet.generate_key())
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    return Fernet(f.read_bytes().strip())


def seal_password(password: str) -> str:
    """The encrypted copy an admin can read (owner's decision 21 Dec 2026)."""
    return _fernet(True).encrypt(password.encode()).decode()


def open_password(sealed: str | None) -> str | None:
    if not sealed:
        return None
    try:
        f = _fernet(False)
        return f.decrypt(sealed.encode()).decode() if f else None
    except Exception:                          # key file replaced or lost: the password cannot be shown
        return None


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, TypeError):
        return False


def _check_new_password(password: str) -> None:
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"The password must have at least {MIN_PASSWORD} characters.", 400)


# ---------- users ----------

def _groups(value) -> list:
    from .scope import GROUPS
    bad = [g for g in (value or []) if g not in GROUPS]
    if bad:
        raise AuthError(f"Unknown tool group {', '.join(map(str, bad))}: use {', '.join(GROUPS)}.", 400)
    return [g for g in GROUPS if g in (value or [])]


def _public(u) -> dict:
    return {"id": u["id"], "username": u["username"], "name": u["name"], "role": u["role"], "active": bool(u["active"]),
            "groups": list(u.get("groups") or []),
            "last_login": u["last_login"].isoformat(timespec="seconds") if u["last_login"] else None}


def _username(username: str) -> str:
    username = (username or "").strip().lower()
    if not username or not username.replace(".", "").replace("_", "").replace("-", "").isalnum():
        raise AuthError("The user name may only have letters, digits, . _ -", 400)
    return username


def create_user(username: str, password: str, role: str = "engineer", name: str = "", groups: list | None = None) -> dict:
    username = _username(username)
    if role not in ROLES:
        raise AuthError(f"Role must be one of {', '.join(ROLES)}.", 400)
    _check_new_password(password)
    with db.engine().begin() as conn:
        if conn.execute(select(db.users.c.id).where(db.users.c.username == username)).first():
            raise AuthError(f"User '{username}' already exists.", 400)
        gl = _groups(groups)
        uid = conn.execute(db.users.insert().values(username=username, name=name.strip(), password_hash=hash_password(password),
                                                     password_view=seal_password(password), role=role,
                                                     active=True, groups=gl)).inserted_primary_key[0]
        log(conn, "user", uid, "created", {"username": username, "role": role, "name": name.strip(), "groups": gl})
    return get_user(uid)


def get_user(uid: int) -> dict:
    with db.engine().connect() as conn:
        u = conn.execute(select(db.users).where(db.users.c.id == uid)).mappings().first()
    if not u:
        raise AuthError(f"User {uid} does not exist.", 404)
    return _public(u)


def list_users(with_passwords: bool = False) -> list[dict]:
    """with_passwords: for an admin only - each user's password, or None when it is not known (set before 21 Dec 2026)."""
    with db.engine().connect() as conn:
        rows = list(conn.execute(select(db.users).order_by(db.users.c.username)).mappings())
    return [_public(u) | ({"password": open_password(u.get("password_view"))} if with_passwords else {}) for u in rows]


def update_user(uid: int, data: dict, by: dict) -> dict:
    vals = {}
    if "role" in data:
        if data["role"] not in ROLES:
            raise AuthError(f"Role must be one of {', '.join(ROLES)}.", 400)
        vals["role"] = data["role"]
    if "active" in data:
        vals["active"] = bool(data["active"])
    if "name" in data:
        vals["name"] = str(data["name"]).strip()
    if "groups" in data:
        vals["groups"] = _groups(data["groups"])
    if data.get("password"):
        _check_new_password(data["password"])
        vals["password_hash"] = hash_password(data["password"])
        vals["password_view"] = seal_password(data["password"])
    with db.engine().begin() as conn:
        old = conn.execute(select(db.users).where(db.users.c.id == uid)).mappings().first()
        if not old:
            raise AuthError(f"User {uid} does not exist.", 404)
        if data.get("username") and _username(data["username"]) != old["username"]:      # the login ID itself
            new = _username(data["username"])
            if conn.execute(select(db.users.c.id).where(db.users.c.username == new)).first():
                raise AuthError(f"User '{new}' already exists.", 400)
            vals["username"] = new
        new_role, new_active = vals.get("role", old["role"]), vals.get("active", old["active"])
        if old["role"] == "admin" and (new_role != "admin" or not new_active):
            others = conn.execute(select(db.users.c.id).where((db.users.c.role == "admin") & db.users.c.active & (db.users.c.id != uid))).first()
            if not others:
                raise AuthError("There must always be one active admin.", 400)
        if vals:
            conn.execute(db.users.update().where(db.users.c.id == uid).values(**vals))
            detail = {k: {"old": old[k], "new": v} for k, v in vals.items() if k not in ("password_hash", "password_view") and (old[k] or ([] if k == "groups" else old[k])) != v}
            if "password_hash" in vals:
                detail["password"] = "changed"
            if detail:
                log(conn, "user", uid, "updated", {"username": old["username"], **detail})
        if "active" in vals and not vals["active"] or "password_hash" in vals or "username" in vals:
            gone = db.sessions.delete().where(db.sessions.c.user_id == uid)            # log the user out everywhere
            mine = _session.get()
            if by and by.get("id") == uid and mine and vals.get("active", True):
                gone = gone.where(db.sessions.c.token_hash != _hash(mine))             # own change: this screen stays logged in
            conn.execute(gone)
    return get_user(uid)


def delete_user(uid: int, by: dict | None) -> dict:
    """Remove a login ID (owner's decision 21 Dec 2026): it can never log in again; its name stays in the history it wrote.
    Not yourself, and never the last active admin."""
    with db.engine().begin() as conn:
        old = conn.execute(select(db.users).where(db.users.c.id == uid)).mappings().first()
        if not old:
            raise AuthError(f"User {uid} does not exist.", 404)
        if by and by.get("id") == uid:
            raise AuthError("You cannot delete your own ID.", 400)
        if old["role"] == "admin" and old["active"]:
            others = conn.execute(select(db.users.c.id).where((db.users.c.role == "admin") & db.users.c.active & (db.users.c.id != uid))).first()
            if not others:
                raise AuthError("There must always be one active admin.", 400)
        conn.execute(db.sessions.delete().where(db.sessions.c.user_id == uid))
        conn.execute(db.user_permission_overrides.delete().where(db.user_permission_overrides.c.user_id == uid))
        conn.execute(db.users.delete().where(db.users.c.id == uid))
        log(conn, "user", uid, "deleted", {"username": old["username"], "name": old["name"], "role": old["role"]})
    return {"deleted": old["username"]}


# ---------- sessions ----------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(username: str, password: str) -> tuple[str, dict]:
    username = (username or "").strip().lower()
    with db.engine().begin() as conn:
        u = conn.execute(select(db.users).where(db.users.c.username == username)).mappings().first()
        ok = u is not None and u["active"] and check_password(password or "", u["password_hash"])
        if u is None:
            check_password(password or "", "scrypt$00$00")              # similar timing for unknown users
        if not ok:
            raise AuthError("Wrong user name or password.", 401)
        token = secrets.token_urlsafe(32)
        conn.execute(db.sessions.insert().values(token_hash=_hash(token), user_id=u["id"], expires_at=datetime.utcnow() + timedelta(hours=SESSION_HOURS)))
        conn.execute(db.sessions.delete().where(db.sessions.c.expires_at < datetime.utcnow()))
        conn.execute(db.users.update().where(db.users.c.id == u["id"]).values(last_login=datetime.utcnow()))
    return token, _public(u)


def user_of(token: str | None) -> dict | None:
    if not token:
        return None
    with db.engine().connect() as conn:
        row = conn.execute(select(db.users, db.sessions.c.expires_at).join(db.sessions, db.sessions.c.user_id == db.users.c.id)
                           .where(db.sessions.c.token_hash == _hash(token))).mappings().first()
    now = datetime.utcnow()
    if not row or not row["active"] or row["expires_at"] < now:
        return None
    if row["expires_at"] - now < timedelta(hours=SESSION_HOURS / 2):   # in use: the login stays (ends 12 h after the last use)
        with db.engine().begin() as conn:
            conn.execute(db.sessions.update().where(db.sessions.c.token_hash == _hash(token))
                         .values(expires_at=now + timedelta(hours=SESSION_HOURS)))
    return _public(row)


def confirm_admin(password: str) -> None:
    """The logged-in user is an admin and typed their own password again. The password is only compared, never kept or logged."""
    u = current()
    if not server_mode() or not u:
        raise AuthError("Logins are switched off here, so there is no admin password to check. Delete the parts one by one.", 403)
    require("admin")
    with db.engine().connect() as conn:
        stored = conn.execute(select(db.users.c.password_hash).where(db.users.c.id == u["id"])).scalar()
    if not check_password(password or "", stored or ""):
        raise AuthError("Wrong admin password. Nothing was deleted.", 400)


def logout(token: str | None) -> None:
    if token:
        with db.engine().begin() as conn:
            conn.execute(db.sessions.delete().where(db.sessions.c.token_hash == _hash(token)))


def change_password(user: dict, old: str, new: str) -> None:
    with db.engine().connect() as conn:
        u = conn.execute(select(db.users).where(db.users.c.id == user["id"])).mappings().first()
    if not check_password(old or "", u["password_hash"]):
        raise AuthError("The old password is wrong.", 400)
    update_user(user["id"], {"password": new}, user)


def bootstrap_admin() -> str | None:
    """Server mode with no users yet: create the first admin from DTC_ADMIN_PASSWORD (user name DTC_ADMIN_USER, default admin)."""
    with db.engine().connect() as conn:
        if conn.execute(select(db.users.c.id).limit(1)).first():
            return None
    pw = os.environ.get("DTC_ADMIN_PASSWORD")
    if not pw:
        return None
    u = create_user(os.environ.get("DTC_ADMIN_USER", "admin"), pw, "admin", "Administrator")
    return u["username"]


def has_users() -> bool:
    with db.engine().connect() as conn:
        return conn.execute(select(db.users.c.id).limit(1)).first() is not None


def setup_first_admin(username: str, password: str, name: str = "") -> dict:
    """First start: create the first admin. Refused as soon as any user exists."""
    if has_users():
        raise AuthError("The first admin already exists. Log in instead.", 400)
    return create_user(username, password, "admin", name or "Administrator")


def reset_password(username: str, password: str) -> dict:
    """Command line (the PC owner): new password for a user, e.g. a forgotten admin password; the user is made active again."""
    with db.engine().connect() as conn:
        u = conn.execute(select(db.users).where(db.users.c.username == (username or "").strip().lower())).mappings().first()
    if not u:
        raise AuthError(f"User '{username}' does not exist.", 404)
    return update_user(u["id"], {"password": password, "active": True}, None)


# ---------- request rules ----------

def needs_login(path: str) -> bool:
    return not path.startswith(PUBLIC_PREFIXES)


def action_for(method: str, path: str) -> str | None:
    """The permission a request needs (None = any logged-in user)."""
    if path.startswith(("/api/users", "/api/admin/users", "/api/admin/bot", "/api/admin/permissions")):
        return None
    if method in ("GET", "HEAD", "OPTIONS"):
        if path.startswith("/api/admin/activity"):
            return "view_activity"
        if path.startswith("/api/admin/backups"):
            return "backups"
        if path.startswith(SECRET_PAGES + SECRET_PATHS) and not path.startswith(OPEN_PATHS):
            return "see_master_data"
        return None
    if path in ("/api/auth/logout", "/api/auth/password") or path.startswith(CALC_PATHS) or path.startswith(BOT_PATHS):
        return None
    if path == "/api/admin/update":
        return "update_app"
    if path.startswith("/api/admin/backups"):
        return "backups"
    if method == "DELETE" and path.startswith("/api/projects/"):
        return "delete_project"
    if path == "/api/parts/delete-many" or (method == "DELETE" and path.startswith("/api/parts/") and path.count("/") == 3):
        return "delete_part"
    if path.startswith("/api/suppliers") or (path.startswith("/api/parts/") and "/suppliers" in path):
        return "manage_suppliers"
    if path.startswith(MASTER_PATHS):
        return "edit_master_data"
    if path == "/api/trace/save-default":
        return None                     # trace_edit checks edit_rates or edit_master_data, by what is corrected
    if path == "/api/rates/status":
        return None                     # rates.set_status checks edit_rates, and approve_rates for an approval
    if path.startswith(RATE_PATHS):
        return "edit_rates"
    return "change_data"


def allowed(user: dict, method: str, path: str) -> str | None:
    """None if allowed, else the reason."""
    if path.startswith(ADMIN_PREFIXES) and not has_role("admin", user):
        return "Managing users and permissions needs the role 'admin'."
    action = action_for(method, path)
    if action and not may(action, user):
        return _permission_denial(action, user)
    return None
