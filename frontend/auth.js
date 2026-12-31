// Release name (VERSION) in the page footer. Logged-in user in the page header: Admin (users, permissions, activity, backups), the user's name and Log out. The AI assistant panel when it is switched on.
// A login that ended (12 h without use, or logged out in another tab): go to the login page and come back here,
// instead of "Please log in." in every panel (stage 74c)
(function () {
  const plain = window.fetch.bind(window);
  let gone = false;
  window.fetch = async (...args) => {
    const res = await plain(...args);
    const url = String(args[0]?.url || args[0] || "");
    if (res.status === 401 && !gone && url.includes("/api/") && !url.includes("/api/auth/") && !location.pathname.startsWith("/login")) {
      const body = await res.clone().json().catch(() => ({}));
      if (!body.setup) {
        gone = true;
        location.href = `/login?next=${encodeURIComponent(location.pathname + location.search)}`;
      }
    }
    return res;
  };
})();

// stage 77m: the menu waits for /api/auth/me; while the app was busy that call could fail and the menu stayed short
// (no Output packs, Admin, name or Log out). It is asked again a few times instead.
(async function menu(tries = 0) {
  try {
    const res = await fetch("/api/auth/me");
    if (!res.ok) throw new Error(`answer ${res.status}`);
    const me = await res.json();
    const foot = document.querySelector("footer .footnote");
    if (foot && me.version) foot.textContent = `© Design to Cost · Part Cost Estimator ${me.version}`;
    loadAssistant();
    const ul = document.querySelector("header nav ul");
    if (!ul) return;
    if (me.permissions && !me.permissions.see_master_data)       // prices and design rules: only for those who may see them
      document.querySelectorAll('a[href^="/master-data"], a[href^="/rates"]').forEach((a) => (a.closest("nav") ? a.parentElement.remove() : a.replaceWith(...a.childNodes)));
    if (!ul.querySelector('a[href="/output-packs"]')) {      // stage 66: the Output packs page, after Parts
      const li = document.createElement("li");
      li.innerHTML = `<a href="/output-packs">Output packs</a>`;
      const parts = ul.querySelector('a[href="/parts"]');
      if (parts) parts.parentElement.after(li); else ul.appendChild(li);
    }
    // stage 73: menu order Dashboard, Import, Parts, Output packs, Harness & PCB, Estimate, Rates, Master data, Help, Admin
    const dash = ul.querySelector('a[href="/dashboard"]'), imp = ul.querySelector('a[href="/import"]');
    if (dash && imp) dash.parentElement.after(imp.parentElement);
    // 31 Dec 2026: the Image to 3D.Step page (photos -> STEP), right after Import
    if (imp && !ul.querySelector('a[href="/image-to-3d"]')) {
      const li = document.createElement("li");
      li.innerHTML = `<a href="/image-to-3d">Image to 3D.Step</a>`;
      imp.parentElement.after(li);
    }
    // stage 71c: no Family tools page in the menu: a family tool is set in Import and shown on the part page (Tool / mould cost)
    if (!ul.querySelector('a[href="/admin"]')) {
      const admin = document.createElement("li");
      admin.innerHTML = `<a href="/admin" ${location.pathname === "/admin" ? 'class="active" aria-current="page"' : ""}>Admin</a>`;
      ul.appendChild(admin);
    }
    if (me.mode !== "server" || !me.user || ul.querySelector("li.who")) return;
    const li = document.createElement("li");
    li.className = "who";
    li.innerHTML = `<span title="Role: ${me.user.role}">${(me.user.name || me.user.username).replace(/[<>&"]/g, "")} · ${me.user.role}</span> · <a href="#" id="logoutLink">Log out</a>`;
    ul.appendChild(li);
    document.getElementById("logoutLink").addEventListener("click", async (e) => {
      e.preventDefault();
      await fetch("/api/auth/logout", { method: "POST" });
      location.href = "/login";
    });
  } catch {
    if (tries < 20) setTimeout(() => menu(tries + 1), 3000);      // the app is busy or restarting: ask again
    return;
  }

  // AI assistant (stage 36): the chat panel, when the admin has switched it on and saved a key (Admin → AI assistant).
  async function loadAssistant() {
    try {
      const s = await (await fetch("/api/bot/status")).json();
      if (!s.enabled || document.querySelector('script[src="/static/bot.js"]')) return;
      const js = document.createElement("script");
      js.src = "/static/bot.js";
      document.body.appendChild(js);
    } catch { /* offline: no assistant */ }
  }
})();
