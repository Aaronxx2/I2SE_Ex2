"""Unit tests for SpreadsheetExporter (CSV BOM, pure-stdlib XLSX, Google Sheets webhook)."""

from __future__ import annotations

import io
import zipfile

import pytest

from src.models import AttendanceRecord, AttendanceSession, Comment
from src.services.spreadsheet_exporter import SpreadsheetExporter


def test_csv_bom_and_hebrew_preservation() -> None:
    sess = AttendanceSession(
        id=1,
        title="שעור 1",
        opened_at="2026-11-22T09:00:00Z",
        attendance=[
            AttendanceRecord(session_id=1, email="d@example.com", name="דנה לוי", status="present", source="qr")
        ],
    )
    comments = [Comment(id="c1", email="d@example.com", author_name="דנה לוי", text="מעולה", anonymous=False)]
    raw = SpreadsheetExporter().to_csv([sess], comments)
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    text = raw.decode("utf-8-sig")
    assert "דנה לוי" in text
    assert "מעולה" in text


def test_xlsx_generates_valid_two_sheet_workbook() -> None:
    sess = AttendanceSession(
        id=1,
        title="Lecture & <Demo>",
        opened_at="2026-11-22T09:00:00Z",
        attendance=[
            AttendanceRecord(session_id=1, email="a@b.com", name="דנה & לוי", status="present", verified="claimed", claimed_box_id=4)
        ],
    )
    comments = [Comment(id="c1", email="a@b.com", author_name="דנה", text="Slow down please", anonymous=True)]
    xlsx_bytes = SpreadsheetExporter().to_xlsx([sess], comments)

    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"} <= names
        s1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        s2 = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")
        assert "דנה &amp; לוי" in s1
        assert "Anonymous" in s2
        assert "Slow down please" in s2


@pytest.mark.anyio
async def test_push_to_google_sheets_handles_empty_or_bad_url() -> None:
    assert await SpreadsheetExporter.push_to_google_sheets("", {"a": 1}) is False
    assert await SpreadsheetExporter.push_to_google_sheets("http://127.0.0.1:1/nonexistent", {"a": 1}) is False
