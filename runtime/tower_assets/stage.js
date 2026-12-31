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
  // The spoken briefing, built from the figures each time: nothing in it is fixed. What matters most now
  // is said first, what has nothing to report is left out, and only the panels it talks about open. The
  // order on an ordinary day is AJ's: urgent, done, running, planned, spending, then any AI news. A figure
  // that was not read is called unknown, never zero. `show` names the panels that come forward.
  function brief(f) {
    const say = [], add = (weight, show, text) => say.push({weight, show, text}), name = (x) => title(x), share = f.share == null ? null : Math.round(f.share * 100);
    const spent = f.spent == null ? "" : `AI spending this week is ${f.spent}${f.budget ? ` of ${f.budget}` : ", with no weekly budget set"}`;
    const urgent = f.urgent || [], stuck = f.stuck || [], running = f.running || [], away = f.away, qa = f.qa;
    if (f.needs) add(100, ["needs"], `${f.critical ? "This is urgent" : "First, what's waiting on you"}: ` + (f.needs === 1 && urgent[0] ? `${name(urgent[0])}.`
      : `${count(f.needs, "thing needs", "things need")} you.${urgent[0] ? ` The first is ${name(urgent[0])}.` : ""}`));
    if (share != null && share >= 80) add(share >= 100 ? 95 : 85, ["spend"], share >= 100 ? `${spent}: the budget is used up.` : `${spent}. That is ${share} percent of it.`);
    if (f.blocked) add(80, ["blocked"], `${count(f.blocked, "task is", "tasks are")} blocked${stuck[0] ? (f.blocked === 1 ? `: ${name(stuck[0])}` : `, starting with ${name(stuck[0])}`) : ""}.`);
    if (qa && qa.changes) add(70, ["qa"], `QA asked for changes on ${count(qa.changes, "pull request")}${qa.passed ? `, and passed ${qa.passed}` : ""}.`);
    if (away) { if (away.merged) add(65, ["activity"], `Since you were last here, ${count(away.merged, "pull request was", "pull requests were")} merged${away.latest ? `. The latest is ${name(away.latest)}` : ""}.`); }
    else if (f.merged) add(65, ["activity"], `${count(f.merged, "pull request was", "pull requests were")} merged in the last seven days.`);
    if (running.length) add(60, ["running", ...(f.agentPanels || []).slice(0, 1)], `Running now: ${name(running[0])}${running.length > 1 ? `, and ${running.length - 1} more` : ""}.`);
    else if (f.working) add(60, f.agentPanels || [], `${f.working} of your ${count(f.agents, "agent")} ${f.working === 1 ? "is" : "are"} working.`);
    if (qa && !qa.changes && qa.open) add(45, ["qa"], qa.passed ? `QA has passed ${qa.passed} of ${count(qa.open, "open pull request")}.` : `${count(qa.open, "pull request is", "pull requests are")} waiting for QA.`);
    if (f.next) add(40, ["next"], `Next up is ${name(f.next)}.`);
    if (spent && !(share >= 80)) add(30, ["spend"], spent + ".");
    if (f.leader) add(20, f.leader.panel ? [f.leader.panel] : [], `${f.leader.name} leads the board, with ${f.leader.passed} passed.`);
    if (!spent) add(10, ["spend"], "AI spending this week is unknown: this host hasn't received the ledger.");
    const steps = say.sort((a, b) => b.weight - a.weight).slice(0, 6).map(({show, text}) => ({show, text}));
    if (f.unread) steps.unshift({show: [], text: "I can't read GitHub just now, so I don't know what's open or what's waiting on you."});
    else if (!f.needs && !f.blocked) steps.unshift({show: f.open ? ["next"] : [], text: f.open ? `Nothing is waiting on you, and nothing is blocked. ${count(f.open, "task is", "tasks are")} open.` : "All quiet. Nothing is waiting on you, and no task is open."});
    for (const n of f.news || []) steps.push(n);
    steps.push({show: [], text: f.needs ? (f.needs === 1 ? "Shall we deal with that first?" : "Shall we start with the first one?") : f.blocked ? "Shall we unblock that first?" : f.next ? `Shall we start on ${name(f.next)}?` : f.unread ? "Settings shows which source has the problem." : "What shall we build today?"});
    return steps;
  }
  // A title as it is said aloud: one line, without marks, and cut at a word when it is long.
  function title(text) {
    const t = String(text || "").replace(/[`*_#<>\[\]]/g, "").replace(/\s+/g, " ").trim().replace(/[.!?:;,]+$/, "");
    return t.length <= 90 ? t : t.slice(0, 90).replace(/\s+\S*$/, "");
  }
  // How the day looks: it sets the pace of the globe and how hard the music plays.
  const mood = (f) => f.critical || f.share >= 1 ? "urgent" : f.needs || f.blocked || (f.qa && f.qa.changes) || f.working > 1 ? "busy" : "calm";
  const SETTLE = 1700;                              // how long the way in to the page takes, in milliseconds
  const PACE = {calm: .8, busy: 1.15, urgent: 1.6};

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
    const box = tall(aspect) ? {x: 0, y: -.13, w: aspect * 1.84, h: .66} : {x: aspect * .42, y: .12, w: aspect * .98, h: 1.36};
    const cols = n === 1 ? 1 : tall(aspect) && n === 2 ? 1 : 2, rows = Math.ceil(n / cols), gap = .04;
    const w = (box.w - gap * (cols - 1)) / cols, hh = (box.h - gap * (rows - 1)) / rows;
    return Array.from({length: n}, (_, i) => { const r = Math.floor(i / cols), c = i % cols, last = r === rows - 1 ? n - r * cols : cols;
      return {x: box.x + (c - (last - 1) / 2) * (w + gap), y: box.y + box.h / 2 - hh / 2 - r * (hh + gap), w, h: hh}; });
  }

  // ------------------------------------------------------------------ the stage
  let live = null;
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(cls, text, fn) { const b = el("button", cls, text); b.type = "button"; b.addEventListener("click", fn); return b; }

  // app: {start: "intro" | "brief", sound() -> whether sound can play yet, greeting() -> the opening words, still, panels() -> [{id, node}], figures() -> brief()'s facts, speak(text, started) -> promise, ready() -> promise that the figures were read,
  //       unlock() -> starts sound inside a tap, voice() -> {who: "you"|"it"|null, bands: [low, mid, high]}, listen(), hear() -> opens the microphone for a live conversation, hearing(), quiet(keep the microphone), closed(),
  //       music("rise" | "open" | "last" | "end"), globeSpot() and panelSpot(id, node) -> where the globe and a panel live on the page behind (a rectangle, or null), leaving() -> the page is about to show}
  function open(app) {
    if (live && live.left != null) live.close(true);      // still settling into the page from last time
    if (live) return true;
    const canvas = el("canvas", "stage-gl"), root = el("div", "stage");
    canvas.setAttribute("aria-hidden", "true");
    const art = window.QBall && window.QBall.scene(canvas);      // the globe of the home screen, drawn on the film's own canvas
    if (!art) return false;                     // it can't be drawn: the ordinary page is already there
    root.setAttribute("role", "dialog"); root.setAttribute("aria-modal", "true"); root.setAttribute("aria-label", "Quadrahelm talking intro");
    const title = el("div", "stage-title"); title.setAttribute("aria-hidden", "true");
    [...TITLE].forEach((ch, i) => { const s = el("span", "", ch); s.style.animationDelay = CUES[i] + "s"; title.append(s); });
    const who = el("div", "stage-who"), words = el("div", "stage-words"), cap = el("div", "stage-cap"); cap.append(who, words); cap.setAttribute("role", "status");
    const wakeBtn = button("stage-wake", "Tap anywhere, or clap twice", () => { app.unlock(); wake(); });
    const micBtn = button("btn stage-mic", "Let me hear your claps", () => { app.unlock(); hearClaps(); });
    const talkBtn = button("primary stage-talk", "Talk to me", () => app.listen()); talkBtn.hidden = true;
    const skipBtn = button("btn stage-skip", "Skip", () => settle());
    const foot = el("div", "stage-foot"); foot.append(wakeBtn, micBtn, talkBtn);
    root.append(canvas, title, cap, foot, skipBtn);
    const beside = [...document.body.children].filter((x) => !x.inert); beside.forEach((x) => { x.inert = true; });
    const before = document.activeElement;
    root.tabIndex = -1; document.body.append(root); root.focus({preventScroll: true});

    const S = live = {gone: false, awake: null, opened: null, front: [], panels: [], ears: null, left: null, close, settle, heard};
    const still = !!app.still, began = performance.now(), pace = PACE[mood(app.figures())];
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
      if (from === "you") who.textContent = "You"; else { const w = el("span", "qh-word", "Quadrahelm"); w.append(el("i", "qh-dot")); who.replaceChildren(w); } cap.classList.toggle("you", from === "you");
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
      const steps = brief(app.figures());                                      // made from what is true now, each time
      spread(steps); await wait(still ? 200 : 2200);
      for (const step of steps) {
        if (S.gone) return;
        if (step === steps[steps.length - 1]) app.music("last");                   // it fades away under the last line, however long that takes
        S.front = step.show.filter((id) => S.panels.some((p) => p.id === id));
        await wait(still ? 0 : 450); if (S.gone) return;
        if (await line(step.text)) return hush();
      }
      if (S.gone) return;
      S.front = []; settle(true);
    }
    function hush() { if (S.gone) return; root.classList.remove("naming"); title.classList.remove("on"); if (S.opened == null) spread(brief(app.figures())); S.front = []; ready(); }
    // Only the panels this briefing talks about open, in the order they come up.
    function spread(steps) {
      S.opened = performance.now(); kick = 1; app.music("open"); burstAt = S.opened;
      const order = [...new Set(steps.flatMap((x) => x.show))];
      S.panels = app.panels().filter((p) => order.includes(p.id)).sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id)).map((p, i) => {
        const box = el("div", "stage-panel"); box.append(p.node); root.insertBefore(box, title);
        return {id: p.id, box, i, w: 0};
      });
    }
    function ready() { S.ready = true; app.music("end"); root.classList.add("ready"); foot.classList.remove("away"); wakeBtn.hidden = true; micBtn.hidden = true; talkBtn.hidden = false; if (app.hearing && app.hearing()) talkBtn.textContent = "Listening. Tap to stop"; skipBtn.textContent = "Open Quadrahelm"; talkBtn.focus({preventScroll: true}); }
    // What was just said in the conversation, by either side, while the stage is open and ready.
    function heard(m) {
      if (!S.ready || S.left != null || !m || m.busy) return;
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
        if (p.from) {                              // on its way home: to its own place on the page, or back into the globe
          const e = ease((now - S.left) / (SETTLE * .8)), to = p.home, half = [root.clientWidth / 2, root.clientHeight / 2], g = S.globe;
          const x = to ? (to.left + to.width / 2 - half[0]) / unit : g.x, y = to ? (half[1] - to.top - to.height / 2) / unit : g.y;
          p.box.style.opacity = String(p.from.alpha * (to ? 1 - ease((now - S.left - SETTLE * .65) / (SETTLE * .3)) : 1 - e)); p.box.style.zIndex = "5";
          p.box.style.transform = `translate(-50%,-50%) perspective(${3.2 * unit}px) translate3d(${mix(p.from.x, x, e) * unit}px,${-mix(p.from.y, y, e) * unit}px,${mix(p.from.z, 0, e) * unit}px) rotateY(${p.from.yaw * (1 - e)}rad) rotateX(${p.from.pitch * (1 - e)}rad) rotateZ(${p.from.roll * (1 - e)}rad) scale(${mix(p.from.scale, to ? to.width / wide : .04, e)})`;
          continue;
        }
        p.at = {x: o.x, y: o.y, z: o.z, yaw: o.yaw, roll: o.roll, pitch: o.pitch, scale, alpha: o.alpha};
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
      let size = up ? aspect * mix(mix(.70, .76, woke), mix(.58, .46, foc), open_) : mix(mix(.50, .56, woke), mix(.42, .38, foc), open_);
      let rise = up ? mix(mix(.13, .10, open_), .50, foc) + .14 * lift : mix(.15, .12, open_) + .16 * lift;
      size = Math.min(size, up ? .4 : aspect * .6); let cx = up ? 0 : -.52 * foc;
      if (S.left != null) {
        const e = ease((now - S.left) / (SETTLE * .85)), to = S.home || {left: wide / 2 - 14, top: high / 2 - 14, width: 28, height: 28};
        size = mix(size, to.height / high, e); cx = mix(cx, (to.left + to.width / 2) / wide * 2 - 1, e); rise = mix(rise, 1 - (to.top + to.height / 2) / high * 2, e);
      }
      S.globe = {x: cx * aspect, y: rise};
      art.draw({t: t * pace + 4, aspect, size, rise, cx, burst: burst * (S.opened == null ? 1 : .55), you, v: [v[0] + kick * .9, v[1] + kick * .5, v[2]]});
      if (S.panels.length) place(now, aspect, high / 2);
      frame = requestAnimationFrame(draw);
    }
    frame = requestAnimationFrame(draw);

    // It begins by itself wherever the browser lets it be heard. Where sound has to wait for you to touch
    // the page, the globe is already turning and the first tap, key or pair of claps starts the rest.
    if (app.start === "brief") briefing();
    else (async () => { app.unlock(); for (let i = 0; i < 90 && !S.gone && S.awake == null; i++) { if (app.sound && app.sound()) { wake(); return; } await wait(100); } })();
    root.addEventListener("pointerup", (e) => { if (S.awake == null && !e.target.closest("button")) { app.unlock(); wake(); } });
    function key(e) { if (S.awake == null && !e.target.closest("button") && !["Escape", "Tab", "Shift", "Control", "Alt", "Meta"].includes(e.key)) { e.preventDefault(); app.unlock(); wake(); return; } if (e.key === "Escape") { e.stopPropagation(); settle(); } }
    root.addEventListener("keydown", key);
    root.addEventListener("click", (e) => { if (e.target.closest(".stage-panel a[href]")) settle(); });   // a panel's link opens its page
    const moved = () => close(true); window.addEventListener("hashchange", moved); const away = () => { if (S.ears) S.ears(); }; window.addEventListener("pagehide", away);   // "show me the agents": the page takes over
    // The way in to the page is one movement: the globe travels to where it lives there, each panel to the
    // panel it came from, and the dark lifts off the page that was already behind it.
    function settle(keepTalking) {
      if (S.gone || S.left != null) return;
      if (still) return close(keepTalking);
      S.left = performance.now(); S.front = []; app.music("end"); if (!keepTalking) app.quiet(S.ready);
      beside.forEach((x) => { x.inert = false; }); if (app.leaving) app.leaving();
      S.home = app.globeSpot && app.globeSpot(); for (const p of S.panels) { p.home = app.panelSpot && app.panelSpot(p.id, p.box); p.from = p.at; }
      root.classList.remove("naming"); title.classList.remove("on"); cap.classList.remove("on"); root.classList.add("leaving"); root.setAttribute("aria-hidden", "true");
      setTimeout(() => close(true), SETTLE);
    }
    function close(keepTalking) {
      if (S.gone) return;
      S.gone = true; if (live === S) live = null; if (S.left == null) app.music("end"); cancelAnimationFrame(frame); window.removeEventListener("hashchange", moved); window.removeEventListener("pagehide", away);
      if (S.ears) S.ears(); if (!keepTalking) app.quiet(S.ready);
      beside.forEach((x) => { x.inert = false; }); root.remove(); art.end(); app.closed();
      if (before && before.isConnected && before.focus) before.focus({preventScroll: true});
    }
    return true;
  }
  const api = {open, mood, heard: (m) => { if (live) live.heard(m); }, isOpen: () => !!live && live.left == null, close: () => { if (live) live.close(true); }, settle: () => { if (live) live.settle(true); }, greeting, rhythm, brief, ring, slots, ClapDetector};
  if (typeof module !== "undefined") module.exports = api; else window.QuadrahelmStage = api;
})();
