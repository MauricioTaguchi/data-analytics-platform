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

Comma, semicolon and tab delimiters are supported. Use `.` or `,` for the decimal mark. Without `csv_options`, the defaults are comma and decimal point. Every CSV import checks for unique nonempty column names and matching record widths. Blank records in a single-column export represent missing values.

The importer checks the entire column, including rows beyond the eight-row preview. It preserves padded integer codes such as `0012` and values outside JavaScript's safe integer range as text. This keeps adjacent long IDs distinct even when a different record has a missing ID. The optional `infer_columns` list lets you request numeric inference for padded codes. For example, `{"infer_columns":["quantity"]}` lets `0003` become `3`. Large values remain protected. A column cannot appear in both lists. Use `text_columns` for other literal codes, including `NA`.

Reopening a project or undoing a transformation reads the original bytes with the saved import options. An existing Parquet revision that already lost precision cannot recover the missing digits. Reimport the original CSV or restore the original revision and repeat the transformation.

### Preserve identifiers in Excel, JSON and Parquet

Keep identifiers as text at the source. An Excel cell containing the text `0012` stays distinct from `12`; a numeric cell formatted to look like `0012` contains only the number 12. JSON strings retain their original spelling, including date-like strings. Integer columns with missing values keep their integer type in JSON and Parquet. For browser previews, integers outside the JavaScript safe range are displayed as text. The complete Parquet export retains their integer values.

Use an integer literal or quoted text for a long JSON identifier. The importer rejects decimals and exponents at or beyond the safe integer limit. Nested JSON objects at the same position must use the same field names. Parquet would otherwise turn a missing field into an explicit null and make distinct inputs compare equal. Nullable integers inside objects and arrays retain their exact values when an exported file is read again.

For example, two orders with text codes `0012` and `12`, each worth 10, must still total 20 after removing duplicate rows. The [round-trip tests](../backend/tests/test_import_identity.py) compare the import, quality result, preview and exported records. If an old export already lost digits, repeat the transformation from the original. Existing generated files and stored profiles are not rewritten on upgrade.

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

New `drop_duplicates` jobs use version 1.1.0. The profiler and transformation compare all fields, including nested arrays and objects. Object property order is immaterial. Array order matters. The first record keeps its original structure. Jobs admitted under version 1.0.0 retain their original handler.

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
| Remove a terminal report and release storage | `DELETE /api/v1/reports/{report_id}?project_id={project_id}` |

When deleting a report, pass the active project ID. A missing or invalid ID returns 422. A report outside the active project returns 404, including one owned by the same account. A running report must finish or be cancelled before deletion.

Send the current revision in the undo request, for example `{"expected_version": 3}`. If the connection drops after the server commits the change, retry with the same `Idempotency-Key` to retrieve the [original receipt](AUDIT_RECEIPTS.md). Undo restores the prior contents and advances the revision number.

The [operational endpoints](OPERATIONS.md) require a separate metrics token. See the [security guide](SECURITY.md) for account and session rules.
