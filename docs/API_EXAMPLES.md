# API examples

Start the [local services](../README.md#run-the-complete-platform) and run these commands from the repository root with a disposable account. Replace `ACCESS_TOKEN` with the token from registration, `TASK_ID` with the ID returned by the job request, and the example project and dataset IDs with your own.

## Register and create a project

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"name":"Data Analyst","email":"analyst@example.com","password":"password12345"}'

curl -X POST http://localhost:8000/api/v1/projects \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"Revenue analytics","description":"Commercial performance indicators"}'
```

## Upload and monitor import

```bash
curl -X POST http://localhost:8000/api/v1/datasets/project/1 \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -F "file=@frontend/src/samples/sales-replay.csv"

curl http://localhost:8000/api/v1/datasets/jobs/TASK_ID \
  -H "Authorization: Bearer ACCESS_TOKEN"
```

For a semicolon-delimited CSV with Brazilian decimal commas, supply the optional `csv_options` form field alongside the original file. Choose identifier columns as text to preserve leading zeros and codes such as `NA`. Empty cells in those columns remain missing. Use UTF-8 (with or without a BOM). Uploads containing invalid UTF-8 or embedded NUL bytes are rejected with HTTP 400 before an import is queued, so malformed text cannot shorten identifiers or merge distinct categories.

```bash
curl -X POST http://localhost:8000/api/v1/datasets/project/1 \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -F "file=@vendas.csv;type=text/csv" \
  --form-string 'csv_options={"delimiter":";","decimal":",","text_columns":["loja"]}'
```

Comma, semicolon and tab delimiters are supported. Use `.` or `,` for the decimal mark. The import retains the original bytes and the selected interpretation when a project is reopened or a transformation is undone. Omitting the options preserves the original parser defaults for existing API clients.

## Preview and enqueue a transformation

```bash
curl -X POST http://localhost:8000/api/v1/datasets/1/transform/preview \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"operation":"drop_duplicates","parameters":{},"expected_version":1}'

curl -X POST http://localhost:8000/api/v1/datasets/1/transform \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "Idempotency-Key: cleanup-sales-v1" \
  -H "Content-Type: application/json" \
  -d '{"operation":"drop_duplicates","parameters":{},"expected_version":1}'
```

Use the returned `task_id` with the job endpoint before requesting the refreshed dataset preview.

## Core API workflow

The running API serves request and response schemas at [localhost:8000/docs](http://localhost:8000/docs). Sign in as the owner of the project before using its datasets, reports or jobs.

| Action | Endpoint |
| --- | --- |
| Upload and enqueue import | `POST /api/v1/datasets/project/{project_id}` |
| Inspect progress and result | `GET /api/v1/datasets/jobs/{task_id}` |
| Cancel an owned job | `DELETE /api/v1/datasets/jobs/{task_id}` |
| Remove a dataset or project | `DELETE /api/v1/lifecycle/datasets/{id}` or `/api/v1/lifecycle/projects/{id}` |
| Close an account with password confirmation | `DELETE /api/v1/lifecycle/account` |
| Read a paginated preview | `GET /api/v1/datasets/{dataset_id}/preview` |
| Enqueue profiling | `POST /api/v1/datasets/{dataset_id}/profile` |
| Preview a transformation | `POST /api/v1/datasets/{dataset_id}/transform/preview` |
| Enqueue an idempotent transformation | `POST /api/v1/datasets/{dataset_id}/transform` |
| Restore previous content | `POST /api/v1/datasets/{dataset_id}/transformations/undo` |
| Read committed transformation and undo events | `GET /api/v1/datasets/{dataset_id}/events` |
| Discover typed operations and engine capabilities | `GET /api/v1/datasets/operations` |
| Inspect snapshot retention and integrity metadata | `GET /api/v1/datasets/{dataset_id}/snapshots` |
| Pin or unpin available history | `PATCH /api/v1/datasets/{dataset_id}/snapshots/{snapshot_id}` |
| Create a versioned quality contract | `POST /api/v1/datasets/{dataset_id}/quality/contracts` |
| Enqueue a snapshot-bound quality evaluation | `POST /api/v1/datasets/{dataset_id}/quality/evaluations` |
| Read retained quality evidence | `GET /api/v1/datasets/{dataset_id}/quality/evaluations` |
| Create a dashboard | `POST /api/v1/dashboards` |
| Add a chart | `POST /api/v1/dashboards/{id}/charts` |
| Enqueue a PDF report | `POST /api/v1/reports/project/{project_id}/dataset/{dataset_id}` |
| Remove a terminal report and release storage | `DELETE /api/v1/reports/{report_id}` |

Send the current revision in the undo request, for example `{"expected_version": 3}`. If the connection drops after the server commits the change, retry with the same `Idempotency-Key` to retrieve the [original receipt](AUDIT_RECEIPTS.md). Undo restores the prior contents and advances the revision number.

The [operational endpoints](OPERATIONS.md) require a separate metrics token. See the [security guide](SECURITY.md) for account and session rules.
