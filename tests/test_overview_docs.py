"""Regression coverage for the elastic setup instructions (#354)."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_elastic_guide_says_where_the_elastic_switch_must_be_set():
    doc = (REPO / "docs" / "eamaol-elastic.md").read_text(encoding="utf-8")
    section = doc.split("## What AJ decides and provisions\n", 1)[1]
    before, settings = section.split("\n2. **Settings.** ", 1)
    settings, after = settings.split("\n3. ", 1)
    assert "1. **Where to run beyond 20 at once.**" in before
    assert after.startswith("**The first demo**")

    workflow = (REPO / ".github" / "workflows" / "elastic.yml").read_text(encoding="utf-8")
    assert "if: vars.LEDGERSLAB_ELASTIC == 'on'" in workflow
    assert "max-parallel: ${{ fromJSON(vars.LEDGERSLAB_GHA_MAX_JOBS || '20') }}" in workflow
    assert "environment: ledgerslab-paid-dispatch" in workflow

    repository, environment = settings.split(
        "The other settings here may stay on the `ledgerslab-paid-dispatch` environment:", 1
    )
    assert "`LEDGERSLAB_ELASTIC` and `LEDGERSLAB_GHA_MAX_JOBS` must be repository variables" in repository
    assert "Settings, Secrets and variables, Actions, Variables" in repository
    assert "before the job enters its environment" in repository
    assert "`ledgerslab-paid-dispatch` is empty there" in repository
    assert "If the switch is set only on `ledgerslab-paid-dispatch`, the workflow's jobs are skipped." in repository
    for name in (
        "LEDGERSLAB_WORKFORCE_MODELS",
        "LEDGERSLAB_PILOT_MODELS",
        "LEDGERSLAB_AGENTS_LAYER_MODELS",
        "LEDGERSLAB_WORKER_POOL",
        "LEDGERSLAB_WORKER_POOL_MAX",
    ):
        assert f"`{name}`" in environment
