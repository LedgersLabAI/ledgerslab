// The ball from the intro video: the same 10,200 dots, mesh, glow and rippling grid, with the same formulas as the 3D version
// in Quadrahelm's stage.js. They are worked out here in plain code, so it needs no 3D graphics. Runs first, on its own.
(() => {
const Q = window.QBall = {voice: null, rest: false, drawn: false, ms: 0}, home = window.parent === window ? document.getElementById("ball2d") : null; let c = home, g = c && c.getContext("2d"), burst = 0, film = null; if (!g) return;
const still = matchMedia("(prefers-reduced-motion: reduce)").matches, spot = document.getElementById("spot"), TAU = Math.PI * 2;
let seed = 5; const rnd = () => { seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
// smooth noise, from a table of directions
const GR = new Float32Array(768); for (let i = 0; i < 768; i++) GR[i] = rnd() * 2 - 1; const PM = new Uint8Array(512); for (let i = 0; i < 256; i++) PM[i] = i; for (let i = 255; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)), k = PM[i]; PM[i] = PM[j]; PM[j] = k; } for (let i = 0; i < 256; i++) PM[i + 256] = PM[i];
function noise(x, y, z) {
  const i = Math.floor(x), j = Math.floor(y), k = Math.floor(z), a = x - i, b = y - j, d = z - k, u = a * a * (3 - 2 * a), v = b * b * (3 - 2 * b), w = d * d * (3 - 2 * d), X = i & 255, Y = j & 255, Z = k & 255, X1 = (X + 1) & 255, Y1 = (Y + 1) & 255, Z1 = (Z + 1) & 255;
  const p0 = PM[X], p1 = PM[X1], h = (p, yy, zz, dx, dy, dz) => { const n = PM[PM[(p + yy) & 255] + zz] * 3; return GR[n] * dx + GR[n + 1] * dy + GR[n + 2] * dz; };
  const e = h(p0, Y, Z, a, b, d), f = h(p1, Y, Z, a - 1, b, d), l = h(p0, Y1, Z, a, b - 1, d), m = h(p1, Y1, Z, a - 1, b - 1, d), n = h(p0, Y, Z1, a, b, d - 1), o = h(p1, Y, Z1, a - 1, b, d - 1), q = h(p0, Y1, Z1, a, b - 1, d - 1), r = h(p1, Y1, Z1, a - 1, b - 1, d - 1);
  const s = e + (f - e) * u, t = l + (m - l) * u, A = n + (o - n) * u, B = q + (r - q) * u, C = s + (t - s) * v, D = A + (B - A) * v; return C + (D - C) * w;
}
const smooth = (a, b, x) => { x = Math.max(0, Math.min(1, (x - a) / (b - a))); return x * x * (3 - 2 * x); };
// every point: x, y, z, a random number, its dot size (0 = mesh only), and its patch of light
const P = [], E = []; const add = (x, y, z, r, s) => { P.push(x, y, z, r, s, .5 + .8 * smooth(-.05, .22, noise(x * 2.6 + 7, y * 2.6 + 7, z * 2.6 + 7))); return P.length / 6 - 1; };
for (let i = 0; i < 9000; i++) { const y = 1 - 2 * (i + .5) / 9000, r = Math.sqrt(1 - y * y), a = i * 2.399963; add(Math.cos(a) * r, y, Math.sin(a) * r, rnd(), 2.6 + rnd() * 2.2); }
const on = (la, lo, s) => add(Math.cos(la) * Math.cos(lo), Math.sin(la), Math.cos(la) * Math.sin(lo), s ? rnd() : .5, s), ROWS = 26, COLS = 48, SEG = 4;
for (let r = 1; r < ROWS; r++) { const la = -Math.PI / 2 + Math.PI * r / ROWS, row = []; for (let k = 0; k < COLS * SEG; k++) { if (k % SEG === 0) on(la, TAU * k / COLS / SEG, 5.5 + rnd() * 3); row.push(on(la, TAU * k / COLS / SEG, 0)); } row.forEach((p, k) => E.push(p, row[(k + 1) % row.length])); }
for (let k = 0; k < COLS; k += 2) { let was = -1; for (let s = 0; s <= (ROWS - 1) * SEG; s++) { const p = on(-Math.PI / 2 + Math.PI * s / SEG / ROWS, TAU * k / COLS, 0); if (was >= 0) E.push(was, p); was = p; } }
const pts = new Float32Array(P), N = pts.length / 6, edge = new Uint16Array(E), sx = new Float32Array(N), sy = new Float32Array(N), cr = new Float32Array(N), cg = new Float32Array(N), cb = new Float32Array(N);
// colours: deep, lit, white-hot. Always the video's blue; purple while AJ speaks. Warnings show on the panels, never here.
let tone = [[.06, .30, 1], [.12, .88, 1], [.8, .97, 1]], net = [[20, 82, 255], [51, 230, 255]]; Q.paint = (t) => { tone = t; net = [t[0].map((x) => x * 255), t[1].map((x) => x * 255)]; if (t[0][2] === 1 && t[0][1] === .3) net = [[20, 82, 255], [51, 230, 255]]; }; const YOU = [[.45, .22, 1], [1, .75, 1]];
const v = [0, 0, 0]; let you = 0, dim = 1, last = performance.now(), sharp = 1, slow = 0, quick = 0; const at = {x: 0, y: 0, r: 0};
const pic = document.createElement("canvas"), pg = pic.getContext("2d"); let img = null, sum = null, S = 0;
function ball(t, R, scale) {            // R in css pixels; drawn into its own square picture
  const px = R * scale, half = Math.ceil(px * 1.95), size = half * 2; if (S !== size) { S = size; pic.width = pic.height = S; img = pg.createImageData(S, S); sum = new Float32Array(S * S * 3); } sum.fill(0);
  const [lo, mid, hi] = v, a = t * .16, ca = Math.cos(a), sa = Math.sin(a), cB = Math.cos(.32), sB = Math.sin(.32), [d0, d1, d2] = tone, y8 = you * .85, dot = px / (R < 210 ? 166 : 224), slowT = t * .35, slowU = t * .2;
  for (let i = 0, o = 0; i < N; i++, o += 6) {
    const x = pts[o], y = pts[o + 1], z = pts[o + 2], r = pts[o + 3], s = pts[o + 4];
    const push = noise(x * 1.7, y * 1.7 + slowT, z * 1.7 + slowU) * (.10 + .48 * lo) + noise(x * 4.6 + t * 1.3, y * 4.6, z * 4.6 - t) * (.03 + .26 * mid) + (s ? (r - .5) * .16 * hi : 0), m = 1 + push + Math.sin(y * 9 - t * 7) * .07 * (lo + mid);
    const X = x * m, Y = y * m, Z = z * m, qx = X * ca + Z * sa, qz = Z * ca - X * sa, qy0 = Y * cB - qz * sB, zz0 = Y * sB + qz * cB; let q0 = qx, qy = qy0, zz = zz0;
    if (burst > .001) { const an = Math.atan2(qy0, qx) + burst * (.6 + r), far = .72 + r * r + .08 * Math.sin(t * 3 + r * 40); q0 += (Math.cos(an) * far - q0) * burst; qy += (Math.sin(an) * far - qy) * burst; zz += ((r - .5) * .6 - zz) * burst; }
    const f = px * 4.2 / (4.2 - zz); sx[i] = half + q0 * f; sy[i] = half - qy * f;
    const front = Math.max(0, Math.min(1, (zz + 1) * .5)), hot = Math.max(0, Math.min(1, push * 2.4 + .25 + .45 * lo)), w = smooth(.55, 1, hot) * .6 * front, bright = (s ? (.16 + 1.15 * front * front) * (.7 + .3 * Math.sin(t * 2 + r * 60)) : (.08 + .62 * front * front) * (1 + .8 * lo) * (1 - burst)) * pts[o + 5] * dim;
    for (let q = 0; q < 3; q++) { let k = d0[q] + (d1[q] - d0[q]) * hot; k += (d2[q] - k) * w; k += (YOU[0][q] + (YOU[1][q] - YOU[0][q]) * hot - k) * y8; (q ? q === 1 ? cg : cb : cr)[i] = k * bright * 255; }
    if (!s) continue;
    const rad = Math.max(.75, dot * s * (.6 + .7 * front) * (1 + .7 * mid) * .5), cx = sx[i], cy = sy[i], x0 = Math.max(0, Math.ceil(cx - rad - .5)), x1 = Math.min(S - 1, Math.floor(cx + rad - .5)), y0 = Math.max(0, Math.ceil(cy - rad - .5)), y1 = Math.min(S - 1, Math.floor(cy + rad - .5)), R0 = cr[i], G0 = cg[i], B0 = cb[i], inv = 1 / rad;
    for (let yy = y0; yy <= y1; yy++) { const dy = yy + .5 - cy; let n = (yy * S + x0) * 3; for (let xx = x0; xx <= x1; xx++, n += 3) { const dx = xx + .5 - cx, d = 1 - Math.sqrt(dx * dx + dy * dy) * inv; if (d <= 0) continue; const k = d * Math.sqrt(d); sum[n] += R0 * k; sum[n + 1] += G0 * k; sum[n + 2] += B0 * k; } }
  }
  const lw = Math.max(.55, scale * .55);
  for (let e = 0; e < edge.length; e += 2) { const i = edge[e], j = edge[e + 1], ax = sx[i], ay = sy[i], dx = sx[j] - ax, dy = sy[j] - ay, n = Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy)))), R0 = cr[i] * lw, G0 = cg[i] * lw, B0 = cb[i] * lw, flat = Math.abs(dx) >= Math.abs(dy);
    for (let q = 0; q < n; q++) { const xx = ax + dx * q / n - .5, yy = ay + dy * q / n - .5, ix = Math.floor(xx), iy = Math.floor(yy); if (ix < 0 || iy < 0 || ix >= S - 1 || iy >= S - 1) continue; const f = flat ? yy - iy : xx - ix, n1 = (iy * S + ix) * 3, n2 = n1 + (flat ? S * 3 : 3), k = 1 - f; sum[n1] += R0 * k; sum[n1 + 1] += G0 * k; sum[n1 + 2] += B0 * k; sum[n2] += R0 * f; sum[n2 + 1] += G0 * f; sum[n2 + 2] += B0 * f; } }
  const D = img.data; for (let i = 0, n = 0, o = 0; i < S * S; i++, n += 3, o += 4) { const r = sum[n], gg = sum[n + 1], b = sum[n + 2], m = Math.max(r, gg, b); if (m < 1) { D[o + 3] = 0; continue; } const k = 255 / m; D[o] = m >= 255 ? r : r * k; D[o + 1] = m >= 255 ? gg : gg * k; D[o + 2] = m >= 255 ? b : b * k; D[o + 3] = m; }
  pg.putImageData(img, 0, 0); return half / scale;
}
// the blue grid underneath, always the video's blue; the voice runs out through it as waves
const GRID = []; for (let a = -14; a <= 14; a += .5) { const l = []; for (let b = -14; b <= 3.4; b += .29) l.push([a, b]); GRID.push(l); } for (let b = -14; b <= 3.4; b += .5) { const l = []; for (let a = -14; a <= 14; a += .29) l.push([a, b]); GRID.push(l); }
function floor(t, w, h, tall) {
  const amp = .03 + .20 * v[0] + .12 * v[1] + .26 * burst, k = h / 2 * (tall ? .5 : .62) * 4.2, X = w / 2, Y = h * .425, B = 14, bins = Array.from({length: B}, () => []);
  for (const l of GRID) { let px = 0, py = 0, was = false; for (const [a, b] of l) { const W = 4.2 - b, d = Math.hypot(a, b), wave = Math.sin(d * 2.6 - t * 4.2) * amp * Math.exp(-d * .2) * smooth(0, 1.2, d), x = X + a * k / W, y = Y - (wave - 1.42) * k / W, inside = x > -80 && x < w + 80 && y < h + 80; if (was && inside) { const crest = Math.max(0, Math.min(1, wave * 3)), al = (.12 + .55 * Math.exp(-d * .42) + .6 * crest) * Math.exp(-d * .17); if (al > .015) bins[Math.min(B - 1, Math.floor(al * B))].push(px, py, x, y); } px = x; py = y; was = inside; } }
  g.lineWidth = 1; bins.forEach((s, i) => { if (!s.length) return; const al = (i + .6) / B, m = Math.max(0, al - .5) * 1.4; g.strokeStyle = `rgba(${net[0].map((x, q) => x + (net[1][q] - x) * m | 0).join()},${al})`; g.beginPath(); for (let q = 0; q < s.length; q += 4) { g.moveTo(s[q], s[q + 1]); g.lineTo(s[q + 2], s[q + 3]); } g.stroke(); });
}
const css = (x, k) => `rgba(${x.map((n) => Math.round(Math.min(1, n) * 255)).join()},${Math.max(0, Math.min(1, k))})`;
function globe(t, X, Y, R) {
  const e = v[0] + .6 * v[1], far = 2.9, G = g.createRadialGradient(X, Y, 0, X, Y, R * far), deep = [tone[0][0] + (.35 - tone[0][0]) * you, tone[0][1] + (.18 - tone[0][1]) * you, tone[0][2] + (1 - tone[0][2]) * you], lit = tone[1];
  for (let i = 0; i <= 14; i++) { const d = i / 14 * far, halo = Math.exp(-Math.max(d - .75, 0) * (2.6 - 1.1 * Math.min(e, 1))) * (.26 + .30 * e + .45 * burst) * .75 * dim * (1 - burst * (1 - smooth(.55, .95, d))) * (1 - smooth(far * .6, far, d)), core = Math.exp(-d * d * 3.2) * (.16 + .45 * e) * dim * (1 - burst), x = deep.map((n, q) => n * halo + lit[q] * core * .75), m = Math.max(...x, .0001); G.addColorStop(i / 14, css(x.map((n) => n / m), m)); }
  g.fillStyle = G; g.beginPath(); g.arc(X, Y, R * far, 0, 7); g.fill();
  const scale = Math.min(window.devicePixelRatio || 1, 3, 640 / (R * 1.95)) * sharp, half = ball(t, R, scale); g.drawImage(pic, X - half, Y - half, half * 2, half * 2);
}
// The entrance and the briefing are drawn on their own canvas, with the film's own numbers.
Q.spot = () => { const o = home.getBoundingClientRect(), s = spot.getBoundingClientRect(), R = Math.min(s.width, s.height) * .4; at.r = 0; return {left: s.left + s.width / 2 - R, top: s.top + s.height / 2 - R, width: R * 2, height: R * 2, over: o.top}; };
Q.scene = (canvas) => {
  const own = canvas.getContext("2d"); if (!own) return null; film = canvas; home.getContext("2d").setTransform(1, 0, 0, 1, 0, 0); home.getContext("2d").clearRect(0, 0, home.width, home.height); const keep = v.slice();
  return {draw(s) {
    if (!still) s.t = performance.now() / 1000 * 1.15 + 4;
    c = canvas; g = own; const box = canvas.getBoundingClientRect(), dpr = Math.min(window.devicePixelRatio || 1, 2), W = Math.round(box.width * dpr), H = Math.round(box.height * dpr), start = performance.now(); if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    for (let i = 0; i < 3; i++) v[i] = s.v[i]; you = s.you; dim = 1; burst = s.burst; const w = box.width, h = box.height, R = s.size * h / 2;
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h); g.globalCompositeOperation = "lighter"; floor(s.t, w, h, s.aspect < .85);
    globe(s.t, w / 2 * (1 + s.cx) + .02 * Math.sin(s.t * .53) * R, h / 2 * (1 - s.rise) - .045 * Math.sin(s.t * .8) * R, R);
    Q.ms = Q.ms * .9 + (performance.now() - start) * .1; slow = Q.ms > 17 ? slow + 1 : 0; if (slow > 12 && sharp > .5) { sharp -= .1; slow = 0; }
  }, end() { film = null; c = home; g = home.getContext("2d"); burst = 0; keep.forEach((x, i) => { v[i] = x; }); last = performance.now(); }};
};
function draw(now) {
  requestAnimationFrame(draw); if (document.hidden || film || (window.QuadrahelmRestart && window.QuadrahelmRestart.incomplete)) { last = now; return; }
  const gap = Math.min(.1, (now - last) / 1000) || 0; last = now; const box = c.getBoundingClientRect(); if (box.width < 2 || box.height < 2) return; const start = performance.now();
  const dpr = Math.min(window.devicePixelRatio || 1, 2), W = Math.round(box.width * dpr), H = Math.round(box.height * dpr); if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
  let heard = {who: null, bands: [0, 0, 0]}; try { if (Q.voice) heard = Q.voice(); } catch (_) { /* keep drawing */ }
  const toward = (n) => still ? 1 : 1 - Math.exp(-gap * n);
  for (let i = 0; i < 3; i++) v[i] += ((heard.bands[i] || 0) - v[i]) * toward(14); you += ((heard.who === "you" ? 1 : 0) - you) * toward(7); dim += ((Q.rest ? .7 : 1) - dim) * toward(6);
  const s = spot.getBoundingClientRect(), k = at.r < 1 ? 1 : toward(9), to = {x: s.left + s.width / 2 - box.left, y: s.top + s.height / 2 - box.top, r: Math.min(s.width, s.height) * .4}; for (const n in to) at[n] += (to[n] - at[n]) * k;
  const t = still ? 4 : now / 1000 * 1.15 + 4, R = at.r, X = at.x + (still ? 0 : .02 * Math.sin(t * .53) * R), Y = at.y - (still ? 0 : .045 * Math.sin(t * .8) * R), w = box.width, h = box.height;
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h); g.globalCompositeOperation = "lighter"; floor(t, w, h, w / h < .85);
  globe(t, X, Y, R);
  // a slow computer gets a slightly softer picture, never fewer dots
  Q.ms = Q.ms * .9 + (performance.now() - start) * .1; slow = Q.ms > 15 ? slow + 1 : 0; quick = Q.ms < 7 ? quick + 1 : 0; if (slow > 20 && sharp > .6) { sharp -= .1; slow = 0; } if (quick > 240 && sharp < 1) { sharp = Math.min(1, sharp + .1); quick = 0; } Q.sharp = sharp;
  if (!Q.drawn) { Q.drawn = true; const f = document.getElementById("ballpic"); if (f) f.style.display = "none"; }
}
requestAnimationFrame(draw);
})();
