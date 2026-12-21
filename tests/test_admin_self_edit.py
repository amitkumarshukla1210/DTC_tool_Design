"""Admin changes their own password or user ID on Admin -> Users (owner's log, 21 Dec 2026).

Root cause: a new password or ID ends every login of that user, also the screen the admin is working on, with no
message; Save then answered "Please log in." Fix: one's own change keeps this login and ends the others."""

from fastapi.testclient import TestClient

from backend.app.main import app
from tests.test_admin_users_table import PW, login, server  # noqa: F401  (fixture)


def _me(c):
    return c.get("/api/auth/me").json()["user"]


def test_own_password_keeps_this_login_and_ends_the_others(server):
    assert login(server).status_code == 200
    me = _me(server)
    with TestClient(app) as other:                               # the same admin on a second device
        assert login(other).status_code == 200
        r = server.put(f"/api/users/{me['id']}", json={"password": "Admin-new-pass-9", "role": "admin", "active": True, "groups": []})
        assert r.status_code == 200, r.text
        assert server.get("/api/users").status_code == 200        # this screen stays logged in
        r = server.put(f"/api/users/{me['id']}", json={"name": "Amit"})   # a second Save works
        assert r.status_code == 200 and r.json()["name"] == "Amit"
        assert other.get("/api/users").status_code == 401         # the other device is logged out
    server.post("/api/auth/logout")
    assert login(server).status_code == 401                       # old password refused
    assert login(server, password="Admin-new-pass-9").status_code == 200
    row = next(u for u in server.get("/api/users").json() if u["id"] == me["id"])
    assert row["password"] == "Admin-new-pass-9"                  # the 👁 shows the new one


def test_own_user_id_change_keeps_this_login(server):
    login(server)
    me = _me(server)
    r = server.put(f"/api/users/{me['id']}", json={"username": "amit.admin", "role": "admin", "active": True, "groups": []})
    assert r.status_code == 200, r.text
    assert _me(server)["username"] == "amit.admin"
    server.post("/api/auth/logout")
    assert login(server).status_code == 401
    assert login(server, "amit.admin").status_code == 200


def test_my_password_tab_keeps_this_login(server):
    login(server)
    r = server.post("/api/auth/password", json={"old": PW, "new": "Admin-other-pw-7"})
    assert r.status_code == 200, r.text
    assert server.get("/api/users").status_code == 200


def test_editing_another_user_still_logs_that_user_out(server):
    login(server)
    uid = server.post("/api/users", json={"username": "ravi", "password": "Ravi-first-pw1", "role": "engineer"}).json()["id"]
    with TestClient(app) as ravi:
        assert login(ravi, "ravi", "Ravi-first-pw1").status_code == 200
        assert server.put(f"/api/users/{uid}", json={"password": "Ravi-second-pw2", "role": "engineer", "active": True, "groups": []}).status_code == 200
        assert ravi.get("/api/auth/me").json().get("user") is None or ravi.get("/api/projects").status_code == 401
        assert login(ravi, "ravi", "Ravi-second-pw2").status_code == 200
    assert server.get("/api/users").status_code == 200            # the admin is not affected


def test_blocking_yourself_is_not_a_way_round(server):
    """Blocking a login still ends all its sessions (unchanged rule); the last admin cannot block themselves anyway."""
    login(server)
    me = _me(server)
    r = server.put(f"/api/users/{me['id']}", json={"active": False, "role": "admin", "groups": []})
    assert r.status_code in (400, 403, 409) or server.get("/api/users").status_code == 401
