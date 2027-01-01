// Part page → Tool design: separate pins, slots and ribs of a mould / die-casting die, EPS / blow mould or foundry pattern set (separate_inserts.py). It changes no cost and
// no drawing until "Use separate inserts" is pressed.
window.SeparateInserts = (function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const f = (v, d = 1) => (v == null || !isFinite(v) ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d }));
  const inr = (v, d = 0) => (v == null ? "—" : `₹ ${Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d })}`);
  const $ = (id) => document.getElementById(id);
  const url = (x = "") => `/api/parts/${part.id}/separate-inserts${x}`;
  let part = null, st = null, timer = 0;

  const block = (tab = "design") => `<div class="card" id="siBox" data-tab="${tab}"></div>`;
  const head = '<h3 class="block-title" style="margin-top:0">Separate pins and inserts</h3>';
  const table = (cols, rows) => `<div class="table-wrap"><table class="cost-table"><thead><tr>${cols.map((c) => `<th${c[1] ? ' class="num"' : ""}>${c[0]}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((v, i) => `<td${cols[i][1] ? ' class="num"' : ""}>${v}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  const size = (r) => (r.round ? `Ø${f(r.w)}` : `${f(r.w)} × ${f(r.l)}`) + ` × ${f(r.h)} high`;

  const btn = () => st.press || st.type === "fin";                      // dies with buttons in a plate, not pins on a block
  const side = (r) => (r.where ? esc(r.where) : st.type === "fin" ? `${esc(r.half)}: ${r.pcs > 1 ? `${f(r.pcs, 0)} holes` : esc(r.what)}` : st.type === "forging" ? esc(r.half) : st.press ? `${esc(r.half)}: ${esc(r.what)}` : r.half === "core" ? "Core" : "Cavity");

  async function load(p) {
    part = p;
    clearTimeout(timer);
    if (!$("siBox")) return;
    try { st = await window.DTC.api(url()); } catch (e) { if ($("siBox")) $("siBox").innerHTML = head + `<p class="cl-warn">${esc(e.message)}</p>`; return; }
    if (part?.id !== p.id || !$("siBox")) return;
    if (!st.applies) { $("siBox").remove(); return; }
    draw();
    if (!st.ready) timer = setTimeout(() => part?.id === p.id && load(p), 6000);
  }

  function draw() {
    const box = $("siBox"), w = st.word, m = st.money;
    const used = st.used ? `<p class="note"><span class="cl-badge cl-pass">In use</span> by ${esc(st.by)}, ${esc((st.at || "").replace("T", " "))}. The ${w} cost and the tool design have the separate inserts.</p>` : "";
    const old = st.used_old ? `<p class="cl-warn">The part, its material, the number of cavities or the fin inputs changed. The separate inserts are not used any more: press the button again.</p>` : "";
    if (!st.ready) { box.innerHTML = head + old + used + '<p class="note">This is worked out by itself when the tool design above is ready.</p>'; return; }
    if (st.error) { box.innerHTML = head + `<p class="cl-warn">Could not be worked out: ${esc(st.error)}</p>`; return; }
    const L = st.limits;
    const fin = st.type === "fin", forge = st.type === "forging", many = st.inserts.reduce((n, r) => n + (r.pcs || 1), 0);
    let h = head + (fin ? `<p class="note">The punches, pierce buttons and louver sets of this die are separate parts already. The holes of the draw, ironing and reflare stations are cut into the
      sub-die plate: one worn hole means a new plate. With its own button, only the button is changed. The limits are in Master data → Design rules, fin (Example).</p>` : st.press ? `<p class="note">The punches of this die are separate parts already. A die opening cut into the die plate means a new plate when its edge chips. With its own button, only the button is
      changed. Own button: openings up to ${f(L.ins_small_mm)} mm wide and ${f(L.ins_len_max_mm)} mm long (Master data → Design rules, Example).</p>` : `<p class="note">A small pin cut from the solid block means a new block when it breaks. Made separate, only the pin is changed. Separate: up to ${f(L.ins_small_mm)} mm wide, or up to
      ${f(L.ins_tall_width_mm)} mm wide and at least ${f(L.ins_tall_ratio)} times as high (Master data → Design rules, Example).</p>`) + old + used;
    if (st.changed) h += '<p class="cl-warn">The tool design changed after the button was pressed, so the inserts in the cost are not the ones of the design. Press "Use separate inserts" again.</p>';
    if (!st.inserts.length) h += btn() ? "<p>No die opening of this part can get its own button.</p>" : "<p>No pin, slot or rib of this part can be made separate.</p>";
    else {
      h += `<div class="cl-cards"><div><small>${btn() ? "Die buttons" : "Separate inserts"}</small><b>${f(many, 0)} ${btn() || forge ? "in the die set" : "per cavity"}</b><span>${
        btn() ? `${f(st.spares, 0)} spare button(s), ${f(st.spare_punches, 0)} spare punch(es)` : forge ? `${f(st.spares, 0)} spare(s) with every die set` : `${st.cells} cavit${st.cells === 1 ? "y" : "ies"}, ${f(st.spares, 0)} spare(s)`}</span></div>`;
      if (m && m.tool_add_inr != null) {
        h += `<div><small>${w === "die" ? "Die" : w === "pattern set" ? "Pattern set" : "Mould"} cost</small><b>+ ${inr(m.tool_add_inr)}</b><span>${inr(m.tool_now_inr)} → ${inr(m.tool_new_inr)}</span></div>`;
        if (m.part_new_inr != null) h += `<div><small>Part cost</small><b>+ ${inr(m.part_new_inr - m.part_now_inr, 3)}</b><span>${inr(m.part_now_inr, 3)} → ${inr(m.part_new_inr, 3)}</span></div>`;
        h += `</div><h4>${btn() ? (fin ? "If one hole wears out" : `If one cutting edge chips (${esc(m.repair_die)})`) : "If one pin breaks"}</h4>` + table([["", 0], [st.solid_word || "Solid steel", 1], ["Separate insert", 1]], [
          [`${st.solid_word ? "Material" : "Steel"} and work (toolroom, before overheads)`, inr(m.repair_solid_inr), inr(m.repair_separate_inr)],
          ["What is made again", st.remake || (fin ? "the whole sub-die plate" : btn() ? "the whole die plate" : forge ? "the whole die half" : "the whole core or cavity insert"), btn() ? "one button (the spare goes in at once)" : "one insert (the spare goes in at once)"],
          [`Hours the ${fin || forge ? "press" : w} stands`, st.stop_solid_h ? f(st.stop_solid_h) : "not given yet", st.stop_separate_h ? f(st.stop_separate_h) : "not given yet"]]);
        if (!st.stop_solid_h || !st.stop_separate_h) h += '<p class="note">Hours: type your own in Master data → Mould &amp; die database → Design rules, ins_stop_solid_h and ins_stop_separate_h.</p>';
        if (st.bending_given === false) h += '<p class="note">Bending check of the pins: not given yet. Type the pressure on one side of a pin in Master data → Mould &amp; die database → Design rules, ins_side_mpa.</p>';
      } else h += "</div>";
      if (m?.note) h += `<p class="cl-warn">${esc(m.note)}</p>`;
      h += "<h4>Separate</h4>" + table([["No", 0], [btn() || forge ? "Die" : "Side", 0], ["Size, mm", 0], [btn() ? "Outside" : "Shank", 0], ["Why", 0]].concat(btn() ? [] : [["Look at", 0]]), st.inserts.map((r) => [
        esc(r.id) + (r.kind !== r.id ? ` (same as ${esc(r.kind)})` : ""), side(r), size(r), esc(r.shank_text) + (r.std ? (btn() ? ", usual size" : ", standard pin") : ""), esc(r.why)].concat(btn() ? [] : [[r.weak ? `<span class="cl-badge cl-watch">thin for its height: ${f(r.stress_mpa, 0)} MPa, keep a spare</span>` : "",
          r.visible ? '<span class="cl-badge cl-watch">visible side: a fine line round it, the customer must approve</span>' : ""].join(" ")])));
      if (m?.lines?.length) h += `<details class="cl-form"><summary>Cost lines</summary>${table([["Line", 0], ["Quantity", 1], ["Cost, before overheads", 1]], m.lines.map((x) => [esc(x.element) + (x.is_example ? ' <span class="cl-badge">Example</span>' : ""), f(x.qty), inr(x.inr)]))}</details>`;
    }
    if (st.solid.length) h += "<h4>Stays solid</h4>" + table([[btn() || forge ? "Die" : "Side", 0], ["Size, mm", 0], ["Reason", 0]], st.solid.map((r) => [side(r), size(r), esc(r.why)]));
    if (st.inserts.length) h += `<div class="cl-actions">${!st.used || st.changed ? '<button type="button" class="btn btn-primary" data-si="use">Use separate inserts</button>' : ""}
      ${st.used ? '<button type="button" class="btn btn-outline" data-si="undo">Back to solid steel</button>' : ""}
      <a class="btn btn-outline" href="${url("/view.html")}" target="_blank" rel="noopener">View in 3D</a></div><p class="note" id="siStatus" role="status"></p>`;
    box.innerHTML = h;
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest?.("#siBox [data-si]");
    if (!b) return;
    b.disabled = true;
    $("siStatus").textContent = "Saving…";
    try {
      await window.DTC.api(url(`/${b.dataset.si}`), { method: "POST" });
      await window.PartTools.reopen(part.id);                      // the costs on the page are the new ones
      if (st.type === "fin") load(part); else await window.PartTools.makeDesign();      // the 3D too: this block is worked out from it
    } catch (err) { b.disabled = false; $("siStatus").textContent = ""; $("siBox").insertAdjacentHTML("beforeend", `<p class="cl-warn">${esc(err.message)}</p>`); }
  });

  return { block, load };
})();
