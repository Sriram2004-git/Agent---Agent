"""Tests for Phase 8.3: Orchestrator Calendar Proposal & Confirmation Endpoints.

All tests run fully offline without Google credentials, OAuth tokens, browser,
or network access. Mocks are used for external A2A agent dispatch.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from agents.calendar_agent.agent import create_calendar_agent_card
from orchestrator.main import app as orchestrator_app
from orchestrator.proposals import ProposalRecord, proposal_store
from orchestrator.registry import registry
from orchestrator.schemas import CalendarDraft
from shared.schemas import DelegateResponse

MOCK_AGENT_SUCCESS_TEXT = (
    "Calendar event created successfully.\n\n"
    "Event:      Trip to Paris\n"
    "Event ID:   cal_evt_789456123\n"
    "Link:       https://www.google.com/calendar/event?eid=cal_link_789456123\n"
    "Start date: 2026-11-01\n"
    "End date:   2026-11-05 (inclusive)\n"
    "Google end: 2026-11-06 (exclusive, +1 day per RFC 5545)\n"
    "Location:   Paris, France\n\n"
    "Accommodation details (if present) are search suggestions, not confirmed bookings."
)


@pytest.fixture(autouse=True)
def clean_state():
    """Ensure registry and proposal store are clean before and after each test."""
    registry.clear()
    proposal_store.clear()
    yield
    registry.clear()
    proposal_store.clear()


@pytest.fixture
def registered_calendar_agent():
    """Register the official Calendar Agent Card in the orchestrator registry."""
    card = create_calendar_agent_card("http://127.0.0.1:8003")
    from a2a.server.request_handlers.response_helpers import agent_card_to_dict

    registry.register(agent_card_to_dict(card))
    return card


# =========================================================================== #
# Proposal Endpoint Tests (POST /tasks/calendar/propose)                      #
# =========================================================================== #


@pytest.mark.asyncio
async def test_propose_calendar_event_success_no_agent_call():
    """Proposal endpoint prepares draft without delegating or calling calendar agent."""
    with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_dispatch:
        async with AsyncClient(
            transport=ASGITransport(app=orchestrator_app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/tasks/calendar/propose",
                json={
                    "destination": "Kyoto",
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-07",
                    "description": "Family cultural trip",
                },
            )

        assert resp.status_code == 200
        data = resp.json()

        assert data["proposal_id"].startswith("prop_")
        assert data["status"] == "proposed"
        assert data["is_created"] is False
        assert "NOT been created in Google Calendar" in data["message"]

        draft = data["draft"]
        assert draft["summary"] == "Trip to Kyoto"
        assert draft["start_date"] == "2026-12-01"
        assert draft["end_date"] == "2026-12-07"
        assert draft["location"] == "Kyoto"
        assert draft["is_all_day"] is True
        assert "Family cultural trip" in draft["description"]

        # Ensure no dispatch/calendar execution occurred
        mock_dispatch.assert_not_called()


@pytest.mark.asyncio
async def test_propose_labels_hotel_suggestions_as_unconfirmed():
    """Hotel search results are strictly labeled as suggestions, not bookings."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Rome",
                "start_date": "2026-11-10",
                "end_date": "2026-11-15",
                "hotel_suggestions": [
                    "Hotel Colosseum - $180/night",
                    "Vatican View B&B - $140/night",
                ],
                "hotel_booking_confirmed": False,
            },
        )

    assert resp.status_code == 200
    draft = resp.json()["draft"]
    desc = draft["description"]
    assert "Accommodation (Suggestions - Not Booked):" in desc
    assert "- Hotel Colosseum - $180/night" in desc
    assert (
        "Notice: Accommodation details are suggestions from search results, "
        "not confirmed bookings."
    ) in desc
    assert "Accommodation (Confirmed):" not in desc


@pytest.mark.asyncio
async def test_propose_labels_hotel_as_confirmed_when_explicitly_verified():
    """When hotel_booking_confirmed is True, accommodation is noted as confirmed."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Rome",
                "start_date": "2026-11-10",
                "end_date": "2026-11-15",
                "hotel_suggestions": ["Hotel Colosseum (Booking Ref #98765)"],
                "hotel_booking_confirmed": True,
            },
        )

    assert resp.status_code == 200
    draft = resp.json()["draft"]
    desc = draft["description"]
    assert "Accommodation (Confirmed):" in desc
    assert "- Hotel Colosseum (Booking Ref #98765)" in desc
    assert "Suggestions - Not Booked" not in desc


@pytest.mark.asyncio
async def test_propose_incorporates_itinerary_into_notes():
    """Trip itinerary is added into draft notes without inventing facts."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "summary": "Paris Vacation",
                "start_date": "2026-10-01",
                "end_date": "2026-10-05",
                "itinerary": "Day 1: Louvre Museum. Day 2: Eiffel Tower.",
            },
        )

    assert resp.status_code == 200
    draft = resp.json()["draft"]
    assert draft["summary"] == "Paris Vacation"
    assert "Trip Itinerary Notes:" in draft["description"]
    assert "Day 1: Louvre Museum. Day 2: Eiffel Tower." in draft["description"]


@pytest.mark.asyncio
async def test_propose_rejects_missing_mandatory_fields():
    """Missing start_date, end_date, or title information is rejected."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        # Missing start_date
        r1 = await client.post(
            "/tasks/calendar/propose",
            json={"destination": "Paris", "end_date": "2026-10-05"},
        )
        assert r1.status_code == 422

        # Missing both summary and destination
        r2 = await client.post(
            "/tasks/calendar/propose",
            json={"start_date": "2026-10-01", "end_date": "2026-10-05"},
        )
        assert r2.status_code == 400
        assert "Either 'summary' or 'destination'" in r2.json()["detail"]


@pytest.mark.asyncio
async def test_propose_rejects_invalid_date_order_and_formats():
    """Dates in wrong order or invalid calendar formats are rejected."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        # end_date before start_date
        r1 = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Goa",
                "start_date": "2026-11-10",
                "end_date": "2026-11-05",
            },
        )
        assert r1.status_code == 400
        assert (
            "end_date (2026-11-05) must be greater than or equal to start_date"
            in r1.json()["detail"]
        )

        # Malformed date string (bad format)
        r2 = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Goa",
                "start_date": "bad-date",
                "end_date": "2026-11-05",
            },
        )
        assert r2.status_code == 400
        assert "must be formatted as YYYY-MM-DD" in r2.json()["detail"]

        # Invalid calendar date (e.g. Feb 30)
        r3 = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Goa",
                "start_date": "2026-02-30",
                "end_date": "2026-11-05",
            },
        )
        assert r3.status_code == 400
        assert "invalid date" in r3.json()["detail"].lower()


# =========================================================================== #
# Confirmation Endpoint Tests (POST /tasks/calendar/confirm)                  #
# =========================================================================== #


@pytest.mark.asyncio
async def test_confirm_requires_explicit_confirmation_flag():
    """Missing or false 'confirmed' field returns 400 without creating event."""
    with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_dispatch:
        async with AsyncClient(
            transport=ASGITransport(app=orchestrator_app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # confirmed = False
            r1 = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": "prop_test123", "confirmed": False},
            )
            assert r1.status_code == 400
            assert "Explicit confirmation is required" in r1.json()["detail"]

            # missing confirmed field
            r2 = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": "prop_test123"},
            )
            assert r2.status_code == 422

        mock_dispatch.assert_not_called()


@pytest.mark.asyncio
async def test_confirm_valid_proposal_success(registered_calendar_agent):
    """Confirmed proposal delegates to Calendar Agent and returns real IDs."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        # 1. Generate proposal
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Paris",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        # 2. Confirm proposal
        with patch(
            "orchestrator.main.dispatch", new_callable=AsyncMock
        ) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result=MOCK_AGENT_SUCCESS_TEXT,
                task_state="TASK_STATE_COMPLETED",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 200
    data = conf_resp.json()

    assert data["proposal_id"] == proposal_id
    assert data["status"] == "confirmed"
    assert data["event_id"] == "cal_evt_789456123"
    assert (
        data["event_url"]
        == "https://www.google.com/calendar/event?eid=cal_link_789456123"
    )
    assert data["summary"] == "Trip to Paris"
    assert data["start_date"] == "2026-11-01"
    assert data["end_date"] == "2026-11-05"
    assert data["agent_id"] == "calendar-agent"

    # Verify delegation payload passed to dispatcher
    mock_dispatch.assert_called_once()
    delegated_req = mock_dispatch.call_args[0][0]
    assert delegated_req.capability == "calendar-scheduling"
    assert delegated_req.summary == "Trip to Paris"
    assert delegated_req.start_date == "2026-11-01"
    assert delegated_req.end_date == "2026-11-05"


@pytest.mark.asyncio
async def test_confirm_unknown_proposal_returns_404():
    """Unrecognized proposal ID returns HTTP 404."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.post(
            "/tasks/calendar/confirm",
            json={"proposal_id": "prop_nonexistent_999", "confirmed": True},
        )

    assert resp.status_code == 404
    assert "Proposal 'prop_nonexistent_999' not found" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_confirm_expired_proposal_rejected():
    """Stale proposal that has passed its TTL is rejected with HTTP 400."""
    now = datetime.now(timezone.utc)
    expired_record = ProposalRecord(
        proposal_id="prop_expired_1",
        draft=CalendarDraft(
            summary="Trip to London",
            start_date="2026-11-01",
            end_date="2026-11-03",
        ),
        status="proposed",
        created_at=now - timedelta(seconds=1200),
        expires_at=now - timedelta(seconds=300),  # expired 5 mins ago
    )
    async with proposal_store._store_lock:
        proposal_store._proposals["prop_expired_1"] = expired_record

    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.post(
            "/tasks/calendar/confirm",
            json={"proposal_id": "prop_expired_1", "confirmed": True},
        )

    assert resp.status_code == 400
    assert "has expired" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_confirm_detects_draft_tampering():
    """Client modifying draft fields in confirmation request is rejected."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Berlin",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]
        legit_draft = prop_resp.json()["draft"]

        # Tamper with the summary
        tampered_draft = dict(legit_draft)
        tampered_draft["summary"] = "Hacked Event Title"

        resp = await client.post(
            "/tasks/calendar/confirm",
            json={
                "proposal_id": proposal_id,
                "confirmed": True,
                "draft": tampered_draft,
            },
        )

    assert resp.status_code == 400
    assert "Draft content does not match the stored proposal" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_confirm_duplicate_submission_prevented(registered_calendar_agent):
    """Submitting confirmation for an already-confirmed proposal returns HTTP 409."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Madrid",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch(
            "orchestrator.main.dispatch", new_callable=AsyncMock
        ) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result=MOCK_AGENT_SUCCESS_TEXT,
                task_state="TASK_STATE_COMPLETED",
            )

            # First confirmation succeeds
            r1 = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )
            assert r1.status_code == 200

            # Second confirmation returns 409 Conflict
            r2 = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )
            assert r2.status_code == 409
            assert "has already been confirmed" in r2.json()["detail"]

            # Dispatcher only called once
            assert mock_dispatch.call_count == 1


@pytest.mark.asyncio
async def test_confirm_concurrent_submissions_atomic_lock(
    registered_calendar_agent,
):
    """Concurrent confirmations for same proposal: only one succeeds, other gets 409."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Tokyo",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        async def _slow_dispatch(*args, **kwargs):
            await asyncio.sleep(0.05)
            return DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result=MOCK_AGENT_SUCCESS_TEXT,
                task_state="TASK_STATE_COMPLETED",
            )

        with patch("orchestrator.main.dispatch", side_effect=_slow_dispatch):
            # Fire both concurrently
            res1, res2 = await asyncio.gather(
                client.post(
                    "/tasks/calendar/confirm",
                    json={"proposal_id": proposal_id, "confirmed": True},
                ),
                client.post(
                    "/tasks/calendar/confirm",
                    json={"proposal_id": proposal_id, "confirmed": True},
                ),
            )

        status_codes = sorted([res1.status_code, res2.status_code])
        assert status_codes == [200, 409]


@pytest.mark.asyncio
async def test_confirm_calendar_agent_unavailable_returns_503(
    registered_calendar_agent,
):
    """When the specialist calendar agent service is down, HTTP 503 is returned."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Vienna",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch(
            "orchestrator.main.dispatch", new_callable=AsyncMock
        ) as mock_dispatch:
            mock_dispatch.side_effect = HTTPException(
                status_code=503,
                detail="Could not connect to agent 'calendar-agent' at http://127.0.0.1:8003.",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 503
    assert "Could not connect to agent 'calendar-agent'" in conf_resp.json()["detail"]


@pytest.mark.asyncio
async def test_confirm_agent_task_failure_propagation(
    registered_calendar_agent,
):
    """Calendar agent task failure (e.g. MCP tool error) propagates as 502."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Zurich",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch(
            "orchestrator.main.dispatch", new_callable=AsyncMock
        ) as mock_dispatch:
            mock_dispatch.side_effect = HTTPException(
                status_code=502,
                detail=(
                    "Agent 'calendar-agent' reported task failure: "
                    "Google Calendar API quota exceeded."
                ),
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 502
    assert "Google Calendar API quota exceeded" in conf_resp.json()["detail"]


@pytest.mark.asyncio
async def test_confirm_preserves_real_id_and_url_without_fabrication(
    registered_calendar_agent,
):
    """When the agent does not return an event URL, orchestrator does not invent one."""
    text_without_link = (
        "Calendar event created successfully.\n\n"
        "Event:      Trip to Dublin\n"
        "Event ID:   dublin_event_001\n"
        "Start date: 2026-11-01\n"
        "End date:   2026-11-05 (inclusive)\n"
    )
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Dublin",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch(
            "orchestrator.main.dispatch", new_callable=AsyncMock
        ) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result=text_without_link,
                task_state="TASK_STATE_COMPLETED",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 200
    data = conf_resp.json()
    assert data["event_id"] == "dublin_event_001"
    # Event URL must NOT be fabricated
    assert data["event_url"] is None


# =========================================================================== #
# Regression Coverage for Existing Orchestrator Endpoints                     #
# =========================================================================== #


@pytest.mark.asyncio
async def test_regression_health_check():
    """Health check endpoint remains functional."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "healthy", "service": "orchestrator"}


@pytest.mark.asyncio
async def test_regression_planning_endpoint():
    """POST /tasks/plan remains intact and operational."""
    with patch(
        "orchestrator.planner.GeminiClient.generate_text",
        new_callable=AsyncMock,
    ) as mock_gen:
        mock_gen.side_effect = [
            "accommodation-search",
            "Synthesized plan itinerary for Paris.",
        ]
        with patch(
            "orchestrator.planner.dispatch", new_callable=AsyncMock
        ) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="accommodation-search",
                agent_id="hotel-agent",
                result="Hotel Paris",
                task_state="COMPLETED",
            )

            from unittest.mock import MagicMock

            mock_registry = MagicMock()
            mock_registry.list.side_effect = lambda skill=None: (
                [MagicMock()] if skill == "accommodation-search" else []
            )

            with patch("orchestrator.main.registry", new=mock_registry):
                async with AsyncClient(
                    transport=ASGITransport(app=orchestrator_app),
                    base_url="http://127.0.0.1:8000",
                ) as client:
                    resp = await client.post(
                        "/tasks/plan",
                        json={
                            "destination": "Paris",
                            "start_date": "2026-11-01",
                            "end_date": "2026-11-05",
                        },
                    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["itinerary"] == "Synthesized plan itinerary for Paris."
    assert "accommodation-search" in data["agent_contributions"]


# =========================================================================== #
# Phase 8.3 Audit Specific Tests                                              #
# =========================================================================== #


@pytest.mark.asyncio
async def test_confirm_rejects_missing_event_id_safely(
    registered_calendar_agent,
):
    """When the agent response text lacks an Event ID, confirmation fails safely."""
    incomplete_result = (
        "Calendar event created successfully.\n\n"
        "Event:      Trip to Rome\n"
        "Link:       https://www.google.com/calendar/event?eid=abc\n"
        "Start date: 2026-11-01\n"
    )
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Rome",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_disp:
            mock_disp.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result=incomplete_result,
                task_state="COMPLETED",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 502
    assert "Event ID" in conf_resp.json()["detail"]

    # Verify proposal status was marked failed and never confirmed
    record = await proposal_store.get(proposal_id)
    assert record.status == "failed"


@pytest.mark.asyncio
async def test_confirm_rejects_ambiguous_malformed_text(
    registered_calendar_agent,
):
    """Ambiguous or unparseable agent responses fail safely."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Venice",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_disp:
            mock_disp.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result="Internal server warning: operation finished ambiguously.",
                task_state="COMPLETED",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 502
    assert "ambiguous or incomplete response" in conf_resp.json()["detail"]

    record = await proposal_store.get(proposal_id)
    assert record.status == "failed"


@pytest.mark.asyncio
async def test_confirm_accepts_structured_json_response(
    registered_calendar_agent,
):
    """When the agent returns structured JSON, event_id and html_link are preserved."""
    json_result = '{"event_id": "json_evt_9988", "html_link": "https://calendar.google.com/eid=9988"}'
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Oslo",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_disp:
            mock_disp.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result=json_result,
                task_state="COMPLETED",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 200
    data = conf_resp.json()
    assert data["event_id"] == "json_evt_9988"
    assert data["event_url"] == "https://calendar.google.com/eid=9988"
    assert data["status"] == "confirmed"


@pytest.mark.asyncio
async def test_confirm_timed_out_proposal_blocks_blind_retry():
    """A proposal marked timed_out cannot be blindly retried (returns HTTP 409)."""
    now = datetime.now(timezone.utc)
    timed_out_record = ProposalRecord(
        proposal_id="prop_timed_out_1",
        draft=CalendarDraft(
            summary="Trip to Milan",
            start_date="2026-11-01",
            end_date="2026-11-05",
        ),
        status="timed_out",
        created_at=now,
        expires_at=now + timedelta(seconds=900),
    )
    async with proposal_store._store_lock:
        proposal_store._proposals["prop_timed_out_1"] = timed_out_record

    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        resp = await client.post(
            "/tasks/calendar/confirm",
            json={"proposal_id": "prop_timed_out_1", "confirmed": True},
        )

    assert resp.status_code == 409
    assert "previously timed out" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_confirm_in_progress_proposal_never_stuck_on_exception(
    registered_calendar_agent,
):
    """Proposal status never remains in_progress upon dispatch exception."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Geneva",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch(
            "orchestrator.main.dispatch",
            side_effect=RuntimeError("Hard crash"),
        ):
            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 502
    record = await proposal_store.get(proposal_id)
    # Must have transitioned out of in_progress
    assert record.status == "failed"


@pytest.mark.asyncio
async def test_confirm_rejects_non_completed_task_state(
    registered_calendar_agent,
):
    """When the specialist agent task state is not COMPLETED, 502 is returned."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        prop_resp = await client.post(
            "/tasks/calendar/propose",
            json={
                "destination": "Lisbon",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        proposal_id = prop_resp.json()["proposal_id"]

        with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_disp:
            mock_disp.return_value = DelegateResponse(
                capability="calendar-scheduling",
                agent_id="calendar-agent",
                result="Working on event...",
                task_state="TASK_STATE_WORKING",
            )

            conf_resp = await client.post(
                "/tasks/calendar/confirm",
                json={"proposal_id": proposal_id, "confirmed": True},
            )

    assert conf_resp.status_code == 502
    assert "non-completed task state" in conf_resp.json()["detail"]
