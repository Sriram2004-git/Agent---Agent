import asyncio

import httpx
from mcp import Client
from mcp.client import streamable_http

from orchestrator.config import settings


async def main():
    endpoint = settings.airbnb_mcp_endpoint
    api_key = settings.airbnb_mcp_api_key

    try:
        async with httpx.AsyncClient(headers={"x-api-key": api_key}) as http_client:
            async with streamable_http.streamable_http_client(
                endpoint, http_client=http_client
            ) as streams:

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

                transport = SimpleTransport(streams[0], streams[1])
                async with Client(transport) as client:
                    tool_name = "hasdata_airbnb_listing_getAirbnbListings"
                    result = await client.call_tool(
                        tool_name,
                        arguments={
                            "location": "Jaipur",
                            "checkIn": "2026-11-01",
                            "checkOut": "2026-11-05",
                            "adults": 2,
                        },
                    )
                    print(result.content[0].text)
    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    asyncio.run(main())
