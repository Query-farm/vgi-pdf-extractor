"""Regression checks for attachment, physical page reads and cross-process reuse."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from pdfplumber.page import Page
from reportlab.pdfgen.canvas import Canvas
from vgi.arguments import AnyArrowValue
from vgi.catalog import AttachOpaqueData, SchemaObjectType

from pdf_catalog_worker import document as pdf
from pdf_catalog_worker.read_table import SelectorArgs, read_schema, selected
from pdf_catalog_worker.structured import DataArgs, typed_rows
from pdf_catalog_worker.worker import LocalPdfCatalog


def report(tmp_path: Path, label: str = "Local only") -> Path:
    path = tmp_path / "weekly.pdf"
    canvas = Canvas(str(path), invariant=1)
    for page in range(1, 5):
        canvas.drawString(80, 729, "Table 6A. Operations")
        canvas.grid([80, 250, 400], [710, 670, 630])
        for x, y, field in [(90, 680, "Name"), (270, 680, "Qty"), (90, 640, label), (270, 640, str(page))]:
            canvas.drawString(x, y, field)
        canvas.showPage()
    canvas.save()
    return path


def attach(catalog: LocalPdfCatalog, path: Path) -> AttachOpaqueData:
    result = catalog.catalog_attach(name=str(path), options={}, data_version_spec=None, implementation_version=None)
    assert result.attach_opaque_data and not result.supports_catalog_contents
    return result.attach_opaque_data


@pytest.fixture
def decoded(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    monkeypatch.delenv("PDF_EXTRACTOR_CACHE_DIR", raising=False)
    pages: list[int] = []
    original = Page.parse_objects

    def observe(sheet: Page) -> Any:
        pages.append(sheet.page_number)
        return original(sheet)

    monkeypatch.setattr(Page, "parse_objects", observe)
    return pages


def test_lazy_attach_and_page_lookup(tmp_path: Path, decoded: list[int]) -> None:
    catalog = LocalPdfCatalog()
    key = attach(catalog, report(tmp_path))
    schemas = catalog.schemas(attach_opaque_data=key, transaction_opaque_data=None)
    assert ["extracted"] in [s.path for s in schemas]
    assert not decoded
    for selector, page in [("Table 6A", 3), ("/document/page[3]/table[1]", 0)]:
        args = SelectorArgs(
            selector=selector, page=page, header_row=1, last_row=0, all_varchar=False, validation="strict"
        ).resolve(key)
        assert selected(key, args)[1] == ["Local only", "3"]
        assert read_schema(key, args).names[-2:] == ["name", "qty"]
    typed = DataArgs(
        request="Table 6A",
        page=3,
        columns=AnyArrowValue({"qty": "INTEGER"}, 1, "columns"),
        method="native",
        validation="strict",
    )
    assert typed_rows(key, typed)[0]["qty"] == 3
    assert decoded == [3]
    for name, found in [("page_003_table_01", True), ("PAGE_003_TABLE_02", False), ("page_999_table_01", False)]:
        table = catalog.table_get(
            attach_opaque_data=key, transaction_opaque_data=None, schema_path=["extracted"], name=name
        )
        assert (table is not None) == found
    assert decoded == [3]
    assert catalog.table_get(
        attach_opaque_data=key, transaction_opaque_data=None, schema_path=["main"], name="page_3_table_1"
    )
    assert decoded == [3]
    tables = catalog.schema_contents(
        attach_opaque_data=key, transaction_opaque_data=None, path=["extracted"], type=SchemaObjectType.TABLE
    )
    assert [t.name for t in tables] == [f"page_{i:03d}_table_01" for i in range(1, 5)]
    assert pdf.table_document(key, 1) is pdf.document(key)
    assert decoded == [3, 1, 2, 3, 4]
    with pytest.raises(ValueError, match="Ambiguous"):
        SelectorArgs(
            selector="Table 6A", page=0, header_row=1, last_row=0, all_varchar=False, validation="strict"
        ).resolve(key)


def test_change_before_first_read(tmp_path: Path, decoded: list[int]) -> None:
    catalog = LocalPdfCatalog()
    path = report(tmp_path)
    key = attach(catalog, path)
    report(tmp_path, "Replacement")
    with pytest.raises(ValueError, match="changed"):
        pdf.table_document(key, 2)
    with pytest.raises(ValueError, match="changed"):
        pdf.document(key)
    assert not decoded
    assert pdf.table_document(attach(catalog, path), 2).matrices[2, 1][1][0] == "Replacement"


def test_early_limits(tmp_path: Path, decoded: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf, "MAX_PAGES", 3)
    with pytest.raises(ValueError, match="Too many pages"):
        attach(LocalPdfCatalog(), report(tmp_path))
    assert not decoded


@pytest.mark.parametrize("name", ["annual", "directory", "invoices", "pivot"])
def test_cached_types_and_evidence(
    tmp_path: Path, decoded: list[int], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    path = tmp_path / "sample.pdf"
    path.write_bytes(Path(f"examples/{name}.pdf").read_bytes())
    key = pdf.snapshot(path)
    monkeypatch.setenv("PDF_EXTRACTOR_CACHE_DIR", str(tmp_path))
    first = pdf.document(key)
    assert decoded
    pdf.document.cache_clear()
    decoded.clear()
    assert pdf.document(key) == first
    assert not decoded


def test_encrypted_disk_cache_and_invalidation(
    tmp_path: Path, decoded: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = report(tmp_path)
    key = pdf.snapshot(path)
    store = tmp_path / "native-v1" / "results.sqlite3"
    pdf.document(key)
    assert not store.exists()
    monkeypatch.setenv("PDF_EXTRACTOR_CACHE_DIR", str(tmp_path))
    pdf.document.cache_clear()
    original = pdf.document(key)
    assert b"Local only" not in store.read_bytes()
    assert b"weekly.pdf" not in store.read_bytes()
    pdf.document.cache_clear()
    decoded.clear()
    assert pdf.document(key) == original
    assert not decoded
    url = "https://example.org/week.pdf"
    published = pdf.document(pdf.snapshot(path, pdf.Options(source_url=url)))
    assert published.rows["tables"][0]["viewer_url"].startswith(url)
    assert decoded == [1, 2, 3, 4]
    decoded.clear()
    with closing(sqlite3.connect(store)) as db, db:
        db.execute("UPDATE encrypted SET answer=zeroblob(50)")
    pdf.document.cache_clear()
    assert pdf.document(key) == original
    assert decoded == [1, 2, 3, 4]
    report(tmp_path, "Updated")
    assert pdf.document(pdf.snapshot(path)).matrices[1, 1][1][0] == "Updated"
