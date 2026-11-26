"""Application configuration loaded from environment variables and defaults."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def _ensure_teacher_key(data_dir: Path) -> str:
    env_key = os.environ.get("TEACHER_KEY", "").strip()
    if env_key:
        return env_key
    key_file = data_dir / "teacher.key"
    data_dir.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_hex(4)
    key_file.write_text(generated, encoding="utf-8")
    return generated


@dataclass
class Settings:
    """Runtime settings for the Web-Based Teaching Tool."""

    base_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    host: str = field(default_factory=lambda: os.environ.get("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.environ.get("PORT", "8000")))
    public_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_URL", "").strip().rstrip("/"))
    data_dir: Path | None = None
    db_path: Path | None = None
    upload_dir: Path | None = None
    teacher_key: str = ""
    qr_secret: str = field(default_factory=lambda: os.environ.get("QR_SECRET", ""))
    gemini_api_key: str = field(default_factory=lambda: os.environ.get("GEMINI_API_KEY", "").strip())
    gemini_model: str = field(default_factory=lambda: os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview").strip())
    github_token: str = field(default_factory=lambda: os.environ.get("GITHUB_TOKEN", "").strip())
    google_sheets_webhook_url: str = field(
        default_factory=lambda: os.environ.get("GOOGLE_SHEETS_WEBHOOK_URL", "").strip()
    )
    qr_rotate_seconds: int = field(default_factory=lambda: int(os.environ.get("QR_ROTATE_SECONDS", "20")))
    tolerance_percent: float = field(default_factory=lambda: float(os.environ.get("TOLERANCE_PERCENT", "10.0")))

    def __post_init__(self) -> None:
        self.base_dir = Path(self.base_dir)
        if self.data_dir is None:
            self.data_dir = self.base_dir / "data"
        else:
            self.data_dir = Path(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        if self.db_path is None:
            self.db_path = self.data_dir / "teaching_tool.db"
        else:
            self.db_path = Path(self.db_path)

        if self.upload_dir is None:
            self.upload_dir = self.data_dir / "uploads"
        else:
            self.upload_dir = Path(self.upload_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True)

        if not self.teacher_key:
            self.teacher_key = _ensure_teacher_key(self.data_dir)
        if not self.qr_secret:
            self.qr_secret = f"cp-{self.teacher_key}-qr"
