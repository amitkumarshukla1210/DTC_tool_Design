"""Separate die buttons in fin dies (owner's request, 30 Dec 2026, Step 3). Made-up fin; every test does what a user does."""
import io
import math

import pytest
from pypdf import PdfReader

from backend.app import fin_buttons, fin_die_draw, fin_fea, fin_part
from tests.test_die_buttons import block, press
from tests.test_fin_part import client, fin_part_id


def cost(pid):
    return client.get(f"/api/parts/{pid}").json()["tool_cost_inr"]


def test_from_the_spec_to_the_cost_and_back():
    pid, _ = fin_part_id("FIN-B1")
    client.post(f"/api/parts/{pid}/piece-cost", json={})
    before, b = cost(pid), block(pid)
    assert b["ready"] and b["type"] == "fin" and not b["used"] and b["inserts"]
    holes = 66 * 4
    assert all(r["pcs"] == holes for r in b["inserts"]) and {r["half"].split(" ", 2)[2] for r in b["inserts"]} >= {"Draw 1", "Reflare"}
    by_id = {r["id"]: r for r in b["inserts"]}
    assert all((by_id[r["kind"]]["w"], by_id[r["kind"]]["shank_text"]) == (r["w"], r["shank_text"]) for r in b["inserts"])      # "same as" names a button of that size
    m = b["money"]
    assert m["tool_now_inr"] == pytest.approx(before) and m["tool_add_inr"] > 0 and m["part_new_inr"] > m["part_now_inr"] > 0
    assert 0 < m["repair_separate_inr"] < m["repair_solid_inr"]
    press(pid, "use")
    assert cost(pid) == pytest.approx(m["tool_new_inr"])
    des = fin_part.design(pid)
    new = [p for p in des["parts"] if p["name"].startswith("Separate die button")]
    assert sum(p["qty"] for p in new) == sum(r["pcs"] for r in b["inserts"]) and all(p["material"] and p["hardness"] for p in new)
    assert len({p["drawing"] for p in des["parts"]}) == len(des["parts"])
    tr = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    line = {x["element"]: x for x in tr["lines"]}
    assert line[f"{fin_buttons.BUTTON} (separate inserts)"]["quantity"] == sum(p["qty"] for p in new)
    assert line["Spare die button (separate inserts)"]["quantity"] == b["spares"] > 0
    press(pid, "undo")
    assert cost(pid) == pytest.approx(before) and not block(pid)["used"]


def test_3d_drawings_and_the_strength_check():
    pid, _ = fin_part_id("FIN-B2")
    old = fin_fea.part_hash(pid, fin_part.design(pid)["spec"])
    assert client.get(f"/api/parts/{pid}/separate-inserts/view.html").status_code == 200
    press(pid, "use")
    des = fin_part.design(pid)
    assert fin_fea.part_hash(pid, des["spec"]) != old                      # a strength check of the solid plates is out of date
    st = next(s for s in des["stations"] if s["kind"] == "draw")
    r = next(x for x in des["buttons"] if x["station"] == st["no"])
    plate, buttons = fin_buttons.bodies(des, st, 0.0)
    dd = des["dims"]
    hole = math.pi * r["w"] ** 2 / 4 * dd["subdie_h"] * r["pcs"]
    assert plate.Volume() + buttons.Volume() + hole == pytest.approx((dd["station_len"] - 1) * dd["die_w"] * dd["subdie_h"], rel=1e-5)
    assert plate.isValid() and len(buttons.Solids()) == r["pcs"]
    names = [x["name"] for x in fin_die_draw.solids(des)]
    assert sum(n.startswith("Separate die buttons") for n in names) == len(des["buttons"])
    pdf = client.get(f"/api/parts/{pid}/fin-design/drawings.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    sheet = PdfReader(io.BytesIO(pdf.content)).pages[-1].extract_text()
    assert "Separate die button" in sheet and "Ø9.50 m5" in sheet and "Opening Ø5.21 through" in sheet      # the hole is drawn, the fit is the one of the note


def test_holes_too_close_stay_in_the_plate_with_the_reason():
    R = {"ins_button_wall_mm": 2.0, "ins_wall_mm": 1.5, "ins_shoulder_mm": 0.5}
    at = lambda pitch: [(20 + pitch * i, 20 + pitch * j, 5) for i in range(4) for j in range(4)]
    assert fin_buttons.size(5.01, R) == 9.5
    assert "apart" in fin_buttons.room(at(10), 9.5, 200, 200, R)
    assert fin_buttons.room(at(11), 9.5, 200, 200, R) == ""
    assert "edge" in fin_buttons.room([(5, 20, 5), (30, 20, 5)], 9.5, 200, 200, R)


def test_changed_fin_inputs_take_the_buttons_out_and_say_so():
    pid, _ = fin_part_id("FIN-B3")
    press(pid, "use")
    assert block(pid)["used"]
    r = client.put(f"/api/parts/{pid}/fin", json={"pattern": "louver"})
    assert r.status_code == 200, r.text
    b = block(pid)
    assert not b["used"] and b["used_old"]


def test_the_block_on_the_page():
    from tests.test_fea_decisions import _browser
    pid, _ = fin_part_id("FIN-B4")
    _browser("step3_inserts_check.js", pid, "fin")
