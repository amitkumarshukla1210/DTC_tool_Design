// Browser check of the table headings (run by tests/test_table_header_align.py), Amit 1 Jan 2027: every heading of the
// parts list sits on one level, centred, with its ▾ beside it (not under it); long headings go on two lines.
// The headings come from frontend/parts.js itself and the page uses the real CSS files of parts.html.
// Each width opens a new page (no state kept from an earlier check) and every box is measured fresh in one go.
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const FRONT = path.resolve(__dirname, "../../frontend");
const CSS = [path.resolve(__dirname, "../../theme/dtc-theme.css"), ...["style.css", "rates.css", "register.css"].map((f) => path.join(FRONT, f))];
const LONG = ["Volume (cm³)", "Net RM cost (INR)", "Tool cost (INR)"];
const shot = process.argv[2] || "";

// the real header of the parts list (admin view, Delete allowed), taken from parts.js
function partsHead() {
  const src = fs.readFileSync(path.join(FRONT, "parts.js"), "utf8");
  const a = src.indexOf('$("table").innerHTML = `<thead>') + '$("table").innerHTML = `'.length;
  const b = src.indexOf("</tr></thead>", a) + "</tr></thead>".length;
  if (a < 30) throw new Error("parts list header not found in parts.js");
  return new Function("isAdmin", "canDelete", "return `" + src.slice(a, b) + "`;")(true, true);
}

const row = (i) => `<tr><td class="pick"><input type="checkbox"></td><td><span class="thumb"></span></td><td><b>DEMO-${i}</b></td>
  <td>Demo part ${i}</td><td class="at-rev">A</td><td>PRJ-0${i}</td><td>Plastic injection moulding</td><td>PC (polycarbonate)</td>
  <td><span class="at-group">Plastic</span>Input data - Rev A</td><td>Make (cost it)</td><td class="num calc">48.85</td><td class="num">—</td>
  <td class="num">—</td><td>STEP</td><td><select data-month><option>Dec 2026</option></select></td><td><button class="btn">Delete</button></td></tr>`;

async function measure(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: 700 } });
  await page.setContent(`<html><body><main style="padding:0 24px">
    <div class="table-wrap" style="max-height:none"><table class="cost-table parts-list" id="table">${partsHead()}<tbody>${[1, 2, 3].map(row).join("")}</tbody></table></div>
    <div class="table-wrap"><table class="cost-table" id="plain"><thead><tr><th>Ver</th><th>Rev</th><th>Country</th><th class="num">Net RM cost</th><th>By / when</th></tr></thead>
    <tbody><tr><td>1</td><td>A</td><td>India</td><td class="num">12.5</td><td>demo</td></tr></tbody></table></div></main></body></html>`);
  for (const c of CSS) await page.addStyleTag({ path: c });
  await page.addScriptTag({ path: path.join(FRONT, "table-filter.js") });
  await page.waitForFunction(() => document.querySelectorAll("#table th .tf-btn").length >= 14 && document.querySelectorAll("#plain th .tf-btn").length === 5);
  await page.evaluate(() => document.fonts.ready);
  const boxes = await page.evaluate(() => {
    const out = {};
    for (const id of ["table", "plain"]) {
      out[id] = [...document.querySelectorAll(`#${id} thead th`)].filter((th) => th.querySelector(".tf-btn")).map((th) => {
        const r = (el) => { const b = el.getBoundingClientRect(); return { top: b.top, bottom: b.bottom, left: b.left, right: b.right, h: b.height }; };
        const label = th.querySelector(".tf-label") || th;
        const range = document.createRange();
        range.selectNodeContents(label);
        const lines = new Set([...range.getClientRects()].filter((x) => x.width > 0).map((x) => Math.round(x.top))).size;
        return { name: th.dataset.tfLabel, th: r(th), label: r(label), btn: r(th.querySelector(".tf-btn")), lines };
      });
    }
    return out;
  });
  if (shot) await page.screenshot({ path: shot.replace(".png", `-${width}.png`), clip: { x: 0, y: 0, width, height: 160 } });
  await page.close();
  return boxes;
}

(async () => {
  const browser = await chromium.launch();
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const mid = (b) => (b.top + b.bottom) / 2;
  for (const width of [1366, 1920]) {
    const all = await measure(browser, width);
    for (const [id, heads] of Object.entries(all)) {
      if (!heads.length) fail(`${width}px ${id}: no headings with a filter`);
      const mids = heads.map((h) => mid(h.label));
      if (Math.max(...mids) - Math.min(...mids) > 1.5) fail(`${width}px ${id}: headings not on one level ` + JSON.stringify(heads.map((h) => [h.name, mid(h.label).toFixed(1)])));
      for (const h of heads) {
        const at = `${width}px ${id} "${h.name}"`;
        if (Math.abs(mid(h.label) - mid(h.th)) > 1.5) fail(`${at}: text not centred in the header (${mid(h.label).toFixed(1)} vs ${mid(h.th).toFixed(1)})`);
        if (Math.abs(mid(h.btn) - mid(h.label)) > 1.5) fail(`${at}: ▾ not level with the text`);
        if (h.btn.left < h.label.right - 1 || h.btn.top >= h.label.bottom) fail(`${at}: ▾ is not beside the text`);
        if (id === "table" && LONG.includes(h.name) && h.lines !== 2) fail(`${at}: long heading should be on 2 lines, has ${h.lines}`);
        if (h.lines > 2) fail(`${at}: ${h.lines} lines`);
        if (width === 1920 && !(id === "table" && LONG.includes(h.name)) && h.lines !== 1) fail(`${at}: short heading should be on 1 line, has ${h.lines}`);
      }
    }
    if (!all.table.some((h) => h.name === "Rev") || !all.table.some((h) => h.name === "Action")) fail(`${width}px: parts list headings not read from parts.js`);
  }
  await browser.close();
  if (!process.exitCode) console.log("OK");
})();
