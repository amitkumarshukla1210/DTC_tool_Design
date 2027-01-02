// Part page (stage 71c): one part in its own browser tab, its blocks in the steps of the process flow. parts.js draws every block exactly as in the
// part panel (same forms, buttons, traces, downloads); each block carries data-tab and is moved here into its tab, so no
// output or feature is lost: a block without a tab lands in Input. Tabs with nothing for the part's process are hidden.
window.PartTabs = (function () {
  // owner's layout, 25 Dec 2026: the process flow on the left from top to bottom (the open step dark), the revisions of the open
  // step above its content (an earlier one = Obsolete, read only); below a line the files, revisions and history
  const SUB = {
    input: "Input data", analysis: "Design analysis", sim: "Simulation 1", strip: "Strip layout", stages: "Stage drawings", design: "Tool design", sim2: "Simulation 2",
    fea: "FEA analysis", tool: "Tool / mould cost", bom: "Tool BOM", gross: "Gross weight", costing: "Part costing", pack: "Output pack",
    joints: "Joints", line: "Line balancing", fixture: "Fixtures", files: "Files", revisions: "Revisions", history: "History",
  };
  const FLOW = ["input", "analysis", "sim", "strip", "stages", "design", "sim2", "fea", "bom", "tool", "gross", "costing", "pack"];
  const MORE = ["joints", "line", "fixture", "files", "revisions", "history"];
  const STEP = { analysis: "design_analysis", sim: "sim1", strip: "strip_layout", stages: "stage_drawings", design: "tool_design", sim2: "sim2", fea: "fea",
    tool: "tool_cost", bom: "tool_bom", gross: "gross_weight", costing: "part_cost" };
  const TABS = Object.entries(SUB);
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const inr = (v, d = 2) => (v == null ? "—" : `₹ ${Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d })}`);
  const lakh = (v) => (v == null ? "—" : v >= 1e5 ? `₹ ${(v / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 2 })} lakh` : inr(v, 0));
  let active = new URLSearchParams(location.search).get("tab") || "input";
  const key = (k) => (k === "simulation" ? "sim" : SUB[k] ? k : "input");
  active = key(active);
  let rev = null;               // part revision shown on Input data (null = current)
  let old = null;               // { key, rev } = an earlier revision of a step, shown read only
  let steps = null;             // the steps as they are now (GET /api/parts/{id}/steps, asked for by RevTab)
  let dirty = false;            // something typed since the part was drawn: it is never drawn again by itself

  function panes() {
    let box = $("ppPanes");
    if (!box.children.length) {
      box.innerHTML = TABS.map(([k]) => `<div class="pp-pane" data-pane="${k}" role="tabpanel" id="pane-${k}" hidden></div>`).join("");
    }
    return Object.fromEntries([...box.children].map((el) => [el.dataset.pane, el]));
  }

  // fresh = the part was drawn again (openPart): the old blocks go; else only blocks added since (tool design boxes) move
  function layout(fresh) {
    if (!$("ppPanes")) return;
    const ps = panes();
    if (fresh) { Object.values(ps).forEach((p) => { p.innerHTML = ""; }); dirty = false; old = null; rev = null; if (steps && steps.part_id !== part?.id) steps = null; revNote(); }
    const body = $("panelBody");
    for (const el of document.querySelectorAll("#panelBody [data-tab], #ppPanes [data-tab]")) {
      const want = ps[el.dataset.tab] ? el.dataset.tab : "input";
      if (el.closest(".pp-pane")?.dataset.pane !== want || el.parentElement === body) ps[want].appendChild(el);
    }
    for (const el of [...body.children]) ps.input.appendChild(el);       // anything without a tab: kept, in Input
    for (const el of document.querySelectorAll("#ppPanes details#tdBox, #ppPanes details.tool-bom-table")) el.open = true;
    window.PartExtra?.blocks(ps, part);
    extras(ps);
    tabs();
    header();
    if (fresh) start(active);       // the page opened (or the part was drawn again) on this tab: its kept results show
  }

  // what a tab shows before its blocks exist (FEA needs the tool design)
  function extras(ps) {
    if (!part || part.is_assembly) return;
    const hasTool = !!document.getElementById("tdRun");
    if (hasTool && !ps.fea.querySelector("#feBox") && !ps.fea.querySelector(".pp-wait")) {
      ps.fea.insertAdjacentHTML("afterbegin", `<div class="card pp-wait"><h3 class="block-title" style="margin-top:0">FEA analysis</h3>
        <p class="note">Die / mould stress and deflection (CalculiX) on the tool design. The tool design is made when you open this tab;
        the FEA block appears here when it is ready.</p></div>`);
    }
    ps.fea.querySelectorAll(".pp-wait").forEach((w) => { if (ps.fea.querySelector("#feBox")?.textContent.trim()) w.remove(); });   // never leave an empty card alone
  }

  const has = (pane) => [...pane.children].some((c) => !c.classList.contains("pp-wait") && (c.textContent.trim() || c.querySelector("img,table,form,button")));
  function tabs() {
    const ps = panes();
    noSim2(ps);
    ["sim", "sim2"].forEach((k) => {
      if (!window.StepBoxes) decide(k, ps[k]);          // with the step boxes the decision is the table of box 4
      window.NextRev?.draw(k, ps[k], stepOf(k));
    });
    if (window.StepBoxes && part && !part.is_assembly) {
      ["analysis", "sim", "design", "sim2", "fea"].forEach((k) => { if (has(ps[k]) || ps[k].querySelector(".sb-flow, [data-sb-card]")) window.StepBoxes.draw(k, ps[k], stepOf(k), blockedBy(k)); });
    }
    const ok = (k) => ["input", "bom", "files", "history"].includes(k) || (k === "revisions" && !part?.is_assembly) || has(ps[k]) || (k === "fea" && ps.fea.children.length);
    const shown = TABS.filter(([k]) => ok(k)).map(([k]) => k);
    if (!shown.includes(active)) active = "input";
    const btn = (k) => {
      const now = k === "sim2" && notNeeded() ? { name: "Not needed" } : current(k);
      const lk = look(now?.state);
      return `<button type="button" role="tab" class="pp-step${k === active ? " on" : ""}${lk ? ` st-${lk}` : ""}" aria-selected="${k === active}" aria-controls="pane-${k}" data-ptab="${k}"${lk ? ` data-look="${lk}"` : ""}${lk === "done" || lk === "risk" ? ' title="Done"' : ""}>
        <span>${esc(SUB[k])}${lk === "done" || lk === "risk" ? '<i class="pp-tick" aria-label="Done">✓</i>' : ""}</span>${now ? `<small>${esc(now.name)}${now.word ? ` · <em class="pp-word">${esc(now.word)}</em>` : ""}</small>` : ""}</button>`;
    };
    const more = MORE.filter((k) => shown.includes(k));
    $("ppTabs").innerHTML = FLOW.filter((k) => shown.includes(k)).map(btn).join("") + (more.length ? `<hr/>${more.map(btn).join("")}` : "");
    stepFilesBar();
    bar();
    Object.entries(ps).forEach(([k, el]) => { el.hidden = k !== active || !!old || (k === "input" && !!rev); });
    window.PartExtra?.show(active, part);
  }

  // Owner, 2 Jan 2027: "in process step, after done green tick, I should be able to [download] from there: all file, video, pdf, step
  // and cad file, excel which are applicable for the process step"; "inside in process tab. Example Sim 1 done (with risk or ok) after
  // that I should download the report". Only a ticked step gets them (GET /api/parts/{id}/step-files): in its box 4 for Simulation 1,
  // Simulation 2, FEA, Design analysis and Tool design (step-boxes.js), at the top of its tab for the other steps.
  let stepDl = null;
  const BOXED = ["analysis", "sim", "design", "sim2", "fea"];
  function stepFiles(k) {
    const now = current(k), lk = look(now?.state);
    if (lk !== "done" && lk !== "risk") return [];
    return stepDl && part && stepDl.part === part.id ? stepDl.data[STEP[k]] || [] : [];
  }
  function filesHtml(l) {
    return `<div class="pp-files-list">${l.map((f) => `<a class="btn btn-outline small" href="${esc(f.url)}" download="${esc(f.filename)}" data-step-file>` +
      `<b>${esc(f.kind)}</b> ${esc(f.label)}</a>`).join("")}</div>`;
  }
  function boxFiles() {                          // box 4 of a boxed step: its full file list (step-boxes.js leaves a place for it)
    document.querySelectorAll("[data-sb-files]").forEach((el) => {
      const l = stepFiles(el.dataset.sbFiles);
      if (l.length) el.innerHTML = filesHtml(l);
    });
  }
  function stepFilesBar() {
    let box = $("ppStepFiles");
    if (!box) {
      if (!$("ppPanes")?.before || typeof document.createElement !== "function") return;   // the page is not drawn yet
      box = document.createElement("div");
      box.id = "ppStepFiles";
      $("ppPanes")?.before(box);
    }
    const l = BOXED.includes(active) || old ? [] : stepFiles(active);
    box.hidden = !l.length;
    box.innerHTML = l.length ? `<div class="card pp-files" data-step-files="${active}"><b>Files of ${esc(SUB[active])}</b>
      <span class="note">the step is done: every file it made, ready to download</span>${filesHtml(l)}</div>` : "";
  }
  function loadStepFiles() {
    const id = part?.id;
    if (!id || !$("ppPanes") || typeof fetch !== "function") return;
    fetch(`/api/parts/${id}/step-files`).then((r) => (r.ok ? r.json() : null)).then((d) => {
      if (!d || part?.id !== id) return;
      const same = stepDl && stepDl.part === id && JSON.stringify(stepDl.data) === JSON.stringify(d);
      stepDl = { part: id, data: d };
      if (!same && $("ppTabs").children.length) { stepFilesBar(); boxFiles(); }
    }).catch(() => {});
  }

  const stepOf = (k) => (steps && part && steps.part_id === part.id ? (steps.steps || []).find((x) => x.step === STEP[k]) : null);
  // Owner, 2 Jan 2027, rule 1: "step should run one by one, example sim1 done then after next step should start". The step before in
  // the flow (Design analysis -> Simulation 1 -> Tool design -> Simulation 2 -> FEA) must be done (Pass, OK, Risk, or not needed) before
  // this one starts; its name, or "" when it may start. Root cause of the Rear Cover run (2 Jan 2027): opening the Simulation 1 page
  // pressed Analyse by itself while Design analysis was still running, and the Tool design / FEA pages made the tool design by themselves.
  const ORDERED = ["analysis", "sim", "design", "sim2", "fea"];
  const DONE_STATES = ["Pass", "OK", "Risk", "N/A"];
  function blockedBy(k) {
    const i = ORDERED.indexOf(k);
    if (i < 1 || !steps || !part || steps.part_id !== part.id) return "";
    for (let j = i - 1; j >= 0; j--) {
      const s = stepOf(ORDERED[j]);
      if (!s || s.state === "N/A") continue;
      if (!DONE_STATES.includes(s.state)) return `${SUB[ORDERED[j]]}${s.state === "Watch" || s.state === "Fail" ? " decision" : ""}`;
    }
    return "";
  }
  let pending = null;            // a page opened before the steps were read: started when they are, if it may start

  // owner, 1 Jan 2027: "done" = OK (Pass) or he went with the risk on the not-OK points (Risk accepted): such a step has its own colour in the
  // list, so he sees at a glance which steps are done. Watch (points to look at, no decision taken), Fail and steps not run keep their own look.
  // No red anywhere: a Fail is dark grey with white text.
  const LOOK = { Pass: "done", OK: "done", Risk: "risk", Watch: "watch", Fail: "fail" };
  const look = (state) => LOOK[state] || "";

  // Simulation 2 is shown for every part (owner, 25 Dec 2026: "there is no simulation 2 in this"): where no mould is filled, with the reason
  const notNeeded = () => steps && part && steps.part_id === part.id && (steps.steps || []).find((x) => x.step === "sim2")?.state === "N/A";
  function noSim2(ps) {
    const had = ps.sim2.querySelector("[data-sim2-na]");
    if (!notNeeded()) return void had?.remove();
    if (had || has(ps.sim2)) return;
    ps.sim2.insertAdjacentHTML("afterbegin", `<div class="card" data-sim2-na><h3 class="block-title" style="margin-top:0">Simulation 2 · Not needed for this part</h3>
      <p>Simulation 2 checks how the material fills a mould. This part is not made in a mould that is filled, so there is nothing to calculate here.</p>
      <p class="note">${part.sheet ? "The forming and crack check of a press part is in Simulation 1." : "The checks of this part are in Simulation 1 and FEA analysis, as far as its process has them."}</p></div>`);
  }

  // Simulation 1 / 2 failed: the decision stands on its own page (owner, 30 Dec 2026: "in sim2 there is no option to go with risk,
  // I am stuck"; it was on the Revisions tab only). The FEA has its decision per line.
  function decide(k, pane) {
    const s = steps && part && steps.part_id === part.id ? (steps.steps || []).find((x) => x.step === STEP[k]) : null;
    const l = s?.latest, sig = s && ["Fail", "Risk"].includes(s.state) ? `${part.id}|${s.state}|${l?.rev}|${s.risk?.id || ""}` : "";
    const had = pane.querySelector("[data-decide]");
    if ((had?.dataset.sig || "") === sig) return;
    had?.remove();
    if (!sig) return;
    const name = `${esc(SUB[k])} ${no(l?.rev)}`;
    pane.insertAdjacentHTML("afterbegin", s.state === "Fail" ? `<div class="card" data-decide="${k}" data-sig="${esc(sig)}"><b>${name} failed: your decision</b>
      <p>${esc(l?.detail || s.now || "")}</p>
      <p class="note">Correct it on this page, or go with the risk. Tool BOM, cost and output stay blocked until then.</p>
      <label>Reason for going with the risk <input data-decide-why maxlength="500" placeholder="a few words, kept with your name and the date" /></label>
      <p><button type="button" class="btn btn-primary small" data-decide-risk>Go with risk</button> <span class="note" data-decide-msg></span></p></div>`
      : `<div class="card" data-decide="${k}" data-sig="${esc(sig)}"><b>${name}: you go with the risk. Saved.</b>
      <p class="note">${esc(s.risk?.reason || "")} · ${esc(s.risk?.accepted_by || "")} · ${esc(String(s.risk?.accepted_at || "").slice(0, 16).replace("T", " "))}. This check blocks the next steps no more.</p></div>`);
  }
  document.addEventListener("click", async (e) => {
    const box = e.target.closest("[data-decide-risk]")?.closest("[data-decide]");
    if (!box) return;
    const msg = box.querySelector("[data-decide-msg]"), reason = box.querySelector("[data-decide-why]").value.trim();
    if (reason.length < 5) { msg.textContent = "Write the reason first (at least a few words)."; return; }
    e.target.disabled = true;
    msg.textContent = "Saving…";
    try { setSteps(await window.DTC.api(`/api/parts/${part.id}/steps/${STEP[box.dataset.decide]}/risk`, { method: "POST", body: JSON.stringify({ reason }) })); }
    catch (err) { msg.textContent = err.message; e.target.disabled = false; }
  });

  // ---------- the revisions of the open step ----------
  const no = (n) => `Rev.${String(n ?? 0).padStart(2, "0")}`;
  // [{ rev, name, word, current, run }] oldest first. word: what stands next to the number; run: not made yet for the present data
  function revsOf(k) {
    if (!part) return [];
    if (k === "input") {
      return [...(part.revisions || [])].sort((a, b) => a.id - b.id).map((r) => {
        const cur = r.id === part.current_revision_id;
        return { rev: r.id, name: `Rev.${String(r.rev).replace(/^Rev\.?\s*/i, "")}`, word: cur ? "" : "Obsolete", current: cur };
      });
    }
    if (k === "costing") {
      const v = [...(part.piece?.versions || [])].sort((a, b) => a.version - b.version);
      // owner, 2 Jan 2027: Part costing has a result of its own (it had only its version number, so never a tick)
      const pc = steps && steps.part_id === part.id ? steps.part_cost || {} : {};
      return v.map((x, i) => {
        const cur = i === v.length - 1, st = cur && pc.version === x.version ? pc.state || "" : "";
        return { rev: x.version - 1, name: no(x.version - 1), current: cur, state: st === "Waits" ? "" : st,
          word: cur ? (st === "Pass" ? "Pass" : st === "Out of date" ? "Run again" : st === "Waits" ? pc.word : "") : "Obsolete" };
      });
    }
    if (!steps || steps.part_id !== part.id) return [];
    if (k === "pack") {
      const v = [...(steps.sets || [])].reverse();
      if (!v.length) return [{ rev: 0, name: no(0), current: true, word: steps.gate?.blocked?.length ? "Blocked" : "Not made yet" }];
      const last = v.map((x) => x.status).lastIndexOf("done");      // a pack still being made does not replace the finished one
      return v.map((x, i) => ({ rev: i, name: x.rev, set: x, current: i === v.length - 1,
        word: i < last ? "Obsolete" : x.status === "done" ? (x.gate?.risks?.length ? "Risk accepted" : "") : { running: "Making", queued: "Waiting", failed: "Failed", stopped: "Stopped" }[x.status] || x.status,
        state: x.status === "done" ? (x.gate?.risks?.length ? "Risk" : "Pass") : x.status === "failed" ? "Fail" : "" }));
    }
    const s = (steps.steps || []).find((x) => x.step === STEP[k]);
    if (!s || s.state === "N/A") return [];
    const v = [...(s.revisions || [])].reverse(), late = s.state === "Out of date", again = !v.length || (late && ["sim2", "fea"].includes(k));
    const running = steps.runner?.running && steps.runner?.step && steps.runner.step === STEP[k];
    const out = v.map((x, i) => {
      const cur = i === v.length - 1 && !again;
      // an estimate (tool cost / gross weight before the tool design is done): no done colour, no tick (owner, 2 Jan 2027)
      return { rev: x.rev, name: no(x.rev), current: cur, word: cur ? (s.state === "Risk" ? "Risk accepted" : late ? (running ? "Running" : "Run again") : s.estimate ? "Estimate" : s.state) : "Obsolete",
        state: cur ? (late ? "Out of date" : s.estimate ? "Estimate" : s.state) : "" };
    });
    // a calculation that waits gets a new revision only when its result differs; a check made on an older tool design: its next revision is still to be run (owner: "FEA Rev.00 Obsolete, new tab Rev.01 to run again")
    if (again) out.push({ rev: null, name: no(v.length ? v[v.length - 1].rev + 1 : 0), current: true, run: true, word: running ? "Running" : v.length ? "Run again" : k === "stages" && document.querySelector("#sgBox[data-making]") && active === k ? "Making" : "Not run yet" });
    return out;
  }
  // drawing number n of the tool design -> the number of the Tool design step (the next one when it is still to be made)
  function designNo(n) {
    const v = steps && part && steps.part_id === part.id ? (steps.steps || []).find((x) => x.step === "tool_design")?.revisions || [] : [];     // newest first
    if (!v.length) return "";
    const draw = (x) => Number(x.numbers?.design_rev || 0), hit = v.find((x) => draw(x) === n);
    if (!hit && n <= draw(v[0])) return "";
    const r = hit ? hit.rev : v[0].rev + (n - draw(v[0]));
    return no(r) + (r === n ? "" : ` (drawing Rev${String(n).padStart(2, "0")})`);
  }
  const designNos = () => document.querySelectorAll("#ppPanes [data-td-no]").forEach((el) => {
    const t = designNo(Number(el.dataset.tdNo));
    if (t && el.textContent !== t) el.textContent = t;
  });
  const current = (k) => revsOf(k).find((r) => r.current);

  // two or more stored revisions: the last two are compared first, any other two can be chosen
  function cmpBtn(list) {
    const v = STEP[active] ? list.filter((r) => !r.run && r.rev != null) : [];
    return v.length > 1 ? `<button type="button" class="pp-rv pp-cmp-btn${old?.cmp ? " on" : ""}" data-cmp="${v[v.length - 2].rev},${v[v.length - 1].rev}">Compare revisions</button>` : "";
  }

  function bar() {
    const box = $("ppRevs");
    if (!box) return;
    const list = revsOf(active);
    box.hidden = !list.length;
    const sel = (r) => (active === "input" ? r.rev === (rev || part.current_revision_id) : old ? r.rev === old.rev : r.current);
    const html = `<span class="pp-revs-of">${esc(SUB[active])}</span>${list.map((r) => `<button type="button" role="tab" class="pp-rv${sel(r) ? " on" : ""}${r.word === "Obsolete" ? " obs" : ""}"
      aria-selected="${sel(r)}" data-prev="${r.current ? "now" : r.rev}">${esc(r.name)}${r.word ? ` - ${esc(r.word)}` : ""}</button>`).join("")}
      ${cmpBtn(list)}${behind(active) && dirty ? '<span class="note">A newer revision was made. <button type="button" class="btn btn-outline small" id="ppShowNew">Show it</button></span>' : ""}`;
    if (box.dataset.html === html) return;
    box.dataset.html = html;
    box.innerHTML = html;
    const on = box.querySelector(".pp-rv.on");
    if (on) box.scrollLeft = Math.max(0, on.offsetLeft + on.offsetWidth - box.clientWidth + 12);
  }

  // the cost blocks are drawn with the part: is there a newer version than the one drawn?
  function behind(k) {
    if (!steps || !part || steps.part_id !== part.id || !["tool", "gross", "costing", "bom"].includes(k)) return false;
    const num = (st, f) => (steps.steps || []).find((x) => x.step === st)?.latest?.numbers?.[f] || 0;
    const top = (l) => Math.max(0, ...(l || []).map((v) => v.version || 0));
    return num("tool_cost", "tool_version") > top(part.toolVersions) || num("gross_weight", "rm_version") > top(part.rmVersions);
  }
  let redrawing = false;
  async function redraw() {
    if (redrawing || typeof openPart !== "function") return;
    redrawing = true;
    try { await openPart(part.id); } finally { redrawing = false; }
  }

  // the steps were read (RevTab): numbers and states on the page follow; a cost block older than its step is drawn again
  let bomRev = null;
  function setSteps(st) {
    if (!part || st.part_id !== part.id) return;
    steps = st;
    tabs();
    loadStepFiles();
    designNos();
    if (pending && pending === active && !blockedBy(active)) { const k = pending; pending = null; start(k); }
    const b = (st.steps || []).find((x) => x.step === "tool_bom")?.latest?.id ?? null;
    if (bomRev?.part === part.id && bomRev.id !== b && !dirty) window.PartExtra?.again("bom", part, active === "bom");
    bomRev = { part: part.id, id: b };
    if (!dirty && !old && behind(active)) redraw();
    else if (newerCost()) tiles();
  }

  // Owner, 2 Jan 2027 (Rear Cover run): "the boxes at the top refresh after a save, without reloading the page". Root cause: a save that
  // makes a new tool / RM cost version in the background (the out-of-date steps run by themselves) left the tiles on the numbers the
  // page was opened with (19.3 lakh shown, 19.86 stored) until a reload; the page was drawn again only on the cost tabs. Now the steps,
  // read after every save and on every tab, show the newer version and the tiles are read again on any tab.
  const topVersion = (l) => Math.max(0, ...(l || []).map((v) => v.version || 0));
  function newerCost() {
    if (!steps || !part || steps.part_id !== part.id || part.is_assembly) return false;
    const num = (st, f) => (steps.steps || []).find((x) => x.step === st)?.latest?.numbers?.[f] || 0;
    return num("tool_cost", "tool_version") > Math.max(part.toolTrace?.version || 0, topVersion(part.toolVersions))
      || num("gross_weight", "rm_version") > topVersion(part.rmVersions);
  }
  let tilesBusy = false;
  async function tiles() {
    if (tilesBusy || !part) return;
    const p = part, id = p.id, get = (u) => window.DTC.api(u).catch(() => null);
    tilesBusy = true;
    try {
      const [d, tt, tv, rv, pc] = await Promise.all([get(`/api/parts/${id}`), get(`/api/parts/${id}/tool-cost/trace`), get(`/api/parts/${id}/tool-cost`),
        get(`/api/parts/${id}/rm-cost`), get(`/api/parts/${id}/piece-cost`)]);
      if (part !== p) return;
      if (d?.rm) p.rm = d.rm;
      if (d?.tool) p.tool = d.tool;
      if (tt) p.toolTrace = tt;
      if (Array.isArray(tv)) p.toolVersions = tv;
      if (Array.isArray(rv)) p.rmVersions = rv;
      if (pc) { p.piece = pc; p.piecePending = false; }
      header();
    } finally { tilesBusy = false; }
  }

  // an earlier revision, read only: GET /api/parts/{id}/steps/{step}/{rev}
  async function showOld(k, r) {
    old = { key: k, rev: r };
    tabs();
    const box = $("ppRevNote"), mine = old;
    box.innerHTML = '<div class="card pp-old"><p class="note">Opening the revision…</p></div>';
    if (k === "pack") {
      const x = revsOf(k).find((y) => y.rev === r)?.set || {};
      box.innerHTML = oldHead({ label: SUB.pack, name: x.rev, obsolete: revsOf(k).find((y) => y.rev === r)?.word === "Obsolete", by: x.created_by, at: x.created_at }) + `
        <p class="downloads">${x.status === "done" ? `<a class="btn btn-outline small" href="/api/parts/${part.id}/output-packs/${x.pack_id}/pack.zip">⬇ All in one ZIP</a>` : `<span class="note">This pack was not finished (${esc(x.status)}).</span>`}</p>
        ${grid({ title: "Made from", columns: ["Step", "Revision", "Result"], rows: Object.entries(x.steps || {}).map(([s, v]) => [(steps.steps || []).find((y) => y.step === s)?.label || s, no(v.rev), v.result]) })}</div>`;
      return;
    }
    let v;
    const t0 = Date.now(), tick = setInterval(() => {
      if (old !== mine) return clearInterval(tick);
      box.querySelector(".note").textContent = `Opening the revision… ${Math.round((Date.now() - t0) / 1000)} s. The software is busy with another calculation; the revision opens by itself.`;
    }, 5000);
    try { v = await window.DTC.api(`/api/parts/${part.id}/steps/${STEP[k]}/${r}`); }
    catch (err) { if (old === mine) box.innerHTML = `<div class="card pp-old"><p class="status error">${esc(err.message)}</p></div>`; return; }
    finally { clearInterval(tick); }
    if (old !== mine) return;
    const facts = [["Result", [v.result, v.detail].filter(Boolean).join(": ")], ["What changed", v.change], ["Made from", v.made_from.join(", ")], ["Part revision", v.part_rev],
      ["Risk", v.risk], ...v.numbers].filter((f) => f[1]);
    const newest = revsOf(k).filter((x) => !x.run && x.rev !== r).pop();
    box.innerHTML = oldHead(v) + `${v.note ? `<p><b>${esc(v.note)}</b></p>` : ""}
      <p class="downloads"><button type="button" class="btn btn-primary small" id="ppOldFiles">Show old files (PDF, 3D, 2D)</button>
        ${newest ? `<button type="button" class="btn btn-primary small" data-cmp="${r},${newest.rev}">Compare ${esc(v.name)} with ${esc(newest.name)}</button>` : ""}</p>
      <div id="ppOldFilesOut"></div>
      <p class="downloads">${v.downloads.map((d) => { const t = kindOf(d.url); return d.view ? `<a class="btn btn-outline small" href="${esc(d.url)}" target="_blank" rel="noopener">🧊 ${esc(d.label)}</a>`
        : t ? viewBtn(d.url, t, `${part.part_code} ${v.label} ${v.name} ${d.label}`, d.label) : `<a class="btn btn-outline small" href="${esc(d.url)}">⬇ ${esc(d.label)}</a>`; }).join(" ")}</p>
      <div class="table-wrap"><table class="cost-table" data-nofilter><tbody>${facts.map(([l, x]) => `<tr><td>${esc(l)}</td><td>${esc(x)}</td></tr>`).join("")}</tbody></table></div>
      ${v.pictures.length ? `<div class="pp-pics">${v.pictures.map((x) => `<figure><img src="${esc(x.url)}" alt="${esc(x.title)}" loading="lazy" /><figcaption>${esc(x.title)}</figcaption></figure>`).join("")}</div>` : ""}
      ${v.tables.map(grid).join("")}</div>`;
  }
  // a file opens to view in a new page (its Download button is there too)
  const kindOf = (url, name) => (/(?:^|[./])(pdf|step|stl|dxf)$/i.exec(String(name || url).split("?")[0]) || [])[1]?.toLowerCase();
  const viewBtn = (url, type, name, text) => `<a class="btn btn-outline small" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(url)}&type=${type}&name=${encodeURIComponent(name)}">${esc(text)}</a>`;

  async function oldFiles() {
    const out = $("ppOldFilesOut"), o = old;
    if (!out || !o) return;
    out.innerHTML = '<p class="note">Looking for the files of this revision…</p>';
    let r;
    try { r = await window.DTC.api(`/api/parts/${part.id}/steps/${STEP[o.key]}/${o.rev}/files`); } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
    if (old !== o) return;
    const at = (t) => esc(String(t).slice(0, 16).replace("T", " "));
    out.innerHTML = r.files.length ? `<p class="note">Files made while ${esc(r.name)} was the current revision (${at(r.from)}${r.to ? ` to ${at(r.to)}` : ""}).</p>
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>File</th><th>Made</th><th>Kept in</th><th></th></tr></thead><tbody>${r.files.map((f) => {
        const t = kindOf(f.url, f.filename) || (/\.html$/i.test(f.filename) ? "html" : "");
        return `<tr><td>${esc(f.label)}<div class="note">${esc(f.filename)}</div></td><td>${at(f.at)}</td><td>${esc(f.from)}</td>
          <td>${t ? viewBtn(f.url, t, `${r.name} ${f.filename}`, "View") : ""} <a class="btn btn-outline small" href="${esc(f.url)}">Download</a></td></tr>`; }).join("")}</tbody></table></div>`
      : `<p><b>No file was kept for ${esc(r.name)}.</b> No PDF, 3D or 2D file was opened or downloaded while it was the current revision, so none is on this computer. Its result and numbers are below; use Compare to see what changed.</p>`;
  }

  // two revisions side by side: only what differs
  async function showCompare(k, a, b) {
    old = { key: k, rev: null, cmp: [a, b] };
    const mine = old, box = $("ppRevNote"), list = revsOf(k).filter((r) => !r.run && r.rev != null);
    tabs();
    const pick = (id, v) => `<select id="${id}">${list.map((r) => `<option value="${r.rev}"${r.rev === v ? " selected" : ""}>${esc(r.name)}</option>`).join("")}</select>`;
    const head = `<div class="card pp-cmp" data-compare><h3 class="block-title" style="margin-top:0">${esc(SUB[k])}: compare two revisions</h3>
      <p class="toolbar" style="gap:10px;align-items:center;flex-wrap:wrap"><label>Old ${pick("ppCmpA", a)}</label> <b>vs</b> <label>New ${pick("ppCmpB", b)}</label></p>`;
    box.innerHTML = `${head}<p class="note">Comparing…</p></div>`;
    let r;
    try { r = await window.DTC.api(`/api/parts/${part.id}/steps/${STEP[k]}/compare?a=${a}&b=${b}`); }
    catch (err) { if (old === mine) box.innerHTML = `${head}<p class="status error">${esc(err.message)}</p></div>`; return; }
    if (old !== mine) return;
    const A = esc(r.a.name), B = esc(r.b.name), at = (x) => esc(`${x.at.slice(0, 16).replace("T", " ")}${x.by ? ` · ${x.by}` : ""}`);
    const tr = (c, on) => `<tr${on ? ' class="cmp-on"' : ""}>${c.map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`;
    const pics = [...new Set([...r.a.pictures, ...r.b.pictures].map((x) => x.title.replace(/^\w+ \d+: /, "")))];
    const pic = (s, t) => { const x = s.pictures.find((y) => y.title.replace(/^\w+ \d+: /, "") === t);
      return `<figure>${x ? `<img src="${esc(x.url)}" alt="${esc(x.title)}" loading="lazy" />` : `<p class="note">${s.pictures.length ? "Not in this revision" : "No picture kept"}</p>`}<figcaption>${esc(s.name)} · ${esc(x?.title || t)}</figcaption></figure>`; };
    box.innerHTML = `${head}${r.note ? `<p><b>${esc(r.note)}</b></p>` : ""}
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Item</th><th>${A}</th><th>${B}</th><th>Difference</th></tr></thead><tbody>
        ${tr(["Result", r.a.result, r.b.result, ""], r.a.result !== r.b.result)}${tr(["Detail", r.a.detail, r.b.detail, ""], r.a.detail !== r.b.detail)}
        ${tr(["Made from", r.a.made_from.join(", "), r.b.made_from.join(", "), ""], r.a.made_from.join() !== r.b.made_from.join())}
        <tr><td>Made</td><td>${at(r.a)}</td><td>${at(r.b)}</td><td></td></tr>${r.numbers.map((n) => tr(n.slice(0, 4), n[4])).join("")}</tbody></table></div>
      <h4>Why it changed</h4><ul>${r.why.map((w) => `<li><b>${esc(w.name)}</b>: ${esc(w.change)}</li>`).join("")}</ul>
      ${r.tables.map((t) => (t.rows.length ? `<h4>${esc(t.title)}</h4><div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Line</th><th>What</th><th>${A}</th><th>${B}</th><th>Difference</th></tr></thead>
        <tbody>${t.rows.map((x) => tr(x)).join("")}</tbody></table></div>${t.same ? `<p class="note">${t.same} other line(s) are the same.</p>` : ""}` : `<p class="note">${esc(t.title)}: no difference (${t.same} lines).</p>`)).join("")}
      ${pics.length ? `<h4>Pictures</h4>${pics.map((t) => `<div class="pp-cmp-pics">${pic(r.a, t)}${pic(r.b, t)}</div>`).join("")}` : ""}</div>`;
  }
  document.addEventListener("change", (e) => {
    if (["ppCmpA", "ppCmpB"].includes(e.target.id)) showCompare(old.key, Number($("ppCmpA").value), Number($("ppCmpB").value));
  });

  const grid = (t) => (t.rows.length ? `<h4>${esc(t.title)}</h4>${t.note ? `<p class="note">${esc(t.note)}</p>` : ""}<div class="table-wrap"><table class="cost-table" data-nofilter>
    <thead><tr>${t.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${t.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : "");
  const oldHead = (v) => `<div class="card pp-old" data-old-rev><div class="pp-obs"><b>${v.obsolete ? "OBSOLETE" : "EARLIER RESULT"} · ${esc(v.label)} ${esc(v.name)}</b> · view and download only
    ${v.replaced_by ? `<br/>Replaced by ${esc(v.replaced_by.name)} on ${esc(v.replaced_by.at.slice(0, 16).replace("T", " "))}${v.replaced_by.by ? ` by ${esc(v.replaced_by.by)}` : ""}${v.replaced_by.change ? `: ${esc(v.replaced_by.change)}` : ""}` : ""}</div>
    <p class="note">Made ${esc(String(v.at || "").slice(0, 16).replace("T", " "))}${v.by ? ` by ${esc(v.by)}` : ""}</p>`;

  function closeOld() {
    old = null;
    rev = null;
    if ($("ppRev") && part) $("ppRev").value = String(part.current_revision_id);
    revNote();
  }
  document.addEventListener("click", (e) => {
    if (e.target.id === "ppShowNew") return void redraw();
    if (e.target.id === "ppOldFiles") return void oldFiles();
    const c = e.target.closest("[data-cmp]");
    if (c) return void showCompare(active, ...c.dataset.cmp.split(",").map(Number));
    const b = e.target.closest("[data-prev]");
    if (!b) return;
    if (b.dataset.prev === "now") { closeOld(); tabs(); return; }
    if (active === "input") { rev = Number(b.dataset.prev); if ($("ppRev")) $("ppRev").value = String(rev); revNote(); tabs(); } else showOld(active, Number(b.dataset.prev));
  });
  document.addEventListener("input", (e) => { if (e.isTrusted && e.target.closest?.("#ppPanes")) dirty = true; });

  // something of this part was saved or made: the steps are read again (once, a moment later)
  let timer = null;
  const again = () => { clearTimeout(timer); timer = setTimeout(() => { if (part && !part.is_assembly) window.RevTab?.load(part); }, 1200); };
  window.addEventListener("dtc:part", (e) => { if (part && Number(e.detail) === part.id) again(); });

  function open(k) {
    k = key(k);
    closeOld();
    active = k;
    const q = new URLSearchParams(location.search);
    q.set("tab", k);
    history.replaceState(null, "", `?${q}`);
    tabs();
    window.scrollTo({ top: 0 });
    start(k);
    if (part && !part.is_assembly) window.RevTab?.load(part);          // stage 78b: the steps as they are now
  }

  // A tab whose blocks are made on demand starts them when it is shown: when you click it AND when the page opens on it
  // (a link or the browser opening the last page again). Owner's report 22 Dec 2026: "after I close and open the software,
  // the pages are empty, I must click Run" - the results were kept, but a page opened on a tab (?tab=design / sim) never
  // started its blocks, the Tool design tab asked the cavities again before it showed the kept design, and the Simulation
  // tab showed Sim 1 and Sim 2 only after a click on Analyse / Flow simulation.
  function start(k) {
    if (["sim", "design", "fea"].includes(k) && part && !part.is_assembly && (!steps || steps.part_id !== part.id || blockedBy(k))) {
      pending = k;               // rule 1: not before the step before is done (the boxes say what it waits for)
      if (k === "fea") stored("fea");
      return;
    }
    const out = document.getElementById("tdOut");
    if ((k === "design" || k === "fea") && out && !out.children.length && document.getElementById("tdRun") && !out.dataset.started) {
      out.dataset.started = "1";
      if (window.PartTools?.openDesign) window.PartTools.openDesign(); else document.getElementById("tdRun").click();
    } else if (k === "design" || k === "fea") window.PartTools?.refreshDesign?.();      // shown before: is it still the current one?
    if (k === "sim") {
      const fill = document.getElementById("fgFillOut");
      if (fill && !fill.children.length && document.getElementById("fgFill")) document.getElementById("fgFill").click();
      const sim = document.getElementById("simOut"), run = document.getElementById("simRun");
      if (sim && run && !sim.children.length && !sim.dataset.started) {      // Simulation 1: its kept result
        sim.dataset.started = "1";
        const box = run.closest("details");
        if (box) box.open = true;
        run.click();
      }
    }
    if (k === "sim2") {
      const flow = document.getElementById("flowBox");                      // Simulation 2: the saved runs
      if (flow && !flow.open) flow.open = true;
    }
    if (costPage()) part?.askVersus?.();                                   // stage 48: the comparison countries
    if (k === "fea") stored("fea");
    const sf = document.getElementById("sfBox");
    if (k === "pack" && sf && !sf.open) sf.open = true;
  }
  // the FEA page is worked out from the 3D tool design, which can take minutes after an update: its stored result shows meanwhile
  async function stored(k) {
    const box = panes()[k], p = part;
    if (!p || document.getElementById("feStored") || box.querySelector("#feBox table")) return;
    let v;
    try { v = await window.DTC.api(`/api/parts/${p.id}/steps/${STEP[k]}/latest`); } catch { return; }        // never run: nothing to show
    if (part !== p || document.getElementById("feStored") || box.querySelector("#feBox table")) return;
    box.insertAdjacentHTML("beforeend", `<div class="card" id="feStored" data-tab="${k}"><h3 class="block-title" style="margin-top:0">Stored result: ${esc(v.label)} ${esc(v.name)} · ${esc(v.result)}</h3>
      <p class="note">Made ${esc(v.at.slice(0, 16).replace("T", " "))} by ${esc(v.by)}. The page with the buttons (decisions, correction, run again) replaces this by itself when the tool design is ready.</p>
      <p>${esc(v.detail)}</p>${v.tables.map(grid).join("")}</div>`);
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-ptab]");
    if (b) open(b.dataset.ptab);
  });

  // the part is known, its blocks are still being worked out (opening the page only; a part drawn again keeps its header)
  function first(p) {
    if (!$("ppTop") || $("ppTop").querySelector("h2")) return;
    document.title = `${p.part_code} · Part · Design to Cost`;
    $("ppTop").innerHTML = `<div class="pp-pic">${p.thumbnail_file_id ? `<img src="/api/files/${p.thumbnail_file_id}" alt="" />` : '<span class="note">no 3D</span>'}</div>
      <div class="pp-id"><h2>${esc(p.part_code)} <span>${esc(p.name)}</span></h2><p class="note">Opening its steps and costs…</p></div>`;
  }

  // header: picture, part, revision chooser, the cost tiles (each from its stored / live trace)
  function header() {
    if (!part || !$("ppTop")) return;
    const p = part;
    document.title = `${p.part_code} · Part · Design to Cost`;
    const pc = p.piece?.live, tt = p.toolTrace, rm = p.rm?.latest;
    const fg = pc?.assembly?.figures, k = pc && pc.currency !== "INR" ? pc.value_inr / pc.value : 1;
    const tiles = p.is_assembly ? [                       // stage 72a: an assembly shows its roll-up figures
      ["Child parts", pc ? inr(pc.nodes.children_cost.value * k) : "—", "costing"],
      ["Value-add (joining)", fg ? inr(fg.value_add * k) : "—", "line"],
      ["Ex-works", fg ? inr(fg.ex_works * k) : "—", "costing"],
      ["Landed cost per piece", pc ? inr(pc.value_inr) : "—", "costing"],
    ] : [
      ["Net RM cost", rm ? inr(rm.net_rm_cost_inr) : "—", "gross"],
      ["Tool / mould cost", tt ? lakh(tt.value_inr) : "—", "tool"],
      ["Tool CAPEX", tt?.capex_inr != null ? lakh(tt.capex_inr) : "—", "tool"],
      ["Part cost per piece", pc ? inr(pc.value_inr) : p.piecePending ? "working…" : "—", "costing"],
    ];
    const ex = (tt?.example?.any || pc?.is_example || rm?.is_example);
    $("ppTop").innerHTML = `<div class="pp-pic">${p.thumbnail_file_id ? `<img src="/api/files/${p.thumbnail_file_id}" alt="" />` : '<span class="note">no 3D</span>'}</div>
      <div class="pp-id"><p class="kicker" style="margin:0">Part · ${esc(p.project_code)}</p>
        <h2>${esc(p.part_code)} <span>${esc(p.name)}</span></h2>
        <p class="note">${esc(procName(p.process))} · ${esc(p.material || "material not set")} · ${esc(p.annual_volume != null ? Number(p.annual_volume).toLocaleString("en-IN") + " / year" : "volume not set")}
          ${ex ? ' · <span class="badge badge-example">EXAMPLE rates</span>' : ""}</p>
        <label class="pp-rev" title="The rates of this month are used in every cost of the part">Month <select id="ppMonth" data-no-search>${window.DTC.monthOptions(p.cost_month, rmMeta.month)}</select></label>
        <label class="pp-rev">Revision <select id="ppRev">${p.revisions.map((r) => `<option value="${r.id}" ${r.id === (rev || p.current_revision_id) ? "selected" : ""}>Rev ${esc(r.rev)}${r.id === p.current_revision_id ? " (current)" : ""}</option>`).join("")}</select></label></div>
      <div class="pp-tiles">${tiles.map(([l, v, t]) => `<button type="button" class="pp-tile" data-ptab="${t}"><span>${esc(l)}</span><b${v === "working…" ? ' data-wait="Part cost"' : ""}>${esc(v)}</b></button>`).join("")}</div>`;
    if ($("ppTabs").children.length) tabs();        // the part cost arrives later: its revisions
  }
  function procName(code) {
    const list = typeof meta !== "undefined" && meta ? meta.processes : [];   // parts.js: Part register setup → Processes
    return list.find((x) => x.code === code)?.name || code || "process not set";
  }

  // an older revision: its file and stored versions, read-only (costs stay as stored for that revision)
  document.addEventListener("change", async (e) => {
    if (e.target.id === "ppMonth") {
      e.target.disabled = true;
      const say = (t, k) => window.DTC.status($("status"), t, k);
      say("Working out the cost with the rates of the chosen month…");
      try { await setMonth(part.id, e.target.value); await openPart(part.id); say("Costs worked out with the rates of the chosen month.", "ok"); }
      catch (err) { await openPart(part.id); say(err.message, "error"); }
      return;
    }
    if (e.target.id !== "ppRev") return;
    const id = Number(e.target.value);
    if (active !== "input") open("input");       // an earlier part revision is shown on Input data
    old = null;
    rev = id === part.current_revision_id ? null : id;
    e.target.value = String(id);
    revNote();
    tabs();
  });
  function revNote() {
    const box = $("ppRevNote");
    if (!box) return;
    if (!rev) { box.innerHTML = ""; return; }
    const r = part.revisions.find((x) => x.id === rev) || {};
    const pick = (list) => (list || []).filter((v) => v.revision_id === rev || v.rev === r.rev);
    const rm = pick(part.rmVersions), tl = pick(part.toolVersions), pc = pick(part.piece?.versions);
    const row = (l, v) => `<tr><td>${esc(l)}</td><td class="num">${v}</td></tr>`;
    box.innerHTML = `<div class="card pp-old"><div class="pp-obs"><b>OBSOLETE · Input data · Rev ${esc(r.rev)}</b> · view and download only</div>
      <p class="note">${esc(r.change_note || "")} · ${esc(r.created_by || "")} ${esc(String(r.created_at || "").slice(0, 10))} ·
        ${r.file_id ? `<a class="link" href="/api/files/${r.file_id}">⬇ ${esc(r.original_name)}</a>` : "no file"}.
        The costs stored for rev ${esc(r.rev)} are:</p>
      ${r.geometry && typeof geometryRows === "function" ? `<div class="table-wrap"><table class="cost-table" data-nofilter><tbody>${geometryRows(r.geometry) || ""}</tbody></table></div>` : ""}
      <div class="table-wrap"><table class="cost-table"><tbody>
        ${rm.map((v) => row(`RM cost version ${v.version} (${v.as_of})`, inr(v.net_rm_cost_inr))).join("")}
        ${tl.map((v) => row(`Tool cost version ${v.version} (${v.as_of})`, `${lakh(v.tool_cost_inr)} · CAPEX ${lakh(v.tool_capex_inr)}`)).join("")}
        ${pc.map((v) => row(`Part cost version ${v.version} (${v.as_of})`, inr(v.piece_cost_inr))).join("")}
        ${rm.length + tl.length + pc.length ? "" : '<tr><td class="empty">No cost was stored for this revision.</td></tr>'}</tbody></table></div>
      <p class="note">Click a version in <i>RM cost versions</i> / <i>Tool cost versions</i> (Gross weight / Tool cost tabs) for its full trace.</p></div>`;
  }

  // a question box (cavities, machine) shown in the tab you are on, at its top
  function toActive(el) {
    const ps = $("ppPanes") && panes();
    if (!el || !ps || el.closest(".pp-pane") === ps[active]) return;
    ps[active].prepend(el);
    window.scrollTo({ top: 0 });
  }

  // before the part is drawn again: the old blocks go first, so no element id is there twice while the new ones load
  function clear() {
    if ($("ppPanes")) Object.values(panes()).forEach((p) => { p.innerHTML = ""; });
  }

  const costPage = () => ["tool", "gross", "costing"].includes(active);
  return { costPage, layout, header, first, designNo, open, toActive, clear, steps: setSteps, look, blockedBy, active: () => active,
    stepFiles, filesHtml };
})();
