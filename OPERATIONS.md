# Operating PDF Extractor

Use this release for local DuckDB sessions where the operator controls the SQL and files. The no-argument stdio worker opens filenames as the user who launches DuckDB. HTTP, launch mode and flagged invocations serve the packaged sales report only. Keep local filenames, credentials and customer documents out of public services.

## Local folders

Use a dedicated folder of comparable native PDFs. Attachment snapshots visible, directly contained files with a case-insensitive `.pdf` suffix. It ignores nested directories, hidden files and unrelated extensions. A PDF symlink, unreadable or invalid source, empty selection or nondefault extraction options cause an error. Each visible filename contributes separately, even if two digests match. Reattach after additions, edits or removals.

Limits per folder are 48 files, 128 MiB of input, 3,000 pages and 2,048 grids. Named inventories have a 64 MiB result budget. Per-file limits still apply. Full discovery reads the PDFs sequentially. The worker keeps up to two named inventories in memory. File links and digests are sensitive. Audit `documents` against an independent manifest before importing, then inspect `table_index` for withheld tables or unchecked measures. A matching caption and type cannot guarantee that a publisher kept the same definitions.

## Qualify a document family

1. Pick representative originals, including blank, revised, rotated and multipage examples. Record which tables, columns, row counts, dates and totals you expect. Include deliberately incorrect cases.
2. Attach one file as shown in the [quick start](README.md#try-two-real-reports). Inspect `pages`, `tables`, `columns`, `cells`, `fields` and `extraction_issues`. Check each required heading against the original. A table-shaped graphic can produce a false grid. Borderless tables may produce none.
3. Use `method := 'native'` for a detected table. Use `OCR 'auto'` for pages without embedded text. A scan with a poor hidden text layer can require `OCR 'force'`. Request string identifiers to retain leading zeros. Declare decimal precision and scale for amounts. Reject unexpected formats before normalizing.
4. Start with the [validated invoice](examples/validated-invoice.sql). Replace the supplier-specific checks with your own. Stage the results in a transaction. Require all critical fields, validate row counts where known, reconcile printed totals and enforce unique business keys before writing downstream. Run DuckDB with `-bail`. Roll back on failure and send the original page for review.
5. Retain the source SHA-256 from `document`, worker version, extraction options, model revision, source page and row alongside approved records. Restrict access to source documents and intermediate tables. Review a sample of accepted rows and every rejected document after a model, OCR, supplier or dependency change.

For [repeated records](README.md#query-repeated-records), fix the boundary labels and column types for each document family. Check the number of records against an independent source and verify all child links. Inspect `record_issues` for automatic reads or rerun explicit reads with `output := 'issues'` in review mode. Require `reconcile := true` only when invoice totals equal the sum of unadjusted line amounts. Treat field evidence and viewer links as sensitive data.

Strict mode checks consistency. Two readings can share a transcription error. An undetected grid, quoted field or unsupported layout needs review. The physical grids and record tables expose extraction candidates. Captioned relations under `tables` apply additional checks documented in the [monthly example](README.md#compare-monthly-reports-by-caption).

### Investigate a rejected record

For a detected invoice, inspect `bills.record_issues` first. Use `viewer_url` to open the source, then join `record_fields` by `_record_id` to see every observation, including repeated values. Explicit schemas can raise different warnings. To see them, repeat the read in review mode with the same boundaries and column types. Remove count, required field and reconciliation assertions during investigation.

```sql
SELECT page, field_name, issue, viewer_url
FROM directory.read_records(
  starts_with := 'Employee ID', ends_with := 'Annual salary',
  columns := {'Employee ID':'VARCHAR', 'Name':'VARCHAR',
              'Department':'VARCHAR', 'Annual salary':'DECIMAL(12,2)'},
  output := 'issues'
)
ORDER BY page, field_name;
```

The [directory example](examples/directory.pdf) returns zero warnings. For a failure, change `output` to `'fields'` and select `page, field_name, value, viewer_url` to see the original strings. Evidence includes labels outside the projected schema. Restrict access accordingly.

| Warning | What to inspect |
| --- | --- |
| `missing_identifier`, `duplicate_identifier`, `missing_parent`, `invalid_parent` | Inspect each boundary in page order. Look for blank IDs, repeated headings or children preceding the parent. |
| `parent_label_changed`, `start_label_changed`, `duplicate_parent` | Compare the printed labels on both sides of the break. An ambiguous parent leaves the child unlinked. Check the source before joining. |
| `ambiguous_value` | Inspect a possible second value, a line wrap or text from an adjacent column. The original line is available in `lines`. |
| `missing_field`, `duplicate_field`, `invalid_type_or_units` | Compare the raw observations with the requested label, type, scale and currency. Resolve repeats before importing. |
| `inferred_boundary`, `missing_end`, `page_gap`, `oversized_record`, `unmapped_fields` | Confirm where each record starts and ends. Specify the intended boundary and projection, then verify the count independently. |
| `ambiguous_columns`, `possible_merged_fields` | Inspect word positions for side-by-side records. Avoid assigning values based on reading order alone. |
| `ambiguous_line_columns`, `uncertain_line_boundary`, `missing_description`, `incomplete_line` | Compare the original grid and row roles with the recognized child rows. |
| `total_incomplete`, `total_mismatch`, `line_total_mismatch` | Check line prices, quantities, currency, missing items, adjustments and any separate subtotals. An invoice with no recognized children needs a separate check or `reconcile := true`. |
| `low_ocr`, `vision_only`, `conflict` | Check the source image. A Tesseract score below 60 triggers a warning. Verify model transcriptions against independent evidence. |

## Build and verify

Use Python 3.14 and DuckDB 2.0.1. For scans install Tesseract with the required language files on the worker's PATH. For the local release check, run these commands sequentially.

```sh
make -j1 check
make -j1 test-wheel
make -j1 release-local
```

`make test-wheel` installs the wheel into an isolated environment and checks stock DuckDB, OCR, rollback and both provider protocols using local fixtures. `make release-local` stages the wheel, source distribution, runtime constraints, two runnable ZIP files and SHA-256 checksums under `dist/v0.3.0/`. It executes both extracted walkthroughs and does not publish. These checks require no model server or API credentials.

The release workflow also runs the public PDF corpus, ICDAR, layout tests, native record benchmarks and stress checks serially before packaging. Run these on a CI runner. The public suites require downloads, and the record benchmark needs Poppler's `pdfseparate`. The optional live vision benchmark is outside these checks. See [release checks](RELEASE-CHECKS.md) for scope and limitations.

For deployment install the verified wheel with the constraints included alongside it. Keep the previous environment intact so jobs can switch back by changing the worker path.

```sh
(cd dist/v0.3.0 && shasum -a 256 --check SHA256SUMS)
uv venv --python 3.14 .runtime
uv pip install --python .runtime/bin/python -c dist/v0.3.0/runtime-constraints.txt dist/v0.3.0/vgi_pdf_extractor_worker-0.3.0-py3-none-any.whl
uv pip check --python .runtime/bin/python
PDF_TEST_WORKER="$PWD/.runtime/bin/vgi-pdf-extractor-worker" uv run --with duckdb==2.0.1 python scripts/check_invoice.py
```

Use the absolute `.runtime/bin/vgi-pdf-extractor-worker` path in `LOCATION`. Keep credentials out of the worker path and SQL. Restart DuckDB when changing versions or configuration. Reattach edited PDFs. Avoid sharing an active cache between incompatible versions.

## Execution boundaries

- For local native PDFs over two pages or 64 KiB, attachment validates the page tree and file identity. A page-specific read checks that page. Run `SELECT * FROM report.document` after attaching as `report` to validate the full input before downstream work. OCR remains eager. Files over 32 MiB, 300 pages, 16 million text and metadata characters, 500,000 combined words and cells, 2,048 grids or 256 columns per grid fail validation. A page is limited to 250,000 characters, 250,000 drawing edges and two million candidate line pairs after filtering. Tesseract has a 45-second timeout per page.
- These checks apply during parsing. They cannot cap the memory needed to decode a compressed PDF stream. Run unfamiliar documents under a dedicated low-privilege account with read-only source access, process memory limits, a job deadline and restricted outbound connectivity. Keep the PDF parser and OCR engine patched.
- Model calls require an explicit attachment option. Local Ollama uses loopback. The external adapters additionally require operator configuration and `method := 'vision'`. Each request sends the **entire selected page image**, including unrelated text on that page, the request, schema and model name. Check the provider's retention terms and the data owner's permissions before enabling it. Keep cloud credentials scoped to the job. Use separate cache directories for different accounts and trust boundaries.
- `DESCRIBE`, plain `EXPLAIN` and `LIMIT 0` were checked with stock DuckDB. Executing a query can incur charges even if it ultimately fails validation. A successful transaction rollback cannot reverse a provider request.

## Optional local document cache

For repeated queries in separate DuckDB sessions, set this variable before launching DuckDB.

```sh
export PDF_EXTRACTOR_CACHE_DIR="$HOME/.cache/vgi-pdf-extractor"
```

The worker creates a private `native-v1` subdirectory for encrypted physical rows and a generated key. The rows can contain sensitive text, file paths, form values and coordinates. Use a private local disk and restrict backups. Anyone with the database and the key can recover those rows. This cache is separate from the vision cache and its budget.

Each lookup checks the source file digest. The cache identity includes the resolved path, content digest, attachment options, parser version and row format. Page-only reads, OCR, model responses and the built-in sample bypass this store. The worker caches up to eight full extractions for 24 hours each. It skips results with 100,000 or more words and cells combined, or over 32 MiB of serialized rows. Expiry cleanup happens on access. An unavailable or unauthenticated cache falls back to parsing the source.

Unset `PDF_EXTRACTOR_CACHE_DIR` and restart DuckDB to disable reuse. To purge the stored documents, stop the workers and remove only the dedicated `native-v1` subdirectory. The `vgi-pdf-cache` command manages vision replies separately.

## Vision settings

Set these before starting DuckDB. The [provider configuration](README.md#configure-an-external-vision-provider) lists the base URL, protocol, model and credential variables.

| Variable | Default | Behavior |
| --- | --- | --- |
| `PDF_CATALOG_VISION_MAX_CALLS` | 1 | 0–10,000 external attempts per UTC date per cache directory. Zero permits cache hits only. Local Ollama calls are excluded. |
| `PDF_CATALOG_VISION_MAX_TOKENS` | 2048 | 64–8,192 external output tokens. Set provider billing limits separately. |
| `PDF_CATALOG_VISION_TOKEN_PARAMETER` | `max_tokens` | Chat Completions also supports `max_completion_tokens`. |
| `PDF_CATALOG_VISION_TIMEOUT_SECONDS` | 180 | 1–180 seconds per socket operation. Use a separate wall-clock job deadline. |
| `PDF_CATALOG_VISION_RETRIES` | 0 | 0–2 extra external attempts for HTTP 429, 500, 502, 503 or 504. Each attempt consumes one slot. Long or nonnumeric Retry-After values stop retries. Timeouts, invalid replies and authentication failures are never retried. |
| `PDF_CATALOG_VISION_CACHE` | `~/.cache/vgi-pdf-catalog/vision` | Use a private local directory, mode 0700 on POSIX. All jobs sharing it share the budget. Do not use a network filesystem. |
| `PDF_CATALOG_VISION_CACHE_TTL_SECONDS` | 86400 | 0–2,592,000 seconds. Zero bypasses result storage and reuse. Purge old entries separately. Expiry cleanup runs on cache access or maintenance. |
| `PDF_CATALOG_VISION_CACHE_MAX_ENTRIES` | 512 | 1–10,000 entries. Evicts oldest entries on writes. Monitor free disk space separately. |
| `PDF_CATALOG_VISION_CACHE_KEY` | generated | Standard base64 for exactly 32 random bytes supplied by a secret manager. Without this variable the worker creates a private key beside the database. |
| `PDF_CATALOG_VISION_METRICS` | off | Set to 1 for JSON events on worker stderr. Includes cache hits, attempt duration and token counts when supplied by the provider. The launcher may capture stderr. |

The result cache uses authenticated AES-256-GCM encryption with the request digest as associated data. A generated key protects a copy of the database acquired alone. Anyone who can read both files can recover the replies. Cache files exclude the original images and API credentials. The first cache maintenance or enabled access discards the previous plaintext cache format. Check backups separately. Stop workers, run `vgi-pdf-cache purge` and change the key before restarting to rotate credentials. Preserve `budget.sqlite3` across upgrades and restarts. Inspect aggregate counts with `vgi-pdf-cache stats`.

## Approve an endpoint

Test the exact endpoint and model before enabling real documents. The following command uses the bundled fictional invoice, disables result reuse and requires both its number and amount to match OCR. It makes one uncached call by default. An external request may cost money. First configure the provider and credentials as described in the README, then pass the matching provider name.

```sh
uv run --with duckdb==2.0.1 python scripts/check_provider.py --provider ollama
```

For an external service replace `ollama` with `openai` or `anthropic`. Record the model, revision, gateway and result. The local integration suite uses provider fixtures. A separate loopback check exercised Ollama's native API and its two compatibility routes with `qwen3-vl:4b-instruct`. All three returned the invoice number, amount and line items. The Chat Completions route missed the supplier. This exercise establishes local interoperability only. Live vendor credentials, billing, quotas, retention and availability remain specific to the deployed endpoint.

## Failure handling

- **Unexpected or incomplete results**. Keep the source and inspect the reported page, label, raw cells, row roles and evidence. Treat conflicting or missing amounts as review items. Never replace a missing amount with zero.
- **Provider unavailable or cap reached**. Check the operator settings, the UTC counter and provider usage. A timeout can occur after processing. Investigate before retrying. No automatic switch to another provider occurs.
- **Cache authentication failure**. Restore the configured key or stop workers and purge results. If the directory is compromised, isolate it and rotate credentials. A fresh cache can trigger new charges.
- **Upgrade regression**. Stop the job, preserve its logs and source hashes, and restore the previous executable path and configuration. Re-run the invoice check and representative originals before processing the backlog.
