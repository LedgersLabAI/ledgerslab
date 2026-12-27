"""A signed, versioned snapshot of the context a task was planned against (#191).

Agents forget between stages and restarts. The snapshot records what the task
stood on: the base commit, the exact issue text (as a digest), the version of
the repository's rules, the revision of every file the issue names, the paths of
the tests that belong to them, the issues it refers to, and the other open pull
requests that change the same files. Before every paid stage ``refresh``
compares it with the repository as it is now (#192): the next agent is told what
changed, and when the comparison cannot be made nothing is paid for.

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
    overlaps: list       # other open pull requests that change one of ``files``


def _is(value, kind) -> bool:
    return type(value) is kind  # exact: True is not an issue number


def _path(value) -> bool:
    """A path inside the repository: never absolute, never climbing out of it."""
    return (_is(value, str) and bool(PATH.fullmatch(value))
            and not value.startswith("/") and ".." not in value.split("/"))


def _valid(data) -> bool:
    return (_is(data["version"], int) and data["version"] == VERSION
            and _is(data["repo"], str) and _is(data["issue"], int) and data["issue"] > 0
            and _is(data["base"], str) and bool(SHA.fullmatch(data["base"]))
            and all(_is(data[k], str) and bool(DIGEST.fullmatch(data[k]))
                    for k in ("issue_digest", "policy_version"))
            and _is(data["files"], dict) and len(data["files"]) <= MAX_FILES
            and all(_path(p) and (r is None or _is(r, str) and SHA.fullmatch(r))
                    for p, r in data["files"].items())
            and _is(data["tests"], list) and len(data["tests"]) <= MAX_FILES
            and all(_path(t) for t in data["tests"])
            and all(_is(data[k], list) and len(data[k]) <= MAX_DECISIONS
                    and all(_is(n, int) and n > 0 for n in data[k])
                    for k in ("decisions", "overlaps")))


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


def _pages(gh, path: str) -> list:
    """Every item of a GitHub list, or ``ContextError``: never part of it."""
    items = []
    for page in range(1, MAX_PAGES + 1):
        batch = gh.get(f"{gh.base}{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        if not isinstance(batch, list):
            raise ContextError("GitHub returned an unreadable list")
        items += batch
        if len(batch) < 100:
            return items
    raise ContextError("a GitHub list exceeds the safe pagination limit")


def overlapping(gh, paths, own: str | None = None) -> list[int]:
    """Open pull requests, other than the one from branch ``own``, that change
    one of ``paths``. A renamed file counts under both of its names."""
    wanted, found = set(paths), set()
    if not wanted:
        return []
    try:
        for pr in _pages(gh, "/pulls?state=open"):
            # A fork may use the same branch name: only this repository's is the task's own.
            source = (pr["head"].get("repo") or {}).get("full_name") or ""
            if own and pr["head"]["ref"] == own and history_name(source) == history_name(gh.repo):
                continue
            for item in _pages(gh, f"/pulls/{pr['number']}/files"):
                if wanted & {item["filename"], item.get("previous_filename")}:
                    found.add(pr["number"])
                    break
    except (KeyError, TypeError, AttributeError):
        raise ContextError("GitHub returned an unreadable pull request") from None
    if len(found) > MAX_DECISIONS:
        raise ContextError("too many open pull requests change this task's files")
    return sorted(found)


def capture(gh, issue: dict, base: str, own: str | None = None) -> Snapshot:
    """The context of ``issue`` at the exact commit ``base``. ``own`` is the
    task's own branch. GitHub reads only, no model call."""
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
        tests=_tests_for(named, present), decisions=decisions,
        overlaps=overlapping(gh, named, own))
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
        if self.load() == snapshot:
            return False
        self.write(snapshot)
        return True

    def write(self, snapshot: Snapshot) -> None:
        data = asdict(snapshot)
        parse(data, self.gh.repo, self.issue)
        payload = canonical(data)
        encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        self.gh.write("POST", self.path,
                      {"body": f"<!-- ll-context-v1 {encoded} {self._mac(payload)} -->"})

    def load(self) -> Snapshot | None:
        """The newest signed snapshot, or None when there has never been one."""
        snapshots = self.read()
        return snapshots[-1] if snapshots else None

    def read(self) -> list[Snapshot]:
        """Every signed snapshot, oldest first. ``ContextError`` when one of
        them cannot be used, or when the issue is too long to read in full."""
        found = []
        for page in range(1, MAX_PAGES + 1):
            comments = self.gh.get(f"{self.gh.base}{self.path}?per_page=100&page={page}")
            for comment in comments:
                payload = self._signed(comment)
                if payload is not None:
                    found.append(payload)
            if len(comments) < 100:
                break
        else:
            raise ContextError("context history exceeds the safe pagination limit")
        try:
            return [parse(json.loads(payload), self.gh.repo, self.issue) for payload in found]
        except ValueError:
            raise ContextError("context snapshot is malformed") from None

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


def changes(planned: Snapshot, now: Snapshot) -> list[str]:
    """What differs between two snapshots, in the runtime's own words: commit
    ids, paths and numbers only."""
    out = []
    if now.issue_digest != planned.issue_digest:
        out.append("the issue was edited: work to its current text")
    if now.policy_version != planned.policy_version:
        out.append("the repository's rules changed: read AGENTS.md again")
    if now.base != planned.base:
        out.append(f"the base branch moved from {planned.base[:12]} to {now.base[:12]}")
    for path in sorted({*planned.files, *now.files}):
        if planned.files.get(path) != now.files.get(path):
            out.append(f"{path} changed on the base branch")
    for path in sorted(set(planned.tests) ^ set(now.tests)):
        out.append(f"{path} was {'added' if path in now.tests else 'removed'}")
    for number in sorted(set(now.overlaps) - set(planned.overlaps)):
        out.append(f"open pull request #{number} now changes the same files")
    return out


def refresh(gh, log: ContextLog, issue: dict, base: str, own: str | None = None) -> list[str]:
    """Bring the task's context up to date before a paid stage, and return what
    has changed since the task was planned (its first snapshot), so an agent
    that joins late hears all of it. Always compared with the repository as it
    is now, never with a saved answer. Any failure raises: the caller pays for
    nothing."""
    now = capture(gh, issue, base, own)
    earlier = log.read()
    if not earlier or earlier[-1] != now:
        log.write(now)
    return changes(earlier[0], now) if earlier else []


def brief(changed: list[str]) -> str:
    """The note an agent gets when its task's context has moved."""
    if not changed:
        return ""
    return ("CONTEXT CHANGED SINCE THIS TASK WAS PLANNED (checked just now by the runtime). "
            "Check your work against it:\n" + "\n".join(f"- {line}" for line in changed))
