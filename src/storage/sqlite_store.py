"""SQLite persistence layer using WAL mode for concurrent classroom check-ins."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from src.models import (
    AttendanceRecord,
    AttendanceSession,
    BatchHomeworkJob,
    Comment,
    LectureReport,
    PhotoEvaluation,
    Poll,
    RepoCheckResult,
    Student,
)


class SQLiteStore:
    """Thread-safe SQLite repository with WAL concurrency support."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._init_schema()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                email TEXT PRIMARY KEY,
                first_name TEXT NOT NULL DEFAULT '',
                last_name TEXT NOT NULL DEFAULT '',
                full_name TEXT NOT NULL DEFAULT '',
                group_name TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL DEFAULT '',
                opened_at TEXT NOT NULL,
                closed_at TEXT,
                is_open INTEGER NOT NULL DEFAULT 1,
                challenge_active INTEGER NOT NULL DEFAULT 0,
                photo_eval_json TEXT
            );

            CREATE TABLE IF NOT EXISTS attendance (
                session_id INTEGER NOT NULL,
                email TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'present',
                source TEXT NOT NULL DEFAULT 'qr',
                device_id TEXT NOT NULL DEFAULT '',
                checked_in_at TEXT NOT NULL,
                claimed_box_id INTEGER,
                verified TEXT NOT NULL DEFAULT 'auto',
                PRIMARY KEY (session_id, email),
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS comments (
                id TEXT PRIMARY KEY,
                session_id INTEGER,
                email TEXT NOT NULL,
                author_name TEXT NOT NULL,
                text TEXT NOT NULL,
                anonymous INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                answered INTEGER NOT NULL DEFAULT 0,
                hidden INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS comment_upvotes (
                comment_id TEXT NOT NULL,
                email TEXT NOT NULL,
                PRIMARY KEY (comment_id, email),
                FOREIGN KEY (comment_id) REFERENCES comments(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS polls (
                id TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                options_json TEXT NOT NULL,
                is_open INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS poll_votes (
                poll_id TEXT NOT NULL,
                email TEXT NOT NULL,
                option_index INTEGER NOT NULL,
                PRIMARY KEY (poll_id, email),
                FOREIGN KEY (poll_id) REFERENCES polls(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS lecture_reports (
                id TEXT PRIMARY KEY,
                source_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                data_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS homework_jobs (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                data_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    # ---------- settings ----------
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    # ---------- students ----------
    def upsert_students(self, students: list[Student], replace: bool = True) -> int:
        with self._lock:
            if replace:
                self._conn.execute("DELETE FROM students")
            self._conn.executemany(
                """
                INSERT INTO students (email, first_name, last_name, full_name, group_name)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    first_name = excluded.first_name,
                    last_name = excluded.last_name,
                    full_name = excluded.full_name,
                    group_name = excluded.group_name
                """,
                [(s.email, s.first_name, s.last_name, s.full_name, s.group_name) for s in students],
            )
            self._conn.commit()
            return len(students)

    def count_students(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM students").fetchone()
            return int(row["cnt"])

    def list_students(self) -> list[Student]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT email, first_name, last_name, full_name, group_name FROM students ORDER BY full_name, email"
            ).fetchall()
            return [Student(**dict(r)) for r in rows]

    def find_student_by_email(self, email: str) -> Student | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT email, first_name, last_name, full_name, group_name FROM students WHERE email = ?",
                (email.strip().lower(),),
            ).fetchone()
            return Student(**dict(row)) if row else None

    def search_students(self, query: str, limit: int = 8) -> list[Student]:
        q = f"%{query.strip().lower()}%"
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT email, first_name, last_name, full_name, group_name
                FROM students
                WHERE lower(email) LIKE ? OR lower(full_name) LIKE ?
                ORDER BY full_name, email
                LIMIT ?
                """,
                (q, q, limit),
            ).fetchall()
            return [Student(**dict(r)) for r in rows]

    # ---------- sessions & attendance ----------
    def _row_to_session(self, row: sqlite3.Row) -> AttendanceSession:
        photo_eval = None
        if row["photo_eval_json"]:
            photo_eval = PhotoEvaluation.model_validate_json(row["photo_eval_json"])
        att_rows = self._conn.execute(
            """
            SELECT session_id, email, name, status, source, device_id, checked_in_at, claimed_box_id, verified
            FROM attendance
            WHERE session_id = ?
            ORDER BY checked_in_at ASC
            """,
            (row["id"],),
        ).fetchall()
        records = [AttendanceRecord(**dict(a)) for a in att_rows]
        return AttendanceSession(
            id=row["id"],
            title=row["title"],
            opened_at=row["opened_at"],
            closed_at=row["closed_at"],
            is_open=bool(row["is_open"]),
            challenge_active=bool(row["challenge_active"]),
            photo_eval=photo_eval,
            attendance=records,
        )

    def create_session(self, title: str, opened_at: str) -> AttendanceSession:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions (title, opened_at, is_open, challenge_active) VALUES (?, ?, 1, 0)",
                (title, opened_at),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_session(row)

    def get_active_session(self) -> AttendanceSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE is_open = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return self._row_to_session(row) if row else None

    def get_session(self, session_id: int) -> AttendanceSession | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return self._row_to_session(row) if row else None

    def list_sessions(self) -> list[AttendanceSession]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM sessions ORDER BY id DESC").fetchall()
            return [self._row_to_session(r) for r in rows]

    def close_session(self, session_id: int, closed_at: str) -> AttendanceSession | None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET is_open = 0, closed_at = ?, challenge_active = 0 WHERE id = ?",
                (closed_at, session_id),
            )
            self._conn.commit()
            return self.get_session(session_id)

    def save_photo_eval(self, session_id: int, photo_eval: PhotoEvaluation | None) -> None:
        with self._lock:
            payload = photo_eval.model_dump_json() if photo_eval else None
            self._conn.execute(
                "UPDATE sessions SET photo_eval_json = ? WHERE id = ?",
                (payload, session_id),
            )
            self._conn.commit()

    def set_challenge_active(self, session_id: int, active: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET challenge_active = ? WHERE id = ?",
                (1 if active else 0, session_id),
            )
            self._conn.commit()

    def record_attendance(self, record: AttendanceRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO attendance (
                    session_id, email, name, status, source, device_id,
                    checked_in_at, claimed_box_id, verified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, email) DO UPDATE SET
                    name = excluded.name,
                    status = excluded.status,
                    source = excluded.source,
                    device_id = excluded.device_id,
                    checked_in_at = excluded.checked_in_at,
                    claimed_box_id = excluded.claimed_box_id,
                    verified = excluded.verified
                """,
                (
                    record.session_id,
                    record.email,
                    record.name,
                    record.status,
                    record.source,
                    record.device_id,
                    record.checked_in_at,
                    record.claimed_box_id,
                    record.verified,
                ),
            )
            self._conn.commit()

    def update_attendance_fields(
        self,
        session_id: int,
        email: str,
        *,
        status: str | None = None,
        claimed_box_id: int | None = ...,  # type: ignore[assignment]
        verified: str | None = None,
    ) -> None:
        with self._lock:
            clauses: list[str] = []
            params: list[object] = []
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            if claimed_box_id is not ...:
                clauses.append("claimed_box_id = ?")
                params.append(claimed_box_id)
            if verified is not None:
                clauses.append("verified = ?")
                params.append(verified)
            if not clauses:
                return
            params.extend([session_id, email])
            self._conn.execute(
                f"UPDATE attendance SET {', '.join(clauses)} WHERE session_id = ? AND email = ?",
                params,
            )
            self._conn.commit()

    def delete_attendance(self, session_id: int, email: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM attendance WHERE session_id = ? AND email = ?",
                (session_id, email.strip().lower()),
            )
            self._conn.commit()

    # ---------- comments ----------
    def add_comment(self, comment: Comment) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO comments (id, session_id, email, author_name, text, anonymous, created_at, answered, hidden)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    comment.id,
                    comment.session_id,
                    comment.email,
                    comment.author_name,
                    comment.text,
                    1 if comment.anonymous else 0,
                    comment.created_at,
                    1 if comment.answered else 0,
                    1 if comment.hidden else 0,
                ),
            )
            self._conn.commit()

    def list_comments(self, include_hidden: bool = True) -> list[Comment]:
        with self._lock:
            where = "" if include_hidden else "WHERE hidden = 0"
            rows = self._conn.execute(
                f"SELECT * FROM comments {where} ORDER BY created_at DESC"
            ).fetchall()
            comments: list[Comment] = []
            for r in rows:
                up_rows = self._conn.execute(
                    "SELECT email FROM comment_upvotes WHERE comment_id = ?", (r["id"],)
                ).fetchall()
                comments.append(
                    Comment(
                        id=r["id"],
                        session_id=r["session_id"],
                        email=r["email"],
                        author_name=r["author_name"],
                        text=r["text"],
                        anonymous=bool(r["anonymous"]),
                        created_at=r["created_at"],
                        upvotes=[u["email"] for u in up_rows],
                        answered=bool(r["answered"]),
                        hidden=bool(r["hidden"]),
                    )
                )
            return comments

    def add_comment_upvote(self, comment_id: str, email: str) -> bool:
        with self._lock:
            exists = self._conn.execute("SELECT 1 FROM comments WHERE id = ?", (comment_id,)).fetchone()
            if not exists:
                return False
            self._conn.execute(
                "INSERT OR IGNORE INTO comment_upvotes (comment_id, email) VALUES (?, ?)",
                (comment_id, email.strip().lower()),
            )
            self._conn.commit()
            return True

    def toggle_comment_flag(self, comment_id: str, field: str) -> bool:
        if field not in ("answered", "hidden"):
            raise ValueError("Invalid flag field")
        with self._lock:
            row = self._conn.execute(f"SELECT {field} FROM comments WHERE id = ?", (comment_id,)).fetchone()
            if not row:
                return False
            new_val = 0 if row[field] else 1
            self._conn.execute(f"UPDATE comments SET {field} = ? WHERE id = ?", (new_val, comment_id))
            self._conn.commit()
            return True

    # ---------- polls ----------
    def save_poll(self, poll: Poll) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO polls (id, question, options_json, is_open, created_at) VALUES (?, ?, ?, ?, ?)",
                (poll.id, poll.question, json.dumps(poll.options), 1 if poll.is_open else 0, poll.created_at),
            )
            self._conn.commit()

    def get_latest_poll(self) -> Poll | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM polls ORDER BY created_at DESC LIMIT 1").fetchone()
            if not row:
                return None
            vote_rows = self._conn.execute(
                "SELECT email, option_index FROM poll_votes WHERE poll_id = ?", (row["id"],)
            ).fetchall()
            return Poll(
                id=row["id"],
                question=row["question"],
                options=json.loads(row["options_json"]),
                votes={v["email"]: v["option_index"] for v in vote_rows},
                is_open=bool(row["is_open"]),
                created_at=row["created_at"],
            )

    def cast_poll_vote(self, poll_id: str, email: str, option_index: int) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO poll_votes (poll_id, email, option_index) VALUES (?, ?, ?)",
                (poll_id, email.strip().lower(), option_index),
            )
            self._conn.commit()

    def close_poll(self, poll_id: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE polls SET is_open = 0 WHERE id = ?", (poll_id,))
            self._conn.commit()

    # ---------- lecture reports ----------
    def save_lecture_report(self, report: LectureReport) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO lecture_reports (id, source_name, created_at, data_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json
                """,
                (report.id, report.source_name, report.created_at, report.model_dump_json()),
            )
            self._conn.commit()

    def list_lecture_reports(self, limit: int = 10) -> list[LectureReport]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data_json FROM lecture_reports ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [LectureReport.model_validate_json(r["data_json"]) for r in rows]

    # ---------- homework batch jobs ----------
    def save_homework_job(self, job: BatchHomeworkJob) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO homework_jobs (id, created_at, status, data_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET status = excluded.status, data_json = excluded.data_json
                """,
                (job.id, job.created_at, job.status, job.model_dump_json()),
            )
            self._conn.commit()

    def get_homework_job(self, job_id: str) -> BatchHomeworkJob | None:
        with self._lock:
            row = self._conn.execute("SELECT data_json FROM homework_jobs WHERE id = ?", (job_id,)).fetchone()
            return BatchHomeworkJob.model_validate_json(row["data_json"]) if row else None

    def get_latest_homework_job(self) -> BatchHomeworkJob | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data_json FROM homework_jobs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            return BatchHomeworkJob.model_validate_json(row["data_json"]) if row else None

    def find_student_homework_result(self, email: str) -> tuple[BatchHomeworkJob, RepoCheckResult] | None:
        target = email.strip().lower()
        job = self.get_latest_homework_job()
        if not job:
            return None
        for res in job.results:
            if res.email.strip().lower() == target:
                return job, res
        return None
