"""Owner, 25 Dec 2026: "in sheet metal - after strip layout - Die type should be bigger and bold to select process stage or
progressive ... each stage Input blank and output shape along with drawing ... 3D step file, and 2D CAD and pdf drawing with
tolerance of each stage to inspect". Progressive: "strip layout of every station and inspection drawing of each stage".
Synthetic parts only."""
import io
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import cadquery as cq
import ezdxf
import pytest
import uvicorn
from fastapi.testclient import TestClient
from pypdf import PdfReader

from backend.app import register
from backend.app.main import app
from tests.press_parts import cup, shell
from tests.test_die_motion import tray
from tests.test_restart_pages_show_kept import _free_port
from tests.test_rm_cost import add_part, project
from tests.test_side_holes_sheet import _part

client = TestClient(app)
STAGE, PROG = "sheet_metal_multistage", "sheet_metal_progressive"
KINDS = {"bracket": None, "tray with holes in wall and bottom": lambda: tray(side=True, bottom=True, L=120, W=90, H=25), "four flanges": shell, "cup": cup}


def _stages(pid):
    r = client.get(f"/api/parts/{pid}/stage-drawings")
    assert r.status_code == 200, r.text
    return r.json()


def _file(pid, name):
    r = client.get(f"/api/parts/{pid}/stage-drawings/{name}")
    assert r.status_code == 200, (name, r.text[:300])
    return r.content


def _solid(data, tmp_path):
    p = tmp_path / "x.step"
    p.write_bytes(data)
    return cq.importers.importStep(str(p)).val()


def _make(kind, process, code):
    if KINDS[kind] is None:
        return add_part(project(code), "sheet_metal_bracket.step", "Mild steel CRCA / HR", process, code)
    return _part(KINDS[kind](), process, code)


@pytest.mark.parametrize("process", [STAGE, PROG])
@pytest.mark.parametrize("kind", KINDS)
def test_what_goes_in_is_what_came_out_before_and_no_gram_is_lost(kind, process, tmp_path):
    pid = _make(kind, process, f"SD{list(KINDS).index(kind)}{'P' if process == PROG else 'S'}")
    b = _stages(pid)
    st, t = b["stages"], b["total"]
    assert b["mode"] == ("progressive" if process == PROG else "multi_stage")
    assert [s["no"] for s in st] == list(range(1, len(st) + 1))
    for a, c in zip(st, st[1:]):
        assert c["input"] == a["output"]
    for s in st:
        assert s["input"]["weight_g"] == pytest.approx(s["output"]["weight_g"] + s["scrap_g"], abs=0.02)
        assert (s["scrap"] == "none") == (s["scrap_g"] == 0)
        checks = [z for z in s["sizes"] if z["tol"] is not None and not z.get("ref")]
        assert checks and all(z["min"] < z["nominal"] < z["max"] for z in checks), s["title"]
    assert t["balanced"] and t["in_g"] == pytest.approx(t["out_g"] + t["scrap_g"], abs=0.02)
    # the last stage is the part itself, by weight and as a solid
    d = client.get(f"/api/parts/{pid}").json()
    net = d["revisions"][-1]["geometry"]["volume_cm3"]
    last = _solid(_file(pid, f"{len(st)}.step"), tmp_path)
    assert last.isValid() and last.Volume() / 1000 == pytest.approx(net, rel=0.01)
    first = _solid(_file(pid, "1.input.step"), tmp_path)
    assert first.isValid() and first.Volume() > last.Volume()


def test_stage_dies_follow_the_dies_of_the_tool_design():
    pid = _make("tray with holes in wall and bottom", STAGE, "SD9")
    names = [s["title"] for s in _stages(pid)["stages"]]
    assert names == [x["name"] for _, x in register.tool_designs(pid)[2]]
    codes = [c for s in _stages(pid)["stages"] for c in s["codes"]]
    assert codes.index("draw") < codes.index("trim") < codes.index("pierce")                  # owner: "Pierce after drawing"


@pytest.mark.parametrize("process", [STAGE, PROG])
def test_every_file_of_every_stage_opens(process):
    pid = _make("bracket", process, "SF" + process[-3:])
    b = _stages(pid)
    for s in b["stages"]:
        n = s["no"]
        text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(_file(pid, f"{n}.pdf"))).pages)
        assert "INSPECTION SHEET" in text and "±" in text, s["title"]
        assert len(list(ezdxf.read(io.StringIO(_file(pid, f"{n}.dxf").decode())).modelspace())) > 4
        assert _file(pid, f"{n}.png")[:4] == b"\x89PNG" and _file(pid, f"{n}.step")[:5] == b"ISO-1"
    names = zipfile.ZipFile(io.BytesIO(_file(pid, "all.zip"))).namelist()
    assert sum(n.endswith("comes_out.step") for n in names) == len(b["stages"]) and len(PdfReader(io.BytesIO(_file(pid, "all.pdf"))).pages) > len(b["stages"])
    if process == PROG:
        text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(_file(pid, "strip.pdf"))).pages)
        assert all(str(s["no"]) in text for s in b["stages"]) and b["strip"]["stations"] == len(b["stages"])
    else:
        assert client.get(f"/api/parts/{pid}/stage-drawings/strip.pdf").status_code == 400
    assert client.get(f"/api/parts/{pid}/stage-drawings/99.pdf").status_code == 400
    assert client.get(f"/api/parts/{pid}/stage-drawings/1.exe").status_code == 404


def test_a_moulded_part_has_no_stages():
    r = client.get(f"/api/parts/{add_part(project('SDM'))}/stage-drawings")
    assert r.status_code == 400 and "sheet metal" in r.json()["detail"]


def test_the_chosen_die_type_changes_dies_stages_strip_and_costs():
    """The material cost stayed that of the other die type: its strip was worked out from the part's process only."""
    pid = _make("bracket", STAGE, "SDT")
    register.compute_rm(pid, "test"), register.compute_tool(pid, "test")
    see = lambda: (len(register.tool_designs(pid)[2]), _stages(pid)["mode"], client.get(f"/api/parts/{pid}").json())
    n, mode, d = see()
    assert (n, mode) == (2, "multi_stage")
    r = client.put(f"/api/parts/{pid}", json={"sheet_inputs": {**(d.get("sheet_inputs") or {}), "mode": "progressive"}})
    assert r.status_code == 200, r.text
    n2, mode2, d2 = see()
    assert (n2, mode2) == (1, "progressive")
    assert d2["rm_cost_inr"] != d["rm_cost_inr"] and d2["tool_cost_inr"] != d["tool_cost_inr"]


def test_the_stage_drawings_have_their_own_revisions():
    """Owner, 26 Dec 2026: "when i am making stage drawing- should be in Rev.00". The step was a page only: nothing recorded it."""
    from backend.app import saved_files, stage_parts, step_view
    pid = _make("bracket", STAGE, "SDR")
    register.compute_rm(pid, "test"), register.compute_tool(pid, "test")
    step = lambda: next(s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"] if s["step"] == "stage_drawings")
    revs = lambda: [r["rev"] for r in step()["revisions"]]
    assert step()["state"] == "Not run" and revs() == []
    first = _stages(pid)
    assert step()["state"] == "Pass" and revs() == [0]
    _stages(pid), _file(pid, "all.pdf")
    assert revs() == [0]                                        # opening it again is no new revision
    # what does not change the stages gives no new revision
    si = client.get(f"/api/parts/{pid}").json().get("sheet_inputs") or {}
    client.put(f"/api/parts/{pid}", json={"annual_volume": 41000})
    assert _stages(pid)["stages"][0]["sizes"] == first["stages"][0]["sizes"] and revs() == [0]
    # after a restart the kept stages are shown, nothing is made again
    stage_parts._KEPT.clear()
    if saved_files.disk_has("stage_page", register._live_key(pid)):
        real, stage_parts.build = stage_parts.build, None
        try:
            assert _stages(pid)["total"] == first["total"] and _file(pid, "1.step")
        finally:
            stage_parts.build = real
    # another die type: Rev.01; Rev.00 stays to view and download, marked
    client.put(f"/api/parts/{pid}", json={"sheet_inputs": {**si, "mode": "progressive"}})
    assert step()["state"] == "Out of date"
    now = _stages(pid)
    s = step()
    assert s["state"] == "Pass" and revs() == [1, 0] and "die type Stage type → Progressive" in s["latest"]["change"]
    v = client.get(f"/api/parts/{pid}/steps/stage_drawings/0").json()
    assert v["obsolete"] and len(v["pictures"]) == len(first["stages"]) != len(now["stages"]) and v["tables"][0]["rows"]
    assert client.get(v["pictures"][0]["url"]).content.startswith(b"\x89PNG")
    base = f"/api/parts/{pid}/steps/stage_drawings"
    old = client.get(f"{base}/0/file/all.pdf")
    assert "OBSOLETE" in old.headers["content-disposition"] and all("OBSOLETE Rev.00" in p.extract_text() for p in PdfReader(io.BytesIO(old.content)).pages)
    names = zipfile.ZipFile(io.BytesIO(client.get(f"{base}/0/file/all.zip").content)).namelist()
    assert sum(n.endswith("comes_out.step") for n in names) == len(first["stages"]) and all(n.startswith("OBSOLETE Rev.00/") for n in names)
    new = client.get(f"{base}/1/file/all.pdf")
    assert "OBSOLETE" not in new.headers["content-disposition"] and "OBSOLETE" not in PdfReader(io.BytesIO(new.content)).pages[0].extract_text()
    assert client.get(f"{base}/0/file/x.exe").status_code == 404 and client.get(f"{base}/7/file/all.pdf").status_code == 404
    for d in v["downloads"]:
        assert client.get(d["url"]).status_code == 200, d
    assert step_view.same_content(pid, "stage_drawings", 1)


def test_out_of_date_stage_drawings_are_made_again_by_themselves():
    from backend.app import step_runner
    pid = _make("bracket", STAGE, "SDQ")
    register.compute_rm(pid, "test"), register.compute_tool(pid, "test")
    _stages(pid)
    from tests.test_step_revisions import _run_deciding
    client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"mode": "progressive"}})
    out = _run_deciding(pid)          # owner 2 Jan 2027 (rule 1): a Watch step waits for his decision table, then runs on
    assert "stage_drawings" in [x["step"] for x in out["done"]], out
    s = next(s for s in client.get(f"/api/parts/{pid}/steps").json()["steps"] if s["step"] == "stage_drawings")
    assert s["state"] == "Pass" and [r["rev"] for r in s["revisions"]] == [1, 0]


def test_the_die_type_box_and_the_stage_drawings_tab_in_the_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    pid = _make("bracket", STAGE, "SDB")
    register.compute_rm(pid, "test"), register.compute_tool(pid, "test")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    try:
        r = subprocess.run([node, str(Path(__file__).parent / "js" / "stage_drawings_check.js"), f"http://127.0.0.1:{port}", str(pid)],
                           capture_output=True, text=True, timeout=300)
    finally:
        server.should_exit = True
    assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout + r.stderr[-2000:]
