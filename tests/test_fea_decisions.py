"""Owner, 25 Dec 2026 (part with a multi-stage tool): decide each failed FEA line - Do correction or Go with risk -, correct only the
chosen lines, check only those again; Stop and Start again; Release without the design loop table.

Causes found: a result counted as out of date when any die of the tool was corrected (the tool design number was compared, not the
part checked), so every line was calculated again; the risk was taken for the whole step only; a running check could not be stopped."""
import os
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import fea, fea_decisions, projects_db as db, register, sim_jobs, step_revs, step_runner
from backend.app.main import app
from tests.test_fea_all_dies import _sheet_part, needs_solver
from tests.test_part_page_flow import _browser, _steps

client = TestClient(app)


def _solver(monkeypatch, shoe_from=500.0, plates_fail=True):
    """Every bottom shoe thinner than shoe_from and (plates_fail) every die plate is over its limit; counts what is calculated."""
    seen = []

    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        shoe = "Bottom shoe" in title
        bad = float(size[2]) < shoe_from if shoe else plates_fail
        seen.append(title.split(" · ")[-1])
        return {"max_deflection_mm": 0.06 if bad else 0.01, "max_von_mises_mpa": 120.0, "limit_deflection_mm": 0.05, "limit_stress_mpa": 300.0,
                "ok_deflection": not bad, "ok_stress": True, "ok": not bad, "force_n": force_n, "pressure_mpa": 1.0, "loaded_area_mm": [1, 1],
                "support": "test", "strip_mm": strip if not isinstance(strip, tuple) else None, "nodes": 10, "elements": 10, "mesh_mm": 10.0,
                "mesh_note": "", "is_example": True, "png": b"png", "_raw": (0.06 if bad else 0.01, 120.0, 1.0, {1: (0, 0, 0)}, {1: (0, 0, 0.01)}, [1])}
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})
    return seen


def _tool(code):
    pid = _sheet_part(code)
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    return pid


def _lines(pid):
    r = client.get(f"/api/parts/{pid}/fea").json()
    return r, [(t["key"], p) for t in r["tools"] for p in t["parts"]]


def _decide(pid, *lines):
    return client.post(f"/api/parts/{pid}/fea/decisions", json={"lines": [dict(zip(("run_id", "decision", "reason"), x)) for x in lines]})


def _blocked(pid):
    """Is the Tool BOM blocked by the FEA? (The synthetic part's own Simulation 1 may block it too: not looked at here.)"""
    r = client.get(f"/api/parts/{pid}/tool-bom")
    return r.status_code == 409 and "fea" in {x["step"] for x in r.json()["blocked"]["blocked"]}


def test_two_lines_corrected_the_others_go_with_risk_and_only_the_two_are_checked_again(monkeypatch):
    seen = _solver(monkeypatch)
    pid = _tool("FD1")
    fea.run(pid)
    r, rows = _lines(pid)
    n = len(rows)
    assert n >= 4 and all(not p["run"]["ok"] for _, p in rows) and r["undecided"] == n and _blocked(pid)
    assert _steps(pid)["fea"]["state"] == "Fail"
    shoes = [(k, p) for k, p in rows if p["name"].startswith("Bottom shoe")]
    chosen = shoes[:2] if len(shoes) > 2 else shoes[:1]
    rest = [x for x in rows if x not in chosen]
    assert all(p["can_correct"] for _, p in shoes) and not any(p["can_correct"] for k, p in rows if p["name"].startswith("Die plate"))

    # the risk needs a reason; a line without an automatic correction cannot be sent to it; one bad line stores nothing
    a = _decide(pid, *[(p["run"]["id"], "risk", "") for _, p in rest])
    assert a.status_code == 400 and "reason" in a.json()["detail"]
    plate = next(p for _, p in rows if p["name"].startswith("Die plate"))
    a = _decide(pid, (rest[0][1]["run"]["id"], "risk", "trial lot only"), (plate["run"]["id"], "correct", ""))
    assert a.status_code == 400 and "no automatic correction" in a.json()["detail"]
    assert _decide(pid, (999999, "risk", "trial lot only")).status_code == 400
    assert fea_decisions.of(pid) == {}

    # one reason for many lines; still blocked while a line waits, and while the chosen ones are not corrected
    a = _decide(pid, *[(p["run"]["id"], "risk", "trial lot only, checked at T0") for _, p in rest])
    assert a.status_code == 200 and a.json()["saved"] == len(rest) and a.json()["undecided"] == len(chosen) and _blocked(pid)
    a = _decide(pid, *[(p["run"]["id"], "correct", "") for _, p in chosen])
    assert a.json()["undecided"] == 0 and a.json()["to_correct"] == len(chosen) and _blocked(pid)
    assert _steps(pid)["fea"]["state"] == "Fail"

    # the correction takes the chosen lines only
    p_ = client.get(f"/api/parts/{pid}/fea/fix?chosen=true").json()
    assert {x["key"] for x in p_["dies"]} == {k for k, _ in chosen}
    a = client.post(f"/api/parts/{pid}/fea/fix", json={"chosen": True})
    assert a.status_code == 200 and {x["key"] for x in a.json()["dies"]} == {k for k, _ in chosen} and a.json()["design_rev"] == 1
    r, now = _lines(pid)
    keep = {(k, p["item"]) for k, p in rest}
    for k, p in now:
        assert p["out_of_date"] == ((k, p["item"]) not in keep), (k, p["name"])
    assert _blocked(pid)                                                    # corrected, not passed yet
    why = next(x for x in client.get(f"/api/parts/{pid}/tool-bom").json()["blocked"]["blocked"] if x["step"] == "fea")
    assert "Bottom shoe" in str(why) and "Die plate" not in str(why), why
    assert [x["rev"] for x in _steps(pid)["fea"]["revisions"]] == [0]       # no FEA revision before the new check

    # the next check calculates these lines only; the others keep result, picture and decision
    seen.clear()
    _solver(monkeypatch, shoe_from=0.0)                                      # the corrected shoes are strong enough
    before = {k: x["id"] for k, x in fea.latest(pid).items()}
    out = fea.run(pid)
    assert {(x["tool_key"], x["item"]) for x in out["runs"]} == {(k, p["item"]) for k, p in chosen}
    after = {k: x["id"] for k, x in fea.latest(pid).items()}
    assert all(after[k] == before[k] for k in keep) and all(after[k] != before[k] for k in after if k not in keep)
    r, now = _lines(pid)
    assert not any(p["out_of_date"] for _, p in now) and all(p["decision"]["decision"] == "risk" for k, p in now if (k, p["item"]) in keep)
    s = _steps(pid)["fea"]
    assert s["state"] == "Risk" and [x["rev"] for x in s["revisions"]] == [1, 0]
    assert s["risk"]["step_rev"] == 1 and s["risk"]["reason"] == "trial lot only, checked at T0" and not _blocked(pid)
    t = client.get(f"/api/parts/{pid}/steps/fea/1").json()["tables"][0]
    assert t["columns"][-1] == "Decision" and sum("Go with risk: trial lot only" in x[-1] for x in t["rows"]) == len(rest)

    # a decision can be taken back: blocked again
    assert _decide(pid, (rest[0][1]["run"]["id"], "", "")).status_code == 200
    assert _blocked(pid) and _steps(pid)["fea"]["state"] == "Fail"


def test_a_risk_taken_for_the_whole_step_before_the_update_still_counts_for_its_lines(monkeypatch):
    _solver(monkeypatch)
    pid = _tool("FD2")
    fea.run(pid)
    s = _steps(pid)["fea"]["latest"]
    with db.engine().begin() as conn:                                       # as the software stored it before
        conn.execute(db.risk_acceptances.insert().values(part_id=pid, step="fea", step_rev_id=s["id"], step_rev=0, part_rev=s["part_rev"],
                                                         reason="agreed with the toolmaker", detail=s["detail"], accepted_by="amit", accepted_at=db.now()))
    assert _steps(pid)["fea"]["state"] == "Risk" and not _blocked(pid)
    r, rows = _lines(pid)
    assert all((p["decision"]["decision"], p["decision"]["reason"], p["decision"]["by"]) == ("risk", "agreed with the toolmaker", "amit") for _, p in rows)
    assert len([x for x in step_revs.risks(pid) if not x["closed_at"]]) == 1


def test_the_revisions_tab_button_takes_the_risk_for_every_line_that_waits(monkeypatch):
    _solver(monkeypatch)
    pid = _tool("FD3")
    fea.run(pid)
    r = client.post(f"/api/parts/{pid}/steps/fea/risk", json={"reason": "first samples only"})
    assert r.status_code == 200 and {x["step"]: x for x in r.json()["steps"]}["fea"]["state"] == "Risk", r.text
    assert _lines(pid)[0]["undecided"] == 0 and not _blocked(pid)


def test_after_a_stop_the_finished_lines_stay_and_start_again_does_the_rest(monkeypatch):
    seen = _solver(monkeypatch, shoe_from=0.0, plates_fail=False)
    monkeypatch.setenv("DTC_FEA_PARALLEL", "1")
    pid = _tool("FD4")
    n = len(_lines(pid)[1])
    fast = fea.check_part

    def slow(*a, **k):
        time.sleep(1.5)
        return fast(*a, **k)
    monkeypatch.setattr(fea, "check_part", slow)
    j = client.post(f"/api/parts/{pid}/fea").json()
    waiting = sim_jobs.start(pid, "other", lambda progress: 1)               # a second job waits its turn
    assert client.post(f"/api/parts/{pid}/sim-jobs/{waiting['id']}/stop").json()["status"] == "stopped"
    for _ in range(200):
        if fea.latest(pid):
            break
        time.sleep(0.1)
    x = client.post(f"/api/parts/{pid}/sim-jobs/{j['id']}/stop").json()
    assert x["status"] in ("running", "stopped") and x["text"].startswith("Stop")
    assert sim_jobs.wait(j["id"], 30)["status"] == "stopped" and sim_jobs.get(waiting["id"])["status"] == "stopped"
    kept = {k: v["id"] for k, v in fea.latest(pid).items()}
    assert 0 < len(kept) < n
    r, _ = _lines(pid)
    assert r["last_job"]["status"] == "stopped" and "Stopped by" in r["last_job"]["text"]
    assert _steps(pid)["fea"]["state"] == "Not run" and _steps(pid)["fea"]["revisions"] == []
    # the automatic runs leave it stopped; the user's button starts it
    assert step_runner._stopped_by_user(pid, "fea")
    monkeypatch.setattr(fea, "check_part", fast)
    seen.clear()
    j = client.post(f"/api/parts/{pid}/fea").json()
    assert sim_jobs.wait(j["id"], 120)["status"] == "done"
    now = {k: v["id"] for k, v in fea.latest(pid).items()}
    assert len(now) == n and all(now[k] == i for k, i in kept.items())
    assert _steps(pid)["fea"]["state"] == "Pass" and not step_runner._stopped_by_user(pid, "fea")
    # nothing open: the button checks all lines again; {all: true} does it at any time
    assert len(fea.run(pid)["runs"]) == n and len(fea.run(pid, everything=True)["runs"]) == n
    assert client.post(f"/api/parts/{pid}/sim-jobs/nojob/stop").status_code == 404


@needs_solver
@pytest.mark.skipif(os.name == "nt", reason="the stand-in for the solver is a shell script")
def test_stop_ends_the_solver_at_once(monkeypatch, tmp_path):
    """In its own process, as in the app, with a solver that would go on for five minutes: it must not be left behind."""
    ccx = tmp_path / "ccx"
    ccx.write_text('#!/bin/sh\n[ "$1" = "-v" ] && { echo "This is Version 2.21"; exit 0; }\necho $$ >> "' + str(tmp_path) + '/pids"\nexec sleep 300\n')
    ccx.chmod(0o755)
    monkeypatch.setenv("DTC_CCX", str(ccx))
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    monkeypatch.delenv("DTC_NO_DISK_KEEP", raising=False)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": str(ccx), "message": ""})
    pid = _tool("FD5")
    j = client.post(f"/api/parts/{pid}/fea").json()
    for _ in range(600):
        if (tmp_path / "pids").exists() or sim_jobs.get(j["id"])["status"] not in ("queued", "running"):   # queued: it waits its turn first
            break
        time.sleep(0.1)
    alive = lambda: [p for p in (tmp_path / "pids").read_text().split() if os.path.exists(f"/proc/{p}")
                     and "sleep" in open(f"/proc/{p}/cmdline").read()]
    assert alive(), sim_jobs.get(j["id"])
    t0 = time.time()
    client.post(f"/api/parts/{pid}/sim-jobs/{j['id']}/stop")
    assert sim_jobs.wait(j["id"], 30)["status"] == "stopped" and time.time() - t0 < 10
    time.sleep(0.5)
    assert not alive()


def test_stop_that_meets_a_progress_message_ends_the_solver_too(monkeypatch, tmp_path):
    """30 Dec 2026: a percent that came in just after Stop raised it past the line that ends the process: 10 s, the solver left running."""
    from backend.app import apart
    ccx = tmp_path / "ccx"
    ccx.write_text('#!/bin/sh\n[ "$1" = "-v" ] && { echo "This is Version 2.21"; exit 0; }\necho $$ >> "' + str(tmp_path) + '/pids"\nexec sleep 300\n')
    ccx.chmod(0o755)
    monkeypatch.setenv("DTC_CCX", str(ccx))
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    monkeypatch.delenv("DTC_NO_DISK_KEEP", raising=False)
    pid, at = _tool("FD8"), []

    def progress(pct, text):
        if (tmp_path / "pids").exists():                # the solver runs: Stop was pressed, this message meets it
            at.append(time.time())
            raise sim_jobs.Stopped("Stopped")
    with pytest.raises(sim_jobs.Stopped):
        apart.call("fea", "run", pid, progress=progress)
    assert time.time() - at[0] < 5
    time.sleep(0.5)
    assert not [p for p in (tmp_path / "pids").read_text().split() if os.path.exists(f"/proc/{p}") and "sleep" in open(f"/proc/{p}/cmdline").read()]


def test_a_finished_part_is_stored_while_a_long_one_before_it_still_runs(monkeypatch):
    _solver(monkeypatch, shoe_from=0.0, plates_fail=False)
    monkeypatch.setenv("DTC_FEA_PARALLEL", "2")
    pid = _tool("FD6")
    first = _lines(pid)[1][0]
    fast, seen = fea._solve_one, []

    def solve(job):
        if (job[0]["key"], job[1].no) == (first[0], first[1]["item"]):
            for _ in range(100):
                if fea.latest(pid):
                    break
                time.sleep(0.1)
            seen.append(sorted(fea.latest(pid)))
        return fast(job)
    monkeypatch.setattr(fea, "_solve_one", solve)
    fea.run(pid)
    assert seen and seen[0] and (first[0], first[1]["item"]) not in seen[0]


def test_a_mesh_that_took_too_long_before_is_not_tried_again(monkeypatch):
    _solver(monkeypatch)
    pid = _tool("FD7")
    name = next(p["name"] for _, p in _lines(pid)[1] if p["name"].startswith("Bottom shoe"))
    with db.engine().begin() as conn:
        conn.execute(db.tool_fea_runs.delete().where(db.tool_fea_runs.c.name == name))
        conn.execute(db.tool_fea_runs.insert().values(part_id=pid, rev="old", tool_key="x", item="1", name=name, result={
            "ok": True, "elements": 29635, "mesh_note": "CalculiX took longer than 5 minutes on the finer mesh (120,439 elements): solved again"}))
    assert fea._too_slow_before({name}) == {name: 120439}
    starts = []
    fast = fea.check_part
    monkeypatch.setattr(fea, "check_part", lambda shape, size, f, patch, strip, R, title="", **k: (
        starts.append((title.split(" · ")[-1], R.get("_start_elements"))), fast(shape, size, f, patch, strip, R, title, **k))[1])
    fea.run(pid)
    assert {n for t, n in starts if t == name} == {120439 * 0.5} and {n for t, n in starts if t != name} == {None}
    with db.engine().begin() as conn:                                       # solved at that size since: tried at full size again
        conn.execute(db.tool_fea_runs.insert().values(part_id=pid, rev="old", tool_key="x", item="1", name=name, result={"ok": True, "elements": 130000}))
    assert fea._too_slow_before({name}) == {}


def test_a_part_that_cannot_start_coarser_is_checked_at_full_size(monkeypatch):
    seen = []

    def check(shape, size, force_n, patch, strip, R, title="", start=0, used=None, **k):
        seen.append(R["fea_max_elements"])
        if R["fea_max_elements"] < 100000:
            raise fea.FeaError("The mesh at 314 mm would have 132,357 elements, more than fea_max_elements (71,374, ...)")
        return {"ok": True, "elements": 142749, "mesh_note": ""}
    monkeypatch.setattr(fea, "_check_part", check)
    out = fea.check_part(None, (1, 1, 1), 1.0, (1, 1), None, {"fea_max_elements": 250000, "_start_elements": 71374})
    assert out["ok"] and seen == [71374.0, 250000] and out["mesh_note"] == ""


def test_release_and_open_again_without_the_design_loop(monkeypatch):
    pid = add = _tool("FD8")
    st = client.get(f"/api/parts/{pid}/design-loop").json()
    assert st["release"]["released"] is False
    from backend.app import tool_review
    stop = tool_review.check_release

    def blocked(part_id):
        raise register.RegisterError("The tool design cannot be released yet. Open points in the toolmaker review")
    monkeypatch.setattr(tool_review, "check_release", blocked)
    r = client.post(f"/api/parts/{pid}/tool-design/release", json={"release": True})
    assert r.status_code == 400 and "toolmaker review" in r.json()["detail"]
    monkeypatch.setattr(tool_review, "check_release", stop)
    for t in client.get(f"/api/parts/{pid}/tool-review").json()["tools"]:
        for x in t["rows"]:
            if x["blocks_release"]:
                client.post(f"/api/parts/{pid}/tool-review", json={"tool": t["key"], "item": x["item"], "status": "waived", "comment": "test"})
    r = client.post(f"/api/parts/{pid}/tool-design/release", json={"release": True})
    assert r.status_code == 200 and r.json()["released"] and r.json()["by"], r.text
    dd = client.get(f"/api/parts/{pid}/drawing-data").json()
    assert dd["editable"] is False
    it = dd["tools"][0]["items"][0]
    e = client.put(f"/api/parts/{pid}/drawing-data", json={"items": [{"tool": dd["tools"][0]["key"], "item": it["item"], "fields": {}, "notes": []}]})
    assert e.status_code == 400 and "Open again" in e.json()["detail"]
    assert client.post(f"/api/parts/{pid}/tool-design/release", json={"release": True}).status_code == 400
    assert client.post(f"/api/parts/{pid}/tool-design/release", json={"release": False, "reason": ""}).status_code == 400
    r = client.put(f"/api/parts/{pid}", json={"status": st["status"], "status_comment": "", "direct": True})      # no way round the reason
    assert r.status_code == 400 and client.get(f"/api/parts/{pid}/design-loop").json()["release"]["released"], r.text
    r = client.post(f"/api/parts/{pid}/tool-design/release", json={"release": False, "reason": "punch steel to be changed"})
    assert r.status_code == 200 and not r.json()["released"] and client.get(f"/api/parts/{pid}/drawing-data").json()["editable"]
    assert register.part_detail(pid, with_rm=False)["status"] == st["status"]                  # the status before the release
    assert [x["comment"] for x in client.get(f"/api/parts/{add}/design-loop").json()["timeline"] if x["action"] == "status_changed"][-1] == "punch steel to be changed"
    assert client.post(f"/api/parts/{pid}/tool-design/release", json={"release": False, "reason": "once more"}).status_code == 400


def test_the_page_simulation_2_not_needed_bom_before_cost_decisions_and_release(monkeypatch):
    _solver(monkeypatch)
    pid = _tool("FD9")
    fea.run(pid)
    _steps(pid)
    _browser("fea_decisions_check.js", pid)
    s = _steps(pid)["fea"]
    assert [x["rev"] for x in s["revisions"]][-1] == 0 and "correct" in {x["decision"] for x in fea_decisions.of(pid).values()}
