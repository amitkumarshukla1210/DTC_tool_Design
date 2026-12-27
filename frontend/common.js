// Small helpers shared by the register pages (Dashboard, Parts, Import).
window.DTC = (function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = (v, d = 0) => (v == null || v === "" ? "—" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }));
  const inr = (v) => (v == null ? "—" : `INR ${fmt(v, 0)}`);

  async function api(url, opts = {}) {
    const isForm = opts.body instanceof FormData;
    const res = await fetch(url, { ...(isForm ? {} : { headers: { "Content-Type": "application/json" } }), ...opts });
    const body = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
    if (!res.ok) {
      const d = body?.detail;
      throw new Error(Array.isArray(d) ? d.map((x) => `${x.loc?.at(-1)}: ${x.msg}`).join("; ") : d || res.statusText);
    }
    // something of a part was saved, or a step's result was made: the part page reads its steps and revisions again
    const m = /^\/api\/parts\/(\d+)(?:\/([^?]*))?/.exec(url);
    if (m && !/^steps/.test(m[2] || "") && ((opts.method && opts.method !== "GET") || /^(design-analysis|sheet-layout|stage-drawings|crack-check|simulation|tool-design|fea)$/.test(m[2] || ""))) {
      window.dispatchEvent(new CustomEvent("dtc:part", { detail: m[1] }));
    }
    return body;
  }

  let meta = null;
  async function registerMeta() {
    meta ??= await api("/api/register-meta");
    return meta;
  }
  const options = (list, value, blank) =>
    (blank != null ? `<option value="">${esc(blank)}</option>` : "") +
    list.map((o) => `<option value="${esc(o.code ?? o)}" ${String(o.code ?? o) === String(value ?? "") ? "selected" : ""}>${esc(o.name ?? o)}</option>`).join("");

  function status(el, msg, kind = "") {
    el.textContent = msg;
    el.className = `status ${kind}`;
  }

  // the month whose rates cost a part: two years back to this month (rates have 24 months of history), as "Dec 2026"
  const monthName = (m) => new Date(`${m}-01T00:00:00`).toLocaleDateString("en-GB", { month: "short", year: "numeric" }).replace("Sept", "Sep");
  const monthOptions = (value, now) => {
    const list = Array.from({ length: 25 }, (_, i) => { const d = new Date(Number(now.slice(0, 4)), Number(now.slice(5, 7)) - 1 - i, 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; });
    if (value && !list.includes(value)) list.push(value);
    return list.sort().reverse().map((m) => `<option value="${m}"${m === value ? " selected" : ""}>${monthName(m)}</option>`).join("");
  };

  const thumb = (fileId, cls = "thumb") =>
    fileId ? `<img class="${cls}" src="/api/files/${fileId}" alt="" loading="lazy" />` : `<span class="${cls} none">no 3D</span>`;

  // Optional GPU engine: while any page of the app is open it tells the engine every minute (the engine stops itself 10 min
  // after the last one). With the engine Off the app answers at once and nothing else happens.
  let gpuMode = "";
  async function gpuBeat() {
    try {
      const r = await fetch("/api/gpu/heartbeat", { method: "POST" });
      if (r.ok) gpuMode = (await r.json()).mode || "";
    } catch (_) { /* offline: try next minute */ }
  }
  if (!window.DTC_NO_GPU_BEAT) {
    setTimeout(gpuBeat, 5000);
    setInterval(gpuBeat, 60000);
  }
  const gpuOn = () => gpuMode && gpuMode !== "off";

  return { $, esc, fmt, inr, api, registerMeta, options, status, thumb, monthName, monthOptions, gpuOn };
})();
