"""Stage 72a: welded / assembled parts - joints from the 3D, joining scope per joint, line balancing, landed-cost roll-up with
R&D %, typed and Excel joint lists, assembly costing report, and the complete examples (DC motor, couch)."""

import io

import pytest

from backend.app import assembly, assembly_demo, costing_setup, joint_detect, master_data, mould_db, register
from tests.test_rm_cost import SAMPLES, client, project

P = {"contact_tol_mm": 0.05, "hole_clearance_mm": 1.0, "lap_min_width_mm": 10, "fastener_max_volume_pct": 5}


def test_seed_is_shipped_and_example_flagged():
    assert not any(assembly.seed().values())                      # already in the shipped master data
    procs = assembly.processes()
    assert {"mig_m", "mig_r", "tig_m", "spot_r", "screw", "rivet", "press_fit", "adhesive_r", "coil_winding", "eol_test",
            "loading", "labelling"} <= set(procs)
    assert all(r["is_example"] for r in procs.values()) and all(r["is_example"] for r in assembly.rules())
    machines = {m["machine_id"] for m in costing_setup.tables()["machines"]}
    assert {r["machine_id"] for r in procs.values()} <= machines   # every process has its machine (MHR traced)
    for scope in (assembly.JOIN_SCOPE, assembly.ASSY_SCOPE):
        f = [r for r in costing_setup.tables()["cost_formulas"] if r["scope"] == scope]
        assert sum(1 for r in f if r["is_result"]) == 1
    p = master_data.parameters("assembly")
    assert p["rd_pct"] == 2 and p["markup_on_children"] == 0 and p["oee_pct"] == 85
    assert "joining_processes" in mould_db.tables() and "joint_rules" in mould_db.tables()


def test_joints_found_in_the_3d():
    r = joint_detect.find(str(SAMPLES / "welded_frame.step"), None, P)
    j = {(x["a"], x["b"], x["contact"]): x for x in r["joints"]}
    seam = j[("base_plate", "upright_plate", "seam")]
    assert seam["instances"] == 2 and seam["length_mm"] == pytest.approx(400, abs=1)        # two uprights, 200 mm each
    assert j[("base_plate", "stiffener", "lap")]["area_mm2"] == pytest.approx(7200, rel=0.01)
    bolt = j[("base_plate", "bolt_m8", "fastener")]
    assert bolt["instances"] == 4 and bolt["fastener"] == "screw"
    frame = joint_detect.find(str(SAMPLES / "sofa_3_seater.step"), None, P, "sofa_frame_assy")    # a sub-assembly inside the file
    butt = next(x for x in frame["joints"] if x["contact"] == "butt")
    assert (butt["a"], butt["b"], butt["instances"]) == ("frame_rail", "cross_member", 8)
    assert butt["length_mm"] == pytest.approx(8 * 160, abs=2)         # tube end welded all round: 4 × 40 mm each
    with pytest.raises(joint_detect.JointError):
        joint_detect.find(str(SAMPLES / "machined_shaft.step"), None, P)


def _frame():
    """Welded frame: plates costed as sheet-metal parts, bolts bought; the assembly from its 3D (joints found)."""
    proj = project("WF")
    with open(SAMPLES / "welded_frame.step", "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("welded_frame.step", fh)}).json()
    items = {k: ({"process": "assembly"} if d["is_assembly"] else {"process": "bought_out", "sourcing": "bought_out"} if "bolt" in d["name"]
                 else {"material": "Mild steel CRCA / HR", "process": "sheet_metal_multistage", "sourcing": "make"})
             for k, d in m["defs"].items()}
    ids = client.post(f"/api/import/{m['token']}/commit", json={"project_id": proj["id"], "items": items}).json()["part_ids_by_key"]
    root = ids[m["root"]]
    kids = {m["defs"][k]["name"]: pid for k, pid in ids.items() if pid != root}
    return root, kids


def test_assembly_needs_its_children_costed_first():
    root, kids = _frame()
    r = client.post(f"/api/parts/{root}/piece-cost", json={})
    assert r.status_code == 400 and "Cost the child parts first" in r.json()["detail"] and "no buy price" in r.json()["detail"]


def test_welded_frame_landed_cost_is_traced_end_to_end():
    root, kids = _frame()
    for name, pid in kids.items():
        if name == "bolt_m8":
            client.put(f"/api/parts/{pid}", json={"unit_price": 12.5, "price_currency": "INR"})
            continue
        client.put(f"/api/parts/{pid}", json={"annual_volume": 50000})
        for k in ("rm-cost", "tool-cost", "piece-cost"):
            assert client.post(f"/api/parts/{pid}/{k}", json={}).status_code == 200, (name, k)
    client.put(f"/api/parts/{root}", json={"annual_volume": 50000})
    r = client.post(f"/api/parts/{root}/piece-cost", json={})
    assert r.status_code == 200 and r.json()["stored"], r.text
    tr = client.get(f"/api/parts/{root}/piece-cost/trace").json()
    n, a = tr["nodes"], tr["assembly"]
    v = lambda k: n[k]["value"]  # noqa: E731
    # joints from the 3D with the Joint rules: MIG seam both sides, spot welds on the lap, 4 screws, loading of 8 parts
    procs = {j["process"]: j for j in a["joints"]}
    assert procs["mig_m"]["sides"] == 2 and procs["mig_m"]["length_mm"] == pytest.approx(400, abs=1)
    assert procs["spot_m"]["count"] == 3 and procs["screw"]["count"] == 4 and procs["loading"]["count"] == 8
    mig = procs["mig_m"]
    assert mig["time_s"] == pytest.approx(400 * 2 / 350 * 60 + 20, rel=1e-6)            # length × sides ÷ speed + handling
    # children: 1 base + 2 uprights + 1 stiffener + 4 bolts
    assert {c["name"]: c["quantity"] for c in a["children"]} == {"base_plate": 1, "upright_plate": 2, "stiffener": 1, "bolt_m8": 4}
    assert v("children_cost") == pytest.approx(sum(c["cost"] * c["quantity"] for c in a["children"]))
    # the three figures and the landed build-up
    assert v("calc:value_add") == pytest.approx(v("joining_cost") + v("consumables_cost") + v("calc:fixture_amortisation"))
    assert v("calc:rollup_cost") == pytest.approx(v("children_cost") + v("calc:value_add"))
    assert v("calc:overhead") == pytest.approx(v("calc:value_add") * 8 / 100)                # on the value-add only
    assert v("calc:rd_cost") == pytest.approx((v("calc:rollup_cost") + v("calc:rejection_cost") + v("calc:overhead")) * 2 / 100)
    assert v("calc:ex_works") == pytest.approx(v("calc:before_profit") + v("calc:profit") + v("calc:packing"))
    assert tr["value"] == pytest.approx(v("calc:ex_works") + v("calc:logistics"))
    assert a["figures"]["full"] == tr["value"] and tr["is_example"]
    # line: takt from volume, every joint on a station, line cost = Σ stations
    assert a["takt_s"] == pytest.approx(300 * 2 * 8 * 3600 * 0.85 / 50000)
    assert sorted(x for s in a["stations"] for x in s["joints"]) == sorted(j["id"] for j in a["joints"])
    assert v("joining_cost") == pytest.approx(sum(s["cost"] for s in a["stations"]))
    assert a["cycle_s"] == pytest.approx(max(s["cycle_s"] for s in a["stations"]))
    # every station cost and child cost has its trace node; MHR is the full machine trace
    assert all(s["node"] in n for s in a["stations"]) and any(k.endswith("mhr:result") or ":mhr:" in k for k in n)
    pdf = client.get(f"/api/parts/{root}/part-costing.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    from pypdf import PdfReader
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Landed cost build-up" in text and "Line balancing" in text and "R&D / engineering" in text
    assert client.post(f"/api/parts/{root}/piece-cost", json={}).json()["stored"] is False        # nothing changed


def test_typed_and_excel_joint_lists(monkeypatch):
    root, kids = _frame()
    for pid in kids.values():                      # children priced as bought, so the assembly can be costed quickly
        client.put(f"/api/parts/{pid}", json={"process": "bought_out", "sourcing": "bought_out", "unit_price": 10})
    j = client.get(f"/api/parts/{root}/joints").json()
    assert not j["saved"] and {x["process"] for x in j["joints"]} >= {"mig_m", "spot_m", "screw"}
    typed = [{"id": "J1", "a": "base_plate", "b": "upright_plate", "process": "mig_r", "length_mm": 400, "count": 0, "sides": 2},
             {"id": "J2", "a": "welded_frame", "b": "", "process": "final_inspection", "count": 1}]
    r = client.put(f"/api/parts/{root}/joints", json={"joints": typed, "fixture_cost": 250000})
    assert r.status_code == 200 and r.json()["stored"], r.text
    tr = client.get(f"/api/parts/{root}/piece-cost/trace").json()
    assert [x["process"] for x in tr["assembly"]["joints"]] == ["mig_r", "final_inspection"]
    assert tr["nodes"]["in:fixture_cost"]["value"] == 250000 and tr["nodes"]["in:fixture_cost"]["source"]["type"] == "user"
    assert tr["nodes"]["calc:fixture_amortisation"]["value"] == pytest.approx(250000 / (50000 * 0 + tr["nodes"]["in:lifetime_volume"]["value"]))
    # Excel: template holds the list; upload replaces it, a wrong process is refused with its row
    x = client.get(f"/api/parts/{root}/joints/template.xlsx")
    assert x.status_code == 200
    up = client.post(f"/api/parts/{root}/joints/excel", files={"file": ("j.xlsx", x.content)})
    assert up.status_code == 200 and up.json()["rows"] == 2
    assert all(r["source"] == "excel" for r in register.part_detail(root, with_rm=False)["piece_inputs"]["joints"])
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(x.content))
    wb["Joints"]["E2"] = "laser_magic"
    buf = io.BytesIO()
    wb.save(buf)
    bad = client.post(f"/api/parts/{root}/joints/excel", files={"file": ("j.xlsx", buf.getvalue())})
    assert bad.status_code == 400 and "row 2" in bad.json()["detail"]
    assert client.put(f"/api/parts/{root}/joints", json={"joints": [{"process": "nope"}]}).status_code == 400
    assert client.put(f"/api/parts/{root}/joints", json={"joints": [{"process": "screw", "sides": 0}]}).status_code == 400
    back = client.put(f"/api/parts/{root}/joints", json={"joints": []})                     # back to the 3D joints
    assert back.status_code == 200 and not client.get(f"/api/parts/{root}/joints").json()["saved"]


def test_markup_on_children_switch():
    """Overhead and profit move onto the children when the switch is 1 (the formulas read the Parameter)."""
    from backend.app import formula
    f = {r["name"]: r["formula"] for r in costing_setup.tables()["cost_formulas"] if r["scope"] == "assembly"}
    env = {"value_add": 20.0, "children_cost": 400.0, "part_overhead_pct": 8}
    for switch, base in ((0, 20.0), (1, 420.0)):
        e = env | {"markup_on_children": switch}
        e["markup_base"] = formula.evaluate(f["markup_base"], e)
        assert e["markup_base"] == base and formula.evaluate(f["overhead"], e) == pytest.approx(base * 0.08)


def test_motor_example_complete_landed_cost():
    res = client.post("/api/assembly-examples", json={"which": "motor"})
    assert res.status_code == 200, res.text
    m = res.json()["motor"]
    assert m["problems"] == [] and m["summary"]
    names = {r["name"]: r for r in m["rows"]}
    assert {"rotor_assy", "brush_holder_assy", "dc_motor", "motor_housing", "shaft", "lamination", "terminal", "ferrite_magnet",
            "carbon_brush", "winding_wire", "pulley", "drive_gear"} <= set(names)
    assert names["motor_housing"]["process"] == "die_casting" and names["shaft"]["process"] == "machined"
    assert names["terminal"]["process"] == "sheet_metal_progressive" and names["ferrite_magnet"]["process"] == "bought_out"
    tr = client.get(f"/api/parts/{m['root_part_id']}/piece-cost/trace").json()
    a = tr["assembly"]
    kids = {c["name"]: c for c in a["children"]}
    assert kids["rotor_assy"]["is_assembly"] and kids["rotor_assy"]["cost"] == pytest.approx(names["rotor_assy"]["cost_inr"])
    rotor = client.get(f"/api/parts/{names['rotor_assy']['part_id']}/piece-cost/trace").json()
    assert {c["name"]: c["quantity"] for c in rotor["assembly"]["children"]}["lamination"] == 30
    assert "coil_winding" in {j["process"] for j in rotor["assembly"]["joints"]}
    s = m["summary"]
    assert sum(v for _l, v in s["lines"]) == pytest.approx(s["value_inr"], rel=1e-9)        # build-up adds up to the landed cost
    assert dict(s["lines"])["R&D / engineering"] > 0
    adhesive = next(st for st in a["stations"] if "J1" in st["joints"])                       # 42 s bead > 29.4 s takt → 2 in parallel
    assert adhesive["parallel"] == 2 and a["cycle_s"] <= a["takt_s"]
    again = client.post("/api/assembly-examples", json={"which": "motor"}).json()["motor"]     # idempotent: same project, same cost
    assert again["project_id"] == m["project_id"] and again["summary"]["value_inr"] == pytest.approx(s["value_inr"])
    assert client.post("/api/assembly-examples", json={"which": "boat"}).status_code == 400
    lead = client.get(f"/api/projects/{m['project_id']}/leader").json()                       # project dashboard: variant = product
    var = lead["variants"][0]
    assert var["bom_cost_inr"] == pytest.approx(s["value_inr"], rel=1e-6) and var["parts_missing"] == 0


def test_couch_example_frame_joints_from_the_3d():
    m = assembly_demo.build("couch")
    assert m["problems"] == []
    frame = next(r for r in m["rows"] if r["name"] == "sofa_frame_assy")
    tr = register.piece_trace(frame["part_id"])
    assert "sub-assembly sofa_frame_assy" in tr["assembly"]["joints_note"]
    assert {j["process"] for j in tr["assembly"]["joints"]} >= {"mig_m", "spot_m"}
    assert m["summary"]["value_inr"] > 5000                                                  # a couch costs thousands
