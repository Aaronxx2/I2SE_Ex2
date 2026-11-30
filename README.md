# Web-Based Teaching Tool — Intro2SE (Ex2)

**Course:** Introduction to Software Engineering (OOP / OOD) — Ariel University  

---

## Problem Statement

Physical university lectures still rely on slow, scattered, and LLM-unfriendly workflows: roll-call wastes lecture time or fails on proxy check-ins, classroom feedback is hard to collect without phone distractions, Zoom's built-in lecture summaries miss pedagogical context, and reviewing dozens of student GitHub repositories manually lacks cross-class comparison.

## Solution (KISS & Design-First)

This project is a single, zero-install, mobile-first web application combining **email-based attendance with privacy-preserving photo headcount verification**, **live/offline comments**, **1-click KISS polls**, a **lecturer-oriented Lecture Coach**, and an **async Batch GitHub Homework Reviewer**.

| # | Feature | Priority | Implementation Highlights |
|---|---|---|---|
| 1 | **Attendance + Photo Check & Challenge** | **Main** | Email login (no ID numbers, Moodle CSV/XLSX/Sheets roster), 20s rotating QR + 4-digit fallback + 3-min scan ticket, 1-device anti-proxy guard, local Torchvision / Gemini Vision headcounting (+ manual fallback), **Pigeonhole Challenge** 1-tap box claiming + collision resolution, live Google Sheets webhook + BOM CSV + formatted 3-sheet `.xlsx` (`Summary`, `Attendance`, `Comments`). |
| 2 | **Comments & Suggestions** | Should | Online or `localStorage` offline queue, anonymous option, upvotes, lecturer **`Live Feed ON/OFF`** distraction toggle. |
| 3 | **On-the-Spot KISS Polls** | Should | 1-click presets (`Understood?`, `Pace?`, `Move on?`) + custom 2–4 options, hidden percentages until closed, live SSE updates. |
| 4 | **Lecturer Lecture Coach** | Could | Parses Zoom JSON / VTT / SRT / TXT or <18 MB clips; computes WPM/fillers/ASR metrics + Gemini timeline, coaching feedback, and action items. |
| 5 | **Batch GitHub Homework Review** | Could | Async batch ingestion of Google Sheets/CSV GitHub URLs (`.git`, `/tree/`, `/blob/`), Green/Yellow/Red cards, anonymized class profile, per-student comparative HTML/CSV reports. |

---

## Scope

- **In Scope:** Smartphone web app (`/`), Lecturer dashboard (`/teacher`), CSV/Google Sheets roster import, privacy-safe photo headcount (bounding boxes only; photo deleted when session closes), live & offline spreadsheet export, Lecture Coach, Batch GitHub review, automated tests, and real-dataset benchmarks.
- **Out of Scope:** Moodle API, Zoom live attendees, מידע אישי integration, facial recognition / biometric databases, native mobile apps, final official grading, and automating the ~3% extreme edge cases (resolved via *human-in-the-loop* lecturer controls).

---

## Deliverables Index (Ex2 Checklist)

| Deliverable | Location |
|---|---|
| 1. Problem & Scope | This `README.md` |
| 2. Technical Tools Report (Real-Life Benchmarks) | [docs/TOOLS_REPORT.md](docs/TOOLS_REPORT.md) |
| 3. Statement of Work (SoW) | [docs/SOW.md](docs/SOW.md) |
| 4. Software Requirements Specification (SRS) | [docs/SRS.md](docs/SRS.md) |
| 5. Main Use Cases (Client Stories) | [docs/USE_CASES.md](docs/USE_CASES.md) |
| 6. Software Components, UML Class & Sequence Diagrams | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 7. Testing Strategy & Verification | [docs/TESTING.md](docs/TESTING.md) |
| 8. Demo Guide & 60s Script | [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) |
| 9. Conclusion & Results | [docs/CONCLUSION.md](docs/CONCLUSION.md) |
| 10. Live Google Sheets Sync Script | [docs/google_apps_script.gs](docs/google_apps_script.gs) |

---

## Architecture & Code Structure

Single-process modular layered architecture (KISS — zero external broker or database server). Full UML Class and Sequence diagrams are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```mermaid
flowchart LR
    Clients["Student Phone (/) & Lecturer Dashboard (/teacher)"] <--> Web["Starlette REST + SSE (src/app.py, src/events.py)"]
    Web --> Services["Domain Services (src/services/*)<br/>Attendance · Headcount · Engagement · LectureCoach · HomeworkBatch"]
    Services --> Store["SQLiteStore WAL (src/storage/sqlite_store.py)"]
    Services -.-> External["Torchvision Local · Gemini API · GitHub Raw · Google Sheets"]
```

| Layer | Modules | Responsibilities & Design Patterns |
|---|---|---|
| **Web & Real-Time** | `src/app.py`, `src/events.py`, `src/run.py`, `src/config.py` | Thin Starlette ASGI routes, dependency-injection `AppContainer`, non-blocking SSE `EventBus` (Pub/Sub) for live updates. |
| **Domain Models** | `src/models.py` | Typed Pydantic models (`Student`, `AttendanceSession`, `PhotoEvaluation`, `Poll`, `LectureReport`, `BatchHomeworkJob`). |
| **Attendance & Vision** | `src/services/attendance_service.py`, `headcount_service.py`, `qr_service.py`, `roster_service.py` | Moodle/Sheets CSV+XLSX roster, 20s rotating QR + 3-min scan ticket, `HeadcountProvider` **Adapter** (`Torchvision` local / `Gemini` cloud / manual fallback), Pigeonhole Challenge & collision resolution. |
| **Engagement & Export** | `src/services/engagement_service.py`, `spreadsheet_exporter.py` | Offline-queued comments, `Live Feed ON/OFF` toggle, KISS polls with live class participation %, UTF-8 BOM CSV, pure-stdlib `.xlsx` reader/writer, Google Sheets webhook. |
| **AI Coaching & Batch** | `src/services/lecture_coach_service.py`, `homework_batch_service.py`, `llm_client.py` | `LLMProvider` **Adapter** (`GeminiClient` with fallback chain), Zoom JSON/VTT/media lecturer coach, async GitHub batch reviewer with Green/Yellow/Red cards and anonymized class profile. |
| **Persistence & UI** | `src/storage/sqlite_store.py`, `public/student.html`, `public/teacher.html` | Thread-safe **Repository** over SQLite WAL (`RLock` + `busy_timeout`), zero-build vanilla HTML/CSS/JS mobile & desktop clients. |
| **Tests & Benchmarks** | `tests/` (9 suites), `scripts/run_benchmarks.py`, `samples/` | Isolated unit, integration, edge-case, and 60-student concurrency load tests + reproducible real-dataset benchmark script. |

---

## Quick Start

### Option A — Run Locally (Windows / Mac / Linux)
Requires **Python 3.11+** (`pip install -r requirements.txt`; optionally `pip install -r requirements-local-ml.txt` for local offline Torchvision person detection).

```bash
# Set optional Gemini API key for AI Lecture Coach, Homework Reviews & Cloud Vision
set GEMINI_API_KEY=your_key_here   # Linux/macOS: export GEMINI_API_KEY=...

# Launch (or double-click start.bat on Windows)
python -m src.run
```

The console prints:
- **Lecturer dashboard:** `http://localhost:8000/teacher?key=<auto-generated-key>`
- **Student mobile URL:** `http://<your-LAN-IP>:8000` (for same Wi-Fi scanning; or set `PUBLIC_URL` when deployed).

### Option B — Permanent HTTPS Cloud Deploy (Recommended for Real Class Use)
Deploying with the included [Dockerfile](Dockerfile) and [render.yaml](render.yaml) provides a **permanent HTTPS URL** so students work on cellular data (4G/5G) and browsers remember their email week-to-week across lectures.

### Run Tests & Reproducible Benchmarks
```bash
pip install pytest
python -m pytest -v
python scripts/run_benchmarks.py
```
