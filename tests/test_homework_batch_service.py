"""Unit tests for HomeworkBatchService (Boaz CSV formats, URL normalization, cards, class comparison)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.services.homework_batch_service import HomeworkBatchService
from tests.conftest import FakeLLMProvider


def test_parse_messy_github_urls_and_boaz_csv() -> None:
    # Matches real URL quirks from course submissions: leading whitespace, .git, /tree/main, /blob/main/START_HERE.md
    assert HomeworkBatchService.parse_github_url(" https://github.com/student-a/Ex1-Plane-Projection.git")[:2] == (
        "student-a",
        "Ex1-Plane-Projection",
    )
    assert HomeworkBatchService.parse_github_url("https://github.com/student-b/EX1-plane_projection/tree/main")[:2] == (
        "student-b",
        "EX1-plane_projection",
    )
    parsed = HomeworkBatchService.parse_github_url(
        "https://github.com/student-c/Software-Engineering-Ex1-3D-Projection/blob/main/START_HERE.md"
    )
    assert parsed == ("student-c", "Software-Engineering-Ex1-3D-Projection", "main", "START_HERE.md")

    boaz_csv = (
        'Timestamp,Email Address,Column 3,Column 4,"Link to your Ex1 repository (@ Github)\nFor example: https://github.com/...",Additional materials\n'
        '11/1/2026,alice@example.com,,, https://github.com/alice/ex1.git,none\n'
        '11/2/2026,bob@example.com,,,https://github.com/bob/ex1/tree/main,https://youtube.com/demo\n'
    )
    subs = HomeworkBatchService.parse_submissions_input(boaz_csv)
    assert len(subs) == 2
    assert subs[0]["email"] == "alice@example.com"
    assert subs[1]["extra_materials"] == "https://youtube.com/demo"


@pytest.mark.anyio
async def test_batch_job_cards_profile_and_comparative_review(store, bus) -> None:
    canned = json.dumps(
        {
            "review_summary": "Solid structure and documentation.",
            "strengths": ["Clear README"],
            "gaps": ["Add more edge-case tests"],
            "class_comparison": "Above class median in documentation.",
        }
    )
    svc = HomeworkBatchService(store, FakeLLMProvider(available=True, text_response=canned), bus)

    async def fake_get(self, url, **kwargs):
        req = httpx.Request("GET", url)
        if "missing/private" in url:
            return httpx.Response(404, request=req)
        if "noreadme/repo" in url:
            if "github.com/noreadme/repo" == url.replace("https://", ""):
                return httpx.Response(200, text="<html><body>src</body></html>", request=req)
            return httpx.Response(404, request=req)
        if "raw.githubusercontent.com" in url:
            return httpx.Response(200, text="# Great Project\n" + ("Detailed setup and architecture. " * 10), request=req)
        return httpx.Response(200, text='<html><body>"tests" "docs"</body></html>', request=req)

    subs = [
        {"email": "s1@example.com", "repo_url": "https://github.com/good/repo", "extra_materials": ""},
        {"email": "s2@example.com", "repo_url": "https://github.com/noreadme/repo", "extra_materials": ""},
        {"email": "s3@example.com", "repo_url": "https://github.com/missing/private", "extra_materials": ""},
    ]
    with patch.object(httpx.AsyncClient, "get", new=fake_get):
        job = await svc.run_job_sync(subs, rubric="Include README and tests", max_repos=10)

    assert job.status == "done"
    assert job.total == 3 and job.completed == 3
    cards = {r.email: r.card for r in job.results}
    assert cards == {"s1@example.com": "green", "s2@example.com": "yellow", "s3@example.com": "red"}
    assert job.class_profile["green_cards"] == 1
    assert job.class_profile["yellow_cards"] == 1
    assert job.class_profile["red_cards"] == 1
    assert "Solid structure" in job.results[0].review_summary

    csv_bytes = svc.export_job_csv(job, base_url="http://localhost:8000")
    csv_text = csv_bytes.decode("utf-8-sig")
    assert f"http://localhost:8000/api/homework/report/{job.id}/1" in csv_text


def test_parse_submissions_survives_extra_commas_and_bad_rows() -> None:
    messy_csv = (
        "Email Address,Link to repo,Notes\n"
        "ok@example.com,,extra,comma,https://github.com/org/overflow-repo\n"
        "bad@example.com,not-a-url,none\n"
    )
    subs = HomeworkBatchService.parse_submissions_input(messy_csv)
    assert len(subs) == 2
    assert subs[0]["repo_url"] == "https://github.com/org/overflow-repo"
    assert subs[1]["repo_url"] == "not-a-url"
