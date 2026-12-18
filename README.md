# DataFlow

I built DataFlow to check how a change to a dataset affects a report. You can preview a correction, compare the totals and undo it. In the full application, each report keeps a reference to the revision it used.

[Try the sales example](https://mauriciotaguchi.com.br/demos/dataflow/?case=sales-replay) · [Run locally](#quick-start) · [Read the engineering notes](https://mauriciotaguchi.com.br/case-studies/dataflow.html) · [CI results](https://github.com/MauricioTaguchi/data-analytics-platform/actions/workflows/ci.yml)

## The order that changed the result

The [sample CSV](frontend/src/samples/sales-replay.csv) has five rows. Order `100002`, a BRL 899.90 chair, appears twice. The two monitor purchases look similar too. The same customer bought both on the same day for BRL 699 each, but the order numbers differ. I kept both and removed the extra copy of the chair order.

| Recorded sales (BRL) | Original export | After removing the duplicate |
| --- | ---: | ---: |
| Retail | 1,799.80 | 899.90 |
| Online | 1,398.00 | 1,398.00 |

**Online leads by BRL 498.10** after the correction. The keyboard order has no price, so it stays in the dataset and out of the sum. [Check the calculation and the tests](docs/SALES_REPLAY_CASE.md).

The public demo uses synthetic orders and keeps edits in memory. Reload to start over. To save a dataset or run a background job, [start the local services](#run-the-complete-platform).

![DataFlow workspace with dataset preview and quality indicators](docs/assets/dashboard-preview.png)

[Light theme](docs/assets/dashboard-light.png) · [Mobile layout](docs/assets/workspace-mobile.png)

## Two other examples

- **Reconciling payments.** Two deposits of BRL 240 have different invoice IDs. A third matches an outstanding amount but has no reference. The [standalone Python example](examples/reconciliation/README.md) reads two synthetic CSV files and writes a review workbook, a PDF and a local dashboard. [Inspect all nine cases](https://mauriciotaguchi.com.br/demos/reconciliation/?lang=en).
- **Brazilian retail sales.** Among eight activities in the 2025 IBGE release, only books, newspapers, magazines and stationery had higher nominal revenue (+4.8%) and lower sales volume (−0.9%) than in 2024. [Explore the eight activities](https://mauriciotaguchi.com.br/demos/dataflow/?case=brazil-retail) or [reproduce the analysis](docs/IBGE_RETAIL_CASE.md) from the saved responses.

## Quick start

### Explore the local demo

Use Node.js 24 with pnpm 11.19.0, the package manager pinned in [frontend/package.json](frontend/package.json).

```sh
git clone https://github.com/MauricioTaguchi/data-analytics-platform.git
cd data-analytics-platform/frontend
pnpm install --frozen-lockfile
pnpm exec vite --host 127.0.0.1
```

Open [the five-row example](http://127.0.0.1:5173/?case=sales-replay). You can run it without an account or a database.

### Run the complete platform

From the repository root, copy the development settings once. Set a fresh local `SECRET_KEY` in `backend/.env` before starting Docker Compose. Use synthetic data for this setup.

```sh
test -f backend/.env || cp backend/.env.example backend/.env
# Set SECRET_KEY in backend/.env, then start the services.
docker compose up --build
```

Stop the frontend development server first if it is using port 5173. Once [the API is ready](http://localhost:8000/health/ready), open [the workspace](http://localhost:5173), create a local account and upload the [same five rows](frontend/src/samples/sales-replay.csv). The [API guide](docs/API_EXAMPLES.md) walks through import, preview and apply. The running server exposes [interactive API documentation](http://localhost:8000/docs).

## The workspace

Preview indicators cover the loaded rows. For a check across the entire dataset, run a [quality evaluation](docs/DATA_QUALITY.md) against a saved revision. When importing a CSV, mark identifiers as text to preserve leading zeros. The browser preview samples eight rows. If a later row contains an integer outside JavaScript’s safe range, local import keeps the column as text so two IDs cannot round to the same number.

## Architecture

```mermaid
flowchart TD
    UI["React / TypeScript"] --> API["FastAPI"]
    API --> DB[("PostgreSQL: revisions, events, jobs, outbox")]
    API --> R[("Redis: broker, rate limits")]
    S["Recovery scheduler"] --> DB
    S --> R
    R --> W["Celery workers"]
    W --> DB
    API --> F[("Immutable file storage")]
    W --> F
```

FastAPI records the requested change in PostgreSQL. A scheduler delivers pending work to Celery through Redis. A worker writes a new file, then checks the expected revision before publishing it. If another change has already committed, the older result cannot overwrite it.

I use local storage for active datasets on a single host. The optional S3 destination stores backups. Before deploying on a different host, review the [storage and capacity limits](docs/LIMITATIONS.md) and [restore procedure](docs/DISASTER_RECOVERY.md).

## Engineering with evidence

I compared two ways of grouping revenue by region. On a 100,000-row fixture, a warm DuckDB query reading two columns took 25.9 ms at the median. Pandas took 99.9 ms reading all 34. At 10,000 rows, Pandas finished first. Both the engine and the number of columns changed, so this run cannot isolate the effect of switching engines. [Method and machine details](docs/BENCHMARKS.md#initial-reference-observation).

| What could go wrong? | Where to check |
| --- | --- |
| Two edits target the same revision | [Concurrent updates](backend/tests/test_dataset_concurrency.py) |
| The connection drops after undo commits | [Retry receipts](backend/tests/test_dataset_audit_receipts.py) |
| A worker stops before the next step | [Job recovery](backend/tests/test_outbox_recovery.py) · [Process tests](backend/integration/test_process_recovery.py) |
| A stored file changes before undo | [Snapshot integrity checks](backend/tests/test_snapshot_integrity.py) |
| The report counts a missing amount as zero | [Chart definitions](docs/CHART_METRICS.md) · [Sales replay tests](backend/tests/test_sales_case.py) |

## Test and verify

Check the IBGE figures from the repository root with Python 3.12. Both commands run offline using the standard library.

```sh
python -m unittest discover -s docs/sample-data -p test_verify_ibge_evidence.py
python docs/sample-data/verify_ibge_evidence.py
```

For the sales replay, use Python 3.12 in a clean virtual environment. By default, each test session gets a temporary SQLite database. The tests recreate their tables before every case and ignore the application's `DATABASE_URL`. Leave `DATAFLOW_TEST_DATABASE_URL` unset for local runs. CI uses it to select a disposable PostgreSQL database named `analytics_test` on loopback. Never point it at data you need to keep.

```sh
cd backend
python -m pip install -r requirements-dev.txt -r requirements-engines.txt
python -I -B probes/check_test_isolation.py
python -m app.operations.sales_case
python -m pytest tests/test_sales_case.py tests/test_chart_integrity.py -q
```

Run `pnpm test`, `pnpm typecheck` and `pnpm build` from `frontend/` after installing the dependencies. The [contributor guide](CONTRIBUTING.md) covers coverage thresholds, browser checks and integration tests with disposable PostgreSQL and Redis services.

## Documentation

| Goal | Read |
| --- | --- |
| Understand the design | [Architecture](docs/ARCHITECTURE.md) · [Decisions](docs/DECISIONS.md) |
| Integrate a client | [API examples](docs/API_EXAMPLES.md) · [Audit and undo receipts](docs/AUDIT_RECEIPTS.md) |
| Deploy and operate | [Deployment](docs/DEPLOYMENT.md) · [Operations and observability](docs/OPERATIONS.md) |
| Recover or upgrade | [Upgrade procedure](docs/PROCESSING_RECOVERY.md) · [Backup and restore](docs/DISASTER_RECOVERY.md) · [Release process](docs/RELEASES.md) |
| Evaluate data and capacity | [Quality contracts](docs/DATA_QUALITY.md) · [Snapshot integrity](docs/SNAPSHOT_INTEGRITY.md) · [Benchmarks](docs/BENCHMARKS.md) |
| Review a concrete result | [Sales replay](docs/SALES_REPLAY_CASE.md) · [Chart metric definitions](docs/CHART_METRICS.md) |
| Understand preview performance | [Bounded preview cache and measured trade-offs](docs/PREVIEW_CACHE.md) |
| Remove data and handle privacy requests | [Account closure, retained metadata and backup restoration](docs/DATA_LIFECYCLE.md) |
| Evaluate boundaries | [Known limitations](docs/LIMITATIONS.md) · [Security model](docs/SECURITY.md) |
| Extend the platform | [Contributing](CONTRIBUTING.md) · [Transformation and engine contracts](CONTRIBUTING.md#adding-transformations-and-engines) |

## License

[MIT](LICENSE)
