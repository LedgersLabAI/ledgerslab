"""Ledger's Lab's own agents on exact models of the AJ LLM Layer.

AJ, 31 Dec 2026: every model call goes through his LLM Layer, and the agents may
send Ledger's Lab's own code to it encoded, as QA does.

Off until AJ sets both ``LEDGERSLAB_AGENTS_PROVIDER=ajllm`` and
``LEDGERSLAB_AGENTS_LAYER_MODELS``. It covers the builders, big teams,
self-improvement and the benchmark on Ledger's Lab. Missions on other public
repositories then take the route private ones always take (``mission_run.layer_team``):
AJ allowed encoded requests for Ledger's Lab's own code only.

Money. The Layer counts one week for this app, over every run at once, and
refuses a call that could pass its limit. That count takes the place of the
OpenRouter key's: ``verify_cap`` reads it before work is claimed. The key stays
for outages, and ``agents_weekly_usd`` is then what the key may spend in a week,
so the Layer's limit and that share together never pass ``weekly_usd``.
"""
from __future__ import annotations

import datetime
import sys
import time

from .providers import AJLayerProvider, ProviderError
from .qa_layer import LayerDown, Team, _get, check_limit, layer_team

MODELS = "LEDGERSLAB_AGENTS_LAYER_MODELS"
PURPOSE = "quadrahelm_build"
CORE = 3                       # the team outside autonomous work: build, improve, verify
MARK = "<!-- quadrahelm-layer-backup"


def on_layer(env) -> bool:
    mode = (env.get("LEDGERSLAB_AGENTS_PROVIDER") or "openrouter").strip().lower()
    if mode not in ("openrouter", "ajllm"):
        raise ValueError("LEDGERSLAB_AGENTS_PROVIDER must be openrouter or ajllm")
    if mode == "ajllm" and not (env.get(MODELS) or "").strip():
        raise ValueError(f"LEDGERSLAB_AGENTS_PROVIDER=ajllm needs {MODELS}")
    return mode == "ajllm"


class LayerAgent(AJLayerProvider):
    """A pinned model that answers the agents' budget questions from the Layer's
    weekly count, as ``PilotOpenRouter`` does from its key's."""
    most_usd: float | None = None

    def _week(self) -> dict:
        try:
            data = _get(self, "/v1/limit")
            check_limit(data, self.most_usd)
        except (LayerDown, ValueError) as exc:
            raise ProviderError(f"the AJ LLM Layer's weekly limit could not be verified: {exc}") from None
        return data

    def _figure(self, name: str) -> float:
        value = self._week().get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < float("inf"):
            raise ProviderError(f"the AJ LLM Layer's {name} is missing")
        return float(value)

    def verify_cap(self) -> float:
        """Spendable USD this week, less what calls under way may still cost, or raise."""
        left = self._figure("left_usd")
        if not left > 0:
            raise ProviderError("this app's weekly limit on the AJ LLM Layer is used up")
        return left

    def week_used(self) -> float:
        return self._figure("spent_usd")


def layer_share(policy) -> float:
    """The most the Layer's own limit may be: the week less what the OpenRouter key may spend."""
    weekly, key = policy.weekly_cap, policy.agents_weekly_usd
    if weekly is None or key is None:
        raise ValueError("agents on the AJ LLM Layer need weekly_usd and agents_weekly_usd in LEDGERSLAB: "
                         "agents_weekly_usd is then what the OpenRouter backup may spend")
    return round(weekly - key, 4)


def agent_team(env, budget, transport=None, *, workforce=False, sleep=None) -> Team:
    def openrouter() -> list:
        from .pilot_spend import pilot_providers
        return pilot_providers(env, budget, **({"workforce": True} if workforce else {}))
    if not on_layer(env):
        return Team(openrouter())
    most = layer_share(budget.policy)
    try:
        team = layer_team(env, budget, transport, sleep=sleep, setting=MODELS, purpose=PURPOSE,
                          make=LayerAgent, medium=False, least=CORE, most_usd=most)
    except LayerDown as exc:
        notice = f"The AJ LLM Layer was not answering ({exc}), so the agents used OpenRouter directly."
        print(f"::warning title=The agents used their backup::{notice}", file=sys.stderr)
        return Team(openrouter(), notice)
    for provider in team.providers:
        provider.most_usd = most
    if not workforce:
        team.providers = team.providers[:CORE]
    return team


def agent_providers(env, budget, transport=None, *, workforce=False) -> list:
    """The agents' models: OpenRouter's as before, or the Layer's."""
    return agent_team(env, budget, transport, workforce=workforce).providers


def bench_providers(env, budget, *, qa: bool = False) -> list:
    """The benchmark's models. On the Layer there is no backup: a model measured by
    another route would not be the one the agents use. ``--max-usd`` bounds the run.
    ``qa``: thinking as hard as QA asks its reviewers to; otherwise as the agents do."""
    from .autonomous import apply, settings
    from .budget import BudgetPolicy
    if not on_layer(env):
        from .pilot_spend import pilot_providers
        return pilot_providers(env, budget, bench=True, **({"qa": True} if qa else {}))
    week = dict(env)
    apply(settings(env), week)
    policy = BudgetPolicy.from_env(week)
    if policy is None:
        raise ValueError("the benchmark on the AJ LLM Layer needs weekly_usd and agents_weekly_usd in LEDGERSLAB")
    most = layer_share(policy)
    try:
        team = layer_team(env, budget, setting=MODELS, purpose="quadrahelm_bench", make=LayerAgent,
                          medium=qa, most_usd=most)
    except LayerDown as exc:
        raise ProviderError(f"the AJ LLM Layer is not answering ({exc}); run the benchmark later") from None
    if team.left_out:
        raise ProviderError(f"the AJ LLM Layer can't sell these now: {', '.join(team.left_out)}")
    for provider in team.providers:
        provider.most_usd = most
    return team.providers


def week_used(provider) -> float:
    """What this week's account has already spent, as its service reports it."""
    if hasattr(provider, "week_used"):
        return provider.week_used()
    from .pilot_spend import weekly_aggregate
    return float(weekly_aggregate(provider.metadata("/api/v1/key")))


def tell(gh, issue: int, notice: str, login: str, now: float | None = None) -> bool:
    """Say on the task that the backup was used: once a day, however many runs an
    outage lasts. Never the reason a run fails."""
    day = datetime.datetime.fromtimestamp(time.time() if now is None else now, datetime.timezone.utc).date()
    mark = f"{MARK} {day} -->"
    try:
        said = gh.get(f"{gh.base}/issues/{issue}/comments?since={day}T00:00:00Z&per_page=100") or []
        if any((c.get("user") or {}).get("login") == login and mark in (c.get("body") or "") for c in said):
            return False
        gh.write("POST", f"/issues/{issue}/comments", {"body": f"**Backup used.** {notice}\n\n{mark}"})
        return True
    except Exception:  # noqa: BLE001  the run's own log and warning still say it
        return False


__all__ = ["LayerAgent", "MODELS", "agent_providers", "agent_team", "bench_providers", "layer_share", "on_layer", "tell", "week_used"]
