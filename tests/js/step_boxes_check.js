// Owner's rules of 2 Jan 2027 in the browser (tests/test_step_boxes_page.py):
//   rule 1  Simulation 1 waits (greyed, not started) until the Design analysis is decided
//   rule 2  Design analysis decision card; Simulation 1 in 4 numbered boxes with the decision table (a dropdown per row, optional
//           reason, Apply); OK / Go with risk on every row = done, tick on the left, PDF and video buttons
//   rule 3  the Files tab has the Simulation 1 report at once, without an output pack
const { chromium } = require("playwright");
const [url, id, shots] = process.argv.slice(2);
const must = (ok, text) => { if (!ok) { console.log("FAILED: " + text); process.exit(1); } };
(async () => {
  const b = await chromium.launch(), p = await b.newPage({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 1 });
  const errors = [], shot = (n) => (shots ? p.screenshot({ path: `${shots}/${n}.png`, fullPage: true }) : null);
  p.on("pageerror", (e) => errors.push(e.message));
  await p.goto(`${url}/part?id=${id}&tab=analysis`);
  await p.waitForSelector('[data-sb-card="analysis"] [data-sb-table]', { timeout: 120000 });
  await p.click('.pp-step[data-ptab="sim"]');
  await p.waitForSelector('.sb-flow[data-sb="sim"] [data-sb-wait]', { timeout: 60000 });
  must(/Waits for Design analysis decision/.test(await p.innerText('.sb-flow[data-sb="sim"] [data-sb-wait]')), "Simulation 1 says what it waits for");
  must(await p.isDisabled("#simRun"), "Analyse is greyed while it waits");
  must((await p.innerHTML("#simOut")).trim() === "", "Simulation 1 did not start by itself");
  await shot("1_sim1_waits");
  await p.click('.pp-step[data-ptab="analysis"]');
  await p.click('[data-sb-card="analysis"] [data-sb-all="ok"]');
  await p.click('[data-sb-card="analysis"] [data-sb-apply]');
  await p.waitForFunction(() => /is done/.test(document.querySelector('[data-sb-card="analysis"]')?.textContent || ""), null, { timeout: 60000 });
  await shot("2_analysis_decided");
  await p.click('.pp-step[data-ptab="sim"]');
  await p.waitForFunction(() => !document.querySelector('.sb-flow[data-sb="sim"] [data-sb-wait]') && document.getElementById("simOut")?.children.length, null, { timeout: 120000 });
  const titles = await p.$$eval('.sb-flow[data-sb="sim"] .sb-title', (x) => x.map((e) => e.textContent).join("|"));
  must(titles === "Mould concept|Simulation & analysis|Simulation result|Decision", titles);
  const box = (n) => `.sb-flow[data-sb="sim"] .sb-box[data-box="${n}"]`;
  must(await p.$eval(box(2), (el) => el.contains(document.getElementById("simRun"))), "Analyse in box 2");
  must(await p.$eval(box(3), (el) => el.contains(document.getElementById("simOut"))), "result in box 3");
  await p.waitForSelector(`${box(4)} tr[data-sb-key]`, { timeout: 60000 });
  await shot("3_sim1_boxes");
  await p.click(`${box(4)} [data-sb-apply]`);
  must(/Pick a decision/.test(await p.innerText(`${box(4)} [data-sb-msg]`)), "a row without a choice is refused");
  const n = (await p.$$(`${box(4)} tr[data-sb-key] select`)).length;
  for (let i = 0; i < n; i++) await p.selectOption(`${box(4)} tr[data-sb-key]:nth-child(${i + 1}) select`, i === 0 ? "risk" : "ok");
  await p.click(`${box(4)} [data-sb-apply]`);
  await p.waitForFunction((s) => /is done/.test(document.querySelector(s)?.textContent || ""), box(4), { timeout: 60000 });
  must(await p.$(`${box(4)} a[href$="/simulation/report.pdf"]`), "PDF button when done");
  must(await p.$(`${box(4)} a[href$="/simulation/video"]`), "video button when done");
  await p.waitForFunction(() => ["done", "risk"].includes(document.querySelector('.pp-step[data-ptab="sim"]')?.dataset.look), null, { timeout: 60000 });
  await shot("4_sim1_done");
  await p.click('.pp-step[data-ptab="files"]');
  await p.waitForSelector("#ofBox .of-card", { timeout: 60000 });
  const rep = await p.$$eval("#ofBox .of-card", (c) => (c.find((x) => /Simulation report \(PDF\)/.test(x.textContent)) || {}).outerHTML || "");
  must(/of-card ok/.test(rep) && /from Simulation 1/.test(rep), "the Simulation 1 report is ready from its step");
  await shot("5_files");
  must(!errors.length, errors.join("; "));
  await b.close();
  console.log("OK");
})().catch((e) => { console.log("FAILED: " + e.message); process.exit(1); });
