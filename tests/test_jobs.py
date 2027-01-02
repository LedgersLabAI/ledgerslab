"""Long jobs: the Tower's list, the worker's signed door, and asking for a job in words."""
import base64
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from runtime import jarvis_jobs
from runtime.hosting import sign_body
from runtime.jarvis_commands import respond
from runtime.job_worker import Hold, Gone, Link, Worker, do_steps, do_watch
from runtime.browser import Halt, asks_first, public_address, refused_press, secret_box
from runtime.jobs import JOB_BYTES, LEASE_S, MAX_ATTEMPTS, MONTH_BYTES, JobError, Jobs, checked, from_env, web_address
from tests.test_jarvis import make_jarvis

SECRET = b"s" * 32
STEPS = {"url": "https://shop.example", "steps": [{"do": "press", "label": "New"}, {"do": "fill", "label": "Name", "value": "Oak"},
                                                  {"do": "press", "label": "Save"}]}


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def jobs(clock):
    return Jobs(":memory:", SECRET, clock)


def say(jobs, do, secret=SECRET, at=None, **more):
    body = json.dumps({"do": do, "at": jobs.clock() if at is None else at, **more}).encode()
    return jobs.hear(body, sign_body(secret, body))


def claim(jobs):
    return say(jobs, "claim", sandbox=True)[1]["job"]


def beat(jobs, job, **more):
    return say(jobs, "beat", id=job["id"], lease=job["lease"], **more)


def test_only_a_signed_and_recent_message_is_heard(jobs, clock):
    jobs.start("read", {"url": "example.com"})
    assert say(jobs, "claim", secret=b"x" * 32)[0] == 401
    assert say(jobs, "claim", at=clock.now - 301)[0] == 401
    assert say(jobs, "nonsense")[0] == 400 and say(jobs, "beat")[0] == 400
    assert Jobs(":memory:", b"short", clock).hear(b"{}", "")[0] == 503
    assert jobs.job(1)["state"] == "queued" and claim(jobs)["spec"] == {"url": "https://example.com"}


def test_off_without_a_secret_and_a_short_one_is_refused(tmp_path):
    made = lambda env: from_env(tmp_path / "l.db", lambda: False, print, env)
    assert made({}) is None and made({"LEDGERSLAB_JOBS_SECRET": "s" * 32}).ready
    with pytest.raises(ValueError):
        made({"LEDGERSLAB_JOBS_SECRET": "short"})


def test_one_worker_at_a_time_and_a_quiet_one_loses_the_job(jobs, clock):
    jobs.start("watch", {"url": "example.com"})
    first = claim(jobs)
    assert claim(jobs) is None
    assert beat(jobs, first, place={"looks": 3})[1] == {"go": True}
    clock.now += LEASE_S + 1
    second = claim(jobs)
    assert second["id"] == first["id"] and second["place"] == {"looks": 3} and second["lease"] != first["lease"]
    assert second["left"] == pytest.approx(first["left"] - LEASE_S - 1)            # its time runs on through a restart
    assert beat(jobs, first)[1] == {"go": False, "why": "lost"}
    assert say(jobs, "finish", id=first["id"], lease=first["lease"], ok=True, result="late")[1] == {"ok": False}
    assert jobs.job(1)["state"] == "running"


def test_a_job_that_keeps_losing_its_server_ends(jobs, clock):
    jobs.start("read", {"url": "example.com"})
    for _ in range(MAX_ATTEMPTS):
        assert claim(jobs)
        clock.now += LEASE_S + 1
    assert claim(jobs) is None and jobs.job(1)["state"] == "failed"


def test_a_release_gives_it_back_uncounted(jobs):
    jobs.start("read", {"url": "example.com"})
    for _ in range(MAX_ATTEMPTS + 2):
        job = claim(jobs)
        say(jobs, "release", id=job["id"], lease=job["lease"])
    assert jobs.job(1)["attempts"] == 0 and jobs.job(1)["state"] == "queued"


def test_stop_and_the_kill_switch(clock):
    on = []
    jobs = Jobs(":memory:", SECRET, clock, stopped=lambda: bool(on))
    for _ in range(3):
        jobs.start("read", {"url": "example.com"})
    assert jobs.stop(3) and jobs.job(3)["state"] == "stopped" and not jobs.stop(3)
    job = claim(jobs)
    assert jobs.stop(1) and beat(jobs, job)[1] == {"go": False, "why": "stopped"}
    say(jobs, "finish", id=1, lease=job["lease"], ok=True, result="x")
    assert jobs.job(1)["state"] == "stopped"
    job = claim(jobs)
    on.append(1)
    assert beat(jobs, job)[1]["why"] == "kill switch"
    jobs.start("read", {"url": "example.com"})
    assert claim(jobs) is None


def test_a_yes_counts_for_one_question_only(jobs, clock):
    told = []
    jobs.tell = lambda job: told.append((job["state"], job["question"]))
    jobs.start("steps", STEPS)
    job = claim(jobs)
    assert beat(jobs, job, ask={"id": "q1", "text": "Shall I?"})[1] == {"go": True}
    beat(jobs, job, ask={"id": "q1", "text": "Shall I?"})
    assert told == [("waiting", {"id": "q1", "text": "Shall I?"})]                  # told once, not at every report
    assert not jobs.answer(1, "other", True) and jobs.answer(1, "q1", True) and not jobs.answer(1, "q1", False)
    assert beat(jobs, job, ask={"id": "q1", "text": "Shall I?"})[1] == {"go": True, "answer": True}
    assert "answer" not in beat(jobs, job, ask={"id": "q2", "text": "And this?"})[1]
    clock.now += LEASE_S + 1                                                       # the browser that asked is gone
    again = claim(jobs)
    assert jobs.job(1)["question"] is None and not jobs.answer(1, "q2", True)
    assert "answer" not in beat(jobs, again, ask={"id": "q3", "text": "Shall I?"})[1]


def test_the_data_allowance_bounds_the_bill(jobs, clock):
    jobs.start("read", {"url": "example.com"})
    job = claim(jobs)
    assert job["bytes"] == JOB_BYTES
    assert beat(jobs, job, bytes=-5)[0] == 400
    assert beat(jobs, job, bytes=MONTH_BYTES)[1] == {"go": False, "why": "data"}
    say(jobs, "finish", id=1, lease=job["lease"], ok=False, result="x")
    jobs.start("read", {"url": "example.com"})
    assert claim(jobs) is None
    clock.now += 32 * 86400
    assert claim(jobs)


def test_a_key_starts_one_job(jobs):
    a = jobs.start("read", {"url": "example.com"}, key="monday")
    assert jobs.start("read", {"url": "example.com"}, key="monday")["id"] == a["id"]
    assert jobs.start("read", {"url": "example.com"}, key="tuesday")["id"] != a["id"]


def test_pictures_must_be_pictures(jobs):
    jobs.start("read", {"url": "example.com"})
    job = claim(jobs)
    beat(jobs, job, picture=base64.b64encode(b"<script>").decode())
    assert jobs.picture(1) is None
    beat(jobs, job, picture=base64.b64encode(b"\xff\xd8\xffpic").decode())
    assert jobs.picture(1) == b"\xff\xd8\xffpic" and beat(jobs, job, picture="%%")[0] == 400


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://localhost", "https://me:pw@example.com", "example.com:8080", "javascript:alert(1)",
                                 "http://10.0.0.1", "caliber-app", "https://a.example/x y", "http://[::1]/", ""])
def test_addresses_that_are_never_opened(url):
    with pytest.raises(JobError):
        web_address(url)


@pytest.mark.parametrize("kind, spec", [
    ("steps", {"url": "a.example", "steps": [{"do": "press", "label": "Pay now"}]}),
    ("steps", {"url": "a.example", "steps": [{"do": "press", "label": "Sign in"}]}),
    ("steps", {"url": "a.example", "steps": [{"do": "fill", "label": "Password", "value": "x"}]}),
    ("steps", {"url": "a.example", "steps": [{"do": "run", "label": "x"}]}), ("steps", {"url": "a.example", "steps": []}),
    ("watch", {"url": "a.example", "every": 1}), ("watch", {"url": "a.example", "every": float("nan")}),
    ("read", {"url": "a.example", "cookies": "x"}), ("shell", {"url": "a.example"})])
def test_jobs_that_are_never_taken_on(kind, spec):
    with pytest.raises(JobError):
        checked(kind, spec)


def test_what_is_pressed_asked_about_and_never_pressed():
    for label in ("Pay £20", "Confirm order", "Buy it now", "Withdraw", "Log in", "Continue with Google", "Create account"):
        assert refused_press(label), label
    for label in ("New invoice", "Next", "Order history", "Send invoice"):
        assert not refused_press(label), label
    assert asks_first("Send invoice") and asks_first("Delete") and not asks_first("New invoice")
    assert secret_box("Card number") and secret_box("PIN") and not secret_box("Shipping") and not secret_box("Amount")


@pytest.mark.parametrize("number, ok", [("93.184.216.34", True), ("10.1.2.3", False), ("127.0.0.1", False), ("169.254.169.254", False),
                                        ("100.64.0.1", False), ("224.0.0.1", False), ("0.0.0.0", False)])
def test_only_public_numbers_are_dialled(monkeypatch, number, ok):
    monkeypatch.setattr("socket.getaddrinfo", lambda *a: [(0, 0, 0, "", (number, 443)), (0, 0, 0, "", ("93.184.216.34", 443))])
    if ok:
        assert public_address("x.example", 443) == number
    else:                                             # one private number among public ones is enough to refuse
        with pytest.raises(PermissionError):
            public_address("x.example", 443)


# -- the worker, with a pretend browser ---------------------------------------

class Page:
    """Stands in for the browser: says what it is told to, and remembers what was done."""

    def __init__(self, texts=("hello",), fail=()):
        self.texts, self.did, self.fail = list(texts), [], set(fail)

    def __call__(self, hold):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def open(self, url):
        self.did.append(("open", url))
        if self.texts and self.texts[0] is None:
            self.texts.pop(0)
            raise Halt("a.example didn't open")

    def text(self):
        return self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]

    def picture(self):
        return None

    def fill(self, label, value):
        self.did.append(("fill", label, value))

    def press(self, label, ask):
        if asks_first(label) and not ask(f"Shall I press “{label}”?"):
            raise Halt("You said no")
        self.did.append(("press", label))


def holding(jobs, clock, monkeypatch):
    """A hold whose waits move the pretend clock instead of taking time."""
    link = Link("http://127.0.0.1:1", SECRET, lambda m, u, h, body, t: (lambda s, a: (s, json.dumps(a).encode()))(
        *jobs.hear(body, h["X-Ledgerslab-Signature"])), clock)
    hold = Hold(link, claim(jobs), threading.Event(), clock)
    monkeypatch.setattr(hold, "pause", lambda s: (setattr(clock, "now", clock.now + s), hold.report(), hold.check()))
    return hold


def test_a_watch_looks_until_the_words_appear_even_after_the_site_was_down(jobs, clock, monkeypatch):
    jobs.start("watch", {"url": "a.example", "until": "Sold Out", "every": 10})
    hold, page = holding(jobs, clock, monkeypatch), Page(["in stock", None, "in stock", "now sold out!"])
    assert "sold out" in do_watch(hold, hold.job["spec"], page)
    assert hold.place["looks"] == 3 and hold.place["missed"] == 1


def test_a_watch_for_any_change_carries_on_in_another_worker(jobs, clock, monkeypatch):
    jobs.start("watch", {"url": "a.example"})
    hold = holding(jobs, clock, monkeypatch)
    hold.pause = lambda s: (_ for _ in ()).throw(Gone("lost"))
    with pytest.raises(Gone):
        do_watch(hold, hold.job["spec"], Page(["one"]))
    clock.now += LEASE_S + 1
    hold = holding(jobs, clock, monkeypatch)
    assert do_watch(hold, hold.job["spec"], Page(["two"])).startswith("The page changed")      # compared with the first worker's look


def test_a_watch_ends_when_its_time_is_up(jobs, clock, monkeypatch):
    jobs.start("watch", {"url": "a.example", "until": "never", "every": 60}, hours=3)
    hold = holding(jobs, clock, monkeypatch)
    with pytest.raises(Halt, match="Time is up. I looked 4 times"):
        do_watch(hold, hold.job["spec"], Page(["x"]))


def test_steps_are_not_repeated_after_a_restart_without_a_yes(jobs, clock, monkeypatch):
    jobs.start("steps", STEPS)
    hold, page = holding(jobs, clock, monkeypatch), Page()
    page.press = lambda label, ask: (_ for _ in ()).throw(Gone("lost"))              # the server dies as it presses
    with pytest.raises(Gone):
        do_steps(hold, hold.job["spec"], page)
    clock.now += LEASE_S + 1
    hold, page = holding(jobs, clock, monkeypatch), Page()
    monkeypatch.setattr(hold, "ask", lambda text: "already pressed “New”" in text and False)
    with pytest.raises(Halt, match="didn't start again"):
        do_steps(hold, hold.job["spec"], page)
    assert page.did == []


def test_sending_waits_for_the_yes(jobs, clock, monkeypatch):
    jobs.start("steps", {"url": "a.example", "steps": [{"do": "press", "label": "Send invoice"}]})
    hold, page, seen = holding(jobs, clock, monkeypatch), Page(), []

    def wait(seconds):
        job = jobs.job(1)
        seen.append((job["state"], list(page.did)))
        jobs.answer(1, job["question"]["id"], True)
    monkeypatch.setattr(hold, "pause", wait)
    assert do_steps(hold, hold.job["spec"], page).startswith("Did all 1 steps")
    assert seen == [("waiting", [("open", "https://a.example")])] and page.did[-1] == ("press", "Send invoice")


def test_nothing_is_pressed_once_it_was_told_to_stop(jobs, clock, monkeypatch):
    jobs.start("steps", STEPS)
    hold, page = holding(jobs, clock, monkeypatch), Page()
    jobs.stop(1)
    with pytest.raises(Gone):
        do_steps(hold, hold.job["spec"], page)
    assert not [d for d in page.did if d[0] == "press"]


def test_the_worker_reports_each_end(jobs, clock, monkeypatch):
    link = Link("http://127.0.0.1:1", SECRET, lambda m, u, h, body, t: (lambda s, a: (s, json.dumps(a).encode()))(
        *jobs.hear(body, h["X-Ledgerslab-Signature"])), clock)
    worker = Worker(link)
    assert worker.once() is False and jobs.worker()["here"]
    monkeypatch.setattr(worker, "_browse", Page(["the words"]))
    jobs.start("read", {"url": "a.example"})
    assert worker.once() and jobs.job(1)["state"] == "done" and "the words" in jobs.job(1)["result"]
    monkeypatch.setattr(worker, "_browse", Page([None, "x"]))
    jobs.start("read", {"url": "a.example"})
    assert worker.once() and jobs.job(2)["state"] == "failed" and jobs.job(2)["result"] == "a.example didn't open"
    monkeypatch.setattr(worker, "_browse", lambda hold: 1 / 0)
    jobs.start("read", {"url": "a.example"})
    assert worker.once() and "fault of mine" in jobs.job(3)["result"]


def test_the_worker_sends_its_secret_nowhere_but_home():
    with pytest.raises(ValueError):
        Link("http://app.example", SECRET, None)
    with pytest.raises(ValueError):
        Link("https://app.example", b"short", None)


# -- in words ------------------------------------------------------------------

@pytest.mark.parametrize("text, kind, spec, hours", [
    ("watch example.com until it says “sold out” every 20 minutes for two days", "watch", {"url": "example.com", "until": "sold out", "every": 20}, 48),
    ("Please watch shop.example/item until it says sold out for 6 hours", "watch", {"url": "shop.example/item", "until": "sold out"}, 6),
    ("tell me when example.com changes", "watch", {"url": "example.com"}, None),
    ("keep an eye on example dot com and tell me when it changes every hour", "watch", {"url": "example.com", "every": 60}, None),
    ("read https://example.com/a?b=1 in your own browser.", "read", {"url": "https://example.com/a?b=1"}, None),
    ("In your own browser, open a.example, press “New”, then type “45.00” in “Amount” and press “Save”", "steps", {"url": "a.example", "steps": [
        {"do": "press", "label": "New"}, {"do": "fill", "label": "Amount", "value": "45.00"}, {"do": "press", "label": "Save"}]}, None)])
def test_asking_in_words(text, kind, spec, hours):
    got = jarvis_jobs.understood(text)
    assert (got["kind"], got["spec"], got["hours"]) == (kind, spec, hours)


@pytest.mark.parametrize("text", ["watch the agents", "stop task 3", "stop everything", "what is job satisfaction", "open example.com", "watch example.com",
                                  "yes", "read issue 12", "tell me when #34 changes", "what jobs pay well", "create a task: watch example.com until it changes"])
def test_other_words_are_left_alone(text):
    assert jarvis_jobs.understood(text) is None


def test_a_step_that_was_not_understood_is_said(jobs, tmp_path):
    jarvis, _ = make_jarvis(tmp_path)
    jarvis.jobs = jobs
    out = respond(jarvis, "in your own browser, open a.example, press “New”, wiggle it, press “Save”", can_write=True)
    assert "didn't follow every step" in out["reply"] and out["proposal"] is None


def test_from_asking_to_an_answer(jobs, clock, tmp_path):
    jarvis, _ = make_jarvis(tmp_path)
    ask = lambda text, **kw: respond(jarvis, text, can_write=kw.pop("can_write", True), **kw)
    words = "in your own browser, open a.example, press “Send”"
    assert "own server" in ask(words)["reply"]                                      # off: said, not started
    jarvis.jobs = jobs
    assert "signed in" in ask(words, can_write=False)["reply"] and "signed in" in ask("what jobs are running", can_write=False)["reply"]
    offer = ask(words)
    assert "press “Send”" in offer["proposal"]["summary"] and jobs.jobs() == []     # nothing starts before the yes
    assert jarvis.execute(offer["proposal"]["token"])["ok"] and jobs.job(1)["state"] == "queued"
    job = claim(jobs)
    beat(jobs, job, ask={"id": "q", "text": "Shall I press “Send”?"})
    assert "yes to job 1" in ask("how is job 1")["reply"]
    ask("yes to job 1", _brain=False)                                               # the model's words are never the operator's yes
    assert jobs.job(1)["state"] == "waiting"
    assert "Told job 1 yes" in ask("yes to job 1")["reply"] and jobs.job(1)["state"] == "running"
    ask("stop job 1", _brain=False)
    assert not jobs.job(1)["stopping"]
    assert "Stopping job 1" in ask("stop job 1")["reply"] and jobs.job(1)["stopping"]
    assert "There is no job 9" in ask("stop job 9")["reply"]


def test_the_door_in_the_tower(jobs, tmp_path):
    import http.client
    from runtime.control import LocalControlStore
    from runtime.control_centre import AdminAuth, ControlCentre
    from runtime.hosting import SessionAuth
    from runtime.tower import make_handler
    import hashlib
    jarvis, _ = make_jarvis(tmp_path)
    auth = AdminAuth(hashlib.sha256(b"a long password").hexdigest())
    centre = ControlCentre(LocalControlStore(str(tmp_path / "c.db")), None, auth, {})
    session = SessionAuth()
    hosting = {"session": session, "auth": auth, "importer": None, "ingest_secret": b"", "secure": False, "team": None}
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(jarvis.tower, {"127.0.0.1"}, centre, hosting, jarvis))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", server.server_port)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        return r.status, r.read()
    try:
        body = json.dumps({"do": "claim", "at": time.time()}).encode()
        signed = {"X-Ledgerslab-Signature": sign_body(SECRET, body)}
        assert call("POST", "/api/jobs/worker", body, signed)[0] == 404              # switched off
        jobs.clock = time.time
        jarvis.jobs = jobs
        assert call("POST", "/api/jobs/worker", body)[0] == 401
        assert call("POST", "/api/jobs/worker", body, signed) == (200, b'{"job": null}')
        assert call("GET", "/api/jarvis/jobs")[0] == 401 and call("GET", "/api/jarvis/jobs/picture?id=1")[0] == 401
        cookie = {"Cookie": "ll_session=" + session.issue()}
        assert json.loads(call("GET", "/api/jarvis/jobs", headers=cookie)[1])["worker"]["here"]
        assert call("GET", "/api/jarvis/jobs/picture?id=1", headers=cookie)[0] == 404
    finally:
        server.shutdown()
        server.server_close()
