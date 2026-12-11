"""Stage 71c: post processes (master data, traced), should-cost report PDF, part page, family from Import, output rows."""

import pytest

from backend.app import costing_setup, output_pack, part_costing_pdf, post_process
from tests.test_rm_cost import SAMPLES, add_part, client, project


def _costed(code, file="plastic_cover.step", material="ABS", process="injection_moulding"):
    pid = add_part(project(code), file, material, process, code)
    client.put(f"/api/parts/{pid}", json={"annual_volume": 100000})
    for k in ("rm-cost", "tool-cost", "piece-cost"):
        r = client.post(f"/api/parts/{pid}/{k}", json={})
        assert r.status_code == 200, (k, r.text)
    return pid


def test_seed_is_shipped_and_example_flagged():
    assert not any(post_process.seed().values())                  # already in the shipped master data
    rows = {r["code"]: r for r in post_process.table()}
    assert {"gate_trim", "deflash", "drilling", "tapping", "heat_treat", "zinc_plating", "inspection"} <= set(rows)
    assert all(r["is_example"] for r in rows.values())
    f = {r["name"]: r for r in costing_setup.tables()["cost_formulas"] if r["scope"] == post_process.SCOPE}
    assert sum(1 for r in f.values() if r["is_result"]) == 1 and "post_cost" in f
    piece = {r["name"]: r["formula"] for r in costing_setup.tables()["cost_formulas"] if r["scope"] == "piece"}
    assert "post_process_cost" in piece["before_profit"]


def test_no_pick_no_change_and_picks_are_traced():
    pid = _costed("PP1")
    tr0 = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    assert tr0["post_processes"] == [] and part_costing_pdf.env_of(tr0)["post_process_cost"] == 0     # no pick → same cost as before
    offered = {x["code"] for x in client.get(f"/api/parts/{pid}/post-processes").json()["offered"]}
    assert "gate_trim" in offered and "heat_treat" not in offered                                    # plastic: trim, no heat treatment
    r = client.put(f"/api/parts/{pid}/post-processes", json={"post_processes": [{"code": "gate_trim"}, {"code": "painting"}]})
    assert r.status_code == 200, r.text
    tr = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    lines = {x["code"]: x for x in tr["post_processes"]}
    assert set(lines) == {"gate_trim", "painting"} and all(x["value"] > 0 and x["is_example"] for x in lines.values())
    n = tr["nodes"]
    assert sum(x["value"] for x in lines.values()) == pytest.approx(part_costing_pdf.env_of(tr)["post_process_cost"])
    for x in lines.values():
        assert x["node"] in n and n[x["node"]].get("formula")                                         # every line has its trace
    assert tr["value"] > tr0["value"]
    # the old typed-values form keeps the chosen post processes
    client.post(f"/api/parts/{pid}/piece-cost", json={"piece_inputs": {"secondary_ops_pct": 4}})
    d = client.get(f"/api/parts/{pid}").json()
    assert [x["code"] for x in d["piece_inputs"]["post_processes"]] == ["gate_trim", "painting"]
    bad = client.put(f"/api/parts/{pid}/post-processes", json={"post_processes": [{"code": "nope"}]})
    assert bad.status_code == 400


def test_drilling_counts_holes_and_typed_quantity_wins():
    pid = _costed("PP2", "forged_flange.step", "C45 (EN8) forging steel", "forging_hot_closed")
    client.put(f"/api/parts/{pid}/post-processes", json={"post_processes": [{"code": "drilling"}, {"code": "tapping", "qty": 2}]})
    tr = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    n = tr["nodes"]
    drill = next(x for x in tr["post_processes"] if x["code"] == "drilling")
    tap = next(x for x in tr["post_processes"] if x["code"] == "tapping")
    assert n[drill["node"].rsplit("calc:", 1)[0] + "in:qty"]["value"] >= 4          # 4 bolt holes (+ bore) from the 3D
    assert n[tap["node"].rsplit("calc:", 1)[0] + "in:qty"]["value"] == 2


def test_should_cost_report_pdf_matches_the_trace():
    pid = _costed("PP3")
    tr = client.get(f"/api/parts/{pid}/piece-cost/trace").json()
    assert part_costing_pdf.evaluate(tr) == pytest.approx(tr["value"])              # the what-if re-run gives the same cost
    els = part_costing_pdf.breakdown(tr)
    assert sum(e["value"] for e in els) == pytest.approx(tr["value"])               # breakdown adds up to the should-cost
    up = part_costing_pdf.evaluate(tr, {"rm_cost": 1.1})
    assert up > tr["value"]
    r = client.get(f"/api/parts/{pid}/part-costing.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and len(r.content) > 10000
    import pypdf
    text = "".join(p.extract_text() for p in pypdf.PdfReader(__import__("io").BytesIO(r.content)).pages)
    for s in ("1. Executive summary", "2. Assumptions", "3. Cost breakdown", "4. Price levers", "5. Raw material", "6. Process",
              "7. Tooling", "8. Packaging", "9. Logistics", "10. Mark-ups", "MISSING"):
        assert s in text, s
    assert f"{tr['value']:,.2f}" in text
    assert any(x.get("path") == "part-costing.pdf" for x in output_pack.catalogue("plastic"))


def test_part_page_route_and_import_returns_part_ids_by_key():
    r = client.get("/part")
    assert r.status_code == 200 and "part-page.js" in r.text
    p = project("PP4")
    with open(SAMPLES / "plastic_cover.step", "rb") as fh:
        m = client.post("/api/import/step", files={"file": ("plastic_cover.step", fh)}).json()
    r = client.post(f"/api/import/{m['token']}/commit", json={
        "project_id": p["id"], "items": {m["root"]: {"material": "ABS", "process": "injection_moulding", "part_code": "PP4-1"}}})
    assert r.status_code == 200
    assert r.json()["part_ids_by_key"][m["root"]] == r.json()["part_ids"][0]


def test_family_from_import_shows_on_the_part():
    p = project("PP5")
    a, b = add_part(p, code="PP5-A"), add_part(p, code="PP5-B")
    for pid in (a, b):
        assert client.post(f"/api/parts/{pid}/tool-cost", json={}).status_code == 200
    r = client.post("/api/families", json={"code": "FAM-PP5", "name": "Covers", "members": [
        {"part_id": a, "cavities": 2}, {"part_id": b, "cavities": 1}]})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/families/{r.json()['id']}/calculate", json={}).status_code == 200
    f = client.get(f"/api/parts/{a}/family").json()                     # the part page Tool / mould cost tab reads this
    assert f and f["code"] == "FAM-PP5"
    tr = client.get(f"/api/parts/{a}/piece-cost/trace")
    assert tr.status_code == 200
