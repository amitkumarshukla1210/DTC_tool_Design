"""Adding and opening a part does not wait for its costs (owner's request, 31 Dec 2026: "loading part, importing part from 3D and add
to part list taking too much time"). A made-up part; every test does what a user does."""
import json
import threading

import cadquery as cq
import pytest

from backend.app import cost_later, mould_db, register, side_actions
from tests.test_rm_cost import client, project


def upload(tmp_path, code):
    """A housing with a hole through its side wall: one slide."""
    f = tmp_path / "housing.step"
    s = cq.Workplane("XY").box(80, 60, 40).faces("<Z").shell(-2.5).cut(cq.Workplane("YZ").circle(6).extrude(60))
    cq.exporters.export(s, str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("housing.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project(code)["id"], "items": {m["root"]: {
        "material": "ABS", "process": "injection_moulding", "part_code": code}}})
    assert r.status_code == 200, r.text
    return r.json()


def row(code):
    return next(r for r in client.get(f"/api/parts?q={code}").json()["rows"] if r["part_code"] == code)


@pytest.fixture
def held(monkeypatch):
    """The costs are worked out behind, and only when the test lets them go."""
    go, real = threading.Event(), register.refresh_costs
    monkeypatch.setenv("DTC_COSTS_LATER", "1")
    monkeypatch.setattr(register, "refresh_costs", lambda ids, why: (go.wait(60), real(ids, why)))
    yield go
    go.set()
    for i in cost_later.to_do():
        cost_later.ready(i, 60)


def test_the_part_is_in_the_list_before_its_costs_are_ready(tmp_path, held):
    r = upload(tmp_path, "FAST1")
    pid = r["part_ids"][0]
    assert r["costs_to_do"] == 1 and client.get("/api/costs-to-do").json()["ids"] == [pid]
    a = row("FAST1")
    assert a["costing"] and a["rm_cost_inr"] is None and a["tool_cost_inr"] is None
    b = client.get(f"/api/parts/{pid}?brief=true").json()                        # its name and picture do not wait
    assert b["part_code"] == "FAST1" and b["thumbnail_file_id"] and "tool" not in b
    held.set()
    p = client.get(f"/api/parts/{pid}").json()                                    # the whole page waits for the one calculation
    assert p["tool"]["latest"]["tool_cost_inr"] > 0 and not p["tool"]["outdated"] and p["tool"]["versions"] == 1
    a = row("FAST1")
    assert not a["costing"] and a["rm_cost_inr"] > 0 and a["tool_cost_inr"] == pytest.approx(p["tool"]["latest"]["tool_cost_inr"])
    assert client.get("/api/costs-to-do").json()["ids"] == [] and not cost_later._file().exists()


def test_behind_and_at_once_give_the_same_cost(tmp_path, held, monkeypatch):
    held.set()
    a = upload(tmp_path, "FAST2")["part_ids"][0]
    cost_later.ready(a)
    monkeypatch.setenv("DTC_COSTS_LATER", "0")
    assert upload(tmp_path, "FAST3")["costs_to_do"] == 0
    x, y = row("FAST2"), row("FAST3")
    assert (x["rm_cost_inr"], x["tool_cost_inr"]) == pytest.approx((y["rm_cost_inr"], y["tool_cost_inr"]))


def test_closing_the_app_in_between_loses_nothing(tmp_path, monkeypatch):
    real = register.refresh_costs
    monkeypatch.setattr(register, "refresh_costs", lambda ids, why: None)          # the app was closed before the costs were made
    pid = upload(tmp_path, "FAST4")["part_ids"][0]
    assert row("FAST4")["tool_cost_inr"] is None
    monkeypatch.setattr(register, "refresh_costs", real)
    monkeypatch.setenv("DTC_COSTS_LATER", "1")
    cost_later._file().write_text(f'[{{"id": 99999, "reason": "deleted since"}}, {{"id": {pid}, "reason": "imported from a 3D file"}}]')
    cost_later.resume()                                                           # what the app start does
    assert cost_later.ready(pid, 60) and row("FAST4")["tool_cost_inr"] > 0


def test_one_part_that_fails_does_not_stop_the_next(tmp_path, monkeypatch):
    done = []

    def costs(ids, why):
        if ids == [1]:
            raise ValueError("made-up fault")
        done.extend(ids)
    monkeypatch.setenv("DTC_COSTS_LATER", "1")
    monkeypatch.setattr(register, "refresh_costs", costs)
    cost_later._file().parent.mkdir(parents=True, exist_ok=True)
    cost_later._file().write_text('[{"id": 1, "reason": "x"}, {"id": 2, "reason": "x"}]')
    cost_later.resume()                                                           # what the app start does
    assert cost_later.ready(2, 30) and cost_later.ready(1, 30)                    # part 2 may go first: it was asked for
    assert done == [2] and cost_later.to_do() == [] and not cost_later._file().exists()


def test_closing_the_app_while_it_starts_loses_no_part(monkeypatch):
    go, kept, save = threading.Event(), [], cost_later._save

    def saved():
        save()
        f = cost_later._file()
        kept.append({x["id"] for x in json.loads(f.read_text())} if f.exists() else set())
    monkeypatch.setenv("DTC_COSTS_LATER", "1")
    monkeypatch.setattr(register, "refresh_costs", lambda ids, why: go.wait(30))
    monkeypatch.setattr(cost_later, "_save", saved)
    cost_later._file().parent.mkdir(parents=True, exist_ok=True)
    cost_later._file().write_text('[{"id": 1, "reason": "x"}, {"id": 2, "reason": "y"}, {"id": 3, "reason": "x"}]')
    cost_later.resume()                                                           # what the app start does
    before = list(kept)                                                           # no part is worked out yet
    go.set()
    assert all(cost_later.ready(i, 30) for i in (1, 2, 3))
    assert before and all(k == {1, 2, 3} for k in before), before


def test_the_search_for_slides_is_made_once_per_3d_file(tmp_path, monkeypatch):
    calls, real = [], side_actions.found
    monkeypatch.setattr(side_actions, "found", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    pid = upload(tmp_path, "FAST5")["part_ids"][0]
    rev = register.part_detail(pid, with_rm=False)["revisions"][0]
    first = register._found_actions(rev, "plastic")
    assert first["slides"] >= 1 and len(calls) == 1
    register._FOUND.clear()                                                       # the app was started again
    assert register._found_actions(rev, "plastic") == first and len(calls) == 1
    d = mould_db.tables()                                                         # another limit: searched again
    next(r for r in d["design_rules"] if r["part_type"] == "plastic" and r["parameter"] == "side_hole_close_mm")["value"] = 3
    mould_db.write(d)
    ts = [threading.Thread(target=register._found_actions, args=(rev, "plastic")) for _ in range(3)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(calls) == 2                                                        # three requests at the same time: one search


def test_a_way_out_that_cuts_the_part_is_given_up_at_once():
    class Steel:
        def __init__(self): self.n = 0
        def translate(self, v): return self
        def intersect(self, part): self.n += 1; return cq.Solid.makeBox(1, 1, 1)
    a, b = Steel(), Steel()
    assert side_actions._path_cut(a, None, (1, 0), 9, 0.05) > 0.05 and a.n == 1
    assert side_actions._path_cut(b, None, (1, 0), 9, 5.0) == pytest.approx(1) and b.n == 3      # allowed: all three places are looked at


def test_the_page_shows_the_part_while_its_costs_are_made(tmp_path, held):
    from tests.test_fea_decisions import _browser
    pid = upload(tmp_path, "FAST6")["part_ids"][0]
    threading.Timer(12, held.set).start()
    _browser("fast_open_check.js", pid)
