# Processing, recovery, and upgrade procedure

## Consistency contract

`Dataset.version` is a monotonically increasing revision. Transformations and UNDO
both advance it. UNDO restores the input snapshot of the transformation whose
output matches the current head; it never restores an old revision number. Clients
must send the revision they observed:

```http
POST /api/v1/datasets/42/transformations/undo
Content-Type: application/json

{"expected_version": 7}
```

A stale revision returns 409. Successful UNDO returns previous content at revision
8. Send an `Idempotency-Key` for a retryable undo; its immutable receipt commits
with the head change and returns the same result even if the response was lost or
the dataset later advances. Legacy clients may omit the header but cannot recover
an ambiguous result by key. See [Audit receipts](AUDIT_RECEIPTS.md).

Account admission uses PostgreSQL `FOR NO KEY UPDATE`, followed by a fresh
dataset lock. Final publication uses account, job, dataset, and artifact locks in
that order. SQLite is supported for local functional tests; it does not enforce
these row-lock guarantees. Redis rate limiting controls request volume. It is not
part of dataset mutation correctness, and no Redlock is required.

Each execution has an attempt token and different temporary and final paths.
Transformations stream the source before and after engine execution, outside
database transactions. Each read checks size and SHA-256 against the original
manifest. The worker rechecks manifest availability and file identity under the
publication locks. A mismatch fails the job without advancing the dataset or
recording a successful transformation. For legacy files with no original digest,
the two reads can only detect changes during execution.
Publication requires a live PostgreSQL lease, the original dataset head/revision,
and a publishable artifact reservation. Files are flushed before rename and the
containing directory is flushed on POSIX. Files, database state, and broker
messages do not participate in one atomic transaction.

## Delivery and recovery

After FastAPI receives the multipart body, an upload reserves one job slot.
`UPLOAD_STAGING_TIMEOUT_SECONDS` defaults to 900 seconds and covers local
staging, validation and admission. Once the job acquires a dataset and outbox
record, normal delivery rules take over. The scheduler releases expired
`uploading` reservations with no dataset or outbox and records `FAILURE` at
stage `upload_expired`. For older reservations without a deadline, the
scheduler measures age from the last update. Retry expired uploads with a new
`X-Task-ID`.

If the upload commit acknowledgement is lost, the API checks the job, dataset
binding and original file manifest in a fresh session. A committed upload keeps
its file and outbox. A confirmed rollback queues the unattached file for
collection. If the database remains unavailable, the API preserves the file
and returns 503. Check the original `X-Task-ID` before retrying.
Run `python -I -B probes/check_import_recovery.py` in `backend/` with the
development dependencies to exercise these boundaries in memory.

The independent `python -m app.scheduler` process connects directly to PostgreSQL.
It reconciles abandoned attempts and acknowledged publications that were never
started, then dispatches due outbox records. Broker failure does not prevent the
reconciler from running. Database failure leaves durable state untouched and is
retried on a later tick.

Outbox claims carry a random token and generation. An expired dispatcher cannot
acknowledge or reset a replacement's claim. Retrying a job changes its state and
rearms the outbox in the same transaction. Repeated Celery deliveries are expected:
job ownership and publication fences make their durable effects idempotent.
Execution attempts have a persisted budget: three for transformation/preview and
four for import/profile/report. Exhaustion updates the job and target together.
Publication failures use capped jittered backoff and do not consume executions.

There is no promise of instantaneous, leak-free rollback across PostgreSQL and the
filesystem. Instead, each output is reserved before writing, and publication marks
the reservation `LIVE` with the new head and job success. A crash after rename but
before a successful database commit leaves a reclaimable reservation. If commit
acknowledgement is lost, the worker preserves the final file and consults durable
job/transformation bindings. A later transformation or UNDO does not invalidate a
previous job's successful result.

Failed imports persist deletion intent before cleanup. Collection first commits
`DELETING`, then unlinks, and finally records `DELETED`. These operations are safe
to retry. Tombstones remain and are revisited to remove files written by a delayed
attempt after an earlier cleanup pass. Live references and active attempts remain
protected. Tombstones grow with attempts; do not purge them without a separately
enforced upper bound on old writer lifetime. Available historical snapshots are retained for
lineage/UNDO and are not considered orphans. Opt-in snapshot retention marks only
eligible old manifests expired and schedules their bytes for collection while
retaining audit metadata; legacy files are never expired automatically. A legacy grace-period sweep remains
for files created before reservation support, including interrupted uploads.

## Upgrading an existing installation

Run `python -m alembic heads` from `backend/` to identify the migration target
for the checked-out release. This release reaches `20261202_0022` (CSV import
options), following report input bindings, account recovery, preview caching
and data lifecycle migrations. New snapshots record a digest at creation.
Legacy bytes remain unverified. Retention defaults to disabled. Drain and stop old
API/workers/schedulers for this upgrade even when an individual migration does
not enforce a drain itself.

Migration `20260908_0010` rejects active jobs or pending transformations. This is
an intentional deployment gate: an old worker must not publish with the old
decrementing revision rules after the upgrade. It advances existing revisions
above both their current value and their historical maximum. File contents and
transformation history remain intact.

1. Stop admitting new requests. On a local Compose installation, close the UI and
   stop `web` and `api`. Keep all existing workers, scheduler, database, and Redis
   running until accepted jobs reach terminal states. If cancelling work, do that
   through the application before stopping the API.
2. Check for remaining work:

   ```bash
   docker compose exec db psql -U analytics -d analytics -c "SELECT task_id, kind, status FROM job_records WHERE status IN ('PENDING','STARTED','CANCELLATION_REQUESTED');"
   docker compose exec db psql -U analytics -d analytics -c "SELECT id, status FROM transformations WHERE status IN ('pending','processing');"
   ```

   Both queries must return zero rows. If a previous outage left work behind,
   recover/cancel it with the existing version before continuing. Do not bypass
   the migration gate by manually marking live jobs complete.
3. Stop both old workers and the scheduler, then back up the database and both
   file volumes together using [the coordinated backup procedure](DISASTER_RECOVERY.md). Check out the new
   release/branch after confirming there are no uncommitted local changes.
4. Build, migrate, and start:

   ```bash
   docker compose build
   docker compose run --rm migrate
   docker compose up -d
   docker compose ps
   ```

5. Apply/review runtime-role grants with separate migration credentials, and confirm both
   `interactive` and `bulk` queues have consumers. Reload the UI so it fetches current revisions. Confirm an upload,
   transformation, and UNDO complete. Check `docker compose logs scheduler worker interactive-worker`
   for repeated failures. A failed migration leaves the application stopped for
   investigation; do not start new code against an old schema.

The schema downgrade never decrements dataset revisions. Returning to application
code that decrements revisions on UNDO is unsafe without another controlled
cutover; prefer a forward fix.

## Pluggable transformation engines

The adapter contract is `SnapshotRef + TransformationPlan + ResourcePolicy ->
MaterializedArtifact`. DataFrames stay inside the adapter. The worker owns leases,
cancellation, quota revalidation, artifact publication, and database commits.
The engine name and operation semantic version are pinned when a transformation
or preview is admitted. Released handlers remain registered, so queued work does
not silently change semantics after a new default is deployed. Requests can
provide `engine` explicitly. `GET /api/v1/datasets/operations` exposes the typed
parameter contracts and the supported engine/input pairs.

New transformation outputs use Parquet, preserving supported column types after
reload. Source uploads remain unchanged. A preview materializes through the
selected adapter into a reserved temporary path, reads its sample, then requests
cleanup without changing the dataset head. Preview summaries still use bounded
Pandas reads before/after materialization; native preview is not fully streaming.

| Engine | Supported input | Operations in this release | Execution |
| --- | --- | --- | --- |
| Pandas (default) | CSV, Excel, JSON, Parquet | Catalog operations | Bounded eager frames in a supervised subprocess |
| Polars | Parquet | `drop_columns`, `rename_columns` | Lazy scan and streaming Parquet sink |
| DuckDB | Parquet | `drop_columns`, `rename_columns` | Compiled projection and direct Parquet output |

Native engines reject unsupported operations/formats explicitly. They never fall
back to an eager Pandas load. Projections preserve row order and use literal column
identifiers. The adapters expose no user-provided SQL, paths, extensions, or UDFs.
Ingestion, profiling, preview summaries and reports still use bounded Pandas
paths; this change does not enable unlimited uploads. Dataset pagination over
Parquet projects columns and visits only the needed row groups.

DuckDB is a pinned core dependency for dashboard queries; Pandas remains the default transformation engine. For local development with all native transformation adapters, install the pinned engine set:

```bash
pip install -r requirements-engines.txt
```

For Compose, set `TRANSFORMATION_ENGINE=polars` or `duckdb` in `backend/.env` and
build the optional worker image:

```bash
docker compose -f docker-compose.yml -f docker-compose.engines.yml up -d --build
```

Keep using both Compose files when rebuilding that installation. Configure
`TRANSFORMATION_ENGINE_THREADS`, `TRANSFORMATION_ENGINE_MEMORY_MB`,
`TRANSFORMATION_ENGINE_SPILL_MB`, and `TRANSFORMATION_ENGINE_TIMEOUT_SECONDS` for
the worker's actual capacity. The default remains `pandas` without optional
dependencies. Changing the setting affects newly admitted transformations.

Supervised dataset work starts a fresh interpreter, sets thread limits before importing native
libraries, and renews leases at cooperative checkpoints. The supervisor terminates
the child on cancellation, timeout, or observed resource excess; the child exits
if the parent lifetime pipe closes. Output file limits are enforced on POSIX.
RSS and total spill are sampled, so process/container memory and storage limits
are still required for hard aggregate bounds. DuckDB's buffer limit alone does
not cap all process memory, and Celery's `worker_max_memory_per_child` only recycles
workers after a task. Size the product of Celery concurrency and engine threads
for available CPUs. Native semantics must be explicitly extended and validated
before enabling casts, deduplication, or arbitrary analytical SQL.

Compose bounds the worker container to 2 GiB and 2 CPUs by default. Set
`DATAFLOW_WORKER_MEMORY_LIMIT` and `DATAFLOW_WORKER_CPUS` in the Compose environment
to change these limits. They bound the whole worker, including child processes.
The interactive worker has its own 1 GiB/1 CPU defaults, configurable with
`DATAFLOW_INTERACTIVE_MEMORY_LIMIT` and `DATAFLOW_INTERACTIVE_CPUS`. Pandas now uses
the same sampled per-attempt RSS watchdog as other supervised dataset work. An OOM kill can terminate a
worker and relies on the durable recovery path. Validate capacity with your data
before increasing concurrency.

## Integrity, retention and operational evidence

Undo compares a manifest-backed target's original SHA-256 and size outside row
locks, then fences its identity and logical availability before committing. A
corrupt, missing or expired target yields a conflict without changing the head.
Legacy targets report `unverified`. See [Snapshot integrity](SNAPSHOT_INTEGRITY.md).

Keep `SNAPSHOT_RETENTION_DAYS=0` until the history window has been reviewed. With
retention enabled, pins, recent snapshots, active heads and datasets with pending,
running or cancelling jobs are protected. Expiration retains events/manifests;
physical deletion is deferred through the durable collector. An expired undo target
cannot be recovered without a separately retained backup.

Quality evaluations preserve their admitted contract and revision. A result can
complete for an older snapshot and be marked stale after a head change; it must not
be presented as evidence for the new head. See [Quality contracts](DATA_QUALITY.md).

The protected processing endpoint reports durable queue age, outbox lag, retained
job statistics, fresh process heartbeats and disk observations. Persisted correlation
IDs connect admission, dispatch, workers and results. Use these signals alongside
logs and synthetic processing checks; they are not full distributed traces or proof
of task consumption. See [Operations](OPERATIONS.md) for alert integration.
