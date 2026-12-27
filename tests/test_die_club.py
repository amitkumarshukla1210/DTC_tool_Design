"""Owner, 26 Dec 2026: "make a design rule which operation can be clubbed and which cannot, as per machine tonnage, and lower tool cost".
Before, every operation and every bend direction had its own stage die. Synthetic parts only."""
import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from backend.app import die_club, die_cost, master_data, mould_db, piece_cost, register, stage_parts
from backend.app.main import app
from tests.test_side_holes_sheet import _part

client = TestClient(app)
STAGE = "sheet_metal_multistage"
X = cq.Workplane("XY")


def folded(L=200.0, W=140.0, t=1.0, sides=((0, 1), (90, 1), (180, 1), (270, 1)), h=15.0, holes=((-40, 0), (0, 0), (40, 0)), d=20.0, r=1.0):
    """Web L x W with a folded wall on each side given as (angle, up or down); round holes d in the web; open corners."""
    s = X.box(L, W, t, centered=(True, True, False))
    R = r + t
    for angle, up in sides:
        dist, length = (L / 2, W) if angle in (0, 180) else (W / 2, L)
        w = (cq.Workplane("XZ").lineTo(0, t).radiusArc((r, R), -r).lineTo(r, h).lineTo(R, h).lineTo(R, R).radiusArc((0, 0), R).close().extrude(length / 2, both=True))
        if up < 0:
            w = w.mirror("XY").translate((0, 0, t))
        s = s.union(w.translate((dist, 0, 0)).rotate((0, 0, 0), (0, 0, 1), angle))
    if holes:
        s = s.cut(X.pushPoints(list(holes)).circle(d / 2).extrude(5 * t))
    return s.clean().val()


def _tools(pid):
    r = client.get(f"/api/parts/{pid}/sheet-tools")
    assert r.status_code == 200, r.text
    return r.json()


def _set(**rows):
    s = master_data.tables()
    for r in s["Parameters"]:
        if r["part_type"] == "sheet_metal" and r["parameter"] in rows:
            r["value"] = rows[r["parameter"]]
    master_data.write(s)


def _why(st, what):
    return next(c for c in st["clubbing"] if c["what"].startswith(what))


def test_rows_are_shipped_and_the_seed_adds_nothing_twice():
    assert die_club.seed() == {"parameters": 0, "bom": 0}
    p = master_data.parameters("sheet_metal")
    assert {k: p[k] for k in die_club.PARAMETERS} == {k: v[0] for k, v in die_club.PARAMETERS.items()}
    els = {r["element"]: r for r in mould_db.tables()["bom_elements"]}
    assert all(els[r["element"]]["is_example"] for r in die_club.BOM)


@pytest.fixture
def tray():
    return _part(folded(), STAGE, "CLUBTRAY")


def test_four_walls_and_holes_need_two_dies(tray):
    st = _tools(tray)
    assert [d["ops"] for d in st["stage_dies"]] == [["blank", "pierce"], ["bend"]] and st["stage_dies"][1]["bends"] == [0, 1, 2, 3]
    assert _why(st, "Blanking + piercing")["ok"] and _why(st, "Bends")["ok"]
    by = {o["code"]: o["force_t"] for o in st["operations"]}
    assert st["stage_dies"][0]["force_t"] == pytest.approx(by["blank"] + by["pierce"])              # one stroke cuts both
    assert st["stage_dies"][1]["force_t"] == pytest.approx(by["bend"])
    assert st["design_force_t"] == pytest.approx(max(d["force_t"] for d in st["stage_dies"]) * st["safety_factor"])
    for d in st["stage_dies"]:
        assert d["press"]["machine_id"] and d["press"]["tonnage_t"] >= d["design_force_t"]


def test_the_rule_reaches_cost_stages_compare_and_analysis(tray):
    for step in ("rm-cost", "tool-cost"):
        r = client.post(f"/api/parts/{tray}/{step}", json={"reason": "test"})
        assert r.status_code == 200, r.text
    tr = client.get(f"/api/parts/{tray}/tool-cost/trace").json()
    assert [d["ops"] for d in tr["dies"]] == [["blank", "pierce"], ["bend"]]
    c = tr["club"]
    assert (c["dies"], c["dies_before"]) == (2, 4) and c["saving_inr"] == pytest.approx(c["before_inr"] - tr["value_inr"]) and c["saving_inr"] > 0
    one = {ln["element"]: ln["quantity"] for ln in tr["lines"] if ln["die_key"] == "blank_pierce"}
    assert one["Knock-out pad (compound die)"] == 1 and one["Stripper springs and stop bolts (compound die)"] == 4
    assert not any("compound" in ln["element"] and ln["quantity"] for ln in tr["lines"] if ln["die_key"] == "bend_bend2")
    # part cost: one stroke per die, each at the hour rate of its own press
    p = piece_cost.run(tray)
    n = p["nodes"]
    spm = float(mould_db.design_rules("sheet_metal")["press_spm_manual"]["value"])
    assert n["in:cycle_s"]["value"] == pytest.approx(2 * 60 / spm) and "one stroke per die" in n["in:cycle_s"]["source"]["note"]
    assert p["presses"] == [d["press"]["machine_id"] for d in tr["dies"]]
    if len(set(p["presses"])) > 1:
        from backend.app import rate_engine
        rate = [(lambda t: t["nodes"][t["root"]]["value"])((lambda x: x if isinstance(x, dict) else x.to_dict(x.root))(rate_engine.mhr(m, p["country"], p["as_of"])))
                for m in p["presses"]]
        assert n["in:mhr_dies"]["value"] == pytest.approx(sum(rate) / len(rate))
    stages = stage_parts.for_part(tray)[2]["stages"]
    assert [s["codes"] for s in stages] == [["blank", "pierce"], ["bend"]] and [s["press"] for s in stages] == p["presses"]
    cmp_ = client.get(f"/api/parts/{tray}/sheet-compare")
    assert cmp_.status_code == 200, cmp_.text
    assert len(cmp_.json()["modes"]["multi_stage"]["dies"]) == 2 and len(cmp_.json()["modes"]["progressive"]["dies"]) == 1
    a = client.get(f"/api/parts/{tray}/design-analysis").json()
    rows = {r["name"]: r for s in a["sections"] if s["key"] == "clubbing" for r in s["rows"]}
    assert rows["Blanking + piercing"]["value"] == "one die"
    assert {r["label"] for r in next(x for x in a["logic"] if x["key"] == "clubbing")["rows"]} == set(die_club.PARAMETERS)
    for url in ("forming-simulation.pdf", "sheet-layout/tool-pack.pdf", "design-analysis.pdf"):
        r = client.get(f"/api/parts/{tray}/{url}")
        assert r.status_code == 200 and r.content[:4] == b"%PDF", url


def test_switched_off_for_one_part_and_for_all(tray):
    assert client.put(f"/api/parts/{tray}", json={"sheet_inputs": {"club": "off"}}).status_code == 200
    st = _tools(tray)
    assert len(st["stage_dies"]) == 4 and st["clubbing"][0]["result"] == "switched off"
    assert client.put(f"/api/parts/{tray}", json={"sheet_inputs": {"club": "maybe"}}).status_code >= 400
    assert client.put(f"/api/parts/{tray}", json={"sheet_inputs": {"club": "auto"}}).status_code == 200
    assert len(_tools(tray)["stage_dies"]) == 2
    _set(club_on=0)
    assert len(_tools(tray)["stage_dies"]) == 4


def test_a_thin_wall_keeps_piercing_apart():
    st = _tools(_part(folded(holes=((-40, 0), (-18, 0), (40, 0))), STAGE, "CLUBTHIN"))            # 2 mm left between two holes Ø20
    assert [d["ops"] for d in st["stage_dies"]] == [["blank"], ["pierce"], ["bend"]]
    assert "2.0 mm" in _why(st, "Blanking + piercing")["why"]
    _set(club_wall_min_mm=1.0, club_wall_t_factor=1.0)                                            # the limit is master data, not code
    assert len(_tools(_part(folded(holes=((-40, 0), (-18, 0), (40, 0))), STAGE, "CLUBTHIN2"))["stage_dies"]) == 2


def test_opposite_bends_are_never_one_die():
    st = _tools(_part(folded(sides=((0, 1), (180, 1), (90, -1), (270, -1)), holes=()), STAGE, "CLUBZ"))
    dies = [d for d in st["stage_dies"] if "bend" in d["ops"]]
    assert len(dies) == 2 and all(len(d["bends"]) == 2 for d in dies)
    assert "opposite directions" in next(c["why"] for c in st["clubbing"] if not c["ok"])


def _sheet(ops, t=1.0, holes=1, **typed):
    return {"mode": "multi_stage", "operations": [{"code": c, "name": n, "force_t": f, "n": i} for i, (c, n, f) in enumerate(ops, 1)], "safety_factor": 1.25,
            "features": {"t": t, "hole_count": holes, "blank_l": 100, "blank_w": 80}, "typed": typed}


def test_tonnage_and_press_cost_decide():
    from backend.app.sheet_tools import press_for
    big = press_for(1e9)["biggest_t"]
    f = {"holes": 1, "hole_edge_mm": 20, "hole_hole_mm": None, "bends": {}, "gaps": []}
    rows = lambda a, b: [{"code": "blank", "name": "Blanking", "force_t": a}, {"code": "pierce", "name": "Piercing", "force_t": b}]  # noqa: E731
    s = _sheet([("blank", "Blanking", 1), ("pierce", "Piercing", 1)])
    one, told = die_club.club(rows(5, 5), s, {"club_facts": f})
    assert len(one) == 1 and told[0]["ok"]
    two, told = die_club.club(rows(big * 0.5, big * 0.5), s, {"club_facts": f})                    # each fits, together with safety none does
    assert len(two) == 2 and "no press takes it" in told[0]["why"]
    two, told = die_club.club(rows(5, 5), s, {"club_facts": f | {"holes": 0}})
    assert len(two) == 2 and "not known" in told[0]["why"]
    two, _ = die_club.club(rows(5, 5), s, None)                                                    # no flat pattern at all
    assert len(two) == 2


def test_a_dear_press_is_not_worth_it(monkeypatch):
    """The larger press costs more per hour than the presses of the separate dies together: stay with separate dies."""
    monkeypatch.setattr(die_club, "_rate", lambda m: 9999.0 if m == "BIG" else 100.0)
    from backend.app import sheet_tools
    monkeypatch.setattr(sheet_tools, "press_for", lambda t: {"machine_id": "BIG" if t > 20 else "SMALL", "tonnage_t": 100, "biggest_t": 100})
    ok, why = die_club._press_ok([{"force_t": 10}, {"force_t": 10}], {"safety_factor": 1.25})
    assert not ok and "dearer" in why


def test_flanges_that_touch_need_two_dies():
    s = _sheet([("bend", "Bending", 4)], holes=0)
    rows = [{"code": "bend", "name": "Bending (bend 1)", "force_t": 2, "bends": [0]}, {"code": "bend", "name": "Bending (bend 2)", "force_t": 2, "bends": [1]}]
    info = {"bends": {0: {"up": 1, "level": 1, "orient": "x"}, 1: {"up": 1, "level": 1, "orient": "y"}}, "holes": 0}
    one, _ = die_club.club(rows, s, {"club_facts": info | {"gaps": [[1, 0, 1.0, 0.0]]}})
    assert len(one) == 1 and one[0]["bends"] == [0, 1]
    two, told = die_club.club(rows, s, {"club_facts": info | {"gaps": [[1, 0, 0.0, 5.0]]}})
    assert len(two) == 2 and "no open corner" in told[0]["why"]
    on = info | {"bends": {0: {"up": 1, "level": 1, "orient": "x"}, 1: {"up": 1, "level": 2, "orient": "x"}}, "gaps": []}
    two, told = die_club.club(rows, s, {"club_facts": on})
    assert len(two) == 2 and "formed first" in told[0]["why"]


def test_holes_after_a_draw_are_never_clubbed_with_the_blank():
    s = _sheet([("blank", "Blanking", 5), ("draw", "Drawing", 5), ("pierce", "Piercing", 5)])
    s["features"]["pierce_drawn"] = True
    rows, told = die_club.club([dict(o) for o in s["operations"]], s, {"club_facts": {"holes": 1, "hole_edge_mm": 30, "hole_hole_mm": None, "bends": {}, "gaps": []}})
    assert [r["code"] for r in rows] == ["blank", "draw", "pierce"] and any(c["result"] == "own die" for c in told)


def test_a_tool_cost_stored_before_the_rule_keeps_its_own_dies(tray):
    _d, _rev, _fp, sl, res = register._layout(tray)
    old = die_cost.plan(res, {"strip": sl}, clubbed=False)
    assert len(old) == 4 and [d["key"] for d in die_cost.plan_of(old, res, {"strip": sl})] == [d["key"] for d in old]
    now = die_cost.plan(res, {"strip": sl})
    assert die_cost.plan_of(now, res, {"strip": sl}) == now


def test_progressive_die_is_not_changed():
    pid = _part(folded(), "sheet_metal_progressive", "CLUBPROG")
    st = _tools(pid)
    assert len(st["stage_dies"]) == 1 and not st["clubbing"]
    tr = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    assert len(tr["dies"]) == 1 and "club" not in tr and not any("compound" in ln["element"] and ln["quantity"] for ln in tr["lines"])


def test_the_clubbed_dies_in_3d(tray):
    """Compound die: every hole and the outline cut in one stroke, everything held, nothing clashes; bending die: four walls in one stroke."""
    designs = [des for _, des in register.tool_designs(tray)[2]]
    assert [d["name"].split(":")[0] for d in designs] == ["Die 1", "Die 2"]
    for des in designs:
        bad = [r for r in des.get("review") or [] if not r["ok"]]
        assert des["review"] and not bad, (des["name"], bad)
    names = [c.name for c in designs[0]["components"]]
    for want in ("Die plate (cutting post, lower)", "Knock-out pad"):
        assert any(want in n for n in names), (want, names)
    assert any("utting ring" in n for n in names) and sum(c.qty for c in designs[0]["components"] if "iercing punch" in c.name) == 3
    assert sum(c.qty for c in designs[1]["components"] if "iping punch" in c.name and c.kind == "made") == 4, [(c.name, c.qty, c.kind) for c in designs[1]["components"]]
    from backend.app import fea
    post = fea.targets(designs[0], "sheet_metal")[1]
    assert post.name.startswith("Die plate (cutting post")
    # its outside profile is no opening: joined with the holes it had cut the whole post away and Gmsh found nothing to mesh
    shape, _note = fea._fea_shape(post, 5.0)
    assert shape.Volume() == pytest.approx(post.shape.Volume(), rel=0.02)


def test_family_dies_pair_only_the_same_operations():
    """A clubbed die of one part never meets a single-operation die of another part."""
    from backend.app import family_tool
    a, b = _part(folded(), STAGE, "CLUBFA"), _part(folded(holes=((-40, 0), (-18, 0), (40, 0))), STAGE, "CLUBFB")
    c = _part(folded(L=180.0), STAGE, "CLUBFC")
    fam = lambda *ids: {"part_type": "sheet_metal", "mode": "same_shot", "members": [{"part_id": i} for i in ids]}  # noqa: E731
    same = family_tool.run(fam(a, c))
    assert [d["ops"] for d in same["dies"]] == [["blank", "pierce"], ["bend"]]
    mixed = family_tool.run(fam(a, b))
    assert all(len(d["ops"]) == 1 for d in mixed["dies"]) and len(mixed["dies"]) == 4 and mixed["value_inr"] > 0


def test_a_correction_of_a_single_die_never_reaches_the_clubbed_die(tray):
    """The FEA correction (thicker shoe) and a typed line of the old blanking die belong to that die: the new die is checked by itself."""
    ds = {"rev": 1, "dies": {"blank": {"bands": [[90, 140], [260, 310]], "axis": "x", "shoe_mm": 90.0, "shoe_base_mm": 40.0, "parallel_h_mm": 80.0, "length_mm": 400.0,
                                       "span_mm": 120.0, "rev": 1, "across_mm": 300.0}}, "history": []}
    assert client.put(f"/api/parts/{tray}", json={"sheet_inputs": {"die_support": ds, "club": "off"}}).status_code == 200
    apart = register._tool_compute(tray, None)["dies"]
    assert [d["key"] for d in apart] == ["blank", "pierce", "bend", "bend2"] and apart[0]["support"]["shoe_mm"] == 90
    assert client.put(f"/api/parts/{tray}", json={"sheet_inputs": {"die_support": ds, "club": "auto"}}).status_code == 200
    run = register._tool_compute(tray, None)
    one = run["dies"]
    assert run["club"]["before_inr"] < sum(d["value_inr"] for d in apart)                 # compared like with like: without that correction
    assert [d["key"] for d in one] == ["blank_pierce", "bend_bend2"] and not any(d["support"] for d in one)


def test_a_change_of_the_dies_is_a_strip_layout_revision(tray):
    from backend.app import step_revs
    num = lambda: (register.sheet_layout_result(tray), step_revs._strip_layout(tray, "sheet_metal", {"rev_id": 1}))[1]  # noqa: E731
    one = num()
    assert "Blanking + Piercing" in str(one)
    assert client.put(f"/api/parts/{tray}", json={"sheet_inputs": {"club": "off"}}).status_code == 200
    assert str(num()) != str(one) and "Blanking + Piercing" not in str(num())


def test_a_thicker_shoe_keeps_clean_slots_and_the_check_meshes_no_needles():
    """26 Dec 2026, 45 slots: the steel added under the shoe was cut from points rounded to 0.001 mm (a hair-thin step round every slot),
    and each round slot end had 16 flats of 0.7 mm over the whole height: flat and needle elements, no result in 5 minutes, false stress."""
    import math

    from shapely.geometry import LineString

    from backend.app import die_support, fea, tool_design
    p = tool_design.Plate(300.0, 200.0, 40.0)
    for i in range(5):                                               # turned by odd angles: no point falls on a round 0.001 mm
        a, x, y = 0.3 + 0.37 * i, 60.1234 + 45 * i, 100.0567
        slot = LineString([(x - 25 * math.cos(a), y - 25 * math.sin(a)), (x + 25 * math.cos(a), y + 25 * math.sin(a))]).buffer(4.0, 16)
        p.opening([list(q) for q in slot.exterior.coords][:-1], "Slug escape")
    shoe = p.comp("Bottom shoe (die set)", [(0, 0, 0)], material="C45 / S50C")
    v0, n0 = shoe.shape.Volume(), len(shoe.shape.Faces())
    des = {"components": [shoe], "notes": [], "shut_height": 300.0}
    out = die_support.apply_design(des, {"rev": 1, "bands": [[10, 40], [160, 190]], "axis": "x", "shoe_mm": 120.0, "parallel_h_mm": 80.0})
    c = die_support.shoe_of(out)
    assert c.size[2] == 120 and c.shape.isValid()
    assert c.shape.Volume() == pytest.approx(3 * v0, rel=1e-5)       # the slots go right through the added steel
    assert min(e.Length() for e in c.shape.Edges()) > 0.3 and len(c.shape.Faces()) == n0

    shape, note = fea._fea_shape(c, 5.0)
    assert "5 opening(s) were taken with fewer flats" in note
    assert 0.98 * c.shape.Volume() < shape.Volume() < c.shape.Volume()                    # a little less steel: the safe side
    assert shape.cut(c.shape).Volume() < 1 and len(shape.Faces()) < 0.5 * n0
    assert min(e.Length() for e in shape.Edges()) > 1.0
    plain = tool_design.Plate(300.0, 200.0, 40.0).comp("Bottom shoe (die set)", [(0, 0, 0)])
    assert fea._fea_shape(plain, 5.0) == (plain.shape, "")
