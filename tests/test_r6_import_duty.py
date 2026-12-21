"""R6 part 3: anti-dumping duty, imported tool items and imported raw material (end to end through the API).

Scenarios (owner's decisions P3-Q1..Q7):
- a duty is a % of the import value or an amount per kg in a currency; by HS code, country of origin, optional supplier,
  valid from / to; no supplier -> the "all other suppliers" rate; after the end month -> no duty, with a note
- a part or tool bought from abroad: duty by its own HS code (country comparison and landed cost)
- a tool made in India with imported tool steel, standard parts or mould base: landed price by the item's HS code
- a part made in India from imported raw material: landed price per kg by the material's HS code
- marked in Mould & die database -> Imported items (default local), changeable per tool BOM line / per part
"""

import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.app import imported_items, landed
from backend.app.main import app
from tests.test_rm_cost import add_part, approver, project

client = TestClient(app)
M = "2026-10"
STEEL = "2738 (1.2738)"


def add_rate(category, item, country, value, unit="%", currency="INR", month=M, valid_to="", approve=True):
    r = client.post("/api/rates", json={"category": category, "item": item, "country": country, "value": value, "unit": unit,
                                        "currency": currency, "month": month, "valid_to": valid_to, "approve": approve})
    assert r.status_code == 200, r.text
    return r.json()


def set_imports(rows):
    data = client.get("/api/mould-db").json()
    data["import_sources"] = [{"part_type": "", "supplier": "", "weight_kg": None, "is_example": False, "notes": ""} | r for r in rows]
    r = client.put("/api/mould-db", json=data)
    assert r.status_code == 200, r.text


def tool(pid, inputs=None, country=None):
    body = {"reason": "test"}
    if inputs is not None:
        body["tool_inputs"] = inputs
    if country is not None:
        body["tool_country"] = country
    r = client.post(f"/api/parts/{pid}/tool-cost", json=body)
    assert r.status_code == 200, r.text
    return client.get(f"/api/parts/{pid}/tool-cost/trace").json()


def line(tr, element):
    return next(x for x in tr["lines"] if x["element"] == element)


# ---------- the duty itself ----------

def test_anti_dumping_by_hand_percent_per_kg_supplier_and_end():
    approver()
    imported_items.seed()
    # % of CIF, all other suppliers: 12 % on HS 3903 from China (EXAMPLE seed)
    r = landed.import_cost(1000.0, 2.0, "CN", "3903", "2026-12", "sea", False, {})
    cif = 1000 + 12 * 2 + 0.005 * (1000 + 24)
    bcd, add = cif * 0.075, cif * 0.12
    sws = bcd * 0.10
    igst = (cif + bcd + sws + add) * 0.18                     # IGST is on the value with every duty, anti-dumping included
    assert r["add"] == pytest.approx(add) and r["igst"] == pytest.approx(igst)
    assert r["landed_with_igst"] == pytest.approx(cif + bcd + sws + add + igst + cif * 0.008 + 8 * 2)
    assert "all suppliers" in r["add_note"] and "12 % of CIF" in r["add_note"]
    # the supplier's own rate wins; another supplier gets the all-suppliers rate
    own = landed.import_cost(1000.0, 2.0, "CN", "3903", "2026-12", "sea", False, {}, "Example Supplier Co.")
    assert own["add"] == pytest.approx(cif * 0.04) and "supplier Example Supplier Co." in own["add_note"]
    other = landed.import_cost(1000.0, 2.0, "CN", "3903", "2026-12", "sea", False, {}, "Other Co")
    assert other["add"] == pytest.approx(add) and "no own rate for Other Co" in other["add_note"]
    # an 8-digit HS code finds the duty on its 4-digit heading
    assert landed.anti_dumping({}, "39031100", "CN", "", "2026-12", cif, 2.0)["add"] == pytest.approx(add)
    # amount per kg in USD: 0.73 USD/kg x 2 kg x approved forex
    kg = landed.import_cost(1000.0, 2.0, "CN", "7607", "2026-12", "sea", False, {})
    assert kg["add"] == pytest.approx(0.73 * 2 * 83.5) and "USD/kg" in kg["add_note"]
    # ended (valid to 2026-09): none for 2026-12, with a note; still applied in 2026-09
    ended = landed.import_cost(1000.0, 2.0, "CN", "7228", "2026-12", "sea", False, {})
    assert ended["add"] == 0 and "ended 2026-09" in ended["add_note"]
    # no duty from another country, and never on a local item
    assert landed.import_cost(1000.0, 2.0, "KR", "3903", "2026-12", "sea", False, {})["add"] == 0
    assert landed.import_cost(1000.0, 2.0, "IN", "3903", "2026-12", "sea", False, {})["add"] == 0


def test_rate_end_month_is_checked_and_saved():
    approver()
    bad = client.post("/api/rates", json={"category": "anti_dumping", "item": "3926", "country": "CN", "value": 5, "unit": "%",
                                          "month": "2026-10", "valid_to": "2026-05"})
    assert bad.status_code == 400 and "before the month it starts" in bad.text
    bad = client.post("/api/rates", json={"category": "anti_dumping", "item": "3926", "country": "CN", "value": 5, "unit": "%",
                                          "month": "2026-10", "valid_to": "Oct 2027"})
    assert bad.status_code == 400 and "valid to" in bad.text
    ok = add_rate("anti_dumping", "3926", "CN", 5, valid_to="2027-09")
    assert ok["valid_to"] == "2027-09" and ok["status"] == "approved"
    wb = load_workbook(io.BytesIO(client.get("/api/rates/download").content))
    rows = list(wb["Rates"].iter_rows(values_only=True))
    h = next(i for i, r in enumerate(rows) if r and r[0] == "id")
    head = list(rows[h])
    assert "valid_to" in head
    row = next(r for r in rows[h + 1:] if r[0] == ok["id"])
    assert row[head.index("valid_to")] == "2027-09"


# ---------- part and tool bought from abroad ----------

def test_country_comparison_adds_anti_dumping_by_the_parts_supplier():
    approver()
    pid = add_part(project("ADD1"))
    base = {x["country"]: x for x in client.get(f"/api/parts/{pid}/country-comparison", params={"countries": "IN,CN"}).json()["rows"]}
    assert base["CN"]["landed"]["add"] == 0 and base["CN"]["landed"]["add_note"] == ""
    add_rate("anti_dumping", "3926", "CN", 20)                       # part HS 3926 from China: 20 % (all suppliers)
    add_rate("anti_dumping", "8480", "CN", 1.5, unit="USD/kg", currency="USD")   # tool HS 8480: USD 1.5 per kg
    res = client.get(f"/api/parts/{pid}/country-comparison", params={"countries": "IN,CN"}).json()
    by = {x["country"]: x for x in res["rows"]}
    cn = by["CN"]["landed"]
    assert cn["add"] == pytest.approx(cn["cif"] * 0.20)
    assert cn["igst"] == pytest.approx((cn["cif"] + cn["bcd"] + cn["sws"] + cn["add"]) * cn["igst_pct"] / 100)
    assert cn["landed"] == pytest.approx(base["CN"]["landed"]["landed"] + cn["add"])          # IGST credit taken: + duty only
    t = by["CN"]["tool"]["landed"]
    assert t["add"] == pytest.approx(1.5 * 83.5 * by["CN"]["tool"]["weight_kg"]) and "USD/kg" in t["add_note"]
    assert by["IN"]["landed"]["add"] == 0                            # made in India: no import
    # the part's supplier in China has its own lower rate
    s = client.post("/api/suppliers", json={"name": "Shenzhen Moulds", "country": "CN"}).json()
    assert client.post(f"/api/parts/{pid}/suppliers", json={"supplier_id": s["id"], "role": "main"}).status_code == 200
    add_rate("anti_dumping", "3926 | Shenzhen Moulds", "CN", 3)
    cn2 = {x["country"]: x for x in client.get(f"/api/parts/{pid}/country-comparison",
                                                 params={"countries": "IN,CN"}).json()["rows"]}["CN"]["landed"]
    assert cn2["add"] == pytest.approx(cn2["cif"] * 0.03) and cn2["supplier"] == "Shenzhen Moulds"
    # downloads carry it
    wb = load_workbook(io.BytesIO(client.get(f"/api/parts/{pid}/country-comparison/export.xlsx", params={"countries": "IN,CN"}).content))
    rows = list(wb["Comparison (INR)"].iter_rows(values_only=True))       # the download has a branded title above the table
    h = next(i for i, r in enumerate(rows) if r and r[0] == "Country")
    head = list(rows[h])
    assert "Anti-dumping duty" in head and "Tool anti-dumping duty" in head
    cn_row = next(r for r in rows[h + 1:] if r[0] == "CN")
    assert cn_row[head.index("Anti-dumping duty")] == pytest.approx(cn2["add"])
    duty = list(wb["Duty basis"].iter_rows(values_only=True))
    dh = next(i for i, r in enumerate(duty) if r and r[0] == "Country")
    assert "Shenzhen Moulds" in next(r for r in duty[dh + 1:] if r[0] == "CN")[duty[dh].index("Part anti-dumping duty")]
    assert client.get(f"/api/parts/{pid}/country-comparison/export.pdf", params={"countries": "IN,CN"}).content[:4] == b"%PDF"


# ---------- tool made in India with imported items ----------

def test_imported_tool_steel_mould_base_and_standard_part_in_the_tool_cost():
    approver()
    imported_items.seed()
    pid = add_part(project("ADD2"))
    before = tool(pid)
    core0, base0 = line(before, "Core insert (steel)"), line(before, before["lines"][0]["element"])
    assert not before["imports"] and core0["imports"] == []
    # master data: the insert steel comes from Germany (HS 7228), the mould base series from China (HS 8480)
    series = before["base"]["series"]
    set_imports([{"kind": "tool_steel", "item": STEEL, "bought_from": "DE", "hs_code": "7228"},
                 {"kind": "mould_base", "item": series, "bought_from": "CN", "hs_code": "8480"}])
    add_rate("anti_dumping", "8480", "CN", 10)
    after = tool(pid)
    core = line(after, "Core insert (steel)")
    assert core["imports"] and core["imports"][0]["bought_from"] == "DE" and core["imports"][0]["hs_code"] == "7228"
    # landed steel rate per kg = DE rate (EUR) x forex, then freight, duty, IGST credit taken, clearance, inland
    used = {}
    exw = core["imports"][0]["exw_inr"]
    land = landed.import_cost(exw, 1.0, "DE", "7228", after["as_of"], "sea", True, used)
    assert core["imports"][0]["landed_inr"] == pytest.approx(land["landed"])
    node = next(n for k, n in after["nodes"].items() if k.startswith(f"steel:{STEEL}:from:DE") and n.get("import"))
    assert "HS 7228" in node["description"] and "landed" in node["description"]
    assert core["total"] != core0["total"]
    b = after["lines"][0]
    assert b["imports"] and b["imports"][0]["kind"] == "mould_base" and b["imports"][0]["add_inr"] > 0
    assert "Anti-dumping duty HS 8480 from CN" in b["imports"][0]["add_note"]
    assert b["total"] == pytest.approx(b["imports"][0]["landed_inr"])
    assert b["total"] > base0["total"]
    # one tool changes one line back to local: only that line returns to its old cost
    key = core["key"]
    after2 = tool(pid, inputs=(client.get(f"/api/parts/{pid}").json()["tool_inputs"] or {})
                  | {"bom": {key: {"bought_from": "IN"}}})
    assert line(after2, "Core insert (steel)")["total"] == pytest.approx(core0["total"])
    assert line(after2, "Cavity insert (steel)")["imports"]
    # a standard part on a line, bought from Germany for this tool only (HS on the line)
    gp = line(after2, "Guide pillar")
    r = client.put(f"/api/parts/{pid}/tool-bom", json={"key": gp["key"], "line": {"std_part": "HAS-GP-25", "bought_from": "DE",
                                                                                     "hs_code": "8480"}})
    assert r.status_code == 200, r.text
    t3 = client.get(f"/api/parts/{pid}/tool-cost/trace").json()
    g = line(t3, "Guide pillar")
    assert g["std_part"] == "HAS-GP-25" and g["imports"][0]["why"].startswith("your choice")
    assert g["total"] == pytest.approx(g["quantity"] * g["imports"][0]["landed_inr"])
    # the tool cost download lists every imported item with its duty
    wb = load_workbook(io.BytesIO(client.get(f"/api/parts/{pid}/tool-cost/export.xlsx").content))
    assert "Imported items" in wb.sheetnames
    cells = [c for r in wb["Imported items"].iter_rows(values_only=True) for c in r]
    assert "HAS-GP-25" in cells and STEEL in cells and "7228" in cells
    # a wrong country on a BOM line is refused
    bad = client.put(f"/api/parts/{pid}/tool-bom", json={"key": gp["key"], "line": {"bought_from": "ZZ"}})
    assert bad.status_code == 400 and "not a country" in bad.text


def test_a_tool_costed_in_another_country_keeps_its_local_price_with_a_note():
    approver()
    pid = add_part(project("ADD3"))
    set_imports([{"kind": "tool_steel", "item": STEEL, "bought_from": "DE", "hs_code": "7228"}])
    tr = tool(pid, country="CN")
    assert tr["country"] == "CN" and not tr["imports"]
    assert any("Indian import duties do not apply" in n for n in tr["import_notes"])


def test_imported_item_without_hs_code_on_the_line_is_reported():
    approver()
    pid = add_part(project("ADD4"))
    tr = tool(pid)
    gp = line(tr, "Guide pillar")
    # a local Misumi part (no Imported items row, so no HS code) switched to "bought from Germany" on this line only
    r = client.put(f"/api/parts/{pid}/tool-bom", json={"key": gp["key"], "line": {"std_part": "MIS-GP-25", "bought_from": "DE"}})
    assert r.status_code == 200 and r.json()["stored"] is False
    assert "MIS-GP-25 is bought from DE but has no HS code" in r.json()["message"]       # not stored: told why, nothing guessed


def test_foreign_standard_parts_are_imported_from_master_data():
    """Owner's decision 21 Dec 2026: HASCO (DE), DME (US), YUDO (KR), Punch (JP), Danly (US) standard parts are imported:
    Master data → Imported items has a row for each (EXAMPLE HS code and weight); Misumi / generic Indian parts stay local."""
    approver()
    rows = {r["item"]: r for r in client.get("/api/mould-db").json()["import_sources"] if r["kind"] == "standard_part"}
    assert {k: (r["bought_from"], r["supplier"], r["hs_code"]) for k, r in rows.items()} == {
        "HAS-GP-25": ("DE", "HASCO", "8480"), "DME-EP-6": ("US", "DME", "8480"), "YUDO-HN-1": ("KR", "YUDO", "8477"),
        "PUN-PP-6": ("JP", "Punch Industry", "8207"), "DAN-SPR-25": ("US", "Danly", "7320")}
    assert all(r["is_example"] and r["weight_kg"] > 0 for r in rows.values())
    assert imported_items.seed_standard_parts() == {"import_sources": 0}              # never added twice
    pid = add_part(project("ADD7"))
    tr = tool(pid)
    for code, from_ in (("DME-EP-6", "US"), ("MIS-EP-6", None)):
        ep = line(tr, "Ejector pin")
        r = client.put(f"/api/parts/{pid}/tool-bom", json={"key": ep["key"], "line": {"std_part": code}})
        assert r.status_code == 200 and r.json()["stored"] is not False, r.text
        e = line(client.get(f"/api/parts/{pid}/tool-cost/trace").json(), "Ejector pin")
        assert e["std_part"] == code
        if from_ is None:                                                              # Misumi India: plain catalogue price
            assert e["imports"] == [] and e["total"] == pytest.approx(e["quantity"] * 160.0)
            continue
        imp = e["imports"][0]
        assert (imp["bought_from"], imp["hs_code"], imp["supplier"]) == ("US", "8480", "DME")
        assert not imp["why"].startswith("your choice")                                # from Master data, not the line
        land = landed.import_cost(imp["exw_inr"], 0.04, "US", "8480", tr["as_of"], "sea", True, {}, "DME")
        assert imp["landed_inr"] == pytest.approx(land["landed"]) and land["bcd"] > 0
        assert e["total"] == pytest.approx(e["quantity"] * imp["landed_inr"]) and imp["landed_inr"] > imp["exw_inr"]
        tr = client.get(f"/api/parts/{pid}/tool-cost/trace").json()


# ---------- part made in India from imported raw material ----------

def rm(pid, inputs=None):
    body = {"reason": "test"}
    if inputs is not None:
        body["rm_inputs"] = inputs
    r = client.post(f"/api/parts/{pid}/rm-cost", json=body)
    assert r.status_code == 200, r.text
    return client.get(f"/api/parts/{pid}/rm-cost/trace").json()


def test_imported_raw_material_landed_with_anti_dumping_and_per_part_choice():
    approver()
    imported_items.seed()
    pid = add_part(project("ADD5"))
    r0 = rm(pid)
    local_rate = r0["nodes"]["in:material_rate"]["value"]
    assert r0["imported"] is None
    set_imports([{"kind": "raw_material", "part_type": "plastic", "item": "ABS", "bought_from": "CN", "hs_code": "3903"}])
    r1 = rm(pid)
    imp = r1["imported"]
    assert imp["bought_from"] == "CN" and imp["hs_code"] == "3903"
    land = imp["landed"]
    assert land["add"] == pytest.approx(land["cif"] * 0.12) and "all suppliers" in land["add_note"]
    rate_node = r1["nodes"]["in:material_rate:landed"]
    assert rate_node["value"] == pytest.approx(land["landed"]) and rate_node["value"] != pytest.approx(local_rate)
    assert r1["value"] != pytest.approx(r0["value"])
    wb = load_workbook(io.BytesIO(client.get(f"/api/parts/{pid}/rm-cost/export.xlsx").content))
    cells = [c for r in wb["Imported material"].iter_rows(values_only=True) for c in r]
    assert "CN" in cells and "3903" in cells and any(isinstance(c, str) and "12 % of CIF" in c for c in cells)
    # this part buys from the supplier with its own lower rate
    r2 = rm(pid, {"rm_supplier": "Example Supplier Co."})
    assert r2["imported"]["landed"]["add"] == pytest.approx(r2["imported"]["landed"]["cif"] * 0.04)
    assert r2["value"] < r1["value"]
    # this part buys locally: back to the local rate and cost
    r3 = rm(pid, {"rm_bought_from": "IN"})
    assert r3["imported"] is None and r3["value"] == pytest.approx(r0["value"])
    # a wrong country is refused
    bad = client.post(f"/api/parts/{pid}/rm-cost", json={"rm_inputs": {"rm_bought_from": "XX"}})
    assert bad.status_code == 400 and "not a country" in bad.text


def test_imported_items_master_table_is_checked():
    data = client.get("/api/mould-db").json()
    row = {"kind": "tool_steel", "part_type": "", "item": STEEL, "bought_from": "ZZ", "supplier": "", "hs_code": "7228",
           "weight_kg": None, "is_example": False, "notes": ""}
    assert client.put("/api/mould-db", json=data | {"import_sources": [row]}).status_code == 400
    assert client.put("/api/mould-db", json=data | {"import_sources": [row | {"bought_from": "DE", "part_type": "plastic"}]}).status_code == 400
    assert client.put("/api/mould-db", json=data | {"import_sources": [row | {"bought_from": "DE", "hs_code": ""}]}).status_code == 400
    assert client.put("/api/mould-db", json=data | {"import_sources": [row | {"bought_from": "de"}]}).status_code == 200
    assert client.get("/api/mould-db").json()["import_sources"][0]["bought_from"] == "DE"
