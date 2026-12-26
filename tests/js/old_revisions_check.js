// Browser check run by tests/test_old_revisions.py. node old_revisions_check.js <base url> <bracket: stage drawings Rev.00 and Rev.01>
const { chromium } = require("playwright");
(async () => {
  const [base, id] = process.argv.slice(2);
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await ctx.newPage(), errors = [], shot = async (n, p = page) => { if (process.env.SHOTS) await p.screenshot({ path: `${process.env.SHOTS}/${n}.png`, fullPage: true }); };
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  let asked = 0, most = 0;
  page.on("request", (r) => { if (/\/steps$/.test(r.url())) most = Math.max(most, ++asked); });
  const over = (r) => { if (/\/steps$/.test(r.url())) asked--; };
  page.on("requestfinished", over); page.on("requestfailed", over);
  try {
    await page.goto(`${base}/part?id=${id}&tab=stages`);
    await page.waitForSelector("#sgBox .sg-stage", { timeout: 90000 });
    // the pictures: one that fails twice is asked for again, never a broken picture
    let bad = 0;
    await page.route("**/stage-drawings/2.png*", (r) => (bad++ < 2 ? r.abort() : r.continue()));
    await page.evaluate(() => { const i = document.querySelectorAll("#sgBox img")[1]; i.scrollIntoView(); i.src = i.src + "&x=1"; });
    await page.waitForFunction(() => { const i = document.querySelectorAll("#sgBox img")[1]; return i && i.naturalWidth > 0 && i.dataset.tries >= 2; }, null, { timeout: 30000 });
    // every button of a stage opens to view in a new page
    for (const [text, sel] of [["Drawing + inspection sheet (PDF)", "iframe, embed, object, canvas"], ["2D CAD (DXF)", "svg"], ["3D part of this stage (STEP)", "canvas"], ["3D of what goes in (STEP)", "canvas"]]) {
      const [p] = await Promise.all([ctx.waitForEvent("page"), page.locator("#sgBox .sg-stage").first().getByText(text, { exact: true }).click()]);
      await p.waitForSelector(sel, { timeout: 60000 }).catch(() => fail(`${text}: nothing to see in the new page`));
      if (!p.url().includes("/viewer?")) fail(`${text} did not open the viewer: ${p.url()}`);
      if (text.startsWith("3D part")) { await p.waitForTimeout(3000); await shot("view_step", p); }
      await p.close();
    }
    // the pages one after the other: the steps are asked for once at a time (ten side by side kept FEA and Files waiting)
    for (const t of ["files", "pack", "files", "strip", "pack"]) { await page.click(`[data-ptab="${t}"]`); await page.waitForTimeout(150); }
    if (most > 1) fail(`the steps were asked for ${most} times at the same moment`);
    await page.waitForFunction(() => /Rev\.00 · (Not made yet|Blocked)/.test(document.querySelector('[data-ptab="pack"] small')?.textContent || ""), null, { timeout: 60000 })
      .catch(async () => fail("Output pack shows: " + (await page.locator('[data-ptab="pack"]').innerText())));
    await page.click('[data-ptab="files"]');
    await page.waitForFunction(() => /Output/.test(document.querySelector("#pane-files #ofBox")?.innerText || "") && !/Opening the outputs/.test(document.querySelector("#ofBox").innerText), null, { timeout: 30000 });
    // the old revision: its files on a click
    await page.click('[data-ptab="stages"]');
    await page.click('#ppRevs [data-prev="0"]');
    await page.click("#ppOldFiles", { timeout: 60000 });
    await page.waitForSelector("#ppOldFilesOut td", { timeout: 30000 });
    if (!(await page.locator("#ppOldFilesOut").innerText()).includes("stage01")) fail("the PDF of Rev.00 is not listed");
    await shot("old_files");
    // compared with the present one, then the other way round
    await page.click("#ppRevNote [data-cmp]");
    await page.waitForSelector("[data-compare] table", { timeout: 60000 });
    const text = await page.locator("[data-compare]").innerText();
    for (const w of ["Rev.00", "Rev.01", "Why it changed", "Progressive"]) if (!text.includes(w)) fail("the comparison does not show " + w);
    const colours = await page.evaluate(() => [...document.querySelectorAll("[data-compare] *")].flatMap((e) => { const s = getComputedStyle(e); return [s.color, s.backgroundColor]; })
      .filter((c) => { const [r, g, b, a = 1] = c.match(/[\d.]+/g).map(Number); return a > 0 && r > 150 && g < 90 && b < 90; }));
    if (colours.length) fail("red in the comparison: " + colours[0]);
    const pics = page.locator("[data-compare] img");
    if (await pics.count() !== 7) fail(`${await pics.count()} pictures in the comparison, not 2 + 5`);
    for (let i = 0; i < 7; i++) await pics.nth(i).scrollIntoViewIfNeeded();
    await page.waitForFunction(() => [...document.querySelectorAll("[data-compare] img")].every((i) => i.naturalWidth > 0), null, { timeout: 60000 }).catch(() => fail("a picture of the comparison stays empty"));
    await shot("compare");
    await page.selectOption("#ppCmpA", "1");
    await page.waitForFunction(() => /two different/.test(document.querySelector("[data-compare]")?.innerText || ""), null, { timeout: 30000 });
    await page.selectOption("#ppCmpB", "0");
    await page.waitForSelector("[data-compare] table", { timeout: 30000 });
    await page.click('#ppRevs [data-prev="now"]');
    await page.waitForSelector("#sgBox .sg-stage", { state: "visible", timeout: 30000 });
  } catch (e) { fail(e.message); }
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
})();
