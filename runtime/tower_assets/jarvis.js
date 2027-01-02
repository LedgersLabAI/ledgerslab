"use strict";
// Quadrahelm command centre. Everything shown comes from the server: /api/jarvis/*
// (live world model, events, memory, missions) and /api/control (the Control
// Centre). Every page has a URL, every count links to the records it counts,
// and every action goes through the server, which asks for confirmation and
// verifies the result on GitHub. Unknown values stay unknown.
(() => {
  // Half a page is worse than none: with a part missing, restart.js opens the page again instead.
  const Restart = window.QuadrahelmRestart;
  if (Restart && !(window.QuadrahelmLook && window.QuadrahelmTalk && window.QuadrahelmHome && window.QuadrahelmStage && window.QuadrahelmQaDeploy && window.QBall)) Restart.missing();
  if (Restart && Restart.incomplete) return;
  // ------------------------------------------------------------------ helpers
  const $ = (id) => document.getElementById(id);
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "style") e.style.cssText = v;  // CSSOM: allowed by the page's style-src CSP
      else if (k === "text") e.textContent = v;
      else if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
      else if (k === "dataset") Object.assign(e.dataset, v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid instanceof Node ? kid : String(kid));
    return e;
  }
  const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const FN = {build: "Building", challenge: "Reviewing", redteam: "Red team", verify: "Verifying"};
  const DONE = ["merged", "closed"];
  const nowS = () => (state && state.now) ? state.now + (Date.now() / 1000 - state._received) : Date.now() / 1000;
  function ago(ts) {
    if (!ts) return "unknown";
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return "just now"; if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago"; return Math.floor(s / 86400) + " d ago";
  }
  const clock = (ts) => ts ? new Date(ts * 1000).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"}) : "—";
  const stamp = (ts) => ts ? new Date(ts * 1000).toLocaleString("en-GB", {day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"}) : "unknown";
  const isoTs = (v) => { if (!v) return null; if (typeof v === "number") return v; const t = Date.parse(v); return Number.isNaN(t) ? null : t / 1000; };
  const usd = (v) => v == null ? "unknown" : "$" + Number(v).toFixed(Number(v) < 10 ? 2 : 0);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;
  const ext = (text, url) => url ? h("a", {href: url, target: "_blank", rel: "noopener noreferrer", text: text + " ↗"}) : h("span", {class: "muted", text: "no link"});
  const badge = (text, cls) => h("span", {class: "badge " + (cls || ""), text});
  function dl(rows) {
    const d = h("dl", {class: "facts"});
    for (const [k, v] of rows) d.append(h("dt", {text: k}), h("dd", {}, v instanceof Node ? v : (v == null || v === "" ? "unknown" : String(v))));
    return d;
  }
  function panel(title, opts = {}, ...body) {
    const head = h("header", {}, h("h2", {text: title}), opts.note ? h("span", {class: "muted", text: opts.note}) : null,
                   opts.more ? h("a", {class: "more", href: opts.more[1], text: opts.more[0]}) : null);
    return h("section", {class: "glass panel " + (opts.cls || "")}, head, ...body);
  }
  const stateBox = (text, cls, action) => h("div", {class: "state-box " + (cls || "")}, h("div", {text}), action || null);

  async function api(path, body, extra = {}) {
    const opts = {cache: "no-store", credentials: "same-origin", headers: {}};
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers["X-Requested-With"] = "ledgerslab-admin";
      if (body instanceof Blob) { opts.headers["Content-Type"] = body.type || "audio/webm"; opts.body = body; }
      else { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    }
    let r;
    const ctl = window.AbortController ? new AbortController() : null;
    const timer = ctl && setTimeout(() => ctl.abort(), extra.timeout || 45000);
    if (ctl) opts.signal = ctl.signal;
    try { r = await fetch(path, opts); }
    catch (err) { throw new Error(err && err.name === "AbortError" ? "the server took too long to answer" : "the network request failed (" + ((err && err.message) || "offline") + ")"); }
    finally { if (timer) clearTimeout(timer); }
    if (r.status === 401 && body !== undefined) throw Object.assign(new Error("your session has ended; sign in again"), {status: 401});
    if (r.status === 401 && body === undefined && !extra.soft) { window.location.assign("/login"); throw new Error("sign in"); }
    if (extra.raw) { if (!r.ok) throw Object.assign(new Error((await r.json().catch(() => ({}))).error || "HTTP " + r.status), {status: r.status}); return r; }
    const data = await r.json().catch(() => null);
    // The host's own error page, not an answer from Quadrahelm: its server is down, most often for a restart.
    if (!data && [502, 503, 504].includes(r.status)) throw Object.assign(new Error("Quadrahelm’s server isn’t answering. It’s probably restarting, which takes a minute or two"), {status: r.status, down: true});
    if (!data) throw Object.assign(new Error("unreadable response"), {status: r.status});
    if (!r.ok) throw Object.assign(new Error(data.error || "HTTP " + r.status), {status: r.status, data});
    return body === undefined ? renamed(data) : data;
  }

  // ------------------------------------------------------------------ data
  let state = null, stateError = null, control = null, controlError = null, memory = null, missions = null;
  let project = sessionStorage.getItem("jarvis.project") || "";
  const prefs = Object.assign({speakAll: false, dailyBrief: false, intro: true, introMusic: true}, JSON.parse(localStorage.getItem("jarvis.prefs") || "{}"));
  const savePrefs = () => { try { localStorage.setItem("jarvis.prefs", JSON.stringify(prefs)); } catch (_) { /* private mode */ } keepMine(); };
  // What is remembered about you is kept with your sign-in (runtime/personal.py), so it follows you to any device and
  // nobody else sees it. This browser holds a copy of your name, how it sounds and your colour, for a quick start.
  let me = null, meFault = "", meSent = "", meRead = 0, meSaves = 0, meSaving = 0;
  const mineNow = () => ({name: String(prefs.callMe || ""), sound: prefs.sayAs && prefs.sayAs.name === prefs.callMe ? prefs.sayAs.as : "", look: prefs.look || ""});
  // Everything kept about you, in words: what you asked for, and what was learnt by itself.
  const knownOfMe = () => (me ? [...me.facts, ...(me.rules || []), ...(me.learned || []).map((n) => n.text)] : []);
  // Notes are learnt after you stop talking, so the page reads them again when you open it, and while it is open.
  async function rereadMine() {
    if (!me || meSaving || Date.now() - meRead < 10000) return; meRead = Date.now();
    const was = JSON.stringify(me), saves = meSaves;
    let d; try { d = await api("/api/jarvis/me", undefined, {soft: true}); } catch (_) { return; }      // what was read before stays
    if (saves !== meSaves) return;                  // a save since then is newer
    // A name or colour changed on another device counts here too, unless a change made here is still unsaved.
    if (JSON.stringify(mineNow()) === meSent) { takeMine(d); applyLook(); } else me = d;
    if (route().name === "you" && JSON.stringify(me) !== was && !document.activeElement.matches("#view input")) mount();
  }
  function takeMine(d) { me = d; prefs.callMe = d.name; prefs.sayAs = d.sound ? {name: d.name, as: d.sound} : null; prefs.look = d.look; prefs.meOf = d.tag; meSent = JSON.stringify(mineNow()); savePrefs(); }
  function keepMine() { if (!me) return; const now = JSON.stringify(mineNow()); if (now === meSent) return; meSent = now; tellMine(JSON.parse(now)).catch(() => { meSent = ""; }); }
  async function tellMine(asked) {
    meSaves++; meSaving++;
    try { const d = await api("/api/jarvis/me", asked); me = {...d, known: true}; meFault = ""; meRead = Date.now(); return d; }
    catch (err) { if (err.status !== 422) meFault = "Not saved to your sign-in just now: " + err.message; throw err; } finally { meSaving--; if (state && (asked.ignore || asked.unignore)) renderChrome(); if (["you", "settings", ...(asked.ignore || asked.unignore ? ["needs-you", "dashboard"] : [])].includes(route().name) && !document.activeElement.matches("#view input")) mount(); }
  }
  async function loadMine() {
    let d; try { d = await api("/api/jarvis/me", undefined, {soft: true}); } catch (err) { meFault = "What I remember about you couldn't be read: " + err.message; if (route().name === "you") mount(); return; }
    // What this browser knew before memory was kept by sign-in could be anybody's, so it moves in only with the shared
    // password or on your own machine, never into one person's Google or GitHub sign-in.
    if (!d.known && !prefs.meOf && ["password", "local"].includes(d.via)) { me = d; prefs.meOf = d.tag; savePrefs(); } else takeMine(d);
    applyLook(); renderChrome(); if (["you", "settings", "dashboard"].includes(route().name) && !document.activeElement.matches("#view input")) mount();
  }
  // What to call you: the name you chose, on this device, or else the one the host is set up with.
  const myName = () => (typeof prefs.callMe === "string" && prefs.callMe.slice(0, 30)) || (state && state.operator_name) || "";
  // Dark is the design. Light is there for whoever chooses it, in the window only: the globe's scene stays dark.
  function applyTheme() { document.documentElement.dataset.theme = prefs.theme === "light" || (prefs.theme === "system" && matchMedia("(prefers-color-scheme: light)").matches) ? "light" : "dark"; }
  applyTheme();
  // Your colour: blue unless you asked for another ("make it red"). It turns the page's own blues; what a colour means stays.
  const Look = window.QuadrahelmLook;
  function applyLook() { const to = prefs.look ? Look.parse(prefs.look) : null; Look.wear(to); if (window.QBall) window.QBall.paint(Look.tones(to)); }
  applyLook();
  // Dark / light switch, top right of every page.
  const themeBtn = document.getElementById("theme-btn");
  const themeNow = () => document.documentElement.dataset.theme;
  const themeLabel = () => { if (!themeBtn) return; const next = themeNow() === "dark" ? "light" : "dark"; themeBtn.setAttribute("aria-label", `Switch to ${next} mode`); themeBtn.title = `Switch to ${next} mode`; };
  if (themeBtn) themeBtn.addEventListener("click", () => { prefs.theme = themeNow() === "dark" ? "light" : "dark"; savePrefs(); applyTheme(); themeLabel(); });
  themeLabel();
  const events = []; let lastSeq = 0;

  const inProject = (x) => !project || x.project === project || (x.projects || []).includes(project);
  const tasks = () => state ? state.tasks.filter(inProject) : [];
  const isOpen = (t) => !DONE.includes(t.status);
  // A task you told me to ignore: I don't bring it up. It stays in the lists of work.
  const isAside = (t) => !!me && (me.ignored || []).some((x) => x.number === t.number && (!x.project || x.project === t.project));
  // A signal about one. If it doesn't say which project, it stays when it could be about a task you still want to hear of.
  const aboutAside = (x) => state.tasks.some((t) => t.id === x.task && isAside(t)) || [...String(x.text || "").matchAll(/#(\d+)/g)].some(([, n]) => { const same = state.tasks.filter((t) => t.number === Number(n) && (!x.project || x.project === t.project)); return same.length ? same.every(isAside) : isAside({number: Number(n), project: x.project}); });
  const mentioned = () => tasks().filter((t) => !isAside(t));
  const needsYou = (t) => !isAside(t) && !!t.attention && t.attention.level !== "info";
  const decision = (t) => !isAside(t) && !!t.attention && (t.attention.level === "critical" || t.status === "awaiting approval");
  const SECURITY = /\b(security|secret|credential|token|vulnerab|injection|xss|csrf|permission|auth)/i;
  const securityText = (t) => [t.attention && t.attention.reason, t.attention && t.attention.findings, ...(t.blockers || [])].filter(Boolean).join(" ");
  const TASK_FILTERS = {
    open: ["Open", isOpen],
    "in-flight": ["In flight", (t) => t.phase.state === "working"],
    blocked: ["Blocked", (t) => isOpen(t) && (t.status === "blocked" || ["rejected", "stalled", "failed"].includes(t.phase.state))],
    "needs-you": ["Needs you", needsYou],
    "merged-24h": ["Merged · 24 h", (t) => t.prs.some((p) => p.state === "merged" && (isoTs(p.merged) || 0) >= nowS() - 86400)],
    done: ["Completed", (t) => !isOpen(t)],
    accepted: ["Verified and accepted", (t) => !!t.evidence && t.evidence.state === "verified_accepted"],
    prepared: ["Prepared, not accepted", (t) => !!t.evidence && t.evidence.state === "prepared"],
    "evidence-unknown": ["Evidence unknown", (t) => !!t.evidence && t.evidence.state === "unknown"],
    all: ["All", () => true],
  };
  // Evidence states (runtime/evidence.py): only "verified and accepted" counts as accepted.
  const EVIDENCE_TONE = {verified_accepted: "good", running: "live", failed: "bad", unknown: "warn", pending_authorisation: "warn"};
  function evidenceBadge(t) {
    const e = t.evidence;
    return e ? badge("Evidence: " + e.label, EVIDENCE_TONE[e.state] || "") : null;
  }
  function journal() {
    const out = [];
    for (const t of tasks()) for (const r of t.journal) out.push({...r, project: t.project, number: t.number, title: t.title});
    return out.sort((a, b) => (b.ts || 0) - (a.ts || 0));
  }
  const JOURNAL_FILTERS = {
    all: ["All records", () => true],
    started: ["Started", (r) => r.action === "start"],
    passed: ["Passed", (r) => r.action === "passed"],
    verified: ["Verified", (r) => r.action === "passed" && r.stage === "review:2"],
    rejected: ["Rejected", (r) => r.action === "rejected"],
    released: ["Released", (r) => r.action === "released"],
  };
  const runs = () => state ? (state.runs || []).filter((r) => !project || r.project === project) : [];
  const ACTIVE_RUN = ["queued", "in_progress", "waiting", "requested", "pending"];
  const RUN_FILTERS = {
    all: ["All", () => true],
    active: ["Active", (r) => ACTIVE_RUN.includes(r.status)],
    failed: ["Failed", (r) => r.conclusion === "failure"],
    succeeded: ["Succeeded", (r) => r.conclusion === "success"],
    cancelled: ["Cancelled", (r) => r.conclusion === "cancelled"],
    skipped: ["Skipped", (r) => r.conclusion === "skipped"],
  };
  const prs = () => state ? state.prs.filter(inProject) : [];
  const PR_FILTERS = {
    open: ["Open", (p) => p.state === "open"],
    draft: ["Draft", (p) => p.state === "open" && p.draft],
    merged: ["Merged", (p) => p.state === "merged"],
    closed: ["Closed unmerged", (p) => p.state === "closed"],
    all: ["All", () => true],
  };
  const within = (ts, w) => w !== "24h" || (ts || 0) >= nowS() - 86400;
  function agents() {
    if (!state) return [];
    const list = state.agents.filter(inProject);
    const seen = {};
    for (const a of state.agents) seen[a.name] = (seen[a.name] || 0) + 1;
    return list.map((a) => ({...a, label: seen[a.name] > 1 ? `${a.name} · ${a.peer}` : a.name}));
  }
  const taskHref = (t) => `#/tasks/${t.number}?p=${encodeURIComponent(t.project)}`;
  const taskHrefN = (projectName, number) => `#/tasks/${number}?p=${encodeURIComponent(projectName)}`;
  // Every GitHub number opens GitHub (AJ, 19 Dec). /issues/N also opens a pull request.
  const repoOf = (projectName) => { const ps = (state && state.projects) || []; const p = ps.find((x) => x.name === projectName) || (projectName || ps.length !== 1 ? null : ps[0]); return p && p.repository || null; };
  const ghUrl = (repo, n) => repo && n ? `https://github.com/${repo}/issues/${n}` : null;
  const ghA = (label, repo, n) => { const u = ghUrl(repo, n); return u ? h("a", {class: "gh", href: u, target: "_blank", rel: "noopener noreferrer", title: "Open on GitHub", text: label}) : label; };
  function ghText(text, repo) {
    if (!repo || text == null || text === "") return text;
    text = String(text);
    const out = []; let last = 0;
    for (const m of text.matchAll(/(?<![\w/&#])(?:(?:PR|pull request|issue) )?#(\d{1,7})\b/gi)) {
      out.push(text.slice(last, m.index), ghA(m[0], repo, m[1])); last = m.index + m[0].length;
    }
    out.push(text.slice(last)); return out;
  }
  const agentHref = (peer) => `#/agents/${encodeURIComponent(peer)}`;
  const peerOf = (id) => (id || "").replace(/^agent:/, "");
  // Each AI company has a soft colour and a friendly name across Quadrahelm.
  const VENDOR = {anthropic: ["Claude", "var(--v-anthropic)"], openai: ["GPT", "var(--v-openai)"], xai: ["Grok", "var(--v-xai)"], google: ["Gemini", "var(--v-google)"],
    moonshotai: ["Kimi", "#B7A6F5"], deepseek: ["DeepSeek", "#7FA8F7"], qwen: ["Qwen", "#C9A6F2"], mistralai: ["Mistral", "#F5B27A"]};
  const vendorOf = (a) => { const v = String((a && (a.vendor || a.peer)) || "").toLowerCase().replace("peer-", "").replace(/^x-ai\b/, "xai"); return VENDOR[v] ? v : (Object.keys(VENDOR).find((k) => v.includes(k)) || null); };
  const vendorName = (v) => (VENDOR[v] || [v || "Agent"])[0];
  // The friendly name, plus the peer id when two agents share a vendor.
  const agentName = (peer) => { const v = vendorOf({peer}); if (!v) return peer;
    const same = state ? state.agents.filter((a) => vendorOf(a) === v).length : 1; return same > 1 ? `${vendorName(v)} · ${peer}` : vendorName(v); };
  const vendorColour = (v) => (VENDOR[v] || [null, "var(--indigo)"])[1];
  // The company's own mark where we have it (the first three supplied by AJ); a letter otherwise.
  const LOGO = {anthropic: "/logos/claude.svg", openai: "/logos/openai.svg", google: "/logos/gemini.svg",
    xai: "/logos/grok.svg", moonshotai: "/logos/kimi.svg", deepseek: "/logos/deepseek-color.svg",
    qwen: "/logos/qwen-color.svg", mistralai: "/logos/mistral-color.svg"};
  function vav(v, size) {
    if (LOGO[v]) { const e = h("span", {class: "vav logo", "aria-hidden": "true"}, h("img", {src: LOGO[v], alt: ""}));
      e.style.setProperty("--vc", vendorColour(v)); if (size) e.style.width = e.style.height = size + "px"; return e; }
    const e = h("span", {class: "vav", text: vendorName(v)[0], "aria-hidden": "true"}); e.style.setProperty("--vc", vendorColour(v)); if (size) { e.style.width = e.style.height = size + "px"; e.style.fontSize = Math.round(size * 0.42) + "px"; } return e; }
  // A peer as everywhere else: the vendor's mark (or letter), then its id as a link.
  const peerLink = (peer) => { const v = vendorOf({peer});
    return h("span", {class: "peer-link"}, v ? vav(v, 16) : null, h("a", {href: agentHref(peer), text: peer})); };
  const canWrite = () => !!(state && state.operator && state.capabilities && state.capabilities.write_repository);
  const writesNote = () => !state ? "" : !state.operator ? "Sign in as the administrator to act."
    : !state.capabilities.write_repository ? "GitHub actions are off on this host (LEDGERSLAB_JARVIS_TOKEN is not set). Act on GitHub directly." : "";

  // Old titles and notes still say JARVIS: show the new name (AJ, 20 Dec). Links and env names are left alone.
  const OLD_NAME = /\b(?:JARVIS|Jarvis)\b(?!\.md)/g;
  function renamed(v) {
    if (typeof v === "string") return /^https?:|^[\w.-]+\/[\w./-]+$/.test(v) ? v : v.replace(OLD_NAME, "Quadrahelm");
    if (Array.isArray(v)) { for (let i = 0; i < v.length; i++) v[i] = renamed(v[i]); return v; }
    if (v && typeof v === "object") { for (const k of Object.keys(v)) if (!/^(?:url|href|path|sha|branch|repo|repository|.+_(?:url|path|sha|branch|repo)|.*command.*|.*token.*|.*secret.*|.*key|value|default|model|.+_model|subject|.+_subject)$/i.test(k)) v[k] = renamed(v[k]); return v; }
    return v;
  }
  // Only follow a decision in this signed-in tab. A label change isn't a worker start.
  const followups = new Map(), alerts = new Map();
  function recoveryStatus(snapshot, t, receipt) {
    if (!snapshot || snapshot.stale || snapshot.poll_error || !t ||
        !snapshot.projects.some(p => p.name === t.project && p.status === "connected"))
      return "Cannot verify the current task status.";
    if (!(snapshot.observed_at > receipt.confirmed_at) || !receipt.issue_version ||
        !(Date.parse(t.updated_at) >= Date.parse(receipt.issue_version)))
      return "Hold cleared. Waiting for a fresh GitHub update.";
    if (!isOpen(t)) return "GitHub reports this task " + t.status + ".";
    if (t.labels.includes("needs-human")) return "Human hold returned. " + (t.attention?.reason || "Open the journal.");
    if (!t.journal_current) return "Hold cleared. Current task journal unavailable.";
    const start = [...t.journal].reverse().find(r => r.verified && r.action === "start" && r.ts > receipt.confirmed_at);
    if (!start) return "Hold cleared. No new signed worker start observed.";
    return "Signed start recorded for " + start.function + ". Latest stage status · " + t.phase.state;
  }
  function renderRecovery() {
    let box = $("qh-recovery");
    if (!box) {
      box = h("aside", {id:"qh-recovery", class:"notice", role:"status",
        style:"position:fixed;right:1rem;top:5rem;z-index:30;max-width:min(26rem,90vw);max-height:35vh;overflow:auto"});
      document.body.append(box);
    }
    const rows = [];
    for (const [id, item] of new Map([...alerts, ...followups])) {
      if (project && project !== item.project) continue;
      const t = state?.tasks.find(x => x.id === id);
      const message = stateError || state?.stale || state?.poll_error ? "Waiting for fresh data." :
        followups.has(id) ? recoveryStatus(state, t, item) : t?.attention?.reason;
      if (!message) continue;
      rows.push(h("div", {}, h("a", {href: t ? taskHref(t) : link("needs-you"),
        text: item.project + " #" + item.number}), " · " + message + " ",
        h("button", {class:"btn", type:"button", text:"Dismiss", on:{click:() => {
          alerts.delete(id); followups.delete(id); renderRecovery();
        }}})));
    }
    const signature = JSON.stringify(rows.map(row => [row.textContent, row.firstChild.href]));
    if (box.dataset.signature === signature) return;
    box.dataset.signature = signature;
    box.hidden = !rows.length;
    box.replaceChildren(...rows);
  }
  async function refresh() {
    try {
      const s = await api("/api/jarvis/state");
      s._received = Date.now() / 1000;
      if (state && s.observed_at < state.observed_at) return;
      if (state && !s.stale && !s.poll_error) {
        const previous = new Map(state.tasks.map(t => [t.id, t]));
        for (const t of s.tasks) {
          if (!decision(t)) alerts.delete(t.id);
          else if (!decision(previous.get(t.id) || {})) alerts.set(t.id, {project:t.project, number:t.number});
        }
      }
      state = s; stateError = null;
    } catch (err) { stateError = err; }
    renderChrome(); renderSuggestions(); renderSpend(); renderModelPick();
    if (current && current.update) current.update();
  }
  async function loadControl(force) {
    if (control && !force && Date.now() - control._at < 30000) return control;
    try { control = await api("/api/control", undefined, {soft: true}); control._at = Date.now(); controlError = null; }
    catch (err) { controlError = err.status === 401 ? "Sign in as the administrator to see controls and spending."
                                 : err.status === 404 ? "The Control Centre is not configured on this host (LEDGERSLAB_CONTROL_DB)." : err.message; }
    return control;
  }

  // Profile menu: Settings and Sign out.
  (() => {
    const btn = document.getElementById("who-btn"), menu = document.getElementById("who-menu");
    if (!btn || !menu) return;
    const close = () => { menu.hidden = true; btn.setAttribute("aria-expanded", "false"); };
    btn.addEventListener("click", (e) => { e.stopPropagation(); const open = menu.hidden; menu.hidden = !open; btn.setAttribute("aria-expanded", String(open)); if (open) { const f = menu.querySelector("a, button"); if (f) f.focus({preventScroll: true}); } });
    document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target)) close(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !menu.hidden) { close(); btn.focus(); } });
    menu.querySelector("a").addEventListener("click", close);
    menu.addEventListener("focusout", (e) => { if (!menu.contains(e.relatedTarget) && e.relatedTarget !== btn) close(); });
    document.getElementById("sign-out").addEventListener("click", signOut);
  })();
  // Ends the session, by either button or by voice. If the server didn't do it, you are still signed in, so say that.
  async function signOut() {
    closeMic();
    try { await api("/logout", {}); }
    catch (err) {          // 401: it had already ended. 405: local mode, which has no session to end
      if (![401, 405].includes(err.status)) { const text = "I couldn't sign you out just now, so you're still signed in. Try again in a minute."; say("jarvis", text, {err: true}); speak(text, voiceTurn); return; }
    }
    window.location.assign("/login");
  }
  // Leaves once the words have been said, unless you said something else meanwhile.
  async function afterwards(spoken, act) {
    const turn = askTurn;
    await Promise.race([spoken, new Promise((r) => setTimeout(r, 8000))]);
    // You are starting to talk, talking, or what you said is still being read: it may be "no, wait".
    while (turn === askTurn && (holding || (live && (live.gate.loud || live.gate.speech || live.reading)))) await new Promise((r) => setTimeout(r, 50));
    if (turn === askTurn) act();
  }
  // ------------------------------------------------------------------ chrome
  function renderChrome() {
    renderRecovery();
    // Who is signed in, from the state (nothing personal is written in the page).
    const who = document.querySelector(".nav-who");
    if (who) {
      const name = state && state.operator ? (myName() || "Administrator") : null;
      who.hidden = !name;
      if (name) { $("who-name").textContent = myName() ? `${myName()} · administrator` : "Administrator"; $("who-av").textContent = name.split(/\s+/).map((x) => x[0]).join("").slice(0, 2).toUpperCase(); }
    }
    const f = $("freshness");
    f.classList.remove("live", "stale", "down");
    if (!state) { f.textContent = stateError ? "Unavailable · cannot reach Quadrahelm" : "Connecting…"; f.classList.add(stateError ? "down" : "stale"); }
    else if (stateError) { f.textContent = `Stale · connection lost, last data ${ago(state._received)}`; f.classList.add("stale"); }
    else if (state.stale) { f.textContent = `Stale · GitHub last read ${ago(state.observed_at)}`; f.classList.add("stale"); }
    else { f.textContent = `Live · updated ${ago(state.observed_at)}`; f.classList.add("live"); }
    f.title = state ? `World model observed ${stamp(state.observed_at)}. ${state.poll_error ? "Last error: " + state.poll_error + ". " : ""}Open Settings for each source.` : "No data yet";
    const sel = $("project");
    if (state && sel.options.length === 1) {
      for (const p of state.projects) {
        const o = h("option", {value: p.name, text: p.name + (p.status === "not authorised" ? " (not authorised)" : "")});
        o.disabled = p.status === "not authorised"; sel.append(o);
      }
      sel.value = project;
    }
    renderHome();
  }
  $("project").addEventListener("change", (e) => { project = e.target.value; sessionStorage.setItem("jarvis.project", project); renderChrome(); mount(); });

  // ------------------------------------------------------------------ router
  function route() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, qs] = raw.split("?");
    const parts = path.split("/").filter(Boolean).map((p) => { try { return decodeURIComponent(p); } catch (_) { return p; } });
    return {name: parts[0] || "dashboard", parts, q: new URLSearchParams(qs || "")};
  }
  function link(name, params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ""));
    const s = q.toString();
    return "#/" + name + (s ? "?" + s : "");
  }
  function setQuery(key, value) {
    const r = route(); if (value) r.q.set(key, value); else r.q.delete(key);
    const s = r.q.toString();
    history.replaceState(null, "", "#/" + r.parts.join("/") + (s ? "?" + s : ""));
  }
  const go = (hash) => { if (location.hash === hash) mount(); else location.hash = hash; };

  // Fewer places in the menu: related pages share one place, with tabs.
  const TAB_GROUPS = [
    [["deploy", "Live map"], ["map", "Agent map"]],
    [["tasks", "Tasks"], ["prs", "Pull requests"], ["qa", "QA reviews"], ["runs", "Runs"], ["journal", "Journal"], ["replay", "History and replay"]],
    [["projects", "Projects"], ["missions", "Missions"]],
    [["ledger", "Spend"], ["calls", "Single calls"], ["performance", "Performance"]],
    [["learning", "Learning"], ["memory", "Collective memory"]],
    [["settings", "Settings"], ["controls", "Controls"]],
  ];
  // Every screen, in the order next and previous go through them, with the few words All screens shows.
  const SCREENS = {"needs-you": "Needs you", merge: "Ready to merge", newtask: "New task", qa: "QA reviews", tasks: "Tasks", prs: "Pull requests", agents: "Agents", ledger: "Spend", calls: "Single calls", replay: "History and replay", deploy: "Deploy", map: "Agent map", projects: "Projects", learning: "Learning", controls: "Controls",
    performance: "Performance", memory: "Collective memory", runs: "Runs", journal: "Journal", missions: "Missions", "connect-github": "Connect GitHub", you: "What I remember about you", behind: "Behind the scenes", command: "Conversation", log: "What I did", settings: "Settings", guide: "Guide", tour: "First-visit tour", admin: "Admin"};
  const ABOUT = {"needs-you": "What is waiting for you", merge: "Checked, and yours to decide", newtask: "Give the agents a job", qa: "What QA is checking", tasks: "Every task", prs: "Changes waiting to go in", agents: "Your AI team", ledger: "What it all costs", calls: "Every paid call to a model", replay: "What happened, step by step", deploy: "Put an agent on a job", map: "Who works on what", projects: "Your repositories", learning: "Lessons it has learnt", controls: "Stop switches",
    performance: "How each AI is doing", memory: "What the agents remember", runs: "Each piece of agent work", journal: "The full written record", missions: "Describe an outcome", "connect-github": "Choose repositories", you: "Your name, and what you told me", behind: "What runs by itself", command: "Everything we've said", log: "What I did, with undo", settings: "Your choices", guide: "How it works", tour: "Five steps, said aloud", admin: "Budgets, people and switches"};
  // The order the arrows and a swipe go through them, as AJ approved it.
  const ORDER = ["needs-you", "qa", "tasks", "prs", "agents", "ledger", "calls", "replay", "deploy", "map", "projects", "learning", "controls", "behind", "performance", "memory", "runs", "journal", "missions", "connect-github", "you", "command", "log", "settings", "guide", "newtask", "merge", "tour"], Home = window.QuadrahelmHome;
  let current = null;
  let asleep = false;      // after Bye: silent, the microphone closed, until you press Talk, type or touch the globe
  function mount(focus) {
    const r = route();
    const page = PAGES[r.name] || PAGES.notfound;
    if (current && current.leave) current.leave();
    $("map-shell").classList.remove("fullscreen");
    $("map-home").append($("map-shell")); $("tools-home").append($("tools"));
    const view = $("view");
    // Home is the globe itself: the window folds back into it, still showing what it held.
    if (r.name === "dashboard") {
      $("page-title").textContent = page.title(); document.title = "Quadrahelm";
      current = null; markNav(r, page); Home.home(); renderHome(); renderConvo();
      return;
    }
    view.replaceChildren();
    view.scrollTop = 0;
    const root = h("div", {class: "page"});
    view.append(root);
    markNav(r, page);
    $("page-title").textContent = typeof page.title === "function" ? page.title(r) : page.title;
    $("page-sub").textContent = (page.subFor && page.subFor(r)) || page.sub || "";
    document.title = $("page-title").textContent + " · Quadrahelm";
    const group = TAB_GROUPS.find((g) => g.some(([n]) => n === r.name));
    if (group && !r.parts[1]) root.append(h("nav", {class: "chips tabs-row", "aria-label": "Sections"}, group.map(([n, label]) =>
      h("a", {class: "chip" + (n === r.name ? " on" : ""), href: link(n), "aria-current": n === r.name ? "page" : null, text: label}))));
    current = page.mount(root, r) || {};
    if (current.update) current.update();
    const no = ORDER.indexOf(r.name);
    $("fcount").textContent = no < 0 ? "" : `${no + 1} of ${ORDER.length}`;
    crumbs(r, page);
    Home.bring(r.name, turned); turned = 0;
    if (focus) view.focus({preventScroll: true});
  }
  function markNav(r, page) {
    document.querySelectorAll("#nav a[data-route]").forEach((a) => { if (a.dataset.route === r.name || a.dataset.route === page.nav) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  }
  // On one record, a trail back to the list it came from.
  function crumbs(r, page) {
    const box = $("crumbs"); box.hidden = !r.parts[1]; if (box.hidden) return;
    if (page.up) { const [href, name] = page.up(r); box.replaceChildren(h("a", {class: "upone", href, text: "‹ Back"}), h("a", {href, text: name}), h("i", {text: "›", "aria-hidden": "true"}), h("span", {text: $("page-title").textContent})); return; }
    const list = SCREENS[r.name] || r.name;
    box.replaceChildren(h("a", {class: "upone", href: link(r.name), text: "‹ Back"}), h("a", {href: link(r.name), text: list}), h("i", {text: "›", "aria-hidden": "true"}), h("span", {text: $("page-title").textContent === page.title ? (r.name === "tasks" ? "#" : "") + r.parts[1] : $("page-title").textContent}));
  }
  // Next and previous: the buttons, the arrow keys, a swipe, or "next screen".
  let turned = 0;
  function turn(by) {
    const at = Home.open ? ORDER.indexOf(Home.open) : -1, to = at < 0 && by < 0 ? ORDER.length - 1 : at + by;
    turned = by; go(to < 0 || to >= ORDER.length ? link("dashboard") : link(ORDER[to]));
  }
  document.querySelectorAll("[data-turn]").forEach((b) => b.addEventListener("click", () => turn(Number(b.dataset.turn))));
  Home.onTurn(turn);
  $("fclose").addEventListener("click", () => go(link("dashboard")));
  window.addEventListener("hashchange", () => mount(true));

  // a page that needs live state shows loading or error until it has it
  function needState(box) {
    if (state) return true;
    box.replaceChildren(stateError
      ? stateBox("Quadrahelm can't reach its server, so there is no data to show. " + stateError.message, "err", h("button", {class: "btn", type: "button", text: "Retry now", on: {click: refresh}}))
      : stateBox("Loading live data…"));
    return false;
  }

  // ``base`` is the page the chips are on; the chosen filter is always the ``f`` parameter.
  function filterChips(base, filters, active, counts, extra = {}) {
    return h("div", {class: "chips", role: "navigation", "aria-label": "Filters"},
      Object.entries(filters).map(([key, [label]]) =>
        h("a", {class: "chip" + (key === active ? " on" : ""), href: link(base, {...extra, f: key}), "aria-current": key === active ? "true" : null},
          label, counts ? h("em", {text: counts[key]}) : null)));
  }
  function searchBox(placeholder, value, onInput) {
    return h("input", {type: "search", class: "search", placeholder, value: value || "", "aria-label": placeholder,
                       on: {input: (e) => { setQuery("q", e.target.value.trim()); onInput(e.target.value.trim().toLowerCase()); }}});
  }
  function rowLink(tr, hash) {
    tr.classList.add("rowlink");
    tr.addEventListener("click", (e) => { if (!e.target.closest("a, button")) go(hash); });
  }

  // ------------------------------------------------------------------ shared views
  // Why model replies were unreadable or refused, from fixed runtime codes in
  // the signed journal (never model text).
  const REPLY_LABELS = {empty: "empty", truncated: "cut off", unclosed: "cut off",
    unparsable: "malformed", no_json: "no JSON", no_action: "no action"};
  const REFUSAL_LABELS = {safeguard: "protected file", protected: "protected path",
    tests_failing: "tests failing", no_changes: "no change made", missing_field: "missing field",
    bad_value: "bad value", unknown_action: "unknown action", other: "other"};
  function codeList(map, labels) {
    const totals = {};
    for (const [k, n] of Object.entries(map || {})) {
      const label = labels[k] || k;
      totals[label] = (totals[label] || 0) + n;
    }
    return Object.entries(totals).map(([label, n]) => `${n} ${label}`).join(", ");
  }
  function replyNote(x) {
    const parts = [];
    const unreadable = codeList(x.unreadable, REPLY_LABELS);
    if (unreadable) parts.push("unreadable replies: " + unreadable);
    if (x.free_retries) parts.push(`${x.free_retries} retried without using a step`);
    const refused = codeList(x.refused, REFUSAL_LABELS);
    if (refused) parts.push("refused actions: " + refused);
    return parts.join(" · ");
  }

  function describeEvent(e) {
    const who = e.agent ? agentName(peerOf(e.agent)) : "";
    const t = e.task ? ` #${e.task}` : "";
    switch (e.kind) {
      case "stage.started": return `${who} started ${e.function}${t}`;
      case "stage.passed": return `${who} passed ${e.function}${t}${e.tests_passed ? " · tests green" : ""}`;
      case "stage.rejected": return `${who} rejected${t} at ${e.function}`;
      case "stage.released": return `${who} released${t} (control)`;
      case "stage.failed": return `${who} could not finish ${e.function}${t}${e.reason ? ": " + e.reason : ""}${replyNote(e) ? " · " + replyNote(e) : ""}`;
      case "job.started": return `Run started: ${e.name}`;
      case "job.completed": return `Run ${e.conclusion || "finished"}: ${e.name}`;
      case "pr.merged": return `PR #${e.pr} merged${t}`;
      case "task.status": return `${t.trim()} ${e.from} → ${e.to}`;
      case "signal.raised": return `Noticed: ${e.text}`;
      case "runtime.audit": return `${e.actor}: ${e.action}${t}`;
      case "missions.planned": return `Mission planned: ${plural(e.tasks, "task")}`;
      case "missions.stopped": return `${plural(e.missions, "mission")} stopped`;
      case "missions.connections_synced": return `Connections refreshed: ${plural(e.installations, "installation")}`;
      default: return e.kind.startsWith("command.") ? `Quadrahelm ${e.kind.slice(8)}${t}: ${e.outcome}` : e.kind;
    }
  }
  function eventHref(e) {
    if (e.task && e.project) return taskHrefN(e.project, e.task);
    if (e.kind.startsWith("job.")) return link("runs");
    if (e.kind.startsWith("missions.")) return link("missions");
    return null;
  }
  function feedItem(e, fresh) {
    const target = eventHref(e);
    const inner = [h("time", {text: clock(e.ts), datetime: new Date(e.ts * 1000).toISOString()}), h("span", {class: "k-" + e.kind.replace(".", "-")}, target ? describeEvent(e) : ghText(describeEvent(e), repoOf(e.project)))];
    const li = h("li", {class: fresh ? "new" : "", title: new Date(e.ts * 1000).toLocaleString("en-GB") + (e.project ? " · " + e.project : "")},
      target ? h("a", {href: target}, inner) : h("span", {}, inner));
    return li;
  }
  function attentionItem(t) {
    return h("li", {}, h("a", {href: taskHref(t), class: "lvl-" + t.attention.level},
      h("b", {text: `#${t.number} ${t.title}`}), h("small", {text: `${t.project} · ${t.attention.reason}`})));
  }
  function signalItem(x) {
    const target = x.task ? (() => { const t = state.tasks.find((y) => y.id === x.task); return t ? taskHref(t) : null; })() : null;
    const repo = target ? null : repoOf(x.project);
    const body = [h("b", {}, ghText(x.text, repo)), x.evidence && x.evidence.length ? h("small", {}, ghText("Evidence: " + x.evidence.slice(0, 3).join(" · "), repo)) : null];
    // A bug of Quadrahelm's own (runtime/bugs.py): say it is fixed, or that it isn't one.
    const id = x.kind === "bug" && String(x.id || "").replace(/^bug:/, ""), mark = (status, text) => h("button", {type: "button", class: "btn", text, on: {click: (e) => { e.target.disabled = true; api("/api/jarvis/bugs/mark", {id, status}).then(() => { state.signals = state.signals.filter((y) => y !== x); mount(); }).catch((err) => { e.target.disabled = false; e.target.textContent = "Not saved: " + err.message; }); }}});
    if (id && state.operator) body.push(h("div", {class: "btn-row"}, mark("fixed", "Mark as fixed"), mark("ignored", "Not a bug")));
    return h("li", {}, target ? h("a", {href: target, class: "lvl-" + x.level}, body) : h("div", {class: "item lvl-" + x.level}, body));
  }
  function liveItem(a) {
    const c = a.current;
    return h("li", {}, h("a", {href: agentHref(a.peer)}, h("b", {text: a.label}),
      h("small", {text: `${FN[c.function] || c.function} #${c.number} · since ${ago(c.since)}${c.job ? " · run active" : ""}`})));
  }

  // ------------------------------------------------------------------ pages
  const PAGES = {};

  // ---- Dashboard
  // ---- Home: what needs you, what's running (step by step), what just happened
  const STEP_NAMES = ["Build", "Review", "Red team", "Final check", "Your merge"];
  const STAGE_STEP = {"ready": 0, "review:1": 1, "redteam": 2, "review:2": 3};
  function stepIndex(t) {
    if (t.prs.some((p) => p.state === "merged") || t.status === "merged") return 5;
    const ph = t.phase || {}; let i = STAGE_STEP[ph.stage];
    if (i == null) return t.prs.length ? 1 : 0;
    if (ph.state === "passed" || ph.state === "verified") i += 1;
    return Math.min(i, 4);
  }
  function steps(t) {
    const cur = stepIndex(t);
    return h("div", {class: "steps", "aria-label": `Step ${Math.min(cur + 1, 5)} of 5: ${STEP_NAMES[Math.min(cur, 4)]}`},
      STEP_NAMES.map((n, i) => h("span", {class: i < cur ? "done" : i === cur ? "now" : "", text: (i < cur ? "✓ " : "") + n})));
  }
  function needCard(t) {
    const pr = t.prs.find((p) => p.state === "open");
    const lvl = t.attention.level === "critical" ? "bad" : t.status === "awaiting approval" ? "good" : "warn";
    return h("article", {class: "glass need-card"},
      h("div", {class: "btn-row"}, badge(t.status === "awaiting approval" ? "Ready to merge" : "Your call", lvl), h("span", {class: "muted", text: `${t.project} · #${t.number}`})),
      h("p", {}, h("b", {text: t.title}), h("br"), h("span", {class: "muted", text: t.attention.reason})),
      h("div", {class: "btn-row"}, pr && t.status === "awaiting approval" ? h("a", {class: "btn go", href: pr.url, target: "_blank", rel: "noopener noreferrer", text: "Review on GitHub ↗"}) : null,
        h("a", {class: "btn", href: taskHref(t), text: "Open"})));
  }
  function runRow(t) {
    const v = vendorOf({peer: (t.phase || {}).peer});
    return h("a", {class: "run-row", href: taskHref(t)},
      h("div", {}, h("b", {}, h("span", {class: "mono", text: "#" + t.number + " "}), t.title),
        h("div", {class: "muted", text: `${t.project}${v ? " · " + vendorName(v) + " " + (FN[(t.phase || {}).function] || "working").toLowerCase() : ""}`})),
      steps(t), h("span", {class: "muted", text: ago((t.phase || {}).since)}));
  }
  const VERB = {"stage.started": "STARTED", "stage.passed": "PASSED", "stage.rejected": "REJECTED", "stage.failed": "FAILED", "pr.merged": "MERGED", "job.started": "RUN", "job.completed": "RUN DONE"};
  // Live activity rows as drawn: who, what they did (mono caps), the task, its
  // project, and the outcome as a tag. Other events keep their sentence.
  const DID = {build: ["BUILDING", "BUILT"], challenge: ["REVIEWING", "REVIEWED"], redteam: ["RED-TEAMING", "RED-TEAMED"], verify: ["VERIFYING", "VERIFIED"]};
  function feedRow(e) {
    const v = vendorOf({peer: peerOf(e.agent)}), target = eventHref(e);
    const verb = VERB[e.kind] || e.kind.split(".").pop().toUpperCase();
    const good = e.kind === "pr.merged" || e.kind === "stage.passed", warn = e.kind === "stage.rejected" || e.kind === "stage.failed";
    const col = good ? "var(--good)" : warn ? "var(--warn)" : "var(--indigo)";
    const did = DID[e.function];
    let inner;
    if (did && e.kind.startsWith("stage.") && v) {
      const word = e.kind === "stage.started" ? did[0] : did[1];
      const still = e.kind === "stage.started" && state && state.tasks.some((t) => t.number === e.task && (!e.project || t.project === e.project) && t.phase && t.phase.state === "working" && t.phase.peer === peerOf(e.agent) && t.phase.function === e.function);
      const out = e.kind === "stage.started" ? (still ? "LIVE" : "STARTED") : e.kind === "stage.passed" ? (e.function === "build" ? (e.tests_passed ? "TESTS GREEN" : "BUILT") : e.function === "redteam" ? "ATTACK HELD" : "PASSED")
        : e.kind === "stage.rejected" ? (e.function === "redteam" ? "BREAK FOUND" : "CHANGES ASKED") : "NOT FINISHED";
      const tg = h("span", {class: "tag", text: out}); tg.style.color = col;
      inner = [h("span", {class: "t", text: ago(e.ts)}), vav(v, 26), h("b", {text: vendorName(v)}), h("span", {class: "did", text: word}),
        e.task ? h("span", {class: "num", text: "#" + e.task}) : null, h("span", {class: "spacer muted", text: e.project || ""}), tg];
    } else {
      const tag = h("span", {class: "tag", text: verb}); tag.style.color = col;
      inner = [h("span", {class: "t", text: ago(e.ts)}), v ? vav(v, 26) : null, h("b", {text: v ? vendorName(v) : (e.actor || "")}),
        h("span", {class: "spacer muted"}, target ? describeEvent(e) : ghText(describeEvent(e), repoOf(e.project))), tag];
    }
    return e.id || target ? h("a", {class: "feed-row", href: e.id ? recordHref("event", e.id) : target}, inner) : h("div", {class: "feed-row"}, inner);
  }
  PAGES.dashboard = {title() { const hr = new Date().getHours(), name = myName(); return (hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening") + (name ? ", " + name : ""); }};
  // What each small panel round the globe says. A figure that couldn't be read is "Unknown", never a zero.
  const running = (t) => isOpen(t) && (t.phase || {}).state === "working";
  // Projects whose issues and pull requests have never been read. With none read, every count of them is unknown, not zero.
  const unreadProjects = () => state.projects.filter((p) => (!project || p.name === project) && p.status !== "not authorised" && !p.fetched_at);
  // Every pull request on GitHub, linked to a task or not. Null when any project's couldn't be counted.
  const pullTotals = () => {
    const read = state.projects.filter((p) => (!project || p.name === project) && p.fetched_at);
    return read.length && read.every((p) => p.pulls) ? {open: read.reduce((n, p) => n + p.pulls.open, 0), merged: read.flatMap((p) => p.pulls.merged)} : null;
  };
  // What part of a spend figure is a worst case for calls that never reported a cost.
  const guessed = (w) => (w && w.estimated_usd >= .005 ? `, ${usd(w.estimated_usd)} of it estimated` : "");
  const nothingRead = () => !state.projects.some((p) => (!project || p.name === project) && p.fetched_at);
  function minis() {
    const all = mentioned(), att = all.filter(needsYou), yours = pullsForYou(), stuck = all.filter(TASK_FILTERS.blocked[1]), busy = all.filter(running), open = all.filter(isOpen);
    const pulls = prs().filter((p) => p.state === "open"), totals = pullTotals(), merged = totals ? totals.merged.map(isoTs).filter((t) => t >= nowS() - 7 * 86400) : [];
    const row = (t) => ({text: `${t.number} ${t.title}`}), team = agents(), on = team.filter((a) => a.availability === "working");
    const reads = qaBoard ? qaBoard.projects.filter((v) => v.status === "connected" && !v.waiting) : [], checks = reads.flatMap((v) => v.pulls), person = checks.filter((p) => p.state === "person" || p.state === "unfinished"), now = checks.filter((p) => p.state === "reviewing"), fix = checks.filter((p) => p.state === "changes");
    const led = control && control.ledger, week = led && led.status === "connected" ? led.windows.week : null, cap = week && led.budgets.find((b) => b.window === "week" && b.scope === "overall");
    const days = Array.from({length: 7}, (_, i) => merged.filter((t) => Math.floor((nowS() - t) / 86400) === 6 - i).length), most = Math.max(1, ...days);
    const leader = [...team].sort((x, y) => y.completed - x.completed)[0], who = (a) => (vendorOf(a) ? vendorName(vendorOf(a)) : a.label), sw = control && control.control && control.control.state;
    const lessons = memory && Array.isArray(memory.lessons) ? memory.lessons : null, linked = state.projects.filter((p) => p.status !== "not authorised"), dark = unreadProjects();
    const unread = nothingRead(), count = (n) => (unread ? "Unknown" : String(n)), about = (text) => (unread ? "GitHub not read" : text);
    return [
      {page: "needs-you", name: "Needs you", big: count(att.length + yours.length), small: about(att.length + yours.length ? "waiting for your answer" : qaBoard ? "nothing waiting" : "no task waiting"), rows: [...att, ...yours].slice(0, 3).map(row), loud: att.length + yours.length ? 2 : 1},
      {page: "agents", name: "Agents", big: count(team.length), small: about(on.length ? `${on.length} working` : leader && leader.completed ? `${who(leader)} leads` : "none working"), busy: on.length > 0, loud: 1,
        rows: on.length ? on.map((a) => ({logo: LOGO[vendorOf(a)], text: `${who(a)}, ${a.current ? (FN[a.current.function] || "working").toLowerCase() + " #" + a.current.number : "working"}`})) : [...team].sort((x, y) => y.completed - x.completed).slice(0, 1).map((a) => ({logo: LOGO[vendorOf(a)], text: `${who(a)}, ${a.completed} passed`}))},
      {page: "tasks", name: "Work", big: count(open.length), small: about(`open, ${stuck.length ? stuck.length + " blocked" : busy.length ? busy.length + " running" : "none blocked"}`), rows: (stuck.length ? stuck : open).slice(0, 3).map(row), loud: 1},
      {page: "qa", name: "QA reviews", big: reads.length ? String(checks.length) : "Unknown", small: !reads.length ? "not read yet" : person.length ? `${person.length} for you to decide` : now.length ? `${now.length} being checked` : fix.length ? `${fix.length} need changes` : checks.length ? "none being checked" : "nothing to check", rows: [...person, ...now, ...fix].slice(0, 3).map((p) => ({text: `${p.number} ${(QA_STATE[p.state] || [p.state])[0].toLowerCase()}`})), loud: person.length ? 2 : 1},
      {page: "prs", name: "Pull requests", big: totals ? count(totals.open) : "Unknown", small: about(totals ? `open now, ${pulls.length} linked to a task` : "couldn’t be counted"), rows: pulls.slice(0, 4).map(row), loud: 1},
      {page: "replay", name: "History", big: totals ? count(merged.length) : "Unknown", small: about(totals ? "merged in 7 days" : "merges couldn’t be counted"), bars: unread || !totals ? null : days.map((n) => n / most), loud: 0},
      {page: "ledger", name: "Spend", big: week ? usd(week.committed_usd) : "Unknown", small: week ? `this week${cap ? ", of " + usd(cap.limit_usd) : ""}${guessed(week)}` : "no ledger here", meter: cap && cap.limit_usd > 0 ? week.committed_usd / cap.limit_usd : null, loud: cap && cap.limit_usd > 0 && week.committed_usd >= cap.limit_usd ? 2 : 0},
      {page: "projects", name: "Projects", big: String(linked.length - dark.length), small: dark.length ? `read from GitHub, ${dark.length} can’t be` : "read from GitHub", rows: linked.slice(0, 3).map((p) => ({text: p.name})), loud: 0},
      {page: "deploy", name: "Deploy", big: unread ? "Unknown" : on.length ? "Live" : "Ready", small: "who works on what", loud: 0},
      {page: "behind", name: "Behind the scenes", big: count(new Set((state.runs || []).filter((x) => ACTIVE_RUN.includes(x.status)).map((x) => x.id)).size), small: about("jobs running now"), loud: 0},
      {page: "learning", name: "Learning", big: lessons ? String(lessons.length) : "Open", small: lessons ? "lessons" : "what the agents learnt", loud: 0},
      {page: "controls", name: "Safety", big: !sw ? "Unknown" : sw.master_stop ? "Stopped" : sw.llm_stop ? "AI is off" : "Running", small: !sw ? "controls not read" : sw.master_stop ? "all agents stopped" : sw.llm_stop ? "no model may answer" : "nothing stopped", loud: sw && (sw.master_stop || sw.llm_stop) ? 3 : 0},
    ];
  }
  function renderHome() {
    if (!state) { Home.health(stateError ? "bad" : "", stateError ? "Can’t reach Quadrahelm" : "Connecting…"); return; }
    const list = minis(), stopped = list.some((m) => m.loud === 3), n = tasks().filter(needsYou).length + pullsForYou().length;
    Home.show(list);
    // Old news is said first: everything else on the screen depends on it.
    if (!stateError && nothingRead()) Home.health("bad", ((state.sources || {}).why || {}).github || "GitHub can’t be read");
    else if (stateError || state.stale) Home.health("bad", `Last updated ${ago(stateError ? state._received : state.observed_at)}`);
    else if (stopped) Home.health("bad", list.find((m) => m.loud === 3).big === "Stopped" ? "All agents are stopped" : "AI requests are off");
    else if (asleep) Home.health("", "Off. Your agents carry on");
    else if (unreadProjects().length) Home.health("warn", `${unreadProjects()[0].name} can’t be read`);
    else Home.health(n ? "warn" : "ok", n ? plural(n, "thing") + (n === 1 ? " needs you" : " need you") : "All is well");
  }
  // The panels' slower figures, read when the page opens and every few minutes after.
  async function readHome() {
    await Promise.allSettled([api("/api/jarvis/qa" + (project ? "?project=" + encodeURIComponent(project) : ""), undefined, {soft: true}).then((d) => { qaBoard = d; }), loadControl(true),
      api("/api/jarvis/memory", undefined, {soft: true}).then((d) => { if (d && d.status === "connected") memory = d; })]);
    if (current && current.update && !live) current.update();
    renderHome();
  }
  $("health").addEventListener("click", () => go(stateError || (state && (state.stale || unreadProjects().length)) ? link("settings") : link("needs-you")));
  $("leave").addEventListener("click", () => Home.focus(null));

  // ---- All screens, and the few things that apply to every one of them
  // Admin inside Quadrahelm, so you can go on talking there. It is the same page as /admin, in a frame that nothing here reaches into
  // or presses: its stop and money buttons answer only to your own click. It also works on its own, if this page doesn't.
  PAGES.admin = {title: "Admin", nav: "controls", sub: "Talk to me here as anywhere. These buttons wait for your own click.", mount(root) {
    root.classList.add("admin-page");
    const frame = h("iframe", {class: "admin-frame", src: "/admin", title: "Admin controls"});
    // Working in the frame counts as using the page. Escape does what it does here, unless Admin is asking something.
    frame.addEventListener("load", () => { const doc = frame.contentDocument; if (!doc) return;
      for (const kind of ["pointerdown", "keydown"]) doc.addEventListener(kind, noteUse, {capture: true, passive: true});
      doc.addEventListener("keydown", (e) => { if (e.key === "Escape" && !e.defaultPrevented && !doc.querySelector("dialog[open]")) document.body.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true})); }); });
    root.append(frame); return {};
  }};
  PAGES.more = {title: "All screens", sub: "Click one, or ask for it by name.", mount(root) {
    root.append($("tools"), h("div", {class: "qcards"}, ORDER.map((n) => h("a", {class: "qcard glass", href: link(n)}, h("b", {text: SCREENS[n]}), h("span", {text: ABOUT[n]}))),
      ...[[link("admin"), SCREENS.admin, ABOUT.admin], ["/tower", "Control Tower", "Engineering, read-only"]].map(([to, name, about]) => h("a", {class: "qcard glass", href: to}, h("b", {text: name}), h("span", {text: about})))));
    return {};
  }};
  // ---- What I did: this visit's changes, newest first, each with its undo; then what the agents did
  PAGES.log = {title: "Everything I did", sub: "Newest first. Say “undo that” to reverse the last step.", mount(root) {
    const mine = h("div"), theirs = h("div");
    root.append(panel("Since you opened this page", {}, mine), panel("What the agents did", {more: ["History and replay", link("replay")]}, theirs));
    return {update() {
      mine.replaceChildren(...(did.length ? [...did].reverse().map((d) => h("div", {class: "mrow"}, h("span", {}, h("b", {text: d.what}), h("small", {text: new Date(d.at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})})),
        d.was ? h("button", {type: "button", class: "btn", text: "Undo", "aria-label": "Undo: " + d.what, on: {click: () => { putBack(d); mount(); }}}) : null)) : [h("p", {class: "muted", text: "Nothing yet. When I change something for you it's listed here, with a way to undo it."})]));
      const done = events.filter((e) => (!project || !e.project || e.project === project) && VERB[e.kind]).sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, 12);
      theirs.replaceChildren(...(done.length ? done.map(feedRow) : [h("p", {class: "muted", text: "No events recorded yet."})]));
    }};
  }};

  // What it learnt by itself (runtime/learn_you.py): the switch, and each note with a way to remove it.
  const LEARNT = {building: "What you're building", improve: "What you want better in Quadrahelm", works: "How you work", talks: "How you talk", about: "About you"};
  // What you told it to do from now on: standing requests, and tasks it must not bring up.
  function told(row, tell) {
    const rules = me.rules || [], ignored = me.ignored || []; if (!rules.length && !ignored.length) return null;
    return panel("What you've told me to do", {note: plural(rules.length + ignored.length, "thing")},
      ...rules.map((x) => row(x, "I keep to this in every answer.", h("button", {type: "button", class: "btn", text: "Forget", "aria-label": "Forget: " + x, on: {click: () => tell({forget: x})}}))),
      ...ignored.map((x) => { const t = state && state.tasks.find((y) => y.number === x.number && (!x.project || y.project === x.project));
        return row(`Ignore #${x.number}${t ? " " + t.title : ""}`, "I don't bring it up. The work on it isn't changed.", h("button", {type: "button", class: "btn", text: "Bring it back", "aria-label": `Bring back #${x.number}`, on: {click: () => tell({unignore: x})}})); }));
  }
  function learnt(row, tell) {
    const notes = me.learned || [], cannot = me.cannot_learn || "";
    const body = cannot ? [h("p", {class: "muted", text: cannot})] : [
      h("label", {class: "pref"}, h("input", {type: "checkbox", class: "switch", id: "learning", checked: !!me.learning, on: {change: (e) => { e.target.blur(); tell({learning: e.target.checked}); }}}),
        h("span", {}, h("b", {text: "Learn about me as we talk"}), h("br"), h("span", {class: "muted", text: "A minute and a half after you stop talking, a model reads what you said to me and keeps a few short notes. Your words aren't kept here. Each time is one more model call. Or say “learn about me” or “stop learning about me”."}))),
      me.learn_fault ? h("div", {class: "notice warn", text: me.learn_fault}) : null,
      me.learning && !notes.length ? h("p", {class: "muted", text: "Nothing yet. Talk to me as usual, then look here."}) : null,
      !me.learning && notes.length ? h("p", {class: "muted", text: "Learning is off, so I don't use these. They stay until you remove them."}) : null];
    for (const [kind, title] of Object.entries(LEARNT)) { const some = notes.filter((n) => n.kind === kind); if (!some.length) continue;
      body.push(h("h3", {text: title}), ...some.map((n) => row(n.text, `${n.times > 1 ? `Came up ${n.times} times, last` : "Noticed"} ${stamp(n.last)}`, h("button", {type: "button", class: "btn", text: "Forget", "aria-label": "Forget: " + n.text, on: {click: () => tell({forget: n.text})}})))); }
    if (!cannot) body.push(h("p", {class: "muted", text: "While this is on, what I learn from, and every answer that uses these notes, goes only to approved companies that don't train on it, even when you've chosen “Every model”. If you pick open source models or one company by name, your question goes there as usual, without the notes."}));
    return panel("What I've learned by myself", {note: cannot ? "off" : me.learning ? "on" : "off"}, ...body.filter(Boolean));
  }

  // ---- What I remember about you: yours alone, by your sign-in
  PAGES.you = {title: "What I remember about you", subFor: () => (me && me.via === "password" ? "Shared by everyone with the administrator password" : "Only you can see this"), mount(root) {
    const row = (title, small, ...end) => h("div", {class: "mrow"}, h("span", {}, h("b", {text: title}), small ? h("small", {text: small}) : null), ...end);
    const note = h("p", {class: "muted", role: "status"}), add = h("input", {type: "text", id: "fact", maxlength: "140", placeholder: "Likes short answers", "aria-label": "Something to remember about you"});
    const tell = (asked) => tellMine(asked).then(() => mount(), (err) => { note.textContent = err.status === 422 ? err.message : meFault; });
    const all = h("button", {type: "button", class: "btn", text: "Forget everything", on: {click: () => { if (all.dataset.sure) tell({forget: "everything"}); else { all.dataset.sure = "1"; all.textContent = "Press again to forget it all"; } }}});
    if (meFault) root.append(h("div", {class: "notice warn", text: meFault}));
    if (!me) { root.append(stateBox(meFault ? "I can't show it until that works again." : "Remembering…")); return {}; }
    const tied = {google: ["Tied to your sign-in email", `${me.login}. It follows you to any device.`], github: ["Tied to your GitHub sign-in", `${me.login}. It follows you to any device.`],
      password: ["Tied to the administrator password", "Everyone who signs in with that password shares this. Sign in with Google to have your own."]}[me.via] || ["Kept on this computer", "You're running Quadrahelm locally."];
    root.append(panel(myName() || "You", {note: plural(knownOfMe().length, "thing")},
        row(myName() ? `I call you ${myName()}` : "I don't know your name yet", "Say “call me…” to change it.", h("a", {class: "btn", href: link("settings"), text: "Change"})), row(...tied),
        ...me.facts.map((f) => row(f, "", h("button", {type: "button", class: "btn", text: "Forget", "aria-label": "Forget: " + f, on: {click: () => tell({forget: f})}}))),
        h("form", {class: "mrow", on: {submit: (e) => { e.preventDefault(); if (add.value.trim()) tell({remember: add.value}); }}}, add, h("button", {type: "submit", class: "btn", text: "Remember it"})),
        h("p", {class: "muted", text: "Or say “remember that…”. It goes to the model that answers you, so it can use it. Please don't tell me passwords or card numbers."}), note,
        knownOfMe().length || (me.ignored || []).length ? h("div", {class: "btn-row"}, all) : null),
      ...[told(row, tell)].filter(Boolean), learnt(row, tell),
      panel("Other people", {}, row("Each person who signs in gets a memory of their own", "You can't read theirs, and they can't read yours."), row("What the agents learn about the code is separate", "That is shared.", h("a", {class: "btn", href: link("memory"), text: "Open"}))));
    rereadMine();
    return {update: rereadMine};
  }};

  // ---- Ready to merge: what QA has finished with, from GitHub. Merging itself stays with a person, on GitHub.
  const MERGE_WORD = {ready: ["passed, it can go in", "good"], blocked: ["not all passed or approved yet", "warn"], behind: ["needs the latest version first", "warn"], conflict: ["it conflicts with newer work", "bad"], draft: ["still a draft", ""], unknown: ["not known yet", ""]};
  const GOES = {staging: ["staging, not live", ""], live: ["the live version", "warn"], other: ["its own base branch", ""]};
  const awaiting = (d) => (d ? d.projects.flatMap((v) => v.pulls.map((p) => ({...p, project: v.project}))) : []).filter((p) => ["passed", "advisory", "person"].includes(p.state) && !p.draft)
    .sort((a, b) => (b.state === "passed") - (a.state === "passed") || (b.merge === "ready") - (a.merge === "ready"));
  // A pull request you told me to ignore, by its own number or its task's; and those that only its own number names, to say so.
  const pullAside = (p) => isAside(p) || (state ? state.tasks : []).some((t) => isAside(t) && t.project === p.project && t.prs.some((x) => x.number === p.number));
  const leftOut = () => awaiting(qaBoard).filter((p) => (!project || p.project === project) && isAside(p));
  // The ones no task card on "Needs you" already speaks for.
  const pullsForYou = () => { const said = new Set(tasks().filter(needsYou).flatMap((t) => t.prs.map((p) => t.project + "#" + p.number)));
    return awaiting(qaBoard).filter((p) => (!project || p.project === project) && !said.has(p.project + "#" + p.number) && !pullAside(p)); };
  PAGES.merge = {title: "Ready to merge", sub: "A merge can only be reversed with a new change, so I always ask first.", mount(root) {
    const body = h("div", {class: "stack"}, stateBox("Reading GitHub…")); let gone = false; root.append(body);
    const line = (name, [text, tone]) => h("div", {class: "sg-row"}, h("b", {text: name}), badge(text, tone));
    function draw() {
      const list = awaiting(qaBoard), unread = qaBoard ? qaBoard.projects.filter((v) => v.status !== "connected").map((v) => v.project) : [], unsure = qaBoard ? qaBoard.projects.flatMap((v) => v.pulls).filter((p) => p.state === "unknown" && !p.draft).length : 0;
      body.replaceChildren(...[unread.length ? h("div", {class: "notice warn", text: `Not read: ${unread.join(", ")}. Anything ready there isn’t shown.`}) : null,
        unsure ? h("div", {class: "notice warn"}, `QA’s result couldn’t be read for ${plural(unsure, "pull request")}. `, h("a", {href: link("qa"), text: "See QA reviews"})) : null,
        ...(list.length ? list.map((p) => h("section", {class: "glass panel big"}, h("header", {}, h("h2", {}, h("a", {href: recordHref("qa", p.project + "#" + p.number), text: `#${p.number} ${p.title}`})), badge(p.state === "passed" && p.merge === "ready" ? "ready for you" : "you decide", p.state === "passed" && p.merge === "ready" ? "good" : "warn")),
          h("div", {class: "sg-rows"}, line("Checks on GitHub", MERGE_WORD[p.merge] || MERGE_WORD.unknown), line("QA review", p.state === "passed" ? ["no problems found", "good"] : p.state === "advisory" ? ["passed, you confirm", "warn"] : ["QA stopped, so it’s your decision", "warn"]),
            line("Goes to", GOES[p.goes_to] || GOES.other), h("div", {class: "sg-row"}, h("b", {text: "QA cost"}), h("span", {class: "mono", text: p.cost_usd == null ? "unknown" : "$" + p.cost_usd.toFixed(2)}))),
          h("div", {class: "btn-row"}, h("a", {class: "btn go", href: p.url, target: "_blank", rel: "noopener noreferrer", text: "Review and merge on GitHub ↗"})))) : [stateBox(qaBoard && unread.length < qaBoard.projects.length ? (unsure || unread.length ? "Nothing else is waiting to be merged." : "Nothing is waiting to be merged.") : "QA’s results couldn’t be read.")])].filter(Boolean));
    }
    if (qaBoard) draw();
    readHome().then(() => { if (!gone) draw(); });
    return {leave() { gone = true; }};
  }};

  // ---- New task: say what you want, see how it will run and what jobs like it cost, then confirm
  const middle = (l) => { const x = [...l].sort((a, b) => a - b), n = x.length; return n % 2 ? x[(n - 1) / 2] : (x[n / 2 - 1] + x[n / 2]) / 2; };
  function pastJobs() {
    const took = (state ? state.tasks : []).filter((t) => t.status === "merged").map((t) => { const at = t.journal.map((x) => x.ts).filter(Boolean); const end = t.prs.map((p) => isoTs(p.merged)).filter(Boolean); return at.length && end.length ? (Math.max(...end) - Math.min(...at)) / 60 : 0; }).filter((m) => m > 0);
    const led = control && control.ledger && control.ledger.status === "connected" ? control.ledger.tasks : null, n = led ? led.completed_or_merge_ready : 0;
    return {minutes: took.length >= 5 ? middle(took) : null, usd: n >= 5 ? led.cost_per_completed_task_usd : null};
  }
  PAGES.newtask = {title: "New task", sub: "Ledger’s Lab", mount(root) {
    const what = h("textarea", {id: "task-what", maxlength: "600", rows: "3", placeholder: "Make the sign-in page load faster"}), cap = h("input", {id: "task-cap", type: "number", min: "1", max: "1000", step: "1", inputmode: "decimal", placeholder: "none"});
    const note = h("p", {class: "muted", role: "status"}), cost = h("b", {class: "mono"}), time = h("b", {class: "mono"}), why = h("p", {class: "muted"});
    const step = (a, b, c, on) => h("div", {class: on ? "on" : ""}, h("span", {text: a}), h("b", {text: b}), h("small", {text: c}));
    const box = (name, el) => h("div", {class: "stat-box"}, h("span", {text: name}), el);
    root.append(h("form", {class: "glass panel big", on: {submit: (e) => { e.preventDefault(); const t = what.value.trim().replace(/\s+/g, " ").replace(/[.\s]+$/, ""); if (t.length < 8) { note.textContent = "Say what you’d like in a sentence."; what.focus(); return; }
        note.textContent = ""; ask(`create a task: ${t}${Number(cap.value) > 0 ? ` with a limit of $${Number(cap.value)}` : ""}`); }}},
      h("label", {class: "nt-label", for: "task-what", text: "What would you like built?"}), what,
      h("div", {class: "sg-flow"}, step("Build", "1", "AI", true), step("Review", "2", "other AIs"), step("Tests", "✓", "must pass"), step("Staging", "→", "live is your yes")),
      h("div", {class: "stat-row two"}, box("About", cost), box("Takes about", time), h("label", {class: "stat-box"}, h("span", {text: "Limit, in $"}), cap)), why, note,
      h("div", {class: "btn-row"}, h("button", {class: "btn go", type: "submit", text: "Set it up"}))));
    const update = () => { const past = pastJobs(); cost.textContent = past.usd == null ? "unknown" : usd(past.usd); time.textContent = past.minutes == null ? "unknown" : past.minutes < 90 ? Math.round(past.minutes) + " min" : (past.minutes / 60).toFixed(1) + " h";
      why.textContent = (past.usd == null || past.minutes == null ? "Unknown means there aren’t at least five finished jobs to judge from yet. " : "From finished jobs here, not only ones like it. ") + "Without a limit, a task gets $5, $15 or $40 by its size.";
      const off = writesNote() || (canWrite() ? "" : "New tasks can’t be created from here."); if (off) note.textContent = off; };
    loadControl().then(update);
    return {update};
  }};

  // ---- Behind the scenes: what runs by itself, and the parts inside every task
  const JOBS = [["", "Watchdog alerts", "Tells you when the agents stop or stall.", "On where it is set up"], ["self-improve", "Weekly self-improvement", "Agents study their own results and propose changes.", "Off unless switched on"], ["elastic", "Bigger agent teams", "More agents share one task when it needs them.", "Off unless switched on"],
    ["", "Two AIs compete", "Two companies build the same task and the better one goes forward.", "For tasks you label"], ["bench", "Benchmark tests", "Measure whether a change made the agents better.", "Runs when asked"], ["preflight", "Settings check", "A free check before any paid work.", "Before paid work"],
    ["", "Spend and waste report", "Shows where money went and what was redone.", "Report"], ["ledgerslab", "Picking up tasks", "Builds, reviews and tests each ready task with different AIs.", "Every hour, and when a task is ready"], ["missions", "Your other repositories", "Moves approved missions forward. It never merges.", "Every hour"]];
  const PARTS = {scout: ["A free look first", "Reads the task before any money is spent, and flags what is unclear."], router: ["Choosing the model", "Picks the builder from measured results, not by turn."], redteam: ["Red team", "Tries to break each change after the review and before the final check."], compete: ["Two builds compared", "Two AI companies build the same task, and the better one goes forward."], evidence: ["What is proven", "Shows what a task’s signed records actually prove, and nothing more."], context: ["Shared task context", "Saves a signed picture of the project, so agents don’t lose their place."], elastic: ["Splitting big tasks", "Breaks a large task into parts and sizes the team to fit."], workforce: ["Calling in help", "Adds another agent when a team is stuck."], bench: ["Exam before changes", "Every change to models or prompts must pass a fixed set of tasks first."], rsi: ["Judging a new version", "Tests a proposed agent version against the current one before a person decides."], repo_profile: ["Learning a new repository", "Reads a newly connected repository to understand how it is built."], worker: ["Long jobs", "Keeps work going when a job would run out of time."]};
  PAGES.behind = {title: "Behind the scenes", sub: "What runs quietly in the background. I can’t see from here which are switched on for you.", mount(root) {
    const jobs = h("div", {class: "card-grid bh"});
    root.append(jobs, h("p", {class: "muted"}, "I read only the latest runs, so an older one shows as not seen. ", h("a", {href: link("runs"), text: "All the runs I can see"})),
      panel("Inside every task", {note: `${Object.keys(PARTS).length} parts`}, h("div", {class: "drows"}, Object.entries(PARTS).map(([k, [name, text]]) => drillRow(recordHref("part", k), name, text)))));
    return {update() {
      const seen = state ? state.runs || [] : [];
      jobs.replaceChildren(...JOBS.map(([flow, name, text, often]) => { const last = flow && seen.filter((x) => x.workflow === flow).sort((a, b) => (b.started || 0) - (a.started || 0))[0], word = last && (last.conclusion || last.status || "unknown").replace(/_/g, " ");
        return h(last ? "a" : "article", {class: "glass stat", href: last ? recordHref("run", last.id) : null}, h("h3", {text: name}), h("p", {text}), badge(often, "live"), !flow ? null : badge(last ? `${word}${last.started ? ", " + ago(last.started) : ""}` : "no recent run seen", !last ? "" : word === "success" ? "good" : word === "failure" ? "bad" : ACTIVE_RUN.includes(last.status) ? "live" : "")); }));
    }};
  }};

  // ---- Single calls: the level below any spending figure
  PAGES.calls = {title: "Single calls", nav: "ledger", sub: "Every model call behind the figures", mount(root, r) {
    const w = ["hour", "day", "week", "month"].includes(r.q.get("w")) ? r.q.get("w") : "week", who = r.q.get("project") || "", model = r.q.get("model") || "", body = h("div", {class: "stack"}, stateBox("Reading the ledger…")); let gone = false;
    root.append(h("div", {class: "chips"}, [["hour", "This hour"], ["day", "Today"], ["week", "This week"], ["month", "This month"]].map(([k, text]) => h("a", {class: "chip" + (k === w ? " on" : ""), href: link("calls", {w: k, project: who, model}), text})), who || model ? h("a", {class: "chip", href: link("calls", {w}), text: `${who || model} ✕`, "aria-label": `Showing only ${who || model}. Show all`}) : null), body);
    api(`/api/control/calls?window=${w}&project=${encodeURIComponent(who)}&model=${encodeURIComponent(model)}`, undefined, {soft: true}).then((d) => {
      if (gone) return; for (const c of d.calls) seenCalls.set(String(c.id), c);
      body.replaceChildren(d.status !== "connected" ? stateBox("Unknown: this host has not received the spending ledger, so there are no calls to show.") : !d.calls.length ? stateBox("No calls in this time.") :
        panel(plural(d.total, "call"), {note: d.total > d.calls.length ? `the latest ${d.calls.length}` : "newest first"}, h("div", {class: "drows"}, d.calls.map((c) => drillRow(recordHref("call", c.id), `${callWho(c)}${c.function ? ", " + (FN[c.function] || c.function).toLowerCase() : ""}`, `${c.task || "no task recorded"} · ${stamp(c.ts)}`, callCost(c))))));
    }).catch((err) => { if (!gone) body.replaceChildren(stateBox(err.status === 401 ? "Sign in as the administrator to see spending." : "The calls couldn’t be read: " + err.message)); });
    return {leave() { gone = true; }};
  }};
  const seenCalls = new Map(), callWho = (c) => { const v = vendorOf({vendor: String(c.model).split("/")[c.model.split("/").length > 2 ? 1 : 0]}); return v ? vendorName(v) : c.model; };
  const callCost = (c) => c.status === "released" ? "nothing, it didn’t run" : c.status === "reserved" ? `up to $${(c.reserved_usd || 0).toFixed(2)}` : c.actual_usd != null ? (c.estimated ? "about " : "") + "$" + c.actual_usd.toFixed(c.actual_usd < .1 ? 4 : 2) : "unknown";

  // ---- One record: the last level. What it says in words, what it belongs to, and the record itself, unchanged
  const recordHref = (kind, id) => `#/record/${kind}/${encodeURIComponent(id)}`, journalKey = (x) => `${x.project}#${x.number}@${x.ts}@${x.peer}`;
  const drillRow = (href, title, text, tag) => h("a", {class: "drow", href}, h("span", {}, h("b", {text: title}), text ? h("small", {text}) : null), tag ? (tag instanceof Node ? tag : h("em", {text: tag})) : null, h("i", {text: "›", "aria-hidden": "true"}));
  const taskRow = (name, n) => { const t = state && state.tasks.find((x) => x.number === n && (!name || x.project === name)); return n ? drillRow(taskHrefN(name || "Ledger’s Lab", n), t ? `#${n} ${t.title}` : `Task #${n}`, "The task it belongs to") : null; };
  const eventsFor = (fit) => events.filter(fit).sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, 12).map((e) => drillRow(recordHref("event", e.id), describeEvent(e), stamp(e.ts)));
  const RECORDS = {
    event: {list: "replay", find: (id) => events.find((e) => String(e.id) === id), title: (e) => describeEvent(e), facts: (e) => [["When", stamp(e.ts)], ["Project", e.project || "not recorded"], ["Agent", e.agent ? agentName(peerOf(e.agent)) : "none"], ["Stage", e.function || "none"], ["Tests", e.tests_passed === true ? "passed" : e.tests_passed === false ? "failed" : "not reported"]], rows: (e) => [taskRow(e.project, e.task), e.pr ? drillRow(recordHref("pr", `pr:${e.project}#${e.pr}`), `Pull request #${e.pr}`, "The change it is about") : null], url: (e) => e.url},
    pr: {list: "prs", find: (id) => state.prs.find((p) => p.id === id), title: (p) => `#${p.number} ${p.title}`, facts: (p) => [["State", p.state + (p.draft ? ", draft" : "")], ["Project", p.project], ["Branch", p.branch || "unknown"], ["Merged", p.merged ? stamp(isoTs(p.merged)) : "not merged"], ["Version", p.head || "unknown"]], rows: (p) => { const t = state.tasks.find((x) => x.project === p.project && x.prs.some((y) => y.number === p.number)), q = qaRow(p.project + "#" + p.number); return [t ? taskRow(t.project, t.number) : null, q ? drillRow(recordHref("qa", p.project + "#" + p.number), "QA review", (QA_STATE[q.state] || QA_STATE.unknown)[0]) : null, ...eventsFor((e) => e.pr === p.number && (!e.project || e.project === p.project))]; }, url: (p) => p.url},
    qa: {list: "qa", find: (id) => qaRow(id), title: (p) => `QA review of #${p.number}`, facts: (p) => [["Change", p.title], ["Result", (QA_STATE[p.state] || QA_STATE.unknown)[0]], ["Problems", p.findings ? `${p.findings.blocking} blocking, ${p.findings.other} other` : "not recorded"], ["Reviewed by", p.vendor ? vendorName(vendorOf({vendor: p.vendor}) || p.vendor) : "nobody yet"], ["Model", p.model || "not recorded"], ["Rounds", p.rounds], ["Cost", p.cost_usd == null ? "unknown" : "$" + p.cost_usd.toFixed(2)], ["When", p.reviewed_at ? stamp(p.reviewed_at) : "not yet"]], rows: (p) => [state.prs.some((x) => x.id === `pr:${p.project}#${p.number}`) ? drillRow(recordHref("pr", `pr:${p.project}#${p.number}`), `#${p.number} ${p.title}`, "The change it reviewed") : null], note: "The findings themselves stay on GitHub, because a repository can be private.", url: (p) => p.url},
    qarun: {list: "qa", need: qaReadRun, find: (id) => qaRunOf(id), title: (x) => `QA run ${x.run_id}`, facts: qaRunFacts, live: (x) => qaPulse(x, nowS(), qaRead()).key + since(x.received, nowS()) + qaStepsOf(x.run_id).length + qaWhole.has(x.run_id),
      more: (x) => (x.lanes.length ? panel("Pull requests in this run", {}, ...qaLanes(x, 1000)) : null), rows: (x) => qaStepsOf(x.run_id).map(qaEventRow), behind: "What it did, newest first", warn: (x) => qaPulse(x, nowS(), qaRead()).note,
      note: "Only what the run said about its own progress. Its signed results are on GitHub.", partial: (x) => (!qaWhole.has(x.run_id) ? "Only its latest steps could be read." : qaWhole.get(x.run_id).truncated ? "Only its latest 1,000 steps are shown." : null)},
    run: {list: "runs", find: (id) => state.runs.find((x) => String(x.id) === id), title: (x) => x.name, facts: (x) => [["Result", (x.conclusion || x.status || "unknown").replace(/_/g, " ")], ["Workflow", x.workflow], ["Project", x.project], ["Started by", x.event || "not recorded"], ["Started", x.started ? stamp(x.started) : "unknown"], ["Finished", x.completed ? stamp(x.completed) : "not yet"]], rows: (x) => [x.issue ? taskRow(x.project, x.issue) : null], url: (x) => x.url},
    journal: {list: "journal", find: (id) => journal().find((x) => journalKey(x) === id), title: (x) => `${agentName(x.peer)} ${x.action} ${x.function}`, facts: (x) => [["When", stamp(x.ts)], ["Attempt", x.attempt || 1], ["Tests", x.tests_passed === true ? "passed" : x.tests_passed === false ? "failed" : "not reported"], ["Signature", x.verified ? "verified" : "not checked here"], ["Why", x.reason || "not recorded"]], rows: (x) => [taskRow(x.project, x.number), drillRow(agentHref(x.peer), agentName(x.peer), "The agent that did it")], text: (x) => x.findings, url: (x) => { const t = state.tasks.find((y) => y.project === x.project && y.number === x.number); return t && t.url; }},
    lesson: {list: "memory", need: () => (memory && memory.lessons ? null : api("/api/jarvis/memory").then((d) => { memory = d; })), find: (id) => memory && (memory.lessons || [])[Number(id)], title: () => "Lesson", facts: (l) => [["Lesson", l.text], ["Status", l.status === "validated" ? "confirmed" : "waiting for a trusted person to confirm it"], ["Confidence", Math.round((l.confidence || 0) * 100) + "%"], ["Files", l.applies_to.join(", ") || "any"]], rows: (l) => [taskRow("Ledger’s Lab", l.evidence.issue), l.evidence.pr ? drillRow(recordHref("pr", `pr:Ledger’s Lab#${l.evidence.pr}`), `Pull request #${l.evidence.pr}`, "The change that taught it") : null], url: (l) => memory.repository && l.evidence.pr ? `https://github.com/${memory.repository}/pull/${l.evidence.pr}` : null},
    call: {list: "calls", need: (id) => (seenCalls.has(id) ? null : api("/api/control/calls?window=month", undefined, {soft: true}).then((d) => { for (const c of d.calls) seenCalls.set(String(c.id), c); })), find: (id) => seenCalls.get(id), title: (c) => `One call to ${callWho(c)}`, facts: (c) => [["Cost", callCost(c)], ["When", stamp(c.ts)], ["Model", c.model], ["For", c.function ? FN[c.function] || c.function : "not recorded"], ["Agent", c.agent || "not recorded"], ["Words in", c.input_tokens == null ? "not reported" : c.input_tokens.toLocaleString("en-GB") + " tokens"], ["Words out", c.output_tokens == null ? "not reported" : c.output_tokens.toLocaleString("en-GB") + " tokens"], ["Took", c.seconds == null ? "not recorded" : c.seconds.toFixed(1) + " s"]], rows: (c) => { const n = Number((String(c.task || "").split("#")[1])); const p = state.projects.find((x) => x.repository && String(c.task || "").toLowerCase().startsWith(x.repository.toLowerCase() + "#")); return [p && n ? taskRow(p.name, n) : null]; }, note: "What was asked and answered is not kept."},
    part: {list: "behind", find: (id) => (Object.hasOwn(PARTS, id) ? {id, name: PARTS[id][0], text: PARTS[id][1]} : null), title: (x) => x.name, facts: (x) => [["What it does", x.text], ["Its code", `runtime/${x.id}.py`]], rows: () => [], url: (x) => `https://github.com/LedgersLabAI/ledgerslab/blob/main/runtime/${x.id}.py`, bare: true},
  };
  const qaRow = (id) => { for (const v of qaBoard ? qaBoard.projects : []) for (const p of v.pulls) if (`${v.project}#${p.number}` === id) return {...p, project: v.project}; return null; };
  PAGES.record = {title: (r) => { const k = RECORDS[r.parts[1]], x = k && state && k.find(r.parts[2] || ""); return x ? k.title(x) : "Record"; }, sub: "The original record, down to the source",
    up: (r) => { const list = (RECORDS[r.parts[1]] || {}).list || "log"; return [link(list), (list === "calls" ? "Single calls" : SCREENS[list]) || list]; },
    mount(root, r) {
      const k = RECORDS[r.parts[1]], id = r.parts[2] || "", body = h("div", {class: "stack"}); let gone = false, drawn = "", tried = !k || !k.need; root.append(body);
      function draw() {
        if (gone || !needState(body)) return;
        const x = k && k.find(id); if (!x) { drawn = ""; body.replaceChildren(stateBox(tried ? "This record is older than what I keep to hand, or it has gone. The list it came from has a link to GitHub." : "Reading the record…")); return; }
        const raw = JSON.stringify(x, null, 2), seen = raw + tried + (k.live ? k.live(x) : ""), warn = k.warn && k.warn(x); if (seen === drawn) return; drawn = seen;
        $("page-title").textContent = k.title(x); crumbs(r, PAGES.record);
        const rows = k.rows(x).filter(Boolean), words = k.text && k.text(x), url = k.url && k.url(x);
        body.replaceChildren(...[h("section", {class: "glass panel stack"}, warn ? h("div", {class: "notice", text: warn}) : null, dl(k.facts(x))), k.more && k.more(x), tried && k.partial && k.partial(x) ? h("div", {class: "notice", text: k.partial(x)}) : null, rows.length ? panel(k.behind || "Behind it", {}, h("div", {class: "drows"}, rows)) : null, words ? panel("What the reviewer wrote", {note: "untrusted text"}, h("pre", {class: "findings", text: words})) : null,
          k.bare ? h("a", {class: "btn", href: url, target: "_blank", rel: "noopener noreferrer", text: "Read its code on GitHub ↗"}) : panel("Original record", {note: "the last level"}, h("pre", {class: "raw", text: raw}), k.note ? h("p", {class: "muted", text: k.note}) : null, url && /^https:\/\/github\.com\//.test(url) ? h("a", {class: "btn", href: url, target: "_blank", rel: "noopener noreferrer", text: "Open the original on GitHub ↗"}) : null)].filter(Boolean));
      }
      if (!tried) Promise.resolve(k.need(id)).catch(() => {}).then(() => { tried = true; draw(); });
      if (r.parts[1] === "qa" && !qaBoard) { tried = false; readHome().then(() => { tried = true; draw(); }); }
      return {update: draw, leave() { gone = true; }};
    }};

  // ---- Deploy: the live map. Agents float beside their work; drag or tap
  // one onto a task or pull request to send it there (Quadrahelm asks you to
  // confirm). A model can't be sent to review its own work.
  const FIT = (v) => { const a = agents().filter((x) => vendorOf(x) === v); const p = a.reduce((s, x) => s + (x.completed || 0), 0), r = a.reduce((s, x) => s + (x.rejected || 0), 0); return p + r >= 5 ? Math.round(100 * p / (p + r)) : null; };
  function builtBy(t) { const b = (t.journal || []).find((r) => r.stage === "ready" && r.action === "start"); return b ? vendorOf({peer: b.peer}) : null; }
  PAGES.deploy = {
    title: "Deploy",
    mount(root) {
      const box = h("div", {class: "lmap", "aria-label": "Live map of agents and work"});
      const nodes = h("div"), ags = h("div"), beam = h("div", {class: "lbeam", hidden: true}), bar = h("div", {class: "lbar", role: "region", "aria-label": "Quadrahelm suggests"});
      const est = h("div", {class: "lest", role: "tooltip", hidden: true});
      box.append(h("div", {class: "core", "aria-hidden": "true"}), nodes, ags, beam, bar);
      const mine = h("div", {class: "dep-agents"}), waiting = h("div", {class: "drows"}), free = h("span", {class: "muted"});
      root.append(h("section", {class: "glass panel"}, h("header", {}, h("h2", {text: "Your agents"}), free), mine), panel("Work they could pick up", {note: "say who should take it"}, waiting), box); document.body.append(est);
      function lists() {
        const tm = team(), list = work(), busy = tm.filter((x) => x.busy).length;
        free.textContent = !tm.length ? "none seen yet" : busy ? `${busy} working, ${tm.length - busy} free` : tm.length === 1 ? "free" : `all ${tm.length} are free`;
        mine.replaceChildren(...tm.map((x) => h("a", {class: "dep-agent", href: x.busy ? agentHref(x.busy.peer) : link("agents")}, vav(x.v, 34), h("b", {text: vendorName(x.v)}), h("small", {text: x.busy ? `${FN[x.busy.current.function] || "Working"} #${x.busy.current.number}` : "Free"}))));
        const idle = list.filter((t) => !t.job && (t.phase || {}).state !== "working" && !t.prs.some((p) => p.state === "open"));
        waiting.replaceChildren(...(idle.length ? idle.map((t) => drillRow(taskHref(t), t.title, `Task ${t.number} · ${t.project}`, badge(needsYou(t) ? "needs you" : "waiting", needsYou(t) ? "warn" : "live"))) : [h("p", {class: "muted", text: "Nothing is waiting for an agent."})]));
      }
      let picked = null, drag = null, dragged = false, declined = false, layout = {};
      const W = () => box.clientWidth, H = () => box.clientHeight;
      // Only real agent work (labelled agent-task): settings issues such as Missions never appear.
      const work = () => tasks().filter((t) => isOpen(t) && t.agent_task).sort((a, b) => (needsYou(b) - needsYou(a)) || (((b.phase || {}).since || 0) - ((a.phase || {}).since || 0))).slice(0, 8);
      const ring = [[.62, .16], [.22, .22], [.78, .46], [.14, .52], [.64, .7], [.36, .74], [.86, .2], [.5, .86]];
      const team = () => Object.keys(VENDOR).map((v) => { const a = agents().filter((x) => vendorOf(x) === v); const busy = a.find((x) => x.availability === "working" && x.current);
        return {v, busy, at: busy ? (tasks().find((t) => t.number === busy.current.number && t.project === busy.current.project) || null) : null}; }).filter((x) => agents().some((a) => vendorOf(a) === x.v));
      const blocked = (t, v) => !t || !v ? null
        : t.project !== "Ledger’s Lab" ? "Agents can be sent to Ledger’s Lab work only, for now"
        : t.prs.length && builtBy(t) === v ? `${vendorName(v)} built this, so it can’t review it` : null;
      // The task's own number, and its pull request's when it has one (they differ).
      // The open pull request, else the newest one: the list order is GitHub's, not by age.
      const label = (t) => { const byNew = t.prs.slice().sort((a, b) => b.number - a.number);
        const pr = byNew.find((p) => p.state === "open") || byNew[0];
        return "TASK #" + t.number + (pr ? " · PR #" + pr.number : ""); };
      function send(v, t) {
        const why = blocked(t, v);
        if (why) { say("jarvis", why + ". A different model has to check it."); return; }
        picked = null; draw();
        ask(`send ${vendorName(v)} to #${t.number}`);
      }
      function suggestion(list, tm) {
        const free = tm.filter((x) => !x.busy);
        if (!free.length) return null;
        // Only work nobody has started: a task with an open pull request, one being worked
        // on, or one waiting for a person is already in hand, so sending an agent restarts it.
        const t = list.find((x) => !x.labels.some((l) => l.startsWith("agent:") || l.startsWith("reviewer:"))
          && x.project === "Ledger’s Lab" && !x.prs.some((p) => p.state === "open")
          && !x.job && !x.journal?.length && (x.phase || {}).state !== "working" && !needsYou(x));
        if (!t) return null;
        // Suggest only on evidence: an agent with a measured record.
        const best = free.filter((x) => !blocked(t, x.v) && FIT(x.v) != null).sort((a, b) => FIT(b.v) - FIT(a.v))[0];
        return best ? {v: best.v, t} : null;
      }
      let drawn = "";
      function refocus(sel) { if (sel) { const el = box.querySelector(sel); if (el) el.focus({preventScroll: true}); } }
      function draw(force) {
        const was = document.activeElement && box.contains(document.activeElement) ? (document.activeElement.dataset.v ? `[data-v="${document.activeElement.dataset.v}"]` : document.activeElement.dataset.id ? `[data-id="${CSS.escape(document.activeElement.dataset.id)}"]` : null) : null;
        drawNow(force); refocus(was);
      }
      function drawNow(force) {
        if (!needState(nodes)) return;
        const list = work(), tm = team();
        // Redraw only when something changed, so nothing jumps under your pointer.
        const sig = JSON.stringify([list.map((t) => [t.id, t.prs.map((p) => [p.number, p.state]), t.labels, (t.phase || {}).state, needsYou(t)]), tm.map((a) => [a.v, a.at && a.at.id]), picked, declined, W(), H()]);
        if (sig === drawn && force !== true) return;
        drawn = sig;
        layout = {};
        if (!list.length) { nodes.replaceChildren(h("p", {class: "lmap-empty", text: "No agent work is ready. An issue appears here once it is labelled agent-task."})); }
        else nodes.replaceChildren(...list.map((t, i) => {
          const [fx, fy] = ring[i % ring.length], x = fx * W(), y = fy * H(); layout[t.id] = [x, y];
          const why = blocked(t, picked), hot = picked && !why;
          const b = h("button", {type: "button", class: `lnode ${t.prs.length ? "pr" : ""} ${hot ? "hot" : ""} ${why ? "no" : ""}`, "aria-label": `${label(t)}, ${t.title}`, dataset: {id: t.id}},
            h("span", {class: "k", text: label(t)}), h("span", {class: "t", text: t.title}), h("span", {class: "p", text: t.project}), h("span", {class: "why", text: why || ""}));
          b.style.left = x - 98 + "px"; b.style.top = y - 40 + "px"; b.style.animationDelay = -i * 1.1 + "s";
          b.addEventListener("click", () => { if (dragged) return; if (picked) send(picked, t); else go(taskHref(t)); });
          b.addEventListener("pointerenter", (e) => showEst(t, e)); b.addEventListener("pointerleave", () => { est.hidden = true; });
          return b;
        }));
        ags.replaceChildren(...tm.map((a, i) => {
          const free = [[.42, .4], [.58, .58], [.4, .62], [.6, .36]][i % 4];
          const pos = a.at && layout[a.at.id] ? [layout[a.at.id][0] - 130, layout[a.at.id][1] - 14] : [W() * free[0] - (free[0] < .5 ? 90 : -90), H() * free[1]];
          const b = h("button", {type: "button", class: "lagent", "aria-pressed": picked === a.v ? "true" : "false", "aria-label": `${vendorName(a.v)}, ${a.busy ? "working on #" + a.busy.current.number : "free"}. Drag or tap to send it to work.`, dataset: {v: a.v}},
            LOGO[a.v] ? h("span", {class: "o logo"}, h("img", {src: LOGO[a.v], alt: ""})) : h("span", {class: "o", text: vendorName(a.v)[0]}),
            h("span", {class: "n", text: vendorName(a.v)}), h("span", {class: "s", text: a.busy ? `${FN[a.busy.current.function] || "Working"} #${a.busy.current.number}` : "Free"}));
          b.style.setProperty("--c", vendorColour(a.v)); b.style.left = pos[0] + "px"; b.style.top = pos[1] + "px";
          b.addEventListener("click", () => { if (dragged) return; picked = picked === a.v ? null : a.v; draw(); });
          b.addEventListener("pointerdown", (e) => { drag = {el: b, v: a.v, sx: e.clientX, sy: e.clientY, ox: pos[0], oy: pos[1]}; dragged = false; b.setPointerCapture(e.pointerId); });
          return b;
        }));
        const sug = !declined && suggestion(list, tm);
        if (picked) bar.replaceChildren(h("div", {class: "say"}, h("b", {text: "Quadrahelm"}), `Tap a task or pull request for ${vendorName(picked)}, or drop it there. Anything it can’t take is greyed out with the reason.`), h("button", {class: "btn", type: "button", text: "Cancel", on: {click: () => { picked = null; draw(); }}}));
        else if (sug) bar.replaceChildren(h("div", {class: "say"}, h("b", {text: "Quadrahelm SUGGESTS"}), `${vendorName(sug.v)} is free and has the best record for #${sug.t.number} ${sug.t.title}: ${FIT(sug.v)}% of its work passes review first time. Shall I send it?`),
          h("button", {class: "primary", type: "button", text: `Yes, send ${vendorName(sug.v)}`, on: {click: () => send(sug.v, sug.t)}}), h("button", {class: "btn", type: "button", text: "I’ll choose", on: {click: () => { declined = true; draw(); }}}));
        else bar.replaceChildren(h("div", {class: "say"}, h("b", {text: "Quadrahelm"}), list.length ? "Drag an agent onto any task or pull request to change what it works on. I’ll suggest a move when one comes free." : "There’s no open work right now."));
      }
      function showEst(t, e) {
        // Only measured figures: the stages run and each agent's record.
        // The ledger does not yet record spend per task, so none is shown,
        // and no cost or time is guessed.
        const rated = team().filter((x) => !blocked(t, x.v) && FIT(x.v) != null).sort((a, b) => FIT(b.v) - FIT(a.v))[0];
        est.replaceChildren(h("b", {class: "muted", text: "#" + t.number + " · " + (t.phase && t.phase.stage ? t.phase.stage : "not started")}),
          h("div", {class: "f"}, h("div", {}, h("span", {text: t.journal ? String(t.journal.filter((r) => r.action === "start").length) : "0"}), "stages run")),
          rated ? h("div", {}, "Best record: ", h("b", {text: vendorName(rated.v)}), `, ${FIT(rated.v)}% pass review first time`) : h("div", {class: "muted", text: "Not enough history yet to say which agent fits best."}));
        est.hidden = false; est.style.left = Math.min(e.clientX + 18, innerWidth - 246) + "px"; est.style.top = Math.min(e.clientY + 18, innerHeight - 140) + "px";
      }
      const move = (e) => {
        if (!drag) return;
        const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
        if (!dragged && Math.hypot(dx, dy) < 6) return;
        if (!dragged) { dragged = true; picked = drag.v; draw(); drag.el = ags.querySelector(`[data-v="${drag.v}"]`); if (!drag.el) { cancel(); return; } }
        drag.el.classList.add("dragging"); drag.el.style.left = drag.ox + dx + "px"; drag.el.style.top = drag.oy + dy + "px";
        const x1 = drag.ox, y1 = drag.oy + 27, x2 = drag.ox + dx, y2 = drag.oy + dy + 27;
        beam.hidden = false; beam.style.left = x1 + "px"; beam.style.top = y1 + "px"; beam.style.width = Math.hypot(x2 - x1, y2 - y1) + "px"; beam.style.transform = `rotate(${Math.atan2(y2 - y1, x2 - x1)}rad)`;
      };
      const up = (e) => {
        if (!drag) return; beam.hidden = true;
        if (dragged) {
          drag.el.style.visibility = "hidden"; const under = document.elementFromPoint(e.clientX, e.clientY); drag.el.style.visibility = "";
          const nd = under && under.closest(".lnode"), t = nd && tasks().find((x) => x.id === nd.dataset.id);
          if (t) send(drag.v, t); else { picked = null; draw(); }
          setTimeout(() => { dragged = false; }, 0);
        }
        drag = null;
      };
      // Listen on the window: the dragged element may be redrawn mid-drag.
      const cancel = () => { if (drag) { drag = null; dragged = false; beam.hidden = true; picked = null; draw(true); } };
      window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", cancel);
      const onKey = (e) => { if (e.key === "Escape" && picked) { picked = null; draw(); } };
      window.addEventListener("keydown", onKey);
      const onResize = () => draw(); window.addEventListener("resize", onResize);
      return {update() { if (state) lists(); draw(); }, leave() { window.removeEventListener("resize", onResize); window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", cancel); window.removeEventListener("keydown", onKey); est.remove(); }};
    },
  };


  function renderKpis(box) {
    const ts = tasks(), j = journal(), rs = runs();
    const ag = agents();
    const led = control && control.ledger;
    const week = led && led.status === "connected" ? led.windows.week : null;
    const items = [
      [ag.filter((a) => a.availability === "working").length, `of ${ag.length} agents working`, "Open active agent sessions", link("agents", {f: "working"}), "live"],
      [ts.filter(TASK_FILTERS["in-flight"][1]).length, "stages in flight", "Tasks with a stage running", link("tasks", {f: "in-flight"}), "live"],
      [ts.filter(isOpen).length, "open tasks", "Not merged or closed", link("tasks", {f: "open"})],
      [ts.filter(needsYou).length, "need you", "Human intervention queue", link("needs-you"), "alert"],
      [ts.filter(TASK_FILTERS.blocked[1]).length, "blocked", "With the reason for each", link("tasks", {f: "blocked"}), "alert"],
      [prs().filter(PR_FILTERS.open[1]).length, "open pull requests", "Linked to tasks", link("prs", {f: "open"})],
      [state.sources.actions && Object.values(state.sources.actions).every((v) => v === "unavailable") ? null : rs.filter(RUN_FILTERS.failed[1]).length,
        "failed runs · recent", "Active or finished in the last 3 h", link("runs", {f: "failed"}), "alert"],
      [j.filter((r) => JOURNAL_FILTERS.verified[1](r) && within(r.ts, "24h")).length, "verified · 24 h", "Independent verification passes", link("journal", {f: "verified", w: "24h"})],
      [ts.filter(TASK_FILTERS["merged-24h"][1]).length, "merged · 24 h", "Tasks with a merged PR", link("tasks", {f: "merged-24h"})],
      [ts.filter(TASK_FILTERS.accepted[1]).length, "verified and accepted", "Merged after independent verification, every record signature-checked", link("tasks", {f: "accepted"}), "live"],
      [ts.filter(TASK_FILTERS["evidence-unknown"][1]).length, "evidence unknown", "Records that prove nothing yet: never counted as accepted", link("tasks", {f: "evidence-unknown"}), "alert"],
      [j.filter((r) => JOURNAL_FILTERS.rejected[1](r) && within(r.ts, "24h")).length, "rejections · 24 h", "Reviewer rejections", link("journal", {f: "rejected", w: "24h"}), "alert"],
      [week ? usd(week.committed_usd) : null, "spend · this week", week ? `${week.calls} model calls` : (controlError ? "not available here" : "runtime ledger not received"), link("ledger")],
    ];
    box.replaceChildren(...items.map(([n, label, small, href, tone]) => {
      const unknown = n == null;
      const cls = "glass kpi" + (unknown ? " unknown" : tone === "alert" && Number(n) > 0 ? " alert" : tone === "live" && Number(n) > 0 ? " live" : "");
      return h("a", {class: cls, href, title: small}, h("b", {text: unknown ? "unknown" : String(n)}), h("span", {text: label}), h("small", {text: small}));
    }));
  }

  // ---- Needs you
  PAGES["needs-you"] = {
    title: "Needs you", sub: "Nothing moves until you decide",
    mount(root, r) {
      const tab = r.q.get("tab") || "decisions";
      const head = h("div", {class: "toolbar"}), body = h("div", {class: "stack"});
      root.append(head, body);
      if (!qaBoard) readHome();      // the pull requests come from QA's results
      return {
        update() {
          if (!needState(body)) return;
          const ts = tasks();
          const pulls = pullsForYou(), decisions = ts.filter(decision), warnings = ts.filter((t) => needsYou(t) && !decision(t));
          const signals = (state.signals || []).filter((x) => (!project || !x.project || x.project === project) && !aboutAside(x)), aside = [...ts.filter((t) => isAside(t) && isOpen(t)), ...leftOut()];
          const security = ts.filter((t) => needsYou(t) && SECURITY.test(securityText(t)));
          const proposals = state.proposals || [];
          const tabs = {decisions: ["Decisions", decisions.length + pulls.length], warnings: ["Warnings", warnings.length], security: ["Security", security.length], signals: ["Signals", signals.length], proposed: ["Proposed", proposals.length]};
          head.replaceChildren(h("div", {class: "chips"}, Object.entries(tabs).map(([k, [label, n]]) =>
            h("a", {class: "chip" + (k === tab ? " on" : ""), href: link("needs-you", {tab: k})}, label, h("em", {text: n})))));
          body.replaceChildren();
          if (pending) body.append(h("div", {class: "notice"}, h("b", {text: "Waiting for your confirmation: "}), pending.summary + " ",
            h("span", {class: "btn-row"}, h("button", {class: "btn go", type: "button", text: "Confirm", on: {click: () => confirmPending()}}),
              h("button", {class: "btn", type: "button", text: "Cancel", on: {click: () => cancelPending()}}))));
          const note = writesNote();
          if (aside.length) body.append(h("p", {class: "muted"}, `Left out because you told me to ignore ${aside.length === 1 ? "it" : "them"}: ${aside.map((t) => "#" + t.number).join(", ")}. `, h("a", {href: link("you"), text: "Change"})));
          if (note && tab !== "signals") body.append(h("div", {class: "notice warn", text: note}));
          if (tab === "proposed") {
            body.append(h("p", {class: "muted", text: "Follow-up tasks the Control Tower suggests from what it can see. Suggestions only: nothing is created or spent until you approve one and confirm."}));
            body.append(proposals.length ? h("div", {class: "stack"}, proposals.map(proposalCard)) : stateBox("No suggestions right now."));
            return;
          }
          if (tab === "signals") {
            body.append(signals.length ? h("ul", {class: "items"}, signals.map(signalItem)) : stateBox("No stalls, failed runs, bottlenecks or repeated rejections noticed."));
            return;
          }
          if (tab === "decisions" && pulls.length) body.append(panel("Pull requests for you", {more: ["Open", link("merge")]}, h("div", {class: "drows"}, pulls.map((p) =>
            drillRow(recordHref("qa", p.project + "#" + p.number), p.title, `Pull request ${p.number} · ${p.project}`, badge(p.state === "passed" ? "passed QA" : "you decide", p.state === "passed" ? "good" : "warn"))))));
          const list = tab === "decisions" ? decisions : tab === "warnings" ? warnings : security;
          if (tab === "security") body.append(h("p", {class: "muted", text: "Items whose reason or reviewer findings mention security, secrets, credentials, permissions or vulnerabilities. Quadrahelm matches the text; it does not run its own security scan."}));
          if (!list.length) { if (tab !== "decisions" || !pulls.length) body.append(stateBox(tab === "decisions" ? "No decisions are waiting for you." : tab === "warnings" ? "No warnings." : "No security concerns are reported in the current tasks.")); return; }
          for (const t of list) body.append(decisionCard(t));
        },
      };
    },
  };
  function proposalCard(p) {
    const card = h("article", {class: "glass decision warning"});
    card.append(h("div", {class: "tag-info", text: "Suggested task · " + p.kind}));
    card.append(h("h3", {text: p.title || p.issue}));
    card.append(h("div", {class: "why", text: p.reason || "No evidence recorded."}));
    card.append(dl([["About", p.issue], ["Budget if approved", "$10"]]));
    const row = h("div", {class: "btn-row"});
    if (canWrite()) {
      row.append(h("button", {class: "btn go", type: "button", text: "Approve: create the task", title: "Opens an agent task after you confirm", on: {click: () => ask(`approve proposal ${p.kind} ${p.issue}`)}}));
      row.append(h("button", {class: "btn", type: "button", text: "Dismiss", title: "Hides this suggestion after you confirm", on: {click: () => ask(`dismiss proposal ${p.kind} ${p.issue}`)}}));
    }
    card.append(row);
    return card;
  }
  function decisionCard(t) {
    const critical = decision(t);
    const card = h("article", {class: "glass decision" + (critical ? "" : " warning")});
    card.append(h("div", {class: critical ? "tag-approval" : "tag-info", text: critical ? "Needs your decision" : "For information"}));
    card.append(h("h3", {}, h("a", {href: taskHref(t), text: `#${t.number} ${t.title}`})));
    card.append(h("div", {class: "why", text: t.attention.reason}));
    const lastCheck = [...t.journal].reverse().find(r => ["failed", "passed", "rejected"].includes(r.action));
    const lastRej = [...t.journal].reverse().find((r) => r.action === "rejected");
    card.append(dl([
      ["Project", t.project], ["Status", t.status],
      ["Stage", t.phase.function ? `${t.phase.function} · ${t.phase.state}` : t.phase.state],
      ["Rounds", `${t.phase.rounds} round${t.phase.rounds === 1 ? "" : "s"}, ${t.phase.rejections} rejection${t.phase.rejections === 1 ? "" : "s"}`],
      ["Blockers", t.blockers.join("; ") || "none recorded"],
      ["Last outcome", lastCheck ? `${lastCheck.function} · ${lastCheck.vendor} · ${lastCheck.action} · ${stamp(lastCheck.ts)}` : "none recorded"],
    ]));
    const findings = t.attention.findings || (lastRej && lastRej.findings);
    if (findings) card.append(h("div", {}, h("b", {text: "Reviewer findings (agent recommendation, untrusted text)"}), h("pre", {class: "findings", text: findings})));
    if (SECURITY.test(securityText(t))) card.append(badge("Mentions security", "sec"));
    const row = h("div", {class: "btn-row"});
    const lab = t.project === "Ledger’s Lab";
    if (canWrite() && lab && isOpen(t)) {
      if (t.labels.includes("needs-human")) row.append(h("button", {class: "btn go", type: "button", text: "Check before clearing hold", title: "Removes needs-human after you confirm", on: {click: () => ask(`let #${t.number} continue`)}}));
      if (!t.labels.includes("hold")) row.append(h("button", {class: "btn danger", type: "button", text: "Reject: keep it on hold", title: "Adds the hold label after you confirm", on: {click: () => ask(`pause #${t.number}`)}}));
      else row.append(h("button", {class: "btn", type: "button", text: "Release the hold", on: {click: () => ask(`resume #${t.number}`)}}));
    }
    row.append(h("button", {class: "btn", type: "button", text: "Explain", on: {click: () => ask(`why is #${t.number} ${t.status}?`)}}));
    row.append(h("a", {class: "btn", href: t.url, target: "_blank", rel: "noopener noreferrer", text: "Issue on GitHub ↗"}));
    for (const p of t.prs.slice(0, 2)) row.append(h("a", {class: "btn", href: p.url, target: "_blank", rel: "noopener noreferrer", text: `PR #${p.number} ↗`}));
    card.append(row);
    if (canWrite() && lab && isOpen(t)) {
      const ta = h("textarea", {placeholder: "Reply with guidance. It is posted on the issue as a comment after you confirm.", "aria-label": `Reply on #${t.number}`, maxlength: "2000"});
      const send = h("button", {class: "btn", type: "button", text: "Send reply", on: {click: () => { const v = ta.value.trim(); if (v.length < 3) { ta.focus(); return; } ask(`reply to #${t.number}: ${v}`); ta.value = ""; }}});
      card.append(h("div", {class: "stack", style: "gap:6px"}, ta, h("div", {class: "btn-row"}, send)));
    }
    return card;
  }

  // ---- Agents
  PAGES.agents = {
    title: (r) => r.parts[1] === "qa" ? "QA" : r.parts[1] ? "Agent" : "Agents", nav: "agents",
    mount(root, r) { return r.parts[1] === "qa" ? QaDeploy.mount(root, r) : r.parts[1] ? agentDetail(root, r.parts[1]) : agentList(root, r); },
  };
  const QaDeploy = window.QuadrahelmQaDeploy({h, api, panel, badge, link, go, plural, ago, cgBox, stateBox, refresh, qaState: () => QA_STATE, state: () => state});
  function agentList(root, r) {
    const f = r.q.get("f") || "all";
    const filters = {all: ["All", () => true], working: ["Working", (a) => a.availability === "working"], idle: ["Not working", (a) => a.availability !== "working"]};
    const head = h("div", {class: "toolbar"}), grid = h("div", {class: "agent-grid"});
    const board = h("div"), feed = h("div", {id: "agents-feed"});
    root.append(panel("Agents you can deploy", {}, QaDeploy.card()), h("h2", {class: "qa-results", text: "Your builders"}), head, grid, h("div", {class: "grid-2"},
      panel("Leaderboard", {note: "all recorded work"}, board),
      panel("Live activity", {more: ["History and replay", link("replay")], cls: "live"}, feed)));
    return {
      update() {
        if (!needState(grid)) return;
        const all = agents(), counts = Object.fromEntries(Object.entries(filters).map(([k, [, fn]]) => [k, all.filter(fn).length]));
        head.replaceChildren(filterChips("agents", filters, f, counts));
        const list = all.filter((filters[f] || filters.all)[1]);
        grid.replaceChildren(...(list.length ? list.map(agentCard) : [stateBox(f === "working" ? "No agent is mid-stage right now." : "No agents observed yet. Agents appear when the runtime journals their first stage.")]));
        const ranked = [...all].sort((x, y) => (y.completed - x.completed) || (x.rejected - y.rejected));
        board.replaceChildren(...(ranked.length ? ranked.map((x, i) => { const v = vendorOf(x), fit = v ? FIT(v) : null;
          return h("a", {class: "lb-row", href: agentHref(x.peer)}, h("span", {class: "rank", text: String(i + 1)}), v ? vav(v, 26) : null, h("b", {text: v ? vendorName(v) : x.label}), h("small", {class: "muted", text: x.peer}),
            h("span", {class: "spacer"}), h("span", {class: "muted", text: `${x.completed} passed`}), h("span", {class: "mono", text: fit == null ? "—" : fit + "%"})); }) : [h("p", {class: "muted", text: "No results yet."})]));
        const shown = events.filter((e) => (!project || !e.project || e.project === project) && VERB[e.kind]).slice(-6).reverse();
        feed.replaceChildren(...(shown.length ? shown.map(feedRow) : [h("p", {class: "muted", text: "No events recorded yet."})]));
      },
    };
  }
  const COMPANY = {anthropic: "Anthropic", openai: "OpenAI", xai: "xAI", google: "Google", moonshotai: "Moonshot AI", deepseek: "DeepSeek", qwen: "Alibaba Qwen", mistralai: "Mistral AI"};
  function agentCard(a) {
    // As drawn on the approved Agents board, keeping every fact the old card
    // showed (model, recent results, link to the agent's page).
    const v = vendorOf(a), fit = v ? FIT(v) : null;
    const bars = h("div", {class: "bars", "aria-hidden": "true"});
    a.history.filter((x) => x.action !== "start").slice(-24).forEach((x) => { const i = h("i", {class: x.action === "rejected" ? "rej" : "", title: `${x.action} ${x.function} #${x.task}`}); i.style.height = x.action === "rejected" ? "100%" : "70%"; bars.append(i); });
    const stat = (k, val) => h("div", {class: "stat-box"}, h("span", {text: k}), h("b", {class: "mono", text: val}));
    const card = h("article", {class: "glass agent-card " + a.availability},
      h("header", {}, v ? vav(v, 48) : null,
        h("div", {class: "who"}, h("h3", {}, h("a", {href: agentHref(a.peer), text: (v ? vendorName(v) : a.label) + (a.peer.startsWith("unidentified-") ? ", unidentified" : "")})), h("span", {class: "muted", text: v ? `${COMPANY[v]} · ${a.peer}` : a.peer})),
        badge(a.availability === "working" ? (FN[(a.current || {}).function] || "Working") : "Ready", a.availability === "working" ? "live" : "")),
      ((cur, ct) => cur && ct ? h("a", {class: "doing", href: taskHref(ct), title: "See what it is doing"}, `#${cur.number} · ${(FN[cur.function] || cur.function).toLowerCase()} · ${cur.title} →`)
        : h("p", {class: "doing", text: cur ? `#${cur.number} · ${(FN[cur.function] || cur.function).toLowerCase()} · ${cur.title}` : `Free to deploy · last active ${ago(a.last_active)}`}))(a.current, a.current && state.tasks.find((x) => x.id === a.current.task)),
      h("div", {class: "stat-row"}, stat("Passed", String(a.completed)), stat("Pass rate (vendor)", fit == null ? "—" : fit + "%"), stat("Rejected", String(a.rejected))),
      bars,
      h("p", {class: "model", text: "Model: " + (a.models.join(", ") || (a.configured_model ? a.configured_model + " (configured, not yet reported)" : "not reported"))}),
      h("footer", {}, h("a", {class: "btn", href: agentHref(a.peer), text: "Open"}),
        a.availability === "working" ? h("a", {class: "btn primary", href: link("map"), text: "Watch live"}) : h("a", {class: "btn primary", href: link("deploy"), text: "⚡ Deploy"})));
    if (v) card.style.setProperty("--vc", vendorColour(v));
    return card;
  }
  function agentDetail(root, peer) {
    const body = h("div", {class: "stack"});
    root.append(body);
    return {
      update() {
        if (!needState(body)) return;
        const a = agents().find((x) => x.peer === peer) || (state.agents.find((x) => x.peer === peer) && {...state.agents.find((x) => x.peer === peer), label: state.agents.find((x) => x.peer === peer).name});
        if (!a) { body.replaceChildren(stateBox(`No agent called “${peer}” has been observed.`, "", h("a", {class: "btn", href: link("agents"), text: "All agents"}))); return; }
        const cur = a.current;
        const curTask = cur && state.tasks.find((t) => t.id === cur.task);
        const repo = curTask ? (state.projects.find((p) => p.name === curTask.project) || {}).repository : null;
        const branch = curTask && curTask.prs[0] ? curTask.prs[0].branch : null;
        const tests = a.history.filter((x) => x.tests_passed != null);
        const usage = (a.ledger_runs || []).filter((x) => x.usage);
        const touched = {};
        for (const x of a.history) { const k = x.project + "#" + x.task; (touched[k] = touched[k] || {project: x.project, task: x.task, title: x.title, attempts: new Set(), rejected: 0, last: 0}); touched[k].attempts.add(x.attempt); if (x.action === "rejected") touched[k].rejected++; touched[k].last = Math.max(touched[k].last, x.ts || 0); }
        const retries = Object.values(touched).filter((x) => x.rejected || x.attempts.size > 1).sort((p, q) => q.last - p.last);
        const blocked = Object.values(touched).map((x) => state.tasks.find((t) => t.project === x.project && t.number === x.task)).filter((t) => t && isOpen(t) && t.blockers.length);
        body.replaceChildren(
          ((v) => { const head = h("div", {class: "glass panel agent-head"}, h("div", {class: "detail-head"}, v ? vav(v, 56) : h("div", {class: "avatar", text: (a.vendor || a.peer)[0].toUpperCase()}),
            h("div", {class: "who"}, h("h2", {class: "detail-title", text: v ? vendorName(v) : a.label}), h("div", {class: "muted", text: `${v ? COMPANY[v] + " · " : ""}${a.peer}`}),
              h("div", {class: "badges"}, badge(a.availability, a.availability === "working" ? "live" : ""), badge(a.function ? "function: " + a.function : "no function right now"))),
            h("a", {class: "btn primary", href: link("deploy"), text: "⚡ Deploy"})));
            if (v) head.style.setProperty("--vc", vendorColour(v)); return head; })(vendorOf(a)),
          h("div", {class: "grid-2"},
            panel("Current assignment", {}, cur ? dl([
              ["Task", h("a", {href: taskHrefN(cur.project, cur.number), text: `#${cur.number} ${cur.title}`})],
              ["Time Machine", watchLink(cur)],
              ["Function", FN[cur.function] || cur.function], ["Since", `${stamp(cur.since)} (${ago(cur.since)})`],
              ["Execution", cur.job ? h("span", {}, badge(cur.job.status || "running", "live"), " ", ext(cur.job.name, cur.job.url)) : "no active run observed"],
              ["Repository", repo || "unknown"], ["Branch", branch || "no branch observed yet"],
            ]) : h("p", {class: "muted", text: `Not working on anything now. Last active ${a.last_active ? stamp(a.last_active) + " (" + ago(a.last_active) + ")" : "unknown"}.`})),
            panel("Model and provider", {}, dl([
              ["Identity", a.peer], ["Provider", a.vendor || "unknown"],
              ["Model", a.models.length ? a.models.join(", ") : a.configured_model ? a.configured_model + " (configured, not yet reported by a run)" : "not reported"],
              ["Projects", a.projects.join(", ") || "none"],
              ["Outcomes", `${a.completed} passed · ${a.rejected} rejected`],
              ["By function", Object.entries(a.stats).map(([fn, c]) => `${fn}: ${c.passed || 0} passed, ${c.rejected || 0} rejected`).join(" · ") || "no outcomes yet"],
            ]))),
          h("div", {class: "grid-2"},
            panel("Test results", {note: "reported in signed stage records"}, tests.length ? h("ul", {class: "timeline"}, tests.slice().reverse().slice(0, 12).map((x) =>
              h("li", {}, h("time", {text: stamp(x.ts)}), h("span", {class: x.tests_passed ? "pass" : "rej"}, `${x.tests_passed ? "Tests passed" : "Tests failed"} · ${x.function} `, h("a", {href: taskHrefN(x.project, x.task), text: `#${x.task}`}))))) : h("p", {class: "muted", text: "No stage record from this agent reports a test result yet."})),
            panel("Budget consumption", {}, usage.length ? h("ul", {class: "timeline"}, usage.slice(0, 12).map((x) => h("li", {}, h("time", {text: stamp(isoTs(x.started_at))}), h("span", {text: `${x.model || "model unknown"} · ${JSON.stringify(x.usage)}`}))))
              : h("p", {class: "muted"}, "Unknown. Per-agent spend comes from the runtime ledger, which this host has not received (", h("a", {href: link("ledger"), text: "Ledger"}), ").")),
          ),
          h("div", {class: "grid-2"},
            panel("Blockers and retry history", {}, retries.length || blocked.length ? h("ul", {class: "items"},
              blocked.map((t) => h("li", {}, h("a", {href: taskHref(t), class: "lvl-warning"}, h("b", {text: `#${t.number} blocked`}), h("small", {text: t.blockers.join("; ")})))),
              retries.slice(0, 10).map((x) => h("li", {}, h("a", {href: taskHrefN(x.project, x.task), class: x.rejected ? "lvl-critical" : "lvl-info"},
                h("b", {text: `#${x.task} ${x.title || ""}`}), h("small", {text: `${plural(x.attempts.size, "attempt")} · ${plural(x.rejected, "rejection")} · last ${ago(x.last)}`})))))
              : h("p", {class: "muted", text: "No retries, rejections or blockers in this agent’s recorded work."})),
            panel("Controls", {}, h("p", {class: "muted", text: "Pausing an agent or limiting its model is a Control Centre change, recorded in the audit log."}),
              h("div", {class: "btn-row"},
                h("button", {class: "btn", type: "button", text: "Progress report", on: {click: () => ask(`progress report from ${a.peer}`)}}),
                h("a", {class: "btn", href: link("map", {agent: a.peer}), text: "Show its work on the map"}),
                h("a", {class: "btn", href: link("journal", {agent: a.peer}), text: "Its journal records"}),
                h("a", {class: "btn", href: link("admin"), text: "Pause or limit in Control Centre"})))),
          panel("Recent activity", {note: "evidence: signed journal"}, a.history.length ? h("ul", {class: "timeline"}, a.history.slice().reverse().slice(0, 20).map((x) =>
            h("li", {}, h("time", {text: stamp(x.ts)}), h("span", {class: x.action === "rejected" ? "rej" : x.action === "passed" ? "pass" : ""},
              `${x.action} ${x.function} on `, h("a", {href: taskHrefN(x.project, x.task), text: `#${x.task}`}), x.title ? ` ${x.title}` : "")))) : h("p", {class: "muted", text: "No recorded activity."})),
        );
      },
    };
  }

  // ---- Tasks
  PAGES.tasks = {
    title: (r) => r.parts[1] ? "Task" : "Work", nav: "tasks",
    mount(root, r) { return r.parts[1] ? taskDetail(root, Number(r.parts[1]), r.q.get("p")) : taskList(root, r); },
  };
  function taskList(root, r) {
    const f = TASK_FILTERS[r.q.get("f")] ? r.q.get("f") : "open";
    let q = (r.q.get("q") || "").toLowerCase();
    const agent = r.q.get("agent") || "";
    const head = h("div", {class: "toolbar"}), tools = h("div", {class: "toolbar"}), count = h("div", {class: "count-line"});
    const tbody = h("tbody"), wrap = h("div", {class: "glass table-wrap"}, h("table", {class: "data responsive"},
      h("thead", {}, h("tr", {}, ["Task", "Status", "Progress", "Agent", "Pull request", "Updated"].map((x) => h("th", {text: x})))), tbody));
    const agentSel = h("select", {"aria-label": "Agent", on: {change: (e) => go(link("tasks", {f, q, agent: e.target.value}))}}, h("option", {value: "", text: "Any agent"}));
    tools.append(searchBox("Search tasks by number, title, status or blocker…", q, (v) => { q = v; draw(); }), agentSel);
    // The figures that used to sit on Home (moved here 18 Dec 2026, not removed).
    const kpis = h("div", {class: "kpis compact", "aria-label": "Key figures; each opens its records"});
    root.append(kpis, head, tools, count, wrap);
    function draw() {
      if (!needState(tbody)) return;
      renderKpis(kpis);
      const all = tasks();
      const counts = Object.fromEntries(Object.entries(TASK_FILTERS).map(([k, [, fn]]) => [k, all.filter(fn).length]));
      head.replaceChildren(filterChips("tasks", TASK_FILTERS, f, counts, {agent}));
      if (agentSel.options.length === 1) { agents().forEach((a) => agentSel.append(h("option", {value: a.peer, text: a.label}))); agentSel.value = agent; }
      const list = all.filter(TASK_FILTERS[f][1])
        .filter((t) => !agent || t.journal.some((x) => x.peer === agent))
        .filter((t) => !q || `#${t.number} ${t.title} ${t.status} ${t.blockers.join(" ")} ${t.project}`.toLowerCase().includes(q));
      count.textContent = `${plural(list.length, "task")} · ${TASK_FILTERS[f][0].toLowerCase()}${agent ? " · " + agent : ""}${q ? ` · matching “${q}”` : ""}`;
      tbody.replaceChildren(...list.map((t) => {
        const tr = h("tr", {},
          h("td", {class: "title-cell"}, h("a", {class: "rec", href: taskHref(t), text: `#${t.number} ${t.title}`}), h("div", {class: "muted", text: t.project + (t.blockers.length && f === "blocked" ? " · " + t.blockers.join("; ") : "")})),
          h("td", {"data-label": "Status"}, badge(t.status, DONE.includes(t.status) ? "good" : t.status === "blocked" ? "bad" : t.phase.state === "working" ? "live" : "")),
          h("td", {"data-label": "Stage", title: t.phase.function ? `${t.phase.function} · ${t.phase.state}` : t.phase.state}, steps(t)),
          h("td", {"data-label": "Agent"}, t.phase.state === "working" && t.phase.peer ? ((v) => h("a", {class: "who-link", href: agentHref(t.phase.peer), title: t.phase.peer}, v ? vav(v, 22) : null, v ? vendorName(v) : t.phase.peer))(vendorOf({peer: t.phase.peer})) : "—"),
          h("td", {"data-label": "PR"}, t.prs[0] ? h("span", {}, ext("#" + t.prs[0].number, t.prs[0].url), " ", badge(t.prs[0].state)) : "—"),
          h("td", {"data-label": "Updated", text: t.updated_at ? ago(isoTs(t.updated_at)) : "unknown"}));
        rowLink(tr, taskHref(t));
        return tr;
      }));
      if (!list.length) tbody.append(h("tr", {}, h("td", {colspan: "6", class: "muted", text: "No tasks match."})));
    }
    return {update: draw};
  }
  function taskDetail(root, number, projectName) {
    const body = h("div", {class: "stack"});
    root.append(body);
    return {
      update() {
        if (!needState(body)) return;
        const matches = state.tasks.filter((t) => t.number === number && (!projectName || t.project === projectName));
        const t = matches[0];
        if (!t) {
          const proj = state.projects.find((x) => x.name === projectName);
          const gh = proj && proj.repository ? h("a", {class: "btn go", href: `https://github.com/${proj.repository}/issues/${number}`, target: "_blank", rel: "noopener", text: "Open #" + number + " on GitHub ↗"}) : null;
          body.replaceChildren(stateBox(`Task #${number} is closed or older than the recent window Quadrahelm reads, so its details aren't loaded here.`, "", h("div", {class: "btn-row"}, gh, h("a", {class: "btn", href: link("tasks", {f: "all"}), text: "All tasks"}))));
          return;
        }
        const acts = h("div", {class: "btn-row"}, watchLink(t),
          h("button", {class: "btn", type: "button", text: "Explain", on: {click: () => ask(`why is #${t.number} ${t.status}?`)}}),
          h("a", {class: "btn", href: t.url, target: "_blank", rel: "noopener noreferrer", text: "Issue on GitHub ↗"}),
          t.prs.map((p) => h("a", {class: "btn", href: p.url, target: "_blank", rel: "noopener noreferrer", text: `PR #${p.number} ↗`})),
          h("a", {class: "btn", href: link("journal", {q: "#" + t.number, f: "all"}), text: "Journal records"}));
        if (canWrite() && t.project === "Ledger’s Lab" && isOpen(t)) {
          acts.append(t.labels.includes("hold") ? h("button", {class: "btn", type: "button", text: "Resume", on: {click: () => ask(`resume #${t.number}`)}})
                                                : h("button", {class: "btn", type: "button", text: "Pause", on: {click: () => ask(`pause #${t.number}`)}}));
          acts.append(t.labels.includes("priority") ? h("button", {class: "btn", type: "button", text: "Lower priority", on: {click: () => ask(`lower priority of #${t.number}`)}})
                                                    : h("button", {class: "btn", type: "button", text: "Prioritise", on: {click: () => ask(`prioritise #${t.number}`)}}));
          if (t.labels.includes("needs-human")) acts.append(h("button", {class: "btn go", type: "button", text: "Check before clearing hold", on: {click: () => ask(`let #${t.number} continue`)}}));
        }
        body.replaceChildren(
          h("div", {class: "glass panel"}, h("div", {class: "detail-head"}, h("div", {},
            h("div", {class: "muted", text: `${t.project} · #${t.number}`}), h("h2", {class: "detail-title", text: t.title}), steps(t),
            h("div", {class: "badges"}, badge(t.status, DONE.includes(t.status) ? "good" : t.status === "blocked" ? "bad" : "live"),
              badge(t.phase.function ? `${t.phase.function}: ${t.phase.state}` : t.phase.state, ["rejected", "stalled", "halted", "failed"].includes(t.phase.state) ? "bad" : t.phase.state === "working" ? "live" : ""),
              t.attention ? badge(t.attention.reason, t.attention.level === "critical" ? "bad" : "warn") : null, evidenceBadge(t)))),
            h("div", {style: "margin-top:12px"}, acts), writesNote() && isOpen(t) ? h("p", {class: "muted", text: writesNote()}) : null),
          h("div", {class: "grid-2"},
            panel("Facts", {}, dl([
              ["Current agent", t.phase.state === "working" && t.phase.peer ? peerLink(t.phase.peer) : "none"],
              ["Since", t.phase.since ? `${stamp(t.phase.since)} (${ago(t.phase.since)})` : "—"],
              ["Correction rounds", t.phase.rounds], ["Rejections", t.phase.rejections],
              ["Depends on", t.dependencies.length ? h("span", {}, ...t.dependencies.flatMap((d, i) => [i ? ", " : "", h("a", {href: taskHrefN(t.project, d), text: "#" + d})])) : "none"],
              ["Labels", t.labels.join(", ") || "none"],
              ["Run", t.job ? ext(t.job.name, t.job.url) : "no active run observed"],
              ["Created", t.created_at ? stamp(isoTs(t.created_at)) : "unknown"], ["Updated", t.updated_at ? stamp(isoTs(t.updated_at)) : "unknown"],
              ["Evidence", t.evidence ? h("div", {}, h("b", {text: t.evidence.label}), h("div", {class: "muted", text: t.evidence.why}),
                h("ul", {class: "checks"}, Object.entries(t.evidence.checks).map(([k, v]) => h("li", {text: `${k.replace(/_/g, " ")}: ${v}`}))))
                : "outside the evidence contract (not an agent task)"],
            ])),
            panel("Blockers and pull requests", {},
              t.blockers.length ? h("ul", {class: "items"}, t.blockers.map((b) => h("li", {}, h("div", {class: "item lvl-warning", text: b})))) : h("p", {class: "muted", text: "No blockers recorded."}),
              t.prs.length ? h("ul", {class: "items", style: "margin-top:10px"}, t.prs.map((p) => h("li", {}, h("a", {href: p.url, target: "_blank", rel: "noopener noreferrer"},
                h("b", {text: `PR #${p.number} ${p.title} ↗`}), h("small", {text: `${p.state}${p.draft ? " · draft" : ""} · ${p.branch}`}))))) : h("p", {class: "muted", text: "No pull request yet."}),
              t.attention && t.attention.findings ? h("div", {}, h("b", {text: "Latest reviewer findings (untrusted text)"}), h("pre", {class: "findings", text: t.attention.findings})) : null)),
          panel("Journal", {note: "signed runtime records, newest first"}, t.journal.length ? h("ul", {class: "timeline"}, t.journal.slice().reverse().map((x) =>
            h("li", {}, h("time", {text: stamp(x.ts)}), h("div", {},
              h("span", {class: x.action === "rejected" || x.action === "failed" ? "rej" : x.action === "passed" ? "pass" : ""}, peerLink(x.peer),
                ` ${x.action} ${x.function} (attempt ${x.attempt || 1})${x.tests_passed === true ? " · tests passed" : x.tests_passed === false ? " · tests failed" : ""}${x.verified ? " · signature verified" : ""}`),
              x.reason ? h("div", {class: "muted", text: "Why it failed: " + x.reason}) : null,
              replyNote(x) ? h("div", {class: "muted", text: replyNote(x)}) : null,
              x.findings ? h("pre", {class: "findings", text: x.findings}) : null, h("a", {class: "muted", href: recordHref("journal", journalKey({...x, project: t.project, number: t.number})), text: "Original record ›"}))))) : h("p", {class: "muted", text: "No runtime records yet."})),
        );
      },
    };
  }

  // ---- Pull requests
  PAGES.prs = {
    title: "Pull requests", nav: "tasks",
    mount(root, r) {
      let q = (r.q.get("q") || "").toLowerCase(), gone = false;
      const body = h("div", {class: "stack"});
      root.append(h("div", {class: "toolbar"}, searchBox("Search by number, title or branch…", q, (v) => { q = v; draw(); })), body, h("p", {class: "muted", text: "Pull requests Quadrahelm links to a task (up to two per task); QA reviews lists every open one. Review and merging happen on GitHub; merges to main stay with you."}));
      function row(p) {
        const task = state.tasks.find((t) => t.project === p.project && t.prs.some((x) => x.number === p.number)), qa = qaRow(p.project + "#" + p.number);
        const yours = p.state === "open" && !p.draft && ((task && needsYou(task)) || (qa && ["passed", "advisory", "person"].includes(qa.state)));
        return drillRow(recordHref("pr", p.id), p.title, `Pull request ${p.number}${task ? ` for task ${task.number}` : ""} · ${p.project}`, badge(yours ? "needs you" : p.state + (p.draft ? ", draft" : ""), yours ? "warn" : p.state === "merged" ? "good" : p.state === "open" ? "live" : ""));
      }
      function draw() {
        if (gone || !needState(body)) return;
        const all = prs().filter((p) => !q || `#${p.number} ${p.number} ${p.title} ${p.branch}`.toLowerCase().includes(q.replace(/^#/, "")) || `#${p.number}` === q);
        const groups = [["Open now", all.filter(PR_FILTERS.open[1]), 1], ["Merged", all.filter(PR_FILTERS.merged[1]), 0], ["Closed, not merged", all.filter(PR_FILTERS.closed[1]), 0]];
        body.replaceChildren(...groups.filter(([, l, always]) => l.length || (always && !q)).map(([name, l, now]) => panel(name, {note: now || l.length <= 40 ? String(l.length) : `latest 40 of ${l.length}`}, h("div", {class: "drows"}, l.length ? l.sort((a, b) => b.number - a.number).slice(0, now ? 200 : 40).map(row) : h("p", {class: "muted", text: "Nothing is open."})))));
        if (!body.children.length) body.append(stateBox("No pull requests match."));
      }
      if (!qaBoard) readHome().then(draw);
      return {update: draw, leave() { gone = true; }};
    },
  };

  // ---- QA runs (runtime/qa_progress.py): what each QA process last said about itself. A run
  // reports at least every 15 seconds, so four missed reports make it stale. A process that
  // finished has not passed anything: results are in the table of pull requests, from GitHub.
  const QA_BEAT_STALE = 60, QA_READ_OLD = 45, QA_LONG_SILENT = 3600;
  // How work on one pull request ended (LANE_OUTCOMES), and how the process did (RUN_OUTCOMES). Unknown codes say so.
  const QA_LANE_ENDS = {passed: ["Review passed", "good"], pass_needs_signoff: ["Passed, sign-off to come", "warn"], changes: ["Changes needed", "bad"], already_passed: ["Passed earlier", "good"],
    already_changes: ["Changes asked earlier", "warn"], already_reviewed: ["Reviewed earlier", ""], person: ["You decide", "warn"], fix_pushed: ["Fix pushed, not reviewed yet", ""], fix_failed: ["Fix didn’t work", "warn"],
    ci: ["Waiting for tests", ""], budget: ["Waiting for budget", "warn"], pass_limit: ["Left for a later run: this run’s limit", ""], time: ["Left for a later run: out of time", ""], no_reviewer: ["No reviewer reachable", "warn"],
    moved: ["New version, reviewed next", ""], controls: ["Held by the controls", "warn"], stopped: ["Stopped", "warn"], too_large: ["Too large for QA", "warn"], closed: ["Closed or moved", ""], skipped: ["Not for QA", ""],
    deferred: ["Left for a later run", ""], not_finished: ["Didn’t finish", "warn"], error: ["QA had an error", "bad"], part_done: ["Part done, no result yet", ""], other: ["Ended, see the QA log", "warn"]};
  const QA_RUN_ENDS = {worked: "It worked on pull requests. Their results are below, from GitHub.", nothing_reviewed: "It reviewed nothing: every pull request was waiting or left for later.", nothing_open: "There was no open pull request to review.",
    off: "QA is switched off, so it reviewed nothing.", stopped: "A stop switch ended it.", error: "It ended with an error. The QA log says which.", crashed: "It was cut off by a fault or by being cancelled."};
  const QA_ENDED = ["Ended, reason unknown", "warn"], qaEnd = (code) => (Object.hasOwn(QA_LANE_ENDS, code) ? QA_LANE_ENDS[code] : QA_ENDED);
  function since(ts, now) {
    if (typeof ts !== "number" || !(ts > 0)) return "unknown";
    const s = Math.max(0, Math.floor(now - ts));
    return s < 60 ? `${s} s ago` : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
  }
  // ``read`` is how many seconds ago this page last heard from the server: an old page can't call a run fresh or stale.
  function qaPulse(x, now, read) {
    const why = (Object.hasOwn(QA_RUN_ENDS, x.outcome) ? QA_RUN_ENDS[x.outcome] : "It didn’t say what it did.");
    if (x.status === "completed") return {key: "finished", label: "Process finished", tone: "", beat: "none expected, the process has ended", note: why + " This is not a QA pass."};
    if (x.status === "failed") return {key: "failed", label: "Process failed", tone: "bad", beat: "none expected, the process has ended", note: why + " That is not a verdict on any pull request."};
    if (x.status !== "running") return {key: "unknown", label: "Status unknown", tone: "warn", beat: "unknown", note: "The run sent a status this page doesn’t know."};
    if (!(read <= QA_READ_OLD)) return {key: "unread", label: "Can’t tell", tone: "warn", beat: "unknown, this page has lost touch with Quadrahelm", note: "This is the last thing it said before this page lost touch."};
    if (!(now - x.received <= QA_BEAT_STALE)) return {key: "stale", label: "Stale", tone: "warn", beat: "stale, a report is due every 15 s", note: "It stopped reporting without saying it had finished. It may have been stopped, or its reports may not be arriving. What follows is the last thing it said."};
    return {key: "fresh", label: "Running", tone: "live", beat: "fresh", note: null};
  }
  // Three different limits, and 0 always means it wasn't given: silence during a call, one whole call, and the whole run.
  const qaSpan = (s) => (typeof s !== "number" || !(s > 0) ? "unknown" : s < 120 || s % 60 ? `${Number(s.toFixed(1))} seconds` : `${s / 60} minutes`);
  const qaRead = () => (stateError ? Infinity : Date.now() / 1000 - state._received);
  const qaTime = (ts) => new Date(ts * 1000).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit", second: "2-digit"});
  const qaPart = (part) => (!part ? "" : part === "fit" ? "across all parts" : "part " + part);
  const qaName = (x) => [x.repo ? x.repo + (x.pr ? " #" + x.pr : "") : null, qaPart(x.part)].filter(Boolean).join(", ");
  const QA_REPO = /^[\w.-]+\/[\w.-]+$/;
  const qaLink = (x) => (x.pr && QA_REPO.test(x.repo) ? ext(qaName(x), `https://github.com/${x.repo}/pull/${x.pr}`) : qaName(x) || "unknown");
  function qaRunFacts(x) {
    const now = nowS(), p = qaPulse(x, now, qaRead()), over = p.key === "finished" || p.key === "failed", busy = x.lanes.filter((l) => l.status === "running").length;
    return [["Run ID", h("span", {class: "mono", text: x.run_id})], ["Status", p.label], [over ? "Last stage" : "Stage", `${x.stage || "unknown"}, started ${since(x.stage_started, now)}`],
      ["Last heartbeat", `${since(x.received, now)} at ${stamp(x.received)} (${p.beat})`], over ? null : ["Waiting reason", x.reason || (busy ? "see each pull request below" : "none given")],
      ["Whole-run timeout", x.run_timeout > 0 ? `${qaSpan(x.run_timeout)} for all of its work` : "unknown"], ["Run started", `${stamp(x.started)}, ${since(x.started, now)}`],
      x.dropped ? ["Steps lost", `${x.dropped}, so its activity has gaps`] : null,
      ["GitHub job", QA_REPO.test(x.job_repo || "") && /^\d+$/.test(x.job_id || "") ? ext("Open its log", `https://github.com/${x.job_repo}/actions/runs/${x.job_id}`) : "not started by GitHub Actions"]].filter(Boolean);
  }
  // One pull request, or one part of it, inside a run.
  function qaLane(l) {
    if (l.status !== "running") { const [label, tone] = qaEnd(l.outcome); return h("div", {class: "qa-lane over"}, h("span", {}, qaLink(l)), badge(label, tone)); }
    return h("div", {class: "qa-lane"}, dl([["Working on", qaLink(l)], ["Stage", `${l.stage || "unknown"}, started ${since(l.stage_started, nowS())}`], ["Waiting reason", l.reason || "none given"],
      ["Model request timeout", l.request_timeout > 0 ? `${qaSpan(l.request_timeout)} for each request, retries included` : "unknown"], ["Longest silence", l.wait_timeout > 0 ? `${qaSpan(l.wait_timeout)} without data ends an attempt` : "unknown"]]));
  }
  function qaLanes(x, most) {
    const list = [...x.lanes].sort((a, b) => (a.status === "running" ? 0 : 1) - (b.status === "running" ? 0 : 1) || a.repo.localeCompare(b.repo) || a.pr - b.pr || a.part.localeCompare(b.part));
    const shown = list.filter((l, i) => l.status === "running" || i < most);
    return [...shown.map(qaLane), list.length > shown.length ? h("p", {class: "muted", text: `${list.length - shown.length} more on this run’s own page.`}) : null];
  }
  function qaEventRow(e) {
    const lane = !!e.repo, over = e.status !== "running", [label, tone] = over && lane ? qaEnd(e.outcome) : ["", ""];
    const tag = !over ? null : lane ? label : e.status === "failed" ? "Process failed" : "Process finished";
    return h("a", {class: "feed-row qa-event", href: recordHref("qarun", e.run_id), title: new Date(e.at * 1000).toLocaleString("en-GB")},
      h("time", {class: "t", datetime: new Date(e.at * 1000).toISOString(), text: nowS() - e.at < 72000 ? qaTime(e.at) : stamp(e.at)}),
      h("span", {class: "what"}, h("b", {text: [qaName(e) || "The run", over ? "ended" : e.stage.toLowerCase()].join(": ")}), e.reason ? h("small", {text: e.reason}) : null, h("small", {class: "mono", text: e.run_id})),
      tag ? badge(tag, lane ? tone : e.status === "failed" ? "bad" : "") : null);
  }
  // Why there is nothing to show, when that isn't simply because nothing happened.
  function qaMissing(v, what) {
    if (!v || typeof v !== "object" || !v.status) return [`This Quadrahelm server doesn’t send ${what}, so whether QA is running is unknown.`, "err"];
    if (v.status === "sign_in") return [`Sign in as the administrator to see ${what}.`, ""];
    if (v.status !== "ok") return [`Quadrahelm couldn’t read its record of ${what}, so whether QA is running is unknown.`, "err"];
    return (v.runs || v.steps || []).length || v.receiving ? null : [`This Quadrahelm server isn’t set up to receive ${what}, so whether QA is running is unknown.`, "err"];
  }
  // A run read whole for its own page, joined with whatever has happened since.
  const qaWhole = new Map();
  const qaRunOf = (id) => { const kept = qaWhole.get(id), now = ((state.qa_progress || {}).runs || []).find((x) => x.run_id === id); return now || (kept && kept.run) || null; };
  function qaStepsOf(id) {
    const all = new Map(); for (const e of [...((qaWhole.get(id) || {}).steps || []), ...((state.qa_events || {}).steps || []).filter((x) => x.run_id === id)]) all.set(e.n, e);
    return [...all.values()].sort((a, b) => b.n - a.n);
  }
  async function qaReadRun(id) { const d = await api("/api/jarvis/qa/run?id=" + encodeURIComponent(id), undefined, {soft: true}); if (d.status === "ok" && d.run) qaWhole.set(id, d); }
  // Puts the new rows in only when something changed, and gives the keyboard its place back.
  function redraw(box, nodes) {
    const next = h("div", {}, nodes); if (box.dataset.drawn === next.innerHTML) return;
    const held = box.contains(document.activeElement) ? document.activeElement : null, all = "a, button", at = held ? [...box.querySelectorAll(all)].indexOf(held) : -1, href = held && held.getAttribute("href");
    box.dataset.drawn = next.innerHTML; box.replaceChildren(...next.childNodes);
    if (held) { const now = [...box.querySelectorAll(all)], to = (href && now.find((n) => n.getAttribute("href") === href)) || now[at]; if (to) to.focus({preventScroll: true}); }
  }
  // The two live panels of the QA screen. Nothing sent, nothing there and a lost connection each say so.
  function qaLive() {
    const runs = h("div"), feed = h("div"); let allRuns = false, allEvents = false;
    const mine = (x) => { if (!project || !x.repo) return true; const p = state.projects.find((v) => v.name === project); return !p || !p.repository || p.repository.toLowerCase() === x.repo.toLowerCase(); };
    const more = (text, fn) => h("button", {class: "btn", type: "button", text, on: {click: fn}});
    const elsewhere = (n, one) => n ? h("p", {class: "muted", text: `${plural(n, one)} on other projects ${n === 1 ? "is" : "are"} not shown.`}) : null;
    function draw() {
      if (!state) {
        const text = stateError ? "QA progress is unavailable: Quadrahelm can’t reach its server. " + stateError.message : "Loading QA progress…";
        for (const box of [runs, feed]) redraw(box, [stateBox(text, stateError ? "err" : "")]);
        return;
      }
      const now = nowS(), read = qaRead(), lost = read > QA_READ_OLD ? h("div", {class: "notice warn", text: `Connection lost. This is what was known ${since(state._received, Date.now() / 1000)}.`}) : null;
      const noRuns = qaMissing(state.qa_progress, "QA progress"), noSteps = qaMissing(state.qa_events, "QA activity");
      if (noRuns) redraw(runs, [stateBox(...noRuns)]);
      else {
        const all = state.qa_progress.runs, list = all.filter((x) => !x.lanes.length || x.lanes.some(mine)).map((x) => ({...x, lanes: x.lanes.filter(mine)})), rank = {fresh: 0, unread: 0, stale: 1, unknown: 1};
        const key = (x) => (now - x.received > QA_LONG_SILENT ? 2 : rank[qaPulse(x, now, read).key] ?? 2);      // a run that was cut off never says so: after an hour it is history
        const open = list.filter((x) => key(x) < 2).sort((a, b) => key(a) - key(b) || b.received - a.received), over = list.filter((x) => key(x) === 2), shown = allRuns ? over : over.slice(0, 5);
        redraw(runs, [lost, ...open.map((x) => { const p = qaPulse(x, now, read); return h("article", {class: "qa-run", "aria-label": "QA run " + x.run_id},
            h("header", {}, h("a", {class: "mono", href: recordHref("qarun", x.run_id), text: x.run_id}), badge(p.label, p.tone)), p.note ? h("p", {class: "muted", text: p.note}) : null, dl(qaRunFacts(x).filter(([k]) => k !== "Run ID" && k !== "Status")), ...qaLanes(x, 6)); }),
          !all.length ? stateBox("No QA run has reported here in the last 30 days. If QA did run, its reports haven’t arrived.") : !list.length ? stateBox("No QA run on this project has reported here in the last 30 days.") : !open.length ? h("p", {class: "muted", text: "No QA run is reporting now."}) : null,
          over.length ? h("h3", {text: "Earlier runs"}) : null, over.length ? h("p", {class: "muted", text: "“Process finished” only means the QA job ended. It is not a QA pass."}) : null,
          h("div", {class: "drows"}, shown.map((x) => { const p = qaPulse(x, now, read), n = new Set(x.lanes.map((l) => l.repo + "#" + l.pr)).size; return drillRow(recordHref("qarun", x.run_id), x.run_id, [p.note, n ? plural(n, "pull request") + " looked at." : null, `Last heartbeat ${since(x.received, now)}.`].filter(Boolean).join(" "), badge(p.label, p.tone)); })),
          over.length > shown.length ? more(`Show all ${over.length} earlier runs`, () => { allRuns = true; draw(); }) : null, elsewhere(all.length - list.length, "run")]);
      }
      if (noSteps) redraw(feed, [stateBox(...noSteps)]);
      else {
        const all = state.qa_events.steps, list = all.filter(mine), shown = allEvents ? list : list.slice(0, 20);
        redraw(feed, [lost && lost.cloneNode(true), list.length ? null : stateBox(all.length ? "No QA activity on this project is in the latest steps." : "No QA activity has reached Quadrahelm in the last 30 days. If QA did run, its reports haven’t arrived."), ...shown.map(qaEventRow),
          list.length > shown.length ? more(`Show ${list.length - shown.length} earlier steps`, () => { allEvents = true; draw(); }) : null,
          state.qa_events.truncated ? h("p", {class: "muted", text: `These are the latest ${all.length} steps. Open a run to see all of its own.`}) : null, elsewhere(all.length - list.length, "step")]);
      }
    }
    // Asked for more often while this screen is open; ages move on between answers.
    const ask = setInterval(() => { if (!document.hidden) refresh(); }, 10000), tick = setInterval(draw, 5000);
    return {runs, feed, draw, stop() { clearInterval(ask); clearInterval(tick); }};
  }

  // ---- QA reviews (runtime/qa_board.py): read from GitHub on opening, never stored
  const QA_STATE = {passed: ["Passed", "good"], changes: ["Changes needed", "bad"], advisory: ["Passed, you confirm", "warn"],
    person: ["You decide", "warn"], reviewing: ["Reviewing now", "live"], unfinished: ["Didn’t finish", "warn"],
    outdated: ["New version, not reviewed", "warn"], not_reviewed: ["Not reviewed", ""], unknown: ["Couldn’t read", "warn"]};
  const QA_FILTERS = {
    all: ["All open", () => true],
    changes: ["Changes needed", (p) => p.state === "changes"],
    passed: ["Passed", (p) => p.state === "passed" || p.state === "advisory"],
    waiting: ["No verdict on this version", (p) => !["changes", "passed", "advisory"].includes(p.state)],
  };
  PAGES.qa = {
    title: "QA reviews", nav: "tasks",
    mount(root, r) {
      const f = QA_FILTERS[r.q.get("f")] ? r.q.get("f") : "all";
      let q = (r.q.get("q") || "").toLowerCase(), data = null, gone = false;
      const head = h("div", {class: "toolbar"}), say = h("p", {class: "muted", role: "status"}), count = h("div", {class: "count-line"}), tbody = h("tbody");
      const again = h("button", {type: "button", class: "btn", text: "Refresh", on: {click: () => load()}});
      const live = qaLive();
      root.append(panel("QA runs", {note: "what the QA process reports", cls: "qa-runs"}, live.runs), panel("QA activity", {note: "live, newest first", cls: "qa-feed"}, live.feed), h("h2", {class: "qa-results", text: "Results by pull request"}),
        h("p", {class: "lede", text: "Read from QA’s comments on GitHub. This page starts no review. Code and findings stay on GitHub: open a pull request to read them."}), head,
        h("div", {class: "toolbar"}, searchBox("Search by number or title…", q, (v) => { q = v; draw(); }), again), say, count,
        h("div", {class: "glass table-wrap"}, h("table", {class: "data responsive"}, h("thead", {}, h("tr", {}, ["Pull request", "QA result", "Open findings", "Reviewed by", "QA cost", "Reviewed"].map((x) => h("th", {text: x})))), tbody)));
      function findings(p) {
        if (!p.findings || p.state === "unknown") return "—";
        const n = p.findings.blocking + p.findings.other;
        return !n ? "none" : `${p.findings.blocking} blocking, ${p.findings.other} other`;
      }
      function draw() {
        if (!data) return;
        const all = data.projects.flatMap((v) => v.pulls.map((p) => ({...p, project: v.project})));
        const counts = Object.fromEntries(Object.entries(QA_FILTERS).map(([k, [, fn]]) => [k, all.filter(fn).length]));
        head.replaceChildren(filterChips("qa", QA_FILTERS, f, counts));
        const list = all.filter(QA_FILTERS[f][1]).filter((p) => !q || `#${p.number} ${p.title} ${p.project}`.toLowerCase().includes(q));
        const notes = data.projects.map((v) => v.status === "unavailable" ? `${v.project}’s pull requests couldn’t be read from GitHub. Check that this host’s read token covers that repository.`
          : v.status === "not authorised" ? `${v.project} isn’t set up on this host.` : [v.complete === false ? `${v.project} has more open pull requests than are listed here.` : null,
            v.waiting ? `${plural(v.waiting, "pull request")} on ${v.project} not read yet: press Refresh in a minute.` : null,
            v.unread ? `QA’s comments on ${plural(v.unread, "pull request")} in ${v.project} couldn’t be read in full: open them on GitHub.` : null].filter(Boolean).join(" "));
        if (data.signatures !== "checked") notes.push("QA’s signatures aren’t checked on this host, so confirm a result on GitHub before relying on it.");
        say.textContent = notes.filter(Boolean).join(" ");
        const read = data.projects.some((v) => v.status === "connected");
        count.textContent = read ? `${plural(list.length, "pull request")} · ${QA_FILTERS[f][0].toLowerCase()}` : "";
        tbody.replaceChildren(...list.map((p) => {
          const [label, tone] = QA_STATE[p.state] || QA_STATE.unknown;
          const old = p.state !== p.last_verdict && p.last_verdict && QA_STATE[p.last_verdict];
          return h("tr", {},
            h("td", {class: "title-cell"}, h("b", {}, h("a", {class: "gh", href: p.url, target: "_blank", rel: "noopener noreferrer", title: "Open on GitHub", text: `#${p.number} ${p.title}`})), h("div", {class: "muted", text: p.project + (p.draft ? " · draft" : "")})),
            h("td", {"data-label": "QA result"}, badge(label, tone), old ? h("div", {class: "muted", text: "Earlier version: " + old[0].toLowerCase()}) : p.person_decides && p.state !== "person" ? h("div", {class: "muted", text: "QA has stopped; you decide"}) : null),
            h("td", {"data-label": "Open findings", text: findings(p)}),
            h("td", {"data-label": "Reviewed by", title: p.model || null}, p.vendor ? vendorName(vendorOf({vendor: p.vendor}) || p.vendor) : "—"),
            h("td", {"data-label": "QA cost", class: "mono", text: p.cost_usd == null ? "unknown" : "$" + p.cost_usd.toFixed(2)}),
            h("td", {"data-label": "Reviewed", text: p.reviewed_at ? ago(p.reviewed_at) : "—"}));
        }));
        if (!list.length) tbody.append(h("tr", {}, h("td", {colspan: "6", class: "muted", text: read ? "No pull requests match." : "Nothing could be read."})));
      }
      async function load() {
        again.disabled = true; say.textContent = "Reading QA’s results from GitHub…";
        try { data = await api("/api/jarvis/qa" + (project ? "?project=" + encodeURIComponent(project) : ""), undefined, {soft: true}); if (!gone) draw(); }
        catch (err) { if (!gone) say.textContent = err.status === 401 ? "Sign in as the administrator to see QA’s results." : "Couldn’t read QA’s results: " + err.message; }
        finally { again.disabled = false; }
      }
      load();
      return {update: live.draw, leave: () => { gone = true; live.stop(); }};
    },
  };

  // ---- Runs
  PAGES.runs = {
    title: "Runs", nav: "tasks",
    mount(root, r) {
      const f = RUN_FILTERS[r.q.get("f")] ? r.q.get("f") : "all";
      const w = r.q.get("w") === "24h" ? "24h" : "all";
      let q = (r.q.get("q") || "").toLowerCase();
      const head = h("div", {class: "toolbar"}), notice = h("div"), count = h("div", {class: "count-line"}), tbody = h("tbody");
      const winSel = h("select", {"aria-label": "Time window", on: {change: (e) => go(link("runs", {f, w: e.target.value, q}))}},
        h("option", {value: "all", text: "All recent"}), h("option", {value: "24h", text: "Last 24 hours"}));
      winSel.value = w;
      root.append(head, h("div", {class: "toolbar"}, searchBox("Search runs by job, workflow or issue…", q, (v) => { q = v; draw(); }), winSel), notice, count,
        h("div", {class: "glass table-wrap"}, h("table", {class: "data responsive"}, h("thead", {}, h("tr", {}, ["Job", "Result", "Task", "Started", "Duration", "Log"].map((x) => h("th", {text: x})))), tbody)));
      function draw() {
        if (!needState(tbody)) return;
        const unavailable = Object.entries(state.sources.actions || {}).filter(([, v]) => v !== "connected").map(([k]) => k);
        const repos = state.projects.filter((x) => x.repository && x.status !== "not authorised" && (!project || x.name === project));
        notice.replaceChildren(...(unavailable.length ? [h("div", {class: "notice warn", text: `Runs could not be read for ${unavailable.join(", ")}. Those projects are missing below, not empty.`})] : []),
          h("p", {class: "muted"}, "Full history: ", ...repos.flatMap((x, i) => [i ? " · " : "", ext(`${x.name} Actions`, `https://github.com/${x.repository}/actions`)])));
        const all = runs().filter((x) => within(x.completed || x.started, w));
        const counts = Object.fromEntries(Object.entries(RUN_FILTERS).map(([k, [, fn]]) => [k, all.filter(fn).length]));
        head.replaceChildren(filterChips("runs", RUN_FILTERS, f, counts, {w}));
        const list = all.filter(RUN_FILTERS[f][1]).filter((x) => !q || `${x.name} ${x.workflow} #${x.issue || ""} ${x.project}`.toLowerCase().includes(q));
        count.textContent = `${plural(list.length, "job")} · ${RUN_FILTERS[f][0].toLowerCase()}${w === "24h" ? " · last 24 hours" : ""}. Quadrahelm reads jobs from the 20 latest workflow runs that are active or finished in the last 3 hours; older runs are on GitHub.`;
        tbody.replaceChildren(...list.map((x) => {
          const task = x.issue ? state.tasks.find((t) => t.project === x.project && t.number === x.issue) : null;
          const result = x.conclusion || x.status || "unknown";
          const dur = x.started && x.completed ? Math.round((x.completed - x.started) / 60) + " min" : x.started && ACTIVE_RUN.includes(x.status) ? "running " + ago(x.started).replace(" ago", "") : "—";
          return h("tr", {},
            h("td", {class: "title-cell"}, h("a", {class: "rec", href: recordHref("run", x.id), text: x.name}), h("div", {class: "muted", text: `${x.workflow} · ${x.project}${x.event ? " · " + x.event : ""}`})),
            h("td", {"data-label": "Result"}, badge(result, result === "success" ? "good" : result === "failure" ? "bad" : ACTIVE_RUN.includes(result) ? "live" : "")),
            h("td", {"data-label": "Task"}, task ? h("a", {href: taskHref(task), text: `#${task.number}`}) : x.issue ? ghA(`#${x.issue}`, repoOf(x.project), x.issue) : "queue housekeeping"),
            h("td", {"data-label": "Started", text: x.started ? stamp(x.started) : "unknown"}),
            h("td", {"data-label": "Duration", text: dur}),
            h("td", {"data-label": "Log"}, ext("Open log", x.url)));
        }));
        if (!list.length) tbody.append(h("tr", {}, h("td", {colspan: "6", class: "muted", text: "No runs match."})));
      }
      return {update: draw};
    },
  };

  // ---- Learning: is the workforce getting better?
  PAGES.learning = {
    title: "Learning",
    mount(root) {
      const charts = h("div"), fails = h("div"), effect = h("div"), lessons = h("div", {}, stateBox("Loading lessons…")), note = h("p", {class: "muted"});
      // As drawn: the lessons first; the trends that were here stay below.
      root.append(panel("Lessons", {more: ["Open collective memory", "#/memory"]}, lessons), note,
        panel("Build pass rate by vendor", {}, h("p", {class: "muted", text: "Share of ended builds the builder finished with tests passing, per week (independent review comes after). A dashed column means fewer than 5 builds that week, too few for a rate."}), charts),
        panel("Do lessons help?", {note: "tasks whose builder got confirmed lessons, against tasks whose builder got none"}, effect),
        panel("Why builds failed", {}, fails),
        panel("Cost per finished task", {}, h("p", {class: "muted", text: "Unknown until cost tracking is switched on (the ingest settings in docs/hosting.md). It is not shown as zero."})));
      const short = (w) => w.slice(5).replace("-", "/");
      function draw() {
        if (!needState(charts)) return;
        const L = state.learning;
        if (!L) { charts.replaceChildren(stateBox("This host's Quadrahelm doesn't report learning data yet.")); effect.replaceChildren(stateBox("This host's Quadrahelm doesn't report this yet.")); return; }
        note.textContent = L.note;
        const E = L.lessons_effect;
        if (E) {
          const side = (label, x) => h("article", {class: "glass stat"}, h("h3", {text: label}),
            h("div", {class: "big mono", text: x.pass_rate == null ? "unknown" : Math.round(x.pass_rate * 100) + "%"}),
            h("small", {text: x.ended ? `${x.passed} of ${x.ended} first builds finished` + (x.pass_rate == null ? `; a rate needs 5` : "") : "no builds yet"}));
          effect.replaceChildren(h("div", {class: "card-grid"}, side("With lessons", E.with), side("Without lessons", E.without)),
            h("p", {class: "muted", text: "Each task's first build over the weeks shown: did the builder finish (tests passing) before review? Lessons are only those a person confirmed, chosen by how closely they match the task, so this shows a pattern, not proof that lessons caused it. Unknown until each side has 5 tasks."}));
        } else effect.replaceChildren(stateBox("This host's Quadrahelm doesn't report this yet."));
        charts.replaceChildren(L.vendors.length ? h("div", {class: "learn-grid"}, L.vendors.map((v) => {
          const total = v.weeks.reduce((n, w) => n + w.ended, 0), passed = v.weeks.reduce((n, w) => n + w.passed, 0);
          const latest = [...v.weeks].reverse().find((w) => w.pass_rate !== null);
          return h("article", {class: "glass stat"},
            h("h3", {text: v.vendor}),
            h("div", {class: "big", text: latest ? Math.round(latest.pass_rate * 100) + "%" : "—"}),
            h("small", {text: latest ? `week of ${latest.week} · ${passed} of ${total} builds passed over ${L.weeks.length} weeks` : `${passed} of ${total} builds passed · too few for a weekly rate yet`}),
            h("div", {class: "learn-chart", role: "img", "aria-label": `${v.vendor} weekly build pass rate`}, v.weeks.map((w) => w.pass_rate === null
              ? h("div", {class: "learn-col none", title: `Week of ${w.week}: ${w.ended} ended builds, too few for a rate`})
              : h("div", {class: "learn-col", style: `height:${Math.max(4, Math.round(w.pass_rate * 100))}%`, title: `Week of ${w.week}: ${Math.round(w.pass_rate * 100)}% (${w.passed} passed, ${w.rejected} rejected, ${w.failed} failed)`}))),
            h("div", {class: "learn-axis"}, v.weeks.map((w) => h("span", {text: short(w.week)}))));
        })) : stateBox("No builds recorded in the last 8 weeks."));
        const kinds = L.failure_kinds.concat(["other"]).filter((k) => L.failures.some((w) => w[k]));
        fails.replaceChildren(kinds.length ? h("div", {class: "table-wrap"}, h("table", {class: "data"},
          h("thead", {}, h("tr", {}, [h("th", {text: "Reason"}), ...L.weeks.map((w) => h("th", {text: short(w)})), h("th", {text: "Total"})])),
          h("tbody", {}, kinds.map((k) => h("tr", {}, [h("td", {text: k}), ...L.failures.map((w) => h("td", {text: w[k] || ""})),
            h("td", {text: L.failures.reduce((n, w) => n + (w[k] || 0), 0)})]))))) : h("p", {class: "muted", text: "No failed builds in the last 8 weeks."}));
      }
      api("/api/jarvis/memory").then((m) => {
        if (m.status !== "connected") { lessons.replaceChildren(h("p", {class: "muted", text: m.reason || "Lessons are unavailable on this host."})); return; }
        const count = (pred) => m.lessons.filter(pred).length;
        lessons.replaceChildren(
          h("div", {class: "card-grid"},
            h("article", {class: "glass stat"}, h("h3", {text: "Recorded"}), h("div", {class: "big", text: m.lessons.length})),
            h("article", {class: "glass stat"}, h("h3", {text: "Confirmed by you"}), h("div", {class: "big", text: count((l) => l.status === "validated")})),
            h("article", {class: "glass stat"}, h("h3", {text: "From failures"}), h("div", {class: "big", text: count((l) => l.kind === "failure")}))),
          m.lessons.length ? h("ul", {class: "items"}, m.lessons.slice(0, 5).map((l) => h("li", {}, h("div", {class: "item"},
            badge(l.kind + " · " + l.status, l.status === "validated" ? "good" : ""), h("div", {text: l.text}))))) : h("p", {class: "muted", text: "No lessons yet. They're recorded after corrected reviews and failed tasks, and reach the agents once you give them a thumbs-up."}));
      }).catch((err) => lessons.replaceChildren(h("p", {class: "muted", text: "Lessons couldn't be loaded: " + err.message})));
      return {update: draw};
    },
  };

  // ---- Journal
  PAGES.journal = {
    title: "Journal", nav: "tasks",
    mount(root, r) {
      const f = JOURNAL_FILTERS[r.q.get("f")] ? r.q.get("f") : "all";
      const w = r.q.get("w") === "24h" ? "24h" : "all";
      const agent = r.q.get("agent") || "";
      let q = (r.q.get("q") || "").toLowerCase();
      const head = h("div", {class: "toolbar"}), count = h("div", {class: "count-line"}), tbody = h("tbody"), notice = h("div");
      const winSel = h("select", {"aria-label": "Time window", on: {change: (e) => go(link("journal", {f, w: e.target.value, agent, q}))}},
        h("option", {value: "all", text: "All records"}), h("option", {value: "24h", text: "Last 24 hours"}));
      winSel.value = w;
      const agentSel = h("select", {"aria-label": "Agent", on: {change: (e) => go(link("journal", {f, w, agent: e.target.value, q}))}}, h("option", {value: "", text: "Any agent"}));
      root.append(head, h("div", {class: "toolbar"}, searchBox("Search by task, agent or findings…", q, (v) => { q = v; draw(); }), winSel, agentSel), notice, count,
        h("div", {class: "glass table-wrap"}, h("table", {class: "data responsive"}, h("thead", {}, h("tr", {}, ["When", "Agent", "Record", "Task", "Tests"].map((x) => h("th", {text: x})))), tbody)));
      function draw() {
        if (!needState(tbody)) return;
        notice.replaceChildren(h("p", {class: "muted", text: "Journal: " + state.sources.journal + "."}));
        if (agentSel.options.length === 1) { agents().forEach((a) => agentSel.append(h("option", {value: a.peer, text: a.label}))); agentSel.value = agent; }
        const all = journal().filter((x) => within(x.ts, w) && (!agent || x.peer === agent));
        const counts = Object.fromEntries(Object.entries(JOURNAL_FILTERS).map(([k, [, fn]]) => [k, all.filter(fn).length]));
        head.replaceChildren(filterChips("journal", JOURNAL_FILTERS, f, counts, {w, agent}));
        const qq = q.replace(/^#/, "");
        const list = all.filter(JOURNAL_FILTERS[f][1]).filter((x) => !q || (q.startsWith("#") ? String(x.number) === qq : `#${x.number} ${x.title} ${x.peer} ${x.findings || ""}`.toLowerCase().includes(q)));
        count.textContent = `${plural(list.length, "record")} · ${JOURNAL_FILTERS[f][0].toLowerCase()}${w === "24h" ? " · last 24 hours" : ""}${agent ? " · " + agent : ""}`;
        tbody.replaceChildren(...list.slice(0, 400).map((x) => {
          const own = recordHref("journal", journalKey(x)), tr = h("tr", {},
            h("td", {"data-label": "When"}, h("a", {class: "rec", href: own, text: stamp(x.ts)})),
            h("td", {"data-label": "Agent"}, (() => { const v = vendorOf({peer: x.peer}); return h("a", {href: agentHref(x.peer), class: "who-link", title: x.peer}, v ? vav(v, 22) : null, h("span", {text: agentName(x.peer)})); })()),
            h("td", {"data-label": "Record"}, badge(`${x.action} ${x.function}`, x.action === "rejected" ? "bad" : x.action === "passed" ? "good" : ""), x.stage === "review:2" && x.action === "passed" ? " verified" : "", x.findings ? h("div", {class: "muted", text: x.findings.slice(0, 160) + (x.findings.length > 160 ? "…" : "")}) : null),
            h("td", {class: "title-cell"}, h("a", {class: "rec", href: taskHrefN(x.project, x.number), text: `#${x.number} ${x.title}`})),
            h("td", {"data-label": "Tests", text: x.tests_passed === true ? "passed" : x.tests_passed === false ? "failed" : "not reported"}));
          rowLink(tr, own);
          return tr;
        }));
        if (!list.length) tbody.append(h("tr", {}, h("td", {colspan: "5", class: "muted", text: "No records match."})));
      }
      return {update: draw};
    },
  };

  // ---- Ledger
  // The approved Spend board's four headline boxes. Figures this host cannot
  // know stay "unknown", never zero.
  function spendTiles(led) {
    // Scoped to the project picker: the project's own spend, budget and merges,
    // or everything with the overall budget. Unknown stays unknown.
    const ok = led && led.status === "connected";
    const pRow = ok && project ? led.projects.find((p) => p.project === project) : null;
    const week = !ok ? null : project ? {committed_usd: pRow ? pRow.committed_usd || 0 : 0} : led.windows.week;
    const capRow = ok ? led.budgets.find((b) => b.window === "week" && b.scope === (project ? "project:" + project : "overall")) : null;
    const since = nowS() - 7 * 86400;
    const totals = state && pullTotals(), merged = totals ? totals.merged.filter((t) => isoTs(t) >= since).length : null;
    const redone = state ? journal().filter((r) => (r.action === "rejected" || r.action === "failed") && (r.ts || 0) >= since).length : null;
    const tile = (label, value, note, href) => h(href ? "a" : "article", {class: "glass stat", href}, h("h3", {text: label}), h("div", {class: "big mono", text: value}), h("small", {text: note}));
    return h("div", {class: "card-grid"},
      tile("This week", week ? usd(week.committed_usd) : "unknown", (!week ? "this host has not received the ledger" : capRow ? `of ${usd(capRow.limit_usd)} ${project ? "for " + project : "overall"}` : `no weekly budget set${project ? " for " + project : ""}`) + guessed(week)),
      tile("Per merged change", week && merged ? usd(week.committed_usd / merged) : "unknown", merged == null ? "merges couldn’t be counted" : merged ? `${plural(merged, "change")} merged in 7 days` : "no change merged in 7 days"),
      tile("Failed or redone", redone == null ? "unknown" : String(redone), redone == null ? "work not loaded yet" : "rejected or failed attempts in 7 days, counted, never hidden", link("journal", {f: "rejected"})),
      tile("Key limit left", "unknown", "set at OpenRouter, unchanged; not read here"));
  }

  PAGES.ledger = {
    title: "Spend",
    mount(root) {
      const body = h("div", {class: "stack"}, stateBox("Loading the ledger…"));
      root.append(body);
      loadControl(true).then(draw);
      function draw() {
        if (!control) { body.replaceChildren(stateBox(controlError || "The ledger is unavailable.", "", h("a", {class: "btn", href: link("admin"), text: "Open Control Centre"}))); return; }
        const led = control.ledger;
        if (led.status !== "connected") {
          body.replaceChildren(spendTiles(led), h("div", {class: "notice warn"}, "Spending is unknown: this host has not received the runtime ledger, so no figure is shown rather than a zero. ",
            "The hosted runners send it when telemetry ingest is configured (see docs/hosting.md)."),
            panel("Budgets", {}, h("p", {class: "muted", text: Object.keys((control.control.state || {}).budgets || {}).length ? "Budgets are configured; utilisation needs the ledger." : "No budgets configured. Provider limits still apply."}),
              h("a", {class: "btn", href: link("admin"), text: "Manage budgets in Control Centre"})));
          return;
        }
        const win = (name, w, key) => h("a", {class: "glass stat", href: link("calls", {w: key}), "aria-label": `${name}: ${usd(w.committed_usd)}. Show the calls`}, h("h3", {text: name}), h("div", {class: "big mono", text: usd(w.committed_usd)}),
          h("small", {text: `${w.calls} calls`}),
          h("small", {class: "stat-detail", text: `actual ${usd(w.actual_usd)} · estimated ${usd(w.estimated_usd)} · reserved ${usd(w.reserved_usd)}${w.unpriced_calls ? ` · ${w.unpriced_calls} unpriced` : ""}`}));
        // As drawn on the approved Spend board: totals, then by project and by
        // model side by side; budgets and every model figure kept below.
        const lim = (scope) => led.budgets.find((b) => b.window === "week" && (b.scope === scope || b.scope === "project:" + scope));
        // One scale for every bar (the largest of spend and limits); the limit is shown as text.
        const maxP = Math.max(1, ...led.projects.map((p) => Math.max(p.committed_usd || 0, (lim(p.project) || {}).limit_usd || 0)));
        const byProject = led.projects.length ? led.projects.map((p) => { const b = lim(p.project), fill = h("i");
          fill.style.width = Math.max(1, Math.min(100, Math.round(100 * (p.committed_usd || 0) / maxP))) + "%";
          return h("a", {class: "sp-row", href: link("calls", {project: p.project})}, h("b", {text: p.project}), h("span", {class: "sp-bar"}, fill), h("span", {class: "mono muted", text: `${usd(p.committed_usd)}${b ? " / " + usd(b.limit_usd) : ""} · ${p.calls} calls`})); })
          : [h("p", {class: "muted", text: "No project spend this week."})];
        // Calls no project can be charged for, such as the assistant's own answers.
        const loose = led.windows.week.calls - led.projects.reduce((n, p) => n + p.calls, 0);
        if (loose > 0) byProject.push(h("div", {class: "sp-row"}, h("b", {text: "no project"}), h("span", {class: "sp-bar"}), h("span", {class: "mono muted", text: `${usd(Math.max(0, led.windows.week.committed_usd - led.projects.reduce((n, p) => n + (p.committed_usd || 0), 0)))} · ${plural(loose, "call")}`})));
        const byModel = led.models.length ? h("div", {class: "table-wrap"}, h("table", {class: "data responsive"}, h("thead", {}, h("tr", {}, ["Model", "Spend", "Calls", "Error rate", "p50"].map((x) => h("th", {text: x})))),
            h("tbody", {}, led.models.map((m) => { const v = vendorOf({vendor: String(m.model).split("/")[0]});
              return h("tr", {}, h("td", {}, h("span", {class: "who-link"}, v ? vav(v, 24) : null, h("a", {class: "rec mono", href: link("calls", {model: m.model}), text: m.model}))), h("td", {"data-label": "Spend", class: "mono", text: usd(m.committed_usd)}), h("td", {"data-label": "Calls", text: m.calls}),
              h("td", {"data-label": "Error rate", text: m.error_rate == null ? "unknown" : Math.round(m.error_rate * 100) + "%"}), h("td", {"data-label": "p50", text: m.p50_seconds == null ? "unknown" : m.p50_seconds + " s"})); }))))
          : h("p", {class: "muted", text: "No model calls this week."});
        body.replaceChildren(
          spendTiles(led),
          h("div", {class: "grid-2"}, panel("By project", {note: "this week"}, ...byProject), panel("By model", {note: "this week"}, byModel)),
          panel("Budgets", {more: ["Change in Control Centre", link("admin")]}, led.budgets.length ? h("ul", {class: "items"}, led.budgets.map((b) => h("li", {}, h("div", {class: "item"},
            h("b", {text: `${b.scope} · ${b.window}`}), h("div", {class: "meter"}, h("i", {style: `width:${Math.min(100, Math.round((b.utilisation || 0) * 100))}%`})),
            h("small", {text: `${usd(b.committed_usd)} of ${usd(b.limit_usd)} · ${usd(b.remaining_usd)} left`}))))) : h("p", {class: "muted", text: "No budgets configured. Provider limits still apply."})),
          // Kept from before the redesign: every time window, with its detail.
          panel("By time window", {}, h("div", {class: "card-grid"}, win("This week", led.windows.week, "week"), win("Today", led.windows.day, "day"), win("This hour", led.windows.hour, "hour"), win("This month", led.windows.month, "month"))),
        );
      }
      return {update: () => {}};
    },
  };

  // ---- Controls
  PAGES.controls = {
    title: "Safety", nav: "settings",
    mount(root) {
      const body = h("div", {class: "stack"}, stateBox("Loading controls…"));
      root.append(body);
      loadControl(true).then(draw);
      function draw() {
        if (!control) { body.replaceChildren(stateBox(controlError || "Controls are unavailable.")); return; }
        const s = control.control.state;
        const level = control.status.level;
        const paused = s ? [...Object.entries(s.projects || {}).filter(([, v]) => v.paused).map(([k]) => "project " + k), ...Object.entries(s.agents || {}).filter(([, v]) => v.paused).map(([k]) => "agent " + k)] : [];
        body.replaceChildren(
          h("div", {class: "notice " + (level === "good" ? "" : level === "warning" ? "warn" : "bad")}, h("b", {text: control.status.label}),
            ` · control version ${control.control.version ?? "unknown"} · hosted runners: ${control.publication.status}${control.publication.status === "not configured" ? " (changes here do not reach hosted runners yet)" : ""}`),
          h("div", {class: "grid-2"},
            panel("Switches", {}, s ? dl([["Master kill switch", s.master_stop ? badge("ON: all development stopped", "bad") : badge("off", "good")],
              ["All LLM requests", s.llm_stop ? badge("disabled", "bad") : badge("allowed", "good")],
              ["Unregistered models", s.unlisted_models === "deny" ? "refused" : "allowed"],
              ["Paused scopes", paused.join(", ") || "none"],
              ["Per-task limit", s.limits && s.limits.per_task_usd != null ? usd(s.limits.per_task_usd) : "not set"]]) : h("p", {class: "muted", text: "Control state is unverifiable, so execution fails closed."}),
              h("div", {class: "btn-row", style: "margin-top:12px"}, h("button", {class: "btn danger", type: "button", text: "Emergency stop…", on: {click: () => ask("emergency stop")}}),
                h("a", {class: "btn", href: link("admin"), text: "Change controls in Control Centre"}))),
            panel("Cancellation requests", {}, dl([["Outstanding", (control.cancellations || []).filter((c) => !c.acknowledged_at).length], ["Total", (control.cancellations || []).length]]))),
          panel("Audit trail", {note: "every control change, newest first"}, control.history.length ? h("ul", {class: "timeline"}, control.history.slice(0, 30).map((x) =>
            h("li", {}, h("time", {text: stamp(x.ts)}), h("span", {text: `v${x.version} · ${x.actor}: ${x.reason}${Object.keys(x.change || {}).length ? " · " + Object.keys(x.change).join(", ") : ""}`})))) : h("p", {class: "muted", text: "No changes recorded."})),
        );
      }
      return {update: () => {}};
    },
  };

  // ---- Guide: how to run Quadrahelm, written for the person at the dashboard.
  // Agents keep it in step with docs/writing-agent-tasks.md and docs/troubleshooting.md.
  PAGES.guide = {
    title: "Guide", nav: "guide",
    mount(root) {
      // Governing docs live in Ledger's Lab, not whichever connected project is listed first.
      const repo = "LedgersLabAI/ledgerslab";
      const doc = (name) => h("a", {href: `https://github.com/${repo}/blob/main/docs/${name}`, target: "_blank", rel: "noopener noreferrer", text: name});
      const li = (head, ...rest) => h("li", {}, h("b", {text: head + " "}), ...rest);
      const pause = (cls, what, fix) => h("tr", {}, h("td", {}, h("code", {text: cls})), h("td", {text: what}), h("td", {text: fix}));
      root.append(
        h("div", {class: "grid-2"},
          panel("Give the agents work", {note: "a task is a GitHub issue the queue picks up"}, h("ol", {class: "steps-list"},
            li("Write the issue.", "One small, testable change: name the files, the tests and how to tell it is done. Agents may only edit the Control Tower files, their tests and documentation, so anything else needs a person."),
            li("Set the budget.", "A line on its own saying ", h("code", {text: "Budget: $5"}), " (capped at $1000), or a ", h("code", {text: "size:small"}), " / ", h("code", {text: "size:medium"}), " / ", h("code", {text: "size:large"}), " label ($5 / $15 / $40)."),
            li("Release it.", "Add the labels ", h("code", {text: "agent-task"}), " and ", h("code", {text: "ready"}), ". The next sweep picks it up; ", h("code", {text: "priority"}), " jumps the queue, ", h("code", {text: "depends on #N"}), " in the body makes it wait."),
            li("Stay out of the way.", "Editing the issue's title or body after work starts makes it a new task; to raise money, change only the Budget line's number."))),
          panel("Or give a mission", {note: "plain words, no GitHub"}, h("p", {}, "On ", h("a", {href: link("projects"), text: "Projects"}), ", pick a connected repository and say what you want in a sentence. Quadrahelm plans the tasks, shows you the plan, and runs it when you press Go. Suggestions the agents make for themselves appear under ", h("a", {href: link("needs-you"), text: "Needs you"}), " → Proposed, where you approve or dismiss them."))),
        h("div", {class: "grid-2"},
          panel("What runs without you", {}, h("ul", {class: "plain"},
            li("Build → review → red team → final check.", "Three model vendors, and no model ever reviews its own work. Verified agent work merges into staging automatically. A person approves and merges into main."),
            li("The QA agent.", "Once a pull request into staging has green tests, an independent vendor reviews it and posts a checklist; a different vendor fixes; a third signs off. It spends at most $3 per pull request, and every cent (known or reserved) is in a signed record on the pull request."),
            li("Spending.", "Only code merged to main spends money, inside the weekly budget. Unknown is never zero: an unmeasured cost counts at its worst case."))),
          panel("When something pauses", {note: "common pauses and what to do with the needs-human label"},
            h("p", {class: "muted"}, "For other pause codes, see ", doc("troubleshooting.md"), "."),
            h("table", {class: "guide-table"}, h("thead", {}, h("tr", {}, h("th", {text: "Pause"}), h("th", {text: "What it means"}), h("th", {text: "What you do"}))), h("tbody", {},
              pause("budget", "The task spent its budget.", "Raise the Budget: $N line, then remove needs-human; it resumes at the same stage."),
              pause("stage-stalled", "A reviewer, the red team or the final verifier could not finish or hand over.", "If the task budget is spent, raise only the Budget amount, then remove needs-human. Otherwise leave needs-human in place and open a narrower issue. Closing the PR yourself blocks the original task."),
              pause("builders-exhausted", "No builder finished with passing tests.", "For a task limit, raise only the Budget amount. For a weekly limit, wait for the reset. Then remove needs-human. If no eligible builder remains, narrow or split the work. With no branch or PR, edit the issue and remove needs-human to start a new journal. Otherwise leave needs-human in place and open a new issue."),
              pause("pr-mismatch", "The task's pull request no longer matches its journal (often an edited issue).", "Restore the original issue text and check the branch and PR match the journal before removing needs-human. Closing the PR yourself blocks the task."),
              pause("runtime-error", "Something broke mid-run.", "Read the pause comment, review the branch and PR, then remove needs-human when safe to resume."))))),
        panel("The fine print", {}, h("p", {class: "muted"}, "The full rules live in the repository: ", doc("writing-agent-tasks.md"), " (what agents can finish), ", doc("autonomous.md"), " (how the queue works), ", doc("troubleshooting.md"), " (every pause and code), and ", doc("quadrahelm-qa.md"), " (the QA agent). This page summarises the queue’s recovery checks.")));
      return {update: () => {}};
    },
  };

  // ---- Missions
  PAGES.missions = {
    title: "Missions", nav: "projects",
    mount(root) {
      const app = h("p", {class: "muted"}), tenants = h("ul", {class: "items"}), list = h("ul", {class: "items"}), detail = h("section", {class: "glass panel", hidden: true});
      const install = h("a", {class: "primary", target: "_blank", rel: "noopener", hidden: true, text: "Connect a repository on GitHub ↗"});
      const sync = h("button", {class: "btn", type: "button", hidden: true, text: "Refresh connections"});
      const repo = h("select", {id: "ms-repo", required: true}), text = h("textarea", {id: "ms-text", rows: "3", maxlength: "4000", required: true, placeholder: "Clear the eligible pull request backlog first, then continue with the next feature."});
      const plan = h("button", {type: "submit", class: "primary", text: "Plan mission"}), status = h("span", {class: "muted", role: "status"});
      const note = h("p", {class: "lede", text: "Connect a repository, pick it, and describe the outcome. Quadrahelm reads the repository and plans bounded tasks."});
      const form = h("form", {class: "glass panel"}, h("header", {}, h("h2", {text: "New mission"})),
        h("label", {class: "ms-field"}, "Repository", repo), h("label", {class: "ms-field"}, "Mission", text), h("div", {class: "btn-row"}, plan, status));
      root.append(note, h("div", {class: "grid-2"}, panel("Connections", {}, app, h("div", {class: "btn-row", style: "margin-bottom:10px"}, install, sync), tenants), form), panel("Missions", {}, list), detail);
      async function load() {
        try { missions = await api("/api/jarvis/missions", undefined, {soft: true}); }
        catch (err) { missions = {error: err.status === 401 ? "Sign in as the administrator to see missions." : err.message}; }
        draw();
      }
      function draw() {
        const m = missions || {};
        app.textContent = m.error ? m.error : m.app === "configured" ? "The Ledger’s Lab GitHub App is configured on this host."
          : "The Ledger’s Lab GitHub App is not configured on this host (LEDGERSLAB_APP_ID and LEDGERSLAB_APP_PRIVATE_KEY), so no repository can be connected or read yet.";
        install.hidden = !(m.install_url && m.app === "configured"); if (m.install_url) install.href = m.install_url;
        sync.hidden = m.app !== "configured";
        if (m.execution) note.textContent = "Connect a repository, pick it, and describe the outcome. Quadrahelm reads the repository and plans bounded tasks. " + m.execution;
        const keep = repo.value; repo.replaceChildren();
        tenants.replaceChildren(...((m.tenants || []).length ? m.tenants.map((t) => {
          if (t.status === "active") t.repositories.forEach((x) => repo.append(h("option", {value: t.installation + "|" + x, text: x})));
          return h("li", {}, h("div", {class: "item"}, h("b", {text: t.account + " "}), h("span", {class: "muted", text: t.status + (t.revoked_by === "human" ? " (disconnected by a person)" : "")}), h("small", {text: plural(t.repositories.length, "repository", "repositories") + " authorised"})));
        }) : [h("li", {class: "empty", text: m.error ? "Unavailable." : "No connected accounts recorded on this host."})]));
        if (!repo.options.length) repo.append(h("option", {value: "", text: "No connected repository"}));
        if ([...repo.options].some((o) => o.value === keep)) repo.value = keep;
        plan.disabled = m.app !== "configured" || !repo.value;
        if (plan.disabled) status.textContent = m.app !== "configured" ? "Planning needs the Ledger’s Lab GitHub App on this host (LEDGERSLAB_APP_ID and LEDGERSLAB_APP_PRIVATE_KEY)." : "Connect a repository first.";
        list.replaceChildren(...((m.missions || []).length ? m.missions.map((x) => h("li", {}, h("a", {href: "#", on: {click: (e) => { e.preventDefault(); open(x.installation, x.id); }}},
          h("b", {text: x.repository + " "}), h("span", {class: "muted", text: x.state}), h("small", {text: "Planned " + stamp(x.created) + " · updated " + ago(x.updated)}))))
          : [h("li", {class: "empty", text: m.error ? "Unavailable." : "No missions yet."})]));
      }
      async function open(installation, id) {
        try { show(Object.assign({installation}, await api("/api/jarvis/mission?installation=" + encodeURIComponent(installation) + "&id=" + encodeURIComponent(id)))); }
        catch (err) { status.textContent = err.message; }
      }
      const STATUS = {building: ["Building", ""], reviewing: ["Reviewing and testing", ""], waiting_for_merge: ["Waiting for you to merge", "warn"],
        merged: ["Merged", "good"], needs_you: ["Needs you", "warn"], closed: ["Closed", ""], not_started: ["Not started", ""], held: ["Not running", "warn"], unknown: ["Can't read GitHub", "warn"]};
      function progressView(d) {
        // Live view and report (approved screens, 17 Dec 2026): read from the repository each time.
        const r = d.report || {}, out = [];
        out.push(h("h4", {text: r.finished ? "Mission finished" : "Progress"}));
        const usd = (v) => v == null ? "not reported yet" : "$" + Number(v).toFixed(2);
        if (r.finished) out.push(h("p", {text: `${plural(r.merged || 0, "change")} merged by you · ${r.waiting || 0} waiting for you` + (r.needs_you ? ` · ${r.needs_you} need you` : "")}));
        out.push(h("p", {class: "muted", text: "Spent so far: " + usd(d.spend_usd) + (d.estimate && d.estimate.max_usd ? " of up to $" + Number(d.estimate.max_usd).toFixed(2) : "")}));
        out.push(h("ul", {class: "ms-prog"}, (d.progress || []).map((p) => {
          const [label, tone] = STATUS[p.status] || [p.status, ""];
          return h("li", {}, h("div", {class: "ms-row"}, h("span", {class: "ms-task"}, h("b", {}, ghA("#" + p.issue, d.repository || (d.mission && d.mission.repository) || repoOf(d.project), p.issue), " "), p.title || ""),
              h("span", {class: "pill" + (tone ? " " + tone : ""), text: label}),
              p.pr && p.pr.url ? h("a", {href: p.pr.url, target: "_blank", rel: "noopener", text: "pull request #" + p.pr.number}) : null),
            p.now ? h("p", {class: "ms-now", text: p.now + (p.spend_usd ? " · $" + Number(p.spend_usd).toFixed(2) + " so far" : "")}) : null,
            p.steps ? h("ol", {class: "ms-steps", "aria-label": "Steps"}, p.steps.map((st) => h("li", {class: st.state, text: st.name}))) : null);
        })));
        if (r.finished && (r.lessons || []).length) {
          out.push(h("h4", {text: "Lessons kept for this repository"}),
            h("ul", {class: "ms-lessons"}, r.lessons.map((l) => h("li", {text: l.text}))),
            h("p", {class: "muted", text: "A lesson guides the agents only after you confirm it with a thumbs-up on its GitHub comment."}));
        }
        out.push(h("p", {class: "muted", text: "Each task: built, reviewed by a different AI, red-teamed and tested. Nothing reaches production until you merge it. Lessons stay with this repository."}));
        return out;
      }
      function startControls(d, ts) {
        // Estimate, task choice and Go (approved screens, 17 Dec 2026). The estimate is each task's budget cap.
        const est = d.estimate || {}, caps = {}, out = [];
        (est.per_task || []).forEach((t) => { caps[t.id] = t.max_usd; });
        const inst = d.installation, id = d.mission || d.id, say = h("span", {class: "muted", role: "status"});
        if (d.state === "planned" && ts.length) {
          const boxes = ts.map((t) => h("input", {type: "checkbox", checked: true, value: t.id, "aria-label": "Include " + t.id}));
          const total = () => boxes.filter((b) => b.checked).reduce((n, b) => n + (caps[b.value] || 0), 0);
          const sum = h("b", {text: "Up to $" + total().toFixed(2)});
          boxes.forEach((b) => b.addEventListener("change", () => { sum.textContent = "Up to $" + total().toFixed(2); go.disabled = !boxes.some((x) => x.checked); }));
          const go = h("button", {type: "button", class: "primary", text: "Go: start building"});
          go.addEventListener("click", async () => {
            const tasks = boxes.filter((b) => b.checked).map((b) => b.value);
            go.disabled = true; say.textContent = "Starting…";
            try {
              const r = await api("/api/jarvis/missions/start", {installation: inst, id, tasks});
              const skipped = (r.skipped || []).map((x) => (x.issue ? "#" + x.issue + " " : "") + x.why);
              say.textContent = r.execution + (skipped.length ? " Left out: " + skipped.join("; ") + "." : "");
              await load(); await open(inst, id);
            }
            catch (err) { say.textContent = "Not started: " + err.message; go.disabled = false; }
          });
          out.push(h("h4", {text: "Choose the tasks to build"}),
            h("ul", {class: "ms-pick"}, ts.map((t, i) => h("li", {}, h("label", {}, boxes[i], " " + t.kind.replace(/_/g, " ") + (t.ref ? " #" + t.ref : "") + " · up to $" + (caps[t.id] || 0).toFixed(2))))),
            h("p", {}, "Estimate: ", sum, h("span", {class: "muted", text: " (each task’s budget cap; it stops there). Nothing reaches production until you merge it."})),
            h("div", {class: "btn-row"}, go, say));
        }
        if ((d.progress || []).length) out.push(...progressView(d));
        if (d.state === "active") {
          const stop = h("button", {type: "button", class: "btn danger", text: "Stop mission"});
          stop.addEventListener("click", async () => {
            stop.disabled = true;
            try { await api("/api/jarvis/missions/stop", {installation: inst, id}); await load(); await open(inst, id); }
            catch (err) { say.textContent = "Not stopped: " + err.message; stop.disabled = false; }
          });
          out.push(h("div", {class: "btn-row"}, stop, say));
        }
        return out;
      }
      function show(d) {
        const p = d.plan || {}; detail.hidden = false;
        const ts = p.tasks || [];
        // replaceChildren would print a null as the text "null": drop the absent parts first.
        detail.replaceChildren(...[h("header", {}, h("h2", {text: "Plan · " + (p.repository || d.repository || "")})),
          d.text ? h("p", {class: "muted", text: "“" + d.text + "”"}) : null,
          dl([["State", d.state || "unknown"], ["Development branch", p.development_branch || "unknown"], ["Writes allowed by the repository", p.writes_allowed ? "yes" : "no"], ["Merge policy", p.merge_policy || "unknown"]]),
          (p.clarifications || []).length ? h("div", {}, h("h4", {text: "Needs your answer first"}), h("ul", {}, p.clarifications.map((c) => h("li", {text: c})))) : null,
          h("h4", {text: ts.length ? plural(ts.length, "task") + (p.truncated ? ` (capped at ${p.max_tasks})` : "") : "No eligible work found"}),
          ts.length ? h("ol", {class: "ms-tasks"}, ts.map((t) => h("li", {}, h("b", {text: t.kind.replace(/_/g, " ") + (t.ref ? " #" + t.ref : "") + " "}), h("span", {class: "muted", text: t.phase.replace(/_/g, " ")}),
            h("small", {text: t.reason + (t.depends_on.length ? " · after " + t.depends_on.join(", ") : "")})))) : null,
          (p.governance_gaps || []).length ? h("p", {class: "muted", text: "Governance gaps: " + p.governance_gaps.join("; ")}) : null,
          ...startControls(d, ts),
          h("p", {class: "muted", text: d.state === "planned" || d.state === "active" ? (d.execution || "") : (d.execution || (missions && missions.execution) || "")})].filter((x) => x != null));
        detail.scrollIntoView({behavior: reduced() ? "auto" : "smooth", block: "nearest"});
      }
      repo.addEventListener("change", () => { plan.disabled = !(missions && missions.app === "configured" && repo.value); });
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const [installation, repository] = (repo.value || "|").split("|");
        const goal = text.value.trim();
        if (!repository || !goal) return;
        plan.disabled = true; status.textContent = "Reading " + repository + " and planning…";
        try { const d = await api("/api/jarvis/missions/plan", {installation: Number(installation), repository, text: goal}); status.textContent = "Planned. Check the estimate, then press Go."; text.value = ""; show(Object.assign({text: goal, state: d.state}, d)); await load(); }
        catch (err) { status.textContent = "Not planned: " + err.message; }
        finally { plan.disabled = false; }
      });
      sync.addEventListener("click", async () => {
        status.textContent = "Reading installations from GitHub…";
        try { const c = await api("/api/jarvis/missions/sync", {}); status.textContent = `${plural(c.installations, "installation")}, ${plural(c.repositories, "repository", "repositories")}.`; await load(); }
        catch (err) { status.textContent = "Refresh failed: " + err.message; }
      });
      load();
      PAGES.missions.open = open;
      return {update: () => {}};
    },
  };

  // ---- Projects (approved screens, 17 Dec 2026): every connected repository and how the agents work there
  // ---- Connect GitHub and the connected Projects page (approved boards, 18 Dec 2026)
  const KIND_LABEL = {build: "Build", fix_trunk: "Fix", improve: "Review", finish_check: "Finish", security_audit: "Audit"};
  function updatedAgo(iso) {
    const t = Date.parse(iso || "");
    if (!t) return null;
    const d = Math.floor((Date.now() - t) / 86400000);
    if (d <= 0) return "updated today"; if (d === 1) return "updated yesterday";
    if (d < 14) return `updated ${d} days ago`; if (d < 60) return `updated ${Math.floor(d / 7)} weeks ago`;
    return `updated ${Math.floor(d / 30)} months ago`;
  }
  const tick = (cls) => h("span", {class: "cg-tick" + (cls ? " " + cls : ""), "aria-hidden": "true"});
  function cgBox(checked, label) {
    // A real checkbox, drawn as on the board: gradient with a tick when on.
    const input = h("input", {type: "checkbox", class: "cg-input", checked: !!checked, "aria-label": label});
    return [input, h("label", {class: "cg-check"}, input, h("span", {class: "cg-box", "aria-hidden": "true"}, tick()))];
  }
  const moneyCap = (v) => v == null ? "no cap known" : "≤ $" + Number(v).toFixed(2);

  PAGES["connect-github"] = {
    title: "Connect GitHub", nav: "projects",
    mount(root) {
      const say = h("p", {class: "muted", role: "status"});
      const steps = h("div", {class: "cg-steps"}), lists = h("div", {class: "cg-lists"});
      const can = ["Read the code of the repositories you pick, and nothing else", "Open branches and pull requests, and comment on them", "Run your tests in its own isolated workers"];
      const cannot = ["Merge into your main branch: that is always you", "Change repository settings, secrets or other members’ access", "Pay, move money or see your card: no AI ever does"];
      const perms = h("div", {class: "grid-2 cg-perms"},
        panel("Quadrahelm can", {}, h("ul", {class: "cg-can"}, can.map((t) => h("li", {}, tick("good"), h("span", {text: t}))))),
        panel("Quadrahelm can’t", {}, h("ul", {class: "cg-can"}, cannot.map((t) => h("li", {}, h("span", {class: "cg-x", "aria-hidden": "true", text: "✕"}), h("span", {text: t}))))));
      const note = h("section", {class: "glass panel"}, h("p", {class: "muted cg-note", text: "Your repositories, runs and records are kept in your own workspace, separate from every other customer. Removing a repository here or uninstalling the app on GitHub stops the agents at once; nothing they made is deleted."}));
      root.append(steps, say, lists, perms, note);
      function step(n, title, sub, st, extra) {
        return h("div", {class: "glass cg-step " + st, "aria-current": st === "now" ? "step" : null},
          h("span", {class: "cg-num", "aria-hidden": "true"}, st === "done" ? tick("good") : n),
          h("div", {}, h("b", {text: title}), h("br"), h("span", {class: "muted", text: sub}), extra || null));
      }
      let data = null;
      function draw() {
        const d = data || {}, insts = d.installations || [];
        const configured = d.app === "configured";
        const install = configured && d.install_url ? h("a", {class: "btn go cg-install", href: d.install_url, target: "_blank", rel: "noopener", text: "Install on GitHub ↗"}) : null;
        steps.replaceChildren(
          insts.length ? step("1", "Install the Quadrahelm app on GitHub", "Done on " + insts.map((i) => i.account).join(", ") + " · GitHub’s own page", "done")
            : step("1", "Install the Quadrahelm app on GitHub", configured ? "On GitHub’s own page. Come back here afterwards." : "The Quadrahelm GitHub app isn’t set up on this host yet (LEDGERSLAB_APP_ID and LEDGERSLAB_APP_PRIVATE_KEY).", "now", install),
          step("2", "Choose repositories", "Only these can be read or changed", insts.length ? "now" : "next"),
          step("3", "Send your first agents", "From the Deploy map or a mission", "next"));
        const rows = [];   // every repository row across installations, for the one Connect button
        // First time here: the customer already chose these on GitHub, so all start ticked.
        const fresh = !insts.some((i) => i.repositories.some((x) => x.connected));
        const connectBtn = h("button", {type: "button", class: "primary", text: "Connect"}), msg = h("span", {class: "muted", role: "status"});
        let busy = false;   // one Connect at a time: ticking a box mid-request doesn't re-enable it
        const count = () => {
          if (busy) return;
          const on = rows.filter((x) => x.box.checked).length, off = rows.filter((x) => !x.box.checked && x.repo.connected).length;
          connectBtn.textContent = `Connect ${plural(on, "repository", "repositories")}`;
          connectBtn.disabled = !on && !off;
          msg.textContent = off ? `${plural(off, "repository", "repositories")} will be disconnected, and ${off === 1 ? "its" : "their"} missions stopped.` : "You can change these any time in Projects.";
        };
        lists.replaceChildren(...insts.map((inst, k) => {
          const items = inst.repositories.map((repo) => {
            const [box, boxL] = cgBox(repo.connected || fresh, "Connect " + repo.repository);
            // Empty means the repository's own rules decide; GitHub's default branch is shown as the hint.
            const branch = h("input", {class: "mono", value: repo.base_branch || "", placeholder: repo.default_branch ? repo.default_branch + " (GitHub’s default)" : "from the repository’s rules", maxlength: "100", "aria-label": "Branch for pull requests, " + repo.repository});
            const test = h("input", {class: "mono", value: repo.test_command || "", placeholder: "found from your CI", maxlength: "300", "aria-label": "Test command, " + repo.repository});
            const desc = [repo.language, updatedAgo(repo.pushed_at)].filter(Boolean).join(" · ") || (inst.details === "ok" ? (repo.private ? "Private" : "") : "Details unavailable from GitHub just now");
            const row = h("div", {class: "cg-row" + (repo.connected || fresh ? "" : " off")}, boxL,
              h("div", {class: "cg-name"}, h("b", {text: repo.repository}), h("span", {class: "muted", text: desc + (repo.paused ? " · paused" : "")})),
              h("label", {class: "cg-field"}, h("span", {text: "Branch for pull requests"}), branch),
              h("label", {class: "cg-field"}, h("span", {text: "Test command (optional)"}), test));
            box.addEventListener("change", () => { row.classList.toggle("off", !box.checked); count(); });
            rows.push({inst, repo, box, branch, test});
            return row;
          });
          const last = k === insts.length - 1;
          const manage = inst.manage_url ? h("a", {class: "btn", href: inst.manage_url, target: "_blank", rel: "noopener", text: "Add or remove repositories on GitHub ↗"}) : null;
          return h("section", {class: "glass panel cg-list"},
            h("header", {}, h("h2", {text: "Repositories on " + inst.account}), h("span", {class: "muted cg-right", text: plural(inst.repositories.length, "repository", "repositories") + " shared with Quadrahelm on GitHub"})),
            items.length ? items : h("p", {class: "muted", text: "No repository is shared with Quadrahelm on this account yet. Add one on GitHub."}),
            h("div", {class: "btn-row cg-actions"}, last ? connectBtn : null, manage, h("span", {class: "cg-grow"}), last ? msg : null));
        }));
        count();
        connectBtn.addEventListener("click", async () => {
          const repositories = rows.filter((x) => x.box.checked || x.repo.connected).map((x) => ({
            installation: x.inst.installation, repository: x.repo.repository, connect: x.box.checked,
            base_branch: x.branch.value.trim() || null, test_command: x.test.value.trim() || null}));
          if (busy) return;
          busy = true; connectBtn.disabled = true; msg.textContent = "Connecting…";
          try {
            const res = await api("/api/jarvis/projects/connect", {repositories});
            if ((res.failed || []).length) {
              busy = false; count();
              msg.textContent = "Saved, but " + res.failed.map((f) => f.repository + ": " + f.error).join(" ");
              return;
            }
            go(link("projects"));
          } catch (err) { busy = false; count(); msg.textContent = "Not connected: " + err.message; }
        });
        if (d.inactive) say.textContent = `${plural(d.inactive, "other installation")} on GitHub ${d.inactive === 1 ? "is" : "are"} suspended or disconnected, so ${d.inactive === 1 ? "its" : "their"} repositories aren’t shown.`;
      }
      async function load(sync) {
        say.textContent = "Reading your repositories from GitHub…";
        try {
          if (sync) { try { await api("/api/jarvis/missions/sync", {}); } catch (_) { /* the read below says what's wrong */ } }
          data = await api("/api/jarvis/github/repositories", undefined, {soft: true});
          say.textContent = "";
          if (data.app === "configured" && !(data.installations || []).length) say.textContent = "No GitHub account has installed the Quadrahelm app yet.";
        } catch (err) {
          data = {};
          say.textContent = err.status === 401 ? "Sign in as the administrator to connect repositories." : "Couldn’t read GitHub: " + err.message;
        }
        draw();
      }
      load(true);
      return {update: () => {}};
    },
  };

  PAGES.projects = {
    title: "Projects",
    mount(root, r) {
      // As drawn (Connected board): a banner, the connected repositories, and
      // what Quadrahelm suggests starting with. Each repository's full settings
      // open under the table.
      const banner = h("section", {class: "glass panel cg-banner"}), say = h("p", {class: "muted", role: "status"});
      const table = h("div", {class: "cg-table", role: "table", "aria-label": "Connected repositories"});
      const others = h("p", {class: "muted cg-others"}), sugg = h("section", {class: "glass panel cg-sugg", hidden: true});
      const detail = h("div", {class: "pj-detail"});
      const tour = h("button", {type: "button", class: "btn", text: "Replay the tour"});
      tour.addEventListener("click", () => showTour(true));
      let chosen = r && r.q.get("repo"), open = !!(r && r.q.get("settings") === "1"), reading = null, suggested = null;
      root.append(banner, say, h("section", {class: "glass panel cg-repos"}, h("header", {}, h("h2", {text: "Repositories"})), table, others), sugg, detail,
        h("div", {class: "btn-row"}, tour),
        h("p", {class: "muted", text: "Fixed, not settings: production merges are always a person’s; the branch must be protected with required checks; no AI ever makes a payment. AI runs on Ledger’s Lab’s own account for now."}));
      let ps = [];
      const stateOf = (p) => {
        const s = p.settings || {};
        if (reading === p.repository) return ["Reading the code", "v"];
        if (p.connection !== "active") return ["Disconnected", "warn"];
        if (s.paused) return ["Paused", "warn"];
        if (p.active) return ["Running", "good"];
        if (!s.weekly_usd) return ["Needs a budget", "warn"];
        return ["Ready", "good"];
      };
      function remember() { history.replaceState(null, "", link("projects", {repo: chosen, settings: open ? "1" : null})); }
      function drawTable() {
        const on = ps.filter((p) => (p.settings || {}).enabled);
        const names = on.map((p) => p.repository);
        const shown = names.length > 3 ? [...names.slice(0, 3), plural(names.length - 3, "more")] : names;
        const list = shown.length <= 1 ? shown.join("") : shown.slice(0, -1).join(", ") + " and " + shown[shown.length - 1];
        banner.replaceChildren(...(on.length
          ? [tick("good big"), h("div", {class: "cg-grow"}, h("b", {text: plural(on.length, "repository", "repositories") + " connected"}), h("br"), h("span", {class: "muted", text: `The agents may work on ${list}, and nothing else. Each one’s state is below.`})), h("a", {class: "btn", href: link("connect-github"), text: "Connect more"})]
          : [h("div", {class: "cg-grow"}, h("b", {text: "No repository connected yet"}), h("br"), h("span", {class: "muted", text: "Choose the repositories the agents may work on. They can’t see any others."})), h("a", {class: "primary", href: link("connect-github"), text: "Connect GitHub"})]));
        const head = h("div", {class: "cg-tr cg-th", role: "row"}, ["Repository", "State", "Tasks", "AI work", ""].map((t) => h("span", {role: "columnheader", text: t})));
        table.hidden = !on.length;
        table.replaceChildren(...(on.length ? [head] : []), ...on.map((p) => {
          const [label, tone] = stateOf(p), s = p.settings || {};
          const pick = h("button", {type: "button", class: "cg-repo", "aria-pressed": String(p.repository === chosen)}, h("b", {text: p.repository}), h("span", {class: "muted", text: "pull requests to " + (s.base_branch || "the default branch")}));
          pick.addEventListener("click", () => { chosen = p.repository; remember(); drawTable(); drawDetail(); suggest(); });
          const set = h("button", {type: "button", class: "cg-link", "aria-expanded": String(open && p.repository === chosen), text: "Settings"});
          set.addEventListener("click", () => { open = !(open && chosen === p.repository); chosen = p.repository; remember(); drawTable(); drawDetail(); suggest(); });
          return h("div", {class: "cg-tr" + (p.repository === chosen ? " on" : ""), role: "row"},
            h("span", {role: "cell"}, pick),
            h("span", {role: "cell", class: "cg-state"}, h("span", {class: "pill " + tone, text: label}), p.needs_you ? h("span", {class: "pill warn", text: p.needs_you + " need" + (p.needs_you === 1 ? "s" : "") + " you"}) : null),
            h("span", {role: "cell", class: "mono", "aria-label": plural(p.tasks || 0, "task") + " running", text: String(p.tasks || 0)}),
            h("span", {role: "cell", class: "mono muted", title: "AI work this week", text: p.spent_week_usd == null ? "—" : "$" + Number(p.spent_week_usd).toFixed(2)}),
            h("span", {role: "cell"}, set));
        }));
        const rest = ps.length - on.length;
        others.replaceChildren(...(!on.length ? ["Nothing connected. Connect GitHub to pick repositories."] : []),
          ...(rest ? [`${on.length ? "" : " "}${plural(rest, "repository", "repositories")} shared on GitHub but not connected. `, h("a", {href: link("connect-github"), text: "Connect " + (rest === 1 ? "it" : "them")})] : []));
        others.hidden = !rest && !!on.length;
      }
      function drawDetail() {
        const pick = ps.find((p) => p.repository === chosen);
        detail.replaceChildren(...(pick && open ? [card(pick), h("a", {class: "btn primary pj-mission", href: "#/missions", text: "⚡ New mission for " + pick.repository.split("/").pop()})] : []));
      }
      async function suggest() {
        const p = ps.find((x) => x.repository === chosen && (x.settings || {}).enabled);
        if (!p) { sugg.hidden = true; return; }
        if (suggested && suggested.repository === p.repository && suggested.installation === p.installation) { drawSugg(p); return; }
        sugg.hidden = false; reading = p.repository; drawTable();
        sugg.replaceChildren(h("header", {}, h("h2", {text: "Quadrahelm suggests starting with"})), h("p", {class: "muted", role: "status", text: "Reading " + p.repository + "…"}));
        const want = p.repository;
        let d;
        try { d = await api("/api/jarvis/projects/suggestions?installation=" + encodeURIComponent(p.installation) + "&repository=" + encodeURIComponent(p.repository), undefined, {soft: true}); }
        catch (err) { d = {error: err.message, repository: p.repository, installation: p.installation}; }
        if (chosen !== want) return;   // the operator picked another repository meanwhile
        reading = null; drawTable();
        suggested = d.error ? null : d;   // a failed read is shown, never kept: Retry reads again
        drawSugg(p, d);
      }
      function drawSugg(p, failed) {
        const d = failed || suggested || {};
        sugg.hidden = false;
        const ready = h("span", {class: "pill " + (d.error ? "warn" : "good"), text: d.error ? "Couldn’t read" : "Ready"});
        const headr = h("header", {}, h("h2", {text: "Quadrahelm suggests starting with"}), h("span", {class: "cg-grow"}), ready);
        if (d.error) {
          const retry = h("button", {type: "button", class: "btn", text: "Try again"});
          retry.addEventListener("click", () => suggest());
          sugg.replaceChildren(headr, h("p", {class: "muted", text: "Couldn’t read " + p.repository + ": " + d.error}), h("div", {class: "btn-row cg-actions"}, retry));
          return;
        }
        const tasks = d.tasks || [];
        const lede = h("p", {class: "muted", text: `Read from ${d.repository} ${ago(d.read_at)}. Nothing starts until you press Start.`});
        const picks = tasks.map((t, i) => {
          const title = t.title || (t.ref ? (t.kind === "improve" || t.kind === "finish_check" ? "Pull request #" : "Issue #") + t.ref : "Security review");
          const [box, boxL] = cgBox(i < 2, "Include " + title);
          return {t, box, row: h("div", {class: "cg-sug"}, boxL,
            h("div", {class: "cg-grow"}, h("b", {text: title}), h("br"), h("span", {class: "muted"}, t.ref ? [ghA("#" + t.ref, d.repository, t.ref), " · "] : "", t.reason)),
            h("span", {class: "pill v", text: KIND_LABEL[t.kind] || t.kind}), h("span", {class: "mono muted", text: moneyCap(t.max_usd)}))};
        });
        const start = h("button", {type: "button", class: "primary", text: "⚡ Start"}), out = h("span", {class: "muted", role: "status"});
        const mine = h("a", {class: "btn", href: "#/missions", text: "Describe my own mission"});
        const blocked = d.start_blocked || (!d.writes_allowed ? "This repository isn’t ready for agents to write to it: " + ((d.governance_gaps || []).join("; ") || "see the plan on Missions") + "."
          : (d.clarifications || []).length ? "Answer first: " + d.clarifications.join("; ") : !d.runner ? "The mission runner isn’t switched on for this host yet, so nothing can start." : null);
        let busy = false;   // one Start at a time
        const sum = () => {
          if (busy) return;
          const on = picks.filter((x) => x.box.checked), cap = on.reduce((n, x) => n + (x.t.max_usd || 0), 0);
          const unknown = on.some((x) => x.t.max_usd == null) ? " plus tasks with no known cap" : "";
          start.textContent = "⚡ Start " + plural(on.length, "task");
          start.disabled = !on.length || !!blocked;
          const budget = Number(d.weekly_usd);
          out.textContent = blocked || (cap > budget ? `Up to $${cap.toFixed(2)}${unknown}, more than your $${budget.toFixed(0)} this week: work stops at the budget`
            : `Up to $${cap.toFixed(2)}${unknown} of your $${budget.toFixed(0)} this week`);
        };
        picks.forEach((x) => x.box.addEventListener("change", sum));
        start.addEventListener("click", async () => {
          const chosenTasks = picks.filter((x) => x.box.checked).map((x) => ({kind: x.t.kind, ref: x.t.ref}));
          if (busy) return;
          busy = true; start.disabled = true; out.textContent = "Starting…";
          try {
            const res = await api("/api/jarvis/projects/start-suggested", {installation: d.installation, repository: d.repository, tasks: chosenTasks});
            suggested = null; await load();
            say.textContent = res.execution || "Started.";
          } catch (err) { busy = false; sum(); out.textContent = "Not started: " + err.message; }
        });
        // A missing budget is the usual first blocker: one press opens the settings at it.
        const fix = d.start_blocked && !d.weekly_usd ? h("button", {type: "button", class: "btn", text: "Set the weekly budget"}) : null;
        if (fix) fix.addEventListener("click", () => {
          open = true; remember(); drawTable(); drawDetail();
          const input = detail.querySelector("input[type=number]");
          if (input) { input.scrollIntoView({behavior: reduced() ? "auto" : "smooth", block: "center"}); input.focus({preventScroll: true}); }
        });
        sugg.replaceChildren(headr, lede,
          ...(tasks.length ? picks.map((x) => x.row) : [h("p", {class: "cg-sug muted", text: "Nothing to suggest yet: no open issue or pull request here is marked ready for the agents. Describe your own mission instead."})]),
          h("div", {class: "btn-row cg-actions"}, tasks.length ? start : null, mine, fix, h("span", {class: "cg-grow"}), out));
        if (tasks.length) sum();
      }
      async function load() {
        let d;
        try { d = await api("/api/jarvis/projects", undefined, {soft: true}); }
        catch (err) { say.textContent = err.status === 401 ? "Sign in as the administrator to see projects." : err.message; return; }
        ps = d.projects || [];
        say.textContent = "";
        const on = ps.filter((p) => (p.settings || {}).enabled);
        if (!ps.some((p) => p.repository === chosen)) chosen = on.length ? on[0].repository : null;
        drawTable(); drawDetail(); suggest();
      }
      function card(p) {
        const s = p.settings || {}, msg = h("span", {class: "muted", role: "status"});
        const branch = h("input", {value: s.base_branch || "", placeholder: "from the repository’s own rules", maxlength: "100"});
        const budget = h("input", {type: "number", min: "1", max: "1000", step: "1", value: s.weekly_usd == null ? "" : s.weekly_usd, placeholder: "not set"});
        const testCmd = h("input", {value: s.test_command || "", placeholder: "e.g. npm test (empty: the repository’s CI decides)", maxlength: "300"});
        const box = (k, label) => { const c = h("input", {type: "checkbox", checked: !!s[k]}); c.dataset.k = k; return [c, h("label", {}, c, " " + label)]; };
        const [on, onL] = box("enabled", "Agents may work here"), [pause, pauseL] = box("paused", "Paused"), [prop, propL] = box("propose_tasks", "Agents may propose tasks (you approve each)");
        const save = h("button", {type: "button", class: "primary", text: "Save"});
        save.addEventListener("click", async () => {
          save.disabled = true; msg.textContent = "Saving…";
          const settings = {base_branch: branch.value.trim() || null, test_command: testCmd.value.trim() || null, weekly_usd: budget.value === "" ? null : Number(budget.value), enabled: on.checked, paused: pause.checked, propose_tasks: prop.checked};
          try { await api("/api/jarvis/projects/settings", {installation: p.installation, repository: p.repository, settings}); suggested = null; await load(); say.textContent = "Saved " + p.repository + "."; }
          catch (err) { msg.textContent = "Not saved: " + err.message; }
          finally { save.disabled = false; }
        });
        const state = p.start_blocked ? h("span", {class: "pill warn", text: "Not ready"}) : p.active ? h("span", {class: "pill good", text: "Running"}) : h("span", {class: "pill", text: "Ready"});
        const needs = p.needs_you ? h("span", {class: "pill warn", text: p.needs_you + " need" + (p.needs_you === 1 ? "s" : "") + " you"}) : null;
        const act = async (path, label, btn) => {
          btn.disabled = true; msg.textContent = label + "…";
          try { const res = await api(path, {installation: p.installation, repository: p.repository}); suggested = null; await load(); say.textContent = path.endsWith("suggest") ? "Suggested tasks are a plan on Missions: check it, then press Go." : `Removed ${p.repository}. ${plural(res.missions_stopped || 0, "mission")} stopped.`; }
          catch (err) { msg.textContent = err.message; btn.disabled = false; }
        };
        const suggestBtn = h("button", {type: "button", class: "btn", text: "Suggest tasks"});
        suggestBtn.addEventListener("click", () => act("/api/jarvis/projects/suggest", "Planning", suggestBtn));
        const remove = h("button", {type: "button", class: "btn danger", text: "Remove from agents"});
        let armed = false;   // two presses, no browser dialog
        remove.addEventListener("click", () => {
          if (!armed) { armed = true; remove.textContent = "Press again to remove"; msg.textContent = "This switches the project off and stops its missions."; return; }
          act("/api/jarvis/projects/remove", "Removing", remove);
        });
        return h("section", {class: "glass panel pj"}, h("header", {}, h("h2", {text: p.repository + " "}), state, needs),
          p.start_blocked ? h("p", {class: "muted", text: p.start_blocked}) : null,
          h("p", {class: "muted", text: plural(p.missions, "mission") + (p.active ? " · " + p.active + " running" : "") + " · spent this week: " + (p.spent_week_usd == null ? "not reported yet" : "$" + Number(p.spent_week_usd).toFixed(2)) + " · connected through " + p.account}),
          h("div", {class: "grid-2"}, h("label", {class: "ms-field"}, "Branch agents open pull requests against", branch), h("label", {class: "ms-field"}, "Weekly budget, USD", budget)),
          h("label", {class: "ms-field"}, "Test command", testCmd),
          h("div", {class: "btn-row"}, onL, pauseL, propL),
          h("div", {class: "btn-row"}, save, s.propose_tasks ? suggestBtn : null, remove, msg),
          h("p", {class: "muted"}, "Removing switches the project off and stops its missions. To take away GitHub access, ", h("a", {href: "https://github.com/settings/installations", target: "_blank", rel: "noopener", text: "uninstall the App on GitHub"}), "."));
      }
      load();
      return {update: () => {}};
    },
  };

  // ---- First-visit tour (approved screens, 31 Dec 2026): it says each step, and you can answer out loud
  const TOUR = [
    ["Connect your first repository", "Choose which repositories the agents may work on. They can’t see any others.", "Connect GitHub."],
    ["Set up the project", "Switch it on, and set its weekly budget and branch. Work stops cleanly at the budget.", "Open projects."],
    ["Give a mission", "Describe the outcome. I read the repository and plan tasks with a cost cap for each. You choose the tasks, then say go.", "Open missions."],
    ["Watch it, stop it", "Each task is built, reviewed by a different AI, red-teamed and tested. You can stop one mission, or every agent.", "Emergency stop."],
    ["You merge", "Finished work arrives as a pull request. Nothing reaches production until you merge it. No AI ever makes a payment.", "Anything ready to merge?"],
  ];
  let touring = null;
  function showTour(force) {
    try { if (!force && localStorage.getItem("jarvis.tour.done")) return; } catch (e) { if (!force) return; }
    if (touring) touring.done();
    let i = 0;
    const title = h("h2", {}), body = h("p", {}), step = h("p", {class: "muted"}), words = h("p", {class: "tour-say"});
    const next = h("button", {type: "button", class: "primary"}), skip = h("button", {type: "button", class: "btn", text: "Skip the tour"});
    const box = h("div", {class: "tour", role: "dialog", "aria-modal": "true", "aria-label": "Welcome tour"},
      h("div", {class: "tour-card glass"}, step, title, body, words, h("div", {class: "btn-row"}, next, skip)));
    const done = () => { if (!touring) return; touring = null; window.removeEventListener("hashchange", done); stopSpeaking(); try { localStorage.setItem("jarvis.tour.done", "1"); } catch (e) { /* storage off: fine */ } box.remove(); };
    const draw = () => { const [name, about, ask] = TOUR[i]; step.textContent = `Welcome to Quadrahelm · step ${i + 1} of ${TOUR.length}`; title.textContent = name; body.textContent = about; words.textContent = `Say “${ask}”`; next.textContent = i === TOUR.length - 1 ? "Finish" : "Next"; next.focus(); if (canLive()) speak(`${name}. ${about}`, true); };
    const on = () => { if (++i >= TOUR.length) done(); else draw(); };
    next.addEventListener("click", on);
    skip.addEventListener("click", done);
    box.addEventListener("keydown", (e) => { if (e.key === "Escape") done(); });
    touring = {next: on, done}; window.addEventListener("hashchange", done);      // "connect GitHub": that screen takes over
    document.body.append(box); draw();
  }
  PAGES.tour = {title: "First-visit tour", sub: "Five steps. I say each one, and you can answer out loud.", mount(root) {
    root.append(...TOUR.map(([name, about, ask], i) => h("article", {class: "glass panel tour-step"}, h("i", {text: String(i + 1), "aria-hidden": "true"}), h("div", {}, h("h2", {text: name}), h("p", {text: about}), h("p", {class: "tour-say", text: `Say “${ask}”`})))),
      h("div", {class: "btn-row"}, h("button", {type: "button", class: "primary", text: "Take the tour", on: {click: () => showTour(true)}})));
    return {};
  }};

  // ---- Map
  let agentFilter = null, showDone = false;
  PAGES.map = {
    title: "Agent map", nav: "deploy",
    mount(root, r) {
      agentFilter = r.q.get("agent") ? "agent:" + r.q.get("agent") : null;
      const chips = h("div", {class: "chips"});
      // As drawn: agents, their tasks and pull requests as cards joined by
      // curved lines. The full graph (execution, dependencies, collaboration)
      // is kept one click away.
      const graphOn = r.q.get("view") === "graph";
      const views = h("div", {class: "chips"},
        h("a", {class: "chip" + (!graphOn ? " on" : ""), href: link("map", r.q.get("agent") ? {agent: r.q.get("agent")} : {}), text: "Cards"}),
        h("a", {class: "chip" + (graphOn ? " on" : ""), href: link("map", {...(r.q.get("agent") ? {agent: r.q.get("agent")} : {}), view: "graph"}), text: "Full graph"}));
      const slot = h("div", {class: "map-slot tall"});
      const board = h("div", {class: "flow-board glass"});
      root.append(h("div", {class: "toolbar"}, h("span", {class: "muted", text: "Show work by:"}), chips, h("span", {class: "spacer"}), views), graphOn ? slot : board);
      if (graphOn) slot.append($("map-shell"));
      return {
        update() {
          if (!state) return;
          chips.replaceChildren(h("a", {class: "chip" + (!agentFilter ? " on" : ""), href: link("map", graphOn ? {view: "graph"} : {}), text: "Everyone"}),
            ...agents().map((a) => { const v = vendorOf(a); return h("a", {class: "chip" + (agentFilter === a.id ? " on" : ""), href: link("map", {agent: a.peer, ...(graphOn ? {view: "graph"} : {})}), text: agentName(a.peer)}); }));
          if (graphOn) renderMap(); else drawFlow(board);
        },
        leave() { agentFilter = null; },
      };
    },
  };
  // The approved Agent map: three columns of cards (agents, tasks, pull
  // requests and dependants) with curved links drawn in SVG behind them.
  function drawFlow(board) {
    const ts = state.tasks.filter((t) => inProject(t) && (isOpen(t) || t.phase.state === "working"));
    const working = agents().filter((a) => a.current && (!agentFilter || agentFilter === a.id));
    const shown = agentFilter ? ts.filter((t) => working.some((a) => a.current.number === t.number && a.current.project === t.project) || t.journal.some((x) => "agent:" + x.peer === agentFilter)) : ts;
    if (!shown.length && !working.length) { board.replaceChildren(stateBox("No agent is working on anything right now. Deploy one from the Live map.", "", h("a", {class: "btn", href: link("deploy"), text: "Open the Live map"}))); return; }
    const key = (t) => t.project + "#" + t.number;
    const byKey = Object.fromEntries(ts.map((t) => [key(t), t]));
    const col = (cls) => h("div", {class: "flow-col " + cls});
    const left = col("agents"), mid = col("tasks"), right = col("outs");
    const links = [];
    const placed = new Set();
    const card = (id, title, sub, href, extra, external) => { placed.add(id); return h(href ? "a" : "div", {class: "flow-card", "data-id": id, ...(href ? {href} : {}), ...(external ? {target: "_blank", rel: "noopener noreferrer"} : {})}, extra || null, h("div", {}, h("b", {text: title}), h("small", {class: "muted", text: sub}))); };
    for (const a of working) {
      const v = vendorOf(a), c = a.current;
      left.append(card("a:" + a.id, v ? vendorName(v) : a.label, `${(FN[c.function] || c.function).toLowerCase()} #${c.number}`, agentHref(a.peer), v ? vav(v, 26) : null));
      links.push(["a:" + a.id, "t:" + c.project + "#" + c.number]);
    }
    const dependants = [];
    for (const t of shown) {
      mid.append(card("t:" + key(t), `#${t.number} ${t.title}`, `${t.project}${t.phase.rounds ? " · round " + t.phase.rounds : ""}`, taskHref(t)));
      for (const pr of t.prs) { if (!placed.has("p:" + pr.id)) right.append(card("p:" + pr.id, `PR #${pr.number}`, `${pr.state}${pr.branch ? " · " + pr.branch : ""}`, pr.url, null, true)); links.push(["t:" + key(t), "p:" + pr.id]); }
      for (const o of ts) if (o !== t && o.dependencies.includes(t.number) && o.project === t.project && !dependants.includes(o)) { dependants.push(o); links.push(["t:" + key(t), "d:" + key(o)]); }
    }
    for (const o of dependants) right.append(card("d:" + key(o), `#${o.number} ${o.title}`, `depends on ${o.dependencies.filter((n) => byKey[o.project + "#" + n]).map((n) => "#" + n).join(", ")}`, taskHref(o)));
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "flow-lines"); svg.setAttribute("aria-hidden", "true");
    board.replaceChildren(svg, h("div", {class: "flow-cols"}, left, mid, right));
    const drawLines = () => {
      if (!board.isConnected) return;
      const box = board.getBoundingClientRect();
      svg.replaceChildren(); svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
      const at = (id) => board.querySelector(`[data-id="${CSS.escape(id)}"]`);
      for (const [a, b] of links) {
        const ea = at(a), eb = at(b); if (!ea || !eb) continue;
        const ra = ea.getBoundingClientRect(), rb = eb.getBoundingClientRect();
        const x1 = ra.right - box.left, y1 = ra.top + ra.height / 2 - box.top, x2 = rb.left - box.left, y2 = rb.top + rb.height / 2 - box.top, mx = (x1 + x2) / 2;
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`);
        svg.append(path);
      }
    };
    // Redrawn when the board changes size (window, zoom) and once fonts have loaded.
    if (board._flowObserver) board._flowObserver.disconnect();
    if (window.ResizeObserver) { board._flowObserver = new ResizeObserver(() => requestAnimationFrame(drawLines)); board._flowObserver.observe(board); }
    requestAnimationFrame(drawLines);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => requestAnimationFrame(drawLines));
  }
  // A title shortened for a map label: cut at a word, and marked as cut (jarvis-map.js).
  const brief = window.JarvisMap.brief;
  function graphModel(snapshot) {
    const nodes = [], edges = [];
    const view = map.view;
    const depth = {};
    const ts = snapshot.tasks.filter((t) => inProject(t) && (showDone || isOpen(t) || t.phase.state === "working"));
    const ids = new Set(ts.map((t) => t.id));
    const byNumber = Object.fromEntries(ts.map((t) => [t.project + "#" + t.number, t]));
    const d = (t, seen = new Set()) => {
      if (depth[t.id] != null) return depth[t.id];
      if (seen.has(t.id)) return 0; seen.add(t.id);
      const deps = t.dependencies.map((n) => byNumber[t.project + "#" + n]).filter(Boolean);
      return (depth[t.id] = deps.length ? 1 + Math.max(...deps.map((x) => d(x, seen))) : 0);
    };
    ts.forEach((t) => d(t));
    for (const t of ts) {
      const working = t.phase.state === "working";
      const blocked = t.status === "blocked" || ["rejected", "stalled", "failed"].includes(t.phase.state);
      nodes.push({id: t.id, kind: "task", project: t.project, label: "#" + t.number, sub: brief(t.title, 28),
                  title: `#${t.number} ${t.title}\n${t.status}${t.phase.function ? " · " + t.phase.function + " " + t.phase.state : ""}\nClick to open`,
                  aria: `Task ${t.number}, ${t.title}, ${t.status}`, depth: depth[t.id], check: DONE.includes(t.status),
                  classes: [`status-${t.status.replace(/\s+/g, "-")}`, working ? "working" : "", blocked ? "blocked" : "", t.attention && t.attention.level === "critical" ? "attention" : ""].join(" ")});
    }
    if (view !== "dependencies") {
      for (const a of agents()) {
        nodes.push({id: a.id, kind: "agent", label: a.label, sub: a.current ? (FN[a.current.function] || "") + " #" + a.current.number : a.availability,
                    initial: (a.vendor || a.peer || "A").replace("peer-", "")[0].toUpperCase(), logo: LOGO[vendorOf(a)] || null, colour: vendorColour(vendorOf(a)),
                    title: `${a.label}\n${a.models.join(", ") || a.configured_model || "model not reported"}\nClick to open`, classes: a.availability, aria: `Agent ${a.label}, ${a.availability}`});
      }
    }
    if (view === "execution") {
      for (const p of snapshot.projects.filter((p) => p.status !== "not authorised" && (!project || p.name === project)))
        nodes.push({id: p.id, kind: "project", label: p.name, sub: p.status, title: `${p.name}: ${p.status}. Click to filter; double-click to collapse.`});
      for (const pr of snapshot.prs.filter(inProject))
        if (snapshot.edges.some((e) => e.kind === "delivers" && e.target === pr.id && ids.has(e.source)))
          nodes.push({id: pr.id, kind: "pr", project: pr.project, label: "PR " + pr.number, title: `PR #${pr.number} ${pr.title} (${pr.state})`, classes: "state-" + pr.state});
    }
    const present = new Set(nodes.map((n) => n.id));
    for (const e of snapshot.edges) {
      if (!present.has(e.source) || !present.has(e.target)) continue;
      if (view === "dependencies" && e.kind !== "depends") continue;
      if (view === "collaboration" && !["works", "handoff"].includes(e.kind)) continue;
      if (view === "execution" && e.kind === "handoff") continue;
      edges.push(e);
    }
    if (view === "collaboration") {
      const touched = new Set(edges.filter((e) => e.kind === "works").map((e) => e.target));
      return {nodes: nodes.filter((n) => n.kind !== "task" || touched.has(n.id)), edges};
    }
    return {nodes, edges};
  }
  function renderMap() {
    if (replay || replayMode || !state || !map) return;   // the Time Machine owns the map while it is open
    if (current?.watch) return;
    const {nodes, edges} = graphModel(state);
    map.setData(nodes, edges);
    map.dim(agentFilter ? (n) => n.id === agentFilter || n.kind === "project" || state.edges.some((e) => e.source === agentFilter && e.target === n.id) : null);
  }

  // ---- Replay (Time Machine)
  let replay = null;
  // True from the moment the Time Machine opens until it is left, also while
  // its history is loading or could not be loaded: the map is then historical
  // and read-only, and the live graph is never drawn into it.
  let replayMode = false;
  const LIVE_MAP_LABEL = $("map").getAttribute("aria-label");
  const REPLAY_WINDOW_LIMIT = 2000;   // the most events one window returns (runtime/tower.py)
  let streamReady = false;
  function watchLink(t) {
    return h("a", {class: "btn primary", href: link("replay", {live: 1, p: t.project, task: t.number}), text: "Watch live"});
  }
  function watchTasks(snapshot, selected, scope, task) {
    if (!snapshot || (task && !scope) || (selected && scope && selected !== scope)) return [];
    return snapshot.tasks.filter(t => (!selected || t.project === selected) &&
      (!scope || t.project === scope) && (task ? String(t.number) === task : isOpen(t)));
  }
  // Elapsed time of a stage attempt from its signed start (#208). A finish
  // shows the time since its start. A start counts as running only while the
  // runtime's current phase says that same attempt is working: a worker that
  // died leaves no outcome, and its clock must not run for ever.
  // ``phase`` is null when the feed is stale, so nothing is claimed as live.
  function stageElapsed(journal, x, now, phase) {
    const same = e => e.stage === x.stage && e.peer === x.peer && e.attempt === x.attempt
      && typeof e.ts === "number";
    const fmt = s => { const m = Math.round(s / 60);
      return s < 59.5 ? Math.round(s) + "s" : m < 60 ? m + "m" : Math.floor(m / 60) + "h " + m % 60 + "m"; };
    if (typeof x.ts !== "number") return "Elapsed unknown";
    if (x.action === "start") {
      const next = journal.filter(e => same(e) && e !== x && e.ts >= x.ts).sort((a, b) => a.ts - b.ts)[0];
      if (next && next.action !== "start") return "";
      const live = phase && phase.state === "working" && phase.stage === x.stage
        && phase.peer === x.peer && phase.since === x.ts;
      return live ? "Running " + fmt(Math.max(0, now - x.ts)) : "No outcome recorded";
    }
    const start = journal.filter(e => same(e) && e.action === "start" && e.ts <= x.ts)
      .sort((a, b) => b.ts - a.ts)[0];
    return start ? "Took " + fmt(x.ts - start.ts) : "Elapsed unknown";
  }
  function watchLive(root, r) {
    const scope = r.q.get("p"), task = r.q.get("task");
    const status = h("span", {role: "status"}), log = h("ol", {class: "feed replay-log"});
    const slot = h("div", {class: "map-slot"});
    const history = h("a", {class: "btn", href: link("replay"), text: "History and replay"});
    const heading = h("div", {class: "replay-controls"}, status, history);
    if (task) heading.append(h("a", {class: "btn", href: link("replay", {live: 1, p: scope}), text: "Live project"}));
    root.append(panel("Time Machine · Watch live", {}, heading),
      h("div", {class: "grid-2 replay-grid"}, slot, panel("Stage history", {note: "Latest first"}, log)));
    slot.append($("map-shell"));
    map.setData([], []);
    map.setReadOnly(true);
    const oldView = map.view;
    map.dim(null);
    map.setView("execution");
    $("map-shell").classList.add("watch-live");
    let closed = false;
    function draw() {
      const list = watchTasks(state, project, scope, task);
      const stale = !state || stateError || state.stale || !streamReady;
      const nodes = new Map(), edges = [], rows = [];
      const roles = {ready: "Blue · Build / repair", redteam: "Red · Attack", "review:1": "Review", "review:2": "Final check"};
      status.textContent = [stale ? "Waiting for fresh data" : "Live", scope || project || "All projects",
        task && list.length ? "#" + task + " · " + list[0].title + " · " + list[0].status : ""].filter(Boolean).join(" · ");
      for (const t of list) {
        const paused = t.labels.some(l => ["hold", "needs-human"].includes(l)) || t.status === "blocked";
        const running = !stale && !paused && t.phase.state === "working" && isOpen(t);
        nodes.set(t.id, {id: t.id, kind: "task", label: "#" + t.number, sub: paused ? "Paused" : t.status,
          title: t.title, classes: paused ? "blocked" : running ? "working" : ""});
        const peers = new Map();
        for (const x of t.journal) {
          rows.push({t, x});
          if (x.peer) peers.set(x.peer, x);
        }
        for (const [peer, x] of peers) {
          const id = "agent:" + peer, active = running && t.phase.peer === peer && x.action === "start";
          if (!nodes.has(id) || active) nodes.set(id, {id, kind: "agent", label: peerOf(id),
            initial: peerOf(id)[0]?.toUpperCase(), sub: roles[x.stage] || x.stage,
            logo: LOGO[vendorOf({peer})] || null, classes: active ? "working" : "idle"});
          edges.push({source: id, target: t.id, kind: "works", active});
        }
      }
      map.setData([...nodes.values()], edges);
      $("map-empty").hidden = !!nodes.size;
      if (!nodes.size) $("map-empty").textContent = "No matching tasks in the current project.";
      log.replaceChildren(...rows.sort((a,b) => b.x.ts - a.x.ts).map(({t,x}) =>
        h("li", {}, h("a", {href: taskHref(t)}, h("time", {text: stamp(x.ts)}),
          h("span", {text: [t.project + " #" + t.number, roles[x.stage] || x.stage, x.peer || x.vendor,
            x.action, x.attempt && "Attempt " + x.attempt,
            "Model " + (x.models && x.models.length ? x.models.join(", ") : "not recorded"),
            stageElapsed(t.journal, x, nowS(), stale ? null : t.phase), x.reason].filter(Boolean).join(" · ")})))));
      if (!rows.length) log.append(h("li", {text: "No recorded stages yet."}));
    }
    draw();
    map.fit();
    return {watch: true, update: draw, onEvent(e) {
      if (!streamReady || stateError || state?.stale || !watchTasks(state, project, scope, task)
          .some(t => t.project === e.project && t.number === e.task)) return;
      if (!closed) animate(e);
    }, leave() {
      closed = true; map.setData([], []); map.setReadOnly(false);
      $("map-shell").classList.remove("watch-live"); map.setView(oldView); $("map-empty").hidden = true;
    }};
  }

  PAGES.replay = {
    title: "History", nav: "tasks", subFor: r => r.q.get("live") === "1" ? "Time Machine · Live" : null,
    mount(root, r) {
      if (r.q.get("live") === "1") return watchLive(root, r);
      const range = h("select", {"aria-label": "Window"}, [["6", "last 6 hours"], ["24", "last 24 hours"], ["72", "last 3 days"], ["168", "last 7 days"]].map(([v, t]) => h("option", {value: v, text: t})));
      range.value = "24";
      const speed = h("select", {"aria-label": "Speed"}, [["60", "60×"], ["300", "300×"], ["1200", "1200×"], ["3600", "3600×"]].map(([v, t]) => h("option", {value: v, text: t})));
      const play = h("button", {type: "button", class: "primary", text: "▶ Play"});
      const scrub = h("input", {type: "range", class: "replay-scrub", min: "0", max: "1000", value: "0", "aria-label": "Timeline"});
      const log = h("ol", {class: "feed replay-log"});
      const slot = h("div", {class: "map-slot"});
      // As approved: what happened, newest first; then the Time Machine that plays it back on the map.
      const TONE = {"pr.merged": "good", "stage.passed": "good", "stage.rejected": "bad", "stage.failed": "bad"};
      const happened = h("div", {}); let drawn = "";
      const what = () => {
        const past = events.filter((e) => (!project || !e.project || e.project === project) && VERB[e.kind]).sort((a, b) => (b.ts || 0) - (a.ts || 0)), sig = state ? past.map((e) => e.id).join() + "." : "";
        if (sig === drawn && happened.firstChild) return; drawn = sig;
        happened.replaceChildren(panel("What happened", {note: !state ? "" : past.length > 40 ? `the latest 40 of ${past.length} real records` : `${plural(past.length, "real record")}, newest first`}, h("div", {class: "drows"}, past.length ? past.slice(0, 40).map((e) => drillRow(recordHref("event", e.id), describeEvent(e), stamp(e.ts), badge(VERB[e.kind].toLowerCase(), TONE[e.kind] || "live"))) : h("p", {class: "muted", text: state ? "Nothing recorded yet." : "Reading the records."}))));
      };
      what();
      root.append(happened,
        panel("Time Machine", {note: "replays recorded events on the map"}, h("div", {class: "replay-controls"}, play, scrub, h("label", {}, "From ", range), h("label", {}, "Speed ", speed),
          h("a", {class: "btn", href: link("replay", {live: 1}), text: "Watch live"}))),
        h("div", {class: "grid-2 replay-grid"}, h("div", {class: "stack"}, slot), panel("Timeline", {note: "historical, not live"}, log)));
      const shell = $("map-shell");
      slot.append(shell);
      // Over the map in full screen: what the record shows at this moment, and
      // the same Play and timeline controls, so the replay can be run from there.
      // Unknown until the history has loaded: never a zero that nothing recorded.
      // "A stage open" is what the record holds: a start with no outcome yet. It
      // is not a claim that the agent is working at that moment.
      const UNKNOWN = "–";
      const stat = (label) => { const b = h("b", {text: UNKNOWN}); return [h("div", {}, b, h("small", {text: label})), b]; };
      const [sWorking, nWorking] = stat("agents with a stage open"), [sTasks, nTasks] = stat("tasks with a stage open"), [sPassed, nPassed] = stat("stages passed so far"), [sRejected, nRejected] = stat("rejected so far");
      const play2 = h("button", {type: "button", class: "primary", text: "▶ Play", "aria-label": "Play or pause the replay"});
      const scrub2 = h("input", {type: "range", class: "replay-scrub", min: "0", max: "1000", value: "0", "aria-label": "Timeline"});
      const nowLine = h("p", {class: "replay-now", role: "status"});
      const hud = h("div", {class: "replay-hud"}, h("div", {class: "replay-stats"}, sWorking, sTasks, sPassed, sRejected), nowLine, h("div", {class: "replay-transport"}, play2, scrub2));
      // Either side of the orbit in full screen: one panel per agent, from the recorded events.
      const sides = [h("aside", {class: "replay-side left", "aria-label": "Agents at this moment"}), h("aside", {class: "replay-side right", "aria-label": "Agents at this moment"})];
      shell.append(hud, ...sides);
      shell.classList.add("replaying");
      replayMode = true;
      map.setReadOnly(true);
      map.setLayout("orbit");
      // Said to a screen reader too: this is a recording, and its nodes open nothing.
      $("map").setAttribute("aria-label", "Historical replay of recorded events, not live. Nodes do not open records here; the Timeline lists the same events.");
      $("replay-banner").hidden = false;   // the historical marker is up before, during and after loading
      $("replay-time").title = "Replay position: the moment being shown, not the time of the last recorded event";
      let items = [], shown = -2, wide = null;
      const requests = window.JarvisMap.latest();
      // Nothing known: an empty map, no agent panels, and dashes where the counts go.
      const blank = (message) => {
        replay = null; items = []; shown = -2;
        map.setData([], []); map.setProgress(null);
        for (const b of [nWorking, nTasks, nPassed, nRejected]) b.textContent = UNKNOWN;
        sides.forEach((x) => x.replaceChildren());
        nowLine.textContent = message;
        $("replay-time").textContent = UNKNOWN; $("replay-clock").textContent = message;
        scrub.value = scrub2.value = 0;
        play.textContent = play2.textContent = "▶ Play";
        const empty = $("map-empty"); empty.hidden = !message; empty.textContent = message;
      };
      const setPlaying = (on) => { replay.playing = on; play.textContent = play2.textContent = on ? "❚❚ Pause" : "▶ Play"; };
      async function load() {
        const hours = Number(range.value), now = Date.now() / 1000;
        // The window asked for replaces what is shown at once: while it loads, and
        // if it fails, nothing from an earlier window is left beside the message.
        const current = requests.begin();
        blank("Loading the recorded history…");
        log.replaceChildren(h("li", {}, h("span", {text: "Loading the recorded history…"})));
        const data = await api(`/api/jarvis/replay?since=${now - hours * 3600}&until=${now}`).catch(() => null);
        if (!current()) return;   // a newer window was asked for, or the page was left: this answer is dropped
        const win = window.JarvisMap.replayWindow(data, {project, since: now - hours * 3600, now, limit: REPLAY_WINDOW_LIMIT});
        if (!win.ok) {
          blank("The replay history could not be loaded.");
          log.replaceChildren(h("li", {}, h("span", {text: "The replay history could not be loaded. Nothing is shown rather than guessed; choose the window again to retry."})));
          return;
        }
        const evs = win.events, cut = win.cut, last = win.last;
        const cutNote = () => h("li", {class: "cut", role: "note"}, h("span", {text: `Only the first ${REPLAY_WINDOW_LIMIT.toLocaleString("en-GB")} recorded events of this window were returned, up to ${stamp(last)}. The replay stops there; what happened after it is not shown. Choose a shorter window to see the rest.`}));
        if (win.empty === "unknown") {
          // Cut, and none of what came back belongs to this project: its events
          // may lie in the part that was not returned. Unknown, not "none".
          blank(`This window was cut at ${stamp(last)} and holds no event for ${project} up to there. Whether ${project} has later events in it is not known.`);
          log.replaceChildren(cutNote());
          return;
        }
        replay = {events: evs, from: win.from, to: win.to, t: win.from, playing: false, cut};
        play.textContent = play2.textContent = "▶ Play";
        // The timeline covers several days, so each day is named once above its events.
        const rows = []; let day = "";
        items = evs.map((e, i) => {
          const d = new Date(e.ts * 1000).toLocaleDateString("en-GB", {weekday: "short", day: "numeric", month: "short"});
          if (d !== day) { day = d; rows.push(h("li", {class: "day", text: d})); }
          const li = feedItem(e, false); li.dataset.i = i; rows.push(li); return li;
        });
        if (cut) rows.push(cutNote());
        log.replaceChildren(...(evs.length ? rows
          : [h("li", {}, h("span", {text: "No events recorded in this window. History starts when this host first observed the workforce."}))]));
        shown = -2;
        $("replay-clock").textContent = "";
        apply(replay.from);
      }
      // The timeline keeps step with the replay: what has played is dimmed, the
      // latest event is marked and kept in view. Only the list scrolls, never the page.
      function follow(t) {
        const at = record.at;
        if (at === shown) return;
        shown = at;
        items.forEach((li, i) => { li.classList.toggle("past", i <= at); li.classList.toggle("now", i === at); });
        const li = items[Math.max(0, at)];
        if (li) {
          const top = Math.max(0, li.offsetTop - (log.clientHeight - li.offsetHeight) / 2);
          if (log.scrollTo) log.scrollTo({top, behavior: replay.playing && !reduced() ? "smooth" : "auto"}); else log.scrollTop = top;
        }
        nowLine.textContent = at >= 0 ? `${clock(replay.events[at].ts)} · ${describeEvent(replay.events[at])}` : "";
        // The agent panels, from the same recorded events and nothing else: what
        // each agent has open, how its recorded events fall across the window,
        // its last three events and its tallies so far.
        const cards = record.agents.map((a) => {
          const peak = Math.max(1, ...a.busy), peer = peerOf(a.id);
          // A stage with no recorded outcome is said to be open; one the record has since moved past says so.
          const sure = a.open.filter((o) => !o.unconfirmed), shown = sure.length ? sure : a.open, top = shown[shown.length - 1];
          const doing = !a.open.length ? "no open stage" : `${sure.length ? "open: " : "no outcome recorded: "}${top.function} #${top.task}` + (a.open.length > 1 ? ` +${a.open.length - 1} more` : "");
          const card = h("article", {class: "agent-card" + (a.working ? " working" : "")},
            h("header", {}, h("i", {"aria-hidden": "true"}), h("b", {text: peer}), h("span", {text: doing})),
            h("div", {class: "spark", role: "img", "aria-label": "Recorded events for this agent across the replay window (how many, not how long it worked)"},
              a.busy.map((n) => { const bar = h("i", {class: n ? "on" : ""}); bar.style.height = (n ? 22 + 78 * n / peak : 6) + "%"; return bar; })),
            h("ol", {class: "feed"}, a.last.map((e, k) => h("li", {class: k === a.last.length - 1 ? "now" : ""},
              h("span", {}, h("time", {text: clock(e.ts)}), h("span", {class: "k-" + e.kind.replace(".", "-"), text: describeEvent(e).replace(peer + " ", "")}))))),
            h("footer", {}, h("span", {class: "good"}, h("b", {text: a.passed}), " passed"), h("span", {class: "bad"}, h("b", {text: a.rejected}), " rejected"), h("span", {}, h("b", {text: a.failed}), " failed")));
          card.style.setProperty("--vc", vendorColour(vendorOf({peer})));
          return card;
        });
        sides[0].replaceChildren(...cards.filter((_, k) => k % 2 === 0)); sides[1].replaceChildren(...cards.filter((_, k) => k % 2 === 1));
      }
      let record = null;   // what the record shows at the replay position (JarvisMap.replayState)
      // The room kept clear round the map follows the panel: into and out of full
      // screen, and across the width where the agent panels appear, whether the
      // replay is playing, paused, loading or empty. The camera the person moved is left alone.
      function makeRoom() {
        // Whether the agent panels are on screen is read from the panels, as the
        // style sheet shows or hides them: a width measured here can disagree with
        // it when the page is scaled to fit a smaller window.
        const insets = window.JarvisMap.replayInsets({full: shell.matches(":fullscreen, .fullscreen"), panels: getComputedStyle(sides[0]).display !== "none"});
        const key = JSON.stringify(insets);
        if (key !== wide) { wide = key; map.setInsets(insets); }
      }
      function apply(t) {
        replay.t = t;
        record = window.JarvisMap.replayState(replay.events, t, {from: replay.from, to: replay.to});
        const nodes = [], edges = [];
        for (const a of record.agents) { const peer = peerOf(a.id), vendor = vendorOf({peer});
          nodes.push({id: a.id, kind: "agent", label: peer, initial: peer.replace("peer-", "")[0].toUpperCase(),
            logo: LOGO[vendor] || null, colour: vendorColour(vendor), classes: a.working ? "working" : a.unconfirmed ? "idle unconfirmed" : "idle"}); }
        for (const x of record.tasks) {
          // The record holds task numbers, not titles: a title shown here is today's, and says so.
          const live = state && state.tasks.find((y) => y.id === x.id);
          nodes.push({id: x.id, kind: "task", project: x.project, label: "#" + x.number, sub: live ? brief(live.title, 28) : "",
                      title: live ? `#${x.number} ${live.title}\n(the title as it is today; the replay records the task number only)` : "#" + x.number, check: x.state === "verified",
                      classes: `${x.state === "working" ? "working" : ""} ${x.state === "rejected" ? "blocked attention" : ""} ${x.state === "verified" ? "status-merged" : ""}`});
        }
        for (const e of record.edges) edges.push(e.kind === "works" ? {...e, colour: vendorColour(vendorOf({peer: peerOf(e.source)}))} : e);
        // The map keeps what is already drawn and frames itself, so this is
        // safe to call on every frame of the replay.
        map.setData(nodes, edges);
        makeRoom();
        const empty = $("map-empty"); empty.hidden = nodes.length > 0;
        empty.textContent = replay.events.length ? "No agent had started a stage yet at this point. Press Play or drag the timeline." : "";
        const when = new Date(t * 1000);
        $("replay-time").textContent = when.toLocaleTimeString("en-GB");
        $("replay-clock").textContent = when.toLocaleDateString("en-GB", {weekday: "short", day: "numeric", month: "short", year: "numeric"});
        scrub.value = scrub2.value = Math.round(1000 * (t - replay.from) / Math.max(1, replay.to - replay.from));
        map.setProgress((t - replay.from) / Math.max(1, replay.to - replay.from));
        nWorking.textContent = record.stats.open_agents; nTasks.textContent = record.stats.open_tasks;
        nPassed.textContent = record.stats.passed; nRejected.textContent = record.stats.rejected;
        follow(t);
      }
      function tick(prev) {
        if (!replay || !replay.playing) return;
        requestAnimationFrame((now) => {
          if (!replay || !replay.playing) return;
          const dt = prev ? (now - prev) / 1000 : 0, sp = Number(speed.value);
          let t = Math.min(replay.to, replay.t + dt * sp);
          const next = replay.events.find((e) => e.ts > replay.t);
          if (next && next.ts - t > sp * 1.5) t = next.ts - sp * .5;
          if (!next) t = replay.to;
          for (const e of replay.events) if (e.ts > replay.t && e.ts <= t) setTimeout(() => animate(e), 30);
          apply(t);
          if (t >= replay.to) { setPlaying(false); return; }
          tick(now);
        });
      }
      const toggle = async () => {
        if (!replay) await load();
        if (!replay || !replayMode) return;
        setPlaying(!replay.playing);
        if (replay.playing) { if (replay.t >= replay.to) apply(replay.from); tick(0); }
      };
      const seek = (input) => { if (replay) apply(replay.from + (replay.to - replay.from) * Number(input.value) / 1000); };
      play.addEventListener("click", toggle); play2.addEventListener("click", toggle);
      scrub.addEventListener("input", () => seek(scrub)); scrub2.addEventListener("input", () => seek(scrub2));
      range.addEventListener("change", load);
      // Entering or leaving full screen while paused: redraw once so the map makes room for the controls.
      const onFull = () => { makeRoom(); if (replay && !replay.playing) apply(replay.t); };
      document.addEventListener("fullscreenchange", onFull);
      window.addEventListener("resize", makeRoom);
      makeRoom();
      map.setData([], []);
      load();
      return {update: what, leave() {
        requests.cancel();   // an answer still on its way is dropped: it must not clear the live map or bring the banner back
        replay = null; replayMode = false; document.removeEventListener("fullscreenchange", onFull); window.removeEventListener("resize", makeRoom); hud.remove(); sides.forEach((x) => x.remove()); shell.classList.remove("replaying"); $("replay-banner").hidden = true; $("map-empty").hidden = true;
        $("map").setAttribute("aria-label", LIVE_MAP_LABEL); $("replay-time").removeAttribute("title");
        map.setData([], []); map.setProgress(null); map.setLayout("force"); map.setInsets(null); map.setReadOnly(false); }};
    },
  };

  // ---- Performance
  PAGES.performance = {
    title: "Performance", nav: "ledger",
    mount(root) {
      const box = h("div", {class: "card-grid"});
      root.append(h("p", {class: "lede", text: "Unknown values stay unknown. Single-agent baselines are not yet measured, so no comparison is claimed."}), box);
      return {
        update() {
          if (!needState(box)) return;
          box.replaceChildren();
          const card = (title, big, note, ratio, href) => {
            const c = h(href ? "a" : "article", {class: "glass stat", href, style: href ? "color:inherit" : null}, h("h3", {text: title}), h("div", {class: "big", text: big == null ? "unknown" : String(big)}));
            if (ratio != null) c.append(h("div", {class: "meter"}, h("i", {style: `width:${Math.round(ratio * 100)}%`})));
            c.append(h("small", {text: note})); box.append(c);
          };
          const j = journal();
          const passed = j.filter((r) => r.action === "passed").length, rejected = j.filter((r) => r.action === "rejected").length, decided = passed + rejected;
          card("Stage acceptance", decided ? Math.round(100 * passed / decided) + "%" : null, `${passed} passed of ${decided} decided stages observed.`, decided ? passed / decided : null, link("journal"));
          card("Verified in 24 h", j.filter((r) => JOURNAL_FILTERS.verified[1](r) && within(r.ts, "24h")).length, "Passed independent verification.", null, link("journal", {f: "verified", w: "24h"}));
          card("Merged in 24 h", tasks().filter(TASK_FILTERS["merged-24h"][1]).length, "Tasks whose pull request merged.", null, link("tasks", {f: "merged-24h"}));
          card("Rejections in 24 h", j.filter((r) => JOURNAL_FILTERS.rejected[1](r) && within(r.ts, "24h")).length, "Independent reviewers rejecting work.", null, link("journal", {f: "rejected", w: "24h"}));
          for (const a of state.performance.agents) {
            const ag = agents().find((x) => x.id === a.agent);
            card(ag ? ag.label : a.name, a.build_pass_rate == null ? `${a.passed} passed` : Math.round(a.build_pass_rate * 100) + "% of " + a.samples + " builds passed first time",
              `${a.starts} stage starts · ${a.passed} passed · ${a.rejected} rejected` + (a.build_failed ? ` · ${a.build_failed} builds failed` : "") + (a.samples && a.build_pass_rate == null ? ` · ${a.samples} ended builds (too few for a rate)` : ""), a.build_pass_rate, agentHref(peerOf(a.agent)));
          }
          card("Token usage and cost", state.ledger && state.ledger.status === "connected" ? "see Ledger" : null,
            state.ledger && state.ledger.status === "connected" ? "From the runtime ledger." : "Unknown: the runtime ledger has not been received by this host.", null, link("ledger"));
        },
      };
    },
  };

  // ---- Collective memory
  PAGES.memory = {
    title: "Collective memory", nav: "learning",
    mount(root, r) {
      const f = ["all", "validated", "unverified"].includes(r.q.get("f")) ? r.q.get("f") : "all";
      let q = (r.q.get("q") || "").toLowerCase();
      const head = h("div", {class: "toolbar"}), body = h("div", {class: "stack"}, stateBox("Reading lessons from GitHub…"));
      const tools = h("div", {class: "toolbar"}, searchBox("Search lessons…", q, (v) => { q = v; draw(); }));
      root.append(h("p", {class: "lede", text: "The runtime records a candidate lesson only when a reviewer’s finding was corrected and the work then passed review, CI and the staging merge. Agents see a lesson only after a trusted person confirms it with a 👍 on GitHub."}),
        head, tools, body);
      async function load() { try { memory = await api("/api/jarvis/memory"); } catch (err) { memory = {status: "unavailable", reason: err.message, lessons: []}; } draw(); }
      function draw() {
        if (!memory) return;
        const all = memory.lessons || [];
        const counts = {all: all.length, validated: all.filter((l) => l.status === "validated").length, unverified: all.filter((l) => l.status !== "validated").length};
        head.replaceChildren(filterChips("memory", {all: ["All"], validated: ["Validated"], unverified: ["Awaiting confirmation"]}, f, counts));
        tools.hidden = head.hidden = memory.status !== "connected";
        if (memory.status !== "connected") { body.replaceChildren(h("div", {class: "notice warn", text: memory.reason || "Memory is unavailable on this host."})); return; }
        const list = all.filter((l) => f === "all" || (f === "validated" ? l.status === "validated" : l.status !== "validated"))
          .filter((l) => !q || `${l.text} ${l.task} ${l.applies_to.join(" ")}`.toLowerCase().includes(q));
        const repo = memory.repository;
        body.replaceChildren(
          h("p", {class: "muted"}, `${plural(all.length, "lesson")} on `, memory.volumes.length ? memory.volumes.map((v, i) => [i ? ", " : "", ext("volume #" + v, `https://github.com/${repo}/issues/${v}`)]) : "no memory volume yet",
            memory.trusted_reviewers ? "" : ". No trusted reviewer ids are configured on this host, so every lesson shows as awaiting confirmation."),
          list.length ? h("ul", {class: "items"}, list.map((l) => h("li", {}, h("div", {class: "item " + (l.status === "validated" ? "lvl-info" : "lvl-warning")},
            h("div", {class: "btn-row"}, badge(l.status === "validated" ? "validated" : "awaiting confirmation", l.status === "validated" ? "good" : "warn"), badge(`confidence ${Math.round((l.confidence || 0) * 100)}%`)),
            h("p", {style: "margin:6px 0"}, h("a", {href: recordHref("lesson", all.indexOf(l)), text: l.text})),
            h("small", {}, "From ", l.evidence.issue ? h("a", {href: taskHrefN("Ledger’s Lab", l.evidence.issue), text: `#${l.evidence.issue}`}) : "unknown task",
              l.task ? ` ${l.task}` : "", l.evidence.pr ? [" · ", ext(`PR #${l.evidence.pr}`, `https://github.com/${repo}/pull/${l.evidence.pr}`)] : "",
              l.applies_to.length ? " · files: " + l.applies_to.join(", ") : ""))))) : stateBox(all.length ? "No lessons match." : "No lessons recorded yet. They appear after a corrected review passes all checks."));
      }
      load();
      return {update: () => {}};
    },
  };

  // ---- Settings
  PAGES.settings = {
    title: "Settings",
    mount(root) {
      // As drawn: Voice and Appearance on the left, Data sources on the
      // right; capabilities and the session controls kept below them.
      const sources = h("ul", {class: "src-list"}), caps = h("div"), prefsBox = h("div"), looks = h("div"), session = h("div");
      const youBox = h("div");
      root.append(panel("You and me", {note: "kept with your sign-in"}, youBox), h("div", {class: "grid-2 settings-grid"},
        h("div", {class: "stack"}, panel("Voice", {note: "kept in this browser"}, prefsBox), panel("Appearance", {}, looks)),
        h("div", {class: "stack"}, panel("Data sources", {note: "what each figure is built from"}, sources), panel("Capabilities on this host", {}, caps), panel("Session", {}, session))));
      const tabs = root.querySelector(".tabs-row"); if (tabs) root.children[1].after(tabs);      // as drawn: you first, then the tabs
      const saved = h("p", {class: "muted", role: "status"});
      const pref = (key, label, help, onChange) => h("label", {class: "pref"}, h("input", {type: "checkbox", class: "switch", checked: !!prefs[key], on: {change: (e) => { prefs[key] = e.target.checked; savePrefs(); saved.textContent = `Saved: ${label} ${e.target.checked ? "on" : "off"}.`; if (onChange) onChange(e); }}}),
        h("span", {}, h("b", {text: label}), h("br"), h("span", {class: "muted", text: help})));
      const whoBox = h("div", {class: "mrow", hidden: ""}, h("span", {}, h("b", {text: "Who answers: " + (maker() ? maker().name : "automatic, I choose")}), h("small", {text: "Or say “switch to Claude” or “go back to automatic”. On automatic, the LLM Layer picks for each question, and each answer shows who gave it and why."})),
        h("button", {type: "button", class: "btn", text: "Change", on: {click: () => { choosing = !choosing; companies.hidden = !choosing; }}}));
      let choosing = false;
      const companies = h("label", {class: "pref wide", for: "company", hidden: ""}, h("span", {}, h("b", {text: "Who should answer?"})),
          h("select", {id: "company", on: {change: (e) => { const wrong = change({do: "company", to: e.target.value || "auto"}); saved.textContent = wrong || "Saved."; whoBox.querySelector("b").textContent = "Who answers: " + (maker() ? maker().name : "automatic, I choose"); }}},
            [["", "Automatic"], ...Talk.makers.map((m) => [m.id, m.name])].map(([v, l]) => h("option", {value: v, selected: v === (prefs.company || "") ? "" : null, text: l}))));
      const nameBox = h("input", {type: "text", id: "call-me", maxlength: "30", autocomplete: "off", value: myName(), "aria-describedby": "call-me-help", on: {change: (e) => {
        const name = Talk.nameIn(e.target.value); if (e.target.value.trim() && !name) { saved.textContent = "That doesn't look like a name. Letters only, up to three words."; return; }
        prefs.callMe = name; savePrefs(); e.target.value = myName(); renderChrome(); saved.textContent = myName() ? `Saved: I'll call you ${myName()}.` : "Saved: I won't use a name."; }}});
      const soundBox = h("input", {type: "text", id: "say-as", maxlength: "30", autocomplete: "off", value: prefs.sayAs && prefs.sayAs.name === myName() ? prefs.sayAs.as : "", placeholder: "Vid-yah", on: {change: (e) => {
        const as = Talk.nameIn(e.target.value); if (e.target.value.trim() && !as) { saved.textContent = "Letters only, please, written the way it sounds."; return; }
        prefs.sayAs = as ? {name: myName(), as} : null; savePrefs(); saved.textContent = as ? "Saved: I'll say it like that." : "Saved: I'll say it as it's spelt."; }}});
      const dots = h("div", {class: "dots", role: "group", "aria-label": "Colour"}, [["blue", "#1C7DFF"], ...["red", "orange", "gold", "yellow", "green", "teal", "purple", "pink", "silver"].map((n) => [n, Look.parse(n).hex])].map(([n, hex]) => {
        const on = n === "blue" ? !prefs.look : prefs.look === hex;
        return h("button", {type: "button", title: n, "aria-label": n, "aria-pressed": String(on), on: {click: () => change({do: "colour", to: n})}}, h("i", {style: "background:" + hex})); }));
      const naming = h("div", {hidden: ""}), change1 = h("button", {type: "button", class: "btn", "aria-expanded": "false", "aria-controls": "naming", text: "Change", on: {click: () => {
        naming.hidden = !naming.hidden; change1.textContent = naming.hidden ? "Change" : "Done"; change1.setAttribute("aria-expanded", String(!naming.hidden)); if (!naming.hidden) nameBox.focus(); }}});
      naming.id = "naming";
      youBox.append(h("div", {class: "mrow"}, h("span", {}, h("b", {text: myName() ? `I call you ${myName()}` : "I don’t know your name yet"}), h("small", {text: "Or say “call me…”."})), change1), naming);
      naming.append(h("label", {class: "pref wide", for: "call-me"}, h("span", {}, h("b", {text: "What I call you"}), h("br"), h("span", {class: "muted", id: "call-me-help", text: "Or say “call me…”. Kept with your sign-in. The times you used me in the last week, for the greeting, stay in this browser."})), nameBox),
        h("label", {class: "pref wide", for: "say-as"}, h("span", {}, h("b", {text: "How your name sounds"}), h("br"), h("span", {class: "muted", text: "Only if I say it wrong. Write it the way it sounds, or say “it's pronounced…”."})), soundBox));
      youBox.append(h("div", {class: "mrow"}, h("span", {}, h("b", {text: "What I remember about you"}), h("small", {text: me ? `${plural(knownOfMe().length, "thing")}. ${me.via === "password" ? "Shared by everyone with the administrator password." : `Only you can see ${knownOfMe().length === 1 ? "it" : "them"}.`}` : "Not read yet."})), h("a", {class: "btn", href: link("you"), text: "Open"})),
        h("div", {class: "mrow wrap"}, h("span", {}, h("b", {text: "Colour"}), h("small", {text: "Or say “make it red”, any colour you like. Blue is the usual one."})), dots), whoBox, companies);
      prefsBox.append(
        pref("speakAll", "Read every reply aloud", "Off: Quadrahelm only speaks when you talk to it with the microphone. On: it also reads replies to typed questions and button clicks, which uses ElevenLabs credits each time."),
        pref("dailyBrief", "Daily briefing", "The first time you open Quadrahelm each day it gives you the briefing."),
        pref("intro", "Talking intro", "Plays as you sign in: music, the globe, a greeting and the briefing read aloud, and then it listens. If your browser holds sound back, tap once to start it. Uses ElevenLabs credits when it speaks. The greeting goes by your clock and how long you have used Quadrahelm this week, noted in this browser only and cleared when you switch this off.", (e) => { if (!e.target.checked) forgetVisits(); }),
        pref("introMusic", "Music in the intro", "Plays quietly behind the intro and stops when it ends."),
        h("div", {class: "btn-row"}, h("button", {type: "button", class: "btn", text: "Play the intro now", on: {click: introNow}})),
        h("label", {class: "pref"}, h("input", {type: "checkbox", class: "switch", checked: !!wake, on: {change: (e) => { const text = setWake(e.target.checked); e.target.checked = !!wake; say("jarvis", text); }}}),
          h("span", {}, h("b", {text: "Wake word “Quadrahelm”"}), h("br"), h("span", {class: "muted", text: "Listens in this tab for “Quadrahelm” using your browser’s speech recognition. Pauses while you’re talking to Quadrahelm. Off unless you switch it on; it asks first."}))), saved);
      looks.append(h("div", {class: "btn-row", role: "group", "aria-label": "Appearance"}, [["dark", "Dark"], ["light", "Light"], ["system", "Match my system"]].map(([k, l]) =>
            h("button", {type: "button", class: "chip" + ((prefs.theme || "dark") === k ? " on" : ""), "aria-pressed": (prefs.theme || "dark") === k ? "true" : "false", text: l,
              on: {click: () => { prefs.theme = k; savePrefs(); applyTheme(); saved.textContent = `Saved: appearance ${l.toLowerCase()}.`; mount(); }}}))),
        h("p", {class: "muted", text: "Motion is kept to a minimum, and switched off when your device asks for reduced motion."}));
      return {
        update() {
          if (!needState(sources)) return;
          whoBox.hidden = !chosenModels();
          const s = state.sources, row = (name, level, status, help) => h("li", {}, h("div", {}, h("b", {text: name}), h("small", {class: "muted", text: help})), h("span", {class: "pill " + (level === "ok" ? "good" : level), text: status}));
          const actions = Object.values(s.actions || {}), why = s.why || {};
          sources.replaceChildren(
            ...s.github.filter((g) => g.status !== "not authorised").map((g) => row("GitHub · " + g.project, g.status === "connected" ? "ok" : g.status === "stale" ? "warn" : "bad", g.status, g.status !== "connected" && why.github ? why.github : `Issues and pull requests, ${g.fetched_at ? "read " + ago(g.fetched_at) : "not read yet"} via ${s.github_access}.`)),
            row("Journal", s.journal.startsWith("signature") ? "ok" : "warn", s.journal.startsWith("signature") ? "verified" : "unverified", why.journal || s.journal),
            row("Runs", actions.length && actions.every((v) => v === "connected") ? "ok" : "warn", actions.length ? (actions.every((v) => v === actions[0]) ? actions[0] : Object.entries(s.actions).map(([k, v]) => `${k}: ${v}`).join(", ")) : "unknown", "GitHub Actions jobs per project."),
            row("Ledger", s.ledger === "connected" ? "ok" : "warn", s.ledger || "unknown", why.ledger || "Spending and model usage from the runtime."),
            row("Controls", s.controls === "confirmed" ? "ok" : "warn", s.controls || "unknown", why.controls || "Whether Control Centre changes reach the hosted runners."),
            ...(why.storage ? [row("Storage", "warn", "at risk", why.storage)] : []),
            row("Writes", s.writes === "enabled" ? "ok" : "warn", s.writes || "unknown", why.writes || "Task creation, labels and replies on GitHub."),
            row("Assistant", state.capabilities.assistant ? "ok" : "warn", s.assistant || "unknown", why.assistant || "Free-form questions beyond the built-in commands."));
          caps.replaceChildren(dl([
            ["You", state.operator ? "signed in as the administrator" : "read-only (not the administrator)"],
            ["GitHub writes", state.capabilities.write_repository || "off: set LEDGERSLAB_JARVIS_TOKEN"],
            ["Kill switch", !state.capabilities.kill_switch ? "unavailable" : s.controls === "confirmed" ? "available here, and published for the agents on GitHub" : "available here only: not confirmed for the agents on GitHub"],
            ["Voice", state.voice.provider === "elevenlabs" ? `ElevenLabs (${state.voice.speak_model || "default"} / ${state.voice.listen_model || "default"})` : "browser speech (ELEVENLABS_API_KEY not set)"],
            ["Freshness", state.stale ? "stale" : "live", ],
            ["Configuration guide", ext("docs/jarvis.md", "https://github.com/LedgersLabAI/ledgerslab/blob/staging/docs/jarvis.md")],
          ]));
          session.replaceChildren(h("p", {class: "muted", text: state.operator ? "You can act: every change asks you to confirm and is checked on GitHub." : "You can look but not act."}),
            h("div", {class: "btn-row"}, h("a", {class: "btn", href: link("admin"), text: "Control Centre"}), h("a", {class: "btn", href: "/tower", text: "Classic tables"}),
              h("button", {class: "btn", type: "button", text: "Replay the tour", on: {click: () => showTour(true)}}),
              h("button", {class: "btn", type: "button", text: "Sign out", on: {click: signOut}})));
        },
      };
    },
  };

  // ---- Command workspace
  PAGES.command = {
    title: "Conversation", nav: "needs-you", sub: "Talk to Quadrahelm: questions, instructions and navigation",
    mount(root) {
      const log = h("div", {class: "convo full", id: "convo-full", "aria-live": "polite"});
      // As drawn: this page has its own box to type in (the panel's mic stays in the panel).
      const input = h("textarea", {rows: "2", class: "page-ask", placeholder: "Ask Quadrahelm, or tell it what to do", "aria-label": "Message Quadrahelm"});
      const send = () => { const t = input.value.trim(); if (t) { input.value = ""; ask(t, {inPage: true}); } };
      input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); input.style.height = "auto"; } });
      // Same composer as the panel: box on top, a row below with the hint and a round Send arrow.
      input.rows = 1;
      const grow = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px"; };
      input.addEventListener("input", grow);
      const sendBtn = h("button", {type: "button", class: "send-btn", "aria-label": "Send", on: {click: () => { send(); grow(); }}});
      const arrow = document.querySelector("#ask .send-btn svg");      // the panel's arrow, same icon
      if (arrow) sendBtn.append(arrow.cloneNode(true)); else sendBtn.textContent = "↑";
      const composer = h("div", {class: "ask composer page-composer"}, input,
        h("div", {class: "composer-row"}, h("span", {class: "hint", text: "Enter to send · Shift+Enter for a new line"}), sendBtn));
      const suggestions = ["Brief me", "What needs me?", "Anything I should know?", "Who is working?", "What was completed overnight?", "Compare the agents", "Show the dependency view", "Help"];
      root.append(h("div", {class: "command-shell"},
        h("div", {class: "suggest"}, suggestions.map((s) => h("button", {class: "chip", type: "button", text: s, on: {click: () => ask(s)}}))),
        panel("Conversation", {note: "actions always ask you to confirm; nothing bypasses the Control Centre or GitHub permissions"}, log, h("div", {class: "model-pick", hidden: ""}), composer)));
      renderConvo(); renderModelPick();
      setTimeout(() => input.focus(), 50);
      return {};
    },
  };

  PAGES.notfound = {title: "Not found", mount(root) { root.append(stateBox("There is no page at this address.", "", h("a", {class: "btn", href: link("dashboard"), text: "Go home"}))); return {}; }};

  // ------------------------------------------------------------------ events
  function animate(e) {
    if (!map) return;
    const task = e.task && e.project ? `task:${e.project}#${e.task}` : null;
    if (e.kind === "stage.started" && e.agent && task) map.flow(e.agent, task, "flow");
    else if (e.kind === "stage.passed" && e.agent && task) { map.flow(e.agent, task, "pass"); map.shock(task, "pass"); }
    else if (e.kind === "stage.rejected" && task) {
      map.shock(task, "");
      const t = state && state.tasks.find((x) => x.id === task);
      const builder = t && (t.journal.find((r) => r.stage === "ready") || {}).peer;
      const owner = current;
      if (builder) setTimeout(() => { if (current === owner) map.flow(task, "agent:" + builder, "reject"); }, 500);
    } else if (e.kind === "pr.merged" && task) map.shock(task, "pass");
    else if (e.kind === "job.started" && task) map.highlight(task);
  }
  function handleEvents(list, fresh) {
    let added = 0;
    for (const e of list) {
      if (e.seq <= lastSeq) continue;
      lastSeq = e.seq; events.push(renamed(e)); added++;
      if (fresh && !replay && !current?.watch) { animate(e); pulse(e); }
      if (fresh && current && current.onEvent && (!project || !e.project || e.project === project)) current.onEvent(e);
    }
    if (events.length > 400) events.splice(0, events.length - 400);
    if (fresh && added) setTimeout(refresh, 400);
  }
  // Something just happened: the panel it belongs to lights up.
  function pulse(e) {
    const page = e.kind === "pr.merged" ? "replay" : e.kind.startsWith("job.") || e.kind.startsWith("stage.") ? "agents" : null;
    if (page) Home.glow(page);
  }
  // The message box grows with what you type (up to its maximum height).
  (function autoGrow() { const t = $("ask-text"); if (!t) return; const fit = () => { t.style.height = "auto"; t.style.height = Math.max(44, Math.min(t.scrollHeight, 120)) + "px"; };
    t.addEventListener("input", fit); $("ask").addEventListener("submit", () => setTimeout(fit, 0)); })();
  // History arrives 500 at a time, oldest first: read every page so the
  // newest events (the ones Home shows) are always loaded.
  async function loadEvents() {
    for (let i = 0; i < 20; i++) {
      const data = await api("/api/jarvis/events?after=" + lastSeq).catch(() => null);
      if (!data) return;
      handleEvents(data.events, false);
      if ((data.events || []).length < 500) return;
    }
  }
  function streamStatus(ok) {
    streamReady = ok;
    if (current?.watch) current.update();
  }
  function connectStream() {
    if (!window.EventSource) { setInterval(async () => { const d = await api("/api/jarvis/events?after=" + lastSeq).catch(() => null); streamStatus(!!d); if (d) handleEvents(d.events, true); }, 15000); return; }
    const open = () => {
      const src = new EventSource("/api/jarvis/stream?after=" + lastSeq);
      src.onopen = () => streamStatus(true);
      src.addEventListener("jarvis", (m) => { try { handleEvents([JSON.parse(m.data)], true); } catch (_) { /* ignore a malformed event */ } });
      src.onerror = () => { streamStatus(false); src.close(); setTimeout(open, 4000); };
    };
    open();
  }

  // ------------------------------------------------------------------ conversation
  const messages = []; let pending = null, peekTimer = null;
  function linkify(text) {
    const out = []; let last = 0;
    for (const m of text.matchAll(/#(\d{1,7})\b/g)) {
      const n = Number(m[1]);
      const t = state && state.tasks.find((x) => x.number === n && (!project || x.project === project));
      const gh = t ? null : ghUrl(repoOf(project), n);
      if (!t && !gh) continue;
      out.push(text.slice(last, m.index), t ? h("a", {href: taskHref(t), text: m[0]}) : h("a", {class: "gh", href: gh, target: "_blank", rel: "noopener noreferrer", text: m[0]}));
      last = m.index + m[0].length;
    }
    out.push(text.slice(last));
    return out;
  }
  function msgNode(m) {
    const node = h("div", {class: `msg ${m.who}${m.err ? " err" : ""}${m.busy ? " busy" : ""}`});
    node.append(h("span", {}, m.who === "jarvis" ? linkify(m.text) : m.text));
    if (m.by) node.append(h("small", {class: "by", text: m.by}));
    if (m.proposal && pending === m.proposal) {
      node.append(h("div", {}, h("span", {class: "needs", text: "NEEDS YOUR APPROVAL"})),
        h("div", {class: "confirm"}, h("button", {class: "btn go", type: "button", text: "Confirm", on: {click: () => confirmPending(m.proposal)}}),
          h("button", {class: "btn", type: "button", text: "Cancel", on: {click: () => cancelPending()}})));
    }
    return node;
  }
  // An answer longer than its space says so: it gets a scroll bar, and its last line fades until you reach the end.
  let heardLast = "";
  function fits() {
    const box = $("it"), over = box.scrollHeight - box.clientHeight > 4;
    box.classList.toggle("over", over); box.classList.toggle("more", over && box.scrollHeight - box.clientHeight - box.scrollTop > 4);
    if (over) box.tabIndex = 0; else box.removeAttribute("tabindex");
  }
  $("it").addEventListener("scroll", fits, {passive: true});
  if (window.ResizeObserver) new ResizeObserver(fits).observe($("it"));
  function renderConvo() {
    // The panel keeps the whole conversation: replies never pop up and vanish.
    const full = $("convo-full");
    if (full) { full.replaceChildren(...messages.map(msgNode)); full.scrollTop = full.scrollHeight; }
    // On the globe's screen: the last thing it said, what you said just before it, and what you can press.
    const it = messages[messages.length - 1], said = it && it.who === "you" ? it : messages[messages.length - 2], box = $("it");
    $("you").textContent = said && said.who === "you" ? said.text : "";
    const words = !it || it.who === "you" ? "" : it.text;
    box.replaceChildren(...linkify(words)); box.className = [words.length > 150 && "long", it && it.busy && "busy", it && it.err && "err"].filter(Boolean).join(" ");
    if (words !== heardLast) { heardLast = words; box.scrollTop = 0; }
    fits();
    const by = it && it.by && it !== said ? h("small", {id: "by", text: it.by}) : null; if ($("by")) $("by").remove(); if (by) box.after(by);
    const asks = it && it.proposal && pending === it.proposal ? it.proposal : null;
    const next = it && it.next;
    $("acts").replaceChildren(...(next ? [h("button", {type: "button", class: "go", text: "Yes", on: {click: () => ask("Yes")}}), h("button", {type: "button", text: "Not now", on: {click: () => ask("Not now")}})] : asks ? [h("button", {type: "button", class: "go", text: "Yes, go ahead", on: {click: () => confirmPending(asks)}}), h("button", {type: "button", text: "Not now", on: {click: () => cancelPending()}})] : []));
  }
  function say(who, text, extra = {}) {
    const m = {who, text, at: Date.now(), ...extra};
    messages.push(m); if (messages.length > 80) messages.shift();
    renderConvo(); if (window.QuadrahelmStage) window.QuadrahelmStage.heard(m);
    return m;
  }
  // The server went away while you were talking or typing: say so once, and say when it's back.
  let gone = null;
  function serverDown(busy) {
    if (gone && busy) { Object.assign(busy, {busy: false, err: true, text: "Still no answer from the server. I’ll tell you when it’s back.", at: Date.now()}); renderConvo(); }
    if (gone) return;
    const text = "Quadrahelm’s server isn’t answering. It’s probably restarting, which takes a minute or two. I’ll tell you when it’s back.";
    if (busy) { Object.assign(busy, {busy: false, err: true, text, at: Date.now()}); renderConvo(); } else say("jarvis", text, {err: true});
    const look = async () => {
      let back = await api("/healthz", undefined, {soft: true, timeout: 10000}).then((r) => r.ok === true, () => false);
      // It can go away again before the page has caught up: only a page that has caught up says it's back.
      if (back) try { await refresh(); back = !(stateError && (stateError.down || !stateError.status)); } catch (err) { console.error(err); }
      if (!back) { gone = setTimeout(look, 3000); return; }
      gone = null;
      if (!asleep) say("jarvis", "I’m back. Please ask me again.");
    };
    gone = setTimeout(look, 3000);
  }
  async function confirmPending(proposal) {
    proposal = proposal || pending;
    if (!proposal) return;
    // An emergency stop takes one yes, spoken or pressed: a box asking for a reason would hold it up.
    const reason = proposal.kind === "master_stop" ? "Emergency stop via Quadrahelm" : "";
    pending = null;
    const busy = say("jarvis", "Working on it", {busy: true});
    try {
      const res = await api("/api/jarvis/confirm", {token: proposal.token, reason});
      if (res.ok && res.hold_cleared) {
        const task = state.tasks.find(t => t.project === res.project && t.number === res.number);
        if (task) { followups.set(task.id, res); renderRecovery(); }
      }
      Object.assign(busy, {busy: false, text: res.message, err: res.ok === false, at: Date.now()}); remember("it", res.message); renderConvo(); speak(res.message, voiceTurn);
      setTimeout(refresh, 1500);
    } catch (err) {
      const text = err.data && err.data.refused ? err.message : "Couldn't confirm the result. Check GitHub before trying again. " + err.message;
      Object.assign(busy, {busy: false, err: true, text, at: Date.now()}); remember("it", text); renderConvo(); speak(text, voiceTurn);
    }
    if (current && current.update) current.update();
  }
  function cancelPending() { pending = null; remember("it", "Cancelled. Nothing was changed."); say("jarvis", "Cancelled. Nothing was changed."); if (current && current.update) current.update(); }
  let lastActivity = null;
  function reply(res, busy) {
    pending = res.proposal || null;   // only the latest answer's own proposal can be agreed to
    // The page's own changes first: if one can't be done, the answer says so instead of claiming it.
    const own = (res.ui || []).filter((d) => CHANGES[d.do] || d.do === "undo"), wrong = own.map(directive).filter(Boolean);
    if (wrong.length) res = {...res, reply: `${wrong.join(" ")}${wrong.length < own.length ? " The rest is done." : ""}`};
    busy.by = answeredBy(res.answered_by);
    Object.assign(busy, {busy: false, text: res.reply, proposal: res.proposal || null, at: Date.now()});
    renderConvo(); if (window.QuadrahelmStage) window.QuadrahelmStage.heard(busy); const spoken = speak(res.reply, voiceTurn);
    for (const d of res.ui || []) if (!own.includes(d)) directive(d, spoken);
    if (res.subject) lastSubject = res.subject;
    if (res.proposal && current && current.update) current.update();
    return spoken;
  }
  const SECTION_ROUTES = {command: "dashboard", map: "map", workforce: "agents", tasks: "tasks", replay: "replay", missions: "missions", performance: "performance", learning: "learning", roadmap: "memory"};
  const AWAY = {"/tower": "the classic tables"};
  function directive(d, spoken) {
    if (d.do === "view") { go(link("map")); setTimeout(() => setView(d.view), 60); }
    else if (d.do === "select") {
      if (d.id.startsWith("task:")) { const t = state && state.tasks.find((x) => x.id === d.id); if (t) go(taskHref(t)); }
      else if (d.id.startsWith("agent:")) go(agentHref(peerOf(d.id)));
    } else if (d.do === "filter") { project = d.project; $("project").value = project; sessionStorage.setItem("jarvis.project", project); mount(); }
    else if (d.do === "section") go(link(SECTION_ROUTES[d.section] || d.section));
    else if (d.do === "qa") go(link("agents/qa", {step: d.step || "", repo: d.repo}));       // one step of it, with the repository chosen
    else if (d.do === "mission") { go(link("missions")); setTimeout(() => PAGES.missions.open && PAGES.missions.open(d.installation, d.id), 300); }
    else if (d.do === "open") window.open(d.url, "_blank", "noopener");
    else if (d.do === "navigate") window.location.assign(d.href);
    else if (d.do === "fullscreen") enterFullscreen();
    else if (d.do === "home") move(d);
    else if (d.do === "signout") afterwards(spoken, signOut);
    else if (d.do === "away") { if (AWAY[d.to]) afterwards(spoken, () => window.location.assign(d.to)); }
    else if (d.do === "intro") afterwards(spoken, introNow);
    else if (d.do === "tour") showTour(true);
    else if (d.do === "wake") say("jarvis", wakeWord(!!d.on));
    else if (d.do === "brief") return playBrief() ? "" : "I can't play the briefing here.";
    else if (CHANGES[d.do] || d.do === "undo") return change(d);
  }
  // Changes to your own page, by voice, by typing or by the model's choice. They stay in this browser, happen at
  // once, and "undo that" takes the last one back. Each returns what went wrong, or "".
  const did = [], maker = () => Talk.makers.find((m) => m.id === prefs.company) || null;
  const CHANGES = {
    colour(d) { const to = Look.parse(d.to); if (!to) return "I don't know that colour."; prefs.look = to.home ? "" : to.hex; },
    theme(d) { prefs.theme = d.to; },
    company(d) { if (!chosenModels()) return "I can't switch models here: that needs the LLM Layer."; prefs.company = d.to === "automatic" || d.to === "auto" ? "" : d.to; },
    name(d) { const name = Talk.nameIn(d.to); if (!name) return "That didn't sound like a name."; prefs.callMe = name; },
    sound(d) { const as = Talk.nameIn(d.to); if (!as || !myName()) return "I need your name first."; prefs.sayAs = {name: myName(), as}; },
    remember(d) { const back = fact(d.to, true); return typeof back === "string" ? back : (d.back = back, ""); },
    rule(d) { if (!me) return "I can't reach what I remember about you just now."; const x = d.to; tellMine({rule: x}).catch(unsaved); d.back = () => tellMine({forget: x}).catch(unsaved); },
    ignore(d) { const r = putAside(d.number, true); return typeof r === "string" ? r : (r.saved.catch(unsaved), d.back = r.back, ""); },
    unignore(d) { const r = putAside(d.number, false); return typeof r === "string" ? r : (r.saved.catch(unsaved), d.back = r.back, ""); },
    forget(d) { const back = fact(d.to, false); return typeof back === "string" ? back : (d.back = back, ""); },
    switch(d) { if (!["speakAll", "dailyBrief", "intro", "introMusic"].includes(d.name)) return "I don't know that setting."; prefs[d.name] = !!d.on; if (d.name === "intro" && !d.on) forgetVisits(); if (d.name === "introMusic" && !d.on) stageMusic("end"); },
  };
  const unsaved = (err) => say("jarvis", err.status === 422 ? err.message : "I couldn't save that just now, so it won't last.", {err: true});
  // Stop bringing up a task, or start again: what went wrong, or the save and how to take it back.
  function putAside(number, on) {
    if (!me) return "I can't reach what I remember about you just now, so I haven't changed it.";
    const same = [...(state ? state.tasks : []), ...awaiting(qaBoard)].filter((t) => t.number === number), had = (me.ignored || []).filter((x) => x.number === number);
    if (!on && !had.length) return `I wasn't ignoring ${number}.`;
    if (on && !same.length && !(state && state.prs.some((p) => p.number === number))) return `I can't see anything numbered ${number}, so I haven't changed anything.`;
    // The same number in two projects: the one on screen, or the one that was asking for you, or both.
    const here = same.filter(inProject), loud = here.filter((t) => t.attention), one = [loud, here, same].find((l) => l.length === 1), what = {number, project: on && one ? one[0].project : ""};
    return {saved: tellMine({[on ? "ignore" : "unignore"]: what}), back: () => (on ? tellMine({unignore: what}) : had.reduce((p, x) => p.then(() => tellMine({ignore: x})), Promise.resolve())).catch(unsaved)};
  }
  // One fact about you, kept or dropped at once and saved to your sign-in; says so if that didn't work. Returns how to take it back.
  function fact(text, on) {
    if (!me) return "I can't reach what I remember about you just now.";
    const want = String(text).trim().replace(/[.!\s]+$/, ""), low = want.toLowerCase(), had = (on ? me.facts : knownOfMe()).find((f) => f.toLowerCase() === low) || (on ? null : knownOfMe().find((f) => f.toLowerCase().includes(low)));
    if (!on && !had) return "I don't remember anything like that.";
    const send = (keep, x) => tellMine(keep ? {remember: x} : {forget: x}).catch((err) => say("jarvis", err.status === 422 ? err.message : "I couldn't save that just now, so it isn't remembered.", {err: true}));
    send(on, had && !on ? had : want); return () => send(!on, had || want);
  }
  function shown() { applyTheme(); themeLabel(); applyLook(); renderChrome(); renderModelPick(); if (["dashboard", "settings", "map", "log"].includes(route().name)) mount(); }
  const DID_WHAT = {colour: (d) => "Changed the colour to " + (prefs.look ? d.name || Look.parse(d.to).name : "blue"), theme: () => `Switched to ${prefs.theme} mode`, company: () => (maker() ? maker().name + " answers you now" : "I choose the model again"),
    name: () => `I call you ${prefs.callMe} now`, remember: (d) => "Remembered: " + d.to, rule: (d) => "From now on: " + d.to, ignore: (d) => `Ignoring #${d.number}`, unignore: (d) => `Bringing up #${d.number} again`, forget: (d) => "Forgot: " + d.to, sound: () => `I say your name as “${prefs.sayAs.as}”`, switch: (d) => `${{speakAll: "Read every reply aloud", dailyBrief: "Daily brief", intro: "Talking intro", introMusic: "Intro music"}[d.name]}: ${d.on ? "on" : "off"}`};
  // Takes back one change: only what that change touched, so later ones stay.
  function putBack(d) {
    if (d.back) d.back();
    for (const k of d.keys) if (k in d.was) prefs[k] = d.was[k]; else delete prefs[k];
    did.push({what: "Undid: " + d.what, at: Date.now()}); d.was = null; savePrefs(); shown();
  }
  function change(d) {
    if (d.do === "undo") { const it = did.findLast((x) => x.was); if (!it) return "There's nothing to undo."; putBack(it); return ""; }
    const was = {...prefs}, wrong = CHANGES[d.do](d); if (wrong) return wrong;
    did.push({what: DID_WHAT[d.do](d), at: Date.now(), was, back: d.back, keys: [...new Set([...Object.keys(was), ...Object.keys(prefs)])].filter((k) => JSON.stringify(was[k]) !== JSON.stringify(prefs[k]))});
    savePrefs(); shown(); return "";
  }
  // What the model is told about your page, so "make it a bit darker" or "the other one" makes sense.
  const lookNow = () => `colour ${prefs.look || "blue"}; theme ${themeNow()}; answering: ${maker() ? maker().name : "automatic"}; ` +
    ["speakAll", "dailyBrief", "intro", "introMusic"].map((k) => `${k} ${prefs[k] ? "on" : "off"}`).join(", ");
  // Plain requests that need no model. Anything else, or anything longer, goes to it. {do, say} or null.
  function atOnce(text) {
    const words = text.trim().split(/\s+/).length; if (words > 12) return null;
    if (/^(?:please |can you |could you |ok(?:ay)? |no |quadrahelm )*(?:undo|undo (?:that|it|the last (?:one|change))|(?:change|put|turn) (?:it|that) back)(?: please)?[.!?]*$/i.test(text.replace(/,/g, ""))) return {do: "undo", say: "Done, I've put it back."};
    const b = Talk.basic(text);
    if (b && b.do === "music") return b.intro ? {do: "switch", name: "introMusic", on: false, say: "Done. No music, in the intro either."} : {...b, say: "Done. The music's off."};
    if (b && b.do === "quiet") return {say: "Okay."};
    if (b && b.do === "bye") return {say: "Bye for now. Talk or type whenever you need me."};
    if (b && b.do === "leave") return b.how ? {do: "place", to: "settings", say: "Just ask me to do it, or press the button under Session on this page."} : {do: "signout", say: "Signing you out. See you soon."};
    if (b && b.do === "away") return {...b, say: `Opening ${AWAY[b.to]}.`};
    if (b && b.do === "intro") return b;
    if (b && b.do === "switch") return b.name === "wake" ? {do: "wake", on: b.on} : {...b, say: `Done. ${SWITCHED[b.name][b.on ? 0 : 1]}`};
    if (b && b.do === "here") return {say: "I'm here. What do you need?"};
    if (b && b.do === "tour") return b;
    if (b && b.do === "who") return {say: !chosenModels() ? "No AI model is connected here, so I can only follow built-in orders." : maker() ? `${maker().name}, because you asked for it. Say “go back to automatic” and I'll choose.` : "I choose one for each question, and the reply shows which one it was. Name a company to use only that one."};
    if (b && b.do === "record" && state) {
      const t = state.tasks.filter((x) => (project === "all" || !project || x.project === project) && (b.kind === "task" ? x.number === b.number : (x.prs || []).some((q) => q.number === b.number)));
      if (t.length === 1) return {do: "go", to: taskHref(t[0]), say: b.kind === "task" ? `Here's task ${b.number}, “${t[0].title}”.` : `Pull request ${b.number} is for task ${t[0].number}, “${t[0].title}”. Here it is.`};
    }
    const place = Talk.place(text, {...SCREENS, more: "All screens"}); if (place) return place;
    const m = Talk.maker(text);
    if (m && !chosenModels()) return {say: "No AI model is connected here, so there's nothing to switch between yet."};
    if (m && m.id === "ask") return {say: `Who would you like: ${Talk.makers.slice(0, 5).map((x) => x.name).join(", ")}, or another? Or say automatic and I'll choose.`};
    if (m) return m.id === "auto" ? {do: "company", to: "auto", say: "Done. I'll choose the right model for each question."} : {do: "company", to: m.id, say: `Done. ${m.name} answers you from now on.`};
    const c = /\b(?:and|but|then)\b/i.test(text) ? null : Look.asked(text);
    return c ? {do: "colour", to: c.home ? "blue" : c.hex, name: c.name, say: c.home ? "Done. Back to blue." : `Done. Everything's ${c.name} now.`} : null;
  }
  const SWITCHED = {speakAll: ["I'll read every reply aloud.", "I'll only speak when you talk to me."], dailyBrief: ["You'll get the briefing the first time you open me each day.", "No daily briefing. Ask for it whenever you like."],
    intro: ["The intro plays when you sign in.", "No intro when you sign in."], introMusic: ["The intro has music again.", "No music in the intro."]};
  // Moving about: a screen by name, the next one, home, or one panel on its own.
  function move(d) {
    if (d.do === "music") { const on = !!music; stageMusic("end"); return on ? "" : "There's no music playing. To leave it out of the intro too, say “no intro music”."; }
    if (d.do === "place") go(link(d.to));
    else if (d.do === "go") go(d.to);
    else if (d.do === "turn") turn(d.by);
    else if (d.do === "home") { Home.focus(null); go(link("dashboard")); }
    else if (d.do === "focus") { go(link("dashboard")); if (!Home.focus(d.to)) return "That one has no panel on the home screen. I can open its screen instead."; }
    return "";
  }
  async function doAtOnce(d, said, opts) {
    if (d.do === "tour") { remember("you", said); showTour(true); return; }
    if (d.do === "intro") { remember("you", said); introNow(); return; }
    const leaving = d.do === "signout" || d.do === "away";
    const wrong = !d.do || leaving ? "" : d.do === "wake" ? wakeWord(d.on) : CHANGES[d.do] || d.do === "undo" ? change(d) : move(d), text = wrong || d.say;
    remember("you", said); remember("it", text);
    const spoken = reply({reply: text, ui: leaving ? [d] : []}, say("jarvis", "Thinking", {busy: true})); if (leaving) return;
    const done = await spoken;
    if (opts.voice && conversation && !(done && done.interrupted)) setTimeout(() => { if (conversation && !listening()) listenNow(); }, 350);
  }
  // Who answered, and why them when it was left to the Layer.
  const WHY = {proven: "right most often here for its price", compare: "taking its turn, so models can be compared", explore: "being tried out", untested: "lowest price, not yet proven here", stronger_tier: "a stronger model was needed", escalated: "a stronger model was needed"};
  function answeredBy(a) {
    if (!a || !a.company) return "";
    const who = (Talk.makers.find((m) => m.id === a.company) || {name: a.company}).name;
    return `Answered by ${who}${a.model ? " (" + a.model + ")" : ""}${prefs.company ? ", your choice" : WHY[a.how] ? ": " + WHY[a.how] : ""}`;
  }
  const COMMANDS = ["brief me", "what's stuck?", "what needs me?", "status", "show the agents",
    "how much have we spent this week?", "compare the models", "emergency stop", "help"];
  function renderSuggestions() {
    const list = $("ask-suggest"); if (!list || !state) return;
    const items = [...COMMANDS];
    for (const t of (state.tasks || []).slice(0, 30)) {
      items.push(`why is #${t.number} ${t.status}?`);
      if ((t.labels || []).includes("needs-human")) items.push(`let #${t.number} continue`);
    }
    for (const p of (state.proposals || []).slice(0, 10)) items.push(`approve proposal ${p.kind} ${p.issue}`);
    list.replaceChildren(...[...new Set(items)].map((v) => h("option", {value: v})));
  }
  // Unknown is not zero: an answer with no reported cost, or a call that failed
  // after it was sent, leaves the day's total incomplete, and the meter says so.
  function assistantCost(a) {
    const known = "$" + Number(a.usd || 0).toFixed(3);
    const gaps = [];
    if (a.unmeasured) gaps.push(plural(a.unmeasured, "answer") + " with no cost reported");
    if (a.failed) gaps.push(plural(a.failed, "failed call"));
    if (!gaps.length) return known;
    return (Number(a.usd) > 0 ? known + " known, plus " : "cost unknown: ") + gaps.join(" and ");
  }
  // Who may answer in chat. The choices come from the host; this browser remembers yours.
  function chosenModels() {
    const list = (state && state.model_choices) || [];
    return list.find((c) => c.id === prefs.models) || list[0] || null;
  }
  function renderModelPick() {
    renderModel();
    const list = (state && state.model_choices) || [], on = chosenModels();
    for (const box of document.querySelectorAll(".model-pick")) {
      box.hidden = !on;
      const key = on ? on.id : "";
      if (box.dataset.on === key) continue;                 // keep the keyboard's place between refreshes
      box.dataset.on = key;
      const held = box.contains(document.activeElement);
      box.replaceChildren(...(on ? [
        h("div", {class: "seg", role: "group", "aria-label": "Which models may answer"}, list.map((c) =>
          h("button", {type: "button", class: c === on ? "on" : "", "aria-pressed": String(c === on), text: c.label,
            on: {click: () => { prefs.models = c.id; savePrefs(); renderModelPick(); }}}))),
        h("p", {class: "model-note", role: "status", text: on.note})] : []));
      if (held) { const b = box.querySelector("button.on"); if (b) b.focus(); }
    }
  }
  function renderSpend() {
    const box = $("spend-meter"), s = state && state.spend_today; if (!box) return;
    if (!s || (!s.voice && !s.assistant)) { box.textContent = ""; return; }
    const parts = [];
    if (s.voice) parts.push(`Voice today: ${s.voice.calls} of ${s.voice.limit} clips, ${s.voice.chars.toLocaleString()} characters billed` + (s.voice.cached ? `, ${s.voice.cached} replayed free` : ""));
    if (s.assistant) parts.push(`AI answers today: ${s.assistant.calls}, ${assistantCost(s.assistant)}` + (s.assistant.cheap_calls ? ` (${s.assistant.cheap_calls} by the cheap model)` : ""));
    box.textContent = parts.join(" · ");
  }
  let attached = null;
  const TEXT_FILE = /\.(txt|log|md|csv|json|ya?ml|py|js|ts|html|css)$/i;
  function renderAttachment() {
    const chip = $("attach-chip"); if (!chip) return;
    chip.hidden = !attached; chip.textContent = attached ? "📄 " + attached.name + "  ✕" : "";
    chip.title = attached ? "Attached for Quadrahelm to read. Click to remove." : "";
  }
  async function attachFile(file) {
    if (!file) return;
    if (!(TEXT_FILE.test(file.name) || (file.type || "").startsWith("text/"))) { say("jarvis", "I can read text files (logs, CSV, Markdown, code). Images and PDFs aren't supported yet.", {err: true}); return; }
    if (file.size > 512 * 1024) { say("jarvis", "That file is over 512 KB. Attach a smaller extract.", {err: true}); return; }
    const text = await file.text();
    attached = {name: file.name.slice(0, 100), text: text.slice(0, 8000)};
    renderAttachment(); $("ask-text").focus();
    say("jarvis", `Attached ${attached.name}` + (text.length > 8000 ? " (I'll read the first 8,000 characters)" : "") + ". Ask a question about it, or press Send for a summary.");
  }
  (() => {
    const dock = $("ask"), input = $("attach-file"), chip = $("attach-chip");
    if (input) input.addEventListener("change", () => { attachFile(input.files[0]); input.value = ""; });
    if (chip) chip.addEventListener("click", () => { attached = null; renderAttachment(); });
    if (!dock) return;
    dock.addEventListener("dragover", (e) => { e.preventDefault(); dock.classList.add("dropping"); });
    dock.addEventListener("dragleave", () => dock.classList.remove("dropping"));
    dock.addEventListener("drop", (e) => { e.preventDefault(); dock.classList.remove("dropping"); attachFile(e.dataTransfer.files[0]); });
  })();
  let lastSubject = null;
  // The last few turns, so "why?" and "the other one" make sense. Kept in this page only, for half an hour.
  let recent = [];
  // open: an AI company may be shown it again later (jarvis_brain.may_replay). Yours are, unless you were on Private.
  const modelsNow = () => (chosenModels() || {id: prefs.models}).id;
  function remember(who, text, open = who === "you" && ["all", "open"].includes(modelsNow()), question) { const at = Date.now(); recent = [...recent.filter((x) => at - x.at < 1800000), {who, text: String(text || "").slice(0, 400), at, open: open === true, question}].slice(-10); }
  let askTurn = 0, askedName = 0;
  // Your name and what is kept about you are answered here, from this device: no model is asked.
  async function aboutYou(p, said, opts) {
    const name = myName(); let text;
    askedName = 0;
    if (p.do === "rename") { prefs.callMe = p.name; savePrefs(); renderChrome(); if (["dashboard", "settings"].includes(route().name)) mount(); text = `Got it. I'll call you ${p.name} from now on.`; }
    else if (p.do === "sound" && name) { prefs.sayAs = {name, as: p.name}; savePrefs(); text = `Thank you. I'll say it like that from now on, ${name}.`; }
    else if (p.do === "who" && name) text = `You're ${name}.`;
    else if (p.do === "remember" || p.do === "forget") {
      const had = p.do === "forget" && me ? knownOfMe().find((f) => f.toLowerCase().includes(p.what.toLowerCase())) : null;
      if (p.do === "forget" && p.what === "everything") { go(link("you")); text = "I can do that. Press Forget everything, so it's really you asking."; }
      else if (!me) text = "I can't reach what I remember about you just now, so I haven't changed it.";
      else if (p.do === "forget" && !had) text = "I don't remember anything like that.";
      else try { const what = had || p.what; await tellMine({[p.do]: what}); text = had ? "Done. I've forgotten that." : "I'll remember that.";
        did.push({what: (had ? "Forgot: " : "Remembered: ") + what, at: Date.now(), was: {}, keys: [], back: () => tellMine({[had ? "remember" : "forget"]: what}).catch(() => {})}); }
      catch (err) { text = err.status === 422 ? err.message : "I couldn't save that just now, so I won't remember it. Try again in a minute."; }
    }
    else if (p.do === "ignore" || p.do === "unignore") {
      const on = p.do === "ignore", r = putAside(p.number, on);
      if (typeof r === "string") text = r;
      else try { await r.saved; did.push({what: DID_WHAT[p.do](p), at: Date.now(), was: {}, keys: [], back: r.back});
        text = on ? `All right. I won't bring up ${p.number} again unless you ask about it. The work on it carries on as it was.` : `All right. I'll bring up ${p.number} again when it needs you.`; }
      catch (err) { text = err.status === 422 ? err.message : "I couldn't save that just now. Try again in a minute."; }
    }
    else if (p.do === "learn") {
      go(link("you"));
      try { await tellMine({learning: p.on}); text = p.on ? "All right. I'll learn about you as we talk. You can see every note on this screen, and remove any of them." : "I've stopped learning about you, and I won't use what I learnt. It stays on this screen until you remove it."; }
      catch (err) { text = err.status === 422 ? err.message : "I couldn't change that just now. Try again in a minute."; }
    }
    else if (p.do === "know") { const f = knownOfMe(); go(link("you"));
      text = `${name ? `I call you ${name}` : "I don't know your name yet"}. ${!me ? "I can't read the rest just now." : f.length ? `I remember ${f.length === 1 ? "one thing" : plural(f.length, "thing")}: ${f.slice(0, 3).map((x) => `“${x}”`).join("; ")}${f.length > 3 ? ", and more on the screen" : ""}.` : "I don't remember anything else yet. Say “remember that”, and tell me" + (me.cannot_learn || me.learning ? "." : ", or say “learn about me” and I'll pick things up as we talk.")}`; }
    else { askedName = Date.now(); text = p.do === "who" ? "You haven't told me yet. What shall I call you?" : "Of course. What shall I call you?"; }
    remember("you", said); remember("it", text);
    const done = await reply({reply: text, ui: []}, say("jarvis", "Thinking", {busy: true}));
    if (opts.voice && conversation && !(done && done.interrupted)) setTimeout(() => { if (conversation && !listening()) listenNow(); }, 350);
  }
  let voiceTurn = false;  // was the latest request spoken (microphone or wake word)?
  async function ask(text, opts = {}) {
    text = (text || "").trim();
    voiceTurn = !!opts.voice; wakeUp();
    if (touring && /^(?:ok(?:ay)?[,.]? )?(?:next|carry on|continue|go on|yes|ok(?:ay)?)[.!]?$/i.test(text)) return touring.next();
    if (touring && /^(?:skip|finish|end|stop|close)(?: the tour| it)?[.!]?$/i.test(text)) return touring.done();
    if (!text && attached) text = "Summarise this file.";
    // Never shortened on the quiet: too long goes back into the box, whole.
    if (text.length > 4000) { $("ask-text").value = text; $("ask-text").dispatchEvent(new Event("input")); say("jarvis", `That's ${text.length.toLocaleString()} characters, and I can take 4,000 at a time. Nothing was sent. It's back in the box for you to shorten.`, {err: true}); return; }
    if (!text) { $("ask-text").focus(); say("jarvis", "Type a question or instruction first, or press the microphone and speak."); return; }
    stopSpeaking();
    if (live) leaveOut(live);
    const typed = say("you", text); if (live && !opts.voice) live.typed = {clip: live.clip, said: typed};
    const bare = text.replace(/^jarvis[,\s]*/i, "");
    if (opts.voice && conversation && !pending && Talk.order(bare)) { endConversation("Hands-free off. Tap the orb to ask again."); return; }
    // "Shall we start with the first one?": yes opens it. Opening a screen changes nothing.
    const asked = messages[messages.length - 2], next = asked && asked.next;
    if (next && !pending && Talk.reply(bare) === "yes") { go(next); return say("jarvis", "Here it is."); }
    if (next && !pending && Talk.reply(bare) === "no") return say("jarvis", "OK. I'm here when you need me.");
    // "Shall I sign you out?": only a plain yes does it.
    if (asked && asked.leave && !pending) {
      const answer = Talk.reply(bare) || (/^no\b.*\b(?:sign|log|stay)/i.test(bare) ? "no" : "");
      if (answer === "yes") { askTurn++; return doAtOnce(atOnce("sign out"), bare, opts); }
      if (answer === "no") { askTurn++; const stay = "OK. You're still signed in."; say("jarvis", stay); return speak(stay, voiceTurn); }
    }
    if (pending && Talk.agrees(bare)) return confirmPending();
    if (pending && Talk.refuses(bare)) return cancelPending();
    if (BRIEF.test(text) && !attached) { askTurn++; if (playBrief()) { pending = null; return; } }
    const personal = attached ? null : Talk.about(bare, Date.now() - askedName < 60000);
    if (personal) { askTurn++; pending = null; return aboutYou(personal, bare, opts); }
    askedName = 0;
    // While a question waits for your yes, only signing out and moving about are done at once: both drop the question.
    const order = attached ? null : atOnce(bare), quick = pending && order && !["signout", "home", "place", "turn"].includes(order.do) ? null : order;
    if (quick) { if (pending) { pending = null; if (current && current.update) current.update(); } askTurn++; return doAtOnce(quick, bare, opts); }
    // You moved on without a yes or a no, so a later "yes" is never for the earlier proposal.
    if (pending) { pending = null; if (current && current.update) current.update(); }
    const turn = ++askTurn;
    const previous = lastActivity;
    lastActivity = null;
    const busy = say("jarvis", "Thinking", {busy: true});
    const r = route();
    const selected = r.name === "tasks" && r.parts[1] ? (state && (state.tasks.find((t) => t.number === Number(r.parts[1]) && (!r.q.get("p") || t.project === r.q.get("p"))) || {}).id)
      : r.name === "agents" && r.parts[1] ? "agent:" + r.parts[1] : null;
    try {
      const file = attached; attached = null; renderAttachment();
      const context = {selected, last_subject: lastSubject, project, view: map ? map.view : "execution",
        recent: recent.map(({who, text, open, question}) => ({who, text, open, question})), spoken: opts.voice ? "yes" : undefined, called: myName() || undefined, look: lookNow()};
      remember("you", text);
      if (previous && previous.filter === project && Date.now() - previous.at < 120000) {
        context.activity_window = previous.window;
        context.activity_project = previous.project;
      }
      const res = await api("/api/jarvis/command", {text, attachment: file || undefined, context, models: modelsNow(), company: prefs.company || undefined});
      // You asked something else before this answer came: show it, but don't say it, act on it or let a
      // later "yes" confirm what it proposed.
      if (turn !== askTurn) { Object.assign(busy, {busy: false, text: res.reply + (res.proposal ? " (Not proposed: you moved on. Ask again if you want it.)" : ""), at: Date.now()}); renderConvo(); return; }
      if (res.activity_window) lastActivity = {window: res.activity_window, project: res.activity_project,
        filter: project, at: Date.now()};
      remember("it", res.reply, res.open, res.question);
      const spoken = reply(res, busy);
      // Two-way conversation: once the answer has been spoken, listen again.
      if (opts.voice && conversation) { const done = await spoken; if (conversation && !pending && !(done && done.interrupted)) setTimeout(() => { if (conversation && !listening()) listenNow(); }, 350); }
    } catch (err) { if (err.down) { serverDown(busy); if (conversation) endConversation(); return; } Object.assign(busy, {busy: false, err: true, text: "I couldn't reach the command service, so nothing happened: " + err.message}); renderConvo(); if (turn !== askTurn) return; if (live) speak("I couldn't reach the command service, so nothing happened.", true); else if (conversation) endConversation(); }
  }
  $("ask").addEventListener("submit", (e) => { e.preventDefault(); if (innerWidth <= 760) Home.typing(false); try { ensureAudio(); } catch (_) { /* no Web Audio */ } const t = $("ask-text").value; $("ask-text").value = ""; $("ask-text").dispatchEvent(new Event("input")); ask(t); });
  // Enter sends; Shift+Enter starts a new line.
  $("ask-text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("ask").requestSubmit(); } });
  $("estop").addEventListener("click", () => ask("emergency stop"));

  // ------------------------------------------------------------------ voice
  // One controller owns the microphone, the wake word and Quadrahelm's voice, so
  // they never fight: tapping the orb or the mic asks one question; the
  // Hands-free switch keeps listening after each answer; pressing the mic
  // while Quadrahelm talks interrupts it and listens at once; Quadrahelm's own voice
  // never reaches the microphone (echo cancellation, and the reply's audio is
  // never routed into the mic analyser); a turn ends when you stop talking,
  // measured against the room's own noise level. Hands-free, on ElevenLabs, is
  // a live conversation (startLive below): one open microphone, which also
  // hears you talk over an answer.
  const Talk = window.QuadrahelmTalk;
  let audio = null, recorder = null, recognition = null, audioCtx = null, micAnalyser = null, outAnalyser = null, level = 0, speaking = false;
  let speakGen = 0, starting = false;
  const voiceLabel = (text) => { const v = $("voice-state"); if (v) v.textContent = text; };
  function ensureAudio() {
    if (!audioCtx) { audioCtx = new (window.AudioContext || window.webkitAudioContext)(); }
    if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
    return audioCtx;
  }
  // Held: you started talking, so it is silent while we find out whether it was
  // you. If it was, the answer is dropped; if not, it carries on where it was.
  let holding = false, lastSpoken = "", spokeAt = 0;
  function holdSpeech() { holding = true; if (audio && audio.hold) audio.hold(); else if (!audio && window.speechSynthesis) window.speechSynthesis.pause(); }
  function carryOn() { if (!holding) return; holding = false; if (audio && audio.release) audio.release(); else if (!audio && window.speechSynthesis) window.speechSynthesis.resume(); }
  function stopSpeaking() {
    if (speaking) { speakGen++; spokeAt = Date.now(); }       // the reply now playing becomes stale
    if (holding && window.speechSynthesis) window.speechSynthesis.resume();
    holding = false;
    if (audio) { const a = audio; audio = null; a.pause(); if (a.cut) a.cut(); }
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    if (speaking) { speaking = false; voiceLabel("Ready"); document.body.classList.remove("qh-speaking"); }
  }
  // Resolves when the reply has finished playing (or at once when muted).
  // Speech costs ElevenLabs credits, so Quadrahelm speaks only to answer a
  // spoken request, unless "Read every reply aloud" is switched on.
  // Your name the way you said it sounds, in speech only: on screen it stays as you spell it.
  const aloud = (text) => { const n = myName(), as = prefs.sayAs; return as && as.name === n ? Talk.sounded(text, n, as.as) : text; };
  let voiceFailedAt = 0;
  async function speak(text, voice = false, started = null) {
    if (!text || !(voice || prefs.speakAll)) return;
    stopSpeaking(); pauseWake(true);
    // Each reply has its own generation: a reply that was cut short must not
    // touch the state of the next one, and its listeners learn it was
    // interrupted, so hands-free doesn't start a second recording.
    const gen = ++speakGen;
    let finished;
    const ended = new Promise((resolve) => { finished = (how) => {
      if (gen !== speakGen) { resolve({interrupted: true}); return; }
      speaking = false; spokeAt = Date.now(); voiceLabel(restLabel()); pauseWake(false); document.body.classList.remove("qh-speaking"); resolve({interrupted: how === "cut"}); }; });
    lastSpoken = aloud(text) === text ? text : text + " " + aloud(text);
    speaking = true; voiceLabel("Answering"); document.body.classList.add("qh-speaking");
    if (state && state.voice.provider === "elevenlabs" && state.operator) {
      try {
        const r = await api("/api/jarvis/voice/speak", {text: aloud(text)}, {raw: true});
        const blob = await r.blob();
        // Cut short while the audio was still downloading: never play it.
        if (gen !== speakGen) { finished(); return ended; }
        while (holding && gen === speakGen) await new Promise((r) => setTimeout(r, 40));      // you are talking: wait for you
        if (gen !== speakGen) { finished(); return ended; }
        const url = URL.createObjectURL(blob);
        const el = new Audio(url); audio = el;
        try {
          const ctx = ensureAudio();
          if (ctx.state === "running") {
            // The reply drives the orb through its own analyser, which goes to
            // the speakers only; the microphone analyser is never connected
            // to the output, so nothing loops back.
            outAnalyser = ctx.createAnalyser(); outAnalyser.fftSize = 256;
            const n = ctx.createMediaElementSource(el); n.connect(outAnalyser); outAnalyser.connect(ctx.destination);
          }
        } catch (_) { /* level falls back */ }
        el.onended = () => { URL.revokeObjectURL(url); finished(); };
        el.onpause = () => { if (!el.ended && !holding) finished("cut"); };   // browsers pause just before ended
        el.hold = () => el.pause(); el.release = () => el.play().catch(() => finished("cut")); el.cut = () => finished("cut");
        try { await el.play(); }
        catch (err) {
          // Some phones play a sound element only straight after a tap. An audio
          // context that a tap already started may still play the same clip.
          const ctx = audioCtx;
          while (holding && gen === speakGen) await new Promise((r) => setTimeout(r, 40));    // held before it had started
          if (gen !== speakGen) { finished(); return ended; }
          if (!ctx || ctx.state !== "running") throw err;
          const clip = await ctx.decodeAudioData(await blob.arrayBuffer());
          if (gen !== speakGen) { finished(); return ended; }
          const src = ctx.createBufferSource(); src.buffer = clip;
          outAnalyser = ctx.createAnalyser(); outAnalyser.fftSize = 256; src.connect(outAnalyser); outAnalyser.connect(ctx.destination);
          const vol = ctx.createGain(); outAnalyser.disconnect(); outAnalyser.connect(vol); vol.connect(ctx.destination);
          src.onended = () => finished(); audio = {pause: () => src.stop(), hold: () => { src.playbackRate.value = 0; vol.gain.value = 0; }, release: () => { src.playbackRate.value = 1; vol.gain.value = 1; }}; src.start();
        }
        if (started) started();
        return ended;
      } catch (err) {
        // One voice only: when its own fails, the words stay on screen long enough to read and no other voice takes over.
        audio = null;
        if (gen !== speakGen) { finished(); return ended; }
        if (!asleep && Date.now() - voiceFailedAt > 600000) say("jarvis", "My voice didn't come through, so I'm showing the words instead. " + (err && err.message ? err.message : ""), {err: true});
        voiceFailedAt = Date.now();
        if (started) started();
        setTimeout(() => finished(), Math.min(9000, 900 + text.length * 45));
        return ended;
      }
    }
    if (gen !== speakGen) { finished(); return ended; }
    if (!window.speechSynthesis) { finished(); return ended; }
    const u = new SpeechSynthesisUtterance(aloud(text).replace(/#(\d+)/g, "number $1"));
    u.lang = "en-GB"; u.rate = 1.02;
    const voices = window.speechSynthesis.getVoices();
    const v = voices.find((x) => x.lang === "en-GB" && /male|daniel|arthur|george|google uk english male/i.test(x.name)) || voices.find((x) => x.lang === "en-GB");
    if (v) u.voice = v;
    if (started) u.onstart = started;
    u.onend = () => finished(); u.onerror = () => finished("cut");
    window.speechSynthesis.speak(u);
    setTimeout(() => { if (gen === speakGen && speaking && !audio) finished(); }, Math.min(60000, 2500 + text.length * 90));
    return ended;
  }
  function listening() { return !!(recorder || recognition || (live && !live.quiet)); }
  function stopListening() { if (live) endLive(); else if (recorder && recorder.state !== "inactive") recorder.stop(); else if (recognition) recognition.stop(); }
  async function startListening() {
    if (live || listening() || starting) return;   // one recording at a time
    starting = true;
    try { await startListeningNow(); } finally { starting = false; }
  }
  async function startListeningNow() {
    stopSpeaking(); pauseWake(true);
    if (state && state.voice.provider === "elevenlabs" && state.operator && window.MediaRecorder) {
      const from = left; let stream;
      try { stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}}); }
      catch (err) { listenState(false); pauseWake(false); say("jarvis", err && err.name === "NotAllowedError" ? MIC_ERRORS["not-allowed"] : "Microphone unavailable: " + ((err && err.message) || err), {err: true}); endConversation(); return; }
      if (from !== left) { stream.getTracks().forEach((t) => t.stop()); listenState(false); return; }
      const ctx = ensureAudio();
      const metered = ctx.state === "running";
      micAnalyser = ctx.createAnalyser(); micAnalyser.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(micAnalyser);   // analysed only, never played
      const chunks = []; recorder = new MediaRecorder(stream);
      recorder.ondataavailable = (e) => chunks.push(e.data);
      // Without a running audio context (no click yet, e.g. after the wake
      // word in some browsers) levels can't be read: record up to 15 s and
      // send it, or stop when the mic is pressed again.
      let heard = !metered;
      const note = say("jarvis", metered ? "Listening… speak now. I'll send it when you stop talking." : "Listening… speak now, then press the mic to send (I'll stop after 15 seconds).", {busy: true});
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const type = recorder.mimeType || "audio/webm"; recorder = null; micAnalyser = null; listenState(false);
        if (!heard) { Object.assign(note, {busy: false, text: "I didn't hear anything. Tap the orb or the mic to try again.", at: Date.now()}); renderConvo(); pauseWake(false); endConversation(); return; }
        Object.assign(note, {busy: false, text: "Got it, transcribing…", at: Date.now()}); renderConvo(); voiceLabel("Working on it");
        try {
          const res = await api("/api/jarvis/voice/transcribe", new Blob(chunks, {type}), {timeout: 40000});
          if (res.text) { note.text = "Heard: “" + res.text + "”"; renderConvo(); ask(res.text, {voice: true}); }
          else { note.text = "I didn't catch any words. Try again, a little closer."; renderConvo(); voiceLabel("Ready"); endConversation(); }
        } catch (err) { if (err.down) serverDown(); else say("jarvis", "Transcription failed: " + err.message, {err: true}); voiceLabel("Ready"); endConversation(); }
        pauseWake(false);
      };
      recorder.start(); listenState(true);
      // End of speech, measured against the room: the first 300 ms set the
      // noise floor; speech is a clear rise above it; 1.2 s back near the
      // floor after speech ends the turn. 20 s at most; 7 s of nothing stops.
      const data = new Uint8Array(micAnalyser.fftSize);
      const began = performance.now(); let floor = null, loud = 0, quiet = 0;
      if (!metered) { const rec = recorder; setTimeout(() => { if (recorder && recorder === rec) stopListening(); }, 15000); return; }
      const watch = () => {
        if (!recorder || !micAnalyser) return;
        micAnalyser.getByteTimeDomainData(data);
        let sum = 0; for (const v of data) sum += (v - 128) * (v - 128);
        const rms = Math.sqrt(sum / data.length); level = Math.min(1, rms / 40);
        const t = performance.now() - began;
        // A turn that starts at once (hands-free, the wake word) must not set
        // the floor at speech level: cap it at a quiet room's level.
        if (t < 300) floor = Math.min(6, floor == null ? rms : Math.min(floor, rms) * .7 + rms * .3);
        else {
          const speech = rms > Math.max(4, (floor || 1) * 2.6);
          if (speech) { loud += 50; quiet = 0; if (loud >= 150) heard = true; } else { quiet += 50; }
          if ((heard && quiet > 1200) || t > 20000 || (!heard && t > 7000)) { stopListening(); return; }
        }
        setTimeout(watch, 50);
      };
      watch();
      return;
    }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!window.isSecureContext) { say("jarvis", "The microphone needs a secure (https) connection. Typing works.", {err: true}); pauseWake(false); return; }
    if (!SR) { say("jarvis", "This browser has no built-in speech recognition and ElevenLabs isn't configured on the server, so voice input isn't available here. Try Chrome or Edge, or type instead.", {err: true}); pauseWake(false); return; }
    recognition = new SR(); recognition.lang = "en-GB"; recognition.interimResults = true;
    let heardSomething = false, failed = false;
    const note = say("jarvis", "Listening… speak now.", {busy: true});
    const done = (text, err) => { Object.assign(note, {busy: false, text, err: !!err, at: Date.now()}); renderConvo(); };
    recognition.onresult = (e) => {
      const result = e.results[e.results.length - 1], words = result[0].transcript;
      if (!result.isFinal) { Object.assign(note, {text: "Hearing: “" + words + "…”"}); renderConvo(); return; }
      heardSomething = true; done("Heard: “" + words + "”"); ask(words, {voice: true});
    };
    recognition.onerror = (e) => { failed = true; done(MIC_ERRORS[e.error] || ("Speech recognition failed (" + e.error + "). Typing still works."), e.error !== "no-speech" && e.error !== "aborted"); endConversation(); };
    recognition.onend = () => {
      listenState(false); recognition = null; pauseWake(false);
      if (!heardSomething && !failed) { done("I didn't hear anything. Tap the orb or the mic to try again."); endConversation(); }
    };
    try { recognition.start(); listenState(true); }
    catch (err) { recognition = null; pauseWake(false); done("The microphone couldn't start: " + err.message, true); }
  }
  // ---- a live conversation: one tap, then just talk
  // The microphone stays open, so you can talk over an answer: it falls silent the
  // moment you do, and answers what you said. "Shut up" or "quiet" silences it and it
  // then acts only on its name or "wake up"; "bye" closes the microphone. A clip is
  // sent to be written down only when someone speaks. It closes itself after ten
  // minutes in which nobody has said anything to it.
  let live = null, micRefused = false, left = 0;
  const LIVE_IDLE = 600000, QUIET_CLIPS = 40;
  const restLabel = () => live ? (live.quiet ? "Quiet. Say “wake up”" : "Listening") : "Ready";
  const canLive = () => !!(state && state.voice.provider === "elevenlabs" && state.operator && window.MediaRecorder && window.isSecureContext);
  function liveRecorder(stream) {
    const r = new MediaRecorder(stream); r.parts = []; r.at = performance.now(); r.ondataavailable = (e) => r.parts.push(e.data); r.start(); return r;
  }
  async function startLive() {
    if (live || starting || !canLive()) return false;
    starting = true;     // until the conversation owns the microphone, so a second tap can't open another
    try { return await openLive(); } finally { starting = false; }
  }
  async function openLive() {
    const from = left; let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}}); }
    catch (err) { say("jarvis", err && err.name === "NotAllowedError" ? MIC_ERRORS["not-allowed"] : "Microphone unavailable: " + ((err && err.message) || err), {err: true}); micRefused = true; endConversation(); return false; }
    micRefused = false;
    const ctx = ensureAudio();
    if (ctx.state !== "running") await Promise.race([ctx.resume().catch(() => {}), new Promise((r) => setTimeout(r, 500))]);
    if (live || from !== left) { stream.getTracks().forEach((t) => t.stop()); return true; }      // already open, or you left the page
    if (ctx.state !== "running") { stream.getTracks().forEach((t) => t.stop()); return false; }      // levels can't be read: one question at a time instead
    let first;
    try { first = liveRecorder(stream); }
    catch (_) {      // a browser that offers recording but can't do it: say so, and don't leave the microphone open
      stream.getTracks().forEach((t) => t.stop()); micRefused = true;
      say("jarvis", "This browser can't record sound, so I can't listen here. Typing still works.", {err: true}); endConversation(); return false;
    }
    if (listening() && !live) stopListening();
    const node = ctx.createMediaStreamSource(stream); micAnalyser = ctx.createAnalyser(); micAnalyser.fftSize = 1024; node.connect(micAnalyser);   // analysed only, never played
    const me = live = {stream, node, gate: new Talk.Gate(), rec: first, quiet: false, ignored: 0, heardAt: Date.now(), clip: 0, over: false, peak: 0, timer: 0};
    stream.getTracks().forEach((t) => { t.onended = () => { if (live === me) endLive("The microphone was closed, so hands-free is off."); }; });
    conversation = true;
    pauseWake(true); listenState(true);
    const data = new Uint8Array(micAnalyser.fftSize), ears = micAnalyser;
    me.timer = setInterval(() => {
      if (live !== me) return;
      ears.getByteTimeDomainData(data);
      let sum = 0; for (const v of data) sum += (v - 128) * (v - 128);
      const rms = Math.sqrt(sum / data.length), talking = (speaking && !holding) || !!(music && music.src);     // its own sound, voice or music, is on
      level = Math.min(1, rms / 40);
      const now = me.gate.step(rms, talking);
      if (me.gate.speech) me.peak = Math.max(me.peak, rms);
      if (now === "start") { me.over = speaking; me.peak = rms; if (speaking) holdSpeech(); }
      else if (now === "end") { const r = me.rec, clip = {over: me.over, peak: me.peak, cut: me.gate.cut, late: Date.now() - spokeAt < 1500 + me.gate.length}; me.rec = liveRecorder(stream); me.reading = (me.reading || 0) + 1; clip.before = me.line; me.line = Promise.all([me.line, new Promise((done) => { clip.done = done; })]); r.onstop = () => heardClip(me, new Blob(r.parts, {type: r.mimeType || "audio/webm"}), clip).finally(() => { me.reading--; clip.done(); }); r.stop(); }
      // Nobody is talking: start the recording afresh, so a clip holds at most two seconds from before you spoke.
      else if (!me.gate.speech && !me.gate.loud && performance.now() - me.rec.at > 2000) { const old = me.rec; me.rec = liveRecorder(stream); old.ondataavailable = null; old.stop(); }
      if (Date.now() - me.heardAt > LIVE_IDLE && !speaking) endLive("I closed the microphone after ten quiet minutes. Tap the orb to talk again.");
    }, 50);
    return true;
  }
  const GO_ON = 2500;      // how long an unfinished sentence waits for the rest, in ms of silence
  const BYE = "Bye. The microphone is off. Press Talk when you need me.";      // on screen too: aloud alone, it can look as if nothing was heard
  // The unfinished sentence that was waiting, taken off the screen: it's said again with its end.
  function restOf(me) {
    const part = me.part; me.part = null; if (!part) return "";
    for (const m of part.shown) if (messages.includes(m)) messages.splice(messages.indexOf(m), 1);
    return part.text;
  }
  // You did something else before finishing it: it stays on screen, marked, and is never sent on its own later.
  function leaveOut(me, more) {
    const part = me.part; me.part = null; if (!part) return false;
    Object.assign(part.shown[1], {busy: false, text: "You didn't finish that, so I left it out." + (more ? " " + more : "")}); renderConvo(); return true;
  }
  async function heardClip(me, blob, clip) {
    if (live !== me) return;
    const n = ++me.clip; let text = "";
    if (!me.quiet && !speaking) voiceLabel("Working on it");
    try { text = (await api("/api/jarvis/voice/transcribe", blob, {timeout: 40000})).text || ""; }
    catch (err) { await clip.before; if (live === me) leaveOut(me); if (live === me && !me.quiet) { carryOn(); if (!speaking) { if (err.down) serverDown(); else say("jarvis", "Transcription failed: " + err.message, {err: true}); voiceLabel(restLabel()); } if (/limit|credit|key/i.test(err.message)) endLive(); } return; }
    // Words are taken in the order they were said, however long each takes to read. Only "stop" and "bye" never wait.
    const what = Talk.order(text);
    if (!what) await clip.before;
    if (live !== me) return;
    if (me.quiet) {
      if (what === "off") return endLive(BYE);
      const rest = Talk.woken(text);
      if (rest == null) { if (++me.ignored >= QUIET_CLIPS) endLive("I closed the microphone: a lot was said while I was quiet, and none of it was to me. Tap the orb to talk again."); return; }
      me.quiet = false; me.ignored = 0; me.heardAt = Date.now(); listenState(true);
      if (rest) ask(rest, {voice: true}); else liveSay("I'm here. What do you need?");
      return;
    }
    // Its own voice, or a noise with no words in it: carry on from where it was.
    if (!text || ((clip.over || clip.late) && Talk.echo(text, lastSpoken) && !what)) { if (clip.over) me.gate.mistaken(clip.peak); if (n === me.clip) carryOn(); if (!speaking) voiceLabel(restLabel()); return; }
    me.heardAt = Date.now();
    const mid = clip.over;
    if (what && !(pending && Talk.refuses(text))) {
      stopSpeaking(); askTurn++; pending = null; leaveOut(me); say("you", text);
      if (what === "off") { endLive(BYE); speak("Bye.", true); return; }
      me.quiet = true; me.ignored = 0; listenState(false); return;
    }
    // You typed something after saying this: that is the later order, so these words are shown, above it, and not sent.
    if (me.typed && n <= me.typed.clip) {
      const at = messages.indexOf(me.typed.said); messages.splice(Math.max(0, at), 0, {who: "you", text, at: Date.now()}, {who: "jarvis", text: "You typed something else, so I left that out.", at: Date.now()}); renderConvo();
      if (n === me.clip) carryOn(); if (!speaking) voiceLabel(restLabel()); return;
    }
    stopSpeaking();
    const before = restOf(me); if (before) text = before + " " + text;
    const last = messages[messages.length - 1], leaving = !pending && last && last.leave;
    if ((clip.over || clip.late) && Talk.unsure(text, lastSpoken) || leaving && mid && Talk.reply(text) === "yes") {
      askTurn++; if (pending) { pending = null; if (current && current.update) current.update(); }
      const question = "Shall I sign you out?";
      say("you", text); say("jarvis", question, {leave: true}); remember("it", question); speak(question, true); return;
    }
    // A yes counts only once the whole question has been heard.
    if (pending && mid && Talk.agrees(text)) { say("you", text); liveSay("To be sure I heard you: shall I go ahead?"); return; }
    // Clearly unfinished, or cut by the length of one recording: give you time to go on, and take it all as one.
    if (clip.cut || Talk.unfinished(text) && !Talk.reply(text) && !atOnce(text)) {
      askTurn++; const part = me.part = {text, shown: [say("you", text), say("jarvis", "Go on", {busy: true})]}; voiceLabel("Go on"); clip.done();
      for (let left = GO_ON, was = performance.now(); left > 0;) { await new Promise((r) => setTimeout(r, 50)); const now = performance.now(), passed = now - was; was = now; if (me.part !== part) return; if (!me.gate.loud && !me.gate.speech && me.reading < 2) left -= passed; }
      restOf(me);
    }
    ask(text, {voice: true});
  }
  function liveSay(text) { say("jarvis", text); remember("it", text); return speak(text, true); }
  // Leaving the page or signing out closes the microphone, however it was opened.
  function closeMic() {
    left++; endLive();
    if (recorder) recorder.stream.getTracks().forEach((t) => t.stop());
    stopListening();
  }
  window.addEventListener("pagehide", closeMic);
  function endLive(message) {
    const me = live; if (!me) return;
    if (leaveOut(me, message)) message = ""; live = null; clearInterval(me.timer); me.rec.ondataavailable = me.rec.onstop = null; if (me.rec.state !== "inactive") me.rec.stop();
    me.stream.getTracks().forEach((t) => { t.onended = null; t.stop(); }); me.node.disconnect(); micAnalyser = null; level = 0;
    conversation = false;
    if (holding) carryOn();
    listenState(false); pauseWake(false); if (message) say("jarvis", message);
  }
  const MIC_ERRORS = {
    "not-allowed": "Microphone access is blocked. Allow the microphone for this site (the icon in the address bar, and your system's privacy settings), then try again.",
    "service-not-allowed": "This browser doesn't allow speech recognition here. Typing still works.",
    "audio-capture": "No microphone was found. Check one is connected and selected.",
    "network": "Your browser's speech service couldn't be reached. Typing still works.",
    "no-speech": "I didn't hear anything. Tap the orb or the mic and try again.",
    "aborted": "Stopped listening.",
  };
  function listenState(on) {
    voiceLabel(on ? "Listening" : (speaking ? "Answering" : restLabel())); talkState();
   
  }
  // Hands-free: listen again after each spoken answer, until switched off or "stop".
  let conversation = false;
  function listenNow() { startListening().catch((err) => { listenState(false); say("jarvis", "The microphone couldn't start: " + ((err && err.message) || err), {err: true}); endConversation(); }); }
  function endConversation(message) {
    if (live) return endLive(message);
    if (!conversation) return;
    conversation = false;
    if (listening()) stopListening();
    if (message) say("jarvis", message);
  }
  const LIVE_HELP = "I'm listening. Just talk, and talk over me whenever you like. Say “shut up” for silence, “wake up” to bring me back, and “bye” to close the microphone.";
  // One tap starts a live conversation, or asks one question where that isn't possible.
  // Tapping while Quadrahelm talks interrupts it; tapping while it only listens ends it.
  function askByVoice() {
    wakeUp();
    try { ensureAudio(); } catch (_) { /* no Web Audio: level meter off */ }
    if (live) {
      if (live.quiet) { live.quiet = false; live.heardAt = Date.now(); listenState(true); liveSay("I'm here. What do you need?"); }
      else if (speaking) stopSpeaking();
      else endLive("Microphone off. Tap to talk again.");
      return;
    }
    if (listening()) { endConversation("Microphone off. Tap to talk again."); return; }
    stopSpeaking(); conversation = true;
    if (canLive()) startLive().then((ok) => { if (ok) say("jarvis", LIVE_HELP); else if (!listening() && !starting && !micRefused) listenNow(); });
    else listenNow();
  }
  $("mic").addEventListener("click", askByVoice);
  let wake = null, wakePaused = false;
  function pauseWake(on) {
    if (!on && live) return;             // the live conversation has the microphone
    wakePaused = on;
    if (!wake) return;
    try { if (on) wake.stop(); else wake.start(); } catch (_) { /* already in that state */ }
  }
  // Asked for in words: the switch in Settings follows, if it is on screen.
  function wakeWord(on) { const text = setWake(on); if (route().name === "settings") mount(); return text; }
  // Listening for its name, on or off. Returns what happened, in words.
  function setWake(on) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (on) {
      if (wake) return "I'm already listening for my name.";
      if (!SR) return "Wake word needs browser speech recognition, which this browser lacks.";
      if (!window.confirm("Allow Quadrahelm to listen continuously for the word “Quadrahelm” in this tab? Audio is handled by your browser's speech service. Switch Wake word off in Settings to stop.")) return "Wake word left off.";
      wake = new SR(); wake.lang = "en-GB"; wake.continuous = true; wake.interimResults = false;
      wake.onresult = (ev) => {
        const text = ev.results[ev.results.length - 1][0].transcript.trim();
        if (/^\s*(hey |ok )?(quadra ?helm|jarvis)\b/i.test(text)) { const rest = text.replace(/^\s*(hey |ok )?(quadra ?helm|jarvis)[,\s]*/i, ""); if (rest) ask(rest, {voice: true}); else askByVoice(); }
      };
      // Restart after the browser's own timeout, but never while the mic or
      // Quadrahelm's voice has the floor: one listener at a time.
      wake.onend = () => { if (wake && !wakePaused && !listening() && !speaking) try { wake.start(); } catch (_) { /* restarting */ } };
      wakePaused = !!live || listening() || starting || speaking;      // then it starts when that ends
      if (!wakePaused) wake.start();
      return "Listening for my name. Switch Wake word off in Settings to stop.";
    }
    if (wake) { const w = wake; wake = null; w.stop(); }
    return "Wake word off. I'm not listening for my name.";
  }

  // ------------------------------------------------------------------ the buttons under the globe
  function wakeUp() { if (asleep) { asleep = false; talkState(); renderChrome(); } }
  function talkState() {
    const on = listening() || !!(live && !live.quiet);
    $("mic").setAttribute("aria-pressed", String(on)); $("mic").textContent = on ? "Listening" : "Talk";
    const quiet = asleep || !!(live && live.quiet); $("off").hidden = quiet;
    $("space").classList.toggle("resting", quiet); if (window.QBall) window.QBall.rest = quiet;
  }
  $("ballbtn").addEventListener("click", askByVoice);
  $("off").addEventListener("click", () => {
    stopSpeaking(); if (live) endLive(); else if (conversation) endConversation(); if (Home.open) go(link("dashboard"));
    speak("Bye.", true); say("jarvis", "Tap to wake me"); asleep = true; talkState(); renderChrome();
  });
  // Who answers: the company you chose, or automatic. The choices come up under the globe.
  function renderModel() {
    const pill = $("model"), m = maker(); pill.hidden = !chosenModels(); if (pill.hidden) return;
    const logo = m && LOGO[MAKER_VENDOR[m.id] || m.id]; pill.replaceChildren(...[logo && h("img", {src: logo, alt: ""}), m ? "Talking with " + m.name : "Model: automatic"].filter(Boolean));
  }
  const MAKER_VENDOR = {moonshot: "moonshotai", mistral: "mistralai"};      // the Layer's names, where the marks go by others
  $("model").addEventListener("click", () => {
    say("jarvis", "Who would you like to talk with?");
    const pick = (to, name) => h("button", {type: "button", text: name, on: {click: () => { change({do: "company", to}); say("jarvis", to === "auto" ? "Done. I'll choose the right model for each question." : `Done. ${name} answers you from now on.`); }}});
    $("acts").replaceChildren(pick("auto", "Automatic"), ...Talk.makers.slice(0, 5).map((m) => pick(m.id, m.name)));
  });

  // ------------------------------------------------------------------ talking intro (stage.js)
  // Every panel and spoken figure is built here from the state this page already holds.
  let qaBoard = null;
  function stageFigures() {
    const led = control && control.ledger, week = led && led.status === "connected" ? led.windows.week : null;
    const cap = week ? led.budgets.find((b) => b.window === "week" && b.scope === "overall") : null;
    const all = agents(), top = [...all].sort((x, y) => (y.completed - x.completed) || (x.rejected - y.rejected))[0];
    const pulls = qaBoard && qaBoard.projects.length && qaBoard.projects.every((v) => v.status === "connected" && v.complete !== false && !v.waiting && !v.unread) ? qaBoard.projects.flatMap((v) => v.pulls) : null;
    const att = mentioned().filter(needsYou), grave = (t) => t.attention.level === "critical", since = lastHere(), merged = prs().filter((p) => p.state === "merged").sort((x, y) => (isoTs(y.merged) || 0) - (isoTs(x.merged) || 0));
    const fresh = since && merged.filter((p) => (isoTs(p.merged) || 0) >= since);
    return {unread: nothingRead(), spent: week ? usd(week.committed_usd) : null, budget: cap ? usd(cap.limit_usd) : null, share: cap && cap.limit_usd > 0 ? week.committed_usd / cap.limit_usd : null,
      critical: att.filter(grave).length, urgent: att.sort((x, y) => grave(y) - grave(x)).map((t) => t.title), stuck: mentioned().filter(TASK_FILTERS.blocked[1]).map((t) => t.title),
      running: mentioned().filter(TASK_FILTERS["in-flight"][1]).map((t) => t.title), away: fresh ? {merged: fresh.length, latest: (fresh[0] || {}).title} : null,
      qa: pulls ? {open: pulls.length, passed: pulls.filter(QA_FILTERS.passed[1]).length, changes: pulls.filter(QA_FILTERS.changes[1]).length} : null,
      agents: all.length, working: all.filter((a) => a.availability === "working").length, agentPanels: stageAgents().map((a) => "agent:" + a.peer),
      leader: top && top.completed ? {name: vendorOf(top) ? vendorName(vendorOf(top)) : top.label, passed: top.completed, panel: "agent:" + top.peer} : null,
      open: mentioned().filter(isOpen).length, blocked: mentioned().filter(TASK_FILTERS.blocked[1]).length, needs: mentioned().filter(needsYou).length,
      next: (mentioned().filter((t) => isOpen(t) && !needsYou(t) && !TASK_FILTERS.blocked[1](t) && (t.phase || {}).state !== "working")[0] || {}).title || null,
      merged: prs().filter((p) => p.state === "merged" && (isoTs(p.merged) || 0) >= nowS() - 7 * 86400).length};
  }
  // When you were last here before this visit: the end of the last ten minutes you used it in that
  // came before a break of an hour or more. Null when this browser has no record of one.
  function lastHere() {
    let at = Math.floor(Date.now() / 600000);
    for (const s of usedSlots().filter((x) => x <= at).sort((a, b) => b - a)) { if (at - s > 6) return (s + 1) * 600; at = s; }
    return null;
  }
  const stageAgents = () => agents().sort((x, y) => (y.availability === "working") - (x.availability === "working") || y.completed - x.completed).slice(0, 4);
  function stagePanels() {
    const f = stageFigures(), row = (t, tag) => h("a", {class: "wait-row", href: taskHref(t)}, h("span", {class: "num", text: "#" + t.number}), h("b", {text: t.title}), h("span", {class: "spacer"}), h("span", {class: "pill", text: tag}));
    const list = (items, none) => h("div", {class: "wait-list"}, items.length ? items : h("p", {class: "muted", text: none}));
    const stat = (k, v) => h("div", {class: "stat-box"}, h("span", {text: k}), h("b", {class: "mono", text: v}));
    const led = control && control.ledger;
    const done = events.filter((e) => (!project || !e.project || e.project === project) && VERB[e.kind]).sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, 6);
    const att = mentioned().filter(needsYou), cards = stageAgents().map((a) => ({id: "agent:" + a.peer, node: agentCard(a)}));
    const rest = [
      {id: "spend", node: panel("AI spending", {more: ["Spend", link("ledger")]}, h("div", {class: "stat-row"}, stat("This week", f.spent || "unknown"), stat("Weekly budget", !f.spent ? "unknown" : f.budget || "not set"), stat("Merged in 7 days", String(f.merged))),
        led && led.status === "connected" ? null : h("p", {class: "muted", text: "This host hasn't received the ledger, so no figure is shown rather than a zero."}))},
      {id: "activity", node: panel("Live activity", {more: ["History and replay", link("replay")], cls: "live"}, h("div", {}, done.length ? done.map(feedRow) : h("p", {class: "muted", text: "No events recorded yet."})))},
      {id: "next", node: panel("Open tasks", {more: ["All work", link("tasks")]}, h("div", {class: "stat-row"}, ...[["Open", f.open], ["Blocked", f.blocked], ["Need you", f.needs]].map(([k, n]) => stat(k, f.unread ? "unknown" : String(n)))),
        list(mentioned().filter(isOpen).slice(0, 4).map((t) => row(t, TASK_FILTERS.blocked[1](t) ? "Blocked" : (t.phase || {}).state === "working" ? "Running" : "Open")), f.unread ? "GitHub hasn’t been read, so this is unknown." : "No task is open."))},
      {id: "needs", node: panel("Needs you", {more: ["Open", link("needs-you")]}, list(att.slice(0, 4).map((t) => row(t, "Needs you")), f.unread ? "GitHub hasn’t been read, so this is unknown." : "Nothing needs you right now."))},
      f.blocked && {id: "blocked", node: panel("Blocked", {more: ["All work", link("tasks")]}, list(mentioned().filter(TASK_FILTERS.blocked[1]).slice(0, 4).map((t) => row(t, "Blocked")), ""))},
      f.running.length && {id: "running", node: panel("Running now", {more: ["All work", link("tasks")]}, list(mentioned().filter(TASK_FILTERS["in-flight"][1]).slice(0, 4).map((t) => row(t, "Running")), ""))},
      f.qa && {id: "qa", node: panel("QA reviews", {more: ["All reviews", link("qa")]}, h("div", {class: "stat-row"}, stat("Open", String(f.qa.open)), stat("Passed", String(f.qa.passed)), stat("Changes needed", String(f.qa.changes))))},
    ].filter(Boolean);
    return [...rest, ...cards];                    // the stage opens the ones its briefing talks about, in that order
  }
  const bandData = new Uint8Array(128);
  function stageVoice() {
    const from = speaking ? outAnalyser : micAnalyser, who = speaking ? "it" : listening() ? "you" : null;
    if (!who) return {who, bands: [0, 0, 0]};
    if (!from) { const t = performance.now() / 1000, l = who === "it" ? .45 + .3 * Math.sin(t * 9) * Math.sin(t * 2.3) : level; return {who, bands: [l, l * .8, l * .6]}; }   // the browser's own voice can't be measured
    from.getByteFrequencyData(bandData);
    const bins = from.frequencyBinCount, hz = audioCtx.sampleRate / 2 / bins, some = bandData.length < bins ? new Uint8Array(bins) : bandData;
    if (some !== bandData) from.getByteFrequencyData(some);
    const band = (lo, hi) => { let sum = 0, n = 0; for (let i = Math.max(1, Math.floor(lo / hz)); i <= Math.min(bins - 1, Math.ceil(hi / hz)); i++) { sum += some[i]; n++; } return n ? Math.min(1, sum / n / 190) : 0; };
    return {who, bands: [band(90, 500), band(500, 2200), band(2200, 7000)]};
  }
  // How much you use Quadrahelm, for the greeting alone: the ten-minute slots in which you clicked or
  // typed in the last seven days. Kept in this browser, never sent, and only while the intro is on.
  const usedSlots = () => { try { const v = JSON.parse(localStorage.getItem("jarvis.used") || "[]"); return Array.isArray(v) ? v.filter(Number.isInteger) : []; } catch (_) { return []; } };
  let slotNoted = 0;
  function forgetVisits() { try { localStorage.removeItem("jarvis.used"); localStorage.removeItem("jarvis.greeted"); } catch (_) { /* private mode */ } slotNoted = 0; }
  function noteUse() {
    const slot = Math.floor(Date.now() / 600000);
    if (slot === slotNoted || !prefs.intro) return;
    slotNoted = slot;
    try { localStorage.setItem("jarvis.used", JSON.stringify([...new Set([...usedSlots(), slot])].filter((s) => s > slot - 1008))); } catch (_) { /* private mode */ }
  }
  for (const kind of ["pointerdown", "keydown"]) document.addEventListener(kind, noteUse, {capture: true, passive: true});
  function stageGreeting() {
    let last = null;
    try { last = localStorage.getItem("jarvis.greeted"); } catch (_) { /* private mode */ }
    const text = window.QuadrahelmStage.greeting(myName(), Date.now(), usedSlots(), last);
    try { localStorage.setItem("jarvis.greeted", text); } catch (_) { /* private mode */ }
    return text;
  }
  // The intro's music is made in the browser by a worker (stage-music.js): bars that build up, then a
  // loop from the moment the panels open. It drops under the voice.
  let music = null;
  function stageMusic(cue) {
    if (cue === "end") {
      const m = music; music = null; if (!m) return;
      m.over = true; clearInterval(m.duck); m.maker.terminate();
      if (m.gain) m.gain.gain.setTargetAtTime(0, audioCtx.currentTime, .5);
      if (m.src) m.src.stop(audioCtx.currentTime + 2.5);
      return;
    }
    if (cue === "last") { if (music && music.on) { clearInterval(music.duck); music.gain.gain.setTargetAtTime(0, audioCtx.currentTime, 1.8); } return; }
    if (!prefs.introMusic || !audioCtx || !window.Worker) return;
    // Where sound is already allowed the intro starts by itself, so "rise" comes before "make": the music it began is the one.
    if (cue === "make" && music) return;
    const play = (m, from) => {
      const src = audioCtx.createBufferSource(); src.buffer = m.clip; src.loop = true; src.loopStart = from ? m.build : 0; src.loopEnd = from ? m.clip.duration : m.build * 2 / 3;
      src.connect(m.gain); if (m.src) m.src.stop(); m.src = src; src.start(0, from);
    };
    if (cue === "rise" && music) { music.on = true; if (music.clip) play(music, music.open ? music.build : 0); return; }
    if (cue === "open") { if (music) { music.open = true; if (music.on && music.clip) play(music, music.build); } return; }
    const m = music = {gain: audioCtx.createGain(), on: cue === "rise"};
    m.gain.gain.value = .42; m.gain.connect(audioCtx.destination);
    m.duck = setInterval(() => m.gain.gain.setTargetAtTime(speaking || (live ? live.gate.speech : listening()) ? .11 : .42, audioCtx.currentTime, .15), 100);
    m.maker = new Worker("/stage-music.js");
    m.maker.onmessage = ({data}) => {
      if (m.over) return;
      m.clip = audioCtx.createBuffer(2, data.sides[0].length, data.rate); m.build = data.build;
      data.sides.forEach((x, i) => m.clip.copyToChannel(x, i));
      if (m.on) play(m, m.open ? m.build : 0);
    };
    m.maker.onerror = (e) => e.preventDefault();             // the intro works without it
    m.maker.postMessage(window.QuadrahelmStage.mood(stageFigures()));     // the same tune, played as the day is
  }
  // "Brief me", at any time: the same briefing as the intro's, panel by panel. Where the stage can't
  // be drawn, or motion is switched off, the question goes to Quadrahelm as before.
  const BRIEF = /^(?:(?:ok(?:ay)?|please|now|can you|could you|hey|so|quadrahelm)[ ,]+)*(?:(?:give|read|play|show|tell) (?:me )?)?(?:(?:the|a|my|today'?s) )?(?:(?:morning|daily|quick) )?brief(?:ing)?(?: me)?(?: (?:please|now|again|today))*[.!?]*$|^catch me up[.!?]*$/i;
  function playBrief() {
    if (reduced() || !(state && state.operator)) return false;
    if (window.QuadrahelmStage && window.QuadrahelmStage.isOpen()) window.QuadrahelmStage.close();
    return openStage("brief");
  }
  const onScreen = (e) => { const r = e && e.offsetParent && e.getBoundingClientRect(); return r && r.width && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth ? r : null; };
  // Which small panel round the globe each of the intro's panels settles into.
  const STAGE_HOME = {spend: "ledger", activity: "replay", next: "tasks", needs: "needs-you", blocked: "tasks", running: "tasks", qa: "qa"};
  let stageLine = "";
  // What "yes" opens after the briefing's last question: the first thing it was about, in the same order as brief() asks.
  function stageNext() {
    if (!/\?$/.test(stageLine)) return null;
    const f = stageFigures(), first = f.needs ? mentioned().find(needsYou) : f.blocked ? mentioned().find(TASK_FILTERS.blocked[1]) : f.next ? mentioned().find((t) => t.title === f.next) : null;
    return first ? taskHref(first) : null;
  }
  // The intro on request. It opens the microphone itself when it is ready to listen.
  function introNow() { stopSpeaking(); endConversation(); if (!openStage()) say("jarvis", "This browser can't draw the intro (it needs WebGL).", {err: true}); }
  function openStage(start = "intro") {
    stageLine = "";
    if (!window.QuadrahelmStage || !state) return false;
    const read = Promise.allSettled([api("/api/jarvis/qa" + (project ? "?project=" + encodeURIComponent(project) : ""), undefined, {soft: true}).then((d) => { qaBoard = d; }).catch(() => { qaBoard = null; }), loadControl()]);
    document.documentElement.dataset.theme = "dark";
    const opened = window.QuadrahelmStage.open({start, greeting: stageGreeting, sound: () => !!audioCtx && audioCtx.state === "running", ready: () => read, still: reduced(), panels: stagePanels, figures: stageFigures,
      speak: (text, started) => { try { ensureAudio(); } catch (_) { /* no Web Audio */ } remember("it", text); stageLine = text; return speak(text, true, started); },
      unlock: () => { try { ensureAudio(); } catch (_) { /* no Web Audio */ } },
      voice: stageVoice, listen: askByVoice, music: stageMusic,
      // Never a permission box out of nowhere: only once you have touched the page, or allowed it before.
      hear: async () => {
        const ok = (navigator.userActivation && navigator.userActivation.hasBeenActive) || (navigator.permissions && await navigator.permissions.query({name: "microphone"}).then((p) => p.state === "granted", () => false));
        if (ok && window.QuadrahelmStage.isOpen()) startLive();
      }, hearing: () => !!live,
      quiet: (keep) => { stopSpeaking(); if ((listening() || live) && !(keep && live)) stopListening(); },
      // Where the globe and each panel live on this page, so they can travel there. Only what is on screen counts.
      globeSpot: () => window.QBall.spot(),
      // The page may be light behind it; the panels on their way home keep the dark they were drawn in.
      leaving: () => {
        const stage = document.querySelector(".stage"), now = getComputedStyle(document.documentElement);
        for (const sheet of document.styleSheets) { let list; try { list = sheet.cssRules; } catch (_) { continue; } for (const r of list) if (r.selectorText && r.selectorText.startsWith(":root")) for (const k of r.style) if (k.startsWith("--") && stage) stage.style.setProperty(k, now.getPropertyValue(k)); }
        applyTheme();
      },
      panelSpot: (id) => Home.spot(STAGE_HOME[id] || (id.startsWith("agent:") ? "agents" : "")),
      closed: () => { applyTheme(); if (stageLine) say("jarvis", stageLine, {next: stageNext()}); showTour(false); }});
    if (!opened) applyTheme(); else stageMusic("make");
    return opened;
  }
  // Once for each sign-in in this browser (another tab does not play it again), for the administrator, unless Settings turns it off or the device asks for less motion.
  function introDue() {
    try { return !!(state && state.operator && prefs.intro && !reduced() && !localStorage.getItem("jarvis.intro")); } catch (_) { return false; }
  }

  // ------------------------------------------------------------------ map controls
  function setView(view) {
    document.querySelectorAll(".seg button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
    map.setView(view); renderMap(); map.fitSoon(1200);   // dropped if the person moves the camera first
  }
  document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  $("show-done").addEventListener("change", (e) => { showDone = e.target.checked; renderMap(); });
  $("fit").addEventListener("click", () => map.fit());
  function enterFullscreen() {
    const shell = $("map-shell");
    if (shell.requestFullscreen && !document.fullscreenElement) shell.requestFullscreen().then(() => map.fitSoon(300)).catch(() => shell.classList.toggle("fullscreen"));
    else if (document.fullscreenElement) document.exitFullscreen();
    else shell.classList.toggle("fullscreen");
  }
  $("full").addEventListener("click", enterFullscreen);
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) { e.preventDefault(); Home.typing(true); }
    if (e.key === "Escape") { stopSpeaking(); if ($("map-shell").classList.contains("fullscreen")) $("map-shell").classList.remove("fullscreen"); else if (conversation) endConversation("Conversation ended."); else if (!$("who-menu").hidden || document.querySelector(".tour")) return; else if (route().parts[1]) go(link(route().name)); else if (Home.open) go(link("dashboard")); }
    if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && !e.altKey && !e.metaKey && !e.ctrlKey && !e.defaultPrevented && !document.querySelector(".stage, .tour") && !e.target.closest("input, textarea, select, [contenteditable], .map, .lmap, [role=menu]")) turn(e.key === "ArrowRight" ? 1 : -1);
  });

  // ------------------------------------------------------------------ boot
  const map = new window.JarvisMap($("map"), {
    onSelect: (n) => {
      if (replay || replayMode) return;
      if (n.kind === "task") { const t = state.tasks.find((x) => x.id === n.id); if (t) go(taskHref(t)); }
      else if (n.kind === "agent") go(agentHref(peerOf(n.id)));
      else if (n.kind === "pr") go(link("prs", {f: "all", q: "#" + n.id.split("#")[1]}));
      else if (n.kind === "project") { project = n.label; $("project").value = project; sessionStorage.setItem("jarvis.project", project); renderChrome(); mount(); }
    },
    onDropTask: (task, agent) => {
      // A recorded task dropped on an agent is not an instruction: the Time
      // Machine never reaches the command service (the map is read-only there too).
      if (replay || replayMode) return;
      const n = (String(task.id).match(/#(\d+)$/) || [])[1];
      if (n && !current?.watch) ask(`send ${vendorName(vendorOf({peer: agent.id.replace("agent:", "")}))} to #${n}`);
    },
  });
  window.addEventListener("error", (e) => say("jarvis", "Something in this page failed: " + (e.message || "unknown error") + ". Reload the page; if it keeps happening, tell your administrator.", {err: true}));
  window.addEventListener("unhandledrejection", (e) => say("jarvis", "Something in this page failed: " + ((e.reason && e.reason.message) || e.reason || "unknown error") + ".", {err: true}));
  if (window.QBall) window.QBall.voice = stageVoice;
  applyLook(); talkState(); mount();
  setInterval(renderChrome, 10000);
  // While the intro is on its way, the page behind it stays dark instead of showing for a moment first.
  const arrived = () => document.body.classList.remove("arriving");
  try { if (prefs.intro && !reduced() && !route().parts[1] && !localStorage.getItem("jarvis.intro")) { document.body.classList.add("arriving"); setTimeout(arrived, 8000); } } catch (_) { /* private mode */ }
  (async () => {
    const mine = loadMine();
    await refresh();
    await loadEvents();
    await Promise.race([mine, new Promise((r) => setTimeout(r, 2500))]);   // so the greeting has your name on a new device
    const intro = introDue() && !route().parts[1] && openStage(); arrived();
    if (intro) { try { localStorage.setItem("jarvis.intro", "1"); } catch (_) { /* private mode */ } } else setTimeout(() => showTour(false), 600);
    // A screen opened by its own address was drawn before anything had been read: draw it again, unless you are already writing in it.
    if (current && ![...$("view").querySelectorAll("input:not([type=range]), textarea")].some((x) => x === document.activeElement && x.value)) mount();
    else if (current && current.update) current.update();
    connectStream(); readHome();
    setInterval(refresh, 30000); setInterval(readHome, 180000);
    const n = state ? tasks().filter(needsYou).length : 0;
    const w = state ? agents().filter((a) => a.availability === "working").length : 0;
    if (!intro) say("jarvis", state && nothingRead() ? "Good to see you. I can’t read GitHub yet, so I can’t say what needs you. I’ll keep trying." : state ? `Good to see you. ${w ? plural(w, "agent") + (w === 1 ? " is" : " are") + " working" : "No agent is mid-stage"}, and ${n ? plural(n, "item") + (n === 1 ? " needs" : " need") : "nothing needs"} you. Ask me anything, or say “brief me”.` : "I can't reach the workforce data yet; I'll keep trying.");
    const today = new Date().toISOString().slice(0, 10);
    if (intro) localStorage.setItem("jarvis.briefedOn", today);        // the intro reads the briefing, so today's is done
    if (prefs.dailyBrief && !intro && localStorage.getItem("jarvis.briefedOn") !== today) { localStorage.setItem("jarvis.briefedOn", today); setTimeout(() => ask("brief me"), 1500); }
  })();
})();
