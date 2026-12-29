"""Shrinkage % per material (owner's request, 29 Dec 2026) and "Compare part and moulded part". Every test starts with clean data
and does what a user does. Made-up parts only."""
import math
import time

import cadquery as cq
import pytest

from backend.app import mould_compare as mc
from backend.app import mould_db, register, shrinkage
from tests.test_rm_cost import add_part, client, detail, project

PP30, NO_VALUE = "PP CaCO3 30 % (mineral filled)", "PP CaCO3 20 % (mineral / talc filled)"


def new_part(tmp_path, solid, material=PP30, process="injection_moulding", code="SH-1", **tool):
    f = tmp_path / "part.step"
    cq.exporters.export(solid, str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("part.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project(code)["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    r = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 1} | tool})
    assert r.status_code == 200, r.text
    return pid


def box(l=80, w=60, h=20, t=2):
    return cq.Workplane("XY").box(l, w, h, centered=(True, True, False)).faces("<Z").shell(-t)


def mould(pid):
    return register.tool_designs(pid)[2][0][1]


def reference(des):
    return next(c for c in des["components"] if c.kind == "ref").size


def put(pid, **data):
    return client.put(f"/api/parts/{pid}", json=data)


def rows_without_table():
    d = mould_db.tables()
    d["material_shrinkage"] = []
    mould_db.write(d)


def rule_code():
    from backend.app import item_codes
    d = mould_db.tables()["design_rules"]
    codes = item_codes.codes({"design_rules": d})["design_rules"]
    return next(c for c, r in zip(codes, d) if r["part_type"] == "plastic" and r["parameter"] == "shrinkage_pct")


def set_rule(value):
    d = mould_db.tables()
    next(r for r in d["design_rules"] if r["part_type"] == "plastic" and r["parameter"] == "shrinkage_pct")["value"] = value
    mould_db.write(d)


# ---------- the owner's four tests ----------

def test_1_a_part_of_that_size_at_one_percent_gives_the_expected_cavity(tmp_path):
    """The real part is not in the repository: a made-up panel of 523.5 x 353.5 x 47 mm. The cavity is measured in the steel."""
    pid = new_part(tmp_path, box(523.5, 353.5, 47, 2.5), hot_runner=True)
    des = mould(pid)
    assert des["shrinkage"]["pct"] == 1.0 and des["shrinkage"]["source"] == "material"
    cav = next(c for c in des["components"] if c.name == "Cavity insert").shape
    b = cav.BoundingBox()
    pocket = max(cq.Solid.makeBox(b.xlen, b.ylen, b.zlen, cq.Vector(b.xmin, b.ymin, b.zmin)).cut(cav).Solids(), key=lambda s: s.Volume()).BoundingBox()
    assert (pocket.xlen, pocket.ylen) == pytest.approx((528.7, 357.0), abs=0.06)
    # depth: steel just above 47.47 mm, none just below (away from the gate and the cooling lines)
    x, y = b.center.x + 150, b.center.y + 12
    assert not cav.isInside(cq.Vector(x, y, b.zmin + 47.47 - 0.05)) and cav.isInside(cq.Vector(x, y, b.zmin + 47.47 + 0.05))
    assert reference(des) == pytest.approx((528.735, 357.035, 47.47), abs=0.02)


def test_2_abs_uses_its_own_value_and_the_part_value_wins_over_both(tmp_path):
    pid = new_part(tmp_path, box(), material="ABS")
    set_rule(1.0)                                              # another rule, so the source is certain
    register.mark_fresh(pid)
    des = mould(pid)
    assert des["shrinkage"]["pct"] == 0.5 and des["shrinkage"]["source"] == "material" and reference(des)[0] == pytest.approx(80 * 1.005, abs=0.01)
    assert put(pid, shrinkage_pct=1.2).status_code == 200
    des = mould(pid)                                           # made again by itself: the typed value is part of the design
    assert des["shrinkage"]["pct"] == 1.2 and des["shrinkage"]["source"] == "part" and reference(des)[0] == pytest.approx(80 * 1.012, abs=0.01)
    assert put(pid, material=PP30).status_code == 200
    assert client.get(f"/api/parts/{pid}/shrinkage").json()["used"]["pct"] == 1.2
    # blank again: the value of the material
    assert put(pid, shrinkage_pct="").status_code == 200
    u = client.get(f"/api/parts/{pid}/shrinkage").json()["used"]
    assert (u["pct"], u["source"]) == (1.0, "material")
    for bad in (-1, 11, "x"):
        assert put(pid, shrinkage_pct=bad).status_code == 400


def test_3_a_material_without_a_value_uses_the_rule_and_says_so(tmp_path):
    import io
    import pypdf
    code = rule_code()
    assert code.startswith("DR-")
    set_rule(1.0)
    pid = new_part(tmp_path, box(), material=NO_VALUE)
    des = mould(pid)
    s = des["shrinkage"]
    assert (s["pct"], s["source"]) == (1.0, "rule") and reference(des)[0] == pytest.approx(80.8, abs=0.01)
    assert code in s["label"] and NO_VALUE in s["message"] and "has no shrinkage value" in s["message"] and code in s["message"]
    tool = client.get(f"/api/parts/{pid}/tool-design").json()["tools"][0]
    assert tool["shrinkage"]["message"] == s["message"] and s["message"] in tool["notes"]
    r = client.get(f"/api/parts/{pid}/tool-design.pdf")
    assert r.status_code == 200
    pages = [" ".join(p.extract_text().split()) for p in pypdf.PdfReader(io.BytesIO(r.content)).pages]
    assert "Shrinkage" in pages[0] and code in pages[0] and "has no shrinkage value" in pages[0]
    assert sum(f"(shrinkage 1 % (rule {code}" in p for p in pages) >= 2          # the cavity and the core drawing


def test_4_stored_costs_stay_the_same(tmp_path):
    """Costs calculated before the new table was there, then the table and a typed value: no stored cost and no version changes."""
    from backend.app import projects_db as db
    from sqlalchemy import select
    rows_without_table()
    pids = [add_part(project("A"), material=PP30, code="A-1"), add_part(project("B"), material="ABS", code="B-1")]
    for pid in pids:
        for step in ("rm-cost", "tool-cost", "piece-cost"):
            assert client.post(f"/api/parts/{pid}/{step}", json={}).status_code == 200

    def stored():
        with db.engine().connect() as c:
            return [[tuple(r) for r in c.execute(select(t.c.id, t.c.part_id, t.c.version))] for t in (db.rm_costs, db.tool_costs, db.piece_costs)] + \
                [[(d["rm_cost_inr"], d["tool_cost_inr"], d["tool_capex_inr"], d["piece_cost_inr"]) for d in map(detail, pids)]]
    was = stored()
    assert all(was) and None not in was[3][0]
    assert shrinkage.seed()["filled"] == 15
    assert put(pids[0], shrinkage_pct=1.4).status_code == 200
    assert client.get(f"/api/parts/{pids[0]}/shrinkage").json()["used"]["pct"] == 1.4
    assert stored() == was
    register.refresh_costs(pids, "test")                      # calculated again: the same tool cost, slides and lifters too
    assert stored() == was


# ---------- master data ----------

def test_seed_values_and_blank_rows_and_no_row_is_ever_changed():
    rows = {(r["part_type"], r["material"]): r for r in mould_db.tables()["material_shrinkage"]}
    given = {PP30: 1.0, "PP (polypropylene)": 1.6, "PP talc filled 20 %": 1.0, "ABS": 0.5, "PC (polycarbonate)": 0.6, "PC/ABS": 0.6,
             "HIPS (high impact polystyrene)": 0.5, "GPPS (general purpose polystyrene)": 0.5, "PMMA (acrylic)": 0.5, "POM (acetal)": 2.0,
             "PA6": 1.5, "PA66 (unfilled)": 1.5, "PA6 GF30": 0.5, "PA66 GF30": 0.5, "PBT (unfilled)": 1.8}
    filled = {k: r for k, r in rows.items() if r["shrinkage_pct"] is not None}
    assert {k[1]: r["shrinkage_pct"] for k, r in filled.items()} == given and all(k[0] == "plastic" and r["is_example"] for k, r in filled.items())
    assert {k[0] for k in rows} == {"plastic", "die_casting", "foundry", "eps", "blow", "forging"}
    assert sum(k[0] == "plastic" for k in rows) == 54
    d = mould_db.tables()
    r = next(x for x in d["material_shrinkage"] if x["material"] == "ABS")
    r["shrinkage_pct"], r["is_example"] = 0.55, False
    mould_db.write(d)
    assert shrinkage.seed() == {"filled": 0, "blank": 0}
    assert shrinkage.material_row("plastic", "ABS")["shrinkage_pct"] == 0.55


def test_a_blank_is_never_zero_and_wrong_values_are_refused():
    r = client.get("/api/mould-db")
    assert r.status_code == 200, r.text
    x = mould_db.to_excel()                                  # down and up again as Excel: blanks stay blank, a typed 0 stays 0
    d = mould_db.tables()
    next(r for r in d["material_shrinkage"] if r["material"] == "PA12")["shrinkage_pct"] = 0
    mould_db.write(d)
    assert shrinkage.used("plastic", {"material": "PA12"})["source"] == "material"
    mould_db.from_excel(x)
    assert shrinkage.material_row("plastic", "PA12")["shrinkage_pct"] is None and shrinkage.used("plastic", {"material": "PA12"})["source"] == "rule"
    for change in ({"shrinkage_pct": 40}, {"min_pct": 0.8, "max_pct": 0.4}, {"min_pct": 0.6}):
        d = mould_db.tables()
        next(r for r in d["material_shrinkage"] if r["material"] == "ABS").update(change)
        with pytest.raises(mould_db.MouldDbError):
            mould_db.write(d)


def test_range_and_two_directions_are_said():
    d = mould_db.tables()
    next(r for r in d["material_shrinkage"] if r["material"] == "PA6 GF30").update(min_pct=0.3, max_pct=0.9, flow_pct=0.3, cross_pct=0.8)
    mould_db.write(d)
    u = shrinkage.used("plastic", {"material": "PA6 GF30", "shrinkage_pct": 1.4})
    assert "outside the range" in u["message"] and "0.3 % along the flow and 0.8 % across" in u["message"] and u["pct"] == 1.4


def test_a_design_is_made_again_only_when_its_shrinkage_changes(tmp_path):
    rows_without_table()
    a, b = new_part(tmp_path, box(), material=NO_VALUE, code="N1"), new_part(tmp_path, box(), material=PP30, code="N2")
    was = [register.tool_design_state(p) for p in (a, b)]
    shrinkage.seed()                                          # what an update does: a blank material keeps its design
    now = [register.tool_design_state(p) for p in (a, b)]
    assert now[0] == was[0] and now[1] != was[1]


# ---------- the other processes ----------

@pytest.mark.parametrize("material, process, rule", [("Aluminium ADC12 / A383", "die_casting", 0.6), ("Grey cast iron FG260", "foundry", 1.0),
                                                     ("EPS bead grade S (20 kg/m3)", "eps_moulding", 0.3)])
def test_other_processes_use_their_rule_until_a_value_is_filled(tmp_path, material, process, rule):
    pid = new_part(tmp_path, box(120, 80, 30, 4), material=material, process=process)
    s = mould(pid)["shrinkage"]
    assert (s["pct"], s["source"]) == (rule, "rule") and material in s["message"]
    put(pid, shrinkage_pct=1.3)
    assert mould(pid)["shrinkage"]["pct"] == 1.3
    assert compared(pid)["same"]


def test_forging_impression_follows_the_same_order():
    from tests.test_forging_die import _forged
    pid = _forged("FS1")
    pid = pid if isinstance(pid, int) else pid[0]
    des = mould(pid)
    assert des["shrinkage"]["source"] == "rule" and des["shrinkage"]["pct"] == 1.2
    put(pid, shrinkage_pct=0.8)
    des = mould(pid)
    assert des["shrinkage"]["pct"] == 0.8 and any("× 1.008" in n for n in des["notes"])


def test_processes_without_shrinkage_show_nothing():
    assert shrinkage.used("sheet_metal", {"material": "CRCA"}) is None and shrinkage.used("machined", {}) is None


# ---------- compare part and moulded part ----------

def compared(pid):
    r = client.post(f"/api/parts/{pid}/mould-compare")
    assert r.status_code == 200, r.text
    j, end = r.json(), time.time() + 200
    while j["status"] in ("queued", "running") and time.time() < end:
        time.sleep(0.2)
        j = client.get(f"/api/parts/{pid}/sim-jobs/{j['id']}").json()
    assert j["status"] == "done", j
    s = client.get(f"/api/parts/{pid}/mould-compare").json()
    assert s["current"]
    return s["result"]


def test_the_moulded_part_is_the_part_and_a_change_makes_it_out_of_date(tmp_path):
    solid = box().union(cq.Workplane("XY").center(15, 8).circle(4).extrude(19)).faces(">Z").workplane().center(-20, 0).hole(6)
    pid = new_part(tmp_path, solid)
    r = compared(pid)
    assert r["same"] and r["size_ok"] and r["moulded"]["size"] == pytest.approx([80, 60, 20], abs=0.01) and r["max_diff_mm"] <= 0.1
    assert r["part"]["volume_cm3"] == pytest.approx(solid.val().Volume() / 1000, rel=1e-4) and abs(r["volume_diff_pct"]) < 0.01
    assert r["shrinkage"]["pct"] == 1.0 and set(r["pictures"]) == {"above", "below"}
    assert all(int(x["colour"][1:3], 16) <= 210 and int(x["colour"][5:7], 16) >= int(x["colour"][1:3], 16) for x in r["legend"])       # no red
    put(pid, shrinkage_pct=1.5)
    assert client.get(f"/api/parts/{pid}/mould-compare").json()["current"] is False


def test_faults_in_the_steel_are_found(tmp_path):
    """The check must not pass by itself: steel left in the cavity, steel missing, and a mould made with another scale."""
    pid = new_part(tmp_path, box())
    shape = register._revision_shape(pid)[2]

    def result(change):
        _, _, designs = register.tool_designs(pid)
        des = dict(designs[0][1])
        des["components"] = list(des["components"])
        change(des)
        made, near, _, _ = mc.moulded(des, shape, "plastic")
        out = mc.compare(shape, made, near)
        out.pop("_")
        return out

    def swap(des, name, fn):
        import copy
        i = next(i for i, c in enumerate(des["components"]) if c.name == name)
        c = copy.copy(des["components"][i])
        c.shape = fn(c)
        des["components"][i] = c

    assert result(lambda des: None)["same"]
    centre = lambda c: c.shape.BoundingBox().center
    top = 20 * 1.01
    # steel 1 mm down into the top face, Ø8, 25 mm from the middle
    bump = lambda c: c.shape.fuse(cq.Solid.makeCylinder(4, 3, cq.Vector(centre(c).x + 25, centre(c).y + 5, top - 1), cq.Vector(0, 0, 1)))
    r = result(lambda des: swap(des, "Cavity insert", bump))
    assert not r["same"] and r["max_diff_mm"] == pytest.approx(1 / 1.01, abs=0.06) and r["volume_diff_pct"] < 0
    assert abs(r["places"][0]["at"][0]) == pytest.approx(25 / 1.01, abs=0.5)
    # steel missing: a pocket 0.5 mm too deep
    dig = lambda c: c.shape.cut(cq.Solid.makeCylinder(4, 1, cq.Vector(centre(c).x + 25, centre(c).y + 5, top - 0.5), cq.Vector(0, 0, 1)))
    r = result(lambda des: swap(des, "Cavity insert", dig))
    assert not r["same"] and r["max_diff_mm"] == pytest.approx(0.5 / 1.01, abs=0.06) and r["volume_diff_pct"] > 0
    # scaled back with another shrinkage than the steel has
    def scale(des):
        des["ops"] = [(op, 1.016 if op == "scale" else a) for op, a in des["ops"]]
    r = result(scale)
    assert not r["size_ok"] and not r["same"] and r["size_diff_mm"][0] == pytest.approx(80 * (1.01 / 1.016 - 1), abs=0.02)


def test_the_distance_is_exact_on_a_flat_wall_with_thin_triangles():
    import numpy as np
    plate = cq.Workplane("XY").box(500, 300, 3).edges("|Z").fillet(2).faces(">Z").workplane().rarray(20, 20, 20, 12).hole(3).val()
    tri = mc._mesh(plate)
    rng = np.random.default_rng(1)
    p = np.c_[rng.uniform(-240, 240, 800), rng.uniform(-140, 140, 800), np.full(800, 1.5 + 0.7)]
    d = mc.distances(p, tri, 3.0)
    solid = cq.Workplane("XY").box(500, 300, 3).faces(">Z").workplane().rarray(20, 20, 20, 12).hole(3).val()
    true = np.array([solid.distance(cq.Vertex.makeVertex(*x)) for x in p[:60]])
    assert np.abs(d[:60] - true).max() < 0.06


def test_blow_moulds_and_press_parts_say_no():
    pid = add_part(project(), "pet_bottle.step", material="PET bottle grade (IV 0.80)",
                   process="stretch_blow_moulding")
    assert client.get(f"/api/parts/{pid}/mould-compare").json() == {"applies": False}
    assert client.post(f"/api/parts/{pid}/mould-compare").status_code == 400


def test_page_in_a_browser(tmp_path):
    from tests.test_part_page_flow import _browser
    pid = new_part(tmp_path, box(), material=NO_VALUE)
    assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200
    _browser("shrinkage_check.js", pid)
