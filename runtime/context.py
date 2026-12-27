"""A signed, versioned snapshot of the context a task was planned against (#191).

Agents forget between stages and restarts. The snapshot records what the task
stood on: the base commit, the exact issue text (as a digest), the version of
the repository's rules, the revision of every file and test the issue names,
and the issues it refers to. A later stage can compare it with the repository
as it is now (#192).

It holds metadata only: digests, commit and file ids, paths and issue numbers.
Never the issue's words, a prompt or code.

Snapshots are HMAC-signed comments by the runtime's own App on the task's
issue, so they survive a restart, and nobody else's comment is ever read as
one. A signed snapshot that is incomplete, malformed or from another project
is refused, never skipped: an older one must not quietly take its place.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass, fields

from .github_app import AppAuthError
from .handover import SHA, canonical, task_digest
from .projects import history_name
from .scout import named_files

VERSION = 1
# The repository's own rules. One that is absent counts as absent, so adding
# or removing it changes the version too.
POLICY_FILES = ("AGENTS.md", "CLAUDE.md", "docs/AGENTIC_PLATFORM_VISION.md",
                "docs/agent-protocol.md", "docs/collaborators.md")
ENVELOPE = re.compile(r"<!-- ll-context-v1 ([A-Za-z0-9_-]+) ([a-f0-9]{64}) -->")
DIGEST = re.compile(r"[0-9a-f]{64}")
PATH = re.compile(r"[A-Za-z0-9_./-]{1,200}")
REFERENCE = re.compile(r"(?<![\w/&])#(\d{1,9})\b")
MAX_FILES = 60
MAX_DECISIONS = 60
MAX_PAGES = 10


class ContextError(AppAuthError):
    """The context cannot be read or trusted. The caller must not go on without it."""


@dataclass(frozen=True)
class Snapshot:
    version: int
    repo: str
    issue: int
    base: str            # the base branch's exact commit
    issue_digest: str    # the exact title, body, author and repository
    policy_version: str  # one digest over POLICY_FILES at ``base``
    files: dict          # path the issue names -> its revision at ``base``, None when absent
    tests: list          # test files the issue names, or that belong to a file it names
    decisions: list      # issue and pull request numbers the issue refers to


def _is(value, kind) -> bool:
    return type(value) is kind  # exact: True is not an issue number


def _valid(data) -> bool:
    return (_is(data["version"], int) and data["version"] == VERSION
            and _is(data["repo"], str) and _is(data["issue"], int) and data["issue"] > 0
            and _is(data["base"], str) and bool(SHA.fullmatch(data["base"]))
            and all(_is(data[k], str) and bool(DIGEST.fullmatch(data[k]))
                    for k in ("issue_digest", "policy_version"))
            and _is(data["files"], dict) and len(data["files"]) <= MAX_FILES
            and all(PATH.fullmatch(p) and (r is None or _is(r, str) and SHA.fullmatch(r))
                    for p, r in data["files"].items())
            and _is(data["tests"], list) and len(data["tests"]) <= MAX_FILES
            and all(_is(t, str) and PATH.fullmatch(t) for t in data["tests"])
            and _is(data["decisions"], list) and len(data["decisions"]) <= MAX_DECISIONS
            and all(_is(n, int) and n > 0 for n in data["decisions"]))


def parse(data, repo: str, issue: int) -> Snapshot:
    """A snapshot from signed data, or ``ContextError``. Every field must be
    present and well formed, with no other field, for this project and issue."""
    names = {f.name for f in fields(Snapshot)}
    if not isinstance(data, dict) or set(data) != names:
        raise ContextError("context snapshot has missing or unknown fields")
    if not _valid(data):
        raise ContextError("context snapshot is malformed")
    if data["repo"] != history_name(repo) or data["issue"] != issue:
        raise ContextError("context snapshot belongs to another project or issue")
    return Snapshot(**data)


def revisions(gh, base: str) -> dict[str, str]:
    """Every file's revision at an exact commit. A partial list is refused:
    a file missing from it would read as absent."""
    if not SHA.fullmatch(base or ""):
        raise ContextError("context snapshot needs an exact base commit")
    tree = gh.get(f"{gh.base}/git/trees/{base}?recursive=1")
    entries = tree.get("tree") if isinstance(tree, dict) else None
    if not isinstance(entries, list) or tree.get("truncated") is not False:
        raise ContextError("GitHub did not return the repository's complete file list")
    try:
        found = {e["path"]: e["sha"] for e in entries if e["type"] == "blob"}
    except (KeyError, TypeError):
        raise ContextError("GitHub returned an unreadable file list") from None
    if not all(isinstance(s, str) and SHA.fullmatch(s) for s in found.values()):
        raise ContextError("GitHub returned an unreadable file list")
    return found


def _tests_for(paths, present) -> list[str]:
    """Test files among ``paths``, and ``tests/test_<name>.py`` for each other one."""
    out = set()
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        own = path if name.startswith("test_") else f"tests/test_{name.rsplit('.', 1)[0]}.py"
        if own in present:
            out.add(own)
    return sorted(out)


def capture(gh, issue: dict, base: str) -> Snapshot:
    """The context of ``issue`` at the exact commit ``base``. One GitHub read
    and no model call."""
    present = revisions(gh, base)
    body = issue.get("body") or ""
    named = [p for p in named_files(body) if PATH.fullmatch(p)]
    decisions = sorted({int(n) for n in REFERENCE.findall(body)} - {0, issue["number"]})
    if len(named) > MAX_FILES or len(decisions) > MAX_DECISIONS:
        raise ContextError("the issue names too many files or references for one task")
    policy = {path: present.get(path) for path in POLICY_FILES}
    snapshot = Snapshot(
        version=VERSION, repo=history_name(gh.repo), issue=issue["number"], base=base,
        issue_digest=task_digest(gh.repo, issue),
        policy_version=hashlib.sha256(canonical(policy)).hexdigest(),
        files={path: present.get(path) for path in named},
        tests=_tests_for(named, present), decisions=decisions)
    return parse(asdict(snapshot), gh.repo, issue["number"])


class ContextLog:
    """The signed snapshots on one task's issue. The newest one counts."""

    def __init__(self, gh, issue: int, login: str, secret: bytes):
        if len(secret) < 32:
            raise ValueError("context signing secret must be at least 32 bytes")
        self.gh, self.issue, self.login, self.secret = gh, issue, login, secret
        self.path = f"/issues/{issue}/comments"

    def _mac(self, payload: bytes) -> str:
        return hmac.new(self.secret, b"ledgerslab-context-v1\0" + payload, "sha256").hexdigest()

    def save(self, snapshot: Snapshot) -> bool:
        """Sign and post a snapshot. False when the newest one already says the same."""
        data = asdict(snapshot)
        parse(data, self.gh.repo, self.issue)
        if self.load() == snapshot:
            return False
        payload = canonical(data)
        encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        self.gh.write("POST", self.path,
                      {"body": f"<!-- ll-context-v1 {encoded} {self._mac(payload)} -->"})
        return True

    def load(self) -> Snapshot | None:
        """The newest signed snapshot, or None when there has never been one.
        ``ContextError`` when the newest signed one cannot be used, or when the
        issue is too long to be sure which is newest."""
        newest = None
        for page in range(1, MAX_PAGES + 1):
            comments = self.gh.get(f"{self.gh.base}{self.path}?per_page=100&page={page}")
            for comment in comments:
                payload = self._signed(comment)
                newest = payload if payload is not None else newest
            if len(comments) < 100:
                break
        else:
            raise ContextError("context history exceeds the safe pagination limit")
        if newest is None:
            return None
        try:
            data = json.loads(newest)
        except ValueError:
            raise ContextError("context snapshot is malformed") from None
        return parse(data, self.gh.repo, self.issue)

    def _signed(self, comment: dict) -> bytes | None:
        """The payload of a comment this runtime signed; None for any other."""
        if (comment.get("user") or {}).get("login") != self.login:
            return None
        match = ENVELOPE.fullmatch((comment.get("body") or "").strip())
        if not match:
            return None
        encoded, signature = match.groups()
        try:
            payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        except binascii.Error:
            return None
        return payload if hmac.compare_digest(signature, self._mac(payload)) else None
