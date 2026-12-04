# Resilience, retries and recovery

Main source baseline: dde4c6e, 4 December 2026. Single authoritative guide for reliability, failure handling, timeouts, monitoring and open resilience work. Source configuration, offline CI, verified deployment and live fault-injection evidence are distinct. Not payment-ready.

**Image placeholder — recovery-decisions.png:** generation stages, safe retries, watchdog, terminal failures and operator review.

## 1. Resilience design

Durable DynamoDB checkpoints, exact execution ownership, named Step Functions executions and verified S3 scene outputs protect against duplicate work and preserve completed results. Backend events advance the workflow after image generation starts. Never repeat an ambiguous paid provider POST. Continue the existing operation where safe, rather than regenerate successful scenes.

## 2. Retry and timeout policy

| Operation | Limit / behaviour |
|---|---|
| API Lambda | 15s |
| Image workflow | 1800s, three parallel scene branches |
| Image worker | 600s; explicit HTTP 429 rejection only, up to eight total submissions within a 600s retry window |
| Video workflow | 3600s per scene; worker 300s |
| Google video POST | One per approved attempt; no blind retry |
| PollVideo | 20s normal wait; up to three task retries after failure with 10/20/40s backoff |
| Manual video retry | Explicit confirmation, eligible provider failure, original workflow safely completed, unchanged source, maximum ten attempts |
| FFmpeg | Worker 600s; one confirmed-failure retry after **15s**, via WaitBeforeConfirmedRetry |
| Watchdog | 7200s per-job workflow, 60s loop; separate five-minute image reconciliation |

**No fixed scheduling waits** between successfully completed video scenes. Event delivery and workflow startup still take time.

Configured limits are not an end-to-end SLA. The proposed strict 15-minute job deadline is not implemented.

## 3. Safe recovery and cost protection

Before a paid video POST the worker records SUBMISSION_UNKNOWN. After acceptance, it stores the original interaction ID. A transient checkpoint failure permits one bounded retry of the DynamoDB write, not the POST. Missing ID or unknown acceptance requires review.

For a known PROCESSING interaction, the watchdog can request one native redrive of an eligible FAILED/REDRIVABLE original execution after a 360-second settlement window. The API checks exact ownership, approved historical workflow definition, complete history proving Submit exited and PollVideo failed, and atomically reserves the recovery. It does not restart Submit. Other stopped/ambiguous cases remain under review.

A first confirmed FFmpeg failure is not terminal while the named workflow can still retry. A timed-out or ambiguous stitch is not automatically replayed. See [statuses](JOB_STATUSES.md).

Confirmed content blocking or exhausted eligible video attempts ends the job. Ordinary provider failure may permit explicitly confirmed retry. RA-04 terminal admission fencing remains separate pending work at this baseline.

## 4. Event delivery, watchdog and monitoring

Image and video completion rules have a 3600-second event age and up to 24 retries; watchdog event rule has up to 12 retries. There is no EventBridge target dead-letter queue in these reviewed rules. Lambda's own asynchronous queue is a separate delivery layer. A successful function execution returning NEXT_SCENE_HANDOFF_NEEDS_REVIEW or ASSEMBLY_HANDOFF_NEEDS_REVIEW is not a transport failure and need not trigger delivery retry.

The per-job watchdog checks every 60 seconds within a 7200-second lifetime. It replays eligible completion handoffs and records stale/foreign/unknown attempts for review. The five-minute image reconciler is separate and bounded; monitoring coverage is not exhaustive. Known accepted Google interactions can be recovered by one tightly guarded native poll-only redrive, never by a new POST. See the incident triage section below.

The watchdog records deduplicated recovery issues on the job. Alert delivery, incident closure, manual retry rearm and exhaustive scan coverage remain outstanding.

## 5. Incident triage

Read-only diagnosis first. This guide does not authorise paid generation, destructive operations or deployment.

### Inspect four independent sources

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

## 6. Active resilience roadmap and deployment evidence

| Order | Audit ID | Scope | Current status / remaining work |
| --- | --- | --- | --- |
| 1 | RA-03 | Provider submission uncertainty | First-attempt idempotency deployed 26 Nov; RA-03.1 checkpoint recovery deployed 4 Dec; RA-03.2a deployed and verified 4 Dec; RA-03.2b poll-only native redrive deployed and verified 4 Dec; live recovery proof pending. Existing lost-response and crash regression tests must be preserved. Active: recover known interaction IDs without another POST; persist unresolved acceptance for review; assess image submission uncertainty; offline failure tests. |
| 2 | RA-04 | Terminal-state race protection | Outstanding: conditional paid admission/claim/submit fencing and stale event/manual retry tests. |
| 3 | RA-02 | Watchdog coverage | Missed-start fallback deployed; outstanding: monitoring deadline, manual retry rearm, scan coverage, stranded reservation and lost-event recovery. |
| 4 | RA-11 | Durable operational review and alerts | Initial durable recovery recording AWS deployed and verified 4 Dec; alerting, incident lifecycle and live fault tests outstanding. |
| 5 | RA-08 | Verified final media delivery | Outstanding: verify final MP4 and distinguish missing object from expired URL; no unnecessary regeneration. |
| 6 | RA-01 | FFmpeg recovery | Implemented, offline tested and deployed; testing-only: live first-failure/retry success and exhaustion acceptance tests remain open. |
| 7 | RA-06 | Media cleanup and retention | PARKED — outstanding; address retention/privacy before public launch. |
| 8 | RA-07 | Reference-image concurrency | PARKED — outstanding late-response/recovery race tests. |
| 9 | RA-09 | Customer recovery messaging | PARKED — outstanding UX and device verification. |
| 10 | RA-12 | Interrupted initial job start | PARKED — outstanding backend recovery before initial generate call. |
| 11 | RA-05 | Customer entitlement and Stripe | PARKED — outstanding; no Stripe implementation authorised. |
| 12 | RA-10 | Execution context configuration | CLOSED: historical JSONPath mismatch corrected and resource verified 26 Nov; behavioural failure tests remain under RA-03/04. |

RA-04 implementation is in separate [PR 116](https://github.com/rorygleeson/afl-video-platform/pull/116); it is not included in this main source baseline and deployment has not been verified.

### Verified releases

| Change | Evidence |
|---|---|
| RA-01 FFmpeg recovery | [Release 43835732389](https://github.com/rorygleeson/afl-video-platform/actions/runs/43835732389) |
| RA-02 missed-start fallback | [Release 44022615608](https://github.com/rorygleeson/afl-video-platform/actions/runs/44022615608) |
| First-attempt idempotency | [Release 45724387945](https://github.com/rorygleeson/afl-video-platform/actions/runs/45724387945) |
| RA-03.1 accepted interaction checkpoint | [Release 47248644782](https://github.com/rorygleeson/afl-video-platform/actions/runs/47248644782) |
| RA-03.2a / RA-11 durable review | [Release 47261459248](https://github.com/rorygleeson/afl-video-platform/actions/runs/47261459248) |
| RA-03.2b native poll redrive | [Release 47272032737](https://github.com/rorygleeson/afl-video-platform/actions/runs/47272032737) |

Offline and guarded deployment verification do not establish live failure recovery. No paid fault-injection tests are authorised by this document.

## 7. Next priorities

Finish RA-04 separately; address verified media delivery (RA-08), essential watchdog coverage and operational alerts. Preserve the no-blind-paid-POST rule. Intended 24-hour retention is not implemented; see [operations](OPERATIONS.md). Parked work must still be assessed before public launch.

## Sources and historical evidence

[API](../src/api/handler.py), [image adapter](../src/image_worker/google_direct.py), [video worker](../src/google_video_worker/handler.py), [assembly worker](../src/assembly_worker/handler.py), [watchdog](../src/handoff_watchdog/handler.py), [AWS templates](../infrastructure/app), [CI/CD](CI_CD.md), [job states](JOB_STATUSES.md).

Original detailed evidence: [historical roadmap](archive/RESILIENCY_ROADMAP.md), [retry audit](archive/RETRIES_AND_TIMEOUTS.md), [incident runbook](archive/FAILURE_RECOVERY_RUNBOOK.md), [ranked audit](archive/RESILIENCE_AUDIT_2026-11-16.md).
