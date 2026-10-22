"""Live Google Calendar Integration Test.

Usage
-----
This test requires ALL of the following before it will execute:

1. Environment variable ``RUN_LIVE_CALENDAR_TESTS=1`` must be set.
2. A valid ``credentials.json`` (Google OAuth2 desktop client) must be
   present in the project root (or the path specified by
   ``GOOGLE_CALENDAR_CREDENTIALS_FILE`` in ``.env``).
3. A valid ``token.json`` must exist (run the OAuth flow at least once:
   ``uv run python -m mcp_servers.calendar_mcp.auth`` to authorise).
4. The Calendar Agent must be running on Port 8003:
   ``uv run uvicorn agents.calendar_agent.main:app --host 127.0.0.1 --port 8003``
5. The Orchestrator must be running on Port 8000:
   ``uv run uvicorn orchestrator.main:app --host 127.0.0.1 --port 8000``
6. The Calendar Agent must be registered with the Orchestrator:
   ``Invoke-RestMethod -Method Post http://127.0.0.1:8003/register``

Run command (PowerShell)::

    $env:RUN_LIVE_CALENDAR_TESTS = "1"
    uv run pytest tests/live_calendar_test.py -v -s

Never run this in CI or with ``uv run pytest -q`` -- it creates real Google
Calendar events and makes live API calls.
"""

from __future__ import annotations

import os

import httpx
import pytest

# --------------------------------------------------------------------------- #
# Guard -- skip the entire module unless explicitly opted-in                   #
# --------------------------------------------------------------------------- #

_OPT_IN_ENV = "RUN_LIVE_CALENDAR_TESTS"
_SKIP_REASON = (
    f"Live calendar tests are disabled. "
    f"Set {_OPT_IN_ENV}=1 to enable and follow the prerequisites "
    "in the module docstring."
)

pytestmark = pytest.mark.skipif(
    os.environ.get(_OPT_IN_ENV, "").strip() != "1",
    reason=_SKIP_REASON,
)

# --------------------------------------------------------------------------- #
# Configuration                                                                #
# --------------------------------------------------------------------------- #

ORCHESTRATOR_URL = os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:8000")
CALENDAR_AGENT_URL = os.environ.get("CALENDAR_AGENT_URL", "http://127.0.0.1:8003")

# Stable test event identifier -- used for both creation and cleanup lookup
_TEST_EVENT_SUMMARY = "Agent2Agent Travel Planner Integration Test"
_TEST_START_DATE = "2026-12-01"
_TEST_END_DATE = "2026-12-03"
_TEST_LOCATION = "Test Location -- Agent2Agent CI"
_TEST_DESCRIPTION = (
    "This event was created by the Agent2Agent Travel Planner live integration test. "
    "It is safe to delete."
)

# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #


def _check_service(url: str, service_name: str) -> None:
    """Assert that a service health endpoint is reachable and healthy."""
    try:
        resp = httpx.get(f"{url}/health", timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        assert data.get("status") == "healthy", (
            f"{service_name} health check returned non-healthy: {data}"
        )
    except httpx.RequestError as exc:
        pytest.fail(
            f"{service_name} is not reachable at {url}. "
            f"Please start it before running live tests. Error: {exc}"
        )


def _delete_event_from_google(event_id: str) -> bool:
    """Attempt to delete a Google Calendar event directly via the MCP auth layer.

    Returns True if deletion succeeded or the event was already gone; False on
    unexpected error.  Never raises -- cleanup must not mask test failures.
    """
    try:
        from mcp_servers.calendar_mcp.auth import get_calendar_service

        service = get_calendar_service()
        service.events().delete(calendarId="primary", eventId=event_id).execute()
        return True
    except Exception as exc:  # noqa: BLE001
        print(
            f"[live_calendar_test] Cleanup warning: could not delete {event_id}: {exc}"
        )
        return False


# --------------------------------------------------------------------------- #
# Fixtures                                                                     #
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module", autouse=True)
def verify_services_running():
    """Assert both Orchestrator and Calendar Agent are healthy before any test."""
    _check_service(ORCHESTRATOR_URL, "Orchestrator")
    _check_service(CALENDAR_AGENT_URL, "Calendar Agent")


@pytest.fixture(scope="module")
def http_client():
    """Shared synchronous HTTPX client for the test module."""
    with httpx.Client(timeout=60.0) as client:
        yield client


@pytest.fixture(scope="module")
def registered_calendar_agent(http_client):
    """Register the Calendar Agent with the Orchestrator for the test session."""
    resp = http_client.post(f"{CALENDAR_AGENT_URL}/register")
    if resp.status_code not in (200, 201):
        pytest.skip(
            f"Could not register Calendar Agent (HTTP {resp.status_code}). "
            "Ensure the Orchestrator is also running and reachable."
        )
    return resp.json()


# --------------------------------------------------------------------------- #
# Tests                                                                        #
# --------------------------------------------------------------------------- #


class TestLiveCalendarRegistration:
    """Verify Calendar Agent registration and Agent Card availability."""

    def test_calendar_agent_health(self, http_client):
        """Calendar Agent /health returns healthy."""
        resp = http_client.get(f"{CALENDAR_AGENT_URL}/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"
        assert resp.json()["service"] == "calendar-agent"

    def test_agent_card_endpoint(self, http_client):
        """Calendar Agent /.well-known/agent-card.json returns a valid Agent Card."""
        # The A2A SDK uses /.well-known/agent-card.json, not /.well-known/agent.json
        resp = http_client.get(f"{CALENDAR_AGENT_URL}/.well-known/agent-card.json")
        assert resp.status_code == 200
        card = resp.json()
        assert card.get("name") == "calendar-agent"
        skills = card.get("skills", [])
        skill_ids = [s.get("id") for s in skills]
        assert "calendar-scheduling" in skill_ids, (
            f"Expected 'calendar-scheduling' skill, got: {skill_ids}"
        )

    def test_registration_appears_in_orchestrator_registry(
        self, http_client, registered_calendar_agent
    ):
        """After registration, the Calendar Agent appears in /agents."""
        resp = http_client.get(f"{ORCHESTRATOR_URL}/agents")
        assert resp.status_code == 200
        data = resp.json()
        agent_ids = [a.get("id") for a in data.get("agents", [])]
        assert "calendar-agent" in agent_ids, (
            "Calendar Agent not in orchestrator registry. "
            f"Registered agents: {agent_ids}"
        )


class TestLiveCalendarProposal:
    """Verify the /tasks/calendar/propose endpoint against a live Orchestrator."""

    def test_propose_creates_draft(self, http_client, registered_calendar_agent):
        """POST /tasks/calendar/propose returns a proposal without creating an event."""
        payload = {
            "destination": "Test City",
            "start_date": _TEST_START_DATE,
            "end_date": _TEST_END_DATE,
            "summary": _TEST_EVENT_SUMMARY,
            "location": _TEST_LOCATION,
            "description": _TEST_DESCRIPTION,
        }
        resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/propose", json=payload
        )
        assert resp.status_code == 200, f"Propose failed: {resp.text}"
        data = resp.json()

        assert data["status"] == "proposed"
        assert data["is_created"] is False
        assert data["proposal_id"].startswith("prop_")
        assert data["draft"]["summary"] == _TEST_EVENT_SUMMARY
        assert data["draft"]["start_date"] == _TEST_START_DATE
        assert data["draft"]["end_date"] == _TEST_END_DATE
        print(
            f"\n[live] Proposal created: {data['proposal_id']} "
            f"(expires: {data['expires_at']})"
        )

    def test_propose_bad_dates_rejected(self, http_client, registered_calendar_agent):
        """Proposals with end_date before start_date are rejected (HTTP 400)."""
        payload = {
            "destination": "Nowhere",
            "start_date": "2026-12-05",
            "end_date": "2026-12-01",  # before start -- invalid
        }
        resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/propose", json=payload
        )
        assert resp.status_code == 400, (
            f"Expected 400, got {resp.status_code}: {resp.text}"
        )

    def test_propose_missing_summary_and_destination_rejected(
        self, http_client, registered_calendar_agent
    ):
        """Proposals without summary or destination are rejected (HTTP 400)."""
        payload = {
            "start_date": _TEST_START_DATE,
            "end_date": _TEST_END_DATE,
        }
        resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/propose", json=payload
        )
        assert resp.status_code == 400, (
            f"Expected 400, got {resp.status_code}: {resp.text}"
        )


class TestLiveCalendarConfirmAndCreate:
    """Two-stage live test: propose then confirm to create a real Google Calendar event.

    Each test that creates an event performs its own cleanup to prevent
    lingering test events in the user calendar.
    """

    def test_full_propose_then_confirm_creates_event(
        self, http_client, registered_calendar_agent
    ):
        """Full two-stage workflow: propose -> confirm -> verify event ID returned."""
        # Stage 1: Propose
        propose_payload = {
            "destination": "Integration Test City",
            "start_date": _TEST_START_DATE,
            "end_date": _TEST_END_DATE,
            "summary": _TEST_EVENT_SUMMARY,
            "location": _TEST_LOCATION,
            "description": _TEST_DESCRIPTION,
        }
        propose_resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/propose", json=propose_payload
        )
        assert propose_resp.status_code == 200, f"Propose failed: {propose_resp.text}"
        proposal_id = propose_resp.json()["proposal_id"]
        assert propose_resp.json()["is_created"] is False

        # Stage 2: Confirm
        confirm_payload = {
            "proposal_id": proposal_id,
            "confirmed": True,
        }
        confirm_resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/confirm", json=confirm_payload
        )
        assert confirm_resp.status_code == 200, f"Confirm failed: {confirm_resp.text}"
        result = confirm_resp.json()

        assert result["status"] == "confirmed"
        event_id = result.get("event_id")
        event_url = result.get("event_url")

        print(f"\n[live] Event created: id={event_id} url={event_url}")
        assert event_id, "Expected a real Google Calendar event ID in the response."

        # Cleanup -- delete the test event from Google Calendar
        if event_id:
            deleted = _delete_event_from_google(event_id)
            print(
                f"[live] Cleanup: {'deleted' if deleted else 'FAILED to delete'} "
                f"event {event_id}"
            )

    def test_confirm_without_confirmed_true_rejected(
        self, http_client, registered_calendar_agent
    ):
        """Confirm with confirmed=False is rejected with HTTP 400."""
        propose_payload = {
            "destination": "Test City",
            "start_date": _TEST_START_DATE,
            "end_date": _TEST_END_DATE,
        }
        propose_resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/propose", json=propose_payload
        )
        assert propose_resp.status_code == 200
        proposal_id = propose_resp.json()["proposal_id"]

        confirm_payload = {"proposal_id": proposal_id, "confirmed": False}
        resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/confirm", json=confirm_payload
        )
        assert resp.status_code == 400, (
            f"Expected 400 for confirmed=False, got {resp.status_code}: {resp.text}"
        )

    def test_confirm_unknown_proposal_returns_404(
        self, http_client, registered_calendar_agent
    ):
        """Confirming a non-existent proposal ID returns HTTP 404."""
        resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/confirm",
            json={"proposal_id": "prop_nonexistent_xyz", "confirmed": True},
        )
        assert resp.status_code == 404, (
            f"Expected 404 for unknown proposal, got {resp.status_code}: {resp.text}"
        )

    def test_duplicate_confirmation_rejected_with_409(
        self, http_client, registered_calendar_agent
    ):
        """A second confirmation of an already-confirmed proposal returns HTTP 409."""
        propose_payload = {
            "destination": "Duplicate Test City",
            "start_date": _TEST_START_DATE,
            "end_date": _TEST_END_DATE,
            "summary": _TEST_EVENT_SUMMARY + " Duplicate",
            "location": _TEST_LOCATION,
            "description": _TEST_DESCRIPTION,
        }
        propose_resp = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/propose", json=propose_payload
        )
        assert propose_resp.status_code == 200
        proposal_id = propose_resp.json()["proposal_id"]

        confirm_payload = {"proposal_id": proposal_id, "confirmed": True}

        # First confirmation -- should succeed
        first = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/confirm", json=confirm_payload
        )
        assert first.status_code == 200, f"First confirm failed: {first.text}"
        event_id = first.json().get("event_id")

        # Cleanup first event
        if event_id:
            _delete_event_from_google(event_id)

        # Second confirmation -- must be rejected as duplicate
        second = http_client.post(
            f"{ORCHESTRATOR_URL}/tasks/calendar/confirm", json=confirm_payload
        )
        assert second.status_code == 409, (
            "Expected 409 for duplicate confirmation, "
            f"got {second.status_code}: {second.text}"
        )


class TestLiveCalendarMCPDirect:
    """Directly test the MCP server layer (bypassing the agent) with real OAuth."""

    def test_mcp_create_and_cleanup_event(self):
        """Direct MCP server create_calendar_event round-trip with real OAuth."""
        try:
            from mcp_servers.calendar_mcp.auth import get_calendar_service
            from mcp_servers.calendar_mcp.server import create_calendar_event
        except ImportError as exc:
            pytest.skip(f"Cannot import Calendar MCP modules: {exc}")

        try:
            service = get_calendar_service()
        except Exception as exc:
            pytest.skip(f"Google Calendar service unavailable: {exc}")

        result = create_calendar_event(
            summary=_TEST_EVENT_SUMMARY + " MCP Direct",
            start_date=_TEST_START_DATE,
            end_date=_TEST_END_DATE,
            location=_TEST_LOCATION,
            description=_TEST_DESCRIPTION,
            service=service,
            raise_exceptions=False,
        )

        assert result.get("success") is True, (
            f"MCP create_calendar_event returned failure: {result}"
        )
        event_id = result.get("event_id")
        assert event_id, "Expected a real event_id from Google Calendar API."
        assert result.get("html_link"), (
            "Expected an html_link from Google Calendar API."
        )

        # RFC 5545 date conversion check: inclusive end + 1 day
        from datetime import datetime, timedelta

        expected_exclusive = (
            datetime.strptime(_TEST_END_DATE, "%Y-%m-%d") + timedelta(days=1)
        ).strftime("%Y-%m-%d")
        assert result.get("end_date_exclusive") == expected_exclusive, (
            f"Expected exclusive end {expected_exclusive}, "
            f"got {result.get('end_date_exclusive')}"
        )

        print(f"\n[live] MCP direct event: id={event_id} link={result['html_link']}")

        # Cleanup
        if event_id:
            deleted = _delete_event_from_google(event_id)
            print(
                f"[live] Cleanup: {'deleted' if deleted else 'FAILED to delete'} "
                f"event {event_id}"
            )

    def test_mcp_rejects_invalid_dates(self):
        """MCP server rejects end_date before start_date without hitting the API."""
        from mcp_servers.calendar_mcp.server import create_calendar_event

        result = create_calendar_event(
            summary="Bad Dates Test",
            start_date="2026-12-10",
            end_date="2026-12-05",  # before start
            raise_exceptions=False,
        )
        assert result.get("success") is False
        assert "error" in result
        print(f"\n[live] Expected error for bad dates: {result['error']}")
