# Job lifecycle and statuses

Current main source baseline: 4 December 2026. Source: [API](../src/api/handler.py) and worker handlers.

**Image placeholder — customer-journey.png:** selfie to images, sequential videos, stitching and playback.

The persisted job.status describes the reference-image workflow, not the entire customer job. The API computes overall progress from durable scene, assembly and named execution evidence. The browser displays that progress; it does not own the later handoffs.

## Stages and nonterminal statuses

| `currentStage` | When reported | Typical `stageStatus` |
|---|---|---|
| `IMAGES` | Image workflow has not successfully finalised all 3 images | `PENDING`, `PROCESSING`, `RETRYING`, `REVIEW_REQUIRED`, or final `FAILED` |
| `VIDEO_1` | Scene 1 real video incomplete | `WAITING_FOR_ACTION`, `PENDING`, `PROCESSING`, `FAILED` (manual retry possible), `REVIEW_REQUIRED`, or terminal `BLOCKED`/`FAILED` |
| `VIDEO_2` | Scene 1 saved; Scene 2 incomplete | Same categories |
| `VIDEO_3` | Scenes 1 and 2 saved; Scene 3 incomplete | Same categories |
| `STITCHING` | All three real MP4s completed | `WAITING_FOR_ACTION`, `PROCESSING`, `RETRYING`, `REVIEW_REQUIRED` or terminal `FAILED` |
| `COMPLETED` | Assembly reports expected final MP4 key and signed final URL | `COMPLETED`; terminal |

`WAITING_FOR_ACTION` does **not always** mean the browser needs to push a button. It can also mean a backend-owned event/initial reservation has not yet arrived. `REVIEW_REQUIRED` is neither final customer failure nor proof of a provider rejection, and must never initiate an automatic refund.

## Reference-image states

The overall image `job.status`: `AWAITING_IMAGE_PIPELINE`, `GENERATING_IMAGES`, `COMPLETED`, `PARTIAL_SUCCESS`, `FAILED`. Individual `job.scenes.sceneN.status`: `PENDING`, `SUBMITTING`, `GENERATING`, `RETRY_WAIT`, `COMPLETED`, `FAILED`.

- Three scenes are generated in parallel with SFN Map `MaxConcurrency:3`; one confirmed Google HTTP 429 can put its own scene in `RETRY_WAIT` without resetting completed other scenes.
- Image `COMPLETED` means its reference PNG exists and checkpoint is recorded; **not** a completed video.
- `PARTIAL_SUCCESS` or image `FAILED` after finalisation project to `terminal:true, outcome:FAILED, failureCode:REFERENCE_IMAGES_FAILED`.
- Failed scene may expose safe diagnostic fields such as `errorCode`, `providerFinishReason`, `providerBlockReason`, bounded `providerBlockedCategories`, `providerCandidateCount`, `providerImageParts`, `providerTextOnly`. Available fields depend on the error.
- Image 429 `retryCount/maxRetries/nextRetryAt` are not Google video attempts.

## Real video scene states

| Scene status | Meaning | Safe follow-up |
|---|---|---|
| `NOT_REQUESTED` | Scene not reserved | Wait for backend-verified predecessor handoff |
| `REQUESTED` | DDB approval reserved; named execution not yet/just started | Reconcile named execution, never blindly resubmit |
| `PREPARED` | Worker has claimed request | Worker may submit once |
| `SUBMISSION_UNKNOWN` | Recorded **before** Google billable POST; acceptance unknown until interaction ID recorded | Not a failed Google result; never automatically repeat POST |
| `PROCESSING` | Google interaction ID known; async read-only polling | Keep existing operation, don't generate another |
| `COMPLETED` | Private scene MP4 written, expected S3 key checkpoint saved | Eligible for next verified handoff |
| `FAILED` | Provider-confirmed terminal failure or worker failure marker | Manual retry only if API confirms `retryAvailable:true`; not globally terminal unless policy blocked / attempts exhausted |
| `REVIEW_REQUIRED` | Projected for failed, timed-out, aborted or missing named SFN, or inconsistency | Reconcile; not refund-ready |

A worker `WAITING` polling response represents provider queue/progress, not a persisted scene status. Each video has `attemptNumber` and `maxAttempts:10`; `retryAvailable` requires confirmed provider terminal failure, attempts remaining, previous safe completion and no assembly. The public video may also include `retryBlockedReason`, `errorCode`, `providerFinalStatus`, `providerErrorCategory`, `interactionId`, `requestId`, `workflowStatus` and timestamps.

Video sequence `videoSequence.status=APPROVED` enables backend EventBridge progression; a confirmed policy refusal persists `videoSequence.status=BLOCKED`, `failureCode=CONTENT_BLOCKED`, failed scene and terminal timestamp. The public `sequence` in `GET /videos` exposes only `status,mode,approvedAt`; the full failure reason belongs in `progress`.

## Final assembly and terminal outcomes

A first confirmed FFmpeg failure is RETRYING while the named workflow can retry once. Only persisted retryCount=1 plus named execution FAILED proves exhausted STITCHING_FAILED. Unknown or inconsistent outcomes require REVIEW_REQUIRED. Content blocking, failed/partial reference images and exhausted eligible video attempts are terminal; an ordinary failed video may permit explicit retry.

A known interaction may be recovered without another paid POST by the guarded poll-only redrive. Durable recovery issues are operational evidence, not a new customer terminal status. A completed assembly record and signed URL do not prove the final object is still present (RA-08).

See [retry policy](RETRIES_AND_TIMEOUTS.md), [API contract](API_ENDPOINTS.md) and [resilience roadmap](RESILIENCY_ROADMAP.md).
