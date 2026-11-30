"""Starlette ASGI web application exposing student, lecturer, and SSE endpoints."""

from __future__ import annotations

import html
import socket
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from src.config import Settings
from src.events import EventBus
from src.models import BoundingBox, ServiceError
from src.services.attendance_service import AttendanceService
from src.services.engagement_service import EngagementService
from src.services.headcount_service import HeadcountService
from src.services.homework_batch_service import HomeworkBatchService
from src.services.lecture_coach_service import LectureCoachService
from src.services.llm_client import GeminiClient, LLMProvider
from src.services.qr_service import QRTokenService
from src.services.roster_service import RosterService
from src.services.spreadsheet_exporter import SpreadsheetExporter
from src.storage.sqlite_store import SQLiteStore


def _detect_lan_url(port: int) -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return f"http://{ip}:{port}"
    except OSError:
        pass
    return f"http://localhost:{port}"


class AppContainer:
    """Holds initialized store, services, and event bus for dependency injection & testing."""

    def __init__(self, settings: Settings, llm: LLMProvider | None = None) -> None:
        self.settings = settings
        self.store = SQLiteStore(settings.db_path)
        self.bus = EventBus()
        self.roster = RosterService(self.store)
        self.qr = QRTokenService(settings.qr_secret, rotate_seconds=settings.qr_rotate_seconds)
        self.llm: LLMProvider = llm or GeminiClient(settings.gemini_api_key, model=settings.gemini_model)
        self.headcount = HeadcountService(self.llm)
        self.exporter = SpreadsheetExporter()

        async def _sheets_hook(payload: dict) -> bool:
            url = self.store.get_setting("sheets_webhook_url", settings.google_sheets_webhook_url)
            return await self.exporter.push_to_google_sheets(url, payload)

        self.attendance = AttendanceService(
            store=self.store,
            roster=self.roster,
            qr=self.qr,
            headcount=self.headcount,
            bus=self.bus,
            upload_dir=settings.upload_dir,
            tolerance_percent=settings.tolerance_percent,
            sheets_hook=_sheets_hook,
        )
        self.engagement = EngagementService(self.store, self.roster, self.bus)
        self.lecture_coach = LectureCoachService(self.store, self.llm, self.bus)
        self.homework = HomeworkBatchService(
            store=self.store,
            llm=self.llm,
            bus=self.bus,
            github_token=settings.github_token,
        )


def create_app(settings: Settings | None = None, llm: LLMProvider | None = None) -> Starlette:
    """Create and wire the Starlette application."""
    cfg = settings or Settings()
    container = AppContainer(cfg, llm=llm)
    public_dir = cfg.base_dir / "public"

    def _is_teacher(req: Request) -> bool:
        provided = req.headers.get("x-teacher-key") or req.query_params.get("key") or ""
        return provided == cfg.teacher_key

    def _base_url(req: Request) -> str:
        if cfg.public_url:
            return cfg.public_url
        host = req.headers.get("host", "")
        if host and not host.startswith(("localhost", "127.0.0.1")):
            scheme = req.headers.get("x-forwarded-proto", req.url.scheme)
            return f"{scheme}://{host}"
        return _detect_lan_url(cfg.port)

    async def _json_body(req: Request) -> dict[str, Any]:
        try:
            data = await req.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _err(exc: Exception) -> JSONResponse:
        if isinstance(exc, ServiceError):
            return JSONResponse({"error": exc.message}, status_code=exc.status_code)
        return JSONResponse({"error": str(exc)}, status_code=400)

    # ---------- static pages & protected photo route ----------
    async def page_student(req: Request) -> Response:
        return FileResponse(public_dir / "student.html")

    async def page_teacher(req: Request) -> Response:
        return FileResponse(public_dir / "teacher.html")

    async def page_css(req: Request) -> Response:
        return FileResponse(public_dir / "style.css", media_type="text/css")

    async def serve_upload(req: Request) -> Response:
        filename = Path(req.path_params["filename"]).name
        active = container.attendance.get_active_session()
        if not active or not active.photo_eval or active.photo_eval.photo_filename != filename:
            return JSONResponse({"error": "Classroom photo is not available."}, status_code=404)
        # During active Challenge, students may view the boxed photo; lecturers may view anytime while open.
        if not active.challenge_active and not _is_teacher(req):
            return JSONResponse({"error": "Photo is hidden unless Challenge mode is active."}, status_code=403)
        full = cfg.upload_dir / filename
        if not full.exists():
            return JSONResponse({"error": "Photo file missing."}, status_code=404)
        return FileResponse(full, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def sse_events(req: Request) -> Response:
        return StreamingResponse(
            container.bus.stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    # ---------- student API ----------
    async def api_student_state(req: Request) -> JSONResponse:
        email = container.roster.normalize_email(req.query_params.get("email", ""))
        session = container.attendance.get_active_session()
        my_rec = next(
            (a for a in (session.attendance if session else []) if a.email == email and a.status != "removed"),
            None,
        )
        roster_student = container.store.find_student_by_email(email) if email else None

        photo_url = None
        boxes = []
        box_claims: dict[str, int] = {}
        if session and session.challenge_active and session.photo_eval:
            photo_url = f"/uploads/{session.photo_eval.photo_filename}?v={len(session.photo_eval.boxes)}"
            boxes = [b.model_dump() for b in session.photo_eval.boxes]
            for a in session.attendance:
                if a.claimed_box_id and a.claimed_box_id > 0:
                    key = str(a.claimed_box_id)
                    box_claims[key] = box_claims.get(key, 0) + 1

        poll = container.store.get_latest_poll()
        poll_dto = None
        if poll:
            part = container.engagement.poll_participation(poll)
            poll_dto = {
                "id": poll.id,
                "question": poll.question,
                "options": poll.options,
                "isOpen": poll.is_open,
                "myVote": poll.votes.get(email),
                "counts": None if poll.is_open else poll.counts(),
                **part,
            }

        live_comments = container.engagement.is_live_enabled()
        comments_dto = []
        if live_comments:
            for c in container.store.list_comments(include_hidden=False):
                comments_dto.append(
                    {
                        "id": c.id,
                        "text": c.text,
                        "author": "Anonymous" if c.anonymous else c.author_name,
                        "votes": len(c.upvotes),
                        "voted": email in c.upvotes,
                        "answered": c.answered,
                        "createdAt": c.created_at,
                    }
                )

        hw_pair = container.store.find_student_homework_result(email) if email else None
        my_hw = None
        if hw_pair:
            job, res = hw_pair
            my_hw = {"jobId": job.id, "classProfile": job.class_profile, "result": res.model_dump()}

        return JSONResponse(
            {
                "sessionOpen": bool(session),
                "sessionTitle": session.title if session else "",
                "challengeActive": bool(session and session.challenge_active),
                "present": bool(my_rec),
                "status": my_rec.status if my_rec else None,
                "verified": my_rec.verified if my_rec else None,
                "claimedBoxId": my_rec.claimed_box_id if my_rec else None,
                "studentName": roster_student.full_name if roster_student else (my_rec.name if my_rec else None),
                "inRoster": bool(roster_student),
                "rosterSize": container.roster.roster_size(),
                "photoUrl": photo_url,
                "boxes": boxes,
                "boxClaims": box_claims,
                "poll": poll_dto,
                "commentsLive": live_comments,
                "comments": comments_dto,
                "myHomework": my_hw,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def api_roster_search(req: Request) -> JSONResponse:
        q = req.query_params.get("q", "")
        return JSONResponse({"results": container.roster.search(q)})

    async def api_ticket(req: Request) -> JSONResponse:
        body = await _json_body(req)
        device_id = str(body.get("deviceId", "")).strip()
        token = str(body.get("token", "")).strip()
        if not container.qr.issue_ticket(device_id, token):
            return JSONResponse(
                {"error": "This QR code expired. Please scan the screen again."}, status_code=400
            )
        return JSONResponse({"ok": True})

    async def api_attend(req: Request) -> JSONResponse:
        body = await _json_body(req)
        try:
            res = container.attendance.check_in(
                email=str(body.get("email", "")),
                name=str(body.get("name", "")),
                token=str(body.get("token", "")),
                device_id=str(body.get("deviceId", "")),
                typed=bool(body.get("typed", False)),
            )
            rec = res["record"]
            return JSONResponse({"ok": True, "already": res["already"], "record": rec.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_challenge_claim(req: Request) -> JSONResponse:
        body = await _json_body(req)
        try:
            raw_box = body.get("boxId")
            box_id = int(raw_box) if raw_box is not None else None
            rec = container.attendance.claim_box(str(body.get("email", "")), box_id)
            return JSONResponse({"ok": True, "record": rec.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_comment(req: Request) -> JSONResponse:
        body = await _json_body(req)
        try:
            c = container.engagement.add_comment(
                email=str(body.get("email", "")),
                name=str(body.get("name", "")),
                text=str(body.get("text", "")),
                anonymous=bool(body.get("anonymous", False)),
            )
            return JSONResponse({"ok": True, "id": c.id})
        except Exception as exc:
            return _err(exc)

    async def api_comment_upvote(req: Request) -> JSONResponse:
        body = await _json_body(req)
        try:
            container.engagement.upvote_comment(str(body.get("id", "")), str(body.get("email", "")))
            return JSONResponse({"ok": True})
        except Exception as exc:
            return _err(exc)

    async def api_vote(req: Request) -> JSONResponse:
        body = await _json_body(req)
        try:
            option = int(body.get("option", -1))
            container.engagement.vote(str(body.get("email", "")), option)
            return JSONResponse({"ok": True})
        except Exception as exc:
            return _err(exc)

    async def api_homework_my(req: Request) -> JSONResponse:
        email = container.roster.normalize_email(req.query_params.get("email", ""))
        pair = container.store.find_student_homework_result(email)
        if not pair:
            return JSONResponse({"error": "No homework review found for this email yet."}, status_code=404)
        job, res = pair
        return JSONResponse({"jobId": job.id, "classProfile": job.class_profile, "result": res.model_dump()})

    # ---------- standalone homework report (linked from CSV) ----------
    async def api_homework_report_page(req: Request) -> Response:
        job_id = req.path_params["job_id"]
        idx = int(req.path_params["index"])
        job = container.store.get_homework_job(job_id)
        if not job:
            return HTMLResponse("<h1>Report not found</h1>", status_code=404)
        item = next((r for r in job.results if r.index == idx), None)
        if not item:
            return HTMLResponse("<h1>Student report not found</h1>", status_code=404)

        strengths_li = "".join(f"<li>{html.escape(s)}</li>" for s in item.strengths) or "<li>—</li>"
        gaps_li = "".join(f"<li>{html.escape(g)}</li>" for g in item.gaps) or "<li>None flagged</li>"
        body = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Homework Review — {html.escape(item.email)}</title><link rel="stylesheet" href="/style.css"></head>
<body><header><h1>Homework Review</h1><span class="badge badge-{html.escape(item.card)}">{html.escape(item.card.upper())} CARD</span></header>
<main><section class="card"><h2>Repository</h2>
<p><b>Student:</b> {html.escape(item.email)}<br>
<b>Repo:</b> <a href="{html.escape(item.repo_url)}" target="_blank">{html.escape(item.repo_url)}</a><br>
<b>Status:</b> {html.escape(item.card_reason)} · README: {item.readme_length} chars</p>
<h3>Review Summary</h3><p>{html.escape(item.review_summary)}</p>
<h3>Strengths</h3><ul>{strengths_li}</ul>
<h3>Gaps / Suggestions</h3><ul>{gaps_li}</ul>
<h3>Comparison with Class</h3><p>{html.escape(item.class_comparison)}</p>
</section></main></body></html>"""
        return HTMLResponse(body)

    # ---------- lecturer API ----------
    async def api_teacher_state(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Lecturer key missing or invalid."}, status_code=401)
        active = container.attendance.get_active_session()
        sessions = container.store.list_sessions()
        past = [
            {"id": s.id, "title": s.title, "openedAt": s.opened_at, "closedAt": s.closed_at, "count": len(s.attendance)}
            for s in sessions
            if not s.is_open
        ]
        poll = container.store.get_latest_poll()
        comments = container.store.list_comments(include_hidden=True)
        reports = container.store.list_lecture_reports(limit=5)
        hw_job = container.store.get_latest_homework_job()
        webhook = container.store.get_setting("sheets_webhook_url", cfg.google_sheets_webhook_url)

        session_dto = None
        if active:
            session_dto = active.model_dump()
            if active.photo_eval:
                session_dto["photoUrl"] = f"/uploads/{active.photo_eval.photo_filename}?key={cfg.teacher_key}&v={len(active.photo_eval.boxes)}"

        return JSONResponse(
            {
                "session": session_dto,
                "pastSessions": past,
                "rosterSize": container.roster.roster_size(),
                "geminiAvailable": container.llm.is_available,
                "sheetsWebhookConfigured": bool(webhook),
                "lanUrl": _base_url(req),
                "commentsLive": container.engagement.is_live_enabled(),
                "comments": [
                    {
                        "id": c.id,
                        "text": c.text,
                        "author": "Anonymous" if c.anonymous else f"{c.author_name} ({c.email})",
                        "votes": len(c.upvotes),
                        "answered": c.answered,
                        "hidden": c.hidden,
                        "createdAt": c.created_at,
                    }
                    for c in comments
                ],
                "poll": (
                    {
                        "id": poll.id,
                        "question": poll.question,
                        "options": poll.options,
                        "isOpen": poll.is_open,
                        "counts": poll.counts(),
                        **container.engagement.poll_participation(poll),
                    }
                    if poll
                    else None
                ),
                "lectureReports": [r.model_dump() for r in reports],
                "homeworkJob": hw_job.model_dump() if hw_job else None,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def api_teacher_qr(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Lecturer key missing or invalid."}, status_code=401)
        token, code, ms_left = container.qr.current_token()
        student_base = _base_url(req)
        link = f"{student_base}/?t={token}"
        svg = container.qr.render_svg(link)
        return JSONResponse(
            {"svg": svg, "code": code, "link": link, "studentUrl": student_base, "msLeft": ms_left},
            headers={"Cache-Control": "no-store"},
        )

    async def api_teacher_roster_upload(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            ctype = req.headers.get("content-type", "")
            if "multipart/form-data" in ctype:
                form = await req.form()
                upload = form.get("file")
                if upload is None:
                    raise ServiceError("Choose a CSV file first.", 400)
                raw = await upload.read()
                text = container.exporter.decode_table_upload(raw, getattr(upload, "filename", "") or "")
                count = container.roster.import_csv(text)
            else:
                body = await _json_body(req)
                if body.get("sheetUrl"):
                    count = await container.roster.import_from_google_sheet_url(str(body["sheetUrl"]))
                else:
                    count = container.roster.import_csv(str(body.get("csvText", "")))
            container.bus.publish("roster_updated", {"count": count})
            return JSONResponse({"ok": True, "count": count})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_session_open(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        s = container.attendance.open_session(str(body.get("title", "")))
        return JSONResponse({"ok": True, "sessionId": s.id})

    async def api_teacher_session_close(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        container.attendance.close_session()
        return JSONResponse({"ok": True})

    async def api_teacher_att_add(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        try:
            rec = container.attendance.manual_add(str(body.get("email", "")), str(body.get("name", "")))
            return JSONResponse({"ok": True, "record": rec.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_att_approve(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        try:
            container.attendance.approve_pending(str(body.get("email", "")))
            return JSONResponse({"ok": True})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_att_remove(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        container.attendance.remove_student(str(body.get("email", "")))
        return JSONResponse({"ok": True})

    async def api_teacher_att_photo(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            form = await req.form()
            photo = form.get("photo")
            if photo is None:
                raise ServiceError("Upload a classroom photo first.", 400)
            provider = str(form.get("provider", "auto"))
            raw = await photo.read()
            ev = await container.attendance.evaluate_photo(raw, provider=provider)
            return JSONResponse({"ok": True, "photoEval": ev.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_att_boxes(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        try:
            boxes = [BoundingBox(**b) for b in (body.get("boxes") or [])]
            ev = container.attendance.update_boxes(boxes)
            return JSONResponse({"ok": True, "photoEval": ev.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_challenge_toggle(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        try:
            container.attendance.trigger_challenge(bool(body.get("active", True)))
            return JSONResponse({"ok": True})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_challenge_resolve(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        try:
            container.attendance.resolve_collision(int(body.get("boxId", 0)), str(body.get("keepEmail", "")))
            return JSONResponse({"ok": True})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_comments_mode(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        enabled = container.engagement.set_live_enabled(bool(body.get("live", True)))
        return JSONResponse({"ok": True, "live": enabled})

    async def api_teacher_comment_flag(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        action = req.path_params["flag"]
        try:
            if action == "answered":
                container.engagement.toggle_answered(str(body.get("id", "")))
            elif action == "hide":
                container.engagement.toggle_hidden(str(body.get("id", "")))
            else:
                return JSONResponse({"error": "Unknown comment action"}, status_code=404)
            return JSONResponse({"ok": True})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_poll(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        try:
            poll = container.engagement.create_poll(
                str(body.get("question", "")),
                [str(o) for o in (body.get("options") or [])],
            )
            return JSONResponse({"ok": True, "pollId": poll.id})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_poll_close(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        container.engagement.close_poll()
        return JSONResponse({"ok": True})

    async def api_teacher_lecture_analyze(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            ctype = req.headers.get("content-type", "")
            if "multipart/form-data" in ctype:
                form = await req.form()
                file_obj = form.get("file")
                if file_obj is None:
                    raise ServiceError("Upload a transcript or short media clip.", 400)
                raw = await file_obj.read()
                fname = getattr(file_obj, "filename", "lecture.txt") or "lecture.txt"
                f_type = getattr(file_obj, "content_type", "") or ""
                if f_type.startswith(("audio/", "video/")) or fname.lower().endswith((".mp3", ".wav", ".m4a", ".mp4", ".webm")):
                    mime = f_type if f_type.startswith(("audio/", "video/")) else "video/mp4"
                    rep = await container.lecture_coach.analyze_media(raw, fname, mime)
                else:
                    rep = await container.lecture_coach.analyze_transcript(raw, fname)
            else:
                body = await _json_body(req)
                raw_txt = str(body.get("transcript", "")).encode("utf-8")
                fname = str(body.get("filename", "pasted-transcript.txt"))
                rep = await container.lecture_coach.analyze_transcript(raw_txt, fname)
            return JSONResponse({"ok": True, "report": rep.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_homework_batch(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            ctype = req.headers.get("content-type", "")
            rubric = ""
            max_repos = 15
            def _parse_max_repos(raw_val: object) -> int:
                try:
                    return max(1, min(100, int(str(raw_val or 15).strip())))
                except ValueError:
                    return 15

            if "multipart/form-data" in ctype:
                form = await req.form()
                rubric = str(form.get("rubric", ""))
                max_repos = _parse_max_repos(form.get("maxRepos", 15))
                file_obj = form.get("file")
                if file_obj is None:
                    raise ServiceError("Upload a CSV or XLSX file of repository submissions.", 400)
                raw = await file_obj.read()
                text = container.exporter.decode_table_upload(raw, getattr(file_obj, "filename", "") or "")
                subs = container.homework.parse_submissions_input(text)
            else:
                body = await _json_body(req)
                rubric = str(body.get("rubric", ""))
                max_repos = _parse_max_repos(body.get("maxRepos", 15))
                if body.get("sheetUrl"):
                    subs = await container.homework.load_from_google_sheet_url(str(body["sheetUrl"]))
                else:
                    subs = container.homework.parse_submissions_input(str(body.get("rawText", "")))
            job = container.homework.start_batch_job(subs, rubric=rubric, max_repos=max_repos)
            return JSONResponse({"ok": True, "job": job.model_dump()})
        except Exception as exc:
            return _err(exc)

    async def api_teacher_homework_export(req: Request) -> Response:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        job = container.store.get_homework_job(req.path_params["job_id"])
        if not job:
            return JSONResponse({"error": "Job not found."}, status_code=404)
        csv_bytes = container.homework.export_job_csv(job, base_url=_base_url(req))
        return Response(
            csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="homework_reviews.csv"'},
        )

    async def api_teacher_export_csv(req: Request) -> Response:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        sessions = container.store.list_sessions()
        comments = container.store.list_comments(include_hidden=True)
        students = container.store.list_students()
        payload = container.exporter.to_csv(sessions, comments, students)
        return Response(
            payload,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="attendance.csv"'},
        )

    async def api_teacher_export_xlsx(req: Request) -> Response:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        sessions = container.store.list_sessions()
        comments = container.store.list_comments(include_hidden=True)
        students = container.store.list_students()
        payload = container.exporter.to_xlsx(sessions, comments, students)
        return Response(
            payload,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="attendance.xlsx"'},
        )

    async def api_teacher_sheets_webhook(req: Request) -> JSONResponse:
        if not _is_teacher(req):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        body = await _json_body(req)
        url = str(body.get("webhookUrl", "")).strip()
        container.store.set_setting("sheets_webhook_url", url)
        return JSONResponse({"ok": True, "configured": bool(url)})

    routes = [
        Route("/", page_student, methods=["GET"]),
        Route("/teacher", page_teacher, methods=["GET"]),
        Route("/style.css", page_css, methods=["GET"]),
        Route("/uploads/{filename:str}", serve_upload, methods=["GET"]),
        Route("/api/events", sse_events, methods=["GET"]),
        # Student API
        Route("/api/state", api_student_state, methods=["GET"]),
        Route("/api/roster/search", api_roster_search, methods=["GET"]),
        Route("/api/ticket", api_ticket, methods=["POST"]),
        Route("/api/attend", api_attend, methods=["POST"]),
        Route("/api/challenge/claim", api_challenge_claim, methods=["POST"]),
        Route("/api/comment", api_comment, methods=["POST"]),
        Route("/api/comment/upvote", api_comment_upvote, methods=["POST"]),
        Route("/api/vote", api_vote, methods=["POST"]),
        Route("/api/homework/my", api_homework_my, methods=["GET"]),
        Route("/api/homework/report/{job_id:str}/{index:int}", api_homework_report_page, methods=["GET"]),
        # Lecturer API
        Route("/api/teacher/state", api_teacher_state, methods=["GET"]),
        Route("/api/teacher/qr", api_teacher_qr, methods=["GET"]),
        Route("/api/teacher/roster/upload", api_teacher_roster_upload, methods=["POST"]),
        Route("/api/teacher/session/open", api_teacher_session_open, methods=["POST"]),
        Route("/api/teacher/session/close", api_teacher_session_close, methods=["POST"]),
        Route("/api/teacher/attendance/add", api_teacher_att_add, methods=["POST"]),
        Route("/api/teacher/attendance/approve", api_teacher_att_approve, methods=["POST"]),
        Route("/api/teacher/attendance/remove", api_teacher_att_remove, methods=["POST"]),
        Route("/api/teacher/attendance/photo", api_teacher_att_photo, methods=["POST"]),
        Route("/api/teacher/attendance/boxes", api_teacher_att_boxes, methods=["POST"]),
        Route("/api/teacher/challenge/toggle", api_teacher_challenge_toggle, methods=["POST"]),
        Route("/api/teacher/challenge/resolve", api_teacher_challenge_resolve, methods=["POST"]),
        Route("/api/teacher/comments/mode", api_teacher_comments_mode, methods=["POST"]),
        Route("/api/teacher/comment/{flag:str}", api_teacher_comment_flag, methods=["POST"]),
        Route("/api/teacher/poll", api_teacher_poll, methods=["POST"]),
        Route("/api/teacher/poll/close", api_teacher_poll_close, methods=["POST"]),
        Route("/api/teacher/lecture/analyze", api_teacher_lecture_analyze, methods=["POST"]),
        Route("/api/teacher/homework/batch", api_teacher_homework_batch, methods=["POST"]),
        Route("/api/teacher/homework/export/{job_id:str}.csv", api_teacher_homework_export, methods=["GET"]),
        Route("/api/teacher/export.csv", api_teacher_export_csv, methods=["GET"]),
        Route("/api/teacher/export.xlsx", api_teacher_export_xlsx, methods=["GET"]),
        Route("/api/teacher/settings/sheets-webhook", api_teacher_sheets_webhook, methods=["POST"]),
    ]

    app = Starlette(routes=routes)
    app.state.container = container
    return app


app = create_app()
