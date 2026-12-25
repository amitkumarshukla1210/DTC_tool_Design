"""Stage 77l: the FEA analysis tab is never an empty card.

The strength check data (GET /api/parts/{id}/fea) waits for the tool design, which is worked out again after a software update and
waits longer while an output pack of the same part is being made. Before this stage the FEA card stayed empty all that time.
These tests run the real page code (frontend/parts.js) in Node with a tiny stand-in for the page."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node.js is needed to run the page code")


def _fn(src: str, head: str) -> str:
    """The source of one top-level function of parts.js (from its first line to the closing brace at column 0)."""
    i = src.index(head)
    j = src.index("\n}\n", i)
    return src[i:j + 3]


def _run(script: str) -> dict:
    src = (ROOT / "frontend" / "parts.js").read_text(encoding="utf-8")
    code = "const window = {};\n" + _fn(src, "function tdNo(") + _fn(src, "function feaWaitHtml(") + _fn(src, "async function feaLoad(") + _fn(src, "function feaDecision(") + _fn(src, "function feaDecideBar(") + "function feaDecideWire() {}\n" + """
const boxes = {};
const box = { innerHTML: "", querySelector(sel) { return sel === "[data-fea-wait]" && this.innerHTML.includes("data-fea-wait") ? {} : null; } };
const retry = { handlers: [], addEventListener(ev, f) { this.handlers.push(f); } };
function $(id) { if (id === "feBox") return box; if (id === "feRetry") return box.innerHTML.includes('id="feRetry"') ? retry : null; return null; }
const esc = (s) => String(s), fmt = (x) => String(x);
let part = { id: 7 };
let answer;                       // set by each scenario
async function api(url) { return answer(url); }
function runJob() {} function toolReviewLoad() {}
const out = {};
(async () => {
""" + script + """
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def test_the_fea_card_is_made_with_working_text():
    src = (ROOT / "frontend" / "parts.js").read_text(encoding="utf-8")
    assert '<div id="feBox" class="card" data-tab="fea">${feaWaitHtml()}</div>' in src
    assert '<div id="feBox" class="card" data-tab="fea"></div>' not in src
    page = (ROOT / "frontend" / "part-page.js").read_text(encoding="utf-8")
    assert 'querySelector("#feBox")?.textContent.trim()' in page      # the "FEA appears here" note goes only once the card has text


def test_working_text_while_the_tool_design_is_made_then_the_result():
    out = _run("""
  let release;
  answer = () => new Promise((ok) => { release = ok; });         // the tool design is still being made
  const p = feaLoad();
  await new Promise((r) => setTimeout(r, 20));
  out.waiting = box.innerHTML;
  release({ rev: "Rev.00", programs: { available: true, message: "" },
            tools: [{ name: "Progressive die", is_example: false, rules: { fea_max_deflection_mm: 0.05, fea_allow_stress_mpa: 600 },
                      parts: [{ item: "3", name: "Punch plate", run: null }] }] });
  await p;
  out.done = box.innerHTML;
""")
    waiting = _text(out["waiting"])
    assert waiting.startswith("Strength check (FEA)") and "Working… getting the tool design ready" in waiting
    assert "fills in here by itself" in waiting
    done = _text(out["done"])
    assert "Working…" not in done and "Run strength check · tool design Rev00" in done
    assert "Punch plate" in done and "not checked on this revision" in done


def test_a_failed_load_shows_the_reason_and_try_again_works():
    out = _run("""
  let calls = 0;
  answer = () => { calls++; if (calls === 1) return Promise.reject(new Error("Server error"));
                   return Promise.resolve({ rev: "Rev.00", programs: { available: false, message: "CalculiX not found" }, tools: [] }); };
  await feaLoad();
  out.failed = box.innerHTML;
  retry.handlers[0]();
  await new Promise((r) => setTimeout(r, 20));
  out.again = box.innerHTML;
  out.calls = calls;
""")
    failed = _text(out["failed"])
    assert "Could not load the strength check: Server error" in failed and "Try again" in failed
    again = _text(out["again"])
    assert out["calls"] == 2 and "Not available" in again and "CalculiX not found" in again


def test_an_error_without_a_message_still_says_something():
    out = _run("""
  answer = () => Promise.reject(new Error(""));
  await feaLoad();
  out.failed = box.innerHTML;
""")
    assert "Could not load the strength check: no answer from the app" in _text(out["failed"])


def test_a_long_wait_shows_the_minutes_so_far():
    out = _run("""
  const t0 = Date.now(); const realNow = Date.now;
  Date.now = () => t0 + 3 * 60000 + 5000;
  out.html = feaWaitHtml(t0);
  Date.now = realNow;
""")
    assert "(3 min so far)" in _text(out["html"])
