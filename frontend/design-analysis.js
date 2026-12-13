// Part page (stage 77): Design analysis tab, before Tool design. GET /api/parts/{id}/design-analysis: the part's features
// from its 3D model (holes, ribs, bends, flanges, corners, draw depth, undercuts, draft, radii …) and how the tool / mould
// will be designed: every rule with its formula and the value for this part (click a value that has a trace to open it).
window.DesignAnalysis = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = (v) => {
    if (v == null || v === "") return "—";
    if (typeof v === "number") return Number(v).toLocaleString("en-IN", { maximumFractionDigits: Math.abs(v) < 100 ? 3 : 1 });
    return String(v);
  };
  const CHECK = { ok: ['rag-green', "ok"], warn: ['rag-amber', "watch"], bad: ['rag-red', "not ok"] };
  let part = null, data = null;

  function block() {
    return '<div class="card" id="daBox"><p class="note">Reading the 3D model…</p></div>';
  }

  async function load(p) {
    part = p;
    if (!document.getElementById("daBox")) return;
    let err = null;
    try { data = await window.DTC.api(`/api/parts/${p.id}/design-analysis`); } catch (e) { err = e; }
    const box = document.getElementById("daBox");          // the page may have been drawn again while waiting
    if (!box || part?.id !== p.id) return;
    if (err) { box.innerHTML = `<h3 class="block-title" style="margin-top:0">Design analysis</h3><p class="status error">${esc(err.message)}</p>`; return; }
    const a = data;
    const sec = a.sections.map((s) => `<h4 class="da-h">${esc(s.title)}</h4>
      <div class="table-wrap"><table class="cost-table da-feat"><thead><tr><th>Feature</th><th class="num">Value</th><th>Unit</th><th>Detail</th><th>Check</th></tr></thead>
      <tbody>${s.rows.map((r) => { const c = CHECK[r.status]; return `<tr><td>${esc(r.name)}</td><td class="num"><b>${esc(fmt(r.value))}</b></td><td>${esc(r.unit)}</td>
        <td class="note">${esc(r.note)}</td><td>${c ? `<span class="${c[0]}">● ${c[1]}</span>` : ""}</td></tr>`; }).join("")}</tbody></table></div>`).join("");
    const logic = a.logic.map((g, i) => `<details class="da-logic" ${i < 2 ? "open" : ""}><summary><b>${esc(g.title)}</b> · ${g.rows.length} step${g.rows.length === 1 ? "" : "s"}</summary>
      ${g.note ? `<p class="note">${esc(g.note)}</p>` : ""}
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Step</th><th>Formula / rule</th><th class="num">Value for this part</th><th>Unit</th><th>Source (master data)</th></tr></thead>
      <tbody>${g.rows.map((r) => `<tr><td>${esc(r.label)}</td><td><code>${esc(r.formula)}</code></td>
        <td class="num">${r.node ? `<button type="button" class="link" data-danode="${esc(r.node)}" title="Open the trace">${esc(fmt(r.value))}</button>` : esc(fmt(r.value))}</td>
        <td>${esc(r.unit)}</td><td class="note">${esc(r.source)}${r.is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}</td></tr>`).join("")}</tbody></table></div></details>`).join("");
    const rules = a.rules.length ? `<details class="da-logic"><summary><b>Design rules the 3D ${esc(a.part_type.replace("_", " "))} tool design reads</b> · ${a.rules.length}</summary>
      <p class="note">Master data → Mould &amp; die database → Design rules (part type ${esc(a.part_type)}). Change a value there; every new design uses it.</p>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Parameter</th><th class="num">Value</th><th>Unit</th><th>Meaning</th></tr></thead>
      <tbody>${a.rules.map((r) => `<tr><td><code>${esc(r.parameter)}</code></td><td class="num">${esc(fmt(r.value))}${r.is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}</td>
        <td>${esc(r.unit)}</td><td class="note">${esc(r.description)}</td></tr>`).join("")}</tbody></table></div></details>` : "";
    box.innerHTML = `<div class="px-head"><h3 class="block-title" style="margin:0">Design analysis · rev ${esc(a.rev)}</h3>
        <div><a class="btn btn-outline small" href="/api/parts/${p.id}/design-analysis.pdf">⬇ PDF</a></div></div>
      <p class="note">${esc(a.process_name)} · ${esc(a.material || "material not set")}. What the 3D model holds, then how the tool will be designed:
        each rule with its formula and the value for this part. Nothing here changes a cost; it explains the design.
        ${a.is_example ? '<span class="badge badge-example">EXAMPLE rules</span>' : ""}</p>
      ${sec}
      ${a.notes.length ? `<div class="da-notes">${a.notes.map((n) => `<p class="note">• ${esc(n)}</p>`).join("")}</div>` : ""}
      <h3 class="block-title">How the tool will be designed</h3>${logic}${rules}`;
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-danode]");
    if (!b) return;
    const tr = part && part.toolTrace;
    if (tr && tr.nodes && tr.nodes[b.dataset.danode]) window.TracePanel.open(tr, b.dataset.danode);
  });

  return { block, load };
})();
