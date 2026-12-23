// Browser check run by tests/test_restart_pages_show_kept.py: after the app was closed and opened again, the part page shows
// the kept results by itself - the Tool design tab its kept design (no "Make the tool design" click, no cavities question),
// the Simulation tab the kept Simulation 1 result and the latest saved Simulation 2 run - when the page opens on the tab
// (a link / the browser opening the last page) and when the tab is clicked.
// node restart_pages_check.js <base url> <part id> <seconds>
const { chromium } = require("playwright");
(async () => {
  const [base, pid, secs] = process.argv.slice(2);
  const limit = Number(secs || 60) * 1000;
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const want = { design: "#pane-design [data-td-tool]", sim1: "#pane-sim #simOut h4", sim2: "#pane-sim [data-sim-latest]" };
  const shownWithin = async (sel) => {
    const t0 = Date.now();
    while (Date.now() - t0 < limit) {
      if (await page.$(sel)) return (Date.now() - t0) / 1000;
      await page.waitForTimeout(250);
    }
    return null;
  };
  const check = async (how, tab, keys) => {
    for (const k of keys) {
      const s = await shownWithin(want[k]);
      if (s === null) fail(`${how} ${tab}: ${k} not shown within ${secs} s`);
      else console.log(`${how} ${tab}: ${k} shown after ${s.toFixed(1)} s`);
    }
    if (tab === "design" && await page.$("#pane-design #cvForm")) fail(`${how} design: asked the cavities again`);
  };
  for (const [tab, keys] of [["design", ["design"]], ["sim", ["sim1", "sim2"]]]) {
    await page.goto(`${base}/part?id=${pid}&tab=${tab}`);
    await check("link", tab, keys);
  }
  await page.goto(`${base}/part?id=${pid}`);
  await page.waitForSelector("[data-ptab]", { timeout: limit });
  for (const [tab, keys] of [["design", ["design"]], ["sim", ["sim1", "sim2"]]]) {
    await page.click('button.pp-tab:has-text("Tool & mould parts")');        // the group, then its sub tab
    await page.click(`button.pp-subtab[data-ptab="${tab}"]`);
    await check("click", tab, keys);
  }
  const latest = await page.textContent("#pane-sim [data-sim-latest]").catch(() => "");
  if (!/Corrections required|No corrections required/.test(latest || "")) fail("latest Simulation 2 run without its result: " + latest);
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})();
