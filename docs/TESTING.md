# Testing Strategy & Verification Results — Web-Based Teaching Tool (Ex2)

The testing suite mirrors the modular architecture in [ARCHITECTURE.md](ARCHITECTURE.md), verifying every domain class in isolation, end-to-end HTTP workflows, classroom concurrency under load, and accuracy against the real course datasets.

---

## 1. Class-to-Test Traceability Matrix

| Architecture Component / Class | Source Module | Test Module | Verified Behaviors & Edge Cases |
|---|---|---|---|
| `RosterService` | `src/services/roster_service.py` | [test_roster_service.py](../tests/test_roster_service.py) | UTF-8 BOM Hebrew Moodle CSV (`שם פרטי, שם משפחה, דוא"ל, קבוצות`), multi-domain email normalization, empty-roster vs. unlisted `pending` detection, invalid email rejection, Google Sheet CSV URL rewrite, autocomplete search. |
| `QRTokenService` | `src/services/qr_service.py` | [test_qr_service.py](../tests/test_qr_service.py) | 20s window rotation, 4-digit fallback code, previous-window grace, expiry after 2 windows, 3-minute per-device scan ticket TTL & single-use consumption, pure-OpenCV SVG `<path>` QR generation. |
| `HeadcountService` & Providers | `src/services/headcount_service.py` | [test_headcount_service.py](../tests/test_headcount_service.py) | Pillow EXIF orientation transpose (`Orientation=6`), Gemini `[ymin,xmin,ymax,xmax]` and `[{"box_2d":...}]` normalization, degenerate zero-area box filtering, empirical `auto` selection (`torchvision` when installed, `gemini` fallback, clear error when neither is available). |
| `AttendanceService` | `src/services/attendance_service.py` | [test_attendance_service.py](../tests/test_attendance_service.py) | Happy-path check-in, duplicate idempotency, `409 Conflict` anti-proxy device guard, unlisted `pending` -> lecturer 1-click approval, photo discrepancy threshold -> `needs_challenge`, Challenge box claim + pigeonhole collision -> manual resolution, session close deleting temporary photo from disk. |
| `SpreadsheetExporter` | `src/services/spreadsheet_exporter.py` | [test_spreadsheet_exporter.py](../tests/test_spreadsheet_exporter.py) | Single-table UTF-8 BOM Hebrew CSV export, formatted pure-stdlib OpenXML 3-sheet `.xlsx` (`Summary`, `Attendance`, `Comments`, auto column widths, AutoFilter, XML escaping), native `.xlsx` upload decoding, graceful failure on unreachable Google Sheets webhook. |
| `EngagementService` | `src/services/engagement_service.py` | [test_engagement_service.py](../tests/test_engagement_service.py) | `Live Feed ON/OFF` persistence, anonymous comments, idempotent upvotes, hide/answered moderation, KISS poll single-vote enforcement (`409` duplicate), class participation % calculation (present vs. roster basis), poll closing. |
| `LectureCoachService` | `src/services/lecture_coach_service.py` | [test_lecture_coach_service.py](../tests/test_lecture_coach_service.py) | Zoom JSON (`result.dataList`) parsing, `.vtt` timestamp stripping, WPM/filler/ASR noise delivery metrics, Gemini coaching JSON parsing, deterministic local extractive fallback when offline. |
| `HomeworkBatchService` | `src/services/homework_batch_service.py` | [test_homework_batch_service.py](../tests/test_homework_batch_service.py) | Parsing Boaz's multi-line Ex1 CSV, normalizing whitespace / `.git` / `/tree/main` / `/blob/main/START_HERE.md` URLs, Green/Yellow/Red card logic, anonymized class profile median, comparative review generation & CSV report export. |
| `SQLiteStore`, `EventBus`, `src/app.py` | `src/storage/sqlite_store.py`, `src/events.py`, `src/app.py` | [test_api_integration.py](../tests/test_api_integration.py) | Full HTTP end-to-end flow (`/` student, `/teacher` auth `401` guard, roster, QR, ticket, attend, photo, Challenge, poll, comment, CSV/XLSX download, photo deletion on close) + **60-student concurrent check-in load test** (16 parallel worker threads against SQLite WAL). |

---

## 2. Running the Test Suite

```bash
python -m pytest -v
```

- **Isolation:** Every test uses an isolated `tmp_path` SQLite database and `FakeLLMProvider` (zero external network or API cost during CI/unit runs).
- **Concurrency Load Test:** `test_concurrent_60_student_checkins` launches 60 simultaneous check-in requests across 16 concurrent threads, verifying `60/60` HTTP `200` responses and `60` persisted attendance rows with zero `database is locked` errors.

---

## 3. Real-Dataset Validation (`scripts/run_benchmarks.py`)

Beyond mocked unit tests, the complete pipeline is verified against real course artifacts stored locally (gitignored in `data/benchmarks/`):
1. **5 Real Classroom Photographs:** Evaluates real bounding-box counts and inference speed across `Torchvision Faster R-CNN v2` and `Gemini 3 Flash Vision`.
2. **93-Minute Lecture Transcript (`transcript (1).json`):** Verifies zero crashes on 11,409 Hebrew/English words and measures timeline + action-item extraction against the Zoom Auto-Summary baseline.
3. **54-Repo Ex1 Google Sheet:** Verifies URL normalization and live GitHub/Gemini comparative batch processing across 8 sampled repositories.

Full measured outputs are documented in [TOOLS_REPORT.md](TOOLS_REPORT.md).
