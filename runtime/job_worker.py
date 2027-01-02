"""The server that does long jobs in Quadrahelm's own browser (docs/long-jobs.md).

    LEDGERSLAB_JOBS_URL=https://app.ledgerslab.ai LEDGERSLAB_JOBS_SECRET=... python -m runtime.job_worker

It asks the Tower for one job at a time and reports every few seconds while it works. It
holds no model key, GitHub key or password, only the secret it signs its reports with. It
keeps nothing on its own disk: where a job had got to is saved with the Tower, so a restart
or a new release carries on from there.

It does no coding work. Agents' tests must run in a container with no network
(docs/worker.md), which a server like this can't give them.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .browser import Browser, Halt
from .hosting import sign_body
from .jobs import LEASE_S, SECRET_ENV

log = logging.getLogger("ledgerslab.job_worker")
URL_ENV = "LEDGERSLAB_JOBS_URL"
BEAT_S, IDLE_S = 15, 10
STUCK_S = 900                # the work has said nothing for this long: start again from the saved place
QUOTE = 1500


class Gone(Exception):
    """This worker no longer holds the job, or was told to end it: touch nothing more."""


class Leaving(Exception):
    """This server is being restarted: hand the job back."""


class Link:
    """Signed messages to the Tower."""

    def __init__(self, url, secret: bytes, transport, clock=time.time):
        if not url.startswith("https://") and not url.startswith("http://127.0.0.1"):
            raise ValueError(f"{URL_ENV} must be https")
        if len(secret) < 32:
            raise ValueError(f"{SECRET_ENV} must be at least 32 characters")
        self.url, self.secret, self.transport, self.clock = url.rstrip("/") + "/api/jobs/worker", secret, transport, clock

    def say(self, do, **more) -> dict:
        body = json.dumps({"do": do, "at": self.clock(), **more}).encode()
        status, raw = self.transport("POST", self.url, {
            "Content-Type": "application/json", "X-Ledgerslab-Signature": sign_body(self.secret, body),
            "User-Agent": "ledgerslab-jobs"}, body, 30.0)
        if status != 200:
            raise OSError(f"the Tower answered HTTP {status}")
        return json.loads(raw)


class Hold:
    """One job while this worker has it. A thread reports that it is alive, and every step
    that changes anything first checks that the last report was answered with "go on"."""

    def __init__(self, link, job, leaving, clock=time.monotonic):
        self.link, self.job, self.leaving, self.clock = link, job, leaving, clock
        self.place, self.ends = dict(job["place"]), clock() + job["left"]
        self.gate, self._sent = None, 0
        self.why, self.heard, self.moved = None, clock(), clock()
        self._lock, self._over = threading.Lock(), threading.Event()

    def __enter__(self):
        threading.Thread(target=self._alive, daemon=True).start()
        return self

    def __exit__(self, *_):
        self._over.set()

    def _alive(self):
        while not self._over.wait(BEAT_S):
            if self.clock() - self.moved > STUCK_S:
                log.error("job %s has stopped moving: restarting", self.job["id"])
                os._exit(1)
            try:
                self.report()
            except (OSError, ValueError) as exc:
                log.warning("no answer from the Tower: %s", type(exc).__name__)

    def used(self) -> int:
        """Data used since it was last asked for."""
        total = self.gate.used if self.gate else 0
        new, self._sent = total - self._sent, total
        return max(0, new)

    def report(self, **more) -> dict:
        with self._lock:
            used = self.used()
            try:
                said = self.link.say("beat", id=self.job["id"], lease=self.job["lease"], bytes=used, **more)
            except BaseException:
                self._sent -= used             # not heard, so counted next time
                raise
            self.heard = self.clock()
            if not said.get("go"):
                self.why = said.get("why") or "stopped"
            return said

    def check(self):
        self.moved = self.clock()
        if self.why:
            raise Gone(self.why)
        if self.leaving.is_set():
            raise Leaving()
        if self.clock() > self.ends:
            raise Halt("It ran out of time")

    def sure(self, **more) -> dict:
        """Before anything that changes something outside: the Tower has just said go on. A
        worker that can't reach it waits, so a stop is never missed and two never act at once."""
        while True:
            self.check()
            try:
                said = self.report(**more)
                self.check()
                return said
            except (OSError, ValueError):
                self.pause(5)

    def pause(self, seconds):
        end = self.clock() + seconds
        while (left := end - self.clock()) > 0:
            self.check()
            self.leaving.wait(min(left, 1))

    def ask(self, text) -> bool:
        question = {"id": os.urandom(8).hex(), "text": text}
        while True:
            said = self.sure(ask=question)
            if "answer" in said:
                return said["answer"] is True
            self.pause(3)

    def show(self, browser, note):
        picture = browser.picture()
        try:
            self.report(note=note, place=self.place, **({"picture": base64.b64encode(picture).decode()} if picture and len(picture) < 400_000 else {}))
        except (OSError, ValueError):
            pass                               # seen at the next report


# ---------------------------------------------------------------------- jobs ---

def quoted(text) -> str:
    return f"The page says: “{text[:QUOTE]}{'…' if len(text) > QUOTE else ''}”"


def do_read(hold, spec, browse):
    with browse(hold) as b:
        b.open(spec["url"])
        hold.show(b, "Read the page")
        text = b.text()
        return quoted(text) if text else "The page opened, but it has no words on it."


def do_watch(hold, spec, browse):
    """Look, close the browser, wait, look again. Only a count and a fingerprint are kept between looks."""
    place, wanted = hold.place, (spec["until"] or "").lower()
    place.setdefault("looks", 0)
    while True:
        hold.check()
        text = None
        try:
            with browse(hold) as b:
                b.open(spec["url"])
                text = b.text()
                place["looks"] += 1
                hold.show(b, f"Looked {place['looks']} time{'' if place['looks'] == 1 else 's'}")
        except Halt as exc:                    # a site that is down for an hour is not the end of the watch
            hold.check()
            place["missed"], note = place.get("missed", 0) + 1, f"{exc}. I'll look again."
            hold.sure(note=note, place=place)
        if text is not None:
            if wanted:
                at = text.lower().find(wanted)
                if at >= 0:
                    return f"It now says “{spec['until']}”. " + quoted(text[max(0, at - 200):at + 400])
            else:
                mark = hashlib.sha256(text.encode()).hexdigest()
                if place.setdefault("mark", mark) != mark:
                    return "The page changed. " + quoted(text)
                hold.sure(place=place)
        if hold.ends - hold.clock() < spec["every"] * 60:
            missed = f" {place['missed']} looks failed because the site didn't open." if place.get("missed") else ""
            raise Halt(f"Time is up. I looked {place['looks']} times and it "
                       + ("never said “" + spec["until"] + "”." if wanted else "didn't change.") + missed)
        hold.pause(spec["every"] * 60)


def do_steps(hold, spec, browse):
    """The steps, in order. What a browser had typed is lost with it, so after a restart they begin
    again; once anything has been pressed, only after a person says that is all right."""
    place = hold.place
    if place.get("pressed") and not hold.ask(
            f"My server restarted after step {place['step']} of {len(spec['steps'])}, and I had already pressed “{place['pressed']}”. "
            "Shall I start again from the first step?"):
        raise Halt("You said no, so I didn't start again")
    place.clear()
    with browse(hold) as b:
        b.open(spec["url"])
        for i, step in enumerate(spec["steps"], 1):
            hold.check()
            try:
                if step["do"] == "open":
                    b.open(step["url"])
                elif step["do"] == "fill":
                    b.fill(step["label"], step["value"])
                else:
                    def ask(question):
                        hold.show(b, f"Waiting before step {i}")
                        return hold.ask(question)

                    # Saved before the press: if this server dies in between, it is treated as pressed.
                    place.update(step=i, pressed=step["label"])
                    hold.sure(place=place)
                    b.press(step["label"], ask)
            except Halt as exc:
                hold.show(b, f"Stopped at step {i}")
                raise Halt(f"Step {i} of {len(spec['steps'])}: {exc}") from None
            place["step"] = i
            hold.show(b, f"Did step {i} of {len(spec['steps'])}")
        return f"Did all {len(spec['steps'])} steps. " + quoted(b.text())


DO = {"read": do_read, "watch": do_watch, "steps": do_steps}


class Worker:
    def __init__(self, link, leaving=None, executable=None, gate=None):
        """``gate`` makes the browser's gate; only tests replace it."""
        self.link, self.leaving, self.executable = link, leaving or threading.Event(), executable
        self.gate, self.sandbox = gate, None

    def _browse(self, hold):
        left = hold.job["bytes"] - (hold.gate.used if hold.gate else 0)
        hold.job["bytes"] = left
        b = Browser(left, self.gate(left) if self.gate else None, self.executable)
        hold.used()
        hold.gate, hold._sent = b.gate, 0
        return b

    def try_browser(self) -> bool:
        """Start the browser once, to learn whether its sandbox works here."""
        with Browser(0, None, self.executable) as b:
            self.sandbox = b.sandbox
        return self.sandbox

    def once(self) -> bool:
        """Do one job, if there is one."""
        job = self.link.say("claim", sandbox=self.sandbox is True)["job"]
        if not job:
            return False
        log.info("job %s: %s", job["id"], job["kind"])
        with Hold(self.link, job, self.leaving) as hold:
            try:
                ok, result = True, DO[job["kind"]](hold, job["spec"], self._browse)
            except Gone as exc:
                if str(exc) == "lost":
                    return True
                ok, result = False, {"stopped": "You stopped it.", "kill switch": "The kill switch stopped it.",
                                     "data": "The browser has used its data allowance for this month."}.get(str(exc), "It was stopped.")
            except Leaving:
                self._last(hold, "release")
                return True
            except Halt as exc:
                ok, result = False, str(exc)
            except Exception as exc:  # noqa: BLE001  a fault of ours ends this job, not the server
                log.exception("job %s failed", job["id"])
                ok, result = False, f"It failed because of a fault of mine ({type(exc).__name__})."
        self._last(hold, "finish", ok=ok, result=result)
        return True

    def _last(self, hold, do, **more):
        """The end is told until it is heard, or until the lease would have gone to someone else."""
        used, end = hold.used(), time.monotonic() + LEASE_S
        while True:
            try:
                return self.link.say(do, id=hold.job["id"], lease=hold.job["lease"], bytes=used, **more)
            except (OSError, ValueError):
                if time.monotonic() > end or do == "release":
                    return None
                time.sleep(3)

    def run(self):
        while not self.leaving.is_set():
            try:
                busy = self.once()
            except (OSError, ValueError, KeyError) as exc:
                log.warning("no job list: %s", exc)
                busy = False
            if not busy:
                self.leaving.wait(IDLE_S)


def _health(port):
    """The host checks that something answers. It says nothing about the jobs."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/healthz"
            self.send_response(200 if ok else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            return
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    from .providers import no_redirect_transport
    secret = os.environ.pop(SECRET_ENV, "").strip().encode()      # not left where a program started from here could read it
    try:
        link = Link(os.environ.get(URL_ENV, ""), secret, no_redirect_transport)
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    leaving = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: leaving.set())
    if os.environ.get("PORT"):
        _health(int(os.environ["PORT"]))
    worker = Worker(link, leaving, os.environ.get("LEDGERSLAB_CHROMIUM") or None)
    log.info("browser ready; its own sandbox is %s", "on" if worker.try_browser() else "NOT available on this host")
    worker.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
