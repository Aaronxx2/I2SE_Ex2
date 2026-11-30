"""Lecturer-oriented video/transcript analysis & coaching report (Feature 4)."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from src.events import EventBus
from src.models import LectureReport, ServiceError, utc_now_iso
from src.services.llm_client import LLMProvider, strip_json_fences
from src.storage.sqlite_store import SQLiteStore

FILLERS = ("כאילו", "בעצם", "בסדר?", "אוקיי", "נכון?", "you know", "basically", "like")


def _hms_to_seconds(hms: str) -> float:
    parts = hms.strip().replace(",", ".").split(":")
    try:
        if len(parts) == 3:
            return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return float(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return 0.0
    return 0.0


def _format_duration(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


class LectureCoachService:
    """Produces concise, timestamped coaching feedback for the lecturer (outperforming Zoom auto-summaries)."""

    SYSTEM_PROMPT = (
        "You are an expert university teaching coach analyzing a recorded lecture for the LECTURER "
        "(NOT a generic student study guide). Write concise, concrete, high-signal feedback in English "
        "(even when the transcript is in Hebrew or mixed Hebrew/English — keep exact technical terms accurate). "
        "Explicitly distinguish separate topics/assignments, highlight places where the lecturer corrected "
        "themselves or where students sounded confused, extract concrete action items/promises made to the class, "
        "and keep the entire report scannable in under 1 page. "
        "Return ONLY JSON matching keys: "
        '"summary" (string, 2-3 sentences), '
        '"timeline" (array of {"start":"HH:MM:SS","end":"HH:MM:SS","topic":"...","notes":"..."}), '
        '"lecturer_feedback" (array of 4-6 concise actionable bullets), '
        '"action_items" (array of strings for promises/follow-ups made by lecturer), '
        '"asr_quality_note" (string).'
    )

    def __init__(self, store: SQLiteStore, llm: LLMProvider, bus: EventBus) -> None:
        self.store = store
        self.llm = llm
        self.bus = bus

    @staticmethod
    def parse_transcript(raw: bytes, filename: str = "transcript.txt") -> tuple[str, list[dict[str, str]]]:
        """Parse Zoom JSON (result.dataList), VTT, SRT, or plain text into normalized text + segments."""
        decoded = raw.decode("utf-8-sig", errors="replace").strip()
        if not decoded:
            raise ServiceError("Transcript file is empty.", 400)

        segments: list[dict[str, str]] = []
        if filename.lower().endswith(".json") or decoded.startswith("{") or decoded.startswith("["):
            try:
                data = json.loads(decoded)
                if isinstance(data, dict):
                    res_obj = data.get("result")
                    items = res_obj.get("dataList", []) if isinstance(res_obj, dict) else []
                else:
                    items = data
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        txt = str(item.get("text", "")).strip()
                        if not txt or set(txt) <= {"-", " "}:
                            continue
                        start = str(item.get("startTime", ""))[:8]
                        end = str(item.get("endTime", ""))[:8]
                        speaker = str(item.get("userName", "")).strip()
                        segments.append({"start": start, "end": end, "speaker": speaker, "text": txt})
                    if segments:
                        lines = [
                            f"[{s['start'] or '00:00:00'}] {s['speaker'] + ': ' if s['speaker'] else ''}{s['text']}"
                            for s in segments
                        ]
                        return "\n".join(lines), segments
            except json.JSONDecodeError:
                pass

        # VTT / SRT / plain text
        current_start = ""
        current_end = ""
        text_lines: list[str] = []
        ts_re = re.compile(r"(\d{1,2}:\d{2}:\d{2}[.,]\d+|\d{1,2}:\d{2}[.,]\d+)\s*-->\s*(\d{1,2}:\d{2}:\d{2}[.,]\d+|\d{1,2}:\d{2}[.,]\d+)")
        for line in decoded.splitlines():
            s = line.strip()
            if not s or s == "WEBVTT" or s.isdigit():
                continue
            m = ts_re.search(s)
            if m:
                current_start, current_end = m.group(1)[:8], m.group(2)[:8]
                continue
            segments.append({"start": current_start, "end": current_end, "speaker": "", "text": s})
            prefix = f"[{current_start}] " if current_start else ""
            text_lines.append(f"{prefix}{s}")
        return "\n".join(text_lines), segments

    @staticmethod
    def compute_delivery_metrics(segments: list[dict[str, str]], formatted_text: str) -> dict[str, Any]:
        """Compute speaking rate, filler frequency, and ASR noise score locally."""
        raw_texts = [s["text"] for s in segments] if segments else [formatted_text]
        joined = " ".join(raw_texts)
        words = re.findall(r"\S+", joined)
        word_count = len(words)

        duration_s = 0.0
        if segments:
            times = [_hms_to_seconds(s["end"] or s["start"]) for s in segments if (s["end"] or s["start"])]
            if times:
                duration_s = max(times)
        duration_min = duration_s / 60.0 if duration_s > 0 else 0.0
        wpm = round(word_count / duration_min, 1) if duration_min >= 0.5 else 0.0

        lowered = joined.lower()
        filler_hits = {f: lowered.count(f) for f in FILLERS if lowered.count(f) > 0}
        total_fillers = sum(filler_hits.values())

        # Very short disconnected segments often indicate noisy classroom audio / poor ASR.
        tiny_segments = sum(1 for t in raw_texts if len(t.split()) <= 2)
        tiny_ratio = round(tiny_segments / max(1, len(raw_texts)), 2)
        reliability = "noisy" if tiny_ratio > 0.35 else ("fair" if tiny_ratio > 0.2 else "good")

        return {
            "duration_seconds": int(round(duration_s)),
            "duration_formatted": _format_duration(duration_s) if duration_s > 0 else "unknown",
            "segment_count": len(segments),
            "word_count": word_count,
            "estimated_wpm": wpm,
            "filler_count": total_fillers,
            "top_fillers": dict(sorted(filler_hits.items(), key=lambda kv: -kv[1])[:5]),
            "tiny_segment_ratio": tiny_ratio,
            "asr_reliability": reliability,
        }

    @staticmethod
    def _format_markdown(report: LectureReport) -> str:
        lines = [
            f"### Lecture Coaching Report — {report.source_name}",
            f"**Duration:** {report.duration_estimate or 'n/a'} · **Provider:** {report.provider}",
            "",
            f"**Overview:** {report.summary}",
            "",
            "**Timeline:**",
        ]
        for item in report.timeline:
            lines.append(
                f"- `{item.get('start', '')}–{item.get('end', '')}` **{item.get('topic', '')}** — {item.get('notes', '')}"
            )
        lines.append("\n**Lecturer Coaching Feedback:**")
        for fb in report.lecturer_feedback:
            lines.append(f"- {fb}")
        lines.append("\n**Action Items & Class Promises:**")
        for act in report.action_items:
            lines.append(f"- [ ] {act}")
        if report.asr_quality_note:
            lines.append(f"\n**ASR / Audio Note:** {report.asr_quality_note}")
        return "\n".join(lines)

    def _fallback_report(self, source_name: str, segments: list[dict[str, str]], metrics: dict[str, Any], note: str) -> LectureReport:
        timeline: list[dict[str, str]] = []
        if segments:
            step = max(1, len(segments) // 5)
            for i in range(0, len(segments), step):
                chunk = segments[i : i + step]
                start = chunk[0].get("start") or "00:00:00"
                end = chunk[-1].get("end") or start
                snippet = " ".join(c["text"] for c in chunk[:2])[:140]
                timeline.append({"start": start, "end": end, "topic": f"Segment {len(timeline) + 1}", "notes": snippet})
        rep = LectureReport(
            id=str(uuid.uuid4()),
            source_name=source_name,
            duration_estimate=metrics.get("duration_formatted", "unknown"),
            provider="local-fallback",
            timeline=timeline[:6],
            lecturer_feedback=[
                f"Detected {metrics['word_count']} spoken words across {metrics['segment_count']} segments.",
                f"Estimated speaking pace: {metrics['estimated_wpm']} WPM; filler count: {metrics['filler_count']}.",
                f"Automated transcript quality heuristic: {metrics['asr_reliability']} ({int(metrics['tiny_segment_ratio']*100)}% ultra-short fragments).",
            ],
            action_items=["Set GEMINI_API_KEY to enable semantic topic segmentation and coaching insights."],
            delivery_metrics=metrics,
            summary="Extractive local metrics fallback generated without external LLM access.",
            asr_quality_note=note,
        )
        rep.raw_markdown = self._format_markdown(rep)
        return rep

    async def analyze_transcript(self, raw: bytes, filename: str = "transcript.txt") -> LectureReport:
        formatted_text, segments = self.parse_transcript(raw, filename)
        if len(formatted_text) < 40:
            raise ServiceError("Transcript is too short to analyze (minimum ~40 characters).", 400)
        metrics = self.compute_delivery_metrics(segments, formatted_text)

        if not self.llm.is_available:
            rep = self._fallback_report(filename, segments, metrics, "GEMINI_API_KEY is not set.")
            self.store.save_lecture_report(rep)
            self.bus.publish("lecture_analyzed", {"id": rep.id})
            return rep

        prompt = (
            f"Lecture file: {filename}\n"
            f"Measured stats: duration={metrics['duration_formatted']}, words={metrics['word_count']}, "
            f"WPM={metrics['estimated_wpm']}, ASR reliability={metrics['asr_reliability']}.\n\n"
            f"<transcript>\n{formatted_text[:120000]}\n</transcript>"
        )
        try:
            raw_json = await self.llm.generate_text(self.SYSTEM_PROMPT, prompt, json_mode=True)
            parsed = json.loads(strip_json_fences(raw_json))
            rep = LectureReport(
                id=str(uuid.uuid4()),
                source_name=filename,
                duration_estimate=metrics["duration_formatted"],
                provider=getattr(self.llm, "model", "gemini"),
                timeline=parsed.get("timeline") or [],
                lecturer_feedback=parsed.get("lecturer_feedback") or [],
                action_items=parsed.get("action_items") or [],
                delivery_metrics=metrics,
                summary=str(parsed.get("summary", "")),
                asr_quality_note=str(parsed.get("asr_quality_note", "")),
            )
            rep.raw_markdown = self._format_markdown(rep)
        except Exception as exc:
            rep = self._fallback_report(filename, segments, metrics, f"Gemini fallback triggered: {exc}")

        self.store.save_lecture_report(rep)
        self.bus.publish("lecture_analyzed", {"id": rep.id})
        return rep

    async def analyze_media(self, raw: bytes, filename: str, mime_type: str) -> LectureReport:
        if len(raw) > 18 * 1024 * 1024:
            raise ServiceError(
                "Clip exceeds 18 MB inline limit. Upload a 5-10 min clip or export the Zoom/Meet transcript.", 400
            )
        if not self.llm.is_available:
            raise ServiceError("Media clip analysis requires GEMINI_API_KEY.", 400)

        prompt = (
            f"Analyze this lecture audio/video clip ({filename}) for the lecturer. "
            "Include spoken clarity, pacing, audio quality, timestamped topics, coaching feedback, and action items."
        )
        try:
            raw_json = await self.llm.analyze_media(self.SYSTEM_PROMPT, prompt, raw, mime_type)
            parsed = json.loads(strip_json_fences(raw_json))
        except Exception as exc:
            raise ServiceError(f"Could not analyze media clip via Gemini: {exc}", 502) from exc
        rep = LectureReport(
            id=str(uuid.uuid4()),
            source_name=filename,
            duration_estimate="media-clip",
            provider=f"{getattr(self.llm, 'model', 'gemini')}-multimodal",
            timeline=parsed.get("timeline") or [],
            lecturer_feedback=parsed.get("lecturer_feedback") or [],
            action_items=parsed.get("action_items") or [],
            delivery_metrics={"clip_bytes": len(raw), "mime_type": mime_type},
            summary=str(parsed.get("summary", "")),
            asr_quality_note=str(parsed.get("asr_quality_note", "")),
        )
        rep.raw_markdown = self._format_markdown(rep)
        self.store.save_lecture_report(rep)
        self.bus.publish("lecture_analyzed", {"id": rep.id})
        return rep
