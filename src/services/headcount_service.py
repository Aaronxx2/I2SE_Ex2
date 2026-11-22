"""Privacy-preserving classroom headcount adapters (Adapter Pattern)."""

from __future__ import annotations

import importlib.util
import io
import json
import time
from abc import ABC, abstractmethod

import cv2
import numpy as np
from PIL import Image, ImageOps

from src.models import BoundingBox
from src.services.llm_client import GeminiClient, LLMProvider, strip_json_fences


def prepare_image(raw_bytes: bytes, max_width: int = 1600) -> tuple[bytes, int, int]:
    """Normalize EXIF orientation, convert to RGB, cap width, and encode JPEG."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        if img.width > max_width:
            ratio = max_width / img.width
            img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        return buf.getvalue(), img.width, img.height


class HeadcountProvider(ABC):
    """Abstract detector returning normalized person bounding boxes (no facial ID)."""

    name: str = "base"

    @abstractmethod
    async def detect_people(self, jpeg_bytes: bytes, width: int, height: int) -> list[BoundingBox]:
        """Detect visible students in the photo as normalized BoundingBoxes."""


class GeminiVisionHeadcount(HeadcountProvider):
    """Headcount via Gemini Vision returning 0..1000 bounding boxes."""

    name = "gemini"

    PROMPT = (
        "Count every student/person visible in this university lecture hall photo, including people in back rows "
        "or partially occluded behind laptops/desks. Do NOT identify anyone by face or store personal traits. "
        'Return ONLY compact single-line JSON (no whitespace): {"boxes":[[ymin,xmin,ymax,xmax],...]} '
        "with integer coordinates in 0..1000."
    )
    RESPONSE_SCHEMA = {
        "type": "OBJECT",
        "properties": {
            "boxes": {
                "type": "ARRAY",
                "items": {"type": "ARRAY", "items": {"type": "INTEGER"}},
            }
        },
        "required": ["boxes"],
    }

    def __init__(self, llm: LLMProvider) -> None:
        self.llm = llm

    async def detect_people(self, jpeg_bytes: bytes, width: int, height: int) -> list[BoundingBox]:
        if not self.llm.is_available:
            raise RuntimeError("Gemini API key is not configured.")
        kwargs: dict[str, object] = {"mime_type": "image/jpeg", "json_mode": True}
        if isinstance(self.llm, GeminiClient):
            kwargs["response_schema"] = self.RESPONSE_SCHEMA
            kwargs["thinking_level"] = "MINIMAL"

        last_exc: Exception | None = None
        parsed = None
        for _ in range(2):
            raw = await self.llm.analyze_image(self.PROMPT, jpeg_bytes, **kwargs)  # type: ignore[arg-type]
            try:
                parsed = json.loads(strip_json_fences(raw))
                break
            except json.JSONDecodeError as exc:
                last_exc = exc
        if parsed is None:
            raise last_exc or ValueError("Malformed JSON from Gemini Vision")

        items = parsed.get("boxes", []) if isinstance(parsed, dict) else parsed
        boxes: list[BoundingBox] = []
        for item in items:
            coords = None
            if isinstance(item, dict):
                coords = item.get("box_2d") or item.get("boxes") or item.get("box")
            elif isinstance(item, (list, tuple)):
                coords = item
            if not isinstance(coords, (list, tuple)) or len(coords) < 4:
                continue
            ymin, xmin, ymax, xmax = [max(0.0, min(1000.0, float(v))) for v in coords[:4]]
            w = (xmax - xmin) / 1000.0
            h = (ymax - ymin) / 1000.0
            if w <= 0.005 or h <= 0.005:
                continue
            boxes.append(
                BoundingBox(
                    id=len(boxes) + 1,
                    x=round(xmin / 1000.0, 4),
                    y=round(ymin / 1000.0, 4),
                    w=round(w, 4),
                    h=round(h, 4),
                    confidence=0.9,
                )
            )
        return boxes


class TorchvisionFasterRCNNHeadcount(HeadcountProvider):
    """Offline local COCO 'person' detector using Torchvision (zero API cost)."""

    name = "torchvision"

    def __init__(self, score_threshold: float = 0.45, model_variant: str = "fasterrcnn") -> None:
        self.score_threshold = score_threshold
        self.model_variant = model_variant
        self._model = None

    def _load_model(self):
        if self._model is not None:
            return self._model
        from torchvision.models.detection import (
            FasterRCNN_ResNet50_FPN_V2_Weights,
            SSDLite320_MobileNet_V3_Large_Weights,
            fasterrcnn_resnet50_fpn_v2,
            ssdlite320_mobilenet_v3_large,
        )

        if self.model_variant == "ssdlite":
            model = ssdlite320_mobilenet_v3_large(weights=SSDLite320_MobileNet_V3_Large_Weights.DEFAULT)
        else:
            model = fasterrcnn_resnet50_fpn_v2(weights=FasterRCNN_ResNet50_FPN_V2_Weights.DEFAULT)
        model.eval()
        self._model = model
        return self._model

    async def detect_people(self, jpeg_bytes: bytes, width: int, height: int) -> list[BoundingBox]:
        import asyncio
        import torch

        def _run() -> list[BoundingBox]:
            model = self._load_model()
            arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
            bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            tensor = torch.from_numpy(rgb).permute(2, 0, 1).float() / 255.0
            with torch.no_grad():
                out = model([tensor])[0]
            boxes_px = out["boxes"].cpu().numpy()
            labels = out["labels"].cpu().numpy()
            scores = out["scores"].cpu().numpy()
            h_img, w_img = rgb.shape[:2]
            res: list[BoundingBox] = []
            for box, label, score in zip(boxes_px, labels, scores):
                if int(label) != 1 or float(score) < self.score_threshold:
                    continue
                x1, y1, x2, y2 = box
                res.append(
                    BoundingBox(
                        id=len(res) + 1,
                        x=round(max(0.0, float(x1) / w_img), 4),
                        y=round(max(0.0, float(y1) / h_img), 4),
                        w=round(max(0.01, float(x2 - x1) / w_img), 4),
                        h=round(max(0.01, float(y2 - y1) / h_img), 4),
                        confidence=round(float(score), 3),
                    )
                )
            return res

        return await asyncio.to_thread(_run)


class OpenCVHogHeadcount(HeadcountProvider):
    """Pure OpenCV HOG baseline detector (zero external weights, fast offline fallback)."""

    name = "opencv_hog"

    def __init__(self) -> None:
        self._hog = None
        hog_cls = getattr(cv2, "HOGDescriptor", None)
        if hog_cls is not None:
            hog = hog_cls()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            self._hog = hog

    @property
    def is_supported(self) -> bool:
        return self._hog is not None

    async def detect_people(self, jpeg_bytes: bytes, width: int, height: int) -> list[BoundingBox]:
        if self._hog is None:
            return []
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return []
        h_img, w_img = img.shape[:2]
        rects, weights = self._hog.detectMultiScale(img, winStride=(8, 8), padding=(8, 8), scale=1.05)
        boxes: list[BoundingBox] = []
        for idx, (x, y, w, h) in enumerate(rects):
            conf = float(weights[idx]) if idx < len(weights) else 0.5
            boxes.append(
                BoundingBox(
                    id=len(boxes) + 1,
                    x=round(max(0.0, x / w_img), 4),
                    y=round(max(0.0, y / h_img), 4),
                    w=round(min(1.0, w / w_img), 4),
                    h=round(min(1.0, h / h_img), 4),
                    confidence=round(min(1.0, max(0.0, conf)), 3),
                )
            )
        return boxes


class HeadcountService:
    """Facade selecting among configured HeadcountProvider implementations."""

    def __init__(self, llm: LLMProvider, enable_torchvision: bool = True) -> None:
        self.providers: dict[str, HeadcountProvider] = {
            "gemini": GeminiVisionHeadcount(llm),
            "opencv_hog": OpenCVHogHeadcount(),
        }
        if enable_torchvision and importlib.util.find_spec("torchvision") is not None:
            self.providers["torchvision"] = TorchvisionFasterRCNNHeadcount()
        self._llm = llm

    def choose_provider(self, requested: str = "auto") -> HeadcountProvider:
        req = (requested or "auto").strip().lower()
        if req != "auto":
            if req not in self.providers:
                raise ValueError(f"Unknown headcount provider '{req}'.")
            return self.providers[req]
        # Benchmarks on Boaz's 5 lecture photos showed local Torchvision FasterRCNN v2
        # (~1.3s warm, ~5% MAE, zero external uploads/rate limits) outperforms cloud vision.
        if "torchvision" in self.providers:
            return self.providers["torchvision"]
        if self._llm.is_available:
            return self.providers["gemini"]
        return self.providers["opencv_hog"]

    async def count(self, raw_bytes: bytes, requested_provider: str = "auto") -> tuple[bytes, str, list[BoundingBox], int]:
        """Normalize image orientation, run selected detector (with automatic fallback in 'auto' mode)."""
        jpeg_bytes, w, h = prepare_image(raw_bytes)
        req = (requested_provider or "auto").strip().lower()
        provider = self.choose_provider(req)
        t0 = time.perf_counter()
        try:
            boxes = await provider.detect_people(jpeg_bytes, w, h)
            return jpeg_bytes, provider.name, boxes, int((time.perf_counter() - t0) * 1000)
        except Exception:
            if req != "auto":
                raise
            for fallback_name in ("torchvision", "gemini", "opencv_hog"):
                fb = self.providers.get(fallback_name)
                if fb and fb is not provider:
                    if fallback_name == "gemini" and not self._llm.is_available:
                        continue
                    try:
                        t_fb = time.perf_counter()
                        boxes = await fb.detect_people(jpeg_bytes, w, h)
                        return jpeg_bytes, fb.name, boxes, int((time.perf_counter() - t_fb) * 1000)
                    except Exception:
                        continue
            raise
