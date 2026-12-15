"""Stage 78c: the strength check (FEA) still runs when Gmsh makes too big a mesh or cannot mesh a part at all.

What the flow check found on a real 1000 t PP mould (TUBCOVER, 1 cavity): the B plate and the cavity insert "failed" and
the FEA page offered no correction, although nothing was over a limit - the check could not run on them:
- B plate (1000 x 1000 x 230, 7 mm ejector pin holes): 213,000+ elements even at 3,794 mm. Root cause: Gmsh carries the
  small element size of the holes across the whole face (Mesh.MeshSizeExtendFromBoundary). Fix: when a mesh is too big,
  first the same size with the fine size kept at the holes (52,740 elements at 43 mm), then coarser.
- Cavity insert: "Impossible to mesh periodic surface". Root cause: cutting the moulded part out of the block left an
  invalid sliver face; repair (ShapeFix, unify) and STL meshing also fail. Fix: the insert is checked built from flat
  layers holding only the steel found at both the top and bottom of each layer - less steel, so on the safe side.
Parts that meshed before are meshed exactly as before. Synthetic shapes only."""
import shutil

import cadquery as cq
import pytest

from backend.app import fea

needs_gmsh = pytest.mark.skipif(not fea.available()["gmsh"], reason="Gmsh is needed")
needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


def _plate():
    pts = [(-100, -100), (100, -100), (-100, 100), (100, 100)]
    return cq.Workplane("XY").box(300, 300, 40, centered=(True, True, False)).faces(">Z").workplane().pushPoints(pts).hole(5).val()


@needs_gmsh
def test_a_too_big_mesh_keeps_the_fine_size_at_the_holes_before_going_coarser():
    p = _plate()
    _, before, size = fea._mesh(p, 30, most=10 ** 7)          # as before: room enough, the old mesh (fine size spread)
    assert size == 30 and len(before) > 15000
    used = []
    _, elems, size = fea._mesh(p, 30, 0, used, most=15000)   # too big that way: same 30 mm, fine size kept at the holes
    assert size == 30 and len(elems) < 15000 and used


def _insert():
    """A cavity insert: block with a drafted pocket (walls narrower at the bottom)."""
    blk = cq.Workplane("XY").box(200, 160, 60, centered=(True, True, False))
    pocket = cq.Workplane("XY").workplane(offset=20).rect(100, 70).workplane(offset=41).rect(130, 100).loft()
    return blk.cut(pocket).val()


def test_the_layered_shape_never_has_more_steel_than_the_part():
    s = _insert()
    lay, note = fea._layered(s, 8)
    assert lay is not None and lay.isValid()
    assert 0.6 * s.Volume() < lay.Volume() < s.Volume()
    bb, lb = s.BoundingBox(), lay.BoundingBox()
    assert lb.zmin == pytest.approx(bb.zmin, abs=0.01) and lb.zmax == pytest.approx(bb.zmax, abs=0.01)
    assert "safe side" in note and "8 flat layers" in note


@needs_solver
def test_a_part_gmsh_cannot_mesh_is_checked_on_the_layered_shape(monkeypatch):
    """The insert as designed makes Gmsh fail (simulated: the real failing shape is a customer part); the check gives a
    result on the layered shape, with the note saying so, instead of 'failed'."""
    s = _insert()
    real = fea._mesh

    def mesh(shape, *a, **k):
        if abs(shape.Volume() - s.Volume()) < 1:
            raise fea.FeaError("Gmsh could not mesh the part (also with a finer mesh): Impossible to mesh periodic surface 370")
        return real(shape, *a, **k)
    monkeypatch.setattr(fea, "_mesh", mesh)
    R = fea.rules("plastic")
    with pytest.raises(fea.FeaError):
        fea.check_part(s, (200, 160, 60), 200000.0, (130, 100), None, R, "insert")
    # through run(): the solve step falls back to the layered shape
    from types import SimpleNamespace
    c = SimpleNamespace(no=1, name="Cavity insert", size=(200, 160, 60), shape=s)
    job = (None, c, 200000.0, "test", None, (130, 100), R, "insert", s, "", "k", None)
    res = fea._solve_one(job)
    assert not res.get("failed") and res["max_von_mises_mpa"] > 0
    assert "flat layers" in res["mesh_note"]


@needs_solver
def test_a_too_slow_mesher_first_keeps_the_fine_size_at_the_holes(monkeypatch):
    """Sample plastic_large, B plate: Gmsh took more than 5 minutes and the check went coarser with the fine size of the holes
    still carried across the faces, until it gave up ("run failed"). Now the first retry is the same size with the fine size
    kept at the holes; coarser only after that."""
    real, calls = fea._mesh, []

    def mesh(shape, size, start=0, used=None, most=250000, curv=12, coarsen=0, spread=1):
        calls.append((size, spread))
        if spread:
            raise fea.TooSlow("Gmsh took more than 5 minutes to mesh the part at 10 mm.", 0)
        return real(shape, size, start, used, most, curv, coarsen, spread)
    monkeypatch.setattr(fea, "_mesh", mesh)
    R = fea.rules("plastic")
    res = fea.check_part(_plate(), (300, 300, 40), 200000.0, (300, 300), 20.0, R, "B plate")
    assert calls[0] == (R["fea_mesh_mm"], 1) and calls[1] == (R["fea_mesh_mm"], 0)
    assert res["max_deflection_mm"] > 0 and res["mesh_mm"] == R["fea_mesh_mm"]
