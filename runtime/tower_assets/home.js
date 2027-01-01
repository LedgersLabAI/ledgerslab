/* Quadrahelm's home: the globe in the middle, what you say and hear under it, and small panels round it.
   Any screen opens in one window beside the globe. This file only places and moves things: jarvis.js
   decides what the panels say and which screen is open. */
(() => {
  "use strict";
  // Where each panel sits. Wide: two columns each side of the globe; narrower: one; phone: only what matters now.
  const WIDE = [["agents", "replay", "deploy"], ["learning", "needs-you", "tasks"], ["ledger", "qa", "prs"], ["projects", "controls", "behind"]];
  const NARROW = [["needs-you", "tasks", "agents"], ["qa", "prs", "ledger"]];
  // Every panel's place, worked out from the space there is, so that nothing can cover anything else.
  // names: the panels there are, in order; loud: {name: 0 quiet, 1 worth a look, 2 needs you, 3 stopped};
  // lit: panels to bring up on a phone; only: the one in focus; talk: height of the words; low: top of the buttons.
  function places({W, H, low, talk, names, loud = {}, lit = [], only = null, typing = false}) {
    const phone = W <= 760, out = {}, top = phone && typing ? 70 : 6; let width = W, base = low;
    talk = Math.max(phone ? 132 : 128, talk);
    if (phone) {
      const want = only ? [only] : [...names.filter((n) => loud[n] >= 2), ...lit, "needs-you", "qa", "tasks", "agents"].filter((n, i, all) => names.includes(n) && all.indexOf(n) === i);
      const rows = only ? 1 : H > 640 ? 2 : 1, cols = only ? 1 : 2, h = 78, g = 10, w = (W - 28 - g * (cols - 1)) / cols;
      const shown = [...lit.filter((n) => names.includes(n)), ...want.filter((n) => !lit.includes(n))].slice(0, rows * cols).sort((a, b) => want.indexOf(a) - want.indexOf(b));
      base = low - rows * h - (rows - 1) * g;
      shown.forEach((n, k) => { out[n] = {x: 14 + (k % cols) * (w + g), y: base + Math.floor(k / cols) * (h + g), w, h, yaw: 0}; });
      base -= 12;
    } else {
      const lanes = (W >= 1060 ? WIDE : NARROW).map((l) => l.filter((n) => names.includes(n))), two = lanes.length === 4, g = Math.max(20, W / 55);  // they lean, so a wider screen needs a wider gap
      width = Math.max(330, W * (two ? .37 : .44));
      const side = (W - width) / 2 - 16, inner = two ? (side - g) * .57 : side, outer = side - g - inner;
      lanes.forEach((lane, l) => {
        const left = l < lanes.length / 2, near = !two || l === 1 || l === 2, w = near ? inner : outer, off = two && !near ? 26 : 0;
        const x = left ? (near && two ? 16 + outer + g : 16) : W - 16 - (near && two ? outer + g : 0) - w;
        const share = lane.map((n) => (loud[n] >= 2 ? 1.55 : 1)), sum = share.reduce((a, b) => a + b, 0), room = H - 24 - off * 2 - g * (lane.length - 1);
        let y = 10 + off;
        lane.forEach((n, r) => { const h = room * share[r] / sum; out[n] = {x, y, w, h, yaw: left ? 5 : -5}; y += h + g; });
      });
    }
    const room = base - talk - top, size = Math.max(90, Math.min(room / 1.12, width / (phone ? 1.12 : 1.16)));
    return {out, phone, cx: W / 2, cy: top + room / 2, size, words: {bottom: H - base, width: width - 28}};
  }
  if (typeof module !== "undefined") { module.exports = {places, WIDE, NARROW}; return; }

  const $ = (id) => document.getElementById(id), still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const ease = (x) => { x = Math.max(0, Math.min(1, x)); return 1 - Math.pow(1 - x, 3); };
  const space = $("space"), win = $("win");
  const boxes = new Map(), loud = {};
  let spots = null, open = null, only = null, lit = [], away = 0, last = performance.now(), born = 0;
  // The hint is never cut in half: a narrow typing box gets a shorter one.
  function hint() { const t = $("ask-text"); if (t.clientWidth) t.placeholder = t.clientWidth < 196 ? "Type here" : "Type to Quadrahelm"; }
  function lay() {
    if (open) {
      if (space.clientWidth <= 760) space.style.setProperty("--ft", Math.max(112, $("talkbox").offsetTop + $("talkbox").offsetHeight + 10) + "px");
      else space.style.setProperty("--room", Math.max(90, $("foot").offsetTop - $("talkbox").offsetTop - 10) + "px");   // the words stop above the typing box
      return hint();
    }
    spots = places({W: space.clientWidth, H: space.clientHeight, low: $("foot").offsetTop - 12, talk: $("talkbox").offsetHeight, names: [...boxes.keys()], loud, lit, only, typing: space.classList.contains("typing")});
    const put = (n, v) => space.style.setProperty("--" + n, v + "px");
    put("sy", spots.cy); put("ss", spots.size); put("tb", spots.words.bottom); put("cw", spots.words.width);
    for (const [n, b] of boxes) { const s = spots.out[n]; b.style.display = s ? "" : "none"; if (s) { b.classList.toggle("tight", s.h < 142); b.classList.toggle("small", s.h < 112); } }
    hint();
  }
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  // The small panels: [{page, name, big, small, rows: [{logo, text}], bars: [0 to 1], meter: 0 to 1, loud, busy}]
  function show(list) {
    const kept = new Set(list.map((m) => m.page)); let same = kept.size === boxes.size;
    for (const [n, b] of boxes) if (!kept.has(n)) { b.remove(); boxes.delete(n); }
    list.forEach((m, i) => {
      let b = boxes.get(m.page);
      if (!b) { same = false; b = el("a", "mini"); b.href = "#/" + m.page; b.dataset.open = m.page; b.hot = 0; b.order = i; boxes.set(m.page, b); $("minis").append(b); }
      const sig = JSON.stringify(m); if (b.sig === sig) return; b.sig = sig;
      const rows = el("span", "g"); rows.append(...(m.rows || []).slice(0, 4).map((r) => { const x = el("i", ""); if (r.logo) { const img = el("img"); img.src = r.logo; img.alt = ""; x.append(img); } x.append(r.text); return x; }));
      const bars = m.bars && el("span", "bars"); if (bars) bars.append(...m.bars.map((v) => { const x = el("i"); x.style.height = Math.round(v * 96) + "%"; return x; }));
      const meter = m.meter != null && el("span", "meter"); if (meter) { const x = el("i"); x.style.width = Math.round(Math.max(0, Math.min(1, m.meter)) * 100) + "%"; meter.append(x); }
      b.replaceChildren(...[el("h2", "", m.name), el("b", "", m.big), el("small", "", m.small), bars, meter, rows.childNodes.length ? rows : null].filter(Boolean));
      b.setAttribute("aria-label", `${m.name}: ${m.big} ${m.small}. Open`);
      b.classList.toggle("busy", !!m.busy); if (loud[m.page] !== m.loud) same = false; loud[m.page] = m.loud || 0;
      for (const n of [0, 1, 2, 3]) b.classList.toggle("l" + n, loud[m.page] === n);
    });
    if (!born) born = performance.now() + 250;
    if (!same || !spots) lay();
  }
  // A panel lights up when something happens in it.
  function glow(page) { const b = boxes.get(page); if (!b) return; lit = [page]; b.classList.add("lit"); lay(); setTimeout(() => { b.classList.remove("lit"); if (lit[0] === page) lit = []; lay(); }, 5200); }
  // Focus: one panel stays and the rest fade right back, until you leave it.
  function focus(page) { only = page && boxes.has(page) ? page : null; space.classList.toggle("focus", !!only); $("leave").hidden = !only; lay(); return !page || !!only; }
  // How things stand, in words and colour: "ok", "warn" or "bad".
  function health(kind, text) { const p = $("health"); p.className = kind; if (p.textContent !== text) p.textContent = text; }
  function typing(on) { $("ask").hidden = !on; space.classList.toggle("typing", on); $("kbd").setAttribute("aria-expanded", String(on)); $("kbd").textContent = on ? "Hide" : "Type"; lay(); if (on) $("ask-text").focus(); }

  // The window: it grows out of its small panel, slides on "next" and "previous", and folds back into the globe.
  const EASE = "cubic-bezier(.2,.9,.25,1)"; let closing = null;
  function bring(page, dir) {
    const was = open, box = boxes.get(page), from = !was && box && box.offsetWidth ? box.getBoundingClientRect() : null, orb = $("ballbtn").getBoundingClientRect();
    if (closing) { closing.cancel(); closing = null; }
    open = page; win.hidden = false; space.classList.add("open"); lay();
    if (still() || was === page) return;
    const to = win.getBoundingClientRect(), f = from || (was ? null : {left: orb.left + orb.width / 2, top: orb.top + orb.height / 2, width: 60, height: 40});
    win.getAnimations().forEach((a) => a.cancel());
    if (dir) win.animate([{transform: `translateX(${dir * 90}px)`, opacity: 0}, {transform: "none", opacity: 1}], {duration: 320, easing: EASE});
    else if (f) win.animate([{transform: `translate(${f.left - to.left}px,${f.top - to.top}px) scale(${f.width / to.width},${f.height / to.height})`, opacity: .3}, {opacity: 1, offset: .4}, {transform: "none", opacity: 1}], {duration: 620, easing: EASE});
    else win.animate([{transform: "translateX(60px) scale(.94)", opacity: 0}, {transform: "none", opacity: 1}], {duration: 420, easing: EASE});
  }
  function home() {
    if (!open) { win.hidden = true; return; }
    const page = open, box = boxes.get(page), from = win.getBoundingClientRect();
    open = null; space.classList.remove("open"); lay();
    const done = () => { if (open) return; win.hidden = true; closing = null; if (box && document.activeElement === document.body) box.focus({preventScroll: true}); };
    if (still()) { done(); return; }
    const orb = $("ballbtn").getBoundingClientRect(), s = spots && spots.out[page], o = space.getBoundingClientRect(), to = s ? {left: o.left + s.x, top: o.top + s.y, width: s.w, height: s.h} : {left: orb.left + orb.width / 2, top: orb.top + orb.height / 2, width: 60, height: 40};
    // It has left its place in the layout, so it is held where it was while it folds away.
    Object.assign(win.style, {left: from.left - o.left + "px", top: from.top - o.top + "px", width: from.width + "px", height: from.height + "px", right: "auto", bottom: "auto"});
    closing = win.animate([{transform: "none", opacity: 1}, {transform: `translate(${to.left - from.left}px,${to.top - from.top}px) scale(${to.width / from.width},${to.height / from.height})`, opacity: 0}], {duration: 380, easing: "cubic-bezier(.5,0,.6,1)", fill: "forwards"});
    const clear = () => { for (const k of ["left", "top", "width", "height", "right", "bottom"]) win.style[k] = ""; };
    closing.onfinish = () => { const a = closing; clear(); done(); if (a) a.cancel(); }; closing.oncancel = clear;
  }

  // The panels spread out from the globe, then float a little: always less than half the gap between two of them.
  const eyes = {x: 0, y: 0, tx: 0, ty: 0};
  if (matchMedia("(pointer: fine)").matches) addEventListener("pointermove", (e) => { eyes.tx = e.clientX / innerWidth - .5; eyes.ty = e.clientY / innerHeight - .5; }, {passive: true});
  function float(t) {
    requestAnimationFrame(float); const gap = Math.min(.1, (t - last) / 1000) || 0; last = t; if (!spots || !born || document.hidden) return;
    const quiet = still(), near = (n) => (quiet ? 1 : 1 - Math.exp(-gap * n));
    away += ((open ? 1 : 0) - away) * near(7);
    if (open && away > .995) { if (!space.classList.contains("gone")) space.classList.add("gone"); return; }
    space.classList.remove("gone");
    for (const n of ["x", "y"]) eyes[n] += (eyes["t" + n] - eyes[n]) * (1 - Math.exp(-gap * 3));
    for (const [name, b] of boxes) {
      const s = spots.out[name], i = b.order; if (!s) continue;
      const k = quiet ? 1 : ease((t - born - i * 70) / 900), a = quiet ? 0 : t / 1000, hot = b.matches(":hover,:focus-visible") ? 1 : 0; b.hot += (hot - b.hot) * .15;
      if (!b.at || quiet) b.at = {...s}; else for (const n of ["x", "y", "w", "h"]) b.at[n] += (s[n] - b.at[n]) * near(9);
      const p = b.at, amp = spots.phone || quiet ? 0 : 3.5, lean = spots.phone || quiet ? 0 : 6, x = p.x + Math.sin(a * .3 + i * 1.7) * amp - eyes.x * lean, y = p.y + Math.sin(a * .38 + i * 2.1) * amp - eyes.y * lean, px = spots.cx - p.w / 2, py = spots.cy - p.h / 2;
      b.back = (b.back || 0) + ((only && only !== name ? 1 : 0) - (b.back || 0)) * near(4);
      const hidden = b.back > .5; b.tabIndex = hidden || open ? -1 : 0; b.style.pointerEvents = hidden ? "none" : "";
      b.style.width = p.w + "px"; b.style.height = p.h + "px"; b.style.opacity = k * (1 - away) * (loud[name] || hot || spots.phone ? 1 : .85) * (1 - b.back * .94);
      b.style.transform = `perspective(1900px) translate3d(${px + (x - px) * k}px,${py + (y - py) * k}px,${-away * 260}px) rotateY(${s.yaw * (1 - b.hot) + (1 - k) * 90}deg) scale(${.2 + .8 * k + b.hot * .015})`;
    }
  }
  requestAnimationFrame(float);
  // A swipe goes to the next screen. It is mostly sideways, and does not start on something that scrolls sideways itself.
  let turn = null, from = null;
  space.addEventListener("touchstart", (e) => {
    const t = e.touches[0]; let n = e.target, busy = e.touches.length > 1 || !!n.closest("input,textarea,select,.map,.lmap");
    for (; n && n !== space && !busy; n = n.parentElement) if (n.scrollWidth > n.clientWidth + 4 && /auto|scroll/.test(getComputedStyle(n).overflowX) && n.id !== "view") busy = true;
    from = busy ? null : [t.clientX, t.clientY];
  }, {passive: true});
  space.addEventListener("touchend", (e) => { if (!from) return; const t = e.changedTouches[0], x = t.clientX - from[0], y = t.clientY - from[1]; from = null; if (turn && Math.abs(x) > 55 && Math.abs(x) > Math.abs(y) * 1.6) turn(x < 0 ? 1 : -1); }, {passive: true});
  $("kbd").addEventListener("click", () => typing($("ask").hidden));
  addEventListener("resize", lay);
  if (window.ResizeObserver) { const see = new ResizeObserver(() => requestAnimationFrame(lay)); for (const id of ["talkbox", "foot", "space"]) see.observe($(id)); }
  window.QuadrahelmHome = {show, glow, focus, health, typing, bring, home, lay, onTurn(fn) { turn = fn; }, get open() { return open; }, get only() { return only; },
    // Where a small panel is, so the talking intro's panels can settle on it.
    spot(page) { const s = spots && spots.out[page]; if (!s || open) return null; const o = space.getBoundingClientRect(); return {left: o.left + s.x, top: o.top + s.y, width: s.w, height: s.h, right: o.left + s.x + s.w, bottom: o.top + s.y + s.h}; }};
})();
