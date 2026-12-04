# Resilience roadmap

Current main baseline: 4 December 2026. Not payment-ready. This is the active tracker; historical engineering decisions and deployment evidence are preserved in the [original roadmap](archive/RESILIENCY_ROADMAP.md).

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

## Verified releases

| Change | Evidence |
|---|---|
| RA-01 FFmpeg recovery | [Release 43835732389](https://github.com/rorygleeson/afl-video-platform/actions/runs/43835732389) |
| RA-02 missed-start fallback | [Release 44022615608](https://github.com/rorygleeson/afl-video-platform/actions/runs/44022615608) |
| First-attempt idempotency | [Release 45724387945](https://github.com/rorygleeson/afl-video-platform/actions/runs/45724387945) |
| RA-03.1 accepted interaction checkpoint | [Release 47248644782](https://github.com/rorygleeson/afl-video-platform/actions/runs/47248644782) |
| RA-03.2a / RA-11 durable review | [Release 47261459248](https://github.com/rorygleeson/afl-video-platform/actions/runs/47261459248) |
| RA-03.2b native poll redrive | [Release 47272032737](https://github.com/rorygleeson/afl-video-platform/actions/runs/47272032737) |

Offline and guarded deployment verification do not establish live failure recovery. No paid fault-injection tests are authorised by this document.

## Next priorities

Finish RA-04 separately; address verified media delivery (RA-08), essential watchdog coverage and operational alerts. Preserve the no-blind-paid-POST rule. The desired 15-minute job deadline and 24-hour retention remain planned, not implemented. Parked work must still be evaluated before public launch.

See [retries](RETRIES_AND_TIMEOUTS.md), [runbook](FAILURE_RECOVERY_RUNBOOK.md) and [CI/CD](CI_CD.md).
