// Browser check run by tests/test_part_page_flow.py. node part_page_flow_check.js <base url> <part to correct> <part with risk> <mould>
const { chromium } = require("playwright");
(async () => {
  const [base, fixed, risk, mould] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const same = (a, b, m) => { if (JSON.stringify(a) !== JSON.stringify(b)) fail(`${m}: ${JSON.stringify(a)}, not ${JSON.stringify(b)}`); };
  const shot = (n) => (process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}/${n}.png` }) : null);
  const left = () => page.$$eval("#ppTabs .pp-step", (l) => l.map((b) => b.dataset.ptab));
  const revs = () => page.$$eval("#ppRevs .pp-rv[data-prev]", (l) => l.map((b) => b.textContent.trim()));
  const open = (k) => page.click(`#ppTabs [data-ptab="${k}"]`);
  const until = async (want, m, ms = 60000) => {
    let r;
    for (const t = Date.now(); Date.now() - t < ms;) { r = await revs(); if (JSON.stringify(r) === JSON.stringify(want)) return console.log("ok " + m); await page.waitForTimeout(300); }
    fail(`${m}: ${JSON.stringify(r)}, not ${JSON.stringify(want)}`);
  };

  await page.goto(`${base}/part?id=${fixed}&tab=design`);
  await page.waitForSelector("[data-td-tool]", { timeout: 60000 });
  await until(["Rev.00 - Pass"], "tool design first");
  same(await left(), ["input", "analysis", "sim", "strip", "stages", "design", "sim2", "fea", "bom", "tool", "gross", "costing", "pack", "files", "revisions", "history"], "steps of a sheet metal part");
  // top to bottom, one under the other, left of the content; only the open step dark
  const g = await page.$$eval("#ppTabs .pp-step", (l) => l.map((b) => { const r = b.getBoundingClientRect(); return [r.left, r.top, r.right, getComputedStyle(b).backgroundColor, b.classList.contains("on")]; }));
  if (!g.every((x, i) => !i || (x[0] === g[0][0] && x[1] > g[i - 1][1]))) fail("the steps are not from top to bottom");
  const pane = await page.$eval("#pane-design", (e) => e.getBoundingClientRect().left);
  if (!g.every((x) => x[2] <= pane)) fail("the steps are not left of the content");
  const dark = (c) => { const n = c.match(/\d+/g).map(Number); return n[0] + n[1] + n[2] < 330; };
  same(g.filter((x) => dark(x[3])).length, 1, "dark steps");
  if (!g.find((x) => x[4]) || !dark(g.find((x) => x[4])[3])) fail("the open step is not dark");
  await shot("1_design_rev00");

  await open("fea");
  await until(["Rev.00 - Fail"], "FEA first");
  await page.waitForSelector("#feFixShow", { timeout: 60000 });
  // the numbers on the page are the step's own (owner: "in Rev06 why it is saying Rev02")
  await page.waitForFunction(() => /tool design Rev\.01$/.test(document.querySelector("#feFixShow").textContent.trim()) && /tool design Rev\.00$/.test(document.querySelector("#feRun").textContent.trim()), null, { timeout: 60000 })
    .catch(async () => fail("tool design numbers: " + await page.textContent("#feRun") + " | " + await page.textContent("#feFixShow")));
  const two = await page.evaluate(() => { const st = { part_id: part.id, steps: [{ step: "tool_design", revisions: [{ rev: 2, numbers: { design_rev: 1 } }, { rev: 1, numbers: { design_rev: 1 } }, { rev: 0, numbers: {} }] }] };
    PartTabs.steps(st); const r = [0, 1, 2].map((n) => PartTabs.designNo(n)); RevTab.load(part); return r; });
  same(two, ["Rev.00", "Rev.02 (drawing Rev01)", "Rev.03 (drawing Rev02)"], "step number and drawing number");
  await until(["Rev.00 - Fail"], "FEA again");
  await page.click("#feFixShow");
  await page.waitForSelector("#feFixApply", { timeout: 60000 });
  // the box is loaded again by the page before the answer of Apply is there: must not end in a page error
  await page.route("**/fea/fix", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const answer = await route.fetch({ timeout: 90000 });
    await page.evaluate(() => feaLoad());
    await page.waitForFunction(() => !document.querySelector("#feFixApply"), null, { timeout: 60000 });
    await route.fulfill({ response: answer });
  });
  await page.click("#feFixApply");
  await until(["Rev.00 - Obsolete", "Rev.01 - Run again"], "FEA after the correction", 90000);
  await shot("2_fea_run_again");
  await open("design");
  await until(["Rev.00 - Obsolete", "Rev.01 - Pass"], "tool design after the correction");
  await page.waitForFunction(() => document.querySelector("[data-td-rev]")?.dataset.tdRev === "1", null, { timeout: 60000 });
  if (/Run again/.test(await page.textContent('#ppTabs [data-ptab="tool"]'))) fail("the tool cost of the correction says Run again");
  await shot("3_design_rev01");

  // the earlier one: said, its picture and downloads there, nothing to edit; the page of the current one is hidden
  await page.click('#ppRevs .pp-rv.obs');
  await page.waitForSelector("[data-old-rev] img", { timeout: 60000 });
  await page.waitForFunction(() => { const i = document.querySelector("[data-old-rev] img"); return i.complete && i.naturalWidth > 0; }, null, { timeout: 60000 });
  const o = await page.evaluate(() => { const b = document.querySelector("[data-old-rev]"), n = b.querySelector(".pp-obs"), s = getComputedStyle(n);
    return { text: n.textContent, edit: b.querySelectorAll("input,select,textarea,form").length, buttons: [...b.querySelectorAll("button")].map((x) => x.id || Object.keys(x.dataset)[0]), links: [...b.querySelectorAll(".downloads a")].map((a) => a.textContent.trim()),
      live: [...document.querySelectorAll(".pp-pane")].filter((p) => !p.hidden).length, bg: s.backgroundColor, ink: s.color }; });
  if (!/OBSOLETE · .*Rev\.00/.test(o.text) || !/Replaced by Rev\.01/.test(o.text)) fail("old revision not marked: " + o.text);
  same([o.edit, o.live, o.bg, o.ink], [0, 0, "rgb(55, 65, 81)", "rgb(255, 255, 255)"], "old revision: edit fields, live pages, colours");
  same(o.buttons, ["ppOldFiles", "cmp"], "old revision: only the two buttons to look at it");
  if (!["STEP", "STL", "PDF", "3D viewer"].every((w) => o.links.some((l) => l.includes(w)))) fail("downloads missing: " + o.links);
  await shot("4_design_rev00_obsolete");
  await page.click('#ppRevs [data-prev="now"]');
  if (!await page.$eval("#pane-design", (e) => !e.hidden) || await page.$("[data-old-rev]")) fail("back to the current revision does not work");

  // run again and pass
  await page.evaluate(() => fetch("/test/fea-passes", { method: "POST" }));
  await open("fea");
  await page.waitForSelector("#feRun", { timeout: 60000 });
  await page.evaluate(() => (document.querySelector("#feGo") || [...document.querySelectorAll("#feBox button")].find((b) => /^\s*Run/i.test(b.textContent))).click());
  await until(["Rev.00 - Obsolete", "Rev.01 - Pass"], "FEA run again", 90000);
  await shot("5_fea_rev01_pass");
  await open("pack");
  await page.waitForTimeout(500);

  // go on with the risk: Rev.00 stays the only one
  await page.goto(`${base}/part?id=${risk}&tab=fea`);
  await until(["Rev.00 - Risk accepted"], "FEA with risk");
  await shot("6_risk");
  await open("design");
  await until(["Rev.00 - Pass"], "tool design with risk");

  // a mould: Simulation 2 is its own step with its own block; not Strip layout
  await page.goto(`${base}/part?id=${mould}&tab=simulation`);
  await page.waitForSelector("#pane-sim #simRun", { timeout: 60000 });
  await until(["Rev.00 - Watch"], "simulation 1 of a mould");
  same(await left(), ["input", "analysis", "sim", "design", "sim2", "fea", "bom", "tool", "gross", "costing", "pack", "files", "revisions", "history"], "steps of a mould");
  await open("sim2");
  if (!await page.$("#pane-sim2:not([hidden]) #flowBox")) fail("Simulation 2 has no block");
  await until(["Rev.00 - Not run yet"], "simulation 2 of a mould");
  await shot("7_mould_sim2");
  // narrow window: the steps in a row above, nothing wider than the screen
  await page.setViewportSize({ width: 420, height: 900 });
  if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) fail("the page is wider than a phone");
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
