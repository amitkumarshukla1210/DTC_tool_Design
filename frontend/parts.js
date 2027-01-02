// Part register: search/filter, part panel with revisions, history and traced geometry.
const { $, esc, fmt, inr, api, registerMeta, options, status, thumb, monthOptions } = window.DTC;
const PAGE = 50;
let offset = 0;
let meta, projects, rmMeta;
let part = null;
const LIST = !!$("filters");                       // Parts list (parts.html) or the part page (part.html, stage 71c)
// the part blocks listen here: the side panel, or on the part page the whole page (its blocks are moved into tabs)
const ROOT = LIST ? $("panelBody") : document.querySelector("main");

const filters = () => {
  const f = new FormData($("filters"));
  const q = new URLSearchParams();
  for (const [k, v] of f.entries()) if (v !== "") q.set(k, v);
  return q;
};
const nameOf = (list, code) => list.find((x) => x.code === code)?.name ?? code ?? "";

async function init() {
  meta = await registerMeta();
  rmMeta = await api("/api/rm/meta");
  projects = await api("/api/projects");
  if (!LIST) {                                     // part page: the part of ?id=
    const id = Number(new URLSearchParams(location.search).get("id"));
    return id ? openPart(id) : status($("status"), "No part chosen: open a part from the Parts list.", "error");
  }
  const f = $("filters").elements;
  f.namedItem("project_id").innerHTML = options(projects.map((p) => ({ code: p.id, name: `${p.code} · ${p.name}` })), "", "All projects");
  f.namedItem("process").innerHTML = options(meta.processes, "", "All");
  f.namedItem("stage").innerHTML = options(meta.stages, "", "All");
  f.namedItem("sourcing").innerHTML = options(meta.sourcing, "", "All");
  const url = new URLSearchParams(location.search);
  if (url.get("project")) f.namedItem("project_id").value = url.get("project");
  if (url.get("part")) return location.replace(`/part?id=${Number(url.get("part"))}`);   // old links open the part page
  await search();
}

let timer;
if (LIST) $("filters").addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(() => ((offset = 0), search()), 250);
});
if (LIST) {
  $("filters").addEventListener("submit", (e) => e.preventDefault());
  $("prev").addEventListener("click", () => ((offset = Math.max(0, offset - PAGE)), search()));
  $("next").addEventListener("click", () => ((offset += PAGE), search()));
}

// stage 77m: the list is never an empty box - "Loading parts…" until the answer, the reason and Try again if it fails
function listNote(html) {
  if (LIST && !$("table").querySelector("tr[data-id]")) $("table").innerHTML = `<tbody><tr><td class="empty">${html}</td></tr></tbody>`;
}
const retryButton = (what) => ` <button type="button" class="btn btn-outline small" data-retry="${what}">Try again</button>`;

async function start() {
  if (LIST) {
    listNote("Loading parts…");
    $("count").textContent = "Loading…";
  }
  try {
    await init();
  } catch (err) {
    const why = esc(err.message || "no answer from the app");
    if (!LIST) return status($("status"), `Could not load the part: ${err.message || "no answer from the app"}. Reload the page to try again.`, "error");
    $("count").textContent = "";
    listNote(`Could not load the parts list: ${why}.${retryButton("start")}`);
  }
}

async function search() {
  const q = filters();
  $("export").href = `/api/parts/export.xlsx?${q}`;
  q.set("limit", PAGE);
  q.set("offset", offset);
  let res;
  $("count").textContent = "Loading…";
  listNote("Loading parts…");
  try {
    res = await api(`/api/parts?${q}`);
  } catch (err) {
    $("count").textContent = "";
    listNote(`Could not load the parts list: ${esc(err.message || "no answer from the app")}.${retryButton("search")}`);
    return status($("status"), err.message || "No answer from the app.", "error");
  }
  status($("status"), "");
  $("count").textContent = res.total ? `${offset + 1}–${Math.min(offset + PAGE, res.total)} of ${fmt(res.total)} parts` : "No parts";
  $("prev").disabled = offset === 0;
  $("next").disabled = offset + PAGE >= res.total;
  $("exampleBanner").innerHTML = res.rows.some((r) => r.rm_is_example || r.tool_is_example)
    ? window.exampleBanner("Costs marked • use EXAMPLE rates or master-data values.") : "";
  const mark = (on) => (on ? ' <span class="example-mark" title="Uses example values">•</span>' : "");
  $("table").innerHTML = `<thead><tr>${isAdmin ? '<th><input type="checkbox" id="pickAll" title="Select all parts of this page" aria-label="Select all parts of this page"></th>' : ""}<th></th><th>Part code</th><th>Name</th><th>Rev</th><th>Project</th><th>Process</th>
    <th>Material</th><th>Status</th><th>Sourcing</th><th class="num">Volume (cm³)</th><th class="num">Net RM cost (INR)</th>
    <th class="num">Tool cost (INR)</th><th>File</th><th title="The rates of this month are used in every cost of the part">Month</th>${canDelete ? "<th>Action</th>" : ""}</tr></thead><tbody>` +
    (res.rows.length ? res.rows.map((r) => `<tr data-id="${r.id}">${isAdmin
      ? `<td class="pick"><input type="checkbox" data-pick="${r.id}" data-code="${esc(r.part_code)}" aria-label="Select ${esc(r.part_code)}"${picked.has(r.id) ? " checked" : ""}${r.deleting ? " disabled" : ""}></td>` : ""}<td><a class="open-part" href="/part?id=${r.id}" target="_blank" rel="noopener" title="Open ${esc(r.part_code)}" aria-label="Open ${esc(r.part_code)}">${thumb(r.thumbnail_file_id)}</a></td>
      <td><b>${esc(r.part_code)}</b></td><td>${esc(r.name)}${r.is_assembly ? ' <span class="badge assy">assembly</span>' : ""}</td>
      <td>${esc(r.rev ?? "")}</td><td>${esc(r.project_code)}</td><td>${esc(nameOf(meta.processes, r.process))}</td>
      <td>${esc(r.material)}</td><td title="${esc(r.at?.result ? `Result: ${r.at.result}` : "")}">${r.at ? `<small class="at-group">${esc(r.at.group)}</small> ${esc(r.at.stage)} <span class="at-rev">- Rev${esc(r.at.rev)}</span>` : ""}</td>
      <td>${esc(nameOf(meta.sourcing, r.sourcing))}</td>
      <td class="calc num">${r.geometry?.volume_cm3 != null ? fmt(r.geometry.volume_cm3, 2) : "—"}</td>
      <td class="calc num">${r.rm_cost_inr != null ? fmt(r.rm_cost_inr, 2) : r.costing ? "working…" : "—"}${mark(r.rm_is_example)}</td>
      <td class="calc num" title="${r.tool_capex_inr != null ? `Tool CAPEX ${fmt(r.tool_capex_inr, 0)} INR` : ""}">${r.tool_cost_inr != null ? fmt(r.tool_cost_inr, 0) : r.costing ? "working…" : "—"}${mark(r.tool_is_example)}</td>
      <td>${r.file_id ? "STEP" : '<span class="badge missing">File missing</span>'}</td>
      <td><select data-month="${r.id}" data-no-search aria-label="Costing month of ${esc(r.part_code)}"${canEdit ? "" : " disabled"}>${monthOptions(r.cost_month, rmMeta.month)}</select></td>${canDelete
        ? `<td><button type="button" class="btn btn-outline btn-danger small" data-del="${r.id}" data-code="${esc(r.part_code)}"
            data-name="${esc(r.name)}" title="Delete this part and its whole history${isAdmin ? "" : " (a backup is made first)"}"${r.deleting ? " disabled" : ""}>${r.deleting ? "Deleting…" : "Delete"}</button></td>` : ""}</tr>`).join("")
      : `<tr><td colspan="${14 + (canDelete ? 1 : 0) + (isAdmin ? 1 : 0)}" class="empty">No parts match. Import parts on the Import page.</td></tr>`) + "</tbody>";
  // a delete that still runs (its backup can take minutes), also after the page was opened again: look again until it is done
  watchCosts(res.rows.filter((r) => r.costing).map((r) => r.id));
  const busy = res.rows.filter((r) => r.deleting).map((r) => r.part_code);
  clearTimeout(watchDelete);
  if (busy.length) {
    if (!deletingHere) deleteNote(`Deleting ${busy.join(", ")}. If a backup is made first, this can take some minutes. You can keep working.`);
    watchDelete = setTimeout(search, 5000);
    watched = busy;
  } else if (watched.length) {
    if (!deletingHere) deleteNote(watched.some((c) => res.rows.some((r) => r.part_code === c))
      ? `${watched.join(", ")}: the delete did not finish, the part is still here. Press Delete again to see why.` : `Deleted: ${watched.join(", ")}.`);
    watched = [];
  }
}
// imported parts whose costs are worked out behind: the list is drawn again when one of them is ready
let costTimer = 0;
function watchCosts(ids) {
  clearTimeout(costTimer);
  if (!ids.length) return;
  costTimer = setTimeout(async () => {
    const r = await api("/api/costs-to-do").catch(() => null);
    if (r && ids.some((i) => !r.ids.includes(i))) search(); else watchCosts(ids);
  }, 3000);
}
let watchDelete = 0, watched = [], deletingHere = 0;
let isAdmin = false;                       // an admin may select several parts and delete them with the password
const picked = new Map();                  // part id -> part code, over all pages of the list

function pickBar() {
  let el = document.getElementById("pickBar");
  if (!el) {
    el = document.createElement("div");
    el.id = "pickBar";
    el.className = "delete-note pick-bar";
    el.innerHTML = '<span></span><button type="button" class="btn btn-outline small" id="pickDelete">Delete selected</button>' +
      '<button type="button" class="btn btn-outline small" id="pickClear">Clear</button>';
    el.querySelector("#pickDelete").onclick = () => askDelete();
    el.querySelector("#pickClear").onclick = () => { picked.clear(); $("table").querySelectorAll("[data-pick], #pickAll").forEach((c) => { c.checked = false; }); pickBar(); };
    document.body.append(el);
  }
  el.hidden = !picked.size;
  el.querySelector("span").textContent = `${picked.size} part(s) selected`;
}

// the admin sees which parts go and types the password once (no backup: owner's rule)
function askDelete() {
  const d = document.createElement("dialog");
  d.className = "delete-ask";
  d.innerHTML = `<form><h3>Delete ${picked.size} part(s) and their whole history?</h3><p class="codes"></p>
    <p>Revisions, costs, BOM lines, simulations, drawings and saved files are deleted. <b>No backup is made: only an older backup can bring them back.</b></p>
    <label>Your admin password<input type="password" name="password" autocomplete="current-password" required></label>
    <p class="say" role="status"></p><div class="dialog-actions"><button type="button" class="btn btn-outline" data-no>Cancel</button>
    <span class="spacer"></span><button type="submit" class="btn btn-primary">Delete</button></div></form>`;
  d.querySelector(".codes").textContent = [...picked.values()].join(", ");
  document.body.append(d);
  const form = d.querySelector("form"), pw = form.elements.password, go = form.querySelector("[type=submit]");
  d.querySelector("[data-no]").onclick = () => d.close();
  d.onclose = () => d.remove();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const n = picked.size;
    go.disabled = true;
    d.querySelector(".say").textContent = `Deleting ${n} part(s) …`;
    deletingHere++;
    try {
      const r = await api("/api/parts/delete-many", { method: "POST", body: JSON.stringify({ part_ids: [...picked.keys()], password: pw.value }) });
      picked.clear();
      pickBar();
      d.close();
      deleteNote(r.message);
      await search();
    } catch (err) {
      d.querySelector(".say").textContent = err.message || "No answer from the app.";
      go.disabled = false;
    } finally {
      pw.value = "";
      deletingHere--;
    }
  };
  d.showModal();
  pw.focus();
}

// what Delete does, always on the screen (the line above the list is out of sight on the lower rows)
function deleteNote(text) {
  let el = document.getElementById("deleteNote");
  if (!el) {
    el = document.createElement("div");
    el.id = "deleteNote";
    el.className = "delete-note";
    el.setAttribute("role", "status");
    el.innerHTML = '<span></span><button type="button" class="btn btn-outline small">Close</button>';
    el.querySelector("button").onclick = () => { el.hidden = true; };
    document.body.append(el);
  }
  el.querySelector("span").textContent = text;
  el.hidden = false;
}
// a click on the picture opens the part page in a new browser tab (owner, 27 Dec 2026; before: anywhere on the row)
const setMonth = (id, month) => api(`/api/parts/${id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ costing_month: month }) });
// the Action column: Delete, for whoever may delete parts (Admin -> Permissions, "Delete parts")
let canDelete = false, canEdit = true;
if (LIST) fetch("/api/auth/me").then((r) => (r.ok ? r.json() : null)).then((me) => {
  canDelete = !!me?.permissions?.delete_part;
  canEdit = me?.user?.role !== "viewer";
  isAdmin = canDelete && me?.user?.role === "admin";
  if ((canDelete || !canEdit) && rmMeta && $("table").querySelector("tbody")) search();      // the list is already shown: add the column
}).catch(() => {});

async function deletePart(btn) {
  const code = btn.dataset.code, name = btn.dataset.name;
  const typed = prompt(`Delete part ${code} · ${name} and its WHOLE history?\n\nIts revisions, RM / tool / part cost versions, suppliers, ` +
    `BOM lines, output packs, simulation and FEA runs, drawings, saved files and history are deleted.\n` +
    `${isAdmin ? "You are an admin: NO backup is made. Only an older backup can bring it back." : "A backup ZIP is made first (DTC_Restore.bat brings it back)."}\n\nType the part code ${code} to confirm:`);
  if (typed == null) return deleteNote(`${code} was not deleted: the box was closed without OK.`);
  btn.disabled = true;
  btn.textContent = "Deleting…";
  deletingHere++;
  deleteNote(isAdmin ? `Deleting ${code} …` : `Deleting ${code}: a backup is made first. This can take some minutes with much data. You can keep working.`);
  try {
    const r = await api(`/api/parts/${Number(btn.dataset.del)}?confirm=${encodeURIComponent(typed.trim())}`, { method: "DELETE" });
    picked.delete(Number(btn.dataset.del));
    pickBar();
    deleteNote(r.message);
    await search();
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Delete";
    deleteNote(`${code} was NOT deleted. ${err.message || "No answer from the app."}`);
  } finally {
    deletingHere--;
  }
}

if (LIST) $("table").addEventListener("click", (e) => {
  const tick = e.target.closest("td.pick, #pickAll");
  if (tick) {
    const boxes = tick.id === "pickAll" ? [...$("table").querySelectorAll("[data-pick]:not(:disabled)")] : [tick.querySelector("input")];
    if (tick.id === "pickAll") boxes.forEach((c) => { c.checked = tick.checked; });
    else if (e.target.tagName !== "INPUT" && !boxes[0].disabled) boxes[0].checked = !boxes[0].checked;
    boxes.forEach((c) => (c.checked ? picked.set(Number(c.dataset.pick), c.dataset.code) : picked.delete(Number(c.dataset.pick))));
    return pickBar();
  }
  const del = e.target.closest("button[data-del]");
  if (del) return deletePart(del);
  const again = e.target.closest("[data-retry]");
  if (again) return again.dataset.retry === "search" ? search() : start();
});
// Month of a part, in the list: its costs are worked out again with the rates of that month
if (LIST) $("table").addEventListener("change", async (e) => {
  const sel = e.target.closest("select[data-month]");
  if (!sel) return;
  sel.disabled = true;
  status($("status"), "Working out the cost with the rates of the chosen month…");
  try {
    await setMonth(Number(sel.dataset.month), sel.value);
    await search();
    status($("status"), "Costs worked out with the rates of the chosen month.", "ok");
  } catch (err) {
    await search();
    status($("status"), err.message, "error");
  }
});

// ---------- part panel ----------
if ($("panelClose")) $("panelClose").addEventListener("click", () => {
  $("panel").hidden = true;
  history.replaceState(null, "", location.pathname);
});

async function openPart(id) {
  sheetOps = null;
  sheetOpsReset = false;
  sheetCompare = null;      // a saved change (die type, operations, volume) makes the comparison stale
  let waiting = true;                                        // its name and picture at once; the costs can take a while the first time
  if (!LIST) api(`/api/parts/${id}?brief=true`).then((q) => { if (waiting) window.PartTabs?.first(q); }).catch(() => {});
  try {
    part = await api(`/api/parts/${id}`).finally(() => { waiting = false; });
  } catch (err) {
    return status($("status"), err.message, "error");
  }
  if (LIST) history.replaceState(null, "", `?part=${id}`);
  const p = part, none = Promise.resolve(null);
  window.PartTabs?.first(p);                                 // part page: name and picture now, the rest when it is worked out
  // everything the panel shows is asked for at the same time (before: one request after the other)
  const get = (url, fallback = null) => api(url).catch(() => fallback);
  const sheet = !p.is_assembly && /sheet_metal/.test(p.process || "")
    ? api(`/api/parts/${id}/sheet-tools`).catch((err) => ({ problem: err.message })) : none;
  const [trace, rmTrace, rmVersions, choices, toolTrace, toolVersions, sh, loop, sup, suppliers] = await Promise.all([
    p.file_id && !p.is_assembly ? get(`/api/parts/${id}/trace`) : none,
    p.rm?.applicable && !p.rm.problem ? get(`/api/parts/${id}/rm-cost/trace`) : none,
    p.rm?.versions ? get(`/api/parts/${id}/rm-cost`, []) : Promise.resolve([]),
    bomChoices ? Promise.resolve(bomChoices) : get("/api/tool-bom/choices"),
    p.tool?.versions || (p.tool?.applicable && !p.tool.problem) ? get(`/api/parts/${id}/tool-cost/trace`) : none,
    p.tool?.versions ? get(`/api/parts/${id}/tool-cost`, []) : Promise.resolve([]),
    sheet,
    p.is_assembly ? none : get(`/api/parts/${id}/design-loop`),
    none,                                                    // suppliers & quotes: removed from the panel (stage 50)
    Promise.resolve([]),
  ]);
  if (part !== p) return;                                   // another part was opened meanwhile
  Object.assign(p, { trace, rmTrace, rmVersions, toolTrace, toolVersions, sheet: sh, loop, sup, layout: null });
  bomChoices = choices;
  supplierList = suppliers;
  if (sh && !sh.problem) p.layout = await get(`/api/parts/${id}/sheet-layout`);
  p.isFin = (meta.processes.find((x) => x.code === p.process) || {}).part_type === "fin";
  // the part cost works out the cycle time from the simulation of the 3D model (stage 42): seconds on a large part.
  // The panel opens now; the part cost fills in when it is ready.
  const wantPiece = !p.is_assembly && p.tool?.applicable;
  p.piece = null;
  p.piecePending = wantPiece;
  renderPart();
  $("panel").hidden = false;
  if (p.isFin) finLoad(p);
  packLoad(p);                // stage 66: output packs (progress of a running pack)
  famLoad(p);                 // stage 68: the part's family tool and its switch
  p.piecePromise = wantPiece ? get(`/api/parts/${id}/piece-cost`).then((r) => {
    p.piecePending = false;
    p.piece = r;
    const box = $("pieceBox");
    if (part === p && box) { box.innerHTML = pieceBlock(p); applyVersus(p); window.PartTabs?.header(); }
  }) : Promise.resolve();
  // stage 48: every tool / part cost line next to the comparison country (China unless changed); fills in when ready
  // (part page: asked for when a cost page is opened - it takes long on a large part and kept the open page waiting)
  p.vs = null;
  p.askVersus = () => {
    p.askVersus = null;
    if (wantPiece) api(`/api/parts/${id}/vs-country`).catch((err) => ({ problem: err.message })).then((r) => {
      p.vs = r;
      if (part === p) applyVersus(p);
    });
  };
  if (!window.PartTabs?.costPage || PartTabs.costPage()) p.askVersus();
  return p.piecePromise;
}

function geometryRows(g) {
  if (!g || g.assembly) return g?.assembly ? `<tr><td>Structure</td><td class="calc">${g.children.map(([n, q]) => `${esc(n)} × ${q}`).join(", ")}</td></tr>` : "";
  const b = g.bbox_mm;
  return `<tr><td>Volume</td><td class="calc num"><button type="button" class="tv" data-trace="volume">${fmt(g.volume_cm3, 3)} cm³</button></td></tr>
    ${weightRows()}
    <tr><td>Bounding box L × W × H</td><td class="calc num">${fmt(b.length, 1)} × ${fmt(b.width, 1)} × ${fmt(b.height, 1)} mm</td></tr>
    <tr><td>Projected area (along ${esc(g.pull_direction.toUpperCase())})</td><td class="calc num"><button type="button" class="tv" data-trace="proj">${fmt(g.projected_area_mm2[g.pull_direction] / 100, 2)} cm²</button></td></tr>
    <tr><td>Main wall / sheet thickness</td><td class="calc num">${fmt(g.wall_mm, 2)} mm (${fmt(g.sheet_share * 100, 0)} % of the surface)${g.bend_count != null ? ` · ${g.bend_count} bend${g.bend_count === 1 ? "" : "s"}` : ""}</td></tr>`;
}

// Body (plastic / metal) weight, insert weight and total, each clickable to its trace.
function weightRows() {
  const n = part.trace?.nodes || {};
  const tv = (id, d = 2) => (n[id] ? `<button type="button" class="tv" data-trace="${id}">${fmt(n[id].value, d)} g</button>` : null);
  const warn = (part.trace?.warnings || []).map((w) => `<p class="note">${esc(w)}</p>`).join("");
  if (!part.inserts.length)
    return `<tr><td>Net weight</td><td class="calc num">${tv("weight") ?? "set a material to calculate"}</td></tr>`;
  return `<tr><td>Body weight (${esc(part.material || "material not set")}, without inserts)</td><td class="calc num">${tv("weight") ?? "set a material to calculate"}</td></tr>
    <tr><td>Insert weight (${fmt(part.insert_count)} insert${part.insert_count === 1 ? "" : "s"})</td><td class="calc num">${tv("insert_weight") ?? "—"}</td></tr>
    <tr class="total"><td>Total part weight</td><td class="calc num">${tv("total_weight") ?? "—"}${warn}</td></tr>`;
}

// Material choices: estimator materials, then bought-out insert materials.
// The recommended grade of the material's type (Master data → Materials); the material stays your choice.
// Other grades of the type: up to 3 named, the rest as a count; "choose" opens the searchable Sub material list.
function otherGrades(r) {
  const others = r.grades.filter((g) => g !== r.material);
  if (!others.length) return "";
  const named = others.slice(0, 3).map(esc).join(", ");
  const more = others.length > 3 ? ` + ${others.length - 3} more` : "";
  return `(${others.length} other grade${others.length > 1 ? "s" : ""} of this type: ${named}${more}
    <button type="button" class="btn-link" id="chooseOtherGrade">choose</button>)`;
}

function materialHint(p) {
  const r = p.material_recommendation;
  if (!r) return "";
  return r.is_recommended
    ? `<p class="note span2">★ ${esc(r.material)} is the recommended ${esc(r.material_type)} grade.</p>`
    : `<p class="note span2">Recommended ${esc(r.material_type)} grade: <b>★ ${esc(r.material)}</b>
        <button type="button" class="btn btn-outline small" id="useMaterialRec" data-material="${esc(r.material)}">Use it</button>
        ${otherGrades(r)}</p>`;
}

function materialOptions(value) {
  const opt = (m) => `<option value="${esc(m)}" ${m === value ? "selected" : ""}>${esc(m)}</option>`;
  const known = meta.materials.includes(value) || meta.insert_materials.some((m) => m.name === value);
  return `<option value="">—</option>${value && !known ? opt(value) : ""}<optgroup label="Part materials">${meta.materials.map(opt).join("")}</optgroup>` +
    `<optgroup label="Insert materials">${meta.insert_materials.map((m) => opt(m.name)).join("")}</optgroup>`;
}

// Main material → sub material (stage 53): Master data → Materials material type = main, the grade = sub; codes shown.
function materialGroups() {
  const tree = (meta.material_tree || []).map((g) => ({ main: g.main, subs: g.subs.map((x) => ({ value: x.material, label: `${x.material} · ${x.code}` })) }));
  if (meta.insert_materials?.length) tree.push({ main: "Insert materials", subs: meta.insert_materials.map((m) => ({ value: m.name, label: m.name })) });
  return tree;
}

function subOptions(main, value) {
  const g = materialGroups().find((x) => x.main === main);
  const subs = g ? g.subs : [];
  const extra = value && !subs.some((x) => x.value === value) ? `<option value="${esc(value)}" selected>${esc(value)}</option>` : "";
  return `<option value="">—</option>${extra}` + subs.map((x) => `<option value="${esc(x.value)}" ${x.value === value ? "selected" : ""}>${esc(x.label)}</option>`).join("");
}

function materialPicker(value) {
  const groups = materialGroups();
  const main = groups.find((g) => g.subs.some((x) => x.value === value))?.main || "";
  return `<label>Main material <select data-main-material>${`<option value="">—</option>` +
      groups.map((g) => `<option value="${esc(g.main)}" ${g.main === main ? "selected" : ""}>${esc(g.main)}</option>`).join("")}</select></label>
    <label>Sub material (grade) <select name="material">${subOptions(main, value)}</select></label>`;
}
document.addEventListener("change", (e) => {
  const m = e.target.closest("select[data-main-material]");
  if (!m) return;
  const sub = m.closest("form, .grid2, div")?.querySelector('select[name="material"]');
  if (sub) sub.innerHTML = subOptions(m.value, "");
});

// Shape + dimension inputs (Part register setup → Insert shapes) for a part without a 3D file.
function dimsFields(dims, prefix = "") {
  const shape = meta.insert_shapes.find((s) => s.code === dims?.shape);
  return `<label>Shape <select name="${prefix}shape" data-dims="${prefix}">${options(meta.insert_shapes, dims?.shape, "— (use the 3D file)")}</select></label>
    <span class="dims" data-for="${prefix}">${shape ? shape.dims.map((d) => `<label>${esc(d)} <input type="number" min="0" step="any" name="${prefix}dim_${d}" value="${dims?.[d] ?? ""}" required /></label>`).join("") : ""}</span>`;
}

function readDims(f, prefix = "") {
  const shape = f.get(`${prefix}shape`);
  if (!shape) return null;
  const out = { shape };
  for (const [k, v] of f.entries()) if (k.startsWith(`${prefix}dim_`)) out[k.slice(prefix.length + 4)] = v;
  return out;
}

const priceFields = (p = {}, prefix = "") => `
  <label>Price per piece <input type="number" min="0" step="any" name="${prefix}unit_price" value="${p.unit_price ?? ""}" /></label>
  <label>Currency <input name="${prefix}price_currency" maxlength="10" value="${esc(p.price_currency ?? "INR")}" /></label>
  <label>Price source <input name="${prefix}price_source" placeholder="supplier quote, catalogue, estimate" value="${esc(p.price_source ?? "")}" /></label>
  <label>Price month <input name="${prefix}price_month" placeholder="2026-10" pattern="\\d{4}-\\d{2}" value="${esc(p.price_month ?? "")}" /></label>
  <label class="check span2"><input type="checkbox" name="${prefix}price_is_example" value="true" ${p.price_is_example ? "checked" : ""} /> Example price (replace later)</label>`;


// ---------- raw-material (RM) cost ----------
function rmBlock(p) {
  if (p.is_assembly) return "";
  const rm = p.rm, v = rm.latest, tr = p.rmTrace;
  const tv = (id, text) => `<button type="button" class="tv" data-rmtrace="${id}">${text}</button>`;
  const node = (id) => tr?.nodes[id];
  const amount = (id, unit, d = 2) => (node(id) ? tv(id, `${fmt(node(id).value, d)} ${unit}`) : "—");
  const example = v?.is_example ? ' <span class="badge badge-example" title="Some rates used are placeholders">EXAMPLE rates</span>' : "";
  let html = `<h3 class="block-title">Raw-material (RM) cost</h3>`;
  // stage 50: inputs, producing country and the countries costed next to it come first, the result table under them
  let inputsHtml = "";
  if (rm.applicable) {
    const typed = p.rm_inputs || {};
    inputsHtml = `<details class="card add-insert" data-tab="input" ${Object.keys(typed).length || p.country || p.costing_month_typed ? "open" : ""}>
      <summary class="btn btn-outline small">RM inputs, country and month</summary>
      <form id="rmForm" class="grid2">
        <label>Producing country (yours: stored and used in BOM, dashboard, PO) <select name="country"><option value="">Default (${esc(p.effective_country)})</option>
          ${rmMeta.countries.map((c) => `<option value="${esc(c.code)}" ${c.code === p.country ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
        <label>Also cost in (columns next to yours; Ctrl / Shift to pick several) <select name="compare_countries" multiple size="4">
          ${rmMeta.countries.filter((c) => c.code !== p.effective_country).map((c) => `<option value="${esc(c.code)}" ${(p.effective_compare_countries || []).includes(c.code) ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
        <label>Costing month <input name="costing_month" placeholder="blank = ${esc(p.cost_month)}" pattern="\\d{4}-\\d{2}" value="${esc(p.costing_month_typed || "")}" /></label>
        <p class="note span2">Leave a box empty to use the default shown. A value you type replaces it and is traced as your input.
          Money values are in the producing country's currency.</p>
        ${rm.overridable.map((i) => `<label>${esc(i.label)} (${esc(i.unit)})
          <input type="number" min="0" step="any" name="in_${esc(i.variable)}" value="${typed[i.variable] ?? ""}"
            placeholder="${i.default != null ? esc(i.default) : i.source === "rate" ? "approved rate" : "from the 3D file"}" /></label>`).join("")}
        <label>Material bought from (R6 import) <select name="rm_bought_from"><option value="">Master data (Imported items)</option>
          ${rmMeta.countries.map((c) => `<option value="${esc(c.code)}" ${c.code === typed.rm_bought_from ? "selected" : ""}>${esc(c.name)}${c.code === "IN" ? " (local)" : ""}</option>`).join("")}</select></label>
        <label>Material supplier (its own anti-dumping rate) <input name="rm_supplier" value="${esc(typed.rm_supplier || "")}" placeholder="blank = master data / all suppliers" /></label>
        <label>Material HS code <input name="rm_hs_code" value="${esc(typed.rm_hs_code || "")}" placeholder="blank = master data" /></label>
        <p class="note span2">An imported material is priced landed in India: its price in that country, freight, insurance, basic duty,
          SWS, anti-dumping duty, IGST (credit when claimable), clearance and inland transport.</p>
        <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary">Save and calculate</button></div>
        <p class="status span2" id="rmStatus"></p>
      </form></details>`;
  }
  html += inputsHtml;

  if (v?.is_example) html += window.exampleBanner("Replace the EXAMPLE rates on the Rates page before using this cost.");
  if (rm.problem) html += `<p class="warn">${esc(rm.problem)}</p>`;
  if (rm.outdated) {
    html += `<p class="warn">${esc(rm.outdated)}
      ${rm.rate_changes.map((c) => `<br/>${esc(c.rate)}: ${fmt(c.old_value, 2)} (${esc(c.old_month)}) → <b>${fmt(c.new_value, 2)}</b> (${esc(c.new_month)})`).join("")}
      <br/><button type="button" class="btn btn-primary small" id="rmRecalc">${rm.latest ? "Recalculate with latest rates" : "Calculate RM cost"}</button></p>`;
  }
  if (rm.weights && !v) html += `<p class="note">Weights are calculated; the cost needs the missing rate. Gross weight ${fmt(rm.weights.gross_g, 2)} g.</p>`;
  if (v && tr) {
    const cur = tr.currency;
    const has = (id) => node(id);
    html += `<div class="table-wrap"><table class="cost-table" data-vsblock="rm"><tbody>
      <tr><td>Net weight (body, from the 3D file × density)</td><td class="calc num">${amount("weight", "g")}</td></tr>
      <tr><td>Gross weight</td><td class="calc num">${amount("calc:gross_g", "g")}</td></tr>
      ${has("feed:feed_g") ? `<tr><td>Feed system per part, from the tool design (${esc(Object.values(tr.nodes)
        .filter((x) => x.id.startsWith("feed:feed_") && x.unit === "cm³" && !["feed:feed_cm3", "feed:feed_shot_cm3"].includes(x.id) && x.value > 0)
        .map((x) => x.label.replace(" volume", "").toLowerCase()).join(", ") || "nothing cut off")})</td>
        <td class="calc num">${amount("feed:feed_g", "g")}</td></tr>` : ""}
      ${has("strip:pitch_mm") ? `<tr><td>Strip pitch × width, from the strip of the tool${node("strip:carrier_mm") ? " (blank strip, no carrier)" : ""}</td>
        <td class="calc num">${amount("strip:pitch_mm", "mm", 1)} × ${amount("strip:strip_width_mm", "mm", 1)}</td></tr>` : ""}
      ${has("calc:loss_g") ? `<tr><td>Process / melt loss</td><td class="calc num">${amount("calc:loss_g", "g")}</td></tr>` : ""}
      <tr><td>Returns / scrap</td><td class="calc num">${amount("calc:returns_g", "g")}</td></tr>
      <tr><td>Material used per part</td><td class="calc num">${amount("calc:input_g", "g")}</td></tr>
      <tr><td>Material yield</td><td class="calc num">${amount("calc:material_yield_pct", "%", 1)}</td></tr>
      ${has("in:blanks_per_sheet") ? `<tr><td>Blanks per sheet</td><td class="calc num">${amount("in:blanks_per_sheet", "pcs", 0)}</td></tr>` : ""}
      ${has("calc:stock_volume_cm3") ? `<tr><td>Bar stock${tr.stock ? ` (${esc(tr.stock.label)})` : ""}</td><td class="calc num">${amount("calc:stock_volume_cm3", "cm³", 1)}</td></tr>` : ""}
      ${has("calc:virgin_g") ? `<tr><td>Scrap used again (${fmt(node("in:scrap_reuse_pct").value, 1)} % of the scrap)</td><td class="calc num">${amount("calc:reused_g", "g")}</td></tr>
      <tr><td>Virgin material bought per part</td><td class="calc num">${amount("calc:virgin_g", "g")}</td></tr>
      <tr><td>Scrap left to sell</td><td class="calc num">${amount("calc:sold_g", "g")}</td></tr>` : ""}
      <tr><td>Material rate (${esc(tr.country)}, ${esc(tr.as_of)})${tr.imported ? ` · imported from ${esc(tr.imported.bought_from)}, HS ${esc(tr.imported.hs_code)}, landed${tr.imported.landed.add ? ` incl. anti-dumping duty ${fmt(tr.imported.landed.add, 2)} INR/kg` : ""}` : ""}${(tr.import_notes || []).map((n) => `<div class="note">${esc(n)}</div>`).join("")}</td>
        <td class="calc num">${amount((tr.inputs || []).find((i) => i.variable === "material_rate")?.node || "in:material_rate", cur + "/kg")}</td></tr>
      <tr><td>RM cost (${has("calc:virgin_g") ? "virgin" : "material used"} × rate)</td><td class="calc num">${amount("calc:rm_cost", cur)}</td></tr>
      ${has("calc:scrap_value") ? `<tr><td>Scrap selling rate (${node("in:scrap_rate_pct_of_rm").value > 0
        ? `${fmt(node("in:scrap_rate_pct_of_rm").value, 1)} % of the RM rate` : "fixed rate"})</td><td class="calc num">${amount("calc:scrap_value", cur + "/kg")}</td></tr>` : ""}
      <tr><td>Scrap credit${has("calc:sold_g") ? " (scrap sold)" : ""}</td><td class="calc num">${amount("calc:scrap_credit", cur)}</td></tr>
      <tr class="total"><td>Net RM cost per part · version ${v.version}${example}</td>
        <td class="calc num">${tv(tr.root, `${fmt(v.net_rm_cost, 2)} ${esc(cur)}`)}${cur !== "INR" ? `<div class="note">${fmt(v.net_rm_cost_inr, 2)} INR</div>` : ""}</td></tr>
    </tbody></table></div>
    <p class="note">Click any value for its formula, inputs, sources and rate versions (#${v.rates_used.map((r) => r.id).join(", #")}).
      Stored ${esc(v.created_at.slice(0, 16).replace("T", " "))} by ${esc(v.created_by)} · ${esc(v.reason)}.
      <a class="link" href="/api/parts/${p.id}/rm-cost/export.xlsx">Excel</a> · <a class="link" href="/api/parts/${p.id}/rm-cost/export.pdf">PDF</a>
      ${p.file_id ? ` · <a class="link" href="/estimate?part=${p.id}">Open in Estimate</a>` : ""}</p>`;
  }
  if (rm.versions) {
    html += `<details class="card add-insert"><summary class="btn btn-outline small">RM cost versions (${rm.versions})</summary>
      <div class="table-wrap"><table class="cost-table" id="rmVersions"><thead><tr><th>Ver</th><th>Rev</th><th>Material</th><th>Country</th><th>Month</th>
        <th class="num">Net RM cost</th><th class="num">INR</th><th>Rates</th><th>Why</th><th>By / when</th></tr></thead><tbody>
        ${p.rmVersions.map((x) => `<tr class="clickable" data-rmversion="${x.version}"><td><b>${x.version}</b></td><td>${esc(x.rev)}</td><td>${esc(x.material)}</td>
          <td>${esc(x.country)}</td><td>${esc(x.as_of)}</td><td class="calc num">${fmt(x.net_rm_cost, 2)} ${esc(x.currency)}</td><td class="calc num">${fmt(x.net_rm_cost_inr, 2)}</td>
          <td>#${x.rates_used.map((r) => r.id).join(", #")}${x.is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}</td>
          <td>${esc(x.reason)}</td><td>${esc(x.created_by)} · ${esc(x.created_at.slice(0, 16).replace("T", " "))}</td></tr>`).join("")}</tbody></table></div>
      <p class="note">Old versions are never changed. Click a version to see its full trace.</p></details>`;
  }
  return html;
}

// ---------- tool cost (stage 4) ----------
// ---------- machined parts: machining & fixture (stage 37) ----------
function machiningBlock(p) {
  const t = p.tool, v = t.latest, tr = p.toolTrace;
  const stored = v && tr?.stored;
  const tv = (id, text) => (tr?.nodes[id] ? `<button type="button" class="tv" data-tooltrace="${id}">${text}</button>` : text);
  const val = (id, unit, d = 1) => (tr?.nodes[id] ? tv(id, `${fmt(tr.nodes[id].value, d)} ${esc(unit)}`) : "—");
  const inrNote = (x) => (tr && tr.currency !== "INR" && x != null ? `<div class="note">${fmt(x, 0)} INR</div>` : "");
  let html = `<h3 class="block-title">Machining &amp; fixture</h3>`;
  if (tr?.example?.any) html += window.exampleBanner(esc(tr.example.detail));
  if (t.problem) html += `<p class="warn">${esc(t.problem)}</p>`;
  if (t.outdated) {
    html += `<p class="warn">${esc(t.outdated)}
      ${t.rate_changes.map((c) => `<br/>${esc(c.rate)}: ${fmt(c.old_value, 2)} (${esc(c.old_month)}) → <b>${fmt(c.new_value, 2)}</b> (${esc(c.new_month)})`).join("")}
      <br/><button type="button" class="btn btn-primary small" id="toolRecalc">${v ? "Recalculate with latest rates" : "Calculate machining &amp; fixture"}</button></p>`;
  }
  if (tr) {
    const cur = tr.currency, st = tr.stock, m = tr.trial.machine;
    const drilled = tr.holes.filter((h) => !(tr.route === "turned" && h.on_turn_axis));
    html += `<div class="table-wrap"><table class="cost-table"><tbody>
      <tr><td>Route · machine</td><td class="calc num">${esc(tr.route)} · ${esc(m.machine_id)} (${esc(m.name)})<div class="note">${esc(tr.route_why)}</div></td></tr>
      <tr><td>Bar stock (smallest standard size, Stock sizes)</td><td class="calc num">${esc(st.label)}<div class="note">needs ${esc(st.needed)}</div></td></tr>
      <tr><td>Drilled holes</td><td class="calc num">${drilled.length ? drilled.map((h) => `Ø${fmt(h.dia_mm, 1)} × ${fmt(h.depth_mm, 0)}`).join(", ") : "none"}</td></tr>
      <tr><td>Volume machined away</td><td class="calc num">${val("calc:removed_cm3", "cm³")}</td></tr>
      <tr><td>Roughing · finishing · drilling</td><td class="calc num">${val("calc:rough_min", "min", 2)} · ${val("calc:finish_min", "min", 2)} · ${val("calc:drill_min", "min", 2)}</td></tr>
      <tr><td>Tool changes and rapids</td><td class="calc num">${val("calc:idle_min", "min", 2)}</td></tr>
      <tr><td>Loading · set-up per part</td><td class="calc num">${val("calc:handling_s", "s", 0)} · ${val("calc:setup_share_s", "s", 1)}</td></tr>
      <tr class="total"><td>Machining time per part (cycle of the part cost)</td><td class="calc num">${val("calc:cycle_s", "s", 0)}
        <div class="note">${fmt(tr.nodes["calc:cycle_s"].value / 60, 2)} min</div></td></tr>
      <tr><td>Machines needed for the annual volume</td><td class="calc num">${val("calc:machines_needed", "", 0)} (${val("calc:hours_per_year", "h/yr", 0)})</td></tr>
      <tr class="total"><td>${esc(tr.nodes[tr.root].label)}${stored ? ` · version ${v.version}` : ""}${tr.example?.any ? ' <span class="badge badge-example">EXAMPLE values</span>' : ""}</td>
        <td class="calc num">${tv(tr.root, `${fmt(tr.value, 0)} ${esc(cur)}`)}${inrNote(tr.value_inr)}</td></tr>
      ${tr.capex_node ? `<tr class="total"><td>Fixture CAPEX (one set per machine)</td><td class="calc num">${val(tr.capex_node, cur, 0)}${inrNote(tr.capex_inr)}</td></tr>` : ""}
    </tbody></table></div>
    <p class="note">${stored ? "" : "<b>Live preview, not stored yet.</b> "}Country ${esc(tr.country)} · rates of ${esc(tr.as_of)}. Click any value for its formula,
      inputs, sources and rate versions. The part cost uses this machining time and the MHR of ${esc(m.machine_id)}.
      ${stored ? `Stored ${esc(v.created_at.slice(0, 16).replace("T", " "))} by ${esc(v.created_by)} · ${esc(v.reason)}.
      <a class="link" href="/api/parts/${p.id}/tool-cost/export.xlsx">Excel</a> · <a class="link" href="/api/parts/${p.id}/tool-cost/export.pdf">PDF</a>` : ""}</p>`;
  }
  const typed = p.tool_inputs || {};
  const opt = (name, list, auto) => `<select name="${name}"><option value="">${esc(auto)}</option>
    ${list.map((x) => `<option value="${x}" ${typed[name] === x ? "selected" : ""}>${x}</option>`).join("")}</select>`;
  html += `<details class="card add-insert" data-tab="input" ${Object.keys(typed).length || p.tool_country ? "open" : ""}>
    <summary class="btn btn-outline small">Machining inputs and country</summary>
    <form id="toolForm" class="grid2">
      <label>Country <select name="tool_country"><option value="">Same as producing country (${esc(p.effective_country)})</option>
        ${rmMeta.countries.map((c) => `<option value="${esc(c.code)}" ${c.code === p.tool_country ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
      <label>Route ${opt("route", ["turned", "milled"], `From the 3D model${tr ? ` (${tr.route})` : ""}`)}</label>
      <label>Bar stock shape ${opt("stock_shape", ["round", "hex", "square", "flat", "plate"], `Lightest that fits${tr ? ` (${tr.stock.shape})` : ""}`)}</label>
      <label>Set-ups per part <input type="number" min="1" step="1" name="setups" value="${typed.setups ?? ""}" placeholder="Parameters" /></label>
      <p class="note span2">Leave a box empty to follow the 3D model and Master data. Route and stock shape also change the RM cost (bar stock).</p>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary">Save and calculate</button></div>
      <p class="status span2" id="toolStatus"></p>
    </form></details>`;
  if (t.versions) {
    html += `<details class="card add-insert"><summary class="btn btn-outline small">Machining &amp; fixture versions (${t.versions})</summary>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Ver</th><th>Rev</th><th>Country</th><th>Month</th>
        <th class="num">Fixture per set</th><th class="num">INR</th><th class="num">CAPEX (INR)</th><th>Why</th><th>By / when</th></tr></thead><tbody>
        ${p.toolVersions.map((x) => `<tr class="clickable" data-toolversion="${x.version}"><td><b>${x.version}</b></td><td>${esc(x.rev)}</td>
          <td>${esc(x.country)}</td><td>${esc(x.as_of)}</td><td class="calc num">${fmt(x.tool_cost, 0)} ${esc(x.currency)}</td>
          <td class="calc num">${fmt(x.tool_cost_inr, 0)}</td><td class="calc num">${x.tool_capex_inr != null ? fmt(x.tool_capex_inr, 0) : "—"}</td>
          <td>${esc(x.reason)}</td><td>${esc(x.created_by)} · ${esc(x.created_at.slice(0, 16).replace("T", " "))}</td></tr>`).join("")}</tbody></table></div></details>`;
  }
  return html;
}

// ---------- forged parts: forging line & die (stage 71a) ----------
function forgingBlock(p) {
  const t = p.tool, v = t.latest, tr = p.toolTrace;
  const stored = v && tr?.stored;
  const tv = (id, text) => (tr?.nodes[id] ? `<button type="button" class="tv" data-tooltrace="${id}">${text}</button>` : text);
  const val = (id, unit, d = 1) => (tr?.nodes[id] ? tv(id, `${fmt(tr.nodes[id].value, d)} ${esc(unit)}`) : "—");
  const inrNote = (x) => (tr && tr.currency !== "INR" && x != null ? `<div class="note">${fmt(x, 0)} INR</div>` : "");
  let html = `<h3 class="block-title">Forging &amp; die</h3>`;
  if (tr?.example?.any) html += window.exampleBanner(esc(tr.example.detail));
  if (t.problem) html += `<p class="warn">${esc(t.problem)}</p>`;
  if (t.outdated) {
    html += `<p class="warn">${esc(t.outdated)}
      ${t.rate_changes.map((c) => `<br/>${esc(c.rate)}: ${fmt(c.old_value, 2)} (${esc(c.old_month)}) → <b>${fmt(c.new_value, 2)}</b> (${esc(c.new_month)})`).join("")}
      <br/><button type="button" class="btn btn-primary small" id="toolRecalc">${v ? "Recalculate with latest rates" : "Calculate forging &amp; die"}</button></p>`;
  }
  if (tr) {
    const cur = tr.currency, m = tr.press || tr.trial.machine, sq = tr.sequence || {};
    const steps = [...(sq.before || []), ...(sq.press || []).map((s) => `<b>${esc(s)}</b>`), ...(sq.after || [])];
    for (const w of tr.warnings || []) html += `<p class="warn">${esc(w)}</p>`;
    html += `<div class="table-wrap"><table class="cost-table"><tbody>
      <tr><td>Process · 3D model</td><td class="calc">${esc(tr.process_name)} · ${tr.model === "forging" ? "forging model" : "machined part (allowances added)"}</td></tr>
      <tr><td>Sequence (press stations in bold)</td><td class="calc">${steps.map((s) => (s.startsWith("<b>") ? s : esc(s))).join(" → ")}</td></tr>
      <tr><td>Forging force · press needed</td><td class="calc num">${val("calc:forging_force_t", "t", 0)} · ${val("calc:press_t_needed", "t", 0)}</td></tr>
      <tr><td>Press (smallest that fits, Machines)</td><td class="calc num">${tv("press", `${esc(m.machine_id)} (${esc(m.name)})`)}</td></tr>
      <tr><td>Checks</td><td class="calc">${(tr.checks || []).map((c) => `${c.ok ? "✓" : "⚠"} ${esc(c.check)}: ${esc(c.detail)}`).join("<br/>")}</td></tr>
      <tr class="total"><td>Cycle per part (cycle of the part cost)</td><td class="calc num">${val("calc:cycle_s", "s", 1)}</td></tr>
      <tr><td>Presses needed for the annual volume</td><td class="calc num">${val("calc:presses_needed", "", 0)} (${val("calc:hours_per_year", "h/yr", 0)})</td></tr>
      <tr><td>Heating · heat treatment · shot blasting per part</td><td class="calc num">${val("calc:heating_cost", cur, 2)} · ${val("calc:ht_cost", cur, 2)} · ${val("calc:blast_cost", cur, 2)}</td></tr>
      <tr class="total"><td>Process extra per part (goes to the part cost utilities)</td><td class="calc num">${val("calc:process_extra_cost", cur, 2)}</td></tr>
      <tr><td>Die steel · sinking · EDM</td><td class="calc num">${val("calc:die_steel_kg", "kg", 1)} · ${val("calc:sinking_h", "h", 1)} · ${val("calc:edm_h", "h", 1)}</td></tr>
      <tr class="total"><td>${esc(tr.nodes[tr.root].label)}${stored ? ` · version ${v.version}` : ""}${tr.example?.any ? ' <span class="badge badge-example">EXAMPLE values</span>' : ""}</td>
        <td class="calc num">${tv(tr.root, `${fmt(tr.value, 0)} ${esc(cur)}`)}${inrNote(tr.value_inr)}</td></tr>
      <tr><td>Parts per die set · die sets over the programme</td><td class="calc num">${val("calc:die_life_set", "", 0)} · ${val("calc:die_sets", "", 0)}</td></tr>
      ${tr.capex_node ? `<tr class="total"><td>Die CAPEX (all sets)</td><td class="calc num">${val(tr.capex_node, cur, 0)}${inrNote(tr.capex_inr)}</td></tr>` : ""}
    </tbody></table></div>
    <p class="note">${stored ? "" : "<b>Live preview, not stored yet.</b> "}Country ${esc(tr.country)} · rates of ${esc(tr.as_of)}. Click any value for its formula,
      inputs, sources and rate versions. The part cost uses this cycle, the MHR of ${esc(m.machine_id)}, the process extra and the die life.
      ${stored ? `Stored ${esc(v.created_at.slice(0, 16).replace("T", " "))} by ${esc(v.created_by)} · ${esc(v.reason)}.
      <a class="link" href="/api/parts/${p.id}/tool-cost/export.xlsx">Excel</a> · <a class="link" href="/api/parts/${p.id}/tool-cost/export.pdf">PDF</a>` : ""}</p>
    <div class="card" data-tab="sim"><h4>Forging drawings and fill check</h4>
      <p class="downloads"><a class="link" href="/api/parts/${p.id}/forging/drawing.pdf">⬇ Forging drawing (PDF)</a> ·
        <a class="link" href="/api/parts/${p.id}/forging/sequence.pdf">⬇ Sequence drawing (PDF)</a> ·
        <a class="link" href="/api/parts/${p.id}/forging/fill.pdf">⬇ Fill check (PDF)</a> ·
        <a class="link" href="/api/parts/${p.id}/forging/fill.video">⬇ Fill check video</a>
        <button type="button" class="btn btn-outline small" id="fgFill">Show the fill check</button>
        <button type="button" class="btn btn-primary small" id="pfOpen">Fix part 3D</button></p>
      <div id="fgFillOut"></div><div id="fixBox"></div></div>
    <details class="card add-insert" id="tdBox" data-tab="design"><summary class="btn btn-outline small">Forging die design: 3D die set, drawings (PDF / DXF), FEA</summary>
      <p class="note">Finisher (impression, flash land and gutter), blocker / fuller when the part needs one, trim &amp; pierce die and die holders,
        designed in 3D with the die block sizes of the die cost above; a drawing of every made part, release pack, die stress FEA.
        A first-cut design by the Design rules (Master data, part type forging) for your die designer to check and release.</p>
      <button type="button" class="btn btn-primary small" id="tdRun">Make the die design</button> <span class="status" id="tdStatus"></span>
      <div id="cvBox"></div><div id="mcBox"></div>${releaseBlock(p)}<div id="tdOut"></div></details>`;
  }
  const typed = p.tool_inputs || {};
  const onoff = (name, label) => `<label>${label} <select name="${name}"><option value="">Parameters</option>
    ${[["true", "Yes"], ["false", "No"]].map(([x, l]) => `<option value="${x}" ${String(typed[name]) === x ? "selected" : ""}>${l}</option>`).join("")}</select></label>`;
  html += `<details class="card add-insert" data-tab="input" ${Object.keys(typed).length || p.tool_country ? "open" : ""}>
    <summary class="btn btn-outline small">Forging inputs and country</summary>
    <form id="toolForm" class="grid2">
      <label>Country <select name="tool_country"><option value="">Same as producing country (${esc(p.effective_country)})</option>
        ${rmMeta.countries.map((c) => `<option value="${esc(c.code)}" ${c.code === p.tool_country ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
      <label>3D model is <select name="model"><option value="">Parameters (${esc(tr?.model || "machined")})</option>
        ${[["machined", "the machined part (add allowances)"], ["forging", "the forging itself"]].map(([x, l]) => `<option value="${x}" ${typed.model === x ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      ${onoff("heat_treat_on", "Heat treatment")}
      ${onoff("shot_blast_on", "Shot blasting")}
      <p class="note span2">Leave a box empty to follow Master data. The 3D model choice also changes the RM cost (forged weight).</p>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary">Save and calculate</button></div>
      <p class="status span2" id="toolStatus"></p>
    </form></details>`;
  if (t.versions) {
    html += `<details class="card add-insert"><summary class="btn btn-outline small">Forging &amp; die versions (${t.versions})</summary>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Ver</th><th>Rev</th><th>Country</th><th>Month</th>
        <th class="num">Die set</th><th class="num">INR</th><th class="num">CAPEX (INR)</th><th>Why</th><th>By / when</th></tr></thead><tbody>
        ${p.toolVersions.map((x) => `<tr class="clickable" data-toolversion="${x.version}"><td><b>${x.version}</b></td><td>${esc(x.rev)}</td>
          <td>${esc(x.country)}</td><td>${esc(x.as_of)}</td><td class="calc num">${fmt(x.tool_cost, 0)} ${esc(x.currency)}</td>
          <td class="calc num">${fmt(x.tool_cost_inr, 0)}</td><td class="calc num">${x.tool_capex_inr != null ? fmt(x.tool_capex_inr, 0) : "—"}</td>
          <td>${esc(x.reason)}</td><td>${esc(x.created_by)} · ${esc(x.created_at.slice(0, 16).replace("T", " "))}</td></tr>`).join("")}</tbody></table></div></details>`;
  }
  return html;
}

function toolBlock(p) {
  if (p.is_assembly || !p.tool) return "";
  if (p.tool.live?.part_type === "machined" || p.toolTrace?.part_type === "machined") return machiningBlock(p);
  if (p.tool.live?.part_type === "forging" || p.toolTrace?.part_type === "forging") return forgingBlock(p);
  const t = p.tool, v = t.latest, tr = p.toolTrace;
  const stored = v && tr?.stored;
  const tv = (id, text) => (tr?.nodes[id] ? `<button type="button" class="tv" data-tooltrace="${id}">${text}</button>` : text);
  const money = (id, cur) => (tr?.nodes[id] ? tv(id, `${fmt(tr.nodes[id].value, 0)} ${esc(cur)}`) : "—");
  let html = `<h3 class="block-title">Tool cost (mould / die)</h3>`;
  if (!t.applicable) return html + `<p class="note">${esc(t.problem)}</p>`;
  // The warning goes with every tool cost shown that uses an EXAMPLE rate or master-data row.
  if (tr?.example?.any) html += window.exampleBanner(esc(tr.example.detail));
  if (t.problem) html += `<p class="warn">${esc(t.problem)}</p>`;
  if (t.outdated) {
    html += `<p class="warn">${esc(t.outdated)}
      ${t.rate_changes.map((c) => `<br/>${esc(c.rate)}: ${fmt(c.old_value, 2)} (${esc(c.old_month)}) → <b>${fmt(c.new_value, 2)}</b> (${esc(c.new_month)})`).join("")}
      <br/><button type="button" class="btn btn-primary small" id="toolRecalc">${v ? "Recalculate with latest rates" : "Calculate tool cost"}</button></p>`;
  }
  if (tr) {
    const cur = tr.currency;
    const b = tr.base;
    const steps = tr.steps.map((s) => ({ ...s, n: tr.nodes[s.node] })).filter((s) => s.n.unit.startsWith(cur));
    const result = steps.find((s) => s.is_result);
    const capex = steps.find((s) => s.name === "tool_capex");
    const inrNote = (v) => (cur !== "INR" && v != null ? `<div class="note">${fmt(v, 0)} INR</div>` : "");
    html += `<div class="table-wrap"><table class="cost-table"><tbody>
      ${result ? `<tr class="total"><td>${esc(result.n.label)}${stored ? ` · version ${v.version}` : ""}${tr.example?.any ? ' <span class="badge badge-example">EXAMPLE values</span>' : ""}</td>
        <td class="calc num">${money(result.node, cur)}${inrNote(tr.value_inr)}</td></tr>` : ""}
      ${capex ? `<tr class="total"><td>${esc(capex.n.label)} (× ${tr.tools_count} tool${tr.tools_count === 1 ? "" : "s"} over the programme)</td>
        <td class="calc num">${money(capex.node, cur)}${inrNote(tr.capex_inr)}</td></tr>` : ""}
    </tbody></table></div>
    ${tr.dies ? diesTable(tr) : ""}
    <h4 class="block-title">Cost build-up</h4>
    <div class="table-wrap"><table class="cost-table" data-vsblock="tool"><tbody>
      <tr><td>Cavities · tools over the programme</td><td class="calc num">${tv("v:cavities", tr.cavities)} · ${tv("tools_count", tr.tools_count)}</td></tr>
      <tr><td>Mould base · tool weight</td><td class="calc num">${esc(b.series)} ${esc(b.size_code)} · ${tv("tool_weight", `${fmt(tr.nodes.tool_weight.value, 0)} kg`)}</td></tr>
      <tr><td>Try-out machine (clamp force)</td><td class="calc num">${tr.trial.machine ? tv("trial:machine", esc(tr.trial.machine.machine_id)) : "—"}
        (${tv(tr.trial.force_node, `${fmt(tr.trial.force_t, 0)} t`)})</td></tr>
      ${tr.groups.map((g) => `<tr data-vsnode="${esc(g.node)}"><td>${esc(g.label)}</td><td class="calc num">${money(g.node, cur)}</td></tr>`).join("")}
      <tr data-vsnode="${esc(tr.totals.material_cost)}"><td>Tool steel</td><td class="calc num">${money(tr.totals.material_cost, cur)}</td></tr>
      <tr data-vsnode="${esc(tr.totals.bought_out_cost)}"><td>Mould base &amp; standard parts</td><td class="calc num">${money(tr.totals.bought_out_cost, cur)}</td></tr>
      ${steps.map((s) => `<tr data-vsnode="${esc(s.node)}" class="${s.is_result || s.name === "tool_capex" ? "total" : ""}"><td>${esc(s.n.label)}</td>
        <td class="calc num">${money(s.node, cur)}${s.is_result ? inrNote(tr.value_inr) : ""}${s.name === "tool_capex" ? inrNote(tr.capex_inr) : ""}</td></tr>`).join("")}
    </tbody></table></div>
    <p class="note">${stored ? "" : "<b>Live preview, not stored yet.</b> "}Tool country ${esc(tr.country)} · rates of ${esc(tr.as_of)}. Click any value for its formula,
      inputs, sources and rate versions.${stored ? ` Stored ${esc(v.created_at.slice(0, 16).replace("T", " "))} by ${esc(v.created_by)} · ${esc(v.reason)}.` : ""}
      ${stored ? `<a class="link" href="/api/parts/${p.id}/tool-cost/export.xlsx">Excel</a> · <a class="link" href="/api/parts/${p.id}/tool-cost/export.pdf">PDF</a>` : ""}
      ${p.file_id ? ` · <a class="link" href="/estimate?part=${p.id}">Open in Estimate (full BOM)</a>` : ""}</p>
    ${tr.part_type === "fin" ? '<div id="finBox" class="card"><p class="note">Loading the fin die…</p></div>' : `<p class="note downloads">${tr.dies ? "<b>Tool drawings per stage</b>: in the Dies table above." :
      `<b>Mould concept drawing</b> (plan, plate stack, main BOM): <a class="link" href="/api/parts/${p.id}/tool-drawing.pdf">PDF</a> ·
      <a class="link" href="/api/parts/${p.id}/tool-drawing.dxf">DXF</a>.`}
      <a class="btn btn-primary small" href="/api/parts/${p.id}/po-pack.zip" title="Part STEP and drawing, tool drawings and cost sheets per stage, blank / strip, costs">⬇ PO pack (ZIP)</a></p>
    <details class="card add-insert" id="tdBox" data-tab="design"><summary class="btn btn-outline small">Tool design: 3D assembly, every part in 3D, drawings (PDF / DXF)</summary>
      <p class="note">Every ${tr.dies ? "die stage" : "mould"} designed in 3D from the part and the tool cost: plates, punches / core and cavity,
        pillars, bushes, standard parts, screws; an assembly drawing and a detail drawing of every made part with tolerances,
        material, hardness and your logo. A first-cut design by the Design rules (Master data) for your tool designer to check and release.</p>
      <button type="button" class="btn btn-primary small" id="tdRun">Make the tool design</button> <span class="status" id="tdStatus"></span>
      <div class="card" data-tab="input"><b>Cavities and production machine</b> <span class="note">(optional: blank = worked out from the part and Master data)</span><br/>
      ${tr.dies ? "" : '<button type="button" class="btn btn-outline small" id="tdCavities">Cavities…</button>'}
      <button type="button" class="btn btn-outline small" id="tdMachine">Production machine…</button></div>
      <div id="cvBox"></div><div id="mcBox"></div>${releaseBlock(p)}<div id="tdOut"></div></details>`}`;
  }
  if (tr?.part_type === "fin") { if (tr?.lines) html += bomEditor(p, tr); return html; }   // stage 60: fin inputs are in the Fin die box
  if (tr?.lines) html += bomEditor(p, tr);
  const typed = p.tool_inputs || {};
  const live = t.live || {};
  html += `<details class="card add-insert" data-tab="input" ${Object.keys(typed).length || p.tool_country ? "open" : ""}>
    <summary class="btn btn-outline small">Tool features and tool country</summary>
    <form id="toolForm" class="grid2">
      <label>Tool country <select name="tool_country"><option value="">Same as producing country (${esc(p.effective_country)})</option>
        ${rmMeta.countries.map((c) => `<option value="${esc(c.code)}" ${c.code === p.tool_country ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
      <label>Cavities per tool <input type="number" min="1" step="1" name="cavities" value="${typed.cavities ?? ""}"
        placeholder="Stage C: ${esc(live.stage_c?.cavities_per_tool ?? "")}" /></label>
      ${live.part_type === "plastic" ? `<label class="check"><input type="checkbox" name="hot_runner" ${typed.hot_runner ? "checked" : ""} /> Hot runner</label>` : ""}
      <label>Slides per cavity <input type="number" min="0" step="1" name="slides_per_cavity" value="${typed.slides_per_cavity ?? ""}" placeholder="0" /></label>
      ${live.part_type === "plastic" ? `<label>Lifters per cavity <input type="number" min="0" step="1" name="lifters_per_cavity" value="${typed.lifters_per_cavity ?? ""}" placeholder="0" /></label>` : ""}
      <label>Small inserts per cavity <input type="number" min="0" step="1" name="inserts_per_cavity" value="${typed.inserts_per_cavity ?? ""}" placeholder="0" /></label>
      ${live.unscrew?.cores ? `<label>Unscrewing core drive <select name="unscrew_drive">
        <option value="">Suggested by the rule: ${esc(unscrewName(live.unscrew.drive))}</option>
        ${["rack", "servo", "hydraulic"].map((k) => `<option value="${k}" ${typed.unscrew_drive === k ? "selected" : ""}>${esc(unscrewName(k))}</option>`).join("")}</select></label>
        <p class="note span2">Thread inside the part: ${esc(live.unscrew.detail || "")}; ${esc(String(live.unscrew.turns))} turns. Drive: ${esc(unscrewName(live.unscrew.drive))} (${esc(live.unscrew.why || "")}).</p>` : ""}
      <label class="check"><input type="checkbox" name="warranty" ${typed.warranty === false ? "" : "checked"} /> Warranty / spares</label>
      <p class="note span2">${esc(live.stage_c?.note ?? "")}. Leave cavities empty to follow Stage C.</p>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary">Save and calculate</button></div>
      <p class="status span2" id="toolStatus"></p>
    </form></details>`;
  if (["plastic", "die_casting", "eps", "blow", "foundry"].includes(live.part_type)) {
    html += `<div data-tab="sim"><details class="card add-insert"><summary class="btn btn-outline small">Mould concept (opening direction, undercuts, proposals)</summary>
      <p class="note">A proposal from ray casting on the 3D model and the Concept rules in Master data. Check it before you use it.</p>
      <button type="button" class="btn btn-outline small" id="conceptRun">Analyse</button> <span class="status" id="conceptStatus"></span>
      <div id="conceptOut"></div></details>
      <details class="card add-insert"><summary class="btn btn-outline small">Simulation &amp; analysis (wall, draft, sink, cycle, clamp)</summary>
      <p class="note">Quick analytical check from the 3D model and the Simulation rules in Master data. For the filling, pressure and the defects
        (weld lines, air traps / blow holes, porosity, stress) see <b>Simulation 2</b> (flow simulation on the mould design).</p>
      <button type="button" class="btn btn-outline small" id="simRun">Analyse</button>
      <a class="link" href="/api/parts/${p.id}/simulation/report.pdf">PDF report with maps</a> ·
      <button type="button" class="btn btn-outline small" id="simVideo">▶ Make the video</button> <span class="status" id="simStatus"></span>
      <div id="simVideoJob"></div>
      <div id="simOut"></div></details>
      </div><div data-tab="sim2">${flowBox(p)}
      ${processBox(p)}</div>`;
  }
  if (t.versions) {
    html += `<details class="card add-insert"><summary class="btn btn-outline small">Tool cost versions (${t.versions})</summary>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Ver</th><th>Rev</th><th>Country</th><th>Month</th><th class="num">Cavities</th>
        <th class="num">Per tool</th><th class="num">INR</th><th class="num">CAPEX (INR)</th><th>Why</th><th>By / when</th></tr></thead><tbody>
        ${p.toolVersions.map((x) => `<tr class="clickable" data-toolversion="${x.version}"><td><b>${x.version}</b></td><td>${esc(x.rev)}</td>
          <td>${esc(x.country)}</td><td>${esc(x.as_of)}</td><td class="calc num">${x.cavities}</td>
          <td class="calc num">${fmt(x.tool_cost, 0)} ${esc(x.currency)}</td><td class="calc num">${fmt(x.tool_cost_inr, 0)}${x.is_example ? ' <span class="example-mark" title="Uses example values">•</span>' : ""}</td>
          <td class="calc num">${x.tool_capex_inr != null ? fmt(x.tool_capex_inr, 0) : "—"}</td>
          <td>${esc(x.reason)}</td><td>${esc(x.created_by)} · ${esc(x.created_at.slice(0, 16).replace("T", " "))}</td></tr>`).join("")}</tbody></table></div>
      <p class="note">Old versions are never changed. Click a version to see its full trace. • = uses EXAMPLE values.</p></details>`;
  }
  return html;
}

function suggestionBox(p) {
  const s = p.suggestion;
  if (!s?.process && !s?.steps?.length) return "";
  const same = s.process === p.process;
  return `<div class="suggest-box span2"><b>Suggested process: ${esc(nameOf(meta.processes, s.process) || "none")}</b>
    ${s.process && !same ? `<button type="button" class="btn btn-outline small" id="useSuggestion">Use it</button>` : same ? ' <span class="badge suggested">matches</span>' : ""}
    ${(s.steps || []).map((t) => `<p>${esc(t)}</p>`).join("")}</div>`;
}

function insertsBlock(p) {
  if (p.is_assembly) return "";
  const rows = p.inserts.map((x) => {
    const i = x.insert;
    const size = x.volume.method === "3d" ? "3D file" : x.volume.method === "dimensions"
      ? `${esc(x.volume.shape.name)} ${Object.values(x.volume.dims).map((v) => fmt(v, 1)).join(" × ")} mm` : '<span class="badge missing">no size</span>';
    return `<tr><td><button type="button" class="tv" data-open="${i.id}">${esc(i.part_code)}</button>${x.detected ? ' <span class="badge suggested" title="Found in the 3D assembly and confirmed">detected</span>' : ""}
        <div class="note">${esc(i.name)} · ${esc(i.material || "material not set")}</div></td>
      <td class="calc num">${fmt(x.quantity, 2)}</td><td>${size}</td>
      <td class="calc num">${x.weight_g != null ? `${fmt(x.weight_g, 2)}<div class="note">${fmt(x.weight_each_g, 2)} each</div>` : `<span class="note">${esc(x.missing)}</span>`}</td>
      <td class="calc num">${i.unit_price != null ? `${fmt(i.unit_price, 2)} ${esc(i.price_currency)}` : "—"}${i.price_is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}
        <div class="note">${esc([i.price_source, i.price_month].filter(Boolean).join(" · "))}</div></td>
      <td><button type="button" class="btn btn-outline small" data-unlink="${x.link_id}" aria-label="Remove insert ${esc(i.part_code)}">✕</button></td></tr>`;
  }).join("");
  return `<h3 class="block-title">Moulded-in inserts</h3>
    <p class="note">Bought-out parts moulded or cast into this part (threaded inserts, bushes, terminals, pins, nuts). They are separate parts in the
      register, not BOM children. Click a code to open the insert; set its price there or below.</p>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>Insert</th><th class="num">Qty</th><th>Size from</th>
      <th class="num">Weight (g)</th><th class="num">Price / pc</th><th></th></tr></thead><tbody>
      ${rows || '<tr><td colspan="6" class="empty">No inserts linked.</td></tr>'}</tbody></table></div>
    <details class="card add-insert"><summary class="btn btn-outline small">+ Link an insert</summary>
      <form id="insertForm" class="grid2">
        <label>Insert part code <input name="insert_part_code" list="codeList" placeholder="existing code, or blank / new code" /></label>
        <label>Quantity in this part <input type="number" name="quantity" min="0" step="any" value="1" required /></label>
        <p class="note span2">For a new insert part, also fill in:</p>
        <label>Name <input name="name" placeholder="e.g. M3 brass threaded insert" /></label>
        ${materialPicker("")}
        ${dimsFields(null, "n_")}
        ${priceFields({}, "n_")}
        <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary">Link insert</button></div>
        <p class="status span2" id="insertStatus"></p>
      </form></details>
    <datalist id="codeList"></datalist>`;
}

function mouldedIntoBlock(p) {
  if (!p.moulded_into.length) return "";
  return `<h3 class="block-title">Moulded into</h3><div class="table-wrap"><table class="cost-table"><thead><tr><th>Part</th><th class="num">Qty</th></tr></thead><tbody>
    ${p.moulded_into.map((m) => `<tr class="clickable" data-open="${m.id}"><td>${esc(m.part_code)} · ${esc(m.name)}</td><td class="calc num">${fmt(m.quantity, 2)}</td></tr>`).join("")}</tbody></table></div>`;
}

function renderPart() {
  const p = part;
  const cur = p.revisions.find((r) => r.id === p.current_revision_id);
  const sel = (name, list, value) => `<select name="${name}">${options(list, value, "—")}</select>`;
  window.PartTabs?.clear();      // part page: the blocks of the last drawing go before the new ones load (no id twice)
  $("panelBody").innerHTML = `
    <div class="part-top" data-tab="input">
      <div>${p.thumbnail_file_id ? `<img class="thumb-lg" src="/api/files/${p.thumbnail_file_id}" alt="" />` : '<span class="thumb-lg">no 3D file</span>'}
        ${p.file_id ? `<p class="note"><a class="btn btn-primary small" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(`/api/files/${p.file_id}`)}&type=step&name=${encodeURIComponent(`${p.part_code} rev ${p.rev} (3D)`)}">🧊 View part 3D</a> <a class="link" href="/api/files/${p.file_id}">Download STEP (rev ${esc(p.rev)})</a></p>` : '<p class="note"><span class="badge missing">File missing</span></p>'}</div>
      <div><h3>${esc(p.part_code)} · ${esc(p.name)}</h3>
        <p class="note">Project ${esc(p.project_code)} · current rev <b>${esc(p.rev ?? "—")}</b> · created ${esc(p.created_at.slice(0, 10))} by ${esc(p.created_by)}</p>
        <form id="partForm" class="grid2">
          <label class="span2">Part name <input name="name" value="${esc(p.name)}" /></label>
          ${materialPicker(p.material)}
          ${materialHint(p)}
          <label>Process ${sel("process", meta.processes, p.process)}</label>
          <label>Sourcing ${sel("sourcing", meta.sourcing, p.sourcing)}</label>
          <label>Status ${sel("status", meta.statuses, p.status)}</label>
          <label>Annual volume <input type="number" name="annual_volume" min="0" value="${p.annual_volume ?? ""}" /></label>
          <label>Programme life (years) <input type="number" name="programme_life_years" min="0" step="any" value="${p.programme_life_years ?? ""}" /></label>
          <label>Tool / mould life (shots) <input type="number" name="tool_life_shots" min="1" step="1" value="${p.tool_life_shots ?? ""}"
            placeholder="blank = Master data → Parameters" title="Used by the tools over the programme and the part-cost amortisation (shots × cavities)" /></label>
          <label id="shrinkBox">Shrinkage % <input type="number" name="shrinkage_pct" min="0" max="10" step="any" value="${p.shrinkage_pct ?? ""}"
            placeholder="blank = the value of the material" title="Optional. The mould is made with this value: part value first, then the material (Master data → Material shrinkage), then the Design rule" /><small class="note" id="shrinkUsed"></small></label>
          <label>Target piece cost (INR) <input type="number" name="target_piece_cost_inr" min="0" step="any" value="${p.target_piece_cost_inr ?? ""}" /></label>
          <label class="span2">Notes <input name="notes" value="${esc(p.notes)}" /></label>
          ${suggestionBox(p)}
          <details class="span2 bop" ${!meta.sourcing.find((x) => x.code === p.sourcing)?.is_costed || p.unit_price != null || p.dimensions ? "open" : ""}>
            <summary>Bought-out price and size without a 3D file (inserts, BOP parts)</summary>
            <fieldset class="sub grid2"><legend>Bought-out price</legend>${priceFields(p)}</fieldset>
            <fieldset class="sub grid2"><legend>Size without a 3D file</legend>${dimsFields(p.dimensions)}</fieldset>
          </details>
          <div class="span2 dialog-actions">
            <button type="button" class="btn btn-outline" id="partRemoveBom" title="Take this part out of the BOM of every variant of the project; the part stays in the register">Remove from project BOM</button>
            <span class="spacer"></span>
            <button type="submit" class="btn btn-primary">Save changes</button></div>
          <p class="status span2" id="partStatus"></p>
        </form></div>
    </div>

    <div data-tab="input"><h3 class="block-title">Geometry · rev ${esc(cur?.rev ?? "—")}</h3>
    ${p.file_id ? `<p class="note downloads"><b>Part drawing</b> (three views, dimensions, title block):
      <a class="link" href="/api/parts/${p.id}/drawing.pdf">PDF</a> · <a class="link" href="/api/parts/${p.id}/drawing.dxf">DXF</a></p>` : ""}
    <div class="table-wrap"><table class="cost-table"><tbody>${geometryRows(cur?.geometry) || '<tr><td class="empty">No 3D file for this revision.</td></tr>'}</tbody></table></div></div>

    <div data-tab="sim">${p.is_assembly ? "" : simResultBox(p)}</div>
    <div data-tab="gross">${rmBlock(p)}</div>
    <div data-tab="tool">${toolBlock(p)}</div>
    <div id="famOut" data-tab="tool"></div>
    ${p.is_assembly ? window.AssyTab?.blocks() || "" : window.RevTab?.block() || ""}
    <div id="pieceBox" data-tab="costing">${pieceBlock(p)}</div>
    <div id="postBox" data-tab="costing" class="card"></div>
    <div data-tab="strip">${sheetBlock(p)}</div>
    <div data-tab="costing">${compareBlock(p)}</div>
    <div data-tab="input">${insertsBlock(p)}</div>
    <div data-tab="input">${mouldedIntoBlock(p)}</div>

    <div class="card" id="packBox" data-tab="pack"><h3 class="block-title" style="margin-top:0">Output packs · all outputs in one ZIP</h3><div id="revPackBanner"></div><div id="packOut"><p class="note">Loading…</p></div><p class="status" id="runOut"></p><div id="resultsOut"></div></div>

    <details class="card" id="sfBox" data-tab="pack"><summary><b>Saved files</b> · every file made for this part, kept with its revisions
      (opens at once, also after a restart; made again only when its data changed)</summary><div id="sfOut"></div></details>

    <div data-tab="input"><h3 class="block-title">Revisions</h3>
    <div class="table-wrap"><table class="cost-table">
      <thead><tr><th>Compare</th><th>Rev</th><th>File</th><th>What changed</th><th>Source</th><th class="num">Volume (cm³)</th><th>By / when</th></tr></thead><tbody>
      ${p.revisions.map((r) => `<tr><td><input type="checkbox" class="cmp" value="${r.id}" aria-label="Compare" /></td><td><b>${esc(r.rev)}</b>${r.id === p.current_revision_id ? " (current)" : ""}</td>
        <td>${r.file_id ? `<a class="link" href="/api/files/${r.file_id}">${esc(r.original_name)}</a>` : '<span class="badge missing">File missing</span>'}</td>
        <td>${esc(r.change_note)}</td><td>${esc(r.source)}</td><td class="calc num">${r.geometry?.volume_cm3 != null ? fmt(r.geometry.volume_cm3, 3) : "—"}</td>
        <td>${esc(r.created_by)} · ${esc(r.created_at.slice(0, 16).replace("T", " "))}</td></tr>`).join("")}</tbody></table></div>
    <div id="compare"></div>

    <h3 class="block-title">Upload a new revision</h3>
    <form id="revForm" class="card grid2">
      <label class="span2">STEP file <input type="file" name="file" accept=".step,.stp" required /></label>
      <label>Rev no. (blank = next) <input name="rev" maxlength="20" /></label>
      <label>What changed <input name="change_note" /></label>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary">Upload revision</button></div>
      <p class="status span2" id="revStatus"></p>
    </form>

    <h3 class="block-title">Where used</h3>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>Variant</th><th>Parent</th><th class="num">Qty</th></tr></thead><tbody>
      ${p.where_used.map((w) => `<tr><td>${esc(w.variant)}</td><td>${w.parent_code ? esc(w.parent_code + " · " + w.parent_name) : "top level"}</td><td class="calc num">${fmt(w.quantity, 2)}</td></tr>`).join("")
        || '<tr><td colspan="3" class="empty">Not in any BOM yet.</td></tr>'}</tbody></table></div>
    ${p.children.length ? `<h3 class="block-title">Contains</h3><div class="table-wrap"><table class="cost-table"><thead><tr><th>Variant</th><th>Part</th><th class="num">Qty</th></tr></thead><tbody>
      ${p.children.map((c) => `<tr class="clickable" data-open="${c.id}"><td>${esc(c.variant)}</td><td>${esc(c.part_code)} · ${esc(c.name)}</td><td class="calc num">${fmt(c.quantity, 2)}</td></tr>`).join("")}</tbody></table></div>` : ""}
</div>
    <div class="card" data-tab="history" id="ppChangeLog"><h3 class="block-title" style="margin-top:0">Change log <span class="note">(who changed which field, and why)</span></h3>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Details</th></tr></thead><tbody>
      ${p.history.map((h) => `<tr><td>${esc(h.at.slice(0, 16).replace("T", " "))}</td><td>${esc(h.user)}</td><td>${esc(h.action.replace("_", " "))}</td>
        <td>${historyText(h.detail)}</td></tr>`).join("")}</tbody></table></div></div>`;
  applyVersus(part);
  window.PartTabs?.layout(true);
  postLoad(p);                 // stage 71c: post processes of the part (Part costing)
  if (!p.is_assembly) {        // stage 78b: the steps and their revisions; the red banner of a failed check on the Output tab
    window.RevTab?.load(p);
  }
  window.AssyTab?.load(p);     // stage 72a: joints, line and landed cost of an assembly
}

// The producing country and the countries costed next to it (stage 48 / 50): two columns per country (its currency, INR) in
// the RM, tool and part cost tables, a forex row, and the landed rows under the tool and part cost
function applyVersus(p) {
  const v = p.vs;
  if (!v) return;
  const f = (x) => (x == null ? "—" : fmt(x, Math.abs(x) >= 1000 ? 0 : 4));
  for (const block of ["rm", "tool", "piece"]) {
    const table = document.querySelector(`table[data-vsblock="${block}"]`);
    if (!table || table.dataset.vsDone) continue;
    table.dataset.vsDone = "1";
    const body = table.tBodies[0];
    const wrap = table.closest(".table-wrap") || table;
    if (v.problem) { wrap.insertAdjacentHTML("afterend", `<p class="note">${esc(v.problem)}</p>`); continue; }
    const own = v.own[block] || {};
    const cs = v.countries;
    const nodeOf = (tr) => {
      if (tr.dataset.vsnode) return tr.dataset.vsnode;
      const b = tr.querySelector("[data-rmtrace],[data-tooltrace],[data-piecetrace]");
      return b ? b.dataset.rmtrace || b.dataset.tooltrace || b.dataset.piecetrace : null;
    };
    const cur = block === "tool" ? (own.currency || v.own.currency) : v.own.currency;
    const curOf = (b) => (block === "tool" && b.tool ? b.tool.currency : b.currency);
    const fxOf = (b) => (block === "tool" && b.tool ? b.tool.fx_inr_per_unit : b.fx_inr_per_unit);
    const ownInr = cur !== "INR";                         // an INR country needs no second (INR) column
    const inrCol = (b) => curOf(b) !== "INR";
    body.insertAdjacentHTML("afterbegin", `<tr class="vs-head"><th>Line</th><th class="num">${esc(v.own.name)} (${esc(cur)})</th>
      ${ownInr ? `<th class="num">${esc(v.own.name)} (INR)</th>` : ""}${cs.map((b) => `<th class="num">${esc(b.name)} (${esc(curOf(b))})</th>
      ${inrCol(b) ? `<th class="num">${esc(b.name)} (INR)</th>` : ""}`).join("")}</tr>
      <tr class="vs-fx"><td>Forex: INR per 1 unit of the currency</td><td class="num">${f(own.fx_inr_per_unit)}</td>${ownInr ? "<td></td>" : ""}
      ${cs.map((b) => `<td class="num">${f(fxOf(b))}</td>${inrCol(b) ? "<td></td>" : ""}`).join("")}</tr>`);
    for (const tr of body.rows) {
      if (tr.classList.contains("vs-head") || tr.classList.contains("vs-fx")) continue;
      const node = nodeOf(tr);
      const on = node && own.nodes ? own.nodes[node] : null;
      let cells = ownInr ? `<td class="calc num">${on && on.money ? f(on.inr) : ""}</td>` : "";
      for (const b of cs) {
        const n = node && b[block] ? b[block].nodes[node] : null;
        cells += n ? `<td class="calc num"><button type="button" class="tv" data-vstrace="${block}" data-vscountry="${esc(b.country)}" data-node="${esc(node)}">${f(n.value)}</button>${n.money ? "" : ` <span class="note">${esc(n.unit)}</span>`}</td>
          ${inrCol(b) ? `<td class="calc num">${n.money ? f(n.inr) : ""}</td>` : ""}` : `<td></td>${inrCol(b) ? "<td></td>" : ""}`;
      }
      tr.insertAdjacentHTML("beforeend", cells);
    }
    if (block !== "rm" && own.landed) {
      const span = 2 + (ownInr ? 1 : 0) + cs.reduce((a, b) => a + 1 + (inrCol(b) ? 1 : 0), 0);
      body.insertAdjacentHTML("beforeend", `<tr class="vs-head"><th colspan="${span}">Landed at the factory in India
        (${v.mode === "sea" ? "sea" : "air"} freight; IGST shown, its credit taken)</th></tr>`
        + own.landed.map((l, i) => `<tr class="${l.key === "landed" ? "total" : ""}"><td>${esc(l.label)}${l.pct != null ? ` (${fmt(l.pct, 1)} %)` : ""}${l.note ? ` <small>${esc(l.note)}</small>` : ""}</td>
          <td class="calc num">${f(ownInr ? l.local : l.inr)}</td>${ownInr ? `<td class="calc num">${f(l.inr)}</td>` : ""}
          ${cs.map((b) => { const bl = b.landed ? b.landed[block][i] : null;
            return bl ? `<td class="calc num">${f(inrCol(b) ? bl.local : bl.inr)}</td>${inrCol(b) ? `<td class="calc num">${f(bl.inr)}</td>` : ""}`
              : `<td></td>${inrCol(b) ? "<td></td>" : ""}`; }).join("")}</tr>`).join(""));
    }
    const notes = cs.map((b) => b.error ? `${esc(b.name)}: ${esc(b.error)}`
      : b.saving_inr && b.saving_inr[block] != null ? `${esc(b.name)} landed is <b>${f(Math.abs(b.saving_inr[block]))} INR ${b.saving_inr[block] > 0 ? "dearer" : "cheaper"}</b> than ${esc(v.own.name)}` : "").filter(Boolean);
    wrap.insertAdjacentHTML("afterend", `<p class="note vs-note">${v.is_example ? '<span class="badge badge-example">EXAMPLE</span> ' : ""}
      Each country with its own approved rates.${notes.length ? " " + notes.join(" · ") + "." : ""}
      Countries: <i>RM inputs, country and month → Also cost in</i>.
      <a class="link" href="/api/parts/${p.id}/vs-country/export.xlsx">⬇ ${esc([v.own.name, ...cs.map((b) => b.name)].join(" vs "))} (Excel)</a> ·
      <a class="link" href="/api/parts/${p.id}/vs-country/export.pdf">PDF</a></p>`);
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-vstrace]");
  if (!b || !part?.vs) return;
  const c = part.vs.countries.find((x) => x.country === b.dataset.vscountry);
  const trace = c && c.traces ? c.traces[b.dataset.vstrace] : null;
  if (trace && trace.nodes[b.dataset.node]) window.TracePanel.open(trace, b.dataset.node);
});

// Output packs (stage 66): asked for after the panel is shown; while a pack runs the block asks again every 3 s
let packTimer = null;
async function packLoad(p = part) {
  clearTimeout(packTimer);
  const out = $("packOut");
  if (!out || !p) return;
  try {
    const o = await api(`/api/parts/${p.id}/output-packs`);
    if (part !== p || !$("packOut")) return;
    window.OutputPacks.swap($("packOut"), LIST ? window.OutputPacks.panelHtml(o) : window.OutputPacks.itemsHtml(o));      // keeps your scroll while the pack runs
    packRunShow(p);
    resultsLoad(p);
    if (window.OutputPacks.busy(o.packs) || o.auto_in_s != null) packTimer = setTimeout(() => packLoad(p), 3000);
  } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; }
}
// GPU engine (Admin → GPU Settings): the same progress bar; the result ZIP is saved as the next version in the Results folder.
// What the line says is kept per part, so it is still there when the panel is drawn again while the job runs.
// (Named runPackJob: a second runJob further down took its place, and the click did nothing.)
const packRuns = {};                     // part id -> { state: "running" | "ok" | "error", pct, text }
function packRunShow(p = part) {
  const st = $("runOut"), run = p && packRuns[p.id];
  if (!st || !run || part !== p) return;
  if (run.state === "running") {
    st.className = "status";
    st.innerHTML = `<progress max="100" value="${run.pct || 0}" style="width:220px"></progress> <span>${esc(run.text || "Starting")}</span>`;
    if ($("pkStart")) $("pkStart").disabled = true;
  } else {
    st.textContent = run.text;
    st.className = run.state === "error" ? "status run-error" : "status ok";
  }
}
async function runPackJob(p) {
  const show = (run) => { packRuns[p.id] = run; if (part && part.id === p.id) packRunShow(part); };
  show({ state: "running", pct: 0, text: "Starting" });
  try {
    const job = await api(`/api/parts/${p.id}/run-job`, { method: "POST" });
    let j = job;
    while (j.status !== "done") {
      if (j.status === "failed" || j.status === "stopped") throw new Error(j.error || j.text || "The job failed.");
      show({ state: "running", pct: j.pct, text: j.text });
      await new Promise((r) => setTimeout(r, 2000));
      j = await api(`/api/parts/${p.id}/sim-jobs/${job.id}`);
    }
    const made = j.run_id || {};                                  // what gpu_engine.run_job gives back: where it was made
    show({ state: "ok", text: `${made.where === "gpu" ? "Made on the GPU engine" : made.note || "Made on this laptop"}: saved in the Results folder${made.version ? ` as v${made.version}` : ""}.`.replace(".:", ":") });
  } catch (err) {
    show({ state: "error", text: err.message });
  }
}
async function resultsLoad(p = part) {
  const el = $("resultsOut");
  if (!el || !p) return;
  try {
    const r = await api(`/api/parts/${p.id}/results`);
    el.innerHTML = r.versions.length ? `<p class="note">Results folder: ${esc(r.folder)}</p><div class="table-wrap"><table class="cost-table">
      <thead><tr><th>Version</th><th>Made on</th><th>When</th><th>Seconds</th><th>ZIP</th></tr></thead><tbody>
      ${r.versions.slice().reverse().map((v) => `<tr><td>v${v.version}</td><td>${esc(v.where)}</td><td>${esc(v.at)}</td><td>${v.seconds ?? ""}</td>
        <td><a class="btn btn-outline small" href="/api/parts/${p.id}/results/${encodeURIComponent(v.file)}">⬇ ${esc(v.file)}</a></td></tr>`).join("")}
      </tbody></table></div>` : "";
  } catch (_) { el.innerHTML = ""; }
}
document.addEventListener("click", async (e) => {
  const t = e.target;
  if (t.id === "pkStart" && part) {
    t.disabled = true;
    let gpu = null;
    try { gpu = await api("/api/gpu/status"); } catch (_) { gpu = null; }
    if (gpu && gpu.mode && gpu.mode !== "off") {         // GPU engine on: GPU when ready, else this laptop; ZIP as v1, v2, ...
      await runPackJob(part);
      if ($("pkStart")) $("pkStart").disabled = false;       // looked up again: the panel may have been drawn again meanwhile
      packLoad();
      return;
    }
    try { await api(`/api/parts/${part.id}/output-packs`, { method: "POST", body: JSON.stringify({ force: false }) }); }
    catch (err) { status($("pkStatus"), err.message, "error"); }
    packLoad();
  } else if (t.classList.contains("pk-stop")) {
    t.disabled = true;
    await api(`/api/parts/${t.dataset.part}/output-packs/${t.dataset.pack}/stop`, { method: "POST" }).catch(() => null);
    if (part && String(part.id) === t.dataset.part) packLoad();
  } else if (t.classList.contains("pk-next")) {                     // stage 77j: this waiting pack runs next
    t.disabled = true;
    try { await api(`/api/parts/${t.dataset.part}/output-packs/${t.dataset.pack}/next`, { method: "POST" }); }
    catch (err) { status($("pkStatus"), err.message, "error"); }
    if (part && String(part.id) === t.dataset.part) packLoad();
  }
});
document.addEventListener("change", async (e) => {
  if (e.target.id === "pkAuto" && part) {
    await api(`/api/parts/${part.id}/output-packs/auto`, { method: "PUT", body: JSON.stringify({ enabled: e.target.checked }) }).catch(() => null);
    packLoad();
  }
});

// Family tool (stage 68): the family the part is in, its share and the switch family tool / own tool
async function famLoad(p = part) {
  const out = $("famOut");
  if (!out || !p || p.is_assembly) return;
  const f = await api(`/api/parts/${p.id}/family`).catch(() => ({}));
  if (part !== p || !$("famOut")) return;
  const pt = (meta.processes.find((x) => x.code === p.process) || {}).part_type;
  const MODES = { plastic: ["same_shot"], eps: ["same_shot"], die_casting: ["same_shot"], blow: ["same_shot"], foundry: ["same_shot"],
    sheet_metal: ["same_shot", "swap_inserts"] };
  if (!f.family_id) {
    if (!MODES[pt]) { out.innerHTML = ""; return; }     // family tools: moulds and sheet-metal dies only
    const cands = await api(`/api/families/candidates?part_type=${pt}`).catch(() => []);
    const opts = cands.filter((c) => c.id !== p.id && !c.family_id).map((c) => `<option value="${c.id}">${esc(c.part_code)} · ${esc(c.name)}</option>`).join("");
    out.innerHTML = `<details class="card add-insert"><summary class="btn btn-outline small">Family tool: none · share one mould / die with 1–3 other parts</summary>
      <p class="note">Usually set in <a class="link" href="/import">Import</a> (tick <i>Family tool</i> and add the 2nd–4th part drawing). Or choose parts already registered:</p>
      <form id="famNewForm" class="grid2">
        <label>Family code <input name="code" value="FAM-${esc(p.part_code)}" required /></label>
        <label>Mode <select name="mode">${MODES[pt].map((m) => `<option value="${m}">${m === "same_shot" ? "Same shot / same stroke" : "Common die set, swap inserts"}</option>`).join("")}</select></label>
        ${[2, 3, 4].map((n) => `<label>Part ${n} <select name="m${n}"><option value="">${n === 2 ? "— choose —" : "— none —"}</option>${opts}</select></label>`).join("")}
        <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary small">Make the family tool</button></div>
        <p class="status span2" id="famNewStatus"></p></form></details>`;
    return;
  }
  const s = f.share;
  out.innerHTML = `<div class="card"><h3 class="block-title" style="margin-top:0">Family tool ${esc(f.code)} <span class="note">${esc(f.mode_label)}</span></h3>
    ${s ? `This part's share ${fmt(s.pct, 2)} % = tool INR ${fmt(s.cost_inr, 0)} · CAPEX INR ${fmt(s.capex_inr, 0)} (version ${f.version})` : "Not calculated yet."}
    <div><label class="choice"><input type="radio" name="famUse" value="1" ${f.use_family ? "checked" : ""}/> part cost &amp; CAPEX use the family tool</label>
    <label class="choice"><input type="radio" name="famUse" value="0" ${f.use_family ? "" : "checked"}/> use the part's own tool</label></div></div>
    <div id="famDetail"></div>`;
  out.dataset.family = f.family_id;
  window.FamilyTools?.open(f.family_id);
}
document.addEventListener("submit", async (e) => {
  if (e.target.id !== "famNewForm") return;
  e.preventDefault();
  const fd = new FormData(e.target);
  const members = [{ part_id: part.id }, ...[2, 3, 4].map((n) => fd.get(`m${n}`)).filter(Boolean).map((id) => ({ part_id: Number(id) }))];
  status($("famNewStatus"), "Saving the family tool…");
  try {
    const f = await api("/api/families", { method: "POST", body: JSON.stringify({ code: fd.get("code"), name: "", mode: fd.get("mode"), members }) });
    await api(`/api/families/${f.id}/calculate`, { method: "POST", body: "{}" }).catch(() => null);
    famLoad();
  } catch (err) { status($("famNewStatus"), err.message, "error"); }
});
document.addEventListener("change", async (e) => {
  if (e.target.name !== "famUse" || !part) return;
  await api(`/api/families/${$("famOut").dataset.family}/parts/${part.id}/use`, { method: "PUT", body: JSON.stringify({ use_family: e.target.value === "1" }) }).catch(() => null);
  famLoad();
});

// Post processes (stage 71c): trimming, deflashing, drilling, tapping, heat treatment, plating ... chosen per part. Each one is
// costed by Mould & die database → Post processes (basis, machine, cycle, operators, rate item), the machine hour / labour rate or
// the rate library, and the Cost formulas of scope post_process; the part cost adds their sum (post_process_cost, traced).
const BASIS = { machine_time: "machine time (MHR × cycle)", per_kg_net: "per kg net weight", per_dm2: "per dm² surface", per_piece: "per piece" };
async function postLoad(p = part) {
  const box = $("postBox");
  if (!box || !p || p.is_assembly || !p.tool?.applicable) { if (box) box.hidden = true; return; }
  let o;
  try { o = await api(`/api/parts/${p.id}/post-processes`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  if (part !== p || !$("postBox")) return;
  await p.piecePromise;
  const live = p.piece?.live || p.piece?.latest?.trace || null;
  const lines = Object.fromEntries((live?.post_processes || []).map((l) => [l.code, l]));
  const pick = Object.fromEntries((o.chosen || []).map((c) => [c.code, c]));
  const cur = live?.currency || "";
  if (!o.offered.length) { box.innerHTML = `<h3 class="block-title" style="margin-top:0">Post processes</h3><p class="note">No post process in
    Mould &amp; die database → Post processes is offered for part type ${esc(o.part_type)}.</p>`; return; }
  box.innerHTML = `<h3 class="block-title" style="margin-top:0">Post processes <span class="note">(gate trimming, deflashing, drilling, tapping,
      heat treatment, plating …)</span></h3>
    <p class="note">Tick the post processes of this part. Cost = machine hour rate + operators × labour rate for the cycle (machine processes),
      or the rate-library price per kg / dm² / piece (bought-in treatments): Mould &amp; die database → Post processes, Rates, Cost formulas
      scope <code>post_process</code>. Type a cycle or quantity to replace the master-data one (traced as your input). Click a cost for its trace.</p>
    <form id="postForm"><div class="table-wrap"><table class="cost-table"><thead><tr><th>Use</th><th>Post process</th><th>Cost basis</th>
      <th>Machine</th><th class="num">Cycle (s)</th><th class="num">Quantity</th><th class="num">Cost per part</th></tr></thead><tbody>
      ${o.offered.map((r) => { const c = pick[r.code], l = lines[r.code];
        return `<tr><td><input type="checkbox" name="pp_${esc(r.code)}" ${c ? "checked" : ""} aria-label="Use ${esc(r.name)}" /></td>
        <td><b>${esc(r.name)}</b>${r.is_example ? ' <span class="badge badge-example">EXAMPLE</span>' : ""}<div class="note">${esc(r.description || "")}</div></td>
        <td>${esc(BASIS[r.basis] || r.basis)}</td><td>${esc(r.machine_id || r.rate_item || "—")}</td>
        <td class="num">${r.basis === "machine_time" ? `<input type="number" min="0" step="any" name="cy_${esc(r.code)}" style="width:80px" value="${c?.cycle_s ?? ""}" placeholder="${esc(r.cycle_s)}" />` : "—"}</td>
        <td class="num"><input type="number" min="0" step="any" name="qt_${esc(r.code)}" style="width:70px" value="${c?.qty ?? ""}" placeholder="${r.qty_from === "holes" ? "holes (3D)" : "1"}" /></td>
        <td class="calc num">${l ? `<button type="button" class="tv" data-piecetrace="${esc(l.node)}">${fmt(l.value, 2)} ${esc(cur)}</button>` : c ? "save to cost" : "—"}</td></tr>`; }).join("")}
      ${live && "pp:post_process_cost" in (live.nodes || {}) ? `<tr class="total"><td></td><td colspan="5">Post processes per part (into the part cost before profit)</td>
        <td class="calc num"><button type="button" class="tv" data-piecetrace="pp:post_process_cost">${fmt(live.nodes["pp:post_process_cost"].value, 2)} ${esc(cur)}</button></td></tr>` : ""}
      </tbody></table></div>
      <div class="dialog-actions"><button type="submit" class="btn btn-primary small">Save and calculate the part cost</button></div>
      <p class="status" id="postStatus"></p></form>`;
  box.dataset.codes = o.offered.map((r) => r.code).join(",");
}
document.addEventListener("submit", async (e) => {
  if (e.target.id !== "postForm") return;
  e.preventDefault();
  const f = new FormData(e.target), list = [];
  for (const code of ($("postBox").dataset.codes || "").split(",").filter(Boolean)) {
    if (!f.get(`pp_${code}`)) continue;
    const x = { code };
    if (f.get(`cy_${code}`)) x.cycle_s = Number(f.get(`cy_${code}`));
    if (f.get(`qt_${code}`)) x.qty = Number(f.get(`qt_${code}`));
    list.push(x);
  }
  status($("postStatus"), "Saving and calculating the part cost…");
  try {
    const r = await api(`/api/parts/${part.id}/post-processes`, { method: "PUT", body: JSON.stringify({ post_processes: list }) });
    status($("postStatus"), r.message, "ok");
    openPart(part.id);
  } catch (err) { status($("postStatus"), err.message, "error"); }
});

// Saved files (stage 47): asked for when the block is opened, so the panel never waits for it
async function savedFilesLoad() {
  const out = $("sfOut");
  if (!out) return;
  out.innerHTML = '<p class="note">Loading…</p>';
  try {
    const r = await api(`/api/parts/${part.id}/saved-files`);
    const kb = (b) => (b >= 1048576 ? `${fmt(b / 1048576, 1)} MB` : `${fmt(b / 1024, 0)} kB`);
    out.innerHTML = r.files.length ? `<p class="note">${r.files.length} file(s), ${kb(r.total_bytes)} with all revisions. <b>Out of date</b> = the part's data changed
      after it was made: the next revision is made when you download it again. A software update or new master data alone does
      not make a file again: use <b>Make again</b> when you want the new version. Earlier revisions stay here.</p>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>File</th><th>Rev</th><th>State</th><th>What changed</th><th>By / when</th><th class="num">Size</th></tr></thead><tbody>
      ${r.files.map((f) => f.revisions.map((v, i) => `<tr${i ? ' class="muted"' : ""}><td>${i ? "" : `<b>${esc(f.label)}</b><br/>`}
          <a class="link" href="/api/parts/${part.id}/saved-files/${v.id}">⬇ ${esc(v.filename)}</a></td><td>${v.rev_no}</td>
        <td>${i ? '<span class="note">earlier</span>' : v.current ? '<span class="badge status">up to date</span>' : '<span class="badge missing">out of date</span>'}
          ${!i && v.older ? `<br/><span class="note">made with older ${esc(v.older)}</span> <a class="link" href="${esc(f.make_again)}" target="_blank" rel="noopener">↻ Make again</a>` : ""}</td>
        <td>${esc(v.changed)}</td><td>${esc(v.created_by)} · ${esc(String(v.created_at).slice(0, 16).replace("T", " "))}</td>
        <td class="num">${kb(v.size_bytes)}</td></tr>`).join("")).join("")}</tbody></table></div>`
      : '<p class="note">No file made yet: every drawing, tool design, cost sheet, report or video you download is saved here.</p>';
  } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; }
}
document.addEventListener("toggle", (e) => { if (e.target.id === "sfBox" && e.target.open) savedFilesLoad(); }, true);

function historyText(d) {
  return Object.entries(d || {}).map(([k, v]) =>
    v && typeof v === "object" && "old" in v ? `${esc(k)}: ${esc(v.old ?? "—")} → <b>${esc(v.new ?? "—")}</b>` : `${esc(k)}: ${esc(v)}`).join("<br/>");
}

ROOT.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (e.target.id === "partForm") {
    const f = new FormData(e.target);
    const data = Object.fromEntries([...f.entries()].filter(([k]) => k !== "shape" && !k.startsWith("dim_")));
    data.price_is_example = f.has("price_is_example");
    data.dimensions = readDims(f) ?? {};
    try {
      await api(`/api/parts/${part.id}`, { method: "PUT", body: JSON.stringify(data) });
      await openPart(part.id);
      status($("partStatus"), "Saved. The change is in the history below.", "ok");
      search();
    } catch (err) {
      status($("partStatus"), err.message, "error");
    }
  }
  if (e.target.id === "rmForm") {
    const f = new FormData(e.target);
    const inputs = {};
    for (const [k, v] of f.entries()) if (k.startsWith("in_") && v !== "") inputs[k.slice(3)] = Number(v);
    for (const k of ["rm_bought_from", "rm_supplier", "rm_hs_code"]) if (f.get(k)) inputs[k] = f.get(k).trim();
    status($("rmStatus"), "Calculating…");
    try {
      await api(`/api/parts/${part.id}`, { method: "PUT", body: JSON.stringify({ compare_countries: f.getAll("compare_countries") }) });
      const res = await api(`/api/parts/${part.id}/rm-cost`, { method: "POST", body: JSON.stringify({
        rm_inputs: inputs, country: f.get("country"), costing_month: f.get("costing_month"), reason: "changed in the part panel" }) });
      await openPart(part.id);
      search();
      status($("rmStatus"), res.message, "ok");
    } catch (err) {
      status($("rmStatus"), err.message, "error");
    }
  }
  if (e.target.id === "toolForm") {
    const f = new FormData(e.target);
    const inputs = { warranty: f.has("warranty"), hot_runner: f.has("hot_runner") };
    for (const k of ["cavities", "slides_per_cavity", "lifters_per_cavity", "inserts_per_cavity", "setups"]) if (f.get(k)) inputs[k] = Number(f.get(k));
    for (const k of ["route", "stock_shape", "model", "unscrew_drive"]) if (f.get(k)) inputs[k] = f.get(k);
    for (const k of ["heat_treat_on", "shot_blast_on"]) if (f.get(k)) inputs[k] = f.get(k) === "true";
    if (inputs.warranty || !e.target.elements.warranty) delete inputs.warranty; // the default; machined / forged parts have no warranty box
    if (!inputs.hot_runner) delete inputs.hot_runner;
    status($("toolStatus"), "Calculating…");
    try {
      const res = await api(`/api/parts/${part.id}/tool-cost`, { method: "POST", body: JSON.stringify({
        tool_inputs: inputs, tool_country: f.get("tool_country"), reason: "changed in the part panel" }) });
      await openPart(part.id);
      search();
      status($("toolStatus"), res.message, res.stored === false && res.version === null ? "error" : "ok");
    } catch (err) {
      status($("toolStatus"), err.message, "error");
    }
  }
  if (e.target.id === "insertForm") {
    const f = new FormData(e.target);
    const data = { insert_part_code: f.get("insert_part_code"), quantity: f.get("quantity"), name: f.get("name"),
      material: f.get("material"), dimensions: readDims(f, "n_"), price_is_example: f.has("n_price_is_example") };
    for (const k of ["unit_price", "price_currency", "price_source", "price_month"]) data[k] = f.get(`n_${k}`);
    if (!data.name) delete data.material;
    try {
      await api(`/api/parts/${part.id}/inserts`, { method: "POST", body: JSON.stringify(data) });
      await openPart(part.id);
      search();
    } catch (err) {
      status($("insertStatus"), err.message, "error");
    }
  }
  if (e.target.id === "revForm") {
    status($("revStatus"), "Reading the STEP file…");
    try {
      await api(`/api/parts/${part.id}/revisions`, { method: "POST", body: new FormData(e.target) });
      await openPart(part.id);
      search();
    } catch (err) {
      status($("revStatus"), err.message, "error");
    }
  }
});

ROOT.addEventListener("click", async (e) => {
  const t = e.target.closest("[data-trace]");
  if (t) {
    try {
      const trace = part.trace || (await api(`/api/parts/${part.id}/trace`));
      if (!trace.nodes[t.dataset.trace]) throw new Error("Set the part's material to see its weight (density comes from Master data → Materials).");
      window.TracePanel.open(trace, t.dataset.trace);
    } catch (err) {
      status($("partStatus"), err.message, "error");
    }
  }
  const rt = e.target.closest("[data-rmtrace]");
  if (rt && part.rmTrace) window.TracePanel.open(part.rmTrace, rt.dataset.rmtrace, traceCtx("rm"));
  const rv = e.target.closest("[data-rmversion]");
  if (rv) {
    const tr = await api(`/api/parts/${part.id}/rm-cost/trace?version=${rv.dataset.rmversion}`);
    window.TracePanel.open(tr, tr.root);
  }
  const tt = e.target.closest("[data-tooltrace]");
  if (tt && part.toolTrace) window.TracePanel.open(part.toolTrace, tt.dataset.tooltrace, traceCtx("tool"));
  const tvn = e.target.closest("[data-toolversion]");
  if (tvn) {
    const tr = await api(`/api/parts/${part.id}/tool-cost/trace?version=${tvn.dataset.toolversion}`);
    window.TracePanel.open(tr, tr.root);
  }
  if (e.target.id === "conceptRun") {
    const button = $("conceptRun");
    button.disabled = true;
    status($("conceptStatus"), "Analysing the 3D model (a detailed model may take a minute on first run)…");
    try {
      const c = await api(`/api/parts/${part.id}/concept`);
      status($("conceptStatus"), "");
      $("conceptOut").innerHTML = `<p>Opening direction <b>${esc(c.opening_axis.toUpperCase())}</b> (least undercut; the register uses ${esc(c.stored_pull_direction.toUpperCase())}, largest shadow).
        Undercut area ${fmt(c.undercut_area_cm2, 1)} cm² → <b>${c.slides}</b> slide(s), <b>${c.lifters}</b> lifter(s).${c.sampled ? " Faces were sampled." : ""}</p>
        <div class="table-wrap"><table class="cost-table"><thead><tr><th>Axis</th><th class="num">Undercut (mm²)</th><th class="num">Shadow (mm²)</th></tr></thead><tbody>
        ${c.ranking.map((r) => `<tr><td>${esc(r.axis.toUpperCase())}</td><td class="num">${fmt(r.undercut_area_mm2, 0)}</td><td class="num">${fmt(r.projected_area_mm2, 0)}</td></tr>`).join("")}</tbody></table></div>
        ${c.regions.length ? `<ul>${c.regions.map((r) => `<li><b>${esc(r.kind)}</b> · ${fmt(r.area_mm2, 0)} mm² at ${r.centre_mm.join(", ")} · ${esc(r.reason)}</li>`).join("")}</ul>` : ""}
        <h4>Proposals</h4><ul>${c.proposals.map((x) => `<li><b>${esc(x.topic)}</b>: ${esc(x.proposal)} <span class="note">(${esc(x.rule)}${x.is_example ? ", EXAMPLE rule" : ""})</span></li>`).join("")}</ul>
        <button type="button" class="btn btn-primary small" id="conceptApply" data-slides="${c.slides}" data-lifters="${c.lifters}">Use ${c.slides} slide(s) and ${c.lifters} lifter(s) in the tool cost</button>`;
    } catch (err) {
      status($("conceptStatus"), err.message, "error");
    } finally {
      button.disabled = false;
    }
  }
  if (e.target.id === "loopSimRun") {
    const btn = $("simRun");
    if (!btn) return;
    btn.closest("details").open = true;
    btn.scrollIntoView({ block: "center" });
    btn.click();
    return;
  }
  if (e.target.id === "simRun") {
    const button = $("simRun");
    button.disabled = true;
    status($("simStatus"), "Analysing the 3D model (a detailed model may take a minute on first run)…");
    try {
      const r = await api(`/api/parts/${part.id}/simulation`);
      status($("simStatus"), "");
      const m = r.maps, mc = r.machine;
      $("simOut").innerHTML = `${r.is_example ? '<p class="note"><b>Uses EXAMPLE simulation rules.</b></p>' : ""}
        <h4>${r.corrections.length ? "Corrections required" : "No corrections required"}</h4>
        <ul>${r.corrections.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
        <button type="button" class="btn btn-primary small" id="pfOpen">Fix part 3D</button>
        <div id="fixBox"></div>
        <p>Opening ${esc(r.opening_axis.toUpperCase())} · wall ${fmt(r.wall_mm, 2)} mm · low draft ${fmt(m.draft_low_cm2, 1)} cm² · sink risk ${fmt(m.sink_risk_cm2, 1)} cm² ·
          thin ${fmt(m.thin_cm2, 1)} cm² · undercut ${fmt(m.undercut_cm2, 1)} cm²${r.sampled ? " (faces sampled)" : ""}<br/>
          Cycle <b>${fmt(r.results.cycle_s, 1)} s</b> · clamp <b>${fmt(r.results.clamp_t, 1)} t</b> → machine <b>${esc(mc.machine_id || "none large enough")}</b>${mc.tonnage_t ? ` (${fmt(mc.tonnage_t)} t)` : ""}</p>
        <div class="table-wrap"><table class="cost-table"><thead><tr><th>Step</th><th>Formula</th><th class="num">Value</th></tr></thead><tbody>
        ${r.steps.map((x) => `<tr><td>${esc(x.label || x.name)}</td><td><code>${esc(x.formula)}</code></td><td class="num">${fmt(x.value, 2)} ${esc(x.unit)}</td></tr>`).join("")}</tbody></table></div>`;
    } catch (err) {
      status($("simStatus"), err.message, "error");
    } finally {
      button.disabled = false;
    }
  }
  if (e.target.id === "crackRun") {         // stage 76: crack checks per feature, red / amber / green
    const button = $("crackRun");
    button.disabled = true;
    status($("crackStatus"), "Checking every bend, draw wall, corner, flange and hole edge…");
    try {
      const r = await api(`/api/parts/${part.id}/crack-check`);
      status($("crackStatus"), "");
      const dot = (s) => `<span class="rag rag-${s}" title="${s}">●</span> <b class="rag-${s}">${s.toUpperCase()}</b>`;
      $("crackOut").innerHTML = `<p class="note">${r.counts.red} red · ${r.counts.amber} amber · ${r.counts.green} green - red above 100 % of the
          material limit, amber from ${fmt(r.amber_pct, 0)} % (Parameters → crack_amber_pct). ${r.is_example ? "<b>EXAMPLE rules / material values.</b> " : ""}
          Rules: Mould &amp; die database → Crack rules, Sheet formability.</p>
        <div class="table-wrap"><table class="cost-table"><thead><tr><th>Feature</th><th>Status</th><th class="num">Value</th><th class="num">Limit</th>
          <th class="num">Use</th><th>Rule</th><th>What to do</th></tr></thead><tbody>
        ${r.rows.map((x) => `<tr><td>${esc(x.label.split(":")[0])} - ${esc(x.item)}</td><td>${dot(x.status)}</td>
          <td class="num">${fmt(x.value, 2)} ${esc(x.unit)}</td><td class="num">${fmt(x.limit, 2)} ${esc(x.unit)}</td><td class="num">${fmt(x.util_pct, 0)} %</td>
          <td class="note"><code>${esc(x.formula.value)}</code> ≤ <code>${esc(x.formula.limit)}</code></td><td class="note">${esc(x.message || "OK")}</td></tr>`).join("")}
        </tbody></table></div>${r.notes.map((n) => `<p class="note">${esc(n)}</p>`).join("")}<p class="note">${esc(r.method)}
        The simulation PDF shows the same colours on the part and the flat pattern.</p>`;
    } catch (err) { status($("crackStatus"), err.message, "error"); }
    finally { button.disabled = false; }
    return;
  }
  if (e.target.id === "ppRun") {
    const button = $("ppRun");
    button.disabled = true;
    status($("ppStatus"), "Working out from the simulation and material window…");
    try {
      const r = await api(`/api/parts/${part.id}/process-parameters`);
      status($("ppStatus"), "");
      $("ppOut").innerHTML = `${r.is_example ? '<p class="note"><b>Uses EXAMPLE process windows / rules.</b></p>' : ""}
        ${r.basis && r.basis.provisional ? `<p class="status warn"><b>Provisional</b> – ${esc(r.basis.label)}.</p>` : ""}
        <p class="note">From ${esc(r.source)}.</p>
        ${r.basis && r.basis.machine ? `<p class="note"><b>Machine</b> ${esc(r.basis.machine.machine_id || "")} ${fmt(r.basis.machine.tonnage_t, 0)} t – ${esc(r.basis.machine.why)}.
          The strength check (FEA) loads the tool with this machine's full force.</p>` : ""}
        ${r.risks.length ? `<h4>Quality warnings</h4><ul>${r.risks.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "<p>No quality warning.</p>"}
        <div class="table-wrap"><table class="cost-table"><thead><tr><th>Setting</th><th class="num">Value</th><th>Range</th><th>Unit</th><th>Why</th></tr></thead><tbody>
        ${r.parameters.map((x) => `<tr><td>${esc(x.label)}</td><td class="num"><b>${fmt(x.value, 2)}</b></td><td>${x.min == null ? "" : `${fmt(x.min, 2)} – ${fmt(x.max, 2)}`}</td>
          <td>${esc(x.unit)}</td><td class="note">${esc(x.why)}</td></tr>`).join("")}</tbody></table></div><p class="note">${esc(r.note)}</p>`;
    } catch (err) { status($("ppStatus"), err.message, "error"); }
    finally { button.disabled = false; }
    return;
  }
  if (e.target.id === "tdRun") {
    // stage 77m: your own press on a design already shown makes it fresh; opening the tab uses the kept design
    tdFresh = e.isTrusted && !!$("tdOut")?.querySelector("[data-td-tool]");
    return cavitiesFirst();
  }
  if (e.target.closest?.("[data-td-again]")) return toolDesignLoad("again");
  if (e.target.id === "fgFill") return forgingFillLoad();
  if (e.target.id === "tdCavities") return cavitiesForm(false);
  if (e.target.id === "tdMachine") return machineForm(false);
  if (e.target.id === "pfOpen") return partFixLoad(null);
  if (e.target.id === "pfRefresh") return partFixLoad(partFixTicked());
  if (e.target.id === "pfApprove") return partFixApprove();
  if (e.target.id === "mfOpen") return mouldFixLoad(null);
  if (e.target.closest?.("[data-pf-open]")) return partFixFromMould();
  if (e.target.id === "mfRefresh") return mouldFixLoad(mouldFixTicked());
  if (e.target.id === "mfApprove") return mouldFixApprove();
  if (e.target.id === "mfFea") return mouldFixFea();
  if (e.target.id === "conceptApply") {
    const inputs = { ...(part.tool_inputs || {}), slides_per_cavity: Number(e.target.dataset.slides), lifters_per_cavity: Number(e.target.dataset.lifters) };
    await api(`/api/parts/${part.id}/tool-cost`, { method: "POST", body: JSON.stringify({ tool_inputs: inputs, reason: "slides / lifters from the mould concept" }) });
    await openPart(part.id);
    search();
  }
  if (e.target.id === "toolRecalc") {
    e.target.disabled = true;
    try {
      const res = await api(`/api/parts/${part.id}/tool-cost`, { method: "POST", body: JSON.stringify({ reason: "recalculated with the latest approved rates" }) });
      await openPart(part.id);
      search();
      status($("partStatus"), res.message, "ok");
    } catch (err) {
      e.target.disabled = false;
      status($("partStatus"), err.message, "error");
    }
  }
  if (e.target.id === "rmRecalc") {
    e.target.disabled = true;
    try {
      const res = await api(`/api/parts/${part.id}/rm-cost`, { method: "POST", body: JSON.stringify({ reason: "recalculated with the latest approved rates" }) });
      await openPart(part.id);
      search();
      status($("partStatus"), res.message, "ok");
    } catch (err) {
      e.target.disabled = false;
      status($("partStatus"), err.message, "error");
    }
  }
  const o = e.target.closest("[data-open]");
  if (o) openPart(Number(o.dataset.open));
  const u = e.target.closest("[data-unlink]");
  if (u && confirm("Remove this insert from the part? The insert part itself stays in the register.")) {
    try {
      await api(`/api/parts/${part.id}/inserts/${u.dataset.unlink}`, { method: "DELETE" });
      await openPart(part.id);
      search();
    } catch (err) {
      status($("partStatus"), err.message, "error");
    }
  }
  if (e.target.id === "useSuggestion") {
    $("partForm").elements.namedItem("process").value = part.suggestion.process;
    $("partForm").requestSubmit();
  }
  if (e.target.id === "chooseOtherGrade") {
    const sel = $("partForm").elements.namedItem("material");
    if (window.DTCSelectSearch && sel) window.DTCSelectSearch.open(sel); else sel?.focus();
  }
  if (e.target.id === "useMaterialRec") {
    $("partForm").elements.namedItem("material").value = e.target.dataset.material;
    $("partForm").requestSubmit();
  }
});

// shape picked: show its dimension inputs; code typed: offer matching part codes
ROOT.addEventListener("input", async (e) => {
  if (e.target.name === "insert_part_code" && e.target.value.length >= 2) {
    const res = await api(`/api/parts?q=${encodeURIComponent(e.target.value)}&limit=15`).catch(() => null);
    if (res) $("codeList").innerHTML = res.rows.filter((r) => r.id !== part.id && !r.is_assembly)
      .map((r) => `<option value="${esc(r.part_code)}">${esc(r.name)}</option>`).join("");
  }
});

// country comparison and landed cost in India (stage 11)
function compareBlock(p) {
  if (p.is_assembly || !p.tool?.applicable) return "";
  return `<h3 class="block-title">Country comparison and landed cost</h3>
    <form id="cmpForm" class="card grid2">
      <label>Freight <select name="mode"><option value="sea">Sea</option><option value="air">Air</option></select></label>
      <label class="check"><input type="checkbox" name="use_fta" checked /> Use FTA / preferential duty where there is one</label>
      <fieldset class="span2 cmp-countries"><legend>Countries to compare
        <button type="button" class="btn btn-outline small" data-cmpall="1">All</button>
        <button type="button" class="btn btn-outline small" data-cmpall="0">None</button></legend>
        ${(rmMeta?.countries || []).map((c) => `<label class="check"><input type="checkbox" name="country" value="${esc(c.code)}" checked /> ${esc(c.name)} (${esc(c.currency)})</label>`).join("")}
      </fieldset>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary small">Compare the ticked countries</button></div>
      <p class="status span2" id="cmpStatus"></p></form><div id="cmpOut"></div>`;
}

const CMP_COLORS = ["#1f6feb", "#2da44e", "#bf8700", "#8250df", "#8b949e", "#0969da", "#24292f", "#6e7781"];
function renderCompare(res) {
  const ok = res.rows.filter((r) => !r.error);
  const seg = (r) => [r.components_inr.rm, r.components_inr.process, r.components_inr.tool, r.components_inr.packing, r.components_inr.other,
    r.landed.freight + r.landed.insurance, r.landed.bcd + r.landed.sws + (r.landed.add || 0) + r.landed.igst - r.landed.igst_credit, r.landed.clearance + r.landed.inland];
  const labels = ["RM", "Process", "Tool", "Packing", "Other", "Freight+ins.", "Duty+IGST net", "Clearance+inland"];
  const max = Math.max(...ok.map((r) => r.landed.landed), 1e-9);
  const bars = ok.map((r) => `<div style="display:flex;align-items:center;gap:6px;margin:2px 0"><b style="width:28px">${esc(r.country)}</b>
    <div style="display:flex;height:16px;width:${(r.landed.landed / max) * 70}%">${seg(r).map((v, i) => `<span title="${labels[i]} ${fmt(v, 2)}"
      style="background:${CMP_COLORS[i]};width:${(v / r.landed.landed) * 100}%"></span>`).join("")}</div>
    <span class="${r.country === res.cheapest ? "strong" : ""}">${fmt(r.landed.landed, 2)}${r.country === res.cheapest ? " ◀ cheapest" : ""}</span></div>`).join("");
  const q = `mode=${res.mode}&use_fta=${res.use_fta}${res.countries ? `&countries=${encodeURIComponent(res.countries)}` : ""}`;
  return `${ok.some((r) => r.is_example) ? '<p class="note"><span class="badge badge-example">EXAMPLE</span> Uses example rates and duties – not for negotiation.</p>' : ""}
    <div>${bars}</div><p class="note">${labels.map((l, i) => `<span style="color:${CMP_COLORS[i]}">■</span> ${l}`).join(" · ")}</p>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>Country</th><th class="num">Ex-works (local)</th><th class="num">USD</th><th class="num">Ex-works INR</th>
      <th class="num">Freight+ins.</th><th class="num">BCD+SWS</th><th class="num">Anti-dumping duty</th><th class="num">IGST</th><th class="num">IGST credit</th><th class="num">Landed INR</th>
      <th class="num">Forex −${res.fx_pct}% / +${res.fx_pct}%</th><th class="num">Tool cost (local)</th><th class="num">Tool ex-works INR</th><th class="num">Tool landed INR</th></tr></thead><tbody>
    ${res.rows.map((r) => r.error ? `<tr><td>${esc(r.country)}</td><td colspan="13" class="empty">${esc(r.error)}</td></tr>` : `<tr class="${r.country === res.cheapest ? "total" : ""}">
      <td>${esc(r.country)}</td><td class="calc num">${fmt(r.exw_local, 2)} ${esc(r.currency)}</td><td class="calc num">${fmt(r.exw_usd, 2)}</td><td class="calc num">${fmt(r.exw_inr, 2)}</td>
      <td class="calc num">${fmt(r.landed.freight + r.landed.insurance, 2)}</td><td class="calc num">${fmt(r.landed.bcd + r.landed.sws, 2)} <small>${esc(r.landed.duty_basis)}</small></td>
      <td class="calc num" title="${esc(r.landed.add_note || "No anti-dumping duty on this HS code and country")}">${fmt(r.landed.add || 0, 2)}${r.landed.add_note ? " ⓘ" : ""}</td>
      <td class="calc num">${fmt(r.landed.igst, 2)}</td><td class="calc num">${fmt(r.landed.igst_credit, 2)}</td><td class="calc num"><b>${fmt(r.landed.landed, 2)}</b></td>
      <td class="calc num">${Object.entries(r.forex.scenario).filter(([k]) => k !== "0%").map(([, v]) => fmt(v, 2)).join(" / ")}</td>
      <td class="calc num">${fmt(r.tool.cost_local, 0)} ${esc(r.currency)}</td><td class="calc num">${fmt(r.tool.cost_inr, 0)}</td>
      <td class="calc num ${r.country === res.cheapest_tool ? "strong" : ""}">${fmt(r.tool.landed.landed, 0)}${r.country === res.cheapest_tool ? " ◀" : ""}</td></tr>`).join("")}</tbody></table></div>
    <p class="note">Part and tool made in each country with that country's approved rates; the landed cost adds freight, insurance, duty, IGST (credit shown apart),
      clearance and inland transport in India. Anti-dumping duty (Rates page, category anti_dumping) by HS code, country and the part's supplier there.
      ${ok.flatMap((r) => [["Part", r.landed], ["Tool", r.tool.landed]].filter(([, l]) => l.add_note).map(([w, l]) => `<br>${esc(r.country)} · ${w}: ${esc(l.add_note)}`)).join("")}
      <br>Cheapest tool landed: ${esc(res.cheapest_tool || "—")}.
      <a class="link" href="/api/parts/${part.id}/country-comparison/export.xlsx?${q}">Excel</a> · <a class="link" href="/api/parts/${part.id}/country-comparison/export.pdf?${q}">PDF</a></p>`;
}

ROOT.addEventListener("submit", async (e) => {
  if (e.target.id !== "cmpForm") return;
  e.preventDefault();
  const f = new FormData(e.target);
  const countries = f.getAll("country");
  if (!countries.length) return status($("cmpStatus"), "Tick at least one country.", "error");
  status($("cmpStatus"), `Costing the part and its tool in ${countries.length} countr${countries.length === 1 ? "y" : "ies"}…`);
  try {
    const res = await api(`/api/parts/${part.id}/country-comparison?mode=${f.get("mode")}&use_fta=${f.has("use_fta")}&countries=${encodeURIComponent(countries.join(","))}`);
    res.countries = countries.join(",");
    status($("cmpStatus"), "");
    $("cmpOut").innerHTML = renderCompare(res);
  } catch (err) {
    status($("cmpStatus"), err.message, "error");
  }
});

ROOT.addEventListener("click", (e) => {
  const b = e.target.closest("[data-cmpall]");
  if (!b) return;
  b.closest("fieldset").querySelectorAll('input[name="country"]').forEach((c) => (c.checked = b.dataset.cmpall === "1"));
});

// sheet-metal tools I: operation sequence, die type, forces, press, formability
function sheetBlock(p) {
  const s = p.sheet;
  if (!s) return "";
  let html = `<h3 class="block-title">Sheet-metal tools</h3>`;
  if (s.problem) return html + `<p class="note">${esc(s.problem)}</p>`;
  const f = s.features, pr = s.press["all stations"];
  html += `${s.is_example ? '<p class="note"><span class="badge badge-example">EXAMPLE</span> Uses example sheet rules.</p>' : ""}
    <p>Die type <b>${s.mode === "progressive" ? "Progressive" : "Multi-stage"}</b> (suggested: ${s.recommended === "progressive" ? "progressive" : "multi-stage"}) ·
      sequence ${esc(s.sequence_source)} · thickness ${fmt(f.t, 2)} mm · ${f.hole_count} hole(s) · ${f.bends} bend(s) · draw ${fmt(f.draw_depth, 1)} mm</p>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>#</th><th>Operation</th><th class="num">Force (t)</th><th class="num">Stage weight (g)</th><th>Press</th></tr></thead><tbody>
    ${s.operations.map((o) => `<tr><td>${o.n}</td><td>${esc(o.name)}</td><td class="calc num">${fmt(o.force_t, 1)}</td><td class="calc num">${fmt(o.stage_weight_g, 1)}</td>
      <td>${o.press ? esc(o.press.machine_id || "none large enough") : ""}</td></tr>`).join("")}
    <tr class="total"><td></td><td>${s.mode === "progressive" ? "Total" : "Largest die"} × safety ${fmt(s.safety_factor, 2)}</td><td class="calc num">${fmt(s.design_force_t, 1)}</td><td></td>
      <td>${pr ? esc(pr.machine_id ? `${pr.machine_id} (${fmt(pr.tonnage_t)} t)` : "none large enough") : ""}</td></tr></tbody></table></div>
    ${clubBox(p)}
    ${s.blank?.options?.length ? `<h4>Blank (developed for the best material yield)</h4><div class="table-wrap"><table class="cost-table" data-nofilter>
      <thead><tr><th>Option</th><th class="num">Blank L × W (mm)</th><th class="num">Material yield</th><th>How</th></tr></thead><tbody>
      ${s.blank.options.map((o) => `<tr class="${o.name === s.blank.chosen ? "total" : ""}"><td>${o.name === s.blank.chosen ? "✔ " : ""}${esc(o.name)}</td>
        <td class="num">${fmt(o.length, 1)} × ${fmt(o.width, 1)}</td><td class="num">${o.possible === false || o.yield_pct > 100.5 ? '<span class="note">not possible</span>' : `${fmt(o.yield_pct, 1)} %`}</td><td>${esc(o.note)}</td></tr>`).join("")}</tbody></table></div>
      <p class="note">The chosen blank is used for the gross weight, the RM cost, the nesting and the dies. Type other blank sizes under RM inputs if needed.</p>` : ""}
    ${stripRowsHtml(s.strip_rows, "Material per part: blank on the strip (gross weight of the RM cost)")}
    ${s.problems.length ? `<h4>Formability</h4><ul>${s.problems.map((x) => `<li>${esc(x.message)}</li>`).join("")}</ul>` : '<p class="note">Formability checks passed.</p>'}
    <h4>Progressive die vs stage dies</h4>
    <div id="cmpBox">${sheetCompare && sheetCompare.part_id === p.id ? compareHtml(sheetCompare) : `<p class="note">Part cost, tool CAPEX, die life,
      amortisation and break-even of both die types, worked out live (nothing is stored).</p>
      <button type="button" class="btn btn-outline small" data-cmp="1">Compare progressive vs stage dies</button>`}</div>
    ${layoutBlock(p)}
    ${dieTypeBox(p)}
    <form id="sheetForm" class="card grid2">
      <label>Draw depth (mm) <input type="number" min="0" step="any" name="draw_depth_mm" value="${p.sheet_inputs?.draw_depth_mm ?? ""}" placeholder="from the model" /></label>
      <label>Inside bend radius (mm) <input type="number" min="0" step="any" name="bend_radius_mm" value="${p.sheet_inputs?.bend_radius_mm ?? ""}" placeholder="from the model" /></label>
      <div class="span2"><span class="label-text">Operations in order</span>
        <span class="note">(${p.sheet_inputs?.operations?.length ? "your sequence" : "suggested from the part features; change it below"})</span>
        <div id="opsEditor">${opsEditor(s)}</div></div>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary small">Save and recalculate</button></div>
      <p class="status span2" id="sheetStatus"></p></form>`;
  return html;
}

// progressive die vs stage dies (stage 41): live, traced, INR first
let sheetCompare = null;
const rs = (v, d = 2) => (v == null ? "—" : `₹${Number(v).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d })}`);
function compareHtml(c) {
  const modes = ["progressive", "multi_stage"].filter((m) => c.modes[m]);
  const errs = Object.entries(c.errors).map(([m, e]) => `<p class="note">${m === "progressive" ? "Progressive die" : "Stage dies"}: ${esc(e)}</p>`).join("");
  if (!modes.length) return errs;
  const fx = (m) => (c.modes[m].value ? c.modes[m].value_inr / c.modes[m].value : 1);
  const cell = (m, name, kind) => {
    const x = c.modes[m], v = x.named[name];
    const txt = kind === "inr" ? rs(v * fx(m)) : kind === "lakh" ? rs(v * fx(m), 0) : fmt(v, kind === "int" ? 0 : 2);
    return `<td class="calc num"><button type="button" class="tv" data-cmptrace="${m}" data-node="calc:${name}">${txt}</button></td>`;
  };
  const row = (label, name, kind) => `<tr><td>${label}</td>${modes.map((m) => cell(m, name, kind)).join("")}</tr>`;
  const head = modes.map((m) => `<th class="num">${esc(c.modes[m].label)}${c.current_mode === m ? " (part's die type)" : ""}</th>`).join("");
  const name = (m) => (m === "progressive" ? "Progressive die" : "Stage dies");
  let summary = "";
  if (c.cheaper) {
    summary = `<p>At ${Number(c.annual_volume).toLocaleString("en-IN")} parts/yr the <b>${name(c.cheaper)}</b> is cheaper by
      <b>${rs(c.saving_per_piece_inr)}</b> per part = <b>${rs(c.saving_per_year_inr, 0)}</b> per year.</p>`;
    summary += c.break_even.length
      ? c.break_even.map((b) => `<p>Break-even at <b>${Number(b.annual_volume).toLocaleString("en-IN")} parts/yr</b> (${rs(b.piece_inr)} per part):
          the progressive die is cheaper ${b.progressive_cheaper_above ? "above" : "below"} it.</p>`).join("")
      : `<p class="note">No break-even between ${Number(c.sweep[0].annual_volume).toLocaleString("en-IN")} and
          ${Number(c.sweep[c.sweep.length - 1].annual_volume).toLocaleString("en-IN")} parts/yr: the cheaper die type stays the same.</p>`;
  }
  const sweep = c.sweep.length ? `<div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th class="num">Parts per year</th>
      <th class="num">Progressive die ₹/part</th><th class="num">Stage dies ₹/part</th><th>Cheaper</th></tr></thead><tbody>
      ${c.sweep.map((r) => `<tr class="${r.is_part_volume ? "total" : ""}"><td class="num">${Number(r.annual_volume).toLocaleString("en-IN")}${r.is_part_volume ? " (part)" : ""}</td>
        <td class="num">${rs(r.progressive_inr)}</td><td class="num">${rs(r.multi_stage_inr)}</td>
        <td>${r.progressive_inr <= r.multi_stage_inr ? "Progressive" : "Stage dies"}</td></tr>`).join("")}</tbody></table></div>
      <p class="note">${esc(c.break_even_method)}.</p>` : "";
  return `${c.is_example ? '<p class="note"><span class="badge badge-example">EXAMPLE</span> Uses example rates or parameters – not for negotiation.</p>' : ""}
    ${errs}${summary}
    <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>INR first · click a value for its trace</th>${head}</tr></thead><tbody>
      <tr><td>Dies and presses</td>${modes.map((m) => `<td>${c.modes[m].dies.map((d) => `${esc(d.name)} · ${esc(d.press)}`).join("<br>")}</td>`).join("")}</tr>
      ${row("Time per part (s)", "hit_s")}${row("Operators", "operators")}
      ${row("Process cost per part", "process_cost", "inr")}${row("Ex-works part cost without tool", "ex_works", "inr")}
      <tr><td>Die set cost (one set)</td>${modes.map((m) => `<td class="calc num"><button type="button" class="tv" data-cmptrace="${m}" data-node="in:tool_cost">${rs(c.modes[m].nodes["in:tool_cost"].value * fx(m), 0)}</button></td>`).join("")}</tr>
      ${row("Die life (parts)", "tool_life", "int")}${row("Press lines needed", "lines_needed", "int")}
      ${row("Die sets over the programme", "tools_needed", "int")}${row("Tool CAPEX", "tool_capex", "lakh")}
      ${row("Parts per die set", "parts_per_tool", "int")}${row("Tool amortisation per part", "amortisation", "inr")}
      <tr class="total"><td>Part cost per piece</td>${modes.map((m) => cell(m, "piece_cost", "inr")).join("")}</tr>
      ${row("Cost over the programme", "programme_cost", "lakh")}</tbody></table></div>
    ${c.formability.length ? `<p class="note">Formability (part's die type): ${c.formability.map(esc).join(" · ")}</p>` : ""}
    ${sweep}
    <button type="button" class="btn btn-outline small" data-cmp="1">Recalculate the comparison</button>`;
}
ROOT.addEventListener("click", async (e) => {
  const t = e.target.closest("[data-cmptrace]");
  if (t && sheetCompare) return window.TracePanel.open(sheetCompare.modes[t.dataset.cmptrace], t.dataset.node);
  if (!e.target.closest("[data-cmp]")) return;
  $("cmpBox").innerHTML = '<p class="note">Working out both die types…</p>';
  try {
    sheetCompare = await api(`/api/parts/${part.id}/sheet-compare`);
    $("cmpBox").innerHTML = compareHtml(sheetCompare);
  } catch (err) {
    $("cmpBox").innerHTML = `<p class="note">${esc(err.message)}</p>`;
  }
});

// operation order editor: the current sequence (yours or the suggested one), move up / down, remove, add, reset
let sheetOps = null;        // codes in order while editing; null = untouched
let sheetOpsReset = false;  // "Reset to suggested" clicked: save without a typed sequence
function opsEditor(s) {
  const codes = sheetOps ?? s.operations.map((o) => o.code);
  const name = (c) => s.available_operations.find((o) => o.code === c)?.name ?? c;
  return `<table class="cost-table ops-order" data-nofilter><tbody>${codes.map((c, i) => `<tr><td class="num">${i + 1}</td>
      <td><b>${esc(name(c))}</b> <span class="note">${esc(c)}</span></td>
      <td class="row-actions"><button type="button" class="btn btn-outline small" data-op="up" data-i="${i}" ${i === 0 ? "disabled" : ""} title="Move up">↑</button>
        <button type="button" class="btn btn-outline small" data-op="down" data-i="${i}" ${i === codes.length - 1 ? "disabled" : ""} title="Move down">↓</button>
        <button type="button" class="btn btn-outline small" data-op="del" data-i="${i}" title="Remove">✕</button></td></tr>`).join("")
      || '<tr><td colspan="3" class="empty">No operation. Add one below.</td></tr>'}</tbody></table>
    <div class="toolbar"><label>Add operation <select id="opAdd">${s.available_operations.map((o) => `<option value="${esc(o.code)}">${esc(o.name)} (${esc(o.code)})</option>`).join("")}</select></label>
      <button type="button" class="btn btn-outline small" data-op="add">+ Add</button>
      <button type="button" class="btn btn-outline small" data-op="reset" title="Forget your sequence and use the suggested one">Reset to suggested</button>
      ${sheetOps || sheetOpsReset ? '<span class="note"><b>Not saved yet</b>: click Save and recalculate.</span>' : ""}</div>`;
}
ROOT.addEventListener("click", (e) => {
  const b = e.target.closest("[data-op]");
  if (!b || !part?.sheet || part.sheet.problem) return;
  const codes = sheetOps ?? part.sheet.operations.map((o) => o.code);
  const i = Number(b.dataset.i);
  if (b.dataset.op === "up") [codes[i - 1], codes[i]] = [codes[i], codes[i - 1]];
  if (b.dataset.op === "down") [codes[i + 1], codes[i]] = [codes[i], codes[i + 1]];
  if (b.dataset.op === "del") codes.splice(i, 1);
  if (b.dataset.op === "add") codes.push($("opAdd").value);
  if (b.dataset.op === "reset") {
    sheetOps = null;
    sheetOpsReset = true;
  } else {
    sheetOps = codes;
    sheetOpsReset = false;
  }
  $("opsEditor").innerHTML = opsEditor(part.sheet);
});

// flat pattern, progressive strip layout and downloads (stage 10)
function layoutBlock(p) {
  const l = p.layout;
  if (!l) return "";
  const fp = l.flat_pattern, b = l.strip.best, v = b.values, o = l.strip.other.values;
  return `<h4>Blank and strip layout</h4>
    <p>Blank ${fmt(fp.length_mm, 1)} × ${fmt(fp.width_mm, 1)} mm, area ${fmt(fp.area_mm2, 0)} mm² · ${esc(fp.method)}</p>
    <div class="table-wrap"><table class="cost-table"><tbody>
      <tr><td>Feed</td><td class="calc num">${esc(b.feed)}</td></tr>
      <tr><td>Pitch · bridge · edge (mm)</td><td class="calc num">${fmt(v.pitch_mm, 1)} · ${fmt(v.bridge_mm, 1)} · ${fmt(v.edge_mm, 1)}</td></tr>
      <tr><td>Strip width (mm)</td><td class="calc num">${fmt(v.strip_width_mm, 1)}</td></tr>
      <tr><td>Stations · pilots</td><td class="calc num">${fmt(v.stations)} · ${fmt(v.pilots)} × Ø${fmt(v.pilot_dia_mm, 1)}</td></tr>
      <tr class="total"><td>Material utilisation: part net area ÷ strip area of this drawn strip (other feed direction ${fmt(o.utilisation_pct, 1)} %)</td><td class="calc num">${fmt(v.utilisation_pct, 1)} %</td></tr></tbody></table></div>
    ${l.strip.problems.map((x) => `<p class="note"><b>${esc(x)}</b></p>`).join("")}
    ${(l.strip.notes || []).map((x) => `<p class="note">${esc(x)}</p>`).join("")}
    ${stripRowsHtml(l.strip_rows, "Material per part – the same rule as the RM cost")}
    <p class="downloads"><a class="btn btn-primary small" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(`/api/parts/${p.id}/sheet-layout/strip.stl`)}&type=stl&name=${encodeURIComponent(`${p.part_code} strip layout (3D)`)}">🧊 View strip 3D</a>
      <a class="btn btn-outline small" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(`/api/parts/${p.id}/sheet-layout/strip.dxf`)}&type=dxf&name=${encodeURIComponent(`${p.part_code} strip layout (2D)`)}">View strip 2D</a>
      <a class="btn btn-outline small" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(`/api/parts/${p.id}/sheet-layout/blank.dxf`)}&type=dxf&name=${encodeURIComponent(`${p.part_code} blank (2D)`)}">View blank 2D</a></p>
    <p class="note">Download: <a class="link" href="/api/parts/${p.id}/sheet-layout/blank.dxf">Blank DXF</a> ·
      <a class="link" href="/api/parts/${p.id}/sheet-layout/strip.dxf">Strip DXF</a> ·
      <a class="link" href="/api/parts/${p.id}/sheet-layout/tool-pack.pdf">Tool pack PDF</a></p>`;
}

// Clubbing of stage dies: which operations are made together in one die, which are not, and why; suggested, can be switched off
function clubBox(p) {
  const s = p.sheet;
  if (s.mode === "progressive" || !s.stage_dies?.length) return "";
  const off = p.sheet_inputs?.club === "off";
  return `<h4>Dies: which operations are made together</h4>
    <div class="table-wrap"><table class="cost-table" id="clubDies" data-nofilter><thead><tr><th>Die</th><th class="num">Force (t)</th><th class="num">With safety (t)</th><th>Press</th></tr></thead><tbody>
    ${s.stage_dies.map((d) => `<tr><td><b>${esc(d.name)}</b></td><td class="calc num">${fmt(d.force_t, 1)}</td><td class="calc num">${fmt(d.design_force_t, 1)}</td>
      <td>${esc(d.press.machine_id || "none large enough")}</td></tr>`).join("")}</tbody></table></div>
    ${s.clubbing?.length ? `<div class="table-wrap"><table class="cost-table" id="clubWhy" data-nofilter><thead><tr><th>Operations</th><th>Result</th><th>Why</th></tr></thead><tbody>
    ${s.clubbing.map((c) => `<tr><td>${esc(c.what)}</td><td><b>${esc(c.result)}</b></td><td>${esc(c.why)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <p><button type="button" class="btn btn-outline small" data-club="${off ? "auto" : "off"}">${off ? "Make operations together (suggested)" : "One die for each operation"}</button>
      <span class="note">${off ? "You chose one die for each operation." : "The software joins operations when the walls, the direction, the press and the press cost allow it."} The dies, drawings and costs follow.</span></p>
    <p class="status" id="clubStatus"></p>`;
}
ROOT.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-club]");
  if (!b || !part) return;
  b.disabled = true;
  status($("clubStatus"), "Working out the dies…");
  try {
    await api(`/api/parts/${part.id}`, { method: "PUT", body: JSON.stringify({ sheet_inputs: { ...(part.sheet_inputs || {}), club: b.dataset.club } }) });
    await openPart(part.id);
  } catch (err) {
    b.disabled = false;
    status($("clubStatus"), err.message, "error");
  }
});

// Die type, large and bold right after the strip layout (owner, 25 Dec 2026): the tool design, the stage drawings, the strip and
// the costs follow it. One is suggested; the other can be chosen any time.
const DIE_TYPES = { multi_stage: ["Stage type", "Several dies. Operations that can be made together share one die."],
  progressive: ["Progressive", "One die with all stations. The strip moves one step at every stroke."] };
function dieTypeBox(p) {
  const s = p.sheet, chosen = p.sheet_inputs?.mode;
  return `<div class="card die-type" id="dieType"><h3>Die type</h3>
    <div class="die-type-row">${Object.entries(DIE_TYPES).map(([k, [name, text]]) => `<button type="button" class="die-type-btn${s.mode === k ? " on" : ""}" data-die-type="${k}" aria-pressed="${s.mode === k}">
      <b>${name}</b><span>${text}</span>${s.recommended === k ? "<em>Suggested for this part</em>" : ""}</button>`).join("")}</div>
    <p class="note">${chosen ? "You chose this die type." : "Not chosen yet: the die type of the part's process is used."} The tool design, the stage drawings, the strip and the costs follow it. You can change it any time.</p>
    ${window.PartTabs && document.getElementById("ppTabs") ? '<p><button type="button" class="btn btn-primary" data-open-stages="1">Stage drawings</button></p>' : ""}
    <p class="status" id="dieTypeStatus"></p></div>`;
}
ROOT.addEventListener("click", async (e) => {
  if (e.target.closest("[data-open-stages]")) return void document.querySelector('[data-ptab="stages"]')?.click();
  const b = e.target.closest("[data-die-type]");
  if (!b || !part) return;
  const mode = b.dataset.dieType;
  if (part.sheet_inputs?.mode === mode) return;
  document.querySelectorAll("[data-die-type]").forEach((x) => { x.disabled = true; });
  status($("dieTypeStatus"), `Working out the ${DIE_TYPES[mode][0]} dies…`);
  try {
    await api(`/api/parts/${part.id}`, { method: "PUT", body: JSON.stringify({ sheet_inputs: { ...(part.sheet_inputs || {}), mode } }) });
    await openPart(part.id);
  } catch (err) {
    document.querySelectorAll("[data-die-type]").forEach((x) => { x.disabled = false; });
    status($("dieTypeStatus"), err.message, "error");
  }
});

ROOT.addEventListener("submit", async (e) => {
  if (e.target.id !== "sheetForm") return;
  e.preventDefault();
  const f = new FormData(e.target);
  const inputs = {};
  if (part.sheet_inputs?.club) inputs.club = part.sheet_inputs.club;
  if (part.sheet_inputs?.mode) inputs.mode = part.sheet_inputs.mode;                // chosen with the Die type buttons
  for (const k of ["draw_depth_mm", "bend_radius_mm"]) if (f.get(k) !== "") inputs[k] = Number(f.get(k));
  // your sequence: the edited one, else the one saved before (unless Reset to suggested was clicked)
  const ops = sheetOps ?? (sheetOpsReset ? null : part.sheet_inputs?.operations);
  if (ops?.length) inputs.operations = ops;
  try {
    await api(`/api/parts/${part.id}`, { method: "PUT", body: JSON.stringify({ sheet_inputs: inputs }) });
    sheetOps = null;
    sheetOpsReset = false;
    await openPart(part.id);
  } catch (err) {
    status($("sheetStatus"), err.message, "error");
  }
});

// part (piece) cost: live traced result, typed inputs, stored versions, downloads
function pieceBlock(p) {
  const s = p.piece;
  if (!s && p.piecePending) return `<h3 class="block-title">Part cost</h3><p class="note">Working out the part cost (cycle time from the simulation of the 3D model)…</p>`;
  if (!s) return "";
  let html = `<h3 class="block-title">Part cost</h3>`;
  if (s.problem) return html + `<p class="note">${esc(s.problem)}</p>`;
  const tr = s.live, cur = tr.currency;
  const v = (n) => `<span class="clickable calc" data-piecetrace="${esc(n)}">${fmt(tr.nodes[n].value, 4)}</span>`;
  html += `${tr.is_example ? '<p class="note"><span class="badge badge-example">EXAMPLE</span> Uses example rates – not for negotiation.</p>' : ""}
    ${s.outdated ? `<p class="note"><b>${esc(s.outdated)}</b></p>` : ""}
    <div class="table-wrap"><table class="cost-table" data-vsblock="piece"><tbody>
      ${tr.steps.map((x) => `<tr data-vsnode="${esc(x.node)}" class="${x.is_result ? "total" : ""}"><td>${esc(tr.nodes[x.node].label)}</td><td class="num">${v(x.node)} ${esc(tr.nodes[x.node].unit)}</td></tr>`).join("")}
      <tr class="total"><td>Part cost per piece (INR)</td><td class="num">${v("result:inr")}</td></tr></tbody></table></div>
    ${tr.core_out ? `<p class="warn"><b>Design saving:</b> cored out to the nominal wall (Simulation → Core out thick sections) the cycle would be
      ${fmt(tr.core_out.cycle_s, 0)} s instead of ${fmt(tr.core_out.cycle_now_s, 0)} s and the part cost
      ₹${Number(tr.core_out.value_inr).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}:
      <b>₹${Number(tr.core_out.saving_inr).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} less per part</b>.
      <span class="note">${esc(tr.core_out.note)}</span></p>` : ""}
    <p class="note">Machine ${esc(tr.machine)} · operator grade ${esc(tr.grade)} · RM version ${tr.rm_version} · tool version ${tr.tool_version} ·
      ${esc(tr.country)} · ${esc(tr.as_of)}. Click any value for its formula, inputs and rate versions.
      ${s.latest ? `<a class="link" href="/api/parts/${p.id}/piece-cost/export.xlsx">Excel</a> · <a class="link" href="/api/parts/${p.id}/piece-cost/export.pdf">PDF</a> · <a class="link" href="/api/parts/${p.id}/part-costing.pdf" title="Should-cost report: summary, breakdown, what-if, RM, process, tooling, packaging, logistics, mark-ups">Should-cost report (PDF)</a>` : ""}</p>
    <form id="pieceForm" class="card grid2">
      <label>Cycle time (s) <input type="number" min="0" step="any" name="cycle_s" value="${p.piece_inputs?.cycle_s ?? ""}" placeholder="${p.toolTrace?.part_type === "machined" ? "machining time" : "calculated"}" /></label>
      <label>${p.toolTrace?.part_type === "machined" ? "Parts per cycle" : "Cavities"} <input type="number" min="1" step="1" name="cavities" value="${p.piece_inputs?.cavities ?? ""}" placeholder="${p.toolTrace?.part_type === "machined" ? "1" : "tool cost"}" /></label>
      <label>Secondary operations (% of process) <input type="number" min="0" step="any" name="secondary_ops_pct" value="${p.piece_inputs?.secondary_ops_pct ?? ""}" placeholder="Parameters" /></label>
      <div class="span2 dialog-actions"><button type="submit" class="btn btn-primary small">Save and store part cost</button></div>
      <p class="status span2" id="pieceStatus"></p></form>`;
  if (s.versions.length) html += `<details class="card add-insert"><summary class="btn btn-outline small">Part cost versions (${s.versions.length})</summary>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>Ver</th><th>Rev</th><th>Country</th><th>Month</th><th class="num">${esc(cur)}</th><th class="num">INR</th><th>Why</th><th>By / when</th></tr></thead><tbody>
    ${s.versions.map((x) => `<tr class="clickable" data-pieceversion="${x.version}"><td><b>${x.version}</b></td><td>${esc(x.rev)}</td><td>${esc(x.country)}</td><td>${esc(x.as_of)}</td>
      <td class="calc num">${fmt(x.piece_cost, 4)}</td><td class="calc num">${fmt(x.piece_cost_inr, 4)}</td><td>${esc(x.reason)}</td>
      <td>${esc(x.created_by)} · ${esc(x.created_at.slice(0, 16).replace("T", " "))}</td></tr>`).join("")}</tbody></table></div></details>`;
  return html;
}

ROOT.addEventListener("submit", async (e) => {
  if (e.target.id !== "pieceForm") return;
  e.preventDefault();
  const f = new FormData(e.target);
  const inputs = {};
  for (const k of ["cycle_s", "cavities", "secondary_ops_pct"]) if (f.get(k) !== "") inputs[k] = Number(f.get(k));
  try {
    const r = await api(`/api/parts/${part.id}/piece-cost`, { method: "POST", body: JSON.stringify({ piece_inputs: inputs, reason: "changed in the part panel" }) });
    await openPart(part.id);                                 // resolves once the part cost is shown again
    status($("pieceStatus"), r.message, "ok");
  } catch (err) {
    status($("pieceStatus"), err.message, "error");
  }
});

ROOT.addEventListener("click", async (e) => {
  const n = e.target.closest("[data-piecetrace]");
  if (n) window.TracePanel.open(part.piece.live, n.dataset.piecetrace, traceCtx("piece"));
  const pv = e.target.closest("[data-pieceversion]");
  if (pv) {
    const tr = await api(`/api/parts/${part.id}/piece-cost/trace?version=${pv.dataset.pieceversion}`);
    window.TracePanel.open(tr, tr.root);
  }
});

// ---------- tool BOM (stage 23): dies, grade / make / qty / price / standard part per line, learning ----------
let bomChoices = null;
function diesTable(tr) {
  const cur = tr.currency;
  const tv = (id, text) => (tr.nodes[id] ? `<button type="button" class="tv" data-tooltrace="${id}">${text}</button>` : text);
  return `<h4 class="block-title">Dies suggested (${tr.mode === "progressive" ? "progressive die" : `${tr.dies.length} stage dies`})</h4>
    ${tr.club?.saving_inr != null ? `<p class="note"><b>${tr.club.dies} dies instead of ${tr.club.dies_before}</b>: tool cost ${rs(tr.club.value_inr, 0)} instead of ${rs(tr.club.before_inr, 0)},
      saving ${rs(tr.club.saving_inr, 0)}. Which operations are made together, and why: Sheet-metal tools.</p>` : ""}
    <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Die</th><th>Operations</th><th>Die set</th><th>Die plate (mm)</th>
      <th>Press (force)</th><th class="num">Tool cost (${esc(cur)})</th><th>Download</th></tr></thead><tbody>
    ${tr.dies.map((d) => `<tr><td><b>${esc(d.name)}</b></td><td>${esc(d.op_names.join(", "))}</td>
      <td>${esc(d.base.series)} ${esc(d.base.size_code)}</td><td>${fmt(d.die_plate.die_l, 0)} × ${fmt(d.die_plate.die_w, 0)} × ${fmt(d.die_plate.die_h, 0)}</td>
      <td>${d.press ? tv(d.machine_node, esc(d.press.machine_id)) : '<span class="badge missing">none</span>'} (${tv(d.force_node, `${fmt(d.force_t, 1)} t`)})</td>
      <td class="calc num">${tv(d.node, fmt(d.value, 0))}</td>
      <td>Drawing <a class="link" href="/api/parts/${part.id}/tool-drawing.pdf?die=${encodeURIComponent(d.key)}">PDF</a> ·
        <a class="link" href="/api/parts/${part.id}/tool-drawing.dxf?die=${encodeURIComponent(d.key)}">DXF</a><br/>
        Cost <a class="link" href="/api/parts/${part.id}/tool-cost/export.pdf?die=${encodeURIComponent(d.key)}">PDF</a> ·
        <a class="link" href="/api/parts/${part.id}/tool-cost/export.xlsx?die=${encodeURIComponent(d.key)}">Excel</a></td></tr>`).join("")}
      <tr class="total"><td colspan="5">All dies</td><td class="calc num">${tv(tr.root, fmt(tr.value, 0))}</td>
      <td><a class="link" href="/api/parts/${part.id}/tool-cost/export.pdf">PDF</a> · <a class="link" href="/api/parts/${part.id}/tool-cost/export.xlsx">Excel</a></td></tr></tbody></table></div>
    <p class="note">The die split follows the operations in order, the die type and which operations are made together (Sheet-metal tools). Change them there; the dies follow.
      <b>Download stage-wise:</b> PDF / Excel of one die (its BOM with grade, make, part numbers), or of all dies (a page / sheet per die).
      Blank DXF, strip DXF and the tool pack PDF are under <i>Sheet-metal tools → Blank and strip layout</i>.</p>`;
}

// stage 74: the strip per part for a stage tool and a progressive die - the same rule as the RM cost's gross weight
function stripRowsHtml(rows, title) {
  if (!rows || !rows.length) return "";
  return `<h4>${esc(title)}</h4><div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Tool</th>
    <th class="num">Pitch × strip width (mm)</th><th class="num">Bridge / edge / carrier (mm)</th><th class="num">Strip area per part (mm²)</th>
    <th class="num">Material yield</th><th>Used</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="${r.used ? "total" : ""}"><td>${r.used ? "✔ " : ""}${esc(r.tool)}<br/><span class="note">${esc(r.feed)}</span></td>
      <td class="num">${fmt(r.pitch_mm, 1)} × ${fmt(r.strip_width_mm, 1)}</td><td class="num">${fmt(r.bridge_mm, 1)} / ${fmt(r.edge_mm, 1)} / ${fmt(r.carrier_mm, 1)}${r.progressive ? '<br/><span class="note">carrier: Strip rules → carrier_mm (Parameters carrier_min_mm, carrier_t_factor)</span>' : ""}</td>
      <td class="num">${fmt(r.area_mm2, 0)}</td><td class="num">${fmt(r.material_yield_pct, 1)} %</td>
      <td>${r.used ? `in the RM cost${r.rm && r.rm.yield_pct != null ? ` (version ${r.rm.version}: ${fmt(r.rm.yield_pct, 1)} %${Math.abs(r.rm.yield_pct - r.material_yield_pct) > 0.15 ? " – RM inputs typed or the cost is older: recalculate" : ""})` : ""}` : '<span class="note">compare</span>'}</td></tr>`).join("")}
    </tbody></table></div><p class="note">Material yield = part net area (${fmt(rows[0].net_area_mm2, 0)} mm², 3D volume ÷ thickness) ÷ strip area per part
    (pitch × strip width). Pitch = blank along the feed + bridge; strip width = blank across + 2 × edge (+ carrier on a progressive die).
    Both feed directions are tried; the smaller strip area wins. Values: Strip rules and Parameters (master data).</p>`;
}

function bomEditor(p, tr) {
  const ch = bomChoices || { grades: [], standard_parts: [], makes: [] };
  const cur = tr.currency;
  const typed = p.tool_inputs?.bom || {};
  const gradeOpts = (sel) => ch.grades.map((g) => `<option value="${esc(g.code)}" ${g.code === sel ? "selected" : ""}>${esc(g.code)}${g.hardness ? ` · ${esc(g.hardness)}` : ""}</option>`).join("");
  const spOpts = (l) => {
    const list = ch.standard_parts.filter((x) => !x.element || x.element === l.element);
    return `<option value="">— calculated —</option>` + list.map((x) => `<option value="${esc(x.code)}" ${x.code === l.std_part ? "selected" : ""}>${esc(x.make)} ${esc(x.part_number)} · ${esc(x.description)} · ${fmt(x.price, 2)} ${esc(x.currency)}</option>`).join("");
  };
  const rows = tr.lines.map((l) => {
    const own = typed[l.key] || {};
    const tags = [l.changed?.length ? '<span class="badge status">changed by you</span>' : "", l.learned ? `<span class="badge">learned · ${esc(l.learned)}</span>` : ""].join(" ");
    return `<tr data-bomkey="${esc(l.key)}">${tr.dies ? `<td>${esc(l.die)}</td>` : ""}<td><b>${esc(l.element)}</b> ${tags}<div class="note">${esc(l.category.replace("_", "-"))}${l.process ? ` · ${esc(l.process)}` : ""}</div></td>
      <td><input type="number" min="0" step="any" data-bf="qty" value="${own.qty ?? ""}" placeholder="${fmt(l.quantity, 2)}" /></td>
      <td>${l.grade ? `<select data-bf="grade">${gradeOpts(l.grade)}</select><div class="note">${esc(l.grade_reason)}${l.suggested_grade && l.suggested_grade !== l.grade ? ` · suggested ${esc(l.suggested_grade)}` : ""}</div>` : "—"}</td>
      <td><input list="makeList" data-bf="make" value="${esc(l.make)}" placeholder="make" /></td>
      <td>${l.category === "bought_out" || l.std_part ? `<select data-bf="std_part">${spOpts(l)}</select>` : "—"}</td>
      <td><input type="number" min="0" step="any" data-bf="price_each" value="${own.price_each ?? ""}" placeholder="calculated" /></td>
      <td>${l.grade || l.std_part || l.is_base ? `<select data-bf="bought_from"><option value="">master data</option>${(rmMeta?.countries || []).map((c) =>
        `<option value="${esc(c.code)}" ${c.code === own.bought_from ? "selected" : ""}>${esc(c.code)}${c.code === "IN" ? " (local)" : ""}</option>`).join("")}</select>
        <input data-bf="supplier" value="${esc(own.supplier || "")}" placeholder="supplier" />
        <input data-bf="hs_code" value="${esc(own.hs_code || "")}" placeholder="HS code" size="8" />
        ${(l.imports || []).map((x) => `<div class="note">${esc(x.item)}: from ${esc(x.bought_from)}, HS ${esc(x.hs_code)}, landed ${fmt(x.landed_inr, 2)} INR${x.unit === "INR/kg" ? "/kg" : ""}${x.add_inr ? ` incl. anti-dumping ${fmt(x.add_inr, 2)}` : ""} · ${esc(x.why)}</div>`).join("")}` : "—"}</td>
      <td class="calc num">${fmt(l.total, 0)}</td>
      <td class="row-actions"><button type="button" class="btn btn-outline small" data-bomsave>Save</button>
        ${Object.keys(own).length ? '<button type="button" class="btn btn-outline small" data-bomreset title="Back to the suggestion">Reset</button>' : ""}
        <label class="check small" title="Use this grade and make for this element on every new tool (master data)"><input type="checkbox" data-bf="as_default" /> my default</label></td></tr>`;
  }).join("");
  return `<details class="card add-insert tool-bom-table" data-tab="bom"><summary class="btn btn-outline small">Tool BOM table (grade, make, standard part, price) · optional</summary>
    <p class="note">You normally do not need this table: click a value in the cost build-up and change the grade, price or base in the
      <b>traceability</b> window. Here every BOM line can be changed at once: suggested grade from Grade rules (or learned from your
      earlier parts), make from master data; Save recalculates the tool cost and remembers your choice for the next parts.
      Price each is in INR and replaces the calculated cost of the line. <b>Bought from</b> (R6): an imported steel, standard part or
      mould base is priced landed in India (freight, duty, anti-dumping duty, IGST credit, clearance) by its HS code; "master data" =
      Mould &amp; die database → Imported items; IN = local for this tool.</p>
    ${(tr.import_notes || []).map((n) => `<p class="note">${esc(n)}</p>`).join("")}
    <datalist id="makeList">${ch.makes.map((m) => `<option value="${esc(m)}"></option>`).join("")}</datalist>
    <div class="table-wrap tall"><table class="cost-table bom-edit" id="bomTable"><thead><tr>${tr.dies ? "<th>Die</th>" : ""}<th>Element</th><th>Qty</th><th>Grade</th><th>Make</th>
      <th>Standard part (part no.)</th><th>Price each (INR)</th><th>Bought from (import)</th><th class="num">Line (${esc(cur)})</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="status" id="bomStatus"></p>
    <details class="card add-insert"><summary class="btn btn-outline small">+ New grade</summary>
      <form id="newGrade" class="grid2">
        <label>Grade name <input name="code" required placeholder="e.g. OHNS (O1)" /></label>
        <label>Make / mill <input name="make" list="makeList" /></label>
        <label>Price per kg <input type="number" step="any" min="0" name="price_per_kg" required /></label>
        <label>Country of the price <select name="country">${(rmMeta?.countries || []).map((c) => `<option value="${esc(c.code)}" ${c.code === (p.tool_country || p.effective_country) ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
        <label>Density (g/cm³) <input type="number" step="any" min="0" name="density_g_cm3" value="7.85" required /></label>
        <label>Hardness <input name="hardness" placeholder="e.g. 58-60 HRC" /></label>
        <label>Used for <select name="application"><option value="die_insert">die / punch steel</option><option value="core_cavity">core / cavity</option>
          <option value="hot_work">hot work</option><option value="base_plate">plates</option></select></label>
        <div class="span2 dialog-actions"><button class="btn btn-primary small" type="submit">Save grade</button></div></form></details>
    <details class="card add-insert"><summary class="btn btn-outline small">+ New standard part</summary>
      <form id="newStd" class="grid2">
        <label>Code <input name="code" required placeholder="e.g. MIS-GP-32" /></label>
        <label>Part number (maker's) <input name="part_number" required placeholder="e.g. GPN32-200" /></label>
        <label class="span2">Description <input name="description" required placeholder="e.g. Guide pillar Ø32 × 200" /></label>
        <label>Make <input name="make" list="makeList" required /></label>
        <label>For BOM element <select name="element"><option value="">any bought-out line</option>${[...new Set(tr.lines.filter((l) => l.category === "bought_out" && !l.is_base).map((l) => l.element))].map((e) => `<option>${esc(e)}</option>`).join("")}</select></label>
        <label>Price each <input type="number" step="any" min="0" name="price" required /></label>
        <label>Country of the price <select name="country">${(rmMeta?.countries || []).map((c) => `<option value="${esc(c.code)}" ${c.code === (p.tool_country || p.effective_country) ? "selected" : ""}>${esc(c.name)} (${esc(c.currency)})</option>`).join("")}</select></label>
        <div class="span2 dialog-actions"><button class="btn btn-primary small" type="submit">Save standard part</button></div></form></details>
    </details>`;
}

ROOT.addEventListener("click", async (e) => {
  const tr = e.target.closest("tr[data-bomkey]");
  if (!tr || !(e.target.matches("[data-bomsave]") || e.target.matches("[data-bomreset]"))) return;
  const line = {};
  let asDefault = false;
  if (e.target.matches("[data-bomsave]")) {
    const l = part.toolTrace.lines.find((x) => x.key === tr.dataset.bomkey);
    tr.querySelectorAll("[data-bf]").forEach((el) => {
      if (el.dataset.bf === "as_default") return (asDefault = el.checked);
      const v = el.value.trim();
      if (!v) return;
      if (el.dataset.bf === "grade" && v === l.grade && !l.changed.includes("grade")) return;   // unchanged suggestion
      if (el.dataset.bf === "make" && v === l.make && !l.changed.includes("make") && !asDefault) return;
      if (el.dataset.bf === "std_part" && v === l.std_part && !l.changed.includes("std_part")) return;
      line[el.dataset.bf] = v;
    });
    if (asDefault) { line.grade ??= l.grade || undefined; line.make ??= l.make || undefined; }
  }
  status($("bomStatus"), "Recalculating the tool cost…");
  try {
    const r = await api(`/api/parts/${part.id}/tool-bom`, { method: "PUT", body: JSON.stringify({ key: tr.dataset.bomkey, line, as_default: asDefault }) });
    await openPart(part.id);
    status($("bomStatus"), r.message || "Saved.", "ok");
  } catch (err) {
    status($("bomStatus"), err.message, "error");
  }
});
ROOT.addEventListener("submit", async (e) => {
  if (e.target.id !== "newGrade" && e.target.id !== "newStd") return;
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target).entries());
  try {
    const r = await api(e.target.id === "newGrade" ? "/api/tool-materials" : "/api/standard-parts", { method: "POST", body: JSON.stringify(data) });
    bomChoices = null;
    await openPart(part.id);
    status($("bomStatus"), r.message, r.approved === false ? "error" : "ok");
  } catch (err) {
    status($("bomStatus"), err.message, "error");
  }
});

// remove the part from the project BOM, or delete it from the register
ROOT.addEventListener("click", async (e) => {
  if (e.target.id === "partRemoveBom") {
    if (!confirm(`Remove ${part.part_code} from the BOM of every variant of its project?\n\nThe part stays in the parts list with its files and costs.`)) return;
    try {
      const r = await api(`/api/parts/${part.id}/remove-from-bom`, { method: "POST" });
      await openPart(part.id);
      status($("partStatus"), r.message, "ok");
    } catch (err) {
      status($("partStatus"), err.message, "error");
    }
  }

});

// full screen / side panel, remembered on this PC
(function () {
  const btn = $("panelFull");
  if (!btn) return;
  const set = (on) => {
    $("panel").classList.toggle("full", on);
    btn.textContent = on ? "⤡ Side panel" : "⤢ Full screen";
    try { localStorage.setItem("dtc-panel-full", on ? "1" : ""); } catch { /* private window */ }
  };
  try { set(localStorage.getItem("dtc-panel-full") === "1"); } catch { set(false); }
  btn.addEventListener("click", () => set(!$("panel").classList.contains("full")));
})();

// context for editing from the traceability panel: this part, which calculation, and how to reload it after a change
function traceCtx(scope) {
  const id = part.id;
  return {
    partId: id, scope, partCode: part.part_code,
    async reload() {
      await openPart(id);
      return scope === "rm" ? part.rmTrace : scope === "tool" ? part.toolTrace : part.piece?.live;
    },
  };
}

// suppliers of the part: main / alternates with quoted piece and tool price against our should-cost
let supplierList = null;
function suppliersBlock(p) {
  const s = p.sup;
  if (!s) return "";
  const gap = (v, pc) => (v == null ? "—" : `<span class="${v > 0 ? "error" : "ok"}">${v > 0 ? "+" : ""}${fmt(v, 0)} (${pc > 0 ? "+" : ""}${fmt(pc, 1)} %)</span>`);
  const choices = (supplierList || []).filter((x) => !s.suppliers.some((l) => l.supplier_id === x.id));
  return `<h3 class="block-title">Suppliers &amp; quotes vs should-cost</h3>
    <p class="note">Our should-cost: part ${s.should_cost.piece_inr != null ? `INR ${fmt(s.should_cost.piece_inr, 2)}` : "not costed yet"} ·
      tool ${s.should_cost.tool_inr != null ? `INR ${fmt(s.should_cost.tool_inr, 0)}` : "not costed yet"}. Quotes are converted with the approved forex of the quote month.</p>
    <div class="table-wrap"><table class="cost-table" id="supTable"><thead><tr><th>Supplier</th><th>Role</th><th class="num">Piece price</th><th class="num">Tool price</th>
      <th>Currency</th><th>Quote ref · date</th><th class="num">Piece (INR)</th><th class="num">Gap to should-cost</th><th class="num">Tool (INR)</th>
      <th class="num">Gap to should-cost</th><th></th></tr></thead><tbody>${s.suppliers.map((l) => `<tr data-link="${l.id}">
      <td><a href="/suppliers"><b>${esc(l.code)}</b></a> ${esc(l.name)}${l.status === "blocked" ? ' <span class="badge missing">blocked</span>' : ""}</td>
      <td><select data-sf="role"><option ${l.role === "main" ? "selected" : ""}>main</option><option ${l.role === "alternate" ? "selected" : ""}>alternate</option></select></td>
      <td><input type="number" step="any" min="0" data-sf="piece_price" value="${l.piece_price ?? ""}" /></td>
      <td><input type="number" step="any" min="0" data-sf="tool_price" value="${l.tool_price ?? ""}" /></td>
      <td><input data-sf="currency" value="${esc(l.currency)}" size="4" /></td>
      <td><input data-sf="quote_ref" value="${esc(l.quote_ref)}" placeholder="ref" size="8" /> <input type="date" data-sf="quote_date" value="${esc(l.quote_date)}" /></td>
      <td class="calc num">${fmt(l.piece_price_inr, 2)}</td><td class="num">${gap(l.piece_gap_inr, l.piece_gap_pct)}</td>
      <td class="calc num">${fmt(l.tool_price_inr, 0)}</td><td class="num">${gap(l.tool_gap_inr, l.tool_gap_pct)}</td>
      <td><button class="btn btn-outline small" type="button" data-supsave>Save</button> <button class="btn btn-outline small" type="button" data-supdel>✕</button>
      ${l.forex_note ? `<br><span class="error">${esc(l.forex_note)}</span>` : ""}</td></tr>`).join("")
      || '<tr><td colspan="11" class="empty">No supplier yet.</td></tr>'}</tbody></table></div>
    <form id="supAdd" class="card toolbar">
      <label>Add supplier <select name="supplier_id" required>${choices.length ? choices.map((x) => `<option value="${x.id}">${esc(x.code)} · ${esc(x.name)}</option>`).join("")
        : '<option value="">— create suppliers on the Suppliers page —</option>'}</select></label>
      <label>Piece price <input type="number" step="any" min="0" name="piece_price" /></label>
      <label>Tool price <input type="number" step="any" min="0" name="tool_price" /></label>
      <label>Currency <input name="currency" placeholder="supplier's" size="4" /></label>
      <label>Quote date <input type="date" name="quote_date" /></label>
      <button class="btn btn-primary small" type="submit">Add</button>
      <p class="status" id="supStatus"></p></form>`;
}

ROOT.addEventListener("submit", async (e) => {
  if (e.target.id !== "supAdd") return;
  e.preventDefault();
  const data = Object.fromEntries([...new FormData(e.target).entries()].filter(([, v]) => v !== ""));
  try {
    await api(`/api/parts/${part.id}/suppliers`, { method: "POST", body: JSON.stringify(data) });
    supplierList = null;
    await openPart(part.id);
  } catch (err) {
    status($("supStatus"), err.message, "error");
  }
});
ROOT.addEventListener("click", async (e) => {
  const tr = e.target.closest("tr[data-link]");
  if (!tr) return;
  const url = `/api/parts/${part.id}/suppliers/${tr.dataset.link}`;
  try {
    if (e.target.matches("[data-supsave]")) {
      const data = {};
      tr.querySelectorAll("[data-sf]").forEach((el) => (data[el.dataset.sf] = el.value));
      await api(url, { method: "PUT", body: JSON.stringify(data) });
    } else if (e.target.matches("[data-supdel]")) {
      if (!confirm("Remove this supplier from the part?")) return;
      await api(url, { method: "DELETE" });
    } else return;
    await openPart(part.id);
  } catch (err) {
    status($("supStatus"), err.message, "error");
  }
});

// where the simulation result is, by part type (stage 25)
function simResultBox(p) {
  const pt = p.tool?.live?.part_type || (p.sheet ? "sheet_metal" : "");
  if (["plastic", "die_casting", "eps", "blow", "foundry"].includes(pt)) {
    return `<div class="card sim-result"><b>Simulation result</b> · wall, draft, sink, undercut maps, cycle time, clamp force and machine.
      <button type="button" class="btn btn-outline small" id="loopSimRun">Run simulation &amp; show result</button>
      <span class="note">It opens <i>Simulation 1</i>.</span></div>`;
  }
  const s = p.sheet;
  if (!s) return "";
  if (s.problem) return `<div class="card sim-result"><b>Forming simulation</b> · ${esc(s.problem)}</div>`;
  const b = s.blank || {};
  const chosen = (b.options || []).find((o) => o.name === b.chosen);
  const dies = s.mode !== "progressive" && s.stage_dies?.length ? s.stage_dies : s.operations;
  const presses = s.mode === "progressive" ? [s.press["all stations"]] : dies.map((o) => o.press);
  const noPress = presses.some((x) => x && !x.machine_id);
  const issues = s.problems.map((x) => x.message);
  const comment = issues.join(" ");
  return `<div class="card sim-result"><b>Forming simulation (sheet metal, analytical)</b> ·
      <span class="badge ${issues.length ? "missing" : "status"}">${issues.length ? `${issues.length} correction(s) required` : "No corrections required"}</span>
    <ul class="sim-list">
      <li>Blank: <b>${esc(b.method || "")}</b> ${fmt(b.length, 1)} × ${fmt(b.width, 1)} mm${chosen ? ` · material yield <b>${fmt(chosen.yield_pct, 1)} %</b>` : ""}</li>
      <li>Stages: ${dies.map((o) => `${esc(o.name)} ${fmt(o.force_t, 1)} t${o.press ? ` → ${esc(o.press.machine_id || "no press")}` : ""}`).join(" · ")}
        ${s.mode === "progressive" ? ` · all stations ${fmt(s.design_force_t, 1)} t → ${esc(s.press["all stations"]?.machine_id || "no press")}` : ""}</li>
      <li>Formability checks: ${issues.length ? issues.map(esc).join("; ") : "all passed (bend radius, hole size and distance, draw ratio, springback)"}${noPress ? " · <b>no press large enough</b>" : ""}</li>
    </ul>
    <div class="crack-check"><b>Crack check per feature</b> · strain at every bend, draw wall, box corner, flange and hole edge against the material limit
      <button type="button" class="btn btn-outline small" id="crackRun">Check</button> <span class="status" id="crackStatus"></span><div id="crackOut"></div></div>
    <p class="note downloads"><b>Simulation report</b>: <a class="link" href="/api/parts/${p.id}/forming-simulation.pdf">⬇ PDF</a> ·
      <a class="link" href="/api/parts/${p.id}/forming-simulation.video" title="Takes about 15 s to make">▶ Video (MP4)</a>
      · <button type="button" class="btn btn-primary small" id="pfOpen">Fix part 3D</button></p>
    <div id="fixBox"></div>
    <span class="note">Details: <i>Sheet-metal tools</i> below (operations, forces, strip layout, blank DXF).</span>
    ${processBox(p)}</div>`;
}

// process parameters for the best part quality, from the simulation (stage 34)
function processBox(p) {
  return `<details class="card add-insert"><summary class="btn btn-outline small">Process parameters (machine settings for the first trial)</summary>
    <p class="note">Settings with their range, worked out from the simulation and the material window (Mould &amp; die database → Process windows,
      Process parameters; EXAMPLE values until you replace them), and the quality warnings with the remedy.</p>
    <button type="button" class="btn btn-outline small" id="ppRun">Work out</button>
    <a class="link" href="/api/parts/${p.id}/process-parameters.xlsx">⬇ Excel</a> · <a class="link" href="/api/parts/${p.id}/process-parameters.pdf">⬇ PDF</a>
    <span class="status" id="ppStatus"></span><div id="ppOut"></div></details>`;
}

// Fix part 3D (stage 79, R4): every problem Simulation 1 and the design rules find, one draft with ticks, the list for CAD,
// approval by any logged-in user (name and date kept) = one new part revision; the later steps then run again by themselves
function partFixTicked() {
  return [...document.querySelectorAll("#pfForm input[name=pf]:checked")].map((x) => x.value);
}
function partFixIds(ids) {
  return ids === null ? "" : `?ids=${encodeURIComponent(ids.join(","))}`;
}
async function partFixLoad(ids) {
  const box = $("fixBox");
  if (!box) return;
  window.PartTabs?.toActive(box);
  box.closest("details")?.setAttribute("open", "");          // the panel is never left inside a folded section
  box.innerHTML = '<p class="status">Reading the 3D model and making the corrected draft…</p>';
  let r, hist = [];
  try {
    [r, hist] = await Promise.all([api(`/api/parts/${part.id}/part-fix${partFixIds(ids)}`), api(`/api/parts/${part.id}/part-fix/history`)]);
  } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  const q = partFixIds(ids);
  const c = r.cost || {};
  const row = (i, tick) => `<tr>${tick ? `<td><input type="checkbox" name="pf" value="${esc(i.id)}" ${i.ticked ? "checked" : ""} /></td>` : ""}
    <td><b>${esc(i.what)}</b></td><td>${esc(i.where)}</td><td>${esc(i.now)}</td><td>${esc(i.needed)}</td><td>${esc(tick ? i.reason : i.why_not || i.reason)}</td></tr>`;
  box.innerHTML = `<form id="pfForm" class="card"><h4>Fix part 3D · rev ${esc(r.rev)} → draft</h4>
    <p class="note">The software changes the 3D model by the design rules (Master data → Parameters, <b>EXAMPLE</b> sizes until you replace them).
      Untick what you do not want, press <i>Preview again</i>, check the picture, then approve. One approval makes one new part revision;
      Simulation 1 and the later steps then run again by themselves. A problem left after that is shown, never changed without you.</p>
    ${r.items.length ? `<div class="table-wrap"><table class="cost-table"><thead><tr><th></th><th>Problem</th><th>Where</th><th>Now</th><th>Corrected to</th><th>Why</th></tr></thead>
      <tbody>${r.items.map((i) => row(i, true)).join("")}</tbody></table></div>` : '<p class="status">Nothing the software can correct in 3D on this revision.</p>'}
    ${r.items.length ? `<p class="dialog-actions"><button type="button" class="btn btn-outline small" id="pfRefresh">Preview again</button></p>` : ""}
    ${r.changed ? `<p><b>In the draft:</b> ${r.done.map((i) => esc(i.what) + (i.note ? ` (${esc(i.note)})` : "")).join(" · ")}</p>
      <p><b>Cost impact (estimate):</b> volume ${fmt(c.volume_before_cm3, 2)} → ${fmt(c.volume_after_cm3, 2)} cm³ (${fmt(c.volume_change_pct, 2)} %)
        ${c.weight_before_g != null ? ` · weight ${fmt(c.weight_before_g, 1)} → ${fmt(c.weight_after_g, 1)} g` : ""}
        ${c.rm_cost_before_inr != null ? ` · RM cost ₹${fmt(c.rm_cost_before_inr, 2)} → ₹${fmt(c.rm_cost_after_inr, 2)} (${c.rm_cost_change_inr >= 0 ? "+" : "−"}₹${fmt(Math.abs(c.rm_cost_change_inr), 2)})` : ""}
        <br/><span class="note">${esc(c.basis || "")}</span></p>
      <img src="/api/parts/${part.id}/part-fix.png${q}${q ? "&" : "?"}t=${Date.now()}" alt="Now (grey) and corrected draft (blue)" style="max-width:100%;border:1px solid #ddd" />
      <p class="note">Left: rev ${esc(r.rev)} · right: corrected draft (top row from above, bottom row from below).
        <a class="link" href="/api/parts/${part.id}/part-fix.step${q}">⬇ Corrected STEP</a></p>
      <div class="grid2"><label>New revision <input name="rev" value="${esc(r.next_rev)}" /></label>
        <label>What changed <input name="note" value="${esc(r.change_note)}" /></label></div>
      <p class="dialog-actions"><button type="button" class="btn btn-primary small" id="pfApprove">Approve: make revision ${esc(r.next_rev)}</button></p>
      <p class="note">Your name and the date are kept with the approval for ever.</p>` : ""}
    <p class="status" id="pfStatus"></p>
    <h4>List for CAD (${r.cad.length})</h4>
    ${r.cad.length ? `<div class="table-wrap"><table class="cost-table"><thead><tr><th>Problem</th><th>Where</th><th>Now</th><th>Needed</th><th>Why the software does not change it</th></tr></thead>
      <tbody>${r.cad.map((i) => row(i, false)).join("")}</tbody></table></div>` : '<p class="note">Nothing: every problem found can be corrected by the software.</p>'}
    <p class="downloads"><a class="link" href="/api/parts/${part.id}/part-fix/cad.pdf">⬇ List for CAD (PDF)</a> ·
      <a class="link" href="/api/parts/${part.id}/part-fix/cad.xlsx">⬇ List for CAD (Excel)</a></p>
    ${hist.length ? `<details><summary>Approved corrections (${hist.length})</summary><ul>${hist.map((h) =>
      `<li>${esc(h.at)} · ${esc(h.by)} · rev ${esc(h.from_rev)} → <b>${esc(h.to_rev)}</b> · ${h.done.map((x) => esc(x.what)).join(", ")}</li>`).join("")}</ul></details>` : ""}
    </form>`;
}
async function partFixApprove() {
  const f = $("pfForm").elements;
  const ids = partFixTicked();
  status($("pfStatus"), "Making the new revision and working the costs out again…");
  try {
    const r = await api(`/api/parts/${part.id}/part-fix`, { method: "POST", body: JSON.stringify({ ids, rev: f.rev.value, change_note: f.note.value }) });
    await openPart(part.id);
    try { await search(); } catch { /* the part page has no parts list to refresh */ }
    // the part is drawn again: the message goes where the page has a status line (part page: none outside the forms)
    const msg = `Revision ${r.approval.to_rev} made from the corrected 3D (approved by ${r.approval.by}, ${r.approval.at}). `
      + "Simulation 1 and the later steps run again by themselves: see the Revisions tab.";
    const el = $("status") || $("fixBox");
    if (el?.id === "fixBox") el.innerHTML = `<p class="status ok">${esc(msg)}</p>`; else if (el) status(el, msg, "ok");
  } catch (err) {
    const el = $("pfStatus") || $("status");
    if (el) status(el, err.message, "error");
  }
}

// Fix mould design (stage 80, R5): one fix per defect of the latest Simulation 2 (vent, overflow, vacuum valve, bubbler /
// jet cooler, squeeze pin, added gate), one draft with ticks and the tool cost before / after; approval by any logged-in user
// = tool design Rev n+1; Simulation 2 and the later steps then run again by themselves; a defect left is shown
function mouldFixTicked() {
  return [...document.querySelectorAll("#mfForm input[name=mf]:checked")].map((x) => x.value);
}
async function mouldFixLoad(ids) {
  const box = $("mfBox");
  if (!box) return;
  box.closest("details")?.setAttribute("open", "");
  box.innerHTML = '<p class="status">Reading Simulation 2 and working out the fixes and their cost…</p>';
  let r, hist = [];
  try {
    [r, hist] = await Promise.all([api(`/api/parts/${part.id}/mould-fix${partFixIds(ids)}`), api(`/api/parts/${part.id}/mould-fix/history`)]);
  } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  const c = r.cost || {};
  const fc = r.fea_check || { status: "not run" };
  const sign = (v) => (v >= 0 ? "+" : "−") + "₹" + fmt(Math.abs(v), 0);
  box.innerHTML = `<form id="mfForm" class="card"><h4>Fix mould design · tool design ${tdNo(r.design_rev)} → draft
      ${tdNo(r.next_design_rev)}</h4>
    <p class="note">From Simulation 2 run #${esc(r.run.id)}${r.run.current ? "" : " (made on an older design: run Simulation 2 again to be sure)"}.
      Sizes: Mould &amp; die database → Design rules (fix_…), prices: BOM elements (<b>EXAMPLE</b> until you replace them). Untick what you do
      not want and press <i>Work out again</i>. One approval makes the next tool design revision; Simulation 2 and the later steps then run
      again by themselves. A defect still there afterwards is shown, never fixed again without you.</p>
    ${r.items.length ? `<div class="table-wrap"><table class="cost-table"><thead><tr><th></th><th>Defect</th><th>Where</th><th>Fix</th><th>Why</th></tr></thead>
      <tbody>${r.items.map((i) => `<tr><td><input type="checkbox" name="mf" value="${esc(i.id)}" ${i.ticked ? "checked" : ""} /></td>
        <td><b>${esc(i.label)}</b></td><td>${esc(i.where)}</td><td>${esc(i.fix)}</td><td>${esc(i.why)}</td></tr>`).join("")}</tbody></table></div>
      <p class="dialog-actions"><button type="button" class="btn btn-outline small" id="mfRefresh">Work out again</button></p>`
      : '<p class="status">No mould fix to offer on this Simulation 2.</p>'}
    ${fc.status !== "not run" || fc.needed ? `<p class="${fc.result && !fc.result.ok ? "example-banner" : "note"}">${esc(fc.text || ("FEA of the squeeze pins: " + fc.status))}
      ${fc.error ? " " + esc(fc.error) : ""}</p>` : ""}
    ${fc.needed && fc.status !== "running" ? `<p class="dialog-actions"><button type="button" class="btn btn-outline small" id="mfFea">Check the FEA
      of the squeeze pins</button></p>` : ""}
    ${r.changed ? `<p><b>Tool cost:</b> ${c.tool_before_inr != null ? `₹${fmt(c.tool_before_inr, 0)} → ₹${fmt(c.tool_after_inr, 0)}
        (${sign(c.tool_change_inr)}, ${fmt(c.tool_change_pct, 1)} %)` : esc(c.error || "worked out after the approval")}
        <br/><span class="note">${esc(c.basis || "")}</span></p>
      <label>Note <input name="note" size="40" placeholder="optional" /></label>
      <p class="dialog-actions"><button type="button" class="btn btn-primary small" id="mfApprove" ${fc.needed ? "disabled" : ""}>Approve: make tool design
        ${tdNo(r.next_design_rev)}</button></p>
      <p class="note">Your name and the date are kept with the approval for ever.</p>` : ""}
    <p class="status" id="mfStatus"></p>
    ${r.left.length ? `<h4>Still there after an earlier fix (${r.left.length})</h4><ul>${r.left.map((x) =>
      `<li><b>${esc(x.defect)}</b> ${esc(x.where)} · ${esc(x.fix)} · ${esc(x.why)}${x.part_fix ? partFixButton() : ""}</li>`).join("")}</ul>` : ""}
    ${r.not_mould.length ? `<h4>Not fixed by the mould (${r.not_mould.length})</h4><ul>${r.not_mould.map((x) =>
      `<li><b>${esc(x.what)}</b>: ${esc(x.why)}${x.part_fix ? partFixButton() : ""}</li>`).join("")}</ul>` : ""}
    <div id="mfPartFix"></div>
    ${hist.length ? `<details><summary>Approved mould fixes (${hist.length})</summary><ul>${hist.map((h) =>
      `<li>${esc(h.at)} · ${esc(h.by)} · ${tdNo(h.from_design_rev)} → <b>${tdNo(h.design_rev)}</b> ·
        ${h.fixes.map((x) => esc(x.fix) + " (" + esc(x.label) + ")").join(", ")}</li>`).join("")}</ul></details>` : ""}
    </form>`;
}
// R6 decision 4 (owner 20 Dec 2026): a sink mark / porosity left after a mould fix (and the sharp corners of a bottle) only
// shows the 'Fix part 3D' button - the part change is drafted in its own panel (R4) when you click it
function partFixButton() {
  return ' <button type="button" class="btn btn-primary small" data-pf-open="1">Fix part 3D</button>';
}
function partFixFromMould() {
  if (!$("fixBox")) $("mfPartFix").innerHTML = '<div id="fixBox"></div>';
  return partFixLoad(null);
}
// decision 8 (R5): a ticked squeeze pin needs the FEA of the core insert with its bores; a failing one comes back as a jet cooler
async function mouldFixFea() {
  const pid = part.id, ids = mouldFixTicked();
  $("mfFea").disabled = true;
  status($("mfStatus"), "FEA of the core insert with the squeeze pin bores running…");
  try {
    let j = (await api(`/api/parts/${pid}/mould-fix/fea-check`, { method: "POST", body: JSON.stringify({ ids }) })).job;
    while (j && (j.status === "queued" || j.status === "running")) {
      if ($("mfStatus")) $("mfStatus").textContent = `FEA of the squeeze pins: ${j.text || ""} ${j.pct || 0}%`;
      await new Promise((res) => setTimeout(res, 3000));
      if (part?.id !== pid) return;
      j = await api(`/api/parts/${pid}/sim-jobs/${j.id}`);
    }
    if (j && j.status === "failed") throw new Error(j.error || "the FEA of the squeeze pins stopped");
    mouldFixLoad(ids);
  } catch (err) { if ($("mfStatus")) status($("mfStatus"), err.message, "error"); if ($("mfFea")) $("mfFea").disabled = false; }
}
async function mouldFixApprove() {
  const f = $("mfForm").elements;
  status($("mfStatus"), "Making the next tool design revision and working the tool cost out again…");
  try {
    const r = await api(`/api/parts/${part.id}/mould-fix`, { method: "POST", body: JSON.stringify({ ids: mouldFixTicked(), note: f.note.value }) });
    const a = r.approval;
    $("mfBox").innerHTML = `<p class="status ok">Tool design ${tdNo(a.design_rev)} made with ${a.fixes.length} fix(es)
      (approved by ${esc(a.by)}, ${esc(a.at)}). Simulation 2 and the later steps run again by themselves: see the Revisions tab.</p>`;
  } catch (err) {
    status($("mfStatus"), err.message, "error");
  }
}

// cavities of the mould (stage 46): asked before the first mould design, then the production machine
async function cavitiesFirst() {
  let c = null;
  try { c = await api(`/api/parts/${part.id}/cavities`); } catch { return machineFirst(); }   // a die or no mould: no cavities to ask
  if (!c.asked) return cavitiesForm(true, c);
  return machineFirst();
}

async function cavitiesForm(thenDesign, c = null) {
  const box = $("cvBox");
  window.PartTabs?.toActive(box);           // part page: the question shows in the tab you are on
  try { c = c || await api(`/api/parts/${part.id}/cavities`); } catch (err) { status($("tdStatus"), err.message, "error"); return; }
  box.innerHTML = `<form class="card grid2" id="cvForm"><h4 class="span2">How many cavities will this mould have?</h4>
    <p class="note span2">Recommended by Stage C of the tool cost: <b>${c.recommended ?? "—"}</b> cavit${c.recommended === 1 ? "y" : "ies"}
      (${fmt(c.needed, 2)} needed${c.limited_by ? `, limited by ${esc(c.limited_by)}` : ""}).<br/><span class="note">${esc(c.stage_c_note)}</span></p>
    <label>Cavities per tool <input name="cavities" type="number" min="1" max="256" step="1" value="${c.typed ?? ""}" placeholder="${c.recommended ?? ""}" /></label>
    <p class="note">Empty = take the recommended number (it follows the volume). A typed number is used by the tool cost, the layout, the mould base and the 3D design.</p>
    <div class="span2 dialog-actions"><button type="button" class="btn btn-outline small" id="cvTake">Take the recommended ${c.recommended ?? ""}</button>
      <button type="submit" class="btn btn-primary small">Save cavities${thenDesign ? " and go on" : ""}</button></div><p class="status span2" id="cvStatus"></p></form>`;
  const done = async (cavities) => {
    try {
      status($("cvStatus"), "Saving… (the tool cost is worked out again)");
      await api(`/api/parts/${part.id}/cavities`, { method: "PUT", body: JSON.stringify({ cavities }) });
      box.innerHTML = "";
      if (thenDesign) machineFirst(); else status($("tdStatus"), "Cavities saved: make the tool design again to see them.");
    } catch (err) { status($("cvStatus"), err.message, "error"); }
  };
  $("cvTake").addEventListener("click", () => done(null));
  $("cvForm").addEventListener("submit", (e) => { e.preventDefault(); done(new FormData(e.target).get("cavities") || null); });
}

// the production machine of the tool (stage 33): asked before the first tool design, checked, or recommended
async function machineFirst() {
  let m = null;
  try { m = await api(`/api/parts/${part.id}/machine`); } catch { return toolDesignLoad(); }   // no machine family: design straight away
  if (!m.asked) return machineForm(true, m);
  return toolDesignLoad();
}

async function machineForm(thenDesign, m = null) {
  const box = $("mcBox");
  window.PartTabs?.toActive(box);
  try { m = m || await api(`/api/parts/${part.id}/machine`); } catch (err) { status($("tdStatus"), err.message, "error"); return; }
  const sp = m.spec || {};
  box.innerHTML = `<form class="card grid2" id="mcForm"><h4 class="span2">Which machine will this tool run on in production?</h4>
    <p class="note span2">Type what you know (empty = not checked) or take the size from a machine of Master data → Machines. The tool design is checked
      against it (tool needs / machine has). <b>Skip</b>: the software designs the tool and tells you the machine it needs.</p>
    <label class="span2">From the machine list <select name="machine_id"><option value="">—</option>${m.catalog.map((x) =>
      `<option value="${esc(x.machine_id)}" ${sp.machine_id === x.machine_id ? "selected" : ""}>${esc(x.machine_id)} · ${esc(x.name)} · ${fmt(x.tonnage_t, 0)} t${x.length_mm ? ` · ${fmt(x.length_mm, 0)} × ${fmt(x.width_mm, 0)} mm` : ""}</option>`).join("")}</select></label>
    ${m.fields.map((f) => `<label>${esc(f.label)} <input name="${esc(f.key)}" type="number" step="any" min="0" value="${sp[f.key] ?? ""}" /></label>`).join("")}
    <div class="span2 dialog-actions"><button type="button" class="btn btn-outline small" id="mcSkip">Skip: recommend the machine</button>
      <button type="submit" class="btn btn-primary small">Save machine${thenDesign ? " and design" : ""}</button></div><p class="status span2" id="mcStatus"></p></form>`;
  const done = async (body) => {
    try {
      await api(`/api/parts/${part.id}/machine`, { method: "PUT", body: JSON.stringify(body) });
      box.innerHTML = "";
      if (thenDesign) toolDesignLoad(); else machineCheck();
    } catch (err) { status($("mcStatus"), err.message, "error"); }
  };
  $("mcSkip").addEventListener("click", () => done({ spec: null, skipped: true }));
  $("mcForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const spec = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => v !== ""));
    done({ spec: Object.keys(spec).length ? spec : null, skipped: !Object.keys(spec).length });
  });
}

async function machineCheck() {
  const box = $("mcBox");
  if (!box) return;
  $("tdOut")?.before(box);                  // its place is above the tool design, not on the page that happens to be open
  try {
    const r = await api(`/api/parts/${part.id}/machine-check`);
    const lab = Object.fromEntries(r.fields.map((f) => [f.key, f.label]));
    box.innerHTML = `<div class="card"><h4>Production machine</h4><p>${esc(r.note)}</p>
      ${r.check.length ? `<div class="table-wrap"><table class="cost-table"><thead><tr><th>Tool</th><th>Check</th><th>Tool needs</th><th>Machine has</th><th></th></tr></thead><tbody>
        ${r.check.map((c) => `<tr><td>${esc(c.tool)}</td><td>${esc(c.what)}</td><td>${esc(c.needs)}</td><td>${esc(c.has)}</td>
          <td>${c.ok ? '<span class="badge status">ok</span>' : `<span class="badge missing">no</span> ${esc(c.advice)}`}</td></tr>`).join("")}</tbody></table></div>` : ""}
      <details ${r.spec ? "" : "open"}><summary>Machine the tool needs (recommended, EXAMPLE margins: Design rules rec_…)</summary><ul>
        ${Object.entries(r.recommended.values).map(([k, v]) => `<li>${esc(lab[k] || k)}: <b>${fmt(v, 0)}</b></li>`).join("")}</ul>
        <p class="note">${r.recommended.nearest ? `Nearest in Master data → Machines: <b>${esc(r.recommended.nearest.machine_id)}</b> · ${esc(r.recommended.nearest.name)}` : "No machine of the list takes it."}</p></details></div>`;
  } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; }
}

// detailed tool design: every die stage / the mould in 3D with drawings (stage 27)
// forged parts (stage 71b): fill check of the preform against the finisher die
async function forgingFillLoad() {
  const out = $("fgFillOut");
  out.innerHTML = '<p class="note">Checking the fill… (a few seconds)</p>';
  try {
    const r = await api(`/api/parts/${part.id}/forging/fill`);
    const lab = { ok: "fills", watch: "little reserve", underfill: "under-fill risk", lap: "lap / fold risk" };
    out.innerHTML = `<p class="${r.ok ? "note" : "warn"}"><b>${esc(r.summary)}</b> · ${fmt(r.fill_pct, 1)} % filled ·
        preform ${esc(r.preform.name)} ${esc(r.preform.size)} brings ${fmt(r.brings_cm3, 1)} cm³ for ${fmt(r.needs_cm3, 1)} cm³
        (forging + flash)${r.is_example ? ' · <span class="badge badge-example">EXAMPLE rules</span>' : ""}</p>
      <img src="/api/parts/${part.id}/forging/fill.png?t=${Date.now()}" alt="Forging coloured by fill" style="display:block;max-width:560px;width:100%;border:1px solid #e3e6ea" />
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Slice</th><th>From–to (mm)</th><th class="num">Needs cm³</th>
        <th class="num">Brings cm³</th><th class="num">Filled %</th><th>Result</th></tr></thead><tbody>
        ${r.rows.map((x) => `<tr><td>${x.slice}</td><td>${fmt(x.from_mm, 1)} – ${fmt(x.to_mm, 1)}</td><td class="num">${fmt(x.needs_cm3, 2)}</td>
          <td class="num">${fmt(x.brings_cm3, 2)}</td><td class="num">${fmt(x.fill_pct, 1)}</td>
          <td>${x.status === "ok" ? lab.ok : `<b>${lab[x.status]}</b>`}</td></tr>`).join("")}</tbody></table></div>
      <p class="note">Volume-distribution check (Design rules: fill_slices, flow_reach_mm, underfill_pct, lap_ratio), not a finite-element flow simulation.</p>`;
  } catch (err) {
    out.innerHTML = `<p class="status error">${esc(err.message)}</p>`;
  }
}

// stage 77m: the Tool design and FEA tabs show the kept design at once (kept until the part's data changes or you press
// "Make the tool design" again); a design not kept yet is made in its own process while the tab says "Working… N min",
// a problem shows its reason with Try again - never a line that waits for ever, never only the FEA intro text
let tdFresh = false;
const TD_BOXES = ["pdBox", "feBox", "ddBox", "rvBox"];
function tdBoxes(html) {
  // the boxes of an earlier design were moved into their tabs: removed first, so no box is there twice
  for (const id of TD_BOXES) document.querySelectorAll(`#${id}`).forEach((el) => el.remove());
  document.querySelectorAll("#tdDies").forEach((el) => el.remove());
  $("tdOut").innerHTML = html;
  window.PartTabs?.layout(false);
  // the dies do not match the rules of today: said first on the tab
  document.querySelectorAll("#tdDies").forEach((el) => el.closest(".pp-pane")?.prepend(el));
}
function tdWorkingHtml(r) {
  const mins = Math.floor((r.seconds || 0) / 60);
  const text = r.by_pack
    ? `Working… output pack ${esc(r.by_pack)} is making the tool design. This tab fills in by itself when it is ready.`
    : `Working… designing the tool(s) in 3D${mins >= 1 ? ` (${mins} min so far)` : ""}. A large tool takes some minutes, only the first time:
       after that the design is kept. You can use the other pages meanwhile.`;
  const wait = r.by_pack ? `data-wait-pct="${Number(r.pct) || 0}"` : `data-wait-s="${Number(r.seconds) || 0}"`;       // the bar: wait-progress.js
  return `<p class="status" data-td-wait ${wait}>${text}</p>
    <div id="feBox" class="card" data-tab="fea"><h4>Strength check (FEA)</h4><p class="status" data-fea-wait ${wait}>${text}</p>
      <p class="note">The strength check needs the tool design; its table shows here by itself when the design is ready.</p></div>`;
}
function tdProblemHtml(msg) {
  const again = '<button type="button" class="btn btn-outline small" data-td-again="1">Try again</button>';
  return `<p class="status error">Could not make the tool design: ${esc(msg)}</p><p>${again}</p>
    <div id="feBox" class="card" data-tab="fea"><h4>Strength check (FEA)</h4>
      <p class="status error">The strength check needs the tool design, and it could not be made: ${esc(msg)}</p><p>${again}</p></div>`;
}

// the part page opens the Tool design / FEA tab: a kept design shows at once (owner, 22 Dec 2026: "after I open the
// software again I must click Run"); only a part without one asks the cavities and the machine first, as the button does
window.PartTools = {
  async reopen(id) { await openPart(id); },              // the costs changed: the part is drawn again
  // a button of the tab changed the design (separate inserts used / taken out): it is made again at once, nothing is asked
  makeDesign() { return toolDesignLoad("again"); },
  async openDesign() {
    let kept = null;
    try { kept = (await api(`/api/parts/${part.id}/tool-design/kept`)).kept; } catch { kept = null; }
    return kept ? toolDesignLoad() : cavitiesFirst();
  },
  // the tab is opened again: a design changed meanwhile (FEA correction, mould fix, another window) is loaded, an unchanged
  // one stays as it is (owner, 25 Dec 2026: "FEA passed, the cost is updated, but I cannot see the updated tool design")
  async refreshDesign() {
    const out = $("tdOut"), pid = part?.id;
    if (!out?.querySelector("[data-td-tool]") || !out.dataset.state) return;      // nothing shown yet, or being made
    let now;
    try { now = (await api(`/api/parts/${pid}/tool-design/kept`)).state; } catch { return; }
    if (part?.id === pid && $("tdOut") === out && now && out.dataset.state && now !== out.dataset.state) return toolDesignLoad();
  },
};

async function toolDesignLoad(mode) {
  const out = $("tdOut");
  if (!out) return;
  const pid = part.id, fresh = tdFresh && mode !== "poll";
  tdFresh = false;
  const q = new URLSearchParams({ wait: "0" });
  if (fresh) q.set("fresh", "1");
  if (mode === "again") q.set("again", "1");
  if (mode !== "poll") {
    status($("tdStatus"), fresh ? "Making the tool design again…" : "Getting the tool design…");
    if (mode === "again" || fresh) tdBoxes(tdWorkingHtml({}));
    delete out.dataset.state;
  }
  let r;
  try {
    r = await api(`/api/parts/${pid}/tool-design?${q}`);
  } catch (err) {
    if (part?.id !== pid || $("tdOut") !== out) return;
    status($("tdStatus"), "");
    return tdBoxes(tdProblemHtml(err.message || "no answer from the app"));
  }
  if (part?.id !== pid || $("tdOut") !== out) return;             // another part was opened meanwhile
  if (r.failed) {
    status($("tdStatus"), "");
    return tdBoxes(tdProblemHtml(r.failed));
  }
  if (r.working) {
    status($("tdStatus"), "");
    tdBoxes(tdWorkingHtml(r));
    setTimeout(() => { if (part?.id === pid && $("tdOut") === out) toolDesignLoad("poll"); }, 3000);
    return;
  }
  try {
    status($("tdStatus"), "");
    const kept = r.kept ? `<p class="note" data-td-kept>Kept tool design, made ${esc(r.kept.at)}${r.kept.older_software ? " with the earlier software version" : ""}.
      It is used until the part's data changes; press <b>Make the tool design</b> for a fresh one.</p>` : "";
    const revNo = tdNo;
    const changed = (r.changes || []).map((h) => `<li><b>${revNo(h.rev)}</b>${h.by ? ` · ${esc(h.by)}` : ""}${h.what.length ? ` · ${h.what.map(esc).join("; ")}` : ""}</li>`).join("");
    const revLine = `<p data-td-rev="${r.design_rev || 0}"><b>Tool design ${revNo(r.design_rev)}</b>${changed ? " · corrections in this design:" : ""}</p>${changed ? `<ul class="note" data-td-changes>${changed}</ul>` : ""}`;
    tdBoxes((r.dies_note ? `<p class="dies-note" id="tdDies" role="status">${esc(r.dies_note)}</p>` : "") + revLine + kept + r.tools.map((t) => {
      const q = r.tools.length > 1 || t.key !== "mould" ? `?die=${encodeURIComponent(t.key)}` : "";
      return `<div class="card" data-td-tool><h4>Tool ${t.stage}: ${esc(t.name)}</h4>
        <img loading="lazy" src="/api/parts/${part.id}/tool-design.png${q ? `${q}&` : "?"}t=${encodeURIComponent(r.state || "")}" alt="${esc(t.name)} in 3D" style="display:block;max-width:560px;width:100%;margin:6px 0;border:1px solid #e3e6ea" />
        <p class="note">${esc(t.die_set)} · shut / mould height ${fmt(t.shut_height, 1)} mm${t.rules_are_examples ? " · <b>uses EXAMPLE design rules</b>" : ""}</p>
        ${t.notes.some((n) => n.startsWith("Designer review needed")) ? `<div class="status error" data-td-review><b>Designer review needed</b> (design self-check):<br/>${t.notes.filter((n) => n.startsWith("Designer review needed")).map((n) => `<span class="badge missing">REVIEW</span> ${esc(n.replace("Designer review needed: ", ""))}`).join("<br/>")}</div>` : ""}
        ${t.shrinkage ? `<p data-td-shrink><b>Shrinkage used: ${esc(t.shrinkage.label)}</b></p>${t.shrinkage.message ? `<p class="cl-warn" data-td-shrink-msg>${esc(t.shrinkage.message)}</p>` : ""}` : ""}
        <p class="note">${t.notes.filter((n) => !n.startsWith("Designer review needed")).map(esc).join("<br/>")}</p>
        ${t.internals ? `<p class="note"><b>Internals:</b> ejector pins ${t.internals.pins_placed} placed of ${t.internals.pins_wanted} wanted ·
          cooling lines ${t.internals.cool_placed} of ${t.internals.cool_wanted} · screws ${t.internals.screws} · dowels ${t.internals.dowels}
          ${t.internals.pins_placed < t.internals.pins_wanted || t.internals.cool_placed < t.internals.cool_wanted ? ' <span class="badge missing">check in the review</span>' : ""}</p>` : ""}
        ${mouldSystemsHtml(t)}
        <p class="downloads"><a class="btn btn-outline small" href="/api/parts/${part.id}/tool-design.html${q}" target="_blank">🧊 Open 3D viewer</a> ·
          <a class="link" href="/api/parts/${part.id}/tool-design.stl${q}">⬇ Assembly STL</a> ·
          <a class="link" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(`/api/parts/${part.id}/tool-design.stl${q}`)}&type=stl&name=${encodeURIComponent(`${part.part_code} tool assembly`)}">🧊 View assembly STL</a> ·
          <a class="link" href="/api/parts/${part.id}/tool-design.step${q}">⬇ Assembly 3D (STEP)</a> ·
          <a class="link dl-wait" href="/api/parts/${part.id}/tool-design.pdf${q}">⬇ Drawing set (PDF)</a> ·
          <a class="btn btn-primary small dl-wait" href="/api/parts/${part.id}/tool-design.zip${q}">⬇ Release pack (3D + PDF + DXF + BOM)</a>
          <span class="note dl-status"></span></p>
        <div class="table-wrap"><table class="cost-table"><thead><tr><th>Item</th><th>Qty</th><th>Part</th><th>Material</th>
          <th>Hardness</th><th>Make / standard part</th><th>Size (mm)</th></tr></thead><tbody>
          ${t.components.map((c) => `<tr><td>${esc(c.no)}</td><td class="num">${c.qty}</td><td>${esc(c.name)}</td><td>${esc(c.material || "—")}</td>
            <td>${esc(c.hardness || "—")}</td><td>${esc(c.std || "—")}</td><td>${c.size.map((v) => fmt(v, 1)).join(" × ")}</td></tr>`).join("")}
          </tbody></table></div></div>`;
    }).join("") + (r.tools.length > 1 ? `<p class="downloads"><a class="btn btn-primary dl-wait" href="/api/parts/${part.id}/tool-design.zip">⬇ Release pack of all ${r.tools.length} tools</a>
        <span class="note dl-status"></span></p>` : "")
      + `<div id="pdBox" class="card" data-tab="tool"></div><div id="feBox" class="card" data-tab="fea">${feaWaitHtml()}</div><div id="ddBox" class="card"></div><div id="rvBox" class="card"></div>`);
    out.dataset.state = r.state || "";
    // once every block of the panel has loaded, the server makes the drawing set and the release pack in the
    // background, so they are ready when clicked (it never slows the panel itself)
    const partId = part.id;
    Promise.allSettled([productionDataLoad(), feaLoad(), drawingDataLoad(), toolReviewLoad(), machineCheck()])
      .then(() => { if (part && part.id === partId) fetch(`/api/parts/${partId}/tool-design/prepare`).catch(() => {}); });
  } catch (err) {
    status($("tdStatus"), "");
    tdBoxes(tdProblemHtml(err.message || "the page could not show it"));
  }
}

// Drawing set / release pack: downloaded with a running "Preparing …" note instead of a page that seems to do nothing
document.addEventListener("click", async (e) => {
  const a = e.target.closest("a.dl-wait");
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  if (a.dataset.busy) return;
  const note = a.closest("p").querySelector(".dl-status");
  const what = a.textContent.replace("⬇", "").trim();
  const t0 = Date.now();
  const tick = () => { note.textContent = `Preparing ${what} … ${Math.round((Date.now() - t0) / 1000)} s`; };
  a.dataset.busy = "1";
  tick();
  const timer = setInterval(tick, 1000);
  try {
    const res = await fetch(a.href);
    if (!res.ok) {
      let msg = res.statusText;
      try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* not JSON */ }
      throw new Error(msg);
    }
    const name = ((res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/) || [])[1] || a.href.split("/").pop();
    const url = URL.createObjectURL(await res.blob());
    const save = document.createElement("a");
    save.href = url;
    save.download = name;
    document.body.appendChild(save);
    save.click();
    save.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    note.textContent = `${what}: ready (${Math.round((Date.now() - t0) / 1000)} s)`;
  } catch (err) {
    note.textContent = `${what}: ${err.message}`;
  } finally {
    clearInterval(timer);
    delete a.dataset.busy;
  }
});

// Mould systems (stage 46): gate, runner, overflow, ejection and cooling worked out by the master-data formulas; type over a value
const SYSTEM_TITLES = { gate: "Gate and runner", overflow: "Overflows", ejection: "Ejection", cooling: "Cooling (water)" };
function mouldSystemsHtml(t) {
  const sy = t.systems;
  if (!sy || !sy.rows.length) return "";
  const groups = Object.keys(SYSTEM_TITLES).filter((k) => sy.rows.some((r) => r.system === k) || sy.checks.some((c) => c.system === k));
  const inputs = (r) => Object.entries(r.inputs).map(([k, v]) => `${esc(k)} = ${fmt(v, 3)}`).join(", ");
  return `<details class="card" open><summary><b>Mould systems</b> · gate, overflow, ejection, cooling worked out by formulas
      ${sy.is_example ? '<span class="badge example">EXAMPLE</span>' : ""}</summary>
    <p class="note">Formulas: Master data → Mould &amp; die database → <b>Mould systems</b> (sizes they use: Design rules). Type a value to use your own;
      empty = back to the formula. The 3D design, drawings and review use these values.</p>
    <form class="msForm" data-tool="${esc(t.key)}">${groups.map((g) => `<h5>${SYSTEM_TITLES[g]}</h5>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Value</th><th class="num">Result</th><th>Unit</th><th>Your value</th>
        <th>Formula and inputs</th><th>Source</th></tr></thead><tbody>
        ${sy.rows.filter((r) => r.system === g).map((r) => `<tr><td>${esc(r.label)}${r.is_example ? ' <span class="badge example">EX</span>' : ""}</td>
          <td class="num"><b>${r.value == null ? "—" : fmt(r.value, r.value < 10 ? 2 : 1)}</b></td><td>${esc(r.unit)}</td>
          <td><input name="${esc(r.name)}" type="number" step="any" min="0" style="width:90px" value="${r.source === "typed by you" ? r.value : ""}" /></td>
          <td class="note"><code>${esc(r.formula)}</code><br/>${inputs(r)}${r.why ? `<br/><i>${esc(r.why)}</i>` : ""}</td>
          <td class="note">${r.source.startsWith("formula") ? "formula" : `<b>${esc(r.source)}</b>`}</td></tr>`).join("")}
        ${sy.checks.filter((c) => c.system === g).map((c) => `<tr><td colspan="6">${c.ok === true ? '<span class="badge status">ok</span>'
          : c.ok === false ? '<span class="badge missing">check</span>' : '<span class="badge">not checked</span>'} <code>${esc(c.formula)}</code>
          ${c.message ? ` ${esc(c.message)}` : ""}</td></tr>`).join("")}</tbody></table></div>`).join("")}
      ${t.gates && t.gates.length ? `<p class="note">Gates placed: ${t.gates.length} (${esc([...new Set(t.gates.map((g) => g.kind))].join(", "))}).</p>` : ""}
      <div class="dialog-actions"><button type="submit" class="btn btn-primary small">Save my values and design again</button></div>
      <p class="status msStatus"></p></form></details>`;
}

document.addEventListener("submit", async (e) => {
  if (!e.target.classList || !e.target.classList.contains("msForm")) return;
  e.preventDefault();
  const values = Object.fromEntries([...new FormData(e.target)].map(([k, v]) => [k, v === "" ? null : v]));
  const st = e.target.querySelector(".msStatus");
  try {
    status(st, "Saving and designing again…");
    await api(`/api/parts/${part.id}/mould-systems`, { method: "PUT", body: JSON.stringify({ values }) });
    toolDesignLoad();
  } catch (err) { status(st, err.message, "error"); }
});

// supplier production data: stock, weight, operations and cost share per tool part (stage 45)
async function productionDataLoad() {
  const box = $("pdBox");
  if (!box) return;
  let r;
  try { r = await api(`/api/parts/${part.id}/production-data`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  const inr = (v) => `₹ ${fmt(v, 0)}`;
  box.innerHTML = `<h4>Production data for suppliers (steel purchase and toolmaker quotes)</h4>
    ${r.tool_cost_example || r.tools.some((t) => t.is_example) ? '<p><span class="badge example">EXAMPLE</span> <span class="note">tool cost rates or stock rules are still EXAMPLE values</span></p>' : ""}
    <p class="note">Stock = finished size + 2 × allowance, rounded up (Mould &amp; die database → Design rules: <code>stock_allowance_mm</code>, <code>stock_round_mm</code>).
      Cost = the tool cost split: steel lines to their parts, the mould base / die set to the plates, the groups in <code>production_cost_groups</code> over all made parts,
      both by stock weight. Parts + standard parts + tool level = the tool cost.</p>
    <p class="downloads"><a class="btn btn-primary small" href="/api/parts/${part.id}/production-data.xlsx">⬇ Production data (Excel)</a></p>
    ${r.tools.map((t) => `<p><b>Tool ${t.stage}: ${esc(t.name)}</b> · steel ${fmt(t.steel_kg, 1)} kg${t.no_density.length ? ` · <span class="badge missing">no density for ${esc(t.no_density.join(", "))}</span>` : ""}</p>
      <div class="table-wrap" style="max-height:none"><table class="cost-table"><thead><tr><th>Item</th><th>Part</th><th>Qty</th><th>Material · hardness</th>
        <th>Finished (mm)</th><th>Stock (mm)</th><th>kg</th><th>Operations</th><th>Steel</th><th>Machining</th><th>Total</th><th>3D</th></tr></thead><tbody>
        ${t.parts.map((p) => `<tr><td>${esc(p.item)}</td><td>${esc(p.name)}</td><td class="num">${p.qty}</td><td>${esc(p.material)} · ${esc(p.hardness)}</td>
          <td>${p.finished_mm.map((v) => fmt(v, 1)).join(" × ")}</td><td>${p.stock_mm.map((v) => fmt(v, 0)).join(" × ")}</td><td class="num">${p.kg_total == null ? "—" : fmt(p.kg_total, 2)}</td>
          <td><details><summary>${p.operations.length} operations</summary><ol>${p.operations.map((o) => `<li>${esc(o)}</li>`).join("")}</ol></details></td>
          <td class="num">${inr(p.steel_inr)}</td><td class="num">${inr(p.process_inr)}</td><td class="num"><b>${inr(p.total_inr)}</b></td>
          <td>${["step", "stl", "png"].map((k) => `<a class="link" href="/api/parts/${part.id}/tool-design/parts/${encodeURIComponent(p.item)}.${k}?die=${encodeURIComponent(t.key)}"${k === "png" ? ' target="_blank"' : ""}>${k === "png" ? "picture" : k.toUpperCase()}</a>`).join(" · ")}</td></tr>`).join("")}
        <tr class="subtotal"><td></td><td colspan="9">Made parts</td><td class="num">${inr(t.sums.parts_inr)}</td><td></td></tr>
        ${t.standard.map((x) => `<tr><td></td><td colspan="9">Standard / bought-out: ${esc(x.element)}</td><td class="num">${inr(x.inr)}</td><td></td></tr>`).join("")}
        ${t.tool_level.map((x) => `<tr><td></td><td colspan="9">Tool level: ${esc(x.element)}</td><td class="num">${inr(x.inr)}</td><td></td></tr>`).join("")}
        <tr class="subtotal"><td></td><td colspan="9">Tool cost</td><td class="num"><b>${inr(t.sums.tool_cost_inr)}</b></td><td></td></tr>
      </tbody></table></div>`).join("")}`;
}

// Owner, 2 Jan 2027 (Rear Cover run): "FEA shows a live sign that it's still working". The B plate took 18 minutes and the page stood at
// 33 % for 10 of them with nothing moving: one line's solver gives no percent while it works. Now a clock counts the time on the
// present line and in all, every second, and a dot pulses, so a working check never looks stuck.
const mmss = (s) => (s >= 60 ? `${Math.floor(s / 60)} min ${String(Math.floor(s % 60)).padStart(2, "0")} s` : `${Math.floor(s)} s`);
function feaAlive(onLine, total) {
  return `<i class="fea-dot" aria-hidden="true"></i> still working: ${mmss(onLine)} on this line · ${mmss(total)} in all. A large part can take 10-20 minutes on one line.`;
}
setInterval(() => document.querySelectorAll("[data-fea-alive]").forEach((el) => {
  el.innerHTML = feaAlive((Date.now() - Number(el.dataset.since)) / 1000, (Date.now() - Number(el.dataset.total)) / 1000);
}), 1000);

// structural check (FEA) of the load-carrying tool parts with Gmsh + CalculiX (stage 45)
// stage 77l: the FEA tab is never an empty card - "working" text first, then the result or the reason it failed (with Try again)
function feaWaitHtml(started) {
  const mins = started ? Math.floor((Date.now() - started) / 60000) : 0;
  return `<h4>Strength check (FEA)</h4>
    <p class="status" data-fea-wait>Working… getting the tool design ready for the strength check${mins >= 1 ? ` (${mins} min so far)` : ""}.</p>
    <p class="note">The table fills in here by itself when it is ready. You can use the other tabs meanwhile.</p>`;
}

async function feaLoad(again) {
  const box = $("feBox");
  if (!box) return;
  const pid = part.id, started = Date.now();
  if (!again) box.innerHTML = feaWaitHtml(started);     // a refresh while a check runs keeps the table in view
  const tick = setInterval(() => {
    if ($("feBox") !== box || !box.querySelector("[data-fea-wait]")) return clearInterval(tick);
    box.innerHTML = feaWaitHtml(started);
  }, 30000);
  let r;
  try { r = await api(`/api/parts/${pid}/fea`); } catch (err) {
    clearInterval(tick);
    if ($("feBox") !== box) return;
    box.innerHTML = `<h4>Strength check (FEA)</h4><p class="status error">Could not load the strength check: ${esc(err.message || "no answer from the app")}</p>
      <p><button type="button" class="btn btn-outline small" id="feRetry">Try again</button></p>`;
    $("feRetry")?.addEventListener("click", () => feaLoad());
    return;
  }
  clearInterval(tick);
  if ($("feBox") !== box || part?.id !== pid) return;      // another part was opened meanwhile
  $("feStored")?.remove();                                 // the present table replaces the stored result
  const pr = r.programs, lj = r.last_job;
  // stage 77l: a check running now (also one an output pack started) or the reason the last one stopped
  // the lines still to be checked, and the decision of each failed line (owner, 25 Dec 2026)
  const all = r.tools.flatMap((t) => t.parts), running = !!lj && ["queued", "running"].includes(lj.status);
  const isOpen = (p) => !p.run || p.out_of_date || (p.run.failed && p.decision?.decision !== "risk");
  const isBad = (p) => p.run && !p.out_of_date && (p.run.failed || !p.run.ok);
  const open = all.filter(isOpen).length, bad = all.filter(isBad), some = open > 0 && open < all.length;
  const stoppedLine = lj?.status === "stopped" && open ? `<p class="status" data-fea-stopped>${esc(lj.text || "Stopped")}. ${all.length - open} of ${all.length} lines are checked and kept; <b>Start again</b> checks the other ${open}.</p>` : "";
  const runText = stoppedLine ? `Start again · ${open} of ${all.length} lines` : some ? `Run strength check · ${open} of ${all.length} lines` : open ? "Run strength check" : "Run strength check again · all lines";
  const jobLine = !lj || lj.status === "stopped" ? stoppedLine : lj.status === "failed"
    ? `<p class="status error" data-fea-stopped>The last strength check stopped${lj.source && lj.source !== "job" ? ` (${esc(lj.source)})` : ""}: ${esc(lj.error || "no reason given")}</p>`
    : `<p class="status" data-fea-running data-wait-pct="${Number(lj.pct) || 0}">Strength check running${lj.text ? ` · ${esc(lj.text)}` : ""}. Each line is stored as soon as it is finished.
      <span class="fea-alive" data-fea-alive data-since="${Date.now() - 1000 * (Number(lj.moved_s) || 0)}" data-total="${Date.now() - 1000 * (Number(lj.elapsed_s) || 0)}">${feaAlive(Number(lj.moved_s) || 0, Number(lj.elapsed_s) || 0)}</span>
      ${lj.id ? `<button type="button" class="btn btn-outline small" data-job-stop="${esc(lj.id)}">Stop</button>` : ""}</p>`;
  // owner, 2 Jan 2027 (rule 2): with the step boxes the load goes to box 1, the run stays in box 2, the tables go to box 3 and the
  // decision is the table of box 4 (step-boxes.js); without them the page is as before
  const boxed = !!window.StepBoxes;
  const loadRows = r.tools.flatMap((t) => t.parts.map((p) => [t.name, p.item, p.name, p.run && !p.run.failed ? `${fmt(p.run.force_n / 1000, 1)} kN` : "", p.run?.load_source || "", p.run?.support || ""]));
  box.innerHTML = `<div data-fe-part="load"><h4>Strength check (FEA) of the load-carrying parts</h4>
    <p class="note">Real FEA: Gmsh meshes each part, CalculiX solves it. Load: press tools - the press force on the part's outline; moulds - the melt load (Simulation 2 clamp × <code>fea_melt_load_factor</code>) on the outline and the rest of the machine force over the B plate's parting face; limits, steel data,
      mesh size and the parts checked are in Mould &amp; die database → Design rules (<code>fea_*</code>)${r.tools.some((t) => t.is_example) ? ' <span class="badge example">EXAMPLE</span>' : ""}.</p>
    ${boxed && loadRows.length ? `<div class="table-wrap"><table class="cost-table" data-nofilter data-fe-load><thead><tr><th>Tool</th><th>Item</th><th>Part to check</th><th>Load</th><th>From</th><th>Support</th></tr></thead><tbody>
      ${loadRows.map((x) => `<tr>${x.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : ""}</div>${jobLine}
    ${pr.available ? `<p><button type="button" class="btn btn-primary small" id="feRun" ${running ? "disabled" : ""}>${runText} · tool design ${tdNo(r.design_rev)}</button>
        ${some && !running ? '<button type="button" class="btn btn-outline small" id="feRunAll">Check all lines again</button>' : ""}</p><div id="feJob"></div>`
      : `<p><span class="badge missing">Not available</span> <span class="note">${esc(pr.message)}</span></p>`}
    ${bad.length && !running && !boxed ? feaDecideBar(r, bad) : ""}
    <div data-fe-part="result">${r.tools.map((t) => `<p><b>${esc(t.name)}</b> · limits: deflection ≤ ${fmt(t.rules.fea_max_deflection_mm, 3)} mm, von Mises ≤ the allowed stress of each part's steel (Tool materials; ${fmt(t.rules.fea_allow_stress_mpa, 0)} MPa when its steel has none)</p>
      <div class="table-wrap" style="max-height:none"><table class="cost-table"><thead><tr><th>Item</th><th>Part</th><th>Load</th><th>Support</th><th>Deflection (mm)</th><th>Von Mises (MPa)</th><th>Result</th><th>Decision</th><th>Picture</th></tr></thead><tbody>
      ${t.parts.map((p) => { const x = p.run, decide = `<td>${feaDecision(p, isBad(p), running, boxed)}</td>`; return `<tr><td>${esc(p.item)}</td><td>${esc(p.name)}</td>
        ${x && x.failed ? `<td>${fmt(x.force_n / 1000, 1)} kN<br/><span class="note">${esc(x.load_source || "")}</span></td><td>${esc(x.support || "")}</td>
          <td colspan="2">${x.not_split ? `<span class="note" data-fea-not-split><b>${esc(x.error)}</b></span>` : `<span class="status error">Could not be checked: ${esc(x.error || "no reason given")}</span>`}</td>
          <td><span class="badge missing">NOT CHECKED</span><br/><span class="note">${esc(x.by)} · ${esc((x.at || "").replace("T", " "))}</span></td>${decide}<td></td>`
        : x ? `<td>${fmt(x.force_n / 1000, 1)} kN<br/><span class="note">${esc(x.load_source || "")}</span></td><td>${esc(x.support)}</td>
          <td class="num">${fmt(x.max_deflection_mm, 4)}${x.deflection_is && x.deflection_is !== "largest movement" ? `<br/><span class="note" data-fea-bending>bending only; the loaded face moves ${fmt(x.total_movement_mm, 4)} mm in all (even squeeze)</span>` : ""}</td><td class="num">${fmt(x.max_von_mises_mpa, 1)}${x.limit_stress_mpa ? `<br/><span class="note" data-fea-steel>limit ${fmt(x.limit_stress_mpa, 0)} MPa${x.steel ? ` · steel ${esc(x.steel)}` : ""}</span>` : ""}</td>
          <td>${x.ok ? '<span class="badge status">OK</span>' : '<span class="badge missing">OVER LIMIT</span>'}${p.out_of_date ? ` <span class="badge edited" data-fea-old>OUT OF DATE</span><br/><span class="note">checked on tool design ${tdNo(x.checked_on ?? x.design_rev)}: run the check again</span>` : ""}<br/><span class="note">${!p.out_of_date && (x.checked_on ?? x.design_rev) !== x.design_rev
            ? `<span data-fea-kept>result of tool design ${tdNo(x.checked_on)}, this part did not change</span>` : `tool design ${tdNo(x.checked_on ?? x.design_rev)}`} · ${esc(x.by)} · ${esc((x.at || "").replace("T", " "))}${x.seconds ? ` · ${fmt(x.seconds, 0)} s` : ""}</span></td>${decide}
          <td><a class="link" href="/api/parts/${part.id}/fea/${x.id}.png" target="_blank">picture</a></td>`
          : `<td colspan="7"><span class="note">not checked on this revision</span></td>`}</tr>`; }).join("")}
      </tbody></table></div>${t.parts.some((p) => p.run?.mesh_note) ? `<ul class="note" data-fea-mesh>${t.parts.filter((p) => p.run?.mesh_note).map((p) =>
        `<li><b>${esc(p.item)} ${esc(p.name)}</b>: ${esc(p.run.mesh_note)}</li>`).join("")}</ul>` : ""}`).join("")}</div>
    ${r.fix_offered && !running ? `<div class="card" id="feFix" data-fea-fix><b>Strength check failed - choose the next step</b>
      <p class="note">A ${r.tools.some((t) => t.parts.some((p) => /^B plate/.test(p.name) && p.run && !p.run.ok)) ? "B plate" : r.tools.some((t) => t.parts.some((p) => /insert/i.test(p.name) && p.run && !p.run.ok)) ? "mould insert" : "bottom shoe"} is over a limit on tool design ${tdNo(r.design_rev)}. The limits stay as they are: the tool design is corrected.</p>
      <p><button type="button" class="btn btn-primary small" id="feFupShow" data-fea-fix-until-pass>Fix until pass…</button>
        <button type="button" class="btn btn-outline small" id="feFixShow" data-chosen="${r.to_correct || 0}">${r.to_correct ? `Correct the ${r.to_correct} line(s) marked Do correction` : "One correction only"} → tool design ${tdNo((r.design_rev || 0) + 1)}</button></p>
      <div id="feFupOut"></div><div id="feFixOut"></div></div>` : ""}
    ${!r.fix_offered && r.undecided === 0 && bad.length && !open && bad.every((p) => p.decision?.decision === "risk") ? '<p class="status" data-fea-all-risk>Every failed line goes with risk.</p>' : ""}
    <div id="feOther"></div>
    <div id="feFupLast"></div>
    ${(r.corrections || []).length ? `<details class="card"><summary><b>Tool design revisions</b> · ${r.corrections.length} correction(s) after the strength check</summary>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Tool design</th><th>Die</th><th>Before</th><th>After</th><th>Why</th><th>By</th></tr></thead><tbody>
      ${r.corrections.map((h) => h.dies.map((x) => `<tr><td>${tdNo(h.rev)}</td><td>${esc(x.name)}</td>
        <td>${x.before.shoe_mm != null ? `shoe ${fmt(x.before.shoe_mm, 0)} mm, ` : ""}${esc(x.before.support || "")}: ${fmt(x.before.deflection_mm, 3)} mm, ${fmt(x.before.stress_mpa, 0)} MPa</td>
        <td>${x.after.base ? `mould base ${esc(x.after.base)}, B plate ${fmt(x.after.b_plate_mm, 0)} mm` : x.after.b_plate_mm != null ? `B plate ${fmt(x.after.b_plate_mm, 0)} mm (thicker), ${esc(x.after.pillars)} pillars` : x.after.pillars != null ? `${esc(x.after.pillars)} support pillars Ø${fmt(x.after.pillar_d_mm, 0)} in ${esc(x.after.rows)} row(s), span ${fmt(x.after.span_mm, 0)} mm` : `shoe ${fmt(x.after.shoe_mm, 0)} mm on ${esc(x.after.parallels)} parallels, span ${fmt(x.after.span_mm, 0)} mm`}</td>
        <td class="note">${esc(x.why)}</td><td>${esc(h.by)}${h.note ? `<br/><span class="note">${esc(h.note)}</span>` : ""}</td></tr>`).join("")).join("")}
      </tbody></table></div></details>` : ""}`;
  // the FEA is decided, but another failed check may still block the outputs (owner, 30 Dec 2026: "I decided, still output not completed")
  if (bad.length && r.undecided === 0) api(`/api/parts/${pid}/gate`).then((g) => {
    if (part?.id !== pid || !$("feOther")) return;
    const other = g.blocked.filter((b) => b.step !== "fea").map((b) => `${b.label}${b.rev != null ? ` Rev.${String(b.rev).padStart(2, "0")}` : ""}`);
    $("feOther").innerHTML = other.length ? window.RevTab?.banner({ blocked: g.blocked, warnings: [], message: `Your FEA decision is saved. The cost files and the output pack still wait for: ${other.join(" and ")}. Choose Fix or Go with risk there.` }) || ""
      : g.blocked.length || open ? "" : '<p class="status">Tool BOM, cost and output are open.</p>';
  }).catch(() => {});
  $("feFixShow")?.addEventListener("click", () => feaFixShow(pid, Number($("feFixShow").dataset.chosen) > 0));
  if (bad.length && !running && !boxed) feaDecideWire(box, pid, bad);
  $("feFupShow")?.addEventListener("click", () => feaFixUntilPass(pid));
  if (typeof feaFixUntilPassLast === "function") feaFixUntilPassLast(pid);     // stage 78c R3: the last Fix until pass
  window.StepBoxes?.fea();
  if (running) setTimeout(() => { if ($("feBox") === box && !$("feJob")?.innerHTML.trim()) feaLoad(true); }, 8000);
  const run = (body) => {
    $("feRun").disabled = true;
    $("feRunAll")?.remove();
    box.querySelector("[data-fea-stopped]")?.remove();     // stage 77o: the old stop note goes once a new check starts
    runJob(`/api/parts/${part.id}/fea`, $("feJob"), () => { feaLoad(); toolReviewLoad(); }, body);
  };
  $("feRun")?.addEventListener("click", () => run());
  $("feRunAll")?.addEventListener("click", () => run({ all: true }));
}

// ---------- decision per failed line of the FEA table: Do correction / Go with risk (owner, 25 Dec 2026) ----------
function feaDecision(p, bad, running, boxed) {
  const x = p.run, d = p.decision || {};
  const said = d.decision === "risk" ? `<b>Go with risk</b><br/><span class="note">${esc(d.reason)} · ${esc(d.by)} · ${esc((d.at || "").slice(0, 16).replace("T", " "))}</span>`
    : d.decision === "correct" ? "<b>Do correction</b>" : "";
  if (!bad) return p.out_of_date && x && !x.ok ? `${said}<br/><span class="note">to be checked again</span>` : "";
  if (running) return said || '<span class="note">decide when the check is done</span>';
  if (boxed) return said || '<span class="note">decide in box 4</span>';
  return `<select data-fd="${x.id}" aria-label="Decision for ${esc(p.name)}"><option value="">— choose —</option>
      <option value="correct" ${d.decision === "correct" ? "selected" : ""} ${p.can_correct ? "" : "disabled"}>Do correction${p.can_correct ? "" : " (not automatic for this part)"}</option>
      <option value="risk" ${d.decision === "risk" ? "selected" : ""}>Go with risk</option></select>
    <input data-fd-why="${x.id}" maxlength="500" value="${esc(d.decision === "risk" ? d.reason : "")}" placeholder="reason (empty = the reason above)" aria-label="Reason for ${esc(p.name)}" ${d.decision === "risk" ? "" : "hidden"} />
    ${d.decision ? `<br/><span class="note" data-fd-saved>saved: ${esc(d.by)} · ${esc((d.at || "").slice(0, 16).replace("T", " "))}</span>` : ""}`;
}

function feaDecideBar(r, bad) {
  const n = r.undecided;
  return `<div class="card" id="fdBar"><b>${bad.length} failed line(s): your decision</b> ${n ? `<span class="badge missing">${n} without a decision</span>` : '<span class="badge status">all decided</span>'}
    <p class="note">Choose <b>Do correction</b> or <b>Go with risk</b> for each line below. Tool BOM, cost and output stay blocked until every failed line has passed or goes with risk.
      After a correction only the corrected lines are checked again; the others keep their result and your decision.</p>
    <label>Reason for the lines that go with risk <input id="fdReason" maxlength="500" placeholder="one reason for all of them" /></label>
    <p><button type="button" class="btn btn-outline small" id="fdRiskAll">Set the undecided lines to Go with risk</button>
      <button type="button" class="btn btn-primary small" id="fdSave">Save decisions</button> <span class="status" id="fdStatus"></span></p></div>`;
}

function feaDecideWire(box, pid, bad) {
  const why = (id) => box.querySelector(`[data-fd-why="${id}"]`), pick = (id) => box.querySelector(`[data-fd="${id}"]`);
  const show = (id) => { why(id).hidden = pick(id).value !== "risk"; };
  bad.forEach((p) => pick(p.run.id).addEventListener("change", () => show(p.run.id)));
  $("fdRiskAll").addEventListener("click", () => bad.forEach((p) => { const s = pick(p.run.id); if (!s.value) { s.value = "risk"; show(p.run.id); } }));
  $("fdSave").addEventListener("click", async () => {
    const save = $("fdSave"), st = $("fdStatus"), one = $("fdReason").value.trim();
    const lines = bad.map((p) => { const id = p.run.id, decision = pick(id).value; return { run_id: id, decision, reason: decision === "risk" ? why(id).value.trim() || one : "" }; });
    save.disabled = true;
    status(st, "Saving…");
    try {
      await api(`/api/parts/${pid}/fea/decisions`, { method: "POST", body: JSON.stringify({ lines }) });
      if (part?.id === pid) feaLoad(true);
    } catch (err) {
      save.disabled = false;
      status(st, err.message, "error");
    }
  });
}

// Stop a calculation: the lines already finished stay
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-job-stop]");
  if (!b || !part) return;
  const pid = part.id;
  b.disabled = true;
  b.textContent = "Stopping…";
  try {
    await api(`/api/parts/${pid}/sim-jobs/${b.dataset.jobStop}/stop`, { method: "POST" });
  } catch (err) {
    b.insertAdjacentHTML("afterend", ` <span class="status error">${esc(err.message)}</span>`);
    return;
  }
  if (b.closest("#feJob, #feFupLast")) return;                 // its own progress box sees the end
  setTimeout(() => { if (part?.id === pid) feaLoad(true); }, 1500);
});

// stage 78a: FEA failed -> the correction of the tool design (parallels under the bottom shoe, a thicker shoe), shown before it
// is made: before / after and why per die; Apply stores it as the next tool design revision and works the tool cost out again
// The drawings of a tool design count its corrections (Rev01, Rev02 in the title block); the Tool design step counts every change of
// the design (Rev.02 …). Owner, 25 Dec 2026: "in Rev06 why it is saying Rev02". The page says the step's number everywhere, and the
// drawing's number behind it only where the two differ. The part page fills the numbers in when it has read the steps.
function tdNo(n) {
  return `<span data-td-no="${Number(n) || 0}">${window.PartTabs?.designNo?.(Number(n) || 0) || `Rev${String(Number(n) || 0).padStart(2, "0")}`}</span>`;
}

async function feaFixShow(pid, chosen = false) {
  const out = $("feFixOut");
  if (!out) return;
  out.innerHTML = '<p class="status">Working out the correction…</p>';
  let r;
  try { r = await api(`/api/parts/${pid}/fea/fix${chosen ? "?chosen=true" : ""}`); } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  if (part?.id !== pid || !$("feFixOut")) return;
  // stage 78c: a die whose correction has run out of design rules is listed, not offered again
  const stopped = (r.stopped || []).length ? `<p class="status error">No further correction within the design rules: ${(r.stopped || []).map((x) => `${esc(x.name)}: ${esc(x.why)}`).join("; ")}.</p>
    ${r.kind === "mould" ? "" : `<p><button type="button" class="btn btn-primary small" id="bcShow" data-blank-concepts>Show the 3 large-blank choices…</button>
      <span class="note">Blank returned on top · shear / blanking line · shoe bend limit by span - each with its FEA result and cost; you pick one.</span></p>
    <div id="bcOut"></div>`}` : "";
  if (!r.dies.length) {
    out.innerHTML = stopped || '<p class="note">Nothing to correct on the current tool design: run the strength check first.</p>';
    $("bcShow")?.addEventListener("click", () => blankConceptsShow(pid));
    return;
  }
  const rev = tdNo;
  const mould = r.kind === "mould";      // stage 78c: support pillars under the B plate of a mould
  out.innerHTML = `<p>Tool design <b>${rev(r.design_rev)} → ${rev(r.next_rev)}</b>${r.rules_are_examples ? ' <span class="badge example">EXAMPLE rules</span>' : ""}
      <span class="note">(Mould &amp; die database → Design rules <code>${mould ? "mould_support_*" : "shoe_*"}</code>)</span></p>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>Apply</th><th>Die</th><th>Now</th><th>Correction</th><th>Why</th></tr></thead><tbody>
    ${r.dies.map((x) => `<tr><td><input type="checkbox" class="feFixDie" value="${esc(x.key)}" checked aria-label="Apply to ${esc(x.name)}" /></td>
      <td>${esc(x.name)}</td>
      <td>${x.lever === "grade" ? `${esc(x.name)} item ${esc(x.item)}: steel ${esc(x.before.steel)}<br/>
        stress <b>${fmt(x.before.stress_mpa, 0)}</b> MPa (≤ ${fmt(x.before.allow_mpa, 0)} for this steel), deflection ${fmt(x.before.deflection_mm, 3)} mm</td>`
        : `${mould ? "B plate" : `bottom shoe ${fmt(x.before.shoe_mm, 0)} mm`} on ${esc(x.before.support || "")}, span ${fmt(x.before.span_mm, 0)} mm<br/>
        deflection <b>${fmt(x.before.deflection_mm, 3)}</b> mm (≤ ${fmt(x.limits.deflection_mm, 3)}), stress <b>${fmt(x.before.stress_mpa, 0)}</b> MPa (≤ ${fmt(x.limits.stress_mpa, 0)})</td>`}
      <td>${x.lever === "grade" ? `<b>Stronger steel ${esc(x.before.steel)} → ${esc(x.after.steel)}</b> (allowed ${fmt(x.after.allow_mpa, 0)} MPa); the Tool BOM line takes this steel`
        : mould && x.lever === "b_plate" ? `<b>B plate ${fmt(x.before.b_plate_mm, 0)} → ${fmt(x.after.b_plate_mm, 0)} mm</b> (made thicker downwards; the ${esc(x.after.pillars)} pillars stay)`
        : mould && x.lever === "base" ? `<b>Next bigger mould base ${esc(x.after.base)}</b>, its own B plate ${fmt(x.after.b_plate_mm, 0)} mm (the pillars stay)`
        : mould ? `<b>${esc(x.after.pillars)} support pillars</b> Ø${fmt(x.after.pillar_d_mm, 0)} in ${esc(x.after.rows)} row(s) under the B plate, through the ejector plates, span ${fmt(x.after.span_mm, 0)} mm`
        : `<b>${esc(x.after.parallels)} parallels</b> ${fmt(x.after.parallel_mm[0], 0)} × ${fmt(x.after.parallel_mm[1], 0)} mm, span ${fmt(x.after.span_mm, 0)} mm<br/>
        bottom shoe <b>${fmt(x.after.shoe_mm, 0)} mm</b>${x.after.shoe_mm > x.before.shoe_mm ? ` (+${fmt(x.after.shoe_mm - x.before.shoe_mm, 0)} mm, made thicker downwards)` : ""}`}</td>
      <td class="note">${esc(x.why)}</td></tr>`).join("")}
    </tbody></table></div>
    <label>Note (optional) <input id="feFixNote" maxlength="200" /></label>
    <p><button type="button" class="btn btn-primary small" id="feFixApply">Apply → tool design ${rev(r.next_rev)}</button>
      <span class="note">${mould ? "The support pillars go" : "The parallels and the extra shoe steel go"} into the tool BOM and tool cost; then run the strength check again.</span></p>
    <p class="status" id="feFixStatus"></p>${stopped}`;
  $("bcShow")?.addEventListener("click", () => blankConceptsShow(pid));
  $("feFixApply").addEventListener("click", async () => {
    const feFixApply = $("feFixApply"), feFixStatus = $("feFixStatus");     // held: the box may be drawn again before the answer
    const dies = [...document.querySelectorAll(".feFixDie:checked")].map((c) => c.value);
    if (!dies.length) { feFixStatus.textContent = "Tick at least one die."; return; }
    feFixApply.disabled = true;
    feFixStatus.textContent = "Saving the correction and working the tool cost out again…";
    try {
      const a = await api(`/api/parts/${pid}/fea/fix`, { method: "POST", body: JSON.stringify({ dies, chosen, note: $("feFixNote").value }) });
      if (part?.id !== pid) return;
      feFixStatus.innerHTML = `Tool design ${rev(a.design_rev)} saved${a.tool_cost_version ? `, tool cost version ${a.tool_cost_version}` : ""}. Now run the strength check again.`;
      setTimeout(() => { feaLoad(); }, 800);
    } catch (err) {
      feFixApply.disabled = false;
      feFixStatus.textContent = err.message;
    }
  });
}

// stage 80 R5 (owner 19 Dec 2026, "Show all 3, I pick"): a bottom shoe the correction cannot fix any more (large blank) -
// three concepts side by side, each with its FEA result and cost impact; one tick, one approval = tool design Rev n+1
async function blankConceptsShow(pid, again) {
  const out = $("bcOut");
  if (!out) return;
  out.innerHTML = '<p class="status">Working out the three choices and their cost…</p>';
  let r;
  try { r = await api(`/api/parts/${pid}/fea/blank-concepts`); } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  if (part?.id !== pid || !$("bcOut")) return;
  const rev = tdNo;
  const sign = (v) => (v >= 0 ? "+" : "−") + "₹" + fmt(Math.abs(v), 0);
  const badge = (s) => s ? `<span class="badge ${s === "Pass" ? "status" : s === "Fail" ? "missing" : "edited"}">${esc(s)}</span>` : "";
  const needPreview = r.dies.some((d) => d.concepts.some((c) => c.kind === "blank_return" && c.offered && !c.fea));
  out.innerHTML = `<div class="card" data-blank-concepts-table><p>Tool design <b>${rev(r.design_rev)} → ${rev(r.next_rev)}</b>
      ${r.rules_are_examples ? '<span class="badge example">EXAMPLE rules</span>' : ""}
      <span class="note">(Mould &amp; die database → Design rules <code>blank_return_min_mm</code>, <code>blank_ejector_*</code>,
      <code>shoe_bend_span_ratio</code>; Post processes <code>shear_blank</code>, Rates <i>Post: Shear line blank (per stroke)</i>)</span></p>
    ${needPreview ? `<p><button type="button" class="btn btn-outline small" id="bcPreview">Work out the FEA of (a)</button>
      <span class="note">A real FEA of the bottom shoe with the blank's opening closed (a few minutes, in the background; nothing is changed).</span></p>` : ""}
    ${r.dies.map((d) => `<h4>${esc(d.name)} · span ${fmt(d.span_mm, 0)} mm</h4><p class="note">${esc(d.why_stopped)}</p>
      <div class="table-wrap"><table class="cost-table"><thead><tr><th>Pick</th>${d.concepts.map((c) => `<th>${esc(c.title)}</th>`).join("")}</tr></thead><tbody>
      <tr><td></td>${d.concepts.map((c) => `<td>${c.offered ? `<label><input type="radio" name="bcPick" value="${esc(d.key)}|${esc(c.kind)}" /> choose</label>`
        : `<span class="note">Not offered</span>`}</td>`).join("")}</tr>
      <tr><td><b>What</b></td>${d.concepts.map((c) => `<td class="note">${esc(c.offered ? c.what || "" : c.why || "")}</td>`).join("")}</tr>
      <tr><td><b>FEA</b></td>${d.concepts.map((c) => `<td>${c.offered ? `${badge(c.fea_state)}<br/>${esc((c.fea || {}).text || "")}` : ""}</td>`).join("")}</tr>
      <tr><td><b>Tool cost</b></td>${d.concepts.map((c) => { const k = c.cost || {};
        return `<td>${!c.offered ? "" : k.tool_after_inr != null ? `₹${fmt(k.tool_before_inr, 0)} → ₹${fmt(k.tool_after_inr, 0)} (${sign(k.tool_change_inr)}, ${fmt(k.tool_change_pct, 1)} %)`
          : esc(k.error || "")}${c.shear ? `<br/><span class="note">${c.shear.error ? esc(c.shear.error) : `Part cost: + shear line ${esc(c.shear.currency)} ${fmt(c.shear.rate, 2)} per stroke${c.shear.is_example ? " (EXAMPLE)" : ""};
          press strokes per part ${esc(c.shear.strokes_before)} → ${esc(c.shear.strokes_after)}`}</span>` : ""}</td>`; }).join("")}</tr>
      </tbody></table></div>`).join("")}
    <label>Note (optional) <input id="bcNote" maxlength="200" /></label>
    <p><button type="button" class="btn btn-primary small" id="bcApprove">Approve the ticked choice → tool design ${rev(r.next_rev)}</button>
      <span class="note">Your name and the date are kept with the approval. The tool and part cost are worked out again; then run the strength check again.</span></p>
    <p class="status" id="bcStatus"></p></div>`;
  $("bcPreview")?.addEventListener("click", async () => {
    $("bcPreview").disabled = true;
    $("bcStatus").textContent = "FEA of (a) running…";
    try {
      let j = (await api(`/api/parts/${pid}/fea/blank-concepts/preview`, { method: "POST" })).job;
      while (j && (j.status === "queued" || j.status === "running")) {
        if ($("bcStatus")) $("bcStatus").textContent = `FEA of (a): ${j.text || ""} ${j.pct || 0}%`;
        await new Promise((res) => setTimeout(res, 3000));
        if (part?.id !== pid) return;
        j = await api(`/api/parts/${pid}/sim-jobs/${j.id}`);
      }
      if (j && j.status === "failed") throw new Error(j.error || "the FEA of (a) stopped");
      blankConceptsShow(pid, true);
    } catch (err) { if ($("bcStatus")) $("bcStatus").textContent = err.message; if ($("bcPreview")) $("bcPreview").disabled = false; }
  });
  $("bcApprove").addEventListener("click", async () => {
    const bcApprove = $("bcApprove"), bcStatus = $("bcStatus");     // held: the box may be drawn again before the answer
    const pick = document.querySelector('input[name="bcPick"]:checked');
    if (!pick) { bcStatus.textContent = "Tick one choice."; return; }
    const [die, concept] = pick.value.split("|");
    bcApprove.disabled = true;
    bcStatus.textContent = "Saving the choice and working the cost out again…";
    try {
      const a = await api(`/api/parts/${pid}/fea/blank-concepts`, { method: "POST", body: JSON.stringify({ die, concept, note: $("bcNote").value }) });
      if (part?.id !== pid) return;
      bcStatus.innerHTML = `Tool design ${rev(a.design_rev)} saved (${esc(a.record.title)}, approved by ${esc(a.record.by)} ${esc(a.record.at)})${a.tool_cost_version ? `, tool cost version ${a.tool_cost_version}` : ""}. Now run the strength check again.`;
      setTimeout(() => { feaLoad(); }, 1500);
    } catch (err) { bcApprove.disabled = false; bcStatus.textContent = err.message; }
  });
  void again;
}

// stage 78c R3 (owner 17 Dec 2026): FEA "Fix until pass" - one approval with a cost ceiling (default from Design rules,
// fix_cost_ceiling_pct), then fix -> FEA -> fix ... in the background until Pass, no fix left, the ceiling or fix_max_steps
const FUP_RESULT = { Pass: "status", "Cost ceiling": "edited", "No fix left": "missing", Stopped: "missing", Failed: "missing" };

function feaFupSteps(l) {
  if (!l) return "";
  const rev = tdNo;
  return `<p><b>Fix until pass</b> · approved by ${esc(l.approval.by)} on ${esc(l.approval.at)}, ceiling +${fmt(l.approval.ceiling_pct, 0)}% of ₹${fmt(l.approval.tool_cost_inr, 0)}
      ${l.result ? ` · <span class="badge ${FUP_RESULT[l.result] || "edited"}">${esc(l.result)}</span>` : ' · <span class="badge edited">RUNNING</span>'}</p>
    ${l.message ? `<p class="note">${esc(l.message)}</p>` : ""}
    ${(l.steps || []).length ? `<div class="table-wrap"><table class="cost-table" data-fup-steps><thead><tr><th>Step</th><th>Tool design</th><th>Correction</th><th>Tool cost</th><th>FEA</th></tr></thead><tbody>
      ${l.steps.map((s) => `<tr><td>${esc(s.step)}</td><td>${rev(s.design_rev)}</td><td class="note">${esc(s.what)}</td>
        <td class="num">₹${fmt(s.tool_cost_inr, 0)}${s.cost_change_pct != null ? `<br/><span class="note">${s.cost_change_pct >= 0 ? "+" : ""}${fmt(s.cost_change_pct, 1)}%</span>` : ""}</td>
        <td>${esc(s.fea || "")}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
}

async function feaFixUntilPassLast(pid) {
  const box = $("feFupLast");
  if (!box) return;
  let r;
  try { r = await api(`/api/parts/${pid}/fea/fix-until-pass`); } catch (_) { return; }
  if (part?.id !== pid || !$("feFupLast") || !r.last) return;
  const wasRunning = box.dataset.running === "1";
  box.innerHTML = `<div class="card" data-fup-last>${feaFupSteps(r.last)}</div>`;
  box.dataset.running = r.last.status === "running" ? "1" : "";
  if (r.last.status === "running") setTimeout(() => { if (part?.id === pid) feaFixUntilPassLast(pid); }, 5000);
  else if (wasRunning) feaLoad();                       // finished: the FEA table and the corrections show the new revisions
}

async function feaFixUntilPass(pid) {
  const out = $("feFupOut");
  if (!out) return;
  out.innerHTML = '<p class="status">Working out the first correction…</p>';
  let r;
  try { r = await api(`/api/parts/${pid}/fea/fix-until-pass`); } catch (err) { out.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  if (part?.id !== pid || !$("feFupOut")) return;
  const x = r.first_step;
  out.innerHTML = `<div class="card" data-fup-approve><p><b>Fix until pass</b>: the software corrects the tool design, runs the FEA, and repeats until it
      passes (at most ${esc(r.max_steps)} corrections). Each step is a new tool design revision with its tool cost.</p>
    ${x ? `<p>First step: <b>${esc(x.name)}</b> - ${esc(x.why)}</p>` : `<p class="note">${(r.stopped || []).map((s) => esc(s.why)).join("; ") || "The FEA runs first on the current tool design."}</p>`}
    <p>Tool cost now <b>₹${fmt(r.tool_cost_inr, 0)}</b>. Stop and ask me again if the fixes add more than
      <input id="feFupPct" type="number" min="0" step="1" value="${esc(r.ceiling_pct)}" style="width:5em" aria-label="Cost ceiling in percent" /> %
      (= ₹${fmt(r.tool_cost_inr * (1 + r.ceiling_pct / 100), 0)}).</p>
    <label>Note (kept with your approval) <input id="feFupNote" maxlength="300" /></label>
    <p><button type="button" class="btn btn-primary small" id="feFupGo">Approve and fix until pass</button> <span class="status" id="feFupStatus"></span></p></div>`;
  $("feFupGo").addEventListener("click", async () => {
    const feFupGo = $("feFupGo"), feFupStatus = $("feFupStatus");     // held: the box may be drawn again before the answer
    feFupGo.disabled = true;
    feFupStatus.textContent = "Approved: working in the background…";
    try {
      await api(`/api/parts/${pid}/fea/fix-until-pass`, { method: "POST", body: JSON.stringify({ ceiling_pct: $("feFupPct").value, note: $("feFupNote").value }) });
      out.innerHTML = "";
      feaFixUntilPassLast(pid);
    } catch (err) {
      feFupGo.disabled = false;
      feFupStatus.textContent = err.message;
    }
  });
}

// toolmaker review of the tool design: automatic checks and sign-offs, blocks freezing the design (stage 43)
async function toolReviewLoad() {
  const box = $("rvBox");
  if (!box) return;
  let r;
  try { r = await api(`/api/parts/${part.id}/tool-review`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  const badge = { ok: "status", issue: "missing", na: "edited", waived: "edited", open: "missing" };
  const label = { ok: "OK", issue: "ISSUE", na: "Not applicable", waived: "Waived", open: "OPEN" };
  box.innerHTML = `<h4>Toolmaker review</h4>
    <p>${r.can_release ? '<span class="badge status">No blocking point open: the design can be released</span>'
      : `<span class="badge missing">${r.blocking_open} blocking point(s) open</span> <span class="note">the tool design cannot be released until they are ok, not applicable or waived</span>`}</p>
    <p class="note">Checklist and check formulas: Master data → Mould &amp; die database → Review checklist (EXAMPLE rows until you replace them).</p>
    ${r.tools.map((t) => `<p><b>${esc(t.name)}</b></p><div class="table-wrap" style="max-height:none"><table class="cost-table rv" data-tool="${esc(t.key)}"><thead><tr>
      <th>Point</th><th>Check</th><th>Status</th><th>Blocks</th><th>Comment</th><th>By</th><th>Sign</th></tr></thead><tbody>
      ${t.rows.map((x) => `<tr data-item="${esc(x.item)}"><td>${esc(x.item)}${x.is_example ? ' <span class="badge example">EXAMPLE</span>' : ""}</td>
        <td>${x.auto ? `<code>${esc(x.rule)}</code>${x.message ? `<br/><span class="note">${esc(x.message)}</span>` : ""}` : "signed by the toolmaker"}</td>
        <td><span class="badge ${badge[x.status]}">${label[x.status]}</span></td><td>${x.blocking ? "yes" : "no"}</td>
        <td><input data-c value="${esc(x.comment)}" placeholder="needed for issue / waived" /></td><td>${esc(x.by)}${x.at ? `<br/><span class="note">${esc(x.at.replace("T", " "))}</span>` : ""}</td>
        <td><select data-s><option value="">—</option><option value="ok">ok</option><option value="issue">issue</option><option value="na">not applicable</option><option value="waived">waived</option></select>
          <button type="button" class="btn btn-outline small" data-sign>Save</button></td></tr>`).join("")}</tbody></table></div>`).join("")}
    <span class="status" id="rvStatus"></span>
    <details><summary>Review history (${r.history.length})</summary><table class="cost-table"><thead><tr><th>When</th><th>Tool</th><th>Point</th><th>Status</th><th>Comment</th><th>By</th></tr></thead>
      <tbody>${r.history.map((h) => `<tr><td>${esc((h.at || "").replace("T", " "))}</td><td>${esc(h.tool_key)}</td><td>${esc(h.item)}</td><td>${esc(h.status)}</td><td>${esc(h.comment)}</td><td>${esc(h.by)}</td></tr>`).join("")}</tbody></table></details>`;
  box.querySelectorAll("[data-sign]").forEach((b) => b.addEventListener("click", async () => {
    const tr = b.closest("tr"), tool = tr.closest("table").dataset.tool, st = tr.querySelector("[data-s]").value;
    if (!st) return status($("rvStatus"), "Choose ok, issue, not applicable or waived.", "error");
    try {
      await api(`/api/parts/${part.id}/tool-review`, { method: "POST", body: JSON.stringify({ tool, item: tr.dataset.item, status: st, comment: tr.querySelector("[data-c]").value }) });
      toolReviewLoad();
    } catch (err) { status($("rvStatus"), err.message, "error"); }
  }));
}

// design skills: drawing-data corrections made on enough parts become the starting value of new designs (stage 44)
async function designSkillsLoad(partType) {
  const box = $("skList");
  if (!box) return;
  let r;
  try { r = await api(`/api/design-skills?part_type=${encodeURIComponent(partType)}`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  const min = r.skills.length ? r.skills[0].min_parts : null;
  box.innerHTML = `<p class="note">Every change you save in the drawing data is remembered. The same value for the same field of the same tool part, set on at least
      <b>${min ?? "—"}</b> different parts (Mould &amp; die database → Design rules → <code>skill_min_parts</code>), becomes the starting value on the next designs.
      A value typed on a part always wins; a released design keeps the values it showed.</p>
    ${r.skills.length ? `<div class="table-wrap" style="max-height:none"><table class="cost-table"><thead><tr><th>Tool part</th><th>Field</th><th>Value</th><th>Parts</th>
      <th>Taught by</th><th>State</th><th></th></tr></thead><tbody>
      ${r.skills.map((x) => `<tr><td>${esc(x.component)}</td><td>${esc(x.field.replace(/_/g, " "))}</td><td>${esc(x.value)}</td><td class="num">${x.parts}</td>
        <td>${esc(x.by.join(", "))}</td><td>${!x.active ? '<span class="badge missing">switched off</span>' : x.applied ? '<span class="badge status">applied</span>'
          : x.qualifies ? '<span class="badge edited">another value wins</span>' : `<span class="note">needs ${fmt((x.min_parts ?? 0) - x.parts, 0)} more part(s)</span>`}</td>
        <td><button type="button" class="btn btn-outline small" data-sk="${esc(JSON.stringify({ part_type: x.part_type, component: x.component, field: x.field, value: x.value, active: !x.active }))}">${x.active ? "Switch off" : "Switch on"}</button></td></tr>`).join("")}
      </tbody></table></div>` : `<p class="note">Nothing learned yet for this part type.</p>`}<span class="status" id="skStatus"></span>`;
  box.querySelectorAll("[data-sk]").forEach((b) => b.addEventListener("click", async () => {
    try {
      await api("/api/design-skills/status", { method: "POST", body: JSON.stringify(JSON.parse(b.dataset.sk)) });
      drawingDataLoad();
    } catch (err) { status($("skStatus"), err.message, "error"); }
  }));
}

// technical data, release and revision history of the tool drawings (stage 31)
async function drawingDataLoad() {
  const box = $("ddBox");
  if (!box) return;
  let d;
  try { d = await api(`/api/parts/${part.id}/drawing-data`); } catch (err) { box.innerHTML = `<p class="status error">${esc(err.message)}</p>`; return; }
  const dis = d.editable ? "" : "disabled";
  const rel = d.release.released ? `<span class="badge status">Released ${esc(d.release.date)} · approved by ${esc(d.release.by)}</span>`
    : `<span class="badge missing">NOT RELEASED</span> <span class="note">press Release tool design above</span>`;
  box.innerHTML = `<h4>Drawing data (technical data on every detail drawing)</h4><p>${rel}</p>
    <p class="note">Heat treatment, surface treatment, general tolerance class (ISO 2768 f / m / c / v, tables from Mould &amp; die database → General tolerances),
      roughness Ra and your note points are printed on the detail drawings (PDF and DXF) and in the BOM. Material and hardness come from the tool BOM.
      ${d.editable ? "" : "<b>Released: press Open again above to change the data.</b>"}</p>
    <p class="downloads"><a class="link" href="/api/parts/${part.id}/drawing-data.xlsx">⬇ Drawing data sheet (Excel)</a>
      ${d.editable ? ` · <input type="file" id="ddFile" accept=".xlsx" /> <button type="button" class="btn btn-outline small" id="ddUp">Upload changed sheet</button>` : ""}</p>
    ${d.tools.map((t) => `<p><b>Tool ${t.stage}: ${esc(t.name)}</b></p><div class="table-wrap"><table class="cost-table dd" data-tool="${esc(t.key)}"><thead><tr>
      <th>Item</th><th>Part</th><th>Material · hardness</th><th>Heat treatment</th><th>Surface treatment</th><th>Class</th><th>Ra (micron)</th><th>Note points (one per line)</th><th>Dimension tolerances</th></tr></thead><tbody>
      ${t.items.map((i) => `<tr data-item="${esc(i.item)}"><td>${esc(i.item)}</td><td>${esc(i.name)}${i.changed ? ' <span class="badge edited">changed</span>' : ""}${(i.from_skill || []).length
        ? ` <span class="badge example" title="Design skill (learned from corrections on other parts): ${esc(i.from_skill.join(", "))}">skill: ${esc(i.from_skill.map((k) => k.replace(/_/g, " ")).join(", "))}</span>` : ""}</td>
        <td>${esc(i.effective.material)} · ${esc(i.effective.hardness)}</td>
        <td><input data-k="heat_treatment" value="${esc(i.effective.heat_treatment)}" ${dis} /></td>
        <td><input data-k="surface_treatment" value="${esc(i.effective.surface_treatment)}" ${dis} /></td>
        <td><select data-k="tolerance_class" ${dis}>${["f", "m", "c", "v"].map((c) => `<option ${c === i.effective.tolerance_class ? "selected" : ""}>${c}</option>`).join("")}</select></td>
        <td><input data-k="finish_ra" value="${esc(i.effective.finish_ra)}" size="4" ${dis} /></td>
        <td><textarea data-notes rows="2" ${dis}>${esc(i.effective.notes.join("\n"))}</textarea></td>
        <td><details><summary>${i.dimensions.length} dimensions${i.dimensions.some((x) => x.changed) ? ' <span class="badge edited">changed</span>' : ""}</summary>
          <label>Shown in <select data-k="tolerance_unit" ${dis}>${["mm", "µm"].map((u) => `<option ${u === i.effective.tolerance_unit ? "selected" : ""}>${u}</option>`).join("")}</select></label>
          <table class="cost-table"><thead><tr><th>Dim.</th><th>What</th><th>On the drawing</th><th>Change to</th></tr></thead><tbody>
          ${i.dimensions.map((x) => `<tr><td>${esc(x.key)}</td><td>${esc(x.what)}</td><td>${esc(x.tolerance)}</td>
            <td><input data-f="${esc(x.key)}" value="${esc((i.effective.dim_overrides || {})[x.key] || "")}" placeholder="as drawn" size="10" ${dis} /></td></tr>`).join("")}
          </tbody></table><p class="note">general (ISO 2768), class (fit of the hole label), a fit (H7, g6 …), ±0.02, +0.02/-0.01 or a thread class (6H)</p></details></td></tr>`).join("")}</tbody></table></div>`).join("")}
    ${d.editable ? `<button type="button" class="btn btn-primary small" id="ddSave">Save drawing data</button>` : ""} <span class="status" id="ddStatus"></span>
    <details id="skBox"><summary>Design skills learned by the team (stage 44)</summary><div id="skList"><p class="note">Loading…</p></div></details>
    <details><summary>Revision history (${d.history.length})</summary><table class="cost-table"><thead><tr><th>Rev</th><th>Date</th><th>Change</th><th>By</th></tr></thead>
      <tbody>${d.history.map((h) => `<tr><td>${esc(h.rev)}</td><td>${esc(h.date)}</td><td>${esc(h.text)}</td><td>${esc(h.by)}</td></tr>`).join("")}</tbody></table></details>`;
  const defaults = {};
  d.tools.forEach((t) => t.items.forEach((i) => (defaults[`${t.key}|${i.item}`] = i.defaults)));
  designSkillsLoad(d.tools.length ? d.tools[0].part_type : "");
  $("ddSave")?.addEventListener("click", async () => {
    const items = [];
    box.querySelectorAll("table.dd").forEach((tb) => tb.querySelectorAll("tr[data-item]").forEach((tr) => {
      const dflt = defaults[`${tb.dataset.tool}|${tr.dataset.item}`] || {}, fields = {};
      tr.querySelectorAll("[data-k]").forEach((el) => { if (String(el.value).trim() !== String(dflt[el.dataset.k])) fields[el.dataset.k] = el.value.trim(); });
      const features = {};
      tr.querySelectorAll("[data-f]").forEach((el) => { if (el.value.trim()) features[el.dataset.f] = el.value.trim(); });
      if (Object.keys(features).length) fields.features = features;
      items.push({ tool: tb.dataset.tool, item: tr.dataset.item, fields, notes: tr.querySelector("[data-notes]").value.split("\n").map((x) => x.trim()).filter(Boolean) });
    }));
    try {
      const r = await api(`/api/parts/${part.id}/drawing-data`, { method: "PUT", body: JSON.stringify({ items }) });
      status($("ddStatus"), r.changed.length ? `${r.changed.length} drawing(s) changed: the PDF / DXF now show the new data.` : "No change.", "ok");
      if (r.changed.length) drawingDataLoad();
    } catch (err) { status($("ddStatus"), err.message, "error"); }
  });
  $("ddUp")?.addEventListener("click", async () => {
    const f = $("ddFile").files[0];
    if (!f) return status($("ddStatus"), "Choose the drawing data sheet (.xlsx).", "error");
    const fd = new FormData(); fd.append("file", f);
    try {
      const r = await api(`/api/parts/${part.id}/drawing-data/upload`, { method: "POST", body: fd });
      status($("ddStatus"), `${r.changed.length} drawing(s) changed, ${r.unchanged} unchanged.`, "ok");
      drawingDataLoad();
    } catch (err) { status($("ddStatus"), err.message, "error"); }
  });
}

// Release of the tool design (owner, 25 Dec 2026: the design loop table is gone, the step revisions replaced it; Release stays)
function releaseBlock(p) {
  const r = p.loop?.release;
  if (!r) return "";
  return `<div class="card" id="relBox" data-released="${r.released ? 1 : 0}"><b>Release</b>
    ${r.released ? `<span class="badge status">Released ${esc(r.date)} · approved by ${esc(r.by)}</span>
      <p class="note">The drawings show this date and name; their drawing data is locked.</p>
      <label>Why is it opened again? <input id="relWhy" maxlength="300" /></label>
      <button type="button" class="btn btn-outline small" id="relOpen">Open again</button>`
    : `<span class="badge missing">NOT RELEASED</span>
      <p class="note">Release puts today's date and your name on the drawings and locks their drawing data. An open blocking point of the toolmaker review stops it.</p>
      <button type="button" class="btn btn-primary small" id="relGo">Release tool design</button>`}
    <span class="status" id="relStatus"></span></div>`;
}

ROOT.addEventListener("click", async (e) => {
  if (e.target.id !== "relGo" && e.target.id !== "relOpen") return;
  const b = e.target, release = b.id === "relGo", pid = part.id;
  b.disabled = true;
  status($("relStatus"), release ? "Checking the toolmaker review…" : "Opening it again…");
  try {
    await api(`/api/parts/${pid}/tool-design/release`, { method: "POST", body: JSON.stringify({ release, reason: $("relWhy")?.value || "" }) });
    if (part?.id === pid) await openPart(pid);
  } catch (err) {
    b.disabled = false;
    status($("relStatus"), err.message, "error");
  }
});

// side-by-side compare of two revisions
ROOT.addEventListener("change", (e) => {
  if (e.target.dataset.dims != null) {
    const prefix = e.target.dataset.dims;
    const shape = meta.insert_shapes.find((s) => s.code === e.target.value);
    e.target.closest("form").querySelector(`.dims[data-for="${prefix}"]`).innerHTML = shape
      ? shape.dims.map((d) => `<label>${esc(d)} <input type="number" min="0" step="any" name="${prefix}dim_${d}" required /></label>`).join("") : "";
    return;
  }
  if (!e.target.classList.contains("cmp")) return;
  const ids = [...document.querySelectorAll(".cmp:checked")].map((c) => Number(c.value));
  if (ids.length !== 2) return ($("compare").innerHTML = ids.length > 2 ? '<p class="note">Tick exactly two revisions.</p>' : "");
  const [a, b] = ids.map((id) => part.revisions.find((r) => r.id === id));
  const rows = [
    ["File", (g, r) => r.original_name || "—"],
    ["What changed", (g, r) => r.change_note || "—"],
    ["Volume (cm³)", (g) => fmt(g.volume_cm3, 3)],
    ["Surface (cm²)", (g) => fmt((g.surface_area_mm2 ?? 0) / 100, 2)],
    ["Bounding box (mm)", (g) => (g.bbox_mm ? `${fmt(g.bbox_mm.length, 1)} × ${fmt(g.bbox_mm.width, 1)} × ${fmt(g.bbox_mm.height, 1)}` : "—")],
    ["Main wall (mm)", (g) => fmt(g.wall_mm, 2)],
    ["RM cost, latest (INR)", (g, r) => fmt(part.rmVersions.find((x) => x.rev === r.rev)?.net_rm_cost_inr, 2)],
    ["Tool cost, latest (INR)", (g, r) => fmt(part.toolVersions.find((x) => x.rev === r.rev)?.tool_cost_inr, 0)],
    ["By / when", (g, r) => `${r.created_by} · ${r.created_at.slice(0, 16).replace("T", " ")}`],
  ];
  $("compare").innerHTML = `<h3 class="block-title">Compare rev ${esc(a.rev)} and rev ${esc(b.rev)}</h3>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th></th><th>Rev ${esc(a.rev)}</th><th>Rev ${esc(b.rev)}</th></tr></thead><tbody>
    ${rows.map(([label, f]) => {
      const x = f(a.geometry || {}, a), y = f(b.geometry || {}, b);
      return `<tr><td>${label}</td><td class="calc">${esc(x)}</td><td class="calc ${x !== y ? "strong" : ""}">${esc(y)}${x !== y ? " ◀" : ""}</td></tr>`;
    }).join("")}</tbody></table></div>`;
});

start();

// ---------- flow simulation, background jobs with progress, saved simulation runs (stage 39) ----------
function flowBox(p) {
  return `<details class="card add-insert" id="flowBox"><summary class="btn btn-outline small">Flow simulation (fill, pressure, weld lines, air traps / blow holes, porosity, cooling, stress, machine)</summary>
    <p class="note">Physics solver on the 3D model (dual-domain method): fill pattern from the gate, injection / metal pressure, clamp force,
      flow-front temperature, cooling or solidification time, and where the defects are: short shot / misrun, weld lines / cold shuts,
      air traps / gas porosity and blow holes, sinks / shrinkage porosity (feeding of hot spots), stress at sharp corners and uneven cooling.
      Material data and rules: Mould &amp; die database → Flow materials, Flow rules (EXAMPLE until replaced). Runs in the background with a progress bar;
      every run is saved with its PDF report and video. For the tool release of a critical part, also attach the report of Moldflow / MAGMA / ProCAST.</p>
    <form id="flowForm" class="toolbar">
      <label>Gates <input type="number" name="gates" min="1" max="8" value="1" style="width:4em" /></label>
      <label>Gate <select name="gate_from"><option value="design">of the mould design (Mould systems)</option>
        <option value="auto">found by the solver</option></select></label>
      <label>or gate point x, y, z (mm) <input name="gate_point" placeholder="empty = as chosen" size="22" /></label>
      <label class="check"><input type="checkbox" name="video" checked /> Video</label>
      <button type="submit" class="btn btn-primary small">Run flow simulation</button>
    </form>
    <div id="flowJob"></div><div id="flowOut"></div>
    <p class="downloads"><button type="button" class="btn btn-primary small" id="mfOpen">Fix mould design</button>
      <span class="note">Simulation 2 Fail (defect or hard limit): one draft of mould fixes to approve as the next tool design revision.</span></p>
    <div id="mfBox"></div>
    <h4>Shot 3D (Simulation 2)</h4>
    <p class="downloads"><a class="btn btn-primary small" target="_blank" rel="noopener" href="/viewer?src=${encodeURIComponent(`/api/parts/${part.id}/shot.step`)}&type=step&name=${encodeURIComponent(`${part.part_code} shot (parts + feed system)`)}">🧊 View shot 3D</a>
      <a class="link" href="/api/parts/${part.id}/shot.step">⬇ Shot 3D (STEP)</a></p>
    <div id="shotInfo"><p class="note">Loading…</p></div>
    <h4>Saved simulation runs</h4><div id="simRuns"><p class="note">Loading…</p></div>
    <form id="simAttach" class="toolbar">
      <label>Attach a report of another program <input type="file" name="file" accept=".pdf,.mp4" required /></label>
      <label>Program <input name="program" placeholder="Moldflow, MAGMA, ProCAST…" size="14" /></label>
      <label>Note <input name="note" size="16" /></label>
      <button type="submit" class="btn btn-outline small">Attach</button> <span class="status" id="simAttachStatus"></span>
    </form></details>`;
}

const jobBox = (j) => `<div class="card"><progress max="100" value="${j.pct}" style="width:100%"></progress>
  <p class="note">${j.status === "failed" ? `<b class="error">Failed:</b> ${esc(j.error)}` : `${esc(j.text)} · ${j.pct} % · ${fmt(j.elapsed_s, 0)} s`}
  ${["fea", "fea_fix"].includes(j.kind) && ["queued", "running"].includes(j.status) ? `<button type="button" class="btn btn-outline small" data-job-stop="${esc(j.id)}" ${j.text === "Stopping" ? "disabled" : ""}>Stop</button>` : ""}</p></div>`;

// start a background job and show its progress until it is done; then onDone(job)
async function runJob(url, box, onDone, body) {
  let j;
  try {
    j = await api(url, { method: "POST", body: JSON.stringify(body || {}) });
  } catch (err) {
    box.innerHTML = `<p class="status error">${esc(err.message)}</p>`;
    return;
  }
  const partId = part.id;
  while (true) {
    box.innerHTML = jobBox(j);
    if (j.status === "done" || j.status === "stopped") return onDone(j);
    if (j.status === "failed") return;
    await new Promise((r) => setTimeout(r, 2000));
    if (!part || part.id !== partId) return;          // another part was opened: the job goes on, its run is saved
    try {
      j = await api(`/api/parts/${partId}/sim-jobs/${j.id}`);
    } catch (err) {
      box.innerHTML = `<p class="status error">${esc(err.message)}</p>`;
      return;
    }
  }
}

const kindName = { flow: "Flow simulation", analysis_video: "Simulation 1 video (the part alone)", external: "Attached report", fea: "Strength check (FEA)" };
async function loadShot() {
  const el = $("shotInfo");
  if (!el || !part) return;
  try {
    const s = (await api(`/api/parts/${part.id}/shot`)).shot;
    el.innerHTML = s ? `<p class="note">The parts of all ${s.cavities} cavit${s.cavities === 1 ? "y" : "ies"} with the feed system of the tool design:
      shot ${fmt(s.shot_cm3, 2)} cm³ = ${s.cavities} × part ${fmt(s.part_cm3, 2)} cm³ + feed ${fmt(s.feed_cm3, 2)} cm³
      (${s.items.map((i) => `${esc(i.name)} ${fmt(i.cm3, 2)}`).join(", ") || "no feed system"}). The gross weight of the RM cost uses
      feed ${fmt(s.feed_cm3 / s.cavities, 2)} cm³ per part. <span class="muted">${esc(s.method)}</span></p>`
      : '<p class="note">Made with the tool design (Tool design tab); until then the gross weight uses the feed-system formulas.</p>';
  } catch (err) {
    el.innerHTML = `<p class="status error">${esc(err.message)}</p>`;
  }
}

async function loadRuns() {
  loadShot();
  const el = $("simRuns");
  if (!el || !part) return;
  try {
    const runs = await api(`/api/parts/${part.id}/sim-runs`);
    const base = `/api/parts/${part.id}/sim-runs`;
    // 22 Dec 2026: the latest saved run is shown with its corrections, as after the run (kept over an app restart)
    // 2 Jan 2027: the latest Simulation 2 run (flow simulation) - a Simulation 1 video is not a Simulation 2 result
    const last = runs.find((r) => r.kind === "flow") || runs.find((r) => r.kind !== "external");
    const lastHtml = last ? `<div class="card" data-sim-latest><b>Latest saved run</b> · ${esc((last.created_at || "").replace("T", " ").slice(0, 16))} ·
      ${esc(last.title || kindName[last.kind] || last.kind)} · rev ${esc(last.rev)}${last.is_example ? ' <span class="note">(EXAMPLE data)</span>' : ""}
      <h4>${(last.corrections || []).length ? "Corrections required" : "No corrections required"}</h4>
      ${(last.corrections || []).length ? `<ul>${last.corrections.map((c) => `<li>${esc(typeof c === "string" ? c : (c.text || c.message || JSON.stringify(c)))}</li>`).join("")}</ul>` : ""}
      ${last.pdf ? `<a class="link" href="${base}/${last.id}/pdf">⬇ PDF report with maps</a>` : ""}</div>` : "";
    el.innerHTML = lastHtml + (runs.length ? `<div class="table-wrap"><table class="cost-table"><thead><tr><th>When</th><th>Rev</th><th>Run</th><th>By</th>
      <th class="num">Clamp t</th><th class="num">Cycle s</th><th>Corrections</th><th>Files</th><th></th></tr></thead><tbody>
      ${runs.map((r) => `<tr><td>${esc((r.created_at || "").replace("T", " ").slice(0, 16))}</td><td>${esc(r.rev)}</td>
        <td>${esc(r.title || kindName[r.kind] || r.kind)}${r.is_example ? ' <span class="note">(EXAMPLE data)</span>' : ""}</td><td>${esc(r.created_by)}</td>
        ${r.step === "sim1" ? '<td class="num muted" colspan="2" title="Made from Simulation 1 (the part alone). The cycle and clamp force of Simulation 2 are on the flow simulation runs; the part cost uses those.">see flow run</td>'
          : `<td class="num">${r.results.clamp_t == null ? "" : fmt(r.results.clamp_t, 0)}</td><td class="num">${r.results.cycle_s == null ? "" : fmt(r.results.cycle_s, 1)}</td>`}
        <td>${r.kind === "external" ? "" : r.corrections.length || "none"}</td>
        <td>${r.pdf ? `<a class="link" href="${base}/${r.id}/pdf">⬇ PDF</a>` : ""} ${r.video ? `<a class="link" href="${base}/${r.id}/video">▶ Video</a>` : ""}</td>
        <td><button type="button" class="btn btn-outline small" data-rundel="${r.id}" title="Delete this run">✕</button></td></tr>`).join("")}</tbody></table></div>`
      : '<p class="note">No saved run yet.</p>');
  } catch (err) {
    el.innerHTML = `<p class="status error">${esc(err.message)}</p>`;
  }
}

function flowResult(r) {
  const s = r.summary, x = s.results || {};
  const row = (label, v, unit, d = 1) => (v == null ? "" : `<tr><td>${label}</td><td class="num">${fmt(v, d)}</td><td>${unit}</td></tr>`);
  return `${r.is_example ? '<p class="note"><b>Uses EXAMPLE flow data / rules.</b></p>' : ""}
    <h4>${s.corrections.length ? "Corrections required" : "No corrections required"}</h4>
    <ul>${s.corrections.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
    ${s.gate_design ? `<p><b>Designed gate</b> ${fmt(s.gate_design.width_mm, 2)} × ${fmt(s.gate_design.thk_mm, 2)} mm, ${s.gate_design.per_cavity} per cavity:
      shear ${fmt(s.gate_design.shear_1_s, 0)} 1/s${s.gate_design.max_shear_1_s ? ` (material limit ${fmt(s.gate_design.max_shear_1_s, 0)})` : ""}${s.gate_design.freeze_s != null
      ? ` · gate freezes after ${fmt(s.gate_design.freeze_s, 1)} s (needed ${fmt(s.gate_design.freeze_needed_s, 1)} s)` : ""}</p>` : ""}
    <p>Gate ${s.gates.map((g) => `(${g.at_mm.join(", ")})`).join(", ") || "-"} mm · ${esc(s.gate_note)} · machine <b>${esc(s.machine?.machine_id || (x.clamp_t ? "none large enough" : "-"))}</b>
      ${s.machine?.tonnage_t ? ` (${fmt(s.machine.tonnage_t)} t)` : ""}</p>
    <div class="table-wrap"><table class="cost-table"><tbody>
      ${row("Fill time", x.fill_time_s, "s", 3)}${row("Injection pressure", x.injection_bar, "bar", 0)}${row("Hold pressure in the cavity", x.hold_bar, "bar", 0)}
      ${row("Intensification pressure", x.intensification_bar, "bar", 0)}${row("Coolest flow front", x.front_temp_min_c, "°C", 0)}
      ${row("Cooling time", x.cooling_s, "s")}${row("Solidification time", x.solidification_s, "s")}${row("Cycle time", x.cycle_s, "s")}
      ${row("Clamp force", x.clamp_t, "t", 0)}${row("Weight on the cope", x.cope_weight_kg, "kg", 0)}${row("Shot weight", x.shot_weight_g, "g", 0)}
      ${row("Longest flow path", x.flow_length_mm, "mm", 0)}${row("Highest stretch ratio", x.stretch_max, "", 1)}${row("Thinnest wall after blowing", x.wall_min_mm, "mm", 2)}
    </tbody></table></div>
    <p><a class="link" href="/api/parts/${part.id}/sim-runs/${r.id}/pdf">⬇ PDF report with maps</a>
      ${r.video_file_id ? ` · <a class="link" href="/api/parts/${part.id}/sim-runs/${r.id}/video">▶ Video</a>` : ""}</p>`;
}

ROOT.addEventListener("toggle", (e) => {
  if (e.target.id === "flowBox" && e.target.open) loadRuns();
}, true);

ROOT.addEventListener("submit", async (e) => {
  if (e.target.id === "flowForm") {
    e.preventDefault();
    const f = e.target.elements;
    const gp = f.gate_point.value.trim();
    const body = { gates: Number(f.gates.value || 1), video: f.video.checked, gate_from: f.gate_from.value,
                   gate_point: gp ? gp.split(/[,;\s]+/).filter(Boolean).map(Number) : null };
    if (body.gate_point && (body.gate_point.length !== 3 || body.gate_point.some((v) => !Number.isFinite(v)))) {
      $("flowJob").innerHTML = '<p class="status error">Gate point: three numbers x, y, z in mm (or leave it empty).</p>';
      return;
    }
    $("flowOut").innerHTML = "";
    await runJob(`/api/parts/${part.id}/flow-simulation`, $("flowJob"), async (j) => {
      const r = await api(`/api/parts/${part.id}/sim-runs/${j.run_id}`);
      $("flowJob").innerHTML = "";
      $("flowOut").innerHTML = flowResult(r);
      loadRuns();
    }, body);
  }
  if (e.target.id === "simAttach") {
    e.preventDefault();
    try {
      await api(`/api/parts/${part.id}/sim-runs/external`, { method: "POST", body: new FormData(e.target) });
      e.target.reset();
      status($("simAttachStatus"), "Attached.");
      loadRuns();
    } catch (err) {
      status($("simAttachStatus"), err.message, "error");
    }
  }
});

ROOT.addEventListener("click", async (e) => {
  if (e.target.id === "simVideo") {
    await runJob(`/api/parts/${part.id}/simulation/video-job`, $("simVideoJob"), (j) => {
      $("simVideoJob").innerHTML = `<p>Video ready: <a class="link" href="/api/parts/${part.id}/sim-runs/${j.run_id}/video">▶ open / download</a>
        (saved under Flow simulation → Saved simulation runs).</p>`;
      loadRuns();
    });
  }
  const del = e.target.closest("[data-rundel]");
  if (del) {
    if (!confirm("Delete this saved simulation run (its PDF and video stay in the storage folder)?")) return;
    try {
      await api(`/api/parts/${part.id}/sim-runs/${del.dataset.rundel}`, { method: "DELETE" });
      loadRuns();
    } catch (err) {
      alert(err.message);
    }
  }
});


// ---------- stage 61: fin simulation (strip progression, collar forming checks and FEA, report + video) ----------
async function finSimLoad(p, msg) {
  const box = $("finSim");
  if (!box) return;
  let f;
  try { f = await api(`/api/parts/${p.id}/fin-sim`); } catch (err) { box.innerHTML = `<h4>Fin simulation</h4><p class="note">${esc(err.message)}</p>`; return; }
  if (part !== p) return;
  const ok = (x) => x ? '<span class="badge badge-approved">OK</span>' : '<span class="badge badge-rejected">FAIL</span>';
  const last = f.runs[0];
  box.innerHTML = `<h4>Fin simulation</h4>
    <p><button type="button" class="btn btn-primary small" id="finSimRun">Run fin simulation</button>
      <span class="note" id="finSimStatus">${esc(msg || "Strip progression, collar forming checks and collar forming FEA; report PDF and video, saved as a run.")}</span></p>
    <div class="table-wrap"><table class="cost-table"><thead><tr><th>Check (now)</th><th class="num">Value</th><th>Limit</th><th>Result</th><th>Formula</th></tr></thead><tbody>
      ${f.checks.map((c) => `<tr><td>${esc(c.name)}</td><td class="num">${fmt(c.value, 3)} ${esc(c.unit)}</td><td>${esc(c.limit)}</td><td>${ok(c.ok)}</td><td>${esc(c.formula)}${c.note ? ` · ${esc(c.note)}` : ""}</td></tr>`).join("")}</tbody></table></div>
    ${last ? `<p class="note"><b>Last run</b> ${esc((last.created_at || "").slice(0, 16).replace("T", " "))} by ${esc(last.created_by)}
      ${last.results && last.results.peeq_max != null ? ` · collar FEA: plastic strain ${fmt(last.results.peeq_max, 3)}, thinning ${fmt(last.results.thinning_max_pct, 1)} %` : ""}
      ${last.corrections.length ? ` · <b>check: ${last.corrections.map(esc).join(", ")}</b>` : " · no correction required"}
      · <a class="link" href="/api/parts/${p.id}/sim-runs/${last.id}/pdf">⬇ Report (PDF)</a> · <a class="link" href="/api/parts/${p.id}/sim-runs/${last.id}/video">▶ Strip video</a></p>` : ""}`;
}

document.addEventListener("click", async (e) => {
  if (e.target.id !== "finSimRun" || !part) return;
  const p = part;
  try {
    let job = await api(`/api/parts/${p.id}/fin-sim`, { method: "POST" });
    e.target.disabled = true;
    while (job.status === "queued" || job.status === "running") {
      $("finSimStatus").textContent = `${job.pct}% · ${job.text}`;
      await new Promise((r) => setTimeout(r, 1500));
      job = await api(`/api/parts/${p.id}/sim-jobs/${job.id}`);
    }
    if (part === p) finSimLoad(p, job.status === "failed" ? `Fin simulation failed: ${job.error}` : `Done in ${fmt(job.elapsed_s, 0)} s.`);
  } catch (err) { $("finSimStatus").textContent = err.message; }
});

// ---------- stage 60: fin parts (heat-exchanger fin pack) - fin inputs, fin die design, FEA on the part panel ----------
const FIN_FILES = [["po-pack.pdf", "PO pack (PDF)"], ["drawings.pdf", "All drawings (PDF)"], ["strip.pdf", "Strip layout (PDF)"], ["strip.dxf", "Strip layout (DXF)"],
  ["fin.pdf", "Fin drawing (PDF)"], ["fin.dxf", "Fin (DXF)"], ["fin.step", "Fin (STEP)"], ["drawings-dxf.zip", "Die part drawings (DXF, ZIP)"],
  ["die.step", "3D fin die (STEP)"], ["die.stl", "3D fin die (STL)"], ["viewer.html", "🧊 3D viewer"], ["bom.xlsx", "Die BOM (Excel)"], ["all.zip", "Release pack (ZIP)"]];
const FIN_READ = { tube_od_mm: "Tube Ø", hole_d_mm: "Collar Ø", row_pitch_mm: "Row pitch", hole_pitch_mm: "Hole pitch", fin_rows: "Fin rows", fin_holes: "Holes per fin",
  staggered: "Staggered", foil_t_mm: "Foil thickness", fpi: "FPI", pattern: "Pattern" };

async function finLoad(p) {
  const box = $("finBox");
  if (!box) return;
  const [f, d, fea] = await Promise.all([api(`/api/parts/${p.id}/fin`).catch((e) => ({ ok: false, problem: e.message })),
    api(`/api/parts/${p.id}/fin-design`).catch((e) => ({ error: e.message })), api(`/api/parts/${p.id}/fin-fea`).catch((e) => ({ error: e.message }))]);
  if (part !== p) return;
  const s = f.spec || {}, typed = f.typed || {}, read = f.read || {};
  const field = (k) => { const [label, unit, , lo, hi] = (f.spec_fields || {})[k] || [k, ""];
    return `<label>${esc(label)} (${esc(unit)}) <input type="number" step="any" min="${lo}" max="${hi}" name="${k}" value="${typed[k] ?? ""}" placeholder="${s[k] ?? ""}" /></label>`; };
  const keys = ["tube_od_mm", "hole_d_mm", "row_pitch_mm", "hole_pitch_mm", "fin_rows", "fin_holes", "foil_t_mm", "fpi", "die_rows", "progressions", "foil_width_mm",
    "pack_length_mm", "spm", "foil_kg_per_ac_set", "tools_count", "die_set_l_mm", "die_set_w_mm", "shut_h_mm"];
  box.innerHTML = `<h4>Fin die (heat-exchanger fin pack) · one part = one fin pack</h4>
    ${f.ok ? "" : `<p class="warn">${esc(f.problem)}</p>`}
    ${f.read ? `<p class="note"><b>Read from ${esc(read.source || "the part file")}</b>: ${Object.entries(FIN_READ).filter(([k]) => k in read).map(([k, l]) =>
        `${(read.check || []).includes(k) ? "⚠ " : ""}${esc(l)} ${read[k] == null ? "–" : esc(String(read[k]))}`).join(" · ")}.
      ${f.proposal ? `<br>Die size proposed: ${esc(f.proposal.how)}.` : ""} Blank fields below use these values; type a value to change it.</p>` : ""}
    <form id="finForm" class="grid3" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px 12px">
      <label>Fin pattern <select name="pattern"><option value="">${esc(s.pattern || "from the file")}</option>${(f.patterns || []).map((x) => `<option ${typed.pattern === x ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
      <label>Fin press <select name="press"><option value="">Default (${esc(f.default_press || "")})</option><option value="auto" ${typed.press === "auto" ? "selected" : ""}>Smallest that fits</option>
        ${(f.presses || []).map((x) => `<option ${typed.press === x ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
      ${keys.map(field).join("")}
      <div class="dialog-actions" style="grid-column:1/-1"><button type="submit" class="btn btn-primary small">Save fin inputs (recalculates)</button>
        <label class="note">Fin drawing without a STEP (DXF / PDF): <input type="file" id="finDrawing" accept=".dxf,.pdf" /></label>
        <span class="status" id="finStatus"></span></div></form>
    ${d.error ? `<p class="note">${esc(d.error)}</p>` : `<h4>Fin die design · ${esc(d.prefix)}</h4>
      <p class="note">Die ${fmt(d.dims.die_l, 0)} × ${fmt(d.dims.die_w, 0)} mm on die set <b>${fmt(d.dims.base_l, 0)} × ${fmt(d.dims.base_w, 0)} × ${fmt(d.dims.shut_h, 0)} mm</b>
        (die height in closed condition), weight <b>${fmt(d.dims.weight_kg, 0)} kg</b>${d.dims.target_kg ? ` (your reference die ${fmt(d.dims.target_kg, 0)} kg)` : ""}, ${d.stations.length} stations
        (${d.stations.map((x) => esc(x.name)).join(" → ")}), press ${esc(d.press || "-")}.</p>
      <p class="downloads">${FIN_FILES.map(([k, l]) => `<a class="btn btn-outline small" href="/api/parts/${p.id}/fin-design/${k}" ${k === "viewer.html" ? 'target="_blank"' : ""}>${esc(l)}</a>`).join(" ")}</p>
      <details><summary class="link">Die parts and drawings (${d.parts.length})</summary><div class="table-wrap"><table class="cost-table"><thead><tr><th>Drawing</th><th>Part</th><th class="num">Qty</th><th>Material</th><th>Hardness</th><th>Size (mm)</th></tr></thead><tbody>
        ${d.parts.map((x) => `<tr><td>${esc(x.drawing)}</td><td>${esc(x.name)}</td><td class="num">${fmt(x.qty, 0)}</td><td>${esc(x.material)}</td><td>${esc(x.hardness)}</td><td>${x.dims.map((v) => fmt(v, 2)).join(" × ")}</td></tr>`).join("")}</tbody></table></div></details>`}
    <div id="finFea">${finFeaHtml(p, fea)}</div>
    <div id="finSim"><h4>Fin simulation</h4><p class="note">Loading…</p></div>`;
  finSimLoad(p);
  $("finForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target), body = {};
    for (const [k, v] of fd.entries()) if (v !== "") body[k] = ["pattern", "press"].includes(k) ? v : Number(v);
    try { await api(`/api/parts/${p.id}/fin`, { method: "PUT", body: JSON.stringify(body) }); await openPart(p.id); }
    catch (err) { status($("finStatus"), err.message, "error"); }
  });
  $("finDrawing").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData(); fd.append("file", file);
    try { await api(`/api/parts/${p.id}/fin/drawing`, { method: "POST", body: fd }); await openPart(p.id); }
    catch (err) { status($("finStatus"), err.message, "error"); }
  });
}

function finFeaHtml(p, f) {
  if (!f || f.error) return `<h4>FEA at the full press capacity</h4><p class="note">${esc((f || {}).error || "")}</p>`;
  const plates = f.runs.filter((r) => r.kind === "plate");
  const pr = (f.runs.find((r) => r.kind === "punches") || {}).result;
  const punches = pr ? pr.punches : f.punches_now || [];
  const ok = (x) => x ? '<span class="badge badge-approved">OK</span>' : '<span class="badge badge-rejected">FAIL</span>';
  return `<h4>FEA at the full press capacity</h4>
    <p><button type="button" class="btn btn-primary small" id="finFeaRun" ${f.available.available ? "" : "disabled"}>Run FEA</button>
      <span class="note" id="finFeaStatus">${esc(f.available.available ? (f.out_of_date ? "The fin spec changed since the last FEA: run it again." : plates.length ? `Last run ${plates[0].at} by ${plates[0].by || "-"}` : "Not run yet (a few minutes in the background).") : f.available.message)}</span></p>
    ${plates.length ? `<p class="note">${esc(plates[0].result.force_how)}</p><div class="table-wrap"><table class="cost-table"><thead><tr><th>Part</th><th class="num">Deflection mm (limit)</th><th class="num">von Mises MPa (limit)</th><th>Result</th><th>Suggestion</th><th></th></tr></thead><tbody>
      ${plates.map((r) => `<tr><td>${esc(r.name)}</td><td class="num">${fmt(r.result.max_deflection_mm, 4)} (${fmt(r.result.limit_deflection_mm, 3)})</td><td class="num">${fmt(r.result.max_von_mises_mpa, 1)} (${fmt(r.result.limit_stress_mpa, 0)})</td>
        <td>${ok(r.result.ok)}</td><td>${esc((r.result.suggest || {}).text || "")}</td><td><a class="link" target="_blank" href="/api/parts/${p.id}/fin-fea/${r.id}.png">picture</a></td></tr>`).join("")}</tbody></table></div>` : ""}
    ${punches.length ? `<div class="table-wrap"><table class="cost-table"><thead><tr><th>Punch (buckling)</th><th class="num">Ø × free mm</th><th class="num">Load N</th><th class="num">Buckling N</th><th class="num">Safety (min)</th><th>Result</th><th>Suggestion</th></tr></thead><tbody>
      ${punches.map((x) => `<tr><td>${esc(x.name)}</td><td class="num">${fmt(x.d_mm, 2)} × ${fmt(x.free_mm, 1)}</td><td class="num">${fmt(x.load_n, 0)}</td><td class="num">${fmt(x.buckling_n, 0)}</td>
        <td class="num">${fmt(x.safety, 1)} (${fmt(x.limits.sf_min, 0)})</td><td>${ok(x.ok)}</td><td>${esc(x.suggest || "")}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
}

document.addEventListener("click", async (e) => {
  if (e.target.id !== "finFeaRun" || !part) return;
  const p = part;
  try {
    let job = await api(`/api/parts/${p.id}/fin-fea`, { method: "POST" });
    e.target.disabled = true;
    while (job.status === "queued" || job.status === "running") {
      $("finFeaStatus").textContent = `${job.pct}% · ${job.text}`;
      await new Promise((r) => setTimeout(r, 1500));
      job = await api(`/api/parts/${p.id}/sim-jobs/${job.id}`);
    }
    const f = await api(`/api/parts/${p.id}/fin-fea`);
    if (part === p) { $("finFea").innerHTML = finFeaHtml(p, f); if (job.status === "failed") $("finFeaStatus").textContent = `FEA failed: ${job.error}`; }
  } catch (err) { $("finFeaStatus").textContent = err.message; }
});


function unscrewName(k) {   // R6 stage 82b: unscrewing core drives
  return { rack: "Rack and gear (driven by the mould opening)", servo: "Electric servo motor with gears", hydraulic: "Hydraulic motor with gears" }[k] || k || "";
}
