// Part page → Tool design: Mould cooling (cooling_design.py). Shown for every injection mould. It changes no cost until
// "Use this cooling design" is pressed. The calculation runs in the background; the other pages and tabs stay free.
window.CoolingDesign = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const f = (v, d = 1) => (v == null || !isFinite(v) ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d }));
  const inr = (v, d = 0) => (v == null ? "—" : `₹ ${f(v, d)}`);
  const $ = (id) => document.getElementById(id);
  const api = (url, opt) => window.DTC.api(url, opt);
  let part = null, st = null, busy = false, timer = 0;

  const block = () => '<div class="card" id="clBox" data-tab="design"></div>';
  const url = (x = "") => `/api/parts/${part.id}/cooling${x}`;
  const post = (x, body) => api(url(x), { method: "POST", body: JSON.stringify(body || {}) });

  async function load(p) {
    part = p;
    clearTimeout(timer);
    const box = $("clBox");
    if (!box) return;
    try { st = await api(url()); } catch (e) { box.innerHTML = head() + `<p class="cl-warn">${esc(e.message)}</p>`; return; }
    if (part?.id !== p.id || !$("clBox")) return;
    if (!st.applies) { box.remove(); return; }
    draw();
    if (st.job) follow(st.job);
    else if (st.shown && !st.result) first(p);         // on by default: worked out by itself when the tool design is there
  }

  async function first(p) {
    let kept = false;
    try { kept = !!(await api(`/api/parts/${p.id}/tool-design/kept`)).kept; } catch { kept = false; }
    if (part?.id !== p.id || !$("clBox") || !st.shown) return;
    if (kept) return run();
    if ($("clJob")) $("clJob").innerHTML = '<p class="note">The cooling lines are worked out by themselves when the tool design above is ready.</p>';
    timer = setTimeout(() => first(p), 5000);
  }

  const head = () => '<h3 class="block-title" style="margin-top:0">Mould cooling</h3>';
  const badge = (s) => `<span class="cl-badge cl-${esc(s.replace(" ", "-"))}">${esc(s)}</span>`;
  const table = (cols, rows, cls = "") => `<div class="table-wrap"><table class="cost-table ${cls}"><thead><tr>${cols.map((c) => `<th${c[1] ? ' class="num"' : ""}>${c[0]}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((v, i) => `<td${cols[i][1] ? ' class="num"' : ""}>${v}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;

  function form(r) {
    const inp = st.inputs || {}, D = st.defaults;
    const val = (s, k) => (inp[s]?.[k] ?? "");
    const side = (s, name) => {
      const x = r?.sides?.[s];
      const field = (k, label, start) => `<label>${label}<input type="number" step="any" data-cl="${s}.${k}" value="${esc(val(s, k))}" placeholder="${esc(start ?? "")}" /></label>`;
      return `<fieldset class="cl-side"><legend>${name}</legend>
        ${field("d_mm", "Line diameter, mm", D.cl_line_d_mm)}${field("depth_mm", "Line centre to part surface, mm", D.cl_depth_mm)}${field("gap_mm", "Gap between lines, mm", D.cl_gap_mm)}
        <label>Direction<select data-cl="${s}.direction"><option value="">${x ? `Suggested: along the ${x.direction}` : "Suggested by the software"}</option><option value="length" ${val(s, "direction") === "length" ? "selected" : ""}>Along the length</option>
          <option value="width" ${val(s, "direction") === "width" ? "selected" : ""}>Along the width</option></select></label>
        ${field("circuits", "Number of circuits", x?.circuits ?? "auto")}${field("water_in_c", "Water inlet temperature, °C", x?.water_auto_c ?? "auto")}
        ${field("flow_l_min", "Flow per circuit, L/min", x ? `up to ${x.flow_l_min}` : "auto")}
        <label>Own line positions, mm (part x or y)<input type="text" data-cl="${s}.lines_at" value="${esc((val(s, "lines_at") || []).join?.(", ") || "")}" placeholder="placed by the software" /></label>
        ${s === "core" ? `<label class="cl-tick"><input type="checkbox" data-cl="core.deep_baffles" ${val("core", "deep_baffles") === false ? "" : "checked"} /> Baffles when the core is deep</label>` : ""}</fieldset>`;
    };
    return `<details class="cl-form" id="clForm"><summary>Change the values</summary>
      <p class="note">Grey numbers are the starting values from Master data → Design rules (Example). Type a number to change one; leave it blank to keep the suggestion.</p>
      <div class="cl-sides">${side("cavity", "Cavity side")}${side("core", "Core side")}
        <fieldset class="cl-side"><legend>Ejector pins in the fixed half and your prices</legend>
          <label>Pins: x y diameter ; next pin<input type="text" data-cl="fixed_pins" value="${esc((inp.fixed_pins || []).map((p) => p.join(" ")).join("; "))}" placeholder="only for reverse ejection" /></label>
          ${[["hose_inr", "Cooling hose, ₹ each"], ["insert_inr", "Machine and fit one high-conductivity insert, ₹"], ["conformal_inr", "Conformal insert, ₹ each"], ["leak_inr", "Leak test of the mould, ₹"]]
            .map(([k, t]) => `<label>${t}<input type="number" step="any" min="0" data-cl="${k}" value="${esc(inp[k] ?? "")}" placeholder="no price: not in the cost" /></label>`).join("")}
        </fieldset></div>
      <button type="button" class="btn btn-primary small" data-cla="run">Calculate again</button>
      <button type="button" class="btn btn-outline small" data-cla="reset">Back to the starting values</button></details>`;
  }

  function read() {
    const out = { local: {} };
    document.querySelectorAll("#clBox [data-cl]").forEach((el) => {
      const [a, b] = el.dataset.cl.split(".");
      const v = el.type === "checkbox" ? (el.checked ? null : false) : el.value.trim();
      if (v === "" || v == null) return;
      if (b) (out[a] = out[a] || {})[b] = v; else out[a] = v;
    });
    document.querySelectorAll("#clBox [data-cllocal]").forEach((el) => { if (el.value) out.local[el.dataset.cllocal] = el.value; });
    return out;
  }

  function results(r) {
    const m = r.money, n = r.new, t = r.today, c = r.cored;
    const cols = [["", 0], ...(t ? [["Mould cooling today", 1]] : []), ["New layout", 1], ...(c ? [["New layout, thick areas cored out", 1]] : [])];
    const line = (name, get, d = 1, u = "") => [name, ...[t, n, c].filter((x) => x).map((x) => { const v = get(x); return v == null ? "—" : (typeof v === "string" ? v : f(v, d) + u); })];
    const cost = new Map([[t, m.part_today_inr], [n, m.part_new_inr], [c, m.part_cored_inr]]);
    const far = (x) => x.beyond && "far too long";
    const compare = table(cols, [
      line("Cooling time", (x) => far(x) || x.cooling_s, 1, " s"), line("<b>Cycle time</b>", (x) => far(x) || x.cycle_s, 1, " s"), line("Heat to remove", (x) => x.heat_kw, 2, " kW"),
      line("Cavity side steel", (x) => x.cavity_c, 0, " °C"), line("Core side steel", (x) => x.core_c, 0, " °C"), line("Difference between the halves", (x) => x.halves_dt_c, 1, " °C"),
      line("Part cost", (x) => inr(cost.get(x), 2))], "cl-compare");
    const now = `<div class="cl-cards">
      <div><small>Cycle in the costing now</small><b>${f(m.cycle_typed || r.costing_cycle_s)} s</b><span>${inr(m.part_now_inr, 2)} per part</span></div>
      <div><small>Cycle with the new layout</small><b>${f(n.cycle_s)} s</b><span>${inr(m.part_new_inr, 2)} per part</span></div>
      <div><small>${(m.save_part_inr ?? 0) >= 0 ? "Saving against the costing now" : "More than the costing now"}</small><b>${inr(Math.abs(m.save_part_inr ?? 0), 2)} per part</b>
        <span>${m.annual ? `${inr(Math.abs(m.save_year_inr))} per year at ${f(m.annual, 0)} parts` : "Type the annual volume to see it per year"}</span></div>
      <div><small>Added to the mould cost</small><b>${inr(m.tool_add_inr)}</b><span>${inr(m.tool_now_inr)} → ${inr(m.tool_new_inr)}</span></div></div>`;
    const why = t?.beyond ? `<p class="cl-warn">The first-cut cooling of the mould design (${esc(r.today_in.cavity.lines + r.today_in.core.lines)} lines) is far too little for this part: its cycle is outside the range of
      these formulas, so no saving against it is shown. The costing still counts with ${f(r.costing_cycle_s)} s.</p>` : t && t.cycle_s > r.costing_cycle_s * 1.02 ? `<p class="cl-warn">The costing counts with a mould at ${f(r.base.mould_c, 0)} °C. The cooling lines the mould has today would leave it at about ${f(t.mould_c, 0)} °C,
      so its real cycle would be nearer to ${f(t.cycle_s)} s than ${f(r.costing_cycle_s)} s. The new layout gives about ${f(n.cycle_s)} s.
      ${m.save_today_part_inr > 0 ? `Against that the new layout saves ${inr(m.save_today_part_inr, 2)} per part${m.save_today_year_inr ? `, ${inr(m.save_today_year_inr)} per year` : ""}.` : ""}</p>` : "";
    const cold = r.coldest.cycle_s < n.cycle_s - 0.2 ? `<p class="note"><b>Faster still:</b> with water of ${f(r.coldest.water_in_c, 0)} °C (the dew point) the same lines give about ${f(r.coldest.cycle_s)} s
      and ${inr(m.part_cold_inr, 2)} per part. Check gloss, weld lines and warpage in a trial first.</p>` : "";
    const local = r.local.length ? table([["Place x, y, z, mm", 0], ["Why", 0], ["Local cooling", 0], ["Cycle this place needs: lines only", 1], ["with local cooling", 1]],
      r.local.map((s) => [s.at.map((x) => f(x, 0)).join(", "), esc(s.why) + (s.note ? `<br/><span class="note">${esc(s.note)}</span>` : ""),
        `<select data-cllocal="${esc(s.id)}"><option value="">Suggested: ${esc(s.auto ? st.kinds[s.kind] : "by the software")}</option>${Object.entries(st.kinds).map(([k, v]) => `<option value="${k}" ${!s.auto && s.kind === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`,
        s.before ? `${f(s.before.cycle_s)} s` : "—", s.after ? `${f(s.after.cycle_s)} s` : "—"]))
      : "<p>No hot spot or thick area found.</p>";
    return `${now}${why}${cold}
      <h4>Comparison</h4>${compare}<p>${esc(r.halves_risk.text)}</p>
      <h4>Hot spots and local cooling</h4><p class="note">From ${esc(r.spot_source)}. All on the core side.</p>${local}
      ${r.local.length ? '<p class="note">These times are for the thick place alone, until its middle is solid. They are not in the cycle or the cost. Coring the place out helps more than water.</p>' : ""}
      <h4>Circuits</h4>${table([["No.", 0], ["Side", 0], ["Used for", 0], ["Lines", 1], ["Length, m", 1], ["Flow, L/min", 1], ["Water in, °C", 1], ["Reynolds", 1], ["Pressure drop, bar", 1], ["Water rise, °C", 1], ["Result", 0]],
        r.circuits.map((x) => [x.no, esc(x.side), esc(x.role), x.lines.length, f(x.len_mm / 1000, 2), f(x.flow_l_min), f(x.water_in_c, 0), f(x.reynolds, 0), f(x.pressure_bar, 2), f(x.dt_c, 1),
          badge(x.status) + (x.why.length ? `<br/><span class="note">${esc(x.why.join(" "))}</span>` : "")]))}
      <h4>Clash check</h4>${table([["Mould parts", 0], ["Result", 0], ["Detail", 0]], r.checks.map((x) => [esc(x.group), badge(x.state), esc(x.text)]))}
      <h4>How the lines are made and what they cost</h4>${table([["Step", 0], ["How", 0], ["Quantity", 1], ["Machine", 0], ["Hours", 1], ["Cost", 1]],
        r.making.map((x) => [esc(x.step), esc(x.how), x.qty, esc(x.machine), x.hours ? f(x.hours) : "", x.inr == null ? `<span class="note">${esc(x.blank)}</span>` : inr(x.inr)]))}
      <p class="note">Direct cost ${inr(m.direct_inr)}; with the overhead and profit of the mould cost ${inr(m.tool_add_inr)}. Rates and hours from Master data (Example).</p>
      <details><summary>Formulas and sources</summary><p class="note">In the PDF and the Excel: every calculation with its formula, the numbers of this part and its source.</p></details>`;
  }

  function draw() {
    const box = $("clBox"), r = st.result;
    if (!box) return;
    const open = $("clForm")?.open;
    if (!st.shown) {
      box.innerHTML = `${head()}<p>The cooling design is switched off for this part. The cost is as without it.</p><button type="button" class="btn btn-outline small" data-cla="on">Switch on</button>`;
      return;
    }
    const blocked = r && (r.checks.some((c) => c.state === "clash") || r.circuits.some((c) => c.status === "fail"));
    const same = st.used && st.same_as_used;
    box.innerHTML = `${head()}
      <p>${st.used ? `<b>In the cost:</b> the cycle of ${f(st.used_cycle_s)} s and the cooling lines${st.used_by ? `, by ${esc(st.used_by)}` : ""}. The tool design drawings above still show the first-cut lines; give the toolmaker the PDF and STEP from here.` : "<b>Not in the cost.</b> Nothing changes in the part or mould cost until you press the button."}</p>
      ${st.used_old ? '<p class="cl-warn">A cooling design was in the cost, but the part, material or cavities changed. It is not counted any more. Calculate again and use it again.</p>' : ""}
      ${st.message ? `<p class="cl-warn" data-cl-cycle>${esc(st.message.text)}</p>` : ""}
      ${r && !st.current ? '<p class="cl-warn">The part, the mould or the rules changed after this result. Calculate again.</p>' : ""}
      ${r ? r.warnings.map((w) => `<p class="cl-warn">${esc(w)}</p>`).join("") : ""}
      <div id="clJob"></div>
      ${r ? `<p class="cl-actions">
        <button type="button" class="btn btn-primary small" data-cla="use" ${!st.current || blocked || same ? "disabled" : ""}>${same ? "This cooling design is in the cost" : "Use this cooling design"}</button>
        ${st.used || st.used_old ? '<button type="button" class="btn btn-outline small" data-cla="undo">Take it out of the cost</button>' : ""}
        <a class="btn btn-outline small" target="_blank" rel="noopener" href="${url("/view.html")}">3D view</a>
        <a class="btn btn-outline small" href="${url("/lines.pdf")}">PDF drawing</a><a class="btn btn-outline small" href="${url("/lines.step")}">STEP</a><a class="btn btn-outline small" href="${url("/lines.xlsx")}">Excel</a></p>
        ${blocked ? "<p class=\"note\">It can be used when no clash and no failed circuit is left.</p>" : ""}${results(r)}` : ""}
      ${form(r)}
      <p class="note"><b>${esc(st.note)}</b></p>
      <button type="button" class="btn btn-outline small" data-cla="off">Switch off for this part</button> <span class="status" id="clStatus"></span>`;
    if (open) $("clForm").open = true;
  }

  function progress(j) {
    const el = $("clJob");
    if (!el) return;
    el.innerHTML = `<progress max="100" value="${j.pct}" style="width:100%"></progress><p class="note">${esc(j.text)} · ${j.pct} % · ${f(j.elapsed_s, 0)} s
      <button type="button" class="btn btn-outline small" data-cla="cancel" data-job="${esc(j.id)}" ${j.text === "Stopping" ? "disabled" : ""}>Cancel</button></p>`;
  }

  async function follow(j) {
    const p = part;
    if (j.status === "failed" || j.status === "stopped") {
      busy = false;
      if ($("clJob")) $("clJob").innerHTML = `<p class="cl-warn">${j.status === "failed" ? esc(j.error) : "Cancelled. The last result stays."}</p><button type="button" class="btn btn-outline small" data-cla="run">Calculate</button>`;
      return;
    }
    if (j.status === "done") { busy = false; return load(p); }
    progress(j);
    timer = setTimeout(async () => {
      if (part?.id !== p.id || !$("clBox")) { busy = false; return; }
      try { follow(await api(`/api/parts/${p.id}/sim-jobs/${j.id}`)); } catch (e) { follow({ status: "failed", error: e.message }); }
    }, 1200);
  }

  async function run(inputs) {
    if (busy) return;
    busy = true;
    try { await follow(await post("", { inputs: inputs || st?.inputs || {} })); } catch (e) { follow({ status: "failed", error: e.message }); }
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest?.("#clBox [data-cla]");
    if (!b) return;
    const a = b.dataset.cla;
    if (a === "run") return run(read());
    if (a === "reset") return run({});
    if (a === "cancel") { b.disabled = true; await api(`/api/parts/${part.id}/sim-jobs/${b.dataset.job}/stop`, { method: "POST" }).catch(() => {}); return; }
    b.disabled = true;
    const say = (t) => { if ($("clStatus")) $("clStatus").textContent = t; };
    say("Saving…");
    try {
      const was = st.used;
      st = await post(`/${a}`);
      if (was !== st.used || a === "use") { await window.PartTools.reopen(part.id); await window.PartTools.makeDesign(); return; }       // the costs on the page are the new ones
      draw();
      if (a === "on" && !st.result) run();
    } catch (err) { draw(); if ($("clJob")) $("clJob").innerHTML = `<p class="cl-warn">${esc(err.message)}</p>`; }
  });
  document.addEventListener("change", (e) => { if (e.target.matches?.("#clBox [data-cllocal]")) run(read()); });

  return { block, load };
})();
