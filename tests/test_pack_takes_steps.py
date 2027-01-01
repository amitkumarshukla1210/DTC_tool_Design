"""Owner, 1 Jan 2027: "SIM 1 done and approved Rev.00, Tool design Rev.01, SIM 2 Rev.00 approved with risk, FEA Rev.00 approved with risk
... but in output pack FEA still running?? it should pick up data from step only." / "use data from step only with revision, no duplication.
In SIM2 I make Rev.00, Rev.01, Rev.02: output pack and files only final rev data, no need to run again; the Output page too."

Root cause: the pack reused only an EARLIER PACK's simulation / FEA (same tool design); it never read the steps. The first pack (Rev.00)
ran Simulation 2 and FEA again, stored new runs next to the approved ones, and the new FEA results had no decision - the owner's Go with
risk was lost and FEA blocked again. After a restart the FEA of the pack started again from zero.

Made-up part; the strength check is played (no CalculiX), everything else is what a user does."""
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from backend.app import fea, output_pack, process_basis, projects_db as db, register, step_revs
from tests.test_rm_cost import client
from tests.test_step_revisions import _fake_fea, _mould


@pytest.fixture(autouse=True)
def clean():
    output_pack._PENDING.clear()
    output_pack._STOP.clear()
    yield
    output_pack._PENDING.clear()


@pytest.fixture
def pack_of_checks(monkeypatch):
    """The pack's simulation / FEA outputs and one cost file (the full pack has its own tests)."""
    cat = [x for x in output_pack.CATALOGUE["mould"] if x["kind"] != "get"] + [output_pack._get("tool_cost", "tool-cost/export.pdf", "Tool cost (PDF)")]
    monkeypatch.setitem(output_pack.CATALOGUE, "mould", cat)
    ran = []
    monkeypatch.setattr(output_pack, "_do_job", lambda client, base, it, progress, stopped: ran.append(it["path"]) or it.update(status="done"))
    return ran


def _count(table, pid):
    with db.engine().connect() as conn:
        return conn.execute(select(func.count()).select_from(table).where(table.c.part_id == pid)).scalar()


def _sim2_run(pid, title, corrections):
    """A Simulation 2 run as the step stores it (the flow simulation with the mould design's gates), with its PDF."""
    d = register.part_detail(pid, with_rm=False)
    rev = d["revisions"][0]["rev"]
    summary = {"settings": {"gate_from": "design", "design_sig": process_basis.design_sig(pid, "plastic")},
               "results": {"cycle_s": 30.0, "clamp_t": 200.0, "injection_bar": 400.0}, "corrections": corrections}
    from reportlab.pdfgen import canvas
    bio = io.BytesIO()
    c = canvas.Canvas(bio)
    c.drawString(72, 720, title)
    c.save()
    return register._save_sim_run(pid, rev, "flow", title, summary, (bio.getvalue(), f"{title}.pdf"), None, False)


def _approved(monkeypatch, code):
    """The owner's part: Simulation 2 and FEA done in their steps, the failed FEA line goes with risk."""
    _fake_fea(monkeypatch, {"fail": True})
    pid = _mould(code)
    register.compute_piece(pid, "test")
    sim = _sim2_run(pid, "sim2-a", [])
    fea.run(pid)
    client.get(f"/api/parts/{pid}/steps")
    r = client.post(f"/api/parts/{pid}/steps/fea/risk", json={"reason": "B plate ok for the trial lot"})
    assert r.status_code == 200, r.text
    s = {x["step"]: x for x in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert s["fea"]["state"] == "Risk" and s["sim2"]["state"] == "Pass"
    return pid, sim


def _make(pid):
    r = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert r.status_code == 200, r.text
    return output_pack.wait(pid, r.json()["id"], 900)


def test_the_pack_takes_simulation_2_and_fea_from_their_steps_and_runs_nothing(monkeypatch, pack_of_checks):
    pid, sim = _approved(monkeypatch, "PTS")
    n_fea, n_sim = _count(db.tool_fea_runs, pid), _count(db.sim_runs, pid)
    p = _make(pid)
    assert p["status"] == "done", p
    it = {x["label"]: x for x in p["items"]}
    assert pack_of_checks == []                                                     # no job of the pack ran
    assert it["FEA of the tool parts"]["from_step"] == "fea" and it["FEA of the tool parts"]["step_rev"] == "Rev.00"
    assert it["Flow simulation"]["from_step"] == "sim2" and it["Flow simulation"]["run_id"] == sim
    assert "not run again" in it["FEA of the tool parts"]["note"] and "FEA Rev.00" in p["step"]
    assert _count(db.tool_fea_runs, pid) == n_fea and _count(db.sim_runs, pid) == n_sim     # no duplicate results
    # the owner's Go with risk stays: no line without a decision, nothing blocked, FEA still Rev.00
    f = client.get(f"/api/parts/{pid}/fea").json()
    assert f["undecided"] == 0
    s = {x["step"]: x for x in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
    assert s["fea"]["state"] == "Risk" and s["fea"]["latest"]["rev"] == 0 and not client.get(f"/api/parts/{pid}/gate").json()["blocked"]
    # the FEA results and the saved Simulation 2 report are in the pack, from the step
    n = [x["label"] for x in p["items"]].index("FEA results (Excel, pictures)")
    xl = client.get(f"/api/parts/{pid}/output-packs/{p['id']}/items/{n}")
    cells = [str(c) for row in load_workbook(io.BytesIO(xl.content)).active.iter_rows(values_only=True) for c in row if c]
    assert xl.status_code == 200 and any("B plate" in c for c in cells)
    runs = it["Saved simulation runs (PDF, video)"]
    assert [f["filename"] for f in runs["files"]] == ["sim2-a.pdf"]


def test_the_final_revision_of_the_step_is_used_not_the_newest_run(monkeypatch, pack_of_checks):
    """SIM2 Rev.00, Rev.01, Rev.02: the pack, the Files tab and the Output page show Rev.02's run only. A newer run that made no
    revision of its own (same result) is not taken in its place, and an older pack made from an earlier revision is not offered."""
    pid, first = _approved(monkeypatch, "PTR")
    p0 = _make(pid)
    assert p0["status"] == "done" and (p0["steps"]["sim2"]["rev"]) == 0
    second = _sim2_run(pid, "sim2-b", ["Weld line on the rim"])                     # Watch: Rev.01
    client.get(f"/api/parts/{pid}/steps")
    third = _sim2_run(pid, "sim2-c", [])                                             # Pass: Rev.02
    client.get(f"/api/parts/{pid}/steps")
    revs = step_revs._rows(pid)["sim2"]
    assert [r["rev"] for r in revs] == [0, 1, 2] and revs[-1]["source"]["sim_run"] == third and second != third
    newest = _sim2_run(pid, "sim2-d", [])                                           # a newer run with the same result: no new revision
    client.get(f"/api/parts/{pid}/steps")
    assert step_revs._rows(pid)["sim2"][-1]["rev"] == 2 and newest > third
    p = _make(pid)
    it = {x["label"]: x for x in p["items"]}
    assert it["Flow simulation"]["step_rev"] == "Rev.02" and it["Flow simulation"]["run_id"] == third
    assert [f["filename"] for f in it["Saved simulation runs (PDF, video)"]["files"]] == ["sim2-c.pdf"]
    assert pack_of_checks == []
    # Files tab of the part page: the simulation cards are this pack's (Rev.02), ready
    o = client.get(f"/api/parts/{pid}/outputs").json()
    cards = {c["label"]: c for g in o["groups"] for c in g["items"]}
    assert cards["Flow simulation"]["state"] == "ready" and "Simulation 2 Rev.02" in cards["Flow simulation"]["reason"]
    assert "Simulation & analysis video" not in cards
    # Output page (home): the part's newest pack, made from Simulation 2 Rev.02
    row = next(x for x in client.get("/api/output-packs").json()["parts"] if x["id"] == pid)
    assert row["packs"][0]["id"] == p["id"] and row["packs"][0]["steps"]["sim2"]["rev"] == 2
    flow = next(x for x in row["packs"][0]["items"] if x["label"] == "Flow simulation")
    assert flow["step_rev"] == "Rev.02"


def test_an_older_pack_of_an_earlier_step_revision_is_not_offered_while_the_new_one_waits(monkeypatch, pack_of_checks):
    pid, _ = _approved(monkeypatch, "PTO")
    p0 = _make(pid)
    assert p0["status"] == "done"
    _sim2_run(pid, "sim2-b", ["Weld line on the rim"])                              # Simulation 2 Rev.01
    client.get(f"/api/parts/{pid}/steps")
    with db.engine().begin() as conn:                                                # a newer pack waits (the app is busy)
        conn.execute(db.output_packs.insert().values(part_id=pid, rev_no=1, status="queued", progress=0.0, step="Waiting to start",
                                                     items=[dict(x, status="waiting") for x in output_pack.catalogue("plastic")],
                                                     steps=output_pack._step_revs(pid), part_type="plastic", created_by="test"))
    cards = {c["label"]: c for g in client.get(f"/api/parts/{pid}/outputs").json()["groups"] for c in g["items"]}
    assert cards["Flow simulation"]["state"] != "ready" and not cards["Flow simulation"]["pack_file"]      # Rev.00 data not shown
    assert cards["Tool cost (PDF)"]["state"] == "ready"                              # a file that is no step's data stays usable
    with db.engine().begin() as conn:
        conn.execute(db.output_packs.delete().where((db.output_packs.c.part_id == pid) & (db.output_packs.c.status == "queued")))


def test_after_a_restart_the_pack_takes_the_step_and_does_not_start_fea_again(monkeypatch, pack_of_checks):
    """The owner's screen: 'FEA of the tool parts: making... 21 %, trying again after the app restarted'."""
    pid, _ = _approved(monkeypatch, "PTA")
    n_fea = _count(db.tool_fea_runs, pid)
    items = [dict(x, status="waiting") for x in output_pack.catalogue("plastic")]
    for x in items:
        if x["kind"] == "get":
            x |= {"status": "done"}
        if x.get("path") == "fea" and x["kind"] == "job":
            x |= {"status": "running", "pct": 21}                                    # the app stopped while the pack's FEA ran
    with db.engine().begin() as conn:
        pack_id = conn.execute(db.output_packs.insert().values(
            part_id=pid, rev_no=0, status="running", progress=80.0, step="FEA of the tool parts", items=items,
            steps=output_pack._step_revs(pid), part_type="plastic", created_by="test")).inserted_primary_key[0]
    assert output_pack.resume() >= 1
    p = output_pack.wait(pid, pack_id, 900)
    job = next(x for x in p["items"] if x.get("path") == "fea" and x["kind"] == "job")
    assert p["status"] == "done" and job["from_step"] == "fea" and "reason" not in job and pack_of_checks == []
    assert _count(db.tool_fea_runs, pid) == n_fea and client.get(f"/api/parts/{pid}/fea").json()["undecided"] == 0


def test_a_step_not_run_is_not_run_by_the_pack(monkeypatch, pack_of_checks):
    _fake_fea(monkeypatch, {"fail": False})
    pid = _mould("PTN")
    register.compute_piece(pid, "test")
    p = _make(pid)
    it = {x["label"]: x for x in p["items"]}
    for label, step in (("FEA of the tool parts", "FEA"), ("Flow simulation", "Simulation 2")):
        assert it[label]["status"] == "n/a" and f"Run {step} in its step" in it[label]["reason"], it[label]
    assert pack_of_checks == [] and _count(db.tool_fea_runs, pid) == 0 and _count(db.sim_runs, pid) == 0
    cards = {c["label"]: c for g in client.get(f"/api/parts/{pid}/outputs").json()["groups"] for c in g["items"]}
    assert "in its step" in cards["FEA of the tool parts"]["reason"]
