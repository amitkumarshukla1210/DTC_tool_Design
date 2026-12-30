"""Stage 78c: the strength check (FEA) still runs when Gmsh makes too big a mesh or cannot mesh a part at all.

What the flow check found on a real 1000 t PP mould (TUBCOVER, 1 cavity): the B plate and the cavity insert "failed" and
the FEA page offered no correction, although nothing was over a limit - the check could not run on them:
- B plate (1000 x 1000 x 230, 7 mm ejector pin holes): 213,000+ elements even at 3,794 mm. Root cause: Gmsh carries the
  small element size of the holes across the whole face (Mesh.MeshSizeExtendFromBoundary). Fix: when a mesh is too big,
  first the same size with the fine size kept at the holes (52,740 elements at 43 mm), then coarser.
- Cavity insert: "Impossible to mesh periodic surface". Root cause: cutting the moulded part out of the block left an
  invalid sliver face; repair (ShapeFix, unify) and STL meshing also fail. Fix: the insert is checked built from flat
  layers holding only the steel found at both the top and bottom of each layer - less steel; it bends more, its peak stress can be lower.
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
    assert "8 flat layers" in note and note.endswith(fea.LAYER_NOTE) and "safe side" not in note


def test_a_result_stored_before_does_not_say_safe_side_any_more():
    """30 Dec 2026: 181 MPa on the flat layers, 294 MPa on the exact core insert: the stress of the simplified model is not on the safe side."""
    from sqlalchemy import insert
    from backend.app import projects_db as db
    from tests.test_fea_decisions import _tool
    pid = _tool("FLN")
    old = ("Gmsh could not mesh this part as designed, so it was checked built from 8 flat layers, each with only the steel found at both its top "
           "and bottom (95 % of the steel): weaker than the real part, so the result is on the safe side. 2 flat elements left out.")
    res = {"ok": True, "max_von_mises_mpa": 180.6, "mesh_note": old}
    with db.engine().begin() as conn:
        conn.execute(insert(db.tool_fea_runs).values(part_id=pid, rev="A", tool_key="mould", item="09", name="Core insert", result=res, by="x"))
    r = fea.latest(pid)[("mould", "09")]
    assert r["ok"] is True and r["max_von_mises_mpa"] == 180.6                      # only the words change
    assert "safe side" not in r["mesh_note"] and fea.LAYER_NOTE in r["mesh_note"] and r["mesh_note"].endswith("2 flat elements left out.")
    webs = "24 openings were taken as 1 larger opening(s): so the result is on the safe side; the webs"      # another note: not touched
    assert fea._true_note({"mesh_note": webs}) == {"mesh_note": webs}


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


# Stage 78c, real EPS packaging part (PKDGR001, steam chest mould): the strength check of the cavity insert never ended
# (flow check: "FEA job running" after 30 min, the output pack "no answer within 60 min"). Two causes:
# 1. Gmsh left 1,862 tetrahedra with all four corners on the flat parting face - no volume - and CalculiX refused the mesh
#    ("nonpositive jacobian"). Fix: flat elements are left out; they hold no steel, so the result is the same.
# 2. On that refusal the next, finer Gmsh attempt was too big and was meshed coarser starting again from the first attempt, so
#    the following try went back to an attempt already refused: 1, 2, 1, 2, ... for ever. Fix: always onward to the next one.

def _box_mesh():
    return fea._mesh(cq.Workplane("XY").box(120, 80, 30, centered=(True, True, False)).val(), 15, most=10 ** 7)


@needs_gmsh
def test_flat_elements_are_left_out_with_the_nodes_only_they_use():
    nodes, elems, _ = _box_mesh()
    n0, e0 = len(nodes), len(elems)
    # a flat element on the bottom face: four corners at z = 0, its six mid-side nodes of its own
    flat_corners = [i for i, p in nodes.items() if abs(p[2]) < 1e-9][:4]
    top = max(nodes) + 1
    extra = {top + k: (nodes[flat_corners[0]][0] + k, nodes[flat_corners[0]][1], 0.0) for k in range(6)}
    elems2 = elems + [(max(e for e, _ in elems) + 1, flat_corners + list(extra))]
    nodes2, kept, flat = fea._drop_flat(nodes | extra, elems2)
    assert flat == 1 and len(kept) == e0 and len(nodes2) == n0         # the element and its own six nodes are gone
    assert fea._drop_flat(nodes, elems) == (nodes, elems, 0)             # a good mesh is left exactly as it is


@needs_solver
def test_a_mesh_with_flat_elements_is_solved_and_gives_the_same_result(monkeypatch):
    nodes, elems, size = _box_mesh()
    flat_corners = [i for i, p in nodes.items() if abs(p[2]) < 1e-9][:4]
    top = max(nodes) + 1
    extra = {top + k: (nodes[flat_corners[0]][0] + 0.5 * k, nodes[flat_corners[0]][1], 0.0) for k in range(6)}
    bad = (nodes | extra, elems + [(max(e for e, _ in elems) + 1, flat_corners + list(extra))], size)
    R = dict(fea.rules("plastic"), fea_mesh_mm=15.0)
    shape = cq.Workplane("XY").box(120, 80, 30, centered=(True, True, False)).val()
    monkeypatch.setattr(fea, "_mesh", lambda *a, **k: (nodes, elems, size))
    good = fea._check_part(shape, (120, 80, 30), 20000.0, (100, 60), None, R, "good")
    monkeypatch.setattr(fea, "_mesh", lambda *a, **k: bad)
    out = fea._check_part(shape, (120, 80, 30), 20000.0, (100, 60), None, R, "with a flat element")
    assert out["flat_dropped"] == 1 and "flat elements" in out["mesh_note"]
    assert (out["max_deflection_mm"], out["max_von_mises_mpa"]) == (good["max_deflection_mm"], good["max_von_mises_mpa"])


def test_a_refused_mesh_always_goes_on_to_the_next_attempt_and_the_check_ends(monkeypatch):
    starts = []

    def refused(shape, size, force_n, patch, strip, R, title="", start=0, used=None):
        starts.append(start)
        used.append(0 if start >= 2 else start)     # a finer attempt too big: meshed coarser from the first attempt again
        raise fea.FeaError("CalculiX stopped: *ERROR in e_c3d: nonpositive jacobian")
    monkeypatch.setattr(fea, "_check_part", refused)
    with pytest.raises(fea.FeaError, match="also with every finer mesh"):
        fea.check_part(None, (1, 1, 1), 1.0, (1, 1), None, fea.rules("eps"), "x")
    assert starts == sorted(set(starts)) and len(starts) <= len(fea.ATTEMPTS)     # never back, never more than the attempts
