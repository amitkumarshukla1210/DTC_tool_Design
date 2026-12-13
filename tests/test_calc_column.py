"""Stage 77n: Design analysis - a "Calculation" column between "Formula / rule" and "Value for this part".

Amit's words: "there is column - Formula / rule and after that next column Value for this part. my point in both column in
between make new column & column name "Calculation" & in row should come how 1.098. this is applicable where final value is
coming in design analysis". Every row whose value is worked out shows the formula with this part's own numbers, ending on the
Value column's number; an if / else rule says which branch was used and why."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import design_analysis as da
from backend.app import formula
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def test_the_formula_with_this_parts_numbers():
    calc, v = formula.explain("blank_dia / max(draw_dia, 0.001)", {"blank_dia": 54.9, "draw_dia": 50.0})
    assert calc == "blank_dia 54.9 ÷ max(draw_dia 50, 0.001)" and v == pytest.approx(1.098)
    calc, v = formula.explain("perimeter * t * shear_mpa / 9806.65", {"perimeter": 336, "t": 2, "shear_mpa": 300})
    assert calc == "perimeter 336 × t 2 × shear_mpa 300 ÷ 9806.65" and v == pytest.approx(20.556, rel=1e-4)


def test_an_if_else_rule_says_which_branch_and_why():
    calc, v = formula.explain("blank_dia / max(draw_dia, 0.001) if draw_depth > 0 else 0", {"blank_dia": 54.9, "draw_dia": 50, "draw_depth": 4})
    assert calc == "draw_depth 4 > 0 is true, so blank_dia 54.9 ÷ max(draw_dia 50, 0.001)" and v == pytest.approx(1.098)
    calc, v = formula.explain("bend_angle * 3 if bends > 0 else 0", {"bend_angle": 90, "bends": 0})
    assert calc == "bends 0 > 0 is false, so 0" and v == 0
    assert formula.calc_fields("not a formula ((", {}) == {}           # a rule in words: no calculation, nothing breaks
    assert formula.calc_fields("x + y", {"x": 1}) == {}                 # a value missing: no calculation


def _analysis():
    pid = add_part(project("CC1"), "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", "CC1-1")
    r = client.get(f"/api/parts/{pid}/design-analysis")
    assert r.status_code == 200, r.text
    return pid, r.json()


def _fmt(v):
    """The page's number format (frontend fmt): up to 3 decimals below 100, else 1, thousands grouped."""
    d = 3 if abs(v) < 100 else 1
    s = f"{v:,.{d}f}".rstrip("0").rstrip(".") if "." in f"{v:,.{d}f}" else f"{v:,.{d}f}"
    return s


def test_every_calculation_ends_on_the_value_of_its_row():
    pid, a = _analysis()
    rows = [r for g in a["logic"] for r in g["rows"]]
    worked = [r for r in rows if r.get("calc")]
    assert len(worked) >= 20                                            # most worked-out rows show their calculation
    numeric = [r for r in worked if "calc_value" in r and isinstance(r["value"], (int, float))]
    assert numeric
    for r in numeric:                                                    # the same number as the Value column
        assert r["calc_value"] == pytest.approx(r["value"], rel=1e-6, abs=1e-9), (r["label"], r["calc"], r["calc_value"], r["value"])
    groups = {g["title"]: g for g in a["logic"]}
    assert any("force" in r["label"].lower() and "×" in r["calc"] for r in worked)
    # the design force says how it comes from the stages
    force = next(r for s in a["sections"] for r in s["rows"] if r["name"] == "Design force")
    assert force["note"].startswith("one stage per press: largest stage") and force["note"].endswith(f"= {force['value']:.2f} t")
    press = [r for r in groups["Force and machine"]["rows"] if r["label"].startswith("Press force needed")]
    assert press and all(r["calc"].startswith("die_force_t ") and "× safety 1.25" in r["calc"] for r in press)


def test_the_page_and_the_pdf_have_the_column():
    pid, a = _analysis()
    js = (ROOT / "frontend" / "design-analysis.js").read_text(encoding="utf-8")
    head = js[js.index("<th>Formula / rule</th>"):]
    assert head.index("<th>Calculation</th>") < head.index("Value for this part")   # between the two columns
    pdf = client.get(f"/api/parts/{pid}/design-analysis.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert da.calc_text({"calc": "a 2 × b 3", "value": 6.0}, da._fmt).startswith("a 2 × b 3 = 6")


@pytest.mark.skipif(not shutil.which("node"), reason="node is needed to run the page's own code")
def test_the_page_shows_the_value_columns_number_at_the_end(tmp_path):
    pid, a = _analysis()
    rows = [r for g in a["logic"] for r in g["rows"] if r.get("calc")][:40]
    (tmp_path / "rows.json").write_text(json.dumps(rows))
    script = tmp_path / "t.js"
    script.write_text(f"""
global.window = {{}}; global.document = {{ addEventListener() {{}}, getElementById() {{ return null; }} }};
{(ROOT / 'frontend' / 'design-analysis.js').read_text(encoding='utf-8')}
const rows = require({json.dumps(str(tmp_path / 'rows.json'))});
const D = window.DesignAnalysis;
for (const r of rows) {{
  const t = D.calcText(r);
  if (!t.startsWith(r.calc)) throw new Error("no calculation: " + r.label);
  if (typeof r.value === "number" && !t.endsWith(" = " + D.fmt(r.value))) throw new Error(r.label + ": " + t + " vs " + D.fmt(r.value));
}}
console.log("ok " + rows.length);
""")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.startswith("ok "), out.stderr
