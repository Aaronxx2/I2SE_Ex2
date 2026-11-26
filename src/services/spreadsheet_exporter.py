"""Online/offline spreadsheet export (UTF-8 BOM CSV, pure-stdlib XLSX, Google Sheets webhook)."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape

import httpx

from src.models import AttendanceSession, Comment, ServiceError

INVALID_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
CELL_COL_RE = re.compile(r"([A-Za-z]+)")


def _col_index(cell_ref: str) -> int | None:
    """Convert an Excel cell reference ('E2') to a 0-based column index (4)."""
    m = CELL_COL_RE.match(cell_ref or "")
    if not m:
        return None
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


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
    def xlsx_to_csv(raw_bytes: bytes) -> str:
        """Convert the first worksheet of an .xlsx workbook to CSV text using Python stdlib."""
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                names = set(zf.namelist())
                shared_strings: list[str] = []
                if "xl/sharedStrings.xml" in names:
                    ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in ss_root:
                        if _local_tag(si.tag) != "si":
                            continue
                        parts = [el.text or "" for el in si.iter() if _local_tag(el.tag) == "t"]
                        shared_strings.append("".join(parts))

                sheet_name = "xl/worksheets/sheet1.xml"
                if sheet_name not in names:
                    candidates = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
                    if not candidates:
                        raise ServiceError("No worksheet found inside .xlsx file.", 400)
                    sheet_name = candidates[0]

                ws_root = ET.fromstring(zf.read(sheet_name))
                rows: list[list[str]] = []
                for row_el in ws_root.iter():
                    if _local_tag(row_el.tag) != "row":
                        continue
                    row_vals: list[str] = []
                    for c_el in row_el:
                        if _local_tag(c_el.tag) != "c":
                            continue
                        c_idx = _col_index(c_el.attrib.get("r", ""))
                        if c_idx is None:
                            c_idx = len(row_vals)
                        while len(row_vals) <= c_idx:
                            row_vals.append("")
                        c_type = c_el.attrib.get("t", "")
                        val = ""
                        if c_type == "inlineStr":
                            val = "".join(el.text or "" for el in c_el.iter() if _local_tag(el.tag) == "t")
                        else:
                            v_el = next((ch for ch in c_el if _local_tag(ch.tag) == "v"), None)
                            raw_v = (v_el.text or "") if v_el is not None else ""
                            if c_type == "s" and raw_v.isdigit():
                                s_idx = int(raw_v)
                                val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else raw_v
                            else:
                                val = raw_v
                        row_vals[c_idx] = val
                    if any(cell.strip() for cell in row_vals):
                        rows.append(row_vals)
        except ServiceError:
            raise
        except Exception as exc:
            raise ServiceError("Could not read .xlsx spreadsheet. Please upload a valid .xlsx or .csv file.", 400) from exc

        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for r in rows:
            writer.writerow(r)
        return buf.getvalue()

    @classmethod
    def decode_table_upload(cls, raw_bytes: bytes, filename: str = "") -> str:
        """Decode an uploaded .csv, .txt, or .xlsx file into CSV text."""
        if raw_bytes[:2] == b"PK" or filename.lower().endswith(".xlsx"):
            return cls.xlsx_to_csv(raw_bytes)
        return raw_bytes.decode("utf-8-sig", errors="replace")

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
