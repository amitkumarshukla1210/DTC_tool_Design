"""Image to 3D.Step (Amit, 31 Dec 2026), end to end through the app's own API: photos + sizes -> 3D STEP, 2D CAD (DXF),
2D PDF with numbered dimensions and ISO 2768-m tolerances, density / volume / weight; weight check +/- 2 %; Not OK ->
actual dimensions -> Rev.01 with the same outputs and a smaller % difference; OK -> part code (from the image, editable),
name, project, process -> the part is in Parts. Works offline: no AI, no network (the photos are drawn by the test)."""

import io
import re
import shutil
import subprocess
from pathlib import Path

import cadquery as cq
import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from backend.app import image_to_3d as i3
from backend.app.main import app
from tests import image3d_photos as P
from tests.test_rm_cost import add_part, project

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)
STEEL, ABS = "Mild steel CRCA / HR", "ABS"


def _make(photos, **form):
    files = [("photos", (f"p{i}.png", b, "image/png")) for i, b in enumerate(photos, 1)]
    data = {"shape": "auto", "body": "auto", "name": ""} | {k: str(v) for k, v in form.items()}
    return client.post("/api/image3d", files=files, data=data)


def _plate_weight(length, width, height, density):
    """The real plate of the photos: length x width x height with two 10 mm holes (holes scale with the length)."""
    hole = 10 * length / 100
    return (length * width - 2 * 3.14159265 * (hole / 2) ** 2) * height / 1000 * density


def _cup(**over):
    form = {"length": 86, "height": 73, "thickness": 2.5, "weight": 50, "material": ABS, "name": "Test mug"} | over
    if form["weight"] is None:
        form["weight"] = 50
    r = _make([P.cup_side(), P.cup_side(handle=False), P.cup_top()], **form)
    assert r.status_code == 200, r.text
    return r.json()


def _plate(**over):
    form = {"length": 100, "height": 6, "thickness": 6, "weight": round(_plate_weight(100, 50.25, 6, 7.85), 1),
            "material": STEEL, "name": "Base plate"} | over
    r = _make([P.plate_top(), P.plate_side(), P.plate_side()], **form)
    assert r.status_code == 200, r.text
    return r.json()


def _get(job, n, kind):
    r = client.get(f"/api/image3d/{job['id']}/rev/{n}/{kind}")
    assert r.status_code == 200, r.text
    return r.content


# ---------- the page ----------

def test_the_new_tab_is_in_the_menu_and_the_page_opens():
    page = client.get("/image-to-3d")
    assert page.status_code == 200 and "Image to 3D.Step" in page.text
    assert 'href="/image-to-3d"' in (ROOT / "frontend" / "auth.js").read_text(encoding="utf-8")   # every page's menu, after Import
    html = (ROOT / "frontend" / "image-to-3d.html").read_text(encoding="utf-8")
    for need in ('name="length"', 'name="height"', 'name="thickness"', 'name="weight"', 'id="i3Material"', 'id="i3OkBtn"',
                 'id="i3NotOkBtn"', "Move to Parts", "Create 3D", "/static/select-search.js"):
        assert need in html, need
    css = html + (ROOT / "frontend" / "image-to-3d.js").read_text(encoding="utf-8")
    assert not re.search(r"(?:color|background|border)[^;\"]*(?:\bred\b|#(?:f00|ff0000|d32f2f|e53935|c62828|dc2626)\b)", css, re.I), "no red in the UI (owner's rule)"


def test_meta_gives_materials_with_density_and_the_processes():
    m = client.get("/api/image3d/meta").json()
    assert any(x["material"] == STEEL and x["density"] == 7.85 for x in m["materials"])
    assert any(p["code"] == "injection_moulding" for p in m["processes"])
    assert (m["min_photos"], m["max_photos"], m["weight_tol_pct"], m["tol_class"]) == (3, 10, 2.0, "ISO 2768-m")


# ---------- his checks on the 3D (clean geometry) ----------

def _quality_ok(rev):
    bad = [c for c in rev["quality"] if not c["ok"]]
    assert not bad, bad
    names = [c["name"] for c in rev["quality"]]
    assert names == ["One solid", "Closed and valid", "Volume", "No tiny edges", "No tiny faces", "Number of faces", "STEP read back"]


def _shape(job, n=0):
    rev = job["revs"][n]
    return cq.importers.importStep(str(i3._root() / job["id"] / f"rev{n:02d}" / rev["files"]["step"])).val()


def _clean(shape, max_faces):
    from OCP.BRep import BRep_Tool
    edges = [e for e in shape.Edges() if not BRep_Tool.Degenerated_s(e.wrapped)]
    assert len(shape.Solids()) == 1 and shape.isValid()
    assert min(e.Length() for e in edges) >= 0.3
    assert min(f.Area() for f in shape.Faces()) >= 1.0
    assert len(shape.Faces()) <= max_faces


FOUR = {
    "cup without handle": (lambda: [P.cup_side(handle=False), P.cup_side(handle=False), P.cup_top()],
                           dict(length=86, height=73, thickness=2.5, material=ABS), "injection_moulding", "round", 8),
    "cup with foot and handle": (lambda: [P.cup_side(), P.cup_side(handle=False), P.cup_top()],
                                 dict(length=86, height=73, thickness=2.5, material=ABS), "injection_moulding", "round", 10),
    "plain bottle": (lambda: [P.bottle_side(), P.bottle_side(), P.bottle_top()],
                     dict(length=70, height=150, thickness=1.5, material=ABS), "injection_moulding", "round", 8),
    "simple box": (lambda: [P.box_top(), P.box_side(), P.box_side()],
                   dict(length=120, height=40, thickness=3, material=ABS), "injection_moulding", "flat", 12),
}


@pytest.mark.parametrize("name", list(FOUR))
def test_four_parts_photo_to_3d_to_checks_to_step_to_import_to_part_page(name, tmp_path):
    """His list: photo -> 3D -> checks -> STEP -> Import -> part page opens with costs, with the time of each."""
    import json
    import os
    import time
    photos, form, process, shape, faces = FOUR[name]
    pr = project("E2E")
    t0 = time.perf_counter()
    r = _make(photos(), **(form | {"weight": 1, "name": name.title()}))       # weight first unknown: see below
    assert r.status_code == 200, r.text
    job = r.json()
    rev = job["revs"][0]
    # the real (made-up) part weighs what the 3D weighs within 1 %: give that as the actual weight for the OK path
    actual = round(rev["metrics"]["weight_g"] * 1.01, 2)
    r = _make(photos(), **(form | {"weight": actual, "name": name.title(), "body": "hollow"}))
    job = r.json()
    rev = job["revs"][0]
    t_3d = time.perf_counter() - t0
    assert job["reading"]["shape"] == shape and rev["params"]["hollow"]
    _quality_ok(rev)
    sh = _shape(job)
    _clean(sh, faces)
    assert rev["faces"] == len(sh.Faces()) <= 40
    if name == "cup with foot and handle":
        assert job["reading"]["handle"]["side"] == "right"
        _handle_is_clean(job)
    assert rev["check"]["ok"] is True and job["judgement"] == ""
    # OK -> part code / name / project / process -> the normal Import -> Parts
    t1 = time.perf_counter()
    j = client.post(f"/api/image3d/{job['id']}/judge", json={"ok": True}).json()
    code = j["suggested"]["part_code"]
    r = client.post(f"/api/image3d/{job['id']}/to-parts", json={"part_code": code, "name": name.title(),
                                                                 "project_id": pr["id"], "process": process})
    assert r.status_code == 200, r.text
    pid = r.json()["moved"]["part_id"]
    t_import = time.perf_counter() - t1
    t2 = time.perf_counter()
    part = client.get(f"/api/parts/{pid}")
    assert part.status_code == 200, part.text
    part = part.json()
    assert part["part_code"] == code and part["material"] == ABS
    rm = part["rm"]
    assert rm["applicable"] and rm["latest"] and not rm["problem"] and rm["weights"]["gross_g"] > 0, rm   # RM cost made
    assert part["tool"] is not None
    steps = client.get(f"/api/parts/{pid}/steps")
    assert steps.status_code == 200
    t_page = time.perf_counter() - t2
    t3 = time.perf_counter()                            # the mould design (where the photo cup hung at 98 %)
    td = client.get(f"/api/parts/{pid}/tool-design")
    t_tool = time.perf_counter() - t3
    # the mould design is the software side (another chat): here it must answer, not hang; its own result is written down
    assert td.status_code in (200, 400), td.text[:300]
    mould = "made" if td.status_code == 200 else "error: " + td.json().get("detail", "")[:120]
    times = {"part": name, "photo_to_3d_s": round(t_3d, 1), "import_with_costs_s": round(t_import, 1),
             "part_page_s": round(t_page, 1),
             "mould_design_s": round(t_tool, 1), "mould_design": mould, "faces": rev["faces"]}
    out = os.environ.get("DTC_I3D_TIMES")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(times) + "\n")
    assert t_import + t_page + t_tool < 240, times          # the cup that hung stayed at 98 % for 17 minutes


def _handle_is_clean(job):
    """Rule 4: the handle is one swept bar in the solid, its ends go into the wall, nothing of it inside the cup."""
    p = job["revs"][0]["params"]
    body, inner = i3._round_solid(p)
    whole = _shape(job)
    assert whole.Volume() > body.val().Volume() * 1.01                  # the handle is there
    i = i3._resample(inner, 12)
    cav = cq.Workplane("XZ").moveTo(0, i[0][1]).lineTo(*i[0]).spline(i[1:], includeCurrent=True) \
        .lineTo(i[-1][0], p["height"] + 5).lineTo(0, p["height"] + 5).close().revolve(360, (0, 0, 0), (0, 1, 0)).val()
    assert whole.intersect(cav).Volume() < 1.0                          # mm3: nothing of the handle inside
    handle = whole.cut(body.val())
    assert len(handle.Solids()) == 1                                     # one bar, joined at both ends


def test_round_cup_outputs_step_2d_cad_2d_pdf_and_weight():
    job = _cup()
    rd, rev = job["reading"], job["revs"][0]
    assert rd["shape"] == "round" and rev["rev"] == "Rev.00" and rev["params"]["hollow"] is True
    _quality_ok(rev)
    bb = _shape(job).BoundingBox()
    assert bb.zlen == pytest.approx(73, abs=0.05)
    assert rev["metrics"]["weight_g"] == pytest.approx(rev["metrics"]["volume_cm3"] * 1.04, rel=1e-3)
    d = {x["key"]: x for x in rev["dims"]}
    assert [x["no"] for x in rev["dims"]] == ["D1", "D2", "D3", "D4", "W"]
    assert (d["diameter"]["tol"], d["height"]["tol"], d["wall"]["tol"]) == (0.3, 0.3, 0.1)
    text = PdfReader(io.BytesIO(_get(job, 0, "pdf"))).pages[0].extract_text()
    for need in ("D1", "D2", "D3", "D4", "ISO 2768-m", "Ø86 ±0.3", "73 ±0.3", "Density", "Volume", "Software weight",
                 "Rev.00", "3D checks", "Section"):
        assert need in text, need
    doc = ezdxf.read(io.StringIO(_get(job, 0, "dxf").decode()))
    dims = [e for e in doc.modelspace() if e.dxftype() == "DIMENSION"]
    assert {e.dxf.text.split()[0] for e in dims} == {"D1", "D2", "D3"}
    assert _get(job, 0, "png")[:4] == b"\x89PNG"


def test_plate_with_round_holes_is_a_few_clean_faces():
    job = _plate()
    rev = job["revs"][0]
    o = job["reading"]["outline"]
    assert job["reading"]["shape"] == "flat" and o["rectangle"] and len(o["circles"]) == 2 and not o["holes"]
    _quality_ok(rev)
    assert rev["faces"] == 8                                             # 6 sides + 2 round holes
    assert rev["metrics"]["bbox_mm"]["x"] == pytest.approx(100, abs=0.01)
    assert rev["check"]["ok"] is True and abs(rev["check"]["diff_pct"]) <= 2


# ---------- weight and the Not OK path ----------

def test_his_weight_example_rev00_not_ok_then_his_sizes_give_rev01_ok():
    """Actual 200-ish g; Rev.00 about -10 % Not OK; he types overall 100 -> 102 mm and thickness 1.8 -> 1.95 mm;
    Rev.01 is within 2 %. Weight, density and untyped sizes are never changed by the software."""
    true = {"shape": "flat", "length": 102, "width": 50.25, "height": 1.95, "hollow": False, "wall": 1.95, "density": 7.85}
    first = _plate(height=1.8, thickness=1.8, weight=1)
    true["outline"] = first["reading"]["outline"]
    actual = round(i3._weight_g(true), 2)
    job = _plate(height=1.8, thickness=1.8, weight=actual)
    r0 = job["revs"][0]
    c = r0["check"]
    assert -12 < c["diff_pct"] < -8 and c["ok"] is False
    assert c["diff_g"] == pytest.approx(r0["metrics"]["weight_g"] - actual, abs=0.01)
    assert c["diff_pct"] == pytest.approx((r0["metrics"]["weight_g"] - actual) / actual * 100, abs=0.01)   # his formula
    assert job["judgement"] == "not_ok"                                  # outside 2 %: Not OK and the size comparison opens
    r = client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"length": "102", "height": "1.95", "width": ""}})
    assert r.status_code == 200, r.text
    job = r.json()
    r1 = job["revs"][1]
    assert r1["rev"] == "Rev.01" and abs(r1["check"]["diff_pct"]) <= 2 and r1["check"]["ok"] is True
    assert job["judgement"] == ""
    ch = {x["label"]: x for x in r1["changes"]}
    assert (ch["Length"]["from"], ch["Length"]["to"], ch["Length"]["diff"]) == (100, 102, 2)
    assert ch["Height / plate thickness"]["diff"] == pytest.approx(0.15)
    assert set(ch) == {"Length", "Height / plate thickness"}             # nothing changed by the software itself
    assert r1["params"]["width"] == r0["params"]["width"] and r1["params"]["density"] == r0["params"]["density"]
    assert job["inputs"]["weight"] == actual
    _quality_ok(r1)
    for kind in ("step", "dxf", "pdf", "png"):
        assert _get(job, 1, kind)
    assert [x["rev"] for x in job["revs"]] == ["Rev.00", "Rev.01"]      # every Rev kept
    assert _get(job, 0, "step")


def test_not_ok_with_nothing_typed_or_a_wrong_key_is_refused():
    job = _plate()
    r = client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"length": "", "width": ""}})
    assert r.status_code == 400 and "Nothing was changed" in r.json()["detail"]
    r = client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"diameter": "50"}})
    assert r.status_code == 400


def test_a_3d_that_fails_a_check_is_shown_not_ok_and_never_goes_to_parts():
    from backend.app import master_data
    i3.seed()
    sheets = master_data.tables()
    for row in sheets["Parameters"]:
        if row["parameter"] == "image3d_max_faces":
            row["value"] = 5                                             # a box has 11 faces
    master_data.write(sheets)
    p = project("QF")
    r = _make([P.box_top(), P.box_side(), P.box_side()], length=120, height=40, thickness=3, weight=150, material=ABS,
              body="hollow")
    job = r.json()
    rev = job["revs"][0]
    bad = [c for c in rev["quality"] if not c["ok"]]
    assert rev["quality_ok"] is False and [c["name"] for c in bad] == ["Number of faces"]
    assert "11 faces (limit 5" in bad[0]["text"]
    client.post(f"/api/image3d/{job['id']}/judge", json={"ok": True})
    r = client.post(f"/api/image3d/{job['id']}/to-parts", json={"part_code": "BOX001", "name": "Box", "project_id": p["id"],
                                                                 "process": "injection_moulding"})
    assert r.status_code == 400 and "did not pass the checks" in r.json()["detail"] and "Number of faces" in r.json()["detail"]
    assert not client.get("/api/parts", params={"project_id": p["id"]}).json()["rows"]


def test_the_limits_are_master_data_rows_added_once_never_changed():
    from backend.app import master_data
    assert i3.seed() == 0                               # the shipped master data has them; a copy without them gets them
    rows = {r["parameter"]: r for r in master_data.tables()["Parameters"] if r["parameter"].startswith("image3d_")}
    assert {k: rows[k]["value"] for k in rows} == {"image3d_max_faces": 40, "image3d_min_edge_mm": 0.3,
                                                   "image3d_min_face_mm2": 1, "image3d_weight_tol_pct": 2}
    sheets = master_data.tables()
    for row in sheets["Parameters"]:
        if row["parameter"] == "image3d_weight_tol_pct":
            row["value"] = 3
    master_data.write(sheets)
    assert i3.seed() == 0 and i3.setting("image3d_weight_tol_pct") == 3


def test_shipped_master_data_has_the_rows():
    from openpyxl import load_workbook
    wb = load_workbook(ROOT / "master_data" / "master_data.xlsx", read_only=True)
    names = {r[1] for r in wb["Parameters"].iter_rows(values_only=True)}
    assert {"image3d_max_faces", "image3d_min_edge_mm", "image3d_min_face_mm2", "image3d_weight_tol_pct"} <= names


# ---------- OK -> table -> Parts ----------

def test_ok_suggests_the_next_code_and_moves_the_part_through_the_normal_import():
    p = project("TC")
    add_part(p, code="MUG010")                          # a made-up part already in Parts
    job = _cup(weight=None)
    job = _cup(weight=job["revs"][0]["metrics"]["weight_g"])
    j = client.post(f"/api/image3d/{job['id']}/judge", json={"ok": True}).json()
    assert j["suggested"] == {"part_code": "MUG011", "name": "Test mug"}
    r = client.post(f"/api/image3d/{job['id']}/to-parts", json={"part_code": "MUG011X", "name": "Test mug",
                                                                 "project_id": p["id"], "process": "injection_moulding"})
    assert r.status_code == 200, r.text
    moved = r.json()["moved"]
    assert moved["part_code"] == "MUG011X" and moved["rev"] == "Rev.00"
    part = client.get(f"/api/parts/{moved['part_id']}").json()
    assert part["part_code"] == "MUG011X" and part["material"] == ABS and part["process"] == "injection_moulding"
    again = client.post(f"/api/image3d/{job['id']}/to-parts", json={"part_code": "X", "name": "X", "project_id": p["id"],
                                                                     "process": "injection_moulding"})
    assert again.status_code == 400 and "already in Parts" in again.json()["detail"]
    assert client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"height": "70"}}).status_code == 400


def test_move_to_parts_needs_ok_first_and_all_fields():
    p = project("TP")
    job = _plate()
    body = {"part_code": "PLT001", "name": "Plate", "project_id": p["id"], "process": "sheet_metal_progressive"}
    assert "judge the 3D as OK" in client.post(f"/api/image3d/{job['id']}/to-parts", json=body).json()["detail"]
    client.post(f"/api/image3d/{job['id']}/judge", json={"ok": True})
    assert client.post(f"/api/image3d/{job['id']}/to-parts", json=body | {"process": ""}).status_code == 400
    assert client.post(f"/api/image3d/{job['id']}/to-parts", json=body | {"part_code": ""}).status_code == 400
    assert client.post(f"/api/image3d/{job['id']}/to-parts", json=body).status_code == 200


# ---------- clear messages, no crash ----------

@pytest.mark.parametrize("photos, form, msg", [
    ([P.cup_top(), P.cup_side()], {}, "3 to 10 photos"),
    ([P.cup_top()] * 11, {}, "3 to 10 photos"),
    ([P.blank(), P.blank(), P.blank()], {}, "no part was found"),
    ([P.cut_off(), P.cup_side(), P.cup_top()], {}, "Photo 1: the part touches the edge of the photo"),
    ([P.cup_top()] * 3, {"material": "Unobtainium"}, "not in Master data"),
    ([P.cup_top()] * 3, {"weight": "abc"}, "must be a number"),
    ([P.cup_top()] * 3, {"length": "-5"}, "more than 0"),
])
def test_wrong_input_gives_a_plain_message(photos, form, msg):
    base = {"length": 86, "height": 73, "thickness": 2.5, "weight": 50, "material": ABS}
    before = len(list(i3._root().glob("*/job.json")))
    r = _make(photos, **(base | form))
    assert r.status_code == 400 and msg in r.json()["detail"], r.text
    assert len(list(i3._root().glob("*/job.json"))) == before            # no 3D and no part made


def test_a_file_that_is_not_a_photo_is_refused():
    files = [("photos", ("a.step", b"x", "application/octet-stream"))] * 3
    r = client.post("/api/image3d", files=files, data={"length": 1, "height": 1, "thickness": 1, "weight": 1, "material": ABS})
    assert r.status_code == 400 and "not a photo" in r.json()["detail"]


def test_unknown_job_and_files_are_refused_cleanly():
    assert client.get("/api/image3d/../../etc").status_code in (400, 404)
    assert client.get("/api/image3d/" + "0" * 32).status_code == 400
    job = _plate()
    assert client.get(f"/api/image3d/{job['id']}/rev/5/step").status_code == 400
    assert client.get(f"/api/image3d/{job['id']}/rev/0/exe").status_code == 400


def test_the_page_script_is_valid_javascript():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run([node, "--check", str(ROOT / "frontend" / "image-to-3d.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_master_data_without_the_rows_gets_them_once(monkeypatch):
    from backend.app import master_data
    sheets = master_data.tables()
    sheets["Parameters"] = [r for r in sheets["Parameters"] if not r["parameter"].startswith("image3d_")]
    master_data.write(sheets)
    assert i3.setting("image3d_max_faces") == 40                       # read -> the missing rows are added
    assert i3.seed() == 0
    assert sum(r["parameter"].startswith("image3d_") for r in master_data.tables()["Parameters"]) == 4


# ---- 2 Jan 2027: his rules "the app should give 3D from the photos; sizes only improve it" and "all 5 sizes in the
# size table, each row with the size marked on my photo and on the 3D, and I fill as many as I can" ----

CUP3 = [P.cup_side(), P.cup_side(handle=False), P.cup_top()]
CUP_LEFT = [(-23, 0), (-23, 6), (-18, 14), (-30, 20), (-40, 45), (-43, 73)]      # the drawn cup, 5 px/mm, 600 x 600


def _px(x, y):
    return [(300 + x * 5) / 600, (520 - y * 5) / 600]


def test_photos_alone_give_a_3d_with_no_sizes_weight_or_material():
    r = _make(CUP3)
    assert r.status_code == 200, r.text
    job = r.json()
    rev = job["revs"][0]
    p = rev["params"]
    assert job["reading"]["shape"] == "round" and p["scale_known"] is False
    assert p["diameter"] == 100 and p["height"] == pytest.approx(100 * 73 / 86, rel=0.06)   # the photo's proportions
    assert any("scale is not known" in n for n in job["reading"]["notes"])
    assert rev["metrics"]["density"] is None and rev["metrics"]["weight_g"] is None and rev["metrics"]["volume_cm3"] > 0
    assert rev["check"]["ok"] is None and "No weight check yet" in rev["check"]["text"]
    assert job["judgement"] == ""
    _quality_ok(rev)
    for kind in ("step", "dxf", "pdf", "png"):
        assert _get(job, 0, kind)
    assert "Scale" in "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(_get(job, 0, "pdf"))).pages)


def test_one_typed_size_sets_the_scale():
    job = _make(CUP3, height=73).json()
    p = job["revs"][0]["params"]
    assert p["scale_known"] is True and p["height"] == 73
    assert p["diameter"] == pytest.approx(86, rel=0.06)


def test_size_table_has_all_5_sizes_each_with_a_photo_and_a_3d_picture():
    job = _make(CUP3).json()
    rev = job["revs"][0]
    assert [(d["no"], d["key"]) for d in rev["dims"]] == [("D1", "diameter"), ("D2", "base_diameter"), ("D3", "height"),
                                                          ("D4", "wall"), ("W", "weight")]
    assert rev["dims"][1]["value"] == pytest.approx(100 * 23 / 43, rel=0.12)     # foot read from the photo
    for d in rev["dims"]:
        for kind in ("photo", "model"):
            r = client.get(f"/api/image3d/{job['id']}/rev/0/size/{d['key']}/{kind}.png")
            assert r.status_code == 200 and r.content[:4] == b"\x89PNG", (d["key"], kind)
    assert client.get(f"/api/image3d/{job['id']}/rev/0/size/bogus/photo.png").status_code == 400
    assert client.get(f"/api/image3d/{job['id']}/rev/0/size/height/other.png").status_code == 400
    plate = _plate()
    dm = {d["key"]: d for d in plate["revs"][0]["dims"]}
    assert list(dm) == ["length", "width", "height", "wall", "weight"] and dm["wall"]["value"] is None   # solid plate
    for key in dm:
        assert client.get(f"/api/image3d/{plate['id']}/rev/0/size/{key}/model.png").status_code == 200


def test_he_fills_only_some_sizes_and_the_next_3d_is_still_made():
    job = _make(CUP3).json()
    h0 = job["revs"][0]["params"]["height"]
    r = client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"diameter": "86", "base_diameter": "",
                                                                           "height": "", "wall": "2.5", "weight": ""}})
    assert r.status_code == 200, r.text
    job = r.json()
    r1 = job["revs"][1]
    p = r1["params"]
    assert p["diameter"] == 86 and p["scale_known"] is True and p["wall"] == 2.5
    assert p["height"] == pytest.approx(h0 * 0.86, abs=0.05)              # the first typed size set the scale
    ch = {x["label"]: x for x in r1["changes"]}
    assert "scale" in ch["Height"]["why"] and "scale" in ch["Foot diameter"]["why"]
    r = client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"material": ABS, "weight": "50"}})
    assert r.status_code == 200, r.text
    r2 = r.json()["revs"][2]
    assert r2["metrics"]["density"] == pytest.approx(i3._density(ABS)) and r2["check"]["diff_pct"] is not None
    assert r2["params"]["diameter"] == 86 and r2["params"]["height"] == p["height"]      # sizes kept


def test_a_wall_typed_on_a_solid_part_makes_it_hollow():
    job = _plate()
    r = client.post(f"/api/image3d/{job['id']}/revision", json={"values": {"wall": "1.5"}})
    assert r.status_code == 200, r.text
    r1 = r.json()["revs"][1]
    assert r1["params"]["hollow"] is True and r1["params"]["wall"] == 1.5
    assert r1["metrics"]["volume_cm3"] < job["revs"][0]["metrics"]["volume_cm3"]
    assert {d["key"]: d for d in r1["dims"]}["wall"]["value"] == 1.5


def test_wall_too_big_for_the_outline_names_the_photo_and_still_gives_a_solid_3d():
    r = _make(CUP3, length=86, thickness=60, body="hollow")
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["revs"][0]["params"]["hollow"] is False
    assert any("photo 1" in n for n in job["reading"]["notes"]), job["reading"]["notes"]
    outer = np.array([[10.0, 0.0], [40.0, 50.0]])
    assert "Your wall (2.5 mm) is fine" in i3._closing_text(outer, 2.5, "photo 4")


def test_he_can_choose_which_photo_is_the_side_view():
    job = _make(CUP3, length=86).json()
    r = client.post(f"/api/image3d/{job['id']}/outline", json={"roles": {"1": "none", "2": "side", "3": "top"}, "photo": 2})
    assert r.status_code == 200, r.text
    job = r.json()
    r1 = job["revs"][1]
    assert r1["rev"] == "Rev.01" and r1["params"]["outline_from"] == "photo 2" and r1["params"]["diameter"] == 86
    assert "outline from photo 2" in r1["changes"][0]["text"]
    assert job["reading"]["photos"][0]["role"] == i3.ROLES["none"]
    assert job["reading"]["handle"] is None                              # photo 2 has no handle
    _quality_ok(r1)
    r = client.post(f"/api/image3d/{job['id']}/outline", json={"roles": {"1": "bogus"}, "photo": 1})
    assert r.status_code == 400


def test_his_clicked_outline_and_handle_points_make_the_3d():
    job = _make(CUP3, length=86).json()
    body = {"roles": {"1": "side"}, "photo": 1, "points": [_px(x, y) for x, y in CUP_LEFT], "other": _px(43, 73),
            "handle": [_px(48, 62), _px(58, 47), _px(48, 32)]}
    r = client.post(f"/api/image3d/{job['id']}/outline", json=body)
    assert r.status_code == 200, r.text
    r1 = r.json()["revs"][1]
    p = r1["params"]
    assert p["diameter"] == 86 and p["height"] == pytest.approx(73, abs=0.6)   # height from his clicks: 365 / 430 px
    assert p["handle"]["side"] == "right" and p["handle"]["reach"] == pytest.approx(58 / 43, abs=0.02)
    assert p["handle"]["z_top"] > p["handle"]["z_bottom"]
    assert p["profile"][0][1] == pytest.approx(23 / 43, abs=0.03) and p["profile"][-1][1] == pytest.approx(1, abs=0.01)
    assert "your 6 points" in r1["changes"][0]["text"]
    _quality_ok(r1)
    r = client.post(f"/api/image3d/{job['id']}/outline", json=body | {"points": body["points"][:3]})
    assert r.status_code == 400 and "at least 5 points" in r.json()["detail"]
    r = client.post(f"/api/image3d/{job['id']}/outline", json=body | {"other": None})
    assert r.status_code == 400 and "other side" in r.json()["detail"]


def test_light_part_on_a_grey_table_is_read_by_its_edges():
    """His white cup on a grey table (2 Jan 2027), made up: the colour method alone found a fifth of it."""
    from PIL import Image, ImageDraw
    im = Image.open(io.BytesIO(P.pale_cup_side())).convert("RGB")
    truth = Image.new("L", im.size, 0)
    ImageDraw.Draw(truth).polygon([(300 + x * 5, 520 - y * 5) for x, y in CUP_LEFT + [(-x, y) for x, y in reversed(CUP_LEFT)]], fill=1)
    t = np.array(truth) > 0
    m = i3.silhouette(im)
    c = i3._colour_mask(np.asarray(im, dtype=float))
    iou = (m & t).sum() / (m | t).sum()
    assert iou >= 0.85 and iou > 2 * (c & t).sum() / (c | t).sum()
    ys, xs = np.nonzero(m)
    assert ys.max() <= 525 and xs.min() >= 80 and xs.max() <= 520       # not the light spot, not the shadow


# ---- 2 Jan 2027: "the cup is only an example, many shapes will come": other made-up shapes, photos only + one size ----

@pytest.mark.parametrize("photos, form, shape, truth_cm3, tol_pct", [
    ([P.shaft_side(), P.shaft_top(), P.shaft_side()], {"length": 40, "body": "solid"}, "round",
     (3.14159265 * 20 ** 2 * 30 + 3.14159265 * 12.5 ** 2 * 50) / 1000, 5),
    ([P.plate_top(), P.plate_side(), P.plate_side()], {"length": 100}, "flat", (100 * 50 * 6 - 2 * 3.14159265 * 25 * 6) / 1000, 6),
    ([P.box_top_real(), P.box_side(), P.box_side()], {"length": 120}, "flat", 120 * 80 * 40 / 1000, 4),
    ([P.bracket_top(), P.bracket_side(), P.bracket_side()], {"length": 100}, "flat",
     (100 * 25 + 25 * 35 - 2 * 3.14159265 * 16) * 4 / 1000, 8),
])
def test_other_shapes_from_photos_and_one_size(photos, form, shape, truth_cm3, tol_pct):
    r = _make(photos, **form)
    assert r.status_code == 200, r.text
    job = r.json()
    rev = job["revs"][0]
    assert job["reading"]["shape"] == shape
    assert rev["metrics"]["volume_cm3"] == pytest.approx(truth_cm3, rel=tol_pct / 100)
    assert [d["no"] for d in rev["dims"]] == ["D1", "D2", "D3", "D4", "W"]
    _quality_ok(rev)


def test_l_bracket_outline_is_6_lines_and_2_round_holes():
    job = _make([P.bracket_top(), P.bracket_side(), P.bracket_side()], length=100).json()
    o = job["reading"]["outline"]
    assert len(o["outer"]) - 1 == 6 and len(o["circles"]) == 2 and not o["holes"]


def test_odd_flat_part_keeps_its_slot_as_a_hole():
    job = _make([P.odd_top(), P.odd_side(), P.odd_side()], length=120).json()
    o = job["reading"]["outline"]
    assert len(o["holes"]) == 1 and not o["circles"] and not o["rectangle"]
    assert job["revs"][0]["params"]["height"] == pytest.approx(10, rel=0.08)
    _quality_ok(job["revs"][0])


def test_cup_made_as_flat_is_told_and_can_be_changed_to_round():
    """2 Jan 2027, his laptop: the cup photos with Shape = Flat / box and Body = Hollow gave a straight tube of short lines
    (51 faces). Now the app says the photos look round, a round top view is one circle, and he can change the shape."""
    job = _make([P.cup_top(), P.cup_side(), P.cup_side(handle=False)], shape="flat", body="hollow").json()
    rev = job["revs"][0]
    assert job["reading"]["shape"] == "flat" and job["reading"]["seen_shape"] == "round"
    assert any(n.startswith("NOTE: the photos look like a ROUND") and "straight tube" in n for n in job["reading"]["notes"])
    assert job["reading"]["outline"]["circle"] is not None and rev["faces"] <= 6     # one circle, not short lines
    _quality_ok(rev)
    r = client.post(f"/api/image3d/{job['id']}/outline", json={"shape": "round"})
    assert r.status_code == 200, r.text
    job = r.json()
    r1 = job["revs"][1]
    assert r1["params"]["shape"] == "round" and r1["params"]["hollow"] is True and r1["params"]["handle"]
    assert "Flat / box → Round" in r1["changes"][0]["text"]
    assert not any(n.startswith("NOTE: the photos look like") for n in job["reading"]["notes"])
    assert [d["key"] for d in r1["dims"]] == ["diameter", "base_diameter", "height", "wall", "weight"]
    _quality_ok(r1)
    assert client.post(f"/api/image3d/{job['id']}/outline", json={"shape": "oval"}).status_code == 400


def test_auto_shape_gives_no_shape_note():
    job = _make(CUP3).json()
    assert job["reading"]["seen_shape"] == "round"
    assert not any(n.startswith("NOTE: the photos look like") for n in job["reading"]["notes"])


# ---- 2 Jan 2027: his Rev.01 could not go to Parts (a 0.5 mm² face) and the 3D did not look smooth ----

def test_handle_low_end_joins_above_the_floor_so_no_tiny_face():
    job = _make(CUP3, length=86, thickness=2.5, body="hollow").json()
    p = dict(job["revs"][0]["params"])
    p["handle"] = dict(p["handle"]) | {"z_bottom": 0.05}                # lower end read at the foot, as on his cup
    shape = i3.build(p)
    assert len(shape.Solids()) == 1 and shape.isValid()
    assert min(f.Area() for f in shape.Faces()) >= 1.0                  # no sliver left by the inside cut


def test_small_waves_of_the_photo_outline_are_smoothed_but_the_foot_stays():
    rows = 300
    z = np.linspace(0, 1, rows)                                          # bottom first
    r = np.where(z < 0.12, 45.0, np.where(z < 0.25, 35.0, 35 + 60 * (z - 0.25)))   # foot, stem, widening bowl
    r = r + np.where((z > 0.85) & (z < 0.9), -1.5, 0.0)                  # a 1.5 px dip at the gold band
    prof = np.array(i3._profile(r[::-1]))                                # _profile takes the top row first
    top = prof[prof[:, 0] > 0.6][:, 1]
    assert np.all(np.diff(top) > -0.004)                                 # the dip is gone: the bowl only widens
    assert prof[2, 1] > prof[8, 1] + 0.05                                # the foot is still wider than the stem


def test_viewer_gives_a_small_part_a_finer_mesh_and_smooth_shading():
    from backend.app import viewer
    import tempfile
    cyl = cq.Workplane("XY").circle(40).extrude(60).val()
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "c.step"
        cq.exporters.export(cyl, str(path))
        stl = viewer.step_stl(path.read_bytes())
    n = int.from_bytes(stl[80:84], "little")
    assert n > 150                                                       # about 6 degrees a step round the circle
    html = (Path(__file__).resolve().parents[1] / "frontend" / "viewer.html").read_text()
    assert "smoothNormals(pos, nor)" in html


# ---- 2 Jan 2027: "cup handle picture not matching with original photo ... applicable to future shape also", and the foot
# looked rounder than the real cup ----

EAR3 = [P.ear_cup_side(), P.cup_side(handle=False), P.cup_top()]


def test_ear_handle_follows_the_photo_not_a_circle():
    job = _make(EAR3, length=86, thickness=2.5, body="hollow").json()
    hd = job["reading"]["handle"]
    assert hd["from"] == "photo" and hd["side"] == "right" and len(hd["path"]) >= 5
    path = np.array(hd["path"])
    assert path[0][1] > 0.8 and path[-1][1] < 0.5                        # joins high under the rim and low down
    assert path[:, 0].max() == pytest.approx(62 / 43, abs=0.12)           # goes out as far as in the photo
    top_z = path[int(np.argmax(path[:, 1]))][1]
    assert top_z > 0.88                                                  # curls up over, near the rim
    c = path.mean(axis=0)                                                # not one circle: the distances differ a lot
    dist = np.hypot(*(path - c).T)
    assert dist.std() / dist.mean() > 0.15
    rev = job["revs"][0]
    _quality_ok(rev)
    assert rev["metrics"]["bbox_mm"]["x"] == pytest.approx(43 + 62, rel=0.08)   # body half + handle reach


def test_foot_seen_from_above_keeps_its_width_at_the_bottom():
    job = _make(EAR3, length=86).json()
    prof = job["reading"]["profile"]
    assert prof[0][1] == pytest.approx(23 / 43, abs=0.04)                # the foot's bottom, not the ellipse below it
    assert prof[0][1] >= max(q[1] for q in prof[:4]) - 0.01              # widest at the bottom: no bulb


def test_his_clicks_along_the_handle_make_its_line():
    job = _make(EAR3, length=86, thickness=2.5, body="hollow").json()
    clicks = [(41, 66), (50, 71), (58, 70), (62, 64), (61, 55), (56, 45), (46, 35), (33, 27)]
    body = {"roles": {"1": "side"}, "photo": 1, "points": [_px(x, y) for x, y in CUP_LEFT], "other": _px(43, 73),
            "handle": [[(280 + x * 5) / 640, (520 - z * 5) / 600] for x, z in clicks]}
    body["points"] = [[(280 + x * 5) / 640, (520 - y * 5) / 600] for x, y in CUP_LEFT]
    body["other"] = [(280 + 43 * 5) / 640, (520 - 73 * 5) / 600]
    r = client.post(f"/api/image3d/{job['id']}/outline", json=body)
    assert r.status_code == 200, r.text
    r1 = r.json()["revs"][1]
    hd = r1["params"]["handle"]
    assert hd["from"] == "your clicks" and len(hd["path"]) == 8 and hd["side"] == "right"
    assert hd["path"][0][1] > hd["path"][-1][1]                          # top joint first
    _quality_ok(r1)
    bad = body | {"handle": body["handle"][:2]}
    r = client.post(f"/api/image3d/{job['id']}/outline", json=bad)
    assert r.status_code == 400 and "3 to 12 points" in r.json()["detail"]
