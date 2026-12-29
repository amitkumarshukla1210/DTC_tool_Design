// Browser check run by tests/test_shrinkage.py. node shrinkage_check.js <base url> <mould part whose material has no value>
const { chromium } = require("playwright");
(async () => {
  const [base, pid] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shot = (n, o) => (process.env.SHOTS ? (o || page).screenshot({ path: `${process.env.SHOTS}/${n}.png` }) : null);
  await page.goto(`${base}/part?id=${pid}&tab=input`);
  // the material has no value: the rule is used, said in dark grey with white text
  await page.waitForSelector("#shrinkMsg", { timeout: 60000 });
  if (!(await page.innerText("#shrinkMsg")).includes("has no shrinkage value")) fail("no message");
  const c = await page.$eval("#shrinkMsg", (e) => [getComputedStyle(e).backgroundColor, getComputedStyle(e).color]);
  if (c[0] !== "rgb(55, 65, 81)" || c[1] !== "rgb(255, 255, 255)") fail("message colours " + c);
  await shot("shrink_1", await page.$("#partForm"));
  // typed on the part: it wins
  await page.fill('[name="shrinkage_pct"]', "1.2");
  await page.click('#partForm button[type="submit"]');
  await page.waitForFunction(() => document.getElementById("shrinkUsed")?.textContent.includes("1.2 % (typed on the part page)"), null, { timeout: 60000 });
  if (await page.$("#shrinkMsg")) fail("the message is still there");
  if ((await page.inputValue('[name="shrinkage_pct"]')) !== "1.2") fail("the value is not kept");
  // tool design shows it, and the comparison runs with progress
  await page.goto(`${base}/part?id=${pid}&tab=design`);
  await page.waitForSelector("#tdBox");
  await page.click("#tdRun");
  for (let k = 0; k < 2 && !(await page.$("[data-td-shrink]")); k++) {                       // the page asks for cavities and machine first
    const b = await page.waitForSelector('[data-td-shrink], #cvBox button.btn-primary, #mcBox button.btn-primary', { timeout: 60000 });
    if (await b.evaluate((e) => e.tagName === "BUTTON")) { await b.click(); await page.waitForTimeout(1500); }
  }
  await shot("shrink_td");
  await page.waitForSelector("[data-td-shrink]", { timeout: 60000 });
  if (!(await page.innerText("[data-td-shrink]")).includes("1.2 % (typed on the part page)")) fail("tool design does not say the shrinkage");
  await page.waitForSelector('#mpBox [data-mc="run"]');
  await page.click('#mpBox [data-mc="run"]');
  await page.waitForSelector('#mpBox [data-mc="cancel"]', { timeout: 30000 });
  await page.waitForSelector("#mpBox [data-mc-result]", { timeout: 120000 });
  const text = await page.innerText("#mpBox");
  for (const t of ["Same as the part.", "Biggest difference", "1.2 % (typed on the part page)", "80.00 × 60.00 × 20.00", "Faces", "Volume"]) if (!text.includes(t)) fail("missing: " + t);
  if ((await page.$$eval("#mpBox img", (l) => l.filter((i) => i.naturalWidth > 500).length)) !== 2) fail("two pictures");
  await shot("shrink_2", await page.$("#mpBox"));
  if ((await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)) > 1) fail("the page is too wide");
  // master data: the table is there, a blank is shown blank
  await page.goto(`${base}/master-data`);
  await page.click('[data-dataset="mould"]');
  await page.click('[data-sheet="material_shrinkage"]', { timeout: 30000 });
  const cells = await page.$$eval("#table tbody tr", (l) => l.map((r) => [...r.querySelectorAll("input,select")].map((i) => i.value)));
  const row = (m) => cells.find((r) => r.includes(m)) || [];
  if (!row("ABS").includes("0.5")) fail("ABS has no 0.5 in the table: " + row("ABS"));
  if (row("PA12").includes("0")) fail("a blank value is shown as 0: " + row("PA12"));
  await shot("shrink_3");
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  console.log(process.exitCode ? "NOT OK" : "OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
