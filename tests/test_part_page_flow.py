"""Owner's layout, 25 Dec 2026: the process steps on the left from top to bottom (the open one dark), the revisions of the open
step above it. A step made again keeps its earlier revision as Obsolete: view and download only, for ever. Going on with the
risk keeps the revision current. The output pack holds the final revision only. No result is calculated differently."""
import copy
import io
import os
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select

from backend.app import fea, output_pack, projects_db as db, register, step_revs, step_view
from backend.app.main import app
from tests.xl import load_workbook
from tests.test_fea_all_dies import _sheet_part
from tests.test_fix_until_pass import _fake
from tests.test_restart_pages_show_kept import _free_port
from tests.test_rm_cost import add_part, project

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


def _steps(pid):
    r = client.get(f"/api/parts/{pid}/steps")
    assert r.status_code == 200, r.text
    return {s["step"]: s for s in r.json()["steps"]}


def _failed(code, monkeypatch):
    _fake(monkeypatch, "Bottom shoe", 500.0)
    pid = _sheet_part(code)
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    fea.run(pid, lambda *a: None)
    assert _steps(pid)["fea"]["state"] == "Fail"
    return pid


def _next_rev(pid):
    r = client.post(f"/api/parts/{pid}/fea/fix", json={"note": "test"})          # the correction button of the FEA page
    assert r.status_code == 200, r.text


def _passes(monkeypatch):
    _fake(monkeypatch, "Bottom shoe", 0.0)


def _browser(script, *args):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", lifespan="off"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    try:
        r = subprocess.run([node, str(ROOT / "tests" / "js" / script), f"http://127.0.0.1:{port}", *map(str, args)],
                           cwd=ROOT, capture_output=True, text=True, timeout=400)
    finally:
        server.should_exit = True
        t.join(20)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr


def test_the_earlier_tool_design_is_kept_with_its_3d_and_drawings_and_marked_obsolete(monkeypatch):
    pid = _failed("PF1", monkeypatch)
    client.get(f"/api/parts/{pid}/sheet-layout")
    client.get(f"/api/parts/{pid}/design-analysis")
    _steps(pid)
    des0 = {c["name"]: c["size"] for c in client.get(f"/api/parts/{pid}/tool-design").json()["tools"][0]["components"]}
    now = client.get(f"/api/parts/{pid}/steps/tool_design/0").json()
    assert now["obsolete"] is False and now["replaced_by"] is None
    _next_rev(pid)
    _passes(monkeypatch)
    fea.run(pid, lambda *a: None)
    s = _steps(pid)
    assert [r["rev"] for r in s["tool_design"]["revisions"]] == [1, 0] and [r["rev"] for r in s["fea"]["revisions"]] == [1, 0]
    assert s["fea"]["state"] == "Pass"
    # only what changed has a new revision: the die got stronger, the part did not change
    client.get(f"/api/parts/{pid}/sheet-layout")
    client.get(f"/api/parts/{pid}/design-analysis")
    s = _steps(pid)
    for k in ("sim1", "strip_layout"):
        assert [r["rev"] for r in s[k]["revisions"]] == [0], (k, s[k]["revisions"][0]["change"])
    # the Design analysis page also lists the die's rules: the parallels are new there, so its Rev01 is a real change
    rows = [[r[0] for t in client.get(f"/api/parts/{pid}/steps/design_analysis/{n}").json()["tables"] for r in t["rows"]] for n in (0, 1)]
    assert [any("Parallel (support" in x for x in r) for r in rows] == [False, True]

    v = client.get(f"/api/parts/{pid}/steps/tool_design/0").json()
    assert v["obsolete"] and v["name"] == "Rev.00" and v["replaced_by"]["name"] == "Rev.01" and not v["note"]
    kept = {r[2]: r[6] for t in v["tables"] if t["title"].startswith("Tool 1:") for r in t["rows"]}
    assert kept == {n: " × ".join(f"{x:g}" for x in size) for n, size in des0.items()} and any("Bottom shoe" in n for n in kept)
    new = {c["name"]: c["size"] for c in client.get(f"/api/parts/{pid}/tool-design").json()["tools"][0]["components"]}
    assert new != des0                                   # the current design did change; the kept one did not follow it
    die = v["pictures"][0]["url"].split("die=")[1]
    base = f"/api/parts/{pid}/steps/tool_design/0/file"
    for kind, start in (("png", b"\x89PNG"), ("step", b"ISO-10303"), ("html", b"<"), ("stl", b""), ("pdf", b"%PDF")):
        r = client.get(f"{base}/{kind}?die={die}")
        assert r.status_code == 200 and r.content.startswith(start) and len(r.content) > 1000, (kind, r.status_code, r.content[:200])
        assert "OBSOLETE" in r.headers["content-disposition"], kind
    pages = PdfReader(io.BytesIO(client.get(f"{base}/pdf?die={die}").content)).pages
    assert all("OBSOLETE Rev.00" in p.extract_text() for p in pages)
    # the current one is not marked
    r = client.get(f"/api/parts/{pid}/steps/tool_design/1/file/pdf?die={die}")
    assert "OBSOLETE" not in r.headers["content-disposition"] and "OBSOLETE" not in PdfReader(io.BytesIO(r.content)).pages[0].extract_text()

    f = client.get(f"/api/parts/{pid}/steps/fea/0").json()
    assert f["obsolete"] and f["result"] == "Fail" and any("Over limit" in r for t in f["tables"] for r in t["rows"])
    assert f["pictures"] and client.get(f["pictures"][0]["url"]).status_code == 200
    r = client.get(f"/api/parts/{pid}/steps/fea/0/report.pdf")
    assert r.status_code == 200 and all("OBSOLETE Rev.00" in p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "OBSOLETE" in r.headers["content-disposition"]
    if out := os.environ.get("SHOTS"):
        Path(out, "obsolete.pdf").write_bytes(client.get(f"{base}/pdf?die={die}").content)
        Path(out, "obsolete_report.pdf").write_bytes(r.content)
    # there is nothing to change an old revision with
    for m in ("post", "put", "delete"):
        assert getattr(client, m)(f"/api/parts/{pid}/steps/tool_design/0").status_code == 405
    assert client.get(f"/api/parts/{pid}/steps/tool_design/7").status_code == 404
    assert client.get(f"/api/parts/{pid}/steps/nothing/0").status_code == 404
    client.put(f"/api/parts/{pid}", json={"material": "Stainless steel 304"})
    assert [r["rev"] for r in _steps(pid)["sim1"]["revisions"]] == [1, 0]          # the material did change


def test_every_revision_of_every_step_opens_with_its_downloads(monkeypatch):
    sheet = _failed("PF2", monkeypatch)
    client.get(f"/api/parts/{sheet}/design-analysis")
    mould = add_part(project("PF2M"), code="PF2M-1")
    register.compute_rm(mould, "test")
    register.compute_tool(mould, "test")
    client.get(f"/api/parts/{mould}/simulation")
    client.get(f"/api/parts/{mould}/tool-design")
    register.compute_piece(mould, "test")
    seen = set()
    for pid in (sheet, mould):
        revs = [(k, r["rev"]) for k, s in _steps(pid).items() for r in s["revisions"]]
        if pid == mould:
            revs += [("part_cost", v["version"] - 1) for v in register.piece_versions(pid)]
        for k, n in revs:
            v = client.get(f"/api/parts/{pid}/steps/{k}/{n}")
            assert v.status_code == 200, (k, n, v.text)
            v = v.json()
            seen.add(k)
            if k in step_view.SNAPSHOT + ("fea", "tool_cost", "tool_bom", "part_cost"):
                assert v["tables"] and any(t["rows"] for t in v["tables"]), k
            for d in v["downloads"]:
                r = client.get(d["url"])
                # a Fail not yet decided keeps the cost files blocked (as before); everything else downloads
                assert r.status_code == 200 or (r.status_code == 409 and pid == sheet and "Blocked" in r.text), (k, d, r.status_code, r.text[:200])
    assert {"design_analysis", "strip_layout", "sim1", "tool_design", "fea", "gross_weight", "tool_cost", "tool_bom", "part_cost"} <= seen


def test_a_design_replaced_before_this_was_built_says_what_is_missing(monkeypatch):
    pid = _failed("PF3", monkeypatch)
    _next_rev(pid)
    _steps(pid)
    with db.engine().begin() as conn:                    # as on a computer updated today: nothing was kept
        conn.execute(db.step_snapshots.delete().where(db.step_snapshots.c.part_id == pid))
    v = client.get(f"/api/parts/{pid}/steps/tool_design/0").json()
    assert "were not kept" in v["note"] and not v["pictures"] and v["numbers"] and len(v["downloads"]) == 1
    assert client.get(f"/api/parts/{pid}/steps/tool_design/0/file/step").status_code == 404
    client.get(f"/api/parts/{pid}/tool-design")          # the current one is kept from now on, the old one is not made up
    _steps(pid)
    with db.engine().connect() as conn:
        t = db.step_snapshots
        kept = [r[0] for r in conn.execute(select(t.c.rev).where((t.c.part_id == pid) & (t.c.step == "tool_design")))]
    assert kept == [max(r["rev"] for r in _steps(pid)["tool_design"]["revisions"])] and 0 not in kept


def test_keeping_a_revision_does_not_make_the_files_or_the_pack_out_of_date(monkeypatch):
    from backend.app import saved_files
    pid = _failed("PF4", monkeypatch)
    a = saved_files.state_hash(saved_files.part_state(pid))
    with db.engine().begin() as conn:
        conn.execute(db.step_snapshots.delete().where(db.step_snapshots.c.part_id == pid))
    _steps(pid)
    with db.engine().connect() as conn:
        assert conn.execute(select(db.step_snapshots.c.id).where(db.step_snapshots.c.part_id == pid)).first()
    assert saved_files.state_hash(saved_files.part_state(pid)) == a


def test_the_output_pack_holds_the_final_revision_only(monkeypatch):
    """The pack runs the checks on the final design first; when that is not possible (FEA programs missing), the results of an
    earlier design are left out and the pack says why - before, they went in as if they were of the final one."""
    pid = _failed("PF5", monkeypatch)
    res = client.get(f"/api/parts/{pid}/fea").json()
    final, old = output_pack._final_fea(res)
    assert old == 0 and final == res                     # on the final design: exactly as before
    _next_rev(pid)
    monkeypatch.setattr(fea, "available", lambda: {"available": False, "gmsh": False, "ccx": "", "message": "no FEA programs"})
    monkeypatch.setitem(output_pack.CATALOGUE, "sheet_metal", [
        output_pack._job("fea", "fea", "FEA of the die parts"), {"group": "fea", "kind": "fea", "path": "fea", "label": "FEA results", "weight": 1.0},
        output_pack._get("3d", "tool-design.step", "3D die (STEP)")])
    monkeypatch.setattr(step_revs, "gate", lambda *a, **k: {"blocked": [], "warnings": [], "risks": [], "message": ""})
    p = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert p.status_code == 200, p.text
    p = output_pack.wait(pid, p.json()["id"], 600)
    item = next(x for x in p["items"] if x["label"] == "FEA results")
    # line by line (25 Dec 2026): a die part the correction did not change keeps its result, the corrected shoes have none yet
    left = [x for t in client.get(f"/api/parts/{pid}/fea").json()["tools"] for x in t["parts"]]
    assert {x["out_of_date"] for x in left} == {True, False} and item["status"] == "done", item
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/parts/{pid}/output-packs/{p['id']}/pack.zip").content))
    assert any(n.lower().endswith((".step", ".stp")) for n in z.namelist())
    assert not any("OBSOLETE" in n for n in z.namelist())
    book = load_workbook(io.BytesIO(z.read(next(n for n in z.namelist() if "FEA_results" in n))))
    cells = [[str(c) for c in r] for r in book.active.iter_rows(values_only=True)]
    assert sum("not checked on the final tool design yet" in r for r in cells) == sum(x["out_of_date"] for x in left)
    # nothing of the final design checked at all (every part changed): left out, with the reason
    old = copy.deepcopy(client.get(f"/api/parts/{pid}/fea").json())
    for t in old["tools"]:
        for x in t["parts"]:
            x["out_of_date"] = True
    assert not any(x["run"] for t in output_pack._final_fea(old)[0]["tools"] for x in t["parts"])


def test_the_page_as_the_owner_drew_it(monkeypatch):
    """In a browser: Tool design Rev.00 fails the FEA → correction → Rev.00 Obsolete, Rev.01; FEA the same; then it passes."""
    fixed, risk = _failed("PF6", monkeypatch), _failed("PF7", monkeypatch)
    r = client.post(f"/api/parts/{risk}/steps/fea/risk", json={"reason": "trial lot only"})
    assert r.status_code == 200, r.text
    mould = add_part(project("PF8"), code="PF8-1")
    register.compute_rm(mould, "test")
    register.compute_tool(mould, "test")
    client.get(f"/api/parts/{mould}/tool-design")

    @app.post("/test/fea-passes")
    def _ok():
        _passes(monkeypatch)
        return {}
    try:
        _browser("part_page_flow_check.js", fixed, risk, mould)
    finally:
        app.router.routes[:] = [x for x in app.router.routes if getattr(x, "path", "") != "/test/fea-passes"]
