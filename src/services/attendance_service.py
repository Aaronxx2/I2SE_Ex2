"""Attendance session lifecycle, QR check-in, photo discrepancy & pigeonhole Challenge."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Awaitable, Callable

from src.events import EventBus
from src.models import (
    AttendanceRecord,
    AttendanceSession,
    BoundingBox,
    PhotoEvaluation,
    ServiceError,
    utc_now_iso,
)
from src.services.headcount_service import HeadcountService
from src.services.qr_service import QRTokenService
from src.services.roster_service import RosterService
from src.storage.sqlite_store import SQLiteStore


class AttendanceService:
    """Coordinates student attendance check-ins, photo verification, and Challenge resolution."""

    def __init__(
        self,
        store: SQLiteStore,
        roster: RosterService,
        qr: QRTokenService,
        headcount: HeadcountService,
        bus: EventBus,
        upload_dir: Path,
        tolerance_percent: float = 10.0,
        sheets_hook: Callable[[dict], Awaitable[bool]] | None = None,
    ) -> None:
        self.store = store
        self.roster = roster
        self.qr = qr
        self.headcount = headcount
        self.bus = bus
        self.upload_dir = Path(upload_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.tolerance_percent = tolerance_percent
        self.sheets_hook = sheets_hook

    def get_active_session(self) -> AttendanceSession | None:
        return self.store.get_active_session()

    def open_session(self, title: str = "") -> AttendanceSession:
        existing = self.store.get_active_session()
        if existing:
            return existing
        now = utc_now_iso()
        session = self.store.create_session(title.strip() or f"Lecture {now[:10]}", now)
        self.bus.publish("session_opened", {"session_id": session.id})
        return session

    def _delete_session_photo(self, session: AttendanceSession) -> None:
        if session.photo_eval and session.photo_eval.photo_filename:
            target = self.upload_dir / Path(session.photo_eval.photo_filename).name
            if target.exists():
                target.unlink(missing_ok=True)

    def close_session(self) -> AttendanceSession | None:
        active = self.store.get_active_session()
        if not active:
            return None
        # Privacy-by-design: delete temporary classroom photograph once session concludes.
        self._delete_session_photo(active)
        closed = self.store.close_session(active.id, utc_now_iso())
        self.bus.publish("session_closed", {"session_id": active.id})
        return closed

    def _schedule_sheets_sync(self, session: AttendanceSession, record: AttendanceRecord) -> None:
        if not self.sheets_hook:
            return
        payload = {
            "session_id": session.id,
            "session_title": session.title,
            "email": record.email,
            "name": record.name,
            "status": record.status,
            "verified": record.verified,
            "source": record.source,
            "checked_in_at": record.checked_in_at,
        }
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.sheets_hook(payload))
        except RuntimeError:
            pass

    def check_in(
        self,
        *,
        email: str,
        name: str = "",
        token: str = "",
        device_id: str = "",
        typed: bool = False,
    ) -> dict:
        session = self.store.get_active_session()
        if not session:
            raise ServiceError("No session is open right now.", 400)

        student, is_listed = self.roster.resolve_email(email, fallback_name=name)
        existing = next((a for a in session.attendance if a.email == student.email), None)
        if existing and existing.status != "removed":
            return {"ok": True, "already": True, "record": existing}

        has_ticket = bool(device_id and self.qr.consume_ticket(device_id))
        if not has_ticket and not self.qr.is_token_valid(token):
            raise ServiceError("This code has expired. Scan the QR code on the screen again.", 400)

        if device_id and any(
            a.device_id == device_id and a.email != student.email and a.status != "removed"
            for a in session.attendance
        ):
            raise ServiceError("This phone already checked in another student in this session.", 409)

        status = "present" if is_listed else "pending"
        verified = "unverified" if session.challenge_active else "auto"
        record = AttendanceRecord(
            session_id=session.id,
            email=student.email,
            name=student.full_name,
            status=status,
            source="code" if typed else "qr",
            device_id=device_id,
            checked_in_at=utc_now_iso(),
            verified=verified,  # type: ignore[arg-type]
        )
        self.store.record_attendance(record)
        self._schedule_sheets_sync(session, record)
        self.bus.publish("attendance_updated", {"session_id": session.id})
        return {"ok": True, "already": False, "record": record}

    def manual_add(self, email: str, name: str = "") -> AttendanceRecord:
        session = self.store.get_active_session()
        if not session:
            raise ServiceError("Open a session first.", 400)
        student, _ = self.roster.resolve_email(email, fallback_name=name)
        record = AttendanceRecord(
            session_id=session.id,
            email=student.email,
            name=student.full_name,
            status="present",
            source="manual",
            verified="manual",
        )
        self.store.record_attendance(record)
        self._schedule_sheets_sync(session, record)
        self.bus.publish("attendance_updated", {"session_id": session.id})
        return record

    def approve_pending(self, email: str) -> None:
        session = self.store.get_active_session()
        if not session:
            raise ServiceError("No active session.", 400)
        norm = self.roster.normalize_email(email)
        self.store.update_attendance_fields(session.id, norm, status="present")
        self.bus.publish("attendance_updated", {"session_id": session.id})

    def remove_student(self, email: str) -> None:
        session = self.store.get_active_session()
        if not session:
            return
        self.store.delete_attendance(session.id, self.roster.normalize_email(email))
        self._recompute_challenge_states(session.id)
        self.bus.publish("attendance_updated", {"session_id": session.id})

    async def evaluate_photo(self, raw_bytes: bytes, provider: str = "auto") -> PhotoEvaluation:
        session = self.store.get_active_session()
        if not session:
            raise ServiceError("Open a session before uploading a classroom photo.", 400)

        jpeg_bytes, provider_name, boxes, latency_ms = await self.headcount.count(raw_bytes, provider)
        filename = f"session_{session.id}.jpg"
        (self.upload_dir / filename).write_bytes(jpeg_bytes)

        checked_in = sum(1 for a in session.attendance if a.status in ("present", "pending"))
        detected = len(boxes)
        diff_abs = abs(checked_in - detected)
        denom = max(1, detected, checked_in)
        diff_pct = round(100.0 * diff_abs / denom, 1)
        allowed_gap = max(2, int(round(max(detected, checked_in) * (self.tolerance_percent / 100.0))))

        evaluation = PhotoEvaluation(
            photo_filename=filename,
            provider=provider_name,
            detected_count=detected,
            boxes=boxes,
            created_at=utc_now_iso(),
            discrepancy_abs=diff_abs,
            discrepancy_pct=diff_pct,
            needs_challenge=(diff_abs > allowed_gap),
            latency_ms=latency_ms,
        )
        self.store.save_photo_eval(session.id, evaluation)
        self.bus.publish("photo_evaluated", {"session_id": session.id, "detected": detected})
        return evaluation

    def update_boxes(self, boxes: list[BoundingBox]) -> PhotoEvaluation:
        session = self.store.get_active_session()
        if not session or not session.photo_eval:
            raise ServiceError("No evaluated photo for the active session.", 400)
        reindexed = [
            BoundingBox(id=i + 1, x=b.x, y=b.y, w=b.w, h=b.h, confidence=b.confidence)
            for i, b in enumerate(boxes)
        ]
        checked_in = sum(1 for a in session.attendance if a.status in ("present", "pending"))
        detected = len(reindexed)
        diff_abs = abs(checked_in - detected)
        denom = max(1, detected, checked_in)
        allowed_gap = max(2, int(round(max(detected, checked_in) * (self.tolerance_percent / 100.0))))
        updated = session.photo_eval.model_copy(
            update={
                "boxes": reindexed,
                "detected_count": detected,
                "discrepancy_abs": diff_abs,
                "discrepancy_pct": round(100.0 * diff_abs / denom, 1),
                "needs_challenge": diff_abs > allowed_gap,
            }
        )
        self.store.save_photo_eval(session.id, updated)
        self._recompute_challenge_states(session.id)
        self.bus.publish("photo_evaluated", {"session_id": session.id})
        return updated

    def trigger_challenge(self, active: bool) -> None:
        session = self.store.get_active_session()
        if not session:
            raise ServiceError("No active session.", 400)
        if active and not session.photo_eval:
            raise ServiceError("Upload and analyze a classroom photo before starting Challenge mode.", 400)
        self.store.set_challenge_active(session.id, active)
        self._recompute_challenge_states(session.id)
        self.bus.publish("challenge_toggled", {"session_id": session.id, "active": active})

    def claim_box(self, email: str, box_id: int | None) -> AttendanceRecord:
        session = self.store.get_active_session()
        if not session or not session.challenge_active:
            raise ServiceError("Challenge mode is not active right now.", 400)
        norm = self.roster.normalize_email(email)
        rec = next((a for a in session.attendance if a.email == norm and a.status != "removed"), None)
        if not rec:
            raise ServiceError("Mark attendance first before claiming your spot in the photo.", 400)

        target_box = 0 if (box_id is None or box_id <= 0) else int(box_id)
        if target_box > 0:
            valid_ids = {b.id for b in (session.photo_eval.boxes if session.photo_eval else [])}
            if target_box not in valid_ids:
                raise ServiceError("Selected seat box does not exist in this photo.", 400)

        # Resetting verified to 'unverified' lets _recompute_challenge_states re-evaluate collisions.
        self.store.update_attendance_fields(
            session.id,
            norm,
            claimed_box_id=target_box,
            verified="unverified",
        )
        self._recompute_challenge_states(session.id)
        self.bus.publish("challenge_updated", {"session_id": session.id})
        updated_session = self.store.get_session(session.id)
        assert updated_session is not None
        return next(a for a in updated_session.attendance if a.email == norm)

    def resolve_collision(self, box_id: int, keep_email: str) -> None:
        session = self.store.get_active_session()
        if not session:
            raise ServiceError("No active session.", 400)
        winner = self.roster.normalize_email(keep_email)
        claimants = [a for a in session.attendance if a.claimed_box_id == box_id]
        if not any(a.email == winner for a in claimants):
            raise ServiceError("Chosen student did not claim this box.", 400)
        for rec in claimants:
            if rec.email == winner:
                self.store.update_attendance_fields(
                    session.id, rec.email, claimed_box_id=box_id, verified="manual"
                )
            else:
                self.store.update_attendance_fields(
                    session.id, rec.email, claimed_box_id=None, verified="unverified"
                )
        self._recompute_challenge_states(session.id)
        self.bus.publish("challenge_updated", {"session_id": session.id})

    def _recompute_challenge_states(self, session_id: int) -> None:
        session = self.store.get_session(session_id)
        if not session:
            return
        claims: dict[int, int] = {}
        for a in session.attendance:
            if a.status != "removed" and a.claimed_box_id and a.claimed_box_id > 0:
                claims[a.claimed_box_id] = claims.get(a.claimed_box_id, 0) + 1

        for a in session.attendance:
            if a.verified == "manual":
                continue
            if a.claimed_box_id and a.claimed_box_id > 0:
                new_ver = "claimed" if claims.get(a.claimed_box_id, 0) == 1 else "collision"
            elif a.claimed_box_id == 0:
                new_ver = "unverified"
            else:
                new_ver = "unverified" if session.challenge_active else "auto"
            if new_ver != a.verified:
                self.store.update_attendance_fields(session_id, a.email, verified=new_ver)
