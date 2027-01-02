"""Connecting a repository and starting QA on it by asking (runtime/jarvis_qa.py). GitHub is
the same pretend one as in test_qa_deploy.

Keeps FB-G: nothing is sent, and nothing can be spent, before the operator confirms an order
that names the repository and the most it can cost.
"""
import json
from types import SimpleNamespace

import pytest

from runtime import jarvis_qa as jq
from runtime.jarvis_commands import respond
from tests.test_jarvis import make_jarvis
from tests.test_qa_deploy import REPO, pem, pull, world  # noqa: F401  fixtures

HEARD = "Quadra HAM, I wanna connect to a repository. For instance, let's connect to Calibre repository. Are you able to do that for me?"


@pytest.fixture
def jarvis(tmp_path, world):  # noqa: F811
    j, _ = make_jarvis(tmp_path)
    j.missions, j.qa_deploy = world.missions, world.host
    return j


def ask(j, text, **context):
    return respond(j, text, context, can_write=True, owner="me")


def confirm(j, res):
    return j.execute(res["proposal"]["token"], owner="me")


@pytest.mark.parametrize("text, do, name", [
    (HEARD, "connect", "Calibre"),
    ("how do I connect a GitHub repository?", "connect", ""),
    ("connect GitHub", "connect", ""),
    ("can you connect my GitHub account", "connect", ""),
    ("connect the repository acme/app please", "connect", "acme/app"),
    ("add a repo called billing-api", "connect", "billing-api"),
    ("connect to any GitHub repository and start doing QA", "connect", ""),
    ("run QA on Caliber", "start", "Caliber"),
    ("start doing Q&A on the TB assistant repository", "start", "TB assistant"),
    ("run the QA agent on acme/app, every pull request, at most $2 each", "start", "acme/app"),
    ("run QA on pull request 12 of acme/app", "start", "acme/app"),
    ("run QA on every pull request of acme/app", "start", "acme/app"),
    ("run QA on acme/add-on, please", "start", "acme/add-on"),
    ("run QA on acme/app not on every one", "start", "acme/app"),
    ("run QA on acme/reviews", "start", "acme/reviews"),
    ("connect to the acme/the-project repository", "connect", "acme/the-project"),
    ("run QA on my-app", "start", "my-app"),
    ("Can you get QA running on acme/app?", "start", "acme/app"),
    ("have QA check acme/app", "start", "acme/app"),
    ("I want QA on Caliber", "start", "Caliber"),
    ("QA something for acme/app", "unsure", "acme/app"),
    ("pause QA on acme/why", "paused", "acme/why"),
    ("run QA on who/never", "start", "who/never"),
    ("start QA", "start", ""),
    ("pause QA on Caliber", "paused", "Caliber"),
    ("resume the QA agent on acme/app.", "on", "acme/app"),
])
def test_what_is_asked_for(text, do, name):
    asked = jq.understood(text, {})
    assert (asked["do"], asked["name"]) == (do, name)


@pytest.mark.parametrize("text", [
    "don't connect to Caliber", "why can't you connect to the Caliber repository?", "did you connect the repository?",
    "is the repository connected?", "what did QA find on 422?", "pause #12", "show the repositories", "what needs me?",
    "yesterday we had to run QA on acme/app", "can you tell me if I need QA on acme/app", "QA results for acme/app",
    "merge acme/app once QA passes", "what is QA doing on acme/app?",
    "who connected the GitHub repository?", "I'd rather not run QA on acme/app", "no need to run QA on acme/app",
    "should I run QA on acme/app", "what happens if I run QA on acme/app", "add the app to my favourites", "link the app in the notes",
])
def test_what_is_not_an_order_is_left_alone(text):
    assert jq.understood(text, {}) is None


def test_a_name_finds_its_repository_and_never_guesses_between_two():
    repos = [{"repository": r} for r in ("acme/caliber-app", "acme/TB-Travel-Assistant", "acme/site", "other/site", "acme/caliber-app-old")]
    names = lambda said: [r["repository"] for r in jq.find(said, repos)]  # noqa: E731
    assert names("TB assistant") == ["acme/TB-Travel-Assistant"] and names("caliber app") == ["acme/caliber-app"]
    assert names("Calibre") == ["acme/caliber-app", "acme/caliber-app-old"]
    assert names("site") == ["acme/site", "other/site"] and names("other/site") == ["other/site"]
    repos = [{"repository": r} for r in ("acme/caliber", "other/calibre-docs")]
    assert names("Calibre") == ["acme/caliber", "other/calibre-docs"]        # one has the word, the other sounds like it
    assert names("caliber") == ["acme/caliber"] and names("calibre docs") == ["other/calibre-docs"]
    repos = [{"repository": "acme/sight"}]
    assert names("site") == ["acme/sight"] and names("suite") == []       # the same sound, spelt otherwise
    repos = [{"repository": r} for r in ("acme/sight", "other/sight")]
    assert names("site") == ["acme/sight", "other/sight"]
    assert names("payroll") == [] and names("") == []


def test_asking_connects_proposes_one_pull_request_and_deploys_only_on_yes(jarvis, world):  # noqa: F811
    world.gh.pulls[4] = pull(4)
    res = ask(jarvis, "connect to the acme app repository")
    assert "acme/app is connected" in res["reply"] and "number 3" in res["reply"] and "at most $3." in res["reply"]
    assert res["proposal"] and world.gh.orders == []                # proposed, nothing sent
    done = confirm(jarvis, res)
    assert done["ok"] and "starts within a few minutes" in done["message"]
    [on] = world.host.status()["deployments"]
    assert (on["only"], on["mode"], on["per_pr_usd"], on["weekly_usd"], on["check"]) == (3, "review", 3, 3, "tests")
    assert on["actor"] == jq.ACTOR
    with pytest.raises(PermissionError):
        confirm(jarvis, res)                                          # one yes, one order

    world.at += 1
    again = ask(jarvis, "run QA on acme/app")
    assert "already running" in again["reply"] and not again["proposal"] and again["ui"] == [{"do": "qa", "step": 0, "repo": None}]
    wider = ask(jarvis, "run QA on every pull request of acme/app, at most $2 each")
    assert "$2 on each, and $20 a week" in wider["reply"]
    assert confirm(jarvis, wider)["ok"]
    [on] = world.host.status()["deployments"]
    assert on["only"] is None and (on["per_pr_usd"], on["weekly_usd"]) == (2, 20)

    world.at += 1
    assert confirm(jarvis, ask(jarvis, "pause QA on app"))["ok"] and world.host.status()["deployments"][0]["state"] == "paused"
    world.at += 1
    assert confirm(jarvis, ask(jarvis, "resume QA on app"))["ok"] and world.host.status()["deployments"][0]["state"] == "on"


def test_somebody_who_is_not_signed_in_gets_nothing(jarvis, world):  # noqa: F811
    res = respond(jarvis, "run QA on acme/app", {}, can_write=False)
    assert "signed in as the administrator" in res["reply"] and not res["proposal"] and "acme" not in res["reply"]
    for text in ("pause QA on acme/app", "run QA on payroll", "connect to the app repository"):
        res = respond(jarvis, text, {}, can_write=False)
        assert "signed in as the administrator" in res["reply"] and "acme" not in res["reply"] and not res["ui"]


def test_the_question_which_one_takes_a_name_as_its_answer(jarvis):
    first = ask(jarvis, "how do I connect a GitHub repository?")
    assert first["reply"].endswith(jq.WHICH) and first["ui"] == [{"do": "qa", "step": 2, "repo": None}]
    recent = [{"who": "you", "text": "connect"}, {"who": "it", "text": first["reply"], "question": first["question"]}]
    assert ask(jarvis, "the app one", recent=recent)["proposal"]["kind"] == "qa_deploy"
    assert ask(jarvis, "the app one")["proposal"] is None              # the same words alone are no order
    recent.append({"who": "it", "text": "Nothing needs you."})
    assert ask(jarvis, "the app one", recent=recent)["proposal"] is None     # nor after another answer


def test_what_only_a_person_can_do_opens_the_page_there(jarvis, world):  # noqa: F811
    res = ask(jarvis, HEARD)
    assert "doesn't share a repository called Calibre" in res["reply"] and res["ui"][0]["step"] == 1 and not res["proposal"]
    res = ask(jarvis, "run QA on acme/app and fix what it finds")
    assert res["ui"] == [{"do": "qa", "step": 2, "repo": REPO}] and "command that runs your tests" in res["reply"]
    world.gh.perms["pull_requests"] = "read"
    res = ask(jarvis, "run QA on acme/app")
    assert "needs more access" in res["reply"] and res["ui"] == [{"do": "qa", "step": 2, "repo": REPO}] and not res["proposal"]
    world.gh.installed = False
    res = ask(jarvis, "run QA on acme/app")
    assert "GitHub isn't connected yet" in res["reply"] and res["ui"][0]["step"] == 1


def test_it_says_no_in_plain_words(jarvis, world, monkeypatch):  # noqa: F811
    assert "no open pull request 99" in ask(jarvis, "run QA on pull request 99 of acme/app")["reply"]
    assert "at most $10" in ask(jarvis, "run QA on acme/app with a limit of $500")["reply"]
    assert "isn't deployed" in ask(jarvis, "pause QA on acme/app")["reply"]
    monkeypatch.setattr(jarvis, "stop_switch", lambda: {"on": True, "told GitHub": None})
    res = ask(jarvis, "run QA on acme/app")
    assert "kill switch is on" in res["reply"] and res["ui"] == [{"do": "section", "section": "admin"}]
    monkeypatch.undo()
    res = ask(jarvis, "run QA on acme/app")
    world.gh.down = True
    assert confirm(jarvis, res)["message"].startswith("Not done")
    res = ask(jarvis, "run QA on acme/app")
    assert res["reply"].endswith("Nothing was started.") and not res["proposal"]
    jarvis.qa_deploy = None
    assert "isn't set up" in ask(jarvis, "connect a repository")["reply"]


def test_a_task_about_it_and_the_emergency_stop_are_never_read_as_this(jarvis):
    for text in ("create a task: connect the repository acme/app to QA", "stop everything and run QA on acme/app"):
        res = ask(jarvis, text)
        assert (res["proposal"] or {}).get("kind") not in ("qa_deploy", "qa_state")
        assert not any(d["do"] == "qa" for d in res["ui"])


def test_the_model_proposes_the_same_order_and_never_sees_the_repositories(jarvis):
    class Model:
        model, sent = "m", []

        def complete(self, system, prompt, max_tokens):
            self.sent.append(system + prompt)
            from types import SimpleNamespace
            return SimpleNamespace(text=json.dumps({"command": "run QA on app"}), model="m", cost_usd=0.0)

    from runtime.jarvis_commands import Assistant
    jarvis.assistant = Assistant(Model())
    res = ask(jarvis, "I'd love a second pair of eyes over that app of mine")
    assert res["proposal"]["kind"] == "qa_deploy" and len(Model.sent) == 1 and REPO not in Model.sent[0]
    assert ask(jarvis, "run QA on app")["proposal"] and len(Model.sent) == 1          # plain words cost nothing


def test_an_order_says_what_was_asked_for_or_asks_again(jarvis, world, monkeypatch):  # noqa: F811
    for text in ("run QA on acme/app but not on pull request 3", "run QA on acme/app, skip pull request 3",
                 "run QA on every pull request of acme/app except #3"):
        res = ask(jarvis, text)
        assert "can't leave out" in res["reply"] and not res["proposal"]
    spends = lambda text: ask(jarvis, text)["reply"]  # noqa: E731
    assert "at most $3." in spends("run QA on acme/app, it cost $7 last time")
    for text in ("at most $2", "with a limit of $2", "up to 2 dollars", "$2 max", "for $2 each"):
        assert "at most $2." in spends("run QA on acme/app " + text)
    assert "at most $0.50." in spends("run QA on acme/app, at most 50 cents")
    for text, why in (("at most $2.005", "whole cents"), ("at most $1,000", "at most $10"), ("at most fifty cents", "couldn't read"),
                      ("at most £2", "couldn't read"), ("with no limit", "couldn't read")):
        res = ask(jarvis, "run QA on acme/app " + text)
        assert why in res["reply"] and not res["proposal"]
    assert not ask(jarvis, "new task run QA on acme/app")["reply"].startswith("acme/app is connected")

    assert confirm(jarvis, ask(jarvis, "run QA on acme/app, at most $1"))["ok"]
    world.at += 1
    res = ask(jarvis, "run QA on acme/app at most $5")
    assert "already running" in res["reply"] and "at most $1." in res["reply"] and "with the limit you want" in res["reply"] and not res["proposal"]
    assert confirm(jarvis, ask(jarvis, "pause QA on acme/app"))["ok"]
    world.at += 1
    monkeypatch.setattr(jarvis, "stop_switch", lambda: {"on": True, "told GitHub": None})
    res = ask(jarvis, "resume QA on acme/app")
    assert "kill switch is on" in res["reply"] and not res["proposal"]


def test_the_answer_to_which_one_goes_on_with_the_order_it_was_asked_for(jarvis, world, monkeypatch):  # noqa: F811
    two = [{"repository": r, "installation": 7, "private": None} for r in (REPO, "other/app")]
    monkeypatch.setattr(jq, "_shared", lambda *_: two)
    talk = []

    def say(text):
        res = ask(jarvis, text, recent=list(talk))
        talk.extend([{"who": "you", "text": text}, {"who": "it", "text": res["reply"], "question": res.get("question")}])
        return res
    assert say("run QA on pull request 3 of app, at most $2")["reply"].endswith(jq.WHICH)
    res = say("acme")                                                  # the owner is enough
    assert "number 3. It can spend at most $2." in res["reply"]
    assert confirm(jarvis, res)["ok"]
    world.at += 1
    assert confirm(jarvis, ask(jarvis, "pause QA on acme/app"))["ok"]
    world.at += 1
    assert say("pause QA on app")["reply"].endswith(jq.WHICH)
    assert say("the app one")["reply"].endswith(jq.WHICH)              # still both: asked again
    res = say("acme/app")
    assert "already paused" in res["reply"] and not res["proposal"]    # never turned into starting it


def test_a_model_never_reads_the_repositories_it_offers_to_choose_from():
    from runtime.jarvis_brain import turns
    said = turns([{"who": "it", "text": f"I can see acme/app and other/app. {jq.WHICH}"}])
    assert said == [f"you said: {jq.WHICH}"]


def test_with_nothing_to_review_it_starts_nothing_unless_every_one_is_asked_for(jarvis, world):  # noqa: F811
    world.gh.pulls.clear()
    res = ask(jarvis, "run QA on acme/app")
    assert "no open pull request" in res["reply"] and not res["proposal"]
    res = ask(jarvis, "run QA on every pull request of acme/app")
    assert "every pull request into" in res["reply"] and res["proposal"]


def test_resuming_is_for_the_limits_that_were_shown(jarvis, world):  # noqa: F811
    assert confirm(jarvis, ask(jarvis, "run QA on acme/app, at most $1"))["ok"]
    world.at += 1
    assert confirm(jarvis, ask(jarvis, "pause QA on acme/app"))["ok"]
    world.at += 1
    shown = ask(jarvis, "resume QA on acme/app")
    assert "on pull request 3 only, at most $1." in shown["reply"]
    dearer = ask(jarvis, "run QA on pull request 3 of acme/app, at most $5")
    assert confirm(jarvis, dearer)["ok"]
    world.at += 1
    assert confirm(jarvis, ask(jarvis, "pause QA on acme/app"))["ok"]
    world.at += 1
    done = confirm(jarvis, shown)
    assert not done["ok"] and "changed since you were asked" in done["message"]
    assert world.host.status()["deployments"][0]["state"] == "paused"


def test_resuming_keeps_the_limits_that_were_shown(jarvis, world):  # noqa: F811
    assert confirm(jarvis, ask(jarvis, "run QA on every pull request of acme/app, at most $2 each"))["ok"]
    world.at += 1
    assert confirm(jarvis, ask(jarvis, "pause QA on acme/app"))["ok"]
    world.at += 1
    res = ask(jarvis, "run QA on acme/app at most $1")                 # not said which: never the wider order it had
    assert "paused" in res["reply"] and "$2 on each and $20 a week" in res["reply"] and not res["proposal"]
    res = ask(jarvis, "run QA on acme/app and fix what it finds")
    assert res["ui"] == [{"do": "qa", "step": 2, "repo": REPO}] and "Review and fix" in res["reply"]
    res = ask(jarvis, "resume QA on acme/app")
    assert "on every pull request into main, at most $2 on each and $20 a week" in res["reply"]
    assert confirm(jarvis, res)["ok"]
    [on] = world.host.status()["deployments"]
    assert (on["state"], on["only"], on["per_pr_usd"], on["weekly_usd"]) == ("on", None, 2, 20)


def test_a_repository_named_like_an_instruction_is_only_a_name(jarvis, world, monkeypatch):  # noqa: F811
    for name in ("acme/everything", "acme/fix-pr-3"):
        assert not jq.EVERY.search(jq._around(f"run QA on {name}")) and not jq.PULL.search(jq._around(f"run QA on {name}"))
    assert jq.EVERY.search(jq._around("run QA on acme/app, everything"))
    assert not jq.EVERY.search(jq._around("run QA on everything", "everything"))


def test_github_not_answering_is_never_called_not_connected(jarvis, world, monkeypatch):  # noqa: F811
    def down(actor):
        raise OSError("no answer")
    monkeypatch.setattr(jarvis.missions, "sync", down)
    for known in ([], [{"repository": "acme/site", "installation": 7, "private": None}]):
        monkeypatch.setattr(jq, "_shared", lambda *_, known=known: known)
        res = ask(jarvis, "run QA on acme/app")
        assert "GitHub didn't answer" in res["reply"] and not res["proposal"] and not res["ui"]


@pytest.fixture
def two(monkeypatch):
    def share(*names):
        monkeypatch.setattr(jq, "_shared", lambda *_: [{"repository": n, "installation": 7, "private": None} for n in names])
    return share


def asked_which(text, asked):
    """What the page sends after the question which repository."""
    return [{"who": "you", "text": text}, {"who": "it", "text": asked["reply"], "question": asked["question"]}]


def test_the_order_waits_here_and_not_in_what_the_page_remembers(jarvis, world, two):  # noqa: F811
    two(REPO, "other/app")
    world.gh.pulls[4] = pull(4)
    # The model put "hold off on that app" into these words; the page only knows the person's own.
    for command, said, then in (("pause QA on app", "hold off on checking that app for now", "isn't deployed"),
                                ("run QA on pull request 4 of app, limit $0.50", "look over four, fifty cents tops", "number 4. It can spend at most $0.50."),
                                ("run QA on every pull request of app " + "please " * 80 + "at most $1", "a long one", "at most $1 on each")):
        asked = ask(jarvis, command)
        for _ in range(6):
            assert asked["reply"].endswith(jq.WHICH)
            asked = ask(jarvis, "the app one", recent=asked_which(said, asked))
        assert then in ask(jarvis, "acme", recent=asked_which(said, asked))["reply"]
    asked = ask(jarvis, "pause QA on app")
    jarvis._qa_waiting.clear()                                         # restarted, or asked too long ago
    for lost in (asked, {**asked, "question": None}, {**asked, "question": ["x"]}):
        res = ask(jarvis, "acme", recent=asked_which("pause QA on app", lost))
        assert "say it again in full" in res["reply"] and not res["proposal"]


def test_two_tabs_each_keep_their_own_order(jarvis, world, two):  # noqa: F811
    two(REPO, "other/app")
    world.gh.pulls[4] = pull(4)
    first, second = ask(jarvis, "run QA on pull request 4 of app, at most $1"), ask(jarvis, "run QA on every pull request of app, at most $7")
    assert first["reply"] == second["reply"] and first["question"] != second["question"]
    assert "at most $7 on each" in ask(jarvis, "acme", recent=asked_which("x", second))["reply"]       # the later one first
    assert "number 4. It can spend at most $1." in ask(jarvis, "acme", recent=asked_which("x", first))["reply"]
    other = ask(jarvis, "run QA on app")
    res = respond(jarvis, "acme", {"recent": asked_which("x", other)}, can_write=True, owner="somebody else")
    assert "say it again in full" in res["reply"] and not res["proposal"]
    for _ in range(jq.WAITING + 5):
        ask(jarvis, "run QA on app")
    assert len(jarvis._qa_waiting["me"]) == jq.WAITING


def test_the_questions_id_survives_the_model(jarvis, two):
    two(REPO, "other/app")

    class Brain:
        def think(self, j, text, state, context, run):
            return run("pause QA on app")
    jarvis.assistant, jarvis.brain = SimpleNamespace(provider=None), Brain()
    asked = ask(jarvis, "hold off on that one for now")
    assert asked["reply"].endswith(jq.WHICH) and asked["question"] in jarvis._qa_waiting["me"]


def test_a_repositorys_name_never_changes_the_order(jarvis, world, two):  # noqa: F811
    two("acme/everything", "other/everything", "acme/skip", "acme/why")
    world.gh.repo = "acme/everything"
    seen = []
    world.host.inspect = lambda iid, repo: seen.append(repo) or {"lacks": {"review": []}, "base": "main", "checks": [], "pulls": [{"number": 3, "base": "main"}]}
    asked = ask(jarvis, "run QA on everything")
    assert asked["reply"].endswith(jq.WHICH)
    for res in (ask(jarvis, "acme", recent=asked_which("run QA on everything", asked)), ask(jarvis, "run QA on acme/everything"),
                ask(jarvis, "run QA on acme/skip pull request 3"), ask(jarvis, "run QA on why")):
        assert "one pull request, number 3" in res["reply"] and res["proposal"]
    assert seen == ["acme/everything", "acme/everything", "acme/skip", "acme/why"]
    two("acme/app", "acme/other")
    assert ask(jarvis, "run QA on app instead of acme/other")["reply"].startswith("acme/app is connected")


def test_what_was_said_about_money_is_used_or_asked_about(jarvis, two):
    two(REPO, "other/app")
    for text, limits in (("run QA on every pull request of acme/app, at most $2 each and $5 a week", "$2 on each, and $5 a week"),
                         ("run QA on every pull request of acme/app, $1.50 weekly", "$1.50 on each, and $1.50 a week"),
                         ("run QA on every pull request of acme/app, at most $10 per week and $0.50 per pull request", "$0.50 on each, and $10 a week"),
                         ("run QA on every pull request of acme/app, at most $0.50 per pull request and $10 per week", "$0.50 on each, and $10 a week"),
                         ("run QA on every pull request of acme/app, $1 per pull request and $5/week", "$1 on each, and $5 a week"),
                         ("run QA on every pull request of acme/app, 1 dollar/pr and 5 dollars/week", "$1 on each, and $5 a week"),
                         ("run QA on every pull request of acme/app, weekly limit of $10, $2 each", "$2 on each, and $10 a week"),
                         ("run QA on every pull request of acme/app, at most $.50 per pull request, and $10 per week", "$0.50 on each, and $10 a week"),
                         ("run QA on acme/app for $1", "at most $1."), ("run QA on acme/app, keep it to $1", "at most $1."),
                         ("run QA on acme/app, it wasn't under $7 last time, at most $1", "at most $1.")):
        assert limits in ask(jarvis, text)["reply"], text
    for text, why in (("run QA on acme/app, at most $2, no, $5 max", "two different limits"), ("run QA on every pull request of acme/app, $90000 a week", "for a week")):
        res = ask(jarvis, text)
        assert why in res["reply"] and not res["proposal"]
    for text in ("at most fifty cents per pull request, and $10 per week", "at most two each and $10 a week", "up to €5 each, $10 a week", "at most a dollar",
                 "no more than 2 each, $10 weekly", "20 quid, $10 a week"):
        res = ask(jarvis, "run QA on every pull request of acme/app, " + text)
        assert "couldn't read that limit" in res["reply"] and not res["proposal"], text
    asked = ask(jarvis, "run QA on app, at most $2")
    assert "two different limits" in ask(jarvis, "acme $5 max", recent=asked_which("run QA on app, at most $2", asked))["reply"]


def test_which_pull_request_is_never_a_guess(jarvis, world):  # noqa: F811
    world.gh.pulls[4] = pull(4)
    assert "one pull request, number 4" in ask(jarvis, "run QA on acme/app for pull request four")["reply"]
    assert "one pull request, number 4" in ask(jarvis, "run QA on pull request four of acme/app")["reply"]
    assert "nothing was started" in ask(jarvis, "run QA on pull request one hundred of acme/app")["reply"]
    for text in ("run QA on acme/app, not every pull request", "run QA on the latest pull request of acme/app"):
        assert "one pull request" in ask(jarvis, text)["reply"], text
    for text in ("for pull request 0", "for pull requests 3 and 4", "#3 and #4", ", not the latest one", "for pull request thirteen hundred", "for the pull request thirteen", "for the pull request zero",
                 "for the pull request twenty-three", "for pull request one hundred", "for pull request one and two", "for the pull request one or 2", "for pull request 3 and four"):
        res = ask(jarvis, "run QA on acme/app " + text)
        assert "nothing was started" in res["reply"] and not res["proposal"], text


def test_resuming_with_another_limit_says_it_keeps_its_own(jarvis, world):  # noqa: F811
    assert confirm(jarvis, ask(jarvis, "run QA on acme/app, at most $1"))["ok"]
    world.at += 1
    assert confirm(jarvis, ask(jarvis, "pause QA on acme/app"))["ok"]
    world.at += 1
    res = ask(jarvis, "resume QA on acme/app, at most $0.50")
    assert "keeps the limits it has" in res["reply"] and not res["proposal"]
