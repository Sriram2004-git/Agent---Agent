"""MCP Client for the Hotel Agent.

Provides a typed interface to interact with the HasData Airbnb MCP server
via HTTP transport.
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import AsyncExitStack
from typing import Any, Optional

import httpx
from mcp import Client
from mcp.client import streamable_http

from orchestrator.config import settings

logger = logging.getLogger(__name__)


class AirbnbMCPError(Exception):
    """Base exception for Airbnb MCP Client errors."""

    pass


class AirbnbMCPConnectionError(AirbnbMCPError):
    """Raised when connection to the MCP server fails."""

    pass


class AirbnbMCPToolError(AirbnbMCPError):
    """Raised when a tool is missing or fails to execute."""

    pass


class AirbnbMCPResponseError(AirbnbMCPError):
    """Raised when the tool response is malformed."""

    pass


class AirbnbMCPClient:
    """Client for interacting with the HasData Airbnb MCP server.

    Uses the streamable_http_client transport with an API key header.
    """

    def __init__(self):
        # Read from environment via settings or os.getenv
        self.endpoint = os.getenv("AIRBNB_MCP_ENDPOINT") or getattr(
            settings, "airbnb_mcp_endpoint", None
        )
        self.api_key = os.getenv("AIRBNB_MCP_API_KEY") or getattr(
            settings, "airbnb_mcp_api_key", None
        )
        self._exit_stack = AsyncExitStack()
        self._client: Optional[Client] = None

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.disconnect()

    async def connect(self):
        """Establish a session with the MCP server."""
        if not self.endpoint or not self.api_key:
            raise AirbnbMCPConnectionError(
                "Missing AIRBNB_MCP_ENDPOINT or AIRBNB_MCP_API_KEY"
            )

        try:
            # Create an HTTP client with the required authentication header
            http_client = httpx.AsyncClient(
                headers={"x-api-key": self.api_key}, timeout=30.0
            )

            # Create the MCP transport
            streams = await self._exit_stack.enter_async_context(
                streamable_http.streamable_http_client(
                    self.endpoint, http_client=http_client
                )
            )

            class SimpleTransport:
                def __init__(self, read, write):
                    self.read = read
                    self.write = write

                async def __aenter__(self):
                    return self.read, self.write

                async def __aexit__(self, *args):
                    pass

                async def connect(self):
                    return self.read, self.write

            # Initialize the MCP Client
            transport = SimpleTransport(streams[0], streams[1])
            self._client = await self._exit_stack.enter_async_context(Client(transport))

        except (Exception, BaseExceptionGroup) as e:
            await self.disconnect()
            raise AirbnbMCPConnectionError(
                f"Failed to connect to Airbnb MCP: {e}"
            ) from e

    async def disconnect(self):
        """Close the MCP session and cleanup resources."""
        await self._exit_stack.aclose()
        self._client = None

    async def list_available_tools(self) -> list[str]:
        """Discover available tools on the server."""
        if not self._client:
            raise AirbnbMCPConnectionError("Client not connected")

        try:
            result = await self._client.list_tools()
            return [tool.name for tool in result.tools]
        except Exception as e:
            raise AirbnbMCPToolError(f"Failed to list tools: {e}") from e

    async def search_accommodations(
        self, location: str, checkin: str, checkout: str, adults: int = 2
    ) -> list[dict[str, Any]]:
        """
        Search for Airbnb listings using the
        'hasdata_airbnb_listing_getAirbnbListings' tool.
        """
        if not self._client:
            raise AirbnbMCPConnectionError("Client not connected")

        # Verify tool exists
        tools = await self.list_available_tools()
        tool_name = "hasdata_airbnb_listing_getAirbnbListings"
        if tool_name not in tools:
            raise AirbnbMCPToolError(f"Required tool '{tool_name}' not found on server")

        try:
            # Call the tool with the verified schema
            result = await self._client.call_tool(
                tool_name,
                arguments={
                    "location": location,
                    "checkIn": checkin,
                    "checkOut": checkout,
                    "adults": adults,
                },
            )

            # Parse the content
            if not result.content:
                return []

            # Assume the first content item is the JSON result
            content_item = result.content[0]
            if hasattr(content_item, "text"):
                data = json.loads(content_item.text)
            else:
                data = content_item

            if not isinstance(data, list):
                # HasData MCP wraps the response in 'json' -> 'properties'
                if isinstance(data, dict):
                    if "json" in data and isinstance(data["json"], dict):
                        data = data["json"].get("properties", [])
                    elif "properties" in data:
                        data = data["properties"]
                    elif "results" in data:
                        data = data["results"]
                    elif "listings" in data:
                        data = data["listings"]
                    else:
                        raise AirbnbMCPResponseError(
                            f"Expected list of listings, got {type(data).__name__}"
                        )
                else:
                    raise AirbnbMCPResponseError(
                        f"Expected list of listings, got {type(data).__name__}"
                    )

            # Normalize: only keep fields provided by the server
            return data

        except json.JSONDecodeError as e:
            raise AirbnbMCPResponseError(
                f"Failed to parse tool response JSON: {e}"
            ) from e
        except Exception as e:
            if isinstance(e, AirbnbMCPError):
                raise
            raise AirbnbMCPToolError(f"Error calling {tool_name}: {e}") from e
