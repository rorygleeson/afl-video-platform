# Resilience improvement register

Reviewed 14 December 2026 against main source baseline `dde4c6e`, existing release evidence and PR status. The platform is in controlled development/testing mode. Further resilience engineering is deferred unless normal usage reveals a material issue. This is a maintenance register, not a claim of live fault-test completion or payment readiness. See [resilience design](RESILIENCE.md) for how the current system works.

| ID | Improvement | Verified state | Decision |
|---|---|---|---|
| RA-01 | FFmpeg retry | Deployed; live failure tests outstanding | Defer testing |
| RA-02 | Watchdog coverage | Missed-start fallback deployed; rearm, deadline and coverage gaps remain | Defer enhancements |
| RA-03 | Provider submission and polling recovery | First-attempt idempotency, checkpoint recovery, durable review and guarded poll redrive deployed; unknown acceptance remains unresolved | Defer enhancements |
| RA-04 | Terminal-state concurrency fencing | PR #116 unmerged; infrastructure CI failed | Before payment integration |
| RA-05 | Customer entitlement, payment and refunds | Not implemented | During payment integration |
| RA-06 | Media retention and deletion | Intended 24-hour policy not implemented | Before payment integration; manage existing retained media |
| RA-07 | Image concurrency resilience | Additional race/failure testing outstanding | Defer |
| RA-08 | Final MP4 delivery verification | Independent final-object check outstanding | Defer |
| RA-09 | Customer recovery messaging | Further UX/device testing outstanding | Defer |
| RA-10 | Execution context correction | Implemented and deployed | Closed |
| RA-11 | Operational monitoring | Durable recovery records deployed; alerting and incident lifecycle outstanding | Defer enhancements |
| RA-12 | Interrupted initial job start | Pre-image-start recovery gap remains | Defer |

## Evidence and guardrails

- [Historical roadmap and acceptance criteria](archive/RESILIENCY_ROADMAP.md)
- [FFmpeg recovery release](https://github.com/rorygleeson/afl-video-platform/actions/runs/43835732389)
- [Missed-start watchdog release](https://github.com/rorygleeson/afl-video-platform/actions/runs/44022615608)
- [First-attempt submission idempotency](https://github.com/rorygleeson/afl-video-platform/actions/runs/45724387945)
- [Accepted-interaction checkpoint recovery](https://github.com/rorygleeson/afl-video-platform/actions/runs/47248644782)
- [Durable recovery review release](https://github.com/rorygleeson/afl-video-platform/actions/runs/47261459248)
- [Poll-only redrive release](https://github.com/rorygleeson/afl-video-platform/actions/runs/47272032737)
- [Pending terminal-state protection PR](https://github.com/rorygleeson/afl-video-platform/pull/116)

Previously verified deployment and offline CI evidence are not independent recent production telemetry or live fault-injection proof. Do not merge failed code checks or repeat an ambiguous paid provider request. No Stripe work, paid tests or deployment is authorised by this register. Reassess deferred risks before public launch.
