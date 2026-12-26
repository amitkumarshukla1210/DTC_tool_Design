"""Owner, 26 Dec 2026: "output pack no revision data? FEA no data? File no data? when I open old revision ... make a button, after click, to see
old data also and do comparison Rev.01 vs Rev.04", "after click on Drawing + inspection sheet (PDF) ... view should be in new page"."""
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.app import register, step_view
from backend.app.main import app
from tests.test_restart_pages_show_kept import _free_port
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def _bracket(code):
    """A bracket with two revisions of its stage drawings; the PDF was opened while Rev.00 was the current one."""
    pid = add_part(project(code), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", code)
    register.compute_rm(pid, "test"), register.compute_tool(pid, "test")
    see = lambda f="": client.get(f"/api/parts/{pid}/stage-drawings{f}")
    assert see().status_code == 200 and see("/1.pdf").status_code == 200
    time.sleep(1.1)                                         # times are stored in whole seconds
    client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"mode": "progressive"}})
    assert see().status_code == 200
    return pid


def test_old_files_and_comparison():
    pid = _bracket("ORA")
    base = f"/api/parts/{pid}/steps/stage_drawings"
    f = client.get(f"{base}/0/files").json()
    pdf = [x for x in f["files"] if x["filename"].endswith(".pdf")]
    assert len(pdf) == 1 and f["to"] and client.get(pdf[0]["url"]).content.startswith(b"%PDF")
    assert client.get(f"{base}/1/files").json()["files"] == []                             # nothing was opened since: said, nothing invented
    assert client.get(f"{base}/9/files").status_code == 404
    assert client.get(f"{base}/latest").json()["rev"] == 1 and client.get(f"/api/parts/{pid}/steps/fea/latest").status_code == 404
    c = client.get(f"{base}/compare?a=0&b=1").json()
    assert (c["a"]["name"], c["b"]["name"]) == ("Rev.00", "Rev.01") and c["note"] == ""
    assert any(n[4] and n[1] != n[2] for n in c["numbers"]) and any(t["rows"] for t in c["tables"])
    assert [w["name"] for w in c["why"]] == ["Rev.01"] and "Progressive" in c["why"][0]["change"]
    assert client.get(f"{base}/compare?a=1&b=1").status_code == 404 and client.get(f"{base}/compare?a=0&b=5").status_code == 404


def test_only_real_differences_are_listed(monkeypatch):
    t = lambda title, rows: {"title": title, "columns": ["Item", "Part", "Size"], "rows": rows}
    v = {0: [t("Tool 2: Piercing", [["1", "Shoe", "40"], ["2", "Punch", "8"], ["3", "Pin", "5"]])],
         1: [t("Tool 4: Piercing", [["1", "Shoe", "50"], ["2", "Plate", "20"], ["3", "Punch", "8"]])]}
    one = lambda r: {"rev": r, "name": f"Rev.0{r}", "label": "Tool design", "result": "Pass", "detail": "", "at": "", "by": "", "pictures": [], "made_from": [],
                     "numbers": [["Tools", "4"], ["Weight", str(100 + r * 10)]], "tables": v.get(r, [])}
    monkeypatch.setattr(step_view, "view", lambda p, s, r: one(r))
    monkeypatch.setattr(step_view, "_revs", lambda p, s: [{"rev": r, "change": "x"} for r in (0, 1, 2)])
    c = step_view.compare(1, "tool_design", 0, 1)
    assert [n[4] for n in c["numbers"]] == [False, True] and c["numbers"][1][3] == "+10 (+10.0 %)"
    [tab] = c["tables"]                                     # the same die at another place of the sequence is one table
    assert tab["same"] == 1 and {(r[0], r[1]) for r in tab["rows"]} == {("Shoe", "Size"), ("Pin", "Line removed"), ("Plate", "New line")}
    c = step_view.compare(1, "tool_design", 0, 2)            # Rev.02 kept no tables: said, not "all lines removed"
    assert c["tables"] == [] and "Rev.02 kept the result and numbers only" in c["note"]


def test_in_the_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    pid = _bracket("ORB")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    try:
        r = subprocess.run([node, str(Path(__file__).parent / "js" / "old_revisions_check.js"), f"http://127.0.0.1:{port}", str(pid)], capture_output=True, text=True, timeout=280)
    finally:
        server.should_exit = True
    assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout + r.stderr[-2000:]
