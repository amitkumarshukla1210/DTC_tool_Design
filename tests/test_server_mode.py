from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from backend.app import auth, projects_db, server_tools
from backend.app.main import app

PW = "correct horse battery"


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("DTC_MODE", "server")
    monkeypatch.setenv("DTC_ADMIN_PASSWORD", PW)
    with TestClient(app) as c:            # the startup hook creates the first admin from DTC_ADMIN_PASSWORD
        yield c


def login(c, user="admin", password=PW):
    return c.post("/api/auth/login", json={"username": user, "password": password})


def make(c, username, role):
    assert login(c).status_code == 200
    r = c.post("/api/users", json={"username": username, "password": PW, "role": role, "name": username.title()})
    assert r.status_code == 200, r.text
    c.post("/api/auth/logout")


def test_local_mode_needs_no_login():
    c = TestClient(app)
    assert c.get("/api/projects").status_code == 200
    me = c.get("/api/auth/me").json()
    assert me["mode"] == "local" and me["user"] is None and me["version"] == "V1"
    assert all(me["permissions"].values())


def test_server_mode_blocks_everything_until_login(server):
    assert server.get("/api/projects").status_code == 401
    page = server.get("/dashboard", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/login"
    assert server.get("/login").status_code == 200 and server.get("/api/server/health").json()["mode"] == "server"
    assert login(server, password="wrong password!").status_code == 401
    assert login(server, user="nobody").status_code == 401
    assert login(server).status_code == 200
    me = server.get("/api/auth/me").json()
    assert me["mode"] == "server" and me["user"]["username"] == "admin" and me["user"]["role"] == "admin"
    assert me["permissions"]["update_app"] is True
    assert server.get("/api/projects").status_code == 200
    server.post("/api/auth/logout")
    assert server.get("/api/projects").status_code == 401


def test_roles_decide_who_may_change_what(server):
    make(server, "vera", "viewer")
    make(server, "eric", "engineer")
    make(server, "alan", "approver")
    login(server, "vera")
    assert server.get("/api/projects").status_code == 200
    r = server.post("/api/projects", json={"code": "V1", "name": "x"})
    assert r.status_code == 403 and "viewer" in r.json()["detail"]
    assert server.get("/api/users").status_code == 403
    server.post("/api/auth/logout")

    login(server, "eric")
    p = server.post("/api/projects", json={"code": "E1", "name": "Engineer project"})
    assert p.status_code == 200
    draft = server.post("/api/rates", json={"category": "material", "item": "ZZZ", "country": "IN", "value": 10, "unit": "INR/kg", "currency": "INR"}).json()
    assert draft["status"] == "draft"
    r = server.post("/api/rates", json={"category": "material", "item": "ZZ2", "country": "IN", "value": 10, "unit": "INR/kg", "currency": "INR", "approve": True})
    assert r.status_code == 403 and "approver" in r.json()["detail"]
    assert server.post("/api/rates/status", json={"ids": [draft["id"]], "status": "approved"}).status_code == 403
    server.post("/api/auth/logout")

    login(server, "alan")
    ok = server.post("/api/rates/status", json={"ids": [draft["id"]], "status": "approved"})
    assert ok.status_code == 200 and ok.json()[0]["approved_by"] == "Alan"             # the logged-in approver, not a typed name


def test_history_records_the_logged_in_user(server):
    make(server, "eric", "engineer")
    login(server, "eric")
    pid = server.post("/api/projects", json={"code": "H1", "name": "History"}).json()["id"]
    part = server.post(f"/api/projects/{pid}/variants", json={"code": "STD", "name": "Std"})
    assert part.status_code == 200
    from backend.app import register
    with projects_db.engine().connect() as c:
        who = {r["user"] for r in c.execute(select(projects_db.history)).mappings() if r["entity"] == "project"}
    assert "Eric" in who


def test_user_management_rules(server):
    login(server)
    users = server.get("/api/users").json()
    admin_id = users[0]["id"]
    assert server.post("/api/users", json={"username": "short", "password": "tiny", "role": "viewer"}).status_code == 400
    assert server.post("/api/users", json={"username": "x", "password": PW, "role": "boss"}).status_code == 400
    assert server.post("/api/users", json={"username": "admin", "password": PW, "role": "viewer"}).status_code == 400
    assert server.put(f"/api/users/{admin_id}", json={"role": "viewer"}).status_code == 400          # the last admin cannot be demoted
    assert server.put(f"/api/users/{admin_id}", json={"active": False}).status_code == 400
    make(server, "bob", "engineer")
    login(server)
    bob = next(u for u in server.get("/api/users").json() if u["username"] == "bob")
    server.post("/api/auth/logout")
    login(server, "bob")
    assert server.get("/api/projects").status_code == 200
    login(server)
    server.put(f"/api/users/{bob['id']}", json={"active": False})
    server.post("/api/auth/logout")
    assert login(server, "bob").status_code == 401                                                    # deactivated: cannot log in
    login(server)
    server.put(f"/api/users/{bob['id']}", json={"active": True, "password": "another long password"})
    server.post("/api/auth/logout")
    assert login(server, "bob", "another long password").status_code == 200
    r = server.post("/api/auth/password", json={"old": "wrong", "new": "yet another password"})
    assert r.status_code == 400
    assert server.post("/api/auth/password", json={"old": "another long password", "new": "yet another password"}).status_code == 200
    server.post("/api/auth/logout")
    assert login(server, "bob", "yet another password").status_code == 200


def test_passwords_are_hashed_and_sessions_expire(server):
    h = auth.hash_password(PW)
    assert PW not in h and auth.check_password(PW, h) and not auth.check_password("x", h) and h != auth.hash_password(PW)
    login(server)
    cookie = server.cookies.get(auth.COOKIE)
    with projects_db.engine().begin() as c:
        c.execute(projects_db.sessions.update().values(expires_at=datetime(2000, 1, 1)))
    assert auth.user_of(cookie) is None and server.get("/api/projects").status_code == 401


def test_migrate_projects_copies_everything_and_refuses_a_filled_target(tmp_path, monkeypatch):
    c = TestClient(app)
    pid = c.post("/api/projects", json={"code": "MG", "name": "Migrate"}).json()["id"]
    c.post(f"/api/projects/{pid}/variants", json={"code": "STD", "name": "Std"})
    src = projects_db.database_url()
    dst = f"sqlite:///{tmp_path / 'copy.sqlite'}"
    counts = server_tools.migrate(src, dst)
    assert counts["projects"] == 1 and counts["variants"] == 1 and counts["history"] >= 2
    with create_engine(dst).connect() as conn:
        assert conn.execute(select(func.count()).select_from(projects_db.projects)).scalar() == 1
        assert conn.execute(select(projects_db.projects.c.code)).scalar() == "MG"
    with pytest.raises(ValueError, match="not empty"):
        server_tools.migrate(src, dst)
    with pytest.raises(ValueError, match="same database"):
        server_tools.migrate(src, src)


def test_cli_create_user_and_check(capsys):
    assert server_tools.main(["create-user", "cli.user", "--role", "approver", "--password", PW]) == 0
    assert "approver" in capsys.readouterr().out
    assert server_tools.main(["create-user", "cli.user", "--password", PW]) == 1
    assert server_tools.main(["check"]) == 0 and projects_db.engine().dialect.name in capsys.readouterr().out


def test_a_session_in_use_is_extended(server):
    """Stage 74c: the login ends 12 h after the last use, not 12 h after logging in."""
    from datetime import timedelta
    login(server)
    cookie = server.cookies.get(auth.COOKIE)
    soon = datetime.utcnow() + timedelta(hours=1)
    with projects_db.engine().begin() as c:
        c.execute(projects_db.sessions.update().values(expires_at=soon))
    assert server.get("/api/projects").status_code == 200
    with projects_db.engine().connect() as c:
        exp = c.execute(select(func.max(projects_db.sessions.c.expires_at))).scalar()
    assert exp > soon + timedelta(hours=auth.SESSION_HOURS - 2) and auth.user_of(cookie)
