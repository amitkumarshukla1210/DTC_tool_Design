// Parts list and part page in a real browser: only the picture opens the part, the Month can be changed in both, a viewer cannot change it;
// Master data and Rates are in the menu of the admin only. Usage: node parts_month_check.js <base> <password> <folder for pictures>
const { chromium } = require("playwright");
const [base, pw, dir] = process.argv.slice(2);
const fails = [];
const check = (ok, what) => { if (!ok) fails.push(what); else console.log("ok   " + what); };

(async () => {
  const browser = await chromium.launch();
  const enter = async (user) => {
    const ctx = await browser.newContext({ viewport: { width: 1366, height: 800 } }), page = await ctx.newPage();
    page.on("pageerror", (e) => fails.push(user + " page error: " + e));
    await page.goto(base + "/login");
    await page.fill("input[name=username]", user);
    await page.fill("input[name=password]", pw);
    await Promise.all([page.waitForURL((u) => !String(u).includes("/login")), page.click("#loginForm button[type=submit]")]);
    await page.goto(base + "/parts");
    await page.waitForSelector("select[data-month]");
    await page.waitForSelector("header li.who");
    return page;
  };
  const menu = (page) => page.$$eval("header nav a", (a) => a.map((x) => x.getAttribute("href")));
  let page = await enter("admin");
  check((await menu(page)).includes("/master-data") && (await menu(page)).includes("/rates"), "admin: Master data and Rates in the menu");
  await page.waitForSelector("[data-pick]");
  check(await page.$eval("#table", (t) => { const h = [...t.querySelectorAll("th")], r = t.querySelector("tbody tr"), i = h.findIndex((x) => x.textContent.trim().startsWith("Month"));
    return h.length === r.children.length && !!r.children[i]?.querySelector("select[data-month]"); }), "Month column, every row as wide as the head");
  const fits = async () => page.$eval("#table", (t) => t.scrollWidth <= t.parentElement.clientWidth);
  for (const w of [1280, 1366, 1640, 1920]) { await page.setViewportSize({ width: w, height: 800 }); check(await fits(), "the list fits at " + w); }
  // a click on the row opens nothing, the picture opens the part page
  const ctx = page.context();
  await page.click("#table tbody tr td:nth-child(4)");
  await page.waitForTimeout(700);
  check(ctx.pages().length === 1, "a click on the row opens nothing");
  const first = page.locator("select[data-month]").first(), now = await first.inputValue(), opts = await first.locator("option").count();
  check(opts === 25, "two years of months");
  const other = await first.locator("option").nth(3).getAttribute("value");
  await first.selectOption(other);
  await page.waitForFunction(() => document.getElementById("status").textContent.startsWith("Costs worked out"), null, { timeout: 90000 });
  check((await page.locator("select[data-month]").first().inputValue()) === other, "the month is kept in the list");
  await page.screenshot({ path: dir + "/month_list.png" });
  const [part] = await Promise.all([ctx.waitForEvent("page"), page.locator("a.open-part").first().click()]);
  part.on("pageerror", (e) => fails.push("part page error: " + e));
  await part.waitForSelector("#ppMonth", { timeout: 90000 });
  check(part.url().includes("/part?id="), "the picture opens the part page");
  check((await part.$eval("#ppMonth", (s) => s.value)) === other, "the part page shows the same month");
  await part.selectOption("#ppMonth", now);
  await part.waitForFunction(() => document.getElementById("status").textContent.startsWith("Costs worked out"), null, { timeout: 90000 });
  check((await part.$eval("#ppMonth", (s) => s.value)) === now, "the month is kept on the part page");
  await part.screenshot({ path: dir + "/month_part.png" });
  await page.reload();
  await page.waitForSelector("select[data-month]");
  check((await page.locator("select[data-month]").first().inputValue()) === now, "the list shows the month chosen on the part page");
  await ctx.close();
  for (const [user, may] of [["engi", true], ["view", false]]) {
    page = await enter(user);
    const m = await menu(page);
    check(!m.some((x) => x.startsWith("/master-data") || x.startsWith("/rates")), user + ": no Master data, no Rates in the menu");
    await page.waitForTimeout(500);
    check((await page.locator("select[data-month]").first().isEnabled()) === may, user + ": may " + (may ? "" : "not ") + "change the month");
    await page.goto(base + "/master-data");
    check(page.url().endsWith("/dashboard"), user + ": the typed address goes to the dashboard");
    await page.goto(base + "/estimate");
    await page.waitForFunction(() => document.querySelectorAll("#material option").length > 1, null, { timeout: 20000 });
    check(true, user + ": the Estimate page still has its materials");
    await page.context().close();
  }
  // a slow start: who is logged in is known before the month data; nothing may break
  const slow = await browser.newContext(), late = await slow.newPage();
  late.on("pageerror", (e) => fails.push("slow start page error: " + e));
  await late.goto(base + "/login");
  await late.fill("input[name=username]", "admin");
  await late.fill("input[name=password]", pw);
  await Promise.all([late.waitForURL((u) => !String(u).includes("/login")), late.click("#loginForm button[type=submit]")]);
  const wait = (url, ms) => late.route(url, async (r) => { await new Promise((f) => setTimeout(f, ms)); await r.continue(); });
  await wait("**/api/auth/me", 1000);                  // after the first choices (register-meta), before the month
  await wait("**/api/rm/meta", 4000);
  await late.goto(base + "/parts");
  await late.waitForSelector("select[data-month]", { timeout: 20000 });
  check(true, "a slow start shows the list");
  await browser.close();
  console.log(fails.length ? "FAIL " + fails.join(" | ") : "OK");
  process.exit(fails.length ? 1 : 0);
})().catch((e) => { console.log("FAIL " + e + " | " + fails.join(" | ")); process.exit(1); });
