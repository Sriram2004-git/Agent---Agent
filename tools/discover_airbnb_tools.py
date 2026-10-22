import asyncio
import json

import httpx
from mcp import Client
from mcp.client import streamable_http


async def main():
    # Use settings or env
    from orchestrator.config import settings

    endpoint = settings.airbnb_mcp_endpoint or "https://mcp.hasdata.com/mcp?apis=airbnb"
    api_key = settings.airbnb_mcp_api_key

    if not api_key:
        print("API Key missing")
        return

    try:
        async with httpx.AsyncClient(headers={"x-api-key": api_key}) as http_client:
            # The streamable_http_client is an async context manager
            # that yields a tuple (read, write)
            async with streamable_http.streamable_http_client(
                endpoint, http_client=http_client
            ) as streams:
                # streams is (read_stream, write_stream)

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
                    # Client.initialize() is not a method; the session
                    # is initialized in __aenter__
                    tools = await client.list_tools()
                    # Convert to dict for printing
                    tools_list = []
                    for tool in tools.tools:
                        tools_list.append(
                            {
                                "name": tool.name,
                                "description": tool.description,
                                "input_schema": tool.input_schema,
                            }
                        )
                    print(json.dumps(tools_list, indent=2))
    except Exception:
        import traceback

        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
