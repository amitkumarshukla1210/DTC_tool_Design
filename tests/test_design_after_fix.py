"""Owner's report 25 Dec 2026: "FEA passed and my tool cost updated, but I cannot see the updated tool design".

Root cause: after an FEA correction the part page loaded only the FEA table again; the Tool design tab kept the parts and the
picture of the design from before until the page was loaded again, and it did not say which revision it shows. End to end in
a browser on the running app; the FEA is a fake (the bottom shoe is over the limit), the design and cost are real."""
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.app import die_support, fea, register
from backend.app.main import app
from tests.test_fea_all_dies import _sheet_part
from tests.test_fix_until_pass import _fake
from tests.test_restart_pages_show_kept import _free_port

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


@pytest.fixture
def part_over_the_limit(monkeypatch):
    _fake(monkeypatch, "Bottom shoe", 500.0)
    pid = _sheet_part("DAF")
    register.compute_tool(pid, "test")
    fea.run(pid, lambda *a: None)
    return pid


def test_the_tool_design_tab_shows_the_new_revision_after_an_fea_correction(part_over_the_limit, monkeypatch):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    pid = part_over_the_limit

    async def with_change(scope, receive, send):         # "somewhere else": the next correction, made outside the page
        if scope["type"] == "http" and scope["path"].startswith("/test/change/"):
            import anyio
            from starlette.responses import Response
            await anyio.to_thread.run_sync(lambda: _next_rev(pid))
            return await Response("ok")(scope, receive, send)
        return await app(scope, receive, send)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(with_change, port=port, log_level="error", lifespan="off"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    try:
        r = subprocess.run([node, str(ROOT / "tests" / "js" / "design_after_fix_check.js"), f"http://127.0.0.1:{port}", str(pid)],
                           cwd=ROOT, capture_output=True, text=True, timeout=300)
    finally:
        server.should_exit = True
        t.join(20)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr


def _next_rev(pid):
    d = register.part_detail(pid, with_rm=False)
    si = dict(d["sheet_inputs"])
    ds = die_support.current(si)
    ds["rev"] += 1
    ds["history"] = ds["history"] + [{"rev": ds["rev"], "by": "someone else", "note": "", "dies": []}]
    si["die_support"] = {k: v for k, v in ds.items() if v or k != "concepts"}
    register.update_part(pid, {"sheet_inputs": si}, refresh=False)


def test_a_mould_design_says_its_revision_and_what_was_corrected():
    """The same for a mould: revision, who and what come with the design, and its state changes with the correction."""
    from backend.app import mould_support
    from tests.test_rm_cost import add_part, project
    pid = add_part(project("DAFM"), code="DAFM-1")
    register.compute_tool(pid, "test")
    before = client.get(f"/api/parts/{pid}/tool-design").json()
    assert (before["design_rev"], before["changes"]) == (0, [])
    assert before["state"] == client.get(f"/api/parts/{pid}/tool-design/kept").json()["state"]
    des = register.tool_designs(pid)[2][0][1]
    pts, span = mould_support.place(des["ejector_box"], 1, mould_support.rules(des["part_type"]), 20.0)
    ti = dict(register.part_detail(pid, with_rm=False).get("tool_inputs") or {})
    ti["mould_support"] = {"pillars": [list(p) for p in pts], "d_mm": 20.0, "h_mm": des["ejector_box"]["h"], "span_mm": span,
                           "rows": 1, "rev": 1, "history": [{"rev": 1, "by": "Amit", "note": "", "dies": [
                               {"key": des["key"], "name": "B plate", "why": "bends too much: support pillars"}]}]}
    register.update_part(pid, {"tool_inputs": ti}, refresh=False)
    after = client.get(f"/api/parts/{pid}/tool-design").json()
    assert after["design_rev"] == 1 and after["state"] != before["state"]
    assert after["changes"] == [{"rev": 1, "by": "Amit", "what": ["B plate: bends too much: support pillars"]}]
    assert any("pillar" in c["name"].lower() for c in after["tools"][0]["components"])
