"""Flow check finding (real part, stage dies): the strip page told a multi-stage part to "use multi-stage".

Root cause: sheet_layout.strip_layout always checks the progressive strip against strip_max_width_mm and did not know the
part's tool type, so a part already on stage dies got the progressive-die advice as a problem. Now the limit is a
problem only for a progressive die; for stage dies it is a note (the blank is cut first, the strip limit does not apply).
"""

from backend.app import master_data, sheet_layout


def _wide_blank():
    l, w = 470.0, 455.0
    return {"length_mm": l, "width_mm": w, "area_mm2": l * w, "outline": [[0, 0], [l, 0], [l, w], [0, w], [0, 0]], "holes": []}


def test_wide_strip_is_a_problem_only_for_a_progressive_die():
    mx = master_data.parameters("sheet_metal")["strip_max_width_mm"]
    fp = _wide_blank()
    prog = sheet_layout.strip_layout(fp, 0.5, 3, mode="progressive")
    assert prog["best"]["values"]["strip_width_mm"] > mx
    assert len(prog["problems"]) == 1 and "use stage dies (multi-stage)" in prog["problems"][0] and not prog["notes"]
    stage = sheet_layout.strip_layout(fp, 0.5, 3, mode="multi_stage")
    assert stage["problems"] == [] and len(stage["notes"]) == 1
    assert "stage dies" in stage["notes"][0] and "use multi-stage" not in stage["notes"][0]


def test_sample_multi_stage_part_page_and_pack_have_no_strip_problem():
    """End to end on the page API: the stage-die sample bracket (wide progressive strip) shows a note, not a problem."""
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from tests.test_rm_cost import project
    from pathlib import Path
    c = TestClient(app)
    proj = project("SWT")
    f = Path(__file__).resolve().parents[1] / "samples" / "example_bracket_revA.step"
    m = c.post("/api/import/step", files={"file": (f.name, f.read_bytes())}).json()
    c.post(f"/api/import/{m['token']}/commit", json={"project_id": proj["id"], "items": {m["root"]: {
        "material": "Galvanised steel GI", "process": "sheet_metal_multistage", "part_code": "SWT-1"}}})
    pid = next(x["id"] for x in c.get("/api/parts", params={"q": "SWT-1"}).json()["rows"] if x["part_code"] == "SWT-1")
    sl = c.get(f"/api/parts/{pid}/sheet-layout").json()
    assert sl["mode"] == "multi_stage" and sl["strip"]["problems"] == [] and sl["strip"]["notes"]
    r = c.get(f"/api/parts/{pid}/sheet-layout/tool-pack.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
