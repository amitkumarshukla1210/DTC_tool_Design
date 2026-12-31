"""The mould of a cup on a foot, made from made-up photos on the Image to 3D.Step tab (31 Dec 2026). Two faults on the software side:
the mould design stopped with "Null TopoDS_Shape" when the slide was built, and the round, sloping inside of the foot was read as a
thread, so an unscrewing core was in the tool cost."""
import math

import cadquery as cq
import numpy as np
import pytest

from backend.app import mould_design, mould_features, register
from tests import test_image_to_3d as photo
from tests.test_curved_part_search import split
from tests.test_r6_side_actions import _comps, _cost, _placed, _ref
from tests.test_rm_cost import client, project


def imported(name, code, tmp_path):
    """Made-up photos -> 3D -> the normal import, as a user does it."""
    photos, form, process, *_ = photo.FOUR[name]
    job = photo._make(photos(), **(form | {"weight": 100, "name": name, "body": "hollow"})).json()
    f = tmp_path / "cup.step"
    cq.exporters.export(cq.Workplane(obj=photo._shape(job)), str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("cup.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project(code)["id"], "items": {m["root"]: {
        "material": "ABS", "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    return r.json()["part_ids"][0]


@pytest.mark.parametrize("name, code", [("cup without handle", "FOOT1"), ("cup with foot and handle", "FOOT2")])
def test_the_mould_of_a_footed_cup_is_designed_with_its_slides_and_no_thread(name, code, tmp_path):
    pid = imported(name, code, tmp_path)
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    slides = _comps(pid, "Slide ")
    assert len(slides) == 2                                              # the foot: two halves moving apart
    part = _ref(slides[0][1])
    for s, _ in slides:
        body = _placed(s)
        assert len(body.Solids()) == 1 and body.isValid()                # one block of steel, no loose piece
        assert body.intersect(part).Volume() < 5.0                       # it lies on the part, not in it
        assert abs(sum(q.Volume() for q in body.Solids()) - body.Volume()) < 1
    core = next(_placed(c) for c in slides[0][1]["components"] if c.name.startswith("Core insert"))
    bb, inside = part.BoundingBox(), cq.Vector(0, 0, 0)
    if "without" in name:                                                # the inside of the cup stays with the core insert
        inside = cq.Vector(bb.center.x + 0.3 * bb.xlen, bb.center.y, bb.zmin + 5)
        assert core.isInside(inside) if core.ShapeType() == "Solid" else any(q.isInside(inside) for q in core.Solids())
    cost = _cost(pid)
    assert not [k for k in cost if "nscrewing" in k] and not _comps(pid, "Unscrewing")       # the cup has no thread
    acts = register._found_actions(register.part_detail(pid, with_rm=False)["revisions"][0], "plastic")
    assert not acts.get("threads") and acts["slides"] == 2


def test_steel_that_does_not_join_is_never_taken_as_joined(monkeypatch):
    a, b = cq.Solid.makeBox(10, 10, 10), cq.Solid.makeBox(10, 10, 10, cq.Vector(5, 0, 0))
    assert mould_features.joined(a, b).Volume() == pytest.approx(1500)
    monkeypatch.setattr(cq.Shape, "fuse", lambda self, *o, **k: cq.Solid.makeBox(100, 100, 100))      # a wrong answer of the 3D kernel
    assert mould_features.joined(a, b).Volume() == pytest.approx(2000)   # both pieces, not the wrong block

    def fail(self, *o, **k):
        raise ValueError("Null TopoDS_Shape object")
    monkeypatch.setattr(cq.Shape, "fuse", fail)
    assert len(mould_features.joined(a, b).Solids()) == 2


def ring_of(shape, half="core"):
    return [p["ring"] for p in split(shape)["release"]["places"] if p["half"] == half and p["ring"]]


def test_round_sloping_faces_are_no_thread_and_threads_are_still_found():
    waist = cq.Workplane("XZ").lineTo(20, 0).threePointArc((12, 14), (20, 28)).lineTo(20, 50).lineTo(0, 50).close().revolve(
        360, (0, 0, 0), (0, 1, 0))
    rings = ring_of(cq.Workplane("XY").circle(24).extrude(53).cut(waist).val().Solids()[0])   # a waist inside: it locks the core
    assert rings and not any(r["helix"] for r in rings)
    a = np.linspace(0, 2 * math.pi, 400, endpoint=False)
    tilted = np.column_stack([20 * np.cos(a), 20 * np.sin(a), 10 + 3 * np.cos(a)])         # a groove that is not level: no thread
    assert not mould_design._ring(tilted, tilted)["helix"]
    for pitch, turns, starts, hand in ((4, 3, 1, 1), (2, 5, 1, 1), (4, 3, 1, -1), (3, 1.5, 2, 1), (3, 1.2, 3, 1)):
        th = np.linspace(0, 2 * math.pi * turns, int(90 * turns))
        p = np.vstack([np.column_stack([20 * np.cos(t := hand * th + 2 * math.pi * k / starts), 20 * np.sin(t),
                                        5 + pitch * starts * th / (2 * math.pi)]) for k in range(starts)])
        got = mould_design._ring(p, p)
        assert got["helix"], (pitch, turns, starts, hand)
