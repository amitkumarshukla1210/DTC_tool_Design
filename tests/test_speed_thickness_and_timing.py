"""Speed work: (1) every job step writes its seconds to a timing log; (2) the wall-thickness ray casting walks all rays
together (numpy, CuPy on a GPU when there is one) instead of one ray at a time in Python - with exactly the same numbers
and the same faces hit as before. Results must not change: the old loop is kept and compared here.

Why it was slow: simulation.thickness_hits walked a 3D grid one ray at a time in a Python loop (a few thousand to tens of
thousands of rays per part, each stepping through up to ~300 cells), and it is called up to 9 times per simulation."""
import json

import cadquery as cq
import numpy as np
import pytest

from backend.app import simulation, timing


def _mesh(shape, tol=0.02, ang=0.1):
    v, t = shape.tessellate(tol, ang)
    tri = np.array([p.toTuple() for p in v])[np.array(t)]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    return tri, n / np.linalg.norm(n, axis=1)[:, None]


def _same(a, b):
    assert np.array_equal(a[0], b[0], equal_nan=True), float(np.nanmax(np.abs(a[0] - b[0])))
    assert np.array_equal(a[1], b[1])


@pytest.fixture(scope="module")
def cover():
    """A moulded cover: filleted shell 2.5 mm, three bosses (curved faces, thin and thick walls)."""
    s = (cq.Workplane("XY").box(200, 140, 50).edges("|Z").fillet(20).faces(">Z").shell(-2.5)
         .faces("<Z").workplane().pushPoints([(-50, 0), (50, 0), (0, 30)]).circle(8).extrude(-40).val())
    return _mesh(s)


def test_batched_ray_casting_gives_exactly_the_old_numbers(cover):
    tri, n = cover
    idx = np.arange(len(tri))
    _same(simulation._thickness_hits_loop(tri, n, idx, 0.01), simulation.thickness_hits(tri, n, idx, 0.01))
    sub = idx[::7]                                                         # a sample of faces, as the simulation takes
    _same(simulation._thickness_hits_loop(tri, n, sub, 0.0), simulation.thickness_hits(tri, n, sub, 0.0))


def test_other_directions_and_start_points_match_too(cover):
    """rim_corrected() and thick_width_ratio() cast tilted rays from other points."""
    tri, n = cover
    idx = np.arange(0, len(tri), 3)
    rng = np.random.default_rng(7)
    dirs = rng.normal(size=(len(idx), 3))
    dirs /= np.linalg.norm(dirs, axis=1)[:, None]
    origins = tri[idx].mean(axis=1) - n[idx] * 1.0
    _same(simulation._thickness_hits_loop(tri, n, idx, 0.0, dirs, origins), simulation.thickness_hits(tri, n, idx, 0.0, dirs, origins))
    axis = np.zeros_like(dirs)
    axis[:, 2] = 1.0                                                       # rays along a grid axis (parallel to 2 axes)
    _same(simulation._thickness_hits_loop(tri, n, idx, 0.0, axis), simulation.thickness_hits(tri, n, idx, 0.0, axis))
    _same(simulation._thickness_hits_loop(tri, n, idx, 0.0, -axis, origins), simulation.thickness_hits(tri, n, idx, 0.0, -axis, origins))


def test_very_large_triangles_and_small_batches_match(monkeypatch):
    """A plate whose big faces cover more than 512 grid cells (the 'oversized' list) and rays split into small batches."""
    plate = cq.Workplane("XY").box(400, 400, 3).faces(">Z").workplane().pushPoints([(-100, -100), (120, 80)]).hole(30).val()
    tri, n = _mesh(plate, 0.1, 0.3)
    idx = np.arange(len(tri))
    assert len(simulation._triangle_grid(tri)["oversized"])
    monkeypatch.setattr(simulation, "RAY_CHUNK", 5)
    _same(simulation._thickness_hits_loop(tri, n, idx, 0.01), simulation.thickness_hits(tri, n, idx, 0.01))
    assert simulation.thickness_hits(tri, n, np.array([], int), 0.0)[0].shape == (0,)


def test_the_cpu_is_used_without_a_gpu_and_can_be_forced(monkeypatch):
    assert simulation.engine() in ("cpu", "gpu")
    monkeypatch.setenv("DTC_GPU", "0")
    monkeypatch.setattr(simulation, "_XP", [])
    assert simulation.engine() == "cpu"
    monkeypatch.setattr(simulation, "_XP", [])


def test_each_step_writes_its_seconds(tmp_path, monkeypatch, cover):
    log = tmp_path / "timing.jsonl"
    monkeypatch.setenv("DTC_TIMING_LOG", str(log))
    monkeypatch.setenv("DTC_TIMING", "1")
    tri, n = cover
    simulation.thickness_hits(tri, n, np.arange(50), 0.0)
    with timing.step("FEA (all tool parts)", part_id=7):
        pass
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert [r["step"] for r in rows] == ["Wall thickness (ray casting)", "FEA (all tool parts)"]
    assert rows[0]["rays"] == 50 and rows[0]["engine"] in ("cpu", "gpu") and rows[0]["seconds"] >= 0 and rows[1]["part_id"] == 7
    monkeypatch.setenv("DTC_TIMING", "0")                                  # switched off: nothing written
    with timing.step("x"):
        pass
    assert len(log.read_text().splitlines()) == 2
