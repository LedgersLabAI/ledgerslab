"""QA's findings on the exact lines of the change (docs/pr-review-guide.md).

The signed comment keeps the full table and stays the record. This adds a plain
GitHub review (``COMMENT``, never an approval or a request for changes) with the
blocking findings beside the code. GitHub refuses a whole review when one line is
not in the diff, so each line is checked against the diff first."""
from __future__ import annotations

import re

MAX_LINES = 10
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def right_lines(patch: str) -> set:
    """Line numbers of the new version that the diff shows (added or context)."""
    out, n = set(), None
    for row in (patch or "").splitlines():
        if hunk := HUNK.match(row):
            n = int(hunk[1])
        elif n is not None and not row.startswith(("-", "\\")):
            out.add(n)
            n += 1
    return out


def comments(items: list, files: list, safe, blocking: tuple) -> list:
    where = {f["filename"]: right_lines(f.get("patch")) for f in files}
    out = []
    for i in items:
        if i["severity"] not in blocking or i.get("line") not in where.get(i.get("file"), ()):
            continue
        body = f"**{safe(i['severity'])}** · `{safe(i['id'])}` · {safe(i['problem'])}"
        if i.get("fix"):
            body += f"\n\nSuggested fix: {safe(i['fix'])}"
        if i.get("disputed"):
            body += f"\n\nDisputed by the findings check: {safe(i['disputed'])}"
        out.append({"path": i["file"], "line": i["line"], "side": "RIGHT", "body": body})
    return out[:MAX_LINES]


def post(ctx, n: int, head: str, items: list, files: list) -> int:
    """How many findings were put on their lines. Never raises: the table has them all."""
    from . import qa
    try:
        found = comments(items, files, qa.safe, qa.BLOCKING)
        if not found:
            return 0
        ctx.gh.write("POST", f"/pulls/{n}/reviews", {
            "commit_id": head, "event": "COMMENT", "comments": found,
            "body": f"Quadrahelm QA: {len(found)} finding(s) on their lines. The full review of {head[:7]} is in "
                    "the QA comment."})
        return len(found)
    except Exception as exc:  # noqa: BLE001
        ctx.events.append({"pr": n, "line_comments": "not posted", "why": type(exc).__name__})
        return 0
