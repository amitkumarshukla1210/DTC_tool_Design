"""Owner's report 30 Dec 2026: the output pack stood at 33 % for a day, on the PC and on the GPU engine alike.

33 % is where the pack makes "List for CAD: part problems". On a part with many ribs, one inside corner that cannot take the radius
made the software round the corners one by one and look through the whole part again before each: hours on a large part, no end in
sight, and Stop only worked between two outputs. Behind it waited a second fault: inside a pack's own process the flow simulation,
the video and the FEA could not start at all ("daemonic processes are not allowed to have children").
Made-up parts only."""
import threading
import time

import cadquery as cq
import numpy as np
import pytest

from backend.app import output_pack, part_correct as pc
from tests.test_pack_own_process import _pack, held_line  # noqa: F401  (fixture)


def _ribbed(gap=0.3):
    """A 2.5 mm cover with 2 x 2 crossing ribs, posts against them and two pads `gap` mm apart (no room for a radius there)."""
    L, W, H, t = 90, 90, 30, 2.5
    b = cq.Workplane("XY").box(L, W, H, centered=(True, True, False)).faces("<Z").shell(-t)
    for i in (1, 2):
        b = b.union(cq.Workplane("XY", origin=(-L / 2 + i * L / 3, 0, H - t - 12)).box(1.5, W - 2 * t, 12, centered=(True, True, False)))
        b = b.union(cq.Workplane("XY", origin=(0, -W / 2 + i * W / 3, H - t - 8)).box(L - 2 * t, 1.5, 8, centered=(True, True, False)))
        b = b.union(cq.Workplane("XY", origin=(-L / 2 + i * L / 3 + 0.9, -W / 2 + W / 3, H - t - 20)).circle(3).extrude(20))
    for x in (-5, -5 + 4 + gap):
        b = b.union(cq.Workplane("XY", origin=(x, 0, H - t - 5)).box(4, 3, 5, centered=(True, True, False)))
    return pc.solid(b.val())


def test_one_corner_without_room_does_not_make_the_others_wait():
    s = _ribbed()
    n = len(pc.sharp_edges(s, 20))
    assert n > 100
    with pytest.raises(Exception):                      # all at once is refused by the 3D engine: the slow way was taken
        s.fillet(0.6, pc.sharp_edges(s, 20))
    t0 = time.time()
    new, done, left = pc.fix_fillets(s, 0.6, 20)
    assert time.time() - t0 < 40                        # before: minutes here, hours on a large part
    assert new.isValid() and done >= 0.7 * n and left > 0
    assert left == len(pc.sharp_edges(new, 20))         # what is said to be left is what is left


def test_the_time_limit_puts_the_rest_on_the_list_for_cad(monkeypatch):
    s = _ribbed()
    items = [i for i in pc.find(s, {"part_type": "plastic", "wall": 2.5, "opening": (0, 0, 1), "sink_ratio": 1.25,
                                    "thin_ratio": 0.5}) if i["fixable"]]
    assert {"core", "fillet"} <= {i["kind"] for i in items}
    monkeypatch.setattr(pc, "param", lambda pt, k, real=pc.param: 0.0 if k == "fix_time_max_s" else real(pt, k))
    new, done, cad = pc.apply(s, items, {i["id"] for i in items}, {"part_type": "plastic", "wall": 2.5})
    assert not done and len(cad) == len(items) and all("time limit" in c["why_not"] for c in cad)


def test_the_faster_checks_find_the_same_as_before():
    s = _ribbed()
    pts = [pc._v(f.Center()) + k * np.ones(3) for f in s.Faces() for k in (-1.0, -0.05, 0.0, 0.05, 1.0)]
    assert [pc._inside(s, p) for p in pts] == [bool(s.isInside(cq.Vector(*map(float, p)), 1e-4)) for p in pts]
    for f in s.Faces():                                 # the depth of material under a face, against the 3D engine's own cut
        if f.geomType() != "PLANE":
            continue
        c, n = pc._plane(f)
        if not pc._inside(s, c - 0.01 * n):
            continue
        q = c - 1e-3 * n
        cut = s.intersect(cq.Edge.makeLine(cq.Vector(*q), cq.Vector(*(q - 200 * n)))).Edges()
        want = max((e.Length() for e in cut if min(np.linalg.norm(pc._v(v) - q) for v in e.Vertices()) < 0.05), default=0.0)
        assert pc._depth(s, c, -n, 200) == pytest.approx(want + 1e-3, abs=2e-3)


# ---------- the pack ----------

def job_child(pack_id: int, stop_flag: str) -> None:
    """The pack's own process: a job in a process of its own, as the flow simulation, the video and the FEA (stage 78)."""
    from backend.app import apart
    got = apart.call("step_revs", "_rows", 1)
    output_pack._update(pack_id, status="done", step=f"job ran: {type(got).__name__}")


def hanging_child(pack_id: int, stop_flag: str) -> None:
    """The first output never ends; started again, the pack goes on with the others."""
    p = output_pack._row_of(pack_id)
    items = p["items"]
    if items[0].get("gave_up"):
        return output_pack._child(pack_id, stop_flag)
    items[0]["status"] = "running"
    output_pack._update(pack_id, status="running", step=items[0]["label"], items=items)
    time.sleep(600)


def test_simulation_and_fea_can_start_from_a_pack(held_line):  # noqa: F811
    pid, pk = _pack("NEST")
    output_pack._run_isolated(pk, job_child)
    p = output_pack.get_pack(pid, pk)
    assert p["status"] == "done", p.get("error")
    assert p["step"].startswith("job ran")


def test_an_output_that_never_ends_is_left_out_and_the_pack_goes_on(held_line, monkeypatch):  # noqa: F811
    two = [{"group": "sim", "kind": "get", "path": "part-fix/cad.pdf", "label": "List for CAD", "weight": 1.0},
           {"group": "rm", "kind": "get", "path": "rm-cost/export.xlsx", "label": "RM cost (Excel)", "weight": 1.0}]
    monkeypatch.setattr(output_pack, "catalogue", lambda pt: [dict(x) for x in two])
    monkeypatch.setattr(output_pack, "ITEM_MAX_S", 12)
    pid, pk = _pack("HANG")
    t0 = time.time()
    output_pack._run_isolated(pk, hanging_child)
    p = output_pack.get_pack(pid, pk)
    assert time.time() - t0 < 100
    assert p["status"] == "done" and p["zip_file_id"], p.get("error")
    assert p["items"][0]["status"] == "failed" and "left out" in p["items"][0]["reason"]
    assert p["items"][1]["status"] == "done"


def test_stop_ends_a_pack_whose_output_hangs(held_line, monkeypatch):  # noqa: F811
    monkeypatch.setattr(output_pack, "STOP_WAIT_S", 3)
    pid, pk = _pack("HSTOP")
    th = threading.Thread(target=output_pack._run_isolated, args=(pk, hanging_child))
    th.start()
    end = time.time() + 60
    while output_pack.get_pack(pid, pk)["status"] != "running" and time.time() < end:
        time.sleep(0.2)
    output_pack.stop(pid, pk)
    th.join(30)
    assert not th.is_alive()
    p = output_pack.get_pack(pid, pk)
    assert p["status"] == "stopped" and p["step"] == "Stopped by you"
    assert p["items"][0]["status"] == "stopped" and pk not in output_pack._STOP


def test_the_page_says_which_output_is_made_and_which_wait():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend" / "output-pack.js").read_text(encoding="utf-8")
    assert 'busy && it.status === "waiting")) return' not in js        # everything waiting was called "making…"
    assert "waiting its turn" in js and "making… ${it.pct || 0} %" in js


def test_a_corner_is_judged_from_its_two_faces_not_from_the_whole_part(monkeypatch):
    """Asking the whole part twice for every edge was most of the time on a large part: the corner search never does."""
    box = cq.Workplane("XY").box(120, 80, 30).faces(">Z").shell(-2.5).val().Solids()[0]
    turned = box.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 2, 3), 37)
    round_in = cq.Workplane("XY").box(40, 40, 20).faces(">Z").workplane().hole(10, 12).val().Solids()[0]
    monkeypatch.setattr(pc, "_inside", lambda *a: pytest.fail("the whole part was asked"))
    assert len(pc.sharp_edges(box, 20)) == len(pc.sharp_edges(turned, 20)) == 8       # 4 floor to wall + 4 wall to wall
    assert [e.geomType() for e in pc.sharp_edges(round_in, 20)] == ["CIRCLE"]         # the floor of the blind hole
