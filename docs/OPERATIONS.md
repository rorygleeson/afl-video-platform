# Operations and media retention

Source baseline: main dde4c6e. For incidents see [failure recovery](RESILIENCE.md).

| Data | Current source policy |
|---|---|
| uploads/ | Seven-day S3 expiry |
| results/ | Seven-day S3 expiry |
| videos/ | No reviewed prefix expiry rule |
| DynamoDB jobs | Seven-day TTL; asynchronous deletion |
| Scenario assets and deployment packages | Separate from customer media; do not delete as part of job cleanup |

The desired 24-hour customer-media cleanup is planned, not implemented. Final object availability is not guaranteed by a signed URL alone. Do not delete any legacy resources until dependencies, retention, rollback and live usage have been reviewed. No cleanup action is authorised by this document.

The existing watchdog and five-minute image reconciliation have bounded coverage; durable review records exist but operator alerting and resolution lifecycle are incomplete. See [resilience improvement register](RESILIENCY_ROADMAP.md). For resource ownership see [infrastructure](INFRASTRUCTURE.md).
