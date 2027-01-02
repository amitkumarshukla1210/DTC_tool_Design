// Output packs (stage 66): the table of every output of a part, one row per pack revision, shared by the part panel and the
// Output packs page. The pack is made by the app in the background: closing the window does not stop it.
window.OutputPacks = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const KIND = { pdf: "PDF", xlsx: "Excel", zip: "ZIP", dxf: "DXF", step: "STEP", stp: "STEP", stl: "STL", html: "3D viewer",
    mp4: "Video", gif: "Video", png: "Picture", csv: "CSV" };
  const kindOf = (name) => KIND[(String(name).split(".").pop() || "").toLowerCase()] || "File";
  // stage 74: 3D (STEP, STL) and 2D (DXF) files also open in the viewer, in a new window
  const VIEW = { step: "step", stp: "step", stl: "stl", dxf: "dxf" };
  const viewType = (name) => VIEW[(String(name).split(".").pop() || "").toLowerCase()];
  const viewUrl = (href, name, label) => `/viewer?src=${encodeURIComponent(href)}&type=${viewType(name)}&name=${encodeURIComponent(label || name)}`;
  const viewLink = (href, f, label, cls) => (viewType(f.filename) ? `<a class="${cls}" target="_blank" rel="noopener" title="Open ${esc(f.filename)} in the viewer"
    href="${esc(viewUrl(href, f.filename, label))}">🧊 View</a>` : "");
  const kb = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} kB`);
  const when = (t) => (t ? String(t).slice(0, 16).replace("T", " ") : "");

  // one line per output (label + its files: "Tool drawing  PDF DXF"); jobs (simulation, FEA) show ✓ when done
  const base = (label) => String(label).replace(/\s*\([^)]*\)\s*$/, "");
  // owner, 2 Jan 2027, rule 3: a step that is done fills its outputs at once (sf = steps_files of the part: label -> the step's files)
  const stepLinks = (sf) => (sf.files || []).map((f) => `<a class="pk-link pk-step${sf.state === "ready" ? "" : " pk-decide"}" title="${esc(sf.note)}" href="${esc(f.url)}">${esc(kindOf(f.filename))}</a>${viewLink(f.url, f, f.label, "pk-link")}`).join("")
    || `<span class="${sf.state === "ready" ? "pk-ok" : "note"}" title="${esc(sf.note)}">${sf.state === "ready" ? "✓" : "…"} ${esc(sf.rev)}</span>`;
  function cell(pid, p, items, sf) {
    if (!items || !items.length) return '<span class="note">–</span>';
    const lines = new Map();
    for (const it of items) {
      const files = it.files || (it.file_id ? [it] : []);
      let html = "";
      if (!files.length && sf && sf[it.label] && !(it.kind === "job" && it.status === "done")) {
        html = stepLinks(sf[it.label]);
      } else if (files.length) {
        html = files.map((f, k) => { const href = `/api/parts/${pid}/output-packs/${p.id}/items/${it.n}${files.length > 1 ? `?k=${k}` : ""}`;
          return `<a class="pk-link" title="${esc((f.label || it.label) + " · " + f.filename + " · " + kb(f.size || 0))}"
          href="${href}">${esc(kindOf(f.filename))}</a>${viewLink(href, f, f.label || it.label, "pk-link")}`; }).join("");
      } else if (it.kind === "job") {
        // 1 Jan 2027: a job taken from its approved step shows that step's revision
        const from = it.reused || (it.from_step ? `step ${it.step_rev || ""}`.trim() : "");
        html = from ? `<span class="pk-ok" title="${esc(it.note || "")}">✓ ${esc(from)}</span>` : { done: '<span class="pk-ok">✓</span>', running: '<span class="note">…</span>', waiting: "" }[it.status]
          ?? `<span class="pk-na" title="${esc(it.reason || it.status)}">${it.status === "failed" ? "failed" : "n/a"}</span>`;
      } else if (it.status === "running") html = '<span class="note">…</span>';
      else if (it.status !== "waiting") html = `<span class="pk-na" title="${esc(it.label + ": " + (it.reason || it.status))}">${it.status === "failed" ? "failed" : "n/a"}</span>`;
      const key = it.kind === "job" ? it.label : base(it.label);
      lines.set(key, (lines.get(key) || "") + html);
    }
    const out = [...lines].filter(([, h]) => h).map(([k, h]) => `<div class="pk-item"><span class="pk-base">${esc(k)}</span> ${h}</div>`).join("");
    return out || '<span class="note">…</span>';
  }

  // one word per pack status, used by the table column filter (Progress column)
  const STATUS_WORD = { done: "Done", running: "Running", queued: "Waiting", failed: "Failed", stopped: "Stopped" };

  function progress(p) {
    if (p.status === "steps") return '<div class="pk-word">Files of the done steps</div><div class="note">no pack made yet</div>';
    const pct = Math.round(p.progress || 0);
    const run = p.status === "running" || p.status === "queued";
    const word = p.status === "done" ? "Yes · 100 %" : run ? `${pct} %` : `${p.status} · ${pct} %`;
    return `<div class="pk-bar${run ? " run" : ""}${p.status === "done" ? " ok" : ""}"><span style="width:${pct}%"></span></div>
      <div class="pk-word">${esc(word)}</div>${run ? `<div class="note">${esc(p.step || "")}</div>` : ""}${p.line_text ? `<div class="note pk-line">${esc(p.line_text)}</div>` : ""}${run ? "" : p.status === "failed" ? `<div class="status error">${esc(p.error || "")}</div>` : ""}`;
  }

  function rows(pid, packs, cols, opts = {}) {
    return packs.map((p, i) => `<tr${i && !opts.all ? ' class="muted"' : ""}>
        ${opts.partCell ? `<td data-tf-value="${esc(opts.partCode || "")}">${i ? "" : opts.partCell}</td>` : ""}
        <td data-tf-value="${esc(p.rev)}"><b>${esc(p.rev)}</b><div class="note">${esc(when(p.created_at))}<br/>${esc(p.created_by)}${p.auto ? " · auto" : ""}</div>
          ${p.changed && p.changed !== "first pack" ? `<div class="note" title="What changed">${esc(p.changed)}</div>` : ""}</td>
        <td>${esc(p.design_stage || "")}</td>
        <td class="pk-prog" data-tf-value="${esc(STATUS_WORD[p.status] || p.status || "")}">${progress(p)}${p.status === "running" || p.status === "queued" ? ` <button type="button" class="btn btn-outline small pk-stop" data-part="${pid}" data-pack="${p.id}">Stop</button>` : ""}${p.status === "queued" && p.place > 1 ? ` <button type="button" class="btn btn-outline small pk-next" data-part="${pid}" data-pack="${p.id}" title="Run this pack right after the one being made now">Make this pack next</button>` : ""}</td>
        ${cols.map((c) => `<td>${cell(pid, p, (p.groups || {})[c.key], i === 0 ? opts.steps : null)}</td>`).join("")}
        <td data-tf-value="${p.zip_file_id ? (p.zip_stage === "quick" ? "ZIP (files only)" : "ZIP ready") : "No ZIP yet"}">${p.zip_file_id ? `<a class="btn ${p.zip_stage === "quick" ? "btn-outline" : "btn-primary"} small" href="/api/parts/${pid}/output-packs/${p.id}/pack.zip" title="${esc(p.zip_name)}">⬇ ZIP</a>
          <div class="note">${kb(p.zip_size || 0)}${p.zip_stage === "quick" ? "<br/>files only: simulation and FEA still running" : ""}</div>` : ""}</td>
      </tr>`).join("");
  }

  function stepsRow(pid, catalogue, sf, cols, opts = {}) {
    if (!sf || !Object.keys(sf).length) return "";
    const groups = {};
    (catalogue || []).forEach((x, n) => (groups[x.group] = groups[x.group] || []).push({ ...x, n, status: "waiting" }));
    return rows(pid, [{ id: 0, rev: "From the steps", created_at: "", created_by: "", design_stage: "", status: "steps", groups }], cols, { ...opts, steps: sf })
      .replace('<td class="pk-prog"', '<td class="pk-prog note" title="No output pack yet: these files come from the steps that are done"');
  }

  function head(cols, partCol) {
    return `<thead><tr>${partCol ? "<th>Part</th>" : ""}<th>Revision</th><th>Stage</th><th>Progress</th>${cols.map((c) => `<th>${esc(c.label)}</th>`).join("")}<th>All in one ZIP</th></tr></thead>`;
  }

  // the part panel block
  function panelHtml(o) {
    const latest = o.packs[0];
    const busy = latest && (latest.status === "running" || latest.status === "queued");
    return `<p class="note">Every output of this part (tool design pack, 2D, 3D, strip layout, simulation, FEA, costs of all countries, BOM, PO pack)
        in one ZIP, made by the app in the background: you may close this window, the progress stays here. Each revision is kept.</p>
      <div class="toolbar" style="gap:12px;align-items:center;flex-wrap:wrap">
        <button type="button" class="btn btn-primary small" id="pkStart" ${busy ? "disabled" : ""}>${latest ? "Make a new revision now" : "Make output pack (one click, all outputs)"}</button>
        <span class="pk-auto"><input type="checkbox" id="pkAuto" ${o.auto ? "checked" : ""}/> <label for="pkAuto">Auto: a saved change of the part makes the
          next revision (after it has not changed for 2 min)</label></span>
        ${o.out_of_date ? `<span class="badge missing">Out of date: the part changed${o.auto && o.auto_in_s != null ? `, next revision in ~${o.auto_in_s} s` : ""}</span>` : ""}
        <span class="status" id="pkStatus"></span></div>
      ${o.packs.length ? `<div class="table-wrap"><table class="cost-table pk-table">${head(o.columns)}<tbody>${rows(o.part_id, o.packs, o.columns, { steps: o.steps_files })}</tbody></table></div>`
        : stepsRow(o.part_id, o.catalogue, o.steps_files, o.columns) ? `<div class="table-wrap"><table class="cost-table pk-table">${head(o.columns)}<tbody>${stepsRow(o.part_id, o.catalogue, o.steps_files, o.columns)}</tbody></table></div>`
        : '<p class="note">No output pack yet.</p>'}`;
  }

  // stage 71c, part page: every output of the part in its own row (latest revision of the pack), with its status, revision,
  // when it was made and its downloads; the earlier revisions stay in the table below it
  function itemsHtml(o) {
    const latest = o.packs[0];
    const busy = latest && (latest.status === "running" || latest.status === "queued");
    const label = Object.fromEntries((o.columns || []).map((c) => [c.key, c.label]));
    const made = latest ? latest.items || [] : [];
    const items = made.length ? made.map((it, n) => ({ ...it, n })) : (o.catalogue || []).map((it) => ({ ...it, status: "not made" }));
    const sf = o.steps_files || {};
    const fromStep = (it) => { const files = it.files || (it.file_id ? [it] : []);
      return !files.length && !(it.kind === "job" && it.status === "done") && !it.reused && sf[it.label] ? sf[it.label] : null; };
    const word = (it) => {
      const files = it.files || (it.file_id ? [it] : []);
      const st = fromStep(it);
      if (st) return st.state === "ready" ? `<span class="badge status" title="${esc(st.note)}">ready</span> <span class="note">${esc(st.note)}</span>`
        : `<span class="badge missing">waiting for your decision</span> <span class="note">${esc(st.note)}</span>`;
      if (files.length || (it.kind === "job" && it.status === "done") || it.reused) return '<span class="badge status">ready</span>';
      // 30 Dec 2026: every output still waiting was called "making…", so a pack that stood at one of them could not be read
      if (it.status === "running") return `<b class="note">making… ${it.pct || 0} %</b>`;
      if (busy && it.status === "waiting") return '<span class="note">waiting its turn</span>';
      if (it.status === "not made") return '<span class="note">not made yet</span>';
      return `<span class="badge missing" title="${esc(it.reason || "")}">${esc(it.status === "failed" ? "failed" : "not available")}</span>`;
    };
    const links = (it) => {
      const st = fromStep(it);
      if (st) return (st.files || []).map((f) => `${viewLink(f.url, f, f.label, "btn btn-primary small")} <a class="btn btn-outline small" href="${esc(f.url)}" title="${esc(f.filename)}">⬇ ${esc(kindOf(f.filename))}</a>`).join(" ")
        || (it.kind === "job" ? `<span class="note">${esc(st.note)}</span>` : "");
      const files = it.files || (it.file_id ? [it] : []);
      return files.map((f, k) => { const href = `/api/parts/${o.part_id}/output-packs/${latest.id}/items/${it.n}${files.length > 1 ? `?k=${k}` : ""}`;
        return `${viewLink(href, f, f.label || it.label, "btn btn-primary small")} <a class="btn btn-outline small" href="${href}"
        title="${esc(f.filename)} · ${kb(f.size || 0)}">⬇ ${esc(kindOf(f.filename))}</a>`; }).join(" ") || (it.reason ? `<span class="note">${esc(it.reason)}</span>` : "")
        || (it.from_step && it.note ? `<span class="note">${esc(it.note)}</span>` : "");
    };
    let group = "";
    return `<div class="toolbar" style="gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:10px">
        <button type="button" class="btn btn-primary small" id="pkStart" ${busy ? "disabled" : ""}>${latest ? "Make all outputs again (new revision)" : "Make all outputs (one click)"}</button>
        ${latest?.zip_file_id ? `<a class="btn btn-outline small" href="/api/parts/${o.part_id}/output-packs/${latest.id}/pack.zip">⬇ All in one ZIP (${kb(latest.zip_size || 0)})</a>` : ""}
        <span class="pk-auto"><input type="checkbox" id="pkAuto" ${o.auto ? "checked" : ""}/> <label for="pkAuto">Auto: a saved change makes the next revision</label></span>
        ${o.out_of_date ? '<span class="badge missing">Out of date: the part changed</span>' : ""}
        <span class="status" id="pkStatus"></span></div>
      ${latest ? `<div class="pk-latest">${progress(latest)}${latest.status === "queued" && latest.place > 1 ? ` <button type="button" class="btn btn-outline small pk-next" data-part="${o.part_id}" data-pack="${latest.id}" title="Run this pack right after the one being made now">Make this pack next</button>` : ""}</div>` : ""}
      <div class="table-wrap"><table class="cost-table pk-rows"><thead><tr><th>Output</th><th>Status</th><th>Revision</th><th>Made</th><th>Download</th></tr></thead><tbody>
      ${items.map((it) => { const g = it.group !== group ? (group = it.group, `<tr class="vs-head"><th colspan="5">${esc(label[it.group] || it.group)}</th></tr>`) : "";
        const st = fromStep(it);
        return `${g}<tr><td>${esc(it.label)}</td><td>${word(it)}</td><td>${st ? esc(`${st.step_label} ${st.rev}`) : latest && it.status !== "not made" ? esc(latest.rev) : "—"}</td>
          <td class="note">${!st && latest && it.status !== "not made" ? esc(when(latest.finished_at || latest.created_at)) : ""}</td><td>${latest || st ? links(it) : ""}</td></tr>`; }).join("")}
      </tbody></table></div>
      ${o.packs.length ? `<details class="card add-insert"><summary class="btn btn-outline small">All revisions of the output pack (${o.packs.length})</summary>
        <div class="table-wrap"><table class="cost-table pk-table">${head(o.columns)}<tbody>${rows(o.part_id, o.packs, o.columns, { all: true })}</tbody></table></div></details>` : ""}`;
  }

  // Refresh a block while packs run without moving what you look at: nothing is redrawn when nothing changed; otherwise the
  // left / top scroll of each table and the block height are kept, so the page does not jump back to the left or up.
  function swap(el, html) {
    if (!el || el.dataset.html === html) return;
    const wraps = [...el.querySelectorAll(".table-wrap")].map((w) => [w.scrollLeft, w.scrollTop]);
    const x = window.scrollX, y = window.scrollY;
    el.style.minHeight = `${el.offsetHeight}px`;
    el.innerHTML = html;
    el.dataset.html = html;
    el.querySelectorAll(".table-wrap").forEach((w, i) => { if (wraps[i]) [w.scrollLeft, w.scrollTop] = wraps[i]; });
    el.style.minHeight = "";
    window.scrollTo(x, y);
  }

  return { stepsRow, viewType, viewUrl, panelHtml, itemsHtml, rows, head, kindOf, swap, busy: (packs) => packs.some((p) => p.status === "running" || p.status === "queued") };
})();
