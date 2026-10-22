"""MCP Client for the Calendar Agent.

Provides a typed interface to invoke the `create_calendar_event` tool on the
Calendar MCP Server.

Transport choice
----------------
The Calendar MCP server (``mcp_servers.calendar_mcp.server``) registers its
tool on an ``MCPServer`` instance — the same pattern used by the Weather MCP
server.  We therefore use the identical in-process ``Client(MCPServer)``
transport (``mcp.client.Client``).  No HTTP or subprocess transport is needed
or compatible with the current server implementation.

If the server is later refactored to expose an HTTP transport, the client
constructor can be updated independently without touching the agent logic.
"""

from __future__ import annotations

import logging
from typing import Any

from mcp.client import Client
from mcp.server.mcpserver import MCPServer

from mcp_servers.calendar_mcp.server import create_calendar_mcp_server

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Exceptions                                                                   #
# --------------------------------------------------------------------------- #


class CalendarMCPClientError(Exception):
    """Base exception for Calendar MCP Client errors."""


class CalendarMCPConnectionError(CalendarMCPClientError):
    """Raised when the in-process MCP session cannot be established."""


class CalendarMCPToolError(CalendarMCPClientError):
    """Raised when the ``create_calendar_event`` tool returns an error result."""


# --------------------------------------------------------------------------- #
# Client                                                                       #
# --------------------------------------------------------------------------- #


class CalendarMCPClient:
    """Client for the Google Calendar MCP Server.

    Uses an in-process ``mcp.client.Client`` session backed by a local
    ``MCPServer`` instance, mirroring the WeatherMCPClient pattern.

    No OAuth credentials are managed here; they are handled entirely inside
    the MCP server via ``mcp_servers.calendar_mcp.auth``.
    """

    def __init__(self, server_instance: MCPServer | None = None) -> None:
        """Initialise the Calendar MCP Client.

        Args:
            server_instance: Optional ``MCPServer`` instance for in-process use.
                If ``None``, the default server is created via
                ``create_calendar_mcp_server()``.
        """
        self._server = server_instance or create_calendar_mcp_server()

    async def create_event(
        self,
        summary: str,
        start_date: str,
        end_date: str,
        location: str | None = None,
        description: str | None = None,
        calendar_id: str = "primary",
    ) -> dict[str, Any]:
        """Invoke the ``create_calendar_event`` MCP tool.

        Passes the user-supplied inclusive trip dates directly to the tool.
        The server is responsible for converting the inclusive ``end_date`` to
        Google Calendar's exclusive end date (+1 day); do not adjust dates here.

        Args:
            summary: Event title / summary.
            start_date: Inclusive trip start date (YYYY-MM-DD).
            end_date: Inclusive trip end date (YYYY-MM-DD).
            location: Optional location string.
            description: Optional notes or itinerary detail.
            calendar_id: Target Google Calendar ID (default: ``"primary"``).

        Returns:
            The raw result dictionary returned by the MCP tool, containing at
            minimum ``success``, ``event_id``, ``html_link``, ``start_date``,
            ``end_date``, and ``end_date_exclusive`` on success, or
            ``success: False`` and ``error`` on failure.

        Raises:
            CalendarMCPConnectionError: If the MCP session cannot be opened.
            CalendarMCPToolError: If the tool signals an error result.
        """
        args: dict[str, Any] = {
            "summary": summary,
            "start_date": start_date,
            "end_date": end_date,
            "calendar_id": calendar_id,
        }
        if location is not None:
            args["location"] = location
        if description is not None:
            args["description"] = description

        try:
            async with Client(self._server) as client:
                call_res = await client.call_tool(
                    "create_calendar_event", arguments=args
                )
        except Exception as exc:
            # Do not log exc detail in case it contains credentials context.
            logger.error(
                "CalendarMCPClient: failed to open MCP session or invoke tool: %s",
                type(exc).__name__,
            )
            raise CalendarMCPConnectionError(
                f"MCP connection failed: {type(exc).__name__}"
            ) from exc

        # The tool result comes back as a list of content items; parse the first.
        import json

        if call_res.is_error:
            # MCP error-level response (not a tool-level {success: false})
            raw = ""
            if call_res.content:
                item = call_res.content[0]
                raw = getattr(item, "text", str(item))
            raise CalendarMCPToolError(f"MCP tool returned an error: {raw}")

        if not call_res.content:
            raise CalendarMCPToolError("MCP tool returned empty content.")

        item = call_res.content[0]
        raw_text = getattr(item, "text", None)
        if raw_text is None:
            raise CalendarMCPToolError(
                f"MCP tool content item has no text field: {type(item).__name__}"
            )

        try:
            result: dict[str, Any] = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise CalendarMCPToolError(
                f"Failed to parse MCP tool response JSON: {exc}"
            ) from exc

        if not isinstance(result, dict):
            raise CalendarMCPToolError(
                f"Expected dict from MCP tool, got {type(result).__name__}"
            )

        # Propagate tool-level failure without inventing additional context.
        if not result.get("success"):
            error_msg = result.get("error", "Unknown tool error")
            raise CalendarMCPToolError(f"Calendar event creation failed: {error_msg}")

        return result
