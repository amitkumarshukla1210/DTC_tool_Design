"""Owner, 26 Dec 2026: "Correct all 7 faults", "note all logic applicable for future parts also". A folded tray whose slots have their edges
turned up was read as a drawn part (the round ends of the slot edges are curved both ways): it got a drawing and a trimming die, a blank
that was too big and wrong weights, and the stages took minutes. Synthetic parts only."""
import io
import time

import cadquery as cq
import ezdxf
import pytest
from pypdf import PdfReader

from backend.app import geometry, register, saved_files, sheet_layout, stage_drawings, stage_parts, station_plan, tool_design
from backend.app.unfold import unfold
from tests.test_side_holes_sheet import _part, client

STAGE = "sheet_metal_multistage"
X = cq.Workplane("XY")


def lip_cell(l, w, t, h, pad=4.0):
    """A small piece of sheet with an opening l x w (round: l == w) whose edge is turned up to height h, with bend radii."""
    slot = lambda grow: X.circle(w / 2 + grow) if l == w else X.slot2D(l + 2 * grow, w + 2 * grow, 90)
    s = X.rect(w + 2 * pad, l + 2 * pad).extrude(t).union(slot(t).extrude(h)).cut(slot(0).extrude(h))
    s = s.edges(cq.selectors.BoxSelector((-w / 2 - 1.5 * t, -l / 2 - 1.5 * t, t - 0.01), (w / 2 + 1.5 * t, l / 2 + 1.5 * t, t + 0.01), boundingbox=True)).fillet(0.5 * t)
    inner = cq.selectors.BoxSelector((-w / 2 - 0.1, -l / 2 - 0.1, -0.01), (w / 2 + 0.1, l / 2 + 0.1, 0.01), boundingbox=True)
    return s.edges(inner).fillet(0.9 * t).val(), w + 2 * pad, l + 2 * pad


def wall(length, height, t, r):
    R = r + t
    return (cq.Workplane("XZ").lineTo(0, t).radiusArc((r, R), -r).lineTo(r, height).lineTo(R, height).lineTo(R, R).radiusArc((0, 0), R).close()
            .extrude(length / 2, both=True))


def tray(L=200.0, W=120.0, t=1.0, h=12.0, high=20.0, slots=5, down=False, tabs=True, holes=True, turned=False):
    """Web at z 0 to t, four folded walls with open corners (one higher), slots with turned-up edges, two collared holes, two plain
    holes, and in the high wall two tabs lanced out and folded outwards."""
    s = X.box(L, W, t, centered=(True, True, False))
    cell, cx, cy = lip_cell(30, 6, t, 3 * t)
    small, sx, sy = lip_cell(10, 10, t, 2 * t)
    put = [(cell, cx, cy, -80 + i * 20 + 40, 0) for i in range(slots)] + ([(small, sx, sy, x, 42) for x in (-60, 60)] if holes else [])
    for c, a, b, x, y in put:
        s = s.cut(X.box(a, b, 3 * t).translate((x, y, 0))).union(c.translate(cq.Vector(x, y, 0)))
    if holes:
        s = s.cut(X.pushPoints([(-85, -45), (85, -45)]).circle(3).extrude(5 * t))
    r = t
    for angle, dist, length, height in ((0, L / 2, W, h), (180, L / 2, W, h), (90, W / 2, L, h), (270, W / 2, L, high)):
        s = s.union(wall(length, height, t, r).translate((dist, 0, 0)).rotate((0, 0, 0), (0, 0, 1), angle))
    if tabs:
        out = -W / 2 - r - t                                              # outer face of the high wall
        tip = out - r - (9 - 1.5707963 * (r + 0.33 * t))                   # as long as the window it is lanced out of
        for x in (-50, 50):
            s = s.cut(X.box(12, 3 * t, 9, centered=(True, True, False)).translate((x, out + t / 2, 8)))
            tab = (cq.Workplane("YZ").moveTo(out + t, 8).radiusArc((out - r, 8 + r + t), -(r + t)).lineTo(tip, 8 + r + t).lineTo(tip, 8 + r).lineTo(out - r, 8 + r)
                   .radiusArc((out, 8), r).close().extrude(6, both=True))
            s = s.union(tab.translate((x, 0, 0)))
    s = s.clean().val()
    if down:
        s = s.rotate(cq.Vector(), cq.Vector(1, 0, 0), 180)
    return s.rotate(cq.Vector(), cq.Vector(0, 1, 0), 90) if turned else s


def test_the_part_is_what_it_should_be():
    s = tray()
    assert s.isValid() and len(s.Solids()) == 1
    assert geometry.drawn_share(s) > 0.001                    # the old test for a drawn part: the slot edges alone passed it


@pytest.mark.parametrize("kind", [{}, {"down": True}, {"turned": True}, {"tabs": False}, {"t": 0.5, "slots": 3}, {"holes": False, "slots": 1}])
def test_flat_shape_keeps_the_metal_and_unfolds(kind):
    s = tray(**kind)
    t = kind.get("t", 1.0)
    flat, info = tool_design.flatten_ribs(s, t)
    n = kind.get("slots", 5) + (2 if kind.get("holes", True) else 0)
    assert info["lips"] == info["ribs"] == n == len(info["forms"]) == sum(q["qty"] for q in info["lip_sizes"]) and geometry.drawn_share(flat) < 0.001
    assert abs(flat.Volume() - s.Volume()) < 0.004 * s.Volume()          # weight in = weight out
    fp = unfold(flat, t, 0.33)
    assert len(fp["bends"]) == (4 if kind.get("tabs") is False else 6)
    assert len(fp["holes"]) == n + (2 if kind.get("holes", True) else 0)
    dev = 1.5707963 * (t + 0.33 * t)
    want = sorted((200 + 2 * (dev + 12 - 2 * t), 120 + 2 * dev + 12 + 20 - 4 * t), reverse=True)
    assert fp["length_mm"] == pytest.approx(want[0], abs=0.1) and fp["width_mm"] == pytest.approx(want[1], abs=0.1)
    blank = geometry.developed_blank(flat, flat.Volume(), {"length": 204, "width": 131, "height": 20}, t)
    assert (blank["length"], blank["width"]) == (pytest.approx(want[0], abs=0.1), pytest.approx(want[1], abs=0.1))
    again = stage_parts.fold(fp, t, set(range(len(fp["bends"]))))         # folded again from the flat sheet it is the same part
    assert again.Volume() == pytest.approx(flat.Volume(), rel=0.01)
    a, b = sorted((again.BoundingBox().xlen, again.BoundingBox().ylen, again.BoundingBox().zlen)), sorted((flat.BoundingBox().xlen, flat.BoundingBox().ylen, flat.BoundingBox().zlen))
    assert a == pytest.approx(b, abs=0.1)


_MADE: dict = {}


def _stages(code, **inputs):
    """The stages of the tray, worked out once for the tests that only look at them (every test has its own data folder)."""
    if code not in _MADE:
        pid = _part(tray(), STAGE, code)
        if inputs:
            assert client.put(f"/api/parts/{pid}", json={"sheet_inputs": inputs}).status_code == 200
        t0 = time.time()
        d, rev, b = stage_parts.for_part(pid)
        _MADE[code] = (register.sheet_tools_result(pid)["features"], d, rev, b, time.time() - t0)
    return _MADE[code]


@pytest.fixture
def made():
    return _stages("LIPTRAY")


@pytest.fixture
def apart():
    """One die for each operation and bend direction (clubbing switched off): every shape in between."""
    return _stages("LIPAPART", club="off")


def test_no_drawing_and_no_trimming_die(made):
    f, _d, _rev, b, _s = made
    codes = [s["codes"] for s in b["stages"]]
    assert codes == [["blank", "pierce"], ["form", "bend"], ["bend"]]       # clubbed (die_club): tabs with the lips, then all four walls
    assert not f["drawn"] and f["draw_depth"] == 0 and f["bends"] == 6


def test_every_stage_shows_only_what_is_made_by_then(apart):
    made = apart
    _pid, _d, _rev, b, _s = made
    assert [s["codes"] for s in b["stages"]] == [["blank"], ["pierce"], ["form", "bend"], ["bend"], ["bend"]]
    out = [o for _i, o in b["solids"]]
    rho = b["stages"][-1]["output"]["weight_g"] / out[-1].Volume()
    assert out[0].BoundingBox().zlen == pytest.approx(1, abs=0.01) and out[1].BoundingBox().zlen == pytest.approx(1, abs=0.01)
    assert not any(f.innerWires() for f in out[0].Faces()) and any(f.innerWires() for f in out[1].Faces())
    assert geometry.drawn_share(out[1]) == 0 and geometry.drawn_share(out[2]) > 0                 # the slot edges come in stage 3
    assert out[2].BoundingBox().zlen < 15 < 19 < out[3].BoundingBox().zlen                        # the walls later
    for s, o in zip(b["stages"], out):
        assert o.isValid() and len(o.Solids()) == 1 and o.Volume() * rho == pytest.approx(s["output"]["weight_g"], rel=0.012), s["title"]
        assert "Check this stage" not in s["note"]
    assert not b["notes"] and b["total"]["balanced"]
    assert made[4] < 60


def test_sizes_are_measured_from_the_walls(apart):
    b = apart[3]
    last = {z["label"]: z["nominal"] for z in b["stages"][-1]["sizes"]}
    inside = sorted(v for k, v in last.items() if "flange height inside" in k)
    assert 11 in [round(v, 1) for v in inside] and 19 in [round(v, 1) for v in inside]
    assert not any("Draw depth" in k or "Body outside" in k for k in last)
    h = b["stages"][-1]["holes"]
    assert (h["length"], h["width"]) == (204, 124) and max(h["dx"], h["dy"], b["solids"][-1][1].BoundingBox().ylen - h["width"] - h["dy"]) == pytest.approx(1 + 9 - 1.5707963 * 1.33, abs=0.05)
    third = [z["label"] for z in b["stages"][3]["sizes"] if "Ø6 no. 1" in z["label"]]                # two walls up, two sides still flat
    assert sum("wall, outside" in k for k in third) == 1 and sum(k.endswith("edge") for k in third) == 1
    plain = sorted((r["x"], r["y"]) for r in h["rows"] if r["size"] == "Ø6" and min(r["y"], 124 - r["y"]) < 20)
    assert [p[0] for p in plain] == pytest.approx([17, 187], abs=0.05) and min(plain[0][1], 124 - plain[0][1]) == pytest.approx(17, abs=0.05)


def test_clubbed_stages_make_the_same_part(made, apart):
    """Blank with its holes in one stroke, and all walls in one stroke: same weights, same scrap, same finished part."""
    b, a = made[3], apart[3]
    out, one = [o for _i, o in b["solids"]], [o for _i, o in a["solids"]]
    assert [round(out[k].Volume(), 1) for k in (0, 1, 2)] == [round(one[k].Volume(), 1) for k in (1, 2, 4)]
    assert b["total"] == a["total"] and b["total"]["balanced"]
    assert b["stages"][0]["scrap_g"] == pytest.approx(a["stages"][0]["scrap_g"] + a["stages"][1]["scrap_g"], abs=0.02)
    assert "skeleton" in b["stages"][0]["scrap"] and "slugs" in b["stages"][0]["scrap"]
    assert b["skeleton"]["solid"].Volume() == pytest.approx(a["skeleton"]["solid"].Volume(), rel=1e-6)       # the slugs are not skeleton


def test_strip_skeleton_in_3d_drawing_and_dxf(apart, tmp_path):
    _pid, d, rev, b, _s = apart
    s, k = b["stages"][0], b["skeleton"]
    blank = b["solids"][0][1]
    rho = s["output"]["weight_g"] / blank.Volume()
    assert k["solid"].isValid() and k["solid"].Volume() * rho == pytest.approx(s["scrap_g"], abs=0.015 * s["input"]["weight_g"])
    assert k["solid"].intersect(blank).Volume() < 1e-3
    p = tmp_path / "s.step"
    p.write_bytes(stage_drawings.step(b, 1))
    assert b"Strip skeleton" in p.read_bytes() and len(cq.importers.importStep(str(p)).solids().vals()) == 2
    p.write_bytes(stage_drawings.step(b, 2, "in"))                          # the next die gets the blank alone
    assert len(cq.importers.importStep(str(p)).solids().vals()) == 1
    text = "".join(q.extract_text() for q in PdfReader(io.BytesIO(stage_drawings.stage_pdf(d, rev, b, 1))).pages)
    assert "STRIP AND SKELETON" in text and f"{k['pitch_mm']:.1f}" in text
    doc = ezdxf.read(io.StringIO(stage_drawings.stage_dxf(d, rev, b, 1).decode("utf-8")))
    assert len(doc.modelspace().query('*[layer=="SKELETON"]')) >= 2
    assert "STRIP AND SKELETON" not in "".join(q.extract_text() for q in PdfReader(io.BytesIO(stage_drawings.stage_pdf(d, rev, b, 2))).pages)


def test_the_dies_can_be_designed():
    designs = [des for _, des in register.tool_designs(_part(tray(), STAGE, "LIPDIES"))[2]]
    assert len(designs) == 3                                                       # 5 before the clubbing rule
    for des in designs:
        bad = [r for r in des.get("review") or [] if not r["ok"]]
        assert not bad, (des["name"], bad)


def test_after_an_update_the_button_gives_the_new_file(monkeypatch):
    pid = _part(tray(slots=1, holes=False), STAGE, "LIPOLD")
    url = f"/api/parts/{pid}/stage-drawings/1.pdf"
    r = client.get(url)
    assert r.status_code == 200, r.text
    again = client.get(url)
    assert again.headers["X-DTC-Saved"].startswith("rev 1 of")                  # nothing changed: the kept file
    monkeypatch.setattr(saved_files, "software_stamp", lambda: "f" * 40)
    from backend.app import stage_drawings as sd
    monkeypatch.setattr(sd, "file", lambda *a, **k: (r.content + b"% new", "x.pdf"))          # what the updated software draws
    with_new = client.get(url)
    assert with_new.status_code == 200 and with_new.headers["X-DTC-Saved"].startswith("rev 2")
    f = next(x for x in saved_files.listing(pid)["files"] if x["key"] == "stage-drawings/1.pdf")
    assert len(f["revisions"]) == 2 and f["up_to_date"]                        # the old one stays in the list


def test_an_edge_with_more_metal_than_its_opening_is_still_formed():
    """A high collar on a small hole cannot keep the full sheet thickness; the part is folded all the same."""
    s = X.box(80, 60, 1, centered=(True, True, False))
    cell, a, b = lip_cell(6, 6, 1.0, 3.0)
    s = s.cut(X.box(a, b, 3)).union(cell).union(wall(60, 12, 1.0, 1.0).translate((40, 0, 0))).union(wall(80, 12, 1.0, 1.0).rotate((0, 0, 0), (0, 0, 1), 90).translate((0, 30, 0)))
    flat, info = tool_design.flatten_ribs(s.clean().val(), 1.0)
    assert info["lips"] == 1 and geometry.drawn_share(flat) == 0 and len(unfold(flat, 1.0, 0.33)["bends"]) == 2


def test_truly_drawn_parts_stay_drawn():
    """A slot with a turned-up edge in a drawn tray does not make it a folded one."""
    s = (X.box(200, 120, 30, centered=(True, True, False)).edges("|Z").fillet(20).faces("<Z").edges().fillet(6).faces(">Z").shell(-1.0))
    cell, a, b = lip_cell(30, 6, 1.0, 3.0)
    lipped = s.cut(X.box(a, b, 3)).union(cell).clean().val()
    for shape in (s.val(), lipped):
        flat, _ = tool_design.flatten_ribs(shape, 1.0)
        assert geometry.drawn_share(flat) > 0.001 and geometry.developed_blank(flat, flat.Volume(), {"length": 200, "width": 120, "height": 30}, 1.0)["method"].startswith("Drawn")


def test_two_flanges_on_one_edge_turn_each_on_their_own():
    s = X.box(100, 60, 1, centered=(True, True, False))
    for x in (-30, 30):
        s = s.union(wall(30, 10, 1.0, 1.0).rotate((0, 0, 0), (0, 0, 1), 90).translate((x, 30, 0)))
    s = s.clean().val()
    fp = unfold(s, 1.0, 0.33)
    assert len(fp["bends"]) == 2 and all(f["span"][1] - f["span"][0] == pytest.approx(30, abs=0.2) for f in station_plan.flanges(fp))
    b = stage_parts.fold(fp, 1.0, {0, 1})
    assert b.Volume() == pytest.approx(s.Volume(), rel=0.01) and b.BoundingBox().zlen == pytest.approx(10, abs=0.05)
    for f in (sheet_layout.turned(fp), station_plan.face_down(fp)):
        assert stage_parts.fold(f, 1.0, {0, 1}).Volume() == pytest.approx(s.Volume(), rel=0.01)


def test_a_long_strip_with_round_corners_is_no_circle():
    pts = [list(p) for p in X.rect(400, 6).extrude(1).edges("|Z").fillet(2).faces(">Z").wires().val().Vertices() for p in [p.toTuple()[:2]]]
    from shapely.geometry import box
    ring = [list(c) for c in box(-200, -1, 200, 1).buffer(2, 8).exterior.coords]
    assert tool_design._circle_of(ring) is None and len(pts) == 8


def test_design_rules_for_turned_up_edges_and_tabs():
    """Owner, 26 Dec 2026: "Upgrade design rule also": the rules are in the shipped master data, shown and used."""
    from backend.app import crack_check, design_analysis, master_data, mould_db
    assert tool_design.seed() == 0 and tool_design.seed_hole_rules() == 0 and crack_check.seed() == {"parameters": 0, "rules": 0, "materials": 0}
    assert "lip_min_t_factor" in master_data.parameters("sheet_metal")
    assert {"tab_punch_gap_mm", "tab_punch_min_mm"} <= set(mould_db.design_rules("sheet_metal"))
    pid = _part(tray(slots=2), STAGE, "LIPRULE")
    rows = {r["name"]: r["value"] for s in client.get(f"/api/parts/{pid}/design-analysis").json()["sections"] for r in s["rows"]}
    assert rows["Slots / holes with a turned-up edge"] == 4 and rows["Tabs cut out of a wall"] == 2 and rows["Draw depth"] == 0
    lips = [r for r in client.get(f"/api/parts/{pid}/crack-check").json()["rows"] if r["feature"] == "lip"]
    assert len(lips) == 2                                                          # the slots and the holes, one line for each kind
    for r in lips:
        q = r["inputs"]
        assert q["lip_to"] in (pytest.approx(6, abs=0.1), pytest.approx(10, abs=0.1)) and q["lip_from"] < q["lip_to"]
        assert r["value"] == pytest.approx(100 * (q["lip_to"] / q["lip_from"] - 1), abs=0.5)
        assert r["status"] == ("red" if r["value"] > r["limit"] else r["status"])
    assert client.get(f"/api/parts/{pid}/forming-simulation.pdf").status_code == 200


@pytest.mark.parametrize("process,kind", [(STAGE, {"slots": 2}), ("sheet_metal_progressive", {"L": 110.0, "W": 80.0, "slots": 2, "holes": False})])
def test_a_new_tool_uses_the_same_rule_in_every_section(process, kind, tmp_path):
    """Owner, 26 Dec 2026: a change of a rule goes into every section that needs it, "otherwise when I make a new tool, design analysis
    will skip the new rule and the new design will be as per the old rule"."""
    solid = tray(**kind)
    pid = _part(solid, process, "LIPALL")
    lips = kind["slots"] + (2 if kind.get("holes", True) else 0)
    get = lambda path: client.get(f"/api/parts/{pid}/{path}").json()
    f = get("sheet-tools")
    assert not f["features"]["drawn"] and f["features"]["ribs"] == lips and f["features"]["bends"] == 6                  # features, forces
    assert not {"draw", "trim"} & {o["code"] for o in f["operations"]} and "form" in {o["code"] for o in f["operations"]}
    rows = {r["name"]: r["value"] for s in get("design-analysis")["sections"] for r in s["rows"]}                        # design analysis
    assert rows["Slots / holes with a turned-up edge"] == lips and rows["Draw depth"] == 0 and rows["Tabs cut out of a wall"] == 2
    dies = get("tool-cost/trace")["dies"]                                                                               # tool cost
    assert not {"draw", "trim"} & {c for d in dies for c in d["ops"]}
    designs = [des for _, des in register.tool_designs(pid)[2]]                                                          # 3D tool design
    names = [c.name for des in designs for c in des["components"]]
    assert not any(n.startswith(("Draw ", "Trim ", "Blank holder")) for n in names) and any(n.startswith("Wiping punch") for n in names)
    _d, _rev, b = stage_parts.for_part(pid)                                                                              # stage plan, 3D and drawings
    assert not {"draw", "trim"} & {c for s in b["stages"] for c in s["codes"]}
    assert any(r["feature"] == "lip" for r in get("crack-check")["rows"])                                                # crack check
    lay = register._layout(pid)[2]                                                                                       # strip layout: the unfolded outline
    p = tmp_path / "new.step"
    cq.exporters.export(cq.Workplane(obj=solid), str(p))
    r = client.post("/api/analyze", files={"file": ("new.step", p.read_bytes())}, data={"part_type": "sheet_metal", "density": "7.85"})   # quick estimate
    assert r.status_code == 200, r.text
    q = r.json()["sheet_metal"]["blank_mm"]
    assert sorted((q["length"], q["width"])) == pytest.approx(sorted((lay["length_mm"], lay["width_mm"])), abs=0.2)
