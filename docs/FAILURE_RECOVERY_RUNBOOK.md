# Failure recovery and incident triage

Current main source baseline: 4 December 2026. Read-only diagnosis first; this document does not authorise paid generation, destructive operations or deployment.

**Image placeholder — recovery-decisions.png:** decide between existing-operation recovery, confirmed retry and manual review.

## Inspect four independent sources

DynamoDB job/attempt checkpoints; named Step Functions execution and history; expected private S3 media object; saved Google interaction ID and provider status. A reservation does not prove execution started; a signed URL does not prove object existence; absence of an interaction ID does not prove nonacceptance.

| Symptom | Safe response |
|---|---|
| Image HTTP 429 | Allow bounded existing retry; do not start another job |
| Image POST timeout or uncertain failure | Review existing evidence, no blind reissue |
| Reserved scene with missing execution | Reconcile exact named owner; do not create a different attempt |
| SUBMISSION_UNKNOWN | Preserve reservation, review acceptance; no new POST |
| PROCESSING, known ID, failed poll | Let existing guarded watchdog/API redrive path assess eligibility; no new POST |
| Confirmed provider failure | Explicit manual retry only if API permits it |
| CONTENT_BLOCKED or exhausted attempts | Terminal, do not continue paid generation |
| First confirmed FFmpeg failure | Allow existing one retry; do not regenerate clips |
| Expired URL or missing final MP4 | Renew signed URL and separately inspect S3; avoid regeneration |

## Monitoring and escalation

The watchdog records deduplicated recovery issues on the job and reconciles eligible missed handoffs. Review reason, job ID, owner, timestamps and execution history. A known accepted interaction can be redriven only when the original execution, definition and failed PollVideo history meet the API guard. An unknown acceptance stays under review. Alert delivery and incident closure workflow remain outstanding.

See [event handoffs](EVENT_DRIVEN_ARCHITECTURE.md), [retry policy](RETRIES_AND_TIMEOUTS.md), [job statuses](JOB_STATUSES.md) and [resilience roadmap](RESILIENCY_ROADMAP.md).
