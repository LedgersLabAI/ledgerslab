"""Explicitly authorised repository routes and trusted CI policy."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

# This repository's own tests, four files at a time: one at a time they take over 11 of the
# 15 minutes a run may have. The test image (.github/pilot-requirements.txt) has pytest-xdist.
OWN_TESTS = "python -m pytest -q -p no:cacheprovider --numprocesses=4 --dist=loadfile"

CALIBER_CHECKS = frozenset({"test (sqlite)", *(f"test (postgres {i} of 3)" for i in range(3))})


@dataclass(frozen=True)
class Project:
    repository: str
    base_branch: str
    checks: frozenset[str]
    test_image: str | None = None
    # A connected repository's own test command (mission settings). None: Python's pytest.
    test_command: str | None = None

    def key(self, issue: int) -> str:
        return f"{history_name(self.repository)}#{issue}"


# A repository that moved keeps its history under the name it had when that
# history began (AJ, 26 Dec 2026: "treat the new address as the same project
# under the old name"). Ledger's Lab moved from AJ78607860 to LedgersLabAI on
# 24 Dec 2026; GitHub redirects the old name. Fixed here, never read from
# configuration or from a record. API calls use the current name; every stored
# key, digest and signed identity uses the history name, so nothing recorded
# before the move is renamed, migrated or recomputed.
HISTORY_NAMES: dict[str, str] = {
    "ledgerslabai/ledgerslab": "aj78607860/ledgerslab",
}


def history_name(repository: str | None) -> str:
    """The name ``repository``'s history is kept under, lower case. Exact match
    only: nothing else can pass as a listed repository."""
    repo = (repository or "").lower()
    return HISTORY_NAMES.get(repo, repo)


def same_repo(one: str | None, other: str | None) -> bool:
    """True when both names are one repository: equal, or a listed move."""
    return bool(one) and bool(other) and history_name(one) == history_name(other)


def configured_projects(env=os.environ) -> dict[str, str | None]:
    result = {}
    for name, prefix in (("Ledger’s Lab", "LEDGERSLAB"), ("Caliber", "CALIBER"),
                         ("Arena", "ARENA")):
        repo = env.get(f"{prefix}_REPOSITORY") if (
            prefix != "ARENA" or env.get("ARENA_AUTHORISED") == "true") else None
        if repo and not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo):
            raise ValueError(f"Invalid {prefix}_REPOSITORY")
        result[name] = repo or None
    return result


def dispatch_project(slug: str, env=os.environ, *, require_image: bool = True) -> Project:
    """``require_image=False`` is only for a job that runs no repository code
    (QA's free status update): it builds no test image to name."""
    label, prefix, branch, checks = {
        "ledgerslab": ("Ledger’s Lab", "LEDGERSLAB", "main", frozenset({"tests"})),
        "caliber": ("Caliber", "CALIBER", "ledger/core", CALIBER_CHECKS),
        "arena": ("Arena", "ARENA", env.get("ARENA_BASE_BRANCH"),
                  frozenset(s.strip() for s in env.get("ARENA_REQUIRED_CHECKS", "").split(",")
                            if s.strip())),
    }[slug]
    repo = configured_projects(env)[label]
    image = env.get(f"{prefix}_TEST_IMAGE")
    if not repo or not branch or not checks:
        raise ValueError(f"{slug} needs repository access, a base branch and required CI")
    if not image and not require_image:
        return Project(repo, branch, checks, None)
    if not image:
        raise ValueError(f"{slug} needs a test image ({prefix}_TEST_IMAGE)")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError(f"{prefix}_TEST_IMAGE must be a local immutable Docker image ID")
    return Project(repo, branch, checks, image, OWN_TESTS if slug == "ledgerslab" else None)
