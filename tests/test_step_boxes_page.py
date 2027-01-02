"""Owner's rules of 2 Jan 2027 on the part page, in a real browser (tests/js/step_boxes_check.js): Simulation 1 waits for the Design
analysis decision (rule 1), the 4 boxes and the decision table (rule 2), the Files tab fills from the step (rule 3).
The same steps without a browser are in tests/test_step_decisions.py and tests/test_rear_cover_fixes.py."""
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.app import register
from backend.app.main import app
from tests.test_restart_pages_show_kept import _free_port
from tests.test_rm_cost import add_part, project

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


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
                           cwd=ROOT, capture_output=True, text=True, timeout=600)
    finally:
        server.should_exit = True
        t.join(20)
    if "Executable doesn't exist" in r.stdout + r.stderr:
        pytest.skip("no Playwright browser on this computer (npx playwright install chromium)")
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr


def test_simulation_1_boxes_decision_table_and_files_in_the_browser():
    pid = add_part(project("SB1"), code="SB1-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 20000})
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    assert client.get(f"/api/parts/{pid}/design-analysis").status_code == 200     # Design analysis: Watch (points to decide)
    client.get(f"/api/parts/{pid}/simulation")
    shots = os.environ.get("DTC_SHOTS", "")
    _browser("step_boxes_check.js", pid, *([shots] if shots else []))
