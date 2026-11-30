# Conclusion & Results Summary — Web-Based Teaching Tool (Ex2)

---

## 1. Summary of Results

This project delivers an end-to-end, zero-install web application and complete software engineering specification for physical university classrooms. Rather than treating Ex2 as a pure coding exercise, the project followed **Design-First -> Find & Compose -> Real-Data Benchmarking -> KISS Implementation**:

- **Attendance & Photo Verification (Feature 1):** Replaced fragile ID-number inputs with email identification compatible with the course's real 104-student Moodle roster (handling both `gmail.com` and non-Gmail academic domains). Rotating 20s QR codes with a 3-minute scan ticket, 1-device anti-proxy checks, and **60 concurrent check-ins verified with zero SQLite WAL lock errors** cover the Happy Case cleanly. On Boaz's 5 real classroom photos, local **Torchvision Faster R-CNN v2** counted within **~1.8 students (~5.4% MAE)** in **~1.2–1.4s** warm inference without uploading student photos to third-party servers, with **Pigeonhole Challenge** resolving remaining mismatches via 1-tap box claims.
- **Spreadsheets & Engagement (Features 1–3):** Delivered live Google Sheets sync via a 15-line Apps Script webhook, offline UTF-8 BOM CSV and formatted 3-sheet `.xlsx` export (`Summary`, `Attendance`, `Comments`), offline-queued comments with a lecturer `Live Feed ON/OFF` distraction toggle, and 1-click KISS polls over SSE with live class participation %.
- **Lecturer Lecture Coach (Feature 4):** Tested on Boaz's 93-minute lecture (`11,409` words), the Lecture Coach extracted exact timestamps, separated Ex2 from Ex4 (including the Feature 5 correction), measured speaking pace (`121.5 WPM`, `178` fillers), and extracted concrete action items in **8–14 seconds** — directly eliminating the hallucinations of Zoom's built-in summary.
- **Batch GitHub Homework Reviewer (Feature 5):** Tested on 8 real repositories from the class's 54-repo Ex1 sheet (`50.1s` total), handling `.git`, `/tree/main`, and `/blob/...` URLs cleanly while producing Green/Yellow/Red cards, an anonymized class profile (`8,881`-char median README), and per-student comparative review reports.

---

## 2. Limitations & Trade-Offs

1. **Cloud Free-Tier Rate Limits & Variance:** Free-tier Gemini endpoints can experience `429`/`503` spikes under rapid bursts and occasional vision hallucination (`p1.jpeg` returned 93 boxes once under minimal thinking). Local Torchvision headcounting + automatic fallback shields live classroom demos from cloud hiccups.
2. **Hosting Trade-Off:** Running locally via `start.bat` requires lecturer & student phones on reachable Wi-Fi/LAN; deploying via the included `render.yaml`/`Dockerfile` provides a permanent HTTPS URL so `localStorage` remembers students across weeks (note: Render's free tier sleeps after inactivity and needs ~30s cold wake-up before class).
3. **~3% Extreme Edge Cases Remain Manual:** Remote observers, obscured back-row students, and duplicate box claims intentionally rely on 1-click *human-in-the-loop* lecturer buttons instead of biometric tracking or fragile heuristics.

---

## 3. Reflection

The biggest takeaway from Ex2 is that **testing tools on real data before locking the architecture changes design decisions**: inspecting the real roster revealed 4 non-Gmail students, inspecting the real Ex1 CSV revealed messy GitHub links and sentinel values, and benchmarking real classroom photos reversed our initial assumption from cloud vision to local Faster R-CNN v2 with cloud fallback. Designing clear OOP boundaries and use cases first made implementation and verification (`23/23` automated tests) straightforward.
