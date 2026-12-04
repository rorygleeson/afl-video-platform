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

See [RESILIENCE.md](RESILIENCE.md) for authoritative failure handling. Compatibility summary: there is no EventBridge target dead-letter queue; Lambda's own asynchronous queue is separate. A successful function execution returning NEXT_SCENE_HANDOFF_NEEDS_REVIEW or ASSEMBLY_HANDOFF_NEEDS_REVIEW is not a transport failure. Watchdog has a 7200-second lifetime.
