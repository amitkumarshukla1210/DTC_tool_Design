"""Forged parts (roadmap stage 71a): forging weight, press, sequence, heating, die set and part cost, end to end."""

import pytest

from backend.app import costing_setup, forging, master_data, mould_db, register_setup
from tests.test_rm_cost import add_part, client, detail, project

FLANGE, SHAFT = "forged_flange.step", "machined_shaft.step"
C45 = "C45 (EN8) forging steel"


def _all(pid):
    for k in ("rm-cost", "tool-cost", "piece-cost"):
        r = client.post(f"/api/parts/{pid}/{k}", json={})
        assert r.status_code == 200, (k, r.text)
    return (client.get(f"/api/parts/{pid}/rm-cost/trace").json(), client.get(f"/api/parts/{pid}/tool-cost/trace").json(),
            client.get(f"/api/parts/{pid}/piece-cost/trace").json())


def test_master_data_is_seeded_and_seed_adds_nothing_twice():
    assert register_setup.processes()["forging_hot_closed"]["part_type"] == "forging"
    assert {p["process"] for p in mould_db.tables()["forging_processes"]} >= {
        "forging_hot_closed", "forging_hot_nonferrous", "forging_cold", "forging_open"}
    assert any(m["material"] == C45 for m in master_data.tables()["Materials"])
    assert forging.material_row(C45)["is_example"]
    assert {m["machine_id"] for m in costing_setup.tables()["machines"]} >= {"FP-400", "CF-250", "OD-1000"}
    assert not any(forging.seed().values())


def test_hot_closed_die_flange_rm_press_die_and_part_cost():
    p = project("F1")
    pid = add_part(p, FLANGE, C45, "forging_hot_closed", "FG-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
    rm, tt, pc = _all(pid)
    n = rm["nodes"]
    assert n["calc:gross_g"]["value"] > n["calc:forged_g"]["value"] > 0
    assert n["calc:flash_g"]["value"] > 0 and n["calc:scale_g"]["value"] > 0      # hot closed die: flash and scale
    assert 40 < n["calc:material_yield_pct"]["value"] < 100
    assert tt["part_type"] == "forging" and tt["process_code"] == "forging_hot_closed"
    need = tt["nodes"]["calc:press_t_needed"]["value"]
    assert tt["press"]["tonnage_t"] >= need and tt["press"]["process"] == "Forging press"
    smaller = [m for m in costing_setup.tables()["machines"] if m["process"] == "Forging press" and m["tonnage_t"] < tt["press"]["tonnage_t"]]
    assert all(m["tonnage_t"] < need for m in smaller)                                # smallest press that fits
    assert "Pierce" in tt["sequence"]["press"]                                        # bore pierced after forging
    assert tt["sequence"]["after"] == ["Heat treatment", "Shot blasting"]
    nd = tt["named"]
    assert nd["die_sets"] >= 1 and nd["die_life_set"] > 0
    assert tt["capex_inr"] > tt["value_inr"] > 0
    # part cost: forging cycle, press MHR, process extra in utilities, die amortised over its life
    assert pc["machine"] == tt["press"]["machine_id"]
    assert pc["nodes"]["mc:calc:cycle_s"]["value"] == pytest.approx(nd["cycle_s"])
    assert pc["nodes"]["mc:calc:process_extra_cost"]["value"] == pytest.approx(nd["process_extra_cost"])
    assert nd["process_extra_cost"] > 0
    assert pc["nodes"]["calc:utility_cost"]["value"] >= nd["process_extra_cost"]
    assert pc["value_inr"] > n["calc:net_rm_cost"]["value"]


def test_cold_open_and_non_ferrous_processes_pick_their_machines():
    p = project("F2")
    cold = add_part(p, SHAFT, "SAE 1010 cold heading wire", "forging_cold", "FC-1")
    _, tt, _ = _all(cold)
    assert tt["press"]["process"] == "Cold former" and tt["nodes"]["calc:heating_cost"]["value"] == 0
    rm = client.get(f"/api/parts/{cold}/rm-cost/trace").json()
    assert rm["nodes"]["calc:flash_g"]["value"] == 0 and rm["nodes"]["calc:scale_g"]["value"] == 0
    opn = add_part(p, SHAFT, C45, "forging_open", "FO-1")
    _, tt, _ = _all(opn)
    assert tt["press"]["process"] == "Open-die press"
    al = add_part(p, FLANGE, "Aluminium 6082 forging", "forging_hot_nonferrous", "FA-1")
    _, tt, _ = _all(al)
    assert tt["press"]["process"] == "Forging press"
    steel = add_part(p, FLANGE, C45, "forging_hot_closed", "FS-1")
    _, ts, _ = _all(steel)
    assert tt["named"]["forging_force_t"] < ts["named"]["forging_force_t"]          # aluminium flows easier


def test_model_switch_and_heat_treat_off():
    p = project("F3")
    pid = add_part(p, FLANGE, C45, "forging_hot_closed", "FG-3")
    rm, tt, _ = _all(pid)
    machined_g = rm["nodes"]["calc:forged_g"]["value"]
    extra = tt["named"]["process_extra_cost"]
    r = client.put(f"/api/parts/{pid}", json={"tool_inputs": {"model": "forging", "heat_treat_on": False}})
    assert r.status_code == 200, r.text
    rm, tt, _ = _all(pid)
    assert rm["nodes"]["calc:forged_g"]["value"] < machined_g                         # no machining / draft allowance
    assert tt["model"] == "forging" and tt["sequence"]["after"] == ["Shot blasting"]
    assert tt["named"]["process_extra_cost"] < extra
    assert client.put(f"/api/parts/{pid}", json={"tool_inputs": {"model": "casting"}}).status_code == 400


def test_exports_of_a_forged_part():
    p = project("F4")
    pid = add_part(p, FLANGE, C45, "forging_hot_closed", "FG-4")
    _all(pid)
    for u in ("tool-cost/export.xlsx", "tool-cost/export.pdf", "piece-cost/export.pdf", "rm-cost/export.xlsx", "po-pack.zip"):
        r = client.get(f"/api/parts/{pid}/{u}")
        assert r.status_code == 200 and len(r.content) > 1000, u


def test_non_forged_part_has_no_process_extra():
    p = project("F5")
    pid = add_part(p)
    for k in ("rm-cost", "tool-cost", "piece-cost"):
        client.post(f"/api/parts/{pid}/{k}", json={})
    pc = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    node = next(v for k, v in pc["nodes"].items() if k.endswith("process_extra_cost"))
    assert node["value"] == 0


def test_forging_source_is_validated():
    data = costing_setup.tables()
    rows = [r for r in data["formula_inputs"] if r["scope"] == "forging" and r["source"] == "forging"]
    assert rows
    for bad in (dict(rows[0], item="no_such_item"), dict(rows[0], scope="rm_forging")):
        with pytest.raises(costing_setup.SetupError):
            costing_setup.write(data | {"formula_inputs": [*data["formula_inputs"], bad]})
