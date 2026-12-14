// Browser check of the compact page heads (run by tests/test_page_heads.py): Dashboard, Import and Parts show their title
// inside one bar of at most two lines, at a laptop width and a wide screen. The page scripts are not run.
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const ROOT = path.resolve(__dirname, "../..");
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.route("**/*", (route) => {
    const u = new URL(route.request().url());
    let file = null;
    if (u.pathname.startsWith("/static/")) file = path.join(ROOT, "frontend", u.pathname.slice(8));
    else if (u.pathname.startsWith("/theme/")) file = path.join(ROOT, "theme", u.pathname.slice(7));
    else if (["/dashboard", "/import", "/parts"].includes(u.pathname)) file = path.join(ROOT, "frontend", u.pathname.slice(1) + ".html");
    if (!file || file.endsWith(".js") || !fs.existsSync(file)) return route.fulfill({ status: 404, body: "" });
    const type = file.endsWith(".css") ? "text/css" : file.endsWith(".png") ? "image/png" : "text/html";
    return route.fulfill({ status: 200, contentType: type, body: fs.readFileSync(file) });
  });
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const pages = [["/dashboard", "Project dashboard"], ["/import", "Import parts"], ["/parts", "Part"]];
  for (const width of [1366, 1920]) {
    await page.setViewportSize({ width, height: 800 });
    for (const [url, title] of pages) {
      await page.goto("http://dtc.test" + url);
      const h1 = await page.$$eval("main h1", (hs) => hs.map((h) => ({ text: h.textContent.trim(), w: h.offsetWidth, inBar: !!h.closest(".head-bar") })));
      if (h1.length !== 1 || h1[0].text !== title || !h1[0].w || !h1[0].inBar) fail(`${url} @${width}: heading ${JSON.stringify(h1)}`);
      if (await page.$("main .section-head, main .kicker")) fail(`${url} @${width}: the old big title block is still there`);
      // rows of controls in the bar: distinct tops of its direct items
      const rows = await page.$eval(".head-bar", (bar) => {
        const tops = [];
        for (const row of bar.querySelectorAll(".frow")) for (const el of row.children) if (el.offsetWidth) tops.push(el.getBoundingClientRect().top);
        tops.sort((a, b) => a - b);
        const lines = tops.filter((t, i) => i === 0 || t - tops[i - 1] > 12).length;   // items within 12px are one line
        return { lines, height: bar.getBoundingClientRect().height, headH: bar.closest("section").getBoundingClientRect().height };
      });
      const max = url === "/import" && width >= 1366 ? 1 : 2;
      if (rows.lines > max) fail(`${url} @${width}: ${rows.lines} lines (max ${max})`);
      if (rows.headH > 130) fail(`${url} @${width}: head is ${rows.headH}px high`);
    }
  }
  await browser.close();
  if (!process.exitCode) console.log("OK");
})();
