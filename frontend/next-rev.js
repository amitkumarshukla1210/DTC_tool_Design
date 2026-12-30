// Next Rev. and run on the Simulation 1 and Simulation 2 pages (owner, 30 Dec 2026): change something, then the next revision is made
// and run. The state lives here, not in the page: the page is drawn again while the tool design changes.
window.NextRev = (() => {
  const { esc, api, fmt } = window.DTC;
  const jobs = {};                       // "part|page" -> {busy, html}
  const page = () => (typeof part === "undefined" ? null : part);
  const key = (k) => `${page()?.id}|${k}`;
  const inr = (v) => `₹${fmt(v, 0)}`;

  function draw(k, pane, step) {
    const l = step?.latest, had = pane.querySelector("[data-nextrev]");
    const sig = l && ["Pass", "Watch", "Fail", "Risk"].includes(step.state) ? `${page().id}|${l.rev}|${step.state}` : "";
    const next = `Rev.${String((l?.rev ?? -1) + 1).padStart(2, "0")}`;
    if (jobs[key(k)]?.busy && had) {                 // running: the form stays, only the names follow
      had.dataset.sig = sig;
      had.querySelectorAll("[data-nr-next]").forEach((x) => { x.textContent = next; });
      return;
    }
    if ((had?.dataset.sig || "") === sig && had) return;
    had?.remove();
    if (!sig && !jobs[key(k)]) return;
    const html = `<div class="card" data-nextrev="${k}" data-sig="${esc(sig)}">
      <p><button type="button" class="btn btn-outline small" data-nr-open ${jobs[key(k)]?.busy ? "disabled" : ""}>Next Rev. and run (<span data-nr-next>${next}</span>)</button>
        <span class="note">Change something, then <span data-nr-next>${next}</span> is made and run. The earlier revision and your decision are kept.</span></p>
      <div data-nr-form></div><div data-nr-job>${jobs[key(k)]?.html || ""}</div></div>`;
    const after = pane.querySelector("[data-decide]");
    if (after) after.insertAdjacentHTML("afterend", html); else pane.insertAdjacentHTML("afterbegin", html);
  }

  function say(id, k, html, busy) {
    jobs[`${id}|${k}`] = { html, busy };
    if (page()?.id !== id) return;
    const box = document.querySelector(`[data-nextrev="${k}"]`);
    if (!box) return;
    box.querySelector("[data-nr-job]").innerHTML = html;
    box.querySelector("[data-nr-open]").disabled = !!busy;
  }

  async function open(k, box) {
    const f = box.querySelector("[data-nr-form]");
    if (f.innerHTML) { f.innerHTML = ""; return; }
    if (k === "sim") {
      f.innerHTML = `<form data-nr="sim" class="toolbar">${materialPicker(page().material)}
        <button type="submit" class="btn btn-primary small">Make the next Rev. and run</button></form>
        <p class="note">Another grade also changes the material cost, and the later steps run again. To change the shape: <b>Fix part 3D</b> after
        <i>Analyse</i>, or upload a new 3D file; Simulation 1 then gets its next Rev. by itself.</p>`;
      return;
    }
    f.innerHTML = '<p class="note">Reading the gate of the mould…</p>';
    let s;
    try { s = await api(`/api/parts/${page().id}/next-rev/sim2`); } catch (err) { f.innerHTML = `<p class="status">${esc(err.message)}</p>`; return; }
    const fix = '<button type="button" class="btn btn-outline small" data-nr-fix>Fix mould design (vent, overflow, cooling, added gate)</button>';
    if (!s.can) { f.innerHTML = `<p>${esc(s.why)}</p><p>${fix}</p>`; return; }
    const num = (n, label, v, max) => `<label>${label} <input type="number" step="any" name="${n}" value="${v}" min="${-max}" max="${max}" style="width:7em" /></label>`;
    f.innerHTML = `<form data-nr="sim2"><p><b>Gate now:</b> ${s.gates} × ${esc(s.kind)} at ${s.at.map((p) => `X ${p[0]}, Y ${p[1]}`).join(" · ")} mm from the middle of the part.</p>
      <div class="toolbar">${s.count ? `<label>Gates per cavity <input type="number" name="gates" min="1" max="8" value="${s.gates}" style="width:5em" /></label>` : ""}
        ${s.move_x ? num("dx", "Move along the length X (mm)", s.dx, s.max_x) : ""}${s.move_y ? num("dy", "Move along the width Y (mm)", s.dy, s.max_y) : ""}
        <button type="submit" class="btn btn-primary small">Make the next Rev. and run</button></div>
      <p class="note">0 = the place of the design rules. The mould 3D, drawings, tool BOM and cost follow the new gate, then Simulation 2 runs on it.
        ${esc(s.count_note)}</p><p>Or: ${fix}</p></form>`;
  }

  const shown = (id, steps) => { if (page()?.id === id) window.PartTabs?.steps?.(steps); };

  async function run(k, form) {
    const id = page().id, data = Object.fromEntries(new FormData(form));
    const post = (url, body) => api(url, { method: "POST", body: JSON.stringify(body) });
    try {
      if (k === "sim") {
        say(id, k, '<p class="status">Changing the material and running Simulation 1…</p>', true);
        const r = await post(`/api/parts/${id}/next-rev/sim1`, { material: data.material });
        shown(id, r.status);
        say(id, k, `<p class="status">${r.new_rev ? `Simulation 1 Rev.${String(r.rev).padStart(2, "0")} is made` : "Simulation 1 gives the same result, so no new Rev."} (${esc(r.was)} → ${esc(r.material)}).</p>`, false);
      } else {
        say(id, k, '<p class="status">Making the mould with the new gate and its cost…</p>', true);
        const r = await post(`/api/parts/${id}/next-rev/sim2`, data);
        const cost = r.tool_after_inr == null ? "" : ` Tool cost ${r.tool_before_inr == null ? "" : `${inr(r.tool_before_inr)} → `}${inr(r.tool_after_inr)}.`;
        const done = `Tool design Rev.${String(r.design_rev).padStart(2, "0")}: ${r.what}.${cost}`;
        let j = await post(`/api/parts/${id}/flow-simulation`, { gate_from: "design", video: true });
        while (["queued", "running"].includes(j.status)) {
          say(id, k, `<p class="status">${esc(done)}</p><p class="status">Simulation 2 is running: ${Math.round(j.pct || 0)} % · ${esc(j.text || "")}</p>`, true);
          await new Promise((ok) => setTimeout(ok, 2000));
          j = await api(`/api/parts/${id}/sim-jobs/${j.id}`);
        }
        shown(id, await api(`/api/parts/${id}/steps`));         // first the new Rev. on the page, then "ready"
        say(id, k, `<p class="status">${esc(done)} ${j.status === "done" ? "Simulation 2 is ready: see the new Rev. above." : `Simulation 2 did not finish: ${esc(j.error || j.status)}`}</p>`, false);
      }
      if (page()?.id === id) { await openPart(id); }
    } catch (err) { say(id, k, `<p class="status">${esc(err.message)}</p>`, false); }
  }

  document.addEventListener("click", (e) => {
    const box = e.target.closest("[data-nextrev]");
    if (!box) return;
    if (e.target.closest("[data-nr-open]")) open(box.dataset.nextrev, box);
    if (e.target.closest("[data-nr-fix]")) { document.getElementById("mfOpen")?.scrollIntoView({ block: "center" }); document.getElementById("mfOpen")?.click(); }
  });
  document.addEventListener("submit", (e) => {
    const form = e.target.closest("form[data-nr]");
    if (!form) return;
    e.preventDefault();
    const box = form.closest("[data-nextrev]");
    run(box.dataset.nextrev, form);
  });
  return { draw };
})();
