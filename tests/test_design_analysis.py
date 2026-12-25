"""Stage 77: Design analysis tab - features of the 3D model and the rules the tool design uses, for every part type.
Synthetic parts only (never a customer's CAD): a 0.5 mm flanged filter panel of the OM00123 kind (4 flanges with open
corners, pressed ribs, plain and countersunk holes, press direction along Y) and a closed tray."""
import cadquery as cq
from fastapi.testclient import TestClient

from backend.app import design_analysis as da
from backend.app import master_data
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
T = 0.5


def _panel():
    """200 x 150 panel, 3 pressed ribs, 2 plain Ø6.5 holes, 2 countersunk holes (Ø8.45 at the face, Ø5 at the bottom of
    the cone), 4 flanges 8 high that do not meet at the corners; turned so the press direction is Y."""
    plate = cq.Workplane("XY").box(200, 150, T).translate((0, 0, -T / 2))
    for y in (-40, 0, 40):
        rib = cq.Workplane("XY").box(100, 10, 3).edges("|X and >Z").fillet(1.4).translate((0, y, 1.5)).faces("<Z").shell(-T)
        plate = plate.cut(cq.Workplane("XY").box(100 - 2 * T, 10 - 2 * T, 3).translate((0, y, 1.5 - T))).union(rib)
    plate = plate.cut(cq.Workplane("XY").pushPoints([(-80, -60), (80, -60)]).circle(3.25).extrude(5, both=True))
    prof = [(12, 0), (4.225, 0), (2.5, -1.75), (2.858, -2.099), (4.436, -0.5), (12, -0.5)]
    for x in (-80, 80):
        plate = plate.cut(cq.Workplane("XY").center(x, 60).circle(12).extrude(5, both=True))
        plate = plate.union(cq.Workplane("XZ").polyline(prof).close().revolve(360, (0, 0, 0), (0, 1, 0)).translate((x, 60, 0)))
    for y in (-75 + T / 2, 75 - T / 2):
        plate = plate.union(cq.Workplane("XY").box(190, T, 8).translate((0, y, -4)))
    for x in (-100 + T / 2, 100 - T / 2):
        plate = plate.union(cq.Workplane("XY").box(T, 140, 8).translate((x, 0, -4)))
    return plate.clean().val().rotate((0, 0, 0), (1, 0, 0), 90)


def _add(tmp_path, shape, code, material="CRCA IS 513 CR1 / D (DC01)", process="sheet_metal_multistage"):
    path = tmp_path / f"{code}.step"
    cq.exporters.export(cq.Workplane().add(shape), str(path))
    p = project(code)
    with open(path, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (path.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    return r.json()["part_ids"][0]


def test_panel_features_by_rule():
    """Holes through the sheet (plain and formed, formed pierced at the smallest Ø), ribs kept, flanges only at the part
    edge (not the rib walls), corners open when the flanges do not meet, press direction from the largest flat face."""
    f = da.sheet_shape_features(_panel(), T)
    assert f["press_axis"] == "y"
    assert sorted(round(d, 2) for d in f["plain"]) == [6.5, 6.5]
    assert sorted((round(h["top_d"], 2), round(h["pierce_d"], 2)) for h in f["formed"]) == [(8.45, 5.0), (8.45, 5.0)]
    assert f["ribs"] == 3
    assert len(f["flanges"]) == 4 and all(x["height_mm"] == 8 for x in f["flanges"])
    assert (f["corners_closed"], f["corners_open"]) == (0, 4)


def test_closed_tray_corners_and_rule_in_master_data(monkeypatch):
    tray = cq.Workplane("XY").box(200, 150, 8).faces(">Z").shell(-T).val()
    f = da.sheet_shape_features(tray, T)
    assert (len(f["flanges"]), f["corners_closed"], f["corners_open"]) == (4, 4, 0)
    # the limit is a Parameters row: a far larger 'closed' gap makes the open panel corners count as closed
    params = master_data.parameters("sheet_metal") | {"analysis_corner_closed_t_factor": 40}
    monkeypatch.setattr(master_data, "parameters", lambda pt: params if pt == "sheet_metal" else {})
    f = da.sheet_shape_features(_panel(), T)
    assert (f["corners_closed"], f["corners_open"]) == (4, 0)


def test_seed_is_idempotent_and_shipped():
    assert da.seed() == 0                      # the shipped master data has the rows already
    p = master_data.parameters("sheet_metal")
    assert {"analysis_flange_min_t_factor", "analysis_corner_near_mm", "analysis_corner_closed_t_factor"} <= set(p)
    assert "analysis_round_min_span_deg" in master_data.parameters("plastic")


def test_sheet_part_page_and_pdf(tmp_path):
    pid = _add(tmp_path, _panel(), "DA-PNL")
    r = client.get(f"/api/parts/{pid}/design-analysis")
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["part_type"] == "sheet_metal"
    rows = {r["name"]: r for s in a["sections"] for r in s["rows"]}
    assert rows["Plain holes (pierced)"]["value"] == 2 and "2 × Ø6.5" in rows["Plain holes (pierced)"]["note"]
    assert rows["Formed holes (countersunk / extruded)"]["value"] == 2
    assert rows["Pressed ribs / beads / embosses"]["value"] == 3
    assert rows["Flanges at the part edge"]["value"] == 4
    assert rows["Flange corners"]["value"] == "0 closed · 4 open"
    assert rows["Press direction"]["value"] == "Y"
    keys = {g["key"] for g in a["logic"]}
    assert {"sheet_rules", "sheet_checks", "operations", "hole_rules", "sizes", "bom"} <= keys
    for g in a["logic"]:                       # every rule row says where it comes from
        assert all(r["source"] for r in g["rows"]), g["key"]
    sizes = next(g for g in a["logic"] if g["key"] == "sizes")["rows"]
    assert not any(r["unit"] in ("h", "INR") for r in sizes)          # hours and money are the cost tab
    assert any(r["parameter"] for r in a["rules"])
    pdf = client.get(f"/api/parts/{pid}/design-analysis.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert "design_analysis.pdf" in pdf.headers["content-disposition"]


def test_moulded_part_features_and_logic():
    pid = add_part(project("DA2"), code="DA-PC")                     # sample plastic cover (synthetic sample)
    a = client.get(f"/api/parts/{pid}/design-analysis").json()
    rows = {r["name"]: r for s in a["sections"] for r in s["rows"]}
    assert rows["Opening direction"]["value"] in ("X", "Y", "Z")
    assert rows["Holes (round, through or blind)"]["value"] >= 1
    assert "Low-draft wall area" in rows and "Corner radii (fillets)" in rows
    keys = {g["key"] for g in a["logic"]}
    assert {"concept", "simulation", "sizes"} <= keys


def test_assembly_has_no_design_analysis():
    r = client.post("/api/assembly-examples", json={"which": "motor"})
    assert r.status_code == 200, r.text
    motor = next(x for x in r.json()["motor"]["rows"] if x["name"] == "dc_motor")
    pid = motor.get("part_id") or motor.get("id")
    assert client.get(f"/api/parts/{pid}/design-analysis").status_code == 400


def test_parts_filters_in_two_rows():
    html = open("frontend/parts.html", encoding="utf-8").read()
    form = html[html.index('id="filters"'):html.index("</form>")]
    assert form.count('class="frow"') == 2
    head = html[:html.index('id="filters"')]
    assert "Every part with its revisions" not in head and 'class="kicker"' not in head   # no title block above the filters
    assert head.count('<h1 class="ph-title">') == 0 and '<h1 class="ph-title">Part</h1>' in form   # PR #129: the title sits in the filter row
    for name in ("q", "project_id", "process", "status", "sourcing", "rev", "sort", "target_min", "target_max", "file_missing",
                 "rm_min", "rm_max", "rm_missing", "tool_min", "tool_max", "tool_missing"):
        assert f'name="{name}"' in form, name
    js = open("frontend/part-page.js", encoding="utf-8").read()
    assert '"input", "analysis", "sim", "strip", "stages", "design",' in js      # Design analysis comes before Tool design
