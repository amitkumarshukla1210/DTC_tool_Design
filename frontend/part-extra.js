// Part page (stage 73): the Tool BOM, Output (files) and History tabs. Each is drawn from its own endpoint when the tab opens:
// GET /api/parts/{id}/tool-bom, /outputs, /timeline (+ /timeline/compare). Every value is the stored one (master data / trace).
window.PartExtra = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const api = (...a) => window.DTC.api(...a);
  const num = (v, d = 0) => (v == null || v === "" ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d }));
  const inr = (v, d = 0) => (v == null ? "—" : `₹ ${num(v, d)}`);
  const lakh = (v) => (v == null ? "—" : Math.abs(v) >= 1e5 ? `₹ ${num(v / 1e5, 2)} lakh` : inr(v));
  const when = (t) => String(t || "").slice(0, 16).replace("T", " ");
  let part = null, loaded = {}, hist = null, filt = "all";
  // stage 74: a 3D / 2D output opens in the viewer (new window); "" when the file has no viewer
  const view = (href, label) => { const name = String(href).split("?")[0]; const OP = window.OutputPacks;
    return OP && OP.viewType(name) ? OP.viewUrl(href, name, label || name.split("/").pop()) : ""; };

  // the new tabs get their own blocks once per draw (layout puts them in their panes)
  function blocks(ps, p) {
    if (!p || part?.id !== p.id || !ps.bom.querySelector("#tbBox")) loaded = {};
    part = p;
    if (!ps.bom.querySelector("#tbBox")) ps.bom.insertAdjacentHTML("afterbegin", '<div class="card" id="tbBox"><p class="note">Opening the tool BOM…</p></div>');
    if (!ps.files.querySelector("#ofBox")) ps.files.insertAdjacentHTML("afterbegin", '<div class="card" id="ofBox"><p class="note">Opening the outputs…</p></div>');
    // stage 77: Design analysis (before Tool design) for a part with a 3D file and a tool of its own
    if (ps.analysis && !ps.analysis.querySelector("#daBox") && window.DesignAnalysis && !p.is_assembly && p.revisions?.[0]?.file_id) {
      ps.analysis.insertAdjacentHTML("afterbegin", window.DesignAnalysis.block());
    }
    if (ps.stages && !ps.stages.querySelector("#sgBox") && window.StageDrawings && p.sheet && !p.sheet.problem) {
      ps.stages.insertAdjacentHTML("afterbegin", window.StageDrawings.block());
    }
    if (window.CoolingDesign && !ps.design.querySelector("#clBox") && ps.design.querySelector("#tdBox") && ["plastic"].includes(p.tool?.live?.part_type || p.tool?.latest?.part_type)) {
      ps.design.insertAdjacentHTML("beforeend", window.CoolingDesign.block());      // Mould cooling: injection moulds
    }
    if (window.SeparateInserts && !ps.design.querySelector("#siBox") && ps.design.querySelector("#tdBox") && ["plastic", "die_casting", "sheet_metal", "forging"].includes(p.tool?.live?.part_type || p.tool?.latest?.part_type)) {
      ps.design.insertAdjacentHTML("beforeend", window.SeparateInserts.block());
    }
    const fin = ps.tool?.querySelector("#finBox");                    // the fin die stands on the Tool cost tab: its die buttons too
    if (window.SeparateInserts && fin && !document.getElementById("siBox")) fin.insertAdjacentHTML("afterend", window.SeparateInserts.block("tool"));
    if (window.MouldCompare && !ps.design.querySelector("#mpBox") && ps.design.querySelector("#tdBox") && ["plastic", "die_casting", "eps", "foundry"].includes(p.tool?.live?.part_type || p.tool?.latest?.part_type)) {
      ps.design.insertAdjacentHTML("beforeend", window.MouldCompare.block());
    }
    const used = document.getElementById("shrinkUsed");
    if (used && !used.dataset.asked) { used.dataset.asked = 1; window.MouldCompare?.shrink(p); }      // the line under the Shrinkage % box
    if (!ps.history.querySelector("#hiBox")) ps.history.insertAdjacentHTML("afterbegin", '<div class="card" id="hiBox"><p class="note">Opening the history…</p></div>');
    const old = ps.bom.querySelector("details.tool-bom-table > summary");
    if (old) old.textContent = "More BOM edits: standard part, my default, + new grade / standard part";
  }

  function show(k, p) {
    if (!p) return;
    part = p;
    if (k === "bom" && !loaded.bom) { loaded.bom = 1; bom(); }
    if (k === "files" && !loaded.files) { loaded.files = 1; files(); }
    if (k === "analysis" && !loaded.analysis && document.getElementById("daBox")) { loaded.analysis = 1; window.DesignAnalysis?.load(p); }
    if (k === "stages" && !loaded.stages && document.getElementById("sgBox")) { loaded.stages = 1; window.StageDrawings?.load(p); }
    if (k === "design" && !loaded.compare && document.getElementById("mpBox")) { loaded.compare = 1; window.MouldCompare?.load(p); }
    if (!loaded.inserts && document.getElementById("siBox")?.dataset.tab === k) { loaded.inserts = 1; window.SeparateInserts?.load(p); }
    if (k === "design" && !loaded.cooling && document.getElementById("clBox")) { loaded.cooling = 1; window.CoolingDesign?.load(p); }
    if (k === "history" && !loaded.history) { loaded.history = 1; history(); }
  }

  // ---------- Tool BOM ----------
  const SRC = { typed: "badge-typed", calculated: "", "calculated (process)": "" };
  async function bom() {
    const box = document.getElementById("tbBox");
    if (!box) return;
    let b, ch = { grades: [], makes: [] };
    try { [b, ch] = await Promise.all([api(`/api/parts/${part.id}/tool-bom`), part.is_assembly ? ch : api("/api/tool-bom/choices")]); }
    catch (err) {               // stage 78b: a failed check blocks the Tool BOM until Fix or Go with risk
      box.innerHTML = err.message.startsWith("Blocked") ? (window.RevTab?.banner({ blocked: [1], message: err.message, warnings: [] }) || "")
        : `<p class="status error">${esc(err.message)}</p>`;
      return;
    }
    const gateBanner = window.RevTab?.banner(b.gate) || "";
    const dl = `<a class="btn btn-outline small" href="/api/parts/${part.id}/tool-bom.xlsx">⬇ Excel</a>
      <a class="btn btn-outline small" href="/api/parts/${part.id}/tool-bom.pdf">⬇ PDF</a>`;
    if (b.is_assembly) {
      box.innerHTML = `<div class="px-head"><h3 class="block-title" style="margin:0">Tool BOM · weld / assembly fixtures</h3><div>${dl}</div></div>
        <p class="note">${esc(b.cost_note)}</p>
        ${b.fixtures.map((f) => `<h4>Fixture ${f.no} · station ${esc(f.machine_id)} · ${f.copies} cop${f.copies === 1 ? "y" : "ies"} · ${lakh(f.total)}</h4>
          <div class="table-wrap"><table class="cost-table"><thead><tr><th>No</th><th>Name</th><th>Size / grade / description</th><th>Make / std code</th><th class="num">Qty</th><th class="num">Price each</th><th>Type</th></tr></thead>
          <tbody>${(f.bom || []).map((r) => `<tr><td>${r.item}</td><td>${esc(r.name)}${r.is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}</td><td>${esc(r.spec)}</td>
            <td>${esc([r.code, r.make].filter(Boolean).join(" · "))}</td><td class="num">${num(r.qty)}</td><td class="num">${r.price != null ? `${esc(r.currency || "")} ${num(r.price, 2)}` : "in plate cost"}</td><td>${esc(r.kind)}</td></tr>`).join("")}</tbody></table></div>`).join("")}`;
      return;
    }
    const cur = b.currency;
    const cost = b.cost.map((l) => {
      const own = l.typed || {}, proc = l.category === "process";
      return `<tr data-tbkey="${esc(l.key)}">${b.cost.some((x) => x.die) ? `<td>${esc(l.die)}</td>` : ""}<td>${esc(l.element)}${l.is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}</td>
        <td>${esc(l.category.replace("_", " "))}</td><td class="num">${num(l.qty)}</td>
        <td>${proc ? esc(l.process) : `<input data-tf="grade" list="tbGrades" value="${esc(own.grade ?? l.grade)}" title="${esc(l.grade_reason)}" />`}</td>
        <td class="num">${l.weight_each_kg ? num(l.weight_each_kg, 2) : "—"}</td>
        <td>${proc ? "" : `<input data-tf="make" list="tbMakes" value="${esc(own.make ?? l.make)}" />`}</td>
        <td>${esc([l.std_part, l.part_number].filter(Boolean).join(" · "))}</td>
        <td>${proc ? "" : `<input type="number" min="0" step="any" data-tf="price_each" value="${own.price_each ?? ""}" placeholder="calculated" />`}</td>
        <td class="num">${num(l.total)}</td><td><span class="badge ${SRC[l.source] ?? ""}">${esc(l.source)}</span></td>
        <td>${proc ? "" : `<button type="button" class="btn btn-outline small" data-tbsave>Save</button>`}</td></tr>`;
    }).join("");
    const design = b.design.map((r) => `<tr><td>${esc(r.tool)}</td><td>${esc(r.no)}</td><td>${esc(r.name)}</td><td>${esc(r.grade)}</td>
      <td>${esc(r.size)}</td><td class="num">${num(r.qty)}</td><td>${esc(r.hardness)}</td><td>${esc(r.make)}</td><td>${esc(r.kind)}</td></tr>`).join("");
    box.innerHTML = `<div class="px-head"><h3 class="block-title" style="margin:0">Tool BOM · ${esc(part.part_code)}</h3><div>${dl}</div></div>${gateBanner}
      <datalist id="tbGrades">${ch.grades.map((g) => `<option value="${esc(g.code)}">${esc(g.application)} · ${esc(g.hardness || "")}</option>`).join("")}</datalist>
      <datalist id="tbMakes">${ch.makes.map((m) => `<option value="${esc(m)}"></option>`).join("")}</datalist>
      <h4>Cost BOM <span class="note">· ${esc(b.cost_note)}${b.tool_total != null ? ` Tool total ${esc(cur)} ${num(b.tool_total)}.` : ""}</span></h4>
      <p class="note">Change a grade, make or price each and Save: it is kept as <b>typed</b>, the tool cost is calculated again
        (new version) and History records the change. Blank price = calculated from weight × grade rate + machining.</p>
      ${b.cost.length ? `<div class="table-wrap tall"><table class="cost-table bom-edit" id="tbCost"><thead><tr>${b.cost.some((x) => x.die) ? "<th>Die</th>" : ""}
        <th>Name</th><th>Type</th><th class="num">Qty</th><th>Grade</th><th class="num">Weight each kg</th><th>Make</th><th>Standard part code</th>
        <th>Price each (${esc(cur)})</th><th class="num">Total (${esc(cur)})</th><th>Source</th><th></th></tr></thead><tbody>${cost}</tbody></table></div>` : ""}
      <p class="status" id="tbStatus"></p>
      <h4>Design BOM <span class="note">· ${esc(b.design_note)}</span></h4>
      ${b.design.length ? `<div class="table-wrap tall"><table class="cost-table" id="tbDesign"><thead><tr><th>Tool</th><th>No</th><th>Name</th><th>Grade</th>
        <th>Size L×W×H mm</th><th class="num">Qty</th><th>Hardness</th><th>Make / std code</th><th>Type</th></tr></thead><tbody>${design}</tbody></table></div>`
        : '<p class="note">Open the step Tool design to make the 3D tool design; its parts are listed here.</p>'}`;
  }

  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-tbsave]");
    if (!btn) return;
    const tr = btn.closest("tr[data-tbkey]");
    const st = document.getElementById("tbStatus");
    const line = {};
    tr.querySelectorAll("[data-tf]").forEach((el) => { const v = el.value.trim(); if (v) line[el.dataset.tf] = el.type === "number" ? Number(v) : v; });
    window.DTC.status(st, "Recalculating the tool cost…");
    btn.disabled = true;
    try {
      const r = await api(`/api/parts/${part.id}/tool-bom`, { method: "PUT", body: JSON.stringify({ key: tr.dataset.tbkey, line, as_default: false }) });
      loaded = { bom: 1 };
      if (typeof openPart === "function") await openPart(part.id);       // parts.js draws the part again (new tool cost)
      await bom();
      window.DTC.status(document.getElementById("tbStatus"), r.message || "Saved.", "ok");
    } catch (err) {
      window.DTC.status(st, err.message, "error");
      btn.disabled = false;
    }
  });

  // ---------- Output: every file of the part's process ----------
  const STATE = { ready: ["ok", "ready"], not_possible: ["na", "not possible"], blocked: ["na", "waiting for your decision"], failed: ["bad", "failed"], unchecked: ["", "not checked yet"] };
  async function files() {
    const box = document.getElementById("ofBox");
    if (!box) return;
    let o;
    try { o = await api(`/api/parts/${part.id}/outputs`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
    const run = o.latest && (o.latest.status === "running" || o.latest.status === "queued");
    box.innerHTML = `<div class="px-head"><h3 class="block-title" style="margin:0">Outputs of ${esc(part.part_code)}</h3>
        <div><button type="button" class="btn btn-primary small" id="ofMake" ${run ? "disabled" : ""}>${o.latest?.status === "queued" ? "Waiting in line" : run ? `Making… ${Math.round(o.latest.progress || 0)} %` : "Make output pack"}</button>
        ${o.latest?.status === "done" && !o.out_of_date && !run ? '<button type="button" class="btn btn-outline small" id="ofMakeAgain" title="Make every file again although the part did not change">Make again anyway</button>' : ""}
        ${o.latest?.status === "done" ? `<a class="btn btn-outline small" href="/api/parts/${part.id}/output-packs/${o.latest.id}/pack.zip">⬇ Latest pack (ZIP)</a>` : ""}</div></div>
      <p class="note">${o.latest ? `Latest pack ${esc(o.latest.rev || "")} ${o.latest.status === "queued" ? "waiting in line" : esc(o.latest.status)}${o.latest.status === "running" ? ` ${Math.round(o.latest.progress || 0)} %` : ""} · ${esc(when(o.latest.created_at))} · <b>${o.files_ready} of ${o.files_total} files ready</b>${run && o.files_earlier ? ` (${o.files_earlier} from an earlier pack until ${esc(o.latest.rev || "the new pack")} is made)` : ""}.` : "No output pack made yet."}
        ${o.out_of_date ? '<b>The part changed after the latest pack: make it again.</b>' : ""}
        Green = file ready (made by its step as soon as the step is done, or by the pack); grey = not possible for this part (reason shown). Open = make the file now from the current data.</p>
      ${o.latest?.status === "queued" && o.latest.line_text ? `<p class="note of-line"><b>${esc(o.latest.line_text)}</b>
        ${o.latest.place > 1 ? ' <button type="button" class="btn btn-outline small" id="ofNext" title="Run this pack right after the one being made now">Make this pack next</button>' : ""}</p>` : ""}
      <p class="status" id="ofStatus"></p>
      ${o.gate?.blocked?.length ? window.RevTab?.banner({ blocked: o.gate.blocked, message: o.gate.message, warnings: [] }) || "" : ""}
      <div class="of-groups">${o.groups.filter((g) => g.items.length).map((g) => `<section class="of-group"><h4>${esc(g.label)}</h4>
        ${g.items.map((it) => { const [c, w] = STATE[it.state] || ["", it.state];
          return `<div class="of-card ${c} of-${esc(it.band || "wait")}"><div><b>${esc(it.label)}</b><div class="note">${esc(w)}${it.pct != null ? ` · ${it.pct} %` : ""}${it.reason ? ` · ${esc(it.reason)}` : ""}</div>
            ${it.pct != null && it.pct < 100 ? `<div class="of-bar"><span style="width:${it.pct}%"></span></div>` : ""}</div><div class="of-btns">
            ${it.link && view(it.link) ? `<a class="btn btn-primary small" target="_blank" rel="noopener" href="${esc(view(it.link, it.label))}">🧊 View</a>` : ""}
            ${it.link ? `<a class="btn btn-outline small" href="${esc(it.link)}" target="_blank" rel="noopener">${view(it.link) ? "⬇" : "Open"}</a>` : ""}
            ${(it.pack_files || (it.pack_file ? [{ url: it.pack_file }] : [])).map((f, _i, all) => `<a class="btn btn-outline small" data-packfile
              href="${esc(f.url)}" title="${esc(f.name || "")}">⬇ ${f.from_step ? esc(f.short || "File") : `From pack${all.length > 1 ? ` ${esc(f.short || _i + 1)}` : ""}`}</a>`).join("")}
            ${it.tab ? `<button type="button" class="btn btn-outline small" data-ptab="${esc(it.tab)}">Go to tab</button>` : ""}</div></div>`; }).join("")}</section>`).join("")}</div>`;
    if (run) setTimeout(() => { if (document.getElementById("ofBox")) files(); }, 4000);
  }
  document.addEventListener("click", async (e) => {                // stage 77j: the waiting pack runs next
    if (e.target.id !== "ofNext") return;
    e.target.disabled = true;
    try {
      const o = await api(`/api/parts/${part.id}/outputs`);
      if (o.latest?.status === "queued") await api(`/api/parts/${part.id}/output-packs/${o.latest.id}/next`, { method: "POST" });
      await files();
    } catch (err) { window.DTC.status(document.getElementById("ofStatus"), err.message, "error"); e.target.disabled = false; }
  });
  document.addEventListener("click", async (e) => {
    if (e.target.id !== "ofMake" && e.target.id !== "ofMakeAgain") return;
    e.target.disabled = true;
    // stage 77h: "Make output pack" reuses the latest finished pack when the part did not change (no new revision);
    // "Make again anyway" forces a new one
    const force = e.target.id === "ofMakeAgain";
    try {
      const r = await api(`/api/parts/${part.id}/output-packs`, { method: "POST", body: JSON.stringify({ force }) });
      await files();
      if (!force && r.status === "done") window.DTC.status(document.getElementById("ofStatus"),
        `The part did not change since ${r.rev}: its files are used (nothing made again).`, "ok");
    }
    catch (err) { window.DTC.status(document.getElementById("ofStatus"), err.message, "error"); e.target.disabled = false; }
  });

  // ---------- History: one timeline + version compare + change log ----------
  const KIND = { all: "Everything", revision: "3D revisions", rm_cost: "RM cost", tool_cost: "Tool cost", part_cost: "Part cost", change: "Changes", output_pack: "Output packs" };
  async function history() {
    const box = document.getElementById("hiBox");
    if (!box) return;
    try { hist = await api(`/api/parts/${part.id}/timeline`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
    const vs = hist.versions;
    const cmpKinds = Object.entries(vs).filter(([, l]) => l.length > 1);
    box.innerHTML = `<div class="px-head"><h3 class="block-title" style="margin:0">History · ${esc(part.part_code)}</h3>
        <a class="btn btn-outline small" href="/api/parts/${part.id}/timeline.xlsx">⬇ Excel</a></div>
      <div class="hi-filter" role="group" aria-label="Show">${Object.entries(KIND).map(([k, l]) => `<button type="button" class="pp-subtab${k === filt ? " on" : ""}"
        data-hif="${k}">${esc(l)} <span class="note">${k === "all" ? hist.events.length : hist.counts[k] || 0}</span></button>`).join("")}</div>
      <div class="table-wrap tall"><table class="cost-table" id="hiTable"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Details</th>
        <th class="num">Value (INR)</th><th class="num">Change</th></tr></thead><tbody></tbody></table></div>
      <h4>Compare two cost versions</h4>
      ${cmpKinds.length ? `<form id="hiCmp" class="hi-cmp"><select name="kind">${cmpKinds.map(([k]) => `<option value="${k}">${esc(KIND[k])}</option>`).join("")}</select>
        <select name="a"></select> <span>→</span> <select name="b"></select><button class="btn btn-outline small" type="submit">Compare</button></form>
        <div id="hiCmpOut"></div>` : '<p class="note">Two versions of the same cost are needed to compare.</p>'}`;
    rows();
    if (cmpKinds.length) pickers();
  }
  function rows() {
    const tb = document.querySelector("#hiTable tbody");
    if (!tb) return;
    const ev = hist.events.filter((e) => filt === "all" || e.kind === filt);
    tb.innerHTML = ev.map((e) => `<tr class="hi-${esc(e.kind)}"><td>${esc(when(e.at))}</td><td>${esc(e.who)}</td><td><b>${esc(e.title)}</b></td>
      <td>${esc(e.detail)}</td><td class="num">${e.value_inr != null ? num(e.value_inr, 2) : ""}</td>
      <td class="num ${e.delta_inr > 0 ? "up" : e.delta_inr < 0 ? "down" : ""}">${e.delta_inr != null ? `${e.delta_inr > 0 ? "+" : ""}${num(e.delta_inr, 2)}${e.delta_pct != null ? ` (${e.delta_pct > 0 ? "+" : ""}${num(e.delta_pct, 1)} %)` : ""}` : ""}</td></tr>`).join("")
      || '<tr><td colspan="6" class="empty">Nothing of this type yet.</td></tr>';
  }
  function pickers() {
    const f = document.getElementById("hiCmp");
    const l = hist.versions[f.kind.value];
    const opt = (sel) => l.map((v) => `<option value="${v}" ${v === sel ? "selected" : ""}>version ${v}</option>`).join("");
    f.a.innerHTML = opt(l[l.length - 2]);
    f.b.innerHTML = opt(l[l.length - 1]);
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-hif]");
    if (!b || !hist) return;
    filt = b.dataset.hif;
    document.querySelectorAll("[data-hif]").forEach((x) => x.classList.toggle("on", x === b));
    rows();
  });
  document.addEventListener("change", (e) => { if (e.target.name === "kind" && e.target.form?.id === "hiCmp") pickers(); });
  document.addEventListener("submit", async (e) => {
    if (e.target.id !== "hiCmp") return;
    e.preventDefault();
    const f = e.target, out = document.getElementById("hiCmpOut");
    try {
      const c = await api(`/api/parts/${part.id}/timeline/compare?kind=${f.kind.value}&a=${f.a.value}&b=${f.b.value}`);
      const d = c.value_a != null && c.value_b != null ? c.value_b - c.value_a : null;
      out.innerHTML = `<p><b>${esc(KIND[c.kind])}: version ${c.a} ${num(c.value_a, 2)} → version ${c.b} ${num(c.value_b, 2)}</b>
          ${d != null ? `· change <b>${d > 0 ? "+" : ""}${num(d, 2)}</b>` : ""}</p>
        <div class="table-wrap tall"><table class="cost-table"><thead><tr><th>Line</th><th class="num">Version ${c.a}</th><th class="num">Version ${c.b}</th><th class="num">Change</th></tr></thead>
        <tbody>${c.rows.map((r) => `<tr><td>${esc(r.label)} <span class="note">${esc(r.unit)}</span></td><td class="num">${r.a != null ? num(r.a, 4) : "—"}</td>
          <td class="num">${r.b != null ? num(r.b, 4) : "—"}</td><td class="num">${r.delta != null ? num(r.delta, 4) : ""}</td></tr>`).join("") || '<tr><td colspan="4" class="empty">No line changed.</td></tr>'}</tbody></table></div>
        ${(c.rates || []).length ? `<p class="note"><b>Rates that changed:</b> ${c.rates.map((r) => `${esc(r.rate)}: ${num(r.old_value, 2)} (${esc(r.old_month)}) → ${num(r.new_value, 2)} (${esc(r.new_month)})`).join(" · ")}</p>` : ""}`;
    } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; }
  });

  // its data changed since it was drawn: drawn again now, or when it is opened next
  function again(k, p, open) {
    delete loaded[k];
    if (open) show(k, p);
  }

  return { blocks, show, again };
})();
