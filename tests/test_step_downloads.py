"""Owner, 2 Jan 2027: "in process step, after done green tick, I should be able to [download] from there: all file, video, pdf, step
and cad file, excel which are applicable for the process step" - "inside in process tab. Example Sim 1 done (with risk or ok) after
that I should download the report". GET /api/parts/{id}/step-files lists, for each ticked step only, every file it made; the part
page shows them in the step's tab (box 4 of the boxed steps, a bar at the top of the others)."""
from fastapi.testclient import TestClient

from backend.app import step_revs
from backend.app.main import app
from tests.test_rear_cover_fixes import _mould as _mould_no_design
from tests.test_step_revisions import _mould, _ok_watch_steps

client = TestClient(app)


def _files(pid):
    r = client.get(f"/api/parts/{pid}/step-files")
    assert r.status_code == 200, r.text
    return r.json()


def _states(pid):
    return {s["step"]: s["state"] for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}


def test_a_step_gets_its_files_only_once_it_is_ticked(monkeypatch):
    pid = _mould("SD1")
    from backend.app import design_analysis
    design_analysis.run(pid)
    st = _states(pid)
    f = _files(pid)
    for k, s in st.items():                            # a step that is not done (Watch, Fail, estimate, not run) has no files
        if s not in ("Pass", "OK", "Risk"):
            assert k not in f, (k, s, f.get(k))
    _ok_watch_steps(pid)                               # he applies OK on the Watch steps (Simulation 1 among them)
    monkeypatch.setitem(step_revs.OBSERVE, "gross_weight", lambda *a: step_revs._r("Pass", "gross 100 g (shot 3D)", "gw-final"))
    st = _states(pid)
    f = _files(pid)
    assert st["sim1"] in ("OK", "Pass", "Risk") and st["design_analysis"] in ("OK", "Pass", "Risk"), st
    sim1 = {x["url"].split(f"/api/parts/{pid}/")[1]: x for x in f["sim1"]}
    assert {"simulation/report.pdf", "simulation/video"} <= set(sim1), sim1            # the report and the video
    assert any(u.startswith("steps/sim1/") and u.endswith("/report.pdf") for u in sim1)  # and the step's own report
    da = {x["url"].split(f"/api/parts/{pid}/")[1] for x in f["design_analysis"]}
    assert "design-analysis.pdf" in da
    td = {x["url"].split(f"/api/parts/{pid}/")[1]: x for x in f.get("tool_design", [])}
    assert st["tool_design"] in ("OK", "Pass", "Risk"), st                           # STEP, STL, drawings (PDF, DXF), release ZIP
    if True:
        assert {"tool-design.step", "tool-design.pdf", "tool-drawing.dxf", "tool-design.zip"} <= set(td), td
        assert {x["kind"] for x in td.values()} >= {"STEP", "PDF", "DXF", "ZIP"}
    for k, l in f.items():
        assert st.get(k, "Pass") in ("OK", "Pass", "Risk") or k == "part_cost", (k, st.get(k))
        assert all(x["label"] and x["filename"] and x["kind"] for x in l)
    # the files are really there to download
    for u in ("design-analysis.pdf", next(u for u in sim1 if u.startswith("steps/sim1/"))):
        r = client.get(f"/api/parts/{pid}/{u}")
        assert r.status_code == 200 and r.content[:4] == b"%PDF", (u, r.status_code)


def test_the_page_shows_them_in_the_steps_own_tab():
    js = (__import__("pathlib").Path(__file__).resolve().parents[1] / "frontend" / "part-page.js").read_text()
    assert "/step-files" in js and 'id = "ppStepFiles"' in js.replace("box.id = ", 'id = ')
    box = (__import__("pathlib").Path(__file__).resolve().parents[1] / "frontend" / "step-boxes.js").read_text()
    assert "data-sb-files" in box and "stepFiles" in box


def test_no_tool_cost_files_for_a_mould_before_its_tool_design():
    """Tool / mould cost and Gross weight are an estimate until the tool design is done: no tick, so no files (as on the step list)."""
    pid = _mould_no_design("SD2")
    st = _states(pid)
    assert st["tool_design"] not in ("OK", "Pass", "Risk"), st
    f = _files(pid)
    assert "tool_cost" not in f and "gross_weight" not in f, list(f)
