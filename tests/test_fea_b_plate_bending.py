"""Stage 80 R5, owner's decision 19 Dec 2026 "Bending only" for the B plate.

What the flow check found (sample diecast_low, after Fix mould design with jet coolers): the B plate failed on 0.051 mm against
the 0.05 mm limit. Measured on that plate (real FEA, 166,831 nodes): the pocket floor under the core insert moved 0.051 mm,
but taking out its even squeeze and tilt left 0.018 mm of bending; the bottom face moved 0.002 mm and the movement grew
steadily from the bottom (0.001 mm) to the floor (0.051 mm) - the plate squeezed by the 126 t on the insert outline. Root cause:
the B plate was checked on its largest movement, which a thicker B plate makes larger (140 → 160 → 200 mm: 0.0445 → 0.0488
→ 0.0552 mm), so Fix until pass made it thicker twice, then picked a bigger mould base (+135 %) and stopped at the cost
ceiling. Now the B plate is checked like the inserts (stage 78c): bending only; the total movement is still shown; the
stress check and the bottom shoe of a die are unchanged."""
import shutil

import cadquery as cq
import pytest

from backend.app import fea

needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


@needs_solver
def test_thick_b_plate_is_checked_on_bending_and_a_thicker_one_does_not_get_worse():
    R = dict(fea.rules("die_casting"), fea_mesh_mm=25.0)
    res = {}
    for h in (140.0, 200.0):
        plate = cq.Workplane("XY").box(400, 300, h, centered=(True, True, False)).val()
        out = fea._check_part(plate, (400, 300, h), 1.24e6, (120, 80), 60.0, dict(R, _bending_only=True), "B plate")
        old = fea._check_part(plate, (400, 300, h), 1.24e6, (120, 80), 60.0, R, "B plate")
        assert out["deflection_is"] == fea.BENDING_B_PLATE and old["deflection_is"] == "largest movement"
        assert out["total_movement_mm"] == pytest.approx(old["max_deflection_mm"], rel=1e-6)   # the total is still shown
        assert out["max_deflection_mm"] < out["total_movement_mm"]
        assert out["max_von_mises_mpa"] == pytest.approx(old["max_von_mises_mpa"], rel=1e-6)    # stress unchanged
        res[h] = out
    # a thicker B plate bends less: 'B plate made thicker' helps the check now
    assert res[200.0]["max_deflection_mm"] < res[140.0]["max_deflection_mm"]


def test_only_the_mould_b_plate_gets_bending_only(monkeypatch):
    """make_jobs marks the B plate of a mould, not the inserts (held: bending already) and not a die's bottom shoe."""
    from backend.app.tool_design import Comp
    box = cq.Workplane("XY").box(100, 100, 40).val()
    comps = [Comp(n, box, [(0, 0, 0)]) for n in ("B plate (core side)", "Core insert", "Spacer block")]
    ref = Comp("part", box, [(0, 0, 0)], kind="ref")
    des = {"name": "Mould", "key": "mould", "part_type": "die_casting", "components": comps + [ref]}
    monkeypatch.setattr(fea, "_basis", lambda part_id, tr, rev: {})
    monkeypatch.setattr(fea, "_force_n", lambda tr, des, basis: (1e6, "test"))
    monkeypatch.setattr(fea, "_split", lambda tr, des, basis, R, force, source: (None, source))
    monkeypatch.setattr(fea, "targets", lambda des, pt: [c for c in des["components"] if c.name != "Spacer block" and c.kind != "ref"])
    monkeypatch.setattr(fea, "_fea_shape", lambda c, m, nets=None: (c.shape, ""))
    jobs = fea.make_jobs(1, {"part_code": "T"}, {"rev": "A"}, [(1, des)], {"part_type": "die_casting"})
    flags = {j[1].name: bool(j[6].get("_bending_only")) for j in jobs}
    assert flags == {"B plate (core side)": True, "Core insert": False}
    shoe = dict(des, part_type="sheet_metal", components=[Comp("Bottom shoe (die set)", box, [(0, 0, 0)]), ref])
    monkeypatch.setattr(fea, "targets", lambda des, pt: [c for c in des["components"] if c.kind != "ref"])
    jobs = fea.make_jobs(1, {"part_code": "T"}, {"rev": "A"}, [(1, shoe)], {"part_type": "sheet_metal"})
    assert not jobs[0][6].get("_bending_only")
