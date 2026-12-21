"""Admin users table (owner's request 21 Dec 2026): User name, User ID, password seen by the admin only, Edit / Save / Delete.

Decisions: the admin sees every password (an encrypted copy, key outside the database); the login check stays one-way;
Delete removes the login ID and keeps its name in the history; columns role, tool groups, active, last login stay."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app import auth, projects_db as db
from backend.app.main import app

PW = "correct horse battery"


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("DTC_MODE", "server")
    monkeypatch.setenv("DTC_ADMIN_PASSWORD", PW)
    with TestClient(app) as c:
        yield c


def login(c, user="admin", password=PW):
    return c.post("/api/auth/login", json={"username": user, "password": password})


def test_admin_sees_every_password_and_others_cannot(server):
    assert login(server).status_code == 200
    r = server.post("/api/users", json={"username": "ravi.k", "password": "Ravi-first-pw1", "role": "engineer", "name": "Ravi Kumar"})
    assert r.status_code == 200 and "password" not in r.json()                  # never in an ordinary user answer
    rows = {u["username"]: u for u in server.get("/api/users").json()}
    assert rows["ravi.k"]["password"] == "Ravi-first-pw1" and rows["ravi.k"]["name"] == "Ravi Kumar"
    assert rows["admin"]["password"] == PW
    # the database holds no readable password: one-way hash + encrypted copy only
    with db.engine().connect() as conn:
        raw = conn.execute(select(db.users).where(db.users.c.username == "ravi.k")).mappings().first()
    assert "Ravi-first-pw1" not in str(dict(raw)) and raw["password_view"] and raw["password_hash"].startswith("scrypt$")
    assert auth.key_file().exists()
    # an engineer cannot list users or passwords
    server.post("/api/auth/logout")
    assert login(server, "ravi.k", "Ravi-first-pw1").status_code == 200
    assert server.get("/api/users").status_code == 403
    assert server.delete("/api/users/1").status_code == 403


def test_edit_save_changes_name_id_and_password(server):
    login(server)
    uid = server.post("/api/users", json={"username": "sunil", "password": "Sunil-first-1", "role": "viewer"}).json()["id"]
    r = server.put(f"/api/users/{uid}", json={"name": "Sunil Rao", "username": "sunil.rao", "password": "Sunil-second-2",
                                               "role": "engineer", "active": True, "groups": []})
    assert r.status_code == 200, r.text
    row = next(u for u in server.get("/api/users").json() if u["id"] == uid)
    assert (row["username"], row["name"], row["role"], row["password"]) == ("sunil.rao", "Sunil Rao", "engineer", "Sunil-second-2")
    server.post("/api/auth/logout")
    assert login(server, "sunil", "Sunil-second-2").status_code == 401                 # old ID gone
    assert login(server, "sunil.rao", "Sunil-first-1").status_code == 401             # old password gone
    assert login(server, "sunil.rao", "Sunil-second-2").status_code == 200
    server.post("/api/auth/logout")
    login(server)
    # an ID already in use is refused; a short password is refused
    server.post("/api/users", json={"username": "neha", "password": "Neha-first-pw1"})
    assert server.put(f"/api/users/{uid}", json={"username": "neha"}).status_code == 400
    assert server.put(f"/api/users/{uid}", json={"password": "short"}).status_code == 400
    # the change is in the activity log without any password
    log = str(server.get("/api/admin/activity").json())
    assert "sunil.rao" in log and "Sunil-second-2" not in log


def test_delete_removes_login_keeps_history_and_protects_admin(server):
    login(server)
    uid = server.post("/api/users", json={"username": "temp.user", "password": "Temp-user-pw1", "role": "engineer"}).json()["id"]
    r = server.delete(f"/api/users/{uid}")
    assert r.status_code == 200 and r.json() == {"deleted": "temp.user"}
    assert all(u["username"] != "temp.user" for u in server.get("/api/users").json())
    server.post("/api/auth/logout")
    assert login(server, "temp.user", "Temp-user-pw1").status_code == 401
    login(server)
    assert "temp.user" in str(server.get("/api/admin/activity").json())               # history keeps the name
    me = server.get("/api/auth/me").json()["user"]
    assert server.delete(f"/api/users/{me['id']}").status_code == 400                 # not yourself
    assert server.delete("/api/users/9999").status_code == 404


def test_a_password_set_before_is_not_known_until_set_again(server):
    login(server)
    uid = server.post("/api/users", json={"username": "old.user", "password": "Old-user-pw-1"}).json()["id"]
    with db.engine().begin() as conn:                                                  # as stored before this change
        conn.execute(db.users.update().where(db.users.c.id == uid).values(password_view=None))
    row = next(u for u in server.get("/api/users").json() if u["id"] == uid)
    assert row["password"] is None
    server.put(f"/api/users/{uid}", json={"password": "Old-user-new-2"})
    assert next(u for u in server.get("/api/users").json() if u["id"] == uid)["password"] == "Old-user-new-2"


def test_lost_key_file_shows_not_known_and_login_still_works(server):
    login(server)
    server.post("/api/users", json={"username": "kiran", "password": "Kiran-first-pw1"})
    auth.key_file().unlink()
    assert next(u for u in server.get("/api/users").json() if u["username"] == "kiran")["password"] is None
    server.post("/api/auth/logout")
    assert login(server, "kiran", "Kiran-first-pw1").status_code == 200


def test_user_changes_own_password_admin_sees_the_new_one(server):
    login(server)
    server.post("/api/users", json={"username": "asha", "password": "Asha-first-pw1"})
    server.post("/api/auth/logout")
    login(server, "asha", "Asha-first-pw1")
    assert server.post("/api/auth/password", json={"old": "Asha-first-pw1", "new": "Asha-second-pw2"}).status_code == 200
    server.post("/api/auth/logout")
    login(server)
    assert next(u for u in server.get("/api/users").json() if u["username"] == "asha")["password"] == "Asha-second-pw2"
