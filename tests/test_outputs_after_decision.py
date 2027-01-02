"""Owner, 30 Dec 2026: "in FEA I decided I will go with risk, still output not completed", "why my file is not green".
A decision (Go with risk) was not seen as a change: the cards kept "not possible" and "Make output pack" gave the old pack back.
A failed check is played (made-up part); everything else is what a user does."""
import os
import re
from pathlib import Path

import pytest

from backend.app import fea, fea_decisions, output_pack, register, step_revs
from tests.test_rm_cost import client
from tests.test_step_revisions import _fake_fea, _mould

ROOT = Path(__file__).resolve().parents[1]
COST, COUNTRY = "Tool cost (PDF)", "All countries: part and tool landed (PDF)"


@pytest.fixture
def blocked(monkeypatch):
    """A part whose Simulation 2 failed while its output pack was made."""
    monkeypatch.setitem(output_pack.CATALOGUE, "mould", [output_pack._get("tool_cost", "tool-cost/export.pdf", COST),
                                                         output_pack._get("tool_cost", "country-comparison/export.pdf", COUNTRY)])
    monkeypatch.setitem(step_revs.OBSERVE, "sim2", lambda *a: step_revs._r("Fail", "run #1: Weak / visible weld lines on 1.6 cm²", "x"))
    output_pack._PENDING.clear()
    pid = _mould("DEC")
    with monkeypatch.context() as m:                    # the check failed after the start: the pack ran on
        m.setattr(output_pack, "_gate", lambda *a: None)
        r = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert output_pack.wait(pid, r.json()["id"], 300)["status"] == "done"
    yield pid
    output_pack._PENDING.clear()


def cards(pid):
    o = client.get(f"/api/parts/{pid}/outputs").json()
    return o, {it["label"]: it for g in o["groups"] for it in g["items"]}


def risk(pid):
    r = client.post(f"/api/parts/{pid}/steps/sim2/risk", json={"reason": "weld line is on the hidden side"})
    assert r.status_code == 200, r.text


def test_the_card_says_whose_decision_it_waits_for_and_goes_green_after_it(blocked):
    pid = blocked
    o, c = cards(pid)
    assert c[COUNTRY]["state"] == "ready"
    assert c[COST]["state"] == "blocked" and "Simulation 2" in c[COST]["reason"] and "Go with risk" in c[COST]["reason"]
    assert [x["step"] for x in o["gate"]["blocked"]] == ["sim2"]
    r = client.post(f"/api/parts/{pid}/output-packs", json={"force": False})         # not "nothing changed": it says what is missing
    assert r.status_code == 409 and "Simulation 2" in r.json()["detail"]

    risk(pid)
    o, c = cards(pid)
    assert c[COST]["state"] == "unchecked" and "Make output pack" in c[COST]["reason"] and not o["gate"]["blocked"]
    r = client.post(f"/api/parts/{pid}/output-packs", json={"force": False})         # the button of the Files page
    assert r.status_code == 200 and r.json()["rev"] == "Rev.01", r.text
    assert output_pack.wait(pid, r.json()["id"], 300)["status"] == "done"
    o, c = cards(pid)
    assert {x["state"] for x in c.values()} == {"ready"}
    again = client.post(f"/api/parts/{pid}/output-packs", json={"force": False}).json()
    assert again["rev"] == "Rev.01"                                                  # a complete pack is still used again


def test_the_automatic_pack_follows_the_decision_once(blocked):
    pid = blocked
    assert output_pack.watch_once(1000.0) == [] and output_pack.watch_once(1000.0 + 10 * output_pack.AUTO_DELAY_S) == []
    risk(pid)
    assert output_pack.watch_once(2000.0) == []
    assert output_pack.watch_once(2001.0 + output_pack.AUTO_DELAY_S) == [pid]
    p = output_pack.packs(pid)[0]
    assert p["rev"] == "Rev.01" and output_pack.wait(pid, p["id"], 300)["status"] == "done"
    assert output_pack.watch_once(9000.0) == [] and output_pack.watch_once(9000.0 + 10 * output_pack.AUTO_DELAY_S) == []


def test_the_pages_name_the_other_check_that_blocks(blocked):
    g = client.get(f"/api/parts/{blocked}/gate").json()
    assert [x["step"] for x in g["blocked"]] == ["sim2"]
    risk(blocked)
    assert client.get(f"/api/parts/{blocked}/gate").json()["blocked"] == []
    js = (ROOT / "frontend" / "parts.js").read_text(encoding="utf-8")
    assert "/gate`" in js and not re.search(r"goes with risk: Tool BOM, cost and output are open\.</p>' : \"\"", js)
    assert "waiting for your decision" in (ROOT / "frontend" / "part-extra.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("step", ["sim1", "sim2", "fea"])
def test_go_with_risk_opens_the_next_step_and_fills_both_cost_groups_in_any_revision(step, monkeypatch):
    """Owner: "in SIM1, 2 and FEA, in any revision, if I approve go with risk, data should be saved and go for next step, and output pack
    to have data: Tool cost - all countries and Part cost - all countries"."""
    monkeypatch.setitem(output_pack.CATALOGUE, "mould", list(output_pack.COSTS))
    now = {"fail": False}
    if step == "fea":
        _fake_fea(monkeypatch, now)                                                  # the real strength check, without the slow solver
    else:
        monkeypatch.setitem(step_revs.OBSERVE, step, lambda *a: step_revs._r("Fail" if now["fail"] else "Pass", "played", str(now["fail"])))
        monkeypatch.setitem(step_revs.OBSERVE, "fea", lambda *a: step_revs._r("Pass", "played", "f"))
    output_pack._PENDING.clear()
    pid = _mould("ANY" + step.upper())
    register.compute_piece(pid, "test")
    if step == "fea":
        fea.run(pid)
    client.get(f"/api/parts/{pid}/steps")
    now["fail"] = True                                                               # the check is made again: Rev.01 fails
    if step == "fea":
        fea.run(pid, everything=True)
    s = {x["step"]: x for x in client.get(f"/api/parts/{pid}/steps").json()["steps"]}[step]
    assert s["state"] == "Fail" and s["latest"]["rev"] == 1
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409               # without a decision: blocked, as before
    r = client.post(f"/api/parts/{pid}/steps/{step}/risk", json={"reason": "accepted for the trial lot"})
    assert r.status_code == 200, r.text
    saved = client.get(f"/api/parts/{pid}/steps").json()
    assert {x["step"]: x for x in saved["steps"]}[step]["state"] == "Risk" and saved["risks"][0]["reason"] == "accepted for the trial lot"
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 200               # the next step is open
    # owner 2 Jan 2027 ("first process step and output pickup data"): the steps before Part costing are done (OK on the Watch steps,
    # gross weight made again on the final tool design), then he saves the part cost; only then the part cost files are made
    from tests.test_step_revisions import _ok_watch_steps
    monkeypatch.setitem(step_revs.OBSERVE, "gross_weight", lambda *a: step_revs._r("Pass", "gross 100 g (shot 3D)", "gw-final"))
    _ok_watch_steps(pid)
    register.compute_piece(pid, "test")
    assert client.get(f"/api/parts/{pid}/steps").json()["part_cost"]["state"] == "Pass"
    r = client.post(f"/api/parts/{pid}/output-packs", json={"force": False})
    assert r.status_code == 200, r.text
    p = output_pack.wait(pid, r.json()["id"], 600)
    c = cards(pid)[1]
    assert {x["group"] for x in output_pack.COSTS} >= {"tool_cost", "part_cost"}
    assert {k: v["reason"] for k, v in c.items() if v["state"] != "ready"} == {}, p["status"]
    output_pack._PENDING.clear()


def test_in_the_browser_from_stuck_to_green(blocked, monkeypatch):
    """The owner's own way: FEA decided with risk, Simulation 2 failed, no button there, cost files white."""
    from tests.test_part_page_flow import _browser
    _fake_fea(monkeypatch, {"fail": True})
    fea.run(blocked)
    runs = [p["run"]["id"] for t in client.get(f"/api/parts/{blocked}/fea").json()["tools"] for p in t["parts"] if not p["run"]["ok"]]
    fea_decisions.save(blocked, [{"run_id": i, "decision": "risk", "reason": "it is ok"} for i in runs], "admin")
    _browser("go_with_risk_check.js", blocked, *([os.environ["DTC_SHOTS"]] if os.environ.get("DTC_SHOTS") else []))
