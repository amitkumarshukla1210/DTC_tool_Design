"""Stage 78b part A (owner's decisions 16 Dec 2026), end to end: the design loop in revisions.

    1. After a failed check (Simulation 1, Simulation 2, FEA) the Tool BOM, tool / part cost files and the output pack are
       blocked; the user chooses Fix (back into the loop, nothing made) or Go with risk (then they are made, with a red warning).
    2. Go with risk: any logged-in user, with a written reason; kept for ever (who, when, which check, the numbers).
    3. Out-of-date later steps run again by themselves in the background, in order, and stop at the first Fail.
    4. Parts made before: every step gets Rev00 from its saved results; nothing is run again until something changes.
    5. Every output pack Rev.00, Rev.01 … is a set revision: it records the step revisions it was made from.
    6. A check not run yet does not block: the outputs say 'Made without check: … not run'.
    7. Fail = hard limits only (sheet crack red, short shot / misrun / not filled, injection pressure above the machine, no
       machine big enough, forging fill, FEA over its limit); other corrections are Watch.
"""

import io
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import fea, output_pack, register, step_revs, step_runner
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def _steps(pid) -> dict:
    r = client.get(f"/api/parts/{pid}/steps")
    assert r.status_code == 200, r.text
    return {s["step"]: s for s in r.json()["steps"]} | {"_all": r.json()}


def _ok_watch_steps(pid):
    """Owner 2 Jan 2027 (rule 1): a Watch step waits for his decision table; here he runs the design analysis (as the page
    does) and applies OK on each Watch step."""
    from backend.app import design_analysis
    design_analysis.run(pid)
    for k, st in _steps(pid).items():
        if k != "_all" and st.get("state") == "Watch" and k in ("design_analysis", "sim1", "tool_design", "sim2"):
            t = client.get(f"/api/parts/{pid}/steps/{k}/decision").json()
            r = client.post(f"/api/parts/{pid}/steps/{k}/decision", json={"rows": [{"key": p["key"], "choice": "ok"} for p in t["points"]]})
            assert r.status_code == 200, r.text


def _run_deciding(pid, stop_at=()):
    """step_runner.run_now as he works with rule 1: where the re-run waits at a Watch step he applies OK, and it runs on."""
    done = []
    for _ in range(8):
        out = step_runner.run_now(pid, "test")
        done += out.get("done") or []
        k = out.get("stopped_at")
        if not k or k in stop_at or "(Watch)" not in (out.get("message") or ""):
            break
        t = client.get(f"/api/parts/{pid}/steps/{k}/decision").json()
        r = client.post(f"/api/parts/{pid}/steps/{k}/decision", json={"rows": [{"key": p["key"], "choice": "ok"} for p in t["points"]]})
        assert r.status_code == 200, r.text
    return dict(out, done=done)


def _fake_fea(monkeypatch, state):
    """FEA results without CalculiX (seconds instead of minutes): the B plate is over the limit while state['fail']."""
    def check(shape, size, force_n, patch, strip, R, title="", face_n=0.0):
        bad = state["fail"] and "B plate" in title
        return {"max_deflection_mm": 0.15 if bad else 0.01, "max_von_mises_mpa": 385.0 if bad else 50.0,
                "limit_deflection_mm": 0.05, "limit_stress_mpa": 300.0, "ok_deflection": not bad, "ok_stress": not bad, "ok": not bad,
                "force_n": force_n, "pressure_mpa": 1.0, "loaded_area_mm": [1, 1], "support": "test", "strip_mm": strip,
                "nodes": 10, "elements": 10, "mesh_mm": 10.0, "mesh_note": "", "is_example": True, "png": b"png",
                "_raw": (0.01, 50.0, 1.0, {1: (0, 0, 0)}, {1: (0, 0, 0.01)}, [1])}
    monkeypatch.setattr(fea, "check_part", check)
    monkeypatch.setattr(fea, "available", lambda: {"available": True, "gmsh": True, "ccx": "ccx", "message": ""})


def _mould(code):
    pid = add_part(project(code), code=f"{code}-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_rm(pid, "test")                   # RM cost (formula gross weight) before the tool design, as a user does
    register.compute_tool(pid, "test")
    register.tool_designs(pid)
    return pid


def test_existing_part_gets_rev00_of_every_step_from_its_saved_results_and_nothing_runs():
    pid = _mould("SR1")
    client.get(f"/api/parts/{pid}/simulation")                      # saved before stage 78b: Simulation 1, tool design, costs
    n_runs = len(fea.latest(pid))
    s = _steps(pid)
    for k in ("sim1", "tool_design", "process_params", "tool_cost", "tool_bom"):
        assert s[k]["latest"]["rev"] == 0, k
        assert s[k]["latest"]["change"].startswith("first revision (from the results saved before stage 78b)"), s[k]["latest"]
    assert s["tool_design"]["state"] == "Pass" and s["tool_design"]["latest"]["numbers"]["design_rev"] == 0
    assert s["sim1"]["state"] == "Watch"                            # corrections (draft …) only: not a hard limit
    assert s["process_params"]["state"] == "Watch" and "PROVISIONAL" in s["process_params"]["latest"]["detail"]
    assert s["strip_layout"]["state"] == "N/A"
    assert s["fea"]["state"] == "Not run" and s["sim2"]["state"] == "Not run"
    # made from: the revisions of the earlier steps (the Tool BOM is the tool cost's BOM)
    assert s["process_params"]["latest"]["made_from"]["tool_design"] == 0
    assert s["tool_bom"]["latest"]["made_from"]["tool_cost"] == 0
    # the shot 3D of the tool design is newer than the stored RM cost: the gross weight is out of date
    assert s["gross_weight"]["state"] == "Out of date" and "shot 3D" in s["gross_weight"]["now"]
    assert len(fea.latest(pid)) == n_runs                           # nothing was run by reading the steps
    # the same data again: no new revision
    again = _steps(pid)
    assert all(len(again[k]["revisions"]) == len(s[k]["revisions"]) for k in step_revs.ORDER)
    # RM stored again from the shot: the gross weight gets Rev01 with what changed
    register.compute_rm(pid, "test")
    g = _steps(pid)["gross_weight"]
    assert g["state"] == "Pass" and g["latest"]["rev"] == 1 and "gross weight g" in g["latest"]["change"]
    assert g["latest"]["numbers"]["shot_id"] and "(shot 3D)" in g["latest"]["detail"]


def test_not_run_checks_do_not_block_but_every_output_says_so():
    pid = _mould("SR2")
    b = client.get(f"/api/parts/{pid}/tool-bom")
    assert b.status_code == 200, b.text
    w = b.json()["gate"]["warnings"]
    assert "Made without check: FEA not run" in w and "Made without check: Simulation 2 (mould / die) not run" in w
    for u in ("tool-bom.pdf", "tool-cost/export.pdf", "tool-cost/export.xlsx", "piece-cost/export.xlsx"):
        assert client.get(f"/api/parts/{pid}/{u}").status_code == 200, u


def test_fea_fail_blocks_bom_cost_output_then_risk_then_fix_reruns_by_itself_and_closes_the_risk(monkeypatch):
    state = {"fail": True}
    _fake_fea(monkeypatch, state)
    # stage 80 R5 (owner "1+2"): a Simulation 2 defect (sink, air trap ...) is now a Fail too and would stop the re-run before
    # the FEA; this test is about the FEA, so the defects are not counted here (tests/test_mould_fixes.py covers them)
    monkeypatch.setattr(step_revs, "SIM2_DEFECTS", ())
    pid = _mould("SR3")
    fea.run(pid)
    s = _steps(pid)
    assert s["fea"]["state"] == "Fail" and s["fea"]["latest"]["rev"] == 0 and "B plate" in s["fea"]["latest"]["detail"]
    assert s["fea"]["latest"]["made_from"]["tool_design"] == 0

    # decision 1: blocked - Tool BOM, its files, tool and part cost files, output pack (409 with the choices)
    for u in ("tool-bom", "tool-bom.xlsx", "tool-bom.pdf", "tool-cost/export.xlsx", "tool-cost/export.pdf",
              "piece-cost/export.xlsx", "piece-cost/export.pdf"):
        r = client.get(f"/api/parts/{pid}/{u}")
        assert r.status_code == 409, (u, r.status_code)
        assert r.json()["detail"].startswith("Blocked: FEA Rev00 Fail") and "Go with risk" in r.json()["detail"]
    r = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert r.status_code == 409 and r.json()["blocked"]["blocked"][0]["step"] == "fea"
    assert not output_pack.packs(pid)

    # Fix: recorded, says where; still blocked (nothing is made)
    f = client.post(f"/api/parts/{pid}/steps/fea/fix", json={"note": "pillars"})
    assert f.status_code == 200 and f.json()["tab"] == "fea" and "Fix until pass" in f.json()["how"]
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409
    assert any(h["action"] == "fix_chosen" for h in register.part_detail(pid)["history"])

    # decision 2: Go with risk needs a reason; then the outputs are made with the red warning; the record is kept
    # owner 2 Jan 2027: the reason is optional now (checked in test_step_decisions); a step that did not fail still has no risk
    assert client.post(f"/api/parts/{pid}/steps/sim2/risk", json={"reason": "not failed"}).status_code == 400
    r = client.post(f"/api/parts/{pid}/steps/fea/risk", json={"reason": "trial lot only, B plate checked at T0"})
    assert r.status_code == 200, r.text
    assert {x["step"]: x for x in r.json()["steps"]}["fea"]["state"] == "Risk"
    risk = r.json()["risks"][0]
    assert risk["step"] == "fea" and risk["step_rev"] == 0 and risk["reason"].startswith("trial lot") and risk["accepted_by"]
    assert risk["numbers"]["over"] == 1 and "B plate" in risk["detail"] and risk["closed_at"] is None
    b = client.get(f"/api/parts/{pid}/tool-bom")
    assert b.status_code == 200
    assert any(w.startswith("RISK ACCEPTED: FEA Rev00 Fail") and "trial lot" in w for w in b.json()["gate"]["warnings"])
    assert client.get(f"/api/parts/{pid}/tool-cost/export.pdf").status_code == 200
    assert client.post(f"/api/parts/{pid}/steps/fea/risk", json={"reason": "twice"}).status_code == 400      # already accepted

    # decision 5: the output pack is a set revision with the step revisions and the risk warning (a short pack for the test)
    monkeypatch.setitem(output_pack.CATALOGUE, "mould", [output_pack._get("tool_cost", "tool-cost/export.pdf", "Tool cost (PDF)")])
    pk = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert pk.status_code == 200, pk.text
    pk = output_pack.wait(pid, pk.json()["id"], 600)
    assert pk["status"] == "done", pk
    assert pk["steps"]["fea"] == {"rev": 0, "result": "Fail"} and pk["steps"]["tool_design"]["rev"] == 0
    assert any(w.startswith("RISK ACCEPTED: FEA") for w in pk["gate"]["warnings"])
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/parts/{pid}/output-packs/{pk['id']}/pack.zip").content))
    index = z.read(next(n for n in z.namelist() if n.endswith("00 Index.txt"))).decode()
    assert "CHECKS AND RISKS:" in index and "RISK ACCEPTED: FEA Rev00 Fail" in index and "fea: Rev00 Fail" in index
    pdf = z.read(next(n for n in z.namelist() if n.endswith("00 Revisions and checks.pdf")))
    assert pdf.startswith(b"%PDF")
    s = _steps(pid)
    assert s["output"]["state"] == "Watch" and s["output"]["latest"]["numbers"]["pack_rev"] == "Rev.00"
    assert s["_all"]["sets"][0]["rev"] == "Rev.00" and s["_all"]["sets"][0]["steps"]["fea"]["result"] == "Fail"

    # Fix in the loop: the FEA page's correction = tool design Rev01; the FEA on Rev00 is out of date
    # (25 Dec 2026: a line at Go with risk is left alone until it is set to Do correction)
    a = client.post(f"/api/parts/{pid}/fea/fix", json={"note": "pillars"})
    assert a.status_code == 400 and "Go with risk is not corrected" in a.json()["detail"]
    row = next(p for t in client.get(f"/api/parts/{pid}/fea").json()["tools"] for p in t["parts"] if p["name"].startswith("B plate"))
    assert client.post(f"/api/parts/{pid}/fea/decisions", json={"lines": [{"run_id": row["run"]["id"], "decision": "correct"}]}).status_code == 200
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409                    # no longer accepted: blocked again
    a = client.post(f"/api/parts/{pid}/fea/fix", json={"note": "pillars", "chosen": True})
    assert a.status_code == 200, a.text
    state["fail"] = False
    _ok_watch_steps(pid)
    monkeypatch.setenv("DTC_AUTO_RERUN", "1")                      # decision 3: the later steps run again by themselves
    s = _steps(pid)                                                # sees the FEA out of date → starts the re-run
    # the correction makes the corrected design at once (its pillars are checked on the mould base really used): Rev01, the FEA is still on Rev00
    assert s["tool_design"]["state"] == "Pass" and s["tool_design"]["latest"]["rev"] == 1
    assert s["fea"]["state"] == "Out of date" and s["fea"]["latest"]["rev"] == 0
    t0 = time.time()
    for _ in range(4):                          # rule 1: a re-run that meets a Watch step waits; his OK starts it again
        while step_runner.state(pid).get("running") and time.time() - t0 < 600:
            time.sleep(1)
        run = step_runner.state(pid)
        if not (run.get("stopped_at") and "Waits for your decision" in (run.get("message") or "") and "(Watch)" in run["message"]):
            break
        k = run["stopped_at"]
        t = client.get(f"/api/parts/{pid}/steps/{k}/decision").json()
        assert client.post(f"/api/parts/{pid}/steps/{k}/decision",
                           json={"rows": [{"key": p["key"], "choice": "ok"} for p in t["points"]]}).status_code == 200
        time.sleep(0.5)
    run = step_runner.state(pid)
    assert not run["running"] and any(d["step"] == "fea" for d in run["done"]), (run.get("message"), run.get("stopped_at"), run.get("done"))
    s = _steps(pid)
    assert s["tool_design"]["latest"]["rev"] == 1 and "tool design Rev00 → Rev01" in s["tool_design"]["latest"]["change"]
    assert s["fea"]["state"] == "Pass" and s["fea"]["latest"]["rev"] == 1 and s["fea"]["latest"]["made_from"]["tool_design"] == 1
    assert s["fea"]["revisions"][1]["result"] == "Fail"                      # kept for ever
    assert "result Fail → Pass" in s["fea"]["latest"]["change"]
    risk = s["_all"]["risks"][0]
    assert risk["closed_at"] and "correction" in risk["closed_note"]         # closed when the line went to Do correction
    g = s["_all"]["gate"]
    assert not g["blocked"] and not g["risks"]
    # the tool cost with the pillars: made again by the re-run, from tool design Rev01
    assert s["tool_cost"]["state"] == "Pass" and s["tool_cost"]["latest"]["made_from"]["tool_design"] == 1
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 200
    assert client.get(f"/api/parts/{pid}/revisions.pdf").content.startswith(b"%PDF")


def test_auto_rerun_stops_at_the_first_failed_check(monkeypatch):
    state = {"fail": True}
    _fake_fea(monkeypatch, state)
    pid = _mould("SR4")
    _steps(pid)
    # owner 2 Jan 2027 (rule 1): a Watch step waits for his decision table first; he applies OK on each one
    for _ in range(6):
        out = step_runner.run_now(pid, "test")
        if out["stopped_at"] == "sim2":
            break
        assert "Waits for your decision" in out["message"], out
        t = client.get(f"/api/parts/{pid}/steps/{out['stopped_at']}/decision").json()
        r = client.post(f"/api/parts/{pid}/steps/{out['stopped_at']}/decision",
                        json={"rows": [{"key": p["key"], "choice": "ok"} for p in t["points"]]})
        assert r.status_code == 200, r.text
    # stage 80 R5 (owner "1+2"): Simulation 2 of this mould shows a defect, now a Fail: the re-run stops there
    assert out["stopped_at"] == "sim2" and "Simulation 2 (mould / die) Rev00 (Fail)" in out["message"], out
    r = client.post(f"/api/parts/{pid}/steps/sim2/risk", json={"reason": "test: defect accepted"})
    assert r.status_code == 200, r.text
    out = step_runner.run_now(pid, "test")
    assert out["stopped_at"] == "fea" and "FEA Rev00 (Fail)" in out["message"], out
    assert [d["step"] for d in out["done"]][-1] == "fea"
    assert "tool_cost" not in [d["step"] for d in out["done"]][-1:]          # nothing after the failed check


def test_sheet_crack_red_is_a_fail_that_blocks():
    pid = add_part(project("SR5"), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_progressive", "SR5-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 2000000})
    c = client.get(f"/api/parts/{pid}/crack-check").json()["counts"]
    if not c.get("red"):
        pytest.skip("this sample has no red crack check on this master data")
    s = _steps(pid)
    assert s["sim1"]["state"] == "Fail" and "red" in s["sim1"]["latest"]["detail"] and s["sim2"]["state"] == "N/A"
    r = client.get(f"/api/parts/{pid}/tool-bom")
    assert r.status_code == 409 and "Simulation 1 (part) Rev00 Fail" in r.json()["detail"]
    f = client.post(f"/api/parts/{pid}/steps/sim1/fix", json={}).json()
    assert f["tab"] == "simulation" and "Fix part 3D" in f["how"]


def test_hard_limit_texts_are_the_ones_the_simulations_write():
    """Decision 7 reads the start of the correction texts: they must stay the ones flow_sim / register / simulation write."""
    src = (ROOT / "backend/app/flow_sim.py").read_text() + (ROOT / "backend/app/register.py").read_text()
    for p in ("Short shot", "Misrun", "Walls too thin to fill", "Injection pressure", "No '", "The production machine"):
        assert p in step_revs.SIM2_HARD, p
        assert f'"{p}' in src or f'f"{p}' in src or f"{{what}} risk" in src and p in ("Short shot", "Misrun"), p
    assert "is not connected to the gate" in src
    assert "No '" in (ROOT / "backend/app/simulation.py").read_text()
    # air traps, weld lines, sink: Watch, not Fail
    for soft in ("Air traps on 1 cm²", "Weak / visible weld lines on 2 cm²", "Sink mark / void risk on 1 cm²"):
        assert not soft.startswith(step_revs.SIM2_HARD)


def test_revisions_tab_is_on_the_part_page():
    html = (ROOT / "frontend/part.html").read_text()
    assert "/static/revisions-tab.js" in html
    assert client.get("/static/revisions-tab.js").status_code == 200
    js = (ROOT / "frontend/part-page.js").read_text()
    assert 'revisions: "Revisions"' in js and '"files", "revisions", "history"]' in js      # below the process steps


def test_every_tool_design_revision_is_kept_without_opening_the_revisions_tab(monkeypatch):
    """Root cause found by the flow check: steps were recorded only when the Revisions tab / Tool BOM was opened, so tool
    design Rev00 and Rev01 of two FEA corrections were never recorded. Now each result is recorded when it is made."""
    from backend.app import sim_jobs
    _fake_fea(monkeypatch, {"fail": True})
    pid = _mould("SR6")
    for _ in range(2):
        j = client.post(f"/api/parts/{pid}/fea")                       # the FEA page's button (a job)
        assert j.status_code == 200, j.text
        assert sim_jobs.wait(j.json()["id"], 600)["status"] == "done"
        assert client.post(f"/api/parts/{pid}/fea/fix", json={"note": "pillars"}).status_code == 200
        assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200       # the Tool design tab
    with __import__("backend.app.projects_db", fromlist=["x"]).engine().connect() as conn:
        from sqlalchemy import select
        from backend.app import projects_db as db
        rows = conn.execute(select(db.step_revisions.c.step, db.step_revisions.c.rev, db.step_revisions.c.numbers)
                            .where(db.step_revisions.c.part_id == pid)).mappings().all()
    td = sorted(r["numbers"]["design_rev"] for r in rows if r["step"] == "tool_design")
    assert td == [0, 1, 2], td
    fe = [r for r in rows if r["step"] == "fea"]
    assert sorted(r["numbers"]["design_rev"] for r in fe) == [0, 1]                 # each FEA on its own design revision


def test_a_cost_run_does_not_make_the_design_steps_out_of_date():
    """Root cause found by the flow check (all 13 parts showed 'Design analysis Out of date'): the design fingerprint took
    the whole part row, and a cost run writes its result there (rm_cost_inr, rm_cost_id, updated_at). So a cost run made the
    kept design analysis and the kept tool design 'out of date' (and the auto re-run would run them again for nothing).
    Now the cost results on the part row are left out of the fingerprint; the inputs are kept in it."""
    from sqlalchemy import select
    from backend.app import projects_db as db
    pid = _mould("SR7")
    assert client.get(f"/api/parts/{pid}/design-analysis").status_code == 200
    assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200
    before = _steps(pid)
    assert before["design_analysis"]["state"] in ("Pass", "Watch")
    for url in ("rm-cost", "tool-cost"):                                # the cost buttons, again and again
        assert client.post(f"/api/parts/{pid}/{url}", json={}).status_code == 200
    client.get(f"/api/parts/{pid}/piece-cost")
    after = _steps(pid)
    for k in ("design_analysis", "tool_design"):
        assert after[k]["state"] == before[k]["state"], (k, after[k]["state"])
        assert after[k]["latest"]["rev"] == before[k]["latest"]["rev"], k          # no new revision for nothing
    with db.engine().connect() as conn:
        n = conn.execute(select(db.step_revisions.c.id).where((db.step_revisions.c.part_id == pid)
                                                              & (db.step_revisions.c.step == "tool_design"))).fetchall()
    assert len(n) == 1
    # an input change still counts: the annual volume is a design input
    client.put(f"/api/parts/{pid}", json={"annual_volume": 400000})
    assert _steps(pid)["design_analysis"]["state"] == "Out of date"
