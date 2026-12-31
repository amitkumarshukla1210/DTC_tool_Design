"""Stage 77m: no page or tab is left empty or waiting for ever.

What Amit saw: the Parts page with its filters and Previous / Next but no list (the app was busy), a menu without Output packs,
Admin and his name, the Tool design tab on "Designing the tool(s) in 3D... (a few seconds per tool)" for minutes and the FEA tab
with only its intro text. These tests run the real page code (frontend/parts.js, frontend/auth.js) in Node with a tiny stand-in
for the page."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node.js is needed to run the page code")
PARTS = (ROOT / "frontend" / "parts.js").read_text(encoding="utf-8")


def _block(src: str, head: str, end: str = "\n}\n") -> str:
    i = src.index(head)
    return src[i:src.index(end, i) + len(end)]


def _node(code: str) -> dict:
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


# ---------- the Parts list ----------

def _parts(script: str) -> dict:
    code = """
const els = {};
const el = (id) => els[id] || (els[id] = { id, dataset: {}, innerHTML: "", textContent: "", className: "", disabled: false, href: "",
  querySelector(sel) { return sel === "tr[data-id]" && this.innerHTML.includes("data-id=") ? {} : null; } });
const $ = (id) => el(id);
const LIST = true, PAGE = 50; let offset = 0, part = null;
let meta = { processes: [], statuses: [], sourcing: [] };
const filters = () => new URLSearchParams();
const esc = (s) => String(s), fmt = (x) => String(x), thumb = () => "";
const nameOf = (l, c) => c;
function status(e, msg, kind = "") { e.textContent = msg; e.className = `status ${kind}`; }
const window = { exampleBanner: () => "" };
let answer, initAnswer;
const monthOptions = () => "", rmMeta = { month: "2026-12" }; let canEdit = true, canDelete = false, isAdmin = false, watchDelete = 0, watched = [], deletingHere = 0;      // Delete on the list: not looked at here
const picked = new Map(), deleteNote = () => {};
async function api(url) { return answer(url); }
async function init() { return initAnswer(); }
""" + _block(PARTS, "function listNote(") + _block(PARTS, "const retryButton", ";\n") + _block(PARTS, "async function start(") \
        + _block(PARTS, "let costTimer = 0;") + _block(PARTS, "async function search(") + """
const out = {};
(async () => {
""" + script + """
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""
    return _node(code)


def test_the_parts_list_says_loading_then_shows_the_parts():
    out = _parts("""
  let release;
  initAnswer = () => new Promise((ok) => { release = ok; });
  const p = start();
  await new Promise((r) => setTimeout(r, 10));
  out.loading = els.table.innerHTML; out.count = els.count.textContent;
  answer = () => Promise.resolve({ total: 1, rows: [{ id: 5, part_code: "OM00123", name: "Filter" }] });
  release(); await p; await search();
  out.done = els.table.innerHTML;
""")
    assert "Loading parts…" in _text(out["loading"]) and out["count"] == "Loading…"
    assert 'data-id="5"' in out["done"] and "OM00123" in out["done"]


def test_a_part_whose_costs_are_still_worked_out_says_so():
    out = _parts("""
  answer = () => Promise.resolve({ total: 2, rows: [{ id: 5, part_code: "OM00123", name: "Filter", costing: true }, { id: 6, part_code: "OM00124", name: "Cap" }] });
  await search();
  out.rows = els.table.innerHTML.split("<tr").filter((x) => x.includes("data-id="));
  clearTimeout(costTimer);
""")
    assert out["rows"][0].count("working…") == 2 and "working…" not in out["rows"][1]


def test_a_parts_list_that_cannot_load_says_why_and_try_again_loads_it():
    out = _parts("""
  initAnswer = () => Promise.reject(new Error("Failed to fetch"));
  await start();
  out.failed = els.table.innerHTML; out.count = els.count.textContent;
  answer = () => Promise.reject(new Error(""));
  await search();
  out.search_failed = els.table.innerHTML;
  answer = () => Promise.resolve({ total: 1, rows: [{ id: 5, part_code: "OM00123", name: "Filter" }] });
  await search();
  out.again = els.table.innerHTML;
""")
    failed = _text(out["failed"])
    assert "Could not load the parts list: Failed to fetch." in failed and "Try again" in failed
    assert 'data-retry="start"' in out["failed"] and out["count"] == ""
    assert "no answer from the app" in _text(out["search_failed"]) and 'data-retry="search"' in out["search_failed"]
    assert 'data-id="5"' in out["again"]


def test_the_list_keeps_its_rows_when_a_later_page_cannot_load():
    out = _parts("""
  answer = () => Promise.resolve({ total: 80, rows: [{ id: 5, part_code: "OM00123", name: "Filter" }] });
  await search();
  answer = () => Promise.reject(new Error("Server error"));
  await search();
  out.table = els.table.innerHTML; out.status = els.status.textContent;
""")
    assert 'data-id="5"' in out["table"] and out["status"] == "Server error"


def test_the_try_again_button_is_wired_and_the_page_starts_with_start():
    assert "again.dataset.retry === \"search\" ? search() : start()" in PARTS
    assert PARTS.rstrip().endswith("start();") or "\nstart();\n" in PARTS
    assert "\ninit();\n" not in PARTS


# ---------- the menu (auth.js) ----------

def _menu(fail_first: int) -> dict:
    auth = (ROOT / "frontend" / "auth.js").read_text(encoding="utf-8")
    code = """
const items = [];
const ul = { children: items,
  querySelector(sel) {
    const m = sel.match(/href="([^"]+)"/);
    if (m) { const it = items.find((x) => x.innerHTML.includes(`href="${m[1]}"`)); return it ? { parentElement: it } : null; }
    if (sel === "li.who") return items.find((x) => x.className === "who") || null;
    return null; },
  appendChild(li) { items.push(li); } };
const document = {
  querySelector(sel) { return sel === "header nav ul" ? ul : null; },
  createElement() { return { innerHTML: "", className: "", after() {} }; },
  getElementById() { return { addEventListener() {} }; },
  body: { appendChild() {} } };
const location = { pathname: "/parts", search: "" };
let calls = 0;
const realTimeout = setTimeout;
global.setTimeout = (f) => realTimeout(f, 5);                 // the 3 s retry, fast
const window = { fetch: async (url) => {
  if (url === "/api/auth/me") { calls++;
    if (calls <= %d) throw new TypeError("Failed to fetch");
    return { ok: true, status: 200, json: async () => ({ version: "1.0", mode: "server", user: { name: "Amit Shukla", role: "admin" } }) }; }
  return { ok: true, status: 200, json: async () => ({ enabled: false }), clone() { return this; } };
} };
const fetch = (...a) => window.fetch(...a);
""" % fail_first + auth.replace("window.fetch = async", "window.fetch2 = async") + """
realTimeout(() => { console.log(JSON.stringify({ calls, menu: items.map((x) => x.innerHTML) })); process.exit(0); }, 400);
"""
    return _node(code)


def test_the_menu_is_asked_again_when_the_app_did_not_answer():
    out = _menu(fail_first=3)
    menu = " | ".join(out["menu"])
    assert out["calls"] == 4
    assert "Output packs" in menu and "Admin" in menu and "Amit Shukla · admin" in menu and "Log out" in menu


def test_the_menu_shows_its_name_once():
    out = _menu(fail_first=0)
    assert out["calls"] == 1 and sum("Log out" in x for x in out["menu"]) == 1


# ---------- the Tool design and FEA tabs ----------

def _design(script: str) -> dict:
    td = PARTS[PARTS.index("let tdFresh = false;"):]
    td = td[:td.index("\n}\n", td.index("async function toolDesignLoad(")) + 3]
    code = """
const els = {};
const el = (id) => els[id] || (els[id] = { id, dataset: {}, innerHTML: "", textContent: "", className: "" });
const $ = (id) => el(id);
const document = { querySelectorAll: () => [] };
let laid = 0;
const window = { PartTabs: { layout() { laid++; } } };
const esc = (s) => String(s), fmt = (x) => String(x);
function status(e, msg, kind = "") { e.textContent = msg; e.className = `status ${kind}`; }
let part = { id: 13, part_code: "OM00123" };
const urls = []; let answer;
async function api(url) { urls.push(url); return answer(url); }
const mouldSystemsHtml = () => "";
let loads = 0;
async function productionDataLoad() { loads++; } async function feaLoad() { loads++; } async function drawingDataLoad() {}
async function toolReviewLoad() {} async function machineCheck() {}
global.fetch = async () => ({});
const realTimeout = setTimeout;
global.setTimeout = (f, ms) => realTimeout(f, ms > 1000 ? 5 : ms);         // the 3 s poll, fast
""" + _block(PARTS, "function tdNo(") + _block(PARTS, "function feaWaitHtml(") + td + """
const DESIGN = { rev: "Rev.01", kept: { at: "2026-12-13 13:21", older_software: true },
  tools: [{ key: "die1", stage: 1, name: "Progressive die", die_set: "4-pillar", shut_height: 220, rules_are_examples: false,
            notes: [], components: [] }] };
const out = {};
(async () => {
""" + script + """
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""
    return _node(code)


def test_the_kept_design_shows_at_once_with_when_it_was_made():
    out = _design("""
  answer = () => Promise.resolve(DESIGN);
  await toolDesignLoad();
  out.td = els.tdOut.innerHTML; out.status = els.tdStatus.textContent; out.urls = urls; out.loads = loads;
""")
    td = _text(out["td"])
    assert out["urls"] == ["/api/parts/13/tool-design?wait=0"]
    assert "Tool 1: Progressive die" in td and "Kept tool design, made 2026-12-13 13:21 with the earlier software version" in td
    assert 'id="feBox"' in out["td"] and "Working… getting the tool design ready" in td      # the FEA card fills in next
    assert out["status"] == "" and out["loads"] == 2


def test_working_in_both_tabs_while_the_design_is_made_then_the_design():
    out = _design("""
  let n = 0;
  answer = () => { n++; return Promise.resolve(n < 3 ? { working: true, seconds: 185 } : DESIGN); };
  await toolDesignLoad();
  out.working = els.tdOut.innerHTML;
  await new Promise((r) => realTimeout(r, 200));
  out.done = els.tdOut.innerHTML; out.calls = n;
""")
    working = _text(out["working"])
    assert "Working… designing the tool(s) in 3D (3 min so far)" in working
    assert 'id="feBox" class="card" data-tab="fea"' in out["working"] and "Strength check (FEA)" in working
    assert "The strength check needs the tool design" in working
    assert out["calls"] == 3 and "Tool 1: Progressive die" in _text(out["done"])


def test_while_the_output_pack_makes_the_design_the_tab_says_so():
    out = _design("""
  answer = () => Promise.resolve({ working: true, by_pack: "Rev.02", pct: 40 });
  await toolDesignLoad();
  out.td = els.tdOut.innerHTML;
""")
    assert "Working… output pack Rev.02 is making the tool design" in _text(out["td"])
    assert out["td"].count('data-wait-pct="40"') == 2          # 30 Dec 2026: the % is a bar now (wait-progress.js), on both tabs


def test_a_design_that_could_not_be_made_says_why_in_both_tabs_with_try_again():
    out = _design("""
  answer = () => Promise.resolve({ failed: "exit code 3; most likely the PC ran out of memory" });
  await toolDesignLoad();
  out.failed = els.tdOut.innerHTML;
  answer = () => Promise.reject(new Error(""));
  await toolDesignLoad("again");
  out.no_answer = els.tdOut.innerHTML; out.urls = urls;
""")
    failed = _text(out["failed"])
    assert "Could not make the tool design: exit code 3; most likely the PC ran out of memory" in failed
    assert "The strength check needs the tool design, and it could not be made" in failed
    assert out["failed"].count("data-td-again") == 2
    assert "Could not make the tool design: no answer from the app" in _text(out["no_answer"])
    assert out["urls"][-1] == "/api/parts/13/tool-design?wait=0&again=1"


def test_only_your_own_press_makes_it_fresh():
    out = _design("""
  answer = () => Promise.resolve(DESIGN);
  tdFresh = true;
  await toolDesignLoad();
  out.urls = urls;
""")
    assert out["urls"] == ["/api/parts/13/tool-design?wait=0&fresh=1"]
    assert 'tdFresh = e.isTrusted && !!$("tdOut")?.querySelector("[data-td-tool]")' in PARTS
    assert "Designing the tool(s) in 3D… (a few seconds per tool)" not in PARTS
