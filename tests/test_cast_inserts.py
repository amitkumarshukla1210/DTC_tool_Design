"""Separate pins and ribs in EPS moulds, blow moulds and foundry pattern sets (owner's request, 31 Dec 2026, Step 4 of separate_inserts.py).
Every test starts with clean data and does what a user does: register a made-up part, make the tool design, read the block, press the
button, look at the cost, the 3D, the drawings and the downloads, and press "Back to solid steel"."""
import io
import os
import pathlib
import zipfile

import cadquery as cq
import pytest

from backend.app import cast_inserts, mould_db, register
from backend.app import separate_inserts as si
from tests.test_rm_cost import client, detail, project

EPS, BLOW, IRON = "EPS bead grade S (20 kg/m3)", "PET bottle grade (IV 0.80)", "Grey cast iron FG260"


def eps_block():
    """EPS packing block 160 x 120 x 50: from below four Ø8 holes 20 deep, a slot 4 x 30 and a pocket 40 x 40."""
    b = cq.Workplane("XY").box(160, 120, 50, centered=(True, True, False))
    for x, y in ((-60, -40), (-60, 40), (60, -40), (60, 40)):
        b = b.cut(cq.Workplane("XY", origin=(x, y, 0)).circle(4).extrude(20))
    b = b.cut(cq.Workplane("XY", origin=(0, -35, 0)).rect(30, 4).extrude(20))
    return b.cut(cq.Workplane("XY", origin=(0, 20, 0)).rect(40, 40).extrude(20))


def bottle():
    """A 0.5 l style bottle, Ø65 x 200, with eight round flat dimples Ø8 x 6 deep in its side, at two heights."""
    pts = [(0, 0), (30, 0), (32.5, 5), (32.5, 150), (20, 175), (14, 180), (14, 200), (0, 200)]
    b = cq.Workplane("XZ").polyline(pts).close().revolve(360, (0, 0, 0), (0, 1, 0))
    for ang in (0, 90, 180, 270):
        for z in (60, 100):
            b = b.cut(cq.Workplane("YZ", origin=(26.5, 0, z)).circle(4).extrude(10).rotate((0, 0, 0), (0, 0, 1), ang))
    return b


def plate(flip=False):
    """Solid plate casting 140 x 100 x 30 with two ribs 4 x 50 x 15 and a boss Ø10 x 15 on one face."""
    b = cq.Workplane("XY").box(140, 100, 30, centered=(True, True, False))
    for y in (-25, 25):
        b = b.union(cq.Workplane("XY", origin=(-30, y, 30)).rect(50, 4).extrude(15))
    b = b.union(cq.Workplane("XY", origin=(40, 0, 30)).circle(5).extrude(15))
    return b.rotate((0, 0, 0), (1, 0, 0), 180) if flip else b


def cover():
    """Cover 140 x 100 x 40, wall 8, open below: two ribs and a boss on its roof, a boss Ø10 x 15 hanging inside the roof."""
    b = cq.Workplane("XY").box(140, 100, 40, centered=(True, True, False)).faces("<Z").shell(-8)
    for y in (-25, 25):
        b = b.union(cq.Workplane("XY", origin=(-30, y, 40)).rect(50, 4).extrude(15))
    b = b.union(cq.Workplane("XY", origin=(40, 0, 40)).circle(5).extrude(15))
    return b.union(cq.Workplane("XY", origin=(30, 20, 17)).circle(5).extrude(15))


PROCESS = {"eps": ("eps_moulding", EPS), "blow": ("stretch_blow_moulding", BLOW), "foundry": ("foundry", IRON)}


def make(tmp_path, shape, pt, code, cavities=1):
    f = tmp_path / f"{code}.step"
    cq.exporters.export(shape, str(f))
    with open(f, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (f.name, fh)}).json()
    process, material = PROCESS[pt]
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": project(code)["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    pid = r.json()["part_ids"][0]
    client.put(f"/api/parts/{pid}", json={"annual_volume": 100000})
    r = client.post(f"/api/parts/{pid}/tool-cost", json={"tool_inputs": {"cavities": cavities}})
    assert r.status_code == 200, r.text
    return pid


def block(pid):
    r = client.get(f"/api/parts/{pid}/separate-inserts")
    assert r.status_code == 200, r.text
    return r.json()


def designed(pid):
    r = client.get(f"/api/parts/{pid}/tool-design")
    assert r.status_code == 200, r.text
    s = block(pid)
    assert s["applies"] and s["ready"] and not s["error"], s
    return s


def tool(pid):
    return next(x for _, x in register.tool_designs(pid)[2])


def press(pid, action):
    r = client.post(f"/api/parts/{pid}/separate-inserts/{action}")
    assert r.status_code == 200, r.text
    return r.json()


def placed(c):
    return [c.shape.translate(q) for q in c.locs]


def same_steel(before, after, names):
    """The blocks the pins came from, with the separate inserts put back, are the blocks of before: not 0.01 cm³ more or less,
    and nowhere else. So the moulding faces, and with them the moulded part, are exactly the same."""
    old = [s for c in before["components"] if c.name.startswith(names) for s in placed(c)]
    new = [s for c in after["components"] if c.name.startswith(names) or c.name.startswith("Separate insert") for s in placed(c)]
    a, b = old[0], new[0]
    for s in old[1:]:
        a = a.fuse(s)
    for s in new[1:]:
        b = b.fuse(s)
    assert b.Volume() == pytest.approx(a.Volume(), abs=10)                       # mm³
    assert a.cut(b).Volume() < 10 and b.cut(a).Volume() < 10


def used_and_back(tmp_path, pid, pt, names):
    """Press the button, check the design, the cost and the downloads, then go back: the old cost again."""
    before, cost0, solid = designed(pid), detail(pid)["tool_cost_inr"], tool(pid)
    assert not before["used"] and before["inserts"] and before["money"]["tool_add_inr"] > 0
    assert cost0 == pytest.approx(before["money"]["tool_now_inr"])                 # nothing changed until the button
    assert not any(c.name.startswith("Separate insert") for c in solid["components"])
    press(pid, "use")
    after, cost1, split = designed(pid), detail(pid)["tool_cost_inr"], tool(pid)
    assert after["used"] and not after["changed"] and cost1 == pytest.approx(before["money"]["tool_new_inr"]) and cost1 > cost0
    m = before["money"]
    lines = {x["element"]: x["qty"] for x in m["lines"]}
    assert lines.get("Round insert, aluminium and CNC (separate inserts)", 0) + lines.get("Shaped insert, aluminium and wire cut (separate inserts)", 0) \
        == len(before["inserts"]) * before["cells"]
    assert not any("hardening" in k for k in lines)                                 # aluminium: no hardening
    assert m["part_new_inr"] > m["part_now_inr"] and 0 < m["repair_separate_inr"] < m["repair_solid_inr"]
    pins = [c for c in split["components"] if c.name.startswith("Separate insert")]
    metal = cast_inserts.METAL[pt]
    assert pins and all(c.material == metal and c.hardness == "T6" for c in pins)
    assert sum(len(c.locs) for c in pins) == len(before["inserts"]) * before["cells"]
    for c in pins:
        assert len(c.shape.Solids()) == 1 and c.shape.isValid()
        assert any("held by its shoulder from the back" in n for n in c.notes) and any("not hardened" in n for n in c.notes)
    same_steel(solid, split, names)
    # the downloads: every insert has its STEP and its drawing in the release ZIP, and the drawing set has a page for it
    z = client.get(f"/api/parts/{pid}/tool-design.zip")
    assert z.status_code == 200, z.text[:300]
    files = [n.lower() for n in zipfile.ZipFile(io.BytesIO(z.content)).namelist()]
    for kind in {r["kind"].lower() for r in before["inserts"]}:
        for ext in (".step", ".dxf"):
            assert any("insert" in n and kind in n and n.endswith(ext) for n in files), (kind, ext, files)
    pdf = client.get(f"/api/parts/{pid}/tool-design.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    text = _pdf_text(pdf.content)
    assert "Separate insert" in text and metal in text
    bom = client.get(f"/api/parts/{pid}/tool-cost/export.xlsx")
    assert bom.status_code == 200 and b"(separate inserts)" in _xlsx_text(bom.content)
    if os.environ.get("DTC_LOOK_DIR"):                                                # kept for a person to look at
        out = pathlib.Path(os.environ["DTC_LOOK_DIR"])
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{pt}-drawings.pdf").write_bytes(pdf.content)
        (out / f"{pt}-bom.xlsx").write_bytes(bom.content)
        png = client.get(f"/api/parts/{pid}/tool-design.png")
        if png.status_code == 200:
            (out / f"{pt}-tool.png").write_bytes(png.content)
    v = client.get(f"/api/parts/{pid}/separate-inserts/view.html")
    assert v.status_code == 200 and "Separate insert" in v.text
    # back to solid: the old cost and the old design again
    assert not press(pid, "undo")["used"] and detail(pid)["tool_cost_inr"] == pytest.approx(cost0)
    assert not any(c.name.startswith("Separate insert") for c in tool(pid)["components"])
    return before, solid, split


def _pdf_text(data: bytes) -> str:
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as p:
        return " ".join(pg.extract_text() or "" for pg in p.pages)


def _xlsx_text(data: bytes) -> bytes:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    return " ".join(str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row if v is not None).encode()


def test_eps_mould(tmp_path):
    pid = make(tmp_path, eps_block(), "eps", "EPS-T1")
    s = designed(pid)
    assert s["word"] == "mould" and s["remake"] == "the whole core or cavity block" and s["bending_given"]
    assert sorted(r["shank_text"] for r in s["inserts"]) == ["4.0 × 30.1 mm", "Ø8", "Ø8", "Ø8", "Ø8"]
    assert all(r["half"] == "core" and r["where"] == "Core block" and r["why"] == "Small" for r in s["inserts"])
    assert len(s["solid"]) == 1 and "Large and strong" in s["solid"][0]["why"] and s["solid"][0]["w"] == pytest.approx(40, abs=0.5)
    assert len({r["kind"] for r in s["inserts"]}) == 2 and s["spares"] == 2                 # four equal pins: one drawing, one spare
    # the steam vents keep clear of the thin pins (shank + shoulder + wall), so the pins can be separate
    des = tool(pid)
    vents = [q for c in des["components"] if c.name.startswith("Steam vent") for q in c.locs if q[2] < 25]       # core side (part 0 to 50 high)
    R = si.rules("eps")
    need = 8 / 2 + R["ins_shoulder_mm"] + R["ins_wall_mm"]
    for r in s["inserts"]:
        assert min(((q[0] - r["x"]) ** 2 + (q[1] - r["y"]) ** 2) ** 0.5 for q in vents) >= need + r["w"] / 2 - 0.01
    used_and_back(tmp_path, pid, "eps", ("Core insert", "Cavity insert"))


def test_blow_mould(tmp_path):
    pid = make(tmp_path, bottle(), "blow", "BLOW-T1")
    s = designed(pid)
    assert s["word"] == "mould" and s["remake"] == "the whole mould half"
    assert len(s["inserts"]) == 4 and {r["where"] for r in s["inserts"]} == {"Lower mould half", "Upper mould half"}
    assert all(r["round"] and r["shank_text"] == "Ø10" and r["visible"] for r in s["inserts"])     # both halves are the outside of the bottle
    assert all(r["stress_mpa"] is not None and not r["weak"] for r in s["inserts"])             # 35 bar on a pin Ø8 x 6
    assert s["solid"] == []
    before, solid, split = used_and_back(tmp_path, pid, "blow", ("Core insert", "Cavity insert"))
    # the neck and base (push-up) inserts are separate parts already and stay exactly as they were
    keep = lambda d: {c.name: round(c.shape.Volume(), 1) for c in d["components"] if c.name.startswith(("Neck insert", "Base (push-up) insert"))}
    assert len(keep(solid)) == 4 and keep(split) == keep(solid)


def test_foundry_patterns(tmp_path):
    """Ribs and a boss on the cope side of a solid plate are separate; turned over, the same are on the drag pattern."""
    pid = make(tmp_path, plate(), "foundry", "FDY-T1")
    s = designed(pid)
    assert s["word"] == "pattern set" and s["remake"] == "the whole pattern or core box" and not s["bending_given"]
    assert sorted(r["id"] for r in s["inserts"]) == ["P1", "P2", "P3"] and {r["where"] for r in s["inserts"]} == {"Cope pattern"}
    assert all(r["stress_mpa"] is None and r["visible"] for r in s["inserts"])                  # no sand pressure given yet
    assert sorted(r["shank_text"] for r in s["inserts"]) == ["4.0 × 50.5 mm", "4.0 × 50.5 mm", "Ø12"]
    assert s["solid"] == [] and s["cells"] == 1
    _, solid, split = used_and_back(tmp_path, pid, "foundry", ("Cope pattern", "Drag pattern"))
    pins = [c for c in split["components"] if c.name.startswith("Separate insert")]
    assert all("(cope pattern)" in c.name and any("take the cope pattern off the match plate" in n for n in c.notes) for c in pins)
    pid = make(tmp_path, plate(flip=True), "foundry", "FDY-T2")
    s = designed(pid)
    assert sorted(r["id"] for r in s["inserts"]) == ["D1", "D2", "D3"]


def test_foundry_core_box_and_a_thin_pattern(tmp_path):
    """A hollow cover: the boss inside its roof is a pin of the core box; the ribs on the roof have only the thin roof behind them."""
    pid = make(tmp_path, cover(), "foundry", "FDY-T3")
    s = designed(pid)
    box = [r for r in s["inserts"] if r["half"] == "corebox"]
    assert len(box) == 1 and box[0]["where"] == "Core box" and box[0]["round"] and not box[0]["visible"]
    cope = [r for r in s["solid"] if r["half"] == "cope"]
    assert len(cope) == 3 and all("cope pattern is too thin behind it" in r["why"] for r in cope)
    assert not any("steel" in r["why"] for r in s["solid"])                                       # aluminium patterns
    press(pid, "use")
    pins = [c for c in tool(pid)["components"] if c.name.startswith("Separate insert") and "(core box)" in c.name]
    assert len(pins) == 1 and any("changed from the back of the core box" in n for n in pins[0].notes)


def test_rows_are_examples_and_the_block_says_its_limits():
    for pt in cast_inserts.TYPES:
        rows = mould_db.design_rules(pt)
        assert all(rows[name]["is_example"] for name, *_ in cast_inserts.RULES)
        bom = [r for r in mould_db.tables()["bom_elements"] if r["part_type"] == pt and si.MARK in r["element"]]
        assert len(bom) == 7 and all(r["is_example"] for r in bom)
        assert {r["material_code"] for r in bom if r["category"] == "made"} == {cast_inserts.METAL[pt]}
    assert si.rules("eps")["ins_side_mpa"] == pytest.approx(0.12) and si.rules("blow")["ins_side_mpa"] == pytest.approx(3.5)
    assert si.rules("foundry")["ins_side_mpa"] == 0 and si.rules("foundry")["ins_stress_mpa"] == 90
    n = len(mould_db.tables()["bom_elements"])
    assert si.seed() == {"added": 0} and len(mould_db.tables()["bom_elements"]) == n


def test_the_output_pack_has_the_inserts(tmp_path, monkeypatch):
    """The output pack (without the slow simulation and strength jobs) of a foundry pattern set in use carries each insert."""
    from backend.app import output_pack
    monkeypatch.setattr(output_pack, "CATALOGUE", {k: [x for x in v if x["kind"] != "job"] for k, v in output_pack.CATALOGUE.items()})
    output_pack._PENDING.clear()
    output_pack._STOP.clear()
    pid = make(tmp_path, plate(), "foundry", "FDY-OP")
    designed(pid)
    press(pid, "use")
    p = client.post(f"/api/parts/{pid}/output-packs", json={"force": True})
    assert p.status_code == 200, p.text
    done = output_pack.wait(pid, p.json()["id"], 1500)
    assert done["status"] == "done" and done["zip_file_id"], done
    names = []
    with zipfile.ZipFile(io.BytesIO(client.get(f"/api/parts/{pid}/output-packs/{done['id']}/pack.zip").content)) as z:
        for n in z.namelist():
            names.append(n.lower())
            if n.lower().endswith(".zip"):
                names += [f"{n}/{m}".lower() for m in zipfile.ZipFile(io.BytesIO(z.read(n))).namelist()]
    for kind in ("p1", "p3"):
        assert any("separate insert" in n.replace("_", " ") and kind in n and n.endswith(".step") for n in names), (kind, [n for n in names if "insert" in n])
    output_pack._PENDING.clear()
