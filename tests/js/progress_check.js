// Browser check run by tests/test_progress_percent.py. node progress_check.js <base url> <sheet metal part>
const { chromium } = require("playwright");
(async () => {
  const [base, pid] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: process.env.SHOTS ? 2 : 1 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shot = (n) => (process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}/${n}.png` }) : null);
  const json = (r, body) => r.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
  let busy = true, seconds = 20, pct = 35;
  const held = [];
  const hold = (r) => (busy ? held.push(r) : r.continue());
  // the server works: exactly the answers it gives while a design / an analysis is made
  await page.route(/\/tool-design\/kept/, (r) => (busy ? json(r, { kept: { at: "x" }, state: "x" }) : r.continue()));
  await page.route(/\/tool-design\?/, (r) => (busy ? json(r, { part_id: +pid, working: true, seconds }) : r.continue()));
  await page.route(/\/design-analysis\?/, (r) => (busy ? json(r, { working: true, seconds: 12 }) : r.continue()));
  await page.route(/\/stage-drawings$/, hold);
  await page.route(/\/(piece-cost|landed)/, hold);
  await page.goto(`${base}/part?id=${pid}&tab=design`);
  const bar = async (sel) => page.waitForFunction((s) => {
    const e = [...document.querySelectorAll(s)].find((x) => x.getClientRects().length && x.querySelector(".wp"));
    return e ? { n: Number((e.querySelector(".wp b").textContent.match(/(\d+) %/) || [])[1]), v: e.querySelector("progress").value, t: e.querySelector(".wp").textContent } : null;
  }, sel, { timeout: 45000 }).then((h) => h.jsonValue(), () => { fail("no percent: " + sel); return { n: NaN }; });
  const d = await bar("[data-td-wait]");
  if (!(d.n >= 10 && d.n < 60 && Math.abs(d.v - d.n) < 1 && /estimated/.test(d.t))) fail("tool design: " + JSON.stringify(d));
  if (!((await bar('.pp-tile [data-wait]')).n >= 0)) fail("part cost tile");
  await shot("p1_design");
  await page.waitForTimeout(4000);
  const d2 = await bar("[data-td-wait]");                   // drawn again by the poll: it goes on, it does not start again
  if (!(d2.n > d.n)) fail(`the percent does not move: ${d.n} -> ${d2.n}`);
  await page.click('#ppTabs [data-ptab="analysis"]');
  if (!((await bar("[data-da-wait]")).n > 5)) fail("design analysis");
  await shot("p2_analysis");
  await page.click('#ppTabs [data-ptab="stages"]');
  if (!((await bar("#sgBox .note")).n >= 0)) fail("stage drawings");
  // the strength check run by an output pack: the real number of the job
  const real = { part_id: +pid, design_rev: 0, programs: { available: true }, tools: [{ key: "a", name: "Die", rules: {}, parts: [{ item: "01", name: "Die plate", run: null, decision: {} }] }], corrections: [], undecided: 0 };
  await page.route(/\/api\/parts\/\d+\/fea$/, (r) => json(r, { ...real, last_job: { status: "running", pct, text: "made by output pack Rev.00: Die plate, part 1 of 1, 4 min on this part", source: "output pack" } }));
  busy = false;
  for (const r of held.splice(0)) await r.continue().catch(() => {});
  await page.click('#ppTabs [data-ptab="fea"]');
  const f = await bar("[data-fea-running]");
  if (f.n !== 35) fail("strength check: " + JSON.stringify(f));
  await shot("p3_fea");
  pct = 41;
  await page.waitForFunction(() => /41 %/.test(document.querySelector("[data-fea-running] .wp")?.textContent || ""), null, { timeout: 20000 }).catch(() => fail("strength check does not go on"));
  // ready: no bar is left on the design tab, and the time is remembered for the next one
  await page.click('#ppTabs [data-ptab="design"]');
  await page.waitForSelector("[data-td-tool]", { timeout: 90000 });
  await page.waitForTimeout(2500);
  if (await page.$("[data-td-wait]")) fail("still waiting");
  const kept = await page.evaluate(() => localStorage.getItem("dtcWaitSeconds") || "");
  if (!/designing the tool/.test(kept)) fail("the time is not remembered: " + kept);
  // any other line of any tab, by the same rule
  await page.evaluate(() => { const p = document.createElement("p"); p.className = "status"; p.id = "zz"; p.textContent = "Working out something new…"; document.querySelector(".pp-pane:not([hidden])").prepend(p); });
  if (!((await bar("#zz")).n >= 0)) fail("a new waiting line");
  await page.evaluate(() => { document.getElementById("zz").textContent = "Done."; });
  await page.waitForTimeout(1200);
  if (await page.$("#zz .wp")) fail("a bar on a finished line");
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
