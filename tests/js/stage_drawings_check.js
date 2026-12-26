// Browser check run by tests/test_stage_drawings.py. node stage_drawings_check.js <base url> <bracket with stage dies>
const { chromium } = require("playwright");
(async () => {
  const [base, id] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  try {
    await page.goto(`${base}/part?id=${id}&tab=strip`);
    await page.waitForSelector("#dieType .die-type-btn.on", { timeout: 90000 });
    const look = await page.evaluate(() => { const b = document.querySelector("#dieType .die-type-btn b"), s = getComputedStyle(b), r = b.parentElement.getBoundingClientRect(); return [parseFloat(s.fontSize), +s.fontWeight, r.height]; });
    if (look[0] < 18 || look[1] < 700 || look[2] < 60) fail("the Die type buttons are not large and bold: " + look);
    if (await page.getAttribute("#dieType .die-type-btn.on", "data-die-type") !== "multi_stage") fail("stage type is not the one open");
    if (await page.locator("#dieType em").count() !== 1) fail("one die type must be suggested");
    const stages = async (want, n) => {
      await page.click('[data-ptab="stages"]');
      await page.waitForFunction((w) => document.querySelector("#sgBox h3")?.textContent.includes(w), want, { timeout: 90000 });
      const c = await page.locator("#sgBox .sg-stage").count();
      if (n ? c !== n : c < 4) fail(`${want}: ${c} stages, not ${n}`);
      if (await page.locator("#sgBox .sg-stage a", { hasText: "STEP" }).count() !== 2 * c) fail("STEP of each stage");
      await page.locator("#sgBox img").first().scrollIntoViewIfNeeded();
      await page.waitForFunction(() => document.querySelector("#sgBox img").naturalWidth > 0, null, { timeout: 60000 });
      const strip = await page.locator('#sgBox a[href*="strip.pdf"]').count();
      if ((strip > 0) !== (want === "Progressive")) fail("strip by station: " + strip);
    };
    const rev = async (want) => {
      await page.waitForFunction((w) => document.querySelector('[data-ptab="stages"] small')?.textContent.trim() === w, want, { timeout: 90000 })
        .catch(async () => fail(`Stage drawings shows "${await page.locator('[data-ptab="stages"]').innerText()}", not ${want}`));
    };
    await stages("Stage type", 2);
    await rev("Rev.00 · Pass");
    await page.click('[data-ptab="strip"]');
    await page.click('[data-die-type="progressive"]');
    await page.waitForSelector('[data-die-type="progressive"].on', { timeout: 120000 });
    await stages("Progressive", 0);
    await rev("Rev.01 · Pass");
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/stage_rev01.png` });
    await page.click('#ppRevs [data-prev="0"]');                 // the earlier revision: read only, marked
    await page.waitForSelector("#ppRevNote [data-old-rev] img", { timeout: 60000 });
    if (!(await page.locator("#ppRevNote").innerText()).includes("OBSOLETE · Stage drawings Rev.00")) fail("Rev.00 is not marked obsolete");
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/stage_rev00_old.png` });
    await page.click('#ppRevs [data-prev="now"]');
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/stages.png`, fullPage: true });
  } catch (e) { fail(e.message); }
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
})();
