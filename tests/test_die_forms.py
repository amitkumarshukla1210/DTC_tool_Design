"""Owner, 27 Dec 2026 ("Correct all faults", for this part and future parts): the forming die had no steel for the ribs and the turned-up
slot edges although its BOM listed it, later dies pressed the edges flat, the reference part had none, the blanking die showed holes that
were not pierced yet, and the stage drawings and the tool design showed different dies. Synthetic parts only."""
import pytest

from backend.app import die_club, die_forms, die_motion, register, saved_files, stage_parts
from tests.test_lipped_tray import tray
from tests.test_rib_forming import ribbed_panel
from tests.test_side_holes_sheet import _part, client

STAGE, PROG = "sheet_metal_multistage", "sheet_metal_progressive"
count = lambda des, name: sum(len(c.locs) for c in des["components"] if c.name.startswith(name))
ref = lambda des: next(c for c in des["components"] if c.kind == "ref")


def dies(pid, *keys):
    return [des for k in (keys or (None,)) for _, des in register._tool_designs_build(pid, k)[2]]


def good(des):
    bad = [r for r in des["review"] if not r["ok"]]
    assert des["review"] and not bad, (des["name"], bad)


def bom(pid, name):
    return sum(x["quantity"] for x in register.tool_trace(pid)["lines"] if x["element"].startswith(name))


@pytest.mark.parametrize("down", [False, True])
def test_every_turned_up_edge_has_a_punch_and_an_insert_and_room_in_the_next_die(down):
    pid = _part(tray(slots=2, down=down), STAGE, f"FORM{down}")
    form, bend = dies(pid, "form", "bend_bend2")
    for des in (form, bend):
        good(des)
        assert ref(des).name.startswith("Bent part")
    assert count(form, "Rib forming punch") == count(form, "Rib forming die insert") == 4          # two slots, two collars
    assert count(form, "Rib forming punch") == bom(pid, "Rib forming punch") and count(form, "Rib forming die insert") == bom(pid, "Rib forming die insert")
    assert any(r["check"] == "Every rib / turned-up edge formed" for r in form["review"])
    assert not any(c.name.startswith("Rib forming") for c in bend["components"])
    # the part lies in both dies with its turned-up edges: 2 mm more height in the forming die, and at the end it is the part itself
    part = register._sheet_context(pid)[2]
    assert ref(form).shape.BoundingBox().zlen > 10
    assert ref(bend).shape.Volume() == pytest.approx(part.Volume(), rel=0.001)


def test_a_missing_or_wrong_forming_steel_fails_the_review():
    pid = _part(tray(slots=1, holes=False, tabs=False), STAGE, "FORMBAD")
    form, = dies(pid, "form")
    good(form)
    less = form | {"components": [c for c in form["components"] if not c.name.startswith("Rib forming punch")]}
    assert not die_forms.checks(less)[0]["ok"]
    for c in form["components"]:
        if c.name.startswith("Rib forming die insert"):
            c.locs = [(x, y, z + (2 if "(lower" in c.name else -2)) for x, y, z in c.locs]            # 2 mm into the sheet
    assert not next(r for r in die_motion.rows(form) if r["check"].startswith("Closed"))["ok"]


def test_pressed_ribs_both_ways():
    pid = _part(ribbed_panel(), STAGE, "FORMRIB")
    keys = [d["key"] for d in register.tool_trace(pid)["dies"]][1:]
    form, *later = dies(pid, *keys)
    for des in [form] + later:
        good(des)
    want = form["form_want"]
    assert want == 5 and count(form, "Rib forming punch") == count(form, "Rib forming die insert") == want
    assert bom(pid, "Rib forming punch") == bom(pid, "Rib forming die insert") == want        # the BOM pays for every steel of the design
    names = " ".join(c.name for c in form["components"])
    assert "punch (upper" in names and "punch (lower" in names                # ribs up, collars down
    assert ref(form).name.startswith("Formed part") and ref(form).shape.BoundingBox().zlen > 4


def test_progressive_die_forms_them_at_its_own_station():
    pid = _part(tray(L=110.0, W=80.0, slots=2, holes=False), PROG, "FORMPROG")
    des, = dies(pid)
    good(des)
    assert count(des, "Rib forming punch") == count(des, "Rib forming die insert") == 2
    assert any(o["label"].startswith("Room for a rib") for c in des["components"] for o in c.openings)


def test_the_sheet_in_a_cutting_die_has_only_the_holes_made_by_then():
    pid = _part(tray(slots=1, holes=True, tabs=False), STAGE, "FORMCUT")
    assert client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"club": "off"}}).status_code == 200
    blank, pierce = dies(pid, "blank", "pierce")
    faces = [len(ref(x).shape.Faces()) for x in (blank, pierce)]
    assert ref(blank).shape.Volume() > ref(pierce).shape.Volume() + 100 and faces[1] > faces[0]


def test_stage_drawings_and_tool_design_show_the_same_dies(monkeypatch):
    pid = _part(tray(slots=1, holes=False, tabs=False), STAGE, "FORMSAME")
    names = lambda: ([d["name"] for d in register.tool_trace(pid)["dies"]], list(dict.fromkeys(s["key"] for s in stage_parts.for_part(pid)[2]["stages"])))
    with monkeypatch.context() as m:                                          # stored by the software before the clubbing rule
        m.setattr(die_club, "club", lambda rows, *a, **k: (rows, []))
        m.setattr(saved_files, "disk_get", lambda *a, **k: None)
        m.setattr(saved_files, "disk_put", lambda *a, **k: None)
        register._LIVE_CACHE.clear()
        assert client.post(f"/api/parts/{pid}/tool-cost", json={"by": "Amit"}).status_code in (200, 201)
    register._LIVE_CACHE.clear()
    stored, stages = names()
    b = stage_parts.kept(pid)
    assert len(stored) == len(stages) == 5 and stages == [d["key"] for d in register.tool_trace(pid)["dies"]]
    assert "made with 5 dies" in b["dies_note"] and "today's rules give 3 dies" in b["dies_note"] and register.dies_note(pid) == b["dies_note"]
    assert client.post(f"/api/parts/{pid}/tool-cost", json={"by": "Amit"}).status_code in (200, 201)
    stored, stages = names()
    assert len(stored) == len(stages) == 3 and stage_parts.kept(pid)["dies_note"] == "" == register.dies_note(pid)


def test_the_bom_counts_collars_and_leaves_your_own_rule_alone():
    from backend.app import die_cost, mould_db
    plain, both = (register.sheet_tools_result(_part(ribbed_panel(holes=h), STAGE, f"FORMCOUNT{h}"))["features"] for h in (False, True))
    assert (plain["ribs"], plain["form_count"], both["ribs"], both["form_count"]) == (3, 3, 3, 5)
    assert plain["form_area"] == plain["rib_area"] and both["form_area"] > both["rib_area"] and both["form_len"] > both["rib_len"]
    d = mould_db.tables()
    rows = {r["element"]: r for r in d["bom_elements"] if r["element"] in die_cost.RIB_COUNT_OLD}
    rows["Rib forming punch"] |= die_cost.RIB_COUNT_OLD["Rib forming punch"]                    # as shipped before
    rows["Rib forming die insert"] |= {"quantity_rule": "op_form * ribs + 1"}                   # typed by the user
    mould_db.write(d)
    assert die_cost.seed_form_count() == {"changed": 1}
    rows = {r["element"]: r["quantity_rule"] for r in mould_db.tables()["bom_elements"] if r["element"] in die_cost.RIB_COUNT_OLD}
    assert rows == {"Rib forming punch": "op_form * form_count", "Rib forming die insert": "op_form * ribs + 1"}
