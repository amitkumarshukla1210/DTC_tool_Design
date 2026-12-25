"""The parallels of an FEA correction follow the die set. Real fault (25 Dec 2026): the correction was worked out on an 800 × 600 mm
set (tool cost of an older version), the tool cost made with it chose 600 × 450 mm, the parallels stayed where they were and the
shoe bent 1.33 mm instead of 0.37 mm."""
import pytest

from backend.app import die_support, register

from tests.test_bottom_shoe_fix import _sheet_part


def _state(pid, key):
    des = next(x for _, x in register.tool_designs(pid)[2] if x["key"] == key)
    pars = [c for c in des["components"] if c.name.startswith("Parallel ")]
    return des, die_support.shoe_of(des), pars


def _check(des, shoe, pars):
    """The parallels carry the shoe under the load, inside it and clear of its openings."""
    axis, length, across, block = die_support.blocked(shoe, 0.0)
    bands, k = des["support_bands"], 1 if axis == "x" else 0
    assert len(pars) == len(bands) >= 2
    for (a, b), c in zip(bands, pars):
        assert 0 <= a < b <= across and c.size[1 - k] == length
        assert c.locs[0][k] - shoe.locs[0][k] == pytest.approx(a)
        assert not any(a < hi - 1 and b > lo + 1 for lo, hi in block)
    lo, hi = die_support._load_band(des, shoe, axis)
    assert bands[0][0] <= lo and bands[-1][1] >= hi                # no load hangs past the outer parallels
    assert [c.no for c in des["components"] if c.kind != "ref"] == [f"{i:02d}" for i in range(1, sum(c.kind != "ref" for c in des["components"]) + 1)]


def _support(length, across, H):
    """A correction worked out on a die set of this size: both parallels near its far side."""
    return {"bands": [[across - 180, across - 130], [across - 70, across - 20]], "axis": "x", "shoe_mm": H + 10, "shoe_base_mm": H,
            "parallel_h_mm": 80.0, "length_mm": length, "span_mm": 60.0}


def test_stored_parallels_of_another_die_set_are_placed_again():
    pid = _sheet_part("SF1")
    des, shoe, _ = _state(pid, "blank")
    axis, length, across, _ = die_support.blocked(shoe, 0.0)
    H = shoe.size[2]
    register.update_part(pid, {"sheet_inputs": {"die_support": {"rev": 1, "dies": {"blank": _support(length + 200, across + 150, H)}, "history": []}}})
    des, shoe, pars = _state(pid, "blank")
    _check(des, shoe, pars)
    assert des["support_refit"]["length_mm"] == length and any("placed again" in n for n in des["notes"])
    assert shoe.size[2] == H + 10                                 # the thicker shoe stays


def test_the_correction_is_stored_and_costed_on_the_die_set_the_new_cost_chose(monkeypatch):
    pid = _sheet_part("SF2")
    des, shoe, _ = _state(pid, "blank")
    axis, length, across, _ = die_support.blocked(shoe, 0.0)
    H = shoe.size[2]
    real = die_support.propose
    sup = _support(length + 200, across + 150, H)
    monkeypatch.setattr(die_support, "propose", lambda *a, **k: {"dies": [{
        "key": "blank", "name": des["name"], "run_id": 1, "why": "x.", "support": sup, "before": {"shoe_mm": H, "span_mm": 480.0},
        "after": {"shoe_mm": H + 10, "parallels": 2, "span_mm": 60.0}}]})
    die_support.apply(pid)
    monkeypatch.setattr(die_support, "propose", real)
    cur = die_support.current(register.part_detail(pid, with_rm=False)["sheet_inputs"])
    kept = cur["dies"]["blank"]
    assert (cur["rev"], kept["length_mm"], kept["across_mm"], kept["shoe_mm"]) == (1, length, across, H + 10)
    des, shoe, pars = _state(pid, "blank")
    _check(des, shoe, pars)
    assert not des.get("support_refit")                           # stored right: nothing to place again
    assert "placed again" in cur["history"][-1]["dies"][0]["why"] and cur["history"][-1]["dies"][0]["after"]["parallels"] == len(pars)
    line = next(x for x in register.tool_trace(pid)["lines"] if x["die_key"] == "blank" and x["element"].startswith("Parallel"))
    assert line["quantity"] == len(pars)


def test_a_correction_that_fits_is_left_alone():
    pid = _sheet_part("SF3")
    des, shoe, _ = _state(pid, "blank")
    axis, length, across, block = die_support.blocked(shoe, die_support.rules()["shoe_support_gap_mm"])
    bands, span = die_support.place(across, block, die_support._load_band(des, shoe, axis), die_support.rules())
    H = shoe.size[2]
    register.update_part(pid, {"sheet_inputs": {"die_support": {"rev": 1, "history": [], "dies": {"blank": {
        "bands": [list(b) for b in bands], "axis": axis, "shoe_mm": H, "shoe_base_mm": H, "parallel_h_mm": 80.0, "length_mm": length, "span_mm": span}}}}})
    des, shoe, pars = _state(pid, "blank")
    _check(des, shoe, pars)
    assert not des.get("support_refit") and [tuple(b) for b in des["support_bands"]] == [tuple(b) for b in bands]
