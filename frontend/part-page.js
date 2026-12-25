// Part page (stage 71c): one part in its own browser tab, its blocks in tabs. parts.js draws every block exactly as in the
// part panel (same forms, buttons, traces, downloads); each block carries data-tab and is moved here into its tab, so no
// output or feature is lost: a block without a tab lands in Input. Tabs with nothing for the part's process are hidden.
window.PartTabs = (function () {
  // stage 73: five main tabs; Tool & mould parts and Output have a second row (each block keeps its own data-tab key)
  const SUB = {
    input: "Input data", joints: "Joints", line: "Line balancing", fixture: "Fixtures", analysis: "Design analysis", design: "Tool design", strip: "Strip layout",
    sim: "Simulation", fea: "FEA analysis", tool: "Tool / mould cost", gross: "Gross weight", bom: "Tool BOM", files: "Files",
    costing: "Part costing", pack: "Output pack", revisions: "Revisions", history: "History",
  };
  const GROUPS = [["input", "Input data", ["input"]], ["tool", "Tool & mould parts", ["analysis", "design", "strip", "sim", "fea", "tool", "gross", "joints", "line", "fixture"]],
    ["bom", "Tool BOM", ["bom"]], ["output", "Output", ["files", "costing", "pack"]], ["revisions", "Revisions", ["revisions"]],
    ["history", "History", ["history"]]];
  const TABS = Object.entries(SUB);
  const groupOf = (k) => (GROUPS.find((g) => g[2].includes(k)) || GROUPS[0]);
  const lastSub = {};
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const inr = (v, d = 2) => (v == null ? "—" : `₹ ${Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d })}`);
  const lakh = (v) => (v == null ? "—" : v >= 1e5 ? `₹ ${(v / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 2 })} lakh` : inr(v, 0));
  let active = new URLSearchParams(location.search).get("tab") || "input";
  let rev = null;               // revision shown (null = current)

  function panes() {
    let box = $("ppPanes");
    if (!box.children.length) {
      box.innerHTML = TABS.map(([k]) => `<div class="pp-pane" data-pane="${k}" role="tabpanel" id="pane-${k}" hidden></div>`).join("");
    }
    return Object.fromEntries([...box.children].map((el) => [el.dataset.pane, el]));
  }

  // fresh = the part was drawn again (openPart): the old blocks go; else only blocks added since (tool design boxes) move
  function layout(fresh) {
    if (!$("ppPanes")) return;
    const ps = panes();
    if (fresh) Object.values(ps).forEach((p) => { p.innerHTML = ""; });
    const body = $("panelBody");
    for (const el of document.querySelectorAll("#panelBody [data-tab], #ppPanes [data-tab]")) {
      const want = ps[el.dataset.tab] ? el.dataset.tab : "input";
      if (el.closest(".pp-pane")?.dataset.pane !== want || el.parentElement === body) ps[want].appendChild(el);
    }
    for (const el of [...body.children]) ps.input.appendChild(el);       // anything without a tab: kept, in Input
    for (const el of document.querySelectorAll("#ppPanes details#tdBox, #ppPanes details.tool-bom-table")) el.open = true;
    window.PartExtra?.blocks(ps, part);
    extras(ps);
    tabs();
    header();
    if (fresh) start(active);       // the page opened (or the part was drawn again) on this tab: its kept results show
  }

  // what a tab shows before its blocks exist (FEA needs the tool design)
  function extras(ps) {
    if (!part || part.is_assembly) return;
    const hasTool = !!document.getElementById("tdRun");
    if (hasTool && !ps.fea.querySelector("#feBox") && !ps.fea.querySelector(".pp-wait")) {
      ps.fea.insertAdjacentHTML("afterbegin", `<div class="card pp-wait"><h3 class="block-title" style="margin-top:0">FEA analysis</h3>
        <p class="note">Die / mould stress and deflection (CalculiX) on the tool design. The tool design is made when you open this tab;
        the FEA block appears here when it is ready.</p></div>`);
    }
    ps.fea.querySelectorAll(".pp-wait").forEach((w) => { if (ps.fea.querySelector("#feBox")?.textContent.trim()) w.remove(); });   // never leave an empty card alone
  }

  const has = (pane) => [...pane.children].some((c) => !c.classList.contains("pp-wait") && (c.textContent.trim() || c.querySelector("img,table,form,button")));
  function tabs() {
    const ps = panes();
    const ok = (k) => ["input", "bom", "files", "history"].includes(k) || (k === "revisions" && !part?.is_assembly) || has(ps[k]) || (k === "fea" && ps.fea.children.length);
    const shown = TABS.filter(([k]) => ok(k)).map(([k]) => k);
    if (!shown.includes(active)) active = "input";
    const g = groupOf(active);
    lastSub[g[0]] = active;
    const groups = GROUPS.filter(([, , subs]) => subs.some((k) => shown.includes(k)));
    $("ppTabs").innerHTML = groups.map(([gk, label, subs]) => {
      const to = lastSub[gk] && shown.includes(lastSub[gk]) ? lastSub[gk] : subs.find((k) => shown.includes(k));
      return `<button type="button" role="tab" class="pp-tab${gk === g[0] ? " on" : ""}" aria-selected="${gk === g[0]}" aria-controls="pane-${to}"
        data-ptab="${to}">${esc(label)}${gk === "input" && part ? ` · rev ${esc(revName())}` : ""}</button>`;
    }).join("");
    let sub = $("ppSub");
    if (!sub) { $("ppTabs").insertAdjacentHTML("afterend", '<nav class="pp-sub" id="ppSub" aria-label="Section"></nav>'); sub = $("ppSub"); }
    const subs = g[2].filter((k) => shown.includes(k));
    sub.hidden = subs.length < 2;
    sub.innerHTML = subs.length < 2 ? "" : subs.map((k) => `<button type="button" class="pp-subtab${k === active ? " on" : ""}" aria-pressed="${k === active}"
      data-ptab="${k}">${esc(SUB[k])}</button>`).join("");
    Object.entries(ps).forEach(([k, el]) => { el.hidden = k !== active; });
    window.PartExtra?.show(active, part);
  }

  function open(k) {
    active = k;
    const q = new URLSearchParams(location.search);
    q.set("tab", k);
    history.replaceState(null, "", `?${q}`);
    tabs();
    window.scrollTo({ top: 0 });
    start(k);
    if (k === "revisions") window.RevTab?.load(part);          // stage 78b: the steps as they are now
  }

  // A tab whose blocks are made on demand starts them when it is shown: when you click it AND when the page opens on it
  // (a link or the browser opening the last page again). Owner's report 22 Dec 2026: "after I close and open the software,
  // the pages are empty, I must click Run" - the results were kept, but a page opened on a tab (?tab=design / sim) never
  // started its blocks, the Tool design tab asked the cavities again before it showed the kept design, and the Simulation
  // tab showed Sim 1 and Sim 2 only after a click on Analyse / Flow simulation.
  function start(k) {
    const out = document.getElementById("tdOut");
    if ((k === "design" || k === "fea") && out && !out.children.length && document.getElementById("tdRun") && !out.dataset.started) {
      out.dataset.started = "1";
      if (window.PartTools?.openDesign) window.PartTools.openDesign(); else document.getElementById("tdRun").click();
    } else if (k === "design" || k === "fea") window.PartTools?.refreshDesign?.();      // shown before: is it still the current one?
    if (k === "sim") {
      const fill = document.getElementById("fgFillOut");
      if (fill && !fill.children.length && document.getElementById("fgFill")) document.getElementById("fgFill").click();
      const sim = document.getElementById("simOut"), run = document.getElementById("simRun");
      if (sim && run && !sim.children.length && !sim.dataset.started) {      // Simulation 1: its kept result
        sim.dataset.started = "1";
        const box = run.closest("details");
        if (box) box.open = true;
        run.click();
      }
      const flow = document.getElementById("flowBox");                      // Simulation 2: the saved runs
      if (flow && !flow.open) flow.open = true;
    }
    const sf = document.getElementById("sfBox");
    if (k === "pack" && sf && !sf.open) sf.open = true;
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-ptab]");
    if (b) open(b.dataset.ptab);
  });

  const revName = () => (rev ? (part.revisions.find((r) => r.id === rev) || {}).rev : part.rev) ?? "—";

  // header: picture, part, revision chooser, the cost tiles (each from its stored / live trace)
  function header() {
    if (!part || !$("ppTop")) return;
    const p = part;
    document.title = `${p.part_code} · Part · Design to Cost`;
    const pc = p.piece?.live, tt = p.toolTrace, rm = p.rm?.latest;
    const fg = pc?.assembly?.figures, k = pc && pc.currency !== "INR" ? pc.value_inr / pc.value : 1;
    const tiles = p.is_assembly ? [                       // stage 72a: an assembly shows its roll-up figures
      ["Child parts", pc ? inr(pc.nodes.children_cost.value * k) : "—", "costing"],
      ["Value-add (joining)", fg ? inr(fg.value_add * k) : "—", "line"],
      ["Ex-works", fg ? inr(fg.ex_works * k) : "—", "costing"],
      ["Landed cost per piece", pc ? inr(pc.value_inr) : "—", "costing"],
    ] : [
      ["Net RM cost", rm ? inr(rm.net_rm_cost_inr) : "—", "gross"],
      ["Tool / mould cost", tt ? lakh(tt.value_inr) : "—", "tool"],
      ["Tool CAPEX", tt?.capex_inr != null ? lakh(tt.capex_inr) : "—", "tool"],
      ["Part cost per piece", pc ? inr(pc.value_inr) : p.piecePending ? "working…" : "—", "costing"],
    ];
    const ex = (tt?.example?.any || pc?.is_example || rm?.is_example);
    $("ppTop").innerHTML = `<div class="pp-pic">${p.thumbnail_file_id ? `<img src="/api/files/${p.thumbnail_file_id}" alt="" />` : '<span class="note">no 3D</span>'}</div>
      <div class="pp-id"><p class="kicker" style="margin:0">Part · ${esc(p.project_code)}</p>
        <h2>${esc(p.part_code)} <span>${esc(p.name)}</span></h2>
        <p class="note">${esc(procName(p.process))} · ${esc(p.material || "material not set")} · ${esc(p.annual_volume != null ? Number(p.annual_volume).toLocaleString("en-IN") + " / year" : "volume not set")}
          ${ex ? ' · <span class="badge badge-example">EXAMPLE rates</span>' : ""}</p>
        <label class="pp-rev">Revision <select id="ppRev">${p.revisions.map((r) => `<option value="${r.id}" ${r.id === (rev || p.current_revision_id) ? "selected" : ""}>Rev ${esc(r.rev)}${r.id === p.current_revision_id ? " (current)" : ""}</option>`).join("")}</select></label></div>
      <div class="pp-tiles">${tiles.map(([l, v, t]) => `<button type="button" class="pp-tile" data-ptab="${t}"><span>${esc(l)}</span><b>${esc(v)}</b></button>`).join("")}</div>`;
  }
  function procName(code) {
    const list = typeof meta !== "undefined" && meta ? meta.processes : [];   // parts.js: Part register setup → Processes
    return list.find((x) => x.code === code)?.name || code || "process not set";
  }

  // an older revision: its file and stored versions, read-only (costs stay as stored for that revision)
  document.addEventListener("change", (e) => {
    if (e.target.id !== "ppRev") return;
    const id = Number(e.target.value);
    rev = id === part.current_revision_id ? null : id;
    document.body.classList.toggle("rev-old", !!rev);
    revNote();
    tabs();
  });
  function revNote() {
    const box = $("ppRevNote");
    if (!rev) { box.innerHTML = ""; return; }
    const r = part.revisions.find((x) => x.id === rev) || {};
    const pick = (list) => (list || []).filter((v) => v.revision_id === rev || v.rev === r.rev);
    const rm = pick(part.rmVersions), tl = pick(part.toolVersions), pc = pick(part.piece?.versions);
    const row = (l, v) => `<tr><td>${esc(l)}</td><td class="num">${v}</td></tr>`;
    box.innerHTML = `<div class="card pp-old"><b>Rev ${esc(r.rev)} – not the current revision (read only)</b>
      <p class="note">${esc(r.change_note || "")} · ${esc(r.created_by || "")} ${esc(String(r.created_at || "").slice(0, 10))} ·
        ${r.file_id ? `<a class="link" href="/api/files/${r.file_id}">⬇ ${esc(r.original_name)}</a>` : "no file"}.
        The tabs below show the current revision; the costs stored for rev ${esc(r.rev)} are:</p>
      <div class="table-wrap"><table class="cost-table"><tbody>
        ${rm.map((v) => row(`RM cost version ${v.version} (${v.as_of})`, inr(v.net_rm_cost_inr))).join("")}
        ${tl.map((v) => row(`Tool cost version ${v.version} (${v.as_of})`, `${lakh(v.tool_cost_inr)} · CAPEX ${lakh(v.tool_capex_inr)}`)).join("")}
        ${pc.map((v) => row(`Part cost version ${v.version} (${v.as_of})`, inr(v.piece_cost_inr))).join("")}
        ${rm.length + tl.length + pc.length ? "" : '<tr><td class="empty">No cost was stored for this revision.</td></tr>'}</tbody></table></div>
      <p class="note">Click a version in <i>RM cost versions</i> / <i>Tool cost versions</i> (Gross weight / Tool cost tabs) for its full trace.</p></div>`;
  }

  // a question box (cavities, machine) shown in the tab you are on, at its top
  function toActive(el) {
    const ps = $("ppPanes") && panes();
    if (!el || !ps || el.closest(".pp-pane") === ps[active]) return;
    ps[active].prepend(el);
    window.scrollTo({ top: 0 });
  }

  // before the part is drawn again: the old blocks go first, so no element id is there twice while the new ones load
  function clear() {
    if ($("ppPanes")) Object.values(panes()).forEach((p) => { p.innerHTML = ""; });
  }

  return { layout, header, open, toActive, clear };
})();
