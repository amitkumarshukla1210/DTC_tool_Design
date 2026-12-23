// R6-4a browser check: the owner limits a project on the dashboard (Access), picks one person with View;
// a person not picked does not find it; the View person finds it and cannot change the access.
// Usage: node project_access_check.js <base> <projectId> <projectCode> <password>
const { chromium } = require("playwright");
const [base, pid, code, pw] = process.argv.slice(2);
const fails = [];
const check = (ok, what) => { if (!ok) fails.push(what); else console.log("ok   " + what); };

async function as(browser, user) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text()); });
  const t0 = Date.now();
  page.on("response", (r) => { if (r.url().includes("/api/")) console.log(`     ${((Date.now() - t0) / 1000).toFixed(1)}s ${r.request().method()} ${r.url().replace(base, "")} -> ${r.status()}`); });
  await page.goto(base + "/login");
  await page.fill("input[name=username]", user);
  await page.fill("input[name=password]", pw);
  await Promise.all([page.waitForURL((u) => !String(u).includes("/login")), page.click("#loginForm button[type=submit]")]);
  return { ctx, page, errors };
}

async function options(page) {
  await page.waitForSelector("#project option", { state: "attached", timeout: 30000 }).catch(() => {});
  return page.$$eval("#project option", (os) => os.map((o) => o.textContent));
}

(async () => {
  const browser = await chromium.launch();
  // 1. owner: Access -> Limited + vwb View -> Save
  let s = await as(browser, "ownb");
  await s.page.goto(`${base}/dashboard?project=${pid}`);
  await s.page.waitForSelector("#projectAccess:not([hidden])");
  await s.page.click("#projectAccess");
  await s.page.waitForSelector("#accessDialog[open] select[data-level]");
  check(await s.page.isVisible("#accessSave"), "owner sees Save access");
  await s.page.check("#accessLimited");
  const rows = await s.page.$$eval("#accessPeople tr[data-user]", (trs) => trs.map((t) => [t.dataset.user, t.cells[0].textContent.trim()]));
  const vw = rows.find((r) => r[1].startsWith("vwb"));
  check(!!vw, "the people list holds vwb");
  await s.page.selectOption(`select[data-level="${vw[0]}"]`, "view");
  await s.page.click("#accessSave");
  await s.page.waitForFunction(() => !document.querySelector("#accessDialog").open, null, { timeout: 20000 }).catch(async () => {
    throw new Error("Access dialog stayed open: " + (await s.page.textContent("#accessStatus")) + " errors: " + s.errors.join(" | "));
  });
  await s.page.waitForFunction(() => document.querySelector("#status")?.textContent.includes("Project access saved"));
  const own = await options(s.page);
  check(own.some((o) => o.includes(code) && o.includes("limited")), "owner: project shown as limited");
  check(!s.errors.length, "owner: no page errors " + s.errors.join(" | "));
  await s.ctx.close();

  // 2. not picked: not in the dashboard list, part page refused
  s = await as(browser, "othb");
  await s.page.goto(`${base}/dashboard`);
  const oth = await options(s.page);
  check(!oth.some((o) => o.includes(code)), "not picked: project not in the dashboard list");
  const st = await s.page.evaluate(async (u) => (await fetch(u)).status, `${base}/api/projects/${pid}`);
  check(st === 403, "not picked: project refused (403), got " + st);
  await s.ctx.close();

  // 3. View person: sees it, the Access box is read-only
  s = await as(browser, "vwb");
  await s.page.goto(`${base}/dashboard?project=${pid}`);
  const v = await options(s.page);
  check(v.some((o) => o.includes(code)), "View person: project in the list");
  await s.page.waitForSelector("#projectAccess:not([hidden])");
  await s.page.click("#projectAccess");
  await s.page.waitForSelector("#accessDialog[open]");
  check(!(await s.page.isVisible("#accessSave")), "View person: no Save access button");
  check(await s.page.isDisabled("#accessLimited"), "View person: Limited box locked");
  const txt = await s.page.textContent("#accessPeople");
  check(txt.includes("vwb") && txt.includes("View"), "View person: sees who is picked");
  check(!s.errors.length, "View person: no page errors " + s.errors.join(" | "));
  await s.ctx.close();

  await browser.close();
  if (fails.length) { console.log("FAIL " + fails.join("\nFAIL ")); process.exit(1); }
  console.log("OK");
})().catch((e) => { console.log("FAIL " + e); process.exit(1); });
