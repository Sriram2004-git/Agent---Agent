from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from orchestrator.main import app
from orchestrator.schemas import PlanRequest
from shared.schemas import DelegateResponse

client = TestClient(app)

GEN_PATH = "orchestrator.planner.GeminiClient.generate_text"
DISPATCH_PATH = "orchestrator.planner.dispatch"
REGISTRY_PATH = "orchestrator.main.registry"


def _make_registry_mock():
    """Return a registry mock that reports both standard capabilities as registered."""
    mock = MagicMock()
    mock.list.side_effect = lambda skill=None: (
        [MagicMock()] if skill in ["weather-lookup", "accommodation-search"] else []
    )
    return mock


@pytest.mark.asyncio
async def test_integration_plan_success():
    """E2E Mocked: Successful plan with both services."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup, accommodation-search",
            "Synthesized itinerary with weather and hotel data.",
        ]
        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.side_effect = [
                DelegateResponse(
                    capability="weather-lookup",
                    agent_id="weather-agent",
                    result="Sunny",
                    task_state="COMPLETED",
                ),
                DelegateResponse(
                    capability="accommodation-search",
                    agent_id="hotel-agent",
                    result="Hotel Grand",
                    task_state="COMPLETED",
                ),
            ]

            with patch(REGISTRY_PATH, new=_make_registry_mock()):
                from orchestrator.main import plan_task

                resp = await plan_task(
                    PlanRequest(
                        destination="Jaipur",
                        start_date="2026-11-01",
                        end_date="2026-11-05",
                    )
                )

            assert (
                resp.itinerary == "Synthesized itinerary with weather and hotel data."
            )
            assert "weather-lookup" in resp.agent_contributions
            assert "accommodation-search" in resp.agent_contributions


@pytest.mark.asyncio
async def test_integration_plan_weather_only():
    """E2E Mocked: Weather-only request via requested_services."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = ["weather-lookup", "Weather-only plan."]
        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="weather-lookup",
                agent_id="weather-agent",
                result="Rainy",
                task_state="COMPLETED",
            )
            with patch(REGISTRY_PATH, new=_make_registry_mock()):
                from orchestrator.main import plan_task

                resp = await plan_task(
                    PlanRequest(
                        destination="Delhi",
                        start_date="2026-11-01",
                        end_date="2026-11-05",
                        requested_services=["weather"],
                    )
                )
            assert "weather-lookup" in resp.agent_contributions
            assert "accommodation-search" not in resp.agent_contributions


@pytest.mark.asyncio
async def test_integration_plan_partial_failure():
    """E2E Mocked: One agent fails."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup, accommodation-search",
            "Partial plan.",
        ]
        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.side_effect = [
                DelegateResponse(
                    capability="weather-lookup",
                    agent_id="weather-agent",
                    result="Sunny",
                    task_state="COMPLETED",
                ),
                Exception("Hotel Agent Down"),
            ]
            with patch(REGISTRY_PATH, new=_make_registry_mock()):
                from orchestrator.main import plan_task

                resp = await plan_task(
                    PlanRequest(
                        destination="Jaipur",
                        start_date="2026-11-01",
                        end_date="2026-11-05",
                    )
                )
            assert (
                "Error retrieving accommodation-search"
                in resp.agent_contributions["accommodation-search"]
            )


@pytest.mark.asyncio
async def test_integration_plan_empty_results():
    """E2E Mocked: Agents return no results."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup, accommodation-search",
            "No results found.",
        ]
        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="weather-lookup",
                agent_id="weather-agent",
                result="No data",
                task_state="COMPLETED",
            )
            with patch(REGISTRY_PATH, new=_make_registry_mock()):
                from orchestrator.main import plan_task

                resp = await plan_task(
                    PlanRequest(
                        destination="Unknown",
                        start_date="2026-11-01",
                        end_date="2026-11-05",
                    )
                )
            assert "No results found" in resp.itinerary


@pytest.mark.asyncio
async def test_integration_delegate_compatibility():
    """Verify POST /tasks/delegate still works."""
    from orchestrator.main import delegate_task
    from shared.schemas import DelegateRequest

    with patch("orchestrator.main.dispatch", new_callable=AsyncMock) as mock_dispatch:
        mock_dispatch.return_value = DelegateResponse(
            capability="weather-lookup",
            agent_id="weather-agent",
            result="Sunny",
            task_state="COMPLETED",
        )
        req = DelegateRequest(
            destination="Jaipur",
            start_date="2026-11-01",
            end_date="2026-11-05",
            capability="weather-lookup",
        )
        resp = await delegate_task(req)
        assert resp.result == "Sunny"
