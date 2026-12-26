"""Explicitly authorised repository routes and trusted CI policy."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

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
        return f"{self.repository.lower()}#{issue}"


# A repository that moved keeps its history. Ledger's Lab moved from
# AJ78607860 to LedgersLabAI on 24 Dec 2026 and GitHub redirects the old name.
# Current name -> the names it had before, oldest first. Lower case. Fixed
# here, never read from configuration or from anything a record says: a
# repository is the same one only because it is listed.
FORMER_NAMES: dict[str, tuple[str, ...]] = {
    "ledgerslabai/ledgerslab": ("aj78607860/ledgerslab",),
}


def repo_names(repository: str | None) -> frozenset[str]:
    """Every name ``repository`` has had, itself included, in lower case. A
    repository that never moved has one name. The match is exact: no trimming,
    no pattern, so nothing else can pass as it."""
    repo = (repository or "").lower()
    for current, former in FORMER_NAMES.items():
        if repo == current or repo in former:
            return frozenset((current, *former))
    return frozenset({repo})


def same_repo(one: str | None, other: str | None) -> bool:
    """True when both names are one repository: equal, or listed as a move."""
    return bool(one) and bool(other) and other.lower() in repo_names(one)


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


def dispatch_project(slug: str, env=os.environ) -> Project:
    label, prefix, branch, checks = {
        "ledgerslab": ("Ledger’s Lab", "LEDGERSLAB", "main", frozenset({"tests"})),
        "caliber": ("Caliber", "CALIBER", "ledger/core", CALIBER_CHECKS),
        "arena": ("Arena", "ARENA", env.get("ARENA_BASE_BRANCH"),
                  frozenset(s.strip() for s in env.get("ARENA_REQUIRED_CHECKS", "").split(",")
                            if s.strip())),
    }[slug]
    repo = configured_projects(env)[label]
    image = env.get(f"{prefix}_TEST_IMAGE")
    if not repo or not branch or not checks or not image:
        raise ValueError(f"{slug} needs repository access, a base branch, required CI and a test image")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError(f"{prefix}_TEST_IMAGE must be a local immutable Docker image ID")
    return Project(repo, branch, checks, image)
