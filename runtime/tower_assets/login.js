"use strict";
try { localStorage.removeItem("jarvis.intro"); } catch (_) { /* private mode */ }     // each sign-in gets the talking intro

// Sign-in by invitation (#166, #336): each button shows only when it is switched on.
(async () => {
  const box = document.getElementById("team");
  const params = new URLSearchParams(window.location.search);
  const status = await fetch("/auth/status", {cache: "no-store", credentials: "same-origin"})
    .then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
  if (!box || !(status.google || status.github)) return;
  box.hidden = false;
  document.getElementById("with-google").hidden = !status.google;
  document.getElementById("with-github").hidden = !status.github;
  if (status.signup) document.getElementById("team-note").textContent =
    "New here? Continue, and you get a workspace of your own. This only tells Quadrahelm who you are.";
  if (status.signup) {   // customers don't have the administrator password: it waits behind a button
    const form = document.getElementById("login-form"), open = document.getElementById("as-admin");
    form.hidden = true; open.hidden = false;
    open.addEventListener("click", () => { form.hidden = false; open.hidden = true; document.getElementById("token").focus(); });
  }
  const problem = params.get("team");
  if (problem) {
    const who = (params.get("as") || "").replace(/[^A-Za-z0-9@._%+'-]/g, "").slice(0, 254);
    const provider = params.get("via") === "google" ? "Google" : "GitHub";
    const error = document.getElementById("team-error");
    error.textContent = problem === "not-invited" && status.signup
      ? `${who || "That account"} can't sign up right now. If an administrator removed it, ask them for a new invitation. Otherwise try again tomorrow.`
      : problem === "not-invited"
      ? `${who || "That account"} hasn't been invited yet. Ask an administrator to invite it, then try again, or use another account.`
      : problem === "unproven"
      ? `Google can't confirm that ${who || "that address"} is still yours, because it isn't a Gmail or Google Workspace address. ${status.signup
        ? `Use a Gmail or Google Workspace address${status.github ? ", or a GitHub account," : ""} instead.`
        : `Ask an administrator to invite a Gmail or Google Workspace address${status.github ? ", or your GitHub username," : ""} instead.`}`
      : `${provider} sign-in didn't finish. Please try again.`;
    error.hidden = false;
  }
})();

const field = document.getElementById("token");
const error = document.getElementById("login-error");
const submit = document.getElementById("submit");
const reveal = document.getElementById("reveal");
const caps = document.getElementById("caps");

reveal.addEventListener("click", () => {
  const show = field.type === "password";
  field.type = show ? "text" : "password";
  reveal.textContent = show ? "Hide" : "Show";
  reveal.setAttribute("aria-pressed", String(show));
  field.focus();
});
const capsCheck = (e) => { caps.hidden = !(e.getModifierState && e.getModifierState("CapsLock")); };
field.addEventListener("keydown", capsCheck);
field.addEventListener("keyup", capsCheck);

document.getElementById("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  error.hidden = true;
  submit.disabled = true; submit.textContent = "Signing in…";
  const response = await fetch("/login", {
    method: "POST", cache: "no-store", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"},
    body: JSON.stringify({token: field.value}),
  }).catch(() => null);
  field.value = ""; field.type = "password"; reveal.textContent = "Show"; reveal.setAttribute("aria-pressed", "false");
  if (response && response.ok) { window.location.assign("/"); return; }
  submit.disabled = false; submit.textContent = "Sign in";
  error.textContent = !response ? "Couldn't reach Quadrahelm. Check your connection and try again."
    : response.status === 429 ? "Too many attempts. Try again in a few minutes." : "That password wasn't accepted.";
  error.hidden = false;
  field.focus();
});
