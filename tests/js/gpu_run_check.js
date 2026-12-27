// Browser check run by tests/test_gpu_run_button.py (Bug 1, Dec 2026: "Make all outputs" did nothing with the GPU mode on).
// node gpu_run_check.js <base url> <part id> <ok | fail>
// Clicks the real button and looks at what the browser sends and shows. Every element is looked up again each time, because the
// page redraws its blocks while a job runs.
const { chromium } = require("playwright");
(async () => {
  const [base, pid, mode] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
  const posts = [], wrong = [], errors = [], seen = new Set();
  page.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
    if (decodeURIComponent(r.url()).includes("[object")) wrong.push(r.url());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const until = async (what, fn, secs = 60) => {
    const t0 = Date.now();
    while (Date.now() - t0 < secs * 1000) { if (await fn()) return true; await page.waitForTimeout(100); }
    fail(`${what} not seen within ${secs} s`); return false;
  };
  const line = () => page.evaluate(() => document.getElementById("runOut")?.textContent || "");
  const rows = () => page.evaluate(() => [...document.querySelectorAll("#resultsOut tbody tr")].map((r) => r.textContent.replace(/\s+/g, " ").trim()));
  const redraw = () => page.evaluate(() => { document.getElementById("runOut").dataset.old = "1"; renderPart(); packLoad(); return !document.getElementById("runOut").dataset.old; });
  try {
    await page.goto(`${base}/part?id=${pid}&tab=pack`);
    await page.waitForSelector("#pkStart", { state: "visible", timeout: 90000 });
    const before = await rows();
    if (mode === "ok" && before.length) fail("the test part already has results: " + before.join(" | "));
    await page.locator("#pkStart").click({ timeout: 30000 });                 // a true mouse click on the visible button
    await until("POST run-job", () => posts.includes(`/api/parts/${pid}/run-job`), 15);
    if (wrong.length) fail("wrong address asked: " + wrong[0]);
    if (posts.includes(`/api/parts/${pid}/run-job`)) {
      if (mode === "ok") {
        await until("progress of the GPU", async () => { const t = await line(); if (t) seen.add(t); return /GPU engine: step \d+/.test(t); });
        if (!(await redraw())) fail("the test did not redraw the panel");
        await until("progress after the panel was drawn again", async () => /GPU engine: step \d+/.test(await line()), 6);
        await until("new version in the Results table", async () => (await rows()).some((r) => /^v1 ?GPU \(gcloud\)/.test(r)));
        await until("'made on the GPU' said", async () => /Made on the GPU engine/.test(await line()), 6);
      } else {
        await until("both reasons", async () => { const t = await line(); return /GPU engine not used/.test(t) && /GPU out of memory/.test(t) && /Simulation 1 is Fail/.test(t); });
        const look = await page.evaluate(() => { const c = getComputedStyle(document.getElementById("runOut")); return [c.backgroundColor, c.color].join(" / "); });
        if (look !== "rgb(55, 65, 81) / rgb(255, 255, 255)") fail("error not dark grey with white text: " + look);
        if (/made on this laptop/i.test(await line())) fail("says 'made on this laptop': " + await line());
        await redraw();
        await until("the error after the panel was drawn again", async () => /GPU out of memory/.test(await line()), 6);
        await page.waitForTimeout(3500);                                // one more automatic refresh
        if (!/GPU out of memory/.test(await line())) fail("the error went away after a refresh");
        if ((await rows()).length !== before.length) fail("a version was added though nothing was made");
      }
    }
    if (errors.length) fail("page errors: " + errors.join(" | "));
  } catch (e) { fail(e.message); }
  if (process.env.SHOT) await page.locator("#packBox").screenshot({ path: process.env.SHOT + mode + ".png" }).catch(() => null);
  await browser.close();
  if (!process.exitCode) console.log("OK");
})();
