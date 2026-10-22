"""Tests for Google Calendar MCP Server and OAuth 2.0 authentication.

All tests run completely offline with mocked credentials and Google Calendar
API services. No real Google network calls or browser authorization flows are made.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httplib2
import pytest
from googleapiclient.errors import HttpError

from mcp_servers.calendar_mcp.auth import (
    CALENDAR_EVENTS_SCOPE,
    AuthorizationRequiredError,
    MissingCredentialsError,
    TokenRefreshError,
    get_calendar_service,
    get_credentials,
)
from mcp_servers.calendar_mcp.server import (
    create_calendar_event,
    create_calendar_mcp_server,
    validate_and_convert_dates,
)

# ============================================================================
# 1. Date Validation & Inclusive-to-Exclusive Conversion Tests
# ============================================================================


def test_inclusive_to_exclusive_date_conversion_multi_day():
    """Verify that multi-day trip end date is incremented by exactly one day."""
    start, end = validate_and_convert_dates("2026-11-01", "2026-11-05")
    assert start == "2026-11-01"
    assert end == "2026-11-06"


def test_inclusive_to_exclusive_date_conversion_same_day():
    """Verify single-day trip increments end date by one day."""
    start, end = validate_and_convert_dates("2026-11-01", "2026-11-01")
    assert start == "2026-11-01"
    assert end == "2026-11-02"


def test_inclusive_to_exclusive_date_conversion_month_and_year_rollover():
    """Verify end date calculation across month and year boundaries."""
    # Month boundary
    start_nov, end_nov = validate_and_convert_dates("2026-11-25", "2026-11-30")
    assert start_nov == "2026-11-25"
    assert end_nov == "2026-12-01"

    # Year boundary
    start_dec, end_dec = validate_and_convert_dates("2026-12-28", "2026-12-31")
    assert start_dec == "2026-12-28"
    assert end_dec == "2027-01-01"


@pytest.mark.parametrize(
    "bad_start,bad_end",
    [
        ("not-a-date", "2026-11-05"),
        ("2026-11-01", "not-a-date"),
        ("01/11/2026", "05/11/2026"),
        ("2026-13-01", "2026-13-05"),
        ("", "2026-11-05"),
        ("2026-11-01", ""),
    ],
)
def test_validate_dates_invalid_formats(bad_start: str, bad_end: str):
    """Verify ValueError is raised for invalid date formats."""
    with pytest.raises(ValueError, match="Invalid .* format"):
        validate_and_convert_dates(bad_start, bad_end)


def test_validate_dates_end_before_start():
    """Verify ValueError is raised when end_date precedes start_date."""
    with pytest.raises(ValueError, match="cannot be before start_date"):
        validate_and_convert_dates("2026-11-05", "2026-11-01")


# ============================================================================
# 2. Event Creation Tests (Mocked API)
# ============================================================================


def test_create_calendar_event_success():
    """Verify all-day event creation with valid payload and confirmed API response."""
    mock_service = MagicMock()
    mock_events = MagicMock()
    mock_insert = MagicMock()

    mock_service.events.return_value = mock_events
    mock_events.insert.return_value = mock_insert
    mock_insert.execute.return_value = {
        "id": "event_12345",
        "htmlLink": "https://www.google.com/calendar/event?eid=abc12345",
        "summary": "Jaipur Holiday",
        "start": {"date": "2026-11-01"},
        "end": {"date": "2026-11-06"},
        "location": "Jaipur, Rajasthan",
        "description": "Itinerary and hotel details",
    }

    result = create_calendar_event(
        summary="Jaipur Holiday",
        start_date="2026-11-01",
        end_date="2026-11-05",
        location="Jaipur, Rajasthan",
        description="Itinerary and hotel details",
        service=mock_service,
    )

    assert result["success"] is True
    assert result["event_id"] == "event_12345"
    assert result["html_link"] == "https://www.google.com/calendar/event?eid=abc12345"
    assert result["summary"] == "Jaipur Holiday"
    assert result["start_date"] == "2026-11-01"
    assert result["end_date"] == "2026-11-05"
    assert result["end_date_exclusive"] == "2026-11-06"
    assert "start_date and end_date are inclusive" in result["date_semantics"]
    assert "not confirmed bookings" in result["booking_notice"]
    assert result["location"] == "Jaipur, Rajasthan"

    # Verify Google Calendar API was called with exclusive end date
    mock_events.insert.assert_called_once_with(
        calendarId="primary",
        body={
            "summary": "Jaipur Holiday",
            "start": {"date": "2026-11-01"},
            "end": {"date": "2026-11-06"},
            "location": "Jaipur, Rajasthan",
            "description": "Itinerary and hotel details",
        },
    )


def test_create_calendar_event_missing_optional_fields():
    """Verify safe handling when Google Calendar API omits optional response fields."""
    mock_service = MagicMock()
    mock_events = MagicMock()
    mock_insert = MagicMock()

    mock_service.events.return_value = mock_events
    mock_events.insert.return_value = mock_insert
    # Response has id, but lacks htmlLink, location, and description
    mock_insert.execute.return_value = {
        "id": "minimal_event_99",
        "summary": "Minimal Trip",
        "start": {"date": "2026-11-01"},
        "end": {"date": "2026-11-02"},
    }

    result = create_calendar_event(
        summary="Minimal Trip",
        start_date="2026-11-01",
        end_date="2026-11-01",
        service=mock_service,
    )

    assert result["success"] is True
    assert result["event_id"] == "minimal_event_99"
    assert result["html_link"] is None
    assert result["location"] is None
    assert result["summary"] == "Minimal Trip"


def test_create_calendar_event_unconfirmed_response():
    """Verify failure result when API returns an empty or ID-less response."""
    mock_service = MagicMock()
    mock_service.events().insert().execute.return_value = {}

    result = create_calendar_event(
        summary="Trip",
        start_date="2026-11-01",
        end_date="2026-11-02",
        service=mock_service,
    )

    assert result["success"] is False
    assert "did not return a valid event confirmation" in result["error"]


def test_create_calendar_event_date_validation_failure():
    """Verify structured error return when input dates are invalid."""
    result = create_calendar_event(
        summary="Trip",
        start_date="2026-11-05",
        end_date="2026-11-01",
        service=MagicMock(),
    )

    assert result["success"] is False
    assert "Date validation error" in result["error"]


def test_create_calendar_event_api_insertion_error():
    """Verify HttpError during insertion is caught and sanitized."""
    mock_service = MagicMock()
    http_resp = httplib2.Response({"status": "403", "reason": "Quota Exceeded"})
    error = HttpError(http_resp, b'{"error": "Rate limit"}')

    mock_service.events().insert().execute.side_effect = error

    result = create_calendar_event(
        summary="Trip",
        start_date="2026-11-01",
        end_date="2026-11-02",
        service=mock_service,
    )

    assert result["success"] is False
    assert "Google Calendar API error: HTTP 403" in result["error"]


# ============================================================================
# 3. MCPServer Tool Integration Tests
# ============================================================================


@pytest.mark.asyncio
async def test_mcp_server_call_tool_create_event():
    """Verify create_calendar_event tool execution via MCPServer call_tool."""
    mock_service = MagicMock()
    mock_service.events().insert().execute.return_value = {
        "id": "mcp_evt_456",
        "htmlLink": "https://calendar.google.com/test",
        "summary": "Jaipur via MCP",
        "start": {"date": "2026-11-01"},
        "end": {"date": "2026-11-06"},
        "location": "Jaipur",
    }

    test_server = create_calendar_mcp_server(service_factory=lambda: mock_service)

    # Verify tool exists in tool list
    tools = await test_server.list_tools()
    assert any(t.name == "create_calendar_event" for t in tools)

    # Call tool through MCP server
    call_res = await test_server.call_tool(
        "create_calendar_event",
        arguments={
            "summary": "Jaipur via MCP",
            "start_date": "2026-11-01",
            "end_date": "2026-11-05",
            "location": "Jaipur",
        },
    )

    assert not call_res.is_error
    assert len(call_res.content) == 1
    data = json.loads(call_res.content[0].text)
    assert data["success"] is True
    assert data["event_id"] == "mcp_evt_456"
    assert data["start_date"] == "2026-11-01"
    assert data["end_date"] == "2026-11-05"
    assert data["end_date_exclusive"] == "2026-11-06"


# ============================================================================
# 4. OAuth Authentication Helper Tests
# ============================================================================


def test_auth_missing_credentials_file(tmp_path):
    """Verify MissingCredentialsError is raised when credentials.json does not exist."""
    missing_creds = tmp_path / "nonexistent_credentials.json"
    missing_token = tmp_path / "nonexistent_token.json"

    with pytest.raises(MissingCredentialsError, match="credentials file not found"):
        get_credentials(
            credentials_path=missing_creds,
            token_path=missing_token,
            allow_interactive=False,
        )


def test_auth_valid_existing_token(tmp_path):
    """Verify valid token file is loaded without refreshing or launching flow."""
    token_file = tmp_path / "token.json"
    token_file.write_text('{"token": "dummy_access_token"}', encoding="utf-8")

    mock_creds = MagicMock()
    mock_creds.valid = True
    mock_creds.expired = False

    with patch(
        "mcp_servers.calendar_mcp.auth.Credentials.from_authorized_user_file",
        return_value=mock_creds,
    ) as mock_from_file:
        creds = get_credentials(
            token_path=token_file,
            credentials_path=tmp_path / "creds.json",
            allow_interactive=False,
        )

        assert creds == mock_creds
        mock_from_file.assert_called_once_with(str(token_file), [CALENDAR_EVENTS_SCOPE])
        mock_creds.refresh.assert_not_called()


def test_auth_refresh_expired_token(tmp_path):
    """Verify expired token with refresh token triggers refresh and updates file."""
    token_file = tmp_path / "token.json"
    token_file.write_text('{"token": "old"}', encoding="utf-8")

    mock_creds = MagicMock()
    mock_creds.expired = True
    mock_creds.refresh_token = "valid_refresh_token"
    mock_creds.valid = True
    mock_creds.to_json.return_value = '{"token": "refreshed"}'

    with patch(
        "mcp_servers.calendar_mcp.auth.Credentials.from_authorized_user_file",
        return_value=mock_creds,
    ):
        creds = get_credentials(
            token_path=token_file,
            credentials_path=tmp_path / "creds.json",
            allow_interactive=False,
        )

        assert creds == mock_creds
        mock_creds.refresh.assert_called_once()
        assert token_file.read_text(encoding="utf-8") == '{"token": "refreshed"}'


def test_auth_refresh_failure_raises_token_refresh_error(tmp_path):
    """Verify TokenRefreshError is raised if refresh call fails."""
    token_file = tmp_path / "token.json"
    token_file.write_text('{"token": "old"}', encoding="utf-8")

    mock_creds = MagicMock()
    mock_creds.expired = True
    mock_creds.refresh_token = "invalid_refresh_token"
    mock_creds.refresh.side_effect = Exception("Revoked token")

    with patch(
        "mcp_servers.calendar_mcp.auth.Credentials.from_authorized_user_file",
        return_value=mock_creds,
    ):
        with pytest.raises(TokenRefreshError, match="Failed to refresh"):
            get_credentials(
                token_path=token_file,
                credentials_path=tmp_path / "creds.json",
                allow_interactive=False,
            )


def test_auth_disallows_interactive_by_default(tmp_path):
    """Verify AuthorizationRequiredError is raised when interactive mode is off."""
    creds_file = tmp_path / "credentials.json"
    creds_file.write_text('{"installed": {"client_id": "123"}}', encoding="utf-8")
    missing_token = tmp_path / "token.json"

    with pytest.raises(
        AuthorizationRequiredError, match="interactive authorization is disabled"
    ):
        get_credentials(
            credentials_path=creds_file,
            token_path=missing_token,
            allow_interactive=False,
        )


def test_get_calendar_service_builds_resource():
    """Verify get_calendar_service constructs the Google Calendar API Resource."""
    mock_creds = MagicMock()
    with patch("mcp_servers.calendar_mcp.auth.build") as mock_build:
        get_calendar_service(credentials=mock_creds)
        mock_build.assert_called_once_with(
            "calendar", "v3", credentials=mock_creds, cache_discovery=False
        )


def test_auth_expired_token_without_refresh_token(tmp_path):
    """Verify TokenRefreshError is raised if expired token has no refresh token."""
    token_file = tmp_path / "token.json"
    token_file.write_text('{"token": "expired"}', encoding="utf-8")

    mock_creds = MagicMock()
    mock_creds.expired = True
    mock_creds.refresh_token = None
    mock_creds.valid = False

    with patch(
        "mcp_servers.calendar_mcp.auth.Credentials.from_authorized_user_file",
        return_value=mock_creds,
    ):
        with pytest.raises(TokenRefreshError, match="lacks a refresh token"):
            get_credentials(
                token_path=token_file,
                credentials_path=tmp_path / "creds.json",
                allow_interactive=False,
            )


def test_auth_malformed_token_file_falls_back(tmp_path):
    """Verify malformed token JSON file is handled gracefully without crashing."""
    token_file = tmp_path / "token.json"
    token_file.write_text("invalid json content {{{", encoding="utf-8")
    missing_creds = tmp_path / "nonexistent_credentials.json"

    # Since token is corrupt and credentials file is missing,
    # MissingCredentialsError is raised
    with pytest.raises(MissingCredentialsError):
        get_credentials(
            token_path=token_file,
            credentials_path=missing_creds,
            allow_interactive=False,
        )
