"""Automated tests for Phase 4 Weather MCP Resource Server and Dataset."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import UnexpectedResourceError

from mcp_servers.weather_mcp.server import (
    DEFAULT_DATA_FILE,
    WEATHER_RESOURCE_URI,
    create_weather_mcp_server,
    load_weather_dataset,
    server,
)

REQUIRED_FIELDS = {
    "destination",
    "date",
    "max_temp_c",
    "min_temp_c",
    "humidity_percent",
    "precipitation_mm",
    "description",
    "data_type",
}
EXPECTED_DESTINATIONS = {"Jaipur", "Bengaluru", "Delhi"}
EXPECTED_DATES = {f"2026-11-{day:02d}" for day in range(1, 31)}

# ==============================================================================
# Dataset Validation Tests
# ==============================================================================


def test_weather_dataset_file_exists_and_parses():
    """Dataset file exists on disk and parses into a valid list of records."""
    assert DEFAULT_DATA_FILE.is_file(), f"File missing at {DEFAULT_DATA_FILE}"
    records = load_weather_dataset(DEFAULT_DATA_FILE)
    assert isinstance(records, list)
    assert len(records) == 90


def test_weather_dataset_destinations_and_counts():
    """Dataset contains exactly Jaipur, Bengaluru, and Delhi with 30 records each."""
    records = load_weather_dataset()
    destinations = [r["destination"] for r in records]
    unique_destinations = set(destinations)
    assert unique_destinations == EXPECTED_DESTINATIONS
    for dest in EXPECTED_DESTINATIONS:
        dest_records = [r for r in records if r["destination"] == dest]
        assert len(dest_records) == 30, (
            f"{dest} expected 30 records, got {len(dest_records)}"
        )


def test_weather_dataset_date_coverage_and_no_duplicates():
    """Each destination covers every November 2026 date without duplicates."""
    records = load_weather_dataset()
    seen_pairs: set[tuple[str, str]] = set()
    for dest in EXPECTED_DESTINATIONS:
        dest_dates = {r["date"] for r in records if r["destination"] == dest}
        assert dest_dates == EXPECTED_DATES, (
            f"Missing or invalid dates for {dest}: {EXPECTED_DATES - dest_dates}"
        )
    for r in records:
        pair = (r["destination"], r["date"])
        assert pair not in seen_pairs, f"Duplicate destination/date: {pair}"
        seen_pairs.add(pair)


def test_weather_dataset_fields_and_synthetic_datatype():
    """All required fields exist and data_type is strictly 'synthetic'."""
    records = load_weather_dataset()
    for r in records:
        missing_fields = REQUIRED_FIELDS - set(r.keys())
        assert not missing_fields, f"Record {r} missing fields: {missing_fields}"
        assert r["data_type"] == "synthetic"


def test_weather_dataset_numeric_constraints():
    """Temperatures, humidity, and precipitation satisfy all numeric constraints."""
    records = load_weather_dataset()
    for r in records:
        max_temp = r["max_temp_c"]
        min_temp = r["min_temp_c"]
        humidity = r["humidity_percent"]
        precip = r["precipitation_mm"]
        assert isinstance(max_temp, (int, float))
        assert isinstance(min_temp, (int, float))
        assert isinstance(humidity, (int, float))
        assert isinstance(precip, (int, float))
        assert max_temp >= min_temp, (
            f"Max temp {max_temp} < min temp {min_temp} for {r}"
        )
        assert 0 <= humidity <= 100, f"Humidity {humidity} out of range 0-100"
        assert precip >= 0.0, f"Precipitation {precip} cannot be negative"
        desc = r["description"]
        assert isinstance(desc, str)
        assert len(desc.strip()) > 0, "Description must be non-empty"


# ==============================================================================
# MCP Resource Server Validation Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_mcp_server_exposes_documented_resource_uri():
    """Server exposes the expected resource URI via list_resources."""
    resources = await server.list_resources()
    uris = [str(res.uri) for res in resources]
    assert WEATHER_RESOURCE_URI in uris
    matched = next(r for r in resources if str(r.uri) == WEATHER_RESOURCE_URI)
    assert matched.mime_type == "application/json"
    assert "November 1-30, 2026" in (matched.description or "")


@pytest.mark.asyncio
async def test_mcp_client_reads_resource_end_to_end():
    """MCP Client reading the resource receives valid JSON matching the dataset."""
    disk_records = load_weather_dataset()
    async with Client(server) as client:
        res = await client.list_resources()
        client_uris = [str(r.uri) for r in res.resources]
        assert WEATHER_RESOURCE_URI in client_uris
        read_res = await client.read_resource(WEATHER_RESOURCE_URI)
        assert len(read_res.contents) == 1
        content_item = read_res.contents[0]
        assert content_item.mime_type == "application/json"
        parsed_data = json.loads(content_item.text)
        assert isinstance(parsed_data, list)
        assert len(parsed_data) == 90
        assert parsed_data == disk_records


@pytest.mark.asyncio
async def test_mcp_resource_read_only_nature():
    """Resource is strictly read-only and attempts to mutate are rejected."""
    assert not hasattr(server, "write_resource")
    assert not hasattr(server, "update_resource")
    initial_records = load_weather_dataset()
    contents = await server.read_resource(WEATHER_RESOURCE_URI)
    assert contents is not None
    after_records = load_weather_dataset()
    assert initial_records == after_records


def test_missing_dataset_file_produces_clear_error(tmp_path: Path):
    """Missing dataset file produces FileNotFoundError in loader."""
    missing_path = tmp_path / "missing_weather.json"
    with pytest.raises(FileNotFoundError) as exc_info:
        load_weather_dataset(missing_path)
    assert "not found" in str(exc_info.value)


@pytest.mark.asyncio
async def test_mcp_server_handles_missing_file_error(tmp_path: Path):
    """Server reading missing dataset produces UnexpectedResourceError."""
    missing_path = tmp_path / "missing.json"
    bad_server = create_weather_mcp_server(data_file_path=missing_path)
    with pytest.raises(UnexpectedResourceError) as exc_info:
        await bad_server.read_resource(WEATHER_RESOURCE_URI)
    assert isinstance(exc_info.value.__cause__, FileNotFoundError)


def test_malformed_dataset_file_produces_clear_error(tmp_path: Path):
    """Malformed JSON dataset file produces ValueError in loader."""
    malformed_file = tmp_path / "corrupt_weather.json"
    malformed_file.write_text("{ not valid json }", encoding="utf-8")
    with pytest.raises(ValueError) as exc_info:
        load_weather_dataset(malformed_file)
    assert "malformed JSON" in str(exc_info.value)


@pytest.mark.asyncio
async def test_mcp_server_handles_malformed_file_error(tmp_path: Path):
    """Server reading malformed JSON produces controlled UnexpectedResourceError."""
    malformed_file = tmp_path / "bad.json"
    malformed_file.write_text("invalid json content", encoding="utf-8")
    bad_server = create_weather_mcp_server(data_file_path=malformed_file)
    with pytest.raises(UnexpectedResourceError) as exc_info:
        await bad_server.read_resource(WEATHER_RESOURCE_URI)
    assert isinstance(exc_info.value.__cause__, ValueError)
