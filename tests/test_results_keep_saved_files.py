"""Stage 77r: a stored FEA strength check or simulation is only a result of the part. It must not mark the part's drawings,
3D files and cost sheets OUT OF DATE, and with Auto on it must not start the whole output pack again. Files that show
those results (simulation report, release pack, PO pack ...) still follow them."""

from fastapi.testclient import TestClient

from backend.app import auth, output_pack, projects_db as db, saved_files
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def _store_fea_run(pid: int) -> None:
    """What opening the Strength check tab does after a run: an FEA row and a 'fea run' line in the part history."""
    with db.engine().begin() as conn:
        conn.execute(db.tool_fea_runs.insert().values(part_id=pid, rev="00", tool_key="mould", item="02", name="Cavity plate",
                                                      result={"ok": True}, by="admin"))
        auth.log(conn, "part", pid, "fea_run", {"tool": "mould", "item": "02", "ok": True})


def _file(pid: int, key: str) -> dict:
    return next(x for x in client.get(f"/api/parts/{pid}/saved-files").json()["files"] if x["key"] == key)


def test_an_fea_run_keeps_drawings_and_cost_sheets_up_to_date():
    pid = add_part(project("RK1"), "plastic_cover.step", "ABS", "injection_moulding", "RK1-1")
    for path in ("drawing.pdf", "rm-cost/export.pdf"):
        assert client.get(f"/api/parts/{pid}/{path}").headers["x-dtc-saved"] == "rev 1 (new)"
    _store_fea_run(pid)
    for path in ("drawing.pdf", "rm-cost/export.pdf"):
        f = _file(pid, path)
        assert f["up_to_date"], f"{path} marked out of date by an FEA run"
        again = client.get(f"/api/parts/{pid}/{path}")
        assert again.headers["x-dtc-saved"].startswith("rev 1 of")          # handed out again, not made again
    # a real change of the part still makes them out of date
    assert client.put(f"/api/parts/{pid}", json={"name": "Cover changed"}).status_code == 200
    assert not _file(pid, "drawing.pdf")["up_to_date"]


def test_files_that_show_the_results_still_follow_them():
    row = {"state_hash": "old", "file_key": "po-pack.zip", "state": {"part": "a", "tool_fea_runs": "r1", "history": "h1"}}
    now = {"part": "a", "tool_fea_runs": "r2", "history_own": "h"}
    assert not saved_files.is_current(row, now)                              # PO pack holds the strength check
    assert saved_files.is_current(row | {"file_key": "drawing.pdf"}, now)    # a drawing does not
    assert not saved_files.is_current(row | {"file_key": "drawing.pdf"}, dict(now, part="b"))


def test_an_fea_run_does_not_start_the_output_pack_again(monkeypatch):
    monkeypatch.setattr(output_pack, "AUTO_DELAY_S", 0)
    watch = output_pack.watch_once
    monkeypatch.setattr(output_pack, "watch_once", lambda now=None: [])     # the app's own watcher stays out of the test
    cat = {k: [x for x in v if x["kind"] != "job"] for k, v in output_pack.CATALOGUE.items()}
    monkeypatch.setattr(output_pack, "CATALOGUE", cat)
    output_pack._PENDING.clear()
    pid = add_part(project("RK2"), code="RK2-1")
    p = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert p.status_code == 200, p.text
    output_pack.wait(pid, p.json()["id"], 1500)
    client.put(f"/api/parts/{pid}/output-packs/auto", json={"enabled": True})
    _store_fea_run(pid)
    assert not client.get(f"/api/parts/{pid}/output-packs").json()["out_of_date"]
    assert watch() == [] and watch() == []                                   # no new revision
    client.put(f"/api/parts/{pid}/output-packs/auto", json={"enabled": False})
    output_pack._PENDING.clear()


def test_states_saved_before_this_change_are_not_out_of_date_for_it():
    """Files saved before had a 'history' group with every history line; it is not compared any more (no new revisions)."""
    old = {"part": "a", "history": "with-fea-lines", "tool_fea_runs": "r1"}
    now = {"part": "a", "history_own": "h", "tool_fea_runs": "r2"}
    assert saved_files.same_data(old, now, saved_files.run_skip("rm-cost/export.pdf"))
    assert saved_files.what_changed({"history": "x"}, {"history_own": "y"}) == "part history"
