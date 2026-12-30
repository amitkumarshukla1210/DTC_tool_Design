"""Roadmap stage 79 (R4): part 3D corrections from Simulation 1.

Owner's decisions (18 Dec 2026): all six corrections in one round (sharp inside corners, sheet hole near an edge or bend,
drawn box corner radius, rib thickness, wall thinner / thicker, coring of bosses and solid blocks); any logged-in user
approves (who and when kept for ever); every correction in one draft with ticks, one approval = one new part revision;
size rules are Parameters rows (EXAMPLE); after the approval the later steps run again and a problem left is shown, never
fixed again without a person; the list for CAD on the page, as PDF and Excel.

Every test builds a part with a known fault, asks the API what it finds, approves the draft and measures the new revision's
3D model (the fault is gone, everything else kept). Synthetic parts only."""

from __future__ import annotations

import io

import cadquery as cq
import numpy as np
import pytest
from openpyxl import load_workbook

from backend.app import part_correct as pc
from backend.app import register
from backend.app.geometry import load_step
from tests.test_rm_cost import client, project


def _add(tmp_path, shape, code, material, process):
    path = tmp_path / f"{code}.step"
    cq.exporters.export(cq.Workplane().add(shape), str(path))
    p = project(code)
    with open(path, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (path.name, fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {m["root"]: {
        "material": material, "process": process, "part_code": code}}})
    assert r.status_code == 200, r.text
    return r.json()["part_ids"][0]


def _current_shape(pid):
    return pc.solid(register._revision_shape(pid)[2])


def _cover():
    """ABS cover 120 x 80 x 30, 2.5 mm wall, every inside corner sharp, a 4 mm rib (rule 0.6 x 2.5 = 1.5 mm) and a solid
    Ø12 boss (thicker than 1.6 x 2.5 mm)."""
    box = cq.Workplane("XY").box(120, 80, 30).faces(">Z").shell(-2.5)
    rib = cq.Workplane("XY").workplane(offset=-12.5).rect(4, 70).extrude(15)
    boss = cq.Workplane("XY").workplane(offset=-12.5).center(40, 20).circle(6).extrude(18)
    return box.union(rib).union(boss).val()


def _plan(pid, ids=None):
    q = "" if ids is None else "?ids=" + ",".join(ids)
    r = client.get(f"/api/parts/{pid}/part-fix{q}")
    assert r.status_code == 200, r.text
    return r.json()


# ---------- the rules, one by one, on the geometry ----------

def test_sharp_inside_corners_are_found_and_rounded():
    s = cq.Workplane("XY").box(120, 80, 30).faces(">Z").shell(-2.5).val().Solids()[0]
    edges = pc.sharp_edges(s, 20)
    assert len(edges) == 8                                  # 4 floor-to-wall + 4 wall-to-wall inside edges, no outside edge
    new, done, left = pc.fix_fillets(s, 1.25, 20)
    assert (done, left) == (8, 0) and pc.sharp_edges(new, 20) == [] and new.isValid()


def test_thick_rib_is_thinned_to_the_rule_height_kept():
    s = pc.solid(cq.Workplane("XY").box(120, 80, 30).faces(">Z").shell(-2.5)
                 .union(cq.Workplane("XY").workplane(offset=-12.5).rect(4, 70).extrude(15)).val())
    r = pc.ribs(s, 2.5, 0.6)
    assert [round(x["gap"], 3) for x in r] == [4.0] and r[0]["target"] == 1.5
    new = pc.fix_rib(s, r[0], 1.5)
    assert abs((s.Volume() - new.Volume()) - 2.5 * 70 * 15) < 0.5          # 2.5 mm off a 70 x 15 rib
    assert pc.ribs(new, 2.5, 0.6) == [] and new.BoundingBox().zmax == pytest.approx(s.BoundingBox().zmax)


def test_solid_boss_is_cored_and_screw_boss_keeps_the_nominal_wall_round_its_hole():
    base = cq.Workplane("XY").box(100, 60, 3).translate((0, 0, 1.5))
    solid_boss = cq.Workplane("XY").workplane(offset=3).center(-25, 0).circle(6).extrude(15)
    screw = cq.Workplane("XY").workplane(offset=3).center(25, 0).circle(7).extrude(15)
    s = pc.solid(base.union(solid_boss).union(screw).cut(cq.Workplane("XY").workplane(offset=3).center(25, 0).circle(2).extrude(15)).val())
    found = sorted(pc.bosses(s, 2.5, 1.6), key=lambda b: b["centre"][0] + b["top_t"] * 0)
    assert [round(b["r"], 3) for b in found] == [6.0, 7.0] and found[1]["hole_r"] == pytest.approx(2.0)
    v0 = s.Volume()
    s1 = pc.fix_boss(s, found[0], 2.5)                    # core Ø7 (6 - 2.5), 15 deep from the top: the base stays whole
    assert v0 - s1.Volume() == pytest.approx(np.pi * 3.5 ** 2 * 15, rel=1e-3)
    s2 = pc.fix_boss(s1, [b for b in pc.bosses(s1, 2.5, 1.6) if b["hole_r"]][0], 2.5)
    assert s1.Volume() - s2.Volume() == pytest.approx(np.pi * (7 ** 2 - 4.5 ** 2) * 15, rel=1e-3)   # outside Ø9 = Ø4 + 2 x 2.5
    assert pc.bosses(s2, 2.5, 1.6) == []


def test_thick_wall_moved_to_nominal_and_solid_block_pocketed():
    outer = cq.Workplane("XY").box(120, 80, 30)
    inner = cq.Workplane("XY").box(120 - 2.5 - 6, 75, 30).translate(((-6 + 2.5) / 2, 0, 2.5))
    s = pc.solid(outer.cut(inner).union(cq.Workplane("XY").workplane(offset=-12.5).center(-20, 0).rect(20, 20).extrude(15)).val())
    z = np.array([0, 0, 1.0])
    w = pc.walls(s, 2.5, 0.5, 1.6, 4, z)
    assert [(round(x["gap"], 3), x["kind"]) for x in w] == [(6.0, "thick")]
    s1 = pc.fix_wall(s, w[0], 2.5)
    assert s.Volume() - s1.Volume() == pytest.approx(3.5 * 75 * 27.5, rel=1e-4)   # the inside face moved 3.5 mm
    assert s1.BoundingBox().xmax == pytest.approx(60)                               # the outside face stays
    b = pc.blocks(s1, 2.5, 1.6, 4, z)
    assert len(b) == 1 and b[0]["depth"] == pytest.approx(17.5)
    s2 = pc.fix_block(s1, b[0], 2.5)
    assert s1.Volume() - s2.Volume() == pytest.approx(15 * 15 * 15, rel=1e-4)       # 2.5 mm wall all round and under it


def test_sheet_holes_near_a_bend_or_an_edge_move_just_far_enough():
    t, w, R = 2.0, 40.0, 2.0
    prof = cq.Workplane("XZ").polyline([(0, 0), (150, 0), (150, t), (t, t), (t, 80), (0, 80)]).close().extrude(-w)
    prof = prof.edges("|Y").edges(cq.selectors.NearestToPointSelector((t, w / 2, t))).fillet(R)
    prof = prof.edges("|Y").edges(cq.selectors.NearestToPointSelector((0, w / 2, 0))).fillet(R + t)
    holes = cq.Workplane("XY").pushPoints([(10, w / 2), (80, 5.5), (140, 20)]).circle(3).extrude(10).translate((0, 0, -5))
    s = pc.solid(prof.cut(holes).val())
    hp = sorted(pc.hole_problems(s, t, R, 2, 2), key=lambda h: h["centre"][0])
    # Ø6 at x 10: 3 mm from the end of the bend (x 4), needs 2t + R = 6; Ø6 at y 5.5: 2.5 mm from the edge, needs 2t = 4;
    # the Ø6 at x 140 is 7 mm from its edge: fine
    assert [(h["near"], round(h["gap"], 3), round(h["need"], 3)) for h in hp] == [("bend", 3.0, 6.0), ("edge", 2.5, 4.0)]
    assert all(h["fixable"] for h in hp)
    new = s
    for h in hp:
        new = pc.fix_hole(new, h, t)
    assert new.Volume() == pytest.approx(s.Volume(), rel=1e-6)                   # same holes, new places
    assert pc.hole_problems(new, t, R, 2, 2) == []
    moved = sorted(round(float(h["to"][0]), 2) for h in hp)
    assert moved[0] == pytest.approx(13.05, abs=0.01)                           # 3.05 mm further from the bend, no more


def test_drawn_box_corner_radius_raised_profile_kept():
    t = 1.0
    s = pc.solid(cq.Workplane("XY").box(200, 150, 60).edges("|Z").fillet(6).faces("<Z").edges().fillet(5).faces(">Z").shell(-t).val())
    cs = pc.box_corners(s, t, 59)
    assert sorted(round(b["r"], 3) for b in cs) == [5.0] * 4
    new = s
    for b in cs:
        new = pc.fix_box_corner(new, b, 15.0, t)
    assert new.isValid() and sorted(round(b["r"], 3) for b in pc.box_corners(new, t, 59)) == [15.0] * 4
    bb0, bb1 = s.BoundingBox(), new.BoundingBox()
    assert (bb1.xlen, bb1.ylen, bb1.zlen) == pytest.approx((bb0.xlen, bb0.ylen, bb0.zlen))   # outside size kept
    # the same tray drawn in CAD with the inside corner R15 (outside R16) has the same volume
    ref = pc.solid(cq.Workplane("XY").box(200, 150, 60).edges("|Z").fillet(16).faces("<Z").edges().fillet(5).faces(">Z").shell(-t).val())
    assert new.Volume() == pytest.approx(ref.Volume(), rel=2e-3)


def test_smallest_corner_radius_comes_from_the_crack_rule():
    """Corner rule: 100 ln √(1 + 2h / R) ≤ 100 ln(LDR) x corner_relief; with the material's LDR the answer is the first
    0.5 mm step that passes - checked against the formula itself."""
    from backend.app import crack_check, formula, master_data, mould_db
    mat = "CRCA D513 EDD (deep drawing)"
    r = pc.corner_radius_needed(5.0, 120.0, 1.2, mat, 0.5, 300)
    rule = next(x for x in mould_db.tables()["crack_rules"] if x["feature"] == "corner")
    env = ({k: float(v) for k, v in master_data.parameters("sheet_metal").items() if isinstance(v, (int, float))}
           | crack_check.material_env(mat)[0] | {"t": 1.2, "draw_depth": 120.0})
    ok = lambda R: formula.evaluate(rule["value_formula"], env | {"corner_r": R}) <= formula.evaluate(rule["limit_formula"], env | {"corner_r": R})  # noqa: E731
    assert r is not None and ok(r) and not ok(r - 0.5)


# ---------- the whole loop through the API ----------

def test_cover_fix_part_3d_end_to_end(tmp_path):
    """Simulation 1 finds the cover's faults; one draft makes them all; the approval makes rev B with the name and date kept;
    the corrected model has no fault left; the list for CAD and the history are there."""
    pid = _add(tmp_path, _cover(), "R4C-1", "ABS", "injection_moulding")
    plan = _plan(pid)
    kinds = sorted({i["kind"] for i in plan["items"]})
    assert kinds == ["core", "draft", "fillet", "rib"], plan["items"]     # the walls have no draft either
    assert all(i["ticked"] for i in plan["items"]) and plan["changed"] and plan["next_rev"]
    rib = next(i for i in plan["items"] if i["kind"] == "rib")
    assert rib["now"] == "4.00 mm" and rib["needed"].startswith("1.50 mm")
    assert plan["cost"]["volume_after_cm3"] < plan["cost"]["volume_before_cm3"]
    # untick the rib: the draft leaves it as it is
    part = _plan(pid, [i["id"] for i in plan["items"] if i["kind"] != "rib"])
    assert not next(i for i in part["items"] if i["kind"] == "rib")["ticked"]
    assert sorted(i["kind"] for i in part["done"]) == ["core", "draft", "fillet"]
    png = client.get(f"/api/parts/{pid}/part-fix.png")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    step = client.get(f"/api/parts/{pid}/part-fix.step")
    assert step.status_code == 200 and b"ISO-10303" in step.content[:200]
    rev0 = register.part_detail(pid, with_rm=False)["revisions"][0]["rev"]
    r = client.post(f"/api/parts/{pid}/part-fix", json={})
    assert r.status_code == 200, r.text
    ap = r.json()["approval"]
    assert ap["from_rev"] == rev0 and ap["to_rev"] != rev0 and ap["by"] and ap["at"]
    assert sorted(x["id"].split("-")[0] for x in ap["done"]) == ["core", "draft", "fillet", "rib"]
    assert register.part_detail(pid, with_rm=False)["revisions"][0]["rev"] == ap["to_rev"]
    s = _current_shape(pid)
    assert pc.ribs(s, 2.5, 0.6) == [] and pc.bosses(s, 2.5, 1.6) == []
    assert len(pc.sharp_edges(s, 20)) <= sum(1 for x in ap["cad"] if x["id"] == "fillet-left") * 8
    hist = client.get(f"/api/parts/{pid}/part-fix/history").json()
    assert hist[0]["to_rev"] == ap["to_rev"] and hist[0]["by"] == ap["by"]
    # decision 5: the new revision is checked again, nothing is changed by itself
    again = _plan(pid)
    assert not any(i["kind"] in ("rib", "core") for i in again["items"])
    assert register.part_detail(pid, with_rm=False)["revisions"][0]["rev"] == ap["to_rev"]


def test_nothing_ticked_makes_no_revision(tmp_path):
    pid = _add(tmp_path, _cover(), "R4C-2", "ABS", "injection_moulding")
    r = client.post(f"/api/parts/{pid}/part-fix", json={"ids": []})
    assert r.status_code == 400 and "no new revision" in r.json()["detail"]
    assert len(register.part_detail(pid, with_rm=False)["revisions"]) == 1


def test_sheet_bracket_hole_moved_end_to_end_and_cad_list_files(tmp_path):
    t, w, R = 2.0, 40.0, 2.0
    prof = cq.Workplane("XZ").polyline([(0, 0), (150, 0), (150, t), (t, t), (t, 80), (0, 80)]).close().extrude(-w)
    prof = prof.edges("|Y").edges(cq.selectors.NearestToPointSelector((t, w / 2, t))).fillet(R)
    prof = prof.edges("|Y").edges(cq.selectors.NearestToPointSelector((0, w / 2, 0))).fillet(R + t)
    holes = cq.Workplane("XY").pushPoints([(80, 5.5)]).circle(3).extrude(10).translate((0, 0, -5))
    pid = _add(tmp_path, prof.cut(holes).val(), "R4S-1", "CRCA IS 513 CR1 / D (DC01)", "sheet_metal_multistage")
    plan = _plan(pid)
    hole = [i for i in plan["items"] if i["kind"] == "hole"]
    assert len(hole) == 1 and hole[0]["now"] == "2.50 mm from the edge" and "moved 1.55 mm" in hole[0]["needed"]
    r = client.post(f"/api/parts/{pid}/part-fix", json={"ids": [hole[0]["id"]]})
    assert r.status_code == 200, r.text
    s = _current_shape(pid)
    assert pc.hole_problems(s, t, R, 2, 2) == []
    x = client.get(f"/api/parts/{pid}/part-fix/cad.xlsx")
    assert x.status_code == 200
    ws = load_workbook(io.BytesIO(x.content)).active
    # rows 1-2: logo and company name (branding, stage 35); the list starts in row 3
    assert ws.cell(4, 1).value == "Problem" and ws.cell(4, 6).value == "Why the software does not change it"
    p = client.get(f"/api/parts/{pid}/part-fix/cad.pdf")
    assert p.status_code == 200 and p.content[:4] == b"%PDF"


def test_cad_list_names_what_the_rules_do_not_change(tmp_path):
    """A hole with no room to move (both edges too close) goes to the list for CAD with the reason, not into the draft."""
    t = 2.0
    s = cq.Workplane("XY").box(100, 9, t).translate((50, 4.5, t / 2)).val()
    s = s.cut(cq.Solid.makeCylinder(3, 10, cq.Vector(50, 4.5, -5)))
    pid = _add(tmp_path, s, "R4S-2", "CRCA IS 513 CR1 / D (DC01)", "sheet_metal_multistage")
    plan = _plan(pid)
    cad = [c for c in plan["cad"] if c["kind"] == "hole"]
    assert cad and not cad[0]["fixable"] and "no room" in cad[0]["why_not"]
    assert not [i for i in plan["items"] if i["kind"] == "hole"]
    rows = client.get(f"/api/parts/{pid}/part-fix/cad").json()["rows"]
    assert any(r["kind"] == "hole" for r in rows)


def test_size_rules_are_example_parameters_rows():
    from backend.app import master_data
    assert pc.seed() == 0                                   # already in the master data
    rows = {(r["part_type"], r["parameter"]): r for r in master_data.tables()["Parameters"]}
    for key, (v, _u, _d) in pc.PARAMETERS.items():
        assert key in rows and float(rows[key]["value"]) == v and "EXAMPLE" in rows[key]["description"]
    assert pc.param("plastic", "fix_rib_wall_ratio") == 0.6 and pc.param("die_casting", "fix_rib_wall_ratio") == 0.8


def test_other_processes_are_refused_with_the_reason(tmp_path):
    from tests.test_rm_cost import add_part
    pid = add_part(project("R4M"), "machined_block.step", "C45 (EN8) bar", "machined", "R4M-1")
    r = client.get(f"/api/parts/{pid}/part-fix")
    assert r.status_code == 400 and "moulded and cast parts" in r.json()["detail"]


def test_drawn_tray_corner_end_to_end_crack_check_passes_after(tmp_path):
    """EDD tray 300 x 200 x 80, 1 mm, inside corner R5: the crack check is red at the corners; the draft raises the corner to
    the smallest radius that passes; after the approval the crack check of the new revision has no red corner."""
    s = cq.Workplane("XY").box(300, 200, 80).edges("|Z").fillet(6).faces("<Z").edges().fillet(5).faces(">Z").shell(-1.0).val()
    pid = _add(tmp_path, s, "R4T-1", "CRCA D513 EDD (deep drawing)", "sheet_metal_multistage")
    before = client.get(f"/api/parts/{pid}/crack-check").json()["rows"]
    assert [r["status"] for r in before if r["feature"] == "corner"] == ["red"]
    plan = _plan(pid)
    corner = [i for i in plan["items"] if i["kind"] == "box_corner"]
    assert len(corner) == 1 and corner[0]["now"] == "R5 (inside)"
    need = float(corner[0]["needed"].split()[0][1:])
    assert need == pc.corner_radius_needed(5.0, 79.0, 1.0, "CRCA D513 EDD (deep drawing)", 0.5, 1e9)
    r = client.post(f"/api/parts/{pid}/part-fix", json={"ids": ["box_corner"]})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/parts/{pid}/crack-check").json()["rows"]
    corners = [r for r in after if r["feature"] == "corner"]
    assert corners and all(r["status"] != "red" for r in corners), corners
    assert sorted(round(b["r"], 2) for b in pc.box_corners(_current_shape(pid), 1.0, 79)) == [need] * 4


def test_forging_inside_corner_gets_the_forging_fillet_end_to_end(tmp_path):
    """Forging rule: inside corners R3 (fix_fillet_min_mm, forging), no wall factor."""
    hub = cq.Workplane("XY").circle(60).extrude(15).faces(">Z").workplane().circle(30).extrude(25)
    pid = _add(tmp_path, hub.val(), "R4F-1", "C45 (EN8) forging steel", "forging_hot_closed")
    plan = _plan(pid)
    f = [i for i in plan["items"] if i["kind"] == "fillet"]
    assert len(f) == 1 and f[0]["where"] == "1 edge(s)" and f[0]["needed"].startswith("R3.00 mm")
    assert client.post(f"/api/parts/{pid}/part-fix", json={"ids": ["fillet"]}).status_code == 200
    s = _current_shape(pid)
    assert pc.sharp_edges(s, 20) == []
    # the R3 fillet ring round the hub: area (1 - π/4) R², its centroid R (10 - 3π) / (12 - 3π) out from the corner (Pappus)
    ring = (1 - np.pi / 4) * 9 * 2 * np.pi * (30 + 3 * (10 - 3 * np.pi) / (12 - 3 * np.pi))
    assert s.Volume() - hub.val().Volume() == pytest.approx(ring, rel=1e-3)


def test_die_casting_rib_rule_is_0_8_of_the_wall():
    s = pc.solid(cq.Workplane("XY").box(120, 80, 30).faces(">Z").shell(-3.0)
                 .union(cq.Workplane("XY").workplane(offset=-12).rect(3, 70).extrude(15)).val())
    assert [x["target"] for x in pc.ribs(s, 3.0, pc.param("die_casting", "fix_rib_wall_ratio"))] == [2.4]
    assert pc.ribs(s, 3.0, 1.0) == []                     # a 3 mm rib is not thicker than 1.0 x 3 mm


def test_thin_wall_made_thicker_inside_outside_kept():
    outer = cq.Workplane("XY").box(120, 80, 30)
    inner = cq.Workplane("XY").box(120 - 2.5 - 1.0, 75, 30).translate(((2.5 - 1.0) / 2, 0, 2.5))   # +X wall 1.0 mm
    s = pc.solid(outer.cut(inner).val())
    w = pc.walls(s, 2.5, 0.5, 1.6, 4, np.array([0, 0, 1.0]))
    assert [(round(x["gap"], 3), x["kind"]) for x in w] == [(1.0, "thin")]
    new = pc.fix_wall(s, w[0], 2.5)
    assert new.Volume() - s.Volume() == pytest.approx(1.5 * 75 * 27.5, rel=1e-4)
    assert new.BoundingBox().xmax == pytest.approx(60) and pc.walls(new, 2.5, 0.5, 1.6, 4, np.array([0, 0, 1.0])) == []


def test_output_pack_holds_the_list_for_cad():
    from backend.app import output_pack
    for pt in ("plastic", "die_casting", "sheet_metal", "forging"):
        paths = {x.get("path") for x in output_pack.catalogue(pt)}
        assert {"part-fix/cad.pdf", "part-fix/cad.xlsx"} <= paths, pt


def test_part_page_offers_fix_part_3d_and_the_step_fix_names_it():
    from pathlib import Path
    from backend.app import step_revs
    js = (Path(__file__).resolve().parents[1] / "frontend" / "parts.js").read_text()
    assert js.count('id="pfOpen"') == 3                       # moulded / cast, sheet metal, forging
    assert "/part-fix/cad.pdf" in js and "/part-fix/cad.xlsx" in js and "Approve: make revision" in js
    assert "Fix part 3D" in step_revs.FIX["sim1"][1]


def test_approval_needs_a_login_on_the_server_and_starts_the_rerun(tmp_path, monkeypatch):
    """Decision 2: any logged-in user - no login, no approval. Decision 5: the approval starts the run of the later steps."""
    from backend.app import auth, step_runner
    pid = _add(tmp_path, _cover(), "R4L-1", "ABS", "injection_moulding")
    with monkeypatch.context() as m:                        # the test's other patches (fresh databases) stay
        m.setattr(auth, "server_mode", lambda: True)
        m.setattr(auth, "current", lambda: None)
        r = client.post(f"/api/parts/{pid}/part-fix", json={})
        assert r.status_code == 401                         # the server's login gate refuses it before the approval code
        with pytest.raises(register.RegisterError, match="Log in"):   # and the approval itself refuses it too
            register.part_fix_approve(pid, None)
    assert len(register.part_detail(pid, with_rm=False)["revisions"]) == 1
    started = []
    monkeypatch.setattr(step_runner, "start", lambda part_id, why="", **k: started.append((part_id, why)) or {})
    r = client.post(f"/api/parts/{pid}/part-fix", json={})
    assert r.status_code == 200, r.text
    assert started == [(pid, f"new part revision {r.json()['approval']['to_rev']} (part 3D correction)")]


def test_an_item_the_software_cannot_make_is_not_offered_only_listed_for_cad(tmp_path, monkeypatch):
    """Seen on the cover's rev B (R4 screenshots): draft and corner fillets were ticked although making them failed."""
    pid = _add(tmp_path, _cover(), "R4X-1", "ABS", "injection_moulding")

    def no_rib(*a, **k):
        raise pc.CorrectError("rib face moved by an earlier correction")
    monkeypatch.setattr(pc, "fix_rib", no_rib)
    plan = _plan(pid)
    assert "rib" not in {i["kind"] for i in plan["items"]}
    rib = [c for c in plan["cad"] if c["kind"] == "rib"]
    assert rib and "could not make it" in rib[0]["why_not"]
    part = _plan(pid, [i["id"] for i in plan["items"]])            # ticked by hand: still only on the CAD list
    assert "rib" not in {i["kind"] for i in part["items"]} and [c for c in part["cad"] if c["kind"] == "rib"]


def test_sharp_bend_red_in_the_crack_check_is_offered_and_fixed_end_to_end(tmp_path):
    """Flow check sample sheet_progressive_high (sheet_metal_bracket.step, 2 mm CRCA, sharp R0 bend): the design rule read the
    default radius (1 x t, passed) while Simulation 1 read R0 from the flat pattern (100 % strain, red). Root cause: the plan
    offered a bend radius only when the design rule failed. Now a red bend in the crack check is offered too, at the larger of
    min_bend_r_factor x t and the smallest radius the crack rule passes; after the approval no bend is red."""
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "samples" / "sheet_metal_bracket.step"
    s = cq.importers.importStep(str(src)).val()
    pid = _add(tmp_path, s, "R4B-1", "Mild steel CRCA / HR", "sheet_metal_progressive")
    before = client.get(f"/api/parts/{pid}/crack-check").json()["rows"]
    assert [r["status"] for r in before if r["feature"] == "bend"] == ["red"]
    plan = _plan(pid)
    bend = [i for i in plan["items"] if i["kind"] == "bend_radius"]
    assert len(bend) == 1 and bend[0]["now"] == "R0" and bend[0]["needed"].startswith("R2 "), bend
    need = pc.radius_needed("bend", "R", 0.0, {"t": 2.0, "angle_deg": 90.0}, "Mild steel CRCA / HR", 0.5, 20)
    assert need is not None and need <= 2.0
    r = client.post(f"/api/parts/{pid}/part-fix", json={})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/parts/{pid}/crack-check").json()
    assert after["rev"] == "B" and after["counts"]["red"] == 0, after["rows"]
    assert _plan(pid)["items"] == []


@pytest.mark.skipif(not __import__("backend.app.fea", fromlist=["x"]).available()["available"],
                    reason="Gmsh and CalculiX are needed for a real strength check")
def test_core_insert_of_the_filleted_part_is_still_strength_checked(tmp_path, monkeypatch):
    """Flow check sample insert_moulding: after Fix part 3D (draft + fillets, rev B) the FEA of the core insert failed:
    "Gmsh took more than 5 minutes". Root cause (real geometry, rev B core insert): where three fillets meet, the corner patch
    has a zero-length edge and Gmsh never finished meshing it (rev A core insert: 0.6 s). Fix: like a part Gmsh cannot mesh,
    a part Gmsh is too slow on is checked on the flat-layer shape (only less steel: the safe side)."""
    from pathlib import Path
    from types import SimpleNamespace
    from backend.app import fea
    src = Path(__file__).resolve().parents[1] / "samples" / "insert_moulded_housing.step"
    p = project("R4I")
    with open(src, "rb") as fh:
        m = client.post("/api/import/step", files={"file": (src.name, fh)}).json()
    key = next(k for k, v in m["defs"].items() if not v["is_assembly"] and (v.get("suggestion") or {}).get("process") == "insert_moulding")
    r = client.post(f"/api/import/{m['token']}/commit", json={"project_id": p["id"], "items": {key: {
        "material": "PA66 GF30", "process": "insert_moulding", "part_code": "R4I-1"}}})
    assert r.status_code == 200, r.text
    pid = next(x["id"] for x in client.get("/api/parts", params={"q": "R4I-1"}).json()["rows"] if x["part_code"] == "R4I-1")
    client.put(f"/api/parts/{pid}", json={"annual_volume": 100000})
    s = client.get(f"/api/parts/{pid}/simulation")
    assert s.status_code == 200, s.text
    kinds = {i["kind"] for i in _plan(pid)["items"]}
    assert "fillet" in kinds
    assert client.post(f"/api/parts/{pid}/part-fix", json={}).status_code == 200
    _, rev, designs = register.tool_designs(pid)
    assert rev["rev"] == "B"
    des = designs[0][1]
    c = next(c for c in fea.targets(des, des["part_type"]) if c.name.lower().startswith("core insert"))
    R = fea.rules(des["part_type"])
    job = (des, c, 800000.0, "test", None, (1e9, 1e9), R, "core insert rev B", c.shape, "", "k", None)
    res = fea._solve_one(job)
    assert not res.get("failed") and res["max_von_mises_mpa"] > 0
    # 30 Dec 2026: the corners are rounded in groups, so that corner has no zero-length edge any more: checked as designed
    assert "flat layers" not in res["mesh_note"]
    # and a shape Gmsh is too slow on is still checked, on its flat layers (less steel: it bends more; its peak stress can be lower)
    real, asked = fea.check_part, []

    def slow_once(shape, *a, **k):
        asked.append(shape)
        if len(asked) == 1:
            raise fea.FeaError("Gmsh took more than 5 minutes")
        return real(shape, *a, **k)
    monkeypatch.setattr(fea, "check_part", slow_once)
    layered = fea._solve_one(job)
    assert not layered.get("failed") and "flat layers" in layered["mesh_note"] and len(asked) == 2
    assert layered["max_deflection_mm"] >= res["max_deflection_mm"]
