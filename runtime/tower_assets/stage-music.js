"use strict";
// The intro's music, made in the browser as it is needed: an original driving rock bed written for
// Quadrahelm (D minor pentatonic, 132 beats a minute), three bars that build and then eight that
// repeat. It is synthesised from the notes below, so there is no recording and nothing licensed.
// It runs as a worker, so the page never waits for it.
const RATE = 44100, BARS = 11;
// The same tune whatever the day: slower with lighter drums when it is calm, faster and harder when something is urgent.
const MOODS = {calm: [112, .8], busy: [132, 1], urgent: [144, 1.15]};
const D = 38, F = 41, G = 43, C = 48, B = 46;
// Each bar's notes: [sixteenth it starts on, note, length in sixteenths, 1 when the hand mutes it]
const RIFF_A = [[0, D, 2, 0], [2, D, 1, 1], [3, D, 1, 1], [4, D, 1, 1], [6, F, 2, 0], [8, G, 3, 0], [11, D, 1, 1], [12, D, 1, 1], [13, D, 1, 1], [14, F, 2, 0]];
const RIFF_B = [[0, D, 2, 0], [2, D, 1, 1], [3, D, 1, 1], [4, D, 1, 1], [6, C - 12, 2, 0], [8, D, 3, 0], [11, D, 1, 1], [12, G, 2, 0], [14, F, 2, 0]];
const RIFF_C = [[0, B, 6, 0], [6, B, 2, 1], [8, C, 6, 0], [14, C, 2, 1]];
const RIFF_D = [[0, G, 6, 0], [6, F, 2, 0], [8, D, 4, 0], [12, D, 1, 1], [13, D, 1, 1], [14, C - 12, 2, 0]];
const LOOP = [RIFF_A, RIFF_B, RIFF_A, RIFF_B, RIFF_A, RIFF_B, RIFF_C, RIFF_D];

function song(mood) {
  const [tempo, force] = MOODS[mood] || MOODS.busy, BEAT = 60 / tempo, STEP = BEAT / 4, BAR = 4 * BEAT;
  const total = Math.round(BAR * BARS * RATE), hz = (note) => 440 * Math.pow(2, (note - 69) / 12);
  const random = (seed) => () => { seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 2147483648 - 1; };
  // A second-order Butterworth filter, in place.
  const pass = (x, freq, high) => {
    const w = 2 * Math.PI * freq / RATE, cos = Math.cos(w), a = Math.sin(w) / Math.SQRT2, a0 = 1 + a, k = high ? 1 + cos : 1 - cos;
    const b0 = k / 2 / a0, b1 = (high ? -k : k) / a0, a1 = -2 * cos / a0, a2 = (1 - a) / a0;
    let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    for (let i = 0; i < x.length; i++) { const v = x[i], y = b0 * v + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2; x2 = x1; x1 = v; y2 = y1; y1 = y; x[i] = y; }
    return x;
  };
  const low = (x, f) => pass(x, f, false), high = (x, f) => pass(x, f, true);
  const add = (to, t, from, gain) => { const at = Math.round(t * RATE), n = Math.min(from.length, to.length - at); for (let i = 0; i < n; i++) to[at + i] += from[i] * gain; };
  const shape = (secs, fn) => Float32Array.from({length: Math.round(secs * RATE)}, (_, i) => fn(i / RATE));

  const guitar = [[0, D, 1.9 * BAR, 0, 1.1]], bass = [[0, D - 12, 1.8 * BAR]];
  for (let i = 0; i < 16; i++) guitar.push([2 * BAR + i * STEP, D, STEP, 1, .35 + .6 * i / 16]);
  LOOP.forEach((bar, b) => { for (const [step, note, len, mute] of bar) {
    const t = (3 + b) * BAR + step * STEP;
    guitar.push([t, note, len * STEP * .97, mute, mute ? .8 : 1]); bass.push([t, note - 12, len * STEP * .95]);
  } });

  // A plucked string: a burst of noise going round a loop one wavelength long, losing its brightness.
  function pluck(note, secs, mute, noise, cents) {
    const period = Math.max(2, Math.round(RATE / (hz(note) * Math.pow(2, cents / 1200)))), n = Math.round(secs * RATE), y = new Float32Array(n + period + 1), keep = (mute ? .9 : .996) / 2;
    const burst = Array.from({length: period + 3}, noise);
    for (let i = 0; i <= period; i++) y[i] = (burst[i] + burst[i + 1] + burst[i + 2]) / 3;
    for (let i = period + 1; i < y.length; i++) y[i] = keep * (y[i - period] + y[i - period - 1]);
    const fade = Math.min(n, Math.round(.012 * RATE));
    for (let i = 0; i < fade; i++) y[n - 1 - i] *= i / fade;
    return y.subarray(0, n);
  }
  function strum(seed, detune) {
    const noise = random(seed), x = new Float32Array(total);
    for (const [t, root, secs, mute, gain] of guitar) {
      const late = (noise() + 1) * .002;
      for (const up of [0, 7, 12]) add(x, t + late, pluck(root + up, secs, mute, noise, detune + noise() * 3), gain * (up ? .8 : 1));
    }
    high(x, 80); for (let i = 0; i < total; i++) x[i] = Math.tanh(7 * x[i]);
    low(high(x, 95), 4300); for (let i = 0; i < total; i++) x[i] = Math.tanh(1.6 * x[i]);
    return low(x, 5200);
  }
  const left = strum(1, -4), right = strum(2, 4), deep = new Float32Array(total), drums = new Float32Array(total), cymbals = [new Float32Array(total), new Float32Array(total)];
  for (const [t, note, secs] of bass) {
    const w = 2 * Math.PI * hz(note + 12);
    add(deep, t, shape(secs, (q) => (Math.sin(w * q) + .5 * Math.sign(Math.sin(w * q))) * Math.min(1, q / .004) * Math.exp(-q * 1.5) * Math.min(1, (secs - q) / .01)), 1);
  }
  for (let i = 0; i < total; i++) deep[i] = Math.tanh(deep[i]);
  low(deep, 700);

  const hiss = random(3), noise = (secs) => shape(secs, () => (hiss() + hiss()) * 1.2), decay = (x, rate) => { for (let i = 0; i < x.length; i++) x[i] *= Math.exp(-rate * i / RATE); return x; };
  const click = decay(high(noise(.35), 2500), 250), rattle = decay(low(high(noise(.35), 900), 8000), 17);
  const kick = shape(.35, (q) => Math.sin(2 * Math.PI * (48 * q + 110 * (1 - Math.exp(-q * 38)) / 38)) * Math.exp(-q * 11)).map((v, i) => v + .3 * click[i]);
  const snare = shape(.35, (q) => .6 * Math.sin(2 * Math.PI * 190 * q) * Math.exp(-q * 22)).map((v, i) => v + .8 * rattle[i]);
  const hat = decay(high(noise(.35), 7500), 55), crash = [0, 1].map(() => decay(high(noise(2.6), 3500), 1.9));
  const splash = (t, gain) => cymbals.forEach((x, i) => add(x, t, crash[i], gain));
  add(drums, 0, kick, 1.3); add(drums, 0, snare, .5); splash(0, .5);
  for (let i = 0; i < 16; i++) { add(drums, 2 * BAR + i * STEP, snare, .12 + .75 * Math.pow(i / 15, 2)); if (i % 4 === 0) add(drums, 2 * BAR + i * STEP, kick, .8); }
  for (let b = 0; b < 8; b++) {
    const t = (3 + b) * BAR; if (b % 4 === 0) splash(t, .42);
    for (const s of force > 1 ? [0, 4, 6, 8, 10, 12] : force < 1 ? [0, 8] : b % 2 ? [0, 6, 8, 10] : [0, 3, 8, 10]) add(drums, t + s * STEP, kick, 1);
    for (const s of b === 7 ? [4, 12, 13, 14, 15] : [4, 12]) add(drums, t + s * STEP, snare, s > 12 ? .6 : .95);
    for (let s = 0; s < 16; s += force > 1 ? 1 : 2) add(drums, t + s * STEP, hat, s % 4 ? .2 : .34);
  }
  const rise = high(shape(BAR, (q) => (hiss() + hiss()) * 1.2 * Math.pow(q / BAR, 2)), 2500); add(drums, 2 * BAR, rise, .29);

  const out = [[left, right], [right, left]].map(([near, far], c) => { const x = new Float32Array(total); for (let i = 0; i < total; i++) x[i] = Math.tanh(1.05 * (.34 * near[i] + .13 * far[i] + .5 * deep[i] + .62 * force * drums[i] + .8 * cymbals[c][i])); return x; });
  let peak = 0; for (const x of out) for (const v of x) peak = Math.max(peak, Math.abs(v));
  for (const x of out) for (let i = 0; i < total; i++) x[i] *= .89 / peak;
  return {rate: RATE, build: 3 * BAR, end: total / RATE, sides: out};
}
if (typeof module !== "undefined") module.exports = {song};
else self.onmessage = ({data}) => { const made = song(data); self.postMessage(made, made.sides.map((x) => x.buffer)); };
