"""Owner's report 25 Dec 2026: a part page stays on "Loading the part…" ("too much time to load").

Root cause: the automatic re-run of out-of-date steps, the FEA and the flow simulation did their 3D work inside the app and held
Python's GIL, so every page waited (14 s on a sample part). They work in their own process now (apart.py)."""
import shutil
import time

import pytest

from backend.app import apart, fea
from tests.test_restart_pages_show_kept import ROOT, App

LONGEST_S = 2.0                      # was 3.4 - 13.7 s with these samples; about 0.3 s now


def test_an_error_and_a_result_come_back_from_the_own_process(monkeypatch):
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    monkeypatch.delenv("DTC_NO_DISK_KEEP", raising=False)
    assert apart.call("output_pack", "rev_label", 3) == "Rev.03"
    with pytest.raises(fea.FeaError, match="No such FEA run"):          # the same error type and words as in the app
        apart.call("fea", "picture", 1, 1)
    monkeypatch.setenv("DTC_PACK_PROCESS", "0")
    assert not apart.on() and apart.call("output_pack", "rev_label", 3) == "Rev.03"


def test_the_pages_answer_while_the_steps_run_again(tmp_path):
    data = tmp_path / "DTC_Data"
    (data / "master_data").mkdir(parents=True)
    (data / "data").mkdir()
    for f in ("costing_db.sqlite", "master_data.xlsx"):
        shutil.copy(ROOT / "master_data" / f, data / "master_data" / f)
    app = App(data)
    c = app.c
    try:
        proj = c.post("/api/projects", json={"code": "BUSY", "name": "Busy"}).json()
        with open(ROOT / "samples" / "large_plastic_tub.step", "rb") as fh:
            m = c.post("/api/import/step", files={"file": ("large_plastic_tub.step", fh)}).json()
        key = next(k for k, v in m["defs"].items() if not v["is_assembly"])
        assert c.post(f"/api/import/{m['token']}/commit", json={"project_id": proj["id"], "items": {
            key: {"material": "ABS", "process": "injection_moulding", "part_code": "BUSY-1"}}}).status_code == 200
        pid = c.get("/api/parts").json()["rows"][0]["id"]
        for u in ("rm-cost", "tool-cost"):
            c.post(f"/api/parts/{pid}/{u}", json={})
        assert c.get(f"/api/parts/{pid}/tool-design").status_code == 200
        c.put(f"/api/parts/{pid}", json={"annual_volume": 60000})               # every later step is out of date
        c.get(f"/api/parts/{pid}/steps")
        waits, steps, t0 = [], set(), time.time()
        while time.time() - t0 < 240:
            t = time.time()
            assert c.get(f"/api/parts/{pid}/tool-cost").status_code == 200      # a plain list from the database
            waits.append(time.time() - t)
            if len(waits) % 10 == 0:
                run = c.get(f"/api/parts/{pid}/steps").json()["runner"]
                steps |= {d["step"] for d in run.get("done") or []}
                if not run.get("running") and "tool_design" in steps:
                    break
                k = run.get("stopped_at")
                if not run.get("running") and k and "(Watch)" in (run.get("message") or ""):
                    # owner 2 Jan 2027 (rule 1): the re-run waits at a Watch step; he applies OK and it runs on
                    t = c.get(f"/api/parts/{pid}/steps/{k}/decision").json()
                    assert c.post(f"/api/parts/{pid}/steps/{k}/decision",
                                  json={"rows": [{"key": p["key"], "choice": "ok"} for p in t["points"]]}).status_code == 200
            time.sleep(0.1)
        assert "tool_design" in steps and not run["errors"], run
        assert max(waits) < LONGEST_S, sorted(waits, reverse=True)[:5]
    finally:
        app.close()
