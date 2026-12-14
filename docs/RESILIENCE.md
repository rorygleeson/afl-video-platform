# Resilience and recovery

The AFL Video Platform is designed to recover from interruptions without starting the customer's entire video again. Generating a video involves several independent systems: the browser, AWS orchestration, Google AI services and media storage. Any one of these can fail or become temporarily unavailable. Our approach is to preserve completed work, retry only operations that are safe to repeat, and stop rather than risk duplicate paid generation when the outcome is uncertain.

This guide explains the resilience measures in the current main implementation (commit `dde4c6e`, reviewed 9 December 2026). It describes source behaviour and previously verified releases, not a new live AWS audit.

## 1. Resilience is built into the processing architecture

AWS Step Functions coordinates the work. DynamoDB records the progress of the job and each individual scene, while private S3 stores the generated images, clips and final video. These durable checkpoints mean that progress does not exist only in a Lambda invocation or in the browser.

The three reference images are generated independently. Once all three are ready, the video scenes are generated sequentially. Each successful video is saved before the next one is admitted. Finally, FFmpeg combines the three clips into a single MP4.

EventBridge notifies the API when the image or video workflow completes. The API independently checks the expected execution, stored job state and relevant media checkpoints before advancing. For video handoffs it verifies the expected S3 object. The browser displays progress through status requests rather than driving the video sequence. Closing the browser after the image workflow has started therefore does not normally interrupt generation.

![Resilience architecture showing the processing stages, durable state and bounded monitoring](resilience-overview.svg)

## 2. Preventing duplicate work

A repeated browser request, duplicate event or Lambda retry must not automatically create another paid generation. Job creation uses an idempotency key and validates the original request. Step Functions executions have predictable names based on the job and, where relevant, the scene and authorised attempt.

Before a video scene starts, the API conditionally reserves the attempt in DynamoDB. The worker checks that it owns that reservation and records its own processing checkpoint. Conditional writes prevent competing invocations from independently claiming the same attempt. Subsequent events are checked against the current owner, so a late event from an earlier attempt cannot simply advance the job.

These measures protect individual attempts and normal handoffs. A stronger atomic check against concurrent terminal job changes is still pending separately; the system must not be described as having eliminated every possible race.

## 3. Recovering reference-image generation

Reference images use a synchronous Google Vertex AI request. The image worker stores the result of each successful scene, so the system can distinguish a completed scene from one that failed.

A provider rate limit is treated differently from a lost response. An explicit HTTP 429 means the request was rejected and can be retried within the configured limit. The worker records the retry state and delay; Step Functions waits before invoking the worker again. The retry delay uses the provider's Retry-After value or bounded backoff with jitter. There are at most eight submissions per scene within a ten-minute retry window, subject to the surrounding execution limits.

Other responses, including ambiguous connection failures and timeouts, do not authorise automatic resubmission. The failed scene is recorded rather than repeatedly sending a potentially accepted image request. If not all three images complete, the job cannot automatically proceed to video generation. Existing successful image outputs are preserved.

## 4. Recovering video generation without paying twice

![Retry and recovery decisions for explicit rejection, known interaction, uncertain acceptance and confirmed failure](recovery-decisions.svg)

Video generation is asynchronous. Google accepts the original request and returns an interaction ID, which allows AWS to check the progress of that same operation.

The difficult failure is a lost response during submission: Google may have accepted the paid request even though AWS has not received its ID. To handle this safely, the worker writes a `SUBMISSION_UNKNOWN` checkpoint before sending the POST. Once an interaction ID is received, it is stored in DynamoDB and the scene moves to `PROCESSING`.

If saving the accepted interaction fails transiently, the worker checks the stored state and can retry the owned database checkpoint once. If the same interaction was already recorded, it recognises that success. It does not send a second Google generation request.

While the interaction is processing, Step Functions checks it approximately every 20 seconds, excluding request and scheduling time. A failed polling task can retry up to three times with increasing delays of 10, 20 and 40 seconds. This is safe because polling reads an existing operation rather than starting another one.

If the AWS workflow itself fails during polling, the watchdog can ask the API to recover the original execution. The API verifies that the stored interaction belongs to the current attempt, that the original execution is eligible for native Step Functions redrive, that at least six minutes have elapsed since it stopped, and that the execution definition and history prove the Submit task finished and PollVideo failed. A conditional reservation allows only one recovery redrive. The workflow resumes polling rather than submitting a new video.

If there is no reliable interaction ID, or the original execution cannot be proven safe to resume, the operation is left for review. Uncertainty is not treated as proof of rejection or permission to retry.

A new paid attempt is a separate decision. It requires explicit confirmation and an eligible confirmed provider failure, an appropriately completed previous workflow, unchanged source image, no assembly and remaining attempts. The limit is ten authorised attempts per scene, including the original. Successfully generated earlier clips are preserved. Content-policy refusal and exhausted eligible attempts terminate the job instead of continuing to later scenes.

## 5. Recovering final video assembly

Once all three video clips are available, the API verifies the inputs and reserves a named assembly execution. FFmpeg downloads the clips, processes them and writes the final video to private S3.

A confirmed first assembly failure is recoverable without calling Google again. Step Functions waits 15 seconds and invokes FFmpeg one more time, using the existing clips. The worker permits that retry only from the appropriate persisted failed state. During this recovery the customer job is not considered definitively failed.

If the second confirmed attempt fails and the named assembly execution is also FAILED, the API reports a terminal stitching failure. If assembly is interrupted and its outcome cannot be established, it is marked for review instead of blindly starting another assembly.

A completed assembly checkpoint allows the API to provide a signed playback or download URL. An expired URL can be renewed without regeneration. A missing final object is a different problem; independent final-object verification on the delivery path remains outstanding.

## 6. Detecting stalled jobs and missed events

![Watchdog recovery flow with bounded monitoring and safe recovery choices](watchdog-recovery.svg)

Event-driven orchestration is efficient, but an event may arrive late, be duplicated or never successfully advance the application. EventBridge retries delivery of image and video completion events up to 24 times within a one-hour maximum event age; the watchdog startup rule allows up to 12 retries within the same age limit. Lambda's asynchronous execution queue is a separate retry boundary. A Lambda that executes successfully but reports an application-level review outcome does not necessarily cause EventBridge to retry.

The application therefore has an independent per-job watchdog. It is started from the image workflow's RUNNING event for eligible jobs and uses its own Step Functions execution. Every minute it checks whether the expected stage is progressing, whether a named execution exists and whether durable records indicate that a handoff was missed. It can replay an eligible completion handoff after verifying the existing execution and stored results. It also investigates stale video submissions and can request the tightly guarded poll recovery described above.

The watchdog does not simply restart everything after a timeout. It respects current ownership, checks whether work is still running and allows a two-minute settlement period for relevant stale or recently completed records. When evidence is insufficient, it records a recovery issue instead of creating new paid work.

A separate five-minute image reconciliation schedule provides bounded fallback coverage for missed watchdog starts and stalled image jobs. The stale-image threshold is 45 minutes; the scan is limited and does not guarantee that every job will be discovered immediately. The per-job watchdog itself is bounded to two hours, avoiding indefinite monitoring.

The current EventBridge rules do not have target dead-letter queues. Durable recovery issues are recorded on the existing job in DynamoDB, deduplicated by reason. Dedicated operator alerting, per-incident resolution tracking and comprehensive monitoring coverage are not yet implemented.

## 7. Timeouts and retry limits

Timeouts prevent an individual operation from running indefinitely. Retry limits prevent repeated failures from generating uncontrolled costs. The key configured values are:

| Processing boundary | Configured limit |
|---|---|
| API Lambda | 15 seconds |
| Image Lambda / image Step Functions | 10 minutes / 30 minutes |
| Google image request | 240-second socket timeout; explicit 429 only, eight total submissions within a 10-minute retry window |
| Google video Lambda / scene Step Functions | 5 minutes / 60 minutes per scene |
| Google video HTTP request | 150-second socket timeout |
| Video submission | One POST per authorised attempt; no automatic ambiguous POST retry |
| Video polling | 20-second wait; up to three task retries at 10, 20 and 40 seconds |
| Confirmed video failure | Explicit manual retry; ten total authorised attempts per scene |
| FFmpeg Lambda | 10 minutes; one confirmed-failure retry after 15 seconds |
| Watchdog | 60-second check interval; 2-hour workflow limit |
| Image reconciliation | Every 5 minutes; 45-minute stale-image threshold |

There are no fixed scheduling waits between completed video scenes: normal progression begins as soon as the backend has verified the preceding result. These are component-level settings, not a promise that a customer job completes within a particular time. Native redrive can also extend the execution's effective lifetime. A strict 15-minute end-to-end deadline is a planned improvement, not an implemented guarantee.

## 8. When automatic recovery is not appropriate

The system deliberately distinguishes an ordinary retryable failure, an uncertain outcome and a definitive terminal failure. An unknown paid submission requires investigation. A known Google operation should be recovered through the existing interaction when the guard conditions permit it. Confirmed provider failures may allow a separately authorised attempt. Content blocking or exhausted retries must not lead to further paid scene generation.

For operational diagnosis, use four independent sources of evidence: the DynamoDB job and attempt records, the named Step Functions execution and task history, the expected private S3 object, and the original Google interaction ID where available. A reservation alone does not prove that execution started; a missing interaction ID does not prove that Google rejected the request; and a signed URL alone does not prove that a media object exists.

## 9. Validation and remaining limitations

Existing offline regression tests cover duplicate admission, retry eligibility, lost acceptance checkpoints, polling redrive guards, missed handoffs, assembly retry and frontend progress. Guarded releases have verified the deployed components for checkpoint recovery, durable review recording, watchdog fallback and poll-only redrive. Offline tests and deployment hash verification are not the same as testing all failure scenarios against live AWS and Google.

The main remaining limitations are atomic terminal-state fencing across new paid admissions, complete watchdog coverage and rearming, verification of final media delivery, operational alerting and live failure testing. Customer entitlement, payment/refund controls and the planned 24-hour retention policy are also not complete. The current system should not be described as payment-ready.

The platform is currently in controlled development/testing mode. Further resilience engineering is deferred unless normal usage exposes a material issue. Terminal-state protection and retention are planned before payment integration; customer entitlement and refunds belong to payment integration. See the [active improvement register](RESILIENCY_ROADMAP.md) for current priorities and the [historical evidence](archive/RESILIENCY_ROADMAP.md) for detailed release records. The unmerged terminal-state work is tracked in [PR 116](https://github.com/rorygleeson/afl-video-platform/pull/116).

For related technical information see [architecture](ARCHITECTURE.md), [job lifecycle](JOB_STATUSES.md), [operations](OPERATIONS.md) and [CI/CD](CI_CD.md).

Source references: [API](../src/api/handler.py), [image adapter](../src/image_worker/google_direct.py), [image worker](../src/image_worker/handler.py), [video worker](../src/google_video_worker/handler.py), [assembly worker](../src/assembly_worker/handler.py), [watchdog](../src/handoff_watchdog/handler.py), [workflow templates](../infrastructure/app).
