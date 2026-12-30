// Owner's request, 30 Dec 2026: every tab that is working shows how far it is in %, never only "Working…".
// One rule for every tab, also new ones: a waiting line (its text starts with "Working…", "Calculating…", "Making…" …) gets a bar.
//   a real percent    the line carries data-wait-pct (a background job tells it): that number is shown
//   no real percent   the server can not tell: "about n %" from the time the same work took before on this PC; it never says 100 %
//                     before the work is done. data-wait-s = seconds the server says it already runs (the page was opened again)
window.WaitProgress = (function () {
  const WORDS = /^\s*(Working|Calculating|Making|Opening|Reading|Getting|Loading|Preparing|Checking|Designing|Saving|Approved: working)\b[^]*…/;
  const START = [[/tool design|designing the tool/i, 150], [/design rules|3D model/i, 45], [/stages of this part/i, 60], [/part cost/i, 25], [/correction|choices|fixes/i, 40]];
  const live = new Map();                                     // key -> {t0, seen}
  const STORE = "dtcWaitSeconds";
  const known = () => { try { return JSON.parse(localStorage.getItem(STORE)) || {}; } catch { return {}; } };

  const about = (s, usual) => Math.min(99, Math.floor(s <= usual ? (90 * s) / usual : 99 - (9 * usual) / s));
  const mins = (s) => (s < 90 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min`);

  function bar(el, pct, words) {
    let b = el.querySelector(":scope > .wp");
    if (!b) {
      b = document.createElement("span");
      b.className = "wp";
      b.innerHTML = '<progress max="100"></progress> <b></b> <small></small>';
      el.append(b);
    }
    b.querySelector("progress").value = pct;
    b.querySelector("b").textContent = words[0];
    b.querySelector("small").textContent = words[1];
  }

  function tick() {
    const now = Date.now(), seen = new Set();
    for (const el of document.querySelectorAll(".status, .note, [data-wait], [data-wait-pct]")) {
      if (el.dataset.waitPct !== undefined) { const p = Math.round(Number(el.dataset.waitPct) || 0); bar(el, p, [`${p} %`, ""]); continue; }
      const text = [...el.childNodes].filter((n) => !n.classList?.contains("wp")).map((n) => n.textContent).join("");
      const own = el.dataset.wait !== undefined || (WORDS.test(text) && !/ \d+ %/.test(text));
      if (!own || (el.dataset.wait === undefined && el.closest("button")) || el.parentElement?.querySelector(":scope > progress")) { el.querySelector(":scope > .wp")?.remove(); continue; }
      const kind = (el.dataset.wait || text).replace(/[\d(].*$/s, "").trim().slice(0, 60), key = `${location.pathname}?${kind}`;
      seen.add(key);
      const from = now - 1000 * (Number(el.dataset.waitS) || 0);
      const w = live.get(key) || { t0: from, kind };
      w.t0 = Math.min(w.t0, from);
      live.set(key, w);
      const s = (now - w.t0) / 1000, before = known()[kind];
      if (s < 1 || !el.getClientRects().length) continue;     // done at once, or in a tab that is not open: no bar needed
      const usual = before || (START.find(([re]) => re.test(kind)) || [0, 15])[1];
      bar(el, about(s, usual), [`about ${about(s, usual)} %`, s > usual * 1.3 ? `${mins(s)}, longer than usual` : before ? `${mins(s)}, last time ${mins(before)}` : `${mins(s)}, first time on this PC: estimated`]);
    }
    for (const [key, w] of live) {
      if (seen.has(key)) { w.gone = 0; continue; }
      if (!w.gone) { w.gone = now; continue; }                // the page draws the line again in between: not finished yet
      if (now - w.gone < 1500) continue;
      live.delete(key);
      const s = (w.gone - w.t0) / 1000;
      if (s >= 1) { const all = known(); all[w.kind] = Math.round(all[w.kind] ? (all[w.kind] + s) / 2 : s); try { localStorage.setItem(STORE, JSON.stringify(all)); } catch { /* private window */ } }
    }
  }
  setInterval(tick, 500);
  return { about };
})();
