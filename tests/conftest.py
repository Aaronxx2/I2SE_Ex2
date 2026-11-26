"""Shared pytest fixtures for the Ex2 test suite."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from starlette.testclient import TestClient

from src.app import create_app
from src.config import Settings
from src.events import EventBus
from src.services.llm_client import LLMProvider
from src.storage.sqlite_store import SQLiteStore


class FakeLLMProvider(LLMProvider):
    """Deterministic mock LLMProvider for unit and integration tests."""

    def __init__(
        self,
        *,
        available: bool = True,
        text_response: str = "{}",
        image_response: str = '{"boxes": [[100, 100, 300, 200], [100, 300, 300, 400]]}',
        media_response: str = "{}",
    ) -> None:
        self._available = available
        self.text_response = text_response
        self.image_response = image_response
        self.media_response = media_response
        self.calls: list[str] = []

    @property
    def is_available(self) -> bool:
        return self._available

    async def generate_text(self, system: str, prompt: str, *, json_mode: bool = False) -> str:
        self.calls.append("generate_text")
        return self.text_response

    async def analyze_image(
        self, prompt: str, image_bytes: bytes, mime_type: str = "image/jpeg", *, json_mode: bool = True
    ) -> str:
        self.calls.append("analyze_image")
        return self.image_response

    async def analyze_media(self, system: str, prompt: str, media_bytes: bytes, mime_type: str) -> str:
        self.calls.append("analyze_media")
        return self.media_response


def make_test_jpeg(width: int = 320, height: int = 240, *, exif_rotate: int = 0) -> bytes:
    """Create a valid in-memory JPEG image, optionally with an EXIF Orientation tag."""
    img = Image.new("RGB", (width, height), color=(240, 240, 240))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, 120, 180], fill=(40, 90, 160))
    exif = img.getexif()
    if exif_rotate:
        exif[274] = exif_rotate  # 274 = EXIF Orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        base_dir=Path(__file__).resolve().parent.parent,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "test.db",
        upload_dir=tmp_path / "data" / "uploads",
        teacher_key="testkey99",
        qr_secret="test-secret-key",
        gemini_api_key="",
        qr_rotate_seconds=20,
        tolerance_percent=10.0,
    )


@pytest.fixture
def store(test_settings: Settings) -> SQLiteStore:
    s = SQLiteStore(test_settings.db_path)
    yield s
    s.close()


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


@pytest.fixture
def client(test_settings: Settings) -> TestClient:
    app = create_app(test_settings, llm=FakeLLMProvider(available=True))
    with TestClient(app) as c:
        yield c
    app.state.container.store.close()
