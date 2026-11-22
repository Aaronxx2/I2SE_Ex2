"""Unit tests for AttendanceService (happy case, pending approval, photo mismatch, Challenge & collisions)."""

from __future__ import annotations

import pytest

from src.models import ServiceError
from src.services.attendance_service import AttendanceService
from src.services.headcount_service import HeadcountService
from src.services.qr_service import QRTokenService
from src.services.roster_service import RosterService
from tests.conftest import FakeLLMProvider, make_test_jpeg


@pytest.fixture
def att_service(store, bus, test_settings) -> AttendanceService:
    roster = RosterService(store)
    roster.import_csv(
        "email,name\n"
        "s1@example.com,Student One\n"
        "s2@example.com,Student Two\n"
        "s3@example.com,Student Three\n"
    )
    qr = QRTokenService("sec", rotate_seconds=20)
    llm = FakeLLMProvider(
        available=True,
        image_response='{"boxes": [[100,100,300,200],[100,250,300,350],[100,400,300,500],[100,550,300,650],[100,700,300,800]]}',
    )
    headcount = HeadcountService(llm, enable_torchvision=False)
    return AttendanceService(
        store=store,
        roster=roster,
        qr=qr,
        headcount=headcount,
        bus=bus,
        upload_dir=test_settings.upload_dir,
        tolerance_percent=10.0,
    )


def test_checkin_happy_pending_and_device_anti_proxy(att_service: AttendanceService) -> None:
    s = att_service.open_session("OOP Lecture 4")
    token, code, _ = att_service.qr.current_token()

    # Happy case: listed student
    r1 = att_service.check_in(email="S1@EXAMPLE.COM", token=token, device_id="phone-1")
    assert r1["already"] is False
    assert r1["record"].status == "present"
    assert r1["record"].name == "Student One"

    # Duplicate check-in is idempotent
    r1_dup = att_service.check_in(email="s1@example.com", token=token, device_id="phone-1")
    assert r1_dup["already"] is True

    # Same phone checking in a second student is blocked (409)
    with pytest.raises(ServiceError) as exc:
        att_service.check_in(email="s2@example.com", token=token, device_id="phone-1")
    assert exc.value.status_code == 409

    # Unlisted email -> pending until lecturer approves
    r_guest = att_service.check_in(email="new@example.com", name="New Person", token=code, device_id="phone-2", typed=True)
    assert r_guest["record"].status == "pending"
    att_service.approve_pending("new@example.com")
    active = att_service.get_active_session()
    assert next(a for a in active.attendance if a.email == "new@example.com").status == "present"
    assert active.id == s.id


@pytest.mark.anyio
async def test_photo_discrepancy_challenge_and_collision_resolution(att_service: AttendanceService, test_settings) -> None:
    att_service.open_session("Photo Test")
    token, _, _ = att_service.qr.current_token()
    att_service.check_in(email="s1@example.com", token=token, device_id="d1")
    att_service.check_in(email="s2@example.com", token=token, device_id="d2")

    # Photo detects 5 people vs 2 checked in -> discrepancy = 3 > threshold -> needs_challenge=True
    ev = await att_service.evaluate_photo(make_test_jpeg(), provider="gemini")
    assert ev.detected_count == 5
    assert ev.discrepancy_abs == 3
    assert ev.needs_challenge is True
    photo_path = test_settings.upload_dir / ev.photo_filename
    assert photo_path.exists()

    # Trigger Challenge: both students claim box #2 -> collision
    att_service.trigger_challenge(True)
    rec1 = att_service.claim_box("s1@example.com", 2)
    assert rec1.verified == "claimed"

    rec2 = att_service.claim_box("s2@example.com", 2)
    assert rec2.verified == "collision"
    sess = att_service.get_active_session()
    assert next(a for a in sess.attendance if a.email == "s1@example.com").verified == "collision"

    # Lecturer resolves collision keeping s1 on box #2
    att_service.resolve_collision(2, "s1@example.com")
    sess_after = att_service.get_active_session()
    assert next(a for a in sess_after.attendance if a.email == "s1@example.com").verified == "manual"
    assert next(a for a in sess_after.attendance if a.email == "s2@example.com").verified == "unverified"

    # Closing session deletes temporary classroom photograph (privacy-by-design)
    att_service.close_session()
    assert not photo_path.exists()
