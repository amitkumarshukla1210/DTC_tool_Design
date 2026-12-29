"""Mould cooling of an injection mould (owner's prompt, 28 Dec 2026). Every test starts with clean data and does what a user
does: register the part, let the design run in the background, read it, press the buttons. Made-up parts only."""
import io
import math
import time

import pytest

from backend.app import cooling_design as cd
from backend.app import mould_db, register
from tests.test_rm_cost import add_part, client, detail, project
from tests.xl import load_workbook

POSTS = ((-250, 20), (159, -160), (157, 58), (157, -58))


def panel(tmp_path, project_id=None):
    """A made-up panel of the size of the owner's part (523 x 353 x 47 mm, wall 2.5 mm) with four thick posts."""
    import cadquery as cq
    w = cq.Workplane("XY").box(523, 353, 47, centered=(True, True, False)).faces("<Z").shell(-2.5)
    for x, y in POSTS:
        w = w.union(cq.Workplane("XY").center(x, y).circle(9).extrude(46))
    f = tmp_path / "panel.step"
    cq.exporters.export(w, str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("panel.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project_id or project()["id"], "items": {m["root"]: {
        "material": "PP CaCO3 30 % (mineral filled)", "process": "injection_moulding", "part_code": "PANEL"}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 300000})
    r = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 1, "hot_runner": True}})
    assert r.status_code == 200, r.text
    return pid


def cover(**kw):
    pid = add_part(project(), **({"material": "PP CaCO3 30 % (mineral filled)"} | kw))
    costs(pid)
    # the tool design first: with it the RM cost takes the runner measured in 3D (stage 78b), with or without mould cooling
    assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200
    costs(pid)
    return pid


def costs(pid):
    for step in ("rm-cost", "tool-cost", "piece-cost"):
        r = client.post(f"/api/parts/{pid}/{step}", json={})
        assert r.status_code == 200, r.text
    return money(pid)


def money(pid):
    d = detail(pid)
    return d["rm"]["latest"]["net_rm_cost_inr"], d["tool_cost_inr"], d["piece_cost_inr"]


def design(pid, **inputs):
    r = client.post(f"/api/parts/{pid}/cooling", json={"inputs": inputs})
    assert r.status_code == 200, r.text
    j = r.json()
    end = time.time() + 240
    while j["status"] in ("queued", "running") and time.time() < end:
        time.sleep(0.3)
        j = client.get(f"/api/parts/{pid}/sim-jobs/{j['id']}").json()
    assert j["status"] == "done", j
    s = client.get(f"/api/parts/{pid}/cooling").json()
    assert s["current"] and s["result"]
    return s


def test_rules_are_example_rows_and_seed_adds_nothing_twice():
    rows = mould_db.design_rules("plastic")
    assert all(rows[k]["is_example"] for k, *_ in cd.RULES)
    assert 10 <= rows["cl_line_d_mm"]["value"] <= 12 and 20 <= rows["cl_depth_mm"]["value"] <= 25 and rows["cl_gap_mm"]["value"] == 40
    assert rows["cl_steel_min_mm"]["value"] == 5 and rows["cl_dt_ok_c"]["value"] == 3
    assert cd.seed() == {"added": 0}


def test_1_off_or_only_shown_every_cost_is_the_same():
    """Worked out, looked at, downloaded, switched off and on: RM, mould and part cost do not move by a paisa."""
    pid = cover()
    was = costs(pid)
    assert client.get(f"/api/parts/{pid}/cooling").json()["shown"]                           # on by default (owner, 29 Dec 2026)
    s = design(pid)
    assert money(pid) == was and costs(pid) == was and not s["used"]
    assert s["result"]["money"]["part_now_inr"] == pytest.approx(was[2], rel=1e-9)           # its "now" is the cost of the part page
    assert s["result"]["money"]["tool_now_inr"] == pytest.approx(was[1], rel=1e-9)
    assert not client.post(f"/api/parts/{pid}/cooling/off").json()["shown"]
    assert costs(pid) == was
    assert client.post(f"/api/parts/{pid}/cooling/on").json()["shown"]
    assert costs(pid) == was
    lines = client.get(f"/api/parts/{pid}/tool-cost/trace").json()["lines"]
    assert not any("cooling design" in x["element"] for x in lines)


def test_2_panel_suggests_local_cooling_at_the_thick_places_and_never_a_false_pass(tmp_path):
    import cadquery as cq
    pid = panel(tmp_path)
    r = design(pid)["result"]
    for x, y in POSTS:
        near = [s for s in r["local"] if math.dist(s["at"][:2], (x, y)) < 12]
        assert near and near[0]["kind"] in ("baffle", "insert") and "thick" in near[0]["why"], (x, y, r["local"])
        assert near[0]["after"]["cycle_s"] < near[0]["before"]["cycle_s"]
        # a round post by hand with the mould steel at the temperature found: d² / (23.13 a) x ln(1.602 (Tm - Tw) / (Te - Tw))
        s, b = near[0], r["base"]
        a = b["diffusivity_mm2_s"]
        tw = (s["after"]["steel_c"] + s["after"]["other_c"]) / 2
        hand = s["thk_mm"] ** 2 / (23.13 * a) * math.log(1.602 * (b["melt_c"] - tw) / (b["eject_c"] - tw)) + b["other_s"]
        assert s["shape"]["round"] and "round post" in s["why"] and s["after"]["cycle_s"] == pytest.approx(hand, rel=1e-3)
    gate = [c for c in r["circuits"] if "gate" in c["role"]]
    assert len(gate) == 1 and gate[0]["side"] == "cavity" and gate[0]["in"] != gate[0]["out"]          # the hot runner gate has its own circuit
    checks = {c["group"]: c["state"] for c in r["checks"]}
    assert checks["Ejector pins"] == "clear" and checks["Hot runner / sprue"] == "clear" and checks["Screws"] == "clear"
    assert checks["Slides"] == checks["Lifters"] == checks["Ejector pins in the fixed half"] == "not checked"
    # no line or baffle touches the part, by the exact 3D shapes
    des = register.tool_designs(pid)[2][0][1]
    ref = next(c for c in des["components"] if c.kind == "ref")
    part = ref.shape.translate(cq.Vector(*ref.locs[0][:3]))
    for c in cd.comps(pid, r, mould=False):
        if c.color in ("cavity", "core", "baffle"):
            assert c.shape.distance(part) >= 5 - 0.2, c.name
    assert r["today"]["cycle_s"] > r["new"]["cycle_s"] and r["today"]["mould_c"] > r["new"]["mould_c"]
    assert r["halves_risk"]["level"] == "low"


def test_3_an_ejector_pin_on_a_line_is_a_clash_and_cannot_be_used():
    pid = cover()
    s = design(pid)
    pin = next(c for c in register.tool_designs(pid)[2][0][1]["components"] if c.name.startswith("Ejector pin"))
    ln = s["result"]["circuits"][-1]["lines"][0]
    axis = 1 if s["result"]["circuits"][-1]["across"] == "y" else 0
    # the user types a line exactly on the row of pins (part coordinates: the part of this sample is not moved sideways in x / y)
    shift = ln["part_at"][axis] - ln["v"]
    r = design(pid, core={"lines_at": [pin.locs[0][axis] + shift]})["result"]
    row = next(c for c in r["checks"] if c["group"] == "Ejector pins")
    assert row["state"] == "clash" and "Ejector pin" in row["text"] and any("Clash with ejector pins" in w for w in r["warnings"])
    x = client.post(f"/api/parts/{pid}/cooling/use")
    assert x.status_code == 400 and "Clash" in x.json()["detail"]
    # reverse ejection: a pin typed in the fixed half, on a typed cavity line
    c0 = next(c for c in s["result"]["circuits"] if c["side"] == "cavity")["lines"][0]
    at = c0["part_at"][:]
    at[1 - axis] = 0
    r = design(pid, cavity={"lines_at": [c0["part_at"][axis]]}, fixed_pins=[[at[0], at[1], 8]])["result"]
    assert next(c for c in r["checks"] if "fixed half" in c["group"])["state"] == "clash"
    r = design(pid, fixed_pins=[[at[0], at[1], 8]])["result"]                             # left to the software, the line moves away
    assert next(c for c in r["checks"] if "fixed half" in c["group"])["state"] == "clear"


def test_4_very_low_water_flow_fails_with_the_reason():
    pid = cover()
    r = design(pid, core={"flow_l_min": 0.3})["result"]
    bad = [c for c in r["circuits"] if c["side"] == "core"]
    assert bad and all(c["status"] == "fail" and "not turbulent" in " ".join(c["why"]) for c in bad)
    assert all(c["status"] == "pass" for c in r["circuits"] if c["side"] == "cavity")
    assert client.post(f"/api/parts/{pid}/cooling/use").status_code == 400


def test_5_one_circuit_by_hand():
    """8 L/min in Ø10 mm, 4,000 mm long, 1.2 kW, water 0.7 mm²/s, cp 4.186, fittings + 50 %."""
    c = cd.circuit(8.0, 4000.0, 10.0, 1.2, cd.rules())
    # v = 8/60000 / (3.14159 x 0.01² / 4) = 1.33333e-4 / 7.85398e-5
    assert c["velocity_m_s"] == pytest.approx(1.69765, abs=1e-4)
    assert c["reynolds"] == pytest.approx(24252, abs=2)                       # 1.69765 x 0.01 / 0.7e-6
    assert c["friction"] == pytest.approx(0.025322, abs=2e-5)                 # 0.316 / 24252^0.25 (= 12.479)
    assert c["pressure_bar"] == pytest.approx(0.21894, abs=2e-4)              # 0.025322 x 400 x 1000 x 1.69765²/2 = 14596 Pa, x 1.5
    assert c["dt_c"] == pytest.approx(2.15002, abs=1e-4)                      # 1.2 / (4.186 x 8/60)
    assert c["status"] == "pass"


def test_6_cost_changes_only_after_use_and_undo_gives_the_old_cost_back(tmp_path):
    pid = cover()
    was = costs(pid)
    s = design(pid)
    assert money(pid) == was
    m = s["result"]["money"]
    s = client.post(f"/api/parts/{pid}/cooling/use").json()
    assert s["used"] and s["same_as_used"]
    now = costs(pid)
    assert now[0] == was[0]
    assert now[1] == pytest.approx(m["tool_new_inr"], rel=1e-9) and now[1] > was[1]
    assert now[2] == pytest.approx(m["part_new_inr"], rel=1e-9)
    tr = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    assert tr["nodes"]["in:cycle_s"]["value"] == pytest.approx(s["result"]["new"]["cycle_s"], abs=1e-3)
    assert "Cooling design in use" in str(tr["nodes"]["in:cycle_s"]["source"])
    lines = [x["element"] for x in client.get(f"/api/parts/{pid}/tool-cost/trace").json()["lines"]]
    assert not any("hose" in x.lower() for x in lines)                                     # no price in master data: blank, and said so
    assert any("hoses" in w and "NOT in the mould cost" in w for w in s["result"]["warnings"])
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 1}})      # the Tool features form does not carry it: kept
    assert client.get(f"/api/parts/{pid}/cooling").json()["used"] or detail(pid)["tool_inputs"].get("cooling")
    assert not client.post(f"/api/parts/{pid}/cooling/undo").json()["used"]
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {}})
    assert costs(pid) == was


def test_a_typed_price_goes_into_the_cost_and_wrong_input_is_refused():
    pid = cover()
    a = design(pid)["result"]
    b = design(pid, hose_inr=300)["result"]
    n = a["counts"]["vars"]["cl_hoses"]
    assert b["money"]["direct_inr"] - a["money"]["direct_inr"] == pytest.approx(300 * n)
    assert not any("hoses" in w for w in b["warnings"])
    for bad in ({"core": {"d_mm": -4}}, {"core": {"gap_mm": "abc"}}, {"cavity": {"direction": "up"}}, {"fixed_pins": "1"}, {"local": {"x": "ice"}}):
        assert client.post(f"/api/parts/{pid}/cooling", json={"inputs": bad}).status_code == 400, bad


def test_cycle_message_above_ten_percent_and_the_cost_is_left_alone():
    pid = cover()
    was = costs(pid)
    assert client.get(f"/api/parts/{pid}/cooling").json()["message"] is None                # no Simulation 2 yet
    j = client.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "auto", "video": False}).json()
    end = time.time() + 240
    while client.get(f"/api/parts/{pid}/sim-jobs/{j['id']}").json()["status"] in ("queued", "running") and time.time() < end:
        time.sleep(0.5)
    from sqlalchemy import select

    from backend.app import projects_db as db
    with db.engine().begin() as c:                                                        # its cycle set 40 % above and then 5 % above the costing
        row = c.execute(select(db.sim_runs)).mappings().first()
    cost = client.get(f"/api/parts/{pid}/piece-cost/trace").json()["nodes"]["in:cycle_s"]["value"]
    for factor, told in ((1.4, True), (1.05, False)):
        s = dict(row["summary"]) | {"results": dict(row["summary"]["results"]) | {"cycle_s": cost * factor}}
        with db.engine().begin() as c:
            c.execute(db.sim_runs.update().where(db.sim_runs.c.id == row["id"]).values(summary=s))
        m = client.get(f"/api/parts/{pid}/cooling").json()["message"]
        assert bool(m) == told
        if told:
            assert "gates found by the solver" in m["text"] and "not changed" in m["text"]
    assert costs(pid) == was


def test_step_pdf_excel_and_3d_view():
    pid = cover()
    r = design(pid)["result"]
    n = sum(len(c["lines"]) for c in r["circuits"])
    x = client.get(f"/api/parts/{pid}/cooling/lines.xlsx")
    ws = load_workbook(io.BytesIO(x.content))["Lines"]
    assert ws.max_row >= n + 1 and ws["A1"].value == "Circuit"
    s = client.get(f"/api/parts/{pid}/cooling/lines.step").content
    assert s.startswith(b"ISO-10303-21") and s.count(b"MANIFOLD_SOLID_BREP") > n
    from pypdf import PdfReader
    text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(client.get(f"/api/parts/{pid}/cooling/lines.pdf").content)).pages)
    assert "Cavity side" in text and "Core side" in text and "Blasius" in text and "Moldflow" in text and "IN 1" in text
    h = client.get(f"/api/parts/{pid}/cooling/view.html").text
    assert 'data-g="Cavity side"' in h and "Core side" in h and "IN of circuit" in h
    assert not [c for c in cd.COLOURS.values() if c[0] > 0.6 and c[1] < 0.4]                # no red


def test_other_tools_have_no_mould_cooling():
    pid = add_part(project(), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", "SB")
    assert client.get(f"/api/parts/{pid}/cooling").json() == {"applies": False}
    assert client.post(f"/api/parts/{pid}/cooling", json={}).status_code == 400


def test_page_in_a_browser():
    """On by default with progress, no red, nothing in the cost before the button, use, take out, 3D show / hide."""
    from tests.test_part_page_flow import _browser
    pid = cover()
    _browser("cooling_check.js", pid)


def test_joined_lines_have_one_height_room_for_fittings_and_checked_cross_channels(tmp_path):
    """Found on the first drawing: joined lines 10 mm apart in height (no straight drill meets both), lines with no room for two
    nipples, and cross channels that nobody checked against the mould parts."""
    first = cover()
    for pid in (first, panel(tmp_path, project("COOL2")["id"])):
        r = design(pid)["result"]
        gap = r["rules"]["cl_fitting_gap_mm"]
        for side in cd.SIDES:
            rows = [ln for c in r["circuits"] if c["side"] == side for ln in c["lines"]]
            for i, a in enumerate(rows):
                assert all(math.hypot(a["v"] - b["v"], a["z"] - b["z"]) >= gap - 0.01 for b in rows[:i]), (side, a["no"])
        for c in r["circuits"]:
            u = 1 if c["across"] == "x" else 0
            for a, b in zip(c["lines"][::2], c["lines"][1::2]):
                assert a["z"] == pytest.approx(b["z"]) and a["b"][u] == pytest.approx(b["b"][u])
        assert next(x for x in r["checks"] if x["group"] == "Other cooling lines")["state"] == "clear"
        # the solids of the 3D file, cross channels included, against pins, pillars and hot runner: 5 mm steel everywhere
        lines, others = [], []
        for c in cd.comps(pid, r):
            (lines if c.color in ("cavity", "core", "baffle") and "insert" not in c.name else others if not c.name.startswith(("Cavity", "Core", "Hot spot")) else []).append(c)
        import cadquery as cq
        for o in others:
            for loc in o.locs:
                s = o.shape.translate(cq.Vector(*loc[:3]))
                for c in lines:
                    assert c.shape.distance(s) >= 5 - 0.2, (c.name, o.name, loc)
    # typed too close together: said, never a pass
    pid = first
    r = design(pid, cavity={"lines_at": [10, 22]})["result"]
    assert next(x for x in r["checks"] if x["group"] == "Other cooling lines")["state"] == "clash"


def test_hot_spots_of_a_real_simulation_2_get_local_cooling(tmp_path):
    pid = panel(tmp_path)
    j = client.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "auto", "video": False}).json()
    end = time.time() + 300
    while (s := client.get(f"/api/parts/{pid}/sim-jobs/{j['id']}").json())["status"] in ("queued", "running") and time.time() < end:
        time.sleep(0.5)
    assert s["status"] == "done", s
    r = design(pid)["result"]
    assert "Simulation 2" in r["spot_source"]
    assert any("Simulation 2" in x["why"] for x in r["local"]), r["local"]
    for x, y in POSTS:
        near = [s for s in r["local"] if math.dist(s["at"][:2], (x, y)) < 15]
        assert near and near[0]["kind"] in ("baffle", "insert"), (x, y, r["local"])


def test_two_cavities_are_both_cooled_and_their_cost_is_right():
    pid = cover()
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 2}})
    assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200
    was = costs(pid)
    r = design(pid)["result"]
    assert len(r["cells"]) == 2
    for side in cd.SIDES:                                                          # a line passes under / over each cavity
        rows = [(ln, c["across"]) for c in r["circuits"] if c["side"] == side for ln in c["lines"]]
        for cell in r["cells"]:
            assert any(abs(ln["v"] - cell["xy".index(w)]) <= 60 for ln, w in rows), (side, cell)
    assert not any(c["state"] == "clash" for c in r["checks"]), r["checks"]
    assert money(pid) == was
    assert client.post(f"/api/parts/{pid}/cooling/use").status_code == 200
    now = costs(pid)
    assert now[1] == pytest.approx(r["money"]["tool_new_inr"], rel=1e-9) and now[2] == pytest.approx(r["money"]["part_new_inr"], rel=1e-9)


def test_a_tall_or_short_post_is_round_and_a_thick_wall_or_rib_is_flat():
    import cadquery as cq
    import numpy as np
    for solid, thk, is_round in ((cq.Workplane("XY").circle(9).extrude(46), 18, True), (cq.Workplane("XY").circle(9).extrude(18), 18, True),
                                 (cq.Workplane("XY").box(100, 80, 12), 12, False), (cq.Workplane("XY").box(200, 6, 40), 6, False)):
        v, t = solid.val().tessellate(0.1, 0.1)
        tri = np.array([[v[i].toTuple() for i in x] for x in t])
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]) / (2 * area)[:, None]
        big = np.argmax(np.abs(n[:, :2]).sum(1)) if is_round else np.argmax(area)
        side = np.nonzero(np.abs(n @ n[big]) > 0.99)[0] if not is_round else np.nonzero(np.abs(n[:, 2]) < 0.1)[0]
        th = np.where(np.isin(np.arange(len(tri)), side), float(thk), np.nan)
        s = cd._shape(tri, area, th, side, float(thk))
        assert s["round"] is is_round and s["factor"] == pytest.approx(23.13 if is_round else math.pi ** 2, abs=0.01), (thk, s)
