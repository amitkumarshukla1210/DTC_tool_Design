// Browser check run by tests/test_forging_inserts.py and test_fin_buttons.py. node step3_inserts_check.js <base url> <part> <forging | fin>
const { chromium } = require("playwright");
(async () => {
  const [base, pid, type] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: process.env.SHOTS ? 2 : 1 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shot = async (n) => { if (process.env.SHOTS) await (await page.$("#siBox")).screenshot({ path: `${process.env.SHOTS}/${n}.png` }); };
  await page.goto(`${base}/part?id=${pid}&tab=${type === "fin" ? "tool" : "design"}`);
  await page.waitForSelector('#siBox [data-si="use"]', { timeout: 90000 });
  let t = await page.textContent("#siBox");
  for (const w of type === "fin" ? ["in the die set", "If one hole wears out", "the whole sub-die plate", "not given yet"] : ["2 in the die set", "If one pin breaks", "the whole die half", "Large and strong", "Finisher, top die"]) if (!t.includes(w)) fail("missing: " + w);
  await shot(`${type}_before`);
  await page.click('#siBox [data-si="use"]');
  await page.waitForSelector("#siBox .cl-pass", { timeout: 90000 });
  await page.waitForSelector('#siBox [data-si="undo"]', { timeout: 90000 });
  await shot(`${type}_used`);
  await page.click('#siBox [data-si="undo"]');
  await page.waitForSelector('#siBox [data-si="use"]', { timeout: 90000 });
  if (await page.$("#siBox .cl-pass")) fail("still in use after going back");
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
