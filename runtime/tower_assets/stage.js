"use strict";
// The talking intro (AJ, 31 December 2026): a ball of light that moves with the voice, and the live
// panels floating round it. It starts as you sign in (with a tap or two claps where the browser holds
// sound back until then): Quadrahelm greets you, says what it is, reads the briefing and then listens.
// "Brief me" plays the briefing part again at any time. jarvis.js hands over an adapter (panels, words, voice); nothing here
// reads the network, stores anything or acts on work. A decision is confirmed in the usual panel.
(() => {
  // Hears a double clap in a stream of microphone samples. Pure arithmetic: it keeps no audio.
  // A clap is a sudden, bright burst that is gone within a tenth of a second. Speech and music
  // start more gently, sound darker, or carry on for longer, so they fail one of the three checks.
  class ClapDetector {
    constructor(rate, onDouble) {
      this.rate = rate; this.onDouble = onDouble; this.t = 0; this.floor = .004;
      this.before = [0, 0, 0]; this.burst = null; this.last = -9; this.quietUntil = 0;
    }
    push(samples) {
      const n = samples.length, hop = n / this.rate; let sum = 0, diff = 0;
      for (let i = 0; i < n; i++) { sum += samples[i] ** 2; if (i) diff += (samples[i] - samples[i - 1]) ** 2; }
      const loud = Math.sqrt(sum / n), bright = Math.sqrt(diff / n) / (loud || 1) * this.rate / 48000;
      this.t += hop;
      const b = this.burst;
      if (b) {
        b.peak = Math.max(b.peak, loud); b.bright = Math.max(b.bright, loud > b.peak * .6 ? bright : 0);
        if (this.t - b.at >= .1) {                     // a tenth of a second later: has it gone?
          if (loud < b.peak * .3 && b.bright > .15) this.clap(b.at);
          else this.quietUntil = this.t + .15;          // it carried on, so it was a voice or music
          this.burst = null;
        }
      } else if (this.t > this.quietUntil && loud > Math.max(.03, this.floor * 5) && loud > 3 * Math.max(...this.before)) {
        this.burst = { at: this.t, peak: loud, bright };
      }
      if (!this.burst) this.floor += (Math.min(loud, .05) - this.floor) * Math.min(1, hop * 2);
      this.before = [this.before[1], this.before[2], loud];
      return loud;
    }
    clap(at) {
      const gap = at - this.last; this.last = at;
      if (gap > .15 && gap < .9) { this.last = -9; this.onDouble(); }
    }
  }
  // ------------------------------------------------------------------ words
  const TITLE = "RSL-EAMAOL";
  const INTRO = "Welcome to Quadrahelm. Recursive self-learning, elastic, autonomous, multi-agent orchestration layer.";
  // When each letter of the title is spoken, in seconds after the line starts.
  const CUES = [1.75, 2.27, 2.5, 2.77, 2.85, 3.5, 4.2, 4.45, 4.86, 5.45];
  // The greeting goes by the clock of the device you sign in on, and by how much you have used
  // Quadrahelm yourself (AJ, 31 December 2026). `used` lists the ten-minute slots you were active in,
  // as this browser noted them; the agents' work never counts as yours. A day runs from 5:00 to 5:00.
  const SLOT = 600000, dayOf = (ms) => { const d = new Date(ms); d.setHours(d.getHours() - 5); return d.toDateString(); };
  const lateHour = (h) => h >= 22 || h < 5;
  function rhythm(used, now) {
    const past = [...new Set(used)].filter((s) => s * SLOT <= now && s * SLOT > now - 7 * 86400000), today = dayOf(now);
    return {hours: Math.floor(past.filter((s) => dayOf(s * SLOT) === today).length / 6),
      nights: new Set(past.filter((s) => lateHour(new Date(s * SLOT).getHours()) && dayOf(s * SLOT) !== today).map((s) => dayOf(s * SLOT))).size};
  }
  function greeting(name, now, used, last) {
    const n = name ? ", " + name : "", hour = new Date(now).getHours(), {hours, nights} = rhythm(used || [], now), long = hours >= 4;
    const day = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
    const lines = lateHour(hour)
      ? [...(nights ? [`Late night again${n}? Still grinding?`, `Another late one${n}. Let's make it count.`] : [`Oh, it's late night work${n}. Are you grinding?`, `You're working late${n}.`]),
        ...(long ? [`${hours} hours in here today${n}, and you're still going.`] : [])]
      : long ? [`${day}${n}. That's ${hours} hours in here today.`, `Still at it${n}? That's ${hours} hours in here today.`]
        : hour < 7 ? [`You're up early${n}.`, `${day}${n}. An early start.`]
          : [`${day}${n}.`, `${day}${n}. Good to see you.`, `${day}${n}. Let's build something.`];
    const fresh = lines.filter((x) => x !== last);           // never the same line twice running
    return fresh[Math.floor(now / 1000) % fresh.length];
  }
  const count = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  // The spoken briefing, in the order of AJ's film: what is urgent, then the agents, the work, what was
  // done and what comes next, and after those QA and spending. A figure that was not read is called
  // unknown, never zero. `show` names the panels that come forward.
  function brief(f) {
    const out = [], spend = [];
    out.push({show: ["needs"], text: f.needs ? `First, what's urgent: ${count(f.needs, "thing needs", "things need")} you.` : "Nothing is urgent, and nothing is waiting on you."});
    spend.push({show: ["spend"], text: f.spent == null ? "AI spending this week is unknown: this host hasn't received the ledger."
      : `AI spending this week is ${f.spent}${f.budget ? ` of ${f.budget}` : ", with no weekly budget set"}.`});
    if (f.qa) spend.unshift({show: ["qa"], text: f.qa.open === 0 ? "No pull request is open for QA."
      : `QA has passed ${f.qa.passed} of ${count(f.qa.open, "open pull request")}` + (f.qa.changes ? `, and asked for changes on ${f.qa.changes}.` : ".")});
    if (f.agents) out.push({show: f.agentPanels || [], text: (f.working ? `${f.working} of your ${count(f.agents, "agent")} ${f.working === 1 ? "is" : "are"} working.` : "Your agents are ready.")
      + (f.leader ? ` ${f.leader.name} leads the board, with ${f.leader.passed} passed.` : "")});
    out.push({show: ["next"], text: f.open === 0 ? "No task is open." : `${count(f.open, "task is", "tasks are")} open${f.blocked ? `, and ${f.blocked} ${f.blocked === 1 ? "is" : "are"} blocked` : ""}.`});
    out.push({show: ["activity"], text: f.merged ? `${count(f.merged, "pull request was", "pull requests were")} merged in the last seven days.` : "Nothing was merged in the last seven days."});
    if (f.next) out.push({show: ["next"], text: `Next up is ${f.next}.`});
    return [...out, ...spend, {show: [], text: "What shall we build today?"}];
  }

  // ------------------------------------------------------------------ where the panels go
  // One unit is half the stage's height, as in the film. aspect = width / height.
  const ease = (x) => { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x); };
  const settle = (x) => { x = Math.max(0, Math.min(1, x)); return 1 - Math.pow(1 - x, 4); };
  const mix = (a, b, k) => a + (b - a) * k;
  const tall = (aspect) => aspect < .85;
  // A panel's place on the tilted ring round the ball; `since` counts from the moment it opens.
  function ring(i, n, since, aspect, still) {
    const e = still ? 1 : settle((since - (i % 3) * .05) / 1.9), spin = 1 - e, t = still ? 0 : since;
    const th = i / n * Math.PI * 2 + t * .1 - spin * 5.2, up = tall(aspect), lift = [-.20, .12, -.02, .24, -.12][i % 5];
    return {x: Math.sin(th) * aspect * (up ? .95 : .82) * e, z: Math.cos(th) * (up ? .80 : .95) * e,
      y: (-(up ? .44 : .42) * Math.cos(th) + (lift > 0 ? lift * (1 - Math.max(0, Math.cos(th))) : lift * .6)) * e + .05 * Math.sin(t * 1.1 + i * 1.9) + (up ? .12 : .1),
      scale: Math.max(.02, e), yaw: Math.sin(th) * -.35 + .1 * Math.sin(t * .7 + i) + spin * 7, roll: .025 * Math.sin(t * .9 + i * 2.3) + spin * 1.2,
      pitch: .06 * Math.sin(t * .8 + i * 1.3), alpha: still ? 1 : ease((since - (i % 3) * .05) / .3)};
  }
  // The box in front, for the panels being talked about: beside the ball, or under it on a phone.
  function slots(n, aspect) {
    const box = tall(aspect) ? {x: 0, y: -.19, w: aspect * 1.84, h: .78} : {x: aspect * .42, y: .12, w: aspect * .98, h: 1.36};
    const cols = n === 1 ? 1 : tall(aspect) && n === 2 ? 1 : 2, rows = Math.ceil(n / cols), gap = .04;
    const w = (box.w - gap * (cols - 1)) / cols, hh = (box.h - gap * (rows - 1)) / rows;
    return Array.from({length: n}, (_, i) => { const r = Math.floor(i / cols), c = i % cols, last = r === rows - 1 ? n - r * cols : cols;
      return {x: box.x + (c - (last - 1) / 2) * (w + gap), y: box.y + box.h / 2 - hh / 2 - r * (hh + gap), w, h: hh}; });
  }

  // ------------------------------------------------------------------ the ball and the grid (WebGL)
  const NOISE = `
  vec3 h3(vec3 p){p=vec3(dot(p,vec3(127.1,311.7,74.7)),dot(p,vec3(269.5,183.3,246.1)),dot(p,vec3(113.5,271.9,124.6)));return -1.+2.*fract(sin(p)*43758.5453);}
  float noise(vec3 p){vec3 i=floor(p),f=fract(p),u=f*f*(3.-2.*f);
  return mix(mix(mix(dot(h3(i),f),dot(h3(i+vec3(1,0,0)),f-vec3(1,0,0)),u.x),mix(dot(h3(i+vec3(0,1,0)),f-vec3(0,1,0)),dot(h3(i+vec3(1,1,0)),f-vec3(1,1,0)),u.x),u.y),
  mix(mix(dot(h3(i+vec3(0,0,1)),f-vec3(0,0,1)),dot(h3(i+vec3(1,0,1)),f-vec3(1,0,1)),u.x),mix(dot(h3(i+vec3(0,1,1)),f-vec3(0,1,1)),dot(h3(i+vec3(1,1,1)),f-vec3(1,1,1)),u.x),u.y),u.z);}`;
  const HEAD = `precision highp float;uniform float t,aspect,size,rise,burst,px;uniform vec3 v;uniform float cx,you;varying vec4 c;`;
  const CAM = `vec4 cam(vec3 q){float w=4.2-q.z;return vec4(q.x*size*4.2/aspect+cx*w,(q.y*size*4.2+rise*w),w*.02,w);}`;
  // the ball: p is a point on it, k.x a random number, k.y the dot's size (0 for the grid lines)
  const BALL = HEAD + `attribute vec3 p;attribute vec2 k;` + NOISE + CAM + `
  void main(){
    float slow=noise(p*1.7+vec3(0,t*.35,t*.2)),fast=noise(p*4.6+vec3(t*1.3,0,-t)),
      push=slow*(.10+.48*v.x)+fast*(.03+.26*v.y)+(k.x-.5)*.16*v.z*step(.01,k.y);
    float wave=sin(p.y*9.-t*7.)*.07*(v.x+v.y);
    vec3 q=p*(1.+push+wave);
    float a=t*.16,ca=cos(a),sa=sin(a);q=vec3(q.x*ca+q.z*sa,q.y,q.z*ca-q.x*sa);
    float b=.32,cb=cos(b),sb=sin(b);q=vec3(q.x,q.y*cb-q.z*sb,q.y*sb+q.z*cb);
    float ang=atan(q.y,q.x)+burst*(.6+k.x),far=.72+k.x*k.x*1.0+.08*sin(t*3.+k.x*40.);
    q=mix(q,vec3(cos(ang)*far,sin(ang)*far,(k.x-.5)*.6),burst);
    q.y+=.045*sin(t*.8);q.x+=.02*sin(t*.53);
    gl_Position=cam(q);
    float front=clamp((q.z+1.)*.5,0.,1.),hot=clamp(push*2.4+.25+.45*v.x,0.,1.),patch_=smoothstep(-.05,.22,noise(p*2.6+7.));
    vec3 col=mix(vec3(.06,.30,1.),vec3(.12,.88,1.),hot);col=mix(col,vec3(.8,.97,1.),smoothstep(.55,1.,hot)*.6*front);
    col=mix(col,mix(vec3(.45,.22,1.),vec3(1.,.75,1.),hot),you*.85);if(k.y>0.){float tw=.7+.3*sin(t*2.+k.x*60.);c=vec4(col,(.16+1.15*front*front)*(.5+.8*patch_)*tw);gl_PointSize=px*k.y*(.6+.7*front)*(1.+.7*v.y);}
    else{c=vec4(col,(.08+.62*front*front)*(.5+.8*patch_)*(1.-burst)*(1.+.8*v.x));gl_PointSize=1.;}
  }`;
  // the blue grid underneath: the voice runs outwards through it as waves
  const FLOOR = HEAD + `attribute vec3 p;attribute vec2 k;` + CAM + `
  void main(){
    float d=length(p.xz),amp=.03+.20*v.x+.12*v.y+.26*burst;
    float y=-1.42+sin(d*2.6-t*4.2)*amp*exp(-d*.2)*smoothstep(0.,1.2,d);
    vec3 q=vec3(p.x,y,p.z);gl_Position=cam(q);gl_PointSize=1.;
    float crest=clamp((y+1.42)*3.,0.,1.);
    c=vec4(mix(vec3(.08,.32,1.),vec3(.2,.9,1.),crest),(.12+.55*exp(-d*.42)+.6*crest)*exp(-d*.17));
  }`;
  // the glow round the ball, drawn first
  const BACK = `attribute vec3 p;varying vec2 u;void main(){u=p.xy;gl_Position=vec4(p.xy,0.,1.);}`;
  const GLOW = `precision highp float;varying vec2 u;uniform float aspect,size,rise,burst,t,cx,you;uniform vec3 v;void main(){vec2 q=vec2((u.x-cx)*aspect,u.y-rise-.045*size*sin(t*.8))/size;float d=length(q),e=v.x+.6*v.y;
  float halo=exp(-max(d-.75,0.)*(2.6-1.1*min(e,1.)))*(.26+.30*e+.45*burst)*(1.-burst*(1.-smoothstep(.55,.95,d))),core=exp(-d*d*3.2)*(.16+.45*e)*(1.-burst);
  vec3 c=mix(vec3(.05,.30,1.),vec3(.35,.18,1.),you)*halo*.75+vec3(.08,.55,1.)*core;c*=1.-.25*smoothstep(1.2,2.6,length(u*vec2(1.,.8)));gl_FragColor=vec4(c,0.);}`;
  const rnd = ((s) => () => { s = (s + 0x6d2b79f5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; })(5);
  const on = (la, lo) => [Math.cos(la) * Math.cos(lo), Math.sin(la), Math.cos(la) * Math.sin(lo)];
  function shapes(mesh) {
    const dots = [], lines = [], floor = [], TAU = Math.PI * 2, ROWS = 26, COLS = 48, SEG = 4;
    for (let i = 0; i < 9000; i++) { const y = 1 - 2 * (i + .5) / 9000, r = Math.sqrt(1 - y * y), a = i * 2.399963; dots.push(Math.cos(a) * r, y, Math.sin(a) * r, rnd(), 2.6 + rnd() * 2.2); }
    for (let r = 1; r < ROWS; r++) for (let c = 0; c < COLS; c++) {
      const la = -Math.PI / 2 + Math.PI * r / ROWS, lo = TAU * c / COLS;
      dots.push(...on(la, lo), rnd(), 5.5 + rnd() * 3);                                  // a brighter dot where the grid lines cross
      for (let s = 0; s < SEG; s++) lines.push(...on(la, lo + TAU / COLS * s / SEG), .5, 0, ...on(la, lo + TAU / COLS * (s + 1) / SEG), .5, 0);
      if (c % 2 === 0) for (let s = 0; s < SEG; s++) lines.push(...on(la - Math.PI / ROWS * s / SEG, lo), .5, 0, ...on(la - Math.PI / ROWS * (s + 1) / SEG, lo), .5, 0);
    }
    const X = 14, STEP = .5, FINE = .125;
    for (let a = -X; a <= X; a += STEP) for (let b = -X; b < 3.4; b += FINE) floor.push(a, 0, b, 0, 0, a, 0, b + FINE, 0, 0);
    for (let b = -X; b <= 3.4; b += STEP) for (let a = -X; a < X; a += FINE) floor.push(a, 0, b, 0, 0, a + FINE, 0, b, 0, 0);
    return { dots: mesh(dots, "POINTS"), lines: mesh(lines, "LINES"), floor: mesh(floor, "LINES"), full: mesh([-1, -1, 0, 0, 0, 3, -1, 0, 0, 0, -1, 3, 0, 0, 0], "TRIANGLES") };
  }
  const FLAT = `precision mediump float;varying vec4 c;uniform float round_;void main(){float a=1.;if(round_>.5){float d=length(gl_PointCoord-.5)*2.;if(d>1.)discard;a=pow(1.-d,1.6);}gl_FragColor=vec4(c.rgb*c.a*a,0.);}`;
  const UNIFORMS = ["t", "aspect", "size", "rise", "burst", "px", "v", "round_", "cx", "you"];
  function scene(canvas) {
    const gl = canvas.getContext("webgl", {antialias: true, alpha: true, premultipliedAlpha: true});
    if (!gl) return null;
    const make = (vs, fs) => {
      const p = gl.createProgram();
      for (const [kind, text] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(kind); gl.shaderSource(s, text); gl.compileShader(s); gl.attachShader(p, s); }
      gl.bindAttribLocation(p, 0, "p"); gl.bindAttribLocation(p, 1, "k"); gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) return null;
      return {p, u: Object.fromEntries(UNIFORMS.map((n) => [n, gl.getUniformLocation(p, n)]))};
    };
    const mesh = (list, mode) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(list), gl.STATIC_DRAW); return {b, mode, n: list.length / 5}; };
    const ball = make(BALL, FLAT), floor = make(FLOOR, FLAT), glow = make(BACK, GLOW);
    if (!ball || !floor || !glow) return null;
    const m = shapes((list, mode) => mesh(list, gl[mode]));
    const paint = (prog, part, round, s) => {
      gl.useProgram(prog.p);
      for (const n of UNIFORMS) if (n !== "v" && n !== "round_") gl.uniform1f(prog.u[n], s[n]);
      gl.uniform3f(prog.u.v, ...s.v); gl.uniform1f(prog.u.round_, round);
      gl.bindBuffer(gl.ARRAY_BUFFER, part.b); gl.enableVertexAttribArray(0); gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 20, 0); gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 20, 12); gl.drawArrays(part.mode, 0, part.n);
    };
    return {
      draw(s) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2), box = canvas.getBoundingClientRect();
        const w = Math.round(box.width * dpr), hh = Math.round(box.height * dpr);
        if (canvas.width !== w || canvas.height !== hh) { canvas.width = w; canvas.height = hh; }
        s.px = hh / (tall(s.aspect) ? 950 : 800);
        gl.viewport(0, 0, w, hh); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
        paint(glow, m.full, 0, s); paint(floor, m.floor, 0, {...s, size: tall(s.aspect) ? .5 : .62, cx: 0, rise: .15});
        paint(ball, m.lines, 0, s); paint(ball, m.dots, 1, s);
      },
      end() { const lose = gl.getExtension("WEBGL_lose_context"); if (lose) lose.loseContext(); },
    };
  }

  // ------------------------------------------------------------------ the stage
  let live = null;
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(cls, text, fn) { const b = el("button", cls, text); b.type = "button"; b.addEventListener("click", fn); return b; }

  // app: {start: "intro" | "brief", sound() -> whether sound can play yet, greeting() -> the opening words, still, panels() -> [{id, node}], figures() -> brief()'s facts, speak(text, started) -> promise, ready() -> promise that the figures were read,
  //       unlock() -> starts sound inside a tap, voice() -> {who: "you"|"it"|null, bands: [low, mid, high]}, listen(), hear() -> opens the microphone for a live conversation, hearing(), quiet(keep the microphone), closed(),
  //       music("rise" | "open" | "end")}
  function open(app) {
    if (live) return true;
    const canvas = el("canvas", "stage-gl"), root = el("div", "stage");
    canvas.setAttribute("aria-hidden", "true");
    const art = scene(canvas);
    if (!art) return false;                     // no WebGL: the ordinary page is already there
    root.setAttribute("role", "dialog"); root.setAttribute("aria-modal", "true"); root.setAttribute("aria-label", "Quadrahelm talking intro");
    const title = el("div", "stage-title"); title.setAttribute("aria-hidden", "true");
    [...TITLE].forEach((ch, i) => { const s = el("span", "", ch); s.style.animationDelay = CUES[i] + "s"; title.append(s); });
    const who = el("div", "stage-who"), words = el("div", "stage-words"), cap = el("div", "stage-cap"); cap.append(who, words); cap.setAttribute("role", "status");
    const wakeBtn = button("stage-wake", "Tap anywhere, or clap twice", () => { app.unlock(); wake(); });
    const micBtn = button("btn stage-mic", "Let me hear your claps", () => { app.unlock(); hearClaps(); });
    const talkBtn = button("primary stage-talk", "Talk to me", () => app.listen()); talkBtn.hidden = true;
    const skipBtn = button("btn stage-skip", "Skip", () => close());
    const foot = el("div", "stage-foot"); foot.append(wakeBtn, micBtn, talkBtn);
    root.append(canvas, title, cap, foot, skipBtn);
    const beside = [...document.body.children].filter((x) => !x.inert); beside.forEach((x) => { x.inert = true; });
    const before = document.activeElement;
    root.tabIndex = -1; document.body.append(root); root.focus({preventScroll: true});

    const S = live = {gone: false, awake: null, opened: null, front: [], panels: [], ears: null, close, heard};
    const still = !!app.still, began = performance.now();
    const v = [0, 0, 0]; let you = 0, foc = 0, lift = 0, burstAt = null, kick = 0, frame = 0, last = began, gap = 0;
    const toward = (rate) => still ? 1 : 1 - Math.exp(-gap * rate);      // the same speed on a slow screen as on a fast one

    async function hearClaps() {
      let stream;
      try { stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: false, noiseSuppression: false, autoGainControl: false}}); }
      catch (_) { if (!S.gone) { micBtn.textContent = "The microphone isn't available. Tap to wake me."; micBtn.disabled = true; } return; }
      if (S.gone || S.awake != null) { stream.getTracks().forEach((t) => t.stop()); return; }
      const ctx = new (window.AudioContext || window.webkitAudioContext)(), node = ctx.createScriptProcessor(512, 1, 1);
      const claps = new ClapDetector(ctx.sampleRate, () => wake());
      node.onaudioprocess = (e) => { claps.push(e.inputBuffer.getChannelData(0)); };
      ctx.createMediaStreamSource(stream).connect(node); node.connect(ctx.destination);   // it outputs silence; some browsers only run it when connected
      if (ctx.state === "suspended") ctx.resume().catch(() => {});
      S.ears = () => { S.ears = null; node.onaudioprocess = null; stream.getTracks().forEach((t) => t.stop()); ctx.close().catch(() => {}); };
      micBtn.hidden = true;
    }
    // Ask the browser for the microphone only on a click; one already allowed is used straight away.
    if (navigator.permissions && navigator.permissions.query) navigator.permissions.query({name: "microphone"}).then((p) => { if (p.state === "granted" && !S.gone && S.awake == null) hearClaps(); }).catch(() => {});
    if (!navigator.mediaDevices) micBtn.hidden = true;

    function caption(text, from) {
      who.textContent = from === "you" ? "You" : "Quadrahelm"; cap.classList.toggle("you", from === "you");
      words.replaceChildren(...text.split(/\s+/).flatMap((w, i) => { const s = el("span", "", w); s.style.animationDelay = Math.min(i * .3, 12) + "s"; return [s, " "]; }));
      cap.classList.add("on");
    }
    // Say one line with its words on screen. Without sound the words stay long enough to read.
    async function line(text, started) {
      let at = 0, cut = false;
      const begin = () => { if (at || S.gone) return; at = performance.now(); caption(text); if (started) started(); };
      const sounded = await Promise.resolve(app.speak(text, begin)).then((r) => { cut = !!(r && r.interrupted && at); return !!at; }, () => false);
      begin();
      if (!sounded) { S.silent = true; await wait(700 + text.split(/\s+/).length * 320); S.silent = false; }
      if (cut) return true;                       // you talked over it, or told it to be quiet: leave the brief there
      if (!S.gone) { await wait(250); cap.classList.remove("on"); }
      return false;
    }
    // The briefing by itself, when you ask for it: no greeting, straight to the panels.
    async function briefing() {
      if (S.awake != null || S.gone) return;
      S.awake = performance.now(); app.unlock(); app.music("rise"); foot.classList.add("away"); wakeBtn.disabled = true;
      if (S.ears) S.ears();
      return read();
    }
    async function wake() {
      if (S.awake != null || S.gone) return;
      S.awake = performance.now(); burstAt = S.awake; app.unlock(); app.music("rise");   // claps wake it too, with no tap to start the sound
      if (S.ears) S.ears();
      if (app.hear) app.hear();                   // so you can talk over it from the first word
      foot.classList.add("away"); wakeBtn.disabled = true;
      await wait(still ? 0 : 1500); if (S.gone) return;
      if (await line(app.greeting() + " Welcome home.")) return hush(); if (S.gone) return;
      root.classList.add("naming");
      if (await line(INTRO, () => title.classList.add("on"))) return hush(); if (S.gone) return;
      root.classList.remove("naming"); title.classList.remove("on");
      return read();
    }
    async function read() {
      await Promise.race([app.ready(), wait(4000)]); if (S.gone) return;      // the figures, unless they are slow to arrive
      spread(); await wait(still ? 200 : 2200);
      for (const step of brief(app.figures())) {
        if (S.gone) return;
        S.front = step.show.filter((id) => S.panels.some((p) => p.id === id));
        await wait(still ? 0 : 450); if (S.gone) return;
        if (await line(step.text)) return hush();
      }
      if (S.gone) return;
      S.front = []; ready();
    }
    function hush() { if (S.gone) return; root.classList.remove("naming"); title.classList.remove("on"); if (S.opened == null) spread(); S.front = []; ready(); }
    function spread() {
      S.opened = performance.now(); kick = 1; app.music("open"); burstAt = S.opened;
      S.panels = app.panels().map((p, i) => {
        const box = el("div", "stage-panel"); box.append(p.node); root.insertBefore(box, title);
        return {id: p.id, box, i, w: 0};
      });
    }
    function ready() { S.ready = true; app.music("end"); root.classList.add("ready"); foot.classList.remove("away"); wakeBtn.hidden = true; micBtn.hidden = true; talkBtn.hidden = false; if (app.hearing && app.hearing()) talkBtn.textContent = "Listening. Tap to stop"; skipBtn.textContent = "Open Quadrahelm"; talkBtn.focus({preventScroll: true}); }
    // What was just said in the conversation, by either side, while the stage is open and ready.
    function heard(m) {
      if (!S.ready || !m || m.busy) return;
      if (m.proposal) { close(true); return; }                    // the usual panel holds Confirm and Cancel
      caption(m.text, m.who === "you" ? "you" : "it");
    }

    function place(now, aspect, unit) {
      const n = S.panels.length, since = (now - S.opened) / 1000, up = tall(aspect), spots = slots(Math.max(1, S.front.length), aspect);
      for (const p of S.panels) {
        const at = S.front.indexOf(p.id), want = at >= 0 ? 1 : 0;
        p.w += (want - p.w) * toward(5.5); if (at >= 0) p.spot = spots[at];
        const o = ring(p.i, n, since, aspect, still), k = ease(p.w), wide = p.box.offsetWidth || 380, high = p.box.offsetHeight || 300;
        let scale = o.scale * (up ? aspect * .62 : .56) * unit / wide;
        o.y += (up ? .36 : 0) * foc * (1 - k); o.x -= (up ? 0 : aspect * .42) * foc * (1 - k); o.z -= .5 * foc * (1 - k);
        if (p.spot) {
          const fit = Math.min(p.spot.w * unit / wide, p.spot.h * unit / high, 1.9);
          o.x = mix(o.x, p.spot.x, k); o.y = mix(o.y, p.spot.y + (still ? 0 : .012 * Math.sin(since * 1.3 + p.i)), k); o.z = mix(o.z, 0, k);
          scale = mix(scale, fit, k); o.yaw *= 1 - k; o.roll *= 1 - k; o.pitch *= 1 - k;
        }
        if (S.ready && Math.abs(o.x) < 1) o.y = Math.max(o.y, -.78 + high * scale / unit / 2);     // clear of the talk button
        const talking = cap.classList.contains("on") && o.y < -.35 ? .15 : 1;
        p.box.style.opacity = String(o.alpha * mix(mix(1, .28, foc) * talking, 1, k));
        p.box.style.zIndex = String(k > .2 ? 40 : o.z < 0 ? 1 : 3 + Math.round(o.z * 10));
        p.box.style.transform = `translate(-50%,-50%) perspective(${3.2 * unit}px) translate3d(${o.x * unit}px,${-o.y * unit}px,${o.z * unit}px) rotateY(${o.yaw}rad) rotateX(${o.pitch}rad) rotateZ(${o.roll}rad) scale(${scale})`;
        p.box.classList.toggle("front", k > .5);
      }
    }
    function draw(now) {
      if (S.gone) return;
      gap = Math.min(.1, (now - last) / 1000); last = now;
      const wide = root.clientWidth, high = root.clientHeight, aspect = wide / high, up = tall(aspect), t = still ? 0 : (now - began) / 1000;
      let heardNow = app.voice();
      if (!heardNow.who && S.silent) { const l = .4 + .3 * Math.sin(t * 9) * Math.sin(t * 2.3); heardNow = {who: "it", bands: [l, l * .8, l * .6]}; }   // words with no sound still move it
      const gain = still ? 0 : 1;
      for (let i = 0; i < 3; i++) { const to = (heardNow.bands[i] || 0) * gain; v[i] += (to - v[i]) * toward(to > v[i] ? 40 : 9); }
      you += ((heardNow.who === "you" ? 1 : 0) - you) * toward(5); foc += ((S.front.length ? 1 : 0) - foc) * toward(3.7); kick *= Math.exp(-gap * 3);
      const b = burstAt == null || still ? 9 : (now - burstAt) / 1000, burst = ease(b / .45) * (1 - ease((b - .7) / 1.0));
      const woke = S.awake == null ? 0 : ease((now - S.awake) / 1400), open_ = S.opened == null ? 0 : ease((now - S.opened) / 1400), naming = root.classList.contains("naming") ? 1 : 0;
      lift += (naming - lift) * toward(3);
      const size = up ? aspect * mix(mix(.70, .76, woke), mix(.58, .46, foc), open_) : mix(mix(.50, .56, woke), mix(.42, .38, foc), open_);
      const rise = up ? mix(mix(.13, .10, open_), .50, foc) + .14 * lift : mix(.15, .12, open_) + .16 * lift;
      art.draw({t: t * 1.15 + 4, aspect, size: Math.min(size, up ? .4 : aspect * .6), rise, cx: up ? 0 : -.52 * foc, burst: burst * (S.opened == null ? 1 : .55), you, v: [v[0] + kick * .9, v[1] + kick * .5, v[2]]});
      if (S.panels.length) place(now, aspect, high / 2);
      frame = requestAnimationFrame(draw);
    }
    frame = requestAnimationFrame(draw);

    // It begins by itself wherever the browser lets it be heard. Where sound has to wait for you to touch
    // the page, the globe is already turning and the first tap, key or pair of claps starts the rest.
    if (app.start === "brief") briefing();
    else (async () => { app.unlock(); for (let i = 0; i < 12 && !S.gone && S.awake == null; i++) { if (app.sound && app.sound()) { wake(); return; } await wait(100); } })();
    root.addEventListener("pointerup", (e) => { if (S.awake == null && !e.target.closest("button")) { app.unlock(); wake(); } });
    function key(e) { if (S.awake == null && !e.target.closest("button") && !["Escape", "Tab", "Shift", "Control", "Alt", "Meta"].includes(e.key)) { e.preventDefault(); app.unlock(); wake(); return; } if (e.key === "Escape") { e.stopPropagation(); close(); } }
    root.addEventListener("keydown", key);
    root.addEventListener("click", (e) => { if (e.target.closest(".stage-panel a[href]")) close(); });   // a panel's link opens its page
    canvas.addEventListener("webglcontextlost", () => close());
    const moved = () => close(true); window.addEventListener("hashchange", moved);   // "show me the agents": the page takes over
    function close(keepTalking) {
      if (S.gone) return;
      S.gone = true; live = null; app.music("end"); cancelAnimationFrame(frame); window.removeEventListener("hashchange", moved);
      if (S.ears) S.ears(); if (!keepTalking) app.quiet(S.ready);
      beside.forEach((x) => { x.inert = false; }); root.remove(); art.end(); app.closed();
      if (before && before.isConnected && before.focus) before.focus({preventScroll: true});
    }
    return true;
  }
  const api = {open, heard: (m) => { if (live) live.heard(m); }, isOpen: () => !!live, close: () => { if (live) live.close(true); }, greeting, rhythm, brief, ring, slots, ClapDetector};
  if (typeof module !== "undefined") module.exports = api; else window.QuadrahelmStage = api;
})();
