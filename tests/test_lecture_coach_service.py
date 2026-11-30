"""Unit tests for LectureCoachService (Zoom JSON parsing, metrics, LLM & fallback)."""

from __future__ import annotations

import json

import pytest

from src.services.lecture_coach_service import LectureCoachService
from tests.conftest import FakeLLMProvider


ZOOM_SAMPLE = json.dumps(
    {
        "status": True,
        "result": {
            "dataList": [
                {"itemId": "1", "startTime": "00:00:05.000", "endTime": "00:00:15.000", "text": "- - -", "userName": "Boaz"},
                {"itemId": "2", "startTime": "00:01:00.000", "endTime": "00:02:00.000", "text": "Today we plan Assignment 2 KISS attendance design.", "userName": "Boaz"},
                {"itemId": "3", "startTime": "00:02:05.000", "endTime": "00:03:10.000", "text": "I will remove the ID column from the student CSV right after class.", "userName": "Boaz"},
            ]
        },
    }
).encode("utf-8")


@pytest.mark.anyio
async def test_parse_zoom_json_and_gemini_coaching(store, bus) -> None:
    canned = json.dumps(
        {
            "summary": "Focused on Assignment 2 planning and attendance design.",
            "timeline": [{"start": "00:01:00", "end": "00:03:10", "topic": "Ex2 Design", "notes": "KISS attendance"}],
            "lecturer_feedback": ["Clear focus on design-first principles."],
            "action_items": ["Remove ID column from student CSV"],
            "asr_quality_note": "Clean transcript",
        }
    )
    svc = LectureCoachService(store, FakeLLMProvider(available=True, text_response=canned), bus)
    report = await svc.analyze_transcript(ZOOM_SAMPLE, "lecture1.json")
    assert report.provider == "gemini"
    assert report.duration_estimate == "00:03:10"
    assert report.delivery_metrics["word_count"] > 15
    assert "Remove ID column from student CSV" in report.action_items
    assert len(store.list_lecture_reports()) == 1


@pytest.mark.anyio
async def test_vtt_parsing_and_local_fallback(store, bus) -> None:
    vtt = (
        b"WEBVTT\n\n"
        b"00:00:01.000 --> 00:00:10.000\n"
        b"Welcome to class everyone, today we check requirements and use cases carefully.\n"
    )
    svc = LectureCoachService(store, FakeLLMProvider(available=False), bus)
    report = await svc.analyze_transcript(vtt, "clip.vtt")
    assert report.provider == "local-fallback"
    assert report.delivery_metrics["word_count"] >= 10
    assert len(report.timeline) >= 1


def test_parse_transcript_handles_null_result_json() -> None:
    text, segments = LectureCoachService.parse_transcript(
        b'{"result": null, "note": "fallback plain text handling for malformed zoom json"}',
        "weird.json",
    )
    assert "fallback plain text" in text
    assert len(segments) >= 1
