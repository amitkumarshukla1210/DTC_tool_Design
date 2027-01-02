// The way out of "I am stuck" (30 Dec 2026): FEA page -> names Simulation 2; Simulation 2 page -> Go with risk; Files -> all green.
const { chromium } = require("playwright");
const [url, id, shots] = process.argv.slice(2);
const must = (ok, text) => { if (!ok) { console.log("FAILED: " + text); process.exit(1); } };
(async () => {
  const b = await chromium.launch(), p = await b.newPage({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 1 });
  const errors = [], shot = (n) => (shots ? p.screenshot({ path: `${shots}/${n}.png` }) : null);
  p.on("pageerror", (e) => errors.push(e.message));
  await p.goto(`${url}/part?id=${id}&tab=files`);
  await p.waitForSelector("#ofBox .of-card", { timeout: 60000 });
  must(/waiting for your decision/.test(await p.innerText("#ofBox")), "the card says it waits for a decision");
  await shot("files_before");
  await p.click('.pp-step[data-ptab="fea"]');
  await p.waitForFunction(() => /Simulation 2/.test(document.querySelector("#feOther")?.textContent || ""), null, { timeout: 60000 });
  must(!/output are open/.test(await p.innerText("#feBox")), "the FEA page does not say the outputs are open");
  await shot("fea");
  await p.click('.pp-step[data-ptab="sim2"]');
  // owner, 2 Jan 2027: the decision is the table of box 4 (a dropdown per row, the reason optional)
  const t4 = '.sb-flow[data-sb="sim2"] .sb-box[data-box="4"]';
  await p.waitForSelector(`${t4} tr[data-sb-key]`, { timeout: 60000 });
  await p.click(`${t4} [data-sb-all="risk"]`);
  await p.fill(`${t4} tr[data-sb-key] [data-sb-reason]`, "weld line is on the hidden side");
  await shot("sim2");
  await p.click(`${t4} [data-sb-apply]`);
  await p.waitForFunction((s) => /is done/.test(document.querySelector(s)?.textContent || ""), t4, { timeout: 60000 });
  must(/Risk accepted/.test(await p.innerText('.pp-step[data-ptab="sim2"]')), "the step on the left says Risk accepted");
  await shot("sim2_saved");
  await p.goto(`${url}/part?id=${id}&tab=files`);                       // as after coming back to the page
  await p.waitForSelector("#ofMake:enabled", { timeout: 60000 });
  await p.click("#ofMake");
  await p.waitForFunction(() => { const c = [...document.querySelectorAll("#ofBox .of-card")]; return c.length === 2 && c.every((x) => x.classList.contains("ok")); }, null, { timeout: 90000 });
  await shot("files_after");
  must(!errors.length, errors.join("; "));
  await b.close();
  console.log("OK");
})().catch((e) => { console.log("FAILED: " + e.message); process.exit(1); });
