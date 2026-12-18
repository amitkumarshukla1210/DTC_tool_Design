"""Stage 78c, owner's decision "Real split" (FEA load of a mould).

Root cause (flow check, sample diecast_low, 1 cavity on a 250 t machine): the FEA put the FULL machine force (250 t) on the
part outline only (120 x 80 mm, about 252 MPa). The plate was squeezed through its thickness, so a thicker B plate moved
MORE (0.080 -> 0.093 -> 0.096 mm) and "Fix until pass" could never pass; the core insert showed 733 MPa.
In a real mould the melt pushes only inside the part outline, with the clamp force the flow simulation needs; the rest of the
machine force goes through the touching parting faces of the two mould halves.
Now:
  - inside the outline: Simulation 2 clamp force (else the tool cost clamp force) x fea_melt_load_factor (master data, 1.2
    EXAMPLE) / cavities, at most the machine force - on the inserts and on the B plate
  - the rest of the machine force: spread over the whole parting face of the B plate
  - press tools and forging dies: unchanged (the whole press force on the outline)."""
import shutil

import cadquery as cq
import pytest

from backend.app import fea, mould_db, register
from tests.test_process_basis_shot import _cover, _sim2, client

needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")
G = 9806.65


class _C:
    def __init__(self, name):
        self.name = name


def test_the_melt_load_factor_is_in_master_data_for_every_part_type():
    rows = {(r["part_type"], r["parameter"]): r for r in mould_db.tables()["design_rules"]}
    for pt in fea.PART_TYPES:
        r = rows[(pt, "fea_melt_load_factor")]
        assert float(r["value"]) == 1.2 and r["is_example"]
        assert fea.rules(pt)["fea_melt_load_factor"] == 1.2


def test_split_outline_is_the_simulation_2_clamp_times_the_factor_and_the_rest_goes_on_the_b_plate():
    R = fea.rules("die_casting")
    tr = {"part_type": "die_casting", "cavities": 1, "trial": {"force_t": 180.0}}
    basis = {"clamp_t": 100.0, "machine": {"tonnage_t": 250.0, "why": "chosen"}}
    force, src = fea._force_n(tr, {"key": "mould", "name": "Mould"}, basis)
    assert force == pytest.approx(250 * G)                              # the machine force stays the total
    outline, text = fea._split(tr, {"key": "mould"}, basis, R, force, src)
    assert outline == pytest.approx(100 * 1.2 * G)                      # Simulation 2 clamp x 1.2
    assert "Simulation 2 clamp force" in text and "fea_melt_load_factor" in text and "130.0 t" in text
    Rk = dict(R, _outline_n=outline)
    assert fea._parts_of(_C("Core insert"), force, Rk) == (outline, 0.0)                       # inserts: the melt only
    o, f = fea._parts_of(_C("B plate (core side)"), force, Rk)
    assert o == pytest.approx(outline) and o + f == pytest.approx(force)                         # B plate: all of it
    # 2 cavities: per cavity
    o2, _ = fea._split(dict(tr, cavities=2), {"key": "mould"}, basis, R, force / 2, src)
    assert o2 == pytest.approx(100 * 1.2 * G / 2)
    # provisional (no Simulation 2): the tool cost clamp force; never more than the machine force
    o3, t3 = fea._split(tr, {"key": "mould"}, dict(basis, clamp_t=None), R, force, src)
    assert o3 == pytest.approx(180 * 1.2 * G) and "tool cost clamp force" in t3
    o4, _ = fea._split(dict(tr, trial={"force_t": 400.0}), {"key": "mould"}, dict(basis, clamp_t=None), R, force, src)
    assert o4 == pytest.approx(force)


def test_press_tools_forging_and_no_machine_are_not_split():
    R = fea.rules("sheet_metal")
    basis = {"clamp_t": None, "machine": {"tonnage_t": 200.0}}
    assert fea._split({"part_type": "sheet_metal", "dies": [{"key": "d"}]}, {"key": "d"}, basis, R, 1.0, "s") == (None, "s")
    assert fea._split({"part_type": "forging"}, {"key": "d"}, basis, fea.rules("forging"), 1.0, "s") == (None, "s")
    assert fea._split({"part_type": "plastic", "trial": {"force_t": 50}}, {"key": "m"}, {"machine": None},
                      fea.rules("plastic"), 1.0, "s") == (None, "s")
    assert fea._parts_of(_C("B plate"), 5.0, dict(R, _outline_n=None)) == (5.0, 0.0)


@needs_solver
def test_with_the_split_a_thicker_b_plate_moves_less():
    """The diecast_low case on a B plate on two spacer-block strips: 250 t, part outline 120 x 80 mm, melt 100 t x 1.2."""
    R = dict(fea.rules("die_casting"), fea_mesh_mm=12.0)
    total, outline = 250 * G, 120 * G
    res = {}
    for h in (60.0, 90.0):
        plate = cq.Workplane("XY").box(400, 300, h, centered=(True, True, False)).val()
        res[h] = fea.check_part(plate, (400, 300, h), outline, (120, 80), 60.0, R, f"B plate {h:g}", total - outline)
    for h, r in res.items():
        assert r["force_n"] == pytest.approx(total, rel=1e-6) and r["outline_force_n"] == pytest.approx(outline, rel=1e-6)
        assert r["face_force_n"] == pytest.approx(total - outline, rel=1e-6)
        assert r["face_pressure_mpa"] == pytest.approx((total - outline) / (400 * 300), rel=0.02)   # the whole face
        assert r["pressure_mpa"] == pytest.approx(outline / (120 * 80), rel=0.05)   # about 122.6 MPa (mesh faces), not 255
    assert res[90.0]["max_deflection_mm"] < res[60.0]["max_deflection_mm"]                         # thicker = stiffer


@needs_solver
def test_end_to_end_die_casting_fea_runs_on_the_split_and_stays_up_to_date():
    pid = _cover("RS1", "Aluminium ADC12 / A383", "die_casting")
    _sim2(pid)
    assert client.put(f"/api/parts/{pid}/machine", json={"spec": {"machine_id": "HPDC-400"}}).status_code == 200
    t = register.tool_trace(pid)
    basis = fea._basis(pid, t, register.tool_designs(pid)[1])
    assert basis["clamp_t"] and basis["machine"]["tonnage_t"] == 400
    out = fea.run(pid)
    assert out["runs"] and not out["failed"]
    want_outline = min(400 * G, basis["clamp_t"] * 1.2 * G)
    for r in out["runs"]:
        assert "Split: inside the part outline the melt load" in r["load_source"] and "fea_melt_load_factor" in r["load_source"]
        assert r["outline_force_n"] == pytest.approx(want_outline, rel=1e-3)
        if r["name"].lower().startswith("b plate"):
            assert r["face_force_n"] == pytest.approx(400 * G - want_outline, rel=1e-3)
            assert r["force_n"] == pytest.approx(400 * G, rel=1e-3)
        else:
            assert r["face_force_n"] == 0 and r["force_n"] == pytest.approx(want_outline, rel=1e-3)
    s = fea.summary(pid)
    assert all(not p["out_of_date"] for tool in s["tools"] for p in tool["parts"])
