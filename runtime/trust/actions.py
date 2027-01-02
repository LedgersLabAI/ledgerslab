"""What each thing an agent can do is called, and its class (#301).

The name comes from the request itself, never from what an agent says about it. Anything
that isn't here has no name, so it is for a person to decide.
"""
from __future__ import annotations

import re

from .records import ActionClass, classify

R, V, C, H = ActionClass.READ, ActionClass.REVERSIBLE, ActionClass.CONSEQUENTIAL, ActionClass.HUMAN_ONLY

CLASSES = {
    # an agent's own checkout
    "file.read": R, "file.write": V, "tests.run": V, "branch.push": V, "branch.create": V, "branch.restore": C,
    # GitHub
    "github.read": R, "issue.create": V, "issue.comment": V, "issue.close": V, "label.add": V, "label.remove": V,
    "hold.clear": C, "pull_request.open": V, "pull_request.review": V,
    "pull_request.merge_staging": C, "pull_request.merge": H,                  # only a person merges into main (QH-3)
    "pull_request.approve": H,
    "commit_status.set": V, "status_comment.edit": V, "reviewer.request": V,
    # money for models
    "model.call": C,
    # Quadrahelm, for a signed-in person
    "suggestion.dismiss": V, "work.stop": C, "qa.deploy": C, "qa.state": C, "control.change": H,
}

GITHUB = (
    ("POST", r"/pulls", "pull_request.open"),
    ("POST", r"/pulls/\d+/reviews", "pull_request.review"),
    ("POST", r"/pulls/\d+/requested_reviewers", "reviewer.request"),
    ("PUT", r"/pulls/\d+/merge", "pull_request.merge_staging"),        # the client refuses any other branch
    ("POST", r"/issues", "issue.create"),
    ("PATCH", r"/issues/\d+", "issue.close"),
    ("POST", r"/issues/\d+/comments", "issue.comment"),
    ("PATCH", r"/issues/comments/\d+", "status_comment.edit"),
    ("POST", r"/issues/\d+/labels", "label.add"),
    ("DELETE", r"/issues/\d+/labels/(needs-human|needs-aj|hold)", "hold.clear"),
    ("DELETE", r"/issues/\d+/labels/[\w%:.-]+", "label.remove"),
    ("POST", r"/statuses/[0-9a-f]{40}", "commit_status.set"),
    ("POST", r"/git/refs", "branch.create"),
    ("PATCH", r"/git/refs/heads/agent/issue-\d+", "branch.restore"),
)
TOOLS = {"list": "file.read", "read": "file.read", "search": "file.read", "write": "file.write",
         "replace": "file.write", "run_tests": "tests.run"}
QUADRAHELM = {"create_task": "issue.create", "comment": "issue.comment", "add_label": "label.add",
              "remove_label": "hold.clear", "dismiss_proposal": "suggestion.dismiss", "master_stop": "work.stop",
              "qa_deploy": "qa.deploy", "qa_state": "qa.state"}
UNKNOWN = "unknown.action"


def github(method: str, path: str, body=None) -> str:
    """The name of one request to a repository. ``path`` starts after the repository."""
    if method == "POST" and path.endswith("/reviews") and (body or {}).get("event") not in ("COMMENT", None):
        return "pull_request.approve"            # or a request for changes: a verdict
    if method in ("GET", "HEAD"):
        return "github.read"
    return next((name for verb, pattern, name in GITHUB if verb == method and re.fullmatch(pattern, path)), UNKNOWN)


def class_of(name: str) -> ActionClass:
    """Our class for an action. A name we don't know is for a person, and paying is prohibited."""
    return classify(name, CLASSES.get(name))
