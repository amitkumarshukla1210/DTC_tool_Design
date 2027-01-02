"""Stage 73: the part page tabs Tool BOM (full BOM, editable, Excel / PDF), History (one timeline, version compare, change log)
and Output (every file of the part's process with its state); the main menu order."""

import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

from tests.test_die_cost import bracket, client, line, trace
from tests.test_fixture import _costed_frame
from tests.test_rm_cost import project
from backend.app import part_pages

FRONT = Path(__file__).resolve().parents[1] / "frontend"


def test_tool_bom_lists_cost_lines_with_source_and_typed_changes_recalculate():
    pid = bracket(project("TB1"))
    # stage 78b: this bracket's crack check is red (Simulation 1 Fail), so the Tool BOM is blocked until Go with risk
    assert client.get(f"/api/parts/{pid}/tool-bom").status_code == 409
    assert client.post(f"/api/parts/{pid}/steps/sim1/risk", json={"reason": "test: check the BOM lines"}).status_code == 200
    b = client.get(f"/api/parts/{pid}/tool-bom").json()
    assert b["cost"] and not b["is_assembly"]
    key = "blank|Die plate (cutting)"
    row = next(r for r in b["cost"] if r["key"] == key)
    assert row["grade"] == "D2 (1.2379)" and row["source"] == "calculated" and row["weight_each_kg"] > 0
    assert sum(r["total"] for r in b["cost"]) > 0 and b["tool_total"] == pytest.approx(trace(pid)["value"])
    before = b["tool_total"]
    r = client.put(f"/api/parts/{pid}/tool-bom", json={"key": key, "line": {"make": "Daido", "price_each": 9000}})
    assert r.status_code == 200, r.text
    b2 = client.get(f"/api/parts/{pid}/tool-bom").json()
    row2 = next(x for x in b2["cost"] if x["key"] == key)
    assert row2["source"] == "typed" and row2["make"] == "Daido" and row2["typed"]["price_each"] == 9000
    assert row2["total"] == pytest.approx(line(trace(pid), "blank", "Die plate (cutting)")["total"])
    assert b2["tool_total"] != pytest.approx(before)
    # downloads open
    x = client.get(f"/api/parts/{pid}/tool-bom.xlsx")
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    assert any("Daido" in str(c.value) for ws in wb for r in ws.iter_rows() for c in r)
    pdf = client.get(f"/api/parts/{pid}/tool-bom.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_history_is_one_timeline_with_version_compare():
    pid = bracket(project("TB2"))
    key = "blank|Die plate (cutting)"
    client.put(f"/api/parts/{pid}/tool-bom", json={"key": key, "line": {"price_each": 7000}})
    t = client.get(f"/api/parts/{pid}/timeline").json()
    kinds = {e["kind"] for e in t["events"]}
    assert {"revision", "tool_cost", "change"} <= kinds
    assert [e["at"] for e in t["events"]] == sorted((e["at"] for e in t["events"]), reverse=True)     # newest first
    tv = [e for e in t["events"] if e["kind"] == "tool_cost"]
    assert len(tv) >= 2 and tv[0]["delta_inr"] == pytest.approx(tv[0]["value_inr"] - tv[1]["value_inr"])
    assert any(e["title"] == "tool bom changed" for e in t["events"])
    a, b = t["versions"]["tool_cost"][-2:]
    c = client.get(f"/api/parts/{pid}/timeline/compare", params={"kind": "tool_cost", "a": a, "b": b}).json()
    assert c["value_b"] - c["value_a"] == pytest.approx(tv[0]["delta_inr"], abs=0.01)
    assert c["rows"] and all(r["delta"] for r in c["rows"] if r["a"] is not None and r["b"] is not None)
    assert client.get(f"/api/parts/{pid}/timeline/compare", params={"kind": "nope", "a": 1, "b": 2}).status_code == 400
    x = client.get(f"/api/parts/{pid}/timeline.xlsx")                    # background jobs may add events meanwhile
    n = len(client.get(f"/api/parts/{pid}/timeline").json()["events"])
    rows = [r for r in load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True) if r[1] and r[0] != "When"]
    assert x.status_code == 200 and len(t["events"]) <= len(rows) <= n


def test_outputs_are_grouped_per_process_with_state():
    pid = bracket(project("TB3"))
    o = client.get(f"/api/parts/{pid}/outputs").json()
    items = [it for g in o["groups"] for it in g["items"]]
    assert items and o["latest"] is None
    # owner 2 Jan 2027 (rule 3): with no output pack yet, a file whose step is done is already here ("from <step> Rev.xx");
    # every other file is not made yet
    # a part cost file waits for Part costing (no part cost saved yet)
    assert all(it["state"] == "unchecked" or (it["state"] == "ready" and it["reason"].startswith("from "))
               or (it["state"] == "blocked" and it["reason"].startswith("Waits for Part costing")) for it in items), \
        [(it["label"], it["state"], it["reason"]) for it in items]
    assert any(it["state"] == "ready" and it["reason"].startswith("from Input data") for it in items)      # the part drawing
    assert all(it["link"].startswith(f"/api/parts/{pid}/") for it in items if it["kind"] == "get")


def test_assembly_tool_bom_is_the_fixture_bom():
    root, tr = _costed_frame()
    b = client.get(f"/api/parts/{root}/tool-bom").json()
    assert b["is_assembly"] and len(b["fixtures"]) == len(tr["assembly"]["fixtures"])
    assert b["fixtures"][0]["bom"][0]["name"] == "Base plate"
    assert client.get(f"/api/parts/{root}/tool-bom.xlsx").status_code == 200
    o = client.get(f"/api/parts/{root}/outputs").json()
    assert o["part_type"] == "assembly"


def test_menu_order_and_part_page_tabs():
    want = ["Dashboard", "Import", "Parts", "Output packs"]
    for f in FRONT.glob("*.html"):
        s = f.read_text()
        if 'href="/import"' not in s or 'href="/" ' not in s and 'href="/"' not in s:
            continue
        pos = [s.find(f">{w}<") for w in want if s.find(f">{w}<") >= 0]
        assert pos == sorted(pos), f.name
    js = (FRONT / "part-page.js").read_text()
    for k in ('"Input data"', '"Tool / mould cost"', '"Tool BOM"', '"Output pack"', '"History"'):
        assert k in js
    assert "part-extra.js" in (FRONT / "part.html").read_text()


def test_versions_made_in_the_same_second_show_the_newest_first(monkeypatch):
    """Root cause: the timeline sorted on the time alone (to the second). Two tool cost versions saved in the
    same second kept the old one on top, so the newest version showed second and its change was not shown."""
    pid = bracket(project("TB3"))
    key = "blank|Die plate (cutting)"
    monkeypatch.setattr(part_pages, "_when", lambda v: "2026-12-22T10:00:00")        # every version in one second
    client.put(f"/api/parts/{pid}/tool-bom", json={"key": key, "line": {"price_each": 7000}})
    client.put(f"/api/parts/{pid}/tool-bom", json={"key": key, "line": {"price_each": 9000}})
    tv = [e for e in client.get(f"/api/parts/{pid}/timeline").json()["events"] if e["kind"] == "tool_cost"]
    nums = [e["ref"]["version"] for e in tv]
    assert len(nums) >= 2 and nums == sorted(nums, reverse=True)                     # newest version on top
    assert tv[0]["delta_inr"] is not None
