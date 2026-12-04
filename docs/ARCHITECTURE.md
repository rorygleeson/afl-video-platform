# AFL Video Platform — architecture

Reviewed 4 December 2026 against main source: API and worker handlers and AWS workflow templates. This describes the implementation, not a fresh independent live AWS audit. See [deployment](CI_CD.md) for release evidence and [resilience](RESILIENCY_ROADMAP.md) for open work.

## Overview

The application turns a customer selfie into three personalised AFL reference images, three animated video clips and a final stitched MP4. AWS hosts the application and orchestration; Google Cloud provides image and video generation.

**Image placeholder — event-driven-processing.png:** browser, API Gateway, Lambda, Step Functions, EventBridge, DynamoDB, S3 and Google AI processing boundaries.

Existing references: [architecture-high-level.svg](architecture-high-level.svg), [generation-and-retries.svg](generation-and-retries.svg).

## Components

| Component | Responsibility |
|---|---|
| Browser SPA, CloudFront and S3 | Collect team, name and selfie; display progress and final playback. |
| API Gateway and API Lambda | Create jobs, issue signed media URLs, validate requests and advance workflows. |
| Image Step Functions and image Lambda | Generate three reference images with direct Google Vertex AI calls; Map concurrency up to three per job. |
| Google video Step Functions and worker Lambda | Generate each scene using Gemini Omni 1.2 Flash; submit once per approved attempt and poll the existing interaction. |
| Assembly Step Functions and FFmpeg Lambda | Combine three completed MP4s into the final video. |
| DynamoDB | Durable job, scene, approval, recovery and assembly checkpoints. |
| EventBridge and watchdog | Backend-owned handoffs and bounded reconciliation of missed or failed progress. |

## Processing flow

1. The browser obtains a signed upload URL, uploads the selfie, creates the job and starts the image workflow.
2. The image workflow prepares the job, generates three reference images and records the final image outcome. Each scene stores its result in S3.
3. On successful image completion, EventBridge invokes the API. With recorded consent and complete reference images, the API reserves scene 1 and starts its named workflow.
4. The video worker validates the exact approval owner, claims the scene and records an ambiguous-submission checkpoint before making the paid Google POST. It stores the interaction ID and polls it.
5. On a completed scene, EventBridge invokes the API. The API checks the current attempt, persisted state and S3 result before starting the next original scene. The three videos are sequential, with no fixed delay between successful handoffs.
6. After the final scene, the API reserves the named assembly execution. FFmpeg stitches the verified clips and stores the final MP4. The browser retrieves progress and playback links through the API.

After the initial image start, normal advancement does not depend on the browser remaining open.

## Reliability and state

Named Step Functions executions and conditional DynamoDB writes prevent duplicate scene reservations. No automatic retry of an ambiguous paid Google POST is permitted. Confirmed failed video attempts can be manually retried within the existing ten-attempt limit. Successful previous scenes remain intact.

The watchdog reconciles eligible missed handoffs and records deduplicated recovery issues. The existing monitor is bounded to 7200 seconds; missed-start fallback is deployed but does not guarantee exhaustive coverage. The latest scoped recovery release adds one tightly guarded native redrive of an eligible failed PollVideo execution with a known interaction ID. Redrive resumes the existing interaction, not a new POST.

FFmpeg has one bounded confirmed-failure retry. A first failed stitch is not a definitive job failure while the named workflow can still retry. See [retry policy](RETRIES_AND_TIMEOUTS.md), [job statuses](JOB_STATUSES.md) and [event-driven details](EVENT_DRIVEN_ARCHITECTURE.md).

RA-04 terminal admission fencing is separate pending application work at this review baseline; do not assume it is deployed.

## Security and data

S3 media is accessed via signed URLs. AWS runtime roles and Google Workload Identity Federation separate cloud access responsibilities. Developer-mode API controls are not a complete customer authentication or payment entitlement solution. See [infrastructure](INFRASTRUCTURE.md) and [Google federation reference](GOOGLE_WIF.md).

## Limitations

The application is not yet payment-ready. Customer entitlement, Stripe/refunds, final object delivery verification, durable alerting and complete live fault injection remain outstanding. The intended 15-minute customer deadline and 24-hour media retention are not implemented as end-to-end guarantees.

## Source references

- [API](../src/api/handler.py), [image worker](../src/image_worker/handler.py), [Google video worker](../src/google_video_worker/handler.py), [assembly](../src/assembly_worker/handler.py), [watchdog](../src/handoff_watchdog/handler.py).
- [AWS templates](../infrastructure/app), [frontend](../frontend), [historical architecture evidence](archive/ARCHITECTURE_2026-11-16.md).
