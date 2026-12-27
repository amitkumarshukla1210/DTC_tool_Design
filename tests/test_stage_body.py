"""Owner, 26 Dec 2026: "stage 3D-drawing is not correct, it is showing part 3D"; "3D, 2D, PDF drawing should show after stage wise"; "more
dimension: hole centre distance, hole position from side in X, Y"; "draw depth inside without material thickness".
The holes were closed by their faces only: a loose body in the CAD file, a split face or a slot over the edge stopped that, and the
finished part was shown without a word. Notches of the rim were never closed. Synthetic parts only."""
import io

import cadquery as cq
import ezdxf
import pytest
from pypdf import PdfReader

from backend.app import geometry, stage_body, stage_drawings, stage_parts, tool_design
from tests.test_side_holes_sheet import _part

STAGE = "sheet_metal_multistage"


def panel(L=300, W=150, H=14, t=1.0, r=3, c=10, ends=True, slots=True, window=False, flange=0, low=False):
    """A slotted panel, open side down: 39 slots, 4 small holes, two notches in the rim of one long side (window: up into the bottom)."""
    X = cq.Workplane("XY")
    o, i = X.box(L, W, H, centered=(True, True, False)), X.box(L - 2 * t if ends else L + 2, W - 2 * t, H - t, centered=(True, True, False))
    if ends:
        o, i = o.edges("|Z").fillet(c), i.edges("|Z").fillet(c - t)
    pick = lambda s: s.faces(">Z").edges() if ends else s.faces(">Z").edges("|X")
    s = pick(o).fillet(r).cut(pick(i).fillet(r - t))
    if flange:
        s = s.union(X.box(L + 2 * flange, W + 2 * flange, t, centered=(True, True, False)).cut(X.box(L - 2 * t, W - 2 * t, t, centered=(True, True, False))))
    if slots:
        for k, y in enumerate((-35, 0, 35)):
            s = s.cut(X.pushPoints([(-120 + j * 18 + (k % 2) * 9, y) for j in range(13)]).slot2D(30, 4, 90).extrude(100))
    s = s.cut(X.pushPoints([(x, 9 - W / 2) for x in (-130, -45, 45, 130)]).circle(1.5).extrude(100))
    for x in (-110, 110):
        s = s.cut(X.box(10, 12, 3 * H if window else H / 2, centered=(True, True, False)).translate((x, -W / 2, -H if window else 0)))
    if low:
        s = s.cut(X.box(L / 2, 20, 2, centered=(False, True, False)).translate((0, -W / 2, 0)))
    return s.val()


def _split():
    from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideArea
    u = ShapeUpgrade_ShapeDivideArea(panel().wrapped)
    u.MaxArea = 9000.0
    u.Perform()
    return cq.Shape.cast(u.Result())


def _collars():
    s = panel(slots=False)
    for x in range(-100, 101, 40):
        s = s.cut(cq.Workplane("XY").center(x, 0).circle(6).extrude(100).val()).fuse(cq.Workplane("XY").workplane(offset=9).center(x, 0).circle(6).circle(5).extrude(5).val())
    return s.clean()


KINDS = {"plain": panel, "a loose body in the file": lambda: cq.Compound.makeCompound([panel(), cq.Solid.makeBox(1, 1, 1, cq.Vector(500, 0, 0))]),
         "bottom face split in two": _split, "window up into the bottom": lambda: panel(window=True), "with a flange": lambda: panel(flange=8),
         "part of the rim lower": lambda: panel(low=True), "extruded holes": _collars}


@pytest.mark.parametrize("kind", KINDS)
def test_nothing_is_cut_before_its_stage(kind):
    shape = KINDS[kind]()
    f = stage_body.main_solid(shape)[0]
    f = f.translate(cq.Vector(0, 0, -f.BoundingBox().zmin))
    b = stage_body.close(f, stage_body.main_solid(tool_design.close_pierced_holes(f, 1.0)[0])[0], 1.0)
    assert b["notes"] == []
    n = 10 if kind == "extruded holes" else 43
    assert len(b["web"]) == n                                                       # all openings of the bottom are seen
    assert stage_body.web_openings(b["flat"], 1.0, b["zw"]) == [] == stage_body.web_openings(b["whole"], 1.0, b["zw"])
    assert len(b["notches"]) == (3 if kind == "part of the rim lower" else 2)
    assert stage_body.notches(b["whole"], 1.0, b["zw"]) == []                      # the notches are closed before trimming ...
    assert len(stage_body.notches(b["flat"], 1.0, b["zw"])) >= 2                    # ... and there after it
    rim, wide = stage_body.with_rim(b["whole"], 1.0, b["whole"].Volume() + 3000)
    assert wide > 1 and len(rim.Solids()) == 1 and rim.isValid() and abs(rim.Volume() - b["whole"].Volume() - 3000) < 30


def test_what_cannot_be_closed_is_said(monkeypatch):
    f = panel()
    monkeypatch.setattr(stage_body, "_one", lambda s: None)
    b = stage_body.close(f, f, 1.0)
    assert any("holes could not be closed" in n for n in b["notes"]) and any("notches" in n for n in b["notes"])


def test_the_files_of_every_stage_show_the_part_after_that_stage():
    pid = _part(panel(window=True), STAGE, "SBW")
    d, rev, b = stage_parts.for_part(pid)
    assert [s["codes"] for s in b["stages"]] == [["blank"], ["draw"], ["trim"], ["pierce"]]
    openings = []
    for n, (s, (_i, o)) in enumerate(zip(b["stages"], b["solids"]), start=1):
        assert len(o.Solids()) == 1 and o.isValid() and abs(o.Volume() * 0.00785 - s["output"]["weight_g"]) < 0.01 * s["output"]["weight_g"], s["title"]
        openings.append(len(stage_body.web_openings(o, 1.0, stage_body.web_top(o))))
        # the STEP file, the DXF and the PDF are made from this same solid
        step = cq.importers.importStep(_file(stage_drawings.step(b, n))).val()
        made = [x for x in step.Solids() if abs(x.Volume() - o.Volume()) < 1e-3 * o.Volume()]
        assert len(made) == 1 and (len(step.Solids()) > 1) == (n == 1), s["title"]              # the blanking file also shows the strip skeleton
        dxf = ezdxf.read(io.StringIO(stage_drawings.stage_dxf(d, rev, b, n).decode()))
        assert (len(dxf.query('TEXT[layer=="HOLES"]')) >= 86) == (n == 4), s["title"]
        text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(stage_drawings.stage_pdf(d, rev, b, n))).pages)
        assert ("HOLE POSITIONS" in text) == (n == 4)
    assert openings == [0, 0, 0, 43]
    drawn, trimmed, done = (b["solids"][i][1] for i in (1, 2, 3))
    assert drawn.BoundingBox().xlen > 303 and stage_body.notches(drawn, 1.0, 14.0) == []           # the rim all round, no notch yet
    assert abs(trimmed.BoundingBox().xlen - 300) < 0.01 and len(stage_body.notches(trimmed, 1.0, 14.0)) == 2
    assert abs(done.Volume() - panel(window=True).Volume()) < 1
    # sizes: place of every opening from the sides, centre distances, inside depth
    size = lambda n: {z["label"]: z["nominal"] for z in b["stages"][n - 1]["sizes"]}
    s2, s3, s4 = size(2), size(3), size(4)
    assert s2["Draw depth inside (without the sheet thickness)"] == 13 and s2["Height"] == 14
    assert not any("Hole" in k or "Notch" in k for k in s2) and not any("Hole" in k for k in s3)
    assert (s3["Notch 1: centre from the left rim edge"], s3["Notch 2: centre from the left rim edge"], s3["Notch 1: width along the edge"]) == (40, 260, 10)
    assert (s4["Ø3: centre distance no. 1 to no. 2"], s4["Ø3: centre distance no. 2 to no. 3"]) == (85, 90)
    assert (s4["Ø3 no. 4: centre from the left rim edge"], s4["Ø3 no. 4: centre from the lower rim edge"]) == (280, 9)
    assert (s4["4 × 30: row to row centre distance along the width"], s4["4 × 30: first row from the lower rim edge"], s4["4 × 30: last row from the right rim edge"]) == (35, 40, 45)
    t = {r["id"]: (r["x"], r["y"]) for r in b["stages"][3]["holes"]["rows"]}
    assert len(t) == 43 and t["A1"] == (30, 40) and t["A14"] == (39, 75) and t["B4"] == (280, 9)
    assert "holes" not in stage_parts.public(b)["stages"][3] and stage_parts.public(b)["stages"][3]["hole_rows"] == 43


def test_a_3d_and_a_weight_that_disagree_are_said():
    """Slots that run over the edge into the wall are no single holes for the die cost: the drawn part is heavier than the weight in the table."""
    s = panel(slots=False).cut(cq.Workplane("XY").pushPoints([(-120 + j * 18, 0) for j in range(13)]).slot2D(149, 4, 90).extrude(100).val())
    pid = _part(s, STAGE, "SBX")
    d, rev, b = stage_parts.for_part(pid)
    for st, (_i, o) in zip(b["stages"], b["solids"]):
        g = st["output"]["weight_g"]
        assert (abs(o.Volume() * 0.00785 - g) > 0.02 * g) == ("Check this stage" in st["note"]), (st["title"], g, o.Volume() * 0.00785)
    assert any("Check this stage" in st["note"] for st in b["stages"])


def _file(data):
    import tempfile
    f = tempfile.NamedTemporaryFile(suffix=".step", delete=False)
    f.write(data)
    f.close()
    return f.name


def test_a_bent_part_with_notched_flanges_has_its_stages():
    """The side of a notch and the side of a slot elsewhere stood 1 mm apart by chance and were taken for sheet: false bends, no stage drawings."""
    shape = panel(ends=False)
    faces = geometry._sheet_faces(shape, 1.0)
    assert all(f.Area() > 1000 for f in faces)
    pid = _part(shape, STAGE, "SBO")
    d, rev, b = stage_parts.for_part(pid)
    assert [s["codes"] for s in b["stages"]] == [["blank", "pierce"], ["bend"]]          # blanking + piercing in one die
    z = {x["label"]: (x["nominal"], x["qty"]) for x in b["stages"][1]["sizes"]}
    assert z["Hole Ø"] == (3, 4) and z["Opening width"] == (30, 39) and z["Bend 1: flange height inside (without the sheet thickness)"][0] == 13
    assert [z[f"Ø3 no. {i}: centre from the left edge"][0] for i in (1, 2, 3, 4)] == [20, 105, 195, 280]        # one was listed twice, another not at all
