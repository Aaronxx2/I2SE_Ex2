# Demo Script — Web-Based Teaching Tool (Ex2)

This guide covers both the **8-minute live classroom / defense demo** and a **60-second screen recording** for the GitHub README.

---

## Part A: 8-Minute Live Demo Flow

### Setup (Before Starting)
1. Set `GEMINI_API_KEY` in environment (already active on workstation) and start `start.bat` (or deployed HTTPS URL).
2. Open the printed lecturer link (`/teacher?key=...`).
3. Have 2 smartphones (or 2 mobile browser windows) ready, plus `samples/roster_sample.csv` or the course CSV, one classroom photo (`p1.jpeg`), `transcript (1).json`, and `ex1_repos` link.

### Step-by-Step Script
1. **0:00 – 1:00 | Problem & KISS Goal:** Show the two views (`Student` mobile tab + `Lecturer` dashboard). Note zero login password, zero Moodle/Zoom coupling, and no ID numbers.
2. **1:00 – 3:00 | Attendance Happy Case + Photo Check + Challenge:**
   - Import the class roster CSV -> show `"104 students loaded"` (or 5 in sample).
   - Click **Open session** -> project rotating 20s QR + 4-digit fallback code.
   - Scan with Phone 1 (known email) -> instant green `"✓ Marked present"`.
   - Check in with Phone 2 using an unlisted email -> appears as **Pending**, click **Approve**.
   - Upload classroom photo `p1.jpeg` -> detector counts ~30 people vs. 2 checked in -> **Mismatch flagged**.
   - Click **Trigger Challenge** -> both phones tap **Box #1** -> **Collision** highlighted on dashboard -> lecturer clicks **Keep** on Phone 1 (*human-in-the-loop*).
   - Click **CSV** / **XLSX** to show instant UTF-8 Hebrew spreadsheet export.
3. **3:00 – 4:30 | KISS Polls & Comments:**
   - Launch 1-click poll `"Did you understand this concept?"` -> phones vote -> results hidden on phones until **Close Poll**.
   - Post an anonymous comment; toggle `Live Feed: OFF` to demonstrate distraction control, then back ON.
4. **4:30 – 6:00 | Lecture Coach (Feature 4):**
   - Switch to **Lecture Coach** tab, upload `samples/lecture_snippet.vtt` (or `transcript (1).json`) -> show timestamped timeline, lecturer coaching feedback, action items, and contrast with Zoom's generic summary.
5. **6:00 – 7:30 | Batch Homework Review (Feature 5):**
   - Switch to **Homework Batch** tab -> paste sample repo links (including a private/404 link and a no-README repo) -> show async progress, **Red/Yellow/Green** cards, anonymized class profile, and standalone student HTML report.
6. **7:30 – 8:00 | Privacy & Tests:**
   - Click **Close session** -> verify classroom photo is deleted (`/uploads/session_1.jpg` returns `404`).
   - Show `pytest -v` passing 100% (unit + 60-concurrent check-in load test).

---

## Part B: 60-Second Video Script (For Submission Form `Additional materials`)

- **0:00–0:10:** Intro slide / README — *"KISS web-based teaching tool for physical classes."*
- **0:10–0:25:** Lecturer opens session -> student scans rotating QR by email -> live count updates + XLSX export.
- **0:25–0:40:** Lecturer uploads classroom photo -> auto-headcount flags mismatch -> Challenge mode box click & collision resolve.
- **0:40–0:50:** 1-click KISS poll + offline-queued comment.
- **0:50–1:00:** Lecture Coach report + Batch GitHub Homework Cards (`Green/Yellow/Red`) + `pytest` pass screen.
