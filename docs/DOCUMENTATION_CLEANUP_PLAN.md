# Documentation consolidation plan

Started 4 December 2026. Documentation only. Source baseline: main commit dde4c6e767b5f2e9dcc39661557ddefef91a249d. Re-read latest main before each document and final merge. PR #116 is separate pending application work; do not describe it as deployed.

## Rules

- Latest implementation, workflows, tests and infrastructure definitions are authoritative; distinguish source, CI, deployed and live behaviour.
- Mid-level explanations: what, why, how, safeguards, outstanding limitations. No large code dumps.
- One authoritative document per subject. Preserve historical evidence; archive old content and retain short compatibility redirects wherever existing documentation tests require filenames or markers.
- Only Markdown documentation changes in the text pass. No code, tests, workflows, scripts, infrastructure, prompts, assets or AWS deployments. No Mermaid.
- Add visible image placeholders with proposed filenames; create/embed images only after the text is aligned. Retain existing valid image links until final image pass.

## Work tracker

| Order | Document / subject | Status |
|---|---|---|
| 1 | README.md (docs index) | Text drafted; validation pending |
| 2 | CI_CD.md (canonical deployment guide; historical DEPLOYMENT.md retained for existing tests) | Text drafted; validation pending |
| 3 | ARCHITECTURE.md and EVENT_DRIVEN_ARCHITECTURE.md | Text drafted; validation pending |
| 4 | INFRASTRUCTURE.md | Text drafted; validation pending |
| 5 | Security and GOOGLE_WIF.md | Text drafted; validation pending |
| 6 | API_ENDPOINTS.md and OpenAPI alignment review (no spec changes without separate scope) | Text drafted; validation pending |
| 7 | JOB_STATUSES.md | Text drafted; validation pending |
| 8 | RETRIES_AND_TIMEOUTS.md and RESILIENCY_ROADMAP.md | Text drafted; validation pending |
| 9 | FAILURE_RECOVERY_RUNBOOK.md and RESOURCE_CLEANUP.md | Text drafted; validation pending |
| 10 | VIDEO_PROMPTS.md and provider configuration | Text drafted; validation pending |
| 11 | Root README.md | Text drafted; validation pending |
| 12 | Archive, cross-document review, link/CI validation, image pass | Text drafted; validation pending |

## Planned images (deferred)

| Placement | Suggested filename | Content |
|---|---|---|
| Root README | system-overview.png | High-level AWS / Google architecture |
| Root README | customer-journey.png | Selfie to final MP4 |
| Architecture | event-driven-processing.png | Parallel images, sequential videos, event handoffs, assembly |
| CI/CD | ci-cd-pipeline.png | PR tests, scoped release, preview, deploy, verification |
| Resilience | recovery-decisions.png | Retry versus reconcile, watchdog, terminal states |

Reuse existing accurate diagrams; these are proposed slots, not a requirement for five new files. Check current content and readability before replacement.

## Acceptance

All changed paths are Markdown; existing documentation tests pass unmodified; relative links resolve; historical evidence remains accessible; active docs agree on current behaviour and evidence level. No deployment requested.

Text consolidation committed. Image creation deferred. Existing OpenAPI JSON and tests deliberately unchanged. CI and final link review remain required.
