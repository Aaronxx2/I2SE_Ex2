# Software Requirements Specification (SRS) — Web-Based Teaching Tool (Ex2)

**Version:** 2.0 (Aligned 100% with implemented codebase)  
**Target Environment:** Standard smartphone browsers (iOS Safari / Android Chrome) & Lecturer laptop browser  

---

## 1. Actors

| Actor | Interface | Capabilities |
|---|---|---|
| **Student** | Mobile web (`/` -> `public/student.html`) | Sign in by email, check in via QR / 4-digit code, claim seat box during Challenge, vote in polls, post/upvote comments (online or offline), view own homework review. |
| **Lecturer** | Desktop web (`/teacher?key=...` -> `public/teacher.html`) | Upload Moodle/Sheets roster, open/close sessions, project rotating QR, upload classroom photo for headcount, trigger Challenge & resolve collisions, toggle live comments, launch/close KISS polls, run Lecture Coach, run Homework Batch, export CSV/XLSX/Sheets. |

---

## 2. Functional Requirements

### Feature 1 — Attendance & Photo Verification (Main Feature)
- **FR1.1 Roster Import:** The lecturer imports students via CSV (supporting Moodle Hebrew headers `שם פרטי, שם משפחה, דוא"ל, קבוצות` or English equivalents) or a Google Sheets URL. No national ID (`תעודת זהות`) is requested or stored.
- **FR1.2 Email Identity & Persistence:** Students sign in once with their email (assisted by roster autocomplete); the browser persists `cp_email` and `cp_device` in `localStorage`.
- **FR1.3 Rotating QR + Scan Grace Ticket:** When a session is open, the lecturer dashboard generates an SVG QR code and 4-digit numeric fallback code rotating every `20s`. Scanning issues a 3-minute per-device ticket (`POST /api/ticket`) so first-time typing never fails due to code expiry.
- **FR1.4 Anti-Proxy & Unlisted Handling:** Each check-in enforces one student per email per session and prevents one `deviceId` from marking a second email (`409`). Listed students are marked `present`; unlisted emails (when a roster exists) are marked `pending` for 1-click lecturer approval.
- **FR1.5 Photo Headcount:** The lecturer uploads a classroom photo. `HeadcountService` normalizes EXIF orientation, counts visible people (via local Torchvision Faster R-CNN v2 or Gemini Vision), and computes `discrepancy_abs` and `discrepancy_pct` against checked-in count. The lecturer may manually add or remove boxes.
- **FR1.6 Pigeonhole Challenge & Human-in-the-Loop:** If discrepancy exceeds tolerance (`max(2, 10%)`), the lecturer can activate **Challenge**. The boxed photo is shown to checked-in students (`GET /uploads/{filename}`), who tap their seat box (`1..N`) or `"I am not in a box"`. Single-claimed boxes become `claimed`; multi-claimed boxes become `collision` for manual lecturer resolution (`POST /api/teacher/challenge/resolve`).
- **FR1.7 Privacy Cleanup:** Closing a session (`POST /api/teacher/session/close`) deletes the temporary classroom photograph from `data/uploads/` and blocks `/uploads/...`.
- **FR1.8 Online & Offline Spreadsheets:** The lecturer can export multi-session Attendance as a clean single-table UTF-8 BOM `.csv` or a formatted 3-sheet `.xlsx` (`Summary`, `Attendance`, `Comments`), and configure a Google Apps Script webhook URL for real-time Google Sheets row insertion.

### Feature 2 — Real-Time & Offline Comments
- **FR2.1** Students submit text comments/suggestions (`<= 500` chars), optionally anonymously.
- **FR2.2** Comments written while offline are queued in `localStorage` and flushed automatically when connectivity returns (`online` event).
- **FR2.3** Students can upvote visible comments once per comment; the lecturer can mark comments `answered`, `hidden`, or toggle **`Live Feed ON/OFF`** (when OFF, submissions still save for post-class review without distracting phones during lecture).

### Feature 3 — On-the-Spot KISS Polls
- **FR3.1** The lecturer launches a poll with 1 question and 2–4 options (via 1-click quick templates or custom input).
- **FR3.2** Students vote once per poll; results stay hidden on student phones until closed (preventing herd bias) and update live on the lecturer dashboard via SSE, including the **class participation percentage** (`totalVotes / present_or_roster`).

### Feature 4 — Lecturer Lecture Coach (ML Summary & Feedback)
- **FR4.1** The lecturer uploads a Zoom JSON transcript (`result.dataList`), `.vtt`, `.srt`, `.txt`, pasted text, or a short (`<= 18 MB`) audio/video clip.
- **FR4.2** The system computes local delivery metrics (duration, words, WPM, filler counts, ASR noise ratio) and uses Gemini Flash (`gemini-3-flash-preview` by default) to output a scannable (<1 page) **lecturer-focused** report: overview, timestamped topic timeline, coaching feedback, lecturer action items/promises, and ASR quality note (with local extractive fallback if offline).

### Feature 5 — Batch Homework Review (GitHub + Comparative LLM)
- **FR5.1** The lecturer uploads a submissions CSV, pastes a Google Sheet URL (such as the Ex1 submissions sheet), or pastes repo URLs alongside an assignment rubric.
- **FR5.2** An async background job normalizes messy GitHub URLs (`.git`, `/tree/...`, `/blob/...`), checks repository reachability (`200` vs `404`), README presence/length, and test/docs signals, assigning **Green / Yellow / Red** cards.
- **FR5.3** After inspecting the batch, the system computes an **anonymized class profile** (median README chars, % with tests/docs/demo media) and generates a per-student LLM comparative review + standalone HTML report link (`/api/homework/report/{job_id}/{index}`) and CSV export.
- **FR5.4** Individual students signed into the web app can view **only** their own review and anonymized class comparison figures (`GET /api/homework/my`).

---

## 3. Non-Functional Requirements

| ID | Requirement | Target / Verification |
|---|---|---|
| **NFR1** | Zero installation | Standard mobile browser only (`HTML5 + vanilla JS`, ~25 KB assets). |
| **NFR2** | Fast check-in | Under 10 seconds from scan to confirmation; < 2 seconds for returning students. |
| **NFR3** | Classroom concurrency | Handle 60+ simultaneous check-ins with zero failures via SQLite WAL + `RLock` + `busy_timeout=5000ms`. |
| **NFR4** | Live UI sync | SSE (`EventBus` `/api/events`) pushes updates to lecturer & connected clients in < 1 second. |
| **NFR5** | Privacy by design | Zero biometric storage; classroom photo deleted on session close; anonymized class stats in homework reviews. |
| **NFR6** | Graceful degradation | Every AI/external integration (`GEMINI_API_KEY`, Google Sheets webhook, `GITHUB_TOKEN`) degrades cleanly to local fallbacks without crashing. |

---

## 4. Core REST & SSE API Contract

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /`, `GET /teacher` | Public / Key in UI | Student mobile app & Lecturer dashboard |
| `GET /api/events` | Public | Server-Sent Events stream for real-time updates |
| `GET /api/state?email=` | Public | Student state, active Challenge boxes, poll, comments, personal homework result |
| `POST /api/ticket`, `POST /api/attend` | Public | Scan grace ticket & attendance check-in |
| `POST /api/challenge/claim` | Public | Claim seat bounding box `#1..N` or `0` (missed) |
| `POST /api/comment`, `POST /api/comment/upvote`, `POST /api/vote` | Public | Comments, upvotes, poll voting |
| `GET /api/homework/report/{job_id}/{index}` | Public | Standalone HTML comparative review page |
| `POST /api/teacher/roster/upload` | Lecturer Key | Import CSV or Google Sheet roster |
| `POST /api/teacher/session/{open\|close}` | Lecturer Key | Start/end attendance session (+ photo cleanup) |
| `POST /api/teacher/attendance/photo`, `boxes` | Lecturer Key | Run headcount detector & edit boxes |
| `POST /api/teacher/challenge/{toggle\|resolve}` | Lecturer Key | Enable Challenge & resolve collisions |
| `GET /api/teacher/export.{csv\|xlsx}` | Lecturer Key | Download multi-session Attendance & Comments |
| `POST /api/teacher/lecture/analyze` | Lecturer Key | Run Lecture Coach on transcript or media clip |
| `POST /api/teacher/homework/batch` | Lecturer Key | Launch async GitHub batch review job |
