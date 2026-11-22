"""Unit tests for HeadcountService and provider adapters."""

from __future__ import annotations

import pytest

from src.services.headcount_service import (
    GeminiVisionHeadcount,
    HeadcountService,
    OpenCVHogHeadcount,
    prepare_image,
)
from tests.conftest import FakeLLMProvider, make_test_jpeg


def test_prepare_image_applies_exif_transpose() -> None:
    # 400x200 image with EXIF Orientation=6 (90-degree clockwise) -> becomes 200x400 after transpose
    raw = make_test_jpeg(400, 200, exif_rotate=6)
    jpeg_bytes, w, h = prepare_image(raw, max_width=1600)
    assert len(jpeg_bytes) > 0
    assert (w, h) == (200, 400)


@pytest.mark.anyio
async def test_gemini_vision_headcount_normalizes_boxes() -> None:
    llm = FakeLLMProvider(
        available=True,
        image_response='```json\n{"boxes": [[100, 200, 500, 400], [50, 50, 50, 60]]}\n```',
    )
    detector = GeminiVisionHeadcount(llm)
    boxes = await detector.detect_people(make_test_jpeg(), 320, 240)
    # Zero-height degenerate second box is filtered out
    assert len(boxes) == 1
    b = boxes[0]
    assert b.id == 1
    assert b.x == 0.2 and b.y == 0.1 and b.w == 0.2 and b.h == 0.4

    llm_dict_list = FakeLLMProvider(
        available=True,
        image_response='[{"box_2d": [100, 200, 500, 400]}]',
    )
    boxes_dict = await GeminiVisionHeadcount(llm_dict_list).detect_people(make_test_jpeg(), 320, 240)
    assert len(boxes_dict) == 1 and boxes_dict[0].x == 0.2


@pytest.mark.anyio
async def test_opencv_hog_and_auto_selection() -> None:
    llm_off = FakeLLMProvider(available=False)
    svc = HeadcountService(llm_off, enable_torchvision=False)
    assert svc.choose_provider("auto").name == "opencv_hog"

    _, provider_name, boxes, latency_ms = await svc.count(make_test_jpeg(320, 240), requested_provider="opencv_hog")
    assert provider_name == "opencv_hog"
    assert isinstance(boxes, list)
    assert latency_ms >= 0

    llm_on = FakeLLMProvider(available=True)
    svc_on = HeadcountService(llm_on, enable_torchvision=False)
    assert svc_on.choose_provider("auto").name == "gemini"
    _, p2, boxes2, _ = await svc_on.count(make_test_jpeg(320, 240), requested_provider="auto")
    assert p2 == "gemini"
    assert len(boxes2) == 2

    svc_tv = HeadcountService(llm_on, enable_torchvision=True)
    if "torchvision" in svc_tv.providers:
        assert svc_tv.choose_provider("auto").name == "torchvision"

    # Ensure OpenCVHogHeadcount standalone works directly
    hog = OpenCVHogHeadcount()
    assert await hog.detect_people(b"not-an-image", 10, 10) == []
