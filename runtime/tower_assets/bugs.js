"use strict";
// Tells Quadrahelm when one of its own scripts fails (#360), so the bug list
// can show it. Sends the error's type, our script's name, the line and the
// page's section. The error's message is never sent: it can hold what someone
// typed. Loaded before the other scripts so that it sees their errors too.
(() => {
  const KINDS = ["TypeError", "ReferenceError", "RangeError", "SyntaxError", "EvalError", "URIError"];
  const sent = new Set();   // each fault once per page load
  function report(error, file, line) {
    const kind = error && error.name;
    if (!KINDS.includes(kind) || /fetch|network|load failed/i.test(error.message || "")) return;   // offline isn't a bug
    if (!file) {
      const at = /\/([\w.-]+\.js)(?:\?[^:\s)]*)?:(\d+)/.exec(error.stack || "");
      if (!at) return;
      file = at[1]; line = Number(at[2]);
    }
    const key = kind + file + line;
    if (sent.has(key) || sent.size >= 20) return;
    sent.add(key);
    const view = (window.location.hash.match(/^#\/([a-z-]+)/) || [])[1] || "dashboard";
    fetch("/api/jarvis/bugs/report", {method: "POST", cache: "no-store", credentials: "same-origin", keepalive: true,
      headers: {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"},
      body: JSON.stringify({kind, file, line, view})}).catch(() => {});
  }
  window.addEventListener("error", (e) => {
    let file = "";
    try { const u = new URL(e.filename); if (u.origin === window.location.origin) file = u.pathname.slice(1); } catch (_) { return; }
    if (file) report(e.error, file, e.lineno);
  });
  window.addEventListener("unhandledrejection", (e) => report(e.reason));
})();
