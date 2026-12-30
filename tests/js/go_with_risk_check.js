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
  await p.waitForSelector('[data-decide="sim2"] [data-decide-risk]', { timeout: 60000 });
  await p.click("[data-decide-risk]");
  must(/Write the reason/.test(await p.innerText('[data-decide="sim2"]')), "a reason is needed");
  await p.fill("[data-decide-why]", "weld line is on the hidden side");
  await shot("sim2");
  await p.click("[data-decide-risk]");
  await p.waitForFunction(() => /Saved/.test(document.querySelector('[data-decide="sim2"] b')?.textContent || ""), null, { timeout: 60000 });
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
