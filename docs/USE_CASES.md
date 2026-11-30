# Main Use Cases (Client Stories) — Web-Based Teaching Tool (Ex2)

These use cases follow the prioritization emphasized in class: **Attendance Happy Case first**, followed by **Photo Verification & Challenge**, **Spreadsheet Sync**, **Comments**, **Polls**, **Lecture Coach**, and **Batch Homework Review**.

---

## UC1 — Student Quick Attendance Check-In (Happy Case)
- **Primary Actor:** Student (smartphone browser)
- **Supporting Actor:** Lecturer (projector)
- **Preconditions:** Lecturer opened an attendance session (`AttendanceSession.is_open == True`).
- **Happy Path:**
  1. Lecturer projects the rotating QR code (and 4-digit fallback code) on `/teacher`.
  2. Student scans QR with native phone camera -> browser opens `/?t=<token>` and immediately registers a 3-minute scan ticket (`POST /api/ticket`).
  3. *First visit only:* Student enters email (assisted by roster autocomplete). Email & `deviceId` save to `localStorage`.
  4. Student submits -> `AttendanceService.check_in()` matches email against `RosterService`, marks `status = "present"`, persists in SQLite WAL, fires optional Google Sheets webhook, and broadcasts SSE update.
  5. Student sees green `"✓ Marked present"` banner in < 5 seconds; returning students on subsequent weeks tap once.
- **Alternative / Edge Flows:**
  - *No camera / slow network:* Student visits root URL and types the 4-digit code shown below the QR.
  - *QR expires while typing email:* Scan ticket (`3 min` TTL) still permits check-in without rescanning.
  - *Unlisted email / typo (roster loaded):* System records `status = "pending"` and alerts lecturer for 1-click approval instead of silently dropping the student.
  - *Proxy check-in attempt:* Same `deviceId` submitting a second student's email is rejected with `409 Conflict`.

---

## UC2 — Classroom Photo Headcount & Pigeonhole Challenge
- **Primary Actor:** Lecturer
- **Secondary Actor:** Checked-in Students
- **Preconditions:** Active session with student check-ins.
- **Happy Path (Match):**
  1. Lecturer takes/uploads a photo of the lecture hall (`POST /api/teacher/attendance/photo`).
  2. `HeadcountService` fixes EXIF orientation and runs person detection (`TorchvisionFasterRCNNHeadcount` or `GeminiVisionHeadcount`), returning `N` numbered boxes.
  3. Checked-in count (`50`) vs. photo count (`48`) is within tolerance -> badge shows `"Match within tolerance"`; no student action required.
- **Exception Flow (Discrepancy -> Challenge Mode):**
  1. Checked-in count (`50`) significantly exceeds photo count (`30`) -> badge recommends **Trigger Challenge**.
  2. Lecturer optionally adds/removes boxes manually if back-row students were missed, then clicks **Trigger Challenge**.
  3. Checked-in students immediately see the boxed classroom photo on their phones and perform **1 tap** on their own box `#k` (`POST /api/challenge/claim`) or tap `"I am not in a box"`.
  4. *Pigeonhole collision:* Two or more students tap the same box `#k` -> all claimants on box `#k` turn red (`verified = "collision"`).
  5. Lecturer visually checks box `#k`, clicks **Keep** on the rightful student (`verified = "manual"`), and flags/removes invalid entries (*human-in-the-loop*).
- **Postcondition:** When lecturer clicks **Close session**, the classroom photo file is deleted from disk.

---

## UC3 — Online & Offline Spreadsheet Export
- **Primary Actor:** Lecturer
- **Flow:**
  1. *(Online live sync)* Lecturer configures the Google Apps Script Web App URL (`docs/google_apps_script.gs`). Every check-in triggers a non-blocking async POST appending a row to the live Google Sheet.
  2. *(Offline file)* Lecturer clicks **Excel Report** (formatted 3-sheet `.xlsx` with `Summary` attendance matrix, `Attendance` log, and `Comments` tabs) or **Export CSV** (single-table UTF-8 BOM attendance CSV for Moodle / Google Sheets).

---

## UC4 — Real-Time & Offline Comments / Suggestions
- **Primary Actor:** Student & Lecturer
- **Flow:**
  1. Student writes a comment/question (`"Slow down on DCT"`), optionally toggling **Post anonymously**.
  2. *Online:* Sent immediately to `POST /api/comment`; peers can upvote (`▲`) so the lecturer spots the highest-demand confusion first.
  3. *Offline / tunnel loss:* Comment is saved to `localStorage` queue (`cp_queue`) and flushed automatically on the browser `online` event.
  4. *Distraction control:* Lecturer can toggle **`Live Feed: OFF`** during explanations — student comments are still collected quietly without turning phones into a live chat room, then reviewed after class.

---

## UC5 — On-the-Spot KISS Poll
- **Primary Actor:** Lecturer
- **Secondary Actor:** Students
- **Flow:**
  1. Lecturer clicks a 1-click preset (`Understood?`, `Pace?`, `Move on?`) or enters a custom question + 2–4 options.
  2. Poll pops up immediately on students' phones via SSE; each student votes once (`409` on second attempt).
  3. Student screens hide live percentages until the lecturer clicks **Close Poll** (avoiding bandwagon bias), while the lecturer watches live bars and closes the poll within ~1–2 minutes.

---

## UC6 — Lecturer Lecture Coach (Video / Transcript Analysis)
- **Primary Actor:** Lecturer
- **Preconditions:** Recorded lecture transcript (Zoom `.json`, `.vtt`, `.srt`, `.txt`) or short (`<= 18 MB`) audio/video clip.
- **Flow:**
  1. Lecturer uploads the file in the **Lecture Coach** tab.
  2. `LectureCoachService` parses timestamps, computes local delivery metrics (WPM, filler frequency, ASR reliability), and sends the transcript/media to Gemini Flash (`gemini-3-flash-preview`).
  3. Within seconds, the lecturer receives a concise (<1 page) report: topic timeline with exact `HH:MM:SS` timestamps, concrete teaching feedback, extracted promises/action items (e.g., *"remove ID column"*, *"post deadline on Moodle"*), and ASR audio warnings.
  4. If `GEMINI_API_KEY` is absent, a local fallback returns segmented snippets + quantitative delivery metrics.

---

## UC7 — Batch GitHub Homework Review & Class Comparison
- **Primary Actor:** Lecturer
- **Secondary Actor:** Student (read-only personal report)
- **Preconditions:** List of student repo URLs (Moodle/Google Forms CSV, Google Sheet link, or plain list) + optional rubric.
- **Flow:**
  1. Lecturer imports the submissions CSV/Sheet (e.g., Boaz's 54-repo Ex1 sheet), sets `maxRepos` & rubric, and clicks **Run Batch Review**.
  2. `HomeworkBatchService` launches an async background task (`status = "running"`), normalizing URL quirks (whitespace, `.git`, `/tree/main`, `/blob/...`).
  3. Each repository receives automated health checks: **Red Card** (private/404/invalid URL), **Yellow Card** (reachable but missing/stub README), or **Green Card** (public + substantial README + tests/docs scan).
  4. System aggregates an **anonymized class profile** (median README length, % with tests, % with docs, % with demo video) and runs comparative LLM reviews without leaking peer identities.
  5. Lecturer exports `homework_reviews.csv` containing each student's Card, link to standalone HTML report (`/api/homework/report/{job_id}/{index}`), and comparative feedback. Signed-in students see only their own report under **My Homework**.
