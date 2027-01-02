"""Provider-neutral model adapters: OpenAI, Anthropic and OpenRouter.

Each adapter sends its key only to its own fixed HTTPS host, never logs it,
and goes through ``Budget`` before any request leaves the process. Tests
inject a fake ``Transport`` so no network or paid call is made.
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import http.client
import json
import threading
import math
import logging
import os
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlsplit

from .budget import Budget, BudgetRefused, token_count
from .telemetry import numeric_usage

log = logging.getLogger("ledgerslab.providers")

# (status, body) = transport(method, url, headers, body, timeout)
Transport = Callable[[str, str, dict, bytes | None, float], tuple[int, bytes]]


# ``timeout`` limits each wait for data, so a reply that trickles in (a service
# sending keep-alive blanks while a model thinks) could hold a pass for ever.
# This limits the whole exchange: connecting, headers and body, whether it
# succeeds or fails. It is not retried: the model may have been billed.
MAX_REPLY_S = 600.0
_CALL_ENDS: contextvars.ContextVar = contextvars.ContextVar("call_ends", default=None)   # one call, retries included
_RETRY_AFTER: contextvars.ContextVar = contextvars.ContextVar("retry_after", default=None)   # the last reply's header


class _Limit:
    """Once ``end`` is called, every connection of this exchange is shut down, and
    one still being set up is refused before a request can be sent on it."""

    def __init__(self, ends: float):
        self.ends, self.late, self.sockets, self.lock = ends, False, [], threading.Lock()

    def end(self):
        with self.lock:
            self.late = True
            for sock in self.sockets:
                try:
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)
                except OSError:
                    pass                 # it has closed already

    def connection(self, kind):
        """``kind`` of connection, whose socket is shut down at the limit."""
        limit = self

        class Limited(kind):
            def connect(self):
                super().connect()
                with limit.lock:
                    limit.sockets.append(self.sock)
                    late = limit.late or time.monotonic() >= limit.ends
                if late:
                    self.close()
                    raise TimeoutError("connected after the time limit")
        return Limited


def _exchange(method, url, headers, body, timeout, *handlers):
    """One request and its whole reply within ``MAX_REPLY_S``, or what its call has left. It runs beside the
    caller, who stops waiting at the limit whatever it is doing: looking up the
    address and the TLS handshake have no socket yet that could be shut down."""
    ends = min(time.monotonic() + MAX_REPLY_S, _CALL_ENDS.get() or math.inf)
    limit, ctx, done = _Limit(ends), ssl.create_default_context(), {}

    class Http(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(limit.connection(http.client.HTTPConnection), req)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(limit.connection(http.client.HTTPSConnection), req, context=ctx)
    opener = urllib.request.build_opener(Http, Https, *handlers)

    def run():
        try:
            try:
                with opener.open(urllib.request.Request(url, data=body, method=method, headers=headers),
                                 timeout=timeout) as resp:
                    done["reply"] = resp.status, resp.read()
            except urllib.error.HTTPError as exc:
                with exc:
                    done["after"] = exc.headers.get("Retry-After") if exc.headers else None
                    done["reply"] = exc.code, exc.read()
        except BaseException as exc:  # noqa: BLE001  raised again in the caller
            done["error"] = exc
        done["at"] = time.monotonic()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(max(ends - time.monotonic(), 0))
    if worker.is_alive() or done["at"] > ends:       # late is late, even if it finished just now
        limit.end()
        raise TimeoutError(f"the reply took more than {MAX_REPLY_S:.0f} seconds")
    if "error" in done:
        raise done["error"]
    _RETRY_AFTER.set(done.get("after"))
    return done["reply"]


def urllib_transport(method, url, headers, body, timeout):
    return _exchange(method, url, headers, body, timeout)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect comes back as its own status; credentials never follow it


def no_redirect_transport(method, url, headers, body, timeout):
    """``urllib_transport`` that never follows a redirect, for services whose
    address is configured rather than fixed (the key must not go anywhere else)."""
    return _exchange(method, url, headers, body, timeout, _NoRedirect)


class ProviderError(Exception):
    """A provider call failed. Messages never contain credentials."""


class ReplyTimeout(ProviderError, TimeoutError):
    """The request was sent and no whole reply came in time: possibly billed, and one
    failed call to every caller, never the end of the run that made it."""
    possibly_billed = True


# Statuses that mean "refused before any generation, try again shortly":
# rate limits (429), service unavailable (503) and overload (529). 500, 502,
# 504 and 408 are NOT retried (OpenRouter can return 502 after a model ran): the
# model may have generated (and billed) before the error, and one budget
# reservation must not cover several billed attempts. Timeouts are not retried
# for the same reason.
RETRYABLE = frozenset({429, 503, 529})
RETRY_DELAYS = (2.0, 8.0)  # seconds before the second and third attempts, plus a little jitter


# OpenRouter holds the worst case of every running request against a share of the account's
# credit. A request that doesn't fit beside the others is refused with HTTP 402 before any
# model sees it, although the account has credit (its "limits" page). Room comes back as the
# others end, so that refusal alone is waited out, inside the same call and time limit.
IN_FLIGHT = "openrouter_in_flight_budget"
ROOM_WAIT_S = 180.0         # the most one call waits for room
ROOM_PAUSE_S = (5.0, 60.0)  # one pause: the service's Retry-After, kept between these


def limit_source(body: bytes) -> tuple[str, str]:
    """Which limit OpenRouter says refused a call, and why: short codes only, else blank."""
    try:
        said = json.loads(body)["error"]["metadata"]
        found = [said.get("limit_source"), said.get("reason")]
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", ""
    return tuple(x if isinstance(x, str) and re.fullmatch(r"[a-z_]{1,60}", x) else "" for x in found)


def refusal_codes(body: bytes) -> list[str]:
    """What the log may say about a refusal: the service's own short codes, and which kind of
    block it describes. Never its text, which can quote what was sent."""
    try:
        said = json.loads(body)["error"]["metadata"]
        kind = said.get("error_type")
        blocks = [name for key, name in (("reasons", "moderation"), ("patterns", "guardrail")) if key in said]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    kind = [kind] if isinstance(kind, str) and re.fullmatch(r"[a-z_]{1,60}", kind) else []
    return [x for x in (*limit_source(body), *kind, *blocks) if x]


def room_pause() -> float:
    said = str(_RETRY_AFTER.get() or "")
    least, most = ROOM_PAUSE_S
    return min(max(float(said) if re.fullmatch(r"[0-9]{1,6}", said) else 20.0, least), most)


@dataclass(frozen=True)
class Completion:
    provider: str
    vendor: str
    model: str
    text: str
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None  # estimate; None when the model has no known price
    truncated: bool = False  # output hit max_tokens
    usage: dict = field(default_factory=dict)  # numeric provider usage (cached, reasoning...)
    # False when the service reported no usage and no price, so cost_usd is this
    # side's estimate, not a measurement. Spend limits must not treat it as known.
    measured: bool = True
    # The AJ LLM Layer's id for this call, to grade the answer with later.
    call_id: str | None = None


CACHE = {"type": "ephemeral"}


def cached_blocks(text: str) -> list[dict]:
    """A prompt as one text block marked for the provider's prompt cache."""
    return [{"type": "text", "text": text, "cache_control": dict(CACHE)}]


def mark_newest_turn(messages: list[dict]) -> list[dict]:
    """A copy of the conversation with the newest user turn marked as a cache
    breakpoint, so the next call reads everything before it from the cache.
    The runtime's own messages (and its budget estimate) are left untouched."""
    out = [dict(m) for m in messages]
    if len(out) < 2:
        return out  # the system prompt is cached; a breakpoint pays off from the next turn
    for m in reversed(out):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            m["content"] = cached_blocks(m["content"])
            break
    return out


class Redactor(logging.Filter):
    """Logging filter that masks any configured secret value."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s and len(s) >= 8]

    def mask(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "[REDACTED]")
        return text

    def filter(self, record):
        record.msg = self.mask(str(record.getMessage()))
        record.args = ()
        return True


def generation_id(body: bytes) -> str | None:
    """OpenRouter's own id for the call an error answers, where its reply names one."""
    try:
        said = json.loads(body)
        found = {x for x in (said.get("id"), said.get("request_id")) if x is not None}
    except (ValueError, AttributeError, TypeError):
        return None
    one = found.pop() if len(found) == 1 else None
    return one if isinstance(one, str) and re.fullmatch(r"gen-[A-Za-z0-9-]{6,80}", one) else None


class Provider:
    name = ""
    host = ""
    key_env = ""

    def __init__(self, model: str, budget: Budget, api_key: str | None = None,
                 transport: Transport = urllib_transport, timeout: float = 120.0,
                 *, sleep: Callable[[float], None] = time.sleep):
        self.model = model
        self.budget = budget
        self._key = api_key if api_key is not None else os.environ.get(self.key_env, "")
        self.transport = transport
        self.timeout = timeout
        self.sleep = sleep
        self.retries = 0  # transient failures retried by this provider

    def __repr__(self):  # never include the key
        return f"{type(self).__name__}(model={self.model!r})"

    @property
    def vendor(self) -> str:
        """Underlying model vendor, which is what independence is judged on."""
        return self.name

    def _encode(self, body: bytes) -> bytes:
        """The request body as it goes on the wire."""
        return body

    def _post(self, path: str, headers: dict, payload: dict) -> dict:
        url = self._url(path)
        if urlsplit(url).netloc != self.host:
            raise ProviderError("refusing to send credentials to an unexpected host")
        data = self._encode(json.dumps(payload).encode())
        ends = time.monotonic() + MAX_REPLY_S        # the whole call: every attempt and the waits between
        sent, waited, delays = 0, 0.0, [*RETRY_DELAYS, None]
        while delays:
            delay = delays.pop(0)
            pause = delay and delay + random.uniform(0, delay / 4)   # jitter: do not retry in step
            try:
                token = _CALL_ENDS.set(ends)
                _RETRY_AFTER.set(None)
                try:
                    status, body = self.transport("POST", url, headers, data, self.timeout)
                finally:
                    _CALL_ENDS.reset(token)
            except TimeoutError as exc:
                raise ReplyTimeout(f"{self.name}: {str(exc)[:80] or 'the reply timed out'}") from None
            except urllib.error.URLError as exc:
                # Only a connection that never opened (refused, or the name did
                # not resolve) is safe to retry: nothing was sent. A reset, a TLS
                # failure or a timeout may come after the request ran.
                reason = getattr(exc, "reason", None)
                unsent = isinstance(reason, (ConnectionRefusedError, socket.gaierror))
                if delay is None or not unsent:
                    error = ProviderError(f"{self.name} unreachable")
                    error.possibly_billed = not unsent
                    raise error from None
                status, body = 0, b""
            sent += status != 0
            if status == 402 and limit_source(body)[0] == IN_FLIGHT:
                room = room_pause()
                room += random.uniform(0, room / 4)
                if waited + room <= ROOM_WAIT_S and time.monotonic() + room < ends:
                    waited += room
                    log.warning("%s has no room for %s beside the calls now running; trying again in %.0f s",
                                self.name, self.model, room)
                    self.sleep(room)
                    delays.insert(0, delay)          # not one of the three attempts
                    continue
            if status not in RETRYABLE and status != 0 or delay is None or time.monotonic() + pause >= ends:
                break
            self.retries += 1
            log.warning("%s HTTP %s; retrying in %.0f s", self.name, status or "unreachable", delay)
            self.sleep(pause)
            if time.monotonic() >= ends:     # the wait took longer than asked: nothing more is sent
                break
        if status == 0:
            raise ProviderError(f"{self.name} unreachable")
        if status >= 300:  # includes a redirect that was not followed
            kind, host = "error", ""
            try:
                err = json.loads(body).get("error", {})
                said = str(err if isinstance(err, str) else (err.get("type") or err.get("code") or kind))
                if re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", said):
                    kind = said          # a short code only: free text could quote what was sent
                name = (err.get("metadata") or {}).get("provider_name") if isinstance(err, dict) else None
                if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,16}(?: [A-Za-z0-9_.-]{1,16}){0,2}", name):
                    host = f" from {name}"          # which of OpenRouter's hosts refused
            except (ValueError, AttributeError):
                pass
            log.warning("%s refused %s: HTTP %s (%s)%s%s", self.name, self.model, status, str(kind)[:60], host,
                        "".join(f", {x}" for x in refusal_codes(body)))
            error = ProviderError(f"{self.name} HTTP {status} ({str(kind)[:60]})")
            error.kind, error.status, error.limit = str(kind), status, limit_source(body)[0]
            # Of the last attempt alone, so of no use once an earlier one was also sent.
            error.generation = generation_id(body) if sent == 1 else None
            self._refused(error, body)
            raise error
        try:
            return json.loads(body)
        except ValueError:
            raise ProviderError(f"{self.name} returned non-JSON") from None

    def _refused(self, error: ProviderError, body: bytes) -> None:
        """A service that says whether a refused request reached a model marks the
        error here."""

    def _url(self, path: str) -> str:
        return f"https://{self.host}{path}"

    def complete(self, system: str, prompt: str, max_tokens: int = 256,
                 task: str | None = None) -> Completion:
        return self.chat(system, [{"role": "user", "content": prompt}], max_tokens, task)

    def chat(self, system: str, messages: list[dict], max_tokens: int = 1024,
             task: str | None = None) -> Completion:
        """Multi-turn call. ``messages`` alternate user/assistant text turns."""
        if not self._key:
            raise ProviderError(f"{self.key_env} not configured")
        if not messages or messages[0]["role"] != "user":
            raise ValueError("conversation must start with a user turn")
        prompt_text = system + "".join(m["content"] for m in messages)
        res = self.budget.reserve(self.name, self.model, prompt_text, max_tokens, task)
        started = time.monotonic()
        usage, exact_model = {}, None
        try:
            data = self._request(system, messages, max_tokens)
            model = data.get("model")
            if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_./:@+-]{1,200}", model):
                exact_model = model
            usage = numeric_usage(data.get("usage"))
            text, tin, tout = self._parse(data)
            tin, tout = token_count(tin), token_count(tout)
            truncated = self._truncated(data)
        except BaseException as exc:
            # Only an explicit pre-send failure can release the weekly hold.
            if isinstance(exc, ProviderError) and getattr(exc, "possibly_billed", None) is False:
                self.budget.release(res)
                raise
            # The request may have been billed; retain the reservation estimate,
            # and say so to callers that keep their own per-task limits.
            try:
                exc.possibly_billed = getattr(exc, "possibly_billed", True)
            except Exception:  # noqa: BLE001, S110  an exception that refuses attributes
                pass
            # A charge the service reported for a reply that was then refused
            # (a Layer answer from the wrong vendor) is known: it settles at that
            # figure, not at the estimate (QA on #247, R1-F3).
            billed = getattr(exc, "billed_usd", None)
            self.budget.settle(res, None, None, response_model=exact_model,
                               duration=time.monotonic() - started, status="error", usage=usage,
                               actual_usd=billed)
            raise
        actual = self._actual_cost()
        spent = self.budget.settle(res, tin, tout, response_model=exact_model,
                                   duration=time.monotonic() - started, usage=usage,
                                   actual_usd=actual)
        # Settled from the service's own figure or from counted tokens: measured.
        # With neither, settle() falls back to the reservation's character
        # estimate: an estimate, not a measurement (QA counts its own worst case).
        return Completion(self.name, self.vendor, exact_model or self.model, text, tin, tout,
                          spent, truncated, usage,
                          measured=actual is not None or (tin is not None and tout is not None),
                          call_id=self._call_id())

    def _truncated(self, data) -> bool:
        return False

    def _actual_cost(self) -> float | None:
        """The cost the service reported for the last call, if it reports one;
        otherwise the spend controls price the tokens themselves."""
        return None

    def _call_id(self) -> str | None:
        """The service's id for the last call, where answers can be graded."""
        return None

    def _request(self, system, messages, max_tokens) -> dict:
        raise NotImplementedError

    def _parse(self, data) -> tuple[str, int | None, int | None]:
        raise NotImplementedError


class OpenAIProvider(Provider):
    name, host, key_env = "openai", "api.openai.com", "OPENAI_API_KEY"

    def _request(self, system, messages, max_tokens):
        return self._post("/v1/chat/completions",
                          {"Authorization": f"Bearer {self._key}",
                           "Content-Type": "application/json"},
                          {"model": self.model, "max_completion_tokens": max_tokens,
                           "messages": [{"role": "system", "content": system}, *messages]})

    def _truncated(self, data):
        return ((data.get("choices") or [{}])[0].get("finish_reason") == "length")

    def _parse(self, data):
        usage = data.get("usage") or {}
        choices = data.get("choices") or [{}]
        text = (choices[0].get("message") or {}).get("content") or ""
        return text, usage.get("prompt_tokens"), usage.get("completion_tokens")


class OpenRouterProvider(OpenAIProvider):
    name, host, key_env = "openrouter", "openrouter.ai", "OPENROUTER_API_KEY"

    def key_limit(self) -> dict:
        """Read this key's hard credit limit (metadata call, no model usage).
        Returns booleans only, so the result is safe for public logs."""
        if not self._key:
            raise ProviderError(f"{self.key_env} not configured")
        status, body = self.transport("GET", f"https://{self.host}/api/v1/key",
                                      {"Authorization": f"Bearer {self._key}"}, None,
                                      self.timeout)
        if status >= 400:
            raise ProviderError(f"openrouter HTTP {status}")
        data = (json.loads(body) or {}).get("data") or {}
        budgets = [b for b in data.get("budgets") or [] if b.get("limit_usd") is not None]
        limit_set = data.get("limit") is not None or bool(budgets) or bool(
            data.get("effective_budget"))
        remaining = data.get("limit_remaining")
        limit = data.get("limit")
        low = bool(limit and remaining is not None and remaining < 0.1 * limit)
        return {"hard_limit_set": limit_set, "verified_via_api": True,
                "remaining_below_10_percent": low}

    @property
    def vendor(self) -> str:
        # "google/gemini-..." is a Google model even though routed via OpenRouter.
        return self.model.split("/", 1)[0] if "/" in self.model else "openrouter"

    def _request(self, system, messages, max_tokens):
        from .policy import explicit_cache, reasoning_cap
        if explicit_cache(self.vendor):
            system_msg = {"role": "system", "content": cached_blocks(system)}
            messages = mark_newest_turn(messages)
        else:
            system_msg = {"role": "system", "content": system}
        payload = {"model": self.model, "max_tokens": max_tokens,
                   "messages": [system_msg, *messages],
                   "usage": {"include": True}}  # report the actual charge, cache discounts included
        cap = reasoning_cap(self.vendor, max_tokens)
        if cap:
            # Leave room for the visible reply (runtime/policy.py).
            payload["reasoning"] = {"max_tokens": cap}
        return self._post("/api/v1/chat/completions",
                          {"Authorization": f"Bearer {self._key}",
                           "Content-Type": "application/json"}, payload)


# The buttons in Quadrahelm's chat: who may answer. Change a label or note here
# and the page follows; the first is where everyone starts (the administrator's decision).
# ``sends`` is what the Layer is told: personal data goes only to approved companies.
MODEL_CHOICES = (
    {"id": "all", "label": "Every model",
     "note": "Any AI company can answer, including ones that keep or train on what you send: your message, "
             "attached files, task titles and anything looked up on GitHub.",
     "sends": {"data_class": "non_personal", "model_pool": "all"}},
    {"id": "open", "label": "Open source",
     "note": "Only open source models. The company running one may still keep or train on what you send.",
     "sends": {"data_class": "non_personal", "model_pool": "open"}},
    {"id": "private", "label": "Private",
     "note": "Only approved companies whose terms say they don't train on what you send. "
             "Some keep it for a short time to check for abuse.",
     "sends": {"data_class": "personal", "model_pool": "private"}},
)
# Private unless a chat request says otherwise, so nothing else that uses the
# chat's provider is opened up by accident.
_MODEL_CHOICE: contextvars.ContextVar = contextvars.ContextVar("model_choice", default="private")


# One company the person asked for by name ("switch to Anthropic"), as the Layer
# spells it, or None: the Layer chooses. The buttons above still apply to it.
_COMPANY_CHOICE: contextvars.ContextVar = contextvars.ContextVar("company_choice", default=None)
CHAT_COMPANIES = ("anthropic", "openai", "xai", "gemini", "deepseek", "mistral", "qwen", "moonshot", "zai", "meta")


ANOTHER_COMPANY = "the Layer answered from another company than the one asked for:"


def model_choice() -> str:
    return _MODEL_CHOICE.get()


def company_choice() -> str | None:
    return _COMPANY_CHOICE.get()


@contextlib.contextmanager
def choosing_models(choice, company=None):
    """Answer this chat request with the person's choice. The page always states one
    once it shows the buttons; anything missing or unrecognised is private.
    ``company``: answer only from this company; anything unrecognised leaves it to the Layer."""
    named = _COMPANY_CHOICE.set(company if isinstance(company, str) and company in CHAT_COMPANIES else None)
    token = _MODEL_CHOICE.set(choice if choice in [c["id"] for c in MODEL_CHOICES] else "private")
    try:
        yield
    finally:
        _MODEL_CHOICE.reset(token)
        _COMPANY_CHOICE.reset(named)


COMPANY_CREDIT = "company_credit"       # the Layer: the pinned company's account is out of credit
# How long a maker whose account can't pay is left alone before it is asked first again.
MAKER_REST_S = 600.0


class AJLayerProvider(Provider):
    """AJ's own LLM Layer (github.com/AJ78607860/AJ-LLM-Layer), ``POST /v1/complete``.

    The Layer holds the provider keys and picks the model for each call from
    evidence of correct answers and price; this side sends only its own app key
    for the Layer. ``model`` here is the tier asked for (``fast``, ``standard``
    or ``smart``). The Layer may escalate to a stronger tier, so the spend
    controls reserve at the Layer's most expensive model (see
    ``budget.DEFAULT_PRICES``) and then record the cost the Layer reports.
    """
    name, key_env = "ajllm", "AJ_LLM_LAYER_KEY"
    TIERS = ("fast", "standard", "smart")
    # Ledger's Lab's vendor names (what independence is judged on) and the
    # Layer's provider names, where they differ.
    LAYER_NAMES = {"x-ai": "xai", "moonshotai": "moonshot", "z-ai": "zai"}
    VENDOR_NAMES = {layer: ours for ours, layer in LAYER_NAMES.items()}

    def __init__(self, base_url: str, budget: Budget, tier: str = "standard",
                 data_class: str = "personal", purpose: str = "quadrahelm",
                 pin: str | None = None, model_pin: str | None = None,
                 encoded: bool = False, person_chooses: bool = False,
                 listed_as: str | None = None, reseller: str | None = None,
                 effort: str | None = None, **kw):
        """``pin``: answer only from this vendor (Ledger's Lab's name, such as
        ``openai`` or ``anthropic``). The Layer is asked to narrow to it, and a
        reply from any other vendor is refused, so a reviewer's independence
        from the author holds whatever the Layer would have chosen.
        ``model_pin``: one exact model of that vendor, when wanted.
        ``encoded``: send the body base64-encoded, for requests that carry
        source code (the Layer must be new enough to accept it).
        ``person_chooses``: each call follows ``choosing_models`` instead of ``data_class``.
        ``listed_as``: the name this pinned model has in the spend controls and the
        control registry, instead of the tier.
        ``reseller``: the company the Layer buys the pinned model from, when that is
        not its maker. ``pin`` stays the maker, which is what independence is judged on.
        ``effort``: how hard the model may think; None leaves it at its own default."""
        if pin is not None and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", pin):
            raise ValueError("the vendor pin must be a vendor name such as openai")
        # One spelling per vendor (``xai`` and ``x-ai`` are the same company), so
        # the pin matches the normalised reply and duplicates are seen (QA on #247, R1-F4).
        pin = self.canonical(pin)
        if model_pin is not None and (pin is None
                                      or not re.fullmatch(r"[a-zA-Z0-9._:/-]{1,100}", model_pin)):
            raise ValueError("a model pin needs a vendor pin and a plain model ID")
        if (listed_as or reseller) and model_pin is None:
            raise ValueError("a listed name or a reseller needs a model pin")
        if reseller and not model_pin.startswith(f"{pin}/"):
            raise ValueError("a resold model is named vendor/model, by the pinned vendor")
        self.tier, self.reseller, self.effort = tier, reseller, effort
        self.pin, self.model_pin, self.encoded = pin, model_pin, encoded
        # (reseller, its name for the same model, effort): asked when the maker's own account
        # can't pay. ``_maker_rests`` is when the maker is asked first again.
        self.spare: tuple[str, str, str | None] | None = None
        self._maker_rests = 0.0
        parts = urlsplit((base_url or "").strip())
        if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
            raise ValueError("AJ_LLM_LAYER_URL must be an https:// address")
        if tier not in self.TIERS:
            raise ValueError(f"tier must be one of {', '.join(self.TIERS)}")
        if data_class not in ("personal", "non_personal", "code"):
            raise ValueError("data_class must be personal, non_personal or code")
        try:
            port = parts.port
        except ValueError:
            raise ValueError("AJ_LLM_LAYER_URL has an invalid port") from None
        name = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        self.host = name if port is None else f"{name}:{port}"
        self.base_path = parts.path.rstrip("/")
        if self.base_path.endswith("/v1"):
            self.base_path = self.base_path[:-3]
        self.data_class, self.purpose, self.person_chooses = data_class, purpose, person_chooses
        # Per-thread: the Tower answers several people at once with one provider.
        self._last = threading.local()
        if kw.get("transport", urllib_transport) is urllib_transport:
            kw["transport"] = no_redirect_transport
        super().__init__(listed_as or tier, budget, **kw)

    @classmethod
    def canonical(cls, vendor: str | None) -> str | None:
        """Ledger's Lab's name for a vendor, whichever spelling was given."""
        return None if vendor is None else cls.VENDOR_NAMES.get(vendor, vendor)

    @property
    def vendor(self) -> str:
        # Pinned: always the pin (a reply from anyone else is refused in _parse).
        # Otherwise unknown until the Layer answers; then the provider it actually
        # used, for this thread.
        if self.pin:
            return self.pin
        return getattr(self._last, "vendor", None) or "ajllm"

    def _url(self, path):
        return f"https://{self.host}{self.base_path}{path}"

    def _request(self, system, messages, max_tokens):
        """One call. When the maker's own account refused it before any model was asked, the
        same model is asked for once more, from the company that resells it. Nothing was
        billed for the refusal, so the call's one reservation still covers it."""
        own = (self.reseller, self.model_pin, self.effort)
        if self.spare and time.monotonic() < self._maker_rests:
            return self._ask_layer(system, messages, max_tokens, self.spare)
        try:
            return self._ask_layer(system, messages, max_tokens, own)
        except ProviderError as exc:
            if not self.spare or not getattr(exc, "maker_cannot_pay", False):
                raise
            log.warning("%s: its maker's account can't be used on the AJ LLM Layer now; asking %s for it",
                        self.model, self.spare[0])
        self._maker_rests = time.monotonic() + MAKER_REST_S
        return self._ask_layer(system, messages, max_tokens, self.spare)

    def _ask_layer(self, system, messages, max_tokens, route):
        # The route is this thread's own: another thread's call may be on the other one.
        self._last.route = reseller, model_pin, effort = route
        self._last.cost, self._last.vendor, self._last.call_id = None, None, None
        self._last.answered = None
        payload = {"system": system, "messages": messages, "tier": self.tier,
                   "data_class": self.data_class, "purpose": self.purpose,
                   "max_tokens": max_tokens,
                   "timeout_seconds": max(1.0, min(self.timeout - 2.0, 600.0))}
        if effort:
            payload["effort"] = effort
        if self.person_chooses:
            payload.update(next(c["sends"] for c in MODEL_CHOICES if c["id"] == model_choice()))
            if company_choice() and not self.pin:
                payload["providers"] = [company_choice()]
        if self.pin:
            payload["providers"] = [reseller or self.LAYER_NAMES.get(self.pin, self.pin)]
            if model_pin:
                payload["model"] = model_pin
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        if self.encoded:
            headers["X-AJ-Body-Encoding"] = "base64"
        return self._post("/v1/complete", headers, payload)

    # Refusals made before any model wrote an answer: out of credit, a missing key, a
    # limit. A timeout, or a server error behind the Layer, may still have been billed.
    UNBILLED = frozenset({"quota", "rate_limit", "auth", "not_configured", "too_costly", "app_limit"})

    def _refused(self, error, body):
        """The Layer names every try. When none of them can have cost anything, the
        call is not counted, so one company's empty account can't use up a pull
        request's limit."""
        try:
            data = json.loads(body)
            if data["error"] == "app_limit":
                error.limit = "layer_app_week"       # every model here is paid under it
            elif data["error"] == "quota" and self.pin:
                error.limit = COMPANY_CREDIT         # this company's own account; the others still answer
                error.reseller = getattr(self._last, "route", (self.reseller,))[0]   # or the reseller's
            tries = [t["outcome"] for t in data["attempts"]]
            free = data["error"] in self.UNBILLED and all(
                t in self.UNBILLED or t.startswith("skipped:") for t in tries)
        except (ValueError, KeyError, TypeError, AttributeError):
            return
        if free:
            error.possibly_billed = False
            error.maker_cannot_pay = data["error"] in ("quota", "auth", "not_configured")

    def _encode(self, body):
        # The edge in front of the Layer refuses bodies that hold SQL or shell
        # text as if they were attacks, and a code review often does.
        return base64.b64encode(body) if self.encoded else body

    def _parse(self, data):
        reseller, model_pin, _ = getattr(self._last, "route", None) or (self.reseller, self.model_pin, None)
        call_id = data.get("call_id")
        if isinstance(call_id, str) and re.fullmatch(r"call_[a-f0-9]{24}", call_id):
            self._last.call_id = call_id
        usage = data.get("usage") or {}
        # A count that isn't a whole number of 0 or more is unknown, not zero (QA on #247, R6-F1).
        tin, tout = token_count(usage.get("input_tokens")), token_count(usage.get("output_tokens"))
        self._last.cost = _plausible_cost(data.get("cost_usd"), tin, tout)
        if self._last.cost is None and tin == 0 and tout == 0:
            tin = tout = None        # no believable cost and no usage: nothing to price, so unknown
        vendor = data.get("provider")
        if isinstance(vendor, str) and re.fullmatch(r"[a-z0-9_-]{1,40}", vendor):
            # A resold model counts as its maker's only when the reply names that exact model.
            resold = reseller and vendor == reseller and data.get("model") == model_pin
            self._last.vendor = self.pin if resold else self.VENDOR_NAMES.get(vendor, vendor)
            model, how = data.get("model"), data.get("selection")
            self._last.answered = {
                "company": vendor,
                "model": model if isinstance(model, str) and re.fullmatch(r"[\w.:/@-]{1,100}", model) else None,
                "how": how if isinstance(how, str) and re.fullmatch(r"[a-z_]{1,30}", how) else None}
        refused = None
        if self.pin and getattr(self._last, "vendor", None) != self.pin:
            # Fail closed: the call was made (and may be billed), but an answer
            # from another vendor, or from an unnamed one, is never used.
            refused = ProviderError(f"the Layer answered from {self._last.vendor or 'an unnamed provider'}, "
                                    f"not the pinned {self.pin}")
        elif model_pin and data.get("model") != model_pin:
            refused = ProviderError(f"the Layer answered from another model, not the pinned {model_pin}")
        elif self.person_chooses and company_choice() and vendor != company_choice():
            refused = ProviderError(f"{ANOTHER_COMPANY} {self._last.vendor or 'an unnamed provider'}")
        if refused is not None:
            # Billed and refused: the reported charge (already checked by
            # _plausible_cost) travels with the error; None when unknown.
            refused.possibly_billed = True
            refused.billed_usd = self._last.cost
            raise refused
        return (data.get("text") or ""), tin, tout

    def _truncated(self, data):
        return data.get("finish_reason") == "max_tokens"

    def _actual_cost(self):
        return getattr(self._last, "cost", None)

    def _call_id(self):
        return getattr(self._last, "call_id", None)

    def answered(self) -> dict | None:
        """Who answered this thread's last call, as the Layer reported it, or None."""
        return getattr(self._last, "answered", None)

    def grade(self, call_id: str | None, correct: bool) -> threading.Thread | None:
        """Tell the Layer whether an earlier answer was right, so it learns which
        model is good. Only the call's id and the grade are sent. It is free, runs
        in the background and never fails the caller: a lost grade is only a lost
        grade. Grade only on evidence, never because a call returned something."""
        if not call_id or not self._key:
            return None

        def send():
            try:
                status, _ = self.transport(
                    "POST", self._url("/v1/feedback"),
                    {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
                    json.dumps({"call_id": call_id, "correct": correct}).encode(), 10.0)
                if status >= 300:
                    log.info("grade not recorded: HTTP %s", status)
            except Exception as exc:  # noqa: BLE001  never the caller's problem
                log.info("grade not recorded: %s", type(exc).__name__)
        thread = threading.Thread(target=send, daemon=True)
        thread.start()
        return thread


MAX_REPORTED_USD = 50.0  # one chat call never costs this; anything above is not believed


def _plausible_cost(cost, input_tokens, output_tokens) -> float | None:
    """A cost the Layer reported, or None (then the tokens are priced at the
    ceiling). A boolean, non-finite, negative or absurd value is not believed,
    and neither is $0 unless the Layer also reports exactly zero tokens each
    way: missing counts mean unknown usage, never no usage (QA on #247, R6-F1)."""
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return None
    cost = float(cost)
    if not math.isfinite(cost) or cost < 0 or cost > MAX_REPORTED_USD:
        return None
    if cost == 0 and not (input_tokens == 0 and output_tokens == 0):
        return None
    return cost


class AnthropicProvider(Provider):
    name, host, key_env = "anthropic", "api.anthropic.com", "ANTHROPIC_API_KEY"
    api_version = "2026-10-21"
    effort = "low"

    def _request(self, system, messages, max_tokens):
        return self._post("/v1/messages",
                          {"x-api-key": self._key, "anthropic-version": self.api_version,
                           "content-type": "application/json"},
                          {"model": self.model, "max_tokens": max_tokens,
                           "system": cached_blocks(system),
                           "output_config": {"effort": self.effort},
                           "messages": mark_newest_turn(messages)})

    def _truncated(self, data):
        return data.get("stop_reason") == "max_tokens"

    def _parse(self, data):
        if data.get("stop_reason") == "refusal":
            raise ProviderError("anthropic refused the request")
        usage = data.get("usage") or {}
        text = "".join(b.get("text", "") for b in data.get("content", [])
                       if b.get("type") == "text")
        return text, usage.get("input_tokens"), usage.get("output_tokens")


ADAPTERS = {"openai": OpenAIProvider, "anthropic": AnthropicProvider,
            "openrouter": OpenRouterProvider}
DEFAULT_MODELS = {"openai": "gpt-6.2-sol", "anthropic": "claude-opus-5-5",
                  "openrouter": "google/gemini-3.6-flash"}


def provider_limit_status(providers: list[Provider]) -> dict:
    """Which providers have a verifiable hard spending limit. OpenAI and
    Anthropic do not expose project or workspace limits to standard API
    keys, so those are reported as set in the provider console only."""
    out = {}
    for p in providers:
        if isinstance(p, OpenRouterProvider):
            try:
                out[p.name] = p.key_limit()
            except ProviderError as exc:
                out[p.name] = {"hard_limit_set": None, "verified_via_api": False,
                               "error": str(exc)}
        else:
            out[p.name] = {"hard_limit_set": None, "verified_via_api": False,
                           "note": "not readable with a standard API key; set and check "
                                   "in the provider console"}
    return out


def make_provider(name: str, budget: Budget, model: str | None = None, **kw) -> Provider:
    if name not in ADAPTERS:
        raise ValueError(f"unknown provider {name!r}")
    model = model or os.environ.get(f"LEDGERSLAB_{name.upper()}_MODEL") or DEFAULT_MODELS[name]
    return ADAPTERS[name](model, budget, **kw)


__all__ = ["ADAPTERS", "AnthropicProvider", "BudgetRefused", "Completion", "OpenAIProvider",
           "OpenRouterProvider", "Provider", "ProviderError", "Redactor", "make_provider",
           "provider_limit_status",
           "urllib_transport"]
