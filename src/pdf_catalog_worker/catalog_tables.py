"""Publish validated, captioned relations and keep evidence for every rejected grid."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import pyarrow as pa
from vgi.arguments import AnyArrowValue

from .analysis import SCALES, currencies
from .datasets import Rows, infer
from .document import MAX_GRIDS, Options, deferred_pages, document, snapshot
from .meta import column
from .read_table import ReadArgs, automatic, prepared, read_schema
from .totals import reconcile

_PREFIX = b"folder:"
MAX_FILES = 48
MAX_DIRECTORY_BYTES = 128 * 1024 * 1024
MAX_RESULT_BYTES = 64 * 1024 * 1024
_MAX_PAGES = 3000
_TEXT = pa.string()
_INT = pa.int32()
FILE = column("filename", _TEXT, "Source PDF basename in this attachment.")
DIGEST = column("_sha256", _TEXT, "SHA-256 digest of the source PDF.")
DOCUMENTS = [FILE, DIGEST, column("page_count", _INT, "Physical pages in this source.")]
INDEX = [
    FILE,
    DIGEST,
    column("page", _INT, "One-based source page."),
    column("table_no", _INT, "One-based table on the page."),
    column("label", _TEXT, "Original caption or heading."),
    column("label_source", _TEXT, "Source of the candidate name."),
    column("candidate", _TEXT, "Normalized caption before validation and collision checks."),
    column("table_name", _TEXT, "Queryable relation under tables. NULL when withheld."),
    column("layout", _TEXT, "Inferred read_table layout."),
    column("confidence", _TEXT, "Evidence for this name and layout, high, medium or low. Not a probability."),
    column("status", _TEXT, "Ready or review. Only ready tables are published."),
    column("reason", _TEXT, "Layout evidence or reason the table was withheld."),
    column("detail_rows", _INT, "Returned rows after interpretation, or NULL when unknown."),
    column("checked_columns", _TEXT, "Additive measures checked against summary rows, if any."),
    column("total_status", _TEXT, "Result of checking sums for checked_columns only, or unchecked."),
    column("viewer_url", _TEXT, "Source page and table rectangle, when available."),
]
_LINEAGE = [
    FILE,
    column("_table_url", _TEXT, "Source page and table rectangle, when available."),
]
_NUMBER = re.compile(r"^(?:table|tab\.?|schedule|exhibit)\s+(?:\d+[a-z]?(?:[.-]\d+)*|[a-z]|[ivxlcdm]+)\b[\W_]*")
_COUNT = re.compile(r"^(?:overall )?number and percentage of ")
_ADDITIVE = re.compile(r"(?:^|_)(?:count|units|quantity|qty|scheduled|cancelled|canceled|amount)$")
_RATE = re.compile(r"(?:^|_)(?:percent|percentage|pct|average|avg|rate|per|ratio|rank|unit)(?:_|$)")


def is_folder(key: bytes) -> bool:
    """Distinguish a local manifest from an individual PDF snapshot."""
    return key.startswith(_PREFIX)


def folder_snapshot(path: Path, options: Options) -> bytes:
    """Freeze a bounded, flat set of native PDF snapshots before any schemas are inferred."""
    if options != Options():
        raise ValueError("Directory attachments use native extraction only. Attach an individual PDF for options.")
    path = path.resolve()
    files: list[Path] = []
    size = 0
    for child in path.iterdir():
        if child.name.startswith(".") or child.suffix.lower() != ".pdf":
            continue
        if child.is_symlink() or not child.is_file():
            raise ValueError(f"Directory PDFs must be regular files, not links: {child.name}")
        files.append(child)
        size += child.stat().st_size
        if len(files) > MAX_FILES or size > MAX_DIRECTORY_BYTES:
            raise ValueError("PDF directory exceeds 48 files or 128 MiB. Split it into smaller folders.")
    if not files:
        raise ValueError("Directory has no visible .pdf files.")
    members = []
    pages = 0
    for child in sorted(files):
        try:
            key = snapshot(child)
            count = deferred_pages(key) or len(document(key).rows["pages"])
        except (OSError, ValueError) as exc:
            raise ValueError(f"Cannot attach {child.name}: {exc}") from exc
        pages += count
        if pages > _MAX_PAGES:
            raise ValueError("Directory exceeds 3000 pages. Split it into smaller folders.")
        members.append((key.decode(), count))
    return _PREFIX + json.dumps(members).encode()


def members(key: bytes) -> list[tuple[bytes, int]]:
    """Read the attachment manifest without rescanning the directory."""
    if is_folder(key):
        return [(item.encode(), count) for item, count in json.loads(key[len(_PREFIX) :])]
    return [(key, deferred_pages(key) or len(document(key).rows["pages"]))]


def documents(key: bytes) -> pa.Table:
    """List every source, even when no tables could be recognized."""
    rows = []
    for item, pages in members(key):
        path, digest, *_ = json.loads(item)
        rows.append({"filename": Path(path).name, "_sha256": digest, "page_count": pages})
    return pa.Table.from_pylist(rows, schema=pa.schema(DOCUMENTS))


def caption_name(label: str | None) -> str | None:
    """Keep subject and qualifiers, removing numbering and statistical boilerplate."""
    text = " ".join(unicodedata.normalize("NFKC", label or "").casefold().split())
    text = _NUMBER.sub("", text)
    name = re.sub(r"[\W_]+", "_", _COUNT.sub("", text)).strip("_")
    if not any(c.isalpha() for c in name) or len(name) > 120:
        return None
    return ("t_" if name[0].isdigit() else "") + name


@dataclass(frozen=True)
class Inventory:
    """Small, reusable Arrow results, independent of the lifetime of the full PDF objects."""

    index: pa.Table
    tables: dict[str, pa.Table]


def _check_totals(table: pa.Table, row: dict[str, Any]) -> None:
    """Verify only count-like measures and preserve ambiguous summaries for manual review."""
    names = [
        f.name
        for f in table.schema
        if _ADDITIVE.search(f.name)
        and not _RATE.search(f.name)
        and (pa.types.is_integer(f.type) or pa.types.is_decimal(f.type))
    ]
    if not names:
        raise ValueError("Printed summaries without identifiable additive measures. Check sum_columns explicitly.")
    row["checked_columns"] = ", ".join(names)
    row["total_status"] = "incomplete"
    checks = reconcile(table, ",".join(names), strict=False, totals=True)
    _statuses(checks, row)


def _statuses(checks: pa.Table, row: dict[str, Any]) -> None:
    statuses = {s for s in checks["_total_status"].to_pylist() if s}
    for status in ("mismatch", "incomplete", "possible_total"):
        if status in statuses:
            row["total_status"] = status
            raise ValueError(f"Printed total check {status}. Inspect the source and sum_columns.")
    row["total_status"] = "matched"


def _read(key: bytes, g: dict[str, Any], row: dict[str, Any]) -> pa.Table:
    """Require strict headers and detail rows before a table gets a SQL name."""
    page, num = g["page"], g["table_no"]
    args = automatic(
        key,
        ReadArgs(
            page=page,
            table_no=AnyArrowValue(num, 1, "table_no"),
            strategy="lines",
            header_row=1,
            last_row=0,
            all_varchar=False,
            layout="auto",
            validation="strict",
        ),
    )
    doc = document(key)
    if g["root"] != (page, num) or any(t is not g and t["root"] == (page, num) for t in doc.rows["tables"]):
        raise ValueError("Continuation group. Inspect the pages and use stitch explicitly.")
    summaries = {"subtotal", "grand_total"}
    if args.layout == "grid" and any(kind not in {"detail", *summaries} for kind in g["roles"][1:]):
        raise ValueError("Mixed row roles. Inspect row_roles and choose a layout explicitly.")
    if args.layout == "sections" and any(k in ("subtotal", "grand_total") for k in g["roles"]):
        raise ValueError("Section totals require review before aggregation.")
    schema = read_schema(key, args)
    if args.layout == "grid":
        grid = doc.matrices[page, num]
        count = len(grid) - 1
        data: dict[str, list[Any]] = {
            "_page": [page] * count,
            "_table": [num] * count,
            "_row": list(range(2, count + 2)),
        }
        for i, name in enumerate(schema.names[3:]):
            data[name] = infer(name, [r[i] for r in grid[1:]])[1]
        table = pa.Table.from_pydict(data, schema=schema)
        roles = g["roles"][1:]
        if summaries.intersection(roles):
            _check_totals(table.append_column("_row_type", pa.array(roles)), row)
            table = table.filter(pa.array([kind == "detail" for kind in roles]))
            if not len(table):
                raise ValueError("No detail rows after excluding summaries.")
    else:
        table = prepared(key, args)
        if args.layout == "report" and any(k in ("subtotal", "grand_total") for k in g["roles"]):
            _check_totals(prepared(key, replace(args, include_totals=True)), row)
        if args.layout == "pivot":
            margins = prepared(key, replace(args, include_totals=True))
            if len(margins) > len(table):
                row["checked_columns"] = "value"
                row["total_status"] = "incomplete"
                checks = prepared(key, replace(args, include_totals=True, sum_columns="value", validation="review"))
                _statuses(checks, row)
    row["detail_rows"] = len(table)
    return table


def _review(row: dict[str, Any], reason: str) -> None:
    row.update(table_name=None, confidence="low", status="review", reason=reason)


@lru_cache(maxsize=2)
def inventory(key: bytes) -> Inventory:
    """Withhold an entire name if any member is missing, ambiguous or incompatible."""
    sources = members(key)
    rows: Rows = []
    groups: dict[str, list[tuple[dict[str, Any], pa.Table]]] = defaultdict(list)
    size = 0
    for item, _ in sources:
        path, digest, *_ = json.loads(item)
        filename = Path(path).name
        try:
            grids = document(item).rows["tables"]
        except (ValueError, OSError) as exc:
            raise ValueError(f"Cannot read {filename}: {exc}") from exc
        if len(rows) + len(grids) > MAX_GRIDS:
            raise ValueError("Too many grids for a named inventory. Split the folder.")
        counts = Counter(caption_name(t["label"]) for t in grids)
        for g in grids:
            name = caption_name(g["label"])
            row = {k: g[k] for k in ("page", "table_no", "label", "label_source", "viewer_url")}
            row.update(
                filename=filename,
                _sha256=digest,
                candidate=name,
                layout=g["suggested_layout"],
                total_status="unchecked",
                reason=g["layout_reason"],
            )
            rows.append(row)
            if not name:
                _review(row, "No usable caption. Read by page and table number.")
                continue
            if counts[name] != 1:
                _review(row, "Caption is not unique in this PDF. Select a physical table.")
                continue
            try:
                table = _read(item, g, row)
            except ValueError as exc:
                _review(row, str(exc))
                continue
            size += table.nbytes + sum(len((s or "").encode()) * len(table) for s in (filename, g["viewer_url"]))
            if size > MAX_RESULT_BYTES:
                raise ValueError("Named tables exceed 64 MiB. Use individual read_table queries.")
            row.update(
                table_name=name,
                status="ready",
                confidence="medium" if g["label_source"] == "nearby_heading" or g["grid_source"] == "ocr" else "high",
            )
            context = g["context"]
            row["_units"] = (
                currencies(context),
                {n for word, n in SCALES.items() if re.search(rf"\b{word}s?\b", context, re.I)},
            )
            row["_caption"] = _NUMBER.sub("", " ".join(g["label"].casefold().split()))
            groups[name].append((row, table))
    tables: dict[str, pa.Table] = {}
    for name, parts in groups.items():
        first, base = parts[0]
        reason = ""
        if len(parts) != len(sources):
            reason = f"Validated in {len(parts)} of {len(sources)} files. Inspect documents and table_index."
        elif any(row["_units"] != first["_units"] or row["_caption"] != first["_caption"] for row, _ in parts):
            reason = "Caption, currency or scale evidence differs across files. Inspect individual reports."
        elif any(row["layout"] != first["layout"] or table.schema != base.schema for row, table in parts):
            reason = "Column names, types or layout differ across files. Inspect each PDF separately."
        if reason:
            for row, _ in parts:
                _review(row, reason)
            continue
        pieces = []
        for row, table in parts:
            # Printed headings are normalized without leading underscores.
            if "filename" in table.column_names:
                table = table.rename_columns(
                    ["_printed_filename" if col == "filename" else col for col in table.column_names]
                )
            for field, value in zip(_LINEAGE, (row["filename"], row["viewer_url"]), strict=True):
                table = table.append_column(field, pa.repeat(pa.scalar(value, type=field.type), len(table)))
            pieces.append(table)
        tables[name] = pa.concat_tables(pieces)
    return Inventory(pa.Table.from_pylist(rows, schema=pa.schema(INDEX)), tables)
