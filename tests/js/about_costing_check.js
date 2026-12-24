// Admin -> Backups & update -> About shows where the costing data is (file or PostgreSQL), never the password.
// Usage: node about_costing_check.js <base> <password> <expected start: "SQLite file" | "PostgreSQL">
const { chromium } = require("playwright");
const [base, pw, want] = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto(base + "/login");
  await page.fill("input[name=username]", "admin");
  await page.fill("input[name=password]", pw);
  await Promise.all([page.waitForURL((u) => !String(u).includes("/login")), page.click("#loginForm button[type=submit]")]);
  await page.goto(base + "/admin?tab=backups");
  await page.click('[data-tab="backups"]');
  // the row whose label (first cell) is exactly the name: the Version row can hold the same words in its commit text
  const value = (label) => page.evaluate((l) => {
    const tr = [...document.querySelectorAll("#about tr")].find((r) => r.cells[0] && r.cells[0].textContent.trim() === l);
    return tr ? tr.cells[1].textContent.trim() : null;
  }, label);
  await page.waitForFunction(() => [...document.querySelectorAll("#about tr")].some((r) => r.cells[0]?.textContent.trim() === "Costing database"),
    null, { timeout: 30000 });
  const text = await value("Costing database");
  const projects = await value("Projects database");
  console.log(`Costing database: ${text} | Projects database: ${projects}`);
  const bad = [];
  if (!text.startsWith(want)) bad.push(`costing line does not start with ${want}`);
  if (/:[^:@*\s]+@/.test(text) && !/:\*+@/.test(text)) bad.push("a password is shown");
  if (!projects) bad.push("projects database line empty");
  await browser.close();
  console.log(bad.length ? "FAIL " + bad.join("; ") : "OK");
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.log("FAIL " + e); process.exit(1); });
