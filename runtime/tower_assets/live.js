/* Live: everything Quadrahelm is doing now, in one picture (docs/quadrahelm-ui/README.md).
   ``read`` turns the state the server sends into jobs, and is tested on its own in Node. The rest draws them: each project
   with its jobs on the left, the globe in the middle, the AIs on the right, and a thread from each job to each AI on it.
   Nothing here is guessed. An AI that wasn't named has no thread, a job that stopped reporting isn't counted as running,
   and what couldn't be read is said, never shown as zero. */
(() => {
  "use strict";
  const SILENT = 60, FORGET = 3600, DAY = 86400, ASKED_S = 1800;
  const ACTIVE = ["in_progress"], QUEUED = ["queued", "waiting", "requested", "pending"];
  const KINDS = {build: "Build", challenge: "Review", redteam: "Red team", verify: "Final check"};
  const DOES = {build: "Writing the code", challenge: "Reading the change", redteam: "Attacking it", verify: "Checking it once more"};
  const VERB = {Build: "Building", Review: "Reviewing", "Red team": "Red team on", "Final check": "Checking", Fix: "Fixing", "Sign-off": "Signing off"};
  // Work that is none of a task's own, by its workflow. Jobs that only look for work, or tidy up, aren't named here and aren't shown.
  const OTHER = {missions: {work: ["Mission", "Mission work"]}, elastic: {plan: ["Team", "Planning an agent team"], lane: ["Team", "Part of an agent team"], merge: ["Team", "Putting a team’s parts together"]},
    "self-improve": {cycle: ["Self-improve", "Improving itself"]}, bench: {bench: ["Benchmark", "Comparing AI models"]}, lessons: {lessons: ["Lessons", "Writing up lessons"]},
    ledgerslab: {qa: ["QA", "QA run"]}, "qa-deployments": {"qa-deployed": ["QA", "QA on connected repositories"]}};
  // How work ended that is worth telling. Waiting, skipped and already reviewed are not news.
  const NEWS = ["passed", "pass_needs_signoff", "changes", "fix_pushed", "fix_failed", "person", "error", "not_finished", "stopped", "too_large"];
  const STEP_ENDS = {build: ["Built", "Build asked for again"], challenge: ["Review passed", "Changes asked"], redteam: ["Attack held", "Break found"], verify: ["Final check passed", "Changes asked"]};
  const same = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();
  const partName = (p) => (!p ? "" : p === "fit" ? "Across all parts" : /^s\d+$/.test(p) ? "Item " + p.slice(1) : "Part " + p.replace("/", " of "));

  // ``o``: now; read, seconds since this page heard from the server; project, the one chosen or ""; vendorOf; qaEnd; stepOf(task); asked, the job you just gave.
  function read(state, o) {
    const now = o.now, jobs = [], lost = [], waiting = [], finished = [], notes = [], covered = new Set(), known = state.projects || [];
    const nameOf = (repo) => { const p = known.find((x) => same(x.repository, repo)); return p ? p.name : String(repo || "").split("/").pop() || "Elsewhere"; };
    const vendor = (x) => o.vendorOf({vendor: x}) || null, taskOf = (repo, n) => (state.tasks || []).find((t) => t.number === n && same((known.find((p) => p.name === t.project) || {}).repository, repo));
    const qa = state.qa_progress || {}, team = state.team_progress || {}, steps = (state.qa_events || {}).steps || [], fresh = (x) => x.status === "running" && now - x.received <= SILENT;
    const github = (repo, n) => (/^[\w.-]+\/[\w.-]+$/.test(repo || "") && n ? `https://github.com/${repo}/issues/${n}` : null);
    const member = (l, what) => ({vendor: vendor(l.vendor), part: partName(l.part), what, since: l.vendor_started || l.stage_started, over: l.status !== "running" || !!l.silent, end: l.silent ? "lost touch" : l.status === "running" ? "" : ["part_done", "passed", "already_passed", "changes"].includes(l.outcome) ? "done" : "ended", lane: l.part});

    // QA: each pull request a run is working on.
    for (const x of qa.runs || []) {
      if (x.status !== "running" || now - x.received > FORGET) continue;
      const ok = fresh(x), open = x.lanes.filter((l) => l.status === "running"); if (x.job_id) covered.add(x.job_id);
      for (const key of new Set(open.map((l) => `${l.repo}#${l.pr}`))) {
        const all = x.lanes.filter((l) => `${l.repo}#${l.pr}` === key), main = all.find((l) => !l.part), parts = all.filter((l) => l.part).sort((a, b) => a.part.localeCompare(b.part)), lead = main || parts[0], sharing = parts.some((l) => l.status === "running");
        const stage = lead.stage, base = {id: `qa:${key}@${x.run_id}`, project: nameOf(lead.repo), repo: lead.repo, number: lead.pr, title: `Pull request ${lead.pr}`, run: x.run_id, source: "qa", heard: x.received, since: Math.min(...all.map((l) => l.started)), github: github(lead.repo, lead.pr), href: "#/record/qarun/" + encodeURIComponent(x.run_id)};
        if (!ok) { lost.push({...base, kind: "QA"}); continue; }
        if (stage === "Waiting" && !sharing) { waiting.push({id: base.id, source: "qa", repo: lead.repo, number: lead.pr, project: base.project, since: base.since, title: `QA on ${base.project}, ${lead.pr}`, why: "Waiting its turn", href: base.href}); continue; }
        const who = sharing ? parts.map((l) => member(l, VERB[l.stage] || l.stage)) : [member(lead, VERB[stage] || stage)];
        jobs.push({...base, kind: stage === "Fix" ? "QA fix" : "QA", doing: lead.reason || stage, team: who, joins: sharing});
      }
      if (!open.length) (ok ? jobs : lost).push({id: "run:" + x.run_id, project: nameOf(x.job_repo), repo: x.job_repo, title: "QA run", kind: "QA", doing: x.stage, team: [], run: x.run_id, source: "qa", heard: x.received, since: x.started, href: "#/record/qarun/" + encodeURIComponent(x.run_id)});
    }

    // Big agent teams: every job of a team works on parts of one task.
    const teams = new Map();
    for (const x of team.runs || []) {
      if (x.status !== "running" || now - x.received > FORGET) continue;
      if (x.job_id) covered.add(x.job_id);
      for (const l of x.lanes) { const key = `${l.repo}#${l.pr}`, at = teams.get(key) || {lanes: [], heard: 0, live: false, runs: new Set(), jobs: new Set()}; at.runs.add(x.run_id); if (x.job_id) at.jobs.add(x.job_id); at.live = at.live || fresh(x); at.lanes.push(fresh(x) ? l : {...l, silent: l.status === "running"}); at.heard = Math.max(at.heard, x.received); at.repo = l.repo; at.number = l.pr; teams.set(key, at); }
    }
    // Jobs of the same team that have ended keep their place: their AIs, their parts and what they did. They never make a team a running one.
    for (const x of team.runs || []) if (x.status !== "running") for (const l of x.lanes) { const at = teams.get(`${l.repo}#${l.pr}`); if (at && at.jobs.has(x.job_id)) { at.runs.add(x.run_id); at.lanes.push(l); } }

    // Tasks: the signed journal says which AI has the step, GitHub says that its job is running.
    for (const t of state.tasks || []) {
      if (["merged", "closed"].includes(t.status)) continue;
      const ph = t.phase || {}, job = t.job, repo = (known.find((p) => p.name === t.project) || {}).repository, at = o.stepOf(t), key = [...teams.keys()].find((k) => same(k, `${repo}#${t.number}`)), crew = key && teams.get(key);
      const base = {id: `task:${t.project}#${t.number}`, project: t.project, repo, number: t.number, title: `${t.number} ${t.title}`, source: "task", task: t, at, of: 5, github: t.url || github(repo, t.number), href: `#/tasks/${t.number}?p=${encodeURIComponent(t.project)}`};
      if (crew) { teams.delete(key); if (crew.live) jobs.push({...base, ...crewJob(crew)}); else lost.push({...base, kind: "Team", heard: crew.heard}); continue; }      // its own reports decide: a silent team isn't running
      if (ph.state === "working") jobs.push({...base, kind: KINDS[ph.function] || "Task", doing: DOES[ph.function] || "Working", since: ph.since, team: [{vendor: vendor(ph.peer), part: "", what: VERB[KINDS[ph.function]] || "Working on", since: ph.since}]});
      else if (job && ACTIVE.includes(job.status)) jobs.push({...base, kind: "Task", doing: job.step || "Getting ready", since: job.started, team: []});
      else if (job && QUEUED.includes(job.status)) waiting.push({id: base.id, source: "task", repo, number: t.number, project: t.project, title: base.title, why: "In the queue", href: base.href});
    }
    function crewJob(c) {
      const going = (l) => l.status === "running" && !l.silent, parts = (list) => new Set(list.map((l) => l.part)).size, each = new Map();
      for (const l of [...c.lanes].sort((a, b) => going(a) - going(b) || a.stage_started - b.stage_started)) each.set(`${l.part}|${l.vendor}`, l);      // an AI that had the same part twice is one row: what it does now, or did last
      const rows = [...each.values()].sort((a, b) => a.part.localeCompare(b.part, "en", {numeric: true}) || a.stage_started - b.stage_started), open = rows.filter(going), lead = open[0] || rows[0];
      return {kind: open.some((l) => l.stage !== lead.stage) ? "Team" : lead.stage || "Team", doing: `${parts(open)} of ${parts(rows)} parts being worked on`, since: Math.min(...rows.map((l) => l.started)), team: rows.map((l) => member(l, VERB[l.stage] || l.stage)), joins: true, teamRuns: [...c.runs], heard: c.heard};
    }
    for (const c of teams.values()) {
      const base = {id: `team:${c.repo}#${c.number}`, project: nameOf(c.repo), repo: c.repo, number: c.number, title: `Task ${c.number}`, source: "team", github: github(c.repo, c.number)};
      if (c.live) jobs.push({...base, ...crewJob(c)}); else lost.push({...base, kind: "Team", heard: c.heard});
    }

    // Everything else GitHub is running for the agents.
    for (const r of state.runs || []) {
      const short = String(r.name || "").split(/[ (]/)[0], as = (OTHER[r.workflow] || {})[short];
      if (r.issue || !as || covered.has(String(r.run))) continue;
      if (ACTIVE.includes(r.status)) jobs.push({id: "run:" + r.id, project: r.project, title: as[1], kind: as[0], doing: r.step || "Getting ready", since: r.started, team: [], source: "run", github: r.url, href: `#/runs`});
      else if (QUEUED.includes(r.status)) waiting.push({id: "run:" + r.id, project: r.project, title: as[1], why: "In the queue", href: "#/runs"});
    }

    // What ended in the last day, newest first, each piece of work once.
    for (const e of steps) if (e.status === "ended" && e.repo && !e.part && NEWS.includes(e.outcome) && now - e.at < DAY) { const [end, tone] = o.qaEnd(e.outcome);
      finished.push({id: `qa:${e.repo}#${e.pr}`, source: "qa", repo: e.repo, number: e.pr, since: ((qa.runs || []).find((x) => x.run_id === e.run_id) || {}).started, at: e.at, vendor: vendor(e.vendor), project: nameOf(e.repo), title: `QA on ${nameOf(e.repo)}, ${e.pr}`, end, tone, href: "#/record/qarun/" + encodeURIComponent(e.run_id)}); }
    for (const t of state.tasks || []) { const r = [...(t.journal || [])].reverse().find((x) => ["passed", "rejected", "failed"].includes(x.action)); if (!r || !(now - r.ts < DAY)) continue;
      const word = STEP_ENDS[r.function] || ["Passed", "Changes asked"];
      finished.push({id: `task:${t.project}#${t.number}`, source: "task", repo: (known.find((p) => p.name === t.project) || {}).repository, number: t.number, at: r.ts, vendor: vendor(r.peer), project: t.project, title: `${t.number} ${t.title}`, end: r.action === "passed" ? word[0] : r.action === "rejected" ? word[1] : "Didn’t finish", tone: r.action === "passed" ? "good" : "warn", href: `#/tasks/${t.number}?p=${encodeURIComponent(t.project)}`}); }
    for (const r of state.runs || []) { const as = (OTHER[r.workflow] || {})[String(r.name || "").split(/[ (]/)[0]]; if (r.issue || !as || as[0] === "QA" || r.status !== "completed" || r.conclusion === "skipped" || !(now - r.completed < DAY)) continue;
      finished.push({id: "run:" + r.id, at: r.completed, vendor: null, project: r.project, title: as[1], end: r.conclusion === "success" ? "Job ended" : r.conclusion === "cancelled" ? "Stopped" : "Didn’t finish", tone: r.conclusion === "success" ? "" : "warn", href: "#/runs"}); }
    finished.sort((a, b) => b.at - a.at); const once = new Set(), news = finished.filter((f) => !once.has(f.id) && once.add(f.id));

    // The job you just gave: first in the list, and said to be on its way until it starts.
    const asked = o.asked && now - o.asked.at < ASKED_S ? o.asked : null;
    // The same piece of work: its kind, its repository and its number. Asked for a whole repository, it is the QA that started since.
    const isMine = (x, at) => !!asked && !!asked.repo && (asked.kind === "qa" ? x.source === "qa" : x.source === "task" || x.source === "team") && same(x.repo, asked.repo) && (asked.number ? x.number === asked.number : !(at < asked.at - 30));
    for (const j of jobs) j.mine = isMine(j, j.since);
    if (asked && !jobs.some((j) => j.mine)) { const at = waiting.findIndex((w) => isMine(w, w.since)), done = news.find((f) => f.at > asked.at && isMine(f, f.since));
      if (!done) waiting.unshift({...(at >= 0 ? waiting.splice(at, 1)[0] : {id: "asked", title: asked.title, project: asked.repo ? nameOf(asked.repo) : "", href: null}), why: "You just asked for this", mine: true}); }

    // What isn't known, said plainly: with any of it, an empty list doesn't mean that nothing is running.
    if (o.read > 45) notes.push(`Connection lost. This is what was known ${o.ago(o.now - o.read)}.`);
    else if (state.stale) notes.push("GitHub hasn’t answered for a few minutes, so tasks may have moved on.");
    for (const p of known) if (!p.fetched_at && p.status !== "not authorised" && (!o.project || o.project === p.name)) notes.push(`${p.name} hasn’t been read from GitHub yet.`); else if (p.actions === "unavailable" && p.status !== "not authorised" && (!o.project || o.project === p.name)) notes.push(`${p.name}’s jobs can’t be read from GitHub.`); else if (p.actions_partial && (!o.project || o.project === p.name)) notes.push(`Some of ${p.name}’s jobs couldn’t be read, so there may be more.`);
    // A project that was never connected is listed as that. With no other, nothing at all is known.
    const shut = known.filter((p) => p.status === "not authorised" && (!o.project || o.project === p.name)).map((p) => p.name);
    if (shut.length && !known.some((p) => p.status !== "not authorised" && (!o.project || o.project === p.name))) notes.push(`${shut.join(" and ")} ${shut.length === 1 ? "isn’t" : "aren’t"} connected to GitHub here, so what is running is unknown.`);
    if (qa.status === "sign_in") notes.push("Sign in as the administrator to see QA.");
    else if (qa.status !== "ok" || (!qa.receiving && !(qa.runs || []).length)) notes.push("QA’s own reports aren’t reaching Quadrahelm.");
    const mine = (x) => !o.project || x.project === o.project;
    const list = jobs.filter(mine), order = [...new Set([...list.filter((j) => j.mine), ...list, ...lost.filter(mine)].map((j) => j.project))];
    list.sort((a, b) => order.indexOf(a.project) - order.indexOf(b.project) || b.mine - a.mine || (a.since || 0) - (b.since || 0));
    const quiet = known.filter((p) => p.status !== "not authorised" && (!o.project || o.project === p.name) && !order.includes(p.name)).map((p) => p.name);
    // A silent run may still be at work, so with one the count can't be said to be none. A project that isn't connected was never read: the count is of the others, and says so.
    const gone = lost.filter(mine), short = known.filter((p) => p.finished_partial && p.status !== "not authorised" && mine({project: p.name})).map((p) => p.name);
    return {jobs: list, projects: [...order, ...quiet], shut: shut.filter((n) => !order.includes(n)), lost: gone, waiting: waiting.filter((w) => w.mine || mine(w)), finished: news.filter(mine),
      agents: list.reduce((n, j) => n + j.team.filter((m) => m.vendor && !m.over).length, 0), unnamed: list.some((j) => !j.team.length || j.team.some((m) => !m.vendor && !m.over)), notes, short, some: shut.length > 0, sure: !notes.length && !gone.length, old: o.read > 45};
  }

  // What one job did, newest first: QA's own steps, or the task's signed records.
  function story(state, j, o) {
    const who = (v) => { const k = o.vendorOf({vendor: v}); return k ? o.vendorName(k) : ""; };
    if (j.source === "task" && !j.teamRuns) return [...(j.task.journal || [])].reverse().slice(0, 12).map((r) => { const word = (KINDS[r.function] || "step").toLowerCase(), name = who(r.peer) || "An agent";
      return {at: r.ts, text: r.action === "start" ? `${name} started: ${word}` : r.action === "passed" ? `${name}: ${(STEP_ENDS[r.function] || ["passed"])[0].toLowerCase()}` : r.action === "rejected" ? `${name}: ${(STEP_ENDS[r.function] || ["", "changes asked"])[1].toLowerCase()}` : r.action === "failed" ? `${name} didn’t finish: ${word}` : `${name}: ${r.action}`}; });
    const from = j.source === "qa" ? (state.qa_events || {}).steps : (state.team_progress || {}).steps, runs = j.teamRuns || [j.run];
    return (from || []).filter((e) => runs.includes(e.run_id) && (!j.number || (e.pr === j.number && same(e.repo, j.repo)))).slice(0, 12).map((e) => { const name = who(e.vendor), part = partName(e.part).toLowerCase(), over = e.status !== "running";
      return {at: e.at, text: [name, part].filter(Boolean).join(", ") + (name || part ? ": " : "") + (over ? o.qaEnd(e.outcome)[0].toLowerCase() : (e.reason || e.stage).replace(/^./, (c) => (name || part ? c.toLowerCase() : c)))}; });
  }

  // Where everything on the stage goes. ``rows``: the height of each job's card. Every AI sits on one arc round the globe.
  const TIGHT = 860;
  function places(W, H, n) {
    const tight = W < TIGHT, R = Math.max(70, Math.min(W * (tight ? .185 : .215), (H - 20) * .285)), cx = W * (tight ? .42 : .435), cy = (H - 118) * .5 + 4;
    return {R, cx, cy, ais: Array.from({length: n}, (_, i) => { const a = (-54 + (n < 2 ? 50 : i * 100 / (n - 1))) * Math.PI / 180; return [cx + Math.cos(a) * R * 1.82, cy + Math.sin(a) * R * (tight ? 1.95 : 1.55)]; })};
  }
  // A thread's path: from (x, y) in a soft curve to the globe, which it meets at a tangent and then follows round. As points with their normals.
  const POINTS = 260;
  function path(x, y, {R, cx, cy}, lane, over) {
    const left = x < cx, far = Math.hypot(x - cx, y - cy), from = Math.atan2(y - cy, x - cx), d = (left ? 1 : -1) * (over ? 1 : -1), r0 = R * (1.07 + lane * .055), turn = Math.acos(Math.min(1, r0 / far));
    const th = from + d * turn * .74, ex = cx + Math.cos(th) * r0, ey = cy + Math.sin(th) * r0, L = Math.hypot(ex - x, ey - y), c1 = [x + (left ? 1 : -1) * L * .46, y], c2 = [ex + Math.sin(th) * d * L * .42, ey - Math.cos(th) * d * L * .42], pts = [], n = 70, m = 74, wrap = 1.5 + lane * .12;
    for (let i = 0; i <= n; i++) { const t = i / n, u = 1 - t, k = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t]; pts.push([k[0] * x + k[1] * c1[0] + k[2] * c2[0] + k[3] * ex, k[0] * y + k[1] * c1[1] + k[2] * c2[1] + k[3] * ey]); }
    for (let i = 1; i <= m; i++) { const q = i / m, a = th + d * q * wrap, r = r0 - R * .13 * q; pts.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r]); }
    const len = [0]; for (let i = 1; i < pts.length; i++) len.push(len[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
    const total = len[len.length - 1], out = new Float32Array((POINTS + 1) * 4);
    for (let k = 0, at = 0; k <= POINTS; k++) { const want = k / POINTS * total; while (at < pts.length - 2 && len[at + 1] < want) at++; const p = pts[at], q = pts[at + 1], w = (want - len[at]) / (len[at + 1] - len[at] || 1), dx = q[0] - p[0], dy = q[1] - p[1], l = Math.hypot(dx, dy) || 1;
      out.set([p[0] + dx * w, p[1] + dy * w, -dy / l, dx / l], k * 4); }
    return {pts: out, length: total, touch: len[n] / total};
  }
  if (typeof module !== "undefined") { module.exports = {read, story, places, path, partName}; return; }

  // ---- the threads: fine dots and lines that run along each path
  const ss = (a, b, x) => { x = Math.max(0, Math.min(1, (x - a) / (b - a))); return x * x * (3 - 2 * x); }, EDGE = 50, GROW = 1.1, END = 1.7;
  function Threads(box) {
    const canvas = document.createElement("canvas"), g = canvas.getContext("2d"), still = matchMedia("(prefers-reduced-motion: reduce)"), now = () => performance.now() / 1000;
    canvas.className = "lv-flow"; canvas.setAttribute("aria-hidden", "true"); box.prepend(canvas);
    let list = new Map(), W = 0, H = 0, frame = 0, last = 0, cost = 0, lean = false;
    const gauss = () => (Math.random() + Math.random() + Math.random() - 1.5) / 1.5;
    // ``want``: [{key, x, y, lane, over, out, colours: [[r, g, b]]}]. A new one grows, one that is gone flashes and fades, the rest carry on.
    function set(want, where) {
      const t = now(), next = new Map(); W = box.clientWidth; H = box.clientHeight;
      const dpr = Math.min(devicePixelRatio || 1, want.length > 10 ? 1.25 : 2), w = Math.round((W + EDGE) * dpr), h = Math.round(H * dpr); if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; } canvas.dpr = dpr;
      for (const s of want) { const old = list.get(s.key), line = path(s.x, s.y, where, s.lane, s.over), nc = s.colours.length;
        const dots = old && !old.gone ? old.dots : Array.from({length: Math.min(900, Math.round(line.length * (nc > 1 ? 1.5 : .95)))}, (_, i) => ({i, s: Math.random(), v: .75 + Math.random() * .5, o: gauss(), w: Math.random() * 6.3, z: .55 + Math.random() * .75, b: .35 + Math.random() * .65}));
        next.set(s.key, {...s, ...line, wide: where.R, dots, sparks: old && !old.gone ? old.sparks : [0, .33, .66].map((x, i) => ({i, s: x + Math.random() * .05, o: gauss() * .4})), born: old && !old.gone ? old.born : t, gone: 0}); }
      for (const [key, s] of list) if (!next.has(key) && !still.matches && (!s.gone || t - s.gone < END)) next.set(key, {...s, gone: s.gone || t});
      list = next; cancelAnimationFrame(frame); if (still.matches) paint(1e6); else run();
    }
    function run() { const t = now(); frame = requestAnimationFrame(run); if (document.hidden || t - last < Math.max(1 / 40, cost * 3)) return; last = t; paint(t);
      cost += (now() - t - cost) * .1; if (cost > .012) lean = true; }       // a slow computer gets finer threads, and fewer frames, before anything else slows down
    function paint(t) {
      const dpr = canvas.dpr, many = lean || list.size > 12; g.setTransform(dpr, 0, 0, dpr, EDGE * dpr, 0); g.clearRect(-EDGE, 0, W + EDGE, H); g.globalCompositeOperation = "lighter"; g.lineCap = "round";
      const blue = [70, 170, 255], glow = (x, y, r, stops) => { const G = g.createRadialGradient(x, y, 0, x, y, r); for (const [at, c, a] of stops) G.addColorStop(at, `rgba(${c},${Math.max(0, a)})`); g.fillStyle = G; g.beginPath(); g.arc(x, y, r, 0, 7); g.fill(); };
      for (const [key, s] of list) {
        if (s.gone && t - s.gone > END) { list.delete(key); continue; }
        const nc = s.colours.length, P = s.pts, age = (t - s.born) / GROW, dying = s.gone ? t - s.gone : -1, life = dying < 0 ? 1 : dying < .5 ? 1 + 2.2 * ss(0, .5, dying) : 3.2 * (1 - ss(.5, END, dying));
        const at = (q) => Math.round(Math.max(0, Math.min(1, q)) * POINTS) * 4, tint = (k, n = 0) => s.colours[n % nc].map((v, i) => Math.round(v + (blue[i] - v) * k)), wide = (q) => (nc > 1 ? 1.6 : 1) * (1.5 + 10 * ss(.02, .55, q));
        const grown = (q) => (s.out ? ss(1 - q - .08, 1 - q, age - 1) : ss(q - .08, q, age)), fade = (q) => Math.min(1.6, life) * grown(q) * ss(0, .05, q) * (1 - ss(s.touch * .98, 1, q)), soft = nc > 1 ? .33 : .75;
        const mark = at(s.touch + (1 - s.touch) * .25), pulse = (.8 + .2 * Math.sin(t * 1.6 + s.length)) * Math.min(2, life) * grown(s.touch);
        glow(P[mark], P[mark + 1], s.wide * .62, [[0, s.colours[0], .2 * pulse], [.4, s.colours[nc - 1], .07 * pulse], [1, s.colours[0], 0]]);
        if (!s.out) s.colours.forEach((c, i) => glow(s.x, s.y + (i - (nc - 1) / 2) * 8, 11, [[0, [255, 255, 255], .9 * Math.min(1, life)], [.25, c, .75 * Math.min(1, life)], [1, c, 0]]));
        // soft light, then fine lines that twist round one another
        for (const [w, a] of [[22, .02], [12, .035], [5, .06]]) for (let i = 0; i < 40; i++) { const q = i / 40, p = at(q), e = at(q + 1 / 40); g.strokeStyle = `rgba(${tint(ss(.3, .95, q) * soft, i)},${a * fade(q + .01)})`; g.lineWidth = w * (.35 + .65 * ss(0, .5, q)); g.beginPath(); g.moveTo(P[p], P[p + 1]); g.lineTo(P[e], P[e + 1]); g.stroke(); }
        const lines = many ? 2 : nc > 1 ? 6 : 4, cuts = many ? 44 : 80;
        for (let f = 0; f < lines; f++) { let px, py; for (let i = 0; i <= cuts; i++) { const q = i / cuts, p = at(q), off = wide(q) * .85 * Math.sin(q * 8.5 + f * 6.283 / lines - t * .9), x = P[p] + P[p + 2] * off, y = P[p + 1] + P[p + 3] * off; if (i) { g.strokeStyle = `rgba(${tint(ss(.3, .95, q) * soft, f)},${(nc > 1 ? .5 : .34) * fade(q)})`; g.lineWidth = nc > 1 ? 1.1 : .9; g.beginPath(); g.moveTo(px, py); g.lineTo(x, y); g.stroke(); } px = x; py = y; } }
        for (let i = 0; i < s.dots.length; i += many ? 3 : 1) { const d = s.dots[i], q = (d.s + t * .055 * d.v) % 1, k = s.out ? 1 - q : q, a = fade(k) * d.b; if (a < .03) continue; const p = at(k), off = wide(k) * d.o * (1 + .35 * Math.sin(k * 7 + d.w + t)); g.fillStyle = `rgba(${tint(ss(.35, .95, k) * soft, d.i)},${a * .8})`; g.fillRect(P[p] + P[p + 2] * off - d.z, P[p + 1] + P[p + 3] * off - d.z, d.z * 1.8, d.z * 1.8); }
        for (const d of s.sparks) { const q = (d.s + t * .16) % 1, c = s.colours[d.i % nc]; for (let i = 0; i < 14; i++) { const u = q - i * .006; if (u < 0) break; const k = s.out ? 1 - u : u, p = at(k), off = wide(k) * d.o, a = fade(k) * (1 - i / 14) ** 2, x = P[p] + P[p + 2] * off, y = P[p + 1] + P[p + 3] * off; if (a < .03) continue;
          if (!i) glow(x, y, 9, [[0, [255, 255, 255], a * .9], [.18, c, a * .7], [1, c, 0]]); else { g.fillStyle = `rgba(${c.map((v) => Math.min(255, v + 30))},${a * .75})`; g.beginPath(); g.arc(x, y, 1.7 * (1 - i / 16), 0, 7); g.fill(); } } }
      }
    }
    return {set, get size() { return list.size; }, stop() { cancelAnimationFrame(frame); }};
  }

  // ---- the page. ``q``: what it uses of jarvis.js.
  const ALWAYS = ["xai", "google", "openai", "anthropic", "deepseek", "moonshotai"], KEY = "quadrahelm.live.asked";
  const KIND_CLASS = {QA: "qa", "QA fix": "fix", Build: "build", "Red team": "red", Mission: "build", Review: "qa", "Final check": "qa"};
  const asked = (v) => { try { if (v === undefined) return JSON.parse(sessionStorage.getItem(KEY) || "null"); if (v) sessionStorage.setItem(KEY, JSON.stringify(v)); else sessionStorage.removeItem(KEY); } catch (_) { /* no storage: it is only left unmarked */ } return v || null; };
  function page(q) {
    const {h} = q, known = (o = {}) => read(q.state(), {now: q.now(), read: q.heard(), project: q.project(), vendorOf: q.vendorOf, qaEnd: q.qaEnd, stepOf: q.stepOf, ago: recently, asked: asked(), ...o});
    const recently = (ts) => { const s = q.now() - ts; return !(s < 1e9) ? "a while ago" : s < 60 ? "just now" : q.since(ts, q.now()); };
    const took = (since) => { const s = Math.max(0, Math.floor(q.now() - since)); return !since ? "" : s < 60 ? `${s} s` : s < 600 ? `${Math.floor(s / 60)} min ${s % 60} s` : s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`; };
    const timer = (ts) => h("time", {dataset: {since: ts || ""}}), fill = (box) => box.querySelectorAll("time[data-since]").forEach((e) => { const s = took(Number(e.dataset.since)); if (e.textContent !== s) e.textContent = s; });
    const rgb = (v) => { const e = h("i"); e.style.color = q.colour(v); document.body.append(e); const c = getComputedStyle(e).color.match(/[\d.]+/g).slice(0, 3).map(Number); e.remove(); return c; };
    const logo = (v) => (v && q.logo[v] ? h("img", {class: "lv-logo", src: q.logo[v], alt: ""}) : h("span", {class: "lv-logo none", "aria-hidden": "true"})), name = (v) => (v ? q.vendorName(v) : "AI not named");
    const kind = (j) => h("span", {class: "lv-kind " + (KIND_CLASS[j.kind] || ""), text: j.kind}), working = (j) => j.team.filter((m) => !m.over), jobHref = (j) => q.link("live") + "/" + encodeURIComponent(j.id);
    const mark = (p) => { const s = h("span", {class: "p", "aria-hidden": "true"}); if (/^ledger.?s ?lab$/i.test(p)) { const svg = document.querySelector(".tb .ll-logo").cloneNode(true); svg.setAttribute("viewBox", "0 0 36 36"); svg.setAttribute("class", "lv-mark"); svg.removeAttribute("role"); svg.removeAttribute("aria-label"); s.append(svg); } else s.textContent = (p.match(/[a-z0-9]/i) || ["·"])[0].toUpperCase(); return s; };
    const colour = (el, j) => { const seen = [...new Set(j.team.map((m) => m.vendor))].map((v) => (v ? q.colour(v) : "#6FD3FF")); el.style.setProperty("--vc", seen[0] || "#6FD3FF"); el.style.setProperty("--edge", seen.length > 1 ? `linear-gradient(${seen.join(",")})` : seen[0] || "#6FD3FF"); return el; };
    const stepsBar = (j) => (!j.of ? null : h("span", {class: "lv-steps", role: "img", "aria-label": `Step ${Math.min(j.at + 1, 5)} of 5: ${q.stepNames[Math.min(j.at, 4)]}`}, Array.from({length: j.of}, (_, i) => h("i", {class: i < j.at ? "d" : i === j.at ? "n" : ""}))));
    function card(j) {
      const one = j.team[0], shared = j.team.length > 1;
      return colour(h("a", {class: "lv-job" + (j.mine ? " mine" : ""), href: jobHref(j), dataset: {j: j.id}}, h("div", {class: "top"}, h("b", {text: j.title}), timer(j.since)),
        shared ? h("div", {class: "team"}, j.team.slice(0, 5).map((m) => h("div", {class: m.over ? "over" : ""}, logo(m.vendor), h("strong", {text: name(m.vendor)}), h("span", {text: m.over ? [m.part, m.end].filter(Boolean).join(", ") : m.part}))), j.team.length > 5 ? h("div", {class: "over", text: `and ${j.team.length - 5} more`}) : null) : null,
        h("div", {class: "who"}, kind(j), shared ? h("span", {text: `${working(j).length} ${working(j).length === 1 ? "agent" : "agents"} on it now`}) : [one && one.vendor ? logo(one.vendor) : null, h("span", {text: one && one.vendor ? `${name(one.vendor)} · ${j.doing.replace(/^./, (c) => c.toLowerCase())}` : j.doing})], stepsBar(j))), j);
    }
    const row = (x, right, tone) => h(x.href ? "a" : "div", {class: "lv-row" + (x.mine ? " mine" : ""), href: x.href}, x.vendor ? logo(x.vendor) : null, h("span", {text: x.title}), h("strong", {class: tone || "", text: right}));
    const clock = (ts) => new Date(ts * 1000).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit", second: "2-digit"});
    const counted = (m) => (m.jobs.length === 1 ? "job now" : "jobs now") + (m.some ? " in connected projects" : "");
    function listed(m) {
      const last = m.finished[0];
      return [m.notes.map((n) => h("p", {class: "lv-note", text: n})), h("p", {class: "lv-big"}, h("b", {text: m.jobs.length || m.sure ? String(m.jobs.length) : "?"}), counted(m)),
        m.projects.map((p) => { const mine = m.jobs.filter((j) => j.project === p), gone = m.lost.filter((j) => j.project === p);
          return h("section", {class: "lv-pg" + (mine.length || gone.length ? "" : " off")}, h("header", {}, mark(p), h("h2", {text: p}), mine.some((j) => j.mine) ? h("em", {text: "You just asked for this"}) : null, h("small", {text: mine.length ? q.plural(mine.length, "job") : gone.length ? "Lost touch" : "Quiet"})), mine.map(card),
            gone.map((j) => h("a", {class: "lv-job gone", href: j.href || q.link("runs")}, h("div", {class: "top"}, h("b", {text: j.title}), h("time", {text: "Lost touch"})), h("div", {class: "who"}, kind(j), h("span", {text: `Last heard ${recently(j.heard)}. It may have stopped.`}))))); }),
        m.shut.map((p) => h("section", {class: "lv-pg off"}, h("header", {}, mark(p), h("h2", {text: p}), h("small", {text: "Not connected, so not read"})))),
        !m.jobs.length ? h("p", {class: "lv-none", text: !m.sure ? "No running job could be seen." : `Nothing is running${m.some ? " in the connected projects" : ""}` + (last ? `. The last job ${m.short.length ? "seen to finish was" : "finished"} ${recently(last.at)}.` : m.short.length ? "." : ", and nothing finished recently.")}) : null,
        m.waiting.length ? [h("h3", {}, "Waiting to start"), m.waiting.slice(0, 3).map((w) => row(w, w.why)), m.waiting.length > 3 ? h("a", {class: "lv-more", href: q.link("runs"), text: `and ${m.waiting.length - 3} more`}) : null] : null,
        m.finished.length || m.short.length ? [h("h3", {}, "Just finished", h("a", {href: q.link("replay"), text: "History"})), m.finished.slice(0, m.jobs.length ? 3 : 6).map((f) => row(f, f.end, f.tone)), m.short.length ? h("p", {class: "lv-none", text: `Some of ${m.short.join(" and ")}’s finished jobs couldn’t be read, so this list may be short.`}) : null] : null];
    }
    function opened(m, j) {
      const shared = j.team.length > 1, did = story(q.state(), j, q), about = shared ? "Each agent has its own part. Quadrahelm puts the results together at the end." : !j.team.length || !j.team[0].vendor ? "Which AI is on it hasn’t been reported." : "";
      return [h("a", {class: "lv-back", href: q.link("live"), text: "‹ All jobs"}), h("div", {class: "top"}, kind(j), timer(j.since)), h("h2", {text: j.source === "task" ? j.title : `${j.project}, ${j.title.toLowerCase()}`}), h("p", {text: [j.doing + ".", about].filter(Boolean).join(" ")}), stepsBar(j),
        h("h3", {}, "Who is on it"), j.team.length ? j.team.map((t) => { const e = h("div", {class: "lv-mem" + (t.over ? " over" : ""), dataset: {a: memberKey(t)}}, logo(t.vendor), h("span", {}, h("strong", {text: name(t.vendor)}), h("small", {text: [t.over ? t.end.replace(/^./, (c) => c.toUpperCase()) : t.what, t.part].filter(Boolean).join(" · ")})), t.over ? null : timer(t.since)); if (t.vendor) e.style.setProperty("--vc", q.colour(t.vendor)); return e; }) : h("p", {text: "No AI is on it yet, or none was named."}),
        j.joins ? h("div", {class: "lv-mem off"}, h("span", {class: "lv-logo none"}), h("span", {}, h("strong", {text: "Putting it together"}), h("small", {text: "Starts when every part is done"}))) : null,
        h("h3", {}, "What it did"), did.length ? h("ol", {class: "lv-log"}, did.map((e) => h("li", {}, h("time", {text: clock(e.at)}), e.text))) : h("p", {text: "No steps have been reported yet."}),
        h("p", {class: "lv-go"}, j.github ? h("a", {href: j.github, target: "_blank", rel: "noopener noreferrer", text: "Open on GitHub ↗"}) : null, j.href ? h("a", {href: j.href, text: j.source === "task" ? "Open the task" : "Full record"}) : null)];
    }
    const memberKey = (t) => `${t.vendor || ""}|${t.lane || ""}`;
    // The one running job that words such as "what's happening with Caliber?" mean, or null.
    function about(text) {
      const t = ` ${String(text).toLowerCase().replace(/[’']/g, "").replace(/[^a-z0-9]+/g, " ")} `; if (!q.state() || !/ (?:happening|going on|doing|working|progress|getting on|show|open|look) /.test(t)) return null;
      const is = (x) => x && t.includes(` ${String(x).toLowerCase().replace(/[’']/g, "").replace(/[^a-z0-9]+/g, " ").trim()} `), {jobs} = known(), hit = jobs.filter((j) => is(j.number)), at = hit.length ? hit : jobs.filter((j) => is(j.project));
      return at.length === 1 ? jobHref(at[0]) : null;
    }
    return {title: "Live", nav: "more", now: () => (q.state() ? known() : {jobs: [], agents: 0, sure: false}), about, mount(root, r) {
      const space = document.getElementById("space"), side = h("div", {class: "lv-side", role: "region", "aria-label": "What is happening now", tabindex: "-1"}), stage = h("div", {class: "lv-stage"}), nodes = h("div", {class: "lv-nodes"}), number = h("div", {class: "lv-num"});
      space.classList.add("live"); root.classList.add("lv"); root.append(side, stage); stage.append(nodes, number);
      const threads = Threads(stage), wanted = r.parts[1] ? r.parts[1] : "", faces = new Map(); let gone = false, model = null, focus = null;
      function draw() {
        if (gone) return; const sub = document.getElementById("page-sub");
        if (!q.state()) { q.redraw(side, [h("p", {class: "lv-note", text: q.error() ? "Quadrahelm can’t reach its server, so what is running is unknown. " + q.error().message : "Loading what is happening…"})]); return; }
        model = known(); focus = wanted ? model.jobs.find((j) => j.id === wanted) : null;
        sub.textContent = `Updated ${recently(q.now() - q.heard())}`; space.classList.toggle("old", model.old); side.classList.toggle("one", !!wanted);
        q.redraw(side, wanted && !focus ? [h("a", {class: "lv-back", href: q.link("live"), text: "‹ All jobs"}), h("h2", {text: "This job isn’t running now"}), h("p", {text: "It has finished, or it stopped reporting. What it did is in History, and QA’s results are in QA reviews."}), h("p", {class: "lv-go"}, h("a", {href: q.link("replay"), text: "History"}), h("a", {href: q.link("qa"), text: "QA reviews"}))] : (focus ? opened(model, focus) : listed(model)).flat(3));
        fill(side); place();
      }
      // The AIs that are working come first, in the order of the jobs, so that threads cross as little as they can.
      function place() {
        if (gone || !model || stage.clientWidth < 10) { if (!gone) threads.set([], {R: 1}); return; }
        const jobs = model.jobs, busy = [...new Set(jobs.flatMap((j) => working(j).map((m) => m.vendor)).filter(Boolean))], ais = [...busy, ...ALWAYS.filter((v) => !busy.includes(v))].slice(0, Math.max(6, busy.length));
        const W = stage.clientWidth, H = stage.clientHeight, at = places(W, H, ais.length), o = space.getBoundingClientRect(), b = stage.getBoundingClientRect(), s = side.getBoundingClientRect(), want = [], load = {};
        for (const [k, v] of [["lx", b.left - o.left + at.cx], ["ly", b.top - o.top + at.cy], ["ls", at.R * 2.5]]) space.style.setProperty("--" + k, v + "px");
        stage.classList.toggle("tight", W < TIGHT);
        const shown = focus ? [focus] : wanted ? [] : jobs; let lane = 0;
        const heightOf = (el) => { const e = el && el.getBoundingClientRect(); return !e ? null : Math.max(s.top + 12, Math.min(s.bottom - 12, e.top + e.height / 2)) - b.top; }, seen = (el) => { const e = el.getBoundingClientRect(); return e.bottom > s.top + 4 && e.top < s.bottom - 4; };
        for (const j of shown) {
          const el = focus ? null : side.querySelector(`[data-j="${CSS.escape(j.id)}"]`), crew = working(j); if (!focus && (!el || !seen(el))) continue;
          const y = heightOf(el), over = (yy) => yy < at.cy, sources = focus ? crew.map((m) => [side.querySelector(`[data-a="${CSS.escape(memberKey(m))}"]`), m]).filter(([e]) => e && seen(e)).map(([e, m]) => [heightOf(e), [m.vendor], memberKey(m)]) : [[y, crew.length ? [...new Set(crew.map((m) => m.vendor))] : [null], ""]];
          for (const [yy, who, key] of sources) want.push({key: `in:${j.id}:${key}`, x: s.right - b.left - 4, y: yy, lane: lane++ % 3, over: over(yy), out: false, colours: who.map((v) => (v ? rgb(v) : [111, 211, 255]))});
          for (const v of new Set(crew.map((m) => m.vendor).filter(Boolean))) { const i = ais.indexOf(v), n = load[v] = (load[v] ?? -1) + 1, from = focus ? sources.find((x) => x[1][0] === v) : sources[0]; if (i < 0 || !from) continue; want.push({key: `out:${j.id}:${v}`, x: at.ais[i][0] - (W < TIGHT ? 29 : 38), y: at.ais[i][1] + n * 7, lane: (n + lane) % 3, over: over(from[0]), out: true, colours: [rgb(v)]}); }
        }
        const label = (v) => shown.flatMap((j) => working(j).filter((m) => m.vendor === v).map((m) => `${m.what} ${j.number || j.title.toLowerCase()}`));
        for (const [v, el] of faces) if (!ais.includes(v)) { el.remove(); faces.delete(v); }
        ais.forEach((v, i) => { let el = faces.get(v); if (!el) { el = h("div", {class: "lv-a"}, h("span", {class: "p"}, h("u"), q.logo[v] ? h("img", {src: q.logo[v], alt: ""}) : h("b", {text: name(v)[0]})), h("span", {class: "t"})); el.style.setProperty("--vc", q.colour(v)); faces.set(v, el); nodes.append(el); }
          const says = [...new Set(label(v))], text = [name(v), ...says.slice(0, 3), ...(says.length > 3 ? [`and ${says.length - 3} more`] : [])], t = el.lastChild; el.style.left = at.ais[i][0] + "px"; el.style.top = at.ais[i][1] + "px"; el.classList.toggle("on", says.length > 0); el.classList.toggle("dim", !!wanted && !says.length);
          if (t.dataset.says !== text.join("|")) { t.dataset.says = text.join("|"); t.replaceChildren(h("b", {text: text[0]}), ...text.slice(1).map((x) => h("small", {text: x}))); } });
        number.style.left = at.cx + "px"; number.style.top = at.cy + "px";
        const crew = focus ? working(focus) : [], unnamed = crew.filter((m) => !m.vendor).length, big = focus ? (crew.length > unnamed ? String(crew.length) : "?") : !jobs.length && !model.sure ? "?" : String(jobs.length), under = focus ? (big === "?" ? "AI not reported" : big === "1" ? "agent on this job" : "agents on this job") : big === "?" ? "not known" : counted(model);
        q.redraw(number, wanted && !focus ? [] : [h("b", {text: big}), h("span", {text: under}), focus ? (unnamed && big !== "?" ? h("em", {text: `${unnamed} not named`}) : null) : !model.agents ? null : h("em", {text: `${model.unnamed ? "at least " : ""}${q.plural(model.agents, "agent")} working`})]);
        stage.dataset.threads = model.old ? "" : want.map((x) => x.key).join(" "); threads.set(model.old ? [] : want, at);
      }
      const tick = setInterval(draw, 1000), ask = setInterval(() => { if (!document.hidden) q.refresh(); }, 10000), see = new ResizeObserver(() => requestAnimationFrame(place)); see.observe(stage);
      side.addEventListener("scroll", () => requestAnimationFrame(place), {passive: true}); q.refresh();
      return {update: draw, jobs: () => (model ? model.jobs : []), leave() { gone = true; clearInterval(tick); clearInterval(ask); see.disconnect(); threads.stop(); space.classList.remove("live", "old"); }};
    }};
  }
  window.QuadrahelmLive = {page, read, asked};
})();
