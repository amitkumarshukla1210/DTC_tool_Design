"""Stage 78a: a bottom shoe over the FEA limits is corrected in the tool design (parallels, a thicker shoe) as the next tool design
revision, and the strength check run again on it passes. The limits are never changed.

What Amit saw (OM00123, 0.5 mm filter panel, 4 stage dies): every die plate passed, every bottom shoe failed - 0.32 mm (Blanking),
1.27 mm and 341 MPa (Piercing), 0.12 mm (Drawing), 0.15 mm (Trimming) against 0.05 mm and 300 MPa. Root cause: the shoe rested on two
60 mm edge strips only (nothing under its middle), every catalogue die set has a 40 mm shoe (EXAMPLE) and the die set is chosen by
size only. His flow: the FEA page asks for the correction of the tool design, he applies it (Rev01) and runs the check again.

The scenario here: the sample bracket on a die set with a thin shoe (15 mm) fails the check on its Blanking die like OM00123 did;
the correction is applied from the page's API until the check passes, and every step (tool design, tool BOM / cost, FEA tab,
out-of-date runs, kept corrections) is checked. Synthetic parts only."""
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.app import die_support, fea, mould_db, register
from backend.app.main import app
from tests.test_fea_all_dies import _sheet_part
from tests.test_fea_tab_not_blank import _fn, _text, NODE, ROOT

client = TestClient(app)
needs_solver = pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]),
                                  reason="Gmsh and CalculiX are needed for a real strength check")


def _thin_shoes(mm=15.0):
    d = mould_db.tables()
    for b in d["mould_bases"]:
        if b["part_type"] == "sheet_metal":
            b["clamp_plates_mm"] = mm
    mould_db.write(d)


# ---------- rules ----------

def test_rules_and_bom_rows_are_shipped_and_seed_is_idempotent():
    assert die_support.seed() == {"added": 0}
    R = die_support.rules()
    assert R["shoe_fix_target"] == 1.0                     # Amit: aim at 100 % of the limits
    assert R["shoe_support_parallel_w_mm"] > 0 and R["shoe_max_mm"] > R["shoe_step_mm"] > 0 and R["is_example"]
    els = {r["element"] for r in mould_db.tables()["bom_elements"] if r["part_type"] == "sheet_metal"}
    assert {"Parallel (support under the bottom shoe)", "Bottom shoe extra thickness"} <= els


def test_parallels_keep_clear_of_slug_escapes_and_shorten_the_span():
    R = die_support.rules()
    across, load = 450.0, (81.5, 368.5)
    # a row of slug escapes in the middle: the parallels may not stand under them, the slugs fall between
    block = [(200.0 - R["shoe_support_gap_mm"], 250.0 + R["shoe_support_gap_mm"])]
    bands, span = die_support.place(across, block, load, R)
    assert len(bands) >= 2
    for a, b in bands:
        assert b - a == pytest.approx(R["shoe_support_parallel_w_mm"])
        assert b <= block[0][0] + 1e-6 or a >= block[0][1] - 1e-6
        assert a >= R["shoe_support_edge_mm"] - 1e-6 and b <= across - R["shoe_support_edge_mm"] + 1e-6
    edge_strips = across - 2 * 60.0
    assert span < edge_strips                               # shorter than the old support on two 60 mm edge strips
    # no room for two parallels: said in words (a bigger die set or a thicker shoe is needed)
    with pytest.raises(die_support.SupportError, match="no room for two parallels"):
        die_support.place(100.0, [(5.0, 95.0)], (0, 100), R)


def test_thickness_follows_the_failed_result_and_stops_at_the_largest_shoe():
    R, lim = die_support.rules(), {"fea_max_deflection_mm": 0.05, "fea_allow_stress_mpa": 300.0}
    h, how = die_support.thickness(15, 80, 77, 0.219, 783, R, lim)
    assert h % R["shoe_step_mm"] == 0 and h > 15 and "needed" in how
    assert die_support.thickness(40, 300, 300, 0.01, 50, R, lim)[0] == 40       # already within: unchanged
    h, how = die_support.thickness(40, 330, 330, 5.0, 2000, R, lim)
    assert h == R["shoe_max_mm"] and "shoe_max_mm" in how
    nd, ns, note = die_support.learned([(25, 0.0766, 383), (30, 0.0579, 281)])
    assert 1 <= nd <= 3 and 1 <= ns <= 3 and "learned" in note


def test_stored_correction_is_checked_and_kept_by_the_sheet_metal_form():
    pid = _sheet_part("SH0")
    bad = client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"die_support": {"rev": 1, "dies": {"blank": {"bands": [[50, 40]]}}}}})
    assert bad.status_code == 400 and "needs a width" in bad.text
    ok = {"rev": 1, "dies": {"blank": {"bands": [[10, 60], [137, 187]], "axis": "x", "shoe_mm": 30, "shoe_base_mm": 40,
                                       "parallel_h_mm": 80, "length_mm": 250, "span_mm": 77}}}
    assert client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"die_support": ok}}).status_code == 200
    # the Sheet-metal tools form saves its own fields only: the correction stays
    client.put(f"/api/parts/{pid}", json={"sheet_inputs": {"mode": "multi_stage"}})
    si = register.part_detail(pid, with_rm=False)["sheet_inputs"]
    assert si["mode"] == "multi_stage" and si["die_support"]["rev"] == 1


# ---------- the whole flow, with the real solver ----------

@needs_solver
def test_fea_fail_then_correct_the_tool_design_until_the_check_passes():
    _thin_shoes(15.0)
    pid = _sheet_part("SH1")
    tr0 = register.tool_trace(pid)
    cost0, ver0 = tr0["value_inr"], register.part_detail(pid, with_rm=False)["tool_cost_id"]
    _, _, designs = register.tool_designs(pid)
    shut0 = {des["key"]: des["shut_height"] for _, des in designs}

    # Rev00: the check fails on a bottom shoe; the limits are the shipped ones
    out = fea.run(pid)
    shoe0 = next(r for r in out["runs"] if r["name"].startswith("Bottom shoe") and not r["ok"])
    assert shoe0["design_rev"] == 0 and shoe0["support"] == "two edge strips"
    tab = client.get(f"/api/parts/{pid}/fea").json()
    assert tab["design_rev"] == 0 and tab["fix_offered"] and tab["corrections"] == []
    lim = tab["tools"][0]["rules"]
    assert (lim["fea_max_deflection_mm"], lim["fea_allow_stress_mpa"]) == (0.05, 300.0)

    # the proposal: shown before anything changes
    p = client.get(f"/api/parts/{pid}/fea/fix").json()
    assert p["design_rev"] == 0 and p["next_rev"] == 1
    die = next(x for x in p["dies"] if x["key"] == shoe0["tool_key"])
    assert die["after"]["parallels"] >= 2 and die["after"]["shoe_mm"] >= die["before"]["shoe_mm"] == 15
    assert die["before"]["deflection_mm"] == shoe0["max_deflection_mm"] and "parallels" in die["why"]
    assert register.part_detail(pid, with_rm=False)["tool_cost_id"] == ver0          # nothing changed yet

    # apply → tool design Rev01, new tool cost version with the parallels and the extra shoe steel
    a = client.post(f"/api/parts/{pid}/fea/fix", json={"dies": [die["key"]], "note": "first correction"})
    assert a.status_code == 200, a.text
    assert a.json()["design_rev"] == 1 and a.json()["tool_cost_stored"]
    assert register.part_detail(pid, with_rm=False)["tool_cost_id"] != ver0
    tr1 = register.tool_trace(pid)
    lines = {(x["die_key"], x["element"]): x for x in tr1["lines"]}
    par = lines[(die["key"], "Parallel (support under the bottom shoe)")]
    assert par["quantity"] == die["after"]["parallels"] and par["total"] > 0
    assert tr1["value_inr"] > cost0
    from backend.app import drawings
    stack = dict(drawings.tool_layout(tr1, die["key"])["stack"])          # the 2D concept stack shows the correction too
    assert stack[f"Parallels ({die['after']['parallels']}, FEA correction)"] == die["support"]["parallel_h_mm"]
    assert max(h for n, h in stack.items() if n.startswith("Bottom shoe")) == die["after"]["shoe_mm"]
    other = [k for k in lines if k[0] != die["key"] and k[1].startswith("Parallel")]
    assert all(lines[k]["quantity"] == 0 for k in other)          # the other dies are not changed

    # the tool design Rev01: parallels under a thicker shoe, shut height up, nothing above the shoe moved
    _, _, designs = register.tool_designs(pid)
    des = next(x for _, x in designs if x["key"] == die["key"])
    assert des["design_rev"] == 1
    shoe = next(c for c in des["components"] if c.name.startswith("Bottom shoe"))
    pars = [c for c in des["components"] if c.name.startswith("Parallel")]
    assert shoe.size[2] == die["after"]["shoe_mm"] and len(pars) == die["after"]["parallels"]
    assert shoe.locs[0][2] == pytest.approx(-(die["after"]["shoe_mm"] - 15))        # thicker downwards
    assert all(c.locs[0][2] == pytest.approx(shoe.locs[0][2] - c.size[2]) for c in pars)
    assert des["shut_height"] == pytest.approx(shut0[die["key"]] + (die["after"]["shoe_mm"] - 15) + pars[0].size[2])
    assert shoe.no == "01" and any("FEA correction" in n for n in des["notes"])

    # the FEA tab: the Rev00 runs are out of date until the check runs again; no correction is offered on them
    tab = client.get(f"/api/parts/{pid}/fea").json()
    assert tab["design_rev"] == 1 and not tab["fix_offered"] and len(tab["corrections"]) == 1
    assert all(p_["out_of_date"] for t in tab["tools"] for p_ in t["parts"] if p_["run"])
    assert client.post(f"/api/parts/{pid}/fea/fix", json={}).status_code == 400       # nothing to correct before the new check

    # Rev01 checked, corrected again while a shoe still fails (fix until pass), at most a few rounds
    for _ in range(3):
        out = fea.run(pid)
        shoes = [r for r in out["runs"] if r["name"].startswith("Bottom shoe")]
        assert all(r["design_rev"] == tab["design_rev"] for r in out["runs"])
        assert any("parallels" in r["support"] for r in shoes)
        if all(r["ok"] for r in out["runs"]):
            break
        a = client.post(f"/api/parts/{pid}/fea/fix", json={})
        assert a.status_code == 200, a.text
        tab = client.get(f"/api/parts/{pid}/fea").json()
    assert all(r["ok"] for r in out["runs"]), [(r["name"], r["max_deflection_mm"], r["max_von_mises_mpa"]) for r in out["runs"]]
    final = next(r for r in out["runs"] if r["tool_key"] == die["key"] and r["name"].startswith("Bottom shoe"))
    assert final["max_deflection_mm"] <= 0.05 and final["max_von_mises_mpa"] <= 300
    tab = client.get(f"/api/parts/{pid}/fea").json()
    assert not tab["fix_offered"] and not any(p_["out_of_date"] for t in tab["tools"] for p_ in t["parts"])
    assert tab["design_rev"] == len(tab["corrections"]) >= 1
    assert tab["corrections"][0]["note"] == "first correction"
    assert client.get(f"/api/parts/{pid}/fea/fix").json()["dies"] == []


# ---------- the FEA page ----------

@pytest.mark.skipif(not NODE, reason="Node.js is needed to run the page code")
def test_fea_page_offers_the_correction_and_marks_old_runs():
    import json
    import subprocess
    src = (ROOT / "frontend" / "parts.js").read_text(encoding="utf-8")
    run = {"id": 5, "max_deflection_mm": 0.32, "max_von_mises_mpa": 153.9, "ok": False, "force_n": 312100, "support": "two edge strips",
           "by": "admin", "at": "2026-12-14T09:57:04", "design_rev": 0}
    page = {"rev": "00", "design_rev": 0, "programs": {"available": True, "message": ""}, "fix_offered": True, "corrections": [],
            "tools": [{"name": "Die 1: Blanking", "is_example": True, "rules": {"fea_max_deflection_mm": 0.05, "fea_allow_stress_mpa": 300},
                       "parts": [{"item": "01", "name": "Bottom shoe (die set)", "run": run, "out_of_date": False}]}]}
    after = dict(page, design_rev=1, fix_offered=False,
                 corrections=[{"rev": 1, "by": "admin", "note": "", "dies": [{"name": "Die 1: Blanking", "why": "2 parallels",
                               "before": {"shoe_mm": 40, "support": "two edge strips", "deflection_mm": 0.32, "stress_mpa": 154},
                               "after": {"shoe_mm": 75, "parallels": 2, "span_mm": 317}}]}],
                 tools=[dict(page["tools"][0], parts=[{"item": "01", "name": "Bottom shoe (die set)", "run": run, "out_of_date": True}])])
    code = _fn(src, "function feaWaitHtml(") + _fn(src, "async function feaLoad(") + """
const box = { innerHTML: "", querySelector() { return null; } };
function $(id) { return id === "feBox" ? box : null; }
const esc = (s) => String(s), fmt = (x) => String(x);
let part = { id: 7 }; let answer;
async function api(url) { return answer(url); }
function runJob() {} function toolReviewLoad() {} function feaFixShow() {}
(async () => {
  const out = {};
  answer = () => (""" + json.dumps(page) + """); await feaLoad(); out.fail = box.innerHTML;
  answer = () => (""" + json.dumps(after) + """); await feaLoad(); out.after = box.innerHTML;
  console.log(JSON.stringify(out)); process.exit(0);
})();
"""
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    fail, done = _text(out["fail"]), _text(out["after"])
    assert "Run strength check (rev 00) · tool design Rev00" in fail
    assert "Strength check failed - choose the next step" in fail and "Correct the tool design → Rev01" in fail
    assert "limits stay as they are" in fail
    assert "tool design Rev01" in done and "OUT OF DATE" in done and "checked on tool design Rev00: run the check again" in done
    assert "choose the next step" not in done
    assert "Tool design revisions" in done and "Rev01" in done and "2 parallels" in done
    assert "feaFixShow" in src and "/fea/fix" in src
