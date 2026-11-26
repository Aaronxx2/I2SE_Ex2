# Statement of Work (SoW) — Web-Based Teaching Tool (Ex2)

**Project:** Web-Based Teaching Assistant Tool (Ex2, Intro2SE)  
**Client:** Course Lecturer (Physical Classroom Lectures)  
**Author:** `[Student Name]` (Solo)  
**Target Delivery:** 25/11/2026  

---

## 1. Goal

Design, verify, and demonstrate a **KISS (Keep It Simple, Stupid)**, mobile-friendly, and LLM-ready web application for physical university classes. The system solves five recurring friction points: fast attendance with photo headcount verification, live/offline student comments, one-click classroom polls, lecturer-oriented lecture video/transcript coaching, and batch GitHub homework comparative reviews.

---

## 2. Deliverables

1. **GitHub Repository & `README.md`** — Problem statement, scope, setup/run guide, and deliverable links.
2. **Technical Tools Report** ([TOOLS_REPORT.md](TOOLS_REPORT.md)) — Real-life tests and measurements on the course's datasets (classroom photos, lecture transcript vs. Zoom summary, Ex1 GitHub repositories).
3. **Statement of Work** ([SOW.md](SOW.md)) — This document.
4. **Software Requirements Specification** ([SRS.md](SRS.md)) — Functional, non-functional, data model, and API contracts.
5. **Main Use Cases / Client Stories** ([USE_CASES.md](USE_CASES.md)) — Happy paths and edge cases for all actors.
6. **System Architecture & UML Diagrams** ([ARCHITECTURE.md](ARCHITECTURE.md)) — Component diagram, low-level class diagram, and sequence diagrams.
7. **Testing Strategy & Results** ([TESTING.md](TESTING.md)) — Class-by-class unit, integration, concurrency, and accuracy tests.
8. **Working Demo Web Application** (`src/`, `public/`, `Dockerfile`, `render.yaml`) — Deployed/runnable end-to-end demo.
9. **In-Class / Video Demo Script** ([DEMO_SCRIPT.md](DEMO_SCRIPT.md)) — 8-minute live demo + 60-second video walkthrough.
10. **Conclusion** ([CONCLUSION.md](CONCLUSION.md)) — Measured results, compromises, and design reflections.

---

## 3. Scope Boundaries

### In Scope
- **Browser-first mobile web app** for students (zero installation, email-based identity remembered across sessions).
- **Lecturer web dashboard** for session control, QR projection, photo verification & Challenge resolution, polls, comment moderation, lecture coaching, and batch homework grading support.
- **CSV / Google Sheets roster import** matching Moodle's export format (`שם פרטי, שם משפחה, דוא"ל, קבוצות`, no national ID numbers).
- **Online & offline spreadsheet output** (live Google Apps Script webhook + downloadable UTF-8 BOM `.csv` and native `.xlsx`).
- **Privacy-preserving photo headcounting**: bounding-box person counts only — no facial recognition, no biometric vectors, and automatic deletion of the classroom photo when the session closes.

### Explicitly Out of Scope
- Integration with **Moodle API**, **Zoom live attendees**, or **מידע אישי (Ariel Personal Info portal)**.
- **Facial recognition / biometric databases** (explicitly rejected for privacy, regulatory risk, and back-row resolution limits).
- **Native iOS / Android apps** (zero-install browser URL is strictly simpler).
- **Automating the ~3% extreme edge cases** (e.g., remote students, students hiding behind columns, or persistent multi-claim disputes — handed to the lecturer via *human-in-the-loop* buttons).
- **Automated official grading** (LLM reviews are structured feedback and class comparisons, not final grades).

---

## 4. Approach

1. **Design First, Happy Case First:** Finalize requirements, use cases, and component interfaces before coding. Solve the 95% Happy Case cleanly, then add a lightweight *Challenge* fallback for discrepancies.
2. **Compose Existing Tools ("Find & Compose"):** Reuse OpenCV `QRCodeEncoder`, SQLite WAL, Gemini Vision/Text (`gemini-3-flash-preview`), Torchvision detectors, Google Sheets CSV export & Apps Script webhooks, and GitHub raw endpoints instead of reinventing infrastructure.
3. **Human-in-the-Loop:** Whenever automated detection or roster matching is uncertain (unlisted email, headcount mismatch, box collision), surface a 1-click decision to the lecturer rather than building brittle heuristics.

---

## 5. Acceptance Criteria ("Done When")

- A student scans the rotating QR (or enters the 4-digit code), signs in once by email, and marks attendance in under 10 seconds.
- 60 concurrent student check-ins succeed with zero dropped records or SQLite lock errors.
- Uploading a classroom photo detects visible students, flags discrepancies above tolerance, and lets students claim boxes in Challenge mode with collision detection.
- Attendance and comments export cleanly to Excel-ready CSV (UTF-8 BOM) and two-sheet XLSX, plus live Google Sheets webhook sync.
- Comments support offline queuing and a lecturer `Live Feed ON/OFF` toggle; polls open/close with live SSE updates.
- Lecture Coach produces a concise, timestamped coaching report on Boaz's 93-minute Zoom transcript.
- Homework Batch inspects Boaz's Ex1 GitHub CSV (handling `.git`, `/tree/`, `/blob/` URLs), flags private/missing-README repos, and generates per-student comparative reviews.

---

## 6. Risk Register

| Risk | Impact | Mitigation |
|---|---|---|
| Poor classroom Wi-Fi / student on mobile data | Check-in stalls | Permanent public HTTPS deployment (`render.yaml` / `Dockerfile`), lightweight pages (<25 KB), 4-digit fallback code, offline comment queue in `localStorage`. |
| Ephemeral tunnel URLs wipe `localStorage` | Students must re-enter email every week | Deploy on a fixed URL (`PUBLIC_URL` / Render) instead of ephemeral random tunnel URLs. |
| QR link forwarded via WhatsApp to absent students | False attendance | QR token + 4-digit code rotate every 20s; 1-device-1-student guard (`409 Conflict`); photo headcount + Challenge cross-check. |
| External LLM / API rate limit or missing key | Feature 1/4/5 stalls during demo | Every AI feature has a deterministic local fallback (`Torchvision` / `OpenCV`, local lecture delivery metrics, local GitHub checks + median comparison). |
| Classroom photo privacy concerns | Student resistance / regulatory risk | No facial recognition; bounding boxes only; photo URL locked to active Challenge; image file deleted immediately upon `Close session`. |
