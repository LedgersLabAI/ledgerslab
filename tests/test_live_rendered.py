"""The Live screen in a real browser: reports stored by the real ``store``, read back through the real state.

Needs Playwright and Chrome, and is skipped where either is absent, like tests/test_jarvis_rendered.py."""
import json
import os
import time

import pytest

from runtime import qa_progress
from tests.test_qa_runs_rendered import playwright, pytestmark, screen, shows  # noqa: F401

SIDE, NUMBER = ".lv-side", ".lv-num"


def report(page, run_id, lanes, ago=0, steps=(), seq=1, **run):
    at = time.time() - ago
    whole = {"started": at - 100, "stage_started": at - 90, "stage": "Working on pull requests", "reason": "", "status": "running", "outcome": "",
             "run_timeout": 3000, "dropped": 0, "job_repo": "owner/repo", "job_id": run_id.split("-")[-1], "rev": seq, **run}
    lane = {"repo": "owner/repo", "pr": 12, "part": "", "vendor": "", "vendor_started": at - 70, "started": at - 80, "stage_started": at - 70, "stage": "Review", "reason": "Waiting for a model’s reply",
            "status": "running", "outcome": "", "wait_timeout": 120, "request_timeout": 600, "rev": seq}
    step = {"n": seq, "at": at, "repo": "owner/repo", "pr": 12, "part": "", "vendor": "", "stage": "Review", "reason": "", "status": "running", "outcome": ""}
    qa_progress.store(page.db, {"kind": "qa_progress", "v": 3, "run_id": run_id, "seq": seq, "sent": at, "run": whole,
                                "lanes": [{**lane, **x} for x in lanes], "steps": [{**step, "n": seq + i, **x} for i, x in enumerate(steps)]}, now=at)


SHARED = [{"reason": "Three agents review it in parts"}, {"part": "1", "vendor": "x-ai"}, {"part": "2", "vendor": "google"}, {"part": "fit", "vendor": "openai"}]


def shot(page, name):
    if os.environ.get("LIVE_SHOTS"):
        page.wait_for_timeout(3000)
        page.screenshot(path=f"{os.environ['LIVE_SHOTS']}/{name}.png")


def threads(page):
    """How much light there is in the threads' picture: none, when nothing is drawn."""
    return page.evaluate("""() => { const c = document.querySelector('.lv-flow'); if (!c.width) return 0;
        const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 20) n++; return n; }""")


def unlit(page):
    """The threads that should be there by their places, but have no light where they start: each card's right edge, and the left of each AI at work."""
    return page.evaluate("""() => { const c = document.querySelector('.lv-flow'), b = c.getBoundingClientRect(), k = c.width / b.width, g = c.getContext('2d'), out = [];
        const lit = (x, y, w, h) => { const d = g.getImageData((x - b.left) * k, (y - b.top) * k, w * k, h * k).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 20) n++; return n > 12; };
        document.querySelectorAll('.lv-job:not(.gone)').forEach((e) => { const r = e.getBoundingClientRect(); if (!lit(r.right + 8, r.top + r.height / 2 - 14, 40, 28)) out.push(e.dataset.j); });
        document.querySelectorAll('.lv-a.on').forEach((e) => { const r = e.querySelector('.p').getBoundingClientRect(); if (!lit(r.left - 55, r.top + r.height / 2 - 20, 40, 40)) out.push(e.textContent); });
        return out; }""")


def test_every_agent_on_a_shared_job_is_named_and_has_its_own_thread(screen):
    page = screen
    report(page, "qa-1", SHARED + [{"pr": 13, "stage": "Fix", "reason": "A model is writing and testing the fix", "vendor": "deepseek"}],
           steps=[{"part": "1", "vendor": "x-ai", "reason": "Waiting for a model’s reply"}])
    page.goto(page.base + "/#/live")
    seen = shows(page, SIDE, "Pull request 12")
    assert all(x in seen for x in ("Grok", "Part 1", "Gemini", "Part 2", "GPT", "Across all parts", "3 agents on it now", "QA fix", "DeepSeek"))
    assert "job" in page.inner_text(NUMBER) and "5 agents working" in page.inner_text(NUMBER)      # the fifth is on a task of the test's own
    assert page.locator(".lv-a.on").count() == 5
    page.wait_for_timeout(2600)
    assert threads(page) > 2000
    page.emulate_media(reduced_motion="reduce")                           # every thread whole, and still
    page.wait_for_timeout(1500)
    assert unlit(page) == []
    page.emulate_media(reduced_motion="no-preference")
    joined = [x for x in page.get_attribute(".lv-stage", "data-threads").split(" ") if "owner/repo" in x]
    assert sorted(joined) == sorted([*(f"{way}:qa:owner/repo#{n}@qa-1:{who}" for n, team in ((12, ("xai", "google", "openai")), (13, ("deepseek",))) for way, who in [("in", ""), *(("out", v) for v in team)])])
    shot(page, "desk")
    page.click(SIDE + " .lv-job:has-text('Pull request 12')")            # one job: who is on it, and what it did
    seen = shows(page, SIDE, "Who is on it")
    assert "Putting it together" in seen and "Grok, part 1: waiting for a model’s reply" in seen and "Pull request 13" not in seen
    assert "3" in page.inner_text(NUMBER) and "agents on this job" in page.inner_text(NUMBER)
    assert page.locator(SIDE + " a[href='https://github.com/owner/repo/issues/12']").count() == 1
    shot(page, "desk-job")
    page.click(SIDE + " .lv-back")
    shows(page, SIDE, "Pull request 13")
    page.click("#fclose")                                                 # leaving puts the globe and the window back
    page.wait_for_function("() => !document.getElementById('space').classList.contains('live')")


def test_an_agent_that_was_not_named_is_still_counted(screen):
    page = screen
    report(page, "qa-1", [{}, {"part": "1", "vendor": "x-ai"}, {"part": "2"}])
    page.goto(page.base + "/#/live")
    shows(page, SIDE, "Pull request 12")
    assert "at least" in page.inner_text(NUMBER)
    page.click(SIDE + " .lv-job:has-text('Pull request 12')")
    shows(page, SIDE, "Who is on it")
    assert page.inner_text(NUMBER).startswith("2") and "1 not named" in page.inner_text(NUMBER)


def test_a_job_that_stopped_reporting_is_not_running_and_an_end_is_not_a_pass(screen):
    page = screen
    report(page, "qa-2", [{"vendor": "x-ai"}], ago=300)
    report(page, "qa-3", [{"pr": 14, "status": "ended", "outcome": "fix_pushed"}], status="completed", outcome="worked",
           steps=[{"pr": 14, "vendor": "openai", "status": "ended", "outcome": "fix_pushed"}])
    page.goto(page.base + "/#/live")
    seen = shows(page, SIDE, "Lost touch")
    assert "It may have stopped" in seen and "Fix pushed, not reviewed yet" in seen
    assert page.locator(".lv-job:not(.gone):has-text('Pull request 12')").count() == 0 and page.locator(".lv-a.on").count() <= 1       # only the test's own task
    assert page.locator(".lv-row strong.good").count() == 0
    shot(page, "desk-lost")


def test_unknown_is_never_shown_as_nothing(screen):
    page = screen
    change = {}

    def changed(route):
        body = route.fetch().json()
        body.update(change)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/api/jarvis/state", changed)
    change.update(tasks=[], runs=[], projects=[{"name": "Repo", "repository": "owner/repo", "status": "connected", "fetched_at": 1, "actions": "ok"}])
    page.goto(page.base + "/#/live")
    assert "Nothing is running" in shows(page, SIDE, "Nothing is running") and page.inner_text(NUMBER).startswith("0")
    shot(page, "desk-quiet")
    change["projects"] = [{"name": "Repo", "repository": "owner/repo", "status": "connected", "fetched_at": 1, "actions": "unavailable"}]
    shows(page, SIDE, "Repo’s jobs can’t be read from GitHub")
    assert page.inner_text(NUMBER).startswith("?") and "Nothing is running" not in page.inner_text(SIDE)
    change["projects"] = [{"name": "Repo", "repository": "owner/repo", "status": "connected", "fetched_at": 1, "actions": "ok"}, {"name": "Shut", "repository": "owner/shut", "status": "not authorised"}]
    shows(page, SIDE, "Nothing is running in the connected projects")
    assert page.inner_text(NUMBER).startswith("0") and "in connected projects" in page.inner_text(NUMBER)
    shot(page, "desk-shut")
    change["projects"] = change["projects"][:1]
    page.wait_for_function("() => !document.querySelector('.lv-num').innerText.includes('connected')")
    assert page.inner_text(NUMBER).startswith("0")                        # known again, so what follows is the lost connection's doing
    page.unroute("**/api/jarvis/state")
    page.route("**/api/jarvis/state", lambda r: r.abort())
    page.evaluate("() => { const now = Date.now; Date.now = () => now() + 120000; }")
    assert "Nothing is running" not in shows(page, SIDE, "Connection lost") and page.inner_text(NUMBER).startswith("?")


def test_it_opens_by_asking_and_fits_a_phone_in_both_themes(screen):
    page = screen
    report(page, "qa-1", SHARED)
    page.goto(page.base + "/#/dashboard")
    page.wait_for_selector("#minis >> text=Live")
    shot(page, "home")
    page.evaluate("() => { const t = document.getElementById('ask-text'); t.value = 'what are you working on now?'; t.form ? t.form.requestSubmit() : null; }")
    page.wait_for_url("**/#/live")
    shows(page, SIDE, "Pull request 12")
    over = "() => { const s = document.querySelector('.lv-side'), r = s.getBoundingClientRect().right; return [...s.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > r + 1).map((e) => e.className + ':' + e.textContent); }"
    for theme, width, height in (("dark", 1100, 800), ("dark", 820, 1100), ("dark", 390, 844), ("light", 390, 844)):
        page.evaluate("(t) => { document.documentElement.dataset.theme = t; }", theme)
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("() => document.querySelector('#win').getBoundingClientRect().right <= innerWidth")      # once the window has finished moving
        shot(page, f"{theme}{width}")
        assert page.evaluate(over) == [], (theme, width)
    page.set_viewport_size({"width": 1440, "height": 950})
    shot(page, "desk-light")


def test_with_less_motion_the_threads_stand_still(screen):
    page = screen
    page.emulate_media(reduced_motion="reduce")
    report(page, "qa-1", SHARED)
    page.goto(page.base + "/#/live")
    shows(page, SIDE, "Pull request 12")
    page.wait_for_timeout(1500)
    look = "() => document.querySelector('.lv-flow').toDataURL()"
    one = page.evaluate(look)
    assert threads(page) > 2000
    page.wait_for_timeout(400)
    assert page.evaluate(look) == one


def test_a_job_you_confirm_opens_it_with_that_job_first(screen):
    page = screen

    def busy(route):                                                      # another job is waiting already
        body = route.fetch().json()
        body["runs"] = [{"id": 1, "run": 1, "workflow": "bench", "name": "bench", "status": "queued", "issue": None, "project": body["projects"][0]["name"]}]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/api/jarvis/state", busy)
    page.goto(page.base + "/#/dashboard")
    page.wait_for_selector("#minis >> text=Live")
    say = "(words) => { const t = document.getElementById('ask-text'); t.value = words; t.form.requestSubmit(); }"
    page.evaluate(say, "create a task: fix the wording in Settings")
    page.wait_for_selector("#acts button >> text=Yes")
    page.evaluate(say, "yes")
    page.wait_for_url("**/#/live")
    seen = shows(page, SIDE, "You just asked for this")
    assert seen.index("Waiting to start") < seen.index("Task 50") < seen.index("Comparing AI models")


def test_a_qa_run_you_confirm_opens_it_too(screen):
    page = screen
    answer = {"reply": "Start QA on owner/repo?", "proposal": {"token": "t", "summary": "Start QA", "kind": "qa_deploy"}}
    page.route("**/api/jarvis/command", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(answer)))
    page.route("**/api/jarvis/confirm", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "message": "QA is starting.", "repository": "owner/repo", "only": None})))
    page.goto(page.base + "/#/dashboard")
    page.wait_for_selector("#minis >> text=Live")
    say = "(words) => { const t = document.getElementById('ask-text'); t.value = words; t.form.requestSubmit(); }"
    page.evaluate(say, "run QA on owner/repo")
    page.wait_for_selector("#acts button >> text=Yes")
    page.evaluate(say, "yes")
    page.wait_for_url("**/#/live")
    assert "QA on repo" in shows(page, SIDE, "You just asked for this")
