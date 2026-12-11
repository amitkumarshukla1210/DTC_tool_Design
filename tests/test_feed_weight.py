"""Stage 69: gross weight from the actual tool design - feed system of the mould, strip of the die; no runner % or yield %."""
import pytest
from fastapi.testclient import TestClient

from backend.app import costing_setup, feed_weight, master_data, mould_db
from backend.app.gross_weight import GrossWeightInput, calculate
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def trace(pid):
    return client.get(f"/api/parts/{pid}/rm-cost/trace").json()


def closed(tr):
    return all(i["node"] in tr["nodes"] for x in tr["nodes"].values() for i in x.get("inputs", []))


def test_seed_is_shipped_and_the_gross_formulas_are_design_based():
    assert not any(feed_weight.seed().values())
    s = costing_setup.tables()
    gross = {r["scope"]: r["formula"] for r in s["cost_formulas"] if r["name"] == "gross_g"}
    assert gross == {k: feed_weight.NEW_GROSS[k] for k in feed_weight.OLD_GROSS} | {k: gross[k] for k in ("rm_machined", "rm_forging")}
    variables = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    assert ("rm_plastic", "runner_pct") not in variables and ("rm_die_casting", "yield_pct") not in variables
    assert ("rm_plastic", "process_loss_pct") in variables            # the loss stays a separate line
    rows = {(r["part_type"], r["name"]) for r in mould_db.tables()["mould_systems"] if r["system"] == "feed"}
    assert {(pt, "feed_g") for pt in feed_weight.MOULD_TYPES} <= rows


def test_plastic_gross_is_net_plus_sprue_runner_and_gates():
    p = project("GA")
    pid = add_part(p, code="GA-1")
    tr = trace(pid)
    n = tr["nodes"]
    assert closed(tr)
    net, feed = n["weight"]["value"], n["feed:feed_g"]["value"]
    assert feed > 0 and n["calc:gross_g"]["value"] == pytest.approx(net + feed)
    cm3 = n["feed:feed_sprue_cm3"]["value"] + n["feed:feed_runner_cm3"]["value"] + n["feed:feed_gate_cm3"]["value"]
    assert n["feed:feed_cm3"]["value"] == pytest.approx(cm3)
    assert feed == pytest.approx(cm3 * n["density"]["value"] / n["feed:cavities"]["value"])
    # the loss % is on top of the gross weight, as before
    assert n["calc:input_g"]["value"] == pytest.approx(n["calc:gross_g"]["value"] * (1 + n["in:process_loss_pct"]["value"] / 100))
    # sprue length = A plate + half the clamp plates of the mould base the tool cost chose
    assert n["feed:feed_sprue_len"]["value"] == pytest.approx(n["feed:a_plate_mm"]["value"] + n["feed:clamp_plates_mm"]["value"] / 2)
    assert "runner_pct" not in {i["variable"] for i in tr["inputs"]}


def test_hot_runner_and_cavities_change_the_feed_system():
    p = project("GB")
    pid = add_part(p, code="GB-1")
    client.put(f"/api/parts/{pid}", json={"tool_inputs": {"cavities": 4}})
    cold = trace(pid)["nodes"]
    assert cold["feed:cavities"]["value"] == 4 and cold["feed:runner_len_mm"]["value"] > 0
    client.put(f"/api/parts/{pid}", json={"tool_inputs": {"cavities": 4, "hot_runner": True}})
    hot = trace(pid)["nodes"]
    assert hot["feed:feed_g"]["value"] == 0 and hot["calc:gross_g"]["value"] == pytest.approx(hot["weight"]["value"])


def test_a_new_tool_design_makes_a_new_rm_version():
    p = project("GC")
    pid = add_part(p, code="GC-1")
    assert client.post(f"/api/parts/{pid}/rm-cost", json={}).status_code == 200
    one = client.get(f"/api/parts/{pid}").json()["rm"]
    assert not one["outdated"] and one["latest"]["key"]["feed"]["feed_g"] > 0
    client.put(f"/api/parts/{pid}", json={"tool_inputs": {"cavities": 4}})          # the register recalculates the costs
    four = client.get(f"/api/parts/{pid}").json()["rm"]
    assert four["latest"]["version"] == one["latest"]["version"] + 1
    assert four["latest"]["key"]["feed"]["feed_g"] != one["latest"]["key"]["feed"]["feed_g"]


def test_typed_feed_weight_wins():
    p = project("GD")
    pid = add_part(p, code="GD-1")
    r = client.post(f"/api/parts/{pid}/rm-cost", json={"rm_inputs": {"feed_g": 12.5}, "reason": "from the toolmaker"})
    assert r.status_code == 200, r.text
    n = trace(pid)["nodes"]
    assert n["in:feed_g"]["value"] == 12.5 and n["in:feed_g"]["source"]["type"] == "user"
    assert n["calc:gross_g"]["value"] == pytest.approx(n["weight"]["value"] + 12.5)


def test_die_casting_biscuit_from_the_shot_sleeve_and_foundry_risers():
    p = project("GE")
    dc = add_part(p, material="Aluminium ADC12 / A383", process="die_casting", code="GE-DC")
    tr = trace(dc)
    n = tr["nodes"]
    assert closed(tr)
    d = n["feed:feed_sleeve_d"]["value"]
    assert n["feed:feed_biscuit_cm3"]["value"] == pytest.approx(3.1416 / 4 * d ** 2 * n["feed:biscuit_mm"]["value"] / 1000)
    assert n["feed:feed_overflow_cm3"]["value"] > 0 and 30 < n["calc:material_yield_pct"]["value"] < 90
    fo = add_part(p, material="Grey cast iron FG260", process="foundry", code="GE-FO")
    n = trace(fo)["nodes"]
    assert n["feed:feed_riser_cm3"]["value"] > 0 and n["feed:feed_sprue_cm3"]["value"] > 0
    assert n["calc:gross_g"]["value"] == pytest.approx(n["weight"]["value"] + n["feed:feed_g"]["value"])


def test_eps_and_stretch_blow_have_no_feed_system():
    p = project("GF")
    for mat, proc in (("EPS bead grade S (20 kg/m3)", "eps_moulding"), ("PET bottle grade (IV 0.80)", "stretch_blow_moulding")):
        n = trace(add_part(p, material=mat, process=proc, code=f"GF-{proc[:3]}"))["nodes"]
        assert n["calc:gross_g"]["value"] == pytest.approx(n["weight"]["value"])
        assert n["calc:loss_g"]["value"] > 0                           # bead / trim loss stays


def test_sheet_metal_gross_is_one_pitch_of_the_strip():
    p = project("GG")
    stage = add_part(p, "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", "GG-S")
    tr = trace(stage)
    n = tr["nodes"]
    assert closed(tr) and n["strip:carrier_mm"]["value"] == 0
    pitch, width, t = n["strip:pitch_mm"]["value"], n["strip:strip_width_mm"]["value"], n["in:thickness_mm"]["value"]
    assert pitch == pytest.approx(n["strip:feed_len"]["value"] + n["strip:bridge_mm"]["value"])
    assert width == pytest.approx(n["strip:across_w"]["value"] + 2 * n["strip:edge_mm"]["value"])
    assert n["calc:gross_g"]["value"] == pytest.approx(pitch * width * t / 1000 * n["density"]["value"])
    # a progressive tool keeps its carrier (stage 74c: Strip rules → carrier_mm = max(carrier_min_mm, carrier_t_factor × t))
    md = master_data.tables()
    row = next(r for r in md["Parameters"] if r["part_type"] == "sheet_metal" and r["parameter"] == "carrier_min_mm")
    row["value"] = 8                                           # above carrier_t_factor × t = 3.5 × 2 = 7
    master_data.write(md)
    prog = add_part(p, "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_progressive", "GG-P")
    pn = trace(prog)["nodes"]
    assert pn["strip:strip_width_mm"]["value"] == pytest.approx(width + 8)
    assert trace(stage)["nodes"]["strip:strip_width_mm"]["value"] == pytest.approx(width)       # stage dies: no carrier
    # a typed blank size goes into the strip as well
    client.post(f"/api/parts/{stage}/rm-cost", json={"rm_inputs": {"blank_width_mm": 30}})
    assert trace(stage)["nodes"]["in:blank_width_mm"]["value"] == 30


def test_estimate_page_types_the_feed_system():
    base = {"part_type": "plastic", "net_weight_g": 100, "density_g_cm3": 1.05}
    r = calculate(GrossWeightInput(**base))
    assert r["gross_weight_g"] == pytest.approx(100) and r["notes"]
    r = calculate(GrossWeightInput(**base, feed_g=15))
    assert r["gross_weight_g"] == pytest.approx(115) and not r["notes"]
    sheet = {"part_type": "sheet_metal", "net_weight_g": 80, "density_g_cm3": 7.85, "thickness_mm": 2,
             "blank_length_mm": 118, "blank_width_mm": 50}
    r = calculate(GrossWeightInput(**sheet))
    n = r["nodes"]
    assert r["gross_weight_g"] == pytest.approx(n["strip:pitch_mm"]["value"] * n["strip:strip_width_mm"]["value"] * 2 / 1000 * 7.85)
    assert client.post("/api/gross-weight", json=sheet | {"die": "progressive"}).status_code == 200
