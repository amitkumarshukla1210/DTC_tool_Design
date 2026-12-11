// Assembly part page (stage 72a): Joints (editable, Excel, from the 3D), Line (takt, stations, layout) and the landed cost
// build-up (children by group; stage 72b: Fixtures, one per station, with 3D / drawing / BOM, value-add, R&D, overhead, profit, packing, logistics). Every number opens its trace.
window.AssyTab = (function () {
  const $ = (id) => document.getElementById(id);
  const api = (...a) => window.DTC.api(...a);
  const status = (...a) => window.DTC.status(...a);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const num = (v, d = 2) => (v == null ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d }));
  const BUILD = [["children_cost", "Child parts (made + bought + sub-assemblies)"], ["joining_cost", "Joining / assembly line"],
    ["consumables_cost", "Consumables"], ["calc:fixture_amortisation", "Fixture amortisation"], ["calc:rejection_cost", "Rejection"],
    ["calc:overhead", "Overhead"], ["calc:rd_cost", "R&D / engineering"], ["calc:profit", "Profit"], ["calc:packing", "Packing"],
    ["calc:ex_works", "Ex-works price"], ["calc:logistics", "Logistics to the plant"]];
  let view = null;     // GET /joints
  let rows = [];       // joint rows being edited

  const blocks = () => `
    <div class="card" id="assyJoints" data-tab="joints"><p class="note">Loading joints…</p></div>
    <div class="card" id="assyLine" data-tab="line"><p class="note">Loading the line…</p></div>
    <div class="card" id="assyFix" data-tab="fixture"><p class="note">Loading the fixtures…</p></div>
    <div class="card" id="assyCost" data-tab="costing"><p class="note">Loading the assembly cost…</p></div>`;

  async function load(p) {
    if (!p || !p.is_assembly || !$("assyJoints")) return;
    const get = (u) => api(u).catch((err) => ({ problem: err.message }));
    const [j, s] = await Promise.all([get(`/api/parts/${p.id}/joints`), get(`/api/parts/${p.id}/piece-cost`)]);
    if (part !== p || !$("assyJoints")) return;
    view = j.problem ? null : j;
    p.piece = s.problem ? null : s;
    rows = view ? view.joints.map((x) => ({ ...x })) : [];
    jointsBox(p, j.problem);
    lineBox(p);
    fixBox(p);
    costBox(p);
    window.PartTabs?.header();
  }

  const tr = (p) => p.piece?.live || p.piece?.latest?.trace || null;
  const tv = (t, id, text) => (t && t.nodes[id] ? `<button type="button" class="tv" data-piecetrace="${esc(id)}">${text}</button>` : text);

  function jointsBox(p, problem) {
    const box = $("assyJoints");
    if (problem) { box.innerHTML = `<h3 class="block-title" style="margin-top:0">Joints</h3><p class="status error">${esc(problem)}</p>`; return; }
    const t = tr(p), aj = Object.fromEntries((t?.assembly?.joints || []).map((x) => [x.n, x]));
    const procOpts = (v) => view.processes.map((x) => `<option value="${esc(x.code)}" ${x.code === v ? "selected" : ""}>${esc(x.name)}</option>`).join("");
    const contactOpts = (v) => ['', ...view.contacts].map((c) => `<option ${c === (v || "") ? "selected" : ""}>${esc(c)}</option>`).join("");
    box.innerHTML = `<h3 class="block-title" style="margin-top:0">Joints <span class="note">(welds, screws, press-fits, windings …)</span></h3>
      <p class="note">${view.saved ? "Your joint list is used (typed or Excel)." : "Proposed from the 3D: parts touching (seam, butt, lap) and fasteners, process from Mould &amp; die database → Joint rules."}
        ${esc(view.detected_note)}. Length is used by length processes (seam ÷ speed), count by count processes (time per joint). Change any row, add or remove rows, then save.</p>
      <form id="assyJointForm"><div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Joint</th><th>Part A</th><th>Part B</th>
        <th>Contact</th><th>Process</th><th class="num">Length mm</th><th class="num">Count</th><th class="num">Sides</th><th>Source</th>
        <th class="num">Time s</th><th class="num">Cost</th><th></th></tr></thead><tbody>
        ${rows.map((r, i) => { const done = aj[i + 1]; return `<tr data-row="${i}">
          <td><input name="jid" value="${esc(r.id)}" style="width:52px" aria-label="Joint" /></td>
          <td><input name="a" value="${esc(r.a)}" style="width:130px" aria-label="Part A" /></td>
          <td><input name="b" value="${esc(r.b)}" style="width:130px" aria-label="Part B" /></td>
          <td><select name="contact" aria-label="Contact">${contactOpts(r.contact)}</select></td>
          <td><select name="process" aria-label="Process">${procOpts(r.process)}</select></td>
          <td class="num"><input type="number" min="0" step="any" name="length_mm" value="${r.length_mm ?? 0}" style="width:76px" aria-label="Length" /></td>
          <td class="num"><input type="number" min="0" step="any" name="count" value="${r.count ?? 0}" style="width:60px" aria-label="Count" /></td>
          <td class="num"><input type="number" min="0.5" step="any" name="sides" value="${r.sides ?? 1}" style="width:48px" aria-label="Sides" /></td>
          <td>${esc(r.source || "typed")}${r.rule ? ` · rule ${esc(r.rule)}` : ""}</td>
          <td class="calc num">${done ? tv(t, done.time_node, num(done.time_s, 1)) : "—"}</td>
          <td class="calc num">${done ? tv(t, done.node, num(done.cost, 2)) : "—"}</td>
          <td><button type="button" class="btn-link" data-assy-del="${i}" aria-label="Remove joint ${esc(r.id)}">remove</button></td></tr>`; }).join("")
          || '<tr><td colspan="12" class="empty">No joints yet: add rows or upload the Excel joint list.</td></tr>'}
      </tbody></table></div>
      <div class="grid2" style="margin-top:8px">
        <label>Fixture cost (${esc(t?.currency || "INR")}, all weld / assembly fixtures) <input type="number" min="0" step="any" name="fixture_cost"
          value="${view.fixture_cost ?? ""}" placeholder="blank = fixture rules (Fixtures tab)" /></label></div>
      <div class="dialog-actions"><button type="button" class="btn btn-outline small" id="assyAdd">Add joint</button>
        ${view.saved ? '<button type="button" class="btn btn-outline small" id="assyFrom3d">Use the joints from the 3D</button>' : ""}
        <span class="spacer"></span><button type="submit" class="btn btn-primary small">Save joints and calculate</button></div>
      <p class="status" id="assyStatus"></p></form>
      <p class="note downloads"><b>Excel joint list</b>: <a class="link" href="/api/parts/${p.id}/joints/template.xlsx">download (current list + process codes)</a> ·
        <label class="btn btn-outline small" style="display:inline-block">Upload filled list <input type="file" id="assyExcel" accept=".xlsx" hidden /></label></p>
      ${!view.detect_error && view.saved ? `<details><summary class="note">Joints found in the 3D (${view.detected.length})</summary><div class="table-wrap"><table class="cost-table" data-nofilter>
        <thead><tr><th>Joint</th><th>Parts</th><th>Contact</th><th>Process (rule)</th><th class="num">Length mm</th><th class="num">Count</th></tr></thead><tbody>
        ${view.detected.map((x) => `<tr><td>${esc(x.id)}</td><td>${esc(x.a)}${x.b ? " – " + esc(x.b) : ""}</td><td>${esc(x.contact)}</td><td>${esc(x.process)}${x.rule ? ` (${x.rule})` : ""}</td>
          <td class="num">${num(x.length_mm, 0)}</td><td class="num">${num(x.count, 0)}</td></tr>`).join("")}</tbody></table></div></details>` : ""}`;
  }

  function lineBox(p) {
    const box = $("assyLine"), t = tr(p), a = t?.assembly;
    if (!a) { box.innerHTML = `<h3 class="block-title" style="margin-top:0">Line balancing</h3><p class="note">${esc(p.piece?.problem || "Calculate the assembly cost first.")}</p>`; return; }
    const peak = Math.max(a.takt_s, ...a.stations.map((s) => s.cycle_s)) || 1;
    box.innerHTML = `<h3 class="block-title" style="margin-top:0">Line balancing and station layout</h3>
      <div class="pp-tiles" style="margin-bottom:8px">
        <span class="pp-tile"><span>Takt time</span><b>${tv(t, "line:takt_s", num(a.takt_s, 1) + " s")}</b></span>
        <span class="pp-tile"><span>Line cycle (slowest station)</span><b>${tv(t, "line:cycle_s", num(a.cycle_s, 1) + " s")}</b></span>
        <span class="pp-tile"><span>Line balance</span><b>${tv(t, "line:balance_pct", num(a.balance_pct, 0) + " %")}</b></span>
        <span class="pp-tile"><span>Stations / operators</span><b>${a.stations.reduce((s, x) => s + x.parallel, 0)} / ${num(a.stations.reduce((s, x) => s + x.parallel * x.operators, 0), 1)}</b></span></div>
      <div class="assy-layout" role="img" aria-label="Station layout: work time of each station against the takt time">
        ${a.stations.map((s) => `<div class="assy-st"><div class="assy-bar-wrap"><div class="assy-bar" style="height:${Math.max(4, s.cycle_s / peak * 100)}%"></div>
          <div class="assy-takt" style="bottom:${a.takt_s / peak * 100}%"></div></div>
          <b>S${s.no}${s.parallel > 1 ? ` ×${s.parallel}` : ""}</b><span>${esc(s.machine_id)}</span><span>${num(s.cycle_s, 1)} s</span></div>`).join("")}</div>
      <p class="note">Red line = takt ${num(a.takt_s, 1)} s (${num(a.annual_volume, 0)} assemblies a year, Parameters working days × shifts × hours × OEE).</p>
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Station</th><th>Machine</th><th>Joints</th><th class="num">Work s</th>
        <th class="num">Parallel</th><th class="num">Cycle s</th><th class="num">Operators</th><th class="num">Cost / piece</th></tr></thead><tbody>
        ${a.stations.map((s) => `<tr><td>S${s.no}</td><td>${esc(s.machine_id)}</td><td>${esc(s.joints.join(", "))}</td><td class="num">${num(s.time_s, 1)}</td>
          <td class="num">${s.parallel}</td><td class="num">${num(s.cycle_s, 1)}</td><td class="num">${num(s.operators * s.parallel, 1)}</td>
          <td class="calc num">${tv(t, s.node, num(s.cost, 2))}</td></tr>`).join("")}
        <tr class="total"><td colspan="7">Joining / assembly line per piece</td><td class="calc num">${tv(t, "joining_cost", num(t.nodes.joining_cost?.value, 2))}</td></tr></tbody></table></div>
      <p class="note downloads"><b>Assembly costing report</b> (build-up, child parts by group, joints, line and station layout):
        <a class="link" href="/api/parts/${p.id}/part-costing.pdf">PDF</a></p>`;
  }

  function fixBox(p) {
    const box = $("assyFix"), t = tr(p), a = t?.assembly;
    if (!box) return;
    const title = '<h3 class="block-title" style="margin-top:0">Weld / assembly fixtures <span class="note">(one per station)</span></h3>';
    if (!a) { box.innerHTML = `${title}<p class="note">${esc(p.piece?.problem || "Calculate the assembly cost first.")}</p>`; return; }
    const fx = a.fixtures || [], cur = t.currency, lat = p.piece?.latest, stored = !!lat?.trace?.assembly?.fixtures;
    const base = `/api/parts/${p.id}/fixtures`;
    const dl = (f) => stored ? `<a class="link" href="${base}/${f.no}/step">STEP</a> · <a class="link" href="${base}/${f.no}/pdf">PDF</a> · <a class="link" href="${base}/${f.no}/dxf">DXF</a>` : "store first";
    const used = t.nodes["fixtures_cost"] || t.nodes["in:fixture_cost"];
    box.innerHTML = `${title}
      <div class="pp-tiles" style="margin-bottom:8px">
        <span class="pp-tile"><span>Fixtures (${a.fixture_typed ? "typed" : "rules"})</span><b>${used ? tv(t, t.nodes["fixtures_cost"] ? "fixtures_cost" : "in:fixture_cost", num(a.fixture_cost, 0) + " " + esc(cur)) : "—"}</b></span>
        <span class="pp-tile"><span>Per assembly (amortised)</span><b>${tv(t, "calc:fixture_amortisation", num(t.nodes["calc:fixture_amortisation"]?.value, 4))}</b></span>
        <span class="pp-tile"><span>Stations with a fixture</span><b>${fx.length} of ${a.stations.length}</b></span></div>
      <p class="note">Each station that holds two or more parts gets a fixture designed from the 3D: base plate (parts outline + margin), rest pads under the
        parts at the base level, locators on two sides, toggle clamps on the outer side (pneumatic on robotic stations) — clamp arms only reach over the
        outer edge, so the joints stay clear for the torch. Its BOM drives the cost (scope fixture: plate steel, machining, standard parts, design /
        build / try-out hours, robotic factor, tool overhead and profit) × copies for stations in parallel. Each station is also a line of the
        project CAPEX plan.${a.fixture_typed ? " <b>The fixture cost typed on the Joints tab replaces the rules.</b>" : ""}</p>
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Station</th><th>Parts held</th><th class="num">Plate mm</th>
        <th class="num">Pads</th><th class="num">Locators</th><th class="num">Clamps</th><th class="num">Copies</th><th class="num">One set</th><th class="num">Total</th><th>Files</th></tr></thead><tbody>
        ${fx.map((f) => { const l = f.layout, pl = l.plate; return `<tr><td>S${f.no} · ${esc(l.machine_id)}${l.robotic ? ' <span class="badge">robot</span>' : ""}</td>
          <td>${esc(l.names.join(", "))}${l.notes.length ? `<div class="note">${l.notes.map(esc).join("; ")}</div>` : ""}</td>
          <td class="num">${num(pl[3] - pl[0], 0)} × ${num(pl[4] - pl[1], 0)}</td><td class="num">${l.pads.length}</td><td class="num">${l.locators.length}</td>
          <td class="num">${l.clamps.length}</td><td class="num">${num(f.copies, 0)}</td><td class="calc num">${tv(t, `fx${f.no}:calc:fixture_each`, num(f.each, 0))}</td>
          <td class="calc num">${tv(t, f.node, num(f.total, 0))}${f.is_example ? " •" : ""}</td><td>${dl(f)}</td></tr>`; }).join("")
          || '<tr><td colspan="10" class="empty">No station holds two or more parts: no fixture.</td></tr>'}
        ${fx.length ? `<tr class="total"><td colspan="8">Σ station fixtures (${esc(cur)})</td><td class="calc num">${tv(t, "fixtures_cost", num(fx.reduce((s, f) => s + f.total, 0), 0))}</td><td></td></tr>` : ""}</tbody></table></div>
      ${fx.map((f) => `<details><summary class="note">S${f.no} fixture BOM (${f.bom.length} lines)</summary><div class="table-wrap"><table class="cost-table" data-nofilter>
        <thead><tr><th>#</th><th>Item</th><th>Specification</th><th>Code / make</th><th class="num">Qty</th><th class="num">Price each</th></tr></thead><tbody>
        ${f.bom.map((r) => `<tr><td>${r.item}</td><td>${esc(r.name)}</td><td>${esc(r.spec)}</td><td>${esc((r.code + " " + r.make).trim() || "made")}</td><td class="num">${r.qty}</td>
          <td class="num">${r.price != null ? `${num(r.price, 0)} ${esc(r.currency)}${r.is_example ? " · EXAMPLE" : ""}` : "—"}</td></tr>`).join("")}</tbody></table></div></details>`).join("")}
      ${fx.length ? `<p class="note downloads"><b>All fixtures</b>: ${stored ? `<a class="link" href="${base}/pack.zip">release pack (ZIP: STEP, drawings, BOM)</a> ·
        <a class="link" href="${base}/bom.xlsx">BOM and cost (Excel)</a>` : "store the assembly cost (Part costing tab) to download the files"}</p>` : ""}`;
  }

  function costBox(p) {
    const box = $("assyCost"), t = tr(p), a = t?.assembly;
    if (!a) { box.innerHTML = `<h3 class="block-title" style="margin-top:0">Assembly cost (landed)</h3><p class="status error">${esc(p.piece?.problem || "")}</p>`; return; }
    const cur = t.currency, lat = p.piece?.latest;
    const groups = {};
    for (const c of a.children) {
      const g = c.is_assembly ? "Sub-assemblies" : /buy price/.test(c.source) ? "Bought-out" : "Made parts";
      (groups[g] = groups[g] || []).push(c);
    }
    box.innerHTML = `<h3 class="block-title" style="margin-top:0">Assembly cost · landed ${t.is_example ? '<span class="badge badge-example">EXAMPLE</span>' : ""}</h3>
      <div class="pp-tiles" style="margin-bottom:8px">
        <span class="pp-tile"><span>Value-add</span><b>${tv(t, "calc:value_add", num(a.figures.value_add))}</b></span>
        <span class="pp-tile"><span>Roll-up (children + value-add)</span><b>${tv(t, "calc:rollup_cost", num(a.figures.rollup))}</b></span>
        <span class="pp-tile"><span>Ex-works</span><b>${tv(t, "calc:ex_works", num(a.figures.ex_works))}</b></span>
        <span class="pp-tile"><span>Landed cost / piece (${esc(cur)})</span><b>${tv(t, t.root, num(t.value))}</b></span></div>
      <p class="note">${p.piece.outdated ? `<span class="badge missing">${esc(p.piece.outdated)}</span> ` : ""}${lat ? `Stored version ${lat.version}.` : "Not stored yet."}
        Overhead and profit are on the value-add only (Parameters assembly / markup_on_children = 0); R&amp;D is % of the cost before profit.</p>
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Cost element</th><th class="num">${esc(cur)} / piece</th><th class="num">Share</th></tr></thead><tbody>
        ${BUILD.map(([k, l]) => t.nodes[k] ? `<tr${k === "calc:ex_works" ? ' class="total"' : ""}><td>${esc(l)}</td><td class="calc num">${tv(t, k, num(t.nodes[k].value))}</td>
          <td class="num">${num(t.nodes[k].value / t.value * 100, 1)} %</td></tr>` : "").join("")}
        <tr class="total"><td>Landed cost per assembly</td><td class="calc num">${tv(t, t.root, num(t.value))}</td><td class="num">100 %</td></tr></tbody></table></div>
      <h4 class="block-title">Child parts by group</h4>
      <div class="table-wrap"><table class="cost-table" data-nofilter><thead><tr><th>Part</th><th class="num">Qty</th><th class="num">Each</th><th class="num">Total</th><th>Comes from</th></tr></thead><tbody>
        ${Object.entries(groups).map(([g, list]) => `<tr class="total"><td colspan="3">${esc(g)}</td><td class="num">${num(list.reduce((s, c) => s + c.cost * c.quantity, 0))}</td><td></td></tr>
          ${list.map((c) => { const i = a.children.indexOf(c) + 1; return `<tr class="clickable" data-open="${c.part_id}"><td>${esc(c.part_code)} · ${esc(c.name)}</td><td class="num">${num(c.quantity, 0)}</td>
            <td class="calc num">${tv(t, `ch${i}:cost`, num(c.cost))}</td><td class="num">${num(c.cost * c.quantity)}</td><td class="note">${esc(c.source)}${c.is_example ? " · EXAMPLE" : ""}</td></tr>`; }).join("")}`).join("")}
      </tbody></table></div>
      <div class="dialog-actions"><a class="btn btn-outline small" href="/api/parts/${p.id}/part-costing.pdf">Assembly costing report (PDF)</a>
        <a class="btn btn-outline small" href="/api/parts/${p.id}/piece-cost/export.xlsx">Full trace (Excel)</a>
        <span class="spacer"></span><button type="button" class="btn btn-primary small" id="assyStore">Calculate and store</button></div>
      <p class="status" id="assyCostStatus"></p>`;
  }

  function readRows() {
    return [...document.querySelectorAll("#assyJointForm tr[data-row]")].map((trw) => {
      const g = (n) => trw.querySelector(`[name="${n}"]`).value;
      const old = rows[Number(trw.dataset.row)] || {};
      return { ...old, id: g("jid"), a: g("a"), b: g("b"), contact: g("contact"), process: g("process"),
        length_mm: Number(g("length_mm") || 0), count: Number(g("count") || 0), sides: Number(g("sides") || 1),
        source: old.source === "3d" || old.source === "excel" ? old.source : "typed" };
    });
  }

  async function save(body, msg) {
    try {
      const r = await api(`/api/parts/${part.id}/joints`, { method: "PUT", body: JSON.stringify(body) });
      await load(part);
      status($("assyStatus"), msg || r.message, r.stored === false && r.version == null ? "error" : "ok");
    } catch (err) { status($("assyStatus"), err.message, "error"); }
  }

  document.addEventListener("click", async (e) => {
    if (!part?.is_assembly) return;
    const del = e.target.closest("[data-assy-del]");
    if (del) { rows = readRows(); rows.splice(Number(del.dataset.assyDel), 1); jointsBox(part); return; }
    if (e.target.id === "assyAdd") {
      rows = readRows();
      rows.push({ id: `J${rows.length + 1}`, a: "", b: "", contact: "", process: view.processes[0]?.code, length_mm: 0, count: 1, sides: 1, source: "typed" });
      jointsBox(part);
      return;
    }
    if (e.target.id === "assyFrom3d") return save({ joints: [], reason: "back to the joints from the 3D" }, "The joints from the 3D are used again.");
    if (e.target.id === "assyStore") {
      try {
        const r = await api(`/api/parts/${part.id}/piece-cost`, { method: "POST", body: JSON.stringify({}) });
        await load(part);
        status($("assyCostStatus"), r.message, "ok");
      } catch (err) { status($("assyCostStatus"), err.message, "error"); }
    }
  });
  document.addEventListener("submit", (e) => {
    if (e.target.id !== "assyJointForm") return;
    e.preventDefault();
    const fx = new FormData(e.target).get("fixture_cost");
    save({ joints: readRows(), fixture_cost: fx === "" ? null : Number(fx), reason: "joints changed on the Joints tab" });
  });
  document.addEventListener("change", async (e) => {
    if (e.target.id !== "assyExcel" || !e.target.files.length) return;
    const fd = new FormData();
    fd.append("file", e.target.files[0]);
    try {
      const res = await fetch(`/api/parts/${part.id}/joints/excel`, { method: "POST", body: fd, credentials: "same-origin" });
      const r = await res.json();
      if (!res.ok) throw new Error(r.detail || res.statusText);
      await load(part);
      status($("assyStatus"), `${r.rows} joints uploaded. ${r.message}`, "ok");
    } catch (err) { status($("assyStatus"), err.message, "error"); }
  });

  return { blocks, load };
})();
