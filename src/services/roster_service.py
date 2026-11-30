"""Course roster ingestion and email-based student resolution."""

from __future__ import annotations

import csv
import io
import re

import httpx

from src.models import Student
from src.storage.sqlite_store import SQLiteStore

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)")
GID_RE = re.compile(r"[?&#]gid=(\d+)")


class RosterService:
    """Manages Moodle/Google-Sheets class rosters and resolves student emails."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    @staticmethod
    def normalize_email(email: str) -> str:
        return email.strip().lower()

    @staticmethod
    def is_valid_email(email: str) -> bool:
        return bool(EMAIL_RE.match(email.strip()))

    @staticmethod
    def _pick_column(headers: list[str], candidates: tuple[str, ...], *, allow_substring: bool = False) -> str | None:
        lowered = {h.strip().lower(): h for h in headers}
        for c in candidates:
            if c.lower() in lowered:
                return lowered[c.lower()]
        if allow_substring:
            for h in headers:
                hl = h.strip().lower()
                for c in candidates:
                    if c.lower() in hl:
                        return h
        return None

    def parse_csv(self, csv_text: str) -> list[Student]:
        """Parse Hebrew Moodle CSVs ('שם פרטי', 'שם משפחה', 'דוא\"ל', 'קבוצות') or English CSVs."""
        cleaned = csv_text.lstrip("\ufeff").strip()
        if not cleaned:
            return []
        first_line = cleaned.splitlines()[0]
        delimiter = "\t" if "\t" in first_line and "," not in first_line else ","
        reader = csv.DictReader(io.StringIO(cleaned), delimiter=delimiter)
        if not reader.fieldnames:
            return []

        headers = [h for h in reader.fieldnames if isinstance(h, str)]
        email_col = self._pick_column(
            headers, ('דוא"ל', "דוא״ל", "אימייל", "email", "e-mail", "mail"), allow_substring=True
        )
        first_col = self._pick_column(headers, ("שם פרטי", "first_name", "first name", "firstname"))
        last_col = self._pick_column(headers, ("שם משפחה", "last_name", "last name", "lastname"))
        full_col = self._pick_column(headers, ("full_name", "full name", "name", "שם מלא", "שם"))
        group_col = self._pick_column(headers, ("קבוצות", "קבוצה", "group", "groups"))

        def _cell(row_map: dict, col: str | None) -> str:
            if not col:
                return ""
            val = row_map.get(col)
            return val.strip() if isinstance(val, str) else ""

        students: list[Student] = []
        seen: set[str] = set()
        for row in reader:
            raw_email = _cell(row, email_col)
            email = self.normalize_email(raw_email)
            if not email or not self.is_valid_email(email) or email in seen:
                continue
            seen.add(email)
            first = _cell(row, first_col)
            last = _cell(row, last_col)
            full = _cell(row, full_col)
            if not full:
                full = f"{first} {last}".strip() or email.split("@", 1)[0]
            group = _cell(row, group_col)
            students.append(
                Student(
                    email=email,
                    first_name=first,
                    last_name=last,
                    full_name=full,
                    group_name=group,
                )
            )
        return students

    def import_csv(self, csv_text: str, replace: bool = True) -> int:
        """Import students from CSV text and persist to SQLite."""
        students = self.parse_csv(csv_text)
        if not students:
            raise ValueError("No valid student rows with emails were found in the CSV.")
        return self.store.upsert_students(students, replace=replace)

    @staticmethod
    def build_google_sheet_csv_url(sheet_url: str) -> str:
        """Convert a Google Sheets share/edit URL to its direct CSV export URL."""
        m = SHEET_ID_RE.search(sheet_url.strip())
        if not m:
            raise ValueError("Invalid Google Sheets URL (expected /spreadsheets/d/<id>).")
        sheet_id = m.group(1)
        gid_match = GID_RE.search(sheet_url)
        gid_part = f"&gid={gid_match.group(1)}" if gid_match else ""
        return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv{gid_part}"

    async def import_from_google_sheet_url(self, sheet_url: str, replace: bool = True) -> int:
        """Fetch a public/shared Google Sheet as CSV and import its students."""
        export_url = self.build_google_sheet_csv_url(sheet_url)
        async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
            resp = await client.get(export_url)
            resp.raise_for_status()
            return self.import_csv(resp.content.decode("utf-8-sig"), replace=replace)

    def resolve_email(self, email: str, fallback_name: str = "") -> tuple[Student, bool]:
        """Resolve an email against the roster.

        Returns (Student, is_listed). If a roster is loaded and the email is absent,
        is_listed=False signals that the student should be marked 'pending' for
        lecturer approval rather than blocked outright.
        """
        norm = self.normalize_email(email)
        if not self.is_valid_email(norm):
            raise ValueError("Enter a valid student email address.")

        listed = self.store.find_student_by_email(norm)
        if listed:
            return listed, True

        display_name = fallback_name.strip()[:80] or norm.split("@", 1)[0]
        roster_exists = self.store.count_students() > 0
        guest = Student(email=norm, full_name=display_name)
        return guest, (not roster_exists)

    def search(self, query: str, limit: int = 8) -> list[dict[str, str]]:
        """Return matching roster entries for quick student email autocomplete."""
        q = query.strip()
        if len(q) < 2:
            return []
        return [
            {"email": s.email, "name": s.full_name, "group": s.group_name}
            for s in self.store.search_students(q, limit=limit)
        ]

    def roster_size(self) -> int:
        return self.store.count_students()
