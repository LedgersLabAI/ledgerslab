// Dark / light for the Control Centre and the classic tables, the same choice as Quadrahelm
// (Settings → Appearance or the switch at the top right). Runs before the page paints.
(() => {
  const root = document.documentElement;
  if (window.parent !== window) {        // Admin inside Quadrahelm: no second globe or top bar, and light or dark follows the page around it
    root.classList.add("framed");
    window.addEventListener("storage", (e) => { if (e.key === "jarvis.prefs") { read(); paint(); } });
  }
  let saved = null;
  const read = () => { try { saved = (JSON.parse(localStorage.getItem("jarvis.prefs") || "{}") || {}).theme; } catch (_) { saved = null; } };
  read();
  const system = () => (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const paint = () => { root.dataset.theme = saved === "light" ? "light" : saved === "system" ? system() : "dark"; };     // dark unless you chose otherwise
  paint();
  if (saved === "system") {
    try { matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => { root.dataset.theme = system(); }); } catch (_) { /* old browser */ }
  }
  const wire = () => {
    const btn = document.getElementById("theme-btn"); if (!btn || !btn.hasAttribute("data-theme-wire")) return;
    const label = () => { const next = root.dataset.theme === "dark" ? "light" : "dark"; btn.setAttribute("aria-label", `Switch to ${next} mode`); btn.title = `Switch to ${next} mode`; };
    btn.addEventListener("click", () => {
      const next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try { const p = JSON.parse(localStorage.getItem("jarvis.prefs") || "{}") || {}; p.theme = next; localStorage.setItem("jarvis.prefs", JSON.stringify(p)); } catch (_) { /* not saved */ }
      label();
    });
    label();
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire); else wire();
})();
