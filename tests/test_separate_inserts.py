"""Separate pins, slots and ribs in injection moulds and die-casting dies (owner's request, 30 Dec 2026, Step 1). Every test starts
with clean data and does what a user does: register the part, make the tool design, read the block, press the button. Made-up parts only."""
import io
import zipfile

import cadquery as cq
import pytest

from backend.app import mould_db, register
from backend.app import separate_inserts as si
from tests.test_rm_cost import client, detail, project

DIE_CAST = "Aluminium ADC12 / A383"
WATER = 34.6          # a pin here stands over the cooling line of the core


def housing(water=False):
    """A cover 120 x 90 x 30 mm, wall 2.5: two bosses with a Ø4 hole, a slot 3 x 24 through the top, a wide opening 40 x 30 through the top."""
    b = cq.Workplane("XY").box(120, 90, 30, centered=(True, True, False)).faces("<Z").shell(-2.5)
    for x, y in ((-45, 0), (45, 0)):
        b = b.union(cq.Workplane("XY", origin=(x, y, 12)).circle(4.5).extrude(16)).cut(cq.Workplane("XY", origin=(x, y, 12)).circle(2).extrude(18))
    b = b.cut(cq.Workplane("XY", origin=(-20, 5, 20)).rect(3, 24).extrude(20))
    b = b.cut(cq.Workplane("XY", origin=(18, 0, 20)).rect(24, 60).extrude(20))
    return b


def make(tmp_path, shape, process="injection_moulding", material="PP CaCO3 30 % (mineral filled)", cavities=1, code="HOUSING"):
    f = tmp_path / "housing.step"
    cq.exporters.export(shape, str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("housing.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project()["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 100000})
    r = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": cavities}})
    assert r.status_code == 200, r.text
    return pid


def block(pid):
    r = client.get(f"/api/parts/{pid}/separate-inserts")
    assert r.status_code == 200, r.text
    return r.json()


def designed(pid):
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    s = block(pid)
    assert s["ready"] and not s["error"], s
    return s


def mould(pid):
    return next(x for _, x in register.tool_designs(pid)[2] if x["key"] == "mould")


def press(pid, action):
    r = client.post(f"/api/parts/{pid}/separate-inserts/{action}")
    assert r.status_code == 200, r.text
    return r.json()


def volume(c):
    return c.shape.Volume() * c.qty


def test_two_cavities_before_with_and_after_the_separate_inserts(tmp_path):
    """The housing with two cavities: one tool design each way, looked at from every side."""
    pid = make(tmp_path, housing(), cavities=2)
    before, cost0 = designed(pid), detail(pid)["tool_cost_inr"]
    solid = mould(pid)
    press(pid, "use")
    after, cost1 = designed(pid), detail(pid)["tool_cost_inr"]
    u = {"pid": pid, "before": before, "after": after, "solid": solid, "split": mould(pid), "cost0": cost0, "cost1": cost1}
    small_ones_are_separate_and_the_large_one_stays(u)
    no_steel_is_lost_and_the_moulding_face_is_the_same(u)
    the_moulded_part_is_still_the_part(u)
    the_cost_changes_only_by_the_insert_lines_and_undo_brings_it_back(u)


def small_ones_are_separate_and_the_large_one_stays(used):
    s = used["before"]
    assert not s["used"] and [r["shank_text"] for r in s["inserts"] if r["round"]] == ["Ø4", "Ø4"]
    slot = next(r for r in s["inserts"] if not r["round"])
    assert slot["w"] == pytest.approx(3, abs=0.1) and slot["l"] == pytest.approx(24, abs=0.4) and slot["h"] == pytest.approx(2.5, abs=0.3)
    assert len(s["solid"]) == 1 and "Large and strong" in s["solid"][0]["why"] and s["solid"][0]["w"] == pytest.approx(24, abs=0.4)
    assert len({r["kind"] for r in s["inserts"]}) == 2 and s["spares"] == 2             # two equal pins: one drawing, one spare


def no_steel_is_lost_and_the_moulding_face_is_the_same(used):
    a, b = used["solid"], used["split"]
    core = lambda d: [c for c in d["components"] if c.name.startswith("Core insert")]
    pins = [c for c in b["components"] if c.name.startswith("Separate insert")]
    assert all("HRC" in c.hardness for c in pins)                                        # hardened: the drawing says how hard
    assert sum(c.qty for c in pins) == 6 and not any(c.name.startswith("Separate insert") for c in a["components"])
    assert sum(map(volume, core(b))) + sum(map(volume, pins)) == pytest.approx(sum(map(volume, core(a))), rel=1e-6)
    ref = next(c for c in b["components"] if c.kind == "ref")
    part = ref.shape.translate(ref.locs[0])
    for c in pins:
        assert len(c.shape.Solids()) == 1 and c.shape.isValid()
        for loc in c.locs:
            s = c.shape.translate(loc)
            assert s.intersect(part).Volume() < 1e-3                                 # it touches the part, it does not stand in it
            for k in core(b):
                assert all(s.intersect(k.shape.translate(q)).Volume() < 1e-3 for q in k.locs)


def the_moulded_part_is_still_the_part(used):
    from backend.app import mould_compare
    pid = used["pid"]
    mould_compare.run(pid)
    r = mould_compare.state(pid)["result"]
    assert r["same"], {k: v for k, v in r.items() if isinstance(v, (int, float, bool))}


def the_cost_changes_only_by_the_insert_lines_and_undo_brings_it_back(used):
    pid, m = used["pid"], used["before"]["money"]
    assert used["cost0"] == pytest.approx(m["tool_now_inr"]) and used["cost1"] == pytest.approx(m["tool_new_inr"]) and m["tool_add_inr"] > 0
    assert {x["element"]: x["qty"] for x in m["lines"]}["Round insert, steel and grinding (separate inserts)"] == 4
    assert m["part_new_inr"] > m["part_now_inr"] and m["repair_separate_inr"] < m["repair_solid_inr"]
    assert used["after"]["used"] and not used["after"]["changed"] and used["after"]["money"]["tool_now_inr"] == pytest.approx(used["cost0"])
    # the Tool features form does not carry the inserts: saved again they stay in use
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 2}})
    assert block(pid)["used"] and detail(pid)["tool_cost_inr"] == pytest.approx(used["cost1"])
    # another number of cavities: not used any more, and the page says so
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 1}})
    s = block(pid)
    assert not s["used"] and s["used_old"]
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 2}})
    assert not press(pid, "undo")["used"] and detail(pid)["tool_cost_inr"] == pytest.approx(used["cost0"])


def test_the_release_pack_has_a_model_and_a_drawing_of_each_insert(tmp_path):
    pid = make(tmp_path, housing(), code="PACK")
    designed(pid)
    press(pid, "use")
    r = client.get(f"/api/parts/{pid}/tool-design.zip")
    assert r.status_code == 200, r.text[:300]
    names = [n.lower() for n in zipfile.ZipFile(io.BytesIO(r.content)).namelist()]
    for kind in ("k1", "k2"):
        for ext in (".step", ".dxf"):
            assert any("insert" in n and kind in n and n.endswith(ext) for n in names), (kind, ext, names)
    v = client.get(f"/api/parts/{pid}/separate-inserts/view.html")
    assert v.status_code == 200 and "Separate insert K1" in v.text


def test_a_pin_over_a_cooling_line_stays_solid_and_says_why(tmp_path):
    shape = housing().union(cq.Workplane("XY", origin=(-30, WATER, 12)).circle(4.5).extrude(16)).cut(
        cq.Workplane("XY", origin=(-30, WATER, 12)).circle(2).extrude(18))
    pid = make(tmp_path, shape)
    s = designed(pid)
    y = [r for r in s["solid"] if abs(r["y"] - WATER) < 2]
    assert len(y) == 1 and "No room for the shank" in y[0]["why"], s["solid"]
    assert len(s["inserts"]) == 3


def test_die_casting_and_its_small_insert_box(tmp_path):
    pid = make(tmp_path, housing(), "die_casting", DIE_CAST)
    s = designed(pid)
    assert s["word"] == "die" and len(s["inserts"]) == 3 and s["money"]["tool_add_inr"] > 0
    before = detail(pid)["tool_cost_inr"]
    press(pid, "use")
    assert detail(pid)["tool_cost_inr"] == pytest.approx(s["money"]["tool_new_inr"])
    press(pid, "undo")
    assert detail(pid)["tool_cost_inr"] == pytest.approx(before)
    r = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 1, "inserts_per_cavity": 2}})
    assert r.status_code == 200 and detail(pid)["tool_cost_inr"] > before              # the box added nothing before


def test_a_part_without_pins_and_a_foundry_part_say_so(tmp_path):
    plain = cq.Workplane("XY").box(120, 90, 30, centered=(True, True, False)).faces("<Z").shell(-2.5)
    pid = make(tmp_path, plain)
    s = designed(pid)
    assert s["inserts"] == [] and s["solid"] == [] and s["money"] is None
    r = client.post(f"/api/parts/{pid}/separate-inserts/use")
    assert r.status_code == 400 and "can be made separate" in r.json()["detail"]
    from tests.test_rm_cost import add_part
    s = block(add_part(project("SC9"), material="Grey cast iron FG260", process="foundry"))        # Step 4: tests/test_cast_inserts.py
    assert s["applies"] is True and s["type"] == "foundry" and s["ready"] is False
    # press dies are Step 2 (test_die_buttons.py): the block is there, and asks for the tool design first
    s = block(add_part(project("SM9"), file="sheet_metal_bracket.step", material="Mild steel CRCA / HR", process="sheet_metal_progressive", code="PC-2"))
    assert s["applies"] is True and s["press"] is True and s["ready"] is False


def test_the_rows_are_examples_and_seed_adds_nothing_twice():
    from backend.app import die_buttons, fin_buttons, forging_inserts
    own = {"sheet_metal": die_buttons, "forging": forging_inserts, "fin": fin_buttons}
    assert set(si.TYPES) == {*si.MOULDS, *si.CASTS, "sheet_metal", "forging", "fin"}
    for pt in si.TYPES:
        rows = mould_db.design_rules(pt)
        assert all(rows[k]["is_example"] for k, *_ in own.get(pt, si).RULES)
    n = len(mould_db.tables()["bom_elements"])
    assert si.seed() == {"added": 0} and len(mould_db.tables()["bom_elements"]) == n


def test_ejector_pins_and_cooling_lines_move_away_from_a_thin_pin(tmp_path):
    """The sample cover: a grid place of the ejector pins was 7 mm from every boss pin, so no boss pin had room for a shank;
    the cooling line of the core was 1.9 mm from them."""
    from tests.test_rm_cost import add_part
    pid = add_part(project())
    client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": 1}})
    s = designed(pid)
    assert len(s["inserts"]) == 4 and not s["solid"], s["solid"]
    pins = [(c, loc) for c in mould(pid)["components"] if c.name.startswith("Ejector pin") for loc in c.locs]
    assert len(pins) == 6
    for r in s["inserts"]:
        assert min(((q[0] - r["x"]) ** 2 + (q[1] - r["y"]) ** 2) ** 0.5 for _, q in pins) >= 3 + 1.5 + 2 + 3


def test_the_block_on_the_page(tmp_path):
    from tests.test_fea_decisions import _browser
    pid = make(tmp_path, housing())
    designed(pid)
    _browser("separate_inserts_check.js", pid)
