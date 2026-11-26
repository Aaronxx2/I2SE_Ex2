"""Domain models for the Web-Based Teaching Tool."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class ServiceError(ValueError):
    """Domain error carrying an HTTP-appropriate status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class Student(BaseModel):
    """Registered course student identified by normalized email."""

    email: str
    first_name: str = ""
    last_name: str = ""
    full_name: str = ""
    group_name: str = ""


class BoundingBox(BaseModel):
    """Normalized [0..1] person detection bounding box (no identity stored)."""

    id: int
    x: float
    y: float
    w: float
    h: float
    confidence: float = 0.9


class PhotoEvaluation(BaseModel):
    """Headcount result for a single classroom verification photo."""

    photo_filename: str
    provider: str
    detected_count: int
    boxes: list[BoundingBox] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    discrepancy_abs: int = 0
    discrepancy_pct: float = 0.0
    needs_challenge: bool = False
    latency_ms: int = 0


class AttendanceRecord(BaseModel):
    """Single student attendance entry for a class session."""

    session_id: int
    email: str
    name: str
    status: Literal["present", "pending", "removed"] = "present"
    source: str = "qr"
    device_id: str = ""
    checked_in_at: str = Field(default_factory=utc_now_iso)
    claimed_box_id: int | None = None
    verified: Literal["auto", "claimed", "collision", "unverified", "manual"] = "auto"


class AttendanceSession(BaseModel):
    """Classroom lecture session containing attendance and optional photo evaluation."""

    id: int
    title: str = ""
    opened_at: str = Field(default_factory=utc_now_iso)
    closed_at: str | None = None
    is_open: bool = True
    challenge_active: bool = False
    photo_eval: PhotoEvaluation | None = None
    attendance: list[AttendanceRecord] = Field(default_factory=list)


class Comment(BaseModel):
    """Student real-time or offline-queued comment/suggestion."""

    id: str
    session_id: int | None = None
    email: str
    author_name: str
    text: str
    anonymous: bool = False
    created_at: str = Field(default_factory=utc_now_iso)
    upvotes: list[str] = Field(default_factory=list)
    answered: bool = False
    hidden: bool = False


class Poll(BaseModel):
    """Lecturer on-the-spot KISS multiple-choice poll."""

    id: str
    question: str
    options: list[str]
    votes: dict[str, int] = Field(default_factory=dict)
    is_open: bool = True
    created_at: str = Field(default_factory=utc_now_iso)

    def counts(self) -> list[int]:
        """Compute vote count per option index."""
        totals = [0] * len(self.options)
        for idx in self.votes.values():
            if 0 <= idx < len(totals):
                totals[idx] += 1
        return totals


class LectureReport(BaseModel):
    """Lecturer-oriented analysis and coaching feedback for a recorded lecture."""

    id: str
    source_name: str
    created_at: str = Field(default_factory=utc_now_iso)
    duration_estimate: str = ""
    provider: str = "gemini"
    timeline: list[dict[str, str]] = Field(default_factory=list)
    lecturer_feedback: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list)
    delivery_metrics: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    asr_quality_note: str = ""
    raw_markdown: str = ""


class RepoCheckResult(BaseModel):
    """Automated check and comparative LLM review for one student repository."""

    index: int = 0
    email: str
    repo_url: str
    owner: str = ""
    repo: str = ""
    reachable: bool = False
    http_status: int = 0
    has_readme: bool = False
    readme_length: int = 0
    has_tests: bool = False
    has_docs: bool = False
    extra_materials: str = ""
    card: Literal["green", "yellow", "red"] = "red"
    card_reason: str = ""
    review_summary: str = ""
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    class_comparison: str = ""


class BatchHomeworkJob(BaseModel):
    """Asynchronous batch review job across all student submissions."""

    id: str
    created_at: str = Field(default_factory=utc_now_iso)
    status: Literal["running", "done", "failed"] = "running"
    total: int = 0
    completed: int = 0
    rubric: str = ""
    class_profile: dict[str, Any] = Field(default_factory=dict)
    results: list[RepoCheckResult] = Field(default_factory=list)
    error: str = ""
