"use strict";
// A customer's own page (#447): connect GitHub, choose repositories there, see
// them here. The server decides whose they are; this page only shows its answer.
const $ = (id) => document.getElementById(id);
const AGAIN_MS = 6000;
let asking = false, askedAt = 0;

async function call(path, post) {
  const r = await fetch(path, {method: post ? "POST" : "GET", cache: "no-store", credentials: "same-origin",
    headers: post ? {"X-Requested-With": "ledgerslab-admin"} : {}}).catch(() => null);
  if (r && r.status === 401) { window.location.assign("/login"); return {}; }
  const data = r ? await r.json().catch(() => null) : null;
  if (r && r.ok && data) return {data};
  return {status: r ? r.status : 0, error: (data && data.error) || "Quadrahelm couldn't be reached. Check your connection and try again."};
}

function say(text) { $("notice").textContent = text || ""; $("notice").hidden = !text; }

function show(w) {
  const connected = Boolean(w.github.login), found = w.repositories.length > 0, yours = w.repositories.some((r) => r.yours);
  $("step-github").classList.toggle("done", connected);
  $("github-note").textContent = connected ? `Connected as ${w.github.login}.`
    : !w.github.available ? "Connecting GitHub isn't available here yet."
    : found ? "Connect GitHub again to change or refresh your repositories."
    : "So Quadrahelm can see which repositories are yours.";
  $("connect").hidden = connected || !w.github.available;
  $("choose").hidden = !connected || !w.install_url;
  if (w.install_url) $("choose").href = w.install_url;
  $("choose").textContent = found ? "Change on GitHub" : "Choose on GitHub";
  $("choose").classList.toggle("again", found);
  if (!w.install_url) $("choose-note").textContent = "Choosing repositories isn't available here yet.";
  $("step-choose").classList.toggle("done", yours);
  $("step-repositories").classList.toggle("done", yours);
  $("check").hidden = !connected;
  $("repositories").hidden = !found;
  $("repositories").replaceChildren(...w.repositories.map((r) => {
    const row = document.createElement("li"), name = document.createElement("span"), state = document.createElement("span");
    name.className = "name"; name.textContent = r.repository;
    state.className = "state";
    state.textContent = r.yours ? (r.private ? "Private · connected" : "Public · connected") : "Already in another workspace";
    row.append(name, state);
    return row;
  }));
  $("repositories-note").textContent = yours ? (w.agents ? "Connected. Nothing runs on them until you start an agent below." : "Connected. Agents are turned off for your workspace, so nothing runs on them.")
    : found ? "Another workspace already uses these. Ask whoever set it up" + (w.install_url ? ", or choose others on GitHub." : ".")
    : connected && !w.install_url ? "None yet."
    : connected ? "None yet. Choose them on GitHub, then come back to this page."
    : "They appear here once you've chosen them.";
}

// Agents appear once there is something to run them on, and stay after that, so QA can always be stopped.
function agents(w) { if (w.repositories.some((r) => r.yours)) window.QuadrahelmTeamQa.show(); else window.QuadrahelmTeamQa.showIfDeployed(); }

async function load() {
  const {data, error} = await call("/api/workspace");
  if (data) { show(data); agents(data); } else if (error) say(error);
  return data;
}

async function check(quietly) {
  if (asking) return;
  asking = true; askedAt = Date.now(); $("check").disabled = true; $("check").textContent = "Checking…";
  const {data, error, status} = await call("/api/workspace/refresh", true);
  if (data) { say(""); show(data); agents(data); }
  else if (error) { await load(); if (!(quietly && status === 429)) say(error); }
  asking = false; $("check").disabled = false; $("check").textContent = "Check again";
}

(async () => {
  const me = await call("/api/team/me");
  if (me.data) $("who").textContent = me.data.login || "an administrator";
  const back = new URLSearchParams(window.location.search).get("github");
  if (back) window.history.replaceState(null, "", "/");
  if (back === "failed") say("GitHub wasn't connected. Please try again.");
  const w = await load();
  if (w && w.github.login && w.github.available) await check(back !== "connected");
})();
$("check").addEventListener("click", () => check(false));
// Back from GitHub's own page in the other tab: look again without being asked.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("check").hidden && Date.now() - askedAt > AGAIN_MS) check(true);
});
$("sign-out").addEventListener("click", async () => {
  await fetch("/logout", {method: "POST", cache: "no-store", credentials: "same-origin",
    headers: {"X-Requested-With": "ledgerslab-admin"}}).catch(() => null);
  window.location.assign("/login");
});
