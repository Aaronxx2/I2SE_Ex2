"""Rotating QR token management and pure-OpenCV SVG QR rendering."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import cv2


class QRTokenService:
    """Issues rotating time-window QR tokens, 4-digit fallback codes, and scan tickets."""

    def __init__(self, secret: str, rotate_seconds: int = 20, ticket_ttl_seconds: int = 180) -> None:
        self.secret = secret
        self.rotate_seconds = max(5, int(rotate_seconds))
        self.ticket_ttl_seconds = max(30, int(ticket_ttl_seconds))
        self._tickets: dict[str, float] = {}

    def _window_pair(self, window: int) -> tuple[str, str]:
        digest = hmac.new(
            self.secret.encode("utf-8"),
            str(window).encode("utf-8"),
            hashlib.sha256,
        ).digest()
        token = base64.urlsafe_b64encode(digest[:9]).decode("ascii").rstrip("=")
        code = str(1000 + (int.from_bytes(digest[9:13], "big") % 9000))
        return token, code

    def current_token(self, now: float | None = None) -> tuple[str, str, int]:
        """Return (token, 4-digit code, ms_left_in_window)."""
        ts = time.time() if now is None else now
        window = int(ts // self.rotate_seconds)
        token, code = self._window_pair(window)
        ms_left = int((self.rotate_seconds - (ts % self.rotate_seconds)) * 1000)
        return token, code, max(100, ms_left)

    def is_token_valid(self, value: str, now: float | None = None) -> bool:
        """Accept current window or previous window (grace period while scanning)."""
        candidate = value.strip()
        if not candidate:
            return False
        ts = time.time() if now is None else now
        window = int(ts // self.rotate_seconds)
        for w in (window, window - 1):
            token, code = self._window_pair(w)
            if hmac.compare_digest(candidate, token) or hmac.compare_digest(candidate, code):
                return True
        return False

    def _prune_tickets(self, ts: float) -> None:
        expired = [dev for dev, exp in self._tickets.items() if exp <= ts]
        for dev in expired:
            del self._tickets[dev]

    def issue_ticket(self, device_id: str, token: str, now: float | None = None) -> bool:
        """Validate a freshly scanned token and grant the device a 3-minute check-in grace window."""
        ts = time.time() if now is None else now
        self._prune_tickets(ts)
        if not device_id or not self.is_token_valid(token, now=ts):
            return False
        self._tickets[device_id] = ts + self.ticket_ttl_seconds
        return True

    def consume_ticket(self, device_id: str, now: float | None = None) -> bool:
        """Consume a valid scan ticket for device_id if unexpired."""
        ts = time.time() if now is None else now
        self._prune_tickets(ts)
        exp = self._tickets.pop(device_id, 0.0)
        return exp > ts

    @staticmethod
    def render_svg(payload: str, margin: int = 2) -> str:
        """Render a crisp QR SVG using OpenCV's built-in QRCodeEncoder."""
        encoder = cv2.QRCodeEncoder.create()
        matrix = encoder.encode(payload)
        rows, cols = matrix.shape
        total = cols + 2 * margin
        paths: list[str] = []
        for r in range(rows):
            for c in range(cols):
                if matrix[r, c] == 0:
                    paths.append(f"M{c + margin},{r + margin}h1v1h-1z")
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
            f'shape-rendering="crispEdges" role="img" aria-label="Attendance QR">'
            f'<rect width="100%" height="100%" fill="#ffffff"/>'
            f'<path d="{"".join(paths)}" fill="#111827"/></svg>'
        )
