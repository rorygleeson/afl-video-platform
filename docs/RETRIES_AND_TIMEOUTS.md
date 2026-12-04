# Retries, timeouts and cost protection

Current main source baseline: 4 December 2026. Configured limits are not a guarantee of end-to-end completion.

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

## Safe recovery

Before a paid video POST the worker records SUBMISSION_UNKNOWN. After acceptance, it stores the original interaction ID. A transient checkpoint failure permits one bounded retry of the DynamoDB write, not the POST. Missing ID or unknown acceptance requires review.

For a known PROCESSING interaction, the watchdog can request one native redrive of an eligible FAILED/REDRIVABLE original execution after a 360-second settlement window. The API checks exact ownership, approved historical workflow definition, complete history proving Submit exited and PollVideo failed, and atomically reserves the recovery. It does not restart Submit. Other stopped/ambiguous cases remain under review.

A first confirmed FFmpeg failure is not terminal while the named workflow can still retry. A timed-out or ambiguous stitch is not automatically replayed. See [statuses](JOB_STATUSES.md).

The proposed strict 15-minute customer deadline is not implemented. RA-04 is separate pending terminal admission fencing. See [roadmap](RESILIENCY_ROADMAP.md), [runbook](FAILURE_RECOVERY_RUNBOOK.md) and [source templates](../infrastructure/app).
