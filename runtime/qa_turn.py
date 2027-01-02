"""Should this QA pass step aside? Every pass started by a pull request's CI checks every
open pull request, so when a newer one already waits for its turn, this one repeats its work.
On 1 January 2027, 50 such passes were waiting, about four hours of them.

Read only, standard library only: it runs before anything is installed. Any doubt means the
pass runs, as before."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

WORKFLOW = "ledgerslab.yml"
# Left out: a manual run can be for one pull request only, and a scheduled one keeps part of
# its time for other repositories.
COVERS_ALL = ("workflow_run",)
LOOK_AT = 10        # the newest waiting runs to ask about; one that will do QA is enough
ASK_S = 30          # for all the questions together: this pass holds the line while it asks


def read(path: str, token: str, timeout: float, opener=urllib.request.urlopen) -> dict:
    request = urllib.request.Request("https://api.github.com" + path, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with opener(request, timeout=timeout) as reply:
        return json.load(reply)


def newer(repo: str, number: int, get) -> int | None:
    """The newest later run whose ``qa`` job waits for its turn, if there is one. The newest
    never finds another, so the last of any line always does the work."""
    runs = get(f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?status=pending&branch=main&per_page=100")
    later = sorted((r for r in runs["workflow_runs"] if r["run_number"] > number and r["event"] in COVERS_ALL),
                   key=lambda r: -r["run_number"])
    for run in later[:LOOK_AT]:
        jobs = get(f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
        if any(j["name"] == "qa" and j["status"] == "pending" for j in jobs):
            return run["run_number"]
    return None


def in_time(get, clock=time.monotonic):
    """``get``, with ASK_S shared by all its calls. Out of time is a doubt like any other."""
    ends = clock() + ASK_S

    def ask(path: str) -> dict:
        left = ends - clock()
        if left <= 0:
            raise TimeoutError
        return get(path, left)
    return ask


def main(env=os.environ, get=None) -> int:
    found = None
    if env.get("GITHUB_EVENT_NAME") == "workflow_run":       # a scheduled or manual pass covers more
        try:
            get = get or in_time(lambda path, left: read(path, env["GITHUB_TOKEN"], left))
            found = newer(env["GITHUB_REPOSITORY"], int(env["GITHUB_RUN_NUMBER"]), get)
        except Exception as e:  # noqa: BLE001  never a reason to skip
            print(f"Could not read the waiting passes ({type(e).__name__}), so this one runs.")
    if found:
        print(f"Run {found} is newer, waits for its turn and checks every pull request, so this one steps aside.")
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"aside={'yes' if found else ''}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
