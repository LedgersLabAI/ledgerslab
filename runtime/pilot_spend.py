"""The administrator's weekly budget and the OpenRouter key's own limit,
shared by all configured pilot models.

The key's own limit (weekly-resetting or non-resetting, at most the
configured weekly budget) stays the provider-side source of truth and is
never changed here.
The runtime additionally enforces the weekly budget against the aggregate
charges OpenRouter reports for the key this UTC week, including BYOK charges
when the key's limit does not already include them. Every run, and every other
workflow that uses the same key, therefore draws on one weekly allowance.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from contextlib import contextmanager

from .budget import cost
from .providers import _CALL_ENDS, OpenRouterProvider, ProviderError, urllib_transport

# OpenRouter vendor prefixes a model may come from. The work team is still
# at least three distinct vendors for autonomous work. Manual pilots retain three.
VENDORS = ("openai", "anthropic", "x-ai", "google", "moonshotai", "deepseek", "qwen", "mistralai", "z-ai")
BENCH_MAX_MODELS = 8
# Hosts OpenRouter treats as "zero retention" by default although they may keep
# prompts to look into abuse ("Safety Retention"). Only the account's own "ZDR only"
# privacy setting shuts out every such host; these are the ones its guide names.
SAFETY_RETENTION_HOSTS = ("google-vertex",)


def _positive(value) -> bool:
    return type(value) in (int, float) and 0 < value and math.isfinite(value)


def _amount(value) -> bool:
    return type(value) in (int, float) and 0 <= value and math.isfinite(value)


_MASKED_KEY = re.compile(r"sk-or-v1-([0-9A-Za-z]{3})\.\.\.([0-9A-Za-z]{3,4})")


def masked_key_matches(label, key: str) -> bool:
    """GET /api/v1/key reports ``label`` as a masked copy of the key itself
    (for example ``sk-or-v1-120...7a3``), not the key's display name. Accept it
    only when it is consistent with the key actually in use."""
    match = _MASKED_KEY.fullmatch(label) if isinstance(label, str) else None
    return bool(match and key.startswith("sk-or-v1-") and len(key) > 16
                and key[9:12] == match.group(1) and key.endswith(match.group(2)))


def _unverified(reason: str) -> ProviderError:
    # The reason names the failed check only; never key material or amounts.
    return ProviderError(f"weekly OpenRouter cap could not be verified: {reason}")


def weekly_aggregate(data: dict) -> float:
    """Credit usage plus external BYOK charges this UTC week (OpenRouter reports
    them separately whatever the key's BYOK-in-limit flag says)."""
    return data["usage_weekly"] + data["byok_usage_weekly"]


def weekly_remaining(data: dict, cap: float) -> float:
    """Spendable USD this week, or raise if the key cannot be verified.

    ``cap`` (the agents' share of the week) is held here: before every call, the
    key's own weekly usage, as OpenRouter reports it, is taken off it. A key whose
    limit is above ``cap`` is accepted, and preflight warns about it (AJ, 30 Dec
    2026). The limit is still needed: OpenRouter enforces it atomically across
    every consumer of the key, so it is the last stop if this count is ever wrong,
    or if runs going at once each see the same money left. When that limit
    excludes BYOK, BYOK charges would escape it, so the key is accepted only
    while it reports no BYOK usage this week.
    """
    checks = (
        (isinstance(data, dict), "key metadata is not an object"),
        (isinstance(data, dict) and _positive(data.get("limit")), "key has no positive credit limit"),
        (isinstance(data, dict) and "limit_reset" in data
         and data.get("limit_reset") in (None, "weekly"),
         "key limit must reset weekly or never"),
        (isinstance(data, dict) and _amount(data.get("limit_remaining"))
         and _positive(data.get("limit")) and data["limit_remaining"] <= data["limit"],
         "key limit_remaining is missing or inconsistent"),
        (isinstance(data, dict) and _amount(data.get("usage_weekly")),
         "key usage_weekly is missing"),
        (isinstance(data, dict) and _amount(data.get("byok_usage_weekly")),
         "key byok_usage_weekly is missing"),
        (isinstance(data, dict) and data.get("is_provisioning_key") is not True
         and data.get("is_management_key") is not True,
         "a management or provisioning key cannot make paid calls"),
    )
    for ok, reason in checks:
        if not ok:
            raise _unverified(reason)
    if data.get("include_byok_in_limit") is not True and data["byok_usage_weekly"] > 0:
        raise ProviderError("BYOK charges are outside the key's provider ceiling; "
                            "weekly OpenRouter budget cannot be enforced atomically")
    remaining = min(data["limit_remaining"], cap - weekly_aggregate(data))
    if not remaining > 0:
        raise ProviderError("weekly OpenRouter budget exhausted, including provider charges")
    return remaining


DOUBT_S = 3600.0        # how long a request that may have been billed still counts as under way
SETTLE_S = (1.0, 4.0)   # waits before each look for the service's own record of a refused request
METADATA_S = 60.0       # a whole look at the key, before a paid call's own time limit starts


class InFlight:
    """The most the requests now under way on one key may cost. Agents working at
    once see the same remaining credit, so each request must fit beside the others.
    A request that was sent and brought no answer may still be running at the service,
    with its charge not yet in the credit reading: it keeps counting for ``DOUBT_S``."""

    def __init__(self, clock=time.monotonic):
        self.lock, self.usd, self.doubtful, self.clock = threading.Lock(), 0.0, [], clock

    def held(self) -> float:
        return self.usd + sum(usd for until, usd in self.doubtful if until > self.clock())

    @contextmanager
    def hold(self, bound: float | None, remaining):
        """``remaining``: called under the lock, so no request ends between the reading and the claim."""
        with self.lock:
            self.doubtful = [(until, usd) for until, usd in self.doubtful if until > self.clock()]
            try:
                if bound is None or bound + self.held() > remaining():
                    raise ProviderError("remaining provider credit does not cover the requested token bound")
            except ProviderError as exc:
                exc.possibly_billed = False      # refused here: nothing was sent, so nothing is charged
                raise
            self.usd += bound
        try:
            yield
        except Exception as exc:
            if getattr(exc, "possibly_billed", True) and getattr(exc, "billed_usd", None) is None:
                with self.lock:
                    self.doubtful.append((self.clock() + DOUBT_S, bound))
            raise
        finally:
            with self.lock:
                self.usd -= bound


class PilotOpenRouter(OpenRouterProvider):
    """All pilot calls use this dedicated key, while review tracks model vendors."""
    # Only hosts that neither keep nor train on what they are sent (OpenRouter's
    # "zdr" and "data_collection"). A model with no such host is refused by
    # OpenRouter, never sent elsewhere. Required for private code (qa.private_route).
    no_storage = False
    # How hard the model may think, when its own default is too much (``calmer_effort``).
    effort = None

    def __init__(self, model, budget, key, label, cap, transport=urllib_transport):
        super().__init__(model, budget, api_key=key, transport=transport)
        self.label, self.cap = label, cap
        self.in_flight = InFlight()        # pilot_providers shares one between the models of a key

    def metadata(self, endpoint):
        token = _CALL_ENDS.set(time.monotonic() + METADATA_S)
        try:
            status, body = self.transport("GET", f"https://{self.host}{endpoint}",
                                          {"Authorization": f"Bearer {self._key}"}, None, 30)
            if status == 200:
                return json.loads(body)["data"]
        except (KeyError, OSError, TypeError, ValueError):
            pass
        finally:
            _CALL_ENDS.reset(token)
        raise ProviderError("OpenRouter pilot metadata unavailable")

    def verify_cap(self):
        data = self.metadata("/api/v1/key")
        # The configured label must identify this key: either OpenRouter's
        # display name (``name``, or ``label`` where it carries the name), or
        # the masked key that GET /api/v1/key reports as ``label``, checked
        # against the key actually in use.
        if not isinstance(data, dict):
            raise _unverified("key metadata is not an object")
        if (self.label not in (data.get("label"), data.get("name"))
                and not masked_key_matches(data.get("label"), self._key)):
            raise _unverified("key does not match LEDGERSLAB_PILOT_KEY_LABEL")
        return weekly_remaining(data, self.cap)

    def _charged(self, generation: str | None) -> float | None:
        """What the service's own record of this one call says it cost, or None: unknown.

        The key's usage is no proof. A charge can be posted after it is read, and other
        calls move it too, so a rise of nothing could hide a charge (AJ, 31 Dec 2026).
        No record, one for another call, or one paid through another key stays unknown.
        A cost of nothing needs the reason as well: OpenRouter doesn't charge for a call
        that ended in an error with no reply tokens."""
        if generation is None:
            return None
        for wait in SETTLE_S:
            self.sleep(wait)
            try:
                data = self.metadata(f"/api/v1/generation?id={generation}")
            except ProviderError:
                continue
            if not isinstance(data, dict) or data.get("id") != generation or data.get("is_byok") is not False:
                return None
            cost_, usage = data.get("total_cost"), data.get("usage")
            if not _amount(cost_) or not _amount(usage):
                return None
            most, tokens = max(cost_, usage), data.get("native_tokens_completion")
            return most if most > 0 or (type(tokens) is int and tokens == 0) else None
        return None

    def credit_left(self) -> float | None:
        """What one more request may cost on this key now, for sizing a reply; None when it
        can't be read. Only ``hold`` decides whether a request is sent."""
        try:
            left = self.verify_cap()
        except ProviderError:
            return None
        with self.in_flight.lock:
            return max(left - self.in_flight.held(), 0.0)

    def _request(self, system, messages, max_tokens):
        rates = self.budget.price(self.name, self.model)
        prompt_bytes = len(system.encode()) + sum(len(message["content"].encode()) + 16
                                                  for message in messages)
        bound = None if rates is None else cost(rates, prompt_bytes + 32, max_tokens)
        payload = {"model": self.model, "max_tokens": max_tokens,
                   "provider": {"allow_fallbacks": False},
                   "messages": [{"role": "system", "content": system}, *messages]}
        if self.no_storage:
            payload["provider"].update(zdr=True, data_collection="deny", ignore=[*SAFETY_RETENTION_HOSTS])
        if self.effort:
            payload["reasoning"] = {"effort": self.effort}
        with self.in_flight.hold(bound, self.verify_cap):
            try:
                response = self._post("/api/v1/chat/completions",
                                      {"Authorization": f"Bearer {self._key}",
                                       "Content-Type": "application/json"}, payload)
            except ProviderError as exc:
                # A refusal (HTTP 4xx) is a final answer, but not proof of its cost (QH-5):
                # only the service's record of this call is. Any other failure may
                # still be running, so it stays unknown.
                status = getattr(exc, "status", 0)
                if 400 <= status < 500 and status != 408:
                    exc.billed_usd = self._charged(getattr(exc, "generation", None))
                raise
        model = response.get("model")
        if not isinstance(model, str) or model.split("/", 1)[0] != self.vendor:
            raise ProviderError("pilot response vendor could not be verified")
        return response


EFFORTS = ("low", "medium", "high", "xhigh", "max")     # OpenRouter's scale; none switches thinking off


def calmer_effort(entry) -> str | None:
    """The effort to ask for when a model's own default would spend most of a reply
    on hidden thinking: the strongest it supports up to medium (half the reply).
    ``entry``: its line in OpenRouter's model list. None: leave the model as it is,
    because its default is medium or less, or the list doesn't say.

    Kimi and GLM default to "max" (about 95% of the reply) and DeepSeek to "high"
    (80%), and none of the three takes a limit in tokens. QA's bigger reviews were
    therefore cut off or empty, and paid for (29 Dec 2026)."""
    known = entry.get("reasoning") if isinstance(entry, dict) else None
    if not isinstance(known, dict):
        return None
    default, offered = known.get("default_effort"), known.get("supported_efforts")
    if default not in EFFORTS[2:] or not isinstance(offered, list):
        return None
    return next((e for e in ("medium", "low") if e in offered), None)


def pilot_providers(env, budget, transport=urllib_transport, bench=False, *, workforce=False, qa=False,
                    no_storage=False, left_out=None):
    """No fallback to credentials whose project caps cannot be verified.
    ``bench``: the benchmark compares 2 to BENCH_MAX_MODELS models from distinct
    known vendors. Only the autonomous workforce may use extra vendors.
    ``no_storage``: only models with a host that keeps nothing (``quiet_hosts``);
    the others' names are added to the ``left_out`` list."""
    key = env.get("LEDGERSLAB_PILOT_OPENROUTER_KEY")
    label = env.get("LEDGERSLAB_PILOT_KEY_LABEL")
    configured = env.get("LEDGERSLAB_PILOT_MODELS", "")
    if workforce and not bench:
        configured = env.get("LEDGERSLAB_WORKFORCE_MODELS") or configured
    if qa and not bench:
        # Quadrahelm QA may use a longer list of its own, so a fourth (or later)
        # company keeps the review-fix loop going when three are used up. The
        # agents' own list (LEDGERSLAB_PILOT_MODELS) is not changed by this.
        configured = env.get("LEDGERSLAB_QA_MODELS") or configured
    models = [model.strip() for model in configured.split(",")]
    cap = budget.policy.key_cap if budget.policy else None
    vendors = {model.split("/", 1)[0] for model in models if "/" in model}
    if not key or not label:
        raise ProviderError("the OpenRouter key and its exact label are required")
    if not cap:
        raise ProviderError("a weekly budget is required")
    if bench:
        if not (2 <= len(models) <= BENCH_MAX_MODELS) or len(vendors) != len(models) or not vendors <= set(VENDORS):
            raise ProviderError(f"the benchmark compares 2 to {BENCH_MAX_MODELS} explicit model IDs from distinct known vendors")
    elif workforce or qa:
        if (len(models) < 3 or (qa and len(models) > BENCH_MAX_MODELS) or len(vendors) != len(models) or not vendors <= set(VENDORS)
                or any(not m.partition("/")[2].strip() for m in models)):
            raise ProviderError("configure at least three explicit models from distinct known vendors")
    elif len(models) != 3 or len(vendors) != 3 or not vendors <= set(VENDORS):
        raise ProviderError("configure exactly three explicit model IDs from distinct pilot vendors")
    providers = [PilotOpenRouter(model, budget, key, label, cap, transport) for model in models]
    for provider in providers:
        provider.no_storage, provider.in_flight = no_storage, providers[0].in_flight
    providers[0].verify_cap()
    if no_storage:                # before prices: a model left out needs none
        providers = quiet_hosts(providers, [] if left_out is None else left_out)
        models = [p.model for p in providers]
    entries = providers[0].metadata("/api/v1/models")
    if not isinstance(entries, list):
        raise ProviderError("OpenRouter model pricing unavailable")
    prices = {entry["id"]: entry["pricing"] for entry in entries if entry.get("pricing")}
    for model in models:
        try:
            pricing = prices[model]
            if float(pricing.get("request") or 0) != 0:
                raise ValueError
            rate = (
                max(float(pricing["prompt"]), float(pricing.get("input_cache_write") or 0)) * 1_000_000,
                max(float(pricing["completion"]),
                    float(pricing.get("internal_reasoning") or 0)) * 1_000_000,
            )
            if not all(_positive(value) for value in rate):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ProviderError("pilot model pricing missing or invalid") from None
        budget.prices[("openrouter", model)] = rate
    if qa:
        listed = {entry.get("id"): entry for entry in entries}
        for provider in providers:
            provider.effort = calmer_effort(listed.get(provider.model))
    return providers


def quiet_hosts(providers, left_out: list) -> list:
    """The no-storage providers whose model OpenRouter now lists on a zero-retention
    host. The names of the others go in ``left_out``, also when this refuses: asking
    those would only be refused, pull request after pull request. Free: OpenRouter's
    public list. It is a filter, not the protection: every request carries its own
    limits. The list has no separate mark for data collection, and needs none: "an
    endpoint that doesn't retain your data can't later use that data for training"
    (openrouter.ai/blog/insights/zero-data-retention). Two companies must
    remain, or a change by one of them could have no independent reviewer."""
    entries = providers[0].metadata("/api/v1/endpoints/zdr")
    if not isinstance(entries, list) or not all(
            isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k].strip() for k in ("model_id", "tag"))
            for e in entries):
        raise ProviderError("OpenRouter's list of zero-retention hosts could not be read")
    listed = {e["model_id"] for e in entries if e["tag"].strip().lower().split("/")[0] not in SAFETY_RETENTION_HOSTS}
    left_out += [p.model for p in providers if p.model not in listed]
    kept = [p for p in providers if p.model in listed]
    if len(kept) < 2:
        raise ProviderError("fewer than two configured models have a host that keeps nothing")
    return kept
