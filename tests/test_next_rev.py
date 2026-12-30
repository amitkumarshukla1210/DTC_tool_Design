"""Owner, 30 Dec 2026: "in SIM 1 and 2, if I want to run next Rev. after selecting my decision, I should have the option for next rev and run"."""
import os

import pytest

from backend.app import mould_db, next_rev, process_basis, register, step_revs
from tests.test_mould_fixes import _part, _sim2
from tests.test_rm_cost import client


def _steps(pid):
    return {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}


def _gates(pid):
    return [(round(g["x"], 1), round(g["y"], 1)) for g in next_rev._own(register.tool_designs(pid)[2][0][1])]


def _post(pid, **data):
    return client.post(f"/api/parts/{pid}/next-rev/sim2", json=data)


def _named(pid, start):
    return [c for c in register.tool_designs(pid)[2][0][1]["components"] if c.name.startswith(start)]


def test_the_bom_rows_are_shipped_and_only_added():
    assert next_rev.seed() == {"added": 0}
    assert {r["element"] for r in next_rev.BOM} <= {r["element"] for r in mould_db.tables()["bom_elements"] if r["part_type"] == "plastic"}


def test_moved_gate_makes_the_next_revision_of_design_and_simulation_and_asks_for_a_new_decision(monkeypatch):
    pid = _part("NXR1")
    register.compute_tool(pid, "test")
    monkeypatch.setattr(step_revs, "SIM2_DEFECTS", ("",))                          # every correction counts as a failure
    monkeypatch.setattr(step_revs, "SIM2_HARD_IN", ("",))
    _sim2(pid)
    s = _steps(pid)["sim2"]
    assert s["state"] == "Fail" and s["latest"]["rev"] == 0
    assert client.post(f"/api/parts/{pid}/steps/sim2/risk", json={"reason": "only for the trial"}).status_code == 200
    st = client.get(f"/api/parts/{pid}/next-rev/sim2").json()
    assert st["can"] and st["kind"] == "direct sprue" and st["at"] == [[0.0, 0.0]] and st["move_x"] and st["move_y"] and not st["count"]
    r = _post(pid, dx=0, dy=0)
    assert r.status_code == 400 and "Nothing is changed" in r.json()["detail"]
    x = round(st["max_x"] / 3, 1)
    r = _post(pid, dx=x, dy=0)
    assert r.status_code == 200, r.text
    assert _gates(pid) == [(x, 0.0)]
    for name in ("Sprue bush", "Locating ring"):                                   # the sprue goes with its gate
        assert _named(pid, name)[0].locs[0][0] == x
    assert _steps(pid)["sim2"]["state"] == "Out of date"
    _sim2(pid)
    s = _steps(pid)
    assert s["sim2"]["latest"]["rev"] == 1 and s["sim2"]["state"] == "Fail"        # Rev.01 failed too: a new decision, not the old one
    assert s["tool_design"]["latest"]["rev"] >= 1
    old = client.get(f"/api/parts/{pid}/steps").json()["risks"][0]
    assert old["reason"] == "only for the trial" and old["closed_at"]              # the old decision is kept
    d = register.part_detail(pid, with_rm=False)
    client.put(f"/api/parts/{pid}", json={"tool_inputs": {"cavities": 1}})         # the Tool features form does not lose the gate
    assert next_rev.current(register.part_detail(pid, with_rm=False)["tool_inputs"])["dx"] == x and d["tool_inputs"]["gate_place"]["rev"] == 1


def test_a_place_off_the_part_is_refused_and_nothing_changes():
    pid = _part("NXR2")
    client.put(f"/api/parts/{pid}/cavities", json={"cavities": 2})
    before, ti = _gates(pid), register.part_detail(pid, with_rm=False)["tool_inputs"]
    st = client.get(f"/api/parts/{pid}/next-rev/sim2").json()
    assert st["kind"] == "edge" and st["count"] and st["move_x"] != st["move_y"]
    free, fixed = ("dx", "dy") if st["move_x"] else ("dy", "dx")
    assert _post(pid, **{fixed: 5}).status_code == 400
    r = _post(pid, **{free: 9999})
    assert r.status_code == 400 and "does not touch the part" in r.json()["detail"]
    assert _gates(pid) == before and register.part_detail(pid, with_rm=False)["tool_inputs"] == ti
    assert _post(pid, **{free: 5, "gates": 2}).status_code == 200
    assert len(_gates(pid)) == 2 and _gates(pid) != before


def test_hot_runner_gets_more_nozzles_with_their_cost():
    pid = _part("NXR3")
    client.put(f"/api/parts/{pid}", json={"tool_inputs": {"hot_runner": True}})
    register.compute_tool(pid, "test")
    st = client.get(f"/api/parts/{pid}/next-rev/sim2").json()
    assert st["kind"] == "hot-runner nozzle" and st["gates"] == 1 and st["count"]
    r = _post(pid, gates=2)
    if r.status_code == 400:                                                       # the plain cooling lines are in the way: it says so
        assert "cooling line" in r.json()["detail"]
        r = _post(pid, gates=2, dy=2)
    assert r.status_code == 200, r.text
    assert len(_gates(pid)) == 2 and len(_named(pid, "Hot runner nozzle")[0].locs) == 2 and len(register.design_gates(pid)["points"]) == 2
    rate = 45000 + 60000 + 15000 * 2
    assert r.json()["tool_after_inr"] - r.json()["tool_before_inr"] >= rate, r.json()


@pytest.mark.parametrize("process,material,code", [("die_casting", "Aluminium ADC12 / A383", "NXR4"), ("eps_moulding", "EPS bead grade S (20 kg/m3)", "NXR5"), ("foundry", "Grey cast iron FG260", "NXR6")])
def test_die_casting_eps_and_foundry_gates_move_too(process, material, code):
    pid = _part(code, material, process)
    st = client.get(f"/api/parts/{pid}/next-rev/sim2").json()
    assert st["can"], st
    before = _gates(pid)
    r = _post(pid, **({"dx": 6} if st["move_x"] else {"dy": 6}))
    assert r.status_code == 200, r.text
    now = _gates(pid)
    assert len(now) == len(before) and all(abs(a[0] - b[0]) + abs(a[1] - b[1]) == pytest.approx(6, abs=0.2) for a, b in zip(now, before))


def test_simulation_1_with_another_grade_makes_the_next_revision_and_simulation_2_is_out_of_date():
    pid = _part("NXR7")
    client.get(f"/api/parts/{pid}/simulation")
    register.compute_tool(pid, "test")
    _sim2(pid)
    s = _steps(pid)
    assert s["sim1"]["latest"]["rev"] == 0 and s["sim2"]["state"] not in ("Not run", "Out of date")
    assert client.post(f"/api/parts/{pid}/next-rev/sim1", json={"material": "ABS"}).status_code == 400
    r = client.post(f"/api/parts/{pid}/next-rev/sim1", json={"material": "PP"})
    assert r.status_code == 200, r.text
    s = _steps(pid)
    assert r.json()["new_rev"] and s["sim1"]["latest"]["rev"] == 1
    assert process_basis._sim2_run(pid, "plastic", "A", check=True) is None and s["sim2"]["state"] == "Out of date"


def test_next_rev_and_run_in_the_browser():
    from tests.test_part_page_flow import _browser
    pid = _part("NXR8")
    client.get(f"/api/parts/{pid}/simulation")
    _sim2(pid)
    assert _steps(pid)["sim2"]["latest"]["rev"] == 0
    _browser("next_rev_check.js", pid, *([os.environ["DTC_SHOTS"]] if os.environ.get("DTC_SHOTS") else []))
