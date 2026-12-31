// Browser check run by tests/test_fast_import.py: the list and the part page while the costs of a new part are still made.
const { chromium } = require("playwright");
(async () => {
  const [base, pid] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: process.env.SHOTS ? 2 : 1 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shot = async (n) => { if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${n}.png` }); };
  const list = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await list.goto(`${base}/parts`);
  await list.waitForSelector(`tr[data-id="${pid}"]`, { timeout: 8000 });
  if (((await list.textContent(`tr[data-id="${pid}"]`)).match(/working…/g) || []).length !== 2) fail("the list does not say that the costs are being made");
  await page.goto(`${base}/part?id=${pid}`);
  await page.waitForSelector("#ppTop h2", { timeout: 6000 });                       // the costs are still held back by the test
  const t = await page.textContent("#ppTop");
  if (!t.includes("FAST6") || !t.includes("Opening its steps and costs")) fail("the name is not shown while the costs are made: " + t);
  await page.waitForSelector("#ppTop .wp progress", { timeout: 5000 });
  if ((await (await page.$("#ppTop .wp")).boundingBox()).height > 40) fail("the bar is squeezed");
  await shot("fast_open");
  await page.waitForSelector("#ppTop .pp-tiles", { timeout: 60000 });
  await list.waitForFunction((id) => { const r = document.querySelector(`tr[data-id="${id}"]`); return r && !r.textContent.includes("working…"); }, pid, { timeout: 30000 });
  await shot("fast_done");
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
