# Documentation consolidation record

Started 4 December 2026. Final image and link review 14 December 2026. Main source baseline: `dde4c6e767b5f2e9dcc39661557ddefef91a249d`.

## Scope and rules

The implementation, workflow definitions and existing tests are authoritative. Current guides explain what the system does, why, how, safeguards and remaining limitations. Historical decisions and release evidence remain accessible in the archive. Compatibility filenames and contract markers are preserved. Source verification, CI verification, deployment verification and live fault testing are distinct evidence levels.

This change is documentation only: Markdown and documentation SVG diagrams. No application, infrastructure, workflow, test, prompt or scenario asset changes; no AWS deployment. PR #116 remains separate application work.

## Consolidation completed on the documentation branch

The [documentation index](README.md) links the current architecture, infrastructure, security, API, lifecycle, resilience, operations, AI configuration and deployment guides. Resilience, retry, timeout and recovery information is consolidated in [RESILIENCE.md](RESILIENCE.md); the historical roadmap and runbook are retained in the [archive](archive/README.md). Existing OpenAPI JSON remains unchanged.

## Diagram pass

| Placement | Embedded source |
|---|---|
| Root README architecture | Source-defined high-level SVG |
| Root README customer journey | [customer-journey.svg](customer-journey.svg) |
| Architecture and event-driven processing | Existing [event-driven-handoffs.svg](event-driven-handoffs.svg) |
| CI/CD | [ci-cd-pipeline.svg](ci-cd-pipeline.svg) |
| Resilience design | [architecture-high-level-overview.svg](architecture-high-level-overview.svg) |
| Retry decisions | [recovery-decisions.svg](recovery-decisions.svg) |
| Watchdog recovery | [watchdog-recovery.svg](watchdog-recovery.svg) |

Architecture and event diagrams embed AWS Architecture Icons from the 48px service icon collection; process-only diagrams use labelled blocks. Older illustrative PNGs are retained but not used as the authoritative overview.

## Acceptance

Before merging PR #117, confirm current main has not moved, the diff changes only documentation, active relative links resolve, historical evidence remains accessible and all existing PR checks pass. Review the rendered diagram layout. No application release is requested. The repository CI/CD retirement audit is a separate future change, not part of this documentation PR.
