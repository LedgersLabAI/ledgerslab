/* Quadrahelm on display glasses (/glasses): one 600 x 600 square, moved with arrow keys and Enter, which is how the
   wrist band's swipes and pinch arrive. Read only: it asks for /api/jarvis/state and /api/jarvis/events, listens to
   /api/jarvis/stream, and sends nothing. Every figure is the server's own, the same one the dashboard shows; one that
   wasn't read says so and is never shown as 0. */
"use strict";
(() => {
  const app = document.getElementById("app"), ROWS = 4, SVG = "http://www.w3.org/2000/svg";
  const DAY = 86400, REFRESH_MS = 30000, NEW_SECONDS = 600, FEED = 40;
  const DONE = ["merged", "closed"];
  const COLOURS = {google: "#9DB9FF", openai: "#7FF0B8", anthropic: "#FFB98F", "x-ai": "#A5E2FF", xai: "#A5E2FF"};
  const SPARE = ["#D9B8FF", "#F6E27A", "#8EF0E4", "#FFA9C6"];
  const DOING = {build: "Building", challenge: "Challenging", redteam: "Attacking", verify: "Verifying"};
  const STAGE = {build: "build", challenge: "challenge", redteam: "red team", verify: "verify"};
  const KINDS = {"stage.started": "started", "stage.passed": "passed", "stage.rejected": "rejected", "stage.failed": "failed",
    "stage.released": "released", "pr.merged": "merged"};
  const COUNTS = [["working", "working", "", "agents_working"], ["open", "tasks open", "", "tasks_open"],
    ["needs", "need you", "hot", "needs_you"], ["passed", "passed 24h", "good", "stages_passed_24h"]];
  const ORDER = ["working", "open", "needs", "passed", "feed"];

  let state = null, problem = "", lastSeq = 0, fresh = null, toast = null, toastTimer = 0, note = "", noteTimer = 0;
  let lost = 0;   // live streams broken or refused in a row
  let feed = [], stack = [{view: "glance", at: 2}];
  const seen = {working: [], open: [], needs: [], passed: []};   // what this page has watched since it opened, for the small graphs

  // ---- small helpers
  const el = (tag, cls, ...kids) => { const e = document.createElement(tag); if (cls) e.className = cls; e.append(...kids.filter((k) => k != null)); return e; };
  const svg = (tag, attrs, ...kids) => { const e = document.createElementNS(SVG, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); e.append(...kids); return e; };
  const clock = (d = new Date()) => d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});
  const at = (ts) => (ts ? (now() - ts < DAY ? clock(new Date(ts * 1000)) : new Date(ts * 1000).toLocaleDateString("en-GB", {day: "numeric", month: "short"})) : "unknown");
  const now = () => (state && state.now) || Date.now() / 1000;
  const top = () => stack[stack.length - 1];
  const say = (t) => { note = t; clearTimeout(noteTimer); noteTimer = setTimeout(() => { note = ""; draw(); }, 3200); };
  const capital = (t) => t.charAt(0).toUpperCase() + t.slice(1);
  const renamed = (t) => String(t || "").replace(/\b(?:JARVIS|Jarvis)\b(?!\.md)/g, "Quadrahelm");   // old titles, as on the dashboard
  // Never read is unknown, not zero (the dashboard's own rule).
  const unread = () => !state || !(state.projects || []).some((p) => p.fetched_at);

  // ---- what the server said
  const agents = () => (state ? state.agents.slice().sort((a, b) => (b.availability === "working") - (a.availability === "working") || (b.last_active || 0) - (a.last_active || 0)) : []);
  // Working agents first, then the latest active. Those shown keep their places: they don't swap round when one starts.
  const shown = (n) => agents().slice(0, n).sort((a, b) => a.name.localeCompare(b.name));
  const spares = new Map();
  function colour(vendor) {
    const v = String(vendor || "").toLowerCase();
    if (COLOURS[v]) return COLOURS[v];
    if (!spares.has(v)) spares.set(v, SPARE[spares.size % SPARE.length]);
    return spares.get(v);
  }
  const agentOf = (id) => (state ? state.agents.find((a) => a.id === id) : null);
  const nameOf = (id) => { const a = agentOf(id); return a ? a.name : String(id || "").replace(/^agent:/, "") || "Someone"; };
  const short = (name) => name.replace(/ peer$/, "");
  const doing = (a) => (a.availability !== "working" ? null : a.current ? `${DOING[a.current.function] || "Working on"} #${a.current.number}` : "Working");
  const open = () => (state ? state.tasks.filter((t) => !DONE.includes(t.status)) : []);
  const needsYou = (t) => !!t.attention && t.attention.level !== "info";
  const taskOf = (id) => (state ? state.tasks.find((t) => t.id === id) : null);
  const stateOf = (t) => {
    const p = t.phase || {};
    if (p.state === "working") return DOING[p.function] || "Working";
    if (["rejected", "stalled", "failed", "halted"].includes(p.state)) return capital(p.state);
    return capital(t.status || "unknown");
  };
  function figures() {
    const s = state && state.summary, out = {};
    for (const [k, , , field] of COUNTS) out[k] = unread() || !s || typeof s[field] !== "number" ? null : s[field];
    return out;
  }
  // What finished stages cost, from their signed records. A stage that didn't say what it cost makes the total a minimum.
  // So does a task whose journal wasn't read at its latest change, unless it last changed before the time asked about.
  const unreadJournal = (t, since) => !t.journal_current && (t.agent_task || (t.journal || []).length > 0) && !(Date.parse(t.updated_at) / 1000 < since);
  function spent(tasks, since) {
    let usd = 0, known = 0, missing = 0;
    for (const t of tasks) {
      const j = t.journal || [];
      if (unreadJournal(t, since)) missing++;
      if (j.length >= 30 && (j[0].ts || 0) >= since) missing++;   // only the newest 30 records are sent
      for (const r of j) {
        if ((r.ts || 0) < since || !["passed", "rejected", "failed"].includes(r.action)) continue;
        if (typeof r.usd === "number") { usd += r.usd; known++; } else missing++;
      }
    }
    return {usd, known, missing};
  }
  const money = (s) => (!s.known ? (s.missing ? "unknown" : "$0.00") : "$" + s.usd.toFixed(2));

  // ---- events
  const readable = (e) => KINDS[e.kind] && e.task;
  const words = (e) => (e.kind === "pr.merged" ? `#${e.task} merged` : `${nameOf(e.agent)} ${KINDS[e.kind]} ${STAGE[e.function] || e.function || "work on"} #${e.task}`);
  const bad = (e) => e.kind === "stage.rejected" || e.kind === "stage.failed";
  const tone = (e) => (bad(e) ? "var(--hot)" : e.kind === "pr.merged" ? "var(--good)" : colour(e.vendor));
  function take(list, live) {
    let newest = null;
    for (const e of list) {
      if (e.seq <= lastSeq && live) continue;
      lastSeq = Math.max(lastSeq, e.seq);
      if (!readable(e) || feed.some((x) => x.seq === e.seq)) continue;
      feed.push(e);
      if (live && now() - e.ts < NEW_SECONDS && (!newest || e.ts >= newest.ts)) newest = e;   // history read late is not news
    }
    const held = top().view === "list" && top().of === "feed" ? lists.feed().rows[top().at] : null;
    feed.sort((a, b) => b.ts - a.ts || b.seq - a.seq);
    feed.length = Math.min(feed.length, FEED);
    if (held && top().at > 0) { const i = feed.findIndex((e) => e.seq === held.seq); if (i >= 0) top().at = i; }   // the chosen row stays chosen
    if (!newest) return;
    fresh = {e: newest, changed: []};
    toast = newest; clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast = null; if (top().view !== "glance") draw(); }, 4200);
    draw(); fresh = null;
  }

  // ---- the lists behind each figure
  const taskRow = (t) => ({name: `#${t.number} ${renamed(t.title)}`, tag: stateOf(t), line: (t.attention && t.attention.reason) || (t.blockers || [])[0] || t.project, c: needsYou(t) ? "var(--hot)" : "var(--neon)", task: t.id});
  const eventRow = (e) => { const t = state && state.tasks.find((x) => x.number === e.task && x.project === e.project);
    return {seq: e.seq, name: e.kind === "pr.merged" ? `Merged #${e.task}` : `${capital(KINDS[e.kind])} ${STAGE[e.function] || e.function || ""} #${e.task}`, tag: at(e.ts), line: e.kind === "pr.merged" ? renamed(e.title) : nameOf(e.agent), c: tone(e), task: t ? t.id : null}; };
  const recordRows = () => open().concat(state ? state.tasks.filter((t) => DONE.includes(t.status)) : []).flatMap((t) => (t.journal || []).filter((r) => r.action === "passed" && (r.ts || 0) >= now() - DAY).map((r) => ({r, t})))
    .sort((a, b) => b.r.ts - a.r.ts).map(({r, t}) => ({name: `Passed ${STAGE[r.function] || r.function} #${t.number}`, tag: at(r.ts), line: nameOf("agent:" + r.peer), c: colour(r.vendor), task: t.id}));
  const lists = {
    working: () => ({title: "Agents", rows: agents().map((a) => ({name: a.name, tag: capital(a.availability), line: doing(a) || (a.last_active ? "Last active " + at(a.last_active) : "No activity seen"), c: colour(a.vendor), task: a.current ? a.current.task : null}))}),
    open: () => ({title: "Open tasks", rows: open().sort((a, b) => needsYou(b) - needsYou(a) || b.number - a.number).map(taskRow)}),
    needs: () => ({title: "Needs you", rows: open().filter(needsYou).sort((a, b) => (b.attention.level === "critical") - (a.attention.level === "critical")).map(taskRow)}),
    passed: () => ({title: "Passed, 24 hours", rows: recordRows()}),
    feed: () => ({title: "Live feed", rows: feed.map(eventRow)}),
  };

  // ---- drawing
  function spark(h) {
    if (h.length < 2) return svg("svg", {width: 100, height: 20, "aria-hidden": "true"});
    const lo = Math.min(...h), hi = Math.max(...h), x = (i) => (i * 96) / (h.length - 1), y = (v) => 16 - (14 * (v - lo)) / Math.max(1, hi - lo);
    return svg("svg", {width: 100, height: 20, viewBox: "-2 -1 100 20", "aria-hidden": "true"},
      svg("polyline", {points: h.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" "), fill: "none", stroke: "var(--c)", "stroke-width": 2.5, "stroke-linejoin": "round"}),
      svg("circle", {cx: x(h.length - 1), cy: y(h[h.length - 1]), r: 4, fill: "#fff"}));
  }
  // One mark on the ring for each stage passed in 24 hours (it starts again after 60), and each agent in orbit,
  // with a beam to the centre while it works.
  function core(f) {
    const pt = (r, th) => [(110 + r * Math.cos(th)).toFixed(1), (110 + r * Math.sin(th)).toFixed(1)], who = shown(8);
    const lit = f.passed > 0 ? ((f.passed - 1) % 60) + 1 : 0, passed = fresh && fresh.e.kind === "stage.passed";
    const s = svg("svg", {id: "core", viewBox: "0 0 220 220", "aria-hidden": "true"});
    for (let i = 0; i < 60; i++) {
      const th = -Math.PI / 2 + (i * Math.PI) / 30, a = pt(97, th), b = pt(107, th);
      s.append(svg("line", {class: "tick" + (i < lit ? " lit" : "") + (passed && i === lit - 1 ? " last" : ""), x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: "#2E5F78", "stroke-width": 4}));
    }
    const orbit = svg("g", {class: "orbit"});
    who.forEach((a, i) => {
      const th = -Math.PI / 2 + (i * Math.PI * 2) / who.length, [x, y] = pt(72, th), [u, v] = pt(34, th), c = colour(a.vendor), busy = a.availability === "working";
      if (busy) orbit.append(svg("line", {class: "beam", x1: x, y1: y, x2: u, y2: v, stroke: c, "stroke-width": 4}));
      if (fresh && fresh.e.agent === a.id) orbit.append(svg("circle", {class: "hit", cx: x, cy: y, r: 12, fill: "none", stroke: bad(fresh.e) ? "#FF7BE3" : c, "stroke-width": 4}));
      orbit.append(svg("circle", {class: busy ? "busy" : "", cx: x, cy: y, r: busy ? 13 : 9, fill: busy ? c : "#000", stroke: c, "stroke-width": 3}));
    });
    s.append(svg("circle", {cx: 110, cy: 110, r: 72, fill: "none", stroke: "#FF7BE3", "stroke-width": 2}), orbit,
      svg("rect", {class: "turn", x: 86, y: 86, width: 48, height: 48, fill: "none", stroke: "#5CF4FF", "stroke-width": 3}),
      svg("rect", {class: "back", x: 93, y: 93, width: 34, height: 34, fill: "none", stroke: "#FF7BE3", "stroke-width": 3}),
      svg("rect", {x: 102, y: 102, width: 16, height: 16, fill: "#fff"}));
    return s;
  }
  const line = (e, cls) => { const r = el("div", `ev ${bad(e) ? "bad " : ""}${cls}`, el("u"), el("span", "", words(e)), el("em", "", at(e.ts))); r.style.setProperty("--c", tone(e)); return r; };
  function status() {
    if (problem) return [problem, "old"];
    if (unread()) return ["GitHub not read", "old"];
    if (state.stale) return [`Old, ${Math.max(1, Math.round((state.age_seconds || 0) / 60))} min`, "old"];
    if (lost > 1) return ["Not live", "old"];   // one break is the server ending a stream, as it does each minute
    return ["Live", ""];
  }
  function draw() {
    app.style.setProperty("--t", Math.round(performance.now()));   // keeps the turning parts in step when the screen is redrawn
    const s = top(), [label, cls] = status(), out = [el("header", "", el("b", "", "Quadrahelm"), el("span", cls, s.view === "glance" ? label : `${label}  ${clock()}`))];
    let foot = "Swipe to move, pinch to open";
    if (s.view === "out") {
      out.push(el("div", "say", el("b", "", "Signed out"), "Pinch to sign in, then open this page again."));
      foot = "";
    } else if (!state) {
      out.push(el("div", "say", el("b", "", problem ? "Can’t reach Quadrahelm" : "One moment"), problem ? "It keeps trying by itself." : "Reading the latest."));
      foot = "";
    } else if (s.view === "glance") {
      const f = figures(), money24 = spent(state.tasks, now() - DAY);
      out.push(core(f), ...COUNTS.map(([k, l, c], i) => el("div", `f count c${i} ${c}${s.at === i ? " on" : ""}${fresh && fresh.changed.includes(k) ? " bump" : ""}${k === "needs" && fresh && fresh.alert ? " alert" : ""}`,
        el("b", "", f[k] == null ? "–" : String(f[k])), el("span", "", f[k] == null ? "unknown" : l), spark(seen[k]))));
      out.push(el("div", "side l", ...shown(4).map((a) => { const d = el("div", a.availability === "working" ? "go" : "", el("u"), el("span", "", short(a.name))); d.style.setProperty("--c", colour(a.vendor)); return d; }),
          state.agents.length > 4 ? el("div", "more", `+${state.agents.length - 4} more`) : null),
        el("div", "side r", el("div", "", el("b", "now", clock()), "time now"),
          el("div", "", el("b", "", unread() ? "–" : money(money24)), unread() ? "spend unknown" : money24.known && money24.missing ? "at least, 24h" : "spent, 24h")));
      out.push(el("div", `f live${s.at === 4 ? " on" : ""}`, el("h2", "", el("i"), "Live feed"),
        ...(feed.length ? feed.slice(0, 2).map((e, i) => line(e, fresh && fresh.e === feed[0] ? (i ? "push" : "new") : "")) : [el("div", "quiet", "Nothing has happened yet.")])));
      foot = "";
    } else if (s.view === "list") {
      const L = lists[s.of](), n = L.rows.length; s.n = n + 1; s.at = Math.min(s.at, n);
      const from = Math.max(0, Math.min(Math.min(s.at, n - 1) - ROWS + 1, n - ROWS)), ul = el("ul");
      L.rows.slice(from, from + ROWS).forEach((r, k) => { const li = el("li", `f${from + k === s.at ? " on" : ""}`, el("strong", "", r.name), el("em", "", r.tag), el("p", "", r.line)); li.style.setProperty("--c", r.c); ul.append(li); });
      if (!n) ul.append(el("li", "", el("p", "", unread() ? "GitHub hasn’t been read, so this is unknown." : "Nothing here right now.")));
      ul.append(el("li", `f back1${s.at === n ? " on" : ""}`, "Back"));
      out.push(el("h1", "", L.title, el("small", "", s.of === "feed" ? "newest first" : String(n))), ul);
      if (n > ROWS) foot = `${Math.min(s.at + 1, n)} of ${n}`;
    } else {
      const t = taskOf(s.id), p = t.phase || {}, cost = spent([t], 0), dl = el("dl", "why");
      const rows = [["State", stateOf(t)], ["Agent", p.peer ? nameOf("agent:" + p.peer) : "No agent yet"], ["Since", p.since ? at(p.since) : "unknown"],
        ["Why", (t.attention && t.attention.reason) || (t.blockers || []).slice(0, 2).join("; ") || "Nothing is holding it"],
        ["Spent", cost.known || cost.missing ? (cost.known && cost.missing ? "at least " : "") + money(cost) : "nothing recorded"]];
      for (const [k, v] of rows) dl.append(el("dt", "", k), el("dd", "", v));
      out.push(el("h1", "", `#${t.number} ${renamed(t.title)}`), dl, el("div", "acts", el("div", "f on", "Back")));
      foot = "Read only. Decide on your phone or desk";
    }
    // Away from the first screen, a new event slides in along the bottom and leaves by itself.
    out.push(!note && toast && s.view !== "glance" && s.of !== "feed" ? line(toast, "toast" + (fresh && fresh.e === toast ? " new" : "")) : el("footer", "", note || foot));
    app.replaceChildren(...out);
  }

  // ---- moving about
  const back = () => { if (stack.length > 1) { stack.pop(); note = ""; draw(); } };
  function key(k) {
    const s = top();
    if (s.view === "out") { if (k === "Enter") window.location.assign("/login"); return; }
    if (k === "Escape" || k === "Backspace") return back();
    if (!state) return;
    if (s.view === "glance") {
      if (s.at === 4) { if (k === "ArrowUp") s.at = s.from ?? 2; }
      else if (k === "ArrowLeft") s.at = Math.max(0, s.at - 1);
      else if (k === "ArrowRight") s.at = Math.min(3, s.at + 1);
      else if (k === "ArrowDown") { s.from = s.at; s.at = 4; }
      if (k === "Enter") stack.push({view: "list", of: ORDER[s.at], at: 0});
    } else if (s.view === "list") {
      if (k === "ArrowUp") s.at = Math.max(0, s.at - 1);
      if (k === "ArrowDown") s.at = Math.min(s.n - 1, s.at + 1);
      if (k === "ArrowLeft") return back();
      if (k === "Enter") { const r = lists[s.of]().rows[s.at]; if (!r) return back(); if (r.task && taskOf(r.task)) stack.push({view: "task", id: r.task}); else say("Nothing more to open here"); }
    } else if (k === "Enter" || k === "ArrowLeft") return back();
    draw();
  }
  const KEYS = ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter", "Escape", "Backspace"];
  addEventListener("keydown", (e) => { if (KEYS.includes(e.key) && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); key(e.key); } });
  // The same moves by touch or mouse, to try the page on a phone or computer: swipe to move, tap to open.
  let from = null;
  addEventListener("pointerdown", (e) => { from = [e.clientX, e.clientY]; });
  addEventListener("pointerup", (e) => {
    if (!from) return;
    const x = e.clientX - from[0], y = e.clientY - from[1]; from = null;
    key(Math.max(Math.abs(x), Math.abs(y)) < 24 ? "Enter" : Math.abs(x) > Math.abs(y) ? (x > 0 ? "ArrowRight" : "ArrowLeft") : (y > 0 ? "ArrowDown" : "ArrowUp"));
  });

  // ---- the server
  class SignedOut extends Error {}
  async function read(path) {
    const r = await fetch(path, {headers: {Accept: "application/json"}, cache: "no-store"});
    if (r.status === 401 || r.status === 403) throw new SignedOut();
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  }
  let source = null, busy = false;
  function streamed(ok) {
    const was = lost > 1; lost = ok ? 0 : lost + 1;
    if (was !== lost > 1) draw();
  }
  function signedOut() {
    // Nothing read while signed in stays on the lens.
    if (source) { source.close(); source = null; }
    state = null; feed = []; lastSeq = 0; toast = null; problem = "";
    for (const k in seen) seen[k] = [];
    stack = [{view: "out"}]; draw();
  }
  async function refresh() {
    if (busy || top().view === "out") return;
    busy = true;
    try {
      const before = figures(), next = await read("/api/jarvis/state");
      state = next; problem = "";
      if (top().view === "task" && !taskOf(top().id)) { stack.pop(); say("That task has left the list"); }
      const f = figures(), changed = [];
      for (const k in seen) if (f[k] != null) { seen[k].push(f[k]); if (seen[k].length > 40) seen[k].shift(); if (before[k] != null && before[k] !== f[k]) changed.push(k); }
      fresh = changed.length ? {e: {}, changed, alert: before.needs != null && f.needs > before.needs} : null;
      draw(); fresh = null;
    } catch (e) {
      if (e instanceof SignedOut) signedOut(); else { problem = "No connection"; draw(); }
    } finally { busy = false; }
  }
  function listen() {
    if (top().view === "out") return;
    source = new EventSource("/api/jarvis/stream?after=" + lastSeq);
    source.onopen = () => streamed(true);
    source.addEventListener("jarvis", (m) => {
      let e; try { e = JSON.parse(m.data); } catch (_) { return; }   // ignore a malformed event
      take([e], true); clearTimeout(soon); soon = setTimeout(refresh, 1200);   // after the slide and the ripple have played
    });
    // The server ends each stream after about a minute; this opens the next one where the last stopped.
    source.onerror = () => { if (source) source.close(); source = null; streamed(false); setTimeout(listen, 4000); };
  }
  let soon = 0;
  async function start() {
    draw();
    await refresh();
    if (top().view === "out") return;
    if (!state) { setTimeout(start, 5000); return; }
    try { take((await read("/api/jarvis/events?after=" + Math.max(0, (state.last_seq || 0) - 300))).events || [], false); } catch (e) { if (e instanceof SignedOut) return signedOut(); }
    lastSeq = Math.max(lastSeq, state.last_seq || 0);
    draw(); listen(); setInterval(refresh, REFRESH_MS);
  }
  setInterval(() => { const c = document.querySelector(".side.r .now"); if (c) c.textContent = clock(); }, 1000);
  start();
})();
