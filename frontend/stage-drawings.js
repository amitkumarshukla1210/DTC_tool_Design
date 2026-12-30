// Stage drawings tab of a press part (owner, 25 Dec 2026): every stage (stage dies) or station (progressive): what goes in, what
// comes out, weight and scrap, the 3D STEP, 2D CAD and PDF drawing with tolerances, and the sizes to check on the part.
window.StageDrawings = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const n1 = (v, d = 1) => (v == null ? "—" : Number(v).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const block = () => '<div id="sgBox" data-making><p class="note">Making the stages of this part… The first time can take a minute; after that they open at once.</p></div>';

  function view(p, file, type, name, text) {
    const src = encodeURIComponent(`/api/parts/${p.id}/stage-drawings/${file}`);
    return `<a class="btn btn-outline small" target="_blank" rel="noopener" href="/viewer?src=${src}&type=${type}&name=${encodeURIComponent(`${p.part_code} ${name}`)}">${text}</a>`;
  }
  // a picture that did not arrive is asked for again; after that the reason is said, never a broken picture
  document.addEventListener("error", async (e) => {
    const im = e.target;
    if (im.tagName !== "IMG" || !im.closest?.("#sgBox")) return;
    const n = Number(im.dataset.tries || 0) + 1, url = im.src.replace(/&again=\d+$/, "");
    im.dataset.tries = n;
    if (n <= 3) return void setTimeout(() => { im.src = `${url}&again=${n}`; }, 2000 * n);
    let why = "the software did not answer";
    try { const r = await fetch(url); why = r.ok ? "" : (await r.json()).detail || r.statusText; } catch { /* no answer */ }
    im.outerHTML = `<p class="note">The picture could not be shown${why ? `: ${esc(why)}` : ""}. Open the page again to try once more.</p>`;
  }, true);

  function sizes(s) {
    return `<details><summary>Sizes to check at this stage (${s.sizes.filter((z) => !z.ref && z.tol != null).length})</summary>
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>No.</th><th>Size</th><th class="num">Qty</th><th class="num">Nominal</th><th class="num">Tolerance</th><th class="num">Smallest</th><th class="num">Largest</th></tr></thead>
      <tbody>${s.sizes.map((z) => {
        const u = z.unit === "°" ? "°" : "", ref = z.ref || z.tol == null;
        return `<tr><td>${z.no}</td><td>${esc(z.label)}</td><td class="num">${z.qty}</td><td class="num">${n1(z.nominal, 2)}${u}</td>
          <td class="num">${ref ? "reference" : `±${z.tol}${u}`}</td><td class="num">${ref ? "" : n1(z.min, 2) + u}</td><td class="num">${ref ? "" : n1(z.max, 2) + u}</td></tr>`;
      }).join("")}</tbody></table></div></details>`;
  }

  function stage(p, s) {
    const io = (t, x) => `<tr><td><b>${t}</b></td><td>${esc(x.name)}</td><td class="num">${esc(x.size)}</td><td class="num">${n1(x.weight_g)} g</td></tr>`;
    return `<div class="card sg-stage"><h3 class="block-title" style="margin-top:0">${esc(s.title)}</h3>
      <div class="sg-flow"><div>
        <div class="table-wrap"><table class="cost-table" data-nofilter><tbody>${io("Goes in", s.input)}${io("Comes out", s.output)}
          <tr><td><b>Scrap</b></td><td>${esc(s.scrap)}</td><td></td><td class="num">${n1(s.scrap_g)} g</td></tr></tbody></table></div>
        ${s.press ? `<p class="note">Press ${esc(s.press)}${s.force_t ? ` · force ${n1(s.force_t)} t` : ""}</p>` : ""}
        ${s.note ? `<p class="note">${esc(s.note)}</p>` : ""}
        <p class="downloads">${view(p, `${s.no}.pdf`, "pdf", s.title, "Drawing + inspection sheet (PDF)")} ${view(p, `${s.no}.dxf`, "dxf", s.title, "2D CAD (DXF)")}
          ${view(p, `${s.no}.step`, "step", s.title, "3D part of this stage (STEP)")} ${view(p, `${s.no}.input.step`, "step", `${s.title} goes in`, "3D of what goes in (STEP)")}</p>
        <p class="note">Each opens to view in a new page; the Download button is there.</p></div>
        <img loading="lazy" src="/api/parts/${p.id}/stage-drawings/${s.no}.png?v=${encodeURIComponent(s.output.weight_g)}" alt="${esc(s.title)}: grey goes in, blue comes out" /></div>
      ${sizes(s)}</div>`;
  }

  async function load(p) {
    const box = document.getElementById("sgBox");
    if (!box) return;
    try {
      const b = await window.DTC.api(`/api/parts/${p.id}/stage-drawings`);
      if (document.getElementById("sgBox") !== box) return;               // another part was opened meanwhile
      delete box.dataset.making;
      const prog = b.mode === "progressive", t = b.total, st = b.strip;
      box.innerHTML = (b.dies_note ? `<p class="dies-note" role="status">${esc(b.dies_note)}</p>` : "") + `<div class="card"><h3 class="block-title" style="margin-top:0">Stage drawings · ${prog ? "Progressive" : "Stage type"}</h3>
        <p>${b.stages.length} ${prog ? "stations" : "stages"} · in ${n1(t.in_g)} g = part ${n1(t.out_g)} g + scrap ${n1(t.scrap_g)} g · tolerance ${esc(b.tol_class)}, the same as the final part.</p>
        ${b.notes.map((x) => `<p class="note"><b>${esc(x)}</b></p>`).join("")}
        <p class="downloads">${view(p, "all.pdf", "pdf", "all stage drawings", "All drawings (PDF)").replace("btn-outline", "btn-primary")}
          <a class="btn btn-primary small" href="/api/parts/${p.id}/stage-drawings/all.zip">All files: STEP, DXF, PDF (ZIP)</a></p></div>
        ${prog && st ? `<div class="card"><h3 class="block-title" style="margin-top:0">Strip layout, station by station</h3>
          <p>Strip ${n1(st.width_mm)} mm wide, pitch ${n1(st.pitch_mm)} mm, ${st.stations} stations.</p>
          <p class="downloads">${view(p, "strip.pdf", "pdf", "strip by station", "Strip by station (PDF)")} ${view(p, "strip.dxf", "dxf", "strip by station", "Strip by station (DXF)")}</p></div>` : ""}
        ${b.stages.map((s) => stage(p, s)).join("")}`;
    } catch (err) {
      delete box.dataset.making;
      box.innerHTML = `<div class="card"><p class="note"><b>${esc(err.message)}</b></p></div>`;
    }
  }
  return { block, load };
})();
