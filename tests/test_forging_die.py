"""Forging die design (roadmap stage 71b): 3D die set from the die cost's sizes, drawings, sequence, fill check, FEA parts."""

import io
import zipfile

import pytest

from backend.app import costing_setup, forging_die, output_pack, production_data
from tests.test_rm_cost import add_part, client, project

FLANGE, SHAFT = "forged_flange.step", "machined_shaft.step"
C45 = "C45 (EN8) forging steel"


def _forged(code, file=FLANGE, material=C45, process="forging_hot_closed"):
    p = project(code)
    pid = add_part(p, file, material, process, code)
    client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
    for k in ("rm-cost", "tool-cost", "piece-cost"):
        r = client.post(f"/api/parts/{pid}/{k}", json={})
        assert r.status_code == 200, (k, r.text)
    return pid, client.get(f"/api/parts/{pid}/tool-cost/trace").json()


def test_seed_is_shipped_and_die_formulas_follow_the_design():
    assert not any(forging_die.seed().values())
    f = {r["name"]: r["formula"] for r in costing_setup.tables()["cost_formulas"] if r["scope"] == "forging"}
    for name, (_old, new, *_x) in forging_die.CHANGED.items():
        assert f[name] == new
    assert {"land_w_mm", "gutter_w_mm", "impression_cm3", "impression_cm2"} <= set(f)


def test_flange_die_set_matches_the_die_cost():
    pid, tt = _forged("FD1")
    n = dict(tt["named"], forging_cm3=tt["nodes"]["rm:calc:forging_cm3"]["value"])
    step = tt["nodes"]["in:die_block_step_mm"]["value"]
    assert n["die_l_mm"] % step == 0 and n["die_w_mm"] % step == 0 and n["die_h_mm"] % (2 * step) == 0
    assert n["land_w_mm"] > 0 and n["gutter_w_mm"] > n["land_w_mm"] and n["impression_cm3"] > n["impressions"] * n["forging_cm3"]
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    tools = {t["key"]: t for t in r.json()["tools"]}
    assert list(tools) == ["finisher", "blocker", "trim"]                       # flange: blocker (fill ratio) and pierced holes
    fin = {c["name"]: c for c in tools["finisher"]["components"]}
    assert fin["Finisher top die"]["size"] == [n["die_l_mm"], n["die_w_mm"], n["die_h_mm"] / 2]
    assert fin["Finisher bottom die"]["material"] == forging_die.DIE_STEEL
    assert len([c for c in tools["trim"]["components"] if c["name"].startswith("Pierce punch")]) == 5   # bore + 4 holes
    sunk = next(x for x in tools["finisher"]["notes"] if x.startswith("Sunk in 3D"))
    v3d = float(sunk.split("Sunk in 3D: ")[1].split(" cm³")[0].replace(",", ""))
    cost_fin = n["forging_cm3"] * 1.012 + n["land_cm3"] + n["gutter_cm3"]        # one impression (hot) + land + gutter
    assert abs(v3d - cost_fin) / cost_fin < 0.10                                 # 3D = cost (hot shrinkage + webs aside)


def test_downloads_drawings_and_release_pack():
    pid, _ = _forged("FD2")
    for u in ("tool-design.png?die=finisher", "tool-design.pdf?die=trim", "tool-design.step?die=blocker", "forging/drawing.pdf",
              "forging/sequence.pdf", "forging/fill.pdf", "forging/fill.png"):
        r = client.get(f"/api/parts/{pid}/{u}")
        assert r.status_code == 200 and len(r.content) > 5000, u
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/parts/{pid}/tool-design.zip").content))
    names = z.namelist()
    assert any(x.endswith("_forging_drawing.pdf") for x in names) and any(x.endswith("_forging_sequence.pdf") for x in names)
    assert any(x.endswith("_forging_fill_check.pdf") for x in names)
    pd = production_data.part(pid)
    total = sum(t["sums"]["tool_cost_inr"] for t in pd["tools"])
    tt = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    assert total == pytest.approx(tt["value_inr"], rel=1e-6)                     # the dies share the die set cost exactly


def test_fill_check_and_fea_parts():
    pid, _ = _forged("FD3")
    r = client.get(f"/api/parts/{pid}/forging/fill")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["preform"]["key"] == "blocker" and j["fill_pct"] == pytest.approx(100.0) and j["ok"]
    assert len(j["rows"]) == 24 and j["brings_cm3"] > j["needs_cm3"]
    f = client.get(f"/api/parts/{pid}/fea").json()
    parts = [p["name"] for t in f["tools"] if t["key"] == "finisher" for p in t["parts"]]
    assert parts == ["Finisher top die", "Finisher bottom die"]
    assert next(t for t in f["tools"] if t["key"] == "finisher")["rules"]["fea_allow_stress_mpa"] == 700


def test_cold_and_open_die_sets():
    pid, tt = _forged("FD4", SHAFT, "SAE 1010 cold heading wire", "forging_cold")
    keys = [t["key"] for t in client.get(f"/api/parts/{pid}/tool-design").json()["tools"]]
    assert keys[0] == "finisher" and "trim" not in keys                        # no flash, no pierce: no trim die
    pid, tt = _forged("FD5", SHAFT, C45, "forging_open")
    r = client.get(f"/api/parts/{pid}/tool-design").json()
    assert [t["key"] for t in r["tools"]] == ["flat"]


def test_output_pack_lists_the_forging_outputs():
    paths = {x.get("path") for x in output_pack.catalogue("forging")}
    assert {"tool-design.zip", "forging/drawing.pdf", "forging/sequence.pdf", "forging/fill.pdf", "fea"} <= paths
