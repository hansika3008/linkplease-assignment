# Known Failure Modes

1. **Process restart during in-memory background work.** FastAPI `BackgroundTasks` are process-local. If the application crashes or is redeployed after a `DMJob` is created but before its background task finishes, the database row can remain queued without a durable worker automatically resuming it.

2. **Long external API outages can leave jobs queued.** Delivery reconciliation intentionally does not mark a DM failed merely because status polling temporarily fails. A prolonged outage can therefore leave a job queued until a future reconciliation/worker run.

3. **A deletion can race with an already-submitted DM.** `comment.deleted` prevents a queued job from being sent when the deletion is observed first, but it cannot unsend a DM that has already been accepted by PseudoGram.

4. **Multi-process deployment needs shared coordination.** The SQLite database and process-local background tasks are suitable for this assignment's small deployment, but a multi-instance production deployment would need a shared database with stronger transactional semantics and a durable queue/worker system.

5. **Rate limiting delays throughput.** PseudoGram limits DM sends to 10 requests per rolling 60 seconds. The application retries 429 responses using `Retry-After`, but a large number of legitimate unique matches can remain queued for a long time rather than violating the provider's limit.

6. **Stats are database-local.** `/stats` reflects the application's persisted jobs and duplicate records. If the external provider accepted a request but the process crashed before persisting its `dm_id`, the local statistics cannot reconstruct that external state by themselves.
