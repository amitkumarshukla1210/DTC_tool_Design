"""Stage 77b: pressed ribs / beads are formed, not bent - for every ribbed part, saved or new.

A ribbed panel's rib walls were unfolded as bend lines: the flat pattern had 19 bends and 15 false holes, the bend groups
gave one bending die per rib wall (37 dies, ₹63.9 lakh on a 3-rib panel). Rule: the ribs (openings of the main face closed
over by steel, not holes through the sheet - Parameters hole_*) and the formed holes are filled flat before the unfold,
the bend count and the drawn check; the ribs get the Sheet operation 'form' (Rib / bead forming, EXAMPLE) with its own
die BOM. Synthetic parts only."""
import cadquery as cq
from fastapi.testclient import TestClient

from backend.app import die_cost, geometry, mould_db, station_plan, tool_design
from backend.app.main import app
from backend.app.unfold import unfold
from tests.test_rm_cost import project

client = TestClient(app)
T = 0.5


def ribbed_panel(ribs=True, holes=True):
    """0.5 mm sheet-metal panel 200 x 150 as a CAD sheet-metal model: one shell with R1 bends, 4 flanges 8 high with
    corner reliefs (open corners), 3 pressed ribs 100 x 10 x 3, 2 plain Ø6.5 and 2 countersunk holes; press along Y."""
    p = (cq.Workplane("XY").box(200, 150, 8).translate((0, 0, -4)).edges("|X or |Y").edges(">Z").fillet(1.5)
         .faces("<Z").shell(-T))
    for x in (-100, 100):
        for y in (-75, 75):
            p = p.cut(cq.Workplane("XY").box(10, 10, 30).translate((x, y, 0)))
    if ribs:
        for y in (-40, 0, 40):
            rib = cq.Workplane("XY").box(100, 10, 3).edges("|X and >Z").fillet(1.4).translate((0, y, 1.5)).faces("<Z").shell(-T)
            p = p.cut(cq.Workplane("XY").box(100 - 2 * T, 10 - 2 * T, 3).translate((0, y, 1.5 - T))).union(rib)
    if holes:
        p = p.cut(cq.Workplane("XY").pushPoints([(-80, -60), (80, -60)]).circle(3.25).extrude(5, both=True))
        prof = [(12, 0), (4.225, 0), (2.5, -1.75), (2.858, -2.099), (4.436, -0.5), (12, -0.5)]
        for x in (-80, 80):
            p = p.cut(cq.Workplane("XY").center(x, 60).circle(12).extrude(5, both=True))
            p = p.union(cq.Workplane("XZ").polyline(prof).close().revolve(360, (0, 0, 0), (0, 1, 0)).translate((x, 60, 0)))
    return p.clean().val().rotate((0, 0, 0), (1, 0, 0), 90)


def test_ribs_are_filled_before_the_unfold():
    s = ribbed_panel()
    assert len(unfold(s, T, 0.33)["bends"]) > 4                # rib walls read as bends: the old fault
    flat, info = tool_design.flatten_ribs(s, T)
    assert info["ribs"] == 3 and abs(info["rib_h"] - 3) < 0.05 and abs(info["rib_len"] - 3 * 216) < 1
    u = unfold(flat, T, 0.33)
    assert len(u["bends"]) == 4 and len(u["holes"]) == 4          # the 4 flanges; 2 plain + 2 formed holes
    assert tool_design.flatten_ribs(s, T)[0] is flat               # once per 3D file
    plain = ribbed_panel(ribs=False, holes=False)
    assert tool_design.flatten_ribs(plain, T)[0] is plain          # a part without ribs is not touched


def test_collar_hole_is_not_a_rib():
    """A deep extruded collar (deeper than hole_form_depth_t_factor x t) is empty across its middle: kept as a hole."""
    t = 1.0
    pl = cq.Workplane("XY").box(150, 100, t).translate((0, 0, -t / 2))
    pl = pl.cut(cq.Workplane("XY").center(-40, 0).circle(11).extrude(5, both=True)) \
        .union(cq.Workplane("XY").center(-40, 0).circle(11).circle(10).extrude(-6))
    rib = cq.Workplane("XY").box(60, 10, 3).edges("|X and >Z").fillet(2).translate((35, 0, 1.5)).faces("<Z").shell(-t)
    pl = pl.cut(cq.Workplane("XY").box(60 - 2 * t, 10 - 2 * t, 3).translate((35, 0, 1.5 - t))).union(rib).clean()
    flat, info = tool_design.flatten_ribs(pl.val(), t)
    assert info["ribs"] == 2 and info["lips"] == 1                 # the rib and the turned-up edge of the hole: both formed (26 Dec 2026)
    assert len(geometry.sheet_features(flat, t)["holes"]) == 1


def test_progressive_forms_ribs_while_flat():
    fp = {"outline": [[0, 0], [100, 0], [100, 50], [0, 50], [0, 0]], "holes": [], "length_mm": 100, "width_mm": 50,
          "bends": [{"line": [[80, -0.5], [80, 50.5]], "far_side": [90, 25], "angle_deg": 90, "inner_radius_mm": 1}]}
    names = [s["ops"][0] for s in station_plan.progressive(fp, ["pierce", "form", "bend"])["stations"]]
    assert names.index("form") < names.index("bend")


def test_seed_is_shipped():
    assert die_cost.seed_rib_forming() == {"added": 0} and die_cost.seed_form_count() == {"changed": 0}
    op = next(r for r in mould_db.tables()["sheet_operations"] if r["code"] == "form")
    assert op["condition"] == "ribs > 0" and op["is_example"]
    els = {r["element"] for r in mould_db.tables()["bom_elements"] if r["operations"] == "form"}
    assert {"Rib forming punch", "Rib forming die insert", "Pressure pad (rib forming)", "Die plate (rib forming)"} <= els


def _add(tmp_path, shape, code, process):
    path = tmp_path / f"{code}.step"
    cq.exporters.export(cq.Workplane().add(shape), str(path))
    p = project(code)
    with open(path, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (path.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": "CRCA IS 513 CR1 / D (DC01)", "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    return r.json()["part_ids"][0]


def test_ribbed_panel_dies(tmp_path):
    """Stage dies: blank + pierce, rib forming, one bending die for the four flanges - not one per rib wall."""
    pid = _add(tmp_path, ribbed_panel(), "RIB-M", "sheet_metal_multistage")
    st = client.get(f"/api/parts/{pid}/sheet-tools").json()
    assert st["features"]["ribs"] == 3 and st["features"]["bends"] == 4 and st["features"]["hole_count"] == 4
    assert [o["code"] for o in st["operations"]] == ["blank", "pierce", "form", "bend"]
    tr = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    assert [d["ops"] for d in tr["dies"]] == [["blank", "pierce"], ["form"], ["bend"]]           # clubbed (die_club)
    form = [ln for ln in tr["lines"] if ln.get("die_key") == "form"]
    assert {"Rib forming punch", "Rib forming die insert"} <= {ln["element"] for ln in form}
    assert next(ln for ln in form if ln["element"] == "Rib forming punch")["quantity"] == 5         # 3 ribs and 2 collared holes (27 Dec 2026)
    des = client.get(f"/api/parts/{pid}/tool-design")
    assert des.status_code == 200, des.text
    rib_die = next(x for x in des.json()["tools"] if "Rib" in x["name"])
    assert any(n.startswith("Ribs, beads and turned-up edges: 5 feature(s)") for n in rib_die["notes"])      # made now, not left to the designer (27 Dec 2026)
    a = client.get(f"/api/parts/{pid}/design-analysis").json()
    rows = {r["name"]: r for s in a["sections"] for r in s["rows"]}
    assert rows["Bends (folds)"]["value"] == 4 and rows["Pressed ribs / beads / embosses"]["value"] == 3


def test_ribbed_panel_progressive(tmp_path):
    pid = _add(tmp_path, ribbed_panel(), "RIB-P", "sheet_metal_progressive")
    tr = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    assert len(tr["dies"]) == 1 and "form" in tr["dies"][0]["ops"]
    des = client.get(f"/api/parts/{pid}/tool-design").json()["tools"][0]
    st = next(n for n in des["notes"] if n.startswith("Progressive die stations"))
    assert st.index("Form ribs") < st.index("Form bends")


def perforated_panel(n_side, t=T):
    """0.5 mm panel flanged all round with n_side x n_side countersunk (formed) holes on a 20 mm pitch, built from MOVED
    copies of one countersink - so the hole edges carry a location, as in a STEP assembly."""
    W = 20 * n_side + 40
    p = cq.Workplane("XY").box(W, W, 8).translate((0, 0, -4)).edges("|X or |Y").edges(">Z").fillet(1.5).faces("<Z").shell(-t)
    pts = [(-W / 2 + 30 + 20 * i, -W / 2 + 30 + 20 * j) for i in range(n_side) for j in range(n_side)]
    prof = [(6, 0), (3.225, 0), (2.0, -1.2), (2.3, -1.5), (3.6, -0.5), (6, -0.5)]
    p = p.cut(cq.Workplane("XY").pushPoints(pts).circle(6).extrude(5, both=True))
    csk = cq.Workplane("XZ").polyline(prof).close().revolve(360, (0, 0, 0), (0, 1, 0))
    p = p.union(cq.Workplane("XY").pushPoints(pts).eachpoint(lambda loc: csk.val().moved(loc), combine=True))
    return p.clean().val()


def test_many_formed_holes_flatten_fast_and_in_place():
    """Stage 77g: one boolean per opening took minutes on a perforated panel (the part page hung on 'Loading the part');
    the filling patch of a hole whose edges carry a location landed at twice its position, and an inner wire's 'widening'
    shrank it - the flattening was given up. Now: all openings in one boolean, patches in place."""
    import time
    s = perforated_panel(10)                                        # 100 formed holes
    t0 = time.time()
    flat, info = tool_design.flatten_ribs(s, T)
    assert time.time() - t0 < 60                                   # was > 5 min
    assert flat is not s and info["ribs"] == 0 and len(flat.Solids()) == 1
    u = unfold(flat, T, 0.33)
    assert len(u["bends"]) == 4 and len(u["holes"]) == 100
    dia = {round(max(p[0] for p in h) - min(p[0] for p in h), 1) for h in u["holes"]}
    assert dia == {4.0}                                             # pierced at the smallest Ø of the countersink
