"""Stage 77m: an output pack is made in its own process, so the app stays quick while a pack runs.

What Amit saw after the update (PR 123): the app started, the pack waiting at the restart started at once and redrew its tool
design (an update makes the kept designs again), and "Log in" did not answer for minutes - the console showed no POST at all.
The 3D work (CadQuery / OpenCascade) holds Python's GIL for seconds at a time, so a pack made inside the app froze every page.
"""
import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import output_pack
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
CHEAP = [{"group": "rm", "kind": "get", "path": "rm-cost/export.xlsx", "label": "RM cost (Excel)", "weight": 1.0}]


def _heavy_3d(seconds: float = 6.0) -> None:
    """Tool-design-like 3D work: one OpenCascade cut of a plate with 900 holes holds the GIL for about 2 s per call."""
    import cadquery as cq
    end = time.time() + seconds
    while time.time() < end:
        plate = cq.Workplane().box(200, 200, 50)
        holes = (cq.Workplane().pushPoints([(x, y) for x in range(-90, 91, 6) for y in range(-90, 91, 6)])
                 .circle(1.5).extrude(60).translate((0, 0, -30)))
        plate.cut(holes).val().isValid()


def heavy_child(pack_id: int, stop_flag: str) -> None:
    """The pack's own process, with the 3D work of a tool design first (runs in the child; top level so it can be started)."""
    _heavy_3d()
    output_pack._child(pack_id, stop_flag)


def waiting_child(pack_id: int, stop_flag: str) -> None:
    end = time.time() + 60
    while not Path(stop_flag).exists() and time.time() < end:
        time.sleep(0.1)
    output_pack._child(pack_id, stop_flag)


def dying_child(pack_id: int, stop_flag: str) -> None:
    os._exit(3)                                     # as when Windows ends a process that ran out of memory


@pytest.fixture
def held_line(monkeypatch):
    with output_pack._LOCK:
        output_pack._QUEUE.clear()
    output_pack._STOP.clear()
    monkeypatch.setattr(output_pack, "catalogue", lambda pt: [dict(x) for x in CHEAP])
    monkeypatch.setattr(output_pack, "_take_next", lambda: None)            # the test runs the pack itself
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    yield
    with output_pack._LOCK:
        output_pack._QUEUE.clear()


def _pack(code):
    pid = add_part(project(code), code=f"{code}-1")
    pk = output_pack.start(pid, {"username": "amit"}, force=True)["id"]
    with output_pack._LOCK:
        output_pack._QUEUE.clear()                                          # taken by the test, as the worker would
    return pid, pk


def _slowest_answer(busy: threading.Thread) -> float:
    """The longest time the log in page took to answer while `busy` ran."""
    worst = 0.0
    while busy.is_alive():
        t = time.time()
        assert client.get("/login").status_code == 200
        worst = max(worst, time.time() - t)
        time.sleep(0.05)
    return worst


def test_the_app_answers_at_once_while_a_pack_does_3d_work(held_line):
    pid, pk = _pack("LOGIN")
    # before: the same 3D work inside the app's process kept the log in page from answering for seconds
    inside = threading.Thread(target=_heavy_3d, args=(5.0,))
    inside.start()
    assert _slowest_answer(inside) >= 1.0
    # now: the pack (with that 3D work) runs in its own process
    runner = threading.Thread(target=output_pack._run_isolated, args=(pk, heavy_child))
    runner.start()
    time.sleep(1.0)                                                         # the child is starting / in its 3D work
    assert _slowest_answer(runner) < 0.5
    p = output_pack.get_pack(pid, pk)
    assert p["status"] == "done" and p["items"][0]["status"] == "done"     # the pack itself was made, in the other process


def test_stop_reaches_a_pack_in_its_own_process(held_line):
    pid, pk = _pack("STOPP")
    runner = threading.Thread(target=output_pack._run_isolated, args=(pk, waiting_child))
    runner.start()
    time.sleep(0.5)
    output_pack._update(pk, status="running")
    output_pack.stop(pid, pk)                                               # as the Stop button does
    runner.join(90)
    assert not runner.is_alive()
    p = output_pack.get_pack(pid, pk)
    assert p["status"] == "stopped" and p["step"] == "Stopped by you"
    assert not output_pack._stop_file(pk).exists() and pk not in output_pack._STOP


def test_a_pack_process_that_ends_early_leaves_the_pack_failed_with_the_reason(held_line):
    pid, pk = _pack("DIES")
    output_pack._update(pk, status="running")
    output_pack._run_isolated(pk, dying_child)
    p = output_pack.get_pack(pid, pk)
    assert p["status"] == "failed" and "exit code 3" in p["error"] and "ran out of memory" in p["error"]


def test_the_worker_makes_packs_in_their_own_process_by_default(monkeypatch):
    monkeypatch.delenv("DTC_PACK_PROCESS")
    assert output_pack._own_process()
    monkeypatch.setenv("DTC_PACK_PROCESS", "0")
    assert not output_pack._own_process()
    calls = []
    monkeypatch.setattr(output_pack, "_run", lambda pid: calls.append(pid))
    output_pack._run_isolated(5)                                            # DTC_PACK_PROCESS=0: in the app, as before
    assert calls == [5]


def test_the_fea_tab_sees_the_fea_a_pack_makes_in_its_own_process(held_line, monkeypatch):
    from backend.app import fea, sim_jobs
    monkeypatch.setattr(sim_jobs, "_JOBS", {})                              # the FEA job lives in the pack's process
    pid, pk = _pack("FEAP")
    items = [{"group": "fea", "kind": "job", "path": "fea", "label": "FEA of the die parts", "status": "running", "pct": 40}]
    output_pack._update(pk, status="running", items=items)
    lj = fea.last_job(pid)
    assert lj["status"] == "running" and lj["pct"] == 40 and lj["text"].startswith("made by output pack Rev")
