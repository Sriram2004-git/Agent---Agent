"""Weather MCP Resource Server.

Exposes synthetic November 2026 daily weather records for Jaipur, Bengaluru,
and Delhi via Model Context Protocol (MCP) resource `weather://november-2026/daily-data`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

# Relative resolution ensuring independent working directory behavior
DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_DATA_FILE = DATA_DIR / "november_2026_weather.json"

WEATHER_RESOURCE_URI = "weather://november-2026/daily-data"


def load_weather_dataset(file_path: Path | None = None) -> list[dict[str, Any]]:
    """Load and parse the synthetic weather dataset from disk.

    Args:
        file_path: Optional path to the weather JSON file.
            Defaults to DEFAULT_DATA_FILE.

    Returns:
        List of daily weather records as dictionaries.

    Raises:
        FileNotFoundError: If the dataset file does not exist.
        ValueError: If the file contains invalid or malformed JSON data.
    """
    path = file_path or DEFAULT_DATA_FILE
    if not path.is_file():
        raise FileNotFoundError(f"Weather dataset file not found at: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Weather dataset file contains malformed JSON: {exc}"
        ) from exc

    if not isinstance(data, list):
        raise ValueError(
            f"Weather dataset must be a JSON array, got {type(data).__name__}"
        )

    return data


def create_weather_mcp_server(
    data_file_path: Path | None = None,
    server_name: str = "weather-mcp-server",
) -> MCPServer:
    """Factory creating and configuring the Weather MCP Resource Server.

    Args:
        data_file_path: Custom path to dataset file (for testing failure scenarios).
        server_name: Name of the MCP server instance.

    Returns:
        Configured MCPServer exposing the weather resource.
    """
    server = MCPServer(server_name)

    @server.resource(
        WEATHER_RESOURCE_URI,
        name="november_2026_daily_weather",
        title="November 2026 Daily Weather Dataset",
        description=(
            "Synthetic daily weather records for Jaipur, Bengaluru, and Delhi "
            "for November 1-30, 2026."
        ),
        mime_type="application/json",
    )
    def get_november_weather() -> str:
        """Read and return the complete synthetic November 2026 weather dataset."""
        data = load_weather_dataset(data_file_path)
        return json.dumps(data, indent=2)

    return server


# Default module-level server instance
server = create_weather_mcp_server()


if __name__ == "__main__":
    server.run()
