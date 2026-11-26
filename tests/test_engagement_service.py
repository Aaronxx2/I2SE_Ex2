"""Unit tests for EngagementService (comments live toggle & KISS polls)."""

from __future__ import annotations

import pytest

from src.models import ServiceError
from src.services.engagement_service import EngagementService
from src.services.roster_service import RosterService


def test_comments_live_toggle_and_upvotes(store, bus) -> None:
    roster = RosterService(store)
    eng = EngagementService(store, roster, bus)
    assert eng.is_live_enabled() is True

    c = eng.add_comment("a@example.com", "Alice", "Explain DCT again please", anonymous=True)
    assert c.anonymous is True

    eng.upvote_comment(c.id, "b@example.com")
    eng.upvote_comment(c.id, "b@example.com")  # idempotent per user
    comments = store.list_comments()
    assert len(comments[0].upvotes) == 1

    eng.toggle_answered(c.id)
    eng.toggle_hidden(c.id)
    assert store.list_comments(include_hidden=False) == []
    assert store.list_comments(include_hidden=True)[0].answered is True

    assert eng.set_live_enabled(False) is False
    assert eng.is_live_enabled() is False


def test_kiss_poll_single_vote_and_close(store, bus) -> None:
    roster = RosterService(store)
    eng = EngagementService(store, roster, bus)
    poll = eng.create_poll("Understood Ex2?", ["Yes", "Partially", "No"])
    assert poll.is_open is True

    eng.vote("s1@example.com", 0)
    eng.vote("s2@example.com", 2)

    with pytest.raises(ServiceError) as exc:
        eng.vote("s1@example.com", 1)
    assert exc.value.status_code == 409

    latest = store.get_latest_poll()
    assert latest.counts() == [1, 0, 1]

    # Without session or roster -> basis="none"
    p_none = eng.poll_participation(latest)
    assert p_none == {"totalVotes": 2, "classSize": 0, "classBasis": "none", "responseRatePct": None}

    # With a 4-student roster -> 2/4 = 50.0%
    roster.import_csv("email,name\ns1@example.com,S1\ns2@example.com,S2\ns3@example.com,S3\ns4@example.com,S4\n")
    p_roster = eng.poll_participation(latest)
    assert p_roster == {"totalVotes": 2, "classSize": 4, "classBasis": "roster", "responseRatePct": 50.0}

    eng.close_poll()
    with pytest.raises(ServiceError):
        eng.vote("s3@example.com", 0)
