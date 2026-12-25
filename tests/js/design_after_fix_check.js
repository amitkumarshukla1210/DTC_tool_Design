// Browser check run by tests/test_design_after_fix.py: the Tool design tab shows the new revision after an FEA correction,
// without loading the page again. node design_after_fix_check.js <base url> <part id>
const { chromium } = require("playwright");
(async () => {
  const [base, pid] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const tab = async (k) => { await page.evaluate((t) => document.querySelector(`button.pp-step[data-ptab="${t}"]`).click(), k); };
  const state = () => page.evaluate(() => {
    const box = document.querySelector("[data-td-tool]"), img = box?.querySelector("img");
    if (!box || !img?.complete || !img.naturalWidth) return null;
    const c = document.createElement("canvas"); c.width = img.naturalWidth; c.height = img.naturalHeight;
    c.getContext("2d").drawImage(img, 0, 0);
    return { parallel: /parallel/i.test(box.querySelector("tbody").textContent), pic: c.toDataURL(),
      rev: document.querySelector("[data-td-rev]")?.dataset.tdRev || "" };
  });
  const until = async (ok, ms) => { let s; for (const t = Date.now(); Date.now() - t < ms;) { s = await state().catch(() => null); if (s && ok(s)) return s; await page.waitForTimeout(300); } return s; };
  await page.goto(`${base}/part?id=${pid}&tab=design`);
  const a = await until(() => true, 60000);
  if (!a) { fail("no tool design shown"); await browser.close(); return; }
  await tab("fea");
  await page.waitForSelector("#feFixShow", { timeout: 60000 });
  await page.click("#feFixShow");
  await page.waitForSelector("#feFixApply", { timeout: 60000 });
  await page.click("#feFixApply");
  await page.waitForFunction(() => /tool design Rev\.?01/.test(document.querySelector("#feRun")?.textContent || ""), null, { timeout: 90000 });
  console.log("FEA tab: tool design Rev01");
  await tab("design");
  const b = await until((s) => s.parallel && s.pic !== a.pic && s.rev === "1", 25000);
  if (!b) fail("the tool design is gone after the correction");
  else {
    if (!b.parallel) fail("parts table: still the design before the correction (no parallels)");
    if (b.pic === a.pic) fail("picture: still the design before the correction");
    if (b.rev !== "1") fail(`the tab does not say which revision it shows (${b.rev || "nothing"})`);
  }
  await page.screenshot({ path: process.env.SHOT || "/dev/null", type: "png", fullPage: true }).catch(() => {});
  // the design is changed somewhere else (Revisions tab, another window): coming back to the tab shows it
  if (!process.exitCode) {
    await tab("fea");
    const r = await page.evaluate((p) => fetch(`/test/change/${p}`, { method: "POST" }).then((x) => x.status), pid);
    if (r !== 200) fail("test change " + r);
    await tab("design");
    const c = await until((s) => s.rev === "2", 25000);
    if (c?.rev !== "2") fail(`changed elsewhere: the tab still shows Rev0${c?.rev}`);
  }
  // nothing changed: the tab is not loaded again (what you typed in it stays)
  if (!process.exitCode) {
    await page.waitForLoadState("networkidle").catch(() => {});
    await page.evaluate(() => { document.querySelector("[data-td-tool]").dataset.mine = "1"; });
    await tab("fea"); await tab("design");
    await page.waitForTimeout(3000);
    if (!await page.$('[data-td-tool][data-mine="1"]')) fail("the unchanged design was loaded again");
  }
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
