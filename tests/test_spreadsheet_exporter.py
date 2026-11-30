"""Unit tests for SpreadsheetExporter (CSV BOM, pure-stdlib XLSX, Google Sheets webhook)."""

from __future__ import annotations

import io
import zipfile

import pytest

from src.models import AttendanceRecord, AttendanceSession, Comment, ServiceError, Student
from src.services.homework_batch_service import HomeworkBatchService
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
    assert "--- Comments ---" not in text


def test_xlsx_generates_valid_two_sheet_workbook() -> None:
    sess = AttendanceSession(
        id=1,
        title="Lecture & <Demo>",
        opened_at="2026-11-22T09:00:00Z",
        attendance=[
            AttendanceRecord(session_id=1, email="a@b.com", name="דנה & לוי", status="present", verified="claimed", claimed_box_id=4)
        ],
    )
    comments = [
        Comment(
            id="100e834d-a223-4733-88d8-eac24a36dfc4",
            email="a@b.com",
            author_name="דנה",
            text="Slow down please",
            anonymous=True,
            created_at="2026-11-22T09:11:07.089310+00:00",
        )
    ]
    roster = [
        Student(email="a@b.com", full_name="דנה & לוי", group_name="G1"),
        Student(email="absent@b.com", full_name="נועם כהן", group_name="G2"),
    ]
    xlsx_bytes = SpreadsheetExporter().to_xlsx([sess], comments, roster)

    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        names = set(zf.namelist())
        assert {
            "[Content_Types].xml",
            "xl/workbook.xml",
            "xl/worksheets/sheet1.xml",
            "xl/worksheets/sheet2.xml",
            "xl/worksheets/sheet3.xml",
        } <= names
        s1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        s2 = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")
        s3 = zf.read("xl/worksheets/sheet3.xml").decode("utf-8")
        assert "דנה &amp; לוי" in s1 and "<cols>" in s1 and "<autoFilter" in s1
        assert "Anonymous" in s2 and "Slow down please" in s2
        assert "2026-11-22 09:11:07" in s2 and "100e834d" not in s2
        assert "Present" in s3 and "Absent" in s3 and "נועם כהן" in s3


@pytest.mark.anyio
async def test_push_to_google_sheets_handles_empty_or_bad_url() -> None:
    assert await SpreadsheetExporter.push_to_google_sheets("", {"a": 1}) is False
    assert await SpreadsheetExporter.push_to_google_sheets("http://127.0.0.1:1/nonexistent", {"a": 1}) is False


def test_xlsx_upload_decoding_with_shared_strings_and_sparse_columns() -> None:
    shared_strings = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>Timestamp</t></si>"
        "<si><t>Email Address</t></si>"
        "<si><t>Link to your Ex1 repository (@ Github)\nFor example: https://github.com/org/demo.git</t></si>"
        "<si><t>Additional materials</t></si>"
        "<si><t>student-a@example.com</t></si>"
        "<si><t>https://github.com/student-a/repo-1.git</t></si>"
        "<si><t>no</t></si>"
        "</sst>"
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
        '<c r="E1" t="s"><v>2</v></c><c r="F1" t="s"><v>3</v></c></row>'
        '<row r="2"><c r="A2"><v>46000</v></c><c r="B2" t="s"><v>4</v></c>'
        '<c r="E2" t="s"><v>5</v></c><c r="F2" t="s"><v>6</v></c></row>'
        "</sheetData></worksheet>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/sharedStrings.xml", shared_strings)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)

    csv_text = SpreadsheetExporter.decode_table_upload(buf.getvalue(), "Ex1.xlsx")
    subs = HomeworkBatchService.parse_submissions_input(csv_text)
    assert len(subs) == 1
    assert subs[0]["email"] == "student-a@example.com"
    assert subs[0]["repo_url"] == "https://github.com/student-a/repo-1.git"
    assert subs[0]["extra_materials"] == "no"

    with pytest.raises(ServiceError):
        SpreadsheetExporter.decode_table_upload(b"PK\x03\x04corrupt", "broken.xlsx")
