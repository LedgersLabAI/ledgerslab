"""Documentation the overview and the elastic workflow rely on (#354)."""

from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
REPO = Path(__file__).resolve().parents[1]


def test_elastic_guide_says_where_the_elastic_switch_must_be_set():
    doc = (DOCS / "eamaol-elastic.md").read_text()
    section = doc.split("## What AJ decides and provisions", 1)[1].split("\n3. ", 1)[0]
    # GitHub evaluates a job's if: and strategy: before the job enters its environment.
    workflow = (REPO / ".github" / "workflows" / "elastic.yml").read_text()
    assert "if: vars.LEDGERSLAB_ELASTIC == 'on'" in workflow
    assert "max-parallel: ${{ fromJSON(vars.LEDGERSLAB_GHA_MAX_JOBS || '20') }}" in workflow
    assert "environment: ledgerslab-paid-dispatch" in workflow
    # The guide names both variables, the place they must be set and the reason.
    assert "`LEDGERSLAB_ELASTIC` and `LEDGERSLAB_GHA_MAX_JOBS` must be repository variables" in section
    assert "Settings, Secrets and variables, Actions, Variables" in section
    assert "`ledgerslab-paid-dispatch` is empty there" in section
    # What the administrator sees when the switch is in the wrong place.
    assert "the administrator sees the workflow's jobs skipped" in section
    # The other settings may stay on the environment.
    assert "may stay on the `ledgerslab-paid-dispatch` environment" in section
    for name in ("LEDGERSLAB_WORKFORCE_MODELS", "LEDGERSLAB_AGENTS_LAYER_MODELS",
                 "LEDGERSLAB_WORKER_POOL`", "LEDGERSLAB_WORKER_POOL_MAX"):
        assert name in section
    # Items 1 and 3 around the changed item are still there.
    assert "1. **Where to run beyond 20 at once.**" in doc
    assert "3. **The first demo**" in doc
