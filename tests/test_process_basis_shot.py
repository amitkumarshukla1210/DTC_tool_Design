"""Stage 78b part B (owner's decisions 16 Dec 2026), end to end:
    - process settings, part cost cycle time and the FEA load come from Simulation 2 (flow simulation with the mould design's
      gates) once it was run on the current tool design; before that from Simulation 1, marked Provisional
    - the FEA loads the tool with the full force of the machine: the production machine you chose (e.g. 400 t), else the next
      machine above the Simulation 2 clamp force; the part cost uses that machine's hour rate, and a change is a new cost
      version with the reason
    - the shot in 3D (parts of every cavity + sprue, runner, gates, biscuit, overflows, risers) is made with the tool design,
      can be viewed / downloaded, is in the output pack, and gives the gross weight of the RM cost
Root cause found on the way: the die casting design always drew the largest shot sleeve (Ø80), so the biscuit of a small part
was 4 × the one the gross-weight formula sizes; the design now sizes the sleeve by the shot (Ø40 for the sample cover)."""

import pytest
from fastapi.testclient import TestClient

from backend.app import fea, output_pack, process_basis, register, shot, sim_jobs
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def _cover(code, material="ABS", process="injection_moulding"):
    pid = add_part(project(code), "plastic_cover.step", material, process, f"{code}-1")
    client.put(f"/api/parts/{pid}/cavities", json={"cavities": 2 if process == "injection_moulding" else 1})
    assert client.post(f"/api/parts/{pid}/tool-cost", json={}).status_code == 200
    return pid


def _sim2(pid):
    j = client.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "design", "video": False})
    assert j.status_code == 200, j.text
    j = sim_jobs.wait(j.json()["id"], 1200)
    assert j["status"] == "done", j
    return j["run_id"]


def test_without_simulation_2_everything_is_provisional_and_unchanged():
    pid = _cover("PB1")
    pp = client.get(f"/api/parts/{pid}/process-parameters").json()
    assert pp["basis"]["provisional"] and pp["basis"]["source"] == "sim1" and "Provisional" in pp["basis"]["label"]
    s = client.get(f"/api/parts/{pid}/piece-cost").json()
    cyc = next(i for i in s["live"]["inputs"] if i["variable"] == "cycle_s")
    assert "Provisional" in str(s["live"]["nodes"][cyc["node"]].get("source"))
    sim1 = client.get(f"/api/parts/{pid}/simulation").json()["results"]["cycle_s"]
    assert s["live"]["nodes"][cyc["node"]]["value"] == pytest.approx(sim1, abs=1e-3)     # numbers as before stage 78b
    tr = register.tool_trace(pid)
    _, src = fea._force_n(tr, {"key": "mould", "name": "Mould"}, fea._basis(pid, tr, register.tool_designs(pid)[1]))
    assert src.endswith("(tool cost)")                                                    # FEA load as before
    assert client.get(f"/api/parts/{pid}/process-parameters.pdf").status_code == 200


def test_simulation_2_sets_cycle_machine_price_and_fea_load():
    pid = _cover("PB2")
    assert client.post(f"/api/parts/{pid}/piece-cost", json={}).json()["version"] == 1
    run = _sim2(pid)
    rev = register.part_detail(pid, with_rm=False)["rev"]
    b = process_basis.basis(pid, "plastic", rev)
    flow = register.sim_run(pid, run)["summary"]["results"]
    sim1 = client.get(f"/api/parts/{pid}/simulation").json()["results"]
    assert b["source"] == "sim2" and not b["provisional"] and b["run_id"] == run
    assert b["cycle_s"] == pytest.approx(flow["cycle_s"] + sim1.get("insert_load_s", 0), abs=1e-6)   # + steps Sim 2 lacks
    assert b["clamp_t"] == pytest.approx(flow["clamp_t"])
    m = b["machine"]
    assert m["tonnage_t"] >= flow["clamp_t"] and m["machine_id"].startswith("IMM") and "next machine above" in m["why"]
    pp = client.get(f"/api/parts/{pid}/process-parameters").json()
    assert pp["basis"]["source"] == "sim2" and pp["basis"]["machine"]["machine_id"] == m["machine_id"]
    assert "Simulation 2" in pp["source"]
    # the stored part cost is out of date; the next one is a new version saying why
    r = client.post(f"/api/parts/{pid}/piece-cost", json={}).json()
    assert r["stored"] and r["version"] == 2
    v = client.get(f"/api/parts/{pid}/piece-cost").json()["versions"][0]
    assert f"Simulation 2 run #{run}" in v["reason"] and "was" in v["reason"]
    tr = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    assert tr["machine"] == m["machine_id"] and tr["process_basis"]["source"] == "sim2"
    # FEA: the full force of that machine ÷ cavities
    t = register.tool_trace(pid)
    force, src = fea._force_n(t, {"key": "mould", "name": "Mould"}, fea._basis(pid, t, register.tool_designs(pid)[1]))
    assert force == pytest.approx(m["tonnage_t"] * 9806.65 / 2) and "full force of the machine" in src


def test_chosen_400t_machine_wins_for_fea_and_price():
    """Owner: 'Sim 2 says 290 t; I have a 400 t machine, I select it, and the FEA runs on 400 t.'"""
    pid = _cover("PB3", "Aluminium ADC12 / A383", "die_casting")
    _sim2(pid)
    assert client.put(f"/api/parts/{pid}/machine", json={"spec": {"machine_id": "HPDC-400"}}).status_code == 200
    rev = register.part_detail(pid, with_rm=False)["rev"]
    b = process_basis.basis(pid, "die_casting", rev)
    assert b["machine_chosen"] and b["machine"]["tonnage_t"] == 400 and b["machine"]["machine_id"] == "HPDC-400"
    t = register.tool_trace(pid)
    force, src = fea._force_n(t, {"key": "mould", "name": "Mould"}, fea._basis(pid, t, register.tool_designs(pid)[1]))
    assert force == pytest.approx(400 * 9806.65) and "400 t" in src and "you chose" in src
    assert client.get(f"/api/parts/{pid}/piece-cost/trace").json()["machine"] == "HPDC-400"
    # a typed tonnage without a list machine: the hour rate of the next list machine at or above it
    client.put(f"/api/parts/{pid}/machine", json={"spec": {"tonnage_t": 300}})
    b = process_basis.basis(pid, "die_casting", rev)
    assert b["machine"]["tonnage_t"] == 300 and b["machine"]["machine_id"] == "HPDC-400" and "hour rate of HPDC-400" in b["machine"]["why"]


def test_simulation_2_of_an_older_tool_design_does_not_count():
    pid = _cover("PB4")
    _sim2(pid)
    rev = register.part_detail(pid, with_rm=False)["rev"]
    assert process_basis.basis(pid, "plastic", rev)["source"] == "sim2"
    client.put(f"/api/parts/{pid}/mould-systems", json={"values": {"gates": 2}})        # the gates of the design change
    b = process_basis.basis(pid, "plastic", rev)
    assert b["source"] == "sim1" and b["provisional"]


def test_shot_3d_gross_weight_viewer_and_output_pack():
    pid = _cover("PB5")
    d, rev, designs = register.tool_designs(pid)
    row = shot.latest(pid, rev["id"])
    assert row and row["cavities"] == 2 and row["tool_key"] == "mould" and "joined" in row["method"]
    names = {i["name"].split(" ")[0] for i in row["items"]}
    assert {"Runner", "Edge", "Sprue"} <= names
    assert row["shot_cm3"] == pytest.approx(2 * row["part_cm3"] + row["feed_cm3"])
    assert 0 < row["feed_cm3"] < sum(i["cm3"] for i in row["items"])           # overlaps with the parts taken out
    # the gross weight uses the shot; the RM cost version says why
    r = client.post(f"/api/parts/{pid}/rm-cost", json={}).json()
    assert r.get("stored") is not False
    tr = register._rm_compute(pid)
    assert tr["feed"]["shot"]["id"] == row["id"]
    dens = tr["nodes"]["density"]["value"]
    assert tr["nodes"]["feed:shot_feed_g"]["value"] == pytest.approx(row["feed_cm3"] / 2 * dens)
    v = client.get(f"/api/parts/{pid}/rm-cost").json()
    reasons = " ".join(x.get("reason") or "" for x in (v if isinstance(v, list) else v.get("versions") or []))
    assert "shot 3D" in reasons
    # view / download, and in the output pack
    s = client.get(f"/api/parts/{pid}/shot").json()["shot"]
    assert s["id"] == row["id"]
    f = client.get(f"/api/parts/{pid}/shot.step")
    assert f.status_code == 200 and f.content[:20].startswith(b"ISO-10303-21") and "shot.step" in f.headers["content-disposition"]
    assert any(x.get("path") == "shot.step" for x in output_pack.CATALOGUE["mould"])


def test_die_casting_shot_sleeve_is_sized_by_the_shot():
    pid = _cover("PB6", "Aluminium ADC12 / A383", "die_casting")
    d, rev, designs = register.tool_designs(pid)
    des = designs[0][1]
    assert any("Shot sleeve Ø40" in n for n in des["notes"])                     # sleeve_d_min 40 (before: always Ø80)
    biscuit = next(s for n, s in des["feed"] if n == "Biscuit")
    tr = register._rm_compute(pid)
    formula_biscuit = next(v["value"] for k, v in tr["nodes"].items() if k == "feed:feed_biscuit_cm3")
    assert biscuit.Volume() / 1000 == pytest.approx(formula_biscuit, rel=0.01)


def test_foundry_and_sheet_metal_keep_their_own_basis():
    pid = _cover("PB7", "Grey cast iron FG260", "foundry")
    rev = register.part_detail(pid, with_rm=False)["rev"]
    b = process_basis.basis(pid, "foundry", rev)
    assert b["source"] == "sim1" and not b["provisional"]                      # no Simulation 2 cycle / clamp for foundry
    d, r, designs = register.tool_designs(pid)
    row = shot.latest(pid, r["id"])
    assert row and row["tool_key"] == "pattern" and row["feed_cm3"] > 0         # sprue + runner + ingate + riser


def test_plastic_runner_formula_matches_the_3d_shot():
    """Owner (16 Dec 2026): the gross weight is the output of the 3D; its inputs are master data, corrected where needed.
    Root cause: the runner formula ran to the middle of the far cavity (6.0 g feed per part on the 2-cavity cover) while the
    mould design ends the runner at the gate on the near edge (2.1 g in the 3D shot)."""
    pid = _cover("PB8")
    tr = register._rm_compute(pid)                                   # before the tool design: the formulas
    formula_cm3 = tr["nodes"]["feed:feed_cm3"]["value"]
    d, rev, designs = register.tool_designs(pid)
    row = shot.latest(pid, rev["id"])
    assert formula_cm3 == pytest.approx(row["feed_cm3"], rel=0.15)   # was 11.5 vs 4.1 cm³ per shot
    for gates in (2, 3):                                             # one runner branch per gate, as the design draws them
        client.put(f"/api/parts/{pid}/mould-systems", json={"values": {"gates": gates}})
        tr = register._rm_compute(pid)
        runs = tr["nodes"]["feed:feed_runner_len"]["value"]
        assert runs == pytest.approx(2 * gates * max(tr["nodes"]["feed:runner_len_mm"]["value"],
                                                     tr["nodes"]["feed:runner_min_len_mm"]["value"]))


def test_direct_sprue_shot_reaches_the_nozzle():
    """One cavity gated on its top: the shot has the direct sprue gate and the sprue on through the top clamp plate."""
    pid = add_part(project("PB9"), "plastic_cover.step", "ABS", "injection_moulding", "PB9-1")
    client.put(f"/api/parts/{pid}/cavities", json={"cavities": 1})
    d, rev, designs = register.tool_designs(pid)
    feed = designs[0][1]["feed"]
    assert feed[0][0] == "Direct sprue gate" and feed[1][0].startswith("Sprue Ø")
    gate, sprue = (s.Volume() / 1000 for _, s in feed)
    assert shot.latest(pid, rev["id"])["feed_cm3"] == pytest.approx(gate + sprue, rel=0.05)   # before: the gate bar only


def test_eps_simulation_2_from_the_fill_guns():
    pid = add_part(project("PB10"), "plastic_cover.step", "EPS bead grade S (20 kg/m3)", "eps_moulding", "PB10-1")
    assert client.post(f"/api/parts/{pid}/tool-cost", json={}).status_code == 200
    rev = register.part_detail(pid, with_rm=False)["rev"]
    assert process_basis.basis(pid, "eps", rev)["provisional"]
    _sim2(pid)
    b = process_basis.basis(pid, "eps", rev)
    assert b["source"] == "sim2" and b["machine"]["machine_id"] and "steam_s" in b["cycle_note"]


def test_an_fea_correction_keeps_simulation_2_and_the_machine_force():
    """Stage 78c R3 root cause (flow check, sample plastic_large): every FEA correction (support pillars, a thicker B plate, a
    bigger mould base) is a new tool design revision, and the revision number was part of Simulation 2's design fingerprint.
    So after the first correction Simulation 2 was 'out of date', the basis fell back to Simulation 1 and the FEA load jumped
    from the machine's 1300 t to the 3513 t of the clamp formula. Now only a change of the gates makes it out of date."""
    from backend.app import mould_support
    pid = _cover("PB9")
    _sim2(pid)
    rev = register.part_detail(pid, with_rm=False)["rev"]
    t = register.tool_trace(pid)
    f0, s0 = fea._force_n(t, {"key": "mould", "name": "Mould"}, fea._basis(pid, t, register.tool_designs(pid)[1]))
    assert process_basis.basis(pid, "plastic", rev)["source"] == "sim2" and "full force of the machine" in s0
    _, _, designs = register.tool_designs(pid)
    box = designs[0][1]["ejector_box"]
    pts, span = mould_support.place(box, 1, mould_support.rules("plastic"), 20.0)
    ti = dict(register.part_detail(pid, with_rm=False).get("tool_inputs") or {})
    own = float(t["base"]["b_plate_mm"])
    ti["mould_support"] = {"pillars": [list(p) for p in pts], "d_mm": 20.0, "h_mm": box["h"], "span_mm": span, "rows": 1, "rev": 2,
                           "b_plate_mm": own + 10}
    register.update_part(pid, {"tool_inputs": ti}, refresh=False)
    register.compute_tool(pid, "test: FEA correction")
    _, _, designs = register.tool_designs(pid)
    assert designs[0][1]["design_rev"] == 2                                   # a new tool design revision ...
    b = process_basis.basis(pid, "plastic", rev)
    assert b["source"] == "sim2" and not b["provisional"]                    # ... and Simulation 2 still counts
    t = register.tool_trace(pid)
    f1, s1 = fea._force_n(t, {"key": "mould", "name": "Mould"}, fea._basis(pid, t, register.tool_designs(pid)[1]))
    assert f1 == pytest.approx(f0) and s1 == s0                               # the same machine force on the corrected design
    steps = {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert steps["sim2"]["state"] != "Out of date"
