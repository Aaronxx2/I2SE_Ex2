# Technical Tools Report & Empirical Benchmarks — Web-Based Teaching Tool (Ex2)

All tool selections in this project were **benchmarked directly on the course's real datasets** (Boaz's classroom photographs, 104-student Moodle roster, 93-minute Zoom lecture transcript vs. Zoom Auto-Summary, and the 54-repository Ex1 submissions Google Sheet) prior to finalizing the architecture.

*(To preserve student privacy, repository entries are anonymized as `Repo #1..#8` and only aggregate domain counts are reported from the roster.)*

---

## 1. Classroom Headcounting (Feature 1 — Photo Verification)

### Requirement Constraints
- Count visible students in physical lecture hall photographs (`1600×1200`), including back-row and partially occluded students behind laptops.
- **Zero facial recognition / zero biometric vectors** (output is normalized bounding boxes `[x, y, w, h]` only).

### Real-Life Benchmark on 5 Official Lecture Photos
Tested via `scripts/run_benchmarks.py` on `p1.jpeg`, `p2.jpeg`, `p3.jpeg`, `p11.jpeg`, and `p21.jpeg`:

| Photo | Manual Visible Count | Torchvision Faster R-CNN v2 (Local) | Gemini 3 Flash Vision (`MINIMAL` thinking) | OpenCV 5.0 HOG (`HOGDescriptor`) |
|---|---:|---:|---:|---|
| `p1.jpeg` | ~31 | **33** (`4787 ms` cold start, +2) | 93 (`37413 ms`, duplicate outlier) | Unsupported (removed in OpenCV 5.0) |
| `p11.jpeg` | ~40 | **40** (`1214 ms`, **0** diff) | **41** (`13858 ms`, +1) | Unsupported |
| `p2.jpeg` | ~34 | **36** (`1253 ms`, +2) | **35** (`14345 ms`, +1) | Unsupported |
| `p21.jpeg` | ~39 | **42** (`1239 ms`, +3) | **37** (`13952 ms`, -2) | Unsupported |
| `p3.jpeg` | ~24 (+1 on laptop) | **26** (`1368 ms`, +1/+2) | **24** (`12924 ms`, exact student count) | Unsupported |

### Key Observations & Verdict
1. **Testing overturned the naive cloud-first assumption:**
   - **Torchvision `fasterrcnn_resnet50_fpn_v2`** achieved a mean absolute error of **~1.8 students (~5.4%)** across all 5 photos in **1.2–1.4 seconds warm** per photo on CPU — with zero network dependency, zero `429 Too Many Requests` rate limits, and zero student photographs leaving the server.
   - **Gemini Vision (`gemini-3-flash-preview`)** initially suffered mid-JSON truncation (`char 356–358`) on `p1.jpeg` and `p11.jpeg` when default thinking collided with strict `responseSchema`. Adding `thinkingConfig: {"thinkingLevel": "MINIMAL"}` fixed JSON validity across 5/5 photos (`p2=35, p3=24, p11=41, p21=37`), though `p1` still produced a `93`-box hallucination outlier at `37.4s`.
   - **OpenCV HOG** (`cv2.HOGDescriptor`) was **rejected and removed**: it was dropped in OpenCV `5.0.0` and only targets upright pedestrians rather than seated lecture hall rows.
2. **Selected Architecture (`HeadcountService` Adapter Pattern):**
   - Prefer **Torchvision Faster R-CNN v2** automatically whenever PyTorch/Torchvision is installed locally.
   - Automatically use **Gemini Vision** in slim cloud containers without PyTorch (`Dockerfile` / `render.yaml`), with automatic cross-provider fallback in `auto` mode.
   - Pair detection with **manual box add/remove + Pigeonhole Challenge mode** so the remaining ~5% variance is solved in one tap without chasing brittle 100% CV accuracy.

---

## 2. Web Stack, Identity, Concurrency & Spreadsheet Sync

### Real Roster Check (104 Students)
Inspecting Boaz's official `courseid_130158_participants.csv` (104 rows, 0 missing emails, ID numbers removed) revealed:
- `gmail.com`: **100** students
- Non-Gmail domains (`msmail.ariel.ac.il`, `ariel.ac.il`, `khaldoon.org`, `mail.com`): **4** students

**Why Google OAuth-only was rejected:** Requiring Google Sign-In would lock out 4 real students using Ariel/external domains and add unnecessary mobile friction. Instead, **email identification + roster autocomplete + `pending` status for unlisted emails** works for 100% of the class in < 5 seconds.

### Infrastructure Trade-Off Comparison

| Layer | Candidate A (Chosen) | Candidate B | Verdict |
|---|---|---|---|
| **Backend & Language** | **Python 3.11 + Starlette + Uvicorn** | Node.js single-file `http` (`server.js`) | Python keeps OOP classes (`ABC` adapters) clean and connects directly to PyTorch/OpenCV for real headcounting. |
| **Database** | **SQLite (`WAL` mode + `RLock`)** | JSON file (`fs.writeFileSync`) / Firebase | SQLite WAL passed **60 concurrent student check-ins across 16 threads** with zero drops and zero external DB provisioning. |
| **Public URL** | **Fixed deployment (`render.yaml` / `Dockerfile`) + LAN IP** | Ephemeral `trycloudflare.com` quick tunnel | Ephemeral URLs change every reboot, breaking `localStorage` memory on student phones. A fixed URL preserves email identity week-to-week. |
| **QR Generation** | **OpenCV `cv2.QRCodeEncoder` -> inline SVG** | External `qrcode` npm/pip package | Zero extra runtime dependency; renders crisp vector `<path>` SVGs directly. |
| **Spreadsheets** | **UTF-8 BOM `.csv` + pure-stdlib `.xlsx` + Apps Script webhook** | CSV-only or heavy `google-api-python-client` OAuth | BOM preserves Hebrew names (`דנה לוי`) in CSV; pure-stdlib ZIP builds a formatted 3-sheet `.xlsx` (`Summary`, `Attendance`, `Comments`) with auto column widths & filters (and decodes `.xlsx` uploads); 15-line Apps Script (`docs/google_apps_script.gs`) pushes rows live to Google Sheets with zero OAuth setup. |

---

## 3. Lecture Coach vs. Zoom Auto-Summary (Feature 4)

Tested directly on Boaz's **01:33:52** lecture (`transcript (1).json`, **11,409 spoken words**, **656 segments**) and compared against the **Zoom Auto-Summary** shared in the Q&A (`"nothing to write home about"`).

| Dimension | Zoom Auto-Summary (Baseline) | `LectureCoachService` (Measured Output) |
|---|---|---|
| **Runtime & Provider** | Automatic Zoom post-processing | `7.98s` (`gemini-3.1-flash-lite-preview`) / `14.18s` (`gemini-3-flash-preview`) + local metrics |
| **Factual Accuracy** | Calls Boaz *"Bez"* with feminine Hebrew verbs (*"Bez דנה"*); conflates Ex2 & Ex4 into *"mission 5: autonomous car"*; swaps Sunday demo to Ex4. | Accurately separates **Ex2** (`00:00:46–01:09:49`) from **Ex4** (`01:09:49–01:33:52`); explicitly catches the `00:59:22–01:09:49` Feature 5 correction. |
| **Timestamps** | None (cannot jump to key moments in a 93-min video). | Exact `HH:MM:SS–HH:MM:SS` topic timeline (`4–7` chapters). |
| **Lecturer Coaching Value** | Generic descriptive paragraphs; zero teaching critique. | Actionable bullets: praise for analogies (parking sensors, Dropbox), phone-distraction handling, and a reminder to update the written spec immediately after self-corrections. |
| **Action Items Extracted** | Generic/misattributed next steps. | Concrete lecturer checklist: remove ID numbers, upload Ex4, update Q&A for Feature 5, prep driving track, confirm Sunday demo. |
| **Quantitative Metrics** | None | **121.5 WPM**, **178** fillers counted (`בסדר?: 79`, `אוקיי: 43`, `כאילו: 41`, `בעצם: 11`, `נכון?: 4`), ASR reliability (`good`, `11%` tiny fragments). |

**Verdict:** Parsing Zoom's native JSON timestamps + local WPM/ASR heuristics + a lecturer-coaching prompt transforms an unusable generic summary into a 1-page post-lecture improvement report.

---

## 4. Batch GitHub Homework Reviewer (Feature 5)

### Real-World Data Quirks Discovered in Boaz's 54-Repo Ex1 Sheet
Parsing the real Google Form CSV uncovered multiple edge cases that would break naive URL scripts:
- Multi-line quoted header (`"Link to your Ex1 repository (@ Github)\nFor example: ..."`).
- Leading spaces (`" https://github.com/..."`), `.git` suffixes, `/tree/main`, and direct file links (`/blob/main/START_HERE.md`).
- Non-link sentinel strings in `Additional materials` (`"no"`, `"none"`, `"nop"`, `"n/a"`, `"."`, `"אין"`).
- GitHub REST API unauthenticated rate limit (`60 req/hr`, only `35` remaining during probing) -> solved by inspecting `https://github.com/{owner}/{repo}` + `raw.githubusercontent.com` directly (preserving API quota).

### Anonymized Benchmark Sample (8 Real Ex1 Repositories)
Run via `HomeworkBatchService.run_job_sync(..., max_repos=8)` (`50.14s` total, ~6.3s/repo including network checks + Gemini comparative review):

| Sample | Card | Reachable | README Chars | Tests Signal | Docs Signal | Comparison vs. Cohort (Median: `8,881` chars) |
|---|---|---:|---:|---|---|---|
| Repo #1 | Green | Yes | 6,059 | Yes | Yes | Below median README length, compensated by separate `SRS.md`/`ALGORITHM.md`. |
| Repo #2 | Green | Yes | 16,854 | Yes | Yes | Top tier (`2×` median README, 30 tests, 540+ FPS reported). |
| Repo #3 | Green | Yes | 4,433 | Yes | Yes | Concise technical README; 200 FPS reported; full test/doc layout. |
| Repo #4 | Green | Yes | 9,837 | Yes | Yes | Above median; SIMD vectorization benchmarks (255 FPS) & gallery. |
| Repo #5 | Green | Yes | 10,601 | Yes | Yes | Exceeds median; Architecture Decision Records (ADRs) & golden-file tests. |
| Repo #6 | Green | Yes | 1,253 | **No** | Yes | Shortest README in cohort (`1,253` chars) and among the `12.5%` missing tests. |
| Repo #7 | Green | Yes | 7,926 | Yes | Yes | Strong Java modular design with 77 JUnit tests & bottleneck profiling. |
| Repo #8 | Green | Yes | 18,470 | Yes | Yes | Largest README (`2×` median); 108 tests, CI, and bundled runtime. |

*(Note: During an earlier run prior to adding automatic HTTP retry, Repo #3 experienced a transient `ReadTimeout` and received a Red card; adding 1 retry in `_inspect_repo` eliminated false-positive Red cards while still flagging true `404`/private repos.)*
