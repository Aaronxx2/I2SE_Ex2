"""Live/offline student comments and on-the-spot KISS polls (Features 2 & 3)."""

from __future__ import annotations

import uuid

from src.events import EventBus
from src.models import Comment, Poll, ServiceError, utc_now_iso
from src.services.roster_service import RosterService
from src.storage.sqlite_store import SQLiteStore


class EngagementService:
    """Manages student comments (with live ON/OFF toggle) and lecturer KISS polls."""

    LIVE_KEY = "comments_live"

    def __init__(self, store: SQLiteStore, roster: RosterService, bus: EventBus) -> None:
        self.store = store
        self.roster = roster
        self.bus = bus

    def is_live_enabled(self) -> bool:
        return self.store.get_setting(self.LIVE_KEY, "1") == "1"

    def set_live_enabled(self, enabled: bool) -> bool:
        self.store.set_setting(self.LIVE_KEY, "1" if enabled else "0")
        self.bus.publish("comments_mode", {"live_enabled": enabled})
        return enabled

    def add_comment(self, email: str, name: str, text: str, anonymous: bool = False) -> Comment:
        student, _ = self.roster.resolve_email(email, fallback_name=name)
        cleaned = text.strip()[:500]
        if not cleaned:
            raise ServiceError("Write a comment or suggestion first.", 400)
        active = self.store.get_active_session()
        comment = Comment(
            id=str(uuid.uuid4()),
            session_id=active.id if active else None,
            email=student.email,
            author_name=student.full_name,
            text=cleaned,
            anonymous=bool(anonymous),
            created_at=utc_now_iso(),
        )
        self.store.add_comment(comment)
        self.bus.publish("comment_added", {"id": comment.id})
        return comment

    def upvote_comment(self, comment_id: str, email: str) -> None:
        student, _ = self.roster.resolve_email(email)
        if not self.store.add_comment_upvote(comment_id, student.email):
            raise ServiceError("Comment not found.", 404)
        self.bus.publish("comment_upvoted", {"id": comment_id})

    def toggle_answered(self, comment_id: str) -> None:
        if not self.store.toggle_comment_flag(comment_id, "answered"):
            raise ServiceError("Comment not found.", 404)
        self.bus.publish("comment_updated", {"id": comment_id})

    def toggle_hidden(self, comment_id: str) -> None:
        if not self.store.toggle_comment_flag(comment_id, "hidden"):
            raise ServiceError("Comment not found.", 404)
        self.bus.publish("comment_updated", {"id": comment_id})

    def create_poll(self, question: str, options: list[str]) -> Poll:
        q = question.strip()[:240]
        opts = [o.strip()[:120] for o in options if o and o.strip()][:4]
        if not q or len(opts) < 2:
            raise ServiceError("A poll requires a question and 2 to 4 answer options.", 400)
        current = self.store.get_latest_poll()
        if current and current.is_open:
            self.store.close_poll(current.id)
        poll = Poll(id=str(uuid.uuid4()), question=q, options=opts, is_open=True, created_at=utc_now_iso())
        self.store.save_poll(poll)
        self.bus.publish("poll_created", {"id": poll.id})
        return poll

    def vote(self, email: str, option_index: int) -> None:
        student, _ = self.roster.resolve_email(email)
        poll = self.store.get_latest_poll()
        if not poll or not poll.is_open:
            raise ServiceError("No poll is currently open.", 400)
        if student.email in poll.votes:
            raise ServiceError("You already voted in this poll.", 409)
        if not isinstance(option_index, int) or option_index < 0 or option_index >= len(poll.options):
            raise ServiceError("Invalid answer option.", 400)
        self.store.cast_poll_vote(poll.id, student.email, option_index)
        self.bus.publish("poll_voted", {"id": poll.id})

    def close_poll(self) -> None:
        poll = self.store.get_latest_poll()
        if poll and poll.is_open:
            self.store.close_poll(poll.id)
            self.bus.publish("poll_closed", {"id": poll.id})

    def poll_participation(self, poll: Poll) -> dict[str, int | float | str | None]:
        """Compute poll response rate against checked-in class size (or roster size fallback)."""
        total_votes = len(poll.votes)
        active = self.store.get_active_session()
        present_count = sum(1 for a in (active.attendance if active else []) if a.status != "removed")
        roster_count = self.roster.roster_size()
        if present_count > 0:
            class_size, basis = present_count, "present"
        elif roster_count > 0:
            class_size, basis = roster_count, "roster"
        else:
            class_size, basis = 0, "none"
        pct = round(min(100.0, (100.0 * total_votes) / class_size), 1) if class_size > 0 else None
        return {
            "totalVotes": total_votes,
            "classSize": class_size,
            "classBasis": basis,
            "responseRatePct": pct,
        }
