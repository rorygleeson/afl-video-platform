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
| [Resilience](RESILIENCE.md) | Retries, timeouts, cost protection, watchdog, recovery, incident triage and limitations |
| [Resilience improvement register](RESILIENCY_ROADMAP.md) | Verified status, deferred work and commercial-launch gates |
| [Operations](OPERATIONS.md) | Media retention and safe cleanup |
| [AI configuration](AI_CONFIGURATION.md) | Models, templates and scenario assets |

## Architecture and operating diagrams

[architecture-high-level.svg](architecture-high-level.svg), [event-driven-handoffs.svg](event-driven-handoffs.svg), [generation-and-retries.svg](generation-and-retries.svg). New explanatory diagrams: [customer journey](customer-journey.svg), [controlled CI/CD](ci-cd-pipeline.svg), [retry decisions](recovery-decisions.svg), [watchdog recovery](watchdog-recovery.svg). Architecture diagrams use embedded service artwork from the [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/) collection, obtained from the [48px icon mirror](https://github.com/whchoi98/aws-diagrams/tree/main/skills/aws-diagram-design/assets/aws-icons).

## Historical archive

[Historical documents and evidence](archive/README.md) retain original decisions. Compatibility references at old filenames are historical, not current instructions, except the active improvement register above.

Source-verified, CI-verified, deployment-verified and live fault-injection-verified are different evidence levels. No payment-readiness claim. Update the relevant current guide when implementation changes.
