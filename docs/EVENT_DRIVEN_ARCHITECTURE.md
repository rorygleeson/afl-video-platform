# Event-driven processing

Source baseline: main dde4c6e, 4 December 2026. See [architecture](ARCHITECTURE.md).

**Image placeholder — event-driven-processing.png:** event sources, checkpoint ownership and watchdog recovery.

Existing diagrams: [architecture-high-level.svg](architecture-high-level.svg), [event-driven-handoffs.svg](event-driven-handoffs.svg), [generation-and-retries.svg](generation-and-retries.svg).

## Handoffs

| Trigger | Validation | Next step |
|---|---|---|
| Image workflow SUCCEEDED | Matching execution, consent, all three image checkpoints complete | Reserve first video |
| Video workflow SUCCEEDED | Exact approved execution and persisted scene owner, expected S3 MP4 and size | Reserve next video or final assembly |
| Image workflow RUNNING | Valid job, consent, activation threshold | Start named watchdog |
| Periodic image reconciler | Bounded scan of recent/stale jobs | Recover unfinished image outcomes and missed watchdog starts where eligible |

A reservation is a durable intent, not proof the next workflow started. Named executions and conditional writes protect duplicate handoffs. The browser is not responsible for advancing the video chain after image start. Browser closure before the initial generate call remains a gap.

## Failure boundaries

Image and video completion rules have a 3600-second event age and up to 24 retries; watchdog event rule has up to 12 retries. There is no EventBridge target dead-letter queue in these reviewed rules. Lambda's own asynchronous queue is a separate delivery layer. A successful function execution returning NEXT_SCENE_HANDOFF_NEEDS_REVIEW or ASSEMBLY_HANDOFF_NEEDS_REVIEW is not a transport failure and need not trigger delivery retry.

The per-job watchdog checks every 60 seconds within a 7200-second lifetime. It replays eligible completion handoffs and records stale/foreign/unknown attempts for review. The five-minute image reconciler is separate and bounded; monitoring coverage is not exhaustive. Known accepted Google interactions can be recovered by one tightly guarded native poll-only redrive, never by a new POST. See [recovery runbook](FAILURE_RECOVERY_RUNBOOK.md).

The old ED-01 Claim context mismatch is corrected in current source; it is not an active defect. RA-04 terminal-state fencing is pending separately. Full live dropped-event and failure injection remain outstanding.
