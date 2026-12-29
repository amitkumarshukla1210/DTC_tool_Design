// Browser check run by tests/test_cooling_design.py. node cooling_check.js <base url> <mould part>
const { chromium } = require("playwright");
(async () => {
  const [base, pid] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shot = (n, o) => (process.env.SHOTS ? (o || page).screenshot({ path: `${process.env.SHOTS}/${n}.png` }) : null);
  const cost = async () => { const d = await (await page.request.get(`${base}/api/parts/${pid}`)).json(); return [d.tool_cost_inr, d.piece_cost_inr]; };
  const was = await cost();
  await page.goto(`${base}/part?id=${pid}&tab=design`);
  // on by default: worked out by itself, with progress and Cancel
  await page.waitForSelector('#clBox [data-cla="cancel"]', { timeout: 60000 });
  await page.waitForSelector('#clBox [data-cla="use"]', { timeout: 90000 });
  if (JSON.stringify(await cost()) !== JSON.stringify(was)) fail("the cost changed without the button");
  const text = await page.$eval("#clBox", (e) => e.innerText);
  for (const t of ["Not in the cost", "Comparison", "Circuits", "Clash check", "not checked", "How the lines are made", "does not replace a Moldflow"]) if (!text.includes(t)) fail("missing: " + t);
  await shot("cooling_1", await page.$("#clBox"));
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  if (wide > 1) fail(`the page is ${wide} px too wide`);
  const align = await page.$$eval("#clBox h3, #clBox h4", (l) => l.map((e) => getComputedStyle(e).textAlign));
  if (align.some((a) => !["left", "start"].includes(a))) fail("headings are not left aligned");
  const colours = await page.$$eval("#clBox *", (l) => [...new Set(l.flatMap((e) => { const c = getComputedStyle(e); return [c.color, c.backgroundColor]; }))]);
  const red = colours.filter((c) => { const [r, g, b, a = 1] = c.match(/[\d.]+/g).map(Number); return a && r > 170 && g < 90 && b < 90; });
  if (red.length) fail("red: " + red);
  // a very low flow: the circuit fails, the button is off
  await page.click("#clForm summary");
  await page.fill('[data-cl="core.flow_l_min"]', "0.3");
  await page.click('#clBox [data-cla="run"]');
  await page.waitForSelector("#clBox .cl-fail", { timeout: 90000 });
  if (!(await page.isDisabled('[data-cla="use"]'))) fail("a failed design can be used");
  await shot("cooling_2", await page.$("#clBox"));
  if (!(await page.$("#clForm[open]"))) await page.click("#clForm summary");
  await page.click('#clBox [data-cla="reset"]');
  await page.waitForSelector('[data-cla="use"]:not([disabled])', { timeout: 90000 });
  // use it: the cost changes; take it out: the old cost
  await page.click('[data-cla="use"]');
  await page.waitForSelector('#clBox [data-cla="undo"]', { timeout: 90000 });
  const now = await cost();
  if (!(now[0] > was[0])) fail("the mould cost did not change after Use: " + now);
  await page.click('#clBox [data-cla="undo"]');
  await page.waitForFunction(() => document.querySelector('#clBox [data-cla="use"]') && !document.querySelector('#clBox [data-cla="undo"]'), null, { timeout: 90000 });
  const back = await cost();
  if (back.some((v, i) => Math.abs(v - was[i]) > 1e-9 * v)) fail(`the old cost is not back: ${back}, was ${was}`);
  // 3D view: the core side can be hidden
  const v = await browser.newPage({ viewport: { width: 1300, height: 850 } });
  v.on("pageerror", (e) => errors.push(e.message));
  await v.goto(`${base}/api/parts/${pid}/cooling/view.html`);
  const count = () => v.evaluate(() => { draw(false); const g = cv.getContext("webgl"), p = new Uint8Array(cv.width * cv.height * 4); g.readPixels(0, 0, cv.width, cv.height, g.RGBA, g.UNSIGNED_BYTE, p); let n = 0, m = 0;
    for (let i = 0; i < p.length; i += 4) { if (p[i + 1] > p[i] * 1.8 && p[i + 1] > p[i + 2]) n++; if (p[i + 2] > p[i] * 2 && p[i + 2] > p[i + 1] * 1.5) m++; } return [n, m]; });
  const [green, blue] = await count();
  await shot("cooling_3d", v);
  await v.uncheck('[data-g="Core side"]');
  const [g2, b2] = await count();
  if (!(green > 500 && blue > 300 && g2 < green / 10 && b2 > 300)) fail(`3D show / hide: core ${green} -> ${g2}, cavity ${blue} -> ${b2} pixels`);
  if (errors.length) fail("page errors: " + errors.join(" | "));
  await browser.close();
  console.log(process.exitCode ? "NOT OK" : "OK");
})().catch((e) => { console.log("FAIL " + e.message); process.exit(1); });
