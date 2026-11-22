"""Reproducible real-life benchmark runner against Boaz's official Ex2 supplementary datasets.

Reads from local gitignored `data/benchmarks/` (and read-only course transcript) and writes
measured JSON/Markdown outputs into `data/benchmarks/` without exposing PII to git.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import Settings
from src.events import EventBus
from src.services.headcount_service import (
    GeminiVisionHeadcount,
    OpenCVHogHeadcount,
    TorchvisionFasterRCNNHeadcount,
    prepare_image,
)
from src.services.homework_batch_service import HomeworkBatchService
from src.services.lecture_coach_service import LectureCoachService
from src.services.llm_client import GeminiClient
from src.storage.sqlite_store import SQLiteStore


async def benchmark_photos(cfg: Settings, llm: GeminiClient) -> list[dict]:
    photo_dir = cfg.data_dir / "benchmarks" / "photos"
    photos = sorted(photo_dir.glob("*.jp*g"))
    if not photos:
        print("No benchmark photos found in", photo_dir)
        return []

    hog = OpenCVHogHeadcount()
    tv_fast = TorchvisionFasterRCNNHeadcount(score_threshold=0.40, model_variant="fasterrcnn")
    gemini_det = GeminiVisionHeadcount(llm)

    results: list[dict] = []
    for path in photos:
        raw = path.read_bytes()
        jpeg_bytes, w, h = prepare_image(raw)
        row: dict = {"file": path.name, "width": w, "height": h, "bytes": len(jpeg_bytes)}

        # 1. OpenCV HOG
        t0 = time.perf_counter()
        hog_boxes = await hog.detect_people(jpeg_bytes, w, h)
        row["opencv_hog"] = {
            "supported": hog.is_supported,
            "count": len(hog_boxes),
            "ms": int((time.perf_counter() - t0) * 1000),
        }

        # 2. Torchvision FasterRCNN
        try:
            t0 = time.perf_counter()
            tv_boxes = await tv_fast.detect_people(jpeg_bytes, w, h)
            row["torchvision_fasterrcnn"] = {
                "count": len(tv_boxes),
                "ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            row["torchvision_fasterrcnn"] = {"error": str(exc)}

        # 3. Gemini 2.5 Flash Vision
        try:
            t0 = time.perf_counter()
            gem_boxes = await gemini_det.detect_people(jpeg_bytes, w, h)
            row["gemini_vision"] = {
                "count": len(gem_boxes),
                "ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            row["gemini_vision"] = {"error": str(exc)}

        print("PHOTO:", json.dumps(row))
        results.append(row)
        await asyncio.sleep(4.0)
    return results


async def benchmark_lecture(cfg: Settings, llm: GeminiClient, store: SQLiteStore, bus: EventBus) -> dict:
    transcript_path = Path(
        os.environ.get("LECTURE_TRANSCRIPT_PATH", str(cfg.data_dir / "benchmarks" / "transcript.json"))
    )
    if not transcript_path.exists():
        print("Transcript not found:", transcript_path)
        return {}
    coach = LectureCoachService(store, llm, bus)
    t0 = time.perf_counter()
    report = await coach.analyze_transcript(transcript_path.read_bytes(), "transcript (1).json")
    ms = int((time.perf_counter() - t0) * 1000)
    out = report.model_dump()
    out["benchmark_ms"] = ms
    (cfg.data_dir / "benchmarks" / "lecture_report_ex1.md").write_text(report.raw_markdown, encoding="utf-8")
    print(f"LECTURE: provider={report.provider}, ms={ms}, words={report.delivery_metrics.get('word_count')}, timeline_items={len(report.timeline)}, action_items={len(report.action_items)}")
    return out


async def benchmark_homework(cfg: Settings, llm: GeminiClient, store: SQLiteStore, bus: EventBus) -> dict:
    # Fetch official Ex1 public submissions CSV from Boaz's Google Sheet link
    sheet_url = "https://docs.google.com/spreadsheets/d/1bcHV4ARWx-RpiqCeJV_Y0L6QLza5AceszC2bDasxHWM/edit?usp=sharing"
    hw = HomeworkBatchService(store, llm, bus, github_token=cfg.github_token)
    all_subs = await hw.load_from_google_sheet_url(sheet_url)
    # Pick a diverse slice of 8 submissions (standard, .git, /tree/main, /blob/main/START_HERE.md)
    indices = [0, 1, 6, 17, 19, 37, 44, 52]
    sample = [all_subs[i] for i in indices if i < len(all_subs)]
    rubric = (
        "Ex1 (Intro2SE): 3D volume plane projection slicer. Expected: public GitHub repo, clear README with "
        "algorithm explanation & usage instructions, runnable code, FPS/performance benchmarks, tests, and demo video."
    )
    t0 = time.perf_counter()
    job = await hw.run_job_sync(sample, rubric=rubric, max_repos=len(sample))
    ms = int((time.perf_counter() - t0) * 1000)
    print(f"HOMEWORK: total_sheet={len(all_subs)}, tested={job.total}, ms={ms}, profile={job.class_profile}")
    # Strip emails before storing summary JSON
    anon_results = []
    for r in job.results:
        d = r.model_dump()
        d["email"] = f"student_{r.index}@anonymized"
        d["repo_url"] = f"https://github.com/anonymized/ex1-repo-{r.index}"
        d["owner"] = "anonymized"
        d["repo"] = f"ex1-repo-{r.index}"
        if d.get("extra_materials"):
            d["extra_materials"] = "present"
        anon_results.append(d)
    return {"total_in_sheet": len(all_subs), "tested": job.total, "benchmark_ms": ms, "class_profile": job.class_profile, "results": anon_results}


async def main() -> None:
    cfg = Settings(db_path=ROOT / "data" / "benchmarks" / "bench.db")
    bench_dir = cfg.data_dir / "benchmarks"
    bench_dir.mkdir(parents=True, exist_ok=True)
    store = SQLiteStore(cfg.db_path)
    bus = EventBus()
    llm = GeminiClient(cfg.gemini_api_key, model=cfg.gemini_model)

    out_path = bench_dir / "benchmark_results.json"
    photos_only = "--photos-only" in sys.argv
    photo_res = await benchmark_photos(cfg, llm)
    if photos_only and out_path.exists():
        existing = json.loads(out_path.read_text(encoding="utf-8"))
        existing["photos"] = photo_res
        summary = existing
    else:
        lecture_res = await benchmark_lecture(cfg, llm, store, bus)
        hw_res = await benchmark_homework(cfg, llm, store, bus)
        summary = {"photos": photo_res, "lecture": lecture_res, "homework": hw_res}

    out_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    store.close()
    print("Benchmarks saved to", out_path)


if __name__ == "__main__":
    asyncio.run(main())
