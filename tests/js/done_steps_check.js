// Browser check run by tests/test_done_steps_colour.py. node done_steps_check.js <base url> <part id> [shots folder]
// Owner, 1 Jan 2027: a step that is done (Pass, or he went with the risk) has its own colour in the step list on the left.
// The states come through the page's own GET /api/parts/{id}/steps (answered here), so the list is drawn exactly as in use.
// Every look is read from the page as it is at that moment (never from an element kept from before a redraw).
const { chromium } = require("playwright");
const [base, id, shots] = process.argv.slice(2);
const STEPS = ["design_analysis", "sim1", "strip_layout", "stage_drawings", "tool_design", "sim2", "fea", "tool_cost", "tool_bom", "gross_weight", "part_cost"];
const TAB = { design_analysis: "analysis", sim1: "sim", strip_layout: "strip", stage_drawings: "stages", tool_design: "design", sim2: "sim2", fea: "fea",
  tool_cost: "tool", tool_bom: "bom", gross_weight: "gross" };
const WANT = { Pass: "done", Risk: "risk", Watch: "watch", Fail: "fail" };
const NAVY_MAX = 330;                       // the open step is dark (the sum of r, g, b below this)

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const ok = (c, m) => (c ? console.log("ok " + m) : fail(m));
  const shot = (n) => (shots ? page.screenshot({ path: `${shots}/${n}.png`, clip: { x: 0, y: 0, width: 900, height: 1000 } }) : null);

  let states = {};                          // step -> state given by the answer below
  const answer = () => ({
    part_id: Number(id), sets: [], runner: {}, gate: { blocked: [], risks: [], not_run: [], warnings: [], message: "" },
    steps: STEPS.map((k) => {
      const st = states[k] || "Not run", has = st !== "Not run";
      return { step: k, label: k, state: st, now: "", check: ["sim1", "sim2", "fea"].includes(k), open_lines: [],
        latest: has ? { rev: 0, result: st === "Risk" ? "Fail" : st, detail: "", numbers: {} } : null,
        revisions: has ? [{ rev: 0, result: st === "Risk" ? "Fail" : st, detail: "", numbers: {}, change: "" }] : [],
        risk: st === "Risk" ? { id: 1, step_rev: 0, reason: "weld line on the hidden side", accepted_by: "tester", accepted_at: "2027-01-01T10:00:00", detail: "x" } : null };
    }),
  });
  await page.route(/\/api\/parts\/\d+\/steps$/, (route) => (route.request().method() === "GET"
    ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(answer()) }) : route.continue()));

  // what the list shows now, read fresh from the page
  const read = () => page.$$eval("#ppTabs .pp-step", (l) => l.map((b) => {
    const cs = getComputedStyle(b), w = b.querySelector(".pp-word"), ws = w && getComputedStyle(w);
    return { tab: b.dataset.ptab, look: b.dataset.look || "", on: b.classList.contains("on"), bg: cs.backgroundColor, left: cs.borderLeftColor,
      tick: !!b.querySelector(".pp-tick"), word: w ? w.textContent : "", wbg: ws ? ws.backgroundColor : "", wfg: ws ? ws.color : "",
      colours: [cs.backgroundColor, cs.color, cs.borderTopColor, cs.borderLeftColor, ...[...b.querySelectorAll("*")].flatMap((e) => { const s = getComputedStyle(e); return [s.color, s.backgroundColor]; })] };
  }));
  const rgb = (c) => (c.match(/[\d.]+/g) || []).map(Number);
  const dark = (c) => { const [r, g, b] = rgb(c); return r + g + b < NAVY_MAX; };
  const red = (c) => {                      // owner: no red anywhere
    const [r, g, b, a = 1] = rgb(c);
    if (!a) return false;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
    if (mx - mn < 60) return false;         // grey / white / pale
    let h = mx === r ? ((g - b) / (mx - mn)) * 60 : mx === g ? (2 + (b - r) / (mx - mn)) * 60 : (4 + (r - g) / (mx - mn)) * 60;
    h = (h + 360) % 360;
    return h < 18 || h > 340;
  };
  const reload = () => page.evaluate(() => RevTab.load(part));
  const until = async (fn, m, ms = 30000) => {
    let last;
    for (const t = Date.now(); Date.now() - t < ms;) { last = await read(); if (fn(last)) return last; await page.waitForTimeout(200); }
    fail(`${m}: ${JSON.stringify(last.map((x) => [x.tab, x.look, x.on]))}`);
    return last;
  };

  await page.goto(`${base}/part?id=${id}&tab=input`);
  await page.waitForSelector("#ppTabs .pp-step", { timeout: 60000 });
  await page.waitForFunction(() => typeof RevTab !== "undefined" && typeof part !== "undefined" && part, null, { timeout: 60000 });
  const shown = (await read()).map((x) => x.tab);
  const mine = STEPS.filter((k) => shown.includes(TAB[k]));
  ok(mine.length >= 4, `at least 4 steps with a state on the page: ${mine.join(", ")}`);
  const order = ["Pass", "Risk", "Watch", "Fail"];
  states = Object.fromEntries(mine.map((k, i) => [k, order[i % order.length]]));
  await reload();
  const want = (l) => mine.every((k) => l.find((x) => x.tab === TAB[k])?.look === WANT[states[k]]);
  let l = await until(want, "every step has the look of its state");
  await shot("1_states");

  // done = Pass or Risk accepted: the same green card with the tick; not done: no tick, white card
  for (const k of mine) {
    const b = l.find((x) => x.tab === TAB[k]), done = ["Pass", "Risk"].includes(states[k]);
    ok(b.tick === done, `${k} (${states[k]}): tick ${done ? "shown" : "not shown"}`);
    ok(done ? b.bg === "rgb(240, 253, 244)" : b.bg === "rgb(255, 255, 255)", `${k} (${states[k]}): card colour ${b.bg}`);
  }
  const f = l.find((x) => x.look === "fail");
  ok(f && f.wbg === "rgb(75, 85, 99)" && f.wfg === "rgb(255, 255, 255)", "Fail: dark grey with white text");
  const r = l.find((x) => x.look === "risk");
  ok(r && /Risk accepted/.test(r.word), "Risk accepted keeps its words");
  const plain = l.find((x) => x.tab === "input");
  ok(plain && !plain.look && !plain.tick, "Input data (no state) stays plain");
  ok(l.every((x) => !x.colours.some(red)), "no red in the step list");
  ok(l.filter((x) => dark(x.bg)).length === 1 && dark(l.find((x) => x.on).bg), "only the open step is dark");

  // open a done step: it is dark navy like any open step, with the tick still there; the step left is plain again
  const d = TAB[mine.find((k) => states[k] === "Pass")];
  await page.click(`#ppTabs [data-ptab="${d}"]`);
  l = await until((x) => x.find((y) => y.tab === d)?.on, "the done step opens");
  const o = l.find((x) => x.tab === d);
  ok(dark(o.bg) && o.tick && o.look === "done", `open done step: dark ${o.bg}, tick ${o.tick}`);
  ok(l.filter((x) => dark(x.bg)).length === 1, "still only one dark step");
  ok(!l.find((x) => x.tab === "input").on, "Input data is not open any more");
  await shot("2_done_step_open");

  // he goes with the risk on a Watch step: the list changes with the steps (read again, not the old buttons)
  const wk = mine.find((k) => states[k] === "Watch");
  states[wk] = "Risk";
  await reload();
  l = await until((x) => x.find((y) => y.tab === TAB[wk])?.look === "risk", `${wk} after going with the risk`);
  ok(l.find((x) => x.tab === TAB[wk]).tick, `${wk}: done now, with the tick`);
  // and a done step that is run again (Out of date) is not done any more
  const pk = mine.find((k) => states[k] === "Pass" && TAB[k] !== d);
  if (pk) {
    states[pk] = "Out of date";
    await reload();
    l = await until((x) => { const b = x.find((y) => y.tab === TAB[pk]); return b && !b.look; }, `${pk} out of date`);
    ok(!l.find((x) => x.tab === TAB[pk]).tick, `${pk} out of date: no tick`);
  }
  await shot("3_after_changes");

  ok(!errors.length, "no page error " + errors.join("; "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
