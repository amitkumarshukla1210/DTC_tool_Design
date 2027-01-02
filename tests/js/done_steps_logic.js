// Node check (no browser) run by tests/test_done_steps_colour.py: loads frontend/part-page.js on a small stand-in page, gives it the
// steps of a part as GET /api/parts/{id}/steps answers them, and reads the step list it draws. Owner, 1 Jan 2027: a done step
// (Pass, or Risk accepted) has its own colour and a tick; Watch, Fail and steps not run are not done.
// node done_steps_logic.js <path of part-page.js>
const fs = require("fs");
const vm = require("vm");
const file = process.argv[2];

const el = (id, extra = {}) => {
  const e = { id, children: [], hidden: false, dataset: {}, _html: "", classList: { contains: () => false }, textContent: "",
    querySelector: () => null, querySelectorAll: () => [], insertAdjacentHTML() {}, prepend() {}, appendChild(c) { this.children.push(c); }, closest: () => null, ...extra };
  Object.defineProperty(e, "innerHTML", { get() { return this._html; }, set(v) { this._html = v; if (id === "ppPanes") this.children = [...v.matchAll(/data-pane="(\w+)"/g)].map((m) => pane(m[1])); } });
  return e;
};
// a pane with something in it (the step has content on the page, so it is shown in the list)
const pane = (k) => el("pane-" + k, { dataset: { pane: k }, children: [{ classList: { contains: () => false }, textContent: "block", querySelector: () => null }] });
const ids = { ppPanes: el("ppPanes"), ppTabs: el("ppTabs") };
const document = { getElementById: (i) => ids[i] || null, querySelectorAll: () => [], querySelector: () => null, addEventListener() {} };
const window = { addEventListener() {}, scrollTo() {} };
const ctx = { window, document, location: { search: "?tab=input" }, history: { replaceState() {} }, URLSearchParams, console, part: { id: 7, revisions: [], current_revision_id: 1 } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(file, "utf8"), ctx, { filename: "part-page.js" });
const P = ctx.window.PartTabs;

const STEPS = ["design_analysis", "sim1", "tool_design", "sim2", "fea", "tool_bom", "tool_cost", "gross_weight"];
const TAB = { design_analysis: "analysis", sim1: "sim", tool_design: "design", sim2: "sim2", fea: "fea", tool_bom: "bom", tool_cost: "tool", gross_weight: "gross" };
const answer = (states) => ({
  part_id: 7, sets: [], runner: {}, gate: { blocked: [], risks: [], not_run: [], warnings: [], message: "" },
  steps: STEPS.map((k) => {
    const st = states[k] || "Not run", has = !["Not run", "N/A"].includes(st);
    return { step: k, label: k, state: st, now: "", check: ["sim1", "sim2", "fea"].includes(k), open_lines: [],
      latest: has ? { rev: 1, result: st, numbers: {} } : null, revisions: has ? [{ rev: 1, result: st, numbers: {} }, { rev: 0, result: "Fail", numbers: {} }] : [],
      risk: st === "Risk" ? { id: 1, step_rev: 1, reason: "r", accepted_by: "t", accepted_at: "2027-01-01T10:00:00" } : null };
  }),
});
// the buttons as drawn: tab -> { cls, look, tick, small }
const list = () => Object.fromEntries([...ids.ppTabs.innerHTML.matchAll(/<button[^>]*class="([^"]*)"[^>]*data-ptab="(\w+)"([^>]*)>([\s\S]*?)<\/button>/g)]
  .map(([, cls, tab, rest, body]) => [tab, { cls, look: (/data-look="(\w+)"/.exec(rest) || [])[1] || "", tick: body.includes("pp-tick"),
    small: (/<small>([\s\S]*?)<\/small>/.exec(body) || [])[1]?.replace(/<[^>]+>/g, "") || "" }]));

let bad = 0;
const check = (c, m) => { if (!c) { bad++; console.log("FAIL " + m); } else console.log("ok " + m); };


const cases = { design_analysis: "Pass", sim1: "Watch", tool_design: "Watch", sim2: "Risk", fea: "Fail", tool_bom: "Pass", tool_cost: "Out of date" };
P.steps(answer(cases));
let l = list();
const want = { Pass: ["done", true], Risk: ["risk", true], Watch: ["watch", false], Fail: ["fail", false], "Out of date": ["", false], "Not run": ["", false] };
for (const [k, st] of Object.entries({ ...cases, gross_weight: "Not run" })) {
  const b = l[TAB[k]];
  check(b, `${k} is in the list`);
  if (!b) continue;
  check(b.look === want[st][0], `${k} ${st}: look "${b.look}", wanted "${want[st][0]}"`);
  check(b.tick === want[st][1], `${k} ${st}: tick ${b.tick}`);
  check(want[st][0] ? b.cls.includes("st-" + want[st][0]) : !/st-/.test(b.cls), `${k} ${st}: class "${b.cls}"`);
}
check(/Rev\.01 · Risk accepted/.test(l.sim2.small), `Simulation 2 keeps its words: ${l.sim2.small}`);
check(/Rev\.01 · Pass/.test(l.analysis.small), `Design analysis keeps its words: ${l.analysis.small}`);
check(!l.input.look && !l.input.tick && l.input.cls.includes(" on"), "Input data: open, no state");

// he goes with the risk on the failed FEA: the FEA is done now
P.steps(answer({ ...cases, fea: "Risk" }));
l = list();
check(l.fea.look === "risk" && l.fea.tick, "FEA after going with the risk: done, with the tick");

// a done step that is open keeps its look and the open mark
P.open?.("analysis");
l = list();
check(l.analysis && l.analysis.cls.includes(" on") && l.analysis.look === "done" && l.analysis.tick, `open done step: "${l.analysis?.cls}"`);

// the look of every state, as the page maps it
check(["Pass", "Risk", "Watch", "Fail", "Out of date", "Not run", "N/A", undefined].map(P.look).join(",") === "done,risk,watch,fail,,,,", "state to look");

console.log(bad ? `${bad} failed` : "OK");
process.exitCode = bad ? 1 : 0;
