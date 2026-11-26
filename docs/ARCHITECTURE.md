# System Architecture & UML Design — Web-Based Teaching Tool (Ex2)

---

## 1. High-Level Software Components

The application follows a clean **modular layered architecture** inside a single deployable ASGI process (KISS — zero distributed message broker or microservice overhead), exposing a pure OOP service layer behind a thin Starlette HTTP/SSE boundary.

```mermaid
flowchart LR
    subgraph Clients["Client Browsers (Zero Install)"]
        S["Student Smartphone Web<br/>(public/student.html)"]
        T["Lecturer Dashboard<br/>(public/teacher.html)"]
    end

    subgraph Web["Web & Real-Time Layer (src/app.py)"]
        API["REST Endpoints (/api/*)"]
        SSE["SSE Stream (/api/events)"]
        Bus["EventBus (src/events.py)"]
    end

    subgraph Services["Domain Services (src/services/)"]
        Roster["RosterService"]
        QR["QRTokenService"]
        Att["AttendanceService"]
        HC["HeadcountService"]
        Exp["SpreadsheetExporter"]
        Eng["EngagementService"]
        Coach["LectureCoachService"]
        HW["HomeworkBatchService"]
    end

    subgraph Data["Persistence & External Providers"]
        DB["SQLiteStore (WAL Mode)<br/>data/teaching_tool.db"]
        LLM["GeminiClient / LLMProvider"]
        TV["Torchvision / OpenCV HOG"]
        GH["GitHub Web & Raw Content"]
        GS["Google Sheets Webhook & CSV"]
    end

    S <--> API
    T <--> API
    SSE --> S
    SSE --> T
    Bus --> SSE

    API --> Roster
    API --> QR
    API --> Att
    API --> Exp
    API --> Eng
    API --> Coach
    API --> HW

    Att --> Roster
    Att --> QR
    Att --> HC
    Att --> Bus
    Att --> DB
    Att -.-> GS

    HC --> LLM
    HC --> TV
    Coach --> LLM
    Coach --> DB
    HW --> LLM
    HW --> GH
    HW --> DB
    Eng --> DB
    Roster --> DB
    Roster -.-> GS
```

---

## 2. Low-Level UML Class Diagram (`src/`)

Every box below maps 1-to-1 to an implemented class in `src/`.

```mermaid
classDiagram
    class Settings {
        +Path base_dir
        +int port
        +str public_url
        +Path db_path
        +Path upload_dir
        +str teacher_key
        +str gemini_api_key
        +int qr_rotate_seconds
        +float tolerance_percent
    }

    class SQLiteStore {
        -RLock _lock
        -Connection _conn
        +upsert_students(students, replace) int
        +find_student_by_email(email) Student
        +search_students(query, limit) list~Student~
        +create_session(title, opened_at) AttendanceSession
        +get_active_session() AttendanceSession
        +close_session(session_id, closed_at) AttendanceSession
        +record_attendance(record) void
        +save_photo_eval(session_id, photo_eval) void
        +set_challenge_active(session_id, active) void
        +add_comment(comment) void
        +save_poll(poll) void
        +cast_poll_vote(poll_id, email, idx) void
        +save_lecture_report(report) void
        +save_homework_job(job) void
    }

    class EventBus {
        -set~Queue~ _subscribers
        +subscribe() Queue
        +unsubscribe(queue) void
        +publish(event_type, payload) void
        +stream(heartbeat_seconds) AsyncGenerator
    }

    class RosterService {
        -SQLiteStore store
        +parse_csv(csv_text) list~Student~
        +import_csv(csv_text, replace) int
        +import_from_google_sheet_url(sheet_url) int
        +resolve_email(email, fallback_name) tuple
        +search(query, limit) list~dict~
    }

    class QRTokenService {
        -str secret
        -int rotate_seconds
        -dict~str,float~ _tickets
        +current_token(now) tuple
        +is_token_valid(value, now) bool
        +issue_ticket(device_id, token, now) bool
        +consume_ticket(device_id, now) bool
        +render_svg(payload, margin) str
    }

    class LLMProvider {
        <<interface>>
        +is_available bool
        +generate_text(system, prompt, json_mode)* str
        +analyze_image(prompt, image_bytes, mime_type)* str
        +analyze_media(system, prompt, media_bytes, mime_type)* str
    }

    class GeminiClient {
        -str api_key
        -str model
        +is_available bool
        +generate_text(system, prompt, json_mode) str
        +analyze_image(prompt, image_bytes, mime_type) str
        +analyze_media(system, prompt, media_bytes, mime_type) str
    }

    class HeadcountProvider {
        <<interface>>
        +str name
        +detect_people(jpeg_bytes, width, height)* list~BoundingBox~
    }

    class GeminiVisionHeadcount {
        -LLMProvider llm
        +detect_people(jpeg_bytes, width, height) list~BoundingBox~
    }

    class TorchvisionFasterRCNNHeadcount {
        -float score_threshold
        -str model_variant
        +detect_people(jpeg_bytes, width, height) list~BoundingBox~
    }

    class OpenCVHogHeadcount {
        -HOGDescriptor _hog
        +detect_people(jpeg_bytes, width, height) list~BoundingBox~
    }

    class HeadcountService {
        -dict~str,HeadcountProvider~ providers
        +choose_provider(requested) HeadcountProvider
        +count(raw_bytes, requested_provider) tuple
    }

    class AttendanceService {
        -SQLiteStore store
        -RosterService roster
        -QRTokenService qr
        -HeadcountService headcount
        -EventBus bus
        +open_session(title) AttendanceSession
        +close_session() AttendanceSession
        +check_in(email, name, token, device_id, typed) dict
        +evaluate_photo(raw_bytes, provider) PhotoEvaluation
        +update_boxes(boxes) PhotoEvaluation
        +trigger_challenge(active) void
        +claim_box(email, box_id) AttendanceRecord
        +resolve_collision(box_id, keep_email) void
    }

    class SpreadsheetExporter {
        +attendance_rows(sessions) list
        +to_csv(sessions, comments) bytes
        +to_xlsx(sessions, comments) bytes
        +push_to_google_sheets(webhook_url, payload) bool
    }

    class EngagementService {
        -SQLiteStore store
        -RosterService roster
        -EventBus bus
        +is_live_enabled() bool
        +set_live_enabled(enabled) bool
        +add_comment(email, name, text, anonymous) Comment
        +upvote_comment(comment_id, email) void
        +create_poll(question, options) Poll
        +vote(email, option_index) void
        +close_poll() void
    }

    class LectureCoachService {
        -SQLiteStore store
        -LLMProvider llm
        -EventBus bus
        +parse_transcript(raw, filename) tuple
        +compute_delivery_metrics(segments, text) dict
        +analyze_transcript(raw, filename) LectureReport
        +analyze_media(raw, filename, mime_type) LectureReport
    }

    class HomeworkBatchService {
        -SQLiteStore store
        -LLMProvider llm
        -EventBus bus
        +parse_github_url(url) tuple
        +parse_submissions_input(raw_text) list~dict~
        +compute_class_profile(results) dict
        +start_batch_job(submissions, rubric, max_repos) BatchHomeworkJob
        +export_job_csv(job, base_url) bytes
    }

    LLMProvider <|.. GeminiClient
    HeadcountProvider <|.. GeminiVisionHeadcount
    HeadcountProvider <|.. TorchvisionFasterRCNNHeadcount
    HeadcountProvider <|.. OpenCVHogHeadcount
    GeminiVisionHeadcount --> LLMProvider
    HeadcountService o-- HeadcountProvider

    AttendanceService --> SQLiteStore
    AttendanceService --> RosterService
    AttendanceService --> QRTokenService
    AttendanceService --> HeadcountService
    AttendanceService --> EventBus

    RosterService --> SQLiteStore
    EngagementService --> SQLiteStore
    EngagementService --> RosterService
    EngagementService --> EventBus
    LectureCoachService --> SQLiteStore
    LectureCoachService --> LLMProvider
    LectureCoachService --> EventBus
    HomeworkBatchService --> SQLiteStore
    HomeworkBatchService --> LLMProvider
    HomeworkBatchService --> EventBus
```

---

## 3. Sequence Diagrams

### 3.1 Attendance Check-In, Photo Verification & Pigeonhole Challenge

```mermaid
sequenceDiagram
    actor L as Lecturer
    actor S as Student Phone
    participant App as Starlette API
    participant Att as AttendanceService
    participant HC as HeadcountService
    participant DB as SQLiteStore
    participant Bus as EventBus (SSE)

    L->>App: POST /api/teacher/session/open
    App->>Att: open_session()
    Att->>DB: create_session()
    S->>App: GET /?t=<token> & POST /api/ticket
    App-->>S: 3-min device grace ticket issued
    S->>App: POST /api/attend (email, deviceId)
    App->>Att: check_in()
    Att->>DB: record_attendance(present/pending)
    Att->>Bus: publish("attendance_updated")
    Bus-->>L: SSE refresh live count

    Note over L,HC: Lecturer captures & uploads classroom photo
    L->>App: POST /api/teacher/attendance/photo
    App->>Att: evaluate_photo(bytes, provider)
    Att->>HC: count(bytes) -> BoundingBox[]
    Att->>DB: save_photo_eval(discrepancy, needs_challenge)

    alt Discrepancy exceeds tolerance
        L->>App: POST /api/teacher/challenge/toggle (active=true)
        Att->>Bus: publish("challenge_toggled")
        Bus-->>S: Display boxed photo on student phone
        S->>App: POST /api/challenge/claim (boxId=7)
        Att->>DB: update claim & recompute collisions
        opt Collision (>=2 claims on box #7)
            Bus-->>L: Highlight collision on dashboard
            L->>App: POST /api/teacher/challenge/resolve (keepEmail)
        end
    end

    L->>App: POST /api/teacher/session/close
    Att->>Att: delete session_X.jpg (privacy cleanup)
```

### 3.2 On-the-Spot KISS Poll (Non-Blocking SSE Loop)

```mermaid
sequenceDiagram
    actor L as Lecturer
    participant App as Starlette API
    participant Eng as EngagementService
    participant Bus as EventBus
    actor S as Students (N phones)

    L->>App: POST /api/teacher/poll (question, 2..4 options)
    App->>Eng: create_poll()
    Eng->>Bus: publish("poll_created")
    Bus-->>S: SSE update -> show poll card
    loop Each student votes once
        S->>App: POST /api/vote (email, option)
        App->>Eng: vote() -> INSERT poll_votes
        Eng->>Bus: publish("poll_voted")
        Bus-->>L: Live vote bar chart updates
    end
    L->>App: POST /api/teacher/poll/close
    Eng->>Bus: publish("poll_closed")
    Bus-->>S: Reveal final results on phones
```

### 3.3 Asynchronous Batch GitHub Homework Review

```mermaid
sequenceDiagram
    actor L as Lecturer
    participant App as Starlette API
    participant HW as HomeworkBatchService
    participant GH as GitHub Web/Raw
    participant LLM as GeminiClient
    participant DB as SQLiteStore
    participant Bus as EventBus

    L->>App: POST /api/teacher/homework/batch (CSV/Sheet + rubric)
    App->>HW: start_batch_job()
    HW->>DB: save_homework_job(status="running")
    App-->>L: 200 OK immediately with job.id (non-blocking)

    par Concurrent Inspection (Semaphore=5)
        HW->>GH: GET github.com/owner/repo + raw README.md
        GH-->>HW: 200/404 + README + tests/docs signals
    end
    HW->>HW: compute_class_profile(anonymized stats)

    loop Each reachable repo (Semaphore=2)
        HW->>LLM: generate_text(rubric + class_profile + readme)
        LLM-->>HW: JSON comparative review
        HW->>DB: save progress (completed/total)
        HW->>Bus: publish("homework_progress")
        Bus-->>L: Live progress counter updates
    end
    HW->>DB: save_homework_job(status="done")
    HW->>Bus: publish("homework_done")
```

---

## 4. Architectural Decisions Summary

1. **Adapter Pattern for Headcounting (`HeadcountProvider`):** Decouples `AttendanceService` from whether detection runs in the cloud (`GeminiVisionHeadcount`), locally via deep learning (`TorchvisionFasterRCNNHeadcount`), or via lightweight OpenCV (`OpenCVHogHeadcount`).
2. **SQLite WAL + Thread Lock over External DB Server:** Handles 60+ concurrent classroom check-ins without installing Postgres/Mongo, while remaining trivial to back up and test in isolation (`tmp_path` per test).
3. **Permanent HTTPS URL + Client Offline Queue:** Eliminates the ephemeral tunnel domain bug where students lost `localStorage` identity every lecture.
4. **Background `asyncio` Tasks + SSE:** Ensures long operations (batch GitHub + LLM reviews) never block the HTTP event loop (addressing the non-blocking server lesson discussed in Lecture 2).
