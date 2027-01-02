// Step boxes (owner, 2 Jan 2027, rule 2): "the way we have process step, box type bigger, make step one by one clear visual".
// Simulation 1, Simulation 2 and FEA show 4 big numbered boxes, one after the other:
//   Simulation 1: 1 Mould concept, 2 Simulation & analysis, 3 Simulation result, 4 Decision
//   Simulation 2: 1 Mould and gate, 2 Flow simulation, 3 Simulation result, 4 Decision
//   FEA:          1 Load and parts, 2 FEA run, 3 FEA result, 4 Decision
// The blocks parts.js draws (same buttons, same ids) are moved into the boxes; nothing is drawn twice. Box 4 is the decision table:
// one row per point the step found, a dropdown per row (every choice in the dropdown, owner), a reason that may stay empty, Apply.
// OK or Go with risk on every row: the step is done (green tick) and its PDF, video and files are ready. Part 3D change / Mould design
// change / Tool design correction: the way to the change, then "Run SIM1 Rev.01" (the next revision). Design analysis and Tool design
// (Watch steps) get the decision table too. Rule 1: a step whose step before is not done waits, greyed, and does not start by itself.
window.StepBoxes = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const api = (...a) => window.DTC.api(...a);
  const TITLES = {
    sim: ["Mould concept", "Simulation & analysis", "Simulation result", "Decision"],
    sim2: ["Mould and gate", "Flow simulation", "Simulation result", "Decision"],
    fea: ["Load and parts", "FEA run", "FEA result", "Decision"],
  };
  const STEP = { analysis: "design_analysis", sim: "sim1", design: "tool_design", sim2: "sim2", fea: "fea" };
  const SHORT = { sim: "SIM1", sim2: "SIM2", fea: "FEA", analysis: "Design analysis", design: "Tool design" };
  const NAME = { analysis: "Design analysis", sim: "Simulation 1", design: "Tool design", sim2: "Simulation 2", fea: "FEA" };
  const DONE = ["Pass", "OK", "Risk", "N/A"];
  const no = (n) => `Rev.${String(n ?? 0).padStart(2, "0")}`;
  const cur = () => (typeof part === "undefined" ? null : part);
  const tables = {};                 // "part|step" -> {sig, data}

  // ---------- the 4 boxes ----------
  function shell(k, pane) {
    let flow = pane.querySelector(":scope > .sb-flow");
    if (flow) return flow;
    flow = document.createElement("div");
    flow.className = "sb-flow";
    flow.dataset.sb = k;
    flow.dataset.tab = k;
    flow.innerHTML = TITLES[k].map((t, i) => `<section class="sb-box" data-box="${i + 1}" aria-label="Step ${i + 1}: ${esc(t)}">
        <h3 class="sb-head"><span class="sb-no">${i + 1}</span><span class="sb-title">${esc(t)}</span><span class="sb-state" data-sb-state></span></h3>
        <div class="sb-body"></div></section>`).join("");
    pane.prepend(flow);
    return flow;
  }
  const body = (flow, n) => flow.querySelector(`.sb-box[data-box="${n}"] > .sb-body`);
  const put = (flow, n, el) => { if (el && el.parentElement !== body(flow, n)) body(flow, n).appendChild(el); };
  // a closed <details> that held a block: open it, and show its body without the fold
  const unfold = (el) => { const d = el?.closest("details"); if (d) { d.open = true; d.classList.add("sb-unfold"); } return d || el; };

  function fill(k, pane, flow) {
    if (k === "sim") {
      const concept = document.getElementById("conceptRun"), sim = document.getElementById("simRun");
      if (concept && pane.contains(concept)) put(flow, 1, unfold(concept));
      if (sim && pane.contains(sim)) put(flow, 2, unfold(sim));
      const out = document.getElementById("simOut");
      if (out && pane.contains(out)) put(flow, 3, out);
      pane.querySelectorAll(":scope .sim-result").forEach((c) => {
        if (c.querySelector("#loopSimRun")) c.hidden = true;          // the shortcut to box 2: not needed in the boxes
        else put(flow, 3, c);
      });
    } else if (k === "sim2") {
      const fb = document.getElementById("flowBox");
      if (fb && pane.contains(fb)) {
        if (!fb.open) fb.open = true;                                  // its runs load when it opens
        fb.classList.add("sb-hidden-fold");
        const shot = [...fb.querySelectorAll(":scope > h4")].find((h) => /^Shot 3D/.test(h.textContent));
        if (shot) { const dl = shot.nextElementSibling; put(flow, 1, shot); if (dl && dl.classList.contains("downloads")) put(flow, 1, dl); }
        put(flow, 1, document.getElementById("shotInfo"));
        const note = fb.querySelector(":scope > p.note");
        if (note) put(flow, 2, note);
        put(flow, 2, document.getElementById("flowForm"));
        put(flow, 2, document.getElementById("flowJob"));
        put(flow, 3, document.getElementById("flowOut"));
        const runs = [...fb.querySelectorAll(":scope > h4")].find((h) => /^Saved simulation runs/.test(h.textContent));
        if (runs) put(flow, 3, runs);
        put(flow, 3, document.getElementById("simRuns"));
        put(flow, 3, document.getElementById("simAttach"));
        const fix = document.getElementById("mfOpen")?.closest("p");
        if (fix) { fix.dataset.sbChange = "mould"; put(flow, 4, fix); }
        put(flow, 4, document.getElementById("mfBox"));
      }
      const pp = document.getElementById("ppRun");
      if (pp && pane.contains(pp)) put(flow, 3, unfold(pp));
    } else if (k === "fea") {
      const fe = document.getElementById("feBox");
      if (fe && pane.contains(fe)) { put(flow, 2, fe); fea(); }
      const wait = pane.querySelector(":scope > .pp-wait");
      if (wait) put(flow, 2, wait);
      const kept = document.getElementById("feStored");
      if (kept && pane.contains(kept)) put(flow, 3, kept);
    }
    // the Next Rev. card and the old Fail card of the page: the change goes through box 4 now
    const nr = pane.querySelector("[data-nextrev]");
    if (nr) { nr.dataset.sbChange = k === "sim2" ? "mould" : "part3d"; put(flow, 4, nr); }
    pane.querySelectorAll(":scope > [data-decide]").forEach((d) => d.remove());
    [1, 2, 3].forEach((n) => {
      const b = body(flow, n);
      const empty = ![...b.children].some((c) => !c.hasAttribute("data-sb-empty"));
      let e = b.querySelector("[data-sb-empty]");
      if (empty && !e) b.insertAdjacentHTML("beforeend", '<p class="note" data-sb-empty>Nothing to do in this box for this part\'s process.</p>');
      if (!empty && e) e.remove();
    });
  }

  // FEA: the page draws one block; its parts go to their boxes (called by parts.js after each drawing of the FEA block)
  function fea() {
    const fe = document.getElementById("feBox"), flow = fe?.closest(".sb-flow");
    if (!flow) return;
    for (const [part, n] of [["load", 1], ["result", 3]]) {
      body(flow, n).querySelectorAll(`[data-fe-part="${part}"]`).forEach((x) => { if (!fe.contains(x)) x.remove(); });
      fe.querySelectorAll(`[data-fe-part="${part}"]`).forEach((x) => body(flow, n).appendChild(x));
    }
    const fix = fe.querySelector("#feFix");
    if (fix) { body(flow, 4).querySelectorAll("#feFix").forEach((x) => x !== fix && x.remove()); fix.dataset.sbChange = "tool"; body(flow, 4).appendChild(fix); }
    [1, 3].forEach((n) => body(flow, n).querySelector("[data-sb-empty]")?.remove());
  }

  // ---------- states of the boxes, rule 1 ----------
  function stateText(flow, n, text, look) {
    const el = flow.querySelector(`.sb-box[data-box="${n}"] [data-sb-state]`);
    if (el.textContent !== text) el.textContent = text;
    flow.querySelector(`.sb-box[data-box="${n}"]`).dataset.look = look || "";
  }
  function states(k, flow, s, wait) {
    const has = (n) => [...body(flow, n).children].some((c) => !c.hasAttribute("data-sb-empty") && !c.hidden && (c.textContent.trim().length > 0));
    const result = k === "sim" ? !!document.getElementById("simOut")?.children.length
      : k === "sim2" ? !!document.getElementById("flowOut")?.children.length || !!s?.latest
      : !!document.querySelector('[data-fe-part="result"] table') || !!document.getElementById("feStored");
    const running = k === "fea" ? !!document.querySelector("[data-fea-running]") : k === "sim2" ? !!document.getElementById("flowJob")?.textContent.trim() && /running|%/i.test(document.getElementById("flowJob").textContent) : false;
    flow.classList.toggle("sb-waits", !!wait);
    flow.querySelectorAll("[data-sb-wait]").forEach((x) => x.remove());
    if (wait) {
      flow.insertAdjacentHTML("afterbegin", `<p class="sb-waitline" data-sb-wait>Waits for ${esc(wait)}. This step starts when the step before it is done (OK or Go with risk).</p>`);
      [1, 2, 3, 4].forEach((n) => stateText(flow, n, "waiting", "wait"));
      return;
    }
    const done = s && DONE.includes(s.state);
    stateText(flow, 1, has(1) ? (result || done ? "done" : "ready") : "", has(1) && (result || done) ? "done" : "");
    stateText(flow, 2, running ? "running" : result || s?.latest ? "done" : "to run", running ? "run" : result || s?.latest ? "done" : "");
    stateText(flow, 3, result || s?.latest ? (s?.state === "Fail" ? "failed" : s?.state === "Watch" ? "points to check" : "done") : "no result yet",
      result || s?.latest ? (s?.state === "Fail" ? "fail" : s?.state === "Watch" ? "watch" : "done") : "");
    stateText(flow, 4, !s || !s.latest ? "after the result" : done ? (s.state === "Risk" ? "done · risk accepted" : "done") : s.decision && !s.decision.closed ? "change chosen" : "your decision", done ? "done" : s?.latest ? "todo" : "");
  }
  // rule 1: the buttons that start this step are greyed while the step before is not done
  function lock(flow, wait) {
    flow.querySelectorAll("#simRun, #conceptRun, #flowForm button[type=submit], #feRun, #feRunAll").forEach((b) => {
      if (wait) { if (!b.disabled) { b.disabled = true; b.dataset.sbLocked = "1"; } b.title = `Waits for ${wait}`; }
      else if (b.dataset.sbLocked) { b.disabled = false; delete b.dataset.sbLocked; b.title = ""; }
    });
  }

  // ---------- box 4: the decision table ----------
  function downloads(k, s) {
    const p = cur(), id = p?.id;
    const links = {
      sim: [[`/api/parts/${id}/simulation/report.pdf`, "⬇ PDF report"], [`/api/parts/${id}/simulation/video`, "⬇ Video"]],
      sim2: s?.latest?.numbers?.run_id ? [[`/api/parts/${id}/sim-runs/${s.latest.numbers.run_id}/pdf`, "⬇ PDF report"], [`/api/parts/${id}/sim-runs/${s.latest.numbers.run_id}/video`, "⬇ Video"]] : [],
      fea: [[`/api/parts/${id}/steps/fea/${s?.latest?.rev ?? 0}/report.pdf`, "⬇ PDF report"]],
      analysis: [[`/api/parts/${id}/design-analysis.pdf`, "⬇ PDF report"]],
      design: [[`/api/parts/${id}/tool-design.pdf`, "⬇ Drawing set (PDF)"], [`/api/parts/${id}/tool-design.zip`, "⬇ Release pack (ZIP)"]],
    }[k] || [];
    // owner, 2 Jan 2027: every file of the done step here in its tab (video, PDF, STEP / CAD, Excel), from /step-files
    const all = window.PartTabs?.stepFiles?.(k) || [];
    return `<p class="downloads sb-downloads" data-sb-downloads>${links.map(([u, t]) => `<a class="btn btn-primary small" href="${esc(u)}">${esc(t)}</a>`).join(" ")}
      <button type="button" class="btn btn-outline small" data-ptab="files">All files of this step (Files)</button></p>
      <div data-sb-files="${k}">${all.length ? window.PartTabs.filesHtml(all) : ""}</div>
      <p class="note">The output pack uses these same files: they are not made again.</p>`;
  }

  function tableHtml(k, t, s) {
    const who = (d) => `${esc(d.by)}${d.at ? ` · ${esc(String(d.at).slice(0, 16).replace("T", " "))}` : ""}`;
    const name = `${NAME[k]} ${no(s.latest?.rev)}`;
    if (!t.points.length) {
      return DONE.includes(s.state) ? `<p class="sb-ok"><b>No points found: OK.</b> ${esc(name)} is done.</p>${downloads(k, s)}`
        : `<p class="note">${esc(name)}: ${esc(s.now || "no result to decide yet")}</p>`;
    }
    const d = t.decision;
    if (d && d.closed) {
      return `<p class="sb-ok"><b>${esc(name)} is done</b> · ${d.risk ? "you go with the risk on some points" : "you marked every point OK"} · ${who(d)}</p>
        <div class="table-wrap"><table class="cost-table sb-table" data-nofilter><thead><tr><th>#</th><th>Point</th><th>Level</th><th>Your decision</th><th>Reason</th></tr></thead><tbody>
        ${d.rows.map((r, i) => `<tr><td>${i + 1}</td><td>${esc(r.text)}</td><td>${esc(r.level)}</td><td><b>${esc(label(t, r.choice))}</b></td><td>${esc(r.reason || "—")}</td></tr>`).join("")}</tbody></table></div>
        ${downloads(k, s)}`;
    }
    const was = Object.fromEntries((d?.rows || []).map((r) => [r.key, r]));
    const open = t.open;
    return `<p><b>${esc(name)}: ${t.points.length} point${t.points.length === 1 ? "" : "s"} found.</b> Pick your decision for every row, then press <b>Apply</b>.
        ${d && !d.closed ? `<br/><span class="note">Saved ${who(d)}: ${esc(d.change.map((c) => label(t, c)).join(", "))}. Make the change below, then run the next revision.</span>` : ""}</p>
      <div class="table-wrap"><table class="cost-table sb-table" data-nofilter data-sb-table="${k}"><thead><tr><th>#</th><th>Point</th><th>Level</th><th>Your decision</th><th>Reason (optional)</th></tr></thead><tbody>
      ${t.points.map((p, i) => `<tr data-sb-key="${esc(p.key)}"><td>${i + 1}</td><td>${esc(p.text)}</td><td><span class="sb-level sb-${p.level === "Fail" ? "fail" : "watch"}">${esc(p.level)}</span></td>
        <td><select data-sb-choice aria-label="Decision for point ${i + 1}" ${open ? "" : "disabled"}><option value="">— choose —</option>
          ${t.choices.map((c) => `<option value="${c.value}"${was[p.key]?.choice === c.value ? " selected" : ""}${c.value === "tool" && p.can_correct === false ? ' title="not automatic for this part: change the tool design yourself"' : ""}>${esc(c.label)}</option>`).join("")}</select></td>
        <td><input data-sb-reason maxlength="500" placeholder="optional" value="${esc(was[p.key]?.reason || "")}" aria-label="Reason for point ${i + 1}" ${open ? "" : "disabled"} /></td></tr>`).join("")}</tbody></table></div>
      ${open ? `<p class="sb-actions"><button type="button" class="btn btn-outline small" data-sb-all="ok">All OK</button>
        <button type="button" class="btn btn-outline small" data-sb-all="risk">All Go with risk</button>
        <button type="button" class="btn btn-primary" data-sb-apply>Apply</button> <span class="status" data-sb-msg></span></p>` : ""}
      ${change(k, t, s)}`;
  }
  const label = (t, c) => (t.choices.find((x) => x.value === c) || {}).label || c;

  // the way to the change that was chosen, and the button that runs the next revision
  function change(k, t, s) {
    const d = t.decision;
    if (!d || d.closed || !d.change.length) return "";
    const next = no((s.latest?.rev ?? -1) + 1), parts = [];
    if (d.change.includes("part3d")) {
      parts.push(`<p><b>Part 3D change</b>: <button type="button" class="btn btn-primary small" data-sb-do="fix3d">Make the corrected 3D (app)</button>
        <button type="button" class="btn btn-outline small" data-sb-do="upload">Upload a new 3D</button></p>
        <p class="note">The app adds draft, cores out thick areas and thickens thin walls in one draft for you to approve; or upload the corrected part yourself on Input data.</p>`);
    }
    if (d.change.includes("mould")) parts.push('<p><b>Mould design change</b>: use <i>Fix mould design</i> (vent, overflow, cooling, added gate) or <i>Next Rev. and run</i> (gate) below.</p>');
    if (d.change.includes("tool")) parts.push("<p><b>Tool design correction</b>: use the correction below (thicker plate, pillars, bigger mould base).</p>");
    return `<div class="card sb-change" data-sb-changebox>${parts.join("")}
      <p><button type="button" class="btn btn-primary" data-sb-run>Run ${esc(SHORT[k])} ${esc(next)}</button>
        <span class="note">runs ${esc(NAME[k])} again on the changed data; ${esc(next)} opens in its own tab, ${esc(no(s.latest?.rev))} is kept.</span> <span class="status" data-sb-runmsg></span></p></div>`;
  }

  async function decision(k, flow, s) {
    const p = cur(), box = body(flow, 4), key = `${p.id}|${k}`;
    let out = box.querySelector(":scope > [data-sb-decision]");
    if (!out) { box.insertAdjacentHTML("afterbegin", '<div data-sb-decision></div>'); out = box.querySelector(":scope > [data-sb-decision]"); }
    const sig = s && s.latest ? `${p.id}|${s.latest.id}|${s.state}|${JSON.stringify(s.decision || null)}|${(s.open_lines || []).length}` : "";
    if (!sig) { out.innerHTML = '<p class="note">The decision table fills in when the result is there.</p>'; out.dataset.sig = ""; show(flow, null); return; }
    if (out.dataset.sig === sig) return;
    out.dataset.sig = sig;
    if (["Not run", "Out of date", "N/A"].includes(s.state)) { out.innerHTML = `<p class="note">${esc(NAME[k])} is ${esc(s.state.toLowerCase())}: the decision table fills in when it has run.</p>`; show(flow, null); return; }
    let t;
    try { t = await api(`/api/parts/${p.id}/steps/${STEP[k]}/decision`); } catch (err) { out.innerHTML = `<p class="status">${esc(err.message)}</p>`; return; }
    if (cur()?.id !== p.id || out.dataset.sig !== sig) return;
    tables[key] = t;
    out.innerHTML = tableHtml(k, t, s);
    show(flow, t.decision && !t.decision.closed ? t.decision.change : null);
  }
  // the blocks of a change (Fix mould design, Next Rev., FEA correction) show only when that change was chosen
  function show(flow, change) {
    flow.querySelectorAll('[data-sb-change]').forEach((el) => {
      const want = change && (change.includes(el.dataset.sbChange) || (el.dataset.sbChange === "part3d" && change.includes("part3d")));
      el.hidden = !want;
    });
  }

  // a Watch step without boxes (Design analysis, Tool design): the decision table as one card at the top of its page
  function card(k, pane, s) {
    let c = pane.querySelector(":scope > [data-sb-card]");
    const need = s && s.latest && ["Watch", "Fail", "OK", "Risk"].includes(s.state);
    if (!need) { c?.remove(); return; }
    if (!c) {
      pane.insertAdjacentHTML("afterbegin", `<section class="sb-box sb-card" data-sb-card="${k}" data-tab="${k}"><h3 class="sb-head"><span class="sb-no">✓</span><span class="sb-title">Decision · ${esc(NAME[k])}</span><span class="sb-state" data-sb-state></span></h3><div class="sb-body"></div></section>`);
      c = pane.querySelector(":scope > [data-sb-card]");
    }
    const done = DONE.includes(s.state);
    c.querySelector("[data-sb-state]").textContent = done ? "done" : "your decision";
    c.dataset.look = done ? "done" : "todo";
    const flow = { querySelector: (q) => (q.includes('data-box="4"') ? c.querySelector(".sb-body") : c.querySelector(q)), querySelectorAll: (q) => c.querySelectorAll(q) };
    decision(k, { querySelector: flow.querySelector, querySelectorAll: flow.querySelectorAll }, s);
  }

  // ---------- drawn by PartTabs after the steps are read ----------
  function draw(k, pane, s, wait) {
    if (!pane || !cur() || cur().is_assembly) return;
    if (!TITLES[k]) return void card(k, pane, s);
    const flow = shell(k, pane);
    fill(k, pane, flow);
    states(k, flow, s, wait);
    lock(flow, wait);
    if (!wait) decision(k, flow, s);
    else show(flow, null);
  }

  // ---------- clicks ----------
  document.addEventListener("click", async (e) => {
    const all = e.target.closest("[data-sb-all]");
    if (all) {
      const tb = all.closest("[data-sb-decision]")?.querySelector("[data-sb-table]") || all.closest(".sb-body")?.querySelector("[data-sb-table]");
      tb?.querySelectorAll("select[data-sb-choice]").forEach((x) => { x.value = all.dataset.sbAll; });
      return;
    }
    if (e.target.closest("[data-sb-apply]")) return void apply(e.target.closest("[data-sb-apply]"));
    const doit = e.target.closest("[data-sb-do]");
    if (doit) {
      if (doit.dataset.sbDo === "fix3d") {
        if (typeof partFixLoad === "function") { partFixLoad(null); document.getElementById("fixBox")?.scrollIntoView({ block: "center" }); }
        else document.getElementById("pfOpen")?.click();
      } else window.PartTabs?.open("input");
      return;
    }
    const run = e.target.closest("[data-sb-run]");
    if (run) return void runNext(run);
  });

  async function apply(btn) {
    const root = btn.closest("[data-sb-decision]"), tb = root.querySelector("[data-sb-table]"), msg = root.querySelector("[data-sb-msg]");
    const k = tb.dataset.sbTable, p = cur();
    const rows = [...tb.querySelectorAll("tr[data-sb-key]")].map((tr) => ({ key: tr.dataset.sbKey, choice: tr.querySelector("[data-sb-choice]").value,
      reason: tr.querySelector("[data-sb-reason]").value.trim() }));
    const missing = rows.filter((r) => !r.choice).length;
    if (missing) { msg.textContent = `Pick a decision in the dropdown of every row first (${missing} row${missing === 1 ? "" : "s"} empty).`; return; }
    btn.disabled = true;
    msg.textContent = "Saving…";
    try {
      const r = await api(`/api/parts/${p.id}/steps/${STEP[k]}/decision`, { method: "POST", body: JSON.stringify({ rows }) });
      root.dataset.sig = "";
      window.PartTabs?.steps?.(r.status);
      if (k === "fea" && typeof feaLoad === "function") feaLoad(true);       // the lines to correct and the correction button
    } catch (err) { msg.textContent = err.message; btn.disabled = false; }
  }

  // "Run SIM1 Rev.01": the step runs again on the changed data; its next revision opens as its own tab (the old one is kept)
  async function runNext(btn) {
    const k = window.PartTabs?.active?.(), p = cur(), msg = btn.parentElement.querySelector("[data-sb-runmsg]");
    btn.disabled = true;
    msg.textContent = "Running…";
    try {
      if (k === "sim") {
        const r = document.getElementById("simRun");
        if (r) { r.disabled = false; r.click(); }
        await new Promise((ok) => setTimeout(ok, 1500));
      } else if (k === "sim2") {
        let j = await api(`/api/parts/${p.id}/flow-simulation`, { method: "POST", body: JSON.stringify({ gate_from: "design", video: true }) });
        while (["queued", "running"].includes(j.status)) {
          msg.textContent = `Simulation 2 is running: ${Math.round(j.pct || 0)} %`;
          await new Promise((ok) => setTimeout(ok, 2000));
          j = await api(`/api/parts/${p.id}/sim-jobs/${j.id}`);
        }
      } else if (k === "fea") {
        document.getElementById("feRun")?.click();
      }
      window.PartTabs?.steps?.(await api(`/api/parts/${p.id}/steps`));
      msg.textContent = "Done: the new revision is open.";
    } catch (err) { msg.textContent = err.message; }
    finally { btn.disabled = false; }
  }

  return { draw, fea, STEP, NAME, DONE };
})();
