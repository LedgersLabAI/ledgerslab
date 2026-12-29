"""Quadrahelm QA on the AJ LLM Layer, for every repository AJ lists.

AJ, 23 Dec 2026: Quadrahelm QA reviews pull requests across his whole GitHub
(Ledger's Lab, Caliber, AJ Assistant and the rest), and the private
repositories' code goes to models only through his own LLM Layer, never
through OpenRouter.

What this adds to ``runtime/qa.py`` (docs/qa.md, "AJ LLM Layer and other
repositories"):

- ``LEDGERSLAB_QA_PROVIDER=ajllm``: QA asks the AJ LLM Layer
  (``AJ_LLM_LAYER_URL``, ``AJ_LLM_LAYER_KEY``) instead of OpenRouter. There is
  one reviewer per vendor in ``LEDGERSLAB_QA_VENDORS`` (default
  ``openai,anthropic``), each pinned to that vendor: the Layer is asked to
  narrow to it, and an answer from any other vendor is refused, so a reviewer
  is still never the change's author. The OpenRouter path is not changed.
- ``LEDGERSLAB_QA_REPOS``: other repositories, ``owner/name[:base[:check]]``
  separated by commas. Each is reviewed through a separate GitHub App
  installation (``LEDGERSLAB_QA_APP_ID``, ``LEDGERSLAB_QA_APP_PRIVATE_KEY``,
  ``LEDGERSLAB_QA_INSTALLATION_ID``) that sees exactly those repositories and
  may only read and comment. Review and comment only, unless the repository is
  in ``LEDGERSLAB_QA_FIXES``. Nothing is ever merged, and nothing is written to
  Ledger's Lab's shared memory.
  Their code always goes through the Layer, whatever
  ``LEDGERSLAB_QA_PROVIDER`` says, as private code (``data_class`` "code"): the
  Layer sends it only to companies AJ approved for code. Any other route is
  refused outright (``qa.private_route``).
- ``LEDGERSLAB_QA_FIXES`` (AJ, 27 Dec 2026: "do QA, find the errors, fix them",
  and a person merges): the repositories where QA also pushes its fix to the pull
  request's own branch, as JSON: ``{"owner/name": {"test": "python -m pytest -q",
  "image": "registry/name@sha256:..."}}``. Both keys are optional. Only then may
  the review App hold contents:write, and only a token used for git carries it.
- ``LEDGERSLAB_QA_REPO_USD``: the most one pass may spend on one repository.
- ``LEDGERSLAB_QA_NO_STORAGE_ROUND`` (AJ, 28 Dec 2026): ``owner/name:YYYY-MM-DD``,
  one review round of one listed repository by the models QA is set to use, through
  OpenRouter and only on hosts that neither keep nor train on what they are sent.
  Each pull request is reviewed once, and nothing after that date (UTC). Every
  other private repository, and this one outside a round, keeps the Layer rule.
"""
from __future__ import annotations

import base64
import datetime
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .github_app import AppAuthError, GitHubApp, WriteClient, select_installation
from .providers import AJLayerProvider
from .workspace import GIT_LEFT

# Ledger's Lab under its old and its current owner; GitHub redirects the old name.
LEDGERSLAB_REPOS = frozenset({"aj78607860/ledgerslab", "ledgerslabai/ledgerslab"})
MAX_REPOS = 20
DEFAULT_VENDORS = ("openai", "anthropic")
# The companies AJ approved for his private code, on the Layer only (AJ, 27 Dec 2026).
PRIVATE_VENDORS = ("openai", "anthropic", "x-ai")
DEFAULT_REPO_USD = 6.0
QA_PURPOSE = "quadrahelm_qa"
_REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
_BASE = re.compile(r"[A-Za-z0-9._/-]{1,100}")
_CHECK = re.compile(r"[A-Za-z0-9 _.()/-]{1,100}")
_VENDOR = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_APP = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
_LEVEL = {"none": 0, "read": 1, "write": 2, "admin": 3}
# Everything the review App may hold, at most at these levels. It reads the
# pull request, its files and its checks, and comments on it. Nothing else.
# Exactly the documented App setup: an installation granting anything more,
# such as Actions or commit statuses, is refused (QA on #247, R2-F4).
QA_SCOPES = {"metadata": "read", "contents": "read", "pull_requests": "write", "issues": "write",
             "checks": "read"}
# GitHub judges a comment on a pull request by the pull_requests permission,
# in practice whatever the token's issues level says, so commenting needs
# pull_requests:write (both pilot runs of 25 Dec 2026 were refused with 403
# until it was granted). The runtime still allows nothing but comments: the
# ReviewClient's allow-list has one endpoint, and review events other than
# COMMENT are refused before the request is sent.
QA_REQUIRED = {"contents": "read", "pull_requests": "write", "issues": "write", "checks": "read"}
DEFAULT_TEST = "python -m pytest -q"
# An image is run only by its content: an id already on the runner, or a registry
# reference pinned to a digest. A tag could change under us.
_IMAGE = re.compile(r"(?:sha256:[0-9a-f]{64}|[a-z0-9][a-z0-9._:/-]{0,200}@sha256:[0-9a-f]{64})")


@dataclass(frozen=True)
class Target:
    repo: str                  # owner/name
    base: str | None = None    # None: the repository's default branch
    check: str = "tests"
    app: str = "github-actions"  # the App (its slug) that publishes the check


@dataclass(frozen=True)
class Fix:
    test: str = DEFAULT_TEST   # runs offline in the test container; the fix is pushed only if it passes
    image: str = ""            # empty: the runner's own reviewed test image
    setup: str = ""            # run once on ``image``, in a checkout of the base branch, to install what the tests need
    suite: str = "here"        # "ci": too long to run here, so the repository's own CI runs it on every pushed fix


def parse_fixes(raw: str, targets: list[Target]) -> dict[str, Fix]:
    """``LEDGERSLAB_QA_FIXES`` by lower-case repository. Empty: QA fixes nothing
    outside Ledger's Lab. Anything unclear is refused, never guessed."""
    name = "LEDGERSLAB_QA_FIXES"
    if not (raw or "").strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError(f"{name} must be JSON") from None
    if not isinstance(data, dict):
        raise ValueError(f"{name} must be a JSON object of repositories")
    listed, out = {t.repo.lower() for t in targets}, {}
    for repo, spec in data.items():
        key = repo.strip().lower()
        if key not in listed:
            raise ValueError(f"{name}: every repository must also be in LEDGERSLAB_QA_REPOS")
        if key in out:
            raise ValueError(f"{name}: a repository is listed twice")
        if not isinstance(spec, dict) or set(spec) - {"test", "image", "setup", "suite"}:
            raise ValueError(f"{name}: each repository takes only test, image, setup and suite")
        test, image = spec.get("test", DEFAULT_TEST), spec.get("image", "")
        if not isinstance(test, str) or not test.strip() or len(test) > 500 or not test.isprintable():
            raise ValueError(f"{name}: test must be one command")
        if not isinstance(image, str) or (image and not _IMAGE.fullmatch(image)):
            raise ValueError(f"{name}: image must be pinned to a sha256 digest")
        setup, suite = spec.get("setup", ""), spec.get("suite", "here")
        if not isinstance(setup, str) or len(setup) > 500 or (setup and not setup.isprintable()):
            raise ValueError(f"{name}: setup must be one command")
        if setup.strip() and "@" not in image:
            raise ValueError(f"{name}: setup needs an image to start from, pinned to a sha256 digest")
        if suite not in ("here", "ci"):
            raise ValueError(f"{name}: suite must be here or ci")
        from .qa import PLAIN_PYTEST
        if suite == "ci" and not PLAIN_PYTEST.search(test.strip()):
            # Only this form can be narrowed to the tests beside a change. Any other would
            # look like "no tests there", and a fix would be pushed without running one.
            raise ValueError(f"{name}: with suite ci, test must end in: python -m pytest, and options only")
        out[key] = Fix(test.strip(), image, setup.strip(), suite)
    return out


def provider_mode(env) -> str:
    """``openrouter`` (as before) or ``ajllm``. Anything else is refused."""
    mode = (env.get("LEDGERSLAB_QA_PROVIDER") or "openrouter").strip().lower()
    if mode not in ("openrouter", "ajllm"):
        raise ValueError("LEDGERSLAB_QA_PROVIDER must be openrouter or ajllm")
    if mode == "ajllm":
        require_layer(env)
    return mode


def require_layer(env) -> None:
    if not all((env.get(name) or "").strip() for name in ("AJ_LLM_LAYER_URL", "AJ_LLM_LAYER_KEY")):
        raise ValueError("QA on the AJ LLM Layer needs AJ_LLM_LAYER_URL and AJ_LLM_LAYER_KEY")


def layer_providers(env, budget, data_class: str, transport=None, *, purpose: str = QA_PURPOSE) -> list:
    """One reviewer per vendor, each pinned to it, on the AJ LLM Layer."""
    raw = env.get("LEDGERSLAB_QA_VENDORS") or ",".join(PRIVATE_VENDORS if data_class == "code" else DEFAULT_VENDORS)
    from .providers import AJLayerProvider
    # One spelling per vendor (xai = x-ai) before the duplicate check (QA on #247, R1-F4).
    vendors = [AJLayerProvider.canonical(v.strip().lower()) for v in raw.split(",") if v.strip()]
    if len(vendors) < 2 or len(set(vendors)) != len(vendors) or not all(_VENDOR.fullmatch(v) for v in vendors):
        raise ValueError("LEDGERSLAB_QA_VENDORS: at least two distinct vendor names, such as openai,anthropic")
    tier = (env.get("LEDGERSLAB_QA_TIER") or "standard").strip().lower()
    # The QA command builds its budget without prices (the OpenRouter path loads
    # live ones). The Layer's tiers have their own reserve prices: without them a
    # weekly limit refuses every Layer call before it is sent (QA on #247, R2-F1).
    from .budget import DEFAULT_PRICES
    for key, price in DEFAULT_PRICES.items():
        if key[0] == AJLayerProvider.name:
            budget.prices.setdefault(key, price)
    kw = {"api_key": (env.get("AJ_LLM_LAYER_KEY") or "").strip()}
    if transport is not None:
        kw["transport"] = transport
    # Encoded: AJ allowed QA, and only QA, to send text the firewall in front of
    # the Layer can't inspect (27 Dec 2026).
    return [AJLayerProvider(env.get("AJ_LLM_LAYER_URL", ""), budget, tier=tier, data_class=data_class,
                            purpose=purpose, encoded=purpose == QA_PURPOSE, pin=v, **kw) for v in vendors]


def parse_targets(raw: str, primary_repo: str | None = None) -> list[Target]:
    """``owner/name[:base[:check[:app]]]`` entries, comma-separated. ``app`` is
    the slug of the App that publishes the check, GitHub Actions by default
    (QA on #247, R2-F5). Ledger's Lab itself is refused here, under its known
    names and the configured one (``primary_repo``, else ``LEDGERSLAB_REPOSITORY``):
    its own pass already reviews it (R6-F3)."""
    primary = (primary_repo or os.environ.get("LEDGERSLAB_REPOSITORY") or "").strip().lower()
    out, seen = [], set()
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(":")
        if len(parts) > 4 or not _REPO.fullmatch(parts[0]) or ".." in parts[0]:
            raise ValueError("LEDGERSLAB_QA_REPOS: each entry is owner/name[:base[:check[:app]]]")
        repo = parts[0]
        base = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
        check = parts[2].strip() if len(parts) > 2 and parts[2].strip() else "tests"
        app = parts[3].strip().lower() if len(parts) > 3 and parts[3].strip() else "github-actions"
        if not _APP.fullmatch(app):
            raise ValueError("LEDGERSLAB_QA_REPOS: a check App must be an App slug such as github-actions")
        if (base is not None and (not _BASE.fullmatch(base) or ".." in base)) or not _CHECK.fullmatch(check):
            raise ValueError("LEDGERSLAB_QA_REPOS: a base branch or check name is not valid")
        if repo.lower() in LEDGERSLAB_REPOS or repo.lower() == primary:
            raise ValueError("LEDGERSLAB_QA_REPOS: Ledger's Lab is already reviewed by its own pass")
        if repo.lower() in seen:
            raise ValueError("LEDGERSLAB_QA_REPOS: a repository is listed twice")
        seen.add(repo.lower())
        out.append(Target(repo, base, check, app))
    if len(out) > MAX_REPOS:
        raise ValueError(f"LEDGERSLAB_QA_REPOS: at most {MAX_REPOS} repositories")
    return out


ROUND = "LEDGERSLAB_QA_NO_STORAGE_ROUND"
MAX_ROUND_DAYS = 14


@dataclass(frozen=True)
class Round:
    repo: str                  # lower case
    until: str                 # YYYY-MM-DD, the last day (UTC)

    def over(self, now: float) -> bool:
        today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
        return today > datetime.date.fromisoformat(self.until)


def parse_round(env, targets: list[Target], now: float | None = None) -> Round | None:
    """The one no-storage round, or None. Anything unclear is refused. It is for one
    repository and ends by itself, so it can never become a standing permission.
    It only reviews, unless LEDGERSLAB_QA_FIXES names its repository too."""
    raw = (env.get(ROUND) or "").strip()
    if not raw:
        return None
    repo, _, until = raw.rpartition(":")
    if repo.lower() not in {t.repo.lower() for t in targets}:
        raise ValueError(f"{ROUND}: owner/name:YYYY-MM-DD, for one repository in LEDGERSLAB_QA_REPOS")
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", until):
            raise ValueError
        last = datetime.date.fromisoformat(until)
    except ValueError:
        raise ValueError(f"{ROUND}: the last day must be a date, YYYY-MM-DD") from None
    today = datetime.datetime.fromtimestamp(time.time() if now is None else now, datetime.timezone.utc).date()
    if last > today + datetime.timedelta(days=MAX_ROUND_DAYS):
        raise ValueError(f"{ROUND}: a round lasts at most {MAX_ROUND_DAYS} days")
    if provider_mode(env) != "openrouter":
        raise ValueError(f"{ROUND} needs LEDGERSLAB_QA_PROVIDER=openrouter: its spend is held by the agents' key")
    return Round(repo.lower(), until)


def until_the_deadline(round_: Round, transport, clock=time.time):
    """``transport`` that sends nothing once the round is over. Checked at every
    request, retries included: a pass that began in time can run past midnight."""
    def send(method, url, headers, body, timeout):
        if method == "POST" and round_.over(clock()):
            from .providers import ProviderError
            refused = ProviderError("the no-storage round is over")
            refused.possibly_billed = False
            raise refused
        return transport(method, url, headers, body, timeout)
    return send


def needs_layer(targets: list[Target], round_: Round | None) -> bool:
    """Whether any listed repository is reviewed through the Layer."""
    return any(round_ is None or t.repo.lower() != round_.repo for t in targets)


def max_prs(repo_usd: float, per_pr_usd: float) -> int:
    """Pull requests one pass may take a step, so that a pass never spends
    more than ``repo_usd`` on one repository (each is held to ``per_pr_usd``)."""
    if not (math.isfinite(repo_usd) and repo_usd >= 0 and per_pr_usd > 0):
        raise ValueError("LEDGERSLAB_QA_REPO_USD must be a dollar amount of 0 or more")
    return int(repo_usd // per_pr_usd)


def _within(granted: dict, allowed: dict) -> bool:
    return all(k in allowed and _LEVEL.get(v, 9) <= _LEVEL[allowed[k]] for k, v in granted.items())


def verify_qa_installation(app, installation: dict, targets: list[Target], fixes: dict | None = None) -> None:
    """The review App: selected repositories only, exactly the listed ones,
    and no permission beyond reading and commenting. Where ``fixes`` names a
    repository it must also be able to push, and may do so only then."""
    if installation.get("repository_selection") != "selected":
        raise AppAuthError("the QA App must be installed on selected repositories")
    granted = installation.get("permissions") or {}
    if not _within(granted, {**QA_SCOPES, "contents": "write"} if fixes else QA_SCOPES):
        raise AppAuthError("the QA App may only read and comment (permissions exceed the QA scope)")
    if any(_LEVEL.get(granted.get(k, "none"), 0) < _LEVEL[v] for k, v in QA_REQUIRED.items()):
        raise AppAuthError("the QA App needs read contents and checks, and write pull requests and issues")
    if fixes and granted.get("contents") != "write":
        raise AppAuthError("LEDGERSLAB_QA_FIXES needs the QA App to have write access to contents")
    names = {r.get("full_name", "").lower() for r in app.installation_repositories(installation)}
    if names != {t.repo.lower() for t in targets}:
        raise AppAuthError("the QA App installation must see exactly the repositories in LEDGERSLAB_QA_REPOS")


class ReviewClient(WriteClient):
    """One repository; may read, and may only add comments. No merges, no pushes.

    Comments are sent with a separate token that can only comment: issues:write
    and pull_requests:write, never contents or checks. GitHub judges a comment on
    a pull request by the pull_requests permission, so issues:write alone is
    refused with HTTP 403 (both pilot runs of 25 Dec 2026)."""
    ALLOWED = (("POST", re.compile(r"^/issues/\d+/comments$")),)
    merge_base = None

    def __init__(self, token, permissions, transport, repo_full, comment_token: str = ""):
        super().__init__(token, permissions, transport, repo_full)
        self._comment_token = comment_token or token

    def _write_token(self) -> str:
        return self._comment_token

    def secret_values(self) -> list:
        import base64 as _b64
        return super().secret_values() + [
            self._comment_token,
            _b64.b64encode(f"x-access-token:{self._comment_token}".encode()).decode()]

    def __repr__(self):
        return "ReviewClient(<redacted>)"


# The comments-only token: issues:write and pull_requests:write (a comment on a pull
# request needs both), and the metadata GitHub always adds.
COMMENT_SCOPES = {"issues": "write", "pull_requests": "write", "metadata": "read"}


def review_client(app, installation: dict, repo: str) -> ReviewClient:
    granted = installation.get("permissions") or {}
    wanted = {k: QA_SCOPES[k] for k in granted if k in QA_SCOPES}
    name = [repo.split("/", 1)[1]]
    resp = app._call("POST", f"/app/installations/{int(installation['id'])}/access_tokens",
                     app._jwt(), body={"permissions": wanted, "repositories": name})
    if not _within(resp.get("permissions") or {}, QA_SCOPES):
        raise AppAuthError("the QA token carries more than read and comment permissions")
    repos = resp.get("repositories")
    if repos is None or [r.get("full_name", "").lower() for r in repos] != [repo.lower()]:
        raise AppAuthError("the QA token is not restricted to the target repository")
    say = app._call("POST", f"/app/installations/{int(installation['id'])}/access_tokens",
                    app._jwt(), body={"permissions": {"issues": "write", "pull_requests": "write"}, "repositories": name})
    if not _within(say.get("permissions") or {}, COMMENT_SCOPES):
        raise AppAuthError("the QA comment token carries more than commenting permissions")
    say_repos = say.get("repositories")
    if say_repos is None or [r.get("full_name", "").lower() for r in say_repos] != [repo.lower()]:
        raise AppAuthError("the QA comment token is not restricted to the target repository")
    return ReviewClient(resp["token"], resp.get("permissions") or {}, app.transport, repo,
                        comment_token=say["token"])


class GitToken:
    """A token for git alone, on one repository: contents, nothing else.
    It is never given to the client that reads and comments, or to a model."""

    def __init__(self, token: str):
        self._token = token
        self._basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()

    def git_auth_header(self) -> str:
        return f"AUTHORIZATION: basic {self._basic}"

    def secret_values(self) -> list:
        return [self._token, self._basic]

    def __repr__(self):
        return "GitToken(<redacted>)"


def git_token(app, installation: dict, repo: str, access: str) -> GitToken:
    """``access`` is "write" only for the checkout a fix is pushed from, else "read"."""
    resp = app._call("POST", f"/app/installations/{int(installation['id'])}/access_tokens", app._jwt(),
                     body={"permissions": {"contents": access}, "repositories": [repo.split("/", 1)[1]]})
    granted = resp.get("permissions") or {}
    if not _within(granted, {"contents": access, "metadata": "read"}) or granted.get("contents") != access:
        raise AppAuthError(f"the QA git token must carry contents {access} and nothing else")
    repos = resp.get("repositories")
    if repos is None or [r.get("full_name", "").lower() for r in repos] != [repo.lower()]:
        raise AppAuthError("the QA git token is not restricted to the target repository")
    return GitToken(resp["token"])


def ready_image(image: str, run=subprocess.run) -> str:
    """The image, on this runner. A digest-pinned reference is fetched here, once,
    without any of this job's settings: the test container itself never pulls."""
    if "@" in image:
        env = {k: os.environ[k] for k in ("PATH", "HOME", "DOCKER_HOST") if k in os.environ}
        left = GIT_LEFT.get()            # as for git: a check late in a pass ends with it
        limit = 600 if left is None else max(min(left(), 600), 1)
        if run(["docker", "pull", "-q", image], env=env, capture_output=True, timeout=limit).returncode != 0:
            raise ValueError("the repository's test image could not be fetched")
    return image


def build_image(image: str, setup: str, source: Path, run=subprocess.run) -> str:
    """The test image of a repository with its own dependencies: ``setup`` run on the
    pinned ``image``, in ``source``, a checkout of its base branch (merged code, never a
    pull request's). It needs the network, so it is given none of this job's settings.
    Returns the image's ID; the tests then run in it without a network."""
    ready_image(image, run)
    with tempfile.TemporaryDirectory(prefix="ll-image-") as tmp:
        (Path(tmp) / "Dockerfile").write_text(
            f"FROM {image}\nCOPY . /src\nWORKDIR /src\nRUN {json.dumps(['/bin/sh', '-c', setup])}\n")
        (Path(tmp) / "Dockerfile.dockerignore").write_text(".git\n")
        env = {k: os.environ[k] for k in ("PATH", "HOME", "DOCKER_HOST") if k in os.environ}
        left = GIT_LEFT.get()            # read again: fetching the image took some of it
        limit = 900 if left is None else min(left(), 900)
        if limit < 30:
            raise ValueError("too little of this pass is left to build the repository's test image")
        done = run(["docker", "build", "-q", "--iidfile", f"{tmp}/id", "-f", f"{tmp}/Dockerfile", str(source)],
                   env={**env, "DOCKER_BUILDKIT": "1"}, capture_output=True, timeout=limit)
        if done.returncode != 0:
            raise ValueError("the repository's test image could not be built")
        built = (Path(tmp) / "id").read_text().strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", built):
        raise ValueError("the repository's test image has no ID")
    return built


def fix_tools(app, installation: dict, repo: str, fix: Fix, default_image: str, *, redact=None,
              max_steps: int = 40, clone=None, ready=ready_image, base: str | None = None,
              build=build_image) -> dict:
    """``make_ws`` (to fix in), ``check_ws`` (to check in, unable to push) and
    ``make_agent`` for one repository where QA may fix. Tests run only in the
    offline container, and the files that govern agents stay closed."""
    image = fix.image or default_image
    if not image:
        raise ValueError("the fixer runs tests only in the isolated test container")

    lock, made = threading.Lock(), {}

    def tests_image() -> str:
        with lock:                       # several pull requests at once: made once, for all of them
            if "image" not in made:
                if fix.setup:
                    ws = _clone(base, "read")
                    try:
                        made["image"] = build(image, fix.setup, ws.root)
                    finally:
                        ws.remove()
                else:
                    made["image"] = ready(image)
        return made["image"]

    def _clone(branch, access):
        from .workspace import Workspace
        token = git_token(app, installation, repo, access)       # short-lived: a new one for each checkout
        if redact is not None:
            redact(token.secret_values())
        return (clone or Workspace.clone)(f"https://github.com/{repo}.git", branch,
                                          token.git_auth_header(), token.secret_values())

    def checkout(branch, access):
        from .workspace import is_fixer_safeguard
        ready_ = tests_image()
        ws = _clone(branch, access)
        ws.test_image, ws.governance, ws.writes_source = ready_, is_fixer_safeguard, True
        return ws

    def make_agent(provider, ws):
        from .agent import Agent
        return Agent(provider, ws, fix.test, max_steps=max_steps, task_key="qa-fix")

    return {"make_ws": lambda branch: checkout(branch, "write"),
            "check_ws": lambda branch: checkout(branch, "read"), "make_agent": make_agent, "private_fixes": True,
            "test_command": fix.test, "suite_in_ci": fix.suite == "ci"}


def review_app(env) -> tuple[GitHubApp, dict]:
    app = GitHubApp(env.get("LEDGERSLAB_QA_APP_ID", ""), env.get("LEDGERSLAB_QA_APP_PRIVATE_KEY", ""))
    if not (env.get("LEDGERSLAB_QA_INSTALLATION_ID") or "").strip():
        raise AppAuthError("LEDGERSLAB_QA_INSTALLATION_ID is required for other repositories")
    return app, select_installation(app, env.get("LEDGERSLAB_QA_INSTALLATION_ID"))


def week_elsewhere(env, secret: bytes, *, app=None, installation=None, now=None, since=None,
                   route=None) -> dict:
    """Every configured repository's signed QA spend this week, by repository.
    ``route``: only what went through that provider. Fails closed: a repository
    whose week cannot be read whole raises ValueError."""
    from . import qa
    targets = parse_targets(env.get("LEDGERSLAB_QA_REPOS", ""), env.get("LEDGERSLAB_REPOSITORY"))
    if not targets:
        return {}
    kw = {} if route is None else {"route": route}
    try:
        if app is None or installation is None:
            app, installation = review_app(env)
        verify_qa_installation(app, installation, targets,
                               parse_fixes(env.get("LEDGERSLAB_QA_FIXES", ""), targets))
        login = app.app()["slug"] + "[bot]"
        at = time.time() if now is None else now
        return {t.repo: qa.weekly_spent(review_client(app, installation, t.repo), login, secret, at, since, **kw)
                for t in targets}
    except (AppAuthError, qa.QAError, KeyError, TypeError) as exc:
        raise ValueError(f"the other repositories' weekly QA spend could not be read: {exc}") from None


def carry_others(env, budget, secret: bytes, *, app=None, installation=None, now=None,
                 since=None) -> float:
    """Every configured repository's signed QA spend this week, carried into
    the budget before ANY paid QA call, whatever this run reviews (QA on #247,
    R4-F1): the accounting scope is all of AJ's repositories even when only
    Ledger's Lab is reviewed. Nothing is carried unless every one was read."""
    since = getattr(budget, "week_start", None) if since is None else since
    spent = week_elsewhere(env, secret, app=app, installation=installation, now=now, since=since)
    for repo, usd in spent.items():
        budget.carry(usd, f"qa:{repo.lower()}")
    return round(sum(spent.values()), 4)


def run_others(env, *, budget, trusted: set, secret: bytes, per_pr_usd: float, stopped, gate,
               app=None, installation=None, redact=None, transport=None, now=None, max_steps: int = 40,
               round_budget=None, clock=time.time,
               ends: float | None) -> dict:
    """One QA pass over every repository in ``LEDGERSLAB_QA_REPOS``. Each
    repository's result is reported on its own; one failure never stops the rest.
    Their weekly spend was carried before the run began (``carry_others``).
    ``round_budget``: the OpenRouter ledger a no-storage round spends from.
    ``clock``: read again before every request of that round."""
    from . import qa
    targets = parse_targets(env.get("LEDGERSLAB_QA_REPOS", ""), env.get("LEDGERSLAB_REPOSITORY"))
    if not targets:
        return {}
    # Always the Layer, whatever LEDGERSLAB_QA_PROVIDER says for Ledger's Lab: private
    # code never goes through OpenRouter, except in the one round AJ opened (parse_round).
    # Refused, never degraded, when it isn't set up.
    now = time.time() if now is None else now
    round_ = parse_round(env, targets, now)
    if needs_layer(targets, round_):
        require_layer(env)
    repo_usd = float(env.get("LEDGERSLAB_QA_REPO_USD") or DEFAULT_REPO_USD)
    max_prs(repo_usd, per_pr_usd)           # refuses an amount that is no amount
    if app is None or installation is None:
        app, installation = review_app(env)
    fixes = parse_fixes(env.get("LEDGERSLAB_QA_FIXES", ""), targets)
    verify_qa_installation(app, installation, targets, fixes)
    login = app.app()["slug"] + "[bot]"
    out = {}
    for t in targets:
        if stopped and stopped():
            out[t.repo] = [{"status": "stopped"}]
            break
        in_round = round_ is not None and t.repo.lower() == round_.repo
        if in_round and round_.over(now):
            out[t.repo] = [{"status": "the no-storage round is over"}]
            continue
        left_out: list[str] = []
        try:
            if in_round:
                if round_budget is None:
                    raise ValueError("a no-storage round needs the OpenRouter budget")
                from .pilot_spend import pilot_providers
                from .providers import urllib_transport
                providers = pilot_providers(
                    env, round_budget, until_the_deadline(round_, transport or urllib_transport, clock),
                    qa=True, no_storage=True, left_out=left_out)
            else:
                providers = layer_providers(env, budget, "code", transport)
            gh = review_client(app, installation, t.repo)
            if redact is not None:
                redact(gh.secret_values())
            default = gh.get(gh.base).get("default_branch") or "main"
            base = t.base or default
            fix = fixes.get(t.repo.lower())
            tools = fix_tools(app, installation, t.repo, fix, env.get("LEDGERSLAB_TEST_IMAGE") or "",
                              redact=redact, max_steps=max_steps, base=base) if fix else {}
            # Every request is already held to the round's last day (until_the_deadline). A pass
            # that fixes must also push nothing after it: from midnight it counts as stopped.
            halt = (lambda: bool(stopped and stopped()) or round_.over(clock())) if in_round and fix else stopped
            ctx = qa.Context(gh, login, secret, providers,
                             trusted, stopped=halt, gate=gate, per_pr_usd=per_pr_usd,
                             required_check=t.check, check_app=t.app, private=True, pass_usd=repo_usd, lanes=qa.LANES,
                             once=round_.until if in_round and not fix else "", no_storage=in_round,
                             protected=frozenset({base, default}), ends=ends, chain=qa.MAX_CHAIN if fix else 0,
                             fix_fallbacks=qa.FIX_FALLBACKS_PER_PASS if fix else 0, **tools)
            out[t.repo] = qa.run(ctx, base=base)
        except Exception as exc:  # noqa: BLE001  one repository never stops the others
            out[t.repo] = [{"status": "error", "error": type(exc).__name__, "detail": str(exc)[:160]}]
        if left_out:
            out[t.repo].append({"status": "left out: no host that keeps nothing", "models": left_out})
    return out
