import logging

from orchestrator.dispatcher import dispatch
from orchestrator.registry import AgentRegistry
from orchestrator.schemas import PlanRequest, PlanResponse
from shared.llm_client import GeminiClient
from shared.schemas import DelegateRequest

logger = logging.getLogger(__name__)


class PlanningFlow:
    """Coordinates the LLM-driven planning process.

    It analyzes the request, delegates to agents, and synthesizes the final result.
    """

    def __init__(self, registry: AgentRegistry, llm_client: GeminiClient):
        self.registry = registry
        self.llm_client = llm_client
        self.supported_capabilities = {"weather-lookup", "accommodation-search", "calendar-scheduling"}

    async def plan(self, req: PlanRequest) -> PlanResponse:
        # 1. Determine required capabilities using LLM
        required_caps = await self._analyze_requirements(req)

        # 2. Validate capabilities against registry
        validated_caps = self._validate_capabilities(required_caps)

        # 3. Execute delegations
        contributions = {}
        for cap in validated_caps:
            try:
                # Construct delegation request
                # For calendar-scheduling, we must provide a summary.
                summary = None
                if cap == "calendar-scheduling":
                    summary = f"Trip to {req.destination}"

                delegate_req = DelegateRequest(
                    destination=req.destination,
                    start_date=req.start_date,
                    end_date=req.end_date,
                    capability=cap,
                    summary=summary,
                )
                resp = await dispatch(delegate_req, self.registry)
                contributions[cap] = resp.result
            except Exception as e:
                logger.error(f"Capability {cap} failed: {e}")
                contributions[cap] = f"Error retrieving {cap}: {str(e)}"

        # 4. Synthesize final itinerary
        itinerary = await self._synthesize_itinerary(req, contributions)

        return PlanResponse(
            itinerary=itinerary,
            task_state="TASK_STATE_COMPLETED",
            agent_contributions=contributions,
        )

    async def _analyze_requirements(self, req: PlanRequest) -> list[str]:
        """Use Gemini to decide which capabilities are needed."""
        # If requested_services is provided, we can use it as a hint or override
        if req.requested_services:
            # Map simple names to capabilities
            mapping = {"hotel": "accommodation-search", "weather": "weather-lookup", "calendar": "calendar-scheduling"}

            # Validate that all requested services are supported
            for s in req.requested_services:
                if s not in mapping:
                    raise ValueError(f"Unsupported service requested: {s}")

            return [mapping[s] for s in req.requested_services]

        prompt = (
            f"Analyze this travel request: Destination={req.destination}, "
            f"Dates={req.start_date} to {req.end_date}. "
            "Which of these capabilities are needed: "
            "['weather-lookup', 'accommodation-search', 'calendar-scheduling']? "
            "Return ONLY a comma-separated list of the capability IDs."
        )

        response = await self.llm_client.generate_text(prompt)
        # Simple parsing of comma-separated list
        caps = [c.strip() for c in response.split(",") if c.strip()]
        return [c for c in caps if c in self.supported_capabilities]

    def _validate_capabilities(self, caps: list[str]) -> list[str]:
        """Ensure the requested capabilities are actually registered."""
        valid = []
        for cap in caps:
            # Check if any agent in the registry provides this skill
            if self.registry.list(skill=cap):
                valid.append(cap)
            else:
                logger.warning(
                    f"Capability {cap} is not provided by any registered agent."
                )
        return valid

    async def _synthesize_itinerary(
        self, req: PlanRequest, contributions: dict[str, str]
    ) -> str:
        """Use Gemini to merge agent results into a final plan."""
        context = "\n\n".join(
            [f"Capability {k}: {v}" for k, v in contributions.items()]
        )

        prompt = (
            f"Create a travel itinerary for {req.destination} from "
            f"{req.start_date} to {req.end_date}.\n\n"
            f"Agent Data:\n{context}\n\n"
            "Requirements:\n"
            "1. Use ONLY the provided data. "
            "Do not invent hotels, prices, or weather.\n"
            "2. Distinguish between live Airbnb results and synthetic weather data.\n"
            "3. If data for a service is missing or failed, explicitly state it.\n"
            "4. Maintain all URLs and prices exactly as provided.\n"
            "5. Be concise and professional."
        )

        return await self.llm_client.generate_text(prompt)
