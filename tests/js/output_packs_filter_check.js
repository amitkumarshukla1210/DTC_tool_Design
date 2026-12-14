// Browser check (run by tests/test_page_heads.py): the Output packs table gets the Parts-style column filter, and a part
// with several revisions stays together: its later revision rows (empty Part cell) carry the part in data-tf-value.
const { chromium } = require("playwright");
const path = require("path");
(async () => {
  const front = path.resolve(__dirname, "../../frontend");
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  await page.setContent(`<html><body><div id="out"></div></body></html>`);
  await page.addScriptTag({ content: "window.DTC = { esc: (s) => String(s ?? '').replace(/[&<>\"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[c])) };" });
  await page.addScriptTag({ path: path.join(front, "output-pack.js") });
  await page.addStyleTag({ path: path.join(front, "style.css") });
  await page.addScriptTag({ path: path.join(front, "table-filter.js") });
  await page.evaluate(() => {
    const P = window.OutputPacks;
    const pk = (id, rev, status) => ({ id, rev, status, progress: status === "done" ? 100 : 40, created_at: "2026-12-14T10:00:00", created_by: "Amit",
      groups: {}, zip_file_id: status === "done" ? 9 : null, zip_size: 1000 });
    const cols = [{ key: "design", label: "Tool design" }];
    const body = P.rows(1, [pk(11, "R02", "running"), pk(10, "R01", "done")], cols, { partCell: "<b>AAA-1</b> · Bracket", partCode: "AAA-1 · Bracket", all: true })
      + P.rows(2, [pk(20, "R01", "done")], cols, { partCell: "<b>BBB-2</b> · Cover", partCode: "BBB-2 · Cover", all: true });
    document.getElementById("out").innerHTML = `<table class="cost-table pk-table" id="packsTable">${P.head(cols, true)}<tbody>${body}</tbody></table>`;
  });
  await page.waitForSelector("#packsTable th .tf-btn");
  const shown = () => page.$$eval("#packsTable tbody tr", (trs) => trs.filter((t) => !t.classList.contains("tf-hidden")).length);
  if ((await shown()) !== 3) fail("all 3 rows first");
  await page.click("#packsTable th:nth-child(1) .tf-btn");
  await page.waitForSelector(".tf-pop");
  const values = await page.$$eval(".tf-pop .tf-list input", (l) => l.map((i) => i.value));
  if (JSON.stringify(values.sort()) !== JSON.stringify(["AAA-1 · Bracket", "BBB-2 · Cover"])) fail("Part values: " + values.join(" | "));
  await page.click('.tf-pop button:has-text("Clear all")');
  await page.setChecked('.tf-pop .tf-list input[value="AAA-1 · Bracket"]', true);
  await page.click(".tf-pop .tf-apply");
  if ((await shown()) !== 2) fail("part AAA-1 must keep both revision rows, shown " + (await shown()));
  await page.click("#packsTable th:nth-child(4) .tf-btn");
  const words = await page.$$eval(".tf-pop .tf-list input", (l) => l.map((i) => i.value).sort());
  if (JSON.stringify(words) !== JSON.stringify(["Done", "Running"])) fail("Progress values: " + words.join(" | "));
  await browser.close();
  if (!process.exitCode) console.log("OK");
})();
