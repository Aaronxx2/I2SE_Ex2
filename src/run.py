"""Convenience launcher that prints lecturer/student URLs and starts Uvicorn."""

from __future__ import annotations

import os
import webbrowser

import uvicorn

from src.app import _detect_lan_url
from src.config import Settings


def main() -> None:
    cfg = Settings()
    dashboard = f"http://localhost:{cfg.port}/teacher?key={cfg.teacher_key}"
    student_url = cfg.public_url or _detect_lan_url(cfg.port)
    print("=" * 60)
    print("  I2SE Ex2 — Web-Based Teaching Tool is starting")
    print(f"  Lecturer dashboard : {dashboard}")
    print(f"  Student mobile URL : {student_url}")
    print(f"  Gemini AI          : {'configured' if cfg.gemini_api_key else 'not set (local fallback active)'}")
    print("=" * 60)
    if os.environ.get("OPEN_BROWSER", "1") == "1":
        try:
            webbrowser.open(dashboard)
        except Exception:
            pass
    uvicorn.run("src.app:app", host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    main()
