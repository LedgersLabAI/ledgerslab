"use strict";
// A customer's agents (docs/qa-deploy.md, "Customers"): the same QA page as the administrator's
// (qa-deploy.js), in the customer's own page, and the same orders in words. The server answers
// with this customer's repositories only.
window.QuadrahelmTeamQa = (() => {
  const $ = (id) => document.getElementById(id);
  function h(tag, attrs = {}, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = v;
      else if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid instanceof Node ? kid : String(kid));
    return e;
  }
  async function api(path, body) {
    const post = body !== undefined;
    const r = await fetch(path, {method: post ? "POST" : "GET", cache: "no-store", credentials: "same-origin", body: post ? JSON.stringify(body) : undefined,
      headers: post ? {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"} : {}}).catch(() => null);
    if (r && r.status === 401) { window.location.assign("/login"); throw new Error("your session has ended; sign in again"); }
    const data = r ? await r.json().catch(() => null) : null;
    if (r && r.ok && data) return data;
    throw Object.assign(new Error((data && data.error) || "Quadrahelm couldn’t be reached. Check your connection and try again."), {status: r ? r.status : 0});
  }
  // Asks GitHub, as this person, what is theirs now. Having asked a few seconds ago is as good.
  const sync = () => api("/api/workspace/refresh", {}).catch((err) => { if (err.status !== 429) throw err; });
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const badge = (text, cls) => h("span", {class: "badge " + (cls || ""), text});
  const panel = (title, opts = {}, ...body) => h("section", {class: "glass panel " + (opts.cls || "")},
    h("header", {}, h("h3", {text: title}), opts.note ? h("span", {class: "muted", text: opts.note}) : null), ...body);
  const stateBox = (text, cls, action) => h("div", {class: "state-box " + (cls || "")}, h("div", {text}), action || null);
  function ago(ts) {
    const s = Math.max(0, Date.now() / 1000 - ts);
    return !ts ? "unknown" : s < 60 ? "just now" : s < 3600 ? Math.floor(s / 60) + " min ago" : s < 86400 ? Math.floor(s / 3600) + " h ago" : Math.floor(s / 86400) + " d ago";
  }
  function cgBox(checked, label) {
    const input = h("input", {type: "checkbox", checked: !!checked, "aria-label": label});
    return [input, h("label", {class: "cg-check"}, input)];
  }
  const STATES = {passed: ["Passed", "good"], changes: ["Changes needed", "bad"], advisory: ["Passed, you confirm", "warn"], person: ["You decide", "warn"],
    reviewing: ["Reviewing now", "live"], unfinished: ["Didn’t finish", "warn"], outdated: ["New version, not reviewed", "warn"],
    not_reviewed: ["Not reviewed", ""], unknown: ["Couldn’t read", "warn"]};
  const route = () => { const [name, q] = window.location.hash.slice(2).split("?"); return {name, q: new URLSearchParams(q || "")}; };
  const go = (hash) => { if (window.location.hash === hash) mount(); else window.location.hash = hash; };
  const link = () => "#/agents/qa";
  const qa = window.QuadrahelmQaDeploy({h, api, panel, badge, link, go, plural, ago, cgBox, stateBox, refresh: () => null, qaState: () => STATES, state: () => null, sync});
  let page = null, shown = false;
  function mount() {
    if (page) page.leave();
    page = null; $("view").replaceChildren();
    const r = route();
    if (r.name === "agents/qa") { $("view").append(h("a", {class: "back", href: "#/", text: "‹ All agents"})); page = qa.mount($("view"), r); $("view").scrollIntoView({block: "start"}); }
    else $("view").append(qa.card());
  }
  function show() {
    if (shown) return;
    shown = true; $("agents").hidden = false;
    window.addEventListener("hashchange", mount); mount();
  }
  async function showIfDeployed() {
    if (!shown && await api("/api/jarvis/qa/deployments").then((s) => s.deployments.length, () => 0)) show();
  }

  // ---- in words
  const said = [];
  let token = null;
  function reply(text) { $("ask-reply").textContent = text; }
  $("ask").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("ask-text").value.trim(), send = $("ask").querySelector("[type=submit]");
    if (!text || send.disabled) return;
    token = null; $("ask-yes").hidden = true; send.disabled = true; reply("One moment…");
    try {
      const d = await api("/api/jarvis/qa/ask", {text, recent: said.slice(-10)});
      said.push({who: "you", text}, {who: "it", text: d.reply, question: d.question});
      reply(d.reply); $("ask-text").value = "";
      if (d.proposal) { token = d.proposal.token; $("ask-yes").hidden = false; }
      const open = (d.ui || []).find((x) => x.do === "qa");
      if (open) go(link() + "?" + new URLSearchParams(Object.entries({step: open.step, repo: open.repo}).filter(([, v]) => v)));
    } catch (err) { reply(err.message); }
    send.disabled = false;
  });
  $("ask-yes").addEventListener("click", async () => {
    const mine = token; token = null; $("ask-yes").hidden = true;
    if (!mine) return;
    reply("Sending…");
    try { const d = await api("/api/jarvis/qa/confirm", {token: mine}); reply(d.message || d.error); if (route().name === "agents/qa" || d.ok) go(link()); }
    catch (err) { reply(err.message); }
  });
  return {show, showIfDeployed};
})();
