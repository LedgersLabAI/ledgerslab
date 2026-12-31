/* Quadrahelm's colour. Blue is the colour it is designed in; "make it red" turns every blue in the
   style sheets, and the globe, into that colour. Lightness is kept, so what was readable stays readable.
   Greens, ambers and reds that carry a meaning, the AI companies' own colours and their logos stay as they are. */
(() => {
  "use strict";
  const NAMES = {red: "#ff2d2d", crimson: "#dc143c", scarlet: "#ff2400", ruby: "#e0115f", maroon: "#a02040", burgundy: "#9a1f40", orange: "#ff8a00", amber: "#ffb000", gold: "#ffc21a", golden: "#ffc21a", yellow: "#ffe600", lemon: "#fff04a",
    lime: "#a6ff00", green: "#1fdc55", emerald: "#10c878", mint: "#5ff0b0", olive: "#a0a020", teal: "#00c2b2", turquoise: "#22dfd0", aqua: "#00e0ff", cyan: "#00e0ff", purple: "#9a3dff", violet: "#8a4dff", indigo: "#5a3dff", lavender: "#b79dff", magenta: "#ff22e0", fuchsia: "#ff22c0",
    pink: "#ff5fae", rose: "#ff4d7a", coral: "#ff6f55", peach: "#ffa680", salmon: "#ff8068", copper: "#e08040", bronze: "#d08a38", brown: "#b8743a", silver: "#c4c8d0", grey: "#a8a8a8", gray: "#a8a8a8", white: "#ffffff", black: "#808080", blue: null};
  const lin = (x) => x <= .04045 ? x / 12.92 : Math.pow((x + .055) / 1.055, 2.4), gam = (x) => x <= .0031308 ? 12.92 * x : 1.055 * Math.pow(x, 1 / 2.4) - .055;
  // sRGB, 0 to 1, to lightness, colourfulness and hue (OKLCH), and back
  function toLch([r, g, b]) {
    r = lin(r); g = lin(g); b = lin(b);
    const l = Math.cbrt(.4122214708 * r + .5363325363 * g + .0514459929 * b), m = Math.cbrt(.2119034982 * r + .6806995451 * g + .1073969566 * b), s = Math.cbrt(.0883024619 * r + .2817188376 * g + .6299787005 * b);
    const A = 1.9779984951 * l - 2.428592205 * m + .4505937099 * s, B = .0259040371 * l + .7827717662 * m - .808675766 * s;
    return [.2104542553 * l + .793617785 * m - .0040720468 * s, Math.hypot(A, B), (Math.atan2(B, A) * 180 / Math.PI + 360) % 360];
  }
  function raw(L, C, h) {
    const a = C * Math.cos(h * Math.PI / 180), b = C * Math.sin(h * Math.PI / 180), l = (L + .3963377774 * a + .2158037573 * b) ** 3, m = (L - .1055613458 * a - .0638541728 * b) ** 3, s = (L - .0894841775 * a - 1.291485548 * b) ** 3;
    return [4.0767416621 * l - 3.3077115913 * m + .2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s, -.0041960863 * l - .7034186147 * m + 1.707614701 * s];
  }
  function toRgb(L, C, h) {                                   // the most colour a screen can show at this lightness, up to C
    const ok = (x) => x.every((n) => n >= -.0005 && n <= 1.0005); let lo = 0, hi = C;
    if (!ok(raw(L, C, h))) { for (let i = 0; i < 18; i++) { const mid = (lo + hi) / 2; if (ok(raw(L, mid, h))) lo = mid; else hi = mid; } C = lo; }
    return raw(L, C, h).map((x) => gam(Math.max(0, Math.min(1, x))));
  }
  const hexRgb = (x) => { x = x.replace("#", ""); if (x.length < 6) x = [...x].map((c) => c + c).join(""); return [0, 2, 4].map((i) => parseInt(x.slice(i, i + 2), 16) / 255); };
  // A colour by name ("dark red", "gold") or as #hex. {name, hex, hue, some}: `some` is how colourful, 0 for grey. Blue is {name: "blue", home: true}.
  function parse(text) {
    const t = String(text || "").toLowerCase().trim(); let name = t, hex = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/.test(t) ? t : null;
    if (!hex) { const w = t.replace(/[^a-z ]/g, " ").split(/\s+/).filter((x) => Object.hasOwn(NAMES, x)); if (!w.length) return null; name = w[w.length - 1]; if (name === "blue") return {name, home: true}; hex = NAMES[name]; }
    const [, c, h] = toLch(hexRgb(hex)); return {name, hex, hue: h, some: Math.min(1, c / .13) < .2 ? 0 : Math.min(1, c / .13)};
  }
  const BLUE = (c, h) => c > .018 && h >= 195 && h <= 300;
  const round = (x) => Math.round(x * 255);
  function turn(rgb, to) { const [L, C, h] = toLch(rgb); if (!BLUE(C, h)) return null; return toRgb(L, C * to.some, to.hue); }
  const COLOUR = /#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b|rgba?\(\s*[\d.]+[\s,]+[\d.]+[\s,]+[\d.]+(?:\s*[,/]\s*[\d.]+%?)?\s*\)/g;
  // Every blue in a piece of CSS, in the new colour; anything else is left alone.
  function css(text, to) {
    if (!to || to.home) return text;
    return text.replace(COLOUR, (m) => {
      let rgb, alpha = "";
      if (m[0] === "#") { const n = m.length - 1; rgb = hexRgb(n === 4 || n === 3 ? m.slice(0, 4) : m.slice(0, 7)); if (n === 8) alpha = " / " + parseInt(m.slice(7), 16) / 255; if (n === 4) alpha = " / " + parseInt(m[4] + m[4], 16) / 255; }
      else { const x = m.match(/[\d.]+%?/g); rgb = x.slice(0, 3).map((n) => parseFloat(n) / 255); if (x[3]) alpha = " / " + x[3]; }
      const out = turn(rgb, to); return out ? `rgb(${out.map(round).join(" ")}${alpha})` : m;
    });
  }
  // The globe's three colours, deep, lit and hottest, each 0 to 1. Blue is the video's own.
  const HOME = [[.06, .30, 1], [.12, .88, 1], [.8, .97, 1]];
  function tones(to) {
    if (!to || to.home) return HOME;
    if (!to.some) return [[.42, .45, .5], [.75, .78, .82], [1, 1, 1]];
    let best = [0, 0, 0], most = 0; for (let L = .45; L < .97; L += .02) { const x = toRgb(L, .4, to.hue), c = toLch(x)[1]; if (c > most) { most = c; best = x; } }
    const top = Math.max(...best), pure = best.map((x) => x / top), up = (k) => pure.map((x) => x + (1 - x) * k);
    return [pure.map((x) => Math.max(.03, x * x * (x > .99 ? 1 : .8))), up(.28), up(.82)];
  }
  // The same as a 3 by 3 grid of numbers that turns the video's three colours into these, for the graphics card (column by column).
  function matrix(to) {
    const [a, b, c] = HOME, t = tones(to), cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]], x = cross(b, c), y = cross(c, a), z = cross(a, b), det = a[0] * x[0] + a[1] * x[1] + a[2] * x[2], out = [];
    for (let col = 0; col < 3; col++) for (let row = 0; row < 3; row++) out.push((t[0][row] * x[col] + t[1][row] * y[col] + t[2][row] * z[col]) / det);
    return out;
  }
  // Recolours the page's own style sheets. The first call remembers how each rule was, so any colour starts from blue.
  const kept = new Map(); let now = null;
  function rules(list, fn) { for (const r of list) { if (r.style) fn(r); if (r.cssRules && r.cssRules.length) rules(r.cssRules, fn); } }
  function wear(to) {
    now = to && !to.home ? to : null;
    for (const sheet of document.styleSheets) {
      let list; try { list = sheet.cssRules; } catch (_) { continue; }                 // another site's sheet, such as fonts
      rules(list, (r) => { if (!kept.has(r)) { const was = r.style.cssText; if (css(was, {hue: 0, some: 1}) === was) { kept.set(r, null); return; } kept.set(r, was); } const was = kept.get(r); if (was != null) r.style.cssText = css(was, now); });
    }
    return now;
  }
  // What a sentence asks for, without a model: {name…} for a colour, {home: true} for the usual blue, or null.
  function asked(text) {
    const t = String(text || "").toLowerCase().replace(/\u2019/g, "'").replace(/[^a-z' ]+/g, " ").replace(/\s+/g, " ").trim(), to = parse(t);
    if (/\b(?:back to|restore|reset|undo)\b.*\b(?:normal|default|original|usual|colou?rs?)\b|\b(?:normal|default|original|usual) colou?rs?\b/.test(t) && (!to || to.home)) return parse("blue");
    if (!to || /\b(?:logo|status|label|agent|pull request|why|what)\b/.test(t)) return null;
    const verb = /\b(?:change|make|turn|switch|set|paint|go|use|want|put|try|give|theme|colou?r)\b/.test(t), thing = /\b(?:colou?rs?|design|dash ?board|theme|screens?|everything|all|globe|ball|look|page|app|platform|background|interface|quad\w*|it|this|back)\b/.test(t);
    return verb && thing || t.split(" ").length <= 2 && t.split(" ").every((w) => Object.hasOwn(NAMES, w) || /^(?:please|now|dark|light|bright)$/.test(w)) ? to : null;
  }
  const api = {parse, css, tones, matrix, wear, asked, toLch, names: Object.keys(NAMES), get now() { return now; }};
  if (typeof module !== "undefined") module.exports = api; else window.QuadrahelmLook = api;
})();
