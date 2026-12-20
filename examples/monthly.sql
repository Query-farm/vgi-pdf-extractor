-- Unzip flight-cancellations.zip into reports/ and start DuckDB in its parent directory.
CREATE EXTENSION REPOSITORY IF NOT EXISTS query.farm;
INSTALL AND LOAD vgi FROM query.farm;

ATTACH 'pdf_extractor' AS monthly (
  TYPE vgi,
  LOCATION 'github-auto://Query-farm/vgi-pdf-extractor@v0.3.0',
  PDF_PATH './reports'
);

-- Check the file list before comparing periods.
SELECT filename, page_count, _sha256 FROM monthly.documents ORDER BY filename;
SHOW TABLES FROM monthly.tables;

-- Which measures agree with the printed summary in each report?
SELECT filename, page, layout, confidence, detail_rows, checked_columns,
       total_status, viewer_url
FROM monthly.table_index
WHERE table_name = 'flight_cancellations_by_reporting_operating_carrier'
ORDER BY filename;

-- The operating carrier is the airline that flew the flight.
-- Marketing carriers are a different population in Table 6.
SELECT filename, _page, count(*) AS airlines,
       sum(flight_operations_scheduled) AS scheduled,
       sum(flight_operations_cancelled) AS cancelled,
       round(100.0 * cancelled / scheduled, 2) AS cancellation_pct
FROM monthly.tables.flight_cancellations_by_reporting_operating_carrier
GROUP BY filename, _page
ORDER BY filename;

-- Why did a different table stay out of the combined result?
SELECT filename, page, label, reason, viewer_url
FROM monthly.table_index
WHERE status = 'review' AND label ILIKE '%cancellations%'
ORDER BY filename, page, table_no;
