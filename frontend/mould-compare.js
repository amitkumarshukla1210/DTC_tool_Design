// Part page → Tool design: Compare part and moulded part (mould_compare.py), and the line under the Shrinkage % box (shrinkage.py).
// The comparison runs in the background; the other tabs and pages stay free. It changes nothing.
window.MouldCompare = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const f = (v, d = 2) => (v == null || !isFinite(v) ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d }));
  const $ = (id) => document.getElementById(id);
  const api = (url, opt) => window.DTC.api(url, opt);
  let part = null, st = null, busy = false, timer = 0;
  const block = () => '<div class="card" id="mpBox" data-tab="design"></div>';
  const url = (x = "") => `/api/parts/${part.id}/mould-compare${x}`;

  async function shrink(p) {
    const at = $("shrinkUsed"), box = $("shrinkBox");
    if (!at || !box) return;
    let r;
    try { r = await api(`/api/parts/${p.id}/shrinkage`); } catch { return; }
    if (!$("shrinkUsed")) return;
    if (!r.applies) { box.hidden = p.shrinkage_pct == null; return; }
    at.textContent = `Used: ${r.used.label}`;
    if (r.blank) box.querySelector("input").placeholder = `blank = ${r.blank.pct} %`;
    if (r.used.message && !$("shrinkMsg")) box.insertAdjacentHTML("afterend", `<p class="cl-warn span2" id="shrinkMsg">${esc(r.used.message)}</p>`);
  }

  async function load(p) {
    part = p;
    clearTimeout(timer);
    if (!$("mpBox")) return;
    try { st = await api(url()); } catch (e) { $("mpBox").innerHTML = head() + `<p class="cl-warn">${esc(e.message)}</p>`; return; }
    if (part?.id !== p.id || !$("mpBox")) return;
    if (!st.applies) { $("mpBox").remove(); return; }
    draw();
    if (st.job) follow(st.job);
  }

  const head = () => '<h3 class="block-title" style="margin-top:0">Compare part and moulded part</h3>';
  const button = (t) => `<button type="button" class="btn btn-outline small" data-mc="run">${t}</button>`;

  function draw() {
    const r = st.result;
    $("mpBox").innerHTML = `${head()}
      <p class="note">Takes the empty space between the real cavity and core of the closed mould, scales it back by the shrinkage and compares it with your part. It is not a scaled copy of the part. It does not show warpage or sink marks.</p>
      ${r && !st.current ? '<p class="cl-warn">The tool design was changed after this comparison. Compare again.</p>' : ""}${r ? result(r) : ""}
      <div id="mpJob">${button(r ? "Compare again" : "Compare part and moulded part")}</div>`;
  }

  function result(r) {
    const size = (x) => x.size.map((v) => f(v)).join(" × ");
    const rows = [["Size, mm", size(r.part), size(r.moulded), r.size_diff_mm.map((v) => f(v)).join(" / ")],
      ["Volume, cm³", f(r.part.volume_cm3, 3), f(r.moulded.volume_cm3, 3), `${f(r.volume_diff_pct, 3)} %`],
      ["Faces", r.part.faces, r.moulded.faces, r.moulded.faces - r.part.faces]];
    const more = r.places_total > r.places.length ? `<p class="note">The ${r.places.length} largest of ${r.places_total} places are shown.</p>` : "";
    return `<p class="${r.same ? "mc-ok" : "cl-warn"}" data-mc-result><b>${r.same ? "Same as the part." : "Different from the part."}</b> Biggest difference ${f(r.max_diff_mm)} mm; up to ${f(r.same_mm, 1)} mm counts as the same.</p>
      ${r.shrinkage ? `<p>Scaled back by the shrinkage used: <b>${esc(r.shrinkage.label)}</b></p>` : ""}
      <div class="table-wrap"><table class="cost-table"><thead><tr><th></th><th class="num">Part</th><th class="num">Moulded part</th><th class="num">Difference</th></tr></thead><tbody>
        ${rows.map((x) => `<tr>${x.map((v, i) => `<td${i ? ' class="num"' : ""}>${esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
      ${r.moulded.faces !== r.part.faces && r.same ? '<p class="note">More faces with the same shape: a gate mark or a parting line divides a face into two.</p>' : ""}
      ${r.places.length ? `<h4>Where it differs</h4><div class="table-wrap"><table class="cost-table"><thead><tr><th class="num">Difference, mm</th><th>Place on the part (x, y, z), mm</th><th>Size of the place, mm</th><th>Near</th></tr></thead><tbody>
        ${r.places.map((x) => `<tr><td class="num">${f(x.max_mm)}</td><td>${x.at.join(", ")}</td><td>${x.size.join(" × ")}</td><td>${esc(x.near || "—")}</td></tr>`).join("")}</tbody></table></div>${more}` : ""}
      <div class="mc-pics">${Object.entries(r.pictures).map(([k, v]) => `<figure><img alt="Moulded part coloured by its difference, from ${esc(k)}" src="data:image/png;base64,${v}" /><figcaption>From ${esc(k)}</figcaption></figure>`).join("")}</div>
      <p class="mc-legend">${r.legend.map((x) => `<span><i style="background:${esc(x.colour)}"></i>${esc(x.text)}</span>`).join("")}</p>
      ${r.notes.map((n) => `<p class="note">${esc(n)}</p>`).join("")}`;
  }

  function follow(j) {
    const p = part, at = $("mpJob");
    if (j.status === "done") { busy = false; return load(p); }
    if (!at) { busy = false; return; }
    if (j.status === "failed" || j.status === "stopped") {
      busy = false;
      at.innerHTML = `<p class="cl-warn">${j.status === "failed" ? esc(j.error) : "Cancelled. The last result stays."}</p>${button("Compare again")}`;
      return;
    }
    at.innerHTML = `<p role="status">${esc(j.text || "Starting")} · ${j.pct || 0} %</p><progress max="100" value="${j.pct || 0}"></progress>
      <button type="button" class="btn btn-outline small" data-mc="cancel" data-job="${esc(j.id)}">Cancel</button>`;
    timer = setTimeout(async () => {
      if (part?.id !== p.id || !$("mpBox")) { busy = false; return; }
      try { follow(await api(`/api/parts/${p.id}/sim-jobs/${j.id}`)); } catch (e) { follow({ status: "failed", error: e.message }); }
    }, 1200);
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest?.("#mpBox [data-mc]");
    if (!b) return;
    if (b.dataset.mc === "cancel") { b.disabled = true; await api(`/api/parts/${part.id}/sim-jobs/${b.dataset.job}/stop`, { method: "POST" }).catch(() => {}); return; }
    if (busy) return;
    busy = true;
    try { follow(await api(url(), { method: "POST" })); } catch (err) { follow({ status: "failed", error: err.message }); }
  });
  return { block, load, shrink };
})();
