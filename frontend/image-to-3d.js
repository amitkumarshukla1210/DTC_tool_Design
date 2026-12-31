// Image to 3D.Step (31 Dec 2026): photos + sizes -> 3D STEP, 2D CAD (DXF), 2D PDF with numbered dimensions and tolerances,
// density, volume and weight; OK -> part code / name / project / process -> Parts; Not OK -> actual dimensions -> Rev.01, 02 ...
(function () {
  const { $, esc, fmt, api, options, status } = window.DTC;
  let meta = null, job = null, shown = -1;

  const view = (src, type, name) => `/viewer?src=${encodeURIComponent(src)}&type=${type}&name=${encodeURIComponent(name)}`;
  const fail = (el, e) => { el.textContent = e.message || String(e); el.className = "status run-error"; };

  async function init() {
    meta = await api("/api/image3d/meta");
    $("i3Min").textContent = meta.min_photos;
    $("i3Max").textContent = meta.max_photos;
    $("i3Material").innerHTML = `<option value="">Choose…</option>` +
      meta.materials.map((m) => `<option value="${esc(m.material)}" data-d="${m.density}">${esc(m.material)} · ${m.density} g/cm³</option>`).join("");
    $("i3Shape").innerHTML = Object.entries(meta.shapes).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    $("i3Body").innerHTML = Object.entries(meta.bodies).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    $("i3Project").innerHTML = options(meta.projects.map((p) => ({ code: p.id, name: `${p.code} · ${p.name}` })), "", "Choose…");
    $("i3Process").innerHTML = options(meta.processes.map((p) => ({ code: p.code, name: p.name })), "", "Choose…");
    $("i3Recent").innerHTML = `<option value="">New job</option>` + meta.recent.map((r) =>
      `<option value="${r.id}">${esc(r.created.replace("T", " ").slice(0, 16))} · ${esc(r.name || r.shape)} · ${esc(r.last_rev)}${r.part_code ? " · " + esc(r.part_code) : ""}</option>`).join("");
    const q = new URLSearchParams(location.search).get("job");
    if (q) { $("i3Recent").value = q; await open(q); }
  }

  $("i3Material").addEventListener("change", (e) => { $("i3Density").value = e.target.selectedOptions[0]?.dataset.d || ""; });
  $("i3Photos").addEventListener("change", (e) => {
    $("i3Thumbs").innerHTML = [...e.target.files].map((f, i) =>
      `<figure><img src="${URL.createObjectURL(f)}" alt="" /><figcaption>Photo ${i + 1}</figcaption></figure>`).join("");
  });
  $("i3Recent").addEventListener("change", async (e) => {
    if (!e.target.value) { history.replaceState(null, "", "/image-to-3d"); $("i3Result").hidden = true; job = null; return; }
    await open(e.target.value);
  });

  async function open(id) {
    try { show(await api(`/api/image3d/${id}`)); } catch (e) { fail($("i3Status"), e); }
  }

  $("i3Form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const files = $("i3Photos").files;
    if (files.length < meta.min_photos || files.length > meta.max_photos)
      return fail($("i3Status"), new Error(`Please choose ${meta.min_photos} to ${meta.max_photos} photos (you chose ${files.length}).`));
    const fd = new FormData(e.target);
    fd.delete("photos");
    [...files].forEach((f) => fd.append("photos", f, f.name));
    $("i3Make").disabled = true;
    status($("i3Status"), "Reading the photos and making the 3D…");
    try {
      const j = await api("/api/image3d", { method: "POST", body: fd });
      status($("i3Status"), "3D made. Please check it and give your judgement.", "ok");
      show(j);
    } catch (err) { fail($("i3Status"), err); }
    $("i3Make").disabled = false;
  });

  function show(j, n) {
    job = j;
    history.replaceState(null, "", `/image-to-3d?job=${j.id}`);
    shown = n ?? j.revs.length - 1;
    const r = j.revs[shown], last = shown === j.revs.length - 1;
    $("i3Result").hidden = false;
    $("i3RevName").textContent = `· ${r.rev}`;
    $("i3Revs").innerHTML = j.revs.map((x, i) =>
      `<button type="button" role="tab" class="btn btn-outline small" data-rev="${i}" aria-selected="${i === shown}">${esc(x.rev)}${x.check.diff_pct == null ? "" : ` · ${x.check.diff_pct > 0 ? "+" : ""}${fmt(x.check.diff_pct, 1)} %`}</button>`).join("");
    // every revision: software weight vs actual weight and the % difference, so he sees it come closer Rev by Rev
    $("i3History").innerHTML = `<thead><tr><th>Rev.</th><th>What changed</th><th class="num">Software weight (g)</th>
      <th class="num">Actual weight (g)</th><th class="num">Difference (g)</th><th class="num">Difference %</th><th>Weight</th><th>3D checks</th></tr></thead><tbody>` + j.revs.map((x) =>
      `<tr><td><b>${esc(x.rev)}</b></td><td>${esc(x.note)}</td><td class="num">${fmt(x.metrics.weight_g, 2)}</td>
       <td class="num">${x.check.actual_g ? fmt(x.check.actual_g, 2) : "—"}</td>
       <td class="num">${x.check.diff_g == null ? "—" : `${x.check.diff_g > 0 ? "+" : ""}${fmt(x.check.diff_g, 2)}`}</td>
       <td class="num">${x.check.diff_pct == null ? "—" : `${x.check.diff_pct > 0 ? "+" : ""}${fmt(x.check.diff_pct, 2)}`}</td>
       <td>${x.check.ok == null ? "—" : x.check.ok ? "OK" : "Not OK"}</td><td>${x.quality_ok ? "OK" : "Not OK"}</td></tr>`).join("") + "</tbody>";
    const c = r.check;
    $("i3Check").innerHTML = `<div class="i3-check ${c.ok ? "ok" : "bad"}" id="i3CheckBox">Weight check: ${esc(c.text)}${c.ok === false
      ? `. Type your actual sizes in the size comparison below to make the next Rev.` : ""}</div>`;
    const q = r.quality || [];
    $("i3Quality").innerHTML = `<thead><tr><th>Check</th><th>Result</th><th>What it found</th></tr></thead><tbody>` + q.map((x) =>
      `<tr><td>${esc(x.name)}</td><td>${x.ok ? '<span class="i3-q-ok">OK</span>' : '<span class="badge i3-q-bad">Not OK</span>'}</td>
       <td>${esc(x.text)}</td></tr>`).join("") + `</tbody>`;
    const m = r.metrics;
    $("i3Tiles").innerHTML = [
      ["Density", `${fmt(m.density, 3)} g/cm³`, j.inputs.material],
      ["Volume", `${fmt(m.volume_cm3, 2)} cm³`, `${fmt(m.bbox_mm.x, 1)} × ${fmt(m.bbox_mm.y, 1)} × ${fmt(m.bbox_mm.z, 1)} mm`],
      ["Software weight", `${fmt(m.weight_g, 2)} g`, "volume × density"],
      ["Actual weight", c.actual_g ? `${fmt(c.actual_g, 2)} g` : "—", "yours"],
      ["Difference", c.diff_g == null ? "—" : `${c.diff_g > 0 ? "+" : ""}${fmt(c.diff_g, 2)} g`, "software − actual"],
      ["Difference %", c.diff_pct == null ? "—" : `${c.diff_pct > 0 ? "+" : ""}${fmt(c.diff_pct, 2)} %`, `limit ±${c.tol_pct ?? meta.weight_tol_pct} %`],
      ["3D checks", r.quality_ok ? "OK" : "Not OK", `${r.faces} faces`],
    ].map(([k, v, s]) => `<div class="card tile"><div class="label">${k}</div><div class="value">${v}</div><div class="sub">${esc(s)}</div></div>`).join("");
    const base = `/api/image3d/${j.id}/rev/${shown}`;
    $("i3Files").innerHTML =
      `<a class="btn btn-outline" href="${base}/step" download>⬇ 3D STEP file</a>
       <a class="btn btn-outline" target="_blank" href="${view(base + "/step", "step", r.files.step)}">View 3D</a>
       <a class="btn btn-outline" href="${base}/dxf" download>⬇ 2D CAD (DXF) with dimensions</a>
       <a class="btn btn-outline" target="_blank" href="${view(base + "/dxf", "dxf", r.files.dxf)}">View 2D CAD</a>
       <a class="btn btn-outline" target="_blank" href="${base}/pdf">2D PDF with tolerances</a>`;
    $("i3Preview").src = `${base}/png`;
    $("i3Dims").innerHTML = `<thead><tr><th>No.</th><th>Dimension</th><th class="num">Nominal (mm)</th><th class="num">Tolerance ±</th>
      <th class="num">Min</th><th class="num">Max</th></tr></thead><tbody>` + r.dims.filter((d) => d.key !== "weight").map((d) =>
      `<tr><td><b>${d.no}</b></td><td>${esc(d.label)}</td><td class="num">${fmt(d.value, 2)}</td><td class="num">${d.tol}</td>
       <td class="num">${fmt(d.min, 3)}</td><td class="num">${fmt(d.max, 3)}</td></tr>`).join("") + "</tbody>";
    const changes = (r.changes || []).map((x) => `${x.no} ${x.label}: ${x.from ?? "—"} → ${x.to}${x.why ? ` (${x.why})` : ""}`);
    $("i3Notes").innerHTML = [...j.reading.notes, ...changes].map((t) => `<li>${esc(t)}</li>`).join("");
    $("i3Masks").innerHTML = j.reading.photos.map((p) =>
      `<figure><img src="/api/image3d/${j.id}/photo/${p.no}.png?mask=1" alt="" /><figcaption>Photo ${p.no}: ${esc(p.role)}</figcaption></figure>`).join("");
    // judgement: only on the newest revision, and not once the part is in Parts
    const moved = j.moved;
    $("i3OkBtn").disabled = $("i3NotOkBtn").disabled = !last || !!moved;
    if (last && !moved && !r.quality_ok) $("i3OkBtn").disabled = true;      // a 3D that failed a check never goes to Parts
    $("i3JudgeNote").innerHTML = moved
      ? `In Parts as <a href="/part?id=${moved.part_id}"><b>${esc(moved.part_code)}</b></a> (${esc(moved.rev)}).`
      : last ? (r.quality_ok ? `Judging ${esc(r.rev)}.` : `${esc(r.rev)} did not pass the 3D checks, so it cannot go to Parts. Correct the sizes (Not OK).`) : `You are looking at an earlier revision; the judgement is on ${esc(j.revs.at(-1).rev)}.`;
    $("i3Ok").hidden = !(last && !moved && j.judgement === "ok");
    $("i3Fix").hidden = !(last && !moved && j.judgement === "not_ok");
    if (j.judgement === "ok" && j.suggested && !moved) {
      const f = $("i3Ok");
      if (!f.part_code.value) f.part_code.value = j.suggested.part_code;
      if (!f.name.value) f.name.value = j.suggested.name;
    }
    if (j.judgement === "not_ok") fixRows(r);
  }

  function fixRows(r) {
    $("i3FixRows").innerHTML = r.dims.map((d) =>
      `<tr><td><b>${d.no}</b></td><td>${esc(d.label)}</td><td class="num">${d.value == null ? "—" : fmt(d.value, 2)}</td>
       <td><input type="checkbox" data-wrong="${d.key}" /></td>
       <td><input type="number" step="any" min="0" name="${d.key}" placeholder="actual" /></td>
       <td class="num" data-diff="${d.key}">—</td></tr>`).join("");
    $("i3Create").textContent = `Create 3D Rev.${String(job.revs.length).padStart(2, "0")}`;
    // typing an actual value ticks Not OK by itself
    $("i3FixRows").querySelectorAll("input[type=number]").forEach((inp) => inp.addEventListener("input", () => {
      $("i3FixRows").querySelector(`[data-wrong="${inp.name}"]`).checked = inp.value !== "";
      const d = r.dims.find((x) => x.key === inp.name), cell = $("i3FixRows").querySelector(`[data-diff="${inp.name}"]`);
      const diff = inp.value === "" || d.value == null ? null : Number(inp.value) - d.value;
      cell.textContent = diff == null ? "—" : `${diff > 0 ? "+" : ""}${fmt(diff, 2)}`;
    }));
  }

  $("i3Revs").addEventListener("click", (e) => { const b = e.target.closest("[data-rev]"); if (b) show(job, Number(b.dataset.rev)); });

  async function judge(ok) {
    try { show(await api(`/api/image3d/${job.id}/judge`, { method: "POST", body: JSON.stringify({ ok }) })); status($("i3JudgeStatus"), ""); }
    catch (e) { fail($("i3JudgeStatus"), e); }
  }
  $("i3OkBtn").addEventListener("click", () => judge(true));
  $("i3NotOkBtn").addEventListener("click", () => judge(false));

  $("i3Fix").addEventListener("submit", async (e) => {
    e.preventDefault();
    const values = {};
    $("i3FixRows").querySelectorAll("input[type=number]").forEach((i) => { if (i.value !== "") values[i.name] = i.value; });
    if (!Object.keys(values).length) return fail($("i3JudgeStatus"), new Error("Type at least one actual value."));
    $("i3Create").disabled = true;
    status($("i3JudgeStatus"), "Making the new 3D…");
    try {
      const j = await api(`/api/image3d/${job.id}/revision`, { method: "POST", body: JSON.stringify({ values }) });
      status($("i3JudgeStatus"), `${j.revs.at(-1).rev} made with the same outputs. Please judge it again.`, "ok");
      show(j);
    } catch (err) { fail($("i3JudgeStatus"), err); }
    $("i3Create").disabled = false;
  });

  $("i3Ok").addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target));
    try {
      const j = await api(`/api/image3d/${job.id}/to-parts`, { method: "POST", body: JSON.stringify(data) });
      status($("i3JudgeStatus"), `Moved to Parts as ${j.moved.part_code}.`, "ok");
      show(j);
    } catch (err) { fail($("i3JudgeStatus"), err); }
  });

  init().catch((e) => fail($("i3Status"), e));
})();
