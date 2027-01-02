"""Owner's rule 3 and the fixes from the Rear Cover run (2 Jan 2027), on a real mould part (no browser).

    Rule 3  "as i completed process step output and file should have data": the Files tab, the Output pack page and the Output packs
            page show an output's file as soon as the step that makes it is done - not only after a whole output pack.
    4       no tick until final: Tool / mould cost and Gross weight are an estimate while the tool design is not done.
    6       Design analysis does not run twice by itself: a tool cost worked out again (a result) does not make it out of date.
    7       Gross weight does not get a new revision before the tool design is decided (the background run follows the flow).
    9       FEA: how long ago the progress moved is known, so the page can show that it still works.
    10      the output pack shows the person's name, not the user name.
    11      Cavity insert FEA 12.29 mm / 16,194 MPa: core and cavity were not split, so the cavity insert kept steel of the core on a
            thin bridge and bent like a diving board. Owner's option 1: while they are not split, the insert lines say "Not checked:
            split core and cavity first" and show no numbers; the other parts are still checked.
    12      "first process step and output pickup data": Part costing showed Rev.00 with no tick although the part cost was saved, and the
            pack made the part cost files anyway. Part costing now has a result (Pass when its saved cost is newer than the tool cost
            and gross weight it is made from); its files wait for it on the Files tab, the Output pack pages and in the pack.
"""

import time

from fastapi.testclient import TestClient

from backend.app import auth, design_analysis, output_pack, projects_db as db, register, sim_jobs, step_revs, step_runner
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def _steps(pid) -> dict:
    return {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}


def _mould(code):
    pid = add_part(project(code), code=f"{code}-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    return pid


def _ok_all(pid, step):
    t = client.get(f"/api/parts/{pid}/steps/{step}/decision").json()
    if t["points"]:
        r = client.post(f"/api/parts/{pid}/steps/{step}/decision", json={"rows": [{"key": p["key"], "choice": "ok"} for p in t["points"]]})
        assert r.status_code == 200, r.text


def test_rule_3_files_tab_fills_from_the_steps_without_a_pack():
    pid = _mould("RC1")
    client.get(f"/api/parts/{pid}/simulation")
    o = client.get(f"/api/parts/{pid}/outputs").json()
    card = {it["label"]: it for g in o["groups"] for it in g["items"]}
    # Simulation 1 has points to decide: its report is there to look at, "waits for your decision"
    rep = card["Simulation report (PDF)"]
    assert rep["state"] == "blocked" and "waits for your decision" in rep["reason"], rep
    assert card["Part drawing (PDF)"]["state"] == "ready"                       # from the part itself
    assert card["Tool drawing (PDF)"]["state"] == "unchecked"                   # no tool design yet
    _ok_all(pid, "sim1")
    card = {it["label"]: it for g in client.get(f"/api/parts/{pid}/outputs").json()["groups"] for it in g["items"]}
    rep = card["Simulation report (PDF)"]
    assert rep["state"] == "ready" and rep["reason"].startswith("from Simulation 1") and rep["pct"] == 100, rep
    assert client.get(rep["link"]).status_code == 200                          # the file itself
    # the tool design made and decided: its files are ready too, without any pack
    register.tool_designs(pid)
    _ok_all(pid, "tool_design")
    card = {it["label"]: it for g in client.get(f"/api/parts/{pid}/outputs").json()["groups"] for it in g["items"]}
    assert card["Tool drawing (PDF)"]["state"] == "ready" and "Tool design" in card["Tool drawing (PDF)"]["reason"]
    assert not output_pack.packs(pid)


def test_rule_3_output_pack_pages_get_the_step_files():
    pid = _mould("RC2")
    client.get(f"/api/parts/{pid}/simulation")
    _ok_all(pid, "sim1")
    ov = client.get(f"/api/parts/{pid}/output-packs").json()
    sf = ov["steps_files"]
    assert sf["Simulation report (PDF)"]["state"] == "ready" and sf["Simulation report (PDF)"]["files"][0]["url"].endswith("/simulation/report.pdf")
    assert "Tool drawing (PDF)" not in sf
    lst = client.get("/api/output-packs").json()
    row = next(p for p in lst["parts"] if p["id"] == pid)
    assert row["packs"] == [] and row["steps_files"]["Simulation report (PDF)"]["state"] == "ready" and row["catalogue"]


def test_4_tool_cost_and_gross_weight_are_an_estimate_until_the_tool_design_is_done():
    pid = _mould("RC3")
    s = _steps(pid)
    assert s["tool_cost"]["state"] == "Pass" and s["tool_cost"]["estimate"] is True
    assert s["gross_weight"]["estimate"] is True
    register.tool_designs(pid)
    _ok_all(pid, "tool_design")
    s = _steps(pid)
    assert s["tool_design"]["state"] in ("Pass", "OK")
    assert s["tool_cost"]["estimate"] is False


def test_6_a_new_tool_cost_version_does_not_make_the_design_analysis_out_of_date():
    """The design analysis key held the newest stored tool cost id (a result, e.g. a new version from the monthly rates or the
    background run's cost step), so a new cost version made it run again although nothing it shows (no money) had changed."""
    pid = _mould("RC4")
    k1 = design_analysis.key(pid)
    with db.engine().begin() as conn:                 # a new tool cost version (other rates), same inputs
        last = conn.execute(db.tool_costs.select().where(db.tool_costs.c.part_id == pid).order_by(db.tool_costs.c.version.desc())).mappings().first()
        conn.execute(db.tool_costs.insert().values(**{k: v for k, v in dict(last).items() if k != "id"} | {"version": last["version"] + 1}))
    assert design_analysis.key(pid) == k1
    client.put(f"/api/parts/{pid}", json={"annual_volume": 30000})             # a real input: it does change
    assert design_analysis.key(pid) != k1


def test_6_the_page_waits_for_the_design_analysis_the_background_run_is_making(monkeypatch):
    pid = _mould("RC5")
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    monkeypatch.delenv("DTC_NO_DISK_KEEP", raising=False)
    monkeypatch.setattr(step_runner, "state", lambda part_id: {"running": True, "step": "Design analysis"})
    started = []
    monkeypatch.setattr(design_analysis, "kept", lambda part_id: None)
    import multiprocessing
    monkeypatch.setattr(multiprocessing, "get_context", lambda *a: started.append(a) or (_ for _ in ()).throw(AssertionError("second run")))
    r = design_analysis.now(pid)
    assert r["working"] and not started


def test_7_gross_weight_waits_for_the_tool_design_decision(monkeypatch):
    """The background run went down the Revisions tab order (gross weight before the tool design): with the tool design still to be
    decided, the gross weight from its shot 3D got Rev.01 by itself."""
    pid = _mould("RC6")
    client.get(f"/api/parts/{pid}/simulation")
    _ok_all(pid, "sim1")
    register.tool_designs(pid)
    watch = dict(step_revs.OBSERVE)
    monkeypatch.setitem(step_revs.OBSERVE, "tool_design", lambda part_id, pt, ctx: (lambda r: r | {"result": "Watch", "detail": "Rev00: Designer review needed: test"})(watch["tool_design"](part_id, pt, ctx)))
    assert _steps(pid)["gross_weight"]["state"] == "Out of date"                # the shot 3D is newer
    ran = []
    monkeypatch.setattr(step_runner, "_run_step", lambda part_id, step, why: ran.append(step))
    out = step_runner.run_now(pid, "test", asked=True)
    assert "gross_weight" not in ran and out["stopped_at"] == "tool_design", (ran, out)


def test_9_the_job_says_how_long_ago_it_last_moved():
    j = sim_jobs.start(999, "fea_test", lambda progress: (progress(33, "B plate"), time.sleep(1.2), 1)[-1])
    time.sleep(0.6)
    mid = sim_jobs.get(j["id"])
    assert mid["status"] == "running" and mid["moved_s"] is not None and mid["moved_s"] >= 0.3
    done = sim_jobs.wait(j["id"], 10)
    assert done["status"] == "done" and done["moved_s"] is None


def test_10_the_output_pack_shows_the_persons_name():
    pid = _mould("RC7")
    with db.engine().begin() as conn:
        conn.execute(db.users.insert().values(username="admin1", name="Pat Test", password_hash="x", role="admin"))
    token = auth.set_current({"id": 1, "username": "admin1", "name": "Pat Test", "role": "admin"})
    try:
        p = output_pack.start(pid, auth.current(), force=True)
    finally:
        auth.reset(token)
    assert p["created_by"] == "Pat Test"
    with db.engine().begin() as conn:                 # a pack made before: stored with the user name, shown with the name
        conn.execute(db.output_packs.update().where(db.output_packs.c.part_id == pid).values(created_by="admin1"))
    assert output_pack.packs(pid)[0]["created_by"] == "Pat Test"


def test_11_inserts_are_not_checked_while_core_and_cavity_are_not_split(monkeypatch):
    from backend.app import fea
    from tests.test_step_revisions import _fake_fea
    _fake_fea(monkeypatch, {"fail": False})
    pid = _mould("RC11")
    real = register.tool_designs

    def unsplit(part_id, *a, **k):                    # the Rear Cover case: the split left inside and outside joined
        d, rev, designs = real(part_id, *a, **k)
        for _, des in designs:
            des["notes"] = list(des.get("notes") or []) + ["Core and cavity could not be separated cleanly (holes through the part "
                                                           "link inside and outside): the designer splits the shut-offs."]
        return d, rev, designs
    monkeypatch.setattr(register, "tool_designs", unsplit)
    out = fea.run(pid, everything=True)
    runs = {r["name"].split(" (")[0].lower(): r for r in out["runs"]}
    inserts = [r for k, r in runs.items() if k in ("cavity insert", "core insert")]
    assert inserts, list(runs)
    for r in inserts:
        assert r["failed"] and r.get("not_split") and "split them first" in r["error"].lower(), r
        assert "max_von_mises_mpa" not in r and "max_deflection_mm" not in r          # no impossible numbers shown
    others = [r for k, r in runs.items() if k not in ("cavity insert", "core insert")]
    assert others and all(not r.get("failed") and r["max_von_mises_mpa"] == 50.0 for r in others)   # the rest is still checked

    monkeypatch.setattr(register, "tool_designs", real)                            # split: the inserts are checked again
    out = fea.run(pid, everything=True)
    assert all(not r.get("failed") for r in out["runs"])


def test_12_part_costing_gets_its_tick_and_its_files_wait_for_it(monkeypatch):
    from tests.test_step_revisions import _ok_watch_steps
    pid = _mould("RC12")
    _ok_watch_steps(pid)                              # the steps before it are done (he applied OK on the Watch steps)
    # gross weight made again on the shot 3D of the final tool design (the background run does this; no flow solver here)
    monkeypatch.setitem(step_revs.OBSERVE, "gross_weight", lambda *a: step_revs._r("Pass", "gross 100 g (shot 3D)", "gw-final"))

    def pc():
        return client.get(f"/api/parts/{pid}/steps").json()["part_cost"]

    def cards():
        o = client.get(f"/api/parts/{pid}/outputs").json()
        return {it["label"]: it for g in o["groups"] if g["key"] == "part_cost" for it in g["items"]}

    assert pc()["state"] is None                      # not saved yet: no result, no files
    assert all(c["state"] == "blocked" and "Waits for Part costing" in c["reason"] for c in cards().values()), cards()
    r = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})      # the pack does not make them either
    assert r.status_code == 200, r.text
    done = output_pack.wait(pid, r.json()["id"], 600)
    assert done["status"] == "done", done
    items = [it for it in done["items"] if it["group"] == "part_cost"]
    assert items and all(it["status"] == "n/a" and "Waits for Part costing" in it["reason"] for it in items), items

    r = client.post(f"/api/parts/{pid}/piece-cost", json={})                     # he saves the part cost
    assert r.status_code == 200, r.text
    s = pc()
    assert s["state"] == "Pass" and s["version"] == 1, s                          # Rev.00 with its tick
    c = cards()
    assert all(x["state"] == "ready" for x in c.values()), {k: (x["state"], x["reason"]) for k, x in c.items()}

    client.put(f"/api/parts/{pid}", json={"annual_volume": 45000})            # a change the part cost is made from
    s = pc()
    assert s["state"] in ("Out of date", "Waits") and s["version"] == 1, s        # no tick until it is saved again
    assert all(x["state"] == "blocked" and "Waits for Part costing" in x["reason"] for x in cards().values())
