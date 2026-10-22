"""MCP Client for the Weather Agent.

Provides a typed interface to retrieve synthetic weather records from the
Weather MCP Server.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.client import Client
from mcp.server.mcpserver import MCPServer

from mcp_servers.weather_mcp.server import (
    WEATHER_RESOURCE_URI,
    create_weather_mcp_server,
)

logger = logging.getLogger(__name__)


class WeatherMCPClientError(Exception):
    """Base exception for Weather MCP Client errors."""


class WeatherMCPConnectionError(WeatherMCPClientError):
    """Raised when connection to the MCP server fails."""


class WeatherMCPResourceError(WeatherMCPClientError):
    """Raised when reading the weather resource fails."""


class WeatherMCPClient:
    """Client for interacting with the Weather MCP Server.

    This client uses an in-process session for local integration,
    connecting directly to the MCPServer instance.
    """

    def __init__(self, server_instance: MCPServer | None = None):
        """Initialize the Weather MCP Client.

        Args:
            server_instance: Optional MCPServer instance for in-process connection.
                If None, a default server is created.
        """
        self._server = server_instance or create_weather_mcp_server()

    async def get_weather_records(self) -> list[dict[str, Any]]:
        """Retrieve the complete synthetic weather dataset from the MCP resource.

        Returns:
            List of daily weather records.

        Raises:
            WeatherMCPConnectionError: If the client session cannot be established.
            WeatherMCPResourceError: If the resource is missing or malformed.
        """
        try:
            async with Client(self._server) as client:
                # Read the resource
                read_res = await client.read_resource(WEATHER_RESOURCE_URI)

                if not read_res.contents:
                    raise WeatherMCPResourceError("Resource returned no content.")

                content_item = read_res.contents[0]
                if content_item.mime_type != "application/json":
                    raise WeatherMCPResourceError(
                        f"Expected application/json, got {content_item.mime_type}"
                    )

                try:
                    data = json.loads(content_item.text)
                except json.JSONDecodeError as exc:
                    raise WeatherMCPResourceError(
                        f"Failed to parse resource JSON: {exc}"
                    ) from exc

                if not isinstance(data, list):
                    raise WeatherMCPResourceError(
                        f"Expected JSON array, got {type(data).__name__}"
                    )

                return data
        except Exception as exc:
            if isinstance(exc, WeatherMCPResourceError):
                raise
            logger.exception("Unexpected error during MCP resource read")
            raise WeatherMCPConnectionError(f"MCP connection failed: {exc}") from exc

    async def get_filtered_weather(
        self, destination: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        """Retrieve weather records filtered by destination and date range.

        Args:
            destination: Target city name.
            start_date: Start date in ISO format (YYYY-MM-DD).
            end_date: End date in ISO format (YYYY-MM-DD).

        Returns:
            Filtered list of weather records.

        Raises:
            WeatherMCPClientError: If data retrieval or filtering fails.
        """
        all_records = await self.get_weather_records()

        # Filter by destination and inclusive date range
        filtered = [
            r
            for r in all_records
            if r.get("destination") == destination
            and start_date <= r.get("date", "") <= end_date
        ]

        return filtered
