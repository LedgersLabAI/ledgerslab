"use strict";
// When one of this page's own files doesn't arrive (the site was restarting as it
// opened), say so and open the page again once the site answers. Loaded before the
// other files so that it sees them fail. jarvis.js doesn't start on a page with a part missing.
(() => {
  const KEY = "quadrahelm.reloads", MOST = 4, WITHIN = 300000, EVERY = 3000;
  const WAIT = "Quadrahelm didn’t load completely. The site is probably restarting. I’ll open it again as soon as it answers.";
  const STUCK = "Part of Quadrahelm still isn’t loading. Reload the page in a few minutes; if it keeps happening, tell your administrator.";
  // Is the site answering? True only for its own reply, not a host's error page.
  async function up() {
    try { const r = await fetch("/healthz", {cache: "no-store"}); return r.ok && (await r.json()).ok === true; } catch (_) { return false; }
  }
  function words(text) {
    const put = () => { const it = document.getElementById("it"); if (it) { it.textContent = text; it.className = "long"; } };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", put); else put();
  }
  const api = {incomplete: false, up, missing() {
    if (api.incomplete) return;
    api.incomplete = true;
    let before = [];
    const keep = (list) => sessionStorage.setItem(KEY, JSON.stringify(list));
    try { before = JSON.parse(sessionStorage.getItem(KEY) || "[]").filter((t) => Date.now() - t < WITHIN); keep(before); }
    catch (_) {                                 // nothing can be kept here: one try, which the browser itself remembers
      const nav = performance.getEntriesByType("navigation")[0];
      before = nav && nav.type !== "reload" ? [] : null;
    }
    if (!before || before.length >= MOST) return words(STUCK);      // never reload for ever
    words(WAIT);
    const look = async () => {
      if (!await up()) return setTimeout(look, EVERY);
      try { keep([...before, Date.now()]); } catch (_) { /* the browser says it was reloaded */ }
      window.location.reload();
    };
    setTimeout(look, EVERY);
  }};
  window.addEventListener("error", (e) => {
    const t = e.target;
    if (t && (t.tagName === "SCRIPT" || (t.tagName === "LINK" && t.rel === "stylesheet"))) api.missing();
  }, true);
  window.QuadrahelmRestart = api;
})();
