"""Stage 77n: the Design analysis tab no longer reads the 3D model again on every opening.

What Amit saw (OM00123, 0.5 mm filter with many slots): the Design analysis tab stayed on "Reading the 3D model…". It was
worked out again on every opening (about 8 s of face-by-face 3D work for that kind of part, much longer while an output pack
ran), inside the app, where it also held up the other pages. Now it is kept until the part's own data, the master data or the
software changes, and a result not kept yet is worked out in its own process while the tab shows "Working…"."""
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import auth, design_analysis as da
from backend.app import projects_db as db
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


@pytest.fixture
def worked(monkeypatch):
    made = []
    real = da._work_out
    monkeypatch.setattr(da, "_work_out", lambda p: made.append(p) or real(p))
    da._KEPT.clear()
    return made


def _part(code):
    return add_part(project(code), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", f"{code}-1")


def test_it_is_worked_out_once_and_kept_over_a_restart(worked):
    pid = _part("DK1")
    first = client.get(f"/api/parts/{pid}/design-analysis").json()
    t = time.time()
    again = client.get(f"/api/parts/{pid}/design-analysis").json()
    assert again == first and len(worked) == 1 and time.time() - t < 1.0
    da._KEPT.clear()                                                    # app closed and opened again: the disk keeps it
    assert client.get(f"/api/parts/{pid}/design-analysis?wait=0").json() == first and len(worked) == 1
    assert client.get(f"/api/parts/{pid}/design-analysis.pdf").status_code == 200 and len(worked) == 1
    # a strength check result is no change of the part
    with db.engine().begin() as conn:
        auth.log(conn, "part", pid, "fea_run", {"tool": "die1", "item": "1", "ok": True})
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 1


def test_a_change_of_the_part_or_the_master_data_works_it_out_again(worked):
    pid = _part("DK2")
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 1
    r = client.put(f"/api/parts/{pid}", json={"material": "Mild steel CRCA / HR", "name": "Bracket, new name"})
    assert r.status_code == 200, r.text
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 2                                             # the part's data changed
    import os
    from backend.app import master_data
    later = time.time() + 120
    os.utime(master_data.path(), (later, later))                        # an update touches the file, same content ...
    client.get(f"/api/parts/{pid}/design-analysis")
    assert len(worked) == 2                                             # ... so it is not worked out again
    k1 = da.key(pid)
    master_data.write(master_data.tables())                             # the master data written again
    client.get(f"/api/parts/{pid}/design-analysis")
    assert (len(worked) == 3) == (da.key(pid) != k1)                    # worked out again only if what it holds changed


def test_the_tab_works_it_out_in_its_own_process(monkeypatch, worked):
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    pid = _part("DK3")
    r = client.get(f"/api/parts/{pid}/design-analysis?wait=0").json()
    assert r.get("working") is True and "seconds" in r                 # answered at once
    t = time.time()
    while r.get("working") and time.time() - t < 180:
        time.sleep(1)
        r = client.get(f"/api/parts/{pid}/design-analysis?wait=0").json()
    assert r.get("logic") and r["part_id"] == pid, r
    assert worked == []                                                 # worked out by the other process, not the app
    da._KEPT.clear()
    assert client.get(f"/api/parts/{pid}/design-analysis?wait=0").json() == r


def test_a_failed_process_gives_the_reason_and_try_again(monkeypatch):
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    pid = _part("DK4")

    class Dead:
        exitcode = 9

        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

        def is_alive(self):
            return False

        def join(self, t=None):
            pass

    import multiprocessing
    ctx = multiprocessing.get_context("spawn")
    monkeypatch.setattr(ctx.__class__, "Process", Dead, raising=False)
    monkeypatch.setattr(multiprocessing, "get_context", lambda kind: ctx)
    da._BUILDS.pop(pid, None)
    assert client.get(f"/api/parts/{pid}/design-analysis?wait=0").json()["working"] is True
    r = client.get(f"/api/parts/{pid}/design-analysis?wait=0").json()
    assert "ended before it was ready (exit code 9" in r["failed"]
    assert client.get(f"/api/parts/{pid}/design-analysis?wait=0").json()["failed"] == r["failed"]     # until Try again
    assert client.get(f"/api/parts/{pid}/design-analysis?wait=0&again=1").json()["working"] is True
    da._BUILDS.pop(pid, None)


def test_the_tab_asks_without_waiting_and_shows_working():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend" / "design-analysis.js").read_text(encoding="utf-8")
    assert "design-analysis?wait=0" in js and "data.working" in js and "data.failed" in js and "daRetry" in js
