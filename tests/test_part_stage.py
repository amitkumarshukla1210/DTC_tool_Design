"""Owner, 27 Dec 2026: Status of the parts list "as per part group and stage", e.g. plastic part: Simulation 1 - Rev02."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import part_stage, projects_db as db, step_revs
from backend.app.main import app
from tests import xl
from tests.test_rm_cost import add_part, project

client = TestClient(app)
JS = (Path(__file__).resolve().parents[1] / "frontend" / "part-page.js").read_text(encoding="utf-8")


def _clear(pid):
    with db.engine().begin() as conn:
        for t in (db.step_revisions, db.piece_costs, db.output_packs, db.risk_acceptances):
            conn.execute(t.delete().where(t.c.part_id == pid))


def _step(pid, step, rev=0, result="Pass", part_rev="A", made=None):
    with db.engine().begin() as conn:
        conn.execute(db.step_revisions.insert().values(part_id=pid, step=step, rev=rev, part_rev=part_rev, result=result, made_from=made))


def _at(pid, **q):
    return {r["id"]: r["at"] for r in client.get("/api/parts", params={"limit": 200} | q).json()["rows"]}.get(pid)


def test_the_names_and_the_order_are_those_of_the_part_page():
    sub = dict(re.findall(r'(\w+): "([^"]+)"', JS[JS.index("const SUB = {"):JS.index("};", JS.index("const SUB = {"))]))
    flow = re.findall(r'"(\w+)"', JS[JS.index("const FLOW = ["):JS.index("];", JS.index("const FLOW = ["))])
    step = dict(re.findall(r'(\w+): "(\w+)"', JS[JS.index("const STEP = {"):JS.index("};", JS.index("const STEP = {"))]))
    assert [k for k, _, _ in part_stage.FLOW] == flow and all(n == sub[k] for k, n, _ in part_stage.FLOW)
    assert all(s == step[k] for k, _, s in part_stage.FLOW if k in step)


@pytest.mark.parametrize("pt", list(part_stage.GROUP))
def test_a_type_has_the_stages_the_part_page_shows(pt, monkeypatch):
    """The N/A answers of the steps themselves, asked with a part that has nothing kept."""
    pid = add_part(project("NA"), code="NA-1")
    ctx = {"rev": "A", "rev_id": 1, "obs": {}, "sheet": None, "pt": pt}
    for _, name, step in part_stage.FLOW:
        if step in ("design_analysis", "strip_layout", "stage_drawings", "sim2", "fea") or (step == "sim1" and pt not in ("sheet_metal", "forging")):
            r = step_revs.OBSERVE[step](pid, pt, ctx)
            assert (r["result"] != "N/A") == part_stage.has(pt, step), (pt, name, r)


def test_a_plastic_part_moves_down_the_flow():
    pid = add_part(project("STG"), code="STG-1")
    _clear(pid)
    assert _at(pid) == {"group": "Plastic", "key": "input", "stage": "Input data", "rev": "A", "result": "", "text": "Input data - RevA"}
    for step in ("tool_bom", "tool_cost", "gross_weight"):             # worked out at the import: the part is not further for it
        _step(pid, step)
    assert _at(pid)["text"] == "Input data - RevA"
    _step(pid, "design_analysis")
    assert _at(pid)["text"] == "Design analysis - Rev00"
    for n in range(3):
        _step(pid, "sim1", n, "Watch")
    at = _at(pid)
    assert (at["group"], at["text"], at["result"]) == ("Plastic", "Simulation 1 - Rev02", "Watch")          # the owner's example
    _step(pid, "tool_design", 1)
    assert _at(pid)["text"] == "Tool design - Rev01"                                       # no strip layout for a plastic part
    _step(pid, "sim2")
    _step(pid, "fea", 0, "Fail")
    _step(pid, "sim1", 3, "Fail")
    assert _at(pid)["text"] == "Simulation 1 - Rev03" and _at(pid)["result"] == "Fail"     # blocked there
    with db.engine().begin() as conn:
        for s in ("sim1", "fea"):
            conn.execute(db.risk_acceptances.insert().values(part_id=pid, step=s, reason="trial"))
    assert _at(pid)["text"] == "Gross weight - Rev00"                                      # after BOM and tool cost, as on the part page
    with db.engine().begin() as conn:
        conn.execute(db.piece_costs.insert().values(part_id=pid, version=3, rev="A", country="IN", currency="INR", as_of="2026-12"))
        conn.execute(db.output_packs.insert().values(part_id=pid, rev_no=1, status="done"))
        conn.execute(db.output_packs.insert().values(part_id=pid, rev_no=2, status="running"))
    assert _at(pid)["text"] == "Output pack - Rev01"
    # a new part revision: what was made on the old one does not count any more
    with db.engine().begin() as conn:
        conn.execute(db.revisions.update().where(db.revisions.c.part_id == pid).values(rev="B"))
    assert _at(pid)["text"] == "Input data - RevB"


def test_a_check_or_a_pack_of_the_earlier_tool_design_does_not_count():
    pid = add_part(project("OLD"), code="OLD-1")
    _clear(pid)
    for s in ("design_analysis", "sim1", "tool_design"):
        _step(pid, s)
    for s in ("sim2", "fea", "tool_bom", "tool_cost"):
        _step(pid, s, made={"tool_design": 0})
    with db.engine().begin() as conn:
        conn.execute(db.piece_costs.insert().values(part_id=pid, version=1, rev="A", country="IN", currency="INR", as_of="2026-12"))
        conn.execute(db.output_packs.insert().values(part_id=pid, rev_no=0, status="done", steps={"tool_design": {"rev": 0}, "fea": {"rev": 0}}))
    assert _at(pid)["text"] == "Output pack - Rev00"
    _step(pid, "tool_design", 1)
    assert _at(pid)["text"] == "Tool design - Rev01"
    for s in ("sim2", "fea", "tool_bom", "tool_cost"):
        _step(pid, s, 1, made={"tool_design": 1})
    assert _at(pid)["text"] == "Part costing - Rev00"          # everything made again but the pack


def test_the_list_says_the_same_as_the_part_page_on_a_part_made_by_the_app():
    pid = add_part(project("REAL"), code="REAL-1")
    seen = []
    for step in (None, f"/api/parts/{pid}/design-analysis", f"/api/parts/{pid}/simulation", f"/api/parts/{pid}/tool-design"):
        if step:
            assert client.get(step).status_code == 200, step
        page = {s["step"]: s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"]}
        want = "Input data - RevA"
        for _, name, k in part_stage.FLOW[1:]:
            s = page.get(k)
            if s and s["state"] == "N/A":
                continue
            if not s or s["state"] in ("Not run", "Out of date"):
                break
            want = f"{name} - Rev{s['latest']['rev']:02d}"
            if s["check"] and s["state"] == "Fail":
                break
        assert _at(pid)["text"] == want
        seen.append(want)
    assert len(set(seen)) >= 3, seen                       # it did move down the flow


def test_the_filter_and_the_excel_use_the_same_stage():
    p = project("FLT")
    a, b = add_part(p, code="FLT-1"), add_part(p, code="FLT-2")
    for pid in (a, b):
        _clear(pid)
    _step(a, "design_analysis")
    assert _at(a, stage="analysis") and _at(b, stage="analysis") is None and _at(b, stage="input")
    assert client.get("/api/parts?stage=analysis&limit=1").json()["total"] == 1
    assert [s["name"] for s in client.get("/api/register-meta").json()["stages"]][:3] == ["Input data", "Design analysis", "Simulation 1"]
    ws = xl.load_workbook(__import__("io").BytesIO(client.get("/api/parts/export.xlsx?stage=analysis").content)).active
    rows = [r for r in ws.iter_rows(values_only=True) if r and any(r)]
    head = next(r for r in rows if "part_code" in r)
    got = [dict(zip(head, r)) for r in rows[rows.index(head) + 1:]]
    assert [(r["part_code"], r["part_group"], r["stage"]) for r in got if r["part_code"] in ("FLT-1", "FLT-2")] == [("FLT-1", "Plastic", "Design analysis - Rev00")]


def test_bought_out_and_assembly_parts():
    pid = add_part(project("BOP"), code="BOP-1", process="bought_out")
    _clear(pid)
    assert _at(pid)["group"] == "Bought-out"
    with db.engine().begin() as conn:
        conn.execute(db.parts.update().where(db.parts.c.id == pid).values(is_assembly=True))
        conn.execute(db.piece_costs.insert().values(part_id=pid, version=1, rev="A", country="IN", currency="INR", as_of="2026-12"))
    assert (_at(pid)["group"], _at(pid)["text"]) == ("Assembly", "Part costing - Rev00")
