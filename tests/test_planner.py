from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from orchestrator.main import app
from orchestrator.schemas import PlanRequest
from shared.schemas import DelegateResponse

# Use TestClient for FastAPI endpoint tests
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
async def test_plan_success_both_services():
    """Test successful planning with both weather and hotel agents."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup, accommodation-search",
            "Final synthesized itinerary with weather and hotel data.",
        ]

        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.side_effect = [
                DelegateResponse(
                    capability="weather-lookup",
                    agent_id="weather-agent",
                    result="Sunny in Jaipur",
                    task_state="COMPLETED",
                ),
                DelegateResponse(
                    capability="accommodation-search",
                    agent_id="hotel-agent",
                    result="Hotel Grand Jaipur",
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
                resp.itinerary
                == "Final synthesized itinerary with weather and hotel data."
            )
            assert "weather-lookup" in resp.agent_contributions
            assert "accommodation-search" in resp.agent_contributions
            assert mock_dispatch.call_count == 2


@pytest.mark.asyncio
async def test_plan_weather_only():
    """Test planning when only weather is requested/needed."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = ["weather-lookup", "Weather-only itinerary."]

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
                    )
                )

            assert "weather-lookup" in resp.agent_contributions
            assert "accommodation-search" not in resp.agent_contributions
            assert mock_dispatch.call_count == 1


@pytest.mark.asyncio
async def test_plan_invalid_capability():
    """Test handling of an unregistered capability proposed by LLM."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = ["flight-search", "Itinerary with no data."]

        empty_registry = MagicMock()
        empty_registry.list.return_value = []

        with patch(REGISTRY_PATH, new=empty_registry):
            from orchestrator.main import plan_task

            resp = await plan_task(
                PlanRequest(
                    destination="Jaipur",
                    start_date="2026-11-01",
                    end_date="2026-11-05",
                )
            )

        assert resp.agent_contributions == {}
        assert "no data" in resp.itinerary.lower()


@pytest.mark.asyncio
async def test_plan_partial_failure():
    """Test planning when one agent fails and the other succeeds."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup, accommodation-search",
            "Partial itinerary.",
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

            assert "weather-lookup" in resp.agent_contributions
            assert "accommodation-search" in resp.agent_contributions
            assert (
                "Error retrieving accommodation-search"
                in resp.agent_contributions["accommodation-search"]
            )


@pytest.mark.asyncio
async def test_delegate_backward_compatibility():
    """Ensure POST /tasks/delegate still works as expected."""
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
        assert resp.agent_id == "weather-agent"
        assert resp.result == "Sunny"


@pytest.mark.asyncio
async def test_plan_unsupported_service():
    """Test that requesting an unsupported service raises a ValueError."""
    from orchestrator.main import plan_task

    with pytest.raises(ValueError) as excinfo:
        await plan_task(
            PlanRequest(
                destination="Jaipur",
                start_date="2026-11-01",
                end_date="2026-11-05",
                requested_services=["flight"],
            )
        )
    assert "Unsupported service requested: flight" in str(excinfo.value)


@pytest.mark.asyncio
async def test_plan_both_agents_fail():
    """Test planning when all requested agents fail."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup, accommodation-search",
            "Itinerary with no data.",
        ]
        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.side_effect = Exception("Service Unavailable")
            with patch(REGISTRY_PATH, new=_make_registry_mock()):
                from orchestrator.main import plan_task

                resp = await plan_task(
                    PlanRequest(
                        destination="Jaipur",
                        start_date="2026-11-01",
                        end_date="2026-11-05",
                    )
                )
            contributions = resp.agent_contributions
            assert "Error retrieving weather-lookup" in contributions["weather-lookup"]
            assert (
                "Error retrieving accommodation-search"
                in contributions["accommodation-search"]
            )


@pytest.mark.asyncio
async def test_plan_synthesis_failure():
    """Test handling of a failure during the final synthesis step."""
    with patch(GEN_PATH, new_callable=AsyncMock) as mock_gen:
        mock_gen.side_effect = [
            "weather-lookup",
            Exception("LLM Synthesis Error"),
        ]
        with patch(DISPATCH_PATH, new_callable=AsyncMock) as mock_dispatch:
            mock_dispatch.return_value = DelegateResponse(
                capability="weather-lookup",
                agent_id="weather-agent",
                result="Sunny",
                task_state="COMPLETED",
            )
            with patch(REGISTRY_PATH, new=_make_registry_mock()):
                from orchestrator.main import plan_task

                with pytest.raises(Exception) as excinfo:
                    await plan_task(
                        PlanRequest(
                            destination="Jaipur",
                            start_date="2026-11-01",
                            end_date="2026-11-05",
                        )
                    )
            assert "LLM Synthesis Error" in str(excinfo.value)
