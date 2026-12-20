"""R6 part 2: forging die self-check. The finisher impression is checked for undercut (a die half locked on the part), draft,
flash (thick enough, fits the gutter) and the parting plane at the largest section. A problem is a 'Designer review needed'
note, the toolmaker review row stays open and the release is blocked until a designer clears (waives) it.

The parts are TEST SHAPES made here (plain disc, disc with a groove round its side, double cone with 5° draft), plus the
shipped sample forged_flange.step."""

import math

import cadquery as cq
import pytest

from backend.app import forging_die, mould_db, tool_review
from backend.app.register import RegisterError
from backend.app.tool_design import Rules, _outline_at
from tests.test_rm_cost import SAMPLES, client, project

C45 = "C45 (EN8) forging steel"
ROW = "Every feature of the part has a tool element (design self-check)"
NEW_RULES = {"forge_undercut_min_mm2", "forge_draft_min_deg", "forge_draft_area_pct", "forge_flash_t_min_mm",
             "forge_gutter_fill_max_pct", "forge_parting_section_pct"}


def _forged(code, shape=None, tmp=None, file="forged_flange.step"):
    if shape is not None:
        path = tmp / f"{code}.step"
        cq.exporters.export(cq.Workplane().add(shape), str(path))
    else:
        path = SAMPLES / file
    with open(path, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (path.name, fh)}).json()
    p = project(code)
    r = client.post(f"/api/import/{m['token']}/commit", json={
        "project_id": p["id"], "items": {m["root"]: {"material": C45, "process": "forging_hot_closed", "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
    for k in ("rm-cost", "tool-cost", "piece-cost"):
        r = client.post(f"/api/parts/{pid}/{k}", json={})
        assert r.status_code == 200, (k, r.text)
    return pid


def _finisher(pid):
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    return {t["key"]: t for t in r.json()["tools"]}["finisher"]


def _review_notes(tool):
    return [n for n in tool["notes"] if n.startswith("Designer review needed")]


def _row(pid, key="finisher"):
    rv = client.get(f"/api/parts/{pid}/tool-review").json()
    t = next(t for t in rv["tools"] if t["key"] == key)
    return next(x for x in t["rows"] if x["item"] == ROW), rv


def _disc(groove=False):
    s = cq.Solid.makeCylinder(40, 40)
    if groove:      # a ring groove round the side, above the parting plane: the top die steel in it hooks the part
        s = s.cut(cq.Solid.makeCylinder(45, 5, cq.Vector(0, 0, 27)).cut(cq.Solid.makeCylinder(35, 5, cq.Vector(0, 0, 27))))
    return s


class _Cx:          # the design context the self-check reads: Design rules only (no cost numbers: no flash check)
    rules = Rules("forging")
    nodes = {}

    def v(self, name, default=0.0):
        return default


def test_rules_and_review_row_are_shipped():
    assert not any(forging_die.seed().values())
    rules = {r["parameter"]: r for r in mould_db.tables()["design_rules"] if r["part_type"] == "forging"}
    assert NEW_RULES <= set(rules) and all(rules[k]["is_example"] for k in NEW_RULES)
    assert tool_review.seed() == 0
    row = next(r for r in tool_review.rows_for("forging") if r["item"] == ROW)
    assert row["blocking"] and row["rule"] == "review_needed == 0"


def test_flange_sample_needs_draft_only_and_blocks_release_until_cleared():
    pid = _forged("FC1")
    fin = _finisher(pid)
    notes = _review_notes(fin)
    assert len(notes) == 1 and "draft" in notes[0] and "machined part" in notes[0], notes
    rv_row, rv = _row(pid)
    assert rv_row["status"] == "issue" and rv_row["blocks_release"] and not rv["can_release"]
    with pytest.raises(RegisterError, match="design self-check"):
        tool_review.check_release(pid)
    r = client.post(f"/api/parts/{pid}/tool-review", json={"tool": "finisher", "item": ROW, "status": "waived",
                                                           "comment": "Draft added by the die designer in CAD"})
    assert r.status_code == 200, r.text
    assert _row(pid)[1]["can_release"]
    tool_review.check_release(pid)                         # no longer raises


def test_flange_facts_undercut_flash_and_parting():
    from backend.app import register
    pid = _forged("FC2")
    des = next(d for _, d in register.tool_designs(pid)[2] if d["key"] == "finisher")
    f = des["self_check"]["facts"]
    assert f["undercut_top_mm2"] == 0 and f["undercut_bottom_mm2"] == 0
    assert f["parting_section_mm2"] >= 0.95 * f["largest_section_mm2"]
    assert f["flash_t_mm"] >= 0.8 and f["flash_in_gutter_cm3"] <= 0.8 * f["gutter_cm3"]
    assert f["low_draft_mm2"] == pytest.approx(f["wall_mm2"])          # machined model: every side wall is straight


def test_groove_round_the_side_is_an_undercut(tmp_path):
    pid = _forged("FC3", _disc(groove=True), tmp_path)
    notes = _review_notes(_finisher(pid))
    under = [n for n in notes if "undercut" in n]
    assert len(under) == 1 and "lock the top die" in under[0], notes
    assert _row(pid)[0]["blocks_release"]


def test_plain_disc_has_no_undercut_and_a_full_gutter_is_said(tmp_path):
    from backend.app import register
    pid = _forged("FC4", _disc(), tmp_path)
    notes = _review_notes(_finisher(pid))
    assert not [n for n in notes if "undercut" in n or "parting plane" in n]
    des = next(d for _, d in register.tool_designs(pid)[2] if d["key"] == "finisher")
    f = des["self_check"]["facts"]
    full = f["flash_in_gutter_cm3"] > 0.8 * f["gutter_cm3"]
    assert full == any("gutter" in n for n in notes)


def test_drafted_forging_passes_and_parting_off_the_largest_section_is_said():
    t = math.tan(math.radians(5))
    dbl = cq.Solid.makeCone(40, 40 - 20 * t, 20).fuse(cq.Solid.makeCone(40 - 15 * t, 40, 15, cq.Vector(0, 0, -15))).clean()
    r = forging_die.self_check(_Cx(), dbl, _outline_at(dbl, -0.6), False, 0, False)
    assert r["issues"] == [] and r["facts"]["low_draft_mm2"] == 0
    off = cq.Solid.makeCylinder(40, 20, cq.Vector(0, 0, 5)).fuse(cq.Solid.makeCylinder(25, 20, cq.Vector(0, 0, -15)))
    r = forging_die.self_check(_Cx(), off, _outline_at(off, -0.6), False, 0, False)
    assert any("parting plane cuts" in x for x in r["issues"]) and any("lock the top die" in x for x in r["issues"])
