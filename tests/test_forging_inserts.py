"""Separate pins in forging dies (owner's request, 30 Dec 2026, Step 3). Made-up part; every test does what a user does."""
import io
import zipfile

import cadquery as cq
import pytest

from backend.app import costing_setup, forging_inserts, forging_die, mould_db, production_data, register
from tests.test_die_buttons import block, dies, press, steel
from tests.test_rm_cost import client, project


def forged(holes=((-35, 0, 11), (35, 0, 11)), pocket=15.0):
    """A block 120 x 80 x 30 with small blind holes from the top (two pins of the die) and one large pocket (a strong pin)."""
    s = cq.Workplane("XY").box(120, 80, 30).edges("|Z").fillet(10)
    cone = lambda x, y, r, h: cq.Workplane("XY").workplane(offset=15).center(x, y).circle(r).workplane(offset=-h).circle(r - 0.05 * h).loft(combine=True)
    for x, y, d in holes:
        s = s.cut(cone(x, y, d / 2, 14))
    return s.cut(cone(0, 0, pocket, 10)) if pocket else s


def make(tmp_path, code="FORGEPIN", shape=None):
    f = tmp_path / "block.step"
    cq.exporters.export(shape or forged(), str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("block.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project(code)["id"], "items": {m["root"]: {
        "material": "C45 (EN8) forging steel", "process": "forging_hot_closed", "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
    for k in ("rm-cost", "tool-cost", "piece-cost"):
        r = client.post(f"/api/parts/{pid}/{k}", json={})
        assert r.status_code == 200, (k, r.text)
    return pid


def cost(pid):
    return client.get(f"/api/parts/{pid}").json()["tool_cost_inr"]


def test_from_the_design_to_the_cost_and_back(tmp_path):
    pid = make(tmp_path)
    b = block(pid)
    assert b["applies"] and not b["ready"] and not b["used"]
    before, solid = cost(pid), {d["key"]: steel(d) for d in dies(pid)}
    b = block(pid)
    assert b["ready"] and not b["error"] and b["type"] == "forging"
    assert [r["where"] for r in b["inserts"]] == ["Finisher, top die"] * 2 and len({r["kind"] for r in b["inserts"]}) == 1
    assert any("Large and strong" in r["why"] and r["w"] > 28 for r in b["solid"]) and any("Trim die" in r["half"] or r["die"] == "trim" for r in b["solid"])
    m = b["money"]
    assert m["tool_now_inr"] == pytest.approx(before) and m["tool_add_inr"] > 0 and m["part_new_inr"] > m["part_now_inr"] and not m["note"]
    assert 0 < m["repair_separate_inr"] < m["repair_solid_inr"] and b["spares"] == 1
    assert cost(pid) == pytest.approx(before)                                   # looking changes nothing
    press(pid, "use")
    assert cost(pid) == pytest.approx(m["tool_new_inr"])
    after = {d["key"]: d for d in dies(pid)}
    pins = [c for c in after["finisher"]["components"] if c.name.startswith("Separate insert")]
    assert len(pins) == 1 and pins[0].qty == 2 and "holder" in " ".join(pins[0].notes)
    assert "HRC" in pins[0].hardness                                             # hardened: the drawing must say how hard
    assert steel(after["finisher"]) == pytest.approx(solid["finisher"], rel=1e-6)          # cut out, nothing added or lost
    assert not any(c.name.startswith("Separate insert") for c in after["trim"]["components"])
    b = block(pid)
    assert b["used"] and not b["changed"] and b["money"]["part_new_inr"] == pytest.approx(m["part_new_inr"], rel=1e-6)
    press(pid, "undo")
    assert cost(pid) == pytest.approx(before) and not block(pid)["used"]


def test_the_formula_shows_the_inserts_in_every_country(tmp_path):
    pid = make(tmp_path)
    dies(pid)
    press(pid, "use")
    tr = register.tool_trace(pid)
    n = tr["named"]
    margin = 1 + tr["nodes"]["in:die_margin_pct"]["value"] / 100
    assert n["die_set_cost"] == pytest.approx((n["impression_cost"] + n["trim_die_cost"] + n["ins_cost"]) * margin) and n["ins_cost"] > 0
    cn = register._tool_compute_live(pid, "CN")
    assert cn["named"]["ins_cost"] > 0 and not cn["missing"]
    assert any("Separate insert" in p["name"] for t in production_data.part(pid)["tools"] for p in t["parts"])
    split = forging_die.cost_lines(tr, [x["key"] for _, x in register.tool_designs(pid)[2]])
    assert sum(v for _, v in split.values()) == pytest.approx(n["die_set_cost"])                 # split over the dies, nothing lost
    assert [k for k, (ls, _) in split.items() if any(x["element"] == "Separate inserts" for x in ls)] == ["finisher"]


def test_release_pack_and_3d(tmp_path):
    pid = make(tmp_path)
    dies(pid)
    r = client.get(f"/api/parts/{pid}/separate-inserts/view.html")
    assert r.status_code == 200 and "Separate insert K1" in r.text or "Separate insert C1" in r.text
    press(pid, "use")
    r = client.get(f"/api/parts/{pid}/tool-design.zip")
    assert r.status_code == 200, r.text
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert any("Separate_insert" in x or "Separate insert" in x for x in names), names[:40]


def test_a_forging_without_pins_says_so(tmp_path):
    pid = make(tmp_path, "NOPIN", forged(holes=(), pocket=0))
    dies(pid)
    b = block(pid)
    assert b["ready"] and not b["inserts"]
    assert client.post(f"/api/parts/{pid}/separate-inserts/use").status_code == 400


def test_rows_are_examples_added_once_and_your_own_formula_is_kept():
    from backend.app import separate_inserts as si
    assert si.seed() == {"added": 0}
    assert all(r["is_example"] for r in mould_db.tables()["design_rules"] if r["part_type"] in ("forging", "fin") and r["parameter"].startswith("ins_"))
    s = costing_setup.tables()
    row = next(r for r in s["cost_formulas"] if r["scope"] == "forging" and r["name"] == "die_set_cost")
    assert row["formula"] == forging_inserts.NEW
    row["formula"] = own = "(impression_cost + trim_die_cost) * 1.3"
    costing_setup.write(s)
    try:
        forging_inserts.seed()
        assert next(r for r in costing_setup.tables()["cost_formulas"] if r["scope"] == "forging" and r["name"] == "die_set_cost")["formula"] == own
    finally:
        row["formula"] = forging_inserts.NEW
        costing_setup.write(s)


def test_the_block_on_the_page(tmp_path):
    from tests.test_fea_decisions import _browser
    pid = make(tmp_path)
    dies(pid)
    _browser("step3_inserts_check.js", pid, "forging")
