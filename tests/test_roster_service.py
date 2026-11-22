"""Unit tests for RosterService."""

from __future__ import annotations

import pytest

from src.services.roster_service import RosterService


def test_import_hebrew_moodle_csv(store) -> None:
    roster = RosterService(store)
    csv_text = (
        '\ufeffשם פרטי,שם משפחה,"דוא""ל",קבוצות\n'
        "דנה,לוי,Dana.Levi@EXAMPLE.COM,3\n"
        "נועה,כהן,noa.cohen@msmail.example.edu,2\n"
        "bad-row,,not-an-email,1\n"
    )
    count = roster.import_csv(csv_text)
    assert count == 2
    assert roster.roster_size() == 2

    student, listed = roster.resolve_email("  dana.levi@example.com ")
    assert listed is True
    assert student.full_name == "דנה לוי"
    assert student.group_name == "3"

    msmail_student, ms_listed = roster.resolve_email("noa.cohen@msmail.example.edu")
    assert ms_listed is True
    assert msmail_student.email == "noa.cohen@msmail.example.edu"


def test_resolve_unlisted_vs_empty_roster(store) -> None:
    roster = RosterService(store)
    # Empty roster: any valid email is treated as listed for effortless quick demo
    s1, listed1 = roster.resolve_email("guest@example.com", "Guest One")
    assert listed1 is True
    assert s1.full_name == "Guest One"

    # Once roster is loaded, unlisted emails become pending (is_listed=False)
    roster.import_csv("email,name\nknown@example.com,Known Student\n")
    s2, listed2 = roster.resolve_email("typo@example.com", "Typo Student")
    assert listed2 is False
    assert s2.email == "typo@example.com"


def test_invalid_email_raises(store) -> None:
    roster = RosterService(store)
    with pytest.raises(ValueError):
        roster.resolve_email("invalid-email")


def test_google_sheet_url_conversion_and_search(store) -> None:
    roster = RosterService(store)
    url = "https://docs.google.com/spreadsheets/d/11Qpa_S7s2GOQVsX1gqI/edit?usp=sharing#gid=42"
    export_url = roster.build_google_sheet_csv_url(url)
    assert export_url == "https://docs.google.com/spreadsheets/d/11Qpa_S7s2GOQVsX1gqI/export?format=csv&gid=42"

    roster.import_csv("email,name\nalice@ariel.ac.il,Alice Wonder\nbob@gmail.com,Bob Builder\n")
    hits = roster.search("ali")
    assert len(hits) == 1
    assert hits[0]["email"] == "alice@ariel.ac.il"
