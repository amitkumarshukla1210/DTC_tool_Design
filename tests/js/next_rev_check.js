// Next Rev. and run in a browser: Simulation 2 gate moved -> Rev.01 made and run; the button stands on the Simulation 1 page too.
const { chromium } = require("playwright");
const [url, id, shots] = process.argv.slice(2);
const must = (ok, text) => { if (!ok) { console.log("FAILED: " + text); process.exit(1); } };
(async () => {
  const b = await chromium.launch(), p = await b.newPage({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 1 });
  const errors = [], shot = (n) => (shots ? p.screenshot({ path: `${shots}/${n}.png` }) : null);
  p.on("pageerror", (e) => errors.push(e.message));
  await p.goto(`${url}/part?id=${id}&tab=sim`);
  await p.waitForSelector('[data-nextrev="sim"] [data-nr-open]', { timeout: 90000 });
  await p.click('[data-nextrev="sim"] [data-nr-open]');
  must(await p.locator('form[data-nr="sim"] select[name="material"]').count() === 1, "Simulation 1: another grade can be chosen");
  await shot("nr_sim1");
  await p.click('.pp-step[data-ptab="sim2"]');
  await p.waitForSelector('[data-nextrev="sim2"] [data-nr-open]', { timeout: 60000 });
  must(/Rev\.01/.test(await p.innerText('[data-nextrev="sim2"]')), "the button names the next revision");
  await p.click('[data-nextrev="sim2"] [data-nr-open]');
  await p.waitForSelector('form[data-nr="sim2"] input[name="dx"]', { timeout: 60000 });
  await shot("nr_form");
  await p.click('form[data-nr="sim2"] button[type="submit"]');
  await p.waitForFunction(() => /Nothing is changed/.test(document.querySelector('[data-nextrev="sim2"]')?.textContent || ""), null, { timeout: 60000 });
  await p.fill('form[data-nr="sim2"] input[name="dx"]', "8");
  await p.click('form[data-nr="sim2"] button[type="submit"]');
  await p.waitForFunction(() => /is running: \d+ %/.test(document.querySelector('[data-nextrev="sim2"]')?.textContent || ""), null, { timeout: 90000 });
  await shot("nr_running");
  await p.waitForFunction(() => /Simulation 2 is ready/.test(document.querySelector('[data-nextrev="sim2"]')?.textContent || "")
    && /Rev\.01/.test(document.querySelector('.pp-step[data-ptab="sim2"]')?.textContent || ""), null, { timeout: 200000 });
  await p.waitForTimeout(1500);
  await shot("nr_done");
  must(/Rev\.00 - Obsolete/.test(await p.innerText("#ppRevs")), "Rev.00 is kept as Obsolete");
  must(/Rev\.02/.test(await p.innerText('[data-nextrev="sim2"] [data-nr-open]')), "the next one would be Rev.02");
  must(!errors.length, errors.join("; "));
  await b.close();
  console.log("OK");
})().catch((e) => { console.log("FAILED: " + e.message); process.exit(1); });
