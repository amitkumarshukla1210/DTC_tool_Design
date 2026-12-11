"""Stage 72b: weld / assembly fixtures - one per station that holds parts, designed from the 3D (base plate, rest pads,
locators, clamps), costed from its BOM in scope fixture, × copies, amortised in the landed cost, CAPEX plan lines, typed override,
STEP / drawing / BOM outputs."""

import io

import pytest

from backend.app import costing_setup, fixture, master_data, mould_db
from tests.test_assembly import _frame
from tests.test_rm_cost import client


def test_seed_is_shipped_and_example_flagged():
    assert not any(fixture.seed().values())
    p = master_data.parameters("assembly")
    assert all(k in p for k in fixture.PARAMETERS)
    sp = [r for r in mould_db.tables()["standard_parts"] if str(r["element"]).startswith("Fixture")]
    assert {r["element"] for r in sp} == set(fixture.ELEMENTS.values()) and all(r["is_example"] for r in sp)
    f = [r for r in costing_setup.tables()["cost_formulas"] if r["scope"] == fixture.SCOPE]
    assert [r["name"] for r in f if r["is_result"]] == ["station_fixture"]


def _costed_frame():
    root, kids = _frame()
    for name, pid in kids.items():
        client.put(f"/api/parts/{pid}", json={"process": "bought_out", "sourcing": "bought_out", "unit_price": 10})
    client.put(f"/api/parts/{root}", json={"annual_volume": 50000})
    r = client.post(f"/api/parts/{root}/piece-cost", json={})
    assert r.status_code == 200 and r.json()["stored"], r.text
    return root, client.get(f"/api/parts/{root}/piece-cost/trace").json()


def test_station_fixtures_designed_and_costed_from_their_bom():
    root, tr = _costed_frame()
    n, a = tr["nodes"], tr["assembly"]
    v = lambda k: n[k]["value"]  # noqa: E731
    fx = a["fixtures"]
    assert fx and not a["fixture_typed"]
    procs = {s["no"]: s["machine_id"] for s in a["stations"]}
    assert {f["layout"]["machine_id"] for f in fx} <= set(procs.values())
    assert all(procs[f["no"]] not in ("INSP-FINAL",) for f in fx)          # no fixture at the inspection station
    weld = next(f for f in fx if f["layout"]["machine_id"] == "WELD-MIG-M")
    lay = weld["layout"]
    assert set(lay["names"]) == {"base_plate", "upright_plate"} and len(lay["held"]) == 3     # 1 base + 2 uprights placed
    p = master_data.parameters("assembly")
    # pads only under the base-level part; 2 locators and 1 clamp per instance + 1 clamp per welded joint
    assert len(lay["pads"]) == p["fixture_pads_per_part"]
    assert len(lay["locators"]) == 3 * p["fixture_locators_per_part"]
    assert len(lay["clamps"]) == 3 * p["fixture_clamps_per_part"] + p["fixture_clamps_per_weld_joint"]
    # the cost formulas run on the design's BOM
    k = f"fx{weld['no']}:"
    assert v(k + "in:pads") == len(lay["pads"]) and v(k + "in:clamps") == len(lay["clamps"])
    assert v(k + "calc:plate_l") == pytest.approx(max(lay["parts_l"] + 2 * p["fixture_margin_mm"], p["fixture_min_plate_mm"]))
    assert v(k + "calc:plate_kg") == pytest.approx(v(k + "calc:plate_l") * v(k + "calc:plate_w") * p["fixture_plate_t_mm"] * 7.85 / 1e6)
    assert v(k + "calc:std_parts_cost") == pytest.approx(len(lay["pads"]) * 450 + len(lay["locators"]) * 650 + len(lay["clamps"]) * 1800)
    assert v(k + "calc:fixture_each") == pytest.approx(v(k + "calc:factored_cost") * 1.12 * 1.10)
    assert weld["total"] == pytest.approx(weld["each"] * weld["copies"])
    bom = {r["name"]: r for r in weld["bom"]}
    assert bom["Clamp"]["qty"] == len(lay["clamps"]) and bom["Clamp"]["code"] == "FIX-TGL-M"
    # Σ stations → fixture cost → amortised per piece
    assert v("fixtures_cost") == pytest.approx(sum(f["total"] for f in fx))
    assert v("calc:fixture_amortisation") == pytest.approx(v("fixtures_cost") / v("in:lifetime_volume"))
    assert a["fixture_cost"] == pytest.approx(v("fixtures_cost")) and tr["is_example"]


def test_robotic_station_gets_factor_and_pneumatic_clamps():
    root, kids = _frame()
    for pid in kids.values():
        client.put(f"/api/parts/{pid}", json={"process": "bought_out", "sourcing": "bought_out", "unit_price": 10})
    typed = [{"id": "J1", "a": "base_plate", "b": "upright_plate", "process": "mig_r", "length_mm": 400, "count": 0, "sides": 2}]
    assert client.put(f"/api/parts/{root}/joints", json={"joints": typed}).json()["stored"]
    tr = client.get(f"/api/parts/{root}/piece-cost/trace").json()
    f = tr["assembly"]["fixtures"][0]
    n = tr["nodes"]
    k = f"fx{f['no']}:"
    assert f["layout"]["robotic"] and n[k + "in:is_robotic"]["value"] == 1
    assert n[k + "calc:factored_cost"]["value"] == pytest.approx(n[k + "calc:direct_cost"]["value"] * 1.6)
    assert next(r for r in f["bom"] if r["name"] == "Clamp")["code"] == "FIX-PNEU-CL"
    # a typed fixture cost replaces the rules
    assert client.put(f"/api/parts/{root}/joints", json={"joints": typed, "fixture_cost": 120000}).json()["stored"]
    tr = client.get(f"/api/parts/{root}/piece-cost/trace").json()
    assert tr["assembly"]["fixture_typed"] and tr["nodes"]["in:fixture_cost"]["value"] == 120000
    assert "fixtures_cost" not in tr["nodes"]


def test_fixture_outputs_and_capex_plan():
    root, tr = _costed_frame()
    no = tr["assembly"]["fixtures"][0]["no"]
    s = client.get(f"/api/parts/{root}/fixtures/{no}/step")
    assert s.status_code == 200 and b"ISO-10303-21" in s.content[:200]
    pdf = client.get(f"/api/parts/{root}/fixtures/{no}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    from pypdf import PdfReader
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "FIXTURE DRAWING" in text and "FIX-TGL-M" in text
    dxf = client.get(f"/api/parts/{root}/fixtures/{no}/dxf")
    assert dxf.status_code == 200 and b"CLAMPS" in dxf.content
    rep = client.get(f"/api/parts/{root}/part-costing.pdf")
    rtext = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(rep.content)).pages)
    assert "Weld / assembly fixtures" in rtext and "CAPEX plan" in rtext
    x = client.get(f"/api/parts/{root}/fixtures/bom.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    v = client.get(f"/api/parts/{root}/fixtures").json()
    assert v["fixtures"] and v["currency"] and v["fixture_cost"] == pytest.approx(tr["assembly"]["fixture_cost"])
    assert client.get(f"/api/parts/{root}/fixtures/99/pdf").status_code == 400
    # CAPEX plan: one 'fixture' line per station, amounts in INR
    part = client.get(f"/api/parts/{root}").json()
    plan = client.post(f"/api/projects/{part['project_id']}/capex/build").json()
    assert plan["created"] >= len(tr["assembly"]["fixtures"])
    lead = client.get(f"/api/projects/{part['project_id']}/leader").json()
    items = lead["plan"]["items"]
    lines = [i for i in items if i["kind"] == "fixture"]
    assert len(lines) == len(tr["assembly"]["fixtures"])
    assert sum(i["amount_inr"] for i in lines) == pytest.approx(sum(f["inr"] for f in tr["assembly"]["fixtures"]))
    assert lead["capex"]["fixture_inr"] == pytest.approx(sum(i["amount_inr"] for i in lines))


def test_assembly_output_pack_holds_the_fixtures():
    import zipfile

    from backend.app import output_pack
    root, tr = _costed_frame()
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/parts/{root}/fixtures/pack.zip").content))
    names = z.namelist()
    assert any(n.endswith("_fixture_bom.xlsx") for n in names)
    for f in tr["assembly"]["fixtures"]:
        assert sum(1 for n in names if n.startswith(f"station_{f['no']}_")) == 3        # STEP, PDF, DXF
    p = client.post(f"/api/parts/{root}/output-packs", json={"force": True})
    assert p.status_code == 200, p.text
    done = output_pack.wait(root, p.json()["id"], 600)
    got = {it["label"]: it["status"] for it in done["items"]}
    assert all(s == "done" for s in got.values()), got
    assert any("Fixture release pack" in k for k in got)
