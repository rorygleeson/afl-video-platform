# AFL Video Platform — documentation

Current main source baseline: 4 December 2026. Start here. Each guide has a single subject; implementation source and verified release evidence take precedence over historical notes.

| Guide | Purpose |
|---|---|
| [Architecture](ARCHITECTURE.md) | Components and processing flow |
| [Event-driven processing](EVENT_DRIVEN_ARCHITECTURE.md) | Handoffs and reconciliation |
| [Infrastructure](INFRASTRUCTURE.md) | AWS resources and ownership |
| [CI/CD and deployment](CI_CD.md) | Testing, previews, release and rollback |
| [Security](SECURITY.md) | IAM, federation and access boundaries |
| [HTTP API](API_ENDPOINTS.md) | 20 routes and integration rules |
| [OpenAPI](openapi.json) | Machine-readable specification |
| [Job lifecycle](JOB_STATUSES.md) | Progress and terminal states |
| [Retries and timeouts](RETRIES_AND_TIMEOUTS.md) | Cost-safe retry policy |
| [Resilience roadmap](RESILIENCY_ROADMAP.md) | Current priorities and release evidence |
| [Recovery runbook](FAILURE_RECOVERY_RUNBOOK.md) | Incident diagnosis |
| [Operations](OPERATIONS.md) | Media retention and safe cleanup |
| [AI configuration](AI_CONFIGURATION.md) | Models, templates and scenario assets |

## Existing diagrams

[architecture-high-level.svg](architecture-high-level.svg), [event-driven-handoffs.svg](event-driven-handoffs.svg), [generation-and-retries.svg](generation-and-retries.svg). Image replacement is deferred; see the [cleanup plan](DOCUMENTATION_CLEANUP_PLAN.md).

## Historical archive

[Historical documents and evidence](archive/README.md) retain original decisions. Compatibility references at old filenames are historical, not current instructions.

Source-verified, CI-verified, deployment-verified and live fault-injection-verified are different evidence levels. No payment-readiness claim. Update the relevant current guide when implementation changes.
