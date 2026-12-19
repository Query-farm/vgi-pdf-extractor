"""Validate the automatic SQL catalog without requiring a model or the network."""

from pathlib import Path

import pdfplumber
import pytest
from reportlab.pdfgen.canvas import Canvas
from vgi.arguments import AnyArrowValue

from pdf_catalog_worker import catalog_tables as catalog
from pdf_catalog_worker.catalog_tables import caption_name, documents, folder_snapshot, inventory
from pdf_catalog_worker.document import SAMPLE, Options, document, ruled_grids, snapshot
from pdf_catalog_worker.read_table import ReadArgs, automatic, read_schema
from pdf_catalog_worker.worker import PdfCatalog


def write_pdf(
    path: Path,
    title: str = "Table 6A. Wages",
    heading: str = "Amount",
    total: str = "50",
    pages: int = 1,
    scale: str = "",
    first_heading: str = "Division",
) -> Path:
    pdf = Canvas(str(path), invariant=1)
    for _ in range(pages):
        pdf.drawString(70, 740, title)
        if scale:
            pdf.drawString(70, 722, scale)
        pdf.grid([60, 200, 320], [710, 680, 650, 620, 590])
        for j, (label, amount) in enumerate(
            [(first_heading, heading), ("West", "30"), ("East", "20"), ("Total", total)]
        ):
            pdf.drawString(70, 690 - 30 * j, label)
            pdf.drawString(215, 690 - 30 * j, amount)
        pdf.showPage()
    pdf.save()
    return path


def test_caption_and_summary(tmp_path: Path) -> None:
    assert caption_name("Table 2.1: Wages by industry") == "wages_by_industry"
    assert caption_name("Table 23") is None
    assert caption_name("Table 6A. 'Test'; DROP TABLE y") == "test_drop_table_y"
    assert caption_name("1st Quarter") == "t_1st_quarter"
    key = snapshot(write_pdf(tmp_path / "a.pdf"))
    result = inventory(key)
    row = result.index.to_pylist()[0]
    assert (row["status"], row["confidence"], row["checked_columns"], row["total_status"]) == (
        "ready",
        "high",
        "amount",
        "matched",
    )
    data = result.tables["wages"]
    assert data["amount"].to_pylist() == [30, 20]
    assert data["_row"].to_pylist() == [2, 3]
    assert data["_table_url"][0].as_py() == row["viewer_url"]
    assert document(key).matrices[1, 1][-1] == ["Total", "50"]


def test_filename_preserves_printed_heading(tmp_path: Path) -> None:
    key = snapshot(write_pdf(tmp_path / "wages.pdf", first_heading="Filename"))
    result = inventory(key)
    data = result.tables["wages"]
    assert data["_printed_filename"].to_pylist() == ["West", "East"]
    assert data["filename"].to_pylist() == ["wages.pdf", "wages.pdf"]
    assert result.index["filename"].to_pylist() == documents(key)["filename"].to_pylist() == ["wages.pdf"]


def test_mismatch_rejected(tmp_path: Path) -> None:
    result = inventory(snapshot(write_pdf(tmp_path / "a.pdf", total="60")))
    row = result.index.to_pylist()[0]
    assert not result.tables and row["table_name"] is None
    assert row["total_status"] == "mismatch" and row["status"] == "review"
    assert row["candidate"] == "wages" and row["viewer_url"]


def test_duplicate_captions_and_missing_names(tmp_path: Path) -> None:
    result = inventory(snapshot(write_pdf(tmp_path / "a.pdf", pages=2)))
    assert not result.tables and all("not unique" in row["reason"] for row in result.index.to_pylist())
    assert not inventory(snapshot(write_pdf(tmp_path / "a.pdf", title=""))).tables


def test_folder_is_a_snapshot(tmp_path: Path) -> None:
    write_pdf(tmp_path / "b.PDF", title="Table 3. Wages")
    write_pdf(tmp_path / "a.pdf")
    (tmp_path / "ignore.txt").write_text("")
    (tmp_path / ".hidden.pdf").write_text("")
    (tmp_path / "nested").mkdir()
    key = folder_snapshot(tmp_path, Options())
    write_pdf(tmp_path / "c.pdf", total="75")
    assert documents(key)["filename"].to_pylist() == ["a.pdf", "b.PDF"]
    data = inventory(key).tables["wages"]
    assert data["filename"].to_pylist() == ["a.pdf", "a.pdf", "b.PDF", "b.PDF"]
    assert data["amount"].to_pylist() == [30, 20, 30, 20]
    assert not inventory(folder_snapshot(tmp_path, Options())).tables


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"heading": "Units"}, "Column names"),
        ({"title": "Table 7. Pensions"}, "1 of 2"),
        ({"scale": "In millions"}, "scale"),
    ],
)
def test_no_partial_unions(tmp_path: Path, change: dict[str, str], reason: str) -> None:
    write_pdf(tmp_path / "a.pdf")
    write_pdf(tmp_path / "b.pdf", **change)  # type: ignore[arg-type]
    result = inventory(folder_snapshot(tmp_path, Options()))
    assert not result.tables
    assert all(reason in row["reason"] and row["status"] == "review" for row in result.index.to_pylist())


def test_directory_limits_and_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="local stdio"):
        PdfCatalog().catalog_attach(name=str(tmp_path), options={}, data_version_spec=None, implementation_version=None)
    with pytest.raises(ValueError, match="no visible"):
        folder_snapshot(tmp_path, Options())
    with pytest.raises(ValueError, match="native"):
        folder_snapshot(tmp_path, Options(ocr="auto"))
    (tmp_path / "broken.pdf").write_text("bad")
    with pytest.raises(ValueError, match=r"broken\.pdf"):
        folder_snapshot(tmp_path, Options())
    (tmp_path / "broken.pdf").unlink()
    (tmp_path / "link.pdf").symlink_to(SAMPLE)
    with pytest.raises(ValueError, match="regular files"):
        folder_snapshot(tmp_path, Options())
    (tmp_path / "link.pdf").unlink()
    write_pdf(tmp_path / "a.pdf")
    monkeypatch.setattr(catalog, "MAX_FILES", 0)
    with pytest.raises(ValueError, match="exceeds"):
        folder_snapshot(tmp_path, Options())


def test_pivot_and_review() -> None:
    key = snapshot(Path("examples/pivot.pdf"))
    args = ReadArgs(
        page=1,
        table_no=AnyArrowValue(1, 1, "table_no"),
        strategy="lines",
        header_row=1,
        last_row=0,
        layout="auto",
        all_varchar=False,
    )
    resolved = automatic(key, args)
    assert (resolved.layout, resolved.header_row) == ("pivot", 2)
    assert read_schema(key, args) == read_schema(key, resolved)
    result = inventory(key)
    assert result.index["total_status"][0].as_py() == "matched"
    assert len(result.tables["quarterly_shipments"]) == 16


@pytest.mark.parametrize("path", [SAMPLE, Path("examples/annual.pdf"), Path("examples/pivot.pdf")])
def test_indexed_grids_preserve_reading_order(path: Path) -> None:
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            assert [matrix for _, matrix, _ in ruled_grids(page)] == [t.extract() for t in page.find_tables()]
