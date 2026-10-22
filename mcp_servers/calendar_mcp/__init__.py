"""Google Calendar MCP Server package.

Provides a Model Context Protocol (MCP) server exposing tools to interact
with Google Calendar via OAuth 2.0.
"""

from __future__ import annotations

from mcp_servers.calendar_mcp.auth import (
    CALENDAR_EVENTS_SCOPE,
    AuthorizationRequiredError,
    GoogleCalendarAuthError,
    MissingCredentialsError,
    TokenRefreshError,
    get_calendar_service,
    get_credentials,
)
from mcp_servers.calendar_mcp.server import (
    create_calendar_event,
    create_calendar_mcp_server,
    server,
    validate_and_convert_dates,
)

__all__ = [
    "AuthorizationRequiredError",
    "CALENDAR_EVENTS_SCOPE",
    "GoogleCalendarAuthError",
    "MissingCredentialsError",
    "TokenRefreshError",
    "create_calendar_event",
    "create_calendar_mcp_server",
    "get_calendar_service",
    "get_credentials",
    "server",
    "validate_and_convert_dates",
]
