"""Stage 77l: CalculiX stopping without a message (OM00123: "running · 5 % · CalculiX stopped: alpha=0.000000").

"alpha=0.000000" is a normal progress line of CalculiX's iterative solver, printed just before it solves; the solver was stopped
from outside right after it (on a large die plate: the PC ran out of memory). Now:
- the reason is said in words (exit code, mesh size, what to do), not the last progress line;
- the part is solved again on a coarser mesh by itself (at most twice), and the result says so;
- a pack output made again after a restart no longer shows the reason of its last try while it runs;
- the FEA tab gets the running check or the reason the last one stopped."""
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

from backend.app import fea, output_pack, sim_jobs
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def test_the_stop_reason_is_said_in_words():
    lines = ["Cholesky preconditioning", "", "alpha=0.000000"]
    t = fea._solver_stop_text(3221225477, lines, 240000)
    assert "alpha" not in t.split("(")[0]                                  # no longer "CalculiX stopped: alpha=0.000000"
    assert "240,000 elements" in t and "exit code 3221225477, access violation" in t and "ran out of memory" in t
    assert "last line: alpha=0.000000" in t
    t = fea._solver_stop_text(1, ["*ERROR in e_c3d: nonpositive jacobian"], 10)
    assert t == "CalculiX stopped: *ERROR in e_c3d: nonpositive jacobian"


needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


@pytest.fixture
def stopping_ccx(tmp_path, monkeypatch):
    """A CalculiX that is stopped from outside on any mesh above `limit` elements (as on the PC that ran out of memory):
    it prints CalculiX's own lines up to "alpha=0.000000" and dies; smaller meshes go to the real CalculiX."""
    real = shutil.which("ccx")
    seen = []
    script = tmp_path / "ccx_stops"
    script.write_text(f"""#!{sys.executable}
import os, signal, sys
job = sys.argv[sys.argv.index("-i") + 1]
text = open(job + ".inp").read()
n = text.split("*ELEMENT", 1)[1].split("*NSET", 1)[0].count(chr(10)) - 1
open({str(tmp_path / 'seen.txt')!r}, "a").write(str(n) + chr(10))
limit = int(open({str(tmp_path / 'limit.txt')!r}).read())
if n > limit:
    print("Cholesky preconditioning"); print(""); print("alpha=0.000000"); sys.stdout.flush()
    os.kill(os.getpid(), signal.SIGKILL)
os.execv({real!r}, [{real!r}] + sys.argv[1:])
""")
    script.chmod(0o755)
    av = dict(fea.available(), ccx=str(script))
    monkeypatch.setattr(fea, "available", lambda: av)

    def set_limit(n):
        (tmp_path / "limit.txt").write_text(str(n))

    def counts():
        p = tmp_path / "seen.txt"
        return [int(x) for x in p.read_text().split()] if p.exists() else []
    return set_limit, counts


def _plate():
    import cadquery as cq
    return cq.Workplane().box(120, 80, 30).val()


@needs_solver
def test_a_stopped_solver_is_tried_again_on_a_coarser_mesh(stopping_ccx):
    set_limit, counts = stopping_ccx
    R = dict(fea.rules("sheet_metal"), fea_mesh_mm=3.5)
    set_limit(10 ** 9)
    full = fea.check_part(_plate(), (120, 80, 30), 200000, (60, 40), None, R, "plate")
    n = counts()[-1]
    assert full["elements"] == n and "CalculiX stopped" not in full["mesh_note"]
    set_limit(n - 1)                                     # the fine mesh is stopped, a coarser one solves
    out = fea.check_part(_plate(), (120, 80, 30), 200000, (60, 40), None, R, "plate")
    tried = counts()[1:]
    assert tried[0] == n and len(tried) == 2 and tried[1] < n
    assert out["elements"] == tried[1] and out["max_deflection_mm"] > 0 and out["max_von_mises_mpa"] > 0
    assert out["mesh_note"].startswith(f"CalculiX stopped on the finer mesh ({n:,} elements")
    assert out["max_deflection_mm"] == pytest.approx(full["max_deflection_mm"], rel=0.25)     # same answer, coarser


@needs_solver
def test_a_solver_that_always_stops_gives_the_reason_in_words(stopping_ccx):
    set_limit, counts = stopping_ccx
    set_limit(0)
    R = dict(fea.rules("sheet_metal"), fea_mesh_mm=3.5)
    with pytest.raises(fea.FeaError) as e:
        fea.check_part(_plate(), (120, 80, 30), 200000, (60, 40), None, R, "plate")
    msg = str(e.value)
    assert "alpha=0.000000" not in msg.split("(")[0] and "without an error message of its own" in msg
    assert "ran out of memory" in msg and "Tried again with coarser meshes" in msg
    c = counts()                                         # the first mesh and at most two coarser tries, each smaller
    assert 2 <= len(c) <= 3 and all(a > b for a, b in zip(c, c[1:]))


JOB = {"group": "fea", "kind": "job", "path": "fea", "label": "FEA of the die parts", "body": {}, "weight": 10.0}


@pytest.fixture
def one_job_pack(monkeypatch):
    with output_pack._LOCK:
        output_pack._QUEUE.clear()
    output_pack._PENDING.clear()
    monkeypatch.setattr(output_pack, "catalogue", lambda pt: [dict(JOB)])
    monkeypatch.setattr(output_pack, "_take_next", lambda: None)            # the test runs the pack itself
    monkeypatch.setattr(output_pack, "_reusable", lambda *a: None)
    # 1 Jan 2027: a Simulation 2 / FEA job of a part with steps is taken from its step and never runs in the pack; this job runs
    # as the pack's own jobs of a fin die still do (no steps there)
    monkeypatch.setattr(output_pack, "_from_step", lambda *a: None)
    yield
    with output_pack._LOCK:
        output_pack._QUEUE.clear()


@pytest.mark.parametrize("second_try", ["stops", "works"])
def test_an_output_made_again_does_not_show_the_reason_of_its_last_try(one_job_pack, monkeypatch, second_try):
    pid = add_part(project(f"OMF{second_try}"), code=f"OMF{second_try}-1")
    pk = output_pack.start(pid, {"username": "amit"}, force=True)["id"]
    items = output_pack.get_pack(pid, pk)["items"]
    items[0] |= {"status": "failed", "reason": "CalculiX stopped: alpha=0.000000"}      # the last try, before the app restarted
    output_pack._update(pk, status="running", items=items)
    seen = {}

    def job(client, base, it, progress, stopped):
        progress(0.05)
        seen["while"] = next(c for g in client.get(f"{base}outputs").json()["groups"] for c in g["items"] if c["label"] == JOB["label"])
        if second_try == "stops":
            it |= {"status": "failed", "reason": "CalculiX stopped while solving a mesh of 240,000 elements"}
        else:
            it |= {"status": "done", "note": "Done"}
    monkeypatch.setattr(output_pack, "_do_job", job)
    output_pack._run(pk)

    card = seen["while"]
    assert card["state"] == "running" and card["pct"] == 5 and card["band"] == "run"
    assert card["reason"] == "trying again (the last try stopped)"                       # was "CalculiX stopped: alpha=0.000000"
    after = next(c for g in client.get(f"/api/parts/{pid}/outputs").json()["groups"] for c in g["items"] if c["label"] == JOB["label"])
    if second_try == "stops":
        assert after["state"] == "failed" and after["reason"] == "CalculiX stopped while solving a mesh of 240,000 elements"
    else:
        assert after["state"] == "ready" and "trying again" not in after["reason"]


def test_the_fea_tab_says_why_the_last_check_stopped(monkeypatch):
    pid = 987654
    monkeypatch.setattr(sim_jobs, "_JOBS", {})
    assert fea.last_job(pid) is None
    j = sim_jobs.start(pid, "fea", lambda progress: (_ for _ in ()).throw(fea.FeaError("CalculiX stopped while solving")))
    sim_jobs.wait(j["id"], 30)
    lj = fea.last_job(pid)
    assert lj["status"] == "failed" and lj["error"] == "CalculiX stopped while solving" and lj["source"] == "job"
    j = sim_jobs.start(pid, "fea", lambda progress: 1)
    sim_jobs.wait(j["id"], 30)
    assert fea.last_job(pid) is None                                       # the newest check finished: the table shows it


def test_after_a_restart_the_fea_tab_takes_the_reason_from_the_output_pack(one_job_pack, monkeypatch):
    monkeypatch.setattr(sim_jobs, "_JOBS", {})                               # a restart forgets the jobs
    pid = add_part(project("OMFR"), code="OMFR-1")
    pk = output_pack.start(pid, {"username": "amit"}, force=True)["id"]
    items = output_pack.get_pack(pid, pk)["items"]
    items[0] |= {"status": "failed", "reason": "CalculiX stopped while solving a mesh of 240,000 elements"}
    output_pack._update(pk, status="failed", items=items)
    lj = fea.last_job(pid)
    assert lj["status"] == "failed" and "240,000 elements" in lj["error"] and lj["source"].startswith("output pack Rev")
