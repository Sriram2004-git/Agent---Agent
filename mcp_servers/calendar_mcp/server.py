"""Google Calendar MCP Tool Server.

Exposes the `create_calendar_event` tool via Model Context Protocol (MCP)
for scheduling travel itineraries as all-day calendar events.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Callable

from googleapiclient.errors import HttpError
from mcp.server.mcpserver import MCPServer

from mcp_servers.calendar_mcp.auth import (
    GoogleCalendarAuthError,
    get_calendar_service,
)

logger = logging.getLogger(__name__)


def validate_and_convert_dates(start_date: str, end_date: str) -> tuple[str, str]:
    """Validate travel dates and convert inclusive end date to Google's exclusive date.

    Google Calendar all-day events use RFC 5545 semantics where the end date
    is exclusive. A trip from 2026-11-01 through 2026-11-05 must have
    start: 2026-11-01 and end: 2026-11-06.

    Args:
        start_date: Start date string (YYYY-MM-DD).
        end_date: Inclusive trip end date string (YYYY-MM-DD).

    Returns:
        Tuple of (start_date, exclusive_end_date).

    Raises:
        ValueError: If dates are malformed or end_date < start_date.
    """
    try:
        d_start = datetime.strptime(start_date, "%Y-%m-%d").date()
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"Invalid start_date format: '{start_date}'. Expected YYYY-MM-DD."
        ) from exc

    try:
        d_end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"Invalid end_date format: '{end_date}'. Expected YYYY-MM-DD."
        ) from exc

    if d_end < d_start:
        raise ValueError(
            f"end_date ({end_date}) cannot be before start_date ({start_date})."
        )

    # Convert inclusive final day to exclusive end date (+1 day)
    d_exclusive_end = d_end + timedelta(days=1)
    return d_start.strftime("%Y-%m-%d"), d_exclusive_end.strftime("%Y-%m-%d")


def _sanitize_http_error(exc: HttpError) -> str:
    """Format an HttpError safely without leaking credentials."""
    status_code = (
        getattr(exc.resp, "status", "Unknown") if hasattr(exc, "resp") else "Unknown"
    )
    reason = getattr(exc, "reason", "HTTP request error")
    return f"HTTP {status_code}: {reason}"


def create_calendar_event(
    summary: str,
    start_date: str,
    end_date: str,
    location: str | None = None,
    description: str | None = None,
    calendar_id: str = "primary",
    service: Any = None,
    service_factory: Callable[[], Any] | None = None,
    raise_exceptions: bool = False,
) -> dict[str, Any]:
    """Create an all-day event in Google Calendar.

    Args:
        summary: Event title / summary.
        start_date: Start date (YYYY-MM-DD).
        end_date: Inclusive end date (YYYY-MM-DD).
        location: Optional location description or address.
        description: Optional notes, lodging details, or itinerary summary.
        calendar_id: Target calendar identifier. Defaults to 'primary'.
        service: Optional pre-configured Google Calendar API Resource.
        service_factory: Optional factory callable producing a Calendar API Resource.
        raise_exceptions: If True, re-raises validation and API exceptions.

    Returns:
        Structured response dictionary containing status and event details.
    """
    # 1. Validate dates and convert to Google Calendar exclusive format
    try:
        start_str, exclusive_end_str = validate_and_convert_dates(start_date, end_date)
    except ValueError as exc:
        if raise_exceptions:
            raise
        return {"success": False, "error": f"Date validation error: {exc}"}

    # 2. Acquire Calendar API service
    try:
        if service is not None:
            cal_service = service
        elif service_factory is not None:
            cal_service = service_factory()
        else:
            cal_service = get_calendar_service()
    except GoogleCalendarAuthError as exc:
        if raise_exceptions:
            raise
        return {"success": False, "error": f"Authentication error: {exc}"}
    except Exception as exc:
        if raise_exceptions:
            raise
        return {
            "success": False,
            "error": (
                f"Failed to initialize Calendar service: {type(exc).__name__}: {exc}"
            ),
        }

    # 3. Construct event payload
    event_body: dict[str, Any] = {
        "summary": summary,
        "start": {"date": start_str},
        "end": {"date": exclusive_end_str},
    }
    if location:
        event_body["location"] = location
    if description:
        event_body["description"] = description

    # 4. Execute insertion
    try:
        created = (
            cal_service.events()
            .insert(calendarId=calendar_id, body=event_body)
            .execute()
        )
    except HttpError as exc:
        err_msg = _sanitize_http_error(exc)
        if raise_exceptions:
            raise
        return {"success": False, "error": f"Google Calendar API error: {err_msg}"}
    except Exception as exc:
        if raise_exceptions:
            raise
        return {
            "success": False,
            "error": f"Failed to create event: {type(exc).__name__}: {exc}",
        }

    # 5. Confirm event creation
    if not isinstance(created, dict) or not created.get("id"):
        if raise_exceptions:
            raise RuntimeError(
                "Google Calendar API did not return a valid event confirmation."
            )
        return {
            "success": False,
            "error": "Google Calendar API did not return a valid event confirmation.",
        }

    start_date_out = (
        created.get("start", {}).get("date")
        if isinstance(created.get("start"), dict)
        else start_str
    )
    end_date_out = (
        created.get("end", {}).get("date")
        if isinstance(created.get("end"), dict)
        else exclusive_end_str
    )

    return {
        "success": True,
        "event_id": created.get("id"),
        "html_link": created.get("htmlLink"),
        "summary": created.get("summary", summary),
        "start_date": start_date_out or start_str,
        "end_date": end_date,
        "end_date_exclusive": end_date_out or exclusive_end_str,
        "date_semantics": (
            "All-day event: start_date and end_date are inclusive trip dates; "
            "end_date_exclusive is the Google Calendar exclusive API boundary (+1 day)."
        ),
        "location": created.get("location", location),
        "booking_notice": (
            "Accommodation details (if present) are search suggestions, "
            "not confirmed bookings."
        ),
    }


def create_calendar_mcp_server(
    service_factory: Callable[[], Any] | None = None,
    server_name: str = "calendar-mcp-server",
) -> MCPServer:
    """Factory creating and configuring the Google Calendar MCP Server.

    Args:
        service_factory: Optional factory callable returning a Google Calendar
            API service resource.
        server_name: Name of the MCPServer instance.

    Returns:
        Configured MCPServer with registered `create_calendar_event` tool.
    """
    mcp_server = MCPServer(server_name)

    @mcp_server.tool(
        name="create_calendar_event",
        description=(
            "Creates an all-day travel event in Google Calendar with trip summary, "
            "dates, and optional lodging or itinerary notes."
        ),
    )
    def tool_create_calendar_event(
        summary: str,
        start_date: str,
        end_date: str,
        location: str | None = None,
        description: str | None = None,
        calendar_id: str = "primary",
    ) -> dict[str, Any]:
        """Tool handler for create_calendar_event."""
        return create_calendar_event(
            summary=summary,
            start_date=start_date,
            end_date=end_date,
            location=location,
            description=description,
            calendar_id=calendar_id,
            service_factory=service_factory,
            raise_exceptions=False,
        )

    return mcp_server


# Default module-level server instance
server = create_calendar_mcp_server()


if __name__ == "__main__":
    server.run()
