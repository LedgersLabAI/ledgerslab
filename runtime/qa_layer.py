"""Ledger's Lab's own QA on exact models of the AJ LLM Layer.

AJ, 31 Dec 2026: every model call goes through his LLM Layer. AJ, 1 Jan 2027: no
other route and no other model key, so while the Layer is down QA waits.

Off until AJ sets both ``LEDGERSLAB_QA_PROVIDER=ajllm`` and
``LEDGERSLAB_QA_LAYER_MODELS`` (``vendor/model``, comma-separated, from at least
three vendors). Each reviewer is then one exact model, so when one fails or its
reply is cut off, ``qa._ask`` moves on to another company's.

Before anything is spent, free requests to the Layer check that:

- it answers. If not, this pass ends there and a later one tries again;
- it holds a weekly limit for this app, no higher than the weekly budget;
- each model is on sale there, with a key and a price. The maker is asked first,
  then OpenRouter inside the Layer. A model with neither is left out and named.

A model both of them sell is bought from OpenRouter while its maker's account can't pay.

Private repositories never come through here (``qa_repos.layer_providers``): their
code goes only to the companies AJ approved for it.
"""
from __future__ import annotations

import copy
import http.client
import json
import logging
import math
import re
import time
import urllib.error
from dataclasses import dataclass, field
from urllib.parse import urlencode

from .providers import AJLayerProvider, ProviderError

log = logging.getLogger("ledgerslab.qa")
MODELS = "LEDGERSLAB_QA_LAYER_MODELS"
LEAST_MODELS, MOST_MODELS = 3, 8
# The Layer asks a pinned model at most twice for one request (a retry after a
# timeout or an outage), so that is the most it can bill for one.
PINNED_ATTEMPTS = 2
# Kimi, GLM and DeepSeek think at their hardest unless told otherwise, and that thinking
# used up whole replies: reviews came back cut off or empty (29 Dec 2026).
EFFORT = "medium"
# Their makers have no medium: the Layer sends high for it, so these are asked for low.
MAKER_EFFORT = {"deepseek": "low", "moonshot": "low", "zai": "low"}
# xAI bills thinking on top of ``max_tokens``, which limits only what it writes. Three
# times the output price leaves room for it: a charge above the reservation stops the Layer.
# The same is used when OpenRouter resells it: on 1 Jan 2027 one reply was billed for 31,202
# tokens with a limit of 16,000. That is the most seen, not a maximum xAI promises.
OUTPUT_ROOM = {"x-ai": 3}
# The whole request, both tries included. A long review can take minutes.
CALL_TIMEOUT_S = 482.0
# A sleeping free instance needs about a minute to wake.
WAITS_S = (5.0, 20.0)
LOOK_TIMEOUT_S = 60.0
_MODEL = re.compile(r"[a-z0-9][a-z0-9-]{0,39}/[a-zA-Z0-9][a-zA-Z0-9._:-]{0,99}")


class LayerDown(ProviderError):
    """The Layer gave no answer, or a server error, to a free request. Its caller stops
    there: no other route is tried, and nothing has been spent."""

    def __init__(self, why: str):
        super().__init__(f"the AJ LLM Layer is not answering ({why}). No model was asked and nothing was spent; "
                         "a later run tries again")


@dataclass
class Team:
    providers: list
    left_out: list = field(default_factory=list)  # models the Layer can't sell this app now


def for_turns(provider):
    """The same model for a fixer's many small turns. Its hidden thinking is not kept from
    one turn to the next, so at medium effort it can pay to work out the same fix on every
    turn: in the fix of #451 (1 Jan 2027) about three quarters of what it was billed for
    as output never appeared in a reply. Reviewers keep their effort."""
    if not isinstance(provider, AJLayerProvider) or {provider.effort, *(provider.spare or ())[2:]} <= {None, "low"}:
        return provider
    calm = copy.copy(provider)
    calm.effort = "low"
    if calm.spare:
        calm.spare = (*calm.spare[:2], "low")
    return calm


def parse_models(raw: str, name: str = MODELS) -> list[str]:
    from .pilot_spend import VENDORS
    models = [m.strip() for m in (raw or "").split(",") if m.strip()]
    vendors = {m.partition("/")[0] for m in models}
    if (not LEAST_MODELS <= len(models) <= MOST_MODELS or len(vendors) != len(models)
            or not vendors <= set(VENDORS) or not all(_MODEL.fullmatch(m) for m in models)):
        raise ValueError(f"{name}: {LEAST_MODELS} to {MOST_MODELS} models such as x-ai/grok-4.7, each from a "
                         "different known vendor")
    return models


def uses_exact_models(env) -> bool:
    from .qa_repos import provider_mode
    return provider_mode(env) == "ajllm" and bool((env.get(MODELS) or "").strip())


class Watch:
    """Whether the Layer still answers, shared by every reviewer of a pass. Once
    it is seen down, nothing more is sent to it (``qa.Context.check``)."""

    def __init__(self, probe: AJLayerProvider):
        self._probe, self.down = probe, False

    def look(self) -> bool:
        """After a failed call: was it the Layer, or only one company behind it?"""
        try:
            _get(self._probe, "/healthz")
        except LayerDown:
            self.down = True
        except ValueError:
            pass                 # it answered
        return self.down


def _get(probe: AJLayerProvider, path: str) -> dict:
    """One free request. LayerDown: no answer or a server error. ValueError: it
    answered, but not with what was asked for."""
    try:
        status, body = probe.transport("GET", probe._url(path), {"Authorization": f"Bearer {probe._key}"},
                                       None, LOOK_TIMEOUT_S)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:    # the last: cut off part-way
        raise LayerDown(type(exc).__name__) from None
    if status == 0 or status >= 500:
        raise LayerDown(f"HTTP {status}")
    if status in (401, 403):
        raise ValueError("the AJ LLM Layer refused AJ_LLM_LAYER_KEY")
    if status != 200:
        raise ValueError(f"the AJ LLM Layer answered HTTP {status} to {path.partition('?')[0]}; it may need updating")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ValueError(f"the AJ LLM Layer gave no usable answer to {path.partition('?')[0]}")
    return data


def _awake(probe: AJLayerProvider, sleep) -> dict:
    """The app's limit, once the Layer answers."""
    for wait in WAITS_S:
        try:
            return _get(probe, "/v1/limit")
        except LayerDown:
            (sleep or time.sleep)(wait)
    return _get(probe, "/v1/limit")


def _amount(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def check_limit(data: dict, weekly_usd: float | None) -> None:
    limit = _amount(data.get("weekly_limit_usd"))
    if limit is None:
        raise ValueError("the AJ LLM Layer holds no weekly limit for this app: set AJ_LLM_APP_WEEKLY_LIMITS there")
    if weekly_usd is not None and limit > weekly_usd:
        raise ValueError(f"the AJ LLM Layer's weekly limit for this app (${limit:g}) is above the weekly budget "
                         f"(${weekly_usd:g})")


def on_sale(probe: AJLayerProvider, model: str) -> list[tuple[str, str, tuple[float, float]]]:
    """(company, its name for the model, price per million tokens): the maker first, then
    OpenRouter inside the Layer. The Layer calls a model ready while its maker's account is
    out of credit, so the second is kept for when the first can't pay. Empty: nobody sells it now."""
    vendor, _, name = model.partition("/")
    found = []
    for company, asked in ((AJLayerProvider.LAYER_NAMES.get(vendor, vendor), name), ("openrouter", model)):
        query = urlencode({"provider": company, "search": asked, "ready": "true", "limit": 1000})
        for row in _get(probe, f"/v1/supermarket?{query}").get("models") or []:
            if not isinstance(row, dict) or row.get("model") != asked or row.get("provider") != company:
                continue
            price = _amount(row.get("input_per_m")), _amount(row.get("output_per_m"))
            if row.get("ready") is True and None not in price:
                found.append((company, asked, price))
                break
    return found


def layer_team(env, budget, transport=None, *, sleep=None, setting: str = MODELS, purpose: str = "",
               make=AJLayerProvider, medium: bool = True, least: int = 2, most_usd: float | None = None) -> Team:
    """The exact models the Layer can sell now, each with a reservation price that
    covers both tries. Raises LayerDown, or ValueError for a setting to correct.
    The rest is what ``agent_layer`` asks for differently: its own list, purpose and
    provider class, the models' own effort, and a lower limit (``most_usd``)."""
    from .qa_repos import QA_PURPOSE, require_layer
    require_layer(env)
    models = parse_models(env.get(setting, ""), setting)
    kw = {"api_key": env["AJ_LLM_LAYER_KEY"].strip()}
    if transport is not None:
        kw["transport"] = transport
    tier = (env.get("LEDGERSLAB_QA_TIER") or "standard").strip().lower()
    probe = AJLayerProvider(env["AJ_LLM_LAYER_URL"], budget, tier=tier, **kw)
    check_limit(_awake(probe, sleep),
                getattr(getattr(budget, "policy", None), "weekly_usd", None) if most_usd is None else most_usd)
    watch, team = Watch(probe), Team([])
    for model in models:
        found = on_sale(probe, model)
        if not found:
            team.left_out.append(model)
            continue
        company, asked, _ = found[0]
        # Either may answer, so the dearer one is reserved.
        price = [max(each[2][i] for each in found) for i in (0, 1)]
        budget.prices[(AJLayerProvider.name, model)] = (
            PINNED_ATTEMPTS * price[0],
            PINNED_ATTEMPTS * price[1] * OUTPUT_ROOM.get(model.partition("/")[0], 1))
        # Ledger's Lab is public, so its code isn't private data. Encoded: AJ allowed QA (27 Dec
        # 2026) and the agents, for Ledger's Lab's own code (31 Dec 2026), to send text the
        # firewall in front of the Layer can't inspect.
        provider = make(
            env["AJ_LLM_LAYER_URL"], budget, tier=tier, data_class="non_personal", purpose=purpose or QA_PURPOSE,
            encoded=True, pin=model.partition("/")[0], model_pin=asked, listed_as=model,
            reseller=company if company == "openrouter" else None, timeout=CALL_TIMEOUT_S,
            effort=MAKER_EFFORT.get(company, EFFORT) if medium else None, **kw)
        provider.watch = watch
        if len(found) > 1:
            provider.spare = (found[1][0], found[1][1], EFFORT if medium else None)
        team.providers.append(provider)
    if len(team.providers) < least:
        raise ValueError(f"the AJ LLM Layer can sell too few of {setting} now. Not available: "
                         f"{', '.join(team.left_out)}")
    if team.left_out:
        log.warning("not available on the AJ LLM Layer, left out of %s: %s", setting, ", ".join(team.left_out))
    return team


__all__ = ["LayerDown", "MODELS", "Team", "Watch", "layer_team", "parse_models", "uses_exact_models"]
