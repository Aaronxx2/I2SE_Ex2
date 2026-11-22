"""Online/offline spreadsheet export (UTF-8 BOM CSV, pure-stdlib XLSX, Google Sheets webhook)."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from xml.sax.saxutils import escape

import httpx

from src.models import AttendanceSession, Comment

INVALID_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_safe(value: object) -> str:
    return escape(INVALID_XML_CHARS_RE.sub("", str(value if value is not None else "")))


def _col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letters (1 -> A, 27 -> AA)."""
    letters: list[str] = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def _build_worksheet_xml(rows: list[list[object]]) -> str:
    row_xml: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        style_attr = ' s="1"' if r_idx == 1 else ""
        cells: list[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}"{style_attr}><v>{val}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"{style_attr}><is><t>{_xml_safe(val)}</t></is></c>')
        row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData>'
        "</worksheet>"
    )


class SpreadsheetExporter:
    """Exports attendance and comments to Excel-friendly CSV, native XLSX, or Google Sheets."""

    @staticmethod
    def attendance_rows(sessions: list[AttendanceSession]) -> list[list[object]]:
        rows: list[list[object]] = [
            ["Session ID", "Session Title", "Date", "Email", "Name", "Status", "Verification", "Box ID", "Source", "Time"]
        ]
        for s in sorted(sessions, key=lambda x: x.id):
            for a in s.attendance:
                rows.append(
                    [
                        s.id,
                        s.title,
                        s.opened_at[:10],
                        a.email,
                        a.name,
                        a.status,
                        a.verified,
                        a.claimed_box_id if a.claimed_box_id is not None else "",
                        a.source,
                        a.checked_in_at[11:19] if len(a.checked_in_at) >= 19 else a.checked_in_at,
                    ]
                )
        return rows

    @staticmethod
    def comment_rows(comments: list[Comment]) -> list[list[object]]:
        rows: list[list[object]] = [["Comment ID", "Author", "Text", "Upvotes", "Answered", "Hidden", "Created At"]]
        for c in comments:
            rows.append(
                [
                    c.id,
                    "Anonymous" if c.anonymous else c.author_name,
                    c.text,
                    len(c.upvotes),
                    "yes" if c.answered else "no",
                    "yes" if c.hidden else "no",
                    c.created_at,
                ]
            )
        return rows

    def to_csv(self, sessions: list[AttendanceSession], comments: list[Comment] | None = None) -> bytes:
        """Return UTF-8 BOM CSV bytes so Hebrew names render cleanly in Excel."""
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        for row in self.attendance_rows(sessions):
            writer.writerow(row)
        if comments:
            writer.writerow([])
            writer.writerow(["--- Comments ---"])
            for row in self.comment_rows(comments):
                writer.writerow(row)
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    def to_xlsx(self, sessions: list[AttendanceSession], comments: list[Comment] | None = None) -> bytes:
        """Build a valid multi-sheet OpenXML .xlsx workbook using Python's stdlib zipfile."""
        att_xml = _build_worksheet_xml(self.attendance_rows(sessions))
        com_xml = _build_worksheet_xml(self.comment_rows(comments or []))

        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        )
        workbook = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            '<sheet name="Attendance" sheetId="1" r:id="rId1"/>'
            '<sheet name="Comments" sheetId="2" r:id="rId2"/>'
            "</sheets></workbook>"
        )
        wb_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            "</Relationships>"
        )
        styles = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
            "</cellXfs></styleSheet>"
        )

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", root_rels)
            zf.writestr("xl/workbook.xml", workbook)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
            zf.writestr("xl/styles.xml", styles)
            zf.writestr("xl/worksheets/sheet1.xml", att_xml)
            zf.writestr("xl/worksheets/sheet2.xml", com_xml)
        return out.getvalue()

    @staticmethod
    async def push_to_google_sheets(webhook_url: str, payload: dict) -> bool:
        """Fire-and-log JSON push to the lecturer's Google Apps Script Web App webhook."""
        url = webhook_url.strip()
        if not url:
            return False
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                resp = await client.post(url, json=payload)
                return 200 <= resp.status_code < 300
        except Exception:
            return False
