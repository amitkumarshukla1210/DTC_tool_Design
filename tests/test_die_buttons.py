"""Separate die buttons in press dies (owner's request, 30 Dec 2026, Step 2). Made-up part; every test does what a user does."""
import io
import zipfile

import cadquery as cq
import pytest

from backend.app import mould_db, register, tool_design
from backend.app import separate_inserts as si
from tests.test_rm_cost import client, detail, project


def plate():
    """A bracket 120 x 80 x 1.5 with one flange: two holes Ø6, a hole Ø30 (too large for a button), a slot 24 x 5, a window 8 x 20, two holes Ø4 side by side."""
    s = cq.Workplane("XY").box(120, 80, 1.5).union(cq.Workplane("XY").box(1.5, 80, 30).translate((60, 0, 14.25)))
    cut = lambda w: s.cut(w.extrude(5, both=True))
    at = lambda x, y: cq.Workplane("XY", origin=(x, y, 0))
    for x, y, d in ((-40, -20, 6), (40, 20, 6), (-35, 18, 30), (0, 28, 4), (6, 28, 4)):
        s = cut(at(x, y).circle(d / 2))
    s = cut(at(20, -20).slot2D(24, 5))
    return cut(at(0, 5).rect(8, 20))


def make(tmp_path, process="sheet_metal_multistage", code="BUTTON"):
    f = tmp_path / "plate.step"
    cq.exporters.export(plate(), str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("plate.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project(code)["id"], "items": {m["root"]: {
        "material": "Mild steel CRCA / HR", "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 100000})
    r = client.post(f"/api/parts/{pid}/tool-cost", json={})
    assert r.status_code == 200, r.text
    return pid


def block(pid):
    r = client.get(f"/api/parts/{pid}/separate-inserts")
    assert r.status_code == 200, r.text
    return r.json()


def press(pid, action):
    r = client.post(f"/api/parts/{pid}/separate-inserts/{action}")
    assert r.status_code == 200, r.text


def dies(pid):
    return [des for _, des in register.tool_designs(pid)[2]]


def steel(des):
    return sum(c.shape.Volume() * c.qty for c in des["components"] if c.kind == "made")


@pytest.mark.parametrize("process", ["sheet_metal_multistage", "sheet_metal_progressive"])
def test_die_buttons_from_the_design_to_the_cost(tmp_path, process):
    pid = make(tmp_path, process)
    before, cost0 = dies(pid), detail(pid)["tool_cost_inr"]
    s = block(pid)
    assert s["applies"] and s["ready"] and s["press"] and not s["error"] and not s["used"]
    got = sorted((r["w"], r["round"]) for r in s["inserts"] if r["what"] == "Piercing")
    assert len([1 for w, rnd in got if rnd and 6 <= w < 6.5]) == 2 and len([1 for w, rnd in got if not rnd]) == 2, got       # Ø6 twice, the slot, the window
    why = [r["why"] for r in s["solid"]]
    assert any(w.startswith("Large opening") for w in why) and sum("too near" in w for w in why) >= 1, why
    assert detail(pid)["tool_cost_inr"] == cost0                                               # looking costs nothing
    assert not any("Separate insert" in c.name for des in before for c in des["components"])
    m = s["money"]
    assert m["tool_now_inr"] == pytest.approx(cost0) and m["tool_add_inr"] > 0 and m["part_new_inr"] > m["part_now_inr"]
    assert 0 < m["repair_separate_inr"] < m["repair_solid_inr"]

    press(pid, "use")
    after, s = dies(pid), block(pid)
    assert s["used"] and not s["changed"], s
    assert detail(pid)["tool_cost_inr"] == pytest.approx(m["tool_new_inr"])                      # what was shown is what is stored
    lines = [x for x in register.tool_trace(pid)["lines"] if "(separate inserts)" in x["element"] and x["quantity"]]
    assert {x["element"].split(" (")[0] for x in lines} >= {"Round die button", "Spare round die button", "Spare piercing punch", "Die button fitting"}
    for a, b in zip(before, after):
        buttons = [c for c in b["components"] if c.name.startswith("Separate insert")]
        assert sum(c.qty for c in buttons) == sum(1 for r in s["inserts"] if r["die"] == b["key"])
        assert steel(b) == pytest.approx(steel(a), rel=1e-5)                                     # the same steel, only parted
        assert all(c.shape.isValid() and len(c.shape.Solids()) == 1 for c in b["components"] if c.kind == "made")
        was = tool_design.clashes(a["components"]) or []
        assert len(tool_design.clashes(b["components"]) or []) <= len(was)
        assert [r["ok"] for r in b["review"]] == [r["ok"] for r in a["review"]]

    r = client.get(f"/api/parts/{pid}/tool-design.zip")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert any("Separate" in n and n.lower().endswith((".step", ".stp")) for n in names), names[:40]
    assert client.get(f"/api/parts/{pid}/tool-design.pdf").content[:4] == b"%PDF"
    assert "Separate insert" in client.get(f"/api/parts/{pid}/separate-inserts/view.html").text

    press(pid, "undo")
    assert detail(pid)["tool_cost_inr"] == pytest.approx(cost0) and not block(pid)["used"]
    assert not any("Separate insert" in c.name for des in dies(pid) for c in des["components"])


def test_the_comparison_of_die_types_is_not_moved_by_the_buttons(tmp_path):
    """The buttons are chosen for the dies in use; the other die type has none, so comparing with them would not be like with like."""
    pid = make(tmp_path, code="BUTTONCMP")
    register.tool_designs(pid)
    was = client.get(f"/api/parts/{pid}/sheet-compare").json()
    press(pid, "use")
    now = client.get(f"/api/parts/{pid}/sheet-compare").json()
    cost = lambda r: {k: m["value_inr"] for k, m in r["modes"].items()}
    assert cost(now) == pytest.approx(cost(was))


def test_rules_and_rows_are_added_once_and_a_wrong_value_is_refused():
    assert si.seed()["added"] == 0
    rows = [r for r in mould_db.tables()["bom_elements"] if r["part_type"] == "sheet_metal" and "(separate inserts)" in r["element"]]
    assert len(rows) == 9 and all(r["is_example"] for r in rows)
    with pytest.raises(si.InsertError):
        si.validate({"dies": {"pierce": {"ins_round": -1}}})
    assert si.validate({"dies": {"pierce": {"ins_round": 2}}})["dies"]["pierce"]["ins_round"] == 2


def test_a_round_button_is_drawn_with_its_outer_lines():
    """Side views were drawn from the edges alone: a round part showed only its seam."""
    from backend.app.tool_drawings import _round_sides
    b = cq.Workplane("XY").circle(8).extrude(5).faces(">Z").workplane().circle(6.5).extrude(20).faces(">Z").workplane().hole(6).val()
    xs = {round(line[0][0], 3) for line in _round_sides(b)}
    assert {8.0, -8.0, 6.5, -6.5, 3.0, -3.0} <= xs
    assert _round_sides(cq.Workplane("XY").slot2D(24, 5).extrude(10).val()) == []          # tangent edges are there already


def test_buttons_of_a_compound_die_stand_on_the_backing_plate():
    """Blanking and piercing in one die: the openings are in the cutting post. Every button must rest on steel, over the slug hole."""
    from tests import test_die_club as club
    pid = club._part(club.folded(d=8.0), club.STAGE, "BUTTONCOMP")
    dies(pid)
    s = block(pid)
    assert len(s["inserts"]) == 3 and {r["plate"] for r in s["inserts"]} == {"Die plate (cutting post, lower)"}
    press(pid, "use")
    des = dies(pid)[0]
    made = [c for c in des["components"] if c.kind == "made"]
    buttons = [c for c in made if c.name.startswith("Separate insert")]
    assert sum(c.qty for c in buttons) == 3 and all(r["ok"] for r in des["review"])
    below = next(c for c in made if c.name.startswith("Backing plate (die"))
    for b in buttons:
        for at in b.locs:
            foot = cq.Workplane(obj=b.shape.translate(cq.Vector(*at))).faces("<Z").val()
            probe = cq.Solid.extrudeLinear(foot.outerWire(), foot.innerWires(), cq.Vector(0, 0, -0.5))
            assert below.shape.translate(cq.Vector(*below.locs[0])).intersect(probe).Volume() > 0.6 * probe.Volume()
