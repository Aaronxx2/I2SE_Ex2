"""LLM provider abstraction and Gemini 2.5 Flash REST client."""

from __future__ import annotations

import asyncio
import base64
import re
from abc import ABC, abstractmethod
from typing import Any

import httpx


def strip_json_fences(raw: str) -> str:
    """Remove accidental markdown ```json fences from LLM responses."""
    cleaned = raw.strip()
    m = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", cleaned, re.IGNORECASE)
    return m.group(1).strip() if m else cleaned


class LLMProvider(ABC):
    """Abstract interface for text, vision, and media LLM analysis."""

    @property
    @abstractmethod
    def is_available(self) -> bool:
        """Whether credentials/configuration allow calling this provider."""

    @abstractmethod
    async def generate_text(self, system: str, prompt: str, *, json_mode: bool = False) -> str:
        """Generate a text (or JSON string) response from a system + user prompt."""

    @abstractmethod
    async def analyze_image(
        self, prompt: str, image_bytes: bytes, mime_type: str = "image/jpeg", *, json_mode: bool = True
    ) -> str:
        """Analyze an image payload alongside a text prompt."""

    @abstractmethod
    async def analyze_media(self, system: str, prompt: str, media_bytes: bytes, mime_type: str) -> str:
        """Analyze a short audio or video clip alongside system + user prompts."""


class GeminiClient(LLMProvider):
    """Lightweight async REST client for Google Gemini with automatic fallback models."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
    FALLBACK_MODELS = ("gemini-3-flash-preview", "gemini-3.1-flash-lite-preview", "gemini-3.5-flash")

    def __init__(self, api_key: str, model: str = "gemini-3-flash-preview", timeout: float = 45.0) -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or "gemini-3-flash-preview"
        self.timeout = timeout

    @property
    def is_available(self) -> bool:
        return bool(self.api_key)

    async def _post_generate(self, body: dict[str, Any]) -> str:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        candidates_to_try = [self.model] + [m for m in self.FALLBACK_MODELS if m != self.model]

        last_err = ""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for model_name in candidates_to_try:
                url = f"{self.BASE_URL}/models/{model_name}:generateContent"
                req_body = body
                if "thinkingConfig" in body.get("generationConfig", {}) and "gemini-3-flash" not in model_name:
                    req_body = {
                        **body,
                        "generationConfig": {
                            k: v for k, v in body["generationConfig"].items() if k != "thinkingConfig"
                        },
                    }
                for attempt in range(3):
                    try:
                        resp = await client.post(url, headers=headers, json=req_body)
                    except (httpx.TimeoutException, httpx.TransportError) as exc:
                        last_err = f"{model_name}: {type(exc).__name__}"
                        continue
                    if resp.status_code in (429, 503) and attempt < 2:
                        retry_after = resp.headers.get("retry-after")
                        wait_s = (
                            min(float(retry_after), 8.0)
                            if retry_after and retry_after.isdigit()
                            else (1.5 * (2**attempt))
                        )
                        await asyncio.sleep(wait_s)
                        continue
                    if resp.status_code in (400, 404, 429, 503):
                        last_err = f"{model_name} HTTP {resp.status_code}: {resp.text[:200]}"
                        break
                    if resp.status_code >= 400:
                        raise RuntimeError(f"Gemini API error {resp.status_code}: {resp.text[:400]}")
                    data = resp.json()
                    candidates = data.get("candidates") or []
                    if not candidates:
                        raise RuntimeError("Gemini returned no candidates.")
                    parts = candidates[0].get("content", {}).get("parts") or []
                    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
                    if not text:
                        raise RuntimeError("Gemini returned an empty response.")
                    return text
        raise RuntimeError(f"Gemini request failed: {last_err}")

    async def generate_text(self, system: str, prompt: str, *, json_mode: bool = False) -> str:
        gen_cfg: dict[str, Any] = {"temperature": 0.2, "maxOutputTokens": 8192}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        return await self._post_generate(body)

    async def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        *,
        json_mode: bool = True,
        response_schema: dict[str, Any] | None = None,
        thinking_level: str | None = None,
    ) -> str:
        gen_cfg: dict[str, Any] = {"temperature": 0.0, "maxOutputTokens": 8192}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        if response_schema:
            gen_cfg["responseSchema"] = response_schema
        if thinking_level and "gemini-3-flash" in self.model:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level}
        b64 = base64.b64encode(image_bytes).decode("ascii")
        body: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": mime_type, "data": b64}},
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": gen_cfg,
        }
        return await self._post_generate(body)

    async def analyze_media(self, system: str, prompt: str, media_bytes: bytes, mime_type: str) -> str:
        b64 = base64.b64encode(media_bytes).decode("ascii")
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": mime_type, "data": b64}},
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192, "responseMimeType": "application/json"},
        }
        return await self._post_generate(body)
