"""Owner, 29 Dec 2026: PP + 40 % CaCO3 as a part material. The shipped master data has everything the 30 % grade has (material
row, prices in the same countries, flow data, process window), so RM, tool and part cost, process sheet and Simulation 2 work."""
import time

import pytest

from backend.app import flow_sim, master_data, material_grades, process_params
from tests.test_rm_cost import add_part, client, detail, project

P30, P40 = "PP CaCO3 30 % (mineral filled)", "PP CaCO3 40 % (mineral filled)"


def _countries(category, item):
    return {r["country"] for r in material_grades._approved(category, item)}


def test_the_40_grade_has_everything_the_30_grade_has():
    mats = {r["material"]: r for r in master_data.tables()["Materials"]}
    assert mats[P40]["density_g_cm3"] == pytest.approx(1 / (0.6 / 0.905 + 0.4 / 2.71), abs=0.01)     # PP 0.905, CaCO3 2.71 g/cm3
    assert mats[P40]["material_type"] == mats[P30]["material_type"] and "EXAMPLE" in mats[P40]["notes"]
    for cat in ("material", "material_scrap"):
        assert _countries(cat, P40) == _countries(cat, P30) != set()
        assert all(r["is_example"] for r in material_grades._approved(cat, P40))                     # never shown as a real price
    # flow data and process window of the mineral-filled PP, not of the unfilled one
    talc = flow_sim.material("PP talc filled 20 %")
    for k in ("viscosity_pa_s", "diffusivity_mm2_s", "shrinkage_pct", "modulus_mpa"):
        assert flow_sim.material(P40)[k] == talc[k]
    assert process_params.window(P40) == process_params.window("PP talc filled 20 %") != {}


def test_seed_adds_nothing_twice():
    assert set(material_grades.seed().values()) == {0}


def test_cost_process_sheet_and_simulation_2_work():
    pid = add_part(project(), material=P40)
    for step in ("rm-cost", "tool-cost", "piece-cost"):
        assert client.post(f"/api/parts/{pid}/{step}", json={}).status_code == 200
    d = detail(pid)
    v = d["rm"]["latest"]
    assert v["net_weight_g"] == pytest.approx(d["revisions"][0]["geometry"]["volume_cm3"] * 1.23, rel=1e-5)
    assert d["piece_cost_inr"] > v["net_rm_cost_inr"] > 0
    r = client.get(f"/api/parts/{pid}/process-parameters").json()
    assert "no Process windows row" not in r["source"]
    j = client.post(f"/api/parts/{pid}/flow-simulation", json={}).json()
    for _ in range(300):
        s = client.get(f"/api/parts/{pid}/sim-jobs/{j['id']}").json()
        if s["status"] not in ("queued", "running"):
            break
        time.sleep(0.5)
    assert s["status"] == "done", s
