# Architecture

Status: design partly implemented. See [Introduction for collaborators](collaborators.md#3-what-exists-today-implemented-python-in-runtime) for what exists today.

Strategic context: [Founding Bible](AGENTIC_PLATFORM_VISION.md#7-platform-architecture-and-observability).

## Layers

Here, ‘implemented’ means merged with tests, not verified in production.

- **Interfaces — partly implemented.** The [CLI](../runtime/__main__.py) and [HTTP endpoints for GitHub webhooks and health checks](../runtime/server.py) exist. A general platform API and MCP adapters are still proposed, as are broader chat and collaboration integrations.
- **Control plane — implemented.** The [task store](../runtime/store.py) and [dispatcher](../runtime/dispatcher.py) track and schedule work. [Autonomous execution](../runtime/autonomous.py) discovers eligible GitHub issues, the [model router](../runtime/router.py) uses measured results, and [administrator controls](../runtime/control.py) manage budgets and stop switches.
- **Governance — implemented for the GitHub workflow.** [Tenant onboarding](../runtime/tenancy.py) scopes access to authorised repositories and records lifecycle changes in an append-only audit trail. The [task runner](../runtime/live_pilot.py) enforces independent review and merge gates; humans approve promotion to `main`.
- **Execution — implemented for engineering tasks.** The [durable worker](../runtime/worker.py) supervises task execution, the [workspace](../runtime/workspace.py) confines file tools to an isolated checkout, and the [dispatcher](../runtime/dispatcher.py) limits concurrency and job duration.
- **Knowledge — partly implemented.** [Structured memory](../runtime/memory.py) stores project-scoped, versioned entries with provenance and requires evidence before lessons are reused. Platform-wide retention policies and finer-grained access controls are not covered by this store.
- **Evaluation — implemented for engineering tasks.** The [benchmark runner](../runtime/bench.py) uses fixed tasks and hidden acceptance tests to measure quality and cost. The [independent review workflow](../runtime/live_pilot.py) and [adversarial tests](../runtime/redteam.py) check changes before merging.
- **Specialist agents — proposed as a runtime layer.** Domain prototypes live outside `runtime/`; the shared runtime contracts for domain-specific agents are still proposed.

## First vertical slice

A human submits a synthetic engineering task. The orchestrator assigns an isolated worker; the worker produces an artefact; an independent evaluator runs acceptance tests; a human reviews the result. Record all transitions and costs. Deny unauthorised tools by default.

The slice uses Python and provider-neutral interfaces. Keep synthetic tasks free of production credentials and proprietary Caliber dependencies.
