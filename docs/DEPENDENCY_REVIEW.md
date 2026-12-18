# Dependency review, 17 December 2026

The 25 proposals below were open at review time. Check the [current queue](https://github.com/MauricioTaguchi/data-analytics-platform/pulls?q=is%3Apr+is%3Aopen+label%3Adependencies) before updating a branch. Several proposals were built against older pins. Recreate their changes on the current lockfiles and run the affected jobs again.

## Recheck the smallest updates first

| Proposals | What to verify |
| --- | --- |
| #95, #94, #67 | Inspect the action pins and the two package groups separately. Install both backend requirement sets, check the Celery transport against the pinned Kombu and Redis client, then verify the frontend with a frozen lockfile. |
| #71 | Serve the built assets through Nginx and check a deep link and the API proxy. |
| #14, #66, #92 | Change one action at a time across all workflows. Retain immutable pins, job permissions and the existing Python and Node versions. |

## Preserve the contracts covered by tests

- **Credentials** (#89). Check existing password hashes, new logins and the UTF-8 byte limit with the pinned passlib version before adopting bcrypt 5.
- **Tabular data** (#88, #87, #86, #85). Change one engine at a time. Run the CSV probes and sales replay, compare stored types, nulls and totals after undo, then run the engine parity benchmarks on the same inputs.
- **PDFs** (#84). Render a report with accents, dates and multi-page tables. Inspect page breaks as well as extracted text.
- **Python tools** (#91, #22, #90). Test the coverage plugin with the new pytest runner across unit, process and recovery jobs. Recheck mypy independently against the same set of modules.
- **Frontend** (#63, #62, #21, #15). Keep React, its renderer and its type declarations aligned. Test the compiler, linter and build plugin separately. Exercise CSV options, chart filters and the export flow in a browser.

## Changes that need a migration plan

- **PostgreSQL** (#70, #72). The recovery client and database server use version 16. Before moving to 19, restore a disposable backup, compare row counts, test the volume upgrade and rehearse rollback. Updating an image alone cannot convert the old data directory.
- **Redis server** (#24). The application already uses redis-py 8. The server runs version 7 in CI. Check queue reconnects, persistence, rate limiting and worker recovery on the proposed server before moving Compose.
- **Python and Node images** (#96, #93). Test native wheels, worker startup and recovery on Python 3.15. For the web image, select a supported LTS runtime and align CI with the container before switching from Node 22.
