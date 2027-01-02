// Browser check run by tests/test_fea_decisions.py. node fea_decisions_check.js <base url> <sheet metal part, every FEA line failed>
const { chromium } = require("playwright");
(async () => {
  const [base, pid] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: process.env.SHOTS ? 2 : 1 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shot = (n) => (process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}/${n}.png` }) : null);
  await page.goto(`${base}/part?id=${pid}&tab=fea`);
  // owner, 2 Jan 2027: the decision per line is the table of box 4 (OK / Go with risk / Tool design correction, reason optional)
  const t4 = '.sb-flow[data-sb="fea"] .sb-box[data-box="4"]';
  await page.waitForSelector(`${t4} tr[data-sb-key]`, { timeout: 90000 });
  await page.waitForSelector('#ppTabs [data-ptab="sim2"]', { timeout: 60000 });
  const steps = await page.$$eval("#ppTabs .pp-step", (l) => l.map((b) => b.dataset.ptab));
  if (steps.indexOf("bom") !== steps.indexOf("tool") - 1) fail("Tool BOM is not just before the tool cost: " + steps);
  if (await page.$("[data-fd]") || await page.$("#fdBar")) fail("a second place to decide on the FEA page");
  await shot("1_fea_decisions");
  // the first line with an automatic correction goes to correction, the others go with risk
  const rows = await page.$$eval(`${t4} tr[data-sb-key]`, (l) => l.map((r) => ({ key: r.dataset.sbKey, fix: !r.querySelector('option[value="tool"]').title })));
  if (!rows.some((r) => !r.fix)) fail("a die plate offers an automatic correction");
  const one = rows.find((r) => r.fix);
  await page.click(`${t4} [data-sb-all="risk"]`);
  await page.selectOption(`${t4} tr[data-sb-key="${one.key}"] select`, "tool");
  await page.fill(`${t4} tr[data-sb-key]:last-child [data-sb-reason]`, "trial lot only, checked at T0");
  await shot("2_fea_reason");
  await page.click(`${t4} [data-sb-apply]`);
  await page.waitForFunction(() => /^Correct the 1 line/.test(document.querySelector("#feFixShow")?.textContent.trim() || ""), null, { timeout: 60000 });
  await page.click("#feFixShow");
  await page.waitForSelector("#feFixApply", { timeout: 60000 });
  if ((await page.$$(".feFixDie")).length !== 1) fail("the correction does not take the one chosen line");
  await shot("3_fea_correct_one");
  await page.click("#feFixApply");
  await page.waitForFunction((n) => new RegExp(`· 1 of ${n} lines`).test(document.querySelector("#feRun")?.textContent || ""), rows.length, { timeout: 120000 });
  await shot("4_fea_one_line_left");
  if ((await page.$$("[data-fea-kept]")).length !== rows.length - 1) fail("the other lines do not say that their result is kept");
  if (await page.$("[data-fea-all-risk]")) fail("says all is open while a line is still to be checked");
  // Simulation 2
  await page.click('#ppTabs [data-ptab="sim2"]');
  if (!/Not needed/.test(await page.textContent('#ppTabs [data-ptab="sim2"]'))) fail("Simulation 2 does not say Not needed");
  if (!/how the material fills a mould/.test(await page.textContent("#pane-sim2"))) fail("no reason on Simulation 2");
  await shot("5_sim2_not_needed");
  // Release instead of the design loop
  await page.click('#ppTabs [data-ptab="input"]');
  if (await page.$("#loopForm") || /Design loop/.test(await page.textContent("#pane-input"))) fail("the design loop table is still there");
  await page.click('#ppTabs [data-ptab="design"]');
  await page.waitForSelector("#relGo", { state: "visible", timeout: 60000 });
  await page.$eval("#relBox", (e) => e.scrollIntoView({ block: "center" }));
  await shot("6_release");
  await page.click("#relGo");
  await page.waitForFunction(() => document.querySelector("#relBox")?.dataset.released === "1" || /review/.test(document.querySelector("#relStatus")?.textContent.replace(/^Checking.*/, "") || ""), null, { timeout: 90000 });
  await shot("7_release_answer");
  // no red anywhere on what was added
  const red = await page.$$eval("#relBox *, #pane-fea *", (l) => l.map((e) => getComputedStyle(e).color.match(/\d+/g).map(Number)).filter((c) => c[0] > 150 && c[1] < 80 && c[2] < 80).length);
  if (red) fail(red + " red texts");
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
