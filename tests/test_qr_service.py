"""Unit tests for QRTokenService."""

from __future__ import annotations

from src.services.qr_service import QRTokenService


def test_token_rotation_and_previous_window_grace() -> None:
    qr = QRTokenService(secret="s3cr3t", rotate_seconds=20, ticket_ttl_seconds=180)
    t0, c0, ms_left = qr.current_token(now=1000.0)
    assert len(c0) == 4 and c0.isdigit()
    assert 100 <= ms_left <= 20000

    # Valid in current window
    assert qr.is_token_valid(t0, now=1010.0)
    assert qr.is_token_valid(c0, now=1010.0)

    # Still valid 1 window later (grace window)
    assert qr.is_token_valid(t0, now=1025.0)
    assert qr.is_token_valid(c0, now=1025.0)

    # Expired 2 windows later
    assert not qr.is_token_valid(t0, now=1045.0)
    assert not qr.is_token_valid(c0, now=1045.0)


def test_scan_ticket_ttl_and_single_use() -> None:
    qr = QRTokenService(secret="s3cr3t", rotate_seconds=20, ticket_ttl_seconds=180)
    token, _, _ = qr.current_token(now=2000.0)
    assert qr.issue_ticket("dev-1", token, now=2005.0) is True
    # Valid 120s later even after multiple QR rotations
    assert qr.consume_ticket("dev-1", now=2125.0) is True
    # Consumed once -> second consume returns False
    assert qr.consume_ticket("dev-1", now=2126.0) is False

    # Expired after 180s
    token2, _, _ = qr.current_token(now=2200.0)
    assert qr.issue_ticket("dev-2", token2, now=2200.0) is True
    assert qr.consume_ticket("dev-2", now=2400.0) is False


def test_render_svg_valid() -> None:
    svg = QRTokenService.render_svg("https://teaching-tool.example.com/?t=abc123")
    assert svg.startswith("<svg ")
    assert "</svg>" in svg
    assert "<path d=" in svg
