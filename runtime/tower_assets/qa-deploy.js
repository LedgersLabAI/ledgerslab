// Agents → QA: connect GitHub, choose repositories, set limits, deploy; then watch, pause,
// change or remove (docs/qa-deploy.md). The server checks everything again: this page only asks.
(() => {
  "use strict";
  window.QuadrahelmQaDeploy = ({h, api, panel, badge, link, go, plural, ago, cgBox, stateBox, refresh, qaState, state, sync: mine}) => {
    const STEPS = ["Connect GitHub", "Choose repositories", "Set limits", "Deploy"];
    const at = (step) => "#/agents/qa" + (step ? "?step=" + step : "");
    const money = (v) => "$" + Number(v).toFixed(2);
    const button = (text, fn, cls = "btn") => h("button", {type: "button", class: cls, text, on: {click: fn}});
    const list = (names) => names.length < 2 ? names.join("") : names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
    const key = (repo) => repo.toLowerCase();
    // What has been chosen so far. Kept while the page is open, so Back loses nothing.
    let draft = null, told = "";
    // A customer sees only their own: what is running comes from their own list, and GitHub is asked as them (``sync``, from team-qa.js).
    let customer = false, own = null;
    const live = () => customer ? own : state();
    const latest = () => customer ? read("/live").then((v) => { own = v; }, () => { own = {qa_progress: {status: "unavailable"}}; }) : Promise.resolve(refresh());
    const sync = mine || (() => api("/api/jarvis/missions/sync", {}));
    const fresh = () => ({repos: new Map(), mode: "review", perPr: null, weekly: null, test: null, setup: "", only: ""});

    async function read(path) { return api("/api/jarvis/qa/deployments" + path, undefined, {soft: true}); }

    // ---- small pieces
    const steps = (now) => h("ol", {class: "qd-steps", "aria-label": "Steps"}, STEPS.map((name, i) => h("li", {class: i + 1 < now ? "done" : i + 1 === now ? "now" : "", "aria-current": i + 1 === now ? "step" : null},
      h("i", {"aria-hidden": "true", text: i + 1 < now ? "✓" : String(i + 1)}), h("b", {text: name}))));
    const row = (label, value, end) => h("div", {class: "qd-row"}, h("span", {class: "muted", text: label}), value instanceof Node ? value : h("b", {text: value}), end || h("span"));
    const change = (step) => h("a", {href: at(step), text: "Change"});
    const foot = (n, note, ...buttons) => h("div", {class: "qd-foot"}, h("span", {class: "muted", text: `Step ${n} of 4` + (note ? " · " + note : "")}), h("div", {class: "btn-row"}, buttons));
    function may() {
      const line = (ok, text) => h("li", {class: ok ? "yes" : "no"}, h("span", {"aria-hidden": "true", text: ok ? "✓" : "✕"}), h("span", {text: (ok ? "" : "Never: ") + text}));
      return panel("What QA may do", {}, h("ul", {class: "qd-may"}, line(true, "Read the repositories you choose"), line(true, "Comment on pull requests"), customer ? null : line(true, "Push a fix to a pull request, only if you allow it"),
        customer ? line(false, "push to your repositories") : null, line(false, "merge anything"), line(false, "change settings or secrets")));
    }
    const trouble = (err, again) => stateBox(err.status === 401 ? "Sign in to use QA." : err.message, "err", err.status === 401 ? null : button("Try again", again));
    function notReady(s) {
      if (customer) return panel("QA isn’t available just now", {cls: "qd-gold"}, h("p", {text: "You can connect GitHub and choose repositories. Please come back later to deploy."}));
      return panel("This host isn’t ready to deploy QA yet", {cls: "qd-gold"}, h("p", {text: "You can connect GitHub and look around, but Deploy can’t reach QA until these settings are on this host:"}),
        h("ul", {class: "qd-plain"}, s.missing.map((m) => h("li", {}, h("code", {text: m.name}), ": " + m.what))));
    }

    // ---- step 1: connect
    function connect(root, s, alive) {
      const box = h("div"), next = button("Next: choose repositories", () => go(at(2))), say = h("p", {class: "muted", role: "status"});
      root.append(steps(1), h("div", {class: "qd-cols"}, box, may()), say, foot(1, "", next));
      let busy = false;
      async function load() {
        if (busy) return;
        busy = true; say.textContent = "Asking GitHub…";
        let d = null, err = null;
        try { try { await sync(); } catch (e) { if (customer && e.status === 409) throw e; /* otherwise the read below says what is wrong */ } d = await api("/api/jarvis/github/repositories", undefined, {soft: true}); }
        catch (e) { err = e; }
        busy = false;
        if (!alive()) return;
        say.textContent = "";
        const on = d ? d.installations || [] : [];
        next.disabled = !on.some((i) => i.repositories.length); next.className = "btn" + (next.disabled ? "" : " primary");
        if (err && customer && err.status === 409) { box.replaceChildren(panel("Connect GitHub", {cls: "qd-gold"}, h("p", {text: err.message}), h("a", {class: "btn primary", href: "/auth/github/link", text: "Connect GitHub"}))); return; }
        if (err) { box.replaceChildren(trouble(err, load)); return; }
        const open = d.install_url ? h("a", {class: "btn " + (on.length ? "" : "primary"), href: d.install_url, target: "_blank", rel: "noopener", text: on.length ? "Connect another account ↗" : "Connect GitHub ↗"}) : null;
        if (on.length) box.replaceChildren(panel("GitHub is connected ✓", {cls: "qd-good"}, on.map((i) => h("div", {},
          row("Account", i.account), row("QA can see", plural(i.repositories.length, "repository", "repositories"), i.manage_url ? h("a", {href: i.manage_url, target: "_blank", rel: "noopener", text: "Change on GitHub ↗"}) : null))),
          h("div", {class: "btn-row"}, open, button("Check again", load))));
        else if (customer && (d.app !== "configured" || !open)) box.replaceChildren(notReady());
        else if (d.app !== "configured") box.replaceChildren(panel("The Quadrahelm app isn’t on this host yet", {cls: "qd-gold"}, h("p", {text: "GitHub connects through the Quadrahelm app. This host needs its settings first: LEDGERSLAB_APP_ID, LEDGERSLAB_APP_PRIVATE_KEY and LEDGERSLAB_APP_SLUG."})));
        else box.replaceChildren(panel("Connect your GitHub", {}, h("p", {text: "GitHub opens in a new tab. Pick the account and the repositories QA may see, then come back here. This page notices by itself."}),
          open ? null : h("p", {class: "muted", text: "This host doesn’t know the app’s GitHub page: set LEDGERSLAB_APP_SLUG, or install the app from GitHub."}), h("div", {class: "btn-row"}, open, button("I’ve connected it", load))));
      }
      load();
      const back = () => { if (!document.hidden) load(); };
      document.addEventListener("visibilitychange", back);
      return () => document.removeEventListener("visibilitychange", back);
    }

    // ---- step 2: choose
    function choose(root, s, alive, wanted) {
      const box = h("div", {class: "qd-list"}), count = h("span", {class: "muted", role: "status"}), say = h("p", {class: "muted", role: "status"});
      const find = h("input", {type: "search", class: "search", placeholder: "Find a repository", "aria-label": "Find a repository", on: {input: () => draw()}});
      const next = button("Next", () => go(at(3)), "btn primary");
      root.append(steps(2), panel("Which repositories should QA check?", {}, count, find, box, h("a", {class: "qd-more", href: at(1), text: "Connect another GitHub account ›"})), say, foot(2, "", h("a", {class: "btn", href: at(1), text: "Back"}), next));
      let all = null;
      const live = new Map(s.deployments.map((d) => [key(d.repository), d]));
      const usable = () => [...draft.repos.values()].filter((r) => r.about && !blocked(r));
      const blocked = (r) => r.about && r.about.lacks.review.length > 0;
      function tally() {
        const waiting = [...draft.repos.values()].some((r) => !r.about && !r.error), n = usable().length;
        count.textContent = draft.repos.size ? `${draft.repos.size} chosen` : "Choose one or more";
        next.disabled = waiting || !n || n !== draft.repos.size;
        say.textContent = draft.repos.size > s.most.repositories ? `QA can be deployed to at most ${s.most.repositories} repositories.` : !waiting && n !== draft.repos.size ? "Untick, or fix, the repositories that aren’t ready." : "";
        if (draft.repos.size > s.most.repositories) next.disabled = true;
      }
      async function look(r) {
        r.error = null; r.about = null; draw();
        try {
          const a = await read(`/repository?installation=${r.installation}&repository=${encodeURIComponent(r.repository)}`);
          const was = live.get(key(r.repository));
          r.about = a; r.base = was ? was.base : a.base; r.check = was ? was.check : a.checks.length ? a.checks[0].name : ""; r.app = was ? was.check_app : a.checks.length ? a.checks[0].app : "github-actions";
        } catch (err) { r.error = err.message; }
        if (alive()) draw();
      }
      function details(r) {
        if (r.error) return h("div", {class: "qd-detail"}, h("span", {text: "GitHub couldn’t be read: " + r.error}), button("Try again", () => look(r)));
        if (!r.about) return h("div", {class: "qd-detail muted", text: "Looking at it on GitHub…"});
        const a = r.about, branches = [...new Set([r.base, ...a.branches])], checks = a.checks.some((c) => c.name === r.check) || !r.check ? a.checks : [{name: r.check, app: r.app}, ...a.checks];
        if (blocked(r)) return h("div", {class: "qd-detail"}, h("span", {text: `QA needs more access on GitHub: ${list(a.lacks.review)}.`}), r.manage ? h("a", {class: "btn", href: r.manage, target: "_blank", rel: "noopener", text: "Allow it on GitHub ↗"}) : null, button("Check again", () => look(r)));
        const into = h("select", {on: {change: (e) => { r.base = e.target.value; draw(); }}}, branches.map((b) => h("option", {value: b, text: b}))); into.value = r.base;
        const wait = h("select", {on: {change: (e) => { const c = checks[Number(e.target.value)]; r.check = c ? c.name : ""; r.app = c ? c.app : "github-actions"; draw(); }}}, checks.map((c, i) => h("option", {value: String(i), text: c.name})), h("option", {value: "-1", text: "Nothing: review without tests"}));
        wait.value = String(checks.findIndex((c) => c.name === r.check && c.app === r.app));
        const ready = a.pulls.filter((p) => p.base === r.base).length;
        return h("div", {class: "qd-detail"}, h("label", {}, h("span", {text: "Pull requests into"}), into), h("label", {}, h("span", {text: "Wait for these tests"}), wait),
          h("p", {class: "muted", text: `${ready || "No"}${a.more ? "+" : ""} open pull request${ready === 1 ? "" : "s"} to check.` + (a.skipped ? ` Drafts and pull requests from forks are left out (${a.skipped}).` : "") + (r.check ? "" : " No test check chosen: QA reads the change, but won’t know whether any tests passed.")}));
      }
      function draw() {
        if (!all) return;
        // Redrawing replaces the box that was just ticked, so the keyboard stays where it was.
        const held = box.contains(document.activeElement) ? document.activeElement.getAttribute("aria-label") : null;
        const q = find.value.trim().toLowerCase(), shown = all.filter((r) => !q || key(r.repository).includes(q));
        box.replaceChildren(...shown.map((r) => {
          const id = key(r.repository), mine = draft.repos.get(id), was = live.get(id);
          const [input, label] = cgBox(!!mine, "Check " + r.repository);
          input.disabled = !!r.own;
          input.addEventListener("change", () => { if (input.checked) { const made = {...r}; draft.repos.set(id, made); look(made); } else { draft.repos.delete(id); draw(); } });
          const tag = r.own ? badge("Already reviewed", "good") : mine && mine.about && !mine.error ? (blocked(mine) ? badge("Needs access", "warn") : mine.check ? badge("Ready", "good") : badge("No test check", "warn")) : was ? badge(was.state === "on" ? "Deployed" : "Paused", was.state === "on" ? "good" : "warn") : null;
          return h("div", {class: "qd-repo"}, label, h("div", {}, h("b", {text: r.repository}), h("small", {class: "muted", text: r.own ? "QA already reviews Quadrahelm itself" : [r.private == null ? null : r.private ? "Private" : "Public", r.language].filter(Boolean).join(" · ") || "Connected on GitHub"})), tag, mine ? details(mine) : null);
        }), ...(shown.length ? [] : [h("p", {class: "muted", text: all.length ? "No repository matches." : "GitHub shares no repository with QA yet."})]));
        if (held) { const again = [...box.querySelectorAll("[aria-label]")].find((x) => x.getAttribute("aria-label") === held); if (again) again.focus(); }
        tally();
      }
      async function load() {
        box.replaceChildren(h("p", {class: "muted", text: "Reading your repositories…"})); next.disabled = true;
        try {
          const d = await api("/api/jarvis/github/repositories", undefined, {soft: true});
          if (!alive()) return;
          all = (d.installations || []).flatMap((i) => i.repositories.map((r) => ({repository: r.repository, installation: i.installation, private: r.private, language: r.language, manage: i.manage_url, own: /^(aj78607860|ledgerslabai)\/ledgerslab$/i.test(r.repository)})));
          // Asked for by name in the conversation: it arrives already ticked.
          const named = wanted && !draft.repos.has(key(wanted)) ? all.find((x) => key(x.repository) === key(wanted) && !x.own) : null;
          if (named) draft.repos.set(key(named.repository), {...named});
          wanted = null;                                  // once: unticked, it stays unticked when the list is read again
          for (const r of draft.repos.values()) { const found = all.find((x) => key(x.repository) === key(r.repository)); if (found) { r.manage = found.manage; if (!r.about) look(r); } else draft.repos.delete(key(r.repository)); }
          draw();
        } catch (err) { if (alive()) box.replaceChildren(trouble(err, load)); }
      }
      load();
    }

    // ---- step 3: limits
    function limits(root, s) {
      const repos = [...draft.repos.values()], say = h("p", {class: "qd-bad", role: "alert"});
      if (draft.perPr == null) { draft.perPr = s.defaults.per_pr_usd; draft.weekly = s.defaults.weekly_usd; }
      if (draft.test == null) draft.test = s.defaults.test_command;
      const noPush = customer ? repos : repos.filter((r) => r.about.lacks.fix.length);
      const radio = (group, value, on, title, sub, pick, off) => { const i = h("input", {type: "radio", name: group, value, checked: on, disabled: !!off, on: {change: pick}}); return h("label", {class: "qd-pick" + (off ? " off" : "")}, i, h("span", {}, h("b", {text: title}), h("small", {class: "muted", text: sub}))); };
      const field = (label, value, set, attrs = {}) => h("label", {class: "qd-field"}, h("span", {text: label}), h("input", {value: String(value), ...attrs, on: {input: (e) => { set(e.target.value); say.textContent = ""; }}}));
      const fix = h("div", {class: "qd-fix", hidden: draft.mode !== "fix"}, h("p", {class: "muted", text: "QA runs your tests before it pushes a fix. For now it can fix Python projects only; it can review any language."}),
        field("Command that runs the tests", draft.test, (v) => { draft.test = v; }, {class: "mono", maxlength: "300"}), field("Command that installs what they need (optional)", draft.setup, (v) => { draft.setup = v; }, {class: "mono", maxlength: "300", placeholder: "pip install -r requirements.txt"}));
      const mode = (m) => () => { draft.mode = m; fix.hidden = m !== "fix"; };
      const pulls = repos.flatMap((r) => r.about.pulls.filter((p) => p.base === r.base).map((p) => ({...p, repo: r.repository})));
      const id = (p) => key(p.repo) + "#" + p.number;
      // The one that was being tried may be closed by now. That never turns into "every pull request" by itself.
      const listed = () => pulls.some((p) => id(p) === draft.only);
      const which = h("select", {"aria-label": "The pull request to try", on: {change: (e) => { draft.only = e.target.value; }}}, pulls.map((p) => h("option", {value: id(p), text: `${p.repo} #${p.number} ${p.title}`})));
      const tryBox = h("div", {class: "qd-fix", hidden: !listed()}, which);
      if (listed()) which.value = draft.only;
      if (draft.mode === "fix" && noPush.length) { draft.mode = "review"; fix.hidden = true; }
      const amount = (v, most) => { const n = Number(v); return String(v).trim() && Number.isFinite(n) && n > 0 && n <= most ? Math.round(n * 100) / 100 : null; };
      function next() {
        const one = amount(draft.perPr, s.most.per_pr_usd), week = amount(draft.weekly, s.most.weekly_usd);
        say.textContent = one == null ? `The limit for one pull request must be more than $0 and at most $${s.most.per_pr_usd}.` : week == null ? `The weekly limit must be more than $0 and at most $${s.most.weekly_usd}.`
          : one > week ? "The limit for one pull request can’t be above the weekly limit." : draft.only && !listed() ? "The pull request QA was trying isn’t open any more. Choose where it should start." : draft.mode === "fix" && !draft.test.trim() ? "Fixing needs the command that runs the tests." : "";
        if (say.textContent) return;
        draft.perPr = one; draft.weekly = week; go(at(4));
      }
      root.append(steps(3), h("div", {class: "qd-cols"},
        h("div", {class: "qd-stack"}, panel("What should it do?", {}, h("div", {role: "radiogroup", "aria-label": "What should it do?"},
            radio("qd-mode", "review", draft.mode === "review", "Review only", "Comments on what it finds and changes nothing", mode("review")),
            radio("qd-mode", "fix", draft.mode === "fix", "Review and fix", customer ? "Not available yet: QA only reviews for now" : noPush.length ? `Needs write access to code on ${list(noPush.map((r) => r.repository))}` : "Finds problems, fixes them, and has another AI check the fix", mode("fix"), noPush.length)), fix),
          panel("Where should it start?", {}, h("div", {role: "radiogroup", "aria-label": "Where should it start?"},
            radio("qd-when", "all", !draft.only, "Every pull request", "The open ones and each new one, once its tests have finished", () => { draft.only = ""; tryBox.hidden = true; }),
            radio("qd-when", "one", listed(), "Try one first", pulls.length ? "Just the one you pick. You can switch to every one afterwards." : "There is no open pull request to try it on", () => { draft.only = which.value; tryBox.hidden = false; }, !pulls.length)), tryBox)),
        h("div", {class: "qd-stack"}, panel("Most it can spend", {}, field("On each pull request ($)", draft.perPr, (v) => { draft.perPr = v; }, {inputmode: "decimal", class: "mono"}), field("On each repository in a week ($)", draft.weekly, (v) => { draft.weekly = v; }, {inputmode: "decimal", class: "mono"}),
            h("p", {class: "muted", text: "QA stops at whichever comes first. " + (customer ? "" : "All deployments together also stay within the weekly amount you set for deployed QA.")})),
          panel("Models", {}, customer ? null : row("Goes through", "Your LLM Layer"), h("p", {class: "muted", text: "The reviewer is never the AI that wrote the change."})))),
        say, foot(3, "", h("a", {class: "btn", href: at(2), text: "Back"}), button("Next", next, "btn primary")));
    }

    // ---- step 4: deploy
    function orders() {
      let repos = [...draft.repos.values()], only = null;
      if (draft.only) { const cut = draft.only.lastIndexOf("#"); only = Number(draft.only.slice(cut + 1)); repos = repos.filter((r) => key(r.repository) === draft.only.slice(0, cut)); }
      const fix = draft.mode === "fix";
      return repos.map((r) => ({repository: r.repository, installation: r.installation, mode: draft.mode, base: r.base, check: r.check, check_app: r.app, only,
        per_pr_usd: draft.perPr, weekly_usd: draft.weekly, test_command: fix ? draft.test.trim() : "", setup_command: fix ? draft.setup.trim() : ""}));
    }
    function confirm(root, s, alive) {
      const items = orders(), names = items.map((i) => i.repository), total = Math.round(items.reduce((a, i) => a + i.weekly_usd, 0) * 100) / 100;
      const waiting = items.reduce((a, i) => a + (i.only ? 1 : draft.repos.get(key(i.repository)).about.pulls.filter((p) => p.base === i.base).length), 0);
      const now = Math.min(waiting * draft.perPr, total), untested = items.filter((i) => !i.check).map((i) => i.repository);
      const say = h("p", {class: "qd-bad", role: "alert"}), linked = h("li", {class: "no"}, h("span", {"aria-hidden": "true", text: "…"}), h("span", {text: "Checking that GitHub is connected"}));
      const names_ = new Set(names.map(key)), kept = s.deployments.filter((d) => !names_.has(key(d.repository))), paused = kept.filter((d) => d.state === "paused").length, before = kept.reduce((a, d) => a + d.weekly_usd, 0);
      const press = button("Deploy QA", async () => {
        press.disabled = true; press.textContent = "Deploying…"; say.textContent = "";
        try {
          const res = await api("/api/jarvis/qa/deploy", {repositories: items, confirm_weekly_usd: total});
          told = res.failed.length ? `Deployed to ${list(res.sent)}. It wasn’t confirmed for ${list(res.failed.map((f) => f.repository))}: ${res.failed[0].error}.` : `QA is deployed to ${list(res.sent)}. It starts within a few minutes.`;
          draft = null; go(at(0));
        } catch (err) { if (!alive()) return; say.textContent = "Not deployed: " + err.message; press.disabled = false; press.textContent = "Deploy QA"; }
      }, "btn primary");
      press.disabled = true;
      const off = s.may_spend === false;
      if (off) say.textContent = "QA isn’t switched on for your account yet, so you can’t deploy it just now.";
      // Asked of GitHub now: the list alone is what was true at the last look.
      sync().then(() => api("/api/jarvis/github/repositories", undefined, {soft: true})).then((d) => {
        if (!alive()) return;
        const seen = new Set((d.installations || []).flatMap((i) => i.repositories.map((r) => key(r.repository)))), gone = names.filter((n) => !seen.has(key(n)));
        linked.replaceWith(check(!gone.length, gone.length ? `GitHub is no longer connected for ${list(gone)}` : "GitHub is connected"));
        press.disabled = !s.ready || off || gone.length > 0;
      }, (err) => { if (alive()) linked.replaceWith(check(false, "GitHub couldn’t be read: " + err.message)); });
      const check = (ok, text) => h("li", {class: ok ? "yes" : "no"}, h("span", {"aria-hidden": "true", text: ok ? "✓" : "!"}), h("span", {text}));
      root.append(steps(4), h("div", {class: "qd-cols"},
        panel("Check and deploy", {}, row("Repositories", list(names), change(2)), row("It will", draft.mode === "fix" ? "Review and fix" : "Review only", change(3)), row("Starts with", items[0].only ? `Only #${items[0].only}` : "Every pull request", change(3)),
          row("Limit", `${money(draft.perPr)} a pull request, ${money(draft.weekly)} a week${items.length > 1 ? " for each repository" : ""}`, change(3)), row("Merging", "Always you")),
        h("div", {class: "qd-stack"}, panel("Before it starts", {}, h("ul", {class: "qd-may"}, linked, check(s.ready, s.ready ? "Quadrahelm can send QA its orders" : "Quadrahelm can’t send QA its orders yet"),
            check(!untested.length, untested.length ? `No test check for ${list(untested)}: QA only reads the change` : "It waits for your tests to finish"))),
          s.ready ? panel(`Deploy QA to ${plural(items.length, "repository", "repositories")}?`, {cls: "qd-gold"}, h("p", {text: (waiting ? `It starts on ${plural(waiting, "open pull request")}, and can spend up to ${money(now)} on ${waiting === 1 ? "it" : "them"}. ` : "It waits for the next pull request. ") + `At most ${money(total)} a week.` + (kept.length ? ` With ${kept.length === 1 ? "the repository" : `the ${kept.length} repositories`} already deployed, at most ${money(total + before)} a week in all` + (paused ? `, counting ${paused} that ${paused === 1 ? "is" : "are"} paused now.` : ".") : "")}),
            h("div", {class: "btn-row"}, press, h("a", {class: "btn", href: at(3), text: "Not yet"})), say) : notReady(s))));
    }

    // ---- once it is deployed
    function deployed(root, s, alive, reload) {
      const on = s.deployments.filter((d) => d.state === "on"), names = new Set(s.deployments.map((d) => key(d.repository)));
      const lead = h("p", {class: "qd-lead", role: "status"}), sums = h("div", {class: "qd-sums"}), repos = h("div"), results = h("div"), say = h("p", {class: "qd-bad", role: "alert"});
      let board = null, boardError = null;
      let note = told; told = "";
      const lanes = () => { const p = (live() || {}).qa_progress || {}; return (p.runs || []).filter((r) => r.status === "running" && Date.now() / 1000 - r.received < 600).flatMap((r) => r.lanes.filter((l) => l.status === "running" && !l.part && names.has(key(l.repo))).map((l) => ({...l, run: r.run_id}))); };
      // Why the newest run couldn't start on this repository. A later run that could replaces it.
      const runsOf = (d) => (((live() || {}).qa_progress || {}).runs || []).filter((r) => /-qa-deployed$/.test(r.run_id) && r.received > d.issued_at).sort((a, b) => b.started - a.started);
      function refusal(d) {
        const last = runsOf(d)[0], start = key(d.repository) + ": ";
        const e = last && (((live() || {}).qa_events || {}).steps || []).find((x) => x.run_id === last.run_id && x.stage === "Can’t start" && x.reason && (key(x.reason).startsWith(start) || !/^[\w.-]+\/[\w.-]+: /.test(x.reason)));
        return e ? (key(e.reason).startsWith(start) ? e.reason.slice(start.length) : e.reason) : null;
      }
      const heard = (d) => { const p = (live() || {}).qa_progress || {}; return p.status !== "ok" || !p.receiving || runsOf(d).length > 0; };
      const pullsOf = (d) => { const v = board && board.projects.find((x) => x.project === key(d.repository)); return v && v.status === "connected" ? v.pulls.filter((p) => !d.only || p.number === d.only) : null; };
      const WAITING = ["not_reviewed", "outdated", "unfinished"], YOURS = ["passed", "advisory", "person"];
      async function act(button_, body, path = "/api/jarvis/qa/deployment") {
        button_.disabled = true; say.textContent = "";
        try { const res = await api(path, body); if (path.endsWith("run-now")) { told = "QA has been told to look now. It takes a minute or two to start."; } else if (res.failed && res.failed.length) throw new Error(res.failed[0].error + ". Try again."); if (alive()) reload(); }
        catch (err) { if (alive()) { say.textContent = err.message; button_.disabled = false; } }
      }
      const edit = (d, every) => () => { draft = fresh(); draft.repos.set(key(d.repository), {repository: d.repository, installation: d.installation}); draft.only = d.only && !every ? key(d.repository) + "#" + d.only : ""; draft.mode = d.mode; draft.perPr = d.per_pr_usd; draft.weekly = d.weekly_usd; draft.test = d.test_command || null; draft.setup = d.setup_command; go(at(2)); };
      const laneOf = (d) => lanes().filter((l) => key(l.repo) === key(d.repository)), stuck = (d) => d.state === "on" ? (d.problem ? d.problem.text : refusal(d)) : null;
      const isLate = (d) => d.state === "on" && !stuck(d) && !laneOf(d).length && !heard(d) && Date.now() / 1000 - d.issued_at > 900;
      function one(d) {
        const working = laneOf(d), pulls = pullsOf(d), why = stuck(d), late = isLate(d);
        const waits = pulls && pulls.filter((p) => !p.draft && WAITING.includes(p.state)).length;
        const full = d.state === "on" && !why ? (pulls || []).filter((p) => p.limit_usd != null && p.limit_usd >= d.per_pr_usd) : [];
        const toggle = button(d.state === "on" ? "Pause" : "Resume", () => act(toggle, {repository: d.repository, state: d.state === "on" ? "paused" : "on"}));
        const fixed = d.proved === false || d.yours === false;              // theirs to stop, not to change
        let armed = false;
        const remove = button("Remove", () => { if (!armed) { armed = true; remove.textContent = "Remove QA from it?"; setTimeout(() => { armed = false; remove.textContent = "Remove"; }, 6000); return; } act(remove, {repository: d.repository, state: "removed"}); }, "btn danger");
        const fixIt = !why ? null : d.problem && d.problem.code !== "github" ? h("a", {class: "btn primary", href: at(1), text: "Connect it again"}) : d.proved === false ? null : /weekly limit/.test(why) && d.yours === false ? null : /weekly limit/.test(why) ? button("Change the limit", edit(d), "btn primary") : again("Try again");
        for (const b of [toggle, remove]) b.setAttribute("aria-label", b.textContent + " QA on " + d.repository);
        return h("article", {class: "qd-dep"}, h("header", {}, h("div", {}, h("b", {text: d.repository}), h("small", {class: "muted", text: [d.mode === "fix" ? "Reviews and fixes" : "Reviews only", d.only ? `only #${d.only}` : `every pull request into ${d.base}`, `${money(d.per_pr_usd)} each, ${money(d.weekly_usd)} a week`].join(" · ")})),
            d.state === "paused" ? badge("Paused", "warn") : why || late ? badge("Needs you", "warn") : working.length ? badge("Running", "live") : badge("Watching", "good")),
          why ? h("p", {class: "qd-why"}, h("span", {text: why.charAt(0).toUpperCase() + why.slice(1)}), fixIt) : null,
          full.length ? h("p", {class: "qd-why"}, h("span", {text: `QA stopped on ${list(full.map((p) => "#" + p.number))}: the ${money(d.per_pr_usd)} limit for one pull request is used up.${d.yours === false ? "" : " Raise it and QA goes on."}`}), fixed ? null : button("Change the limit", edit(d), "btn primary")) : null,
          late ? h("p", {class: "qd-why"}, h("span", {text: "QA hasn’t started yet, though it was told to " + ago(d.issued_at) + "."}), again("Try again")) : null,
          ...working.map((l) => h("p", {}, h("a", {href: link("qa"), text: `#${l.pr}: ${l.stage}`}), l.reason ? h("span", {class: "muted", text: " · " + l.reason}) : null)),
          !working.length && !why && !late ? h("p", {class: "muted", text: d.state === "paused" ? "QA does nothing here until you resume it." : waits == null ? "Reading its pull requests…" : waits ? `${plural(waits, "pull request")} waiting for tests or a turn` : "Nothing waiting. QA looks again when a pull request changes."}) : null,
          d.proved === false ? h("p", {class: "qd-why"}, h("span", {text: "GitHub hasn’t confirmed lately that this repository is yours. Connect it again to change it. You can still pause or remove QA."}), h("a", {class: "btn primary", href: at(1), text: "Connect it again"})) : null,
          d.proved !== false && d.yours === false ? h("p", {class: "muted", text: "Somebody else set up QA here, so only they can change or resume it. You can pause or remove it. Once it is removed, you can deploy your own."}) : null,
          h("div", {class: "btn-row"}, fixed && d.state !== "on" ? null : toggle, fixed ? null : button("Change", edit(d)), d.only && !fixed ? button("Run on every pull request", edit(d, true)) : null, remove));
      }
      function again(text) { const b = button(text, () => act(b, {}, "/api/jarvis/qa/run-now"), "btn primary"); return b; }
      function draw() {
        if (lanes().length || s.deployments.some((d) => d.state === "on" && refusal(d))) note = "";
        const working = lanes(), rows = s.deployments.flatMap((d) => (pullsOf(d) || []).map((p) => ({...p, repo: d.repository}))), need = s.deployments.filter((d) => d.state === "on" && (d.problem || refusal(d))).length;
        const yours = rows.filter((p) => YOURS.includes(p.state)).length, known = s.deployments.every(pullsOf);
        lead.replaceChildren(badge(on.length ? "Deployed" : "Paused", on.length ? "good" : "warn"), h("span", {text: note || (on.length ? `QA is watching ${plural(on.length, "repository", "repositories")}. ` + (need ? `${plural(need, "repository needs", "repositories need")} you.` : "") : "QA is paused everywhere.")}));
        const p = (live() || {}).qa_progress || {}, sum = (v, label) => h("div", {}, h("b", {text: v}), h("span", {class: "muted", text: label}));
        const costs = rows.map((x) => x.cost_usd).filter((c) => c != null), hidden = rows.length - costs.length;
        sums.replaceChildren(sum(p.status === "ok" && p.receiving ? String(working.length) : "—", "Running now"), sum(known ? String(rows.filter((x) => !x.draft && WAITING.includes(x.state)).length) : "—", "Waiting"),
          sum(known ? money(costs.reduce((a, b) => a + b, 0)) : "—", "Spent on open pull requests" + (known && hidden ? `, ${hidden} unknown` : "")), sum(known ? String(yours) : "—", "For you to decide"));
        // A press of Remove waits for its second press, and the keyboard keeps its place: only redraw when something changed.
        const now = JSON.stringify([working, s.deployments.map((d) => [refusal(d), heard(d), isLate(d), pullsOf(d)])]);
        if (now === drawn) return;
        drawn = now;
        repos.replaceChildren(...s.deployments.map(one));
        const done = rows.filter((x) => !WAITING.includes(x.state)).sort((a, b) => (b.reviewed_at || 0) - (a.reviewed_at || 0)).slice(0, 30), lost = board ? board.projects.filter((v) => v.status !== "connected").map((v) => v.project) : [];
        results.replaceChildren(...(boardError ? [trouble(boardError, load)] : !board ? [h("p", {class: "muted", text: "Reading QA’s results from GitHub…"})] : [
          lost.length ? h("p", {class: "qd-bad", text: `${list(lost)} couldn’t be read from GitHub just now.`}) : null,
          ...done.map((x) => { const [label, tone] = qaState()[x.state] || qaState().unknown, n = x.findings ? x.findings.blocking + x.findings.other : 0;
            return h("a", {class: "qd-result", href: x.url, target: "_blank", rel: "noopener noreferrer"}, h("span", {}, h("b", {text: `#${x.number} ${x.title}`}), h("small", {class: "muted", text: [x.repo, x.state === "changes" && n ? plural(n, "problem") + " found" : null, x.cost_usd == null ? "cost unknown" : money(x.cost_usd), x.reviewed_at ? ago(x.reviewed_at) : null].filter(Boolean).join(" · ")})), badge(label, tone)); }),
          done.length ? null : h("p", {class: "muted", text: "The first result appears here when QA finishes a pull request."}),
          board.signatures !== "checked" && done.length ? h("p", {class: "muted", text: "This host doesn’t check QA’s signatures, so confirm a result on GitHub before you rely on it."}) : null].filter(Boolean)));
      }
      let drawn = null;
      async function load() { try { board = await read("/results"); boardError = null; } catch (err) { boardError = err; } drawn = null; if (alive()) draw(); }
      const look = button("Look now", () => act(look, {}, "/api/jarvis/qa/run-now")); look.hidden = !on.length;
      root.append(h("div", {class: "qd-foot"}, lead, h("div", {class: "btn-row"}, look, button("Add a repository", () => { draft = fresh(); go(at(2)); }, "btn primary"))), say, sums,
        h("div", {class: "qd-cols"}, panel("Repositories", {}, repos), panel("Results", {note: "open one to read it on GitHub"}, results)),
        h("p", {class: "muted", text: "QA reviews; you merge. A pause stops a review that is already running within a minute." + (customer ? "" : " Everything goes through your LLM Layer.")}));
      draw(); load();
      // What is running is asked for as often as the QA screen asks; the host reads
      // GitHub's results at most once a minute, however often it is asked.
      const timers = [setInterval(load, 20000), setInterval(() => { if (!document.hidden) latest().then(() => { if (customer && alive()) draw(); }); }, 10000)];
      return {update: draw, leave: () => timers.forEach(clearInterval)};
    }

    // ---- the page
    function mount(root, r) {
      let gone = false, turn = 0, inner = {};
      const step = Number(r.q.get("step")) || 0, body = h("div", {class: "qd"});
      root.append(body);
      const leave = () => { if (typeof inner === "function") inner(); else if (inner && inner.leave) inner.leave(); inner = {}; };
      async function load() {
        const mine = ++turn, alive = () => !gone && mine === turn;
        leave();
        body.replaceChildren(h("p", {class: "muted", role: "status", text: "Reading where QA is deployed…"}));
        let s;
        try { s = await read(""); } catch (err) { if (alive()) body.replaceChildren(trouble(err, load)); return; }
        if (!alive()) return;
        customer = !!s.customer;
        if (customer && !step) { await latest(); if (!alive()) return; }
        body.replaceChildren();
        if (!step && s.deployments.length) { inner = deployed(body, s, alive, load) || {}; return; }
        if (!draft) draft = fresh();
        const chosen = [...draft.repos.values()], ready = chosen.length && chosen.every((x) => x.about);
        const now = step === 2 ? 2 : step >= 3 && !ready ? 2 : step === 4 && draft.perPr == null ? 3 : step || 1;
        if (!s.ready && now < 4) body.append(notReady(s));
        inner = [connect, choose, limits, confirm][Math.min(now, 4) - 1](body, s, alive, r.q.get("repo")) || {};
      }
      load();
      return {update: () => { if (inner && inner.update) inner.update(); }, leave: () => { gone = true; leave(); }};
    }

    // The card on the Agents screen.
    function card() {
      const text = h("p", {text: "Reads each pull request, finds mistakes and says what to fix. It can fix them too, if you allow it."}), tag = h("span"), open = h("a", {class: "btn primary", href: at(0), text: "Set up"});
      read("").then((s) => {
        if (s.customer) text.textContent = "Reads each pull request, finds mistakes and says what to fix.";
        const on = s.deployments.filter((d) => d.state === "on").length, all = s.deployments.length;
        if (!all) return;
        tag.replaceChildren(on ? badge("Deployed", "good") : badge("Paused", "warn")); open.textContent = "Open";
        text.textContent = on ? `Watching ${plural(on, "repository", "repositories")}.` + (all > on ? ` Paused on ${all - on}.` : "") : "Paused on every repository.";
      }, (err) => { if (err.status !== 401) tag.replaceChildren(badge("Couldn’t read", "warn")); });
      return h("article", {class: "qd-card"}, h("div", {}, h("b", {text: "QA"}), " ", tag, text), open);
    }
    return {mount, card};
  };
})();
