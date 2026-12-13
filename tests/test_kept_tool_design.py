"""Stage 77m: a finished tool design is reused after closing and reopening the app, and after an update.

What Amit saw (OM00123): the output pack was done and every file green, but after the update and a restart the Tool design
tab said "Designing the tool(s) in 3D... (a few seconds per tool)" for many minutes and the FEA tab showed only its intro.
The kept design counted the software version and the master data file times, and an update changes both (new program, master
data merged), so every tool design was made again - inside the app, which froze every page meanwhile.
"Only make it fresh when the part data has really changed or he presses a remake button."
"""
import os
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import output_pack, register, saved_files
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


@pytest.fixture
def builds(monkeypatch):
    made = []
    real = register._tool_designs_build
    monkeypatch.setattr(register, "_tool_designs_build", lambda p, k=None: made.append((p, k)) or real(p, k))
    register.clear_design_cache()
    return made


def _restart():
    """Closing and opening the app: everything kept in memory is gone, the disk stays."""
    register.clear_design_cache()


def test_the_tool_design_is_reused_after_a_restart_an_update_and_a_master_data_merge(builds, monkeypatch):
    pid = add_part(project("KT1"), "plastic_cover.step", "ABS", "injection_moulding", "KT1-1")
    first = client.get(f"/api/parts/{pid}/tool-design")
    assert first.status_code == 200 and len(builds) == 1
    _restart()
    assert client.get(f"/api/parts/{pid}/tool-design").json()["tools"] == first.json()["tools"]
    assert len(builds) == 1                                                         # reopened: not made again
    # an update: a new program (software stamp) and the master data files written again by the merge
    monkeypatch.setattr(saved_files, "software_stamp", lambda: "f" * 40)
    from backend.app import costing_db, master_data
    for p in (costing_db.path(), master_data.path()):
        later = time.time() + 120
        os.utime(p, (later, later))
    _restart()
    r = client.get(f"/api/parts/{pid}/tool-design").json()
    assert len(builds) == 1 and r["tools"] == first.json()["tools"]                 # still the kept design
    assert r["kept"]["older_software"] is True and r["kept"]["at"]
    for url in ("fea", "production-data", "drawing-data", "tool-review"):            # the other tabs open from it too
        assert client.get(f"/api/parts/{pid}/{url}").status_code == 200, url
    assert len(builds) == 1


def test_a_change_of_the_part_data_makes_it_again(builds):
    pid = add_part(project("KT2"), "plastic_cover.step", "ABS", "injection_moulding", "KT2-1")
    d = client.get(f"/api/parts/{pid}/drawing-data").json()
    assert len(builds) == 1
    t = d["tools"][0]
    client.put(f"/api/parts/{pid}/drawing-data", json={"items": [{"tool": t["key"], "item": t["items"][0]["item"],
                                                                   "fields": {"surface_treatment": "Nitride"}, "notes": []}]})
    _restart()
    client.get(f"/api/parts/{pid}/tool-design")
    assert len(builds) == 2


def test_make_the_tool_design_again_makes_it_fresh_also_after_a_restart(builds):
    pid = add_part(project("KT3"), "plastic_cover.step", "ABS", "injection_moulding", "KT3-1")
    client.get(f"/api/parts/{pid}/tool-design")
    assert client.get(f"/api/parts/{pid}/tool-design?wait=0&fresh=1").status_code == 200
    assert len(builds) == 2                                                         # your press: made again
    _restart()
    client.get(f"/api/parts/{pid}/tool-design?wait=0")
    assert len(builds) == 2                                                         # and that fresh one is kept


# ---------- the design is made in its own process (the tab asks with wait=0) ----------

def dying_design(part_id: int, err_file: str) -> None:
    os._exit(3)                                     # as when Windows ends a process that ran out of memory


def failing_design(part_id: int, err_file: str) -> None:
    from pathlib import Path
    Path(err_file).write_text("No tool for this part: the process has no tool design.", encoding="utf-8")
    raise SystemExit(2)


@pytest.fixture
def own_process(monkeypatch):
    monkeypatch.setenv("DTC_PACK_PROCESS", "1")
    register._BUILDS.clear()
    yield
    for b in register._BUILDS.values():
        b["proc"].join(30)
    register._BUILDS.clear()


def _until_ready(url: str, limit: float = 240) -> list:
    seen, end = [], time.time() + limit
    while time.time() < end:
        r = client.get(url)
        assert r.status_code == 200
        seen.append(r.json())
        if not r.json().get("working"):
            return seen
        time.sleep(1)
    raise AssertionError(f"still working after {limit} s: {seen[-1]}")


def test_the_tab_shows_working_while_its_own_process_makes_the_design(builds, own_process):
    pid = add_part(project("KT4"), "plastic_cover.step", "ABS", "injection_moulding", "KT4-1")
    t0 = time.time()
    r = client.get(f"/api/parts/{pid}/tool-design?wait=0")
    assert time.time() - t0 < 5                                                     # the tab answers at once
    assert r.json()["working"] is True and "seconds" in r.json()
    assert client.get("/login").status_code == 200                                  # the app answers meanwhile
    seen = _until_ready(f"/api/parts/{pid}/tool-design?wait=0")
    assert seen[-1]["tools"] and seen[-1]["kept"]
    assert builds == []                                                             # made in the other process, not here
    _restart()
    assert client.get(f"/api/parts/{pid}/tool-design?wait=0").json()["tools"] == seen[-1]["tools"]
    assert client.get(f"/api/parts/{pid}/fea").status_code == 200 and builds == []  # the FEA tab uses it too


def test_a_design_process_that_ends_early_gives_the_reason_and_try_again_starts_it_again(own_process, monkeypatch):
    pid = add_part(project("KT5"), "plastic_cover.step", "ABS", "injection_moulding", "KT5-1")
    monkeypatch.setattr(register, "_design_child", dying_design)
    assert client.get(f"/api/parts/{pid}/tool-design?wait=0").json()["working"] is True
    seen = _until_ready(f"/api/parts/{pid}/tool-design?wait=0", 60)
    assert "exit code 3" in seen[-1]["failed"] and "ran out of memory" in seen[-1]["failed"]
    assert "exit code 3" in client.get(f"/api/parts/{pid}/tool-design?wait=0").json()["failed"]   # stays until Try again
    monkeypatch.setattr(register, "_design_child", failing_design)
    assert client.get(f"/api/parts/{pid}/tool-design?wait=0&again=1").json()["working"] is True
    seen = _until_ready(f"/api/parts/{pid}/tool-design?wait=0", 60)
    assert seen[-1]["failed"] == "No tool for this part: the process has no tool design."


def test_while_the_output_pack_makes_the_design_the_tab_waits_for_the_pack(own_process, monkeypatch):
    pid = add_part(project("KT6"), "plastic_cover.step", "ABS", "injection_moulding", "KT6-1")
    monkeypatch.setattr(register, "_design_child", dying_design)                     # must not be started
    monkeypatch.setattr(output_pack, "packs", lambda part_id: [{"status": "running", "rev": "Rev.01", "progress": 40.0}])
    r = client.get(f"/api/parts/{pid}/tool-design?wait=0").json()
    assert r["working"] is True and r["by_pack"] == "Rev.01" and r["pct"] == 40.0
    assert pid not in register._BUILDS


def test_the_output_pack_still_gets_the_design_itself():
    """A pack (and every other caller without wait=0) gets the design, never "working"."""
    pid = add_part(project("KT7"), "plastic_cover.step", "ABS", "injection_moulding", "KT7-1")
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200 and r.json()["tools"] and "working" not in r.json()


def test_prepare_downloads_does_not_make_a_file_the_pack_saved(builds, monkeypatch):
    pid = add_part(project("KT8"), "plastic_cover.step", "ABS", "injection_moulding", "KT8-1")
    assert client.get(f"/api/parts/{pid}/tool-design.pdf").status_code == 200        # saved, as the pack saves it
    assert client.get(f"/api/parts/{pid}/tool-design.zip").status_code == 200
    made = []
    monkeypatch.setattr(register, "tool_design_file", lambda *a, **k: made.append(a))
    register.prepare_downloads(pid)
    end = time.time() + 30
    while time.time() < end and (pid, None) in register._PREP_PENDING:
        time.sleep(0.1)
    assert made == []


def test_a_master_data_edit_made_in_the_app_makes_it_again(builds):
    """Stage 77n: the kept design follows a master data change made in the app (a rule edited or removed on a Master data
    page), while an update that only rewrites the files keeps it (test above)."""
    pid = add_part(project("KT9"), "plastic_cover.step", "ABS", "injection_moulding", "KT9-1")
    assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200 and len(builds) == 1
    tables = client.get("/api/mould-db").json()
    assert client.put("/api/mould-db", json=tables).status_code == 200              # saved on the Master data page
    _restart()
    assert client.get(f"/api/parts/{pid}/tool-design").status_code == 200
    assert len(builds) == 2                                                         # made again with the edited data
    _restart()
    client.get(f"/api/parts/{pid}/tool-design")
    assert len(builds) == 2                                                         # and kept again after that
