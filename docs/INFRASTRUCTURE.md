# AWS infrastructure

Source baseline: 4 December 2026, main dde4c6e. Region ap-southeast-2. Templates describe intended resources; deployed settings must be checked separately. See [CI/CD](CI_CD.md).

## Runtime inventory

| Stack / boundary | Responsibility |
|---|---|
| backend | API Gateway, API Lambda, image worker, legacy auth worker, image Step Functions, jobs table, media bucket, image reconciliation schedule |
| google-video | Google video worker and named video Step Functions |
| assembly | FFmpeg Lambda, layer and assembly Step Functions |
| frontend | Private S3 origin and CloudFront distribution with origin access control |
| image-video-start-events / video-sequence-events | Successful workflow events routed to API |
| handoff-watchdog | Event-triggered watchdog Lambda and per-job monitor workflow |
| video | Legacy mock video worker and workflow; not the real Google generation path |
| bootstrap | Artifact bucket and deployment foundation; not recreated for normal releases |

Seven handler implementations exist: API, image, Google video, assembly, watchdog, legacy video auth and legacy mock. See [AWS templates](../infrastructure/app) and [handlers](../src).

| Lambda | Source timeout | Source memory |
|---|---:|---:|
| API | 15s | 256 MB |
| Image | 600s | 1024 MB |
| Google video | 300s | 1024 MB |
| Assembly | 600s | 2048 MB |
| Watchdog | 60s | 256 MB |
| Legacy video auth | 50s | 256 MB |
| Legacy mock video | 30s | 256 MB |

## Storage and orchestration

DynamoDB stores durable job and attempt checkpoints. The media bucket stores uploads, reference images and MP4s; S3 lifecycle currently expires uploads and results after seven days, with no equivalent videos-prefix rule in the reviewed backend template. Job TTL is seven days. See [operations](OPERATIONS.md).

Image workflow timeout is 1800s and Map concurrency is three per job. Video workflow timeout is 3600s per scene. Watchdog timeout is 7200s; its 60-second loop is job-scoped, not an always-running per-minute scheduled EventBridge rule. A separate five-minute image reconciliation schedule exists. See [event-driven architecture](EVENT_DRIVEN_ARCHITECTURE.md) for boundaries and [retries](RESILIENCE.md).

## Access and deployment

API and workers use scoped runtime IAM roles; GitHub release access uses OIDC. CloudFront uses a private origin. Google access uses federation, described in [security](SECURITY.md). Do not deploy entire source templates to reconcile drift without a reviewed preview. Legacy resources require explicit dependency review before removal.

Architecture references: [architecture-high-level.svg](architecture-high-level.svg), [generation-and-retries.svg](generation-and-retries.svg).
