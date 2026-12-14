// Browser check of frontend/table-filter.js (run by tests/test_table_filter_apply.py): the column dropdown takes several
// values, Select all / Clear all only change the ticks, and the table changes only on Apply (or Enter); Cancel changes nothing.
const { chromium } = require("playwright");
const path = require("path");
(async () => {
  const js = path.resolve(__dirname, "../../frontend/table-filter.js");
  const css = path.resolve(__dirname, "../../frontend/style.css");
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const rows = [["P-001", "Injection moulding", "Uploaded"], ["P-002", "Die casting", "Uploaded"], ["P-003", "Sheet metal", "Costed"],
    ["P-004", "Injection moulding", "Costed"], ["P-005", "EPS moulding", "Uploaded"]];
  await page.setContent(`<html><body><div class="table-wrap"><table id="parts" class="cost-table">
    <thead><tr><th>Part code</th><th>Process</th><th>Status</th></tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div></body></html>`);
  await page.addStyleTag({ path: css });
  await page.addScriptTag({ path: js });
  await page.waitForSelector("th .tf-btn");
  const fail = (m) => { console.log("FAIL " + m); process.exitCode = 1; };
  const shown = () => page.$$eval("#parts tbody tr", (trs) => trs.filter((t) => !t.classList.contains("tf-hidden")).map((t) => t.cells[0].textContent));
  const open = async (col) => { await page.click(`#parts th:nth-child(${col}) .tf-btn`); await page.waitForSelector(".tf-pop"); };
  const tick = (v, on) => page.setChecked(`.tf-pop .tf-list input[value="${v}"]`, on);

  // 1. several values, nothing changes before Apply
  await open(2);
  for (const b of ["Select all", "Clear all", "Cancel", "Apply"]) if (!(await page.isVisible(`.tf-pop button:has-text("${b}")`))) fail(`no ${b} button`);
  await page.click('.tf-pop button:has-text("Clear all")');
  if (!(await page.isDisabled(".tf-pop .tf-apply"))) fail("Apply must be off when nothing is ticked");
  if ((await shown()).length !== 5) fail("Clear all changed the table before Apply");
  await tick("Injection moulding", true);
  await tick("Sheet metal", true);
  if ((await shown()).length !== 5) fail("ticking changed the table before Apply");
  await page.click(".tf-pop .tf-apply");
  let v = await shown();
  if (JSON.stringify(v) !== JSON.stringify(["P-001", "P-003", "P-004"])) fail("multi-select Apply → " + JSON.stringify(v));
  if (await page.$(".tf-pop")) fail("popup still open after Apply");
  if (!(await page.$("#parts th:nth-child(2) .tf-btn.on"))) fail("filtered column not marked");
  if (!/Filtered: 3 of 5 rows/.test(await page.textContent(".tf-bar"))) fail("filter bar text: " + (await page.textContent(".tf-bar")));

  // 2. the dropdown opens with the applied ticks; Cancel keeps the filter as it was
  await open(2);
  if (!(await page.isChecked('.tf-pop input[value="Sheet metal"]')) || (await page.isChecked('.tf-pop input[value="Die casting"]'))) fail("ticks not kept");
  await tick("Die casting", true);
  await page.click(".tf-pop .tf-cancel");
  if ((await shown()).length !== 3) fail("Cancel changed the table");

  // 3. a second column filter adds to the first
  await open(3);
  await page.click('.tf-pop button:has-text("Clear all")');
  await tick("Costed", true);
  await page.click(".tf-pop .tf-apply");
  v = await shown();
  if (JSON.stringify(v) !== JSON.stringify(["P-003", "P-004"])) fail("two columns → " + JSON.stringify(v));

  // 4. Select all + Apply shows every row of the column again
  await open(3);
  await page.click('.tf-pop button:has-text("Select all")');
  await page.click(".tf-pop .tf-apply");
  if ((await shown()).length !== 3) fail("Select all + Apply on Status → " + JSON.stringify(await shown()));

  // 5. search + Enter keeps the ticked values the search shows
  await page.click(".tf-bar .tf-clear");
  if ((await shown()).length !== 5) fail("Clear all filters did not show every row");
  await open(2);
  await page.fill(".tf-pop .tf-search", "mould");
  await page.press(".tf-pop .tf-search", "Enter");
  v = await shown();
  if (JSON.stringify(v) !== JSON.stringify(["P-001", "P-004", "P-005"])) fail("search + Enter → " + JSON.stringify(v));

  // 6. Esc closes without a change
  await open(2);
  await page.click('.tf-pop button:has-text("Select all")');
  await page.keyboard.press("Escape");
  if ((await shown()).length !== 3) fail("Esc changed the table");

  await browser.close();
  if (!process.exitCode) console.log("OK");
})();
