// Parts list in a real browser: a refused delete on the last row says why on the screen; the page says "Deleting" while the
// backup runs; an admin ticks several parts, types the password once (a wrong one deletes nothing) and they are gone.
// Usage: node parts_delete_check.js <base> <password> <folder for pictures>
const { chromium } = require("playwright");
const [base, pw, dir] = process.argv.slice(2);
const fails = [];
const check = (ok, what) => { if (!ok) fails.push(what); else console.log("ok   " + what); };

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1500, height: 800 } });
  let asked = "";
  page.on("pageerror", (e) => fails.push("page error: " + e));
  let typed = "wrong";
  page.on("dialog", (d) => { asked = d.message(); return typed == null ? d.dismiss() : d.accept(typed); });
  await page.goto(base + "/login");
  await page.fill("input[name=username]", "admin");
  await page.fill("input[name=password]", pw);
  await Promise.all([page.waitForURL((u) => !String(u).includes("/login")), page.click("#loginForm button[type=submit]")]);
  await page.goto(base + "/parts");
  await page.waitForSelector("[data-pick]");
  const rows = () => page.$$eval("tr[data-id]", (r) => r.length);
  const note = () => page.$eval("#deleteNote", (e) => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return { text: e.querySelector("span").textContent, seen: !e.hidden && r.top >= 0 && r.bottom <= innerHeight, bg: s.backgroundColor, ink: s.color };
  });
  const says = (t) => page.waitForFunction((x) => document.querySelector("#deleteNote span")?.textContent.includes(x), t, { timeout: 60000 });
  const last = () => page.locator("button[data-del]").last();
  check((await rows()) === 30, "30 parts in the list");

  // the whole table fits its frame, the Delete button is not cut off (owner's picture, 27 Dec 2026)
  for (const w of [1280, 1366, 1640, 1920]) {
    await page.setViewportSize({ width: w, height: 800 });
    const t = await page.$eval(".table-wrap", (e) => [e.scrollWidth, e.clientWidth]);
    check(t[0] <= t[1], `the list fits at ${w} (${t})`);
  }
  await page.setViewportSize({ width: 1500, height: 800 });

  await last().scrollIntoViewIfNeeded();
  await last().click();
  await says("NOT deleted");
  const n = await note();
  check(n.seen && n.text.includes("type its code"), "a refused delete on the last row says why, on the screen");
  check(n.bg === "rgb(55, 65, 81)" && n.ink === "rgb(255, 255, 255)", "dark grey with white text");
  check(asked.includes("NO backup"), "the box says that no backup is made for an admin");
  typed = null;
  await last().click();
  await says("box was closed");
  check((await rows()) === 30, "Cancel deletes nothing and says so");

  // one part with its code: the page says at once that it works on it
  typed = await last().getAttribute("data-code");
  await page.route("**/api/parts/*?confirm=*", async (r) => { await new Promise((k) => setTimeout(k, 1500)); await r.continue(); });
  await last().click();
  await says("Deleting ");
  check((await last().textContent()) === "Deleting…", "the button says Deleting…");
  await says("whole history deleted");
  await page.waitForFunction(() => document.querySelectorAll("tr[data-id]").length === 29);
  check(true, "the part is gone");

  // several parts with the admin password
  const url = page.url();
  for (const i of [2, 3, 4]) await page.locator("[data-pick]").nth(i).click();
  check((await page.textContent("#pickBar span")) === "3 part(s) selected", "3 parts selected");
  await page.screenshot({ path: dir + "/selected.png" });
  await page.click("#pickDelete");
  await page.fill("dialog input[type=password]", "wrong password");
  await page.click("dialog [type=submit]");
  await page.waitForFunction(() => document.querySelector("dialog .say").textContent.includes("Wrong admin password"));
  check((await rows()) === 29, "a wrong password deletes nothing");
  await page.fill("dialog input[type=password]", pw);
  await page.screenshot({ path: dir + "/password.png" });
  await page.click("dialog [type=submit]");
  await says("3 part(s) and their whole history deleted");
  await page.waitForFunction(() => document.querySelectorAll("tr[data-id]").length === 26);
  check((await page.$$("dialog.delete-ask")).length === 0 && !(await page.isVisible("#pickBar")), "the box and the selection are closed");
  check(page.url() === url && page.context().pages().length === 1, "ticking did not open a part");
  await page.screenshot({ path: dir + "/done.png" });
  await page.click("#pickAll");
  check((await page.textContent("#pickBar span")) === "26 part(s) selected", "select all");
  await page.click("#pickClear");
  check(!(await page.isVisible("#pickBar")) && (await page.$$("[data-pick]:checked")).length === 0, "clear");
  await browser.close();
  if (fails.length) { console.log("FAIL " + fails.join(" | ")); process.exit(1); }
  console.log("OK");
})().catch((e) => { console.error(e); process.exit(1); });
