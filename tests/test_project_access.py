"""R6-4a: project access. Every project is open to everyone; the admin or the owner can mark it limited and pick people
with View (see only) or Edit (change, as far as their role allows). Head sees everything (owner's answer)."""
from backend.app import auth
from tests.test_scope import _part, _user
from tests.test_server_mode import PW, login, server  # noqa: F401  (fixture)


def _as(c, who):
    c.post("/api/auth/logout")
    assert login(c, who).status_code == 200, who


def _ids(c):
    return {p["code"] for p in c.get("/api/projects").json()}


def _codes(c, q):
    return [p["part_code"] for p in c.get("/api/parts", params={"q": q}).json()["rows"]]


def test_limited_project_is_seen_only_by_the_picked_people(server):
    users = {u: _user(server, u, role, []) for u, role in
             (("own1", "engineer"), ("vw1", "engineer"), ("ed1", "engineer"), ("rov", "viewer"), ("oth", "engineer"),
              ("appr", "approver"), ("hod1", "head"))}
    _as(server, "own1")
    p = server.post("/api/projects", json={"code": "SECRET", "name": "New customer, not public yet"}).json()
    assert _part(server, p["id"], "plastic_cover.step", "ABS", "injection_moulding", "SEC-1").status_code == 200
    part = server.get("/api/parts", params={"q": "SEC-1"}).json()["rows"][0]
    file_id = server.get(f"/api/parts/{part['id']}").json()["revisions"][0]["file_id"]
    vid = next(v["id"] for v in server.post(f"/api/projects/{p['id']}/variants", json={"code": "V1", "name": "v"}).json()["variants"])
    capex_id = server.post(f"/api/projects/{p['id']}/capex", json={"kind": "other", "description": "Gauges", "amount_inr": 5000,
                                                                   "need_by": "2027-01-15"}).json()["id"]
    sup = server.post("/api/suppliers", json={"name": "Secret supplier"}).json()
    assert server.post(f"/api/parts/{part['id']}/suppliers", json={"supplier_id": sup["id"], "role": "main"}).status_code == 200

    # 1. open to everyone, as before
    _as(server, "oth")
    assert "SECRET" in _ids(server) and _codes(server, "SEC-1") == ["SEC-1"]

    # 2. only the owner or the admin may change who sees it
    acc = server.get(f"/api/projects/{p['id']}/access").json()
    assert acc["can_manage"] is False and acc["people"] == [] and acc["limited"] is False
    r = server.put(f"/api/projects/{p['id']}/access", json={"limited": True})
    assert r.status_code == 403 and "owner" in r.json()["detail"]
    _as(server, "own1")
    acc = server.get(f"/api/projects/{p['id']}/access").json()
    assert acc["can_manage"] is True and acc["owner_login"] == "own1" and {u["username"] for u in acc["people"]} >= set(users)
    r = server.put(f"/api/projects/{p['id']}/access", json={"limited": True, "members": [
        {"user_id": users["vw1"]["id"], "level": "view"}, {"user_id": users["ed1"]["id"], "level": "edit"},
        {"user_id": users["rov"]["id"], "level": "edit"}]})
    assert r.status_code == 200, r.text
    assert r.json()["limited"] is True and {m["username"]: m["level"] for m in r.json()["members"]} == {"vw1": "view", "ed1": "edit", "rov": "edit"}
    bad = server.put(f"/api/projects/{p['id']}/access", json={"members": [{"user_id": users["vw1"]["id"], "level": "owner"}]})
    assert bad.status_code == 400 and "View or Edit" in bad.json()["detail"]
    assert "SECRET" in _ids(server)                                             # the owner keeps seeing it

    # 3. someone not picked: the project does not exist for them, anywhere
    for who in ("oth", "appr"):
        _as(server, who)
        assert "SECRET" not in _ids(server), who
        assert _codes(server, "SEC-1") == [], who
        for url in (f"/api/projects/{p['id']}", f"/api/projects/{p['id']}/dashboard", f"/api/parts/{part['id']}",
                    f"/api/files/{file_id}", f"/api/variants/{vid}/bom", f"/api/projects/{p['id']}/access"):
            r = server.get(url)
            assert r.status_code == 403 and "limited" in r.json()["detail"], (who, url, r.text)
        assert server.put(f"/api/capex/{capex_id}", json={"amount_inr": 1}).status_code == 403
        assert all(x["part_code"] != "SEC-1" for x in server.get("/api/output-packs").json().get("parts", []))
        assert server.get(f"/api/suppliers/{sup['id']}").json()["parts"] == []
        r = _part(server, p["id"], "plastic_cover.step", "ABS", "injection_moulding", "SEC-X")
        assert r.status_code == 403 and "limited" in r.json()["detail"]
    acts = server.get("/api/admin/activity", params={"limit": 1000}).json()["rows"]       # approver: activity log
    assert not [a for a in acts if a["name"] in ("SECRET", "SEC-1")]

    # 4. head and admin see everything
    for who in ("hod1", "admin"):
        _as(server, who)
        assert "SECRET" in _ids(server) and _codes(server, "SEC-1") == ["SEC-1"], who
        assert server.get(f"/api/parts/{part['id']}").status_code == 200
    acts = server.get("/api/admin/activity", params={"limit": 1000}).json()["rows"]
    assert any(a["action"] == "access_changed" and a["name"] == "SECRET" for a in acts)       # every change is in the history

    # 5. View: sees it, changes nothing
    _as(server, "vw1")
    assert "SECRET" in _ids(server) and _codes(server, "SEC-1") == ["SEC-1"]
    assert server.get(f"/api/parts/{part['id']}").status_code == 200
    assert server.get(f"/api/files/{file_id}").status_code == 200
    r = server.put(f"/api/parts/{part['id']}", json={"notes": "view tries"})
    assert r.status_code == 403 and "View access" in r.json()["detail"]
    assert server.post(f"/api/projects/{p['id']}/variants", json={"code": "V2", "name": "x"}).status_code == 403
    assert server.put(f"/api/capex/{capex_id}", json={"amount_inr": 1}).status_code == 403
    r = _part(server, p["id"], "plastic_cover.step", "ABS", "injection_moulding", "SEC-V")
    assert r.status_code == 403 and "View access" in r.json()["detail"]
    assert server.put(f"/api/projects/{p['id']}/access", json={"limited": False}).status_code == 403   # not owner / admin

    # 6. Edit: changes it, as the role allows
    _as(server, "ed1")
    assert server.put(f"/api/parts/{part['id']}", json={"notes": "edited by ed1"}).status_code == 200
    assert server.put(f"/api/projects/{p['id']}/access", json={"limited": False}).status_code == 403   # Edit is not owner
    _as(server, "rov")                                                       # a viewer given Edit stays a viewer
    assert "SECRET" in _ids(server)
    assert server.put(f"/api/parts/{part['id']}", json={"notes": "viewer tries"}).status_code == 403

    # 7. the admin opens it again: everyone sees it
    _as(server, "admin")
    assert server.put(f"/api/projects/{p['id']}/access", json={"limited": False}).json()["limited"] is False
    _as(server, "oth")
    assert "SECRET" in _ids(server) and server.get(f"/api/parts/{part['id']}").status_code == 200
    server.post("/api/auth/logout")


def test_logins_off_has_no_limits(monkeypatch):
    """One user on one computer (DTC_MODE=local): no project is hidden, as before."""
    monkeypatch.setenv("DTC_MODE", "local")
    from backend.app import scope
    assert not auth.server_mode()
    assert scope.groups() is None and scope.hidden_projects() == frozenset()


def test_tool_groups_still_apply_inside_a_limited_project(server):
    users = {u: _user(server, u, "engineer", g) for u, g in (("own2", []), ("sm2", ["sheet_metal"]))}
    _as(server, "own2")
    p = server.post("/api/projects", json={"code": "LIM2", "name": "Limited, two groups"}).json()
    assert _part(server, p["id"], "plastic_cover.step", "ABS", "injection_moulding", "L2-PL").status_code == 200
    assert _part(server, p["id"], "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", "L2-SM").status_code == 200
    assert server.put(f"/api/projects/{p['id']}/access", json={"limited": True, "members": [
        {"user_id": users["sm2"]["id"], "level": "edit"}]}).status_code == 200
    _as(server, "sm2")
    assert "LIM2" in _ids(server)
    assert _codes(server, "L2-") == ["L2-SM"]                                  # picked, but only their tool group
    server.post("/api/auth/logout")


def test_same_display_name_is_not_the_owner(server):
    """The owner is the login that made the project, not anyone who has the same display name."""
    login(server)
    for u in ("own3", "twin3"):
        assert server.post("/api/users", json={"username": u, "password": PW, "role": "engineer", "name": "Ravi Kumar"}).status_code == 200
    _as(server, "own3")
    p = server.post("/api/projects", json={"code": "TWIN", "name": "Same name test"}).json()
    assert server.put(f"/api/projects/{p['id']}/access", json={"limited": True, "members": []}).status_code == 200
    _as(server, "twin3")
    assert "TWIN" not in _ids(server)
    assert server.get(f"/api/projects/{p['id']}").status_code == 403
    server.post("/api/auth/logout")
