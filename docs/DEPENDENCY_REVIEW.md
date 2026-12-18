# Dependency review, 18 December 2026

I checked 25 proposals against [b23606e](https://github.com/MauricioTaguchi/data-analytics-platform/commit/b23606e). Nine sets of changes were reapplied to that revision. The [pull request queue](https://github.com/MauricioTaguchi/data-analytics-platform/pulls?q=is%3Apr+is%3Aopen+label%3Adependencies) tracks their separate review and closure.

## Changes in this revision

| Proposals | Applied versions | Local evidence |
| --- | --- | --- |
| #67 | Axios 1.22.0, Playwright 1.66.0, Vitest and V8 coverage 5.1.2, typescript-eslint 8.76.0 | The frozen install keeps Vite 6.4.6 and the minimatch 11.0.10 override. The pnpm audit found no known vulnerabilities. |
| #62, #15 | ESLint 10.17.0 and the Vite React plugin 5.2.0 | Lint, TypeScript, 182 unit tests, coverage thresholds and the production build passed. Chromium passed 46 desktop and emulated mobile cases. Two cases require the live API job. ESLint raises the Node 22 minimum to 22.13. |
| #94 | FastAPI 0.167.0, Uvicorn 0.56.0, SQLAlchemy 2.1.10, pydantic-settings 2.16.4, passlib 1.9.6, redis-py 8.2.0, boto3 1.44.23, pypdf 7.3.1 and Ruff 0.17.7 | The API, engine, development, backup and recovery requirements installed together and passed pip check. Celery and Kombu 5.7.0 published, received and acknowledged a synthetic message over a private socket on disposable Redis 7.4.12. |
| #91, #22, #90 | pytest 9.2.0, pytest-cov 7.1.0 and mypy 2.4.1 | The expanded audit found PYSEC-2026-1845 in pytest 8.3.4. The updated requirements passed pip-audit. All 97 application modules passed mypy. Test collection covered unit, integration and recovery suites. The isolation, CSV and import recovery probes passed. |
| #95 | CodeQL init and analyze 4.39.6 | The pinned commit matches the upstream release tag. GitHub runs the scanner. |
| #71 | Nginx 1.31 Alpine, same image digest for the web server and TLS proxy | The isolated container served the built app at a deep link. It passed configuration, HTTP redirect, HSTS, readiness and stub API checks. The public metrics path returned 404. |

The release job now uses the same frozen frontend tools as CI. It previously replaced the locked packages with older versions of ESLint and the coverage plugin. Both jobs audit the Python development, engine, backup and recovery requirements, including the runtime dependencies.

## Sixteen proposals kept separate

| Proposals | Reason and next check |
| --- | --- |
| #14, #66, #92 | Checkout, setup-python and setup-node 7 also run in the release workflow. Validate credentials, cache hits and a release rehearsal on hosted runners before changing the existing pinned versions. |
| #84 | ReportLab 5 changes the PDF renderer. Compare multi-page layout, accents, dates and extracted values with the same inputs. The pypdf reader update above covers a different package. |
| #89 | bcrypt 5 needs a migration test for existing hashes, new credentials and the 72-byte password boundary with passlib. |
| #88 | The earlier pandas 3 proposal failed literal NA, quality count and PDF assertions. Repeat these and the new identifier tests before changing the parser. |
| #87, #86, #85 | PyArrow 26, DuckDB 2 and Polars 2 affect stored data or execution. Compare historical Parquet types, nulls, ordering, aggregation and undo one engine at a time. |
| #63, #21 | React 19 needs matching renderer and types. TypeScript 7 exceeds the installed typescript-eslint peer range of less than 6.1. |
| #96, #93 | Python 3.15 previously attempted a source build of pandas 2.2.3. Node 25 lacked Corepack and falls outside the supported runtime range. Check binary wheels and a supported LTS image independently. |
| #24 | Redis server 8 requires persistence, worker reconnect and recovery checks. The client test used server 7. |
| #70, #72 | PostgreSQL 19 rejected the previous data-directory mount. Rehearse the volume conversion, restore and rollback with matching recovery tools before replacing version 16. |

## Test evidence and privacy

Use synthetic accounts and datasets. CI disables Playwright network traces, uploads selected screenshots only after successful runs and retains those images for seven days. API, process, workload and backup failure diagnostics report counts, service state and exit codes. Request bodies, tokens and raw logs stay out of these diagnostic summaries. Keep local traces private and delete them when troubleshooting ends.

Local checks used Python 3.12, disposable SQLite, Node 24 and pnpm 11.19.0. PostgreSQL locking, real process recovery, full-stack browser checks and production Compose remain separate CI jobs. The local Nginx test used a synthetic TLS certificate and a stub upstream.
