// Part page (stage 71c): one part in its own browser tab, its blocks in the steps of the process flow. parts.js draws every block exactly as in the
// part panel (same forms, buttons, traces, downloads); each block carries data-tab and is moved here into its tab, so no
// output or feature is lost: a block without a tab lands in Input. Tabs with nothing for the part's process are hidden.
window.PartTabs = (function () {
  // owner's layout, 25 Dec 2026: the process flow on the left from top to bottom (the open step dark), the revisions of the open
  // step above its content (an earlier one = Obsolete, read only); below a line the files, revisions and history
  const SUB = {
    input: "Input data", analysis: "Design analysis", sim: "Simulation 1", strip: "Strip layout", stages: "Stage drawings", design: "Tool design", sim2: "Simulation 2",
    fea: "FEA analysis", tool: "Tool / mould cost", bom: "Tool BOM", gross: "Gross weight", costing: "Part costing", pack: "Output pack",
    joints: "Joints", line: "Line balancing", fixture: "Fixtures", files: "Files", revisions: "Revisions", history: "History",
  };
  const FLOW = ["input", "analysis", "sim", "strip", "stages", "design", "sim2", "fea", "bom", "tool", "gross", "costing", "pack"];
  const MORE = ["joints", "line", "fixture", "files", "revisions", "history"];
  const STEP = { analysis: "design_analysis", sim: "sim1", strip: "strip_layout", stages: "stage_drawings", design: "tool_design", sim2: "sim2", fea: "fea",
    tool: "tool_cost", bom: "tool_bom", gross: "gross_weight", costing: "part_cost" };
  const TABS = Object.entries(SUB);
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const inr = (v, d = 2) => (v == null ? "—" : `₹ ${Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d })}`);
  const lakh = (v) => (v == null ? "—" : v >= 1e5 ? `₹ ${(v / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 2 })} lakh` : inr(v, 0));
  let active = new URLSearchParams(location.search).get("tab") || "input";
  const key = (k) => (k === "simulation" ? "sim" : SUB[k] ? k : "input");
  active = key(active);
  let rev = null;               // part revision shown on Input data (null = current)
  let old = null;               // { key, rev } = an earlier revision of a step, shown read only
  let steps = null;             // the steps as they are now (GET /api/parts/{id}/steps, asked for by RevTab)
  let dirty = false;            // something typed since the part was drawn: it is never drawn again by itself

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
    if (fresh) { Object.values(ps).forEach((p) => { p.innerHTML = ""; }); dirty = false; old = null; rev = null; if (steps && steps.part_id !== part?.id) steps = null; revNote(); }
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
    noSim2(ps);
    const ok = (k) => ["input", "bom", "files", "history"].includes(k) || (k === "revisions" && !part?.is_assembly) || has(ps[k]) || (k === "fea" && ps.fea.children.length);
    const shown = TABS.filter(([k]) => ok(k)).map(([k]) => k);
    if (!shown.includes(active)) active = "input";
    const btn = (k) => {
      const now = k === "sim2" && notNeeded() ? { name: "Not needed" } : current(k);
      return `<button type="button" role="tab" class="pp-step${k === active ? " on" : ""}" aria-selected="${k === active}" aria-controls="pane-${k}" data-ptab="${k}">
        <span>${esc(SUB[k])}</span>${now ? `<small>${esc(now.name)}${now.word ? ` · ${esc(now.word)}` : ""}</small>` : ""}</button>`;
    };
    const more = MORE.filter((k) => shown.includes(k));
    $("ppTabs").innerHTML = FLOW.filter((k) => shown.includes(k)).map(btn).join("") + (more.length ? `<hr/>${more.map(btn).join("")}` : "");
    bar();
    Object.entries(ps).forEach(([k, el]) => { el.hidden = k !== active || !!old || (k === "input" && !!rev); });
    window.PartExtra?.show(active, part);
  }

  // Simulation 2 is shown for every part (owner, 25 Dec 2026: "there is no simulation 2 in this"): where no mould is filled, with the reason
  const notNeeded = () => steps && part && steps.part_id === part.id && (steps.steps || []).find((x) => x.step === "sim2")?.state === "N/A";
  function noSim2(ps) {
    const had = ps.sim2.querySelector("[data-sim2-na]");
    if (!notNeeded()) return void had?.remove();
    if (had || has(ps.sim2)) return;
    ps.sim2.insertAdjacentHTML("afterbegin", `<div class="card" data-sim2-na><h3 class="block-title" style="margin-top:0">Simulation 2 · Not needed for this part</h3>
      <p>Simulation 2 checks how the material fills a mould. This part is not made in a mould that is filled, so there is nothing to calculate here.</p>
      <p class="note">${part.sheet ? "The forming and crack check of a press part is in Simulation 1." : "The checks of this part are in Simulation 1 and FEA analysis, as far as its process has them."}</p></div>`);
  }

  // ---------- the revisions of the open step ----------
  const no = (n) => `Rev.${String(n ?? 0).padStart(2, "0")}`;
  // [{ rev, name, word, current, run }] oldest first. word: what stands next to the number; run: not made yet for the present data
  function revsOf(k) {
    if (!part) return [];
    if (k === "input") {
      return [...(part.revisions || [])].sort((a, b) => a.id - b.id).map((r) => {
        const cur = r.id === part.current_revision_id;
        return { rev: r.id, name: `Rev.${String(r.rev).replace(/^Rev\.?\s*/i, "")}`, word: cur ? "" : "Obsolete", current: cur };
      });
    }
    if (k === "costing") {
      const v = [...(part.piece?.versions || [])].sort((a, b) => a.version - b.version);
      return v.map((x, i) => ({ rev: x.version - 1, name: no(x.version - 1), word: i < v.length - 1 ? "Obsolete" : "", current: i === v.length - 1 }));
    }
    if (!steps || steps.part_id !== part.id) return [];
    if (k === "pack") {
      const v = [...(steps.sets || [])].reverse();
      const last = v.map((x) => x.status).lastIndexOf("done");      // a pack still being made does not replace the finished one
      return v.map((x, i) => ({ rev: i, name: x.rev, set: x, current: i === v.length - 1,
        word: i < last ? "Obsolete" : x.status === "done" ? (x.gate?.risks?.length ? "Risk accepted" : "") : { running: "Making", queued: "Waiting", failed: "Failed", stopped: "Stopped" }[x.status] || x.status }));
    }
    const s = (steps.steps || []).find((x) => x.step === STEP[k]);
    if (!s || s.state === "N/A") return [];
    const v = [...(s.revisions || [])].reverse(), late = s.state === "Out of date", again = !v.length || (late && ["sim2", "fea"].includes(k));
    const running = steps.runner?.running && steps.runner?.step && steps.runner.step === STEP[k];
    const out = v.map((x, i) => {
      const cur = i === v.length - 1 && !again;
      return { rev: x.rev, name: no(x.rev), current: cur, word: cur ? (s.state === "Risk" ? "Risk accepted" : late ? (running ? "Running" : "Run again") : s.state) : "Obsolete" };
    });
    // a calculation that waits gets a new revision only when its result differs; a check made on an older tool design: its next revision is still to be run (owner: "FEA Rev.00 Obsolete, new tab Rev.01 to run again")
    if (again) out.push({ rev: null, name: no(v.length ? v[v.length - 1].rev + 1 : 0), current: true, run: true, word: running ? "Running" : v.length ? "Run again" : k === "stages" && document.querySelector("#sgBox[data-making]") && active === k ? "Making" : "Not run yet" });
    return out;
  }
  // drawing number n of the tool design -> the number of the Tool design step (the next one when it is still to be made)
  function designNo(n) {
    const v = steps && part && steps.part_id === part.id ? (steps.steps || []).find((x) => x.step === "tool_design")?.revisions || [] : [];     // newest first
    if (!v.length) return "";
    const draw = (x) => Number(x.numbers?.design_rev || 0), hit = v.find((x) => draw(x) === n);
    if (!hit && n <= draw(v[0])) return "";
    const r = hit ? hit.rev : v[0].rev + (n - draw(v[0]));
    return no(r) + (r === n ? "" : ` (drawing Rev${String(n).padStart(2, "0")})`);
  }
  const designNos = () => document.querySelectorAll("#ppPanes [data-td-no]").forEach((el) => {
    const t = designNo(Number(el.dataset.tdNo));
    if (t && el.textContent !== t) el.textContent = t;
  });
  const current = (k) => revsOf(k).find((r) => r.current);

  function bar() {
    const box = $("ppRevs");
    if (!box) return;
    const list = revsOf(active);
    box.hidden = !list.length;
    const sel = (r) => (active === "input" ? r.rev === (rev || part.current_revision_id) : old ? r.rev === old.rev : r.current);
    const html = `<span class="pp-revs-of">${esc(SUB[active])}</span>${list.map((r) => `<button type="button" role="tab" class="pp-rv${sel(r) ? " on" : ""}${r.word === "Obsolete" ? " obs" : ""}"
      aria-selected="${sel(r)}" data-prev="${r.current ? "now" : r.rev}">${esc(r.name)}${r.word ? ` - ${esc(r.word)}` : ""}</button>`).join("")}
      ${behind(active) && dirty ? '<span class="note">A newer revision was made. <button type="button" class="btn btn-outline small" id="ppShowNew">Show it</button></span>' : ""}`;
    if (box.dataset.html === html) return;
    box.dataset.html = html;
    box.innerHTML = html;
    const on = box.querySelector(".pp-rv.on");
    if (on) box.scrollLeft = Math.max(0, on.offsetLeft + on.offsetWidth - box.clientWidth + 12);
  }

  // the cost blocks are drawn with the part: is there a newer version than the one drawn?
  function behind(k) {
    if (!steps || !part || steps.part_id !== part.id || !["tool", "gross", "costing", "bom"].includes(k)) return false;
    const num = (st, f) => (steps.steps || []).find((x) => x.step === st)?.latest?.numbers?.[f] || 0;
    const top = (l) => Math.max(0, ...(l || []).map((v) => v.version || 0));
    return num("tool_cost", "tool_version") > top(part.toolVersions) || num("gross_weight", "rm_version") > top(part.rmVersions);
  }
  let redrawing = false;
  async function redraw() {
    if (redrawing || typeof openPart !== "function") return;
    redrawing = true;
    try { await openPart(part.id); } finally { redrawing = false; }
  }

  // the steps were read (RevTab): numbers and states on the page follow; a cost block older than its step is drawn again
  let bomRev = null;
  function setSteps(st) {
    if (!part || st.part_id !== part.id) return;
    steps = st;
    tabs();
    designNos();
    const b = (st.steps || []).find((x) => x.step === "tool_bom")?.latest?.id ?? null;
    if (bomRev?.part === part.id && bomRev.id !== b && !dirty) window.PartExtra?.again("bom", part, active === "bom");
    bomRev = { part: part.id, id: b };
    if (!dirty && !old && behind(active)) redraw();
  }

  // an earlier revision, read only: GET /api/parts/{id}/steps/{step}/{rev}
  async function showOld(k, r) {
    old = { key: k, rev: r };
    tabs();
    const box = $("ppRevNote"), mine = old;
    box.innerHTML = '<div class="card pp-old"><p class="note">Opening the revision…</p></div>';
    if (k === "pack") {
      const x = revsOf(k).find((y) => y.rev === r)?.set || {};
      box.innerHTML = oldHead({ label: SUB.pack, name: x.rev, obsolete: revsOf(k).find((y) => y.rev === r)?.word === "Obsolete", by: x.created_by, at: x.created_at }) + `
        <p class="downloads">${x.status === "done" ? `<a class="btn btn-outline small" href="/api/parts/${part.id}/output-packs/${x.pack_id}/pack.zip">⬇ All in one ZIP</a>` : `<span class="note">This pack was not finished (${esc(x.status)}).</span>`}</p>
        ${grid({ title: "Made from", columns: ["Step", "Revision", "Result"], rows: Object.entries(x.steps || {}).map(([s, v]) => [(steps.steps || []).find((y) => y.step === s)?.label || s, no(v.rev), v.result]) })}</div>`;
      return;
    }
    let v;
    const t0 = Date.now(), tick = setInterval(() => {
      if (old !== mine) return clearInterval(tick);
      box.querySelector(".note").textContent = `Opening the revision… ${Math.round((Date.now() - t0) / 1000)} s. The software is busy with another calculation; the revision opens by itself.`;
    }, 5000);
    try { v = await window.DTC.api(`/api/parts/${part.id}/steps/${STEP[k]}/${r}`); }
    catch (err) { if (old === mine) box.innerHTML = `<div class="card pp-old"><p class="status error">${esc(err.message)}</p></div>`; return; }
    finally { clearInterval(tick); }
    if (old !== mine) return;
    const facts = [["Result", [v.result, v.detail].filter(Boolean).join(": ")], ["What changed", v.change], ["Made from", v.made_from.join(", ")], ["Part revision", v.part_rev],
      ["Risk", v.risk], ...v.numbers].filter((f) => f[1]);
    box.innerHTML = oldHead(v) + `${v.note ? `<p><b>${esc(v.note)}</b></p>` : ""}
      <p class="downloads">${v.downloads.map((d) => `<a class="btn btn-outline small" href="${esc(d.url)}"${d.view ? ' target="_blank" rel="noopener"' : ""}>${d.view ? "🧊" : "⬇"} ${esc(d.label)}</a>`).join(" ")}</p>
      <div class="table-wrap"><table class="cost-table" data-nofilter><tbody>${facts.map(([l, x]) => `<tr><td>${esc(l)}</td><td>${esc(x)}</td></tr>`).join("")}</tbody></table></div>
      ${v.pictures.length ? `<div class="pp-pics">${v.pictures.map((x) => `<figure><img src="${esc(x.url)}" alt="${esc(x.title)}" loading="lazy" /><figcaption>${esc(x.title)}</figcaption></figure>`).join("")}</div>` : ""}
      ${v.tables.map(grid).join("")}</div>`;
  }
  const grid = (t) => (t.rows.length ? `<h4>${esc(t.title)}</h4>${t.note ? `<p class="note">${esc(t.note)}</p>` : ""}<div class="table-wrap"><table class="cost-table" data-nofilter>
    <thead><tr>${t.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${t.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : "");
  const oldHead = (v) => `<div class="card pp-old" data-old-rev><div class="pp-obs"><b>${v.obsolete ? "OBSOLETE" : "EARLIER RESULT"} · ${esc(v.label)} ${esc(v.name)}</b> · view and download only
    ${v.replaced_by ? `<br/>Replaced by ${esc(v.replaced_by.name)} on ${esc(v.replaced_by.at.slice(0, 16).replace("T", " "))}${v.replaced_by.by ? ` by ${esc(v.replaced_by.by)}` : ""}${v.replaced_by.change ? `: ${esc(v.replaced_by.change)}` : ""}` : ""}</div>
    <p class="note">Made ${esc(String(v.at || "").slice(0, 16).replace("T", " "))}${v.by ? ` by ${esc(v.by)}` : ""}</p>`;

  function closeOld() {
    old = null;
    rev = null;
    if ($("ppRev") && part) $("ppRev").value = String(part.current_revision_id);
    revNote();
  }
  document.addEventListener("click", (e) => {
    if (e.target.id === "ppShowNew") return void redraw();
    const b = e.target.closest("[data-prev]");
    if (!b) return;
    if (b.dataset.prev === "now") { closeOld(); tabs(); return; }
    if (active === "input") { rev = Number(b.dataset.prev); if ($("ppRev")) $("ppRev").value = String(rev); revNote(); tabs(); } else showOld(active, Number(b.dataset.prev));
  });
  document.addEventListener("input", (e) => { if (e.isTrusted && e.target.closest?.("#ppPanes")) dirty = true; });

  // something of this part was saved or made: the steps are read again (once, a moment later)
  let timer = null;
  const again = () => { clearTimeout(timer); timer = setTimeout(() => { if (part && !part.is_assembly) window.RevTab?.load(part); }, 1200); };
  window.addEventListener("dtc:part", (e) => { if (part && Number(e.detail) === part.id) again(); });

  function open(k) {
    k = key(k);
    closeOld();
    active = k;
    const q = new URLSearchParams(location.search);
    q.set("tab", k);
    history.replaceState(null, "", `?${q}`);
    tabs();
    window.scrollTo({ top: 0 });
    start(k);
    if (part && !part.is_assembly) window.RevTab?.load(part);          // stage 78b: the steps as they are now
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
    }
    if (k === "sim2") {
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

  // the part is known, its blocks are still being worked out (opening the page only; a part drawn again keeps its header)
  function first(p) {
    if (!$("ppTop") || $("ppTop").querySelector("h2")) return;
    document.title = `${p.part_code} · Part · Design to Cost`;
    $("ppTop").innerHTML = `<div class="pp-pic">${p.thumbnail_file_id ? `<img src="/api/files/${p.thumbnail_file_id}" alt="" />` : '<span class="note">no 3D</span>'}</div>
      <div class="pp-id"><h2>${esc(p.part_code)} <span>${esc(p.name)}</span></h2><p class="note">Opening its steps and costs…</p></div>`;
  }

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
    if ($("ppTabs").children.length) tabs();        // the part cost arrives later: its revisions
  }
  function procName(code) {
    const list = typeof meta !== "undefined" && meta ? meta.processes : [];   // parts.js: Part register setup → Processes
    return list.find((x) => x.code === code)?.name || code || "process not set";
  }

  // an older revision: its file and stored versions, read-only (costs stay as stored for that revision)
  document.addEventListener("change", (e) => {
    if (e.target.id !== "ppRev") return;
    const id = Number(e.target.value);
    if (active !== "input") open("input");       // an earlier part revision is shown on Input data
    old = null;
    rev = id === part.current_revision_id ? null : id;
    e.target.value = String(id);
    revNote();
    tabs();
  });
  function revNote() {
    const box = $("ppRevNote");
    if (!box) return;
    if (!rev) { box.innerHTML = ""; return; }
    const r = part.revisions.find((x) => x.id === rev) || {};
    const pick = (list) => (list || []).filter((v) => v.revision_id === rev || v.rev === r.rev);
    const rm = pick(part.rmVersions), tl = pick(part.toolVersions), pc = pick(part.piece?.versions);
    const row = (l, v) => `<tr><td>${esc(l)}</td><td class="num">${v}</td></tr>`;
    box.innerHTML = `<div class="card pp-old"><div class="pp-obs"><b>OBSOLETE · Input data · Rev ${esc(r.rev)}</b> · view and download only</div>
      <p class="note">${esc(r.change_note || "")} · ${esc(r.created_by || "")} ${esc(String(r.created_at || "").slice(0, 10))} ·
        ${r.file_id ? `<a class="link" href="/api/files/${r.file_id}">⬇ ${esc(r.original_name)}</a>` : "no file"}.
        The costs stored for rev ${esc(r.rev)} are:</p>
      ${r.geometry && typeof geometryRows === "function" ? `<div class="table-wrap"><table class="cost-table" data-nofilter><tbody>${geometryRows(r.geometry) || ""}</tbody></table></div>` : ""}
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

  return { layout, header, first, designNo, open, toActive, clear, steps: setSteps };
})();
