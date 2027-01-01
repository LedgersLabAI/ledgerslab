"""One free pass over every setting the paid paths need, before anything runs.

Four one-after-another configuration trips activated the Caliber pilot on
25 Dec 2026: a missing ``weekly_usd``, a suspended Layer, an unstated budget
share and an OpenRouter key flag. Each run surfaced exactly one of them. This
command reads every setting the ``qa`` and dispatch commands will need and
reports EVERYTHING missing or wrong in one go (AJ, issue #276). It is free:
no model call, no write, no token spent beyond read-only GitHub and metadata
requests.

Unknown is not zero: a check that cannot run because an earlier one failed is
reported as not checked, never as passing.
"""
from __future__ import annotations

import json
from types import SimpleNamespace


def _check(out: list, name: str, fn) -> bool:
    """Run one check; a problem is recorded, never raised. True when clean."""
    try:
        fn()
        return True
    except Exception as exc:  # noqa: BLE001  every problem is listed, none stops the pass
        out.append(f"{name}: {type(exc).__name__}: {str(exc)[:200]}" if str(exc)
                   else f"{name}: {type(exc).__name__}")
        return False


def _openrouter_key(env, out: list, share, in_round: bool = False, warnings: list | None = None,
                    weekly=None) -> None:
    """The agents' key: label, reachable metadata, and a limit that bounds the
    week (the same rules the paid path enforces). A limit above ``share``, or above
    ``weekly`` when there is no share, is a warning, not a problem: that budget is held before
    every call (AJ, 30 Dec 2026)."""
    from .__main__ import agents_week_ceiling
    from .pilot_spend import masked_key_matches, urllib_transport
    key = (env.get("LEDGERSLAB_PILOT_OPENROUTER_KEY") or "").strip()
    label = (env.get("LEDGERSLAB_PILOT_KEY_LABEL") or "").strip()
    if not in_round and not _uses_openrouter(env):
        # Never read, so never a reason to stop.
        if warnings is not None and key:
            warnings.append("openrouter: nothing uses LEDGERSLAB_PILOT_OPENROUTER_KEY now, so it can be deleted, and "
                            "OPENROUTER_API_KEY with it")
        if warnings is not None and share:
            warnings.append(f"openrouter: agents_weekly_usd still sets ${share:g} a week aside for OpenRouter, which "
                            "nothing uses. From the start of a week with no OpenRouter spend it can be 0")
        return
    if not key:
        if share:
            out.append("openrouter: agents_weekly_usd is stated but LEDGERSLAB_PILOT_OPENROUTER_KEY is not set")
        elif in_round:
            out.append("openrouter: a no-storage round needs LEDGERSLAB_PILOT_OPENROUTER_KEY, which is not set")
        return
    if not label:
        out.append("openrouter: the key needs LEDGERSLAB_PILOT_KEY_LABEL, its exact label")
        return
    status, body = urllib_transport("GET", "https://openrouter.ai/api/v1/key",
                                    {"Authorization": f"Bearer {key}"}, None, 30)
    if status != 200:
        out.append(f"openrouter: GET /api/v1/key returned HTTP {status}")
        return
    try:
        data = json.loads(body)["data"]
    except (KeyError, TypeError, ValueError):
        out.append("openrouter: key metadata is not readable")
        return
    if not isinstance(data, dict) or (label not in (data.get("label"), data.get("name"))
                                      and not masked_key_matches(data.get("label"), key)):
        out.append("openrouter: the key does not match LEDGERSLAB_PILOT_KEY_LABEL")
        return
    if not _check(out, "openrouter", lambda: agents_week_ceiling(data)):
        return
    cap, setting = (weekly, "weekly_usd") if share is None else (share, "agents_weekly_usd")
    if warnings is not None and cap is not None and agents_week_ceiling(data) > cap:
        warnings.append(f"openrouter: the key's limit is above {setting}. The agents still stop at ${cap:g} "
                        "a week, but OpenRouter would stop them only at the key's own limit if that count went wrong. "
                        f"To change what they may spend, change {setting}")


def _uses_openrouter(env) -> bool:
    """Whether the agents or Ledger's Lab's own QA still ask OpenRouter directly.
    A setting that can't be read counts as yes here; ``_agents`` reports it."""
    from .agent_layer import on_layer
    try:
        return qa_mode(env) != "ajllm" or not on_layer(env)
    except ValueError:
        return True


def _layer(env, out: list, weekly: float | None = None, warnings: list | None = None) -> None:
    """The AJ LLM Layer: configured, well-formed and answering. Any HTTP answer
    below 500 counts as up (401 is the Layer awake and asking for its key)."""
    from .pilot_spend import urllib_transport
    from .qa_repos import layer_providers
    _check(out, "layer", lambda: layer_providers(env, SimpleNamespace(prices={}), "non_personal"))
    url = (env.get("AJ_LLM_LAYER_URL") or "").strip().rstrip("/")
    if not url:
        return                   # layer_providers has already said the URL is missing
    if not (env.get("AJ_LLM_LAYER_KEY") or "").strip():
        out.append("layer: AJ_LLM_LAYER_KEY is not set")
    def ping():
        status, _ = urllib_transport("GET", url + "/", {}, None, 30)
        if status >= 500 or status == 0:
            raise ValueError(f"HTTP {status}: the Layer looks down or suspended")
    _check(out, "layer", ping)
    from .qa_layer import MODELS, LayerDown, layer_team, uses_exact_models
    if not uses_exact_models(env):
        return
    def exact():
        # Free: the app's limit and what is on sale. No model is asked.
        try:
            team = layer_team(env, SimpleNamespace(prices={}, policy=SimpleNamespace(weekly_usd=weekly)))
        except LayerDown:
            return               # ping has said so
        if team.left_out and warnings is not None:
            warnings.append(f"layer: {MODELS}: not available now, so QA leaves them out: {', '.join(team.left_out)}")
    _check(out, "layer", exact)


def _agents(env, out: list, policy, warnings: list | None = None) -> None:
    """The agents on the AJ LLM Layer: free, like ``_layer``. No model is asked."""
    from .agent_layer import CORE, MODELS, PURPOSE, layer_share, on_layer
    from .qa_layer import layer_team
    def exact():
        if not on_layer(env):
            return
        team = layer_team(env, SimpleNamespace(prices={}, policy=policy), setting=MODELS, purpose=PURPOSE,
                          least=CORE, most_usd=layer_share(policy))
        if team.left_out and warnings is not None:
            warnings.append(f"agents: {MODELS}: not available now, so the agents leave them out: "
                            f"{', '.join(team.left_out)}")
    _check(out, "agents", exact)


def _qa_app(env, out: list) -> None:
    """The review App for other repositories: every variable, the installation
    and its exact permissions, per the configured target list."""
    from . import qa_repos
    if not (env.get("LEDGERSLAB_QA_REPOS") or "").strip():
        return
    try:
        targets = qa_repos.parse_targets(env.get("LEDGERSLAB_QA_REPOS", ""), env.get("LEDGERSLAB_REPOSITORY"))
    except Exception as exc:  # noqa: BLE001
        out.append(f"qa-app: LEDGERSLAB_QA_REPOS: {str(exc)[:200]}")
        return
    _check(out, "qa-app", lambda: qa_repos.parse_round(env, targets))
    for name in ("LEDGERSLAB_QA_APP_ID", "LEDGERSLAB_QA_APP_PRIVATE_KEY", "LEDGERSLAB_QA_INSTALLATION_ID"):
        if not (env.get(name) or "").strip():
            out.append(f"qa-app: {name} is not set")
    def verify():
        app, installation = qa_repos.review_app(env)
        fixes = qa_repos.parse_fixes(env.get("LEDGERSLAB_QA_FIXES", ""), targets)
        qa_repos.verify_qa_installation(app, installation, targets, fixes)
    _check(out, "qa-app", verify)


def _others_use_layer(env) -> bool:
    """Other repositories always use the Layer, except the one in a no-storage
    round. A list or round that can't be read is reported by _qa_app: here it counts as the Layer."""
    from . import qa_repos
    if not (env.get("LEDGERSLAB_QA_REPOS") or "").strip():
        return False
    try:
        targets = qa_repos.parse_targets(env.get("LEDGERSLAB_QA_REPOS", ""), env.get("LEDGERSLAB_REPOSITORY"))
        return qa_repos.needs_layer(targets, qa_repos.parse_round(env, targets))
    except ValueError:
        return True


def _configured_models(env, pilot: list[str]) -> list[str]:
    """Every model a hosted run may call, as the control registry names it. A
    longer list replaces the agents' own only where the paid path does the same."""
    def listed(name):
        return [m.strip() for m in (env.get(name) or "").split(",") if m.strip()]
    slugs, layer = [], []
    if (env.get("LEDGERSLAB_AGENTS_PROVIDER") or "").strip().lower() == "ajllm":
        layer += [f"ajllm/{m}" for m in listed("LEDGERSLAB_AGENTS_LAYER_MODELS")]
    else:
        slugs += [*pilot, *listed("LEDGERSLAB_WORKFORCE_MODELS")]
    if qa_mode(env) == "ajllm" or _others_use_layer(env):
        # Other repositories use the Layer, whatever Ledger's Lab uses.
        layer += [f"ajllm/{(env.get('LEDGERSLAB_QA_TIER') or 'standard').strip().lower()}"]
    from .qa_layer import MODELS, uses_exact_models
    if uses_exact_models(env):
        layer += [f"ajllm/{m}" for m in listed(MODELS)]
    if qa_mode(env) != "ajllm":
        slugs += listed("LEDGERSLAB_QA_MODELS") or pilot
    return list(dict.fromkeys([f"openrouter/{m}" for m in slugs] + layer))


def _controls(env, out: list, pilot: list[str]) -> None:
    """The administrator controls: readable, and naming every configured model.
    A stop that is switched on is a decision, not a wrong setting: not reported."""
    from .control import ControlUnavailable, gate_from_env
    gate = gate_from_env(env)
    if gate is None:             # neither configured nor required: nothing reads them
        return
    if not env.get("LEDGERSLAB_CONTROL_DB"):
        absent = [name for name in ("LEDGERSLAB_CONTROL_ISSUE", "LEDGERSLAB_CONTROL_TRUSTED_IDS",
                                    "LEDGERSLAB_CONTROL_KEY") if not (env.get(name) or "").strip()]
        if absent:
            out.append(f"controls: {', '.join(absent)} not set, so the administrator controls can't be "
                       "read and every paid call would be refused. Set them as docs/hosting.md describes")
            return
    try:
        _, state = gate.state()
    except ControlUnavailable as exc:
        out.append(f"controls: can't be read ({exc}), so every paid call would be refused. Check the "
                   "control issue, the trusted ids and the signing key as docs/hosting.md describes")
        return
    if state["unlisted_models"] == "allow":
        return
    for model in _configured_models(env, pilot):
        if model not in state["models"]:
            out.append(f"controls: model {model} is not in the control registry and unlisted models "
                       "are refused. Register it in the Control Centre, or remove it from the settings")


def problems(env, warnings: list | None = None) -> list[str]:
    """Every problem the paid paths would trip on, in one list. What is worth
    knowing but stops nothing is added to ``warnings``."""
    from .autonomous import settings
    out: list[str] = []
    resolved = None
    def load():
        nonlocal resolved
        resolved = settings(env)
    _check(out, "settings", load)
    share = (resolved or {}).get("agents_weekly_usd")
    weekly = (resolved or {}).get("weekly_usd")
    repos = (env.get("LEDGERSLAB_QA_REPOS") or "").strip()
    if resolved is not None and repos:
        if weekly is None:
            out.append("settings: weekly_usd is not stated (LEDGERSLAB or LEDGERSLAB_PILOT_BUDGET)")
        if share is None and _others_use_layer(env):
            out.append("settings: QA on the AJ LLM Layer needs agents_weekly_usd in LEDGERSLAB, "
                       "the agents' fixed share of the weekly budget")
    _check(out, "openrouter", lambda: _openrouter_key(
        env, out, share, weekly=weekly,
        in_round=bool(repos) and bool((env.get("LEDGERSLAB_QA_NO_STORAGE_ROUND") or "").strip()),
        warnings=warnings))
    if qa_mode(env) == "ajllm" or _others_use_layer(env):
        _layer(env, out, weekly, warnings)
    from .budget import BudgetPolicy
    _agents(env, out, BudgetPolicy(weekly_usd=weekly, agents_weekly_usd=share), warnings)
    _qa_app(env, out)
    _check(out, "controls", lambda: _controls(env, out, (resolved or {}).get("models") or []))
    return out


def qa_mode(env) -> str:
    from .qa_repos import provider_mode
    return provider_mode(env)
