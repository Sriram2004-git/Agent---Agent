"""Manual live smoke test for Airbnb MCP Server.

This script connects to the live HasData Airbnb MCP endpoint, inspects the schema
for 'hasdata_airbnb_listing_getAirbnbListings', and performs a minimal live search.

It is intended for manual invocation as a module from the project root:
    uv run python -m tests.live_airbnb_test

Requires live credentials in .env:
- AIRBNB_MCP_ENDPOINT
- AIRBNB_MCP_API_KEY
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

import httpx
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from orchestrator.config import settings


class SimpleTransport:
    """Adapts streamable HTTP streams to the MCP Client transport protocol."""

    def __init__(self, read, write):
        self.read = read
        self.write = write

    async def __aenter__(self):
        return self.read, self.write

    async def __aexit__(self, *args):
        pass

    async def connect(self):
        return self.read, self.write


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _extract_listings(data: Any) -> list[dict[str, Any]]:
    """Extract list of listings from various possible MCP response shapes."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        # HasData MCP wraps the scraper payload in 'json'
        if "json" in data and isinstance(data["json"], (dict, list)):
            return _extract_listings(data["json"])
        for key in ("properties", "results", "listings", "data", "stays", "items"):
            val = data.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


async def main() -> None:
    endpoint = os.getenv("AIRBNB_MCP_ENDPOINT") or getattr(
        settings, "airbnb_mcp_endpoint", ""
    )
    api_key = os.getenv("AIRBNB_MCP_API_KEY") or getattr(
        settings, "airbnb_mcp_api_key", ""
    )

    if not endpoint or not api_key:
        print(
            "ERROR: Missing AIRBNB_MCP_ENDPOINT or AIRBNB_MCP_API_KEY. "
            "Configure them in your .env or environment.",
            file=sys.stderr,
        )
        sys.exit(1)

    print(f"Connecting to Airbnb MCP endpoint: {endpoint}")
    try:
        async with httpx.AsyncClient(
            headers={"x-api-key": api_key}, timeout=45.0
        ) as http_client:
            async with streamable_http_client(
                endpoint, http_client=http_client
            ) as streams:
                transport = SimpleTransport(streams[0], streams[1])
                async with Client(transport) as client:
                    # 1. Discover tools and verify target tool schema
                    result = await client.list_tools()
                    tools = getattr(result, "tools", [])
                    print(f"Successfully connected. Found {len(tools)} tool(s).")

                    target_tool_name = "hasdata_airbnb_listing_getAirbnbListings"
                    target_tool = next(
                        (
                            t
                            for t in tools
                            if getattr(t, "name", "") == target_tool_name
                        ),
                        None,
                    )

                    if not target_tool:
                        print(
                            f"ERROR: Tool '{target_tool_name}' not found on server.",
                            file=sys.stderr,
                        )
                        available_names = [getattr(t, "name", "") for t in tools]
                        print(f"Available tools: {available_names}", file=sys.stderr)
                        sys.exit(1)

                    raw_schema = getattr(target_tool, "input_schema", {})
                    schema = raw_schema if isinstance(raw_schema, dict) else {}
                    props = schema.get("properties", {})
                    required = schema.get("required", [])

                    print(f"\nTool: {target_tool_name}")
                    print(f"Description: {getattr(target_tool, 'description', 'N/A')}")
                    print(f"Schema properties: {list(props.keys())}")
                    print(f"Required fields: {required}")

                    # 2. Build test search arguments conforming to schema
                    arguments: dict[str, Any] = {}
                    if "location" in props:
                        arguments["location"] = "Jaipur"
                    if "checkIn" in props:
                        arguments["checkIn"] = "2026-11-01"
                    elif "check_in" in props:
                        arguments["check_in"] = "2026-11-01"
                    if "checkOut" in props:
                        arguments["checkOut"] = "2026-11-05"
                    elif "check_out" in props:
                        arguments["check_out"] = "2026-11-05"
                    if "adults" in props:
                        arguments["adults"] = 2
                    elif "guests" in props:
                        arguments["guests"] = 2

                    print(f"\nExecuting search with arguments: {arguments}")

                    # 3. Call tool
                    call_result = await client.call_tool(
                        target_tool_name, arguments=arguments
                    )

                    if getattr(call_result, "is_error", False):
                        err_content = getattr(call_result, "content", [])
                        err_text = ""
                        for part in err_content:
                            err_text += getattr(part, "text", str(part))
                        clean_err = _redact(err_text, api_key)
                        print(
                            f"ERROR: Tool call returned error status: {clean_err}",
                            file=sys.stderr,
                        )
                        sys.exit(1)

                    # 4. Parse content
                    content_parts = getattr(call_result, "content", [])
                    raw_text = ""
                    for part in content_parts:
                        if hasattr(part, "text"):
                            raw_text += part.text
                        elif isinstance(part, str):
                            raw_text += part

                    if not raw_text.strip():
                        print(
                            "WARNING: Tool call succeeded but returned empty content.",
                            file=sys.stderr,
                        )
                        sys.exit(1)

                    parsed_data = json.loads(raw_text)
                    listings = _extract_listings(parsed_data)

                    # 5. Report summary
                    print("\n--- Live Airbnb MCP Search Summary ---")
                    print("Tool call status: SUCCESS")
                    print(f"Listing data returned: {bool(listings)}")
                    print(f"Total listings retrieved: {len(listings)}")

                    if listings:
                        sample = listings[0]
                        name = sample.get("name") or sample.get("title") or "Unknown"
                        raw_price = sample.get("price") or sample.get("rate")
                        if isinstance(raw_price, dict):
                            amt = (
                                raw_price.get("discountedPrice")
                                or raw_price.get("originalPrice")
                                or ""
                            )
                            qualifier = raw_price.get("qualifier", "")
                            price = f"{amt} {qualifier}".strip() or str(raw_price)
                        else:
                            price = raw_price or "N/A"
                        url = sample.get("url") or sample.get("link") or "N/A"
                        print(f"Sample listing: {name} | Price: {price} | URL: {url}")
                    else:
                        print(
                            "Notice: Response was valid JSON but contained no listings."
                        )

    except Exception as exc:
        err_msg = _redact(str(exc), api_key)
        print(
            f"ERROR: Failed during Airbnb MCP smoke test: "
            f"{type(exc).__name__}: {err_msg}",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
