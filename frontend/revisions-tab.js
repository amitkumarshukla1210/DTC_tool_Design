// Revisions tab (stage 78b part A): every step of the part's flow with its state now and its revisions; Fix / Go with risk on a
// failed check; the automatic re-run of out-of-date steps; the set revisions (output packs). Also the red banner the Tool BOM
// and Output tabs show while a failed check blocks them.
window.RevTab = (function () {
  const $ = (id) => document.getElementById(id);
  const api = (...a) => window.DTC.api(...a);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // no red anywhere (owner's rule): a failed check and an accepted risk are dark grey with white text
  const COLOR = { Pass: "#dcfce7", Watch: "#fef9c3", Fail: "#374151", Risk: "#6b7280", "Out of date": "#e5e7eb", "Not run": "#ffffff", "N/A": "#f3f4f6" };
  const TEXT = { Fail: "#ffffff", Risk: "#ffffff" };
  const SHORT = { design_analysis: "Design analysis", strip_layout: "Strip", stage_drawings: "Stage drawings", gross_weight: "Gross wt", sim1: "Sim 1", tool_design: "Tool design",
    sim2: "Sim 2", process_params: "Process", fea: "FEA", tool_bom: "BOM", tool_cost: "Tool cost", output: "Output" };
  let pid = null, timer = null;

  const block = () => `<div class="card" id="revBox" data-tab="revisions"><p class="note">Loading the revisions…</p></div>`;
  const rev = (r) => (r == null ? "—" : `Rev${String(r).padStart(2, "0")}`);
  const pill = (s) => `<span class="rev-pill" style="background:${COLOR[s] || "#fff"};color:${TEXT[s] || "inherit"};border:1px solid #d1d5db;border-radius:10px;padding:1px 8px;white-space:nowrap">${esc(s)}</span>`;

  function banner(g) {
    if (!g) return "";
    const lines = [];
    if (g.blocked?.length) lines.push(`<b>${esc(g.message)}</b> <button class="btn small" type="button" data-ptab="revisions">Open Revisions</button>`);
    for (const w of g.warnings || []) lines.push(`! ${esc(w)}`);
    if (!lines.length) return "";
    return `<div class="rev-banner" style="background:#374151;border:1px solid #111827;color:#ffffff;padding:8px 12px;border-radius:6px;margin:6px 0">${lines.join("<br/>")}</div>`;
  }

  function draw(st) {
    window.PartTabs?.steps?.(st);                              // part page: the revisions of every step, the steps on the left
    const pack = $("revPackBanner");
    if (pack) pack.innerHTML = banner(st.gate);
    const box = $("revBox");
    if (!box) return;
    const run = st.runner || {};
    const runTxt = run.running ? `Running out-of-date steps: <b>${esc(run.step || "")}</b> (${esc(run.why || "")})`
      : run.message ? `${esc(run.message)}${run.finished ? ` · ${esc(run.finished)}` : ""}` : "";
    const errs = (run.errors || []).map((e) => `<li>${esc(SHORT[e.step] || e.step)}: ${esc(e.error)}</li>`).join("");
    const rows = st.steps.map((s) => {
      const l = s.latest || {};
      const mf = Object.entries(l.made_from || {}).map(([k, v]) => `${esc(SHORT[k] || k)} ${rev(v)}`).join(", ");
      const act = s.check && s.state === "Fail" ? `<div style="margin-top:4px"><button class="btn small" type="button" data-revfix="${s.step}">Fix</button>
          <button class="btn btn-outline small" type="button" data-revrisk="${s.step}">Go with risk</button></div>` : "";
      const risk = s.risk ? `<div class="note" style="color:#111827;font-weight:600">Risk accepted by ${esc(s.risk.accepted_by)} on ${esc(String(s.risk.accepted_at).slice(0, 16))}: ${esc(s.risk.reason)}</div>` : "";
      const older = (s.revisions || []).slice(1).map((r) => `<tr><td>${rev(r.rev)}</td><td>${pill(r.result)}</td><td>${esc(r.detail)}</td>
        <td>${Object.entries(r.made_from || {}).map(([k, v]) => `${esc(SHORT[k] || k)} ${rev(v)}`).join(", ")}</td><td>${esc(r.change)}</td>
        <td>${esc(r.created_by)} ${esc(String(r.created_at || "").slice(0, 16).replace("T", " "))}</td></tr>`).join("");
      return `<tr><td><b>${esc(s.label)}</b></td><td>${pill(s.state)}${act}</td><td>${rev(l.rev)}${l.result && l.result !== s.state ? ` · ${esc(l.result)}` : ""}</td>
        <td>${esc(s.state === "Out of date" || s.state === "Not run" ? s.now : l.detail || s.now)}${risk}</td><td>${mf}</td><td>${esc(l.change || "")}</td>
        <td>${esc(l.created_by || "")} ${esc(String(l.created_at || "").slice(0, 16).replace("T", " "))}</td></tr>
        ${older ? `<tr><td></td><td colspan="6"><details><summary class="note">${s.revisions.length - 1} earlier revision(s)</summary>
          <table class="cost-table"><tbody>${older}</tbody></table></details></td></tr>` : ""}`;
    }).join("");
    const sets = (st.sets || []).map((x) => `<tr><td><b>${esc(x.rev)}</b></td><td>${esc(x.status)}</td>
      <td>${Object.entries(x.steps || {}).map(([k, v]) => `${esc(SHORT[k] || k)} ${rev(v.rev)} ${esc(v.result)}`).join(", ") || '<span class="note">made before stage 78b</span>'}</td>
      <td>${((x.gate || {}).warnings || []).map(esc).join("<br/>")}</td><td>${esc(x.created_by)} ${esc(String(x.created_at || "").slice(0, 16).replace("T", " "))}</td></tr>`).join("");
    const risks = (st.risks || []).map((r) => `<tr><td>${esc(r.label)} ${rev(r.step_rev)}</td><td>${esc(r.detail)}</td><td>${esc(r.reason)}</td>
      <td>${esc(r.accepted_by)} ${esc(String(r.accepted_at).slice(0, 16))}</td><td>${r.closed_at ? `closed ${esc(String(r.closed_at).slice(0, 16))}: ${esc(r.closed_note)}` : '<b>OPEN</b>'}</td></tr>`).join("");
    box.innerHTML = `<h3 class="block-title" style="margin-top:0">Revisions · every step with its own revisions</h3>
      <p class="note">A step gets a new revision only when its own input or its result changes. <b>Out of date</b> = made on older data:
      it runs again by itself. A failed check (Simulation 1, Simulation 2, FEA) blocks the Tool BOM, cost and output until you choose
      <b>Fix</b> or <b>Go with risk</b>; the FEA is decided line by line on its page.</p>
      ${banner(st.gate)}
      <p class="status">${runTxt} <button class="btn btn-outline small" type="button" id="revRun" ${run.running ? "disabled" : ""}>Run out-of-date steps now</button>
        <a class="btn btn-outline small" href="/api/parts/${pid}/revisions.pdf">Revisions and checks (PDF)</a></p>
      ${errs ? `<ul class="note">${errs}</ul>` : ""}
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Step</th><th>State now</th><th>Latest</th><th>Result / numbers</th>
        <th>Made from</th><th>What changed</th><th>Who / when</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${risks ? `<h3 class="block-title">Risks accepted (kept for ever)</h3><div class="table-wrap"><table class="cost-table"><thead><tr><th>Check</th>
        <th>Failed with</th><th>Reason</th><th>By / on</th><th>Closed</th></tr></thead><tbody>${risks}</tbody></table></div>` : ""}
      <h3 class="block-title">Set revisions · Tool / Mould Rev = cost Rev = output pack Rev</h3>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Rev</th><th>Status</th><th>Made from</th><th>Warnings</th><th>Who / when</th></tr></thead>
        <tbody>${sets || '<tr><td colspan="5" class="empty">No output pack yet.</td></tr>'}</tbody></table></div>
      <p class="status" id="revMsg"></p>`;
    clearTimeout(timer);
    if (run.running) timer = setTimeout(() => load({ id: pid }), 5000);
  }

  // One question at a time: every tab click and every finished calculation asks for the steps. Up to ten of them waited side by side
  // (owner, 26 Dec 2026: "FEA no data, Files no data"): a browser sends six requests at once, so the FEA and Files pages stood in line
  let asking = null, more = false;
  async function load(p) {
    if (!p || !$("revBox")) return;
    pid = p.id;
    if (asking === p.id) { more = true; return; }
    asking = p.id;
    more = false;
    await ask(p);
    if (asking !== p.id) return;
    asking = null;
    if (more) load({ id: pid });
  }
  async function ask(p) {
    try {
      const st = await api(`/api/parts/${p.id}/steps`);
      if (st.part_id === pid) draw(st);
    } catch (err) {
      $("revBox").innerHTML = `<p class="note">Revisions could not be read: ${esc(err.message)}</p>`;
    }
  }

  document.addEventListener("click", async (e) => {
    const msg = (t) => { if ($("revMsg")) $("revMsg").textContent = t; };
    if (e.target.id === "revRun") {
      await api(`/api/parts/${pid}/steps/run`, { method: "POST" }).catch((err) => msg(err.message));
      return load({ id: pid });
    }
    const fix = e.target.closest("[data-revfix]");
    if (fix) {
      try {
        const r = await api(`/api/parts/${pid}/steps/${fix.dataset.revfix}/fix`, { method: "POST", body: JSON.stringify({}) });
        msg(r.how);
        window.PartTabs?.open(fix.dataset.revfix === "sim2" ? "sim2" : r.tab);
      } catch (err) { msg(err.message); }
      return;
    }
    const risk = e.target.closest("[data-revrisk]");
    if (risk) {
      const reason = prompt(`Go with risk${risk.dataset.revrisk === "fea" ? " for every failed line without a decision" : ""}: write the reason (kept for ever, with your name and the date)`);
      if (!reason) return;
      try {
        draw(await api(`/api/parts/${pid}/steps/${risk.dataset.revrisk}/risk`, { method: "POST", body: JSON.stringify({ reason }) }));
        msg("Risk accepted: the Tool BOM, cost and output are made, with the risk warning.");
      } catch (err) { msg(err.message); }
    }
  });

  return { block, load, banner };
})();
