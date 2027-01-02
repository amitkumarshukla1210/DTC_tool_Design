"""Owner's rules of 2 Jan 2027, end to end on a real mould part (no browser):

    Rule 1: "step should run one by one, example sim1 done then after next step should start". The background re-run stops at a step
            that has points to decide (Watch or Fail); before, only a Fail stopped it, so Tool design and Simulation 2 ran by themselves
            while Simulation 1 still had points (Rear Cover, 2 Jan 2027).
    Rule 2: box 4 of Simulation 1 / Simulation 2 / FEA (and the Watch steps Design analysis, Tool design) is a decision table: one row
            per point, a dropdown (OK / Go with risk / Part 3D change / Mould design change / Tool design correction), an optional
            reason, Apply. OK or Go with risk on every row = the step is done; a change leaves it open for its next revision.
"""

from fastapi.testclient import TestClient

from backend.app import fea, projects_db as db, register, step_revs, step_runner
from backend.app.main import app
from tests.test_rm_cost import add_part, project
from tests.test_step_revisions import _fake_fea

client = TestClient(app)


def _steps(pid) -> dict:
    r = client.get(f"/api/parts/{pid}/steps")
    assert r.status_code == 200, r.text
    return {s["step"]: s for s in r.json()["steps"]}


def _mould(code):
    pid = add_part(project(code), code=f"{code}-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    return pid


def _table(pid, step):
    r = client.get(f"/api/parts/{pid}/steps/{step}/decision")
    assert r.status_code == 200, r.text
    return r.json()


def _apply(pid, step, rows):
    return client.post(f"/api/parts/{pid}/steps/{step}/decision", json={"rows": rows})


def test_simulation_1_decision_table_ok_closes_the_watch_step_and_keeps_the_name():
    pid = _mould("DT1")
    client.get(f"/api/parts/{pid}/simulation")
    assert _steps(pid)["sim1"]["state"] == "Watch"
    t = _table(pid, "sim1")
    assert t["open"] and t["points"], t
    assert [c["label"] for c in t["choices"]] == ["OK", "Go with risk", "Part 3D change"]
    assert all(p["level"] in ("Watch", "Fail") and p["text"] and p["key"] for p in t["points"])
    # a row without a choice: nothing is stored
    r = _apply(pid, "sim1", [{"key": t["points"][0]["key"], "choice": "ok"}] if len(t["points"]) > 1 else [])
    assert r.status_code == 400 and "every row" in r.json()["detail"]
    r = _apply(pid, "sim1", [{"key": p["key"], "choice": "ok"} for p in t["points"]])
    assert r.status_code == 200, r.text
    assert r.json()["closed"] is True and r.json()["change"] == []
    s = _steps(pid)["sim1"]
    assert s["state"] == "OK", s["state"]
    assert s["decision"]["closed"] and s["decision"]["by"] and [x["choice"] for x in s["decision"]["rows"]] == ["ok"] * len(t["points"])
    # applied once: the table is read only now
    assert _table(pid, "sim1")["open"] is False
    assert _apply(pid, "sim1", [{"key": p["key"], "choice": "ok"} for p in t["points"]]).status_code == 400


def test_go_with_risk_without_a_reason_and_a_part_3d_change_that_leaves_the_step_open():
    pid = _mould("DT2")
    client.get(f"/api/parts/{pid}/simulation")
    t = _table(pid, "sim1")
    # Part 3D change on one row: not done, the answer says what comes next
    rows = [{"key": p["key"], "choice": "part3d" if i == 0 else "ok"} for i, p in enumerate(t["points"])]
    r = _apply(pid, "sim1", rows)
    assert r.status_code == 200, r.text
    assert r.json()["closed"] is False and r.json()["next"] == "part3d"
    assert _steps(pid)["sim1"]["state"] == "Watch"
    assert _table(pid, "sim1")["open"] is True                      # still to decide (or a new 3D)
    # Go with risk, no reason typed (owner: "reason is option - i may type or not")
    r = _apply(pid, "sim1", [{"key": p["key"], "choice": "risk", "reason": ""} for p in t["points"]])
    assert r.status_code == 200, r.text
    s = _steps(pid)["sim1"]
    assert s["state"] == "Risk" and s["risk"] and s["risk"]["reason"] == "no reason given"
    assert "Go with risk on:" in s["risk"]["detail"]


def test_go_with_risk_button_needs_no_reason_any_more(monkeypatch):
    _fake_fea(monkeypatch, {"fail": True})
    pid = _mould("DT3")
    register.tool_designs(pid)
    fea.run(pid)
    assert _steps(pid)["fea"]["state"] == "Fail"
    r = client.post(f"/api/parts/{pid}/steps/fea/risk", json={"reason": ""})
    assert r.status_code == 200, r.text
    assert _steps(pid)["fea"]["state"] == "Risk"


def test_fea_decision_table_per_line_ok_passes_the_gate(monkeypatch):
    _fake_fea(monkeypatch, {"fail": True})
    pid = _mould("DT4")
    register.tool_designs(pid)
    fea.run(pid)
    t = _table(pid, "fea")
    assert [c["label"] for c in t["choices"]] == ["OK", "Go with risk", "Tool design correction"]
    assert t["points"] and all("B plate" in p["text"] for p in t["points"])
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409            # blocked until decided
    r = _apply(pid, "fea", [{"key": p["key"], "choice": "ok", "reason": "plate is pre-stressed"} for p in t["points"]])
    assert r.status_code == 200, r.text
    s = _steps(pid)["fea"]
    assert s["state"] == "OK" and not s["open_lines"]
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 200


def test_the_background_run_waits_for_the_simulation_1_decision(monkeypatch):
    """Root cause of rule 1: step_runner._next stopped only at a Fail; a Watch step let Tool design and Simulation 2 run."""
    pid = _mould("DT5")
    client.get(f"/api/parts/{pid}/simulation")
    ran = []
    monkeypatch.setattr(step_runner, "_run_step", lambda part_id, step, why: ran.append(step))
    out = step_runner.run_now(pid, "test", asked=True)
    assert "tool_design" not in ran and "sim2" not in ran and "fea" not in ran, ran
    assert out["stopped_at"] == "sim1" and "Waits for your decision on Simulation 1" in out["message"], out
    # decided: the next step may start
    t = _table(pid, "sim1")
    assert _apply(pid, "sim1", [{"key": p["key"], "choice": "ok"} for p in t["points"]]).status_code == 200
    ran.clear()
    out = step_runner.run_now(pid, "test", asked=True)
    assert out.get("stopped_at") != "sim1", out


def test_a_new_revision_needs_its_own_decision():
    pid = _mould("DT6")
    client.get(f"/api/parts/{pid}/simulation")
    t = _table(pid, "sim1")
    assert _apply(pid, "sim1", [{"key": p["key"], "choice": "ok"} for p in t["points"]]).status_code == 200
    assert _steps(pid)["sim1"]["state"] == "OK"
    with db.engine().begin() as conn:                 # Simulation 1 Rev.01 (as after a new 3D): the old decision does not count
        last = conn.execute(db.step_revisions.select().where(db.step_revisions.c.part_id == pid, db.step_revisions.c.step == "sim1")
                            .order_by(db.step_revisions.c.rev.desc())).mappings().first()
        vals = {k: v for k, v in dict(last).items() if k != "id"} | {"rev": last["rev"] + 1}
        conn.execute(db.step_revisions.insert().values(**vals))
    s = _steps(pid)["sim1"]
    assert s["latest"]["rev"] == 1 and s["state"] == "Watch" and not s["decision"]


def test_design_analysis_watch_is_closed_by_its_table_too(monkeypatch):
    from backend.app import design_analysis
    pid = _mould("DT7")
    got = {"sections": [{"title": "Walls", "rows": [{"name": "Thin wall", "value": 0.8, "unit": "mm", "status": "warn", "note": "below 1.0"},
                                                     {"name": "Wall", "value": 2.5, "unit": "mm", "status": "ok"}]}]}
    monkeypatch.setattr(design_analysis, "kept", lambda part_id: got)
    monkeypatch.setattr(design_analysis, "key", lambda part_id: "k1")
    assert _steps(pid)["design_analysis"]["state"] == "Watch"
    t = _table(pid, "design_analysis")
    assert [p["text"] for p in t["points"]] == ["Walls: Thin wall = 0.8 mm (below 1.0)"]
    assert _apply(pid, "design_analysis", [{"key": t["points"][0]["key"], "choice": "risk", "reason": "customer OK"}]).status_code == 200
    s = _steps(pid)["design_analysis"]
    assert s["state"] == "Risk" and s["risk"]["reason"] == "customer OK"
    assert step_revs.gate(pid)["blocked"] == []
