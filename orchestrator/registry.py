from typing import Any

from a2a.client.card_resolver import parse_agent_card
from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.types import AgentCard
from a2a.utils.errors import InvalidParamsError
from a2a.utils.proto_utils import validate_proto_required_fields
from google.protobuf.json_format import ParseError

from shared.schemas import AgentResponse, SkillSummary


class RegistryValidationError(Exception):
    """Raised when an agent card cannot be parsed or fails field validation."""

    def __init__(self, message: str, details: Any = None):
        super().__init__(message)
        self.message = message
        self.details = details


class AgentRegistry:
    """In-memory agent registry storing validated A2A Agent Cards and metadata."""

    def __init__(self) -> None:
        self._agents: dict[str, tuple[AgentCard, AgentResponse]] = {}

    def register(
        self, card_data: dict[str, Any] | AgentCard
    ) -> tuple[AgentResponse, bool]:
        """Validate and register or update an agent card.

        Returns:
            A tuple of (AgentResponse, is_update).
        Raises:
            RegistryValidationError: If card validation fails.
        """
        # Parse into protobuf AgentCard if passed as a dictionary
        if isinstance(card_data, dict):
            try:
                card = parse_agent_card(card_data)
            except (ParseError, ValueError, TypeError) as e:
                raise RegistryValidationError(
                    f"Failed to parse agent card payload: {e}"
                ) from e
        elif isinstance(card_data, AgentCard):
            card = card_data
        else:
            raise RegistryValidationError(
                f"Unsupported card data type: {type(card_data).__name__}"
            )

        # Validate required fields according to A2A protobuf schema
        try:
            validate_proto_required_fields(card)
        except InvalidParamsError as e:
            raise RegistryValidationError(
                f"Agent card failed required field validation: {e.message}",
                details=e.data,
            ) from e

        agent_id = card.name
        if not agent_id:
            raise RegistryValidationError(
                "Agent card 'name' (identifier) cannot be empty"
            )

        is_update = agent_id in self._agents

        card_dict = agent_card_to_dict(card)
        url = ""
        if card.supported_interfaces:
            url = card.supported_interfaces[0].url
        elif "url" in card_dict:
            url = card_dict["url"]

        skills = [
            SkillSummary(
                id=s.id,
                name=s.name,
                description=s.description,
                tags=list(s.tags),
            )
            for s in card.skills
        ]

        capabilities = {
            "streaming": card.capabilities.streaming,
            "push_notifications": card.capabilities.push_notifications,
        }

        agent_resp = AgentResponse(
            id=agent_id,
            name=card.name,
            description=card.description,
            url=url,
            version=card.version or "1.0.0",
            skills=skills,
            capabilities=capabilities,
            card=card_dict,
        )

        self._agents[agent_id] = (card, agent_resp)
        return agent_resp, is_update

    def get(self, agent_id: str) -> AgentResponse | None:
        """Retrieve an agent response by agent identifier."""
        entry = self._agents.get(agent_id)
        return entry[1] if entry else None

    def get_card(self, agent_id: str) -> AgentCard | None:
        """Retrieve the raw A2A AgentCard proto message by agent identifier."""
        entry = self._agents.get(agent_id)
        return entry[0] if entry else None

    def list(self, skill: str | None = None) -> list[AgentResponse]:
        """List registered agents, optionally filtered by advertised skill id or tag."""
        agents = [entry[1] for entry in self._agents.values()]
        if not skill:
            return agents

        skill_lower = skill.lower()
        return [
            agent
            for agent in agents
            if any(
                skill_lower == s.id.lower()
                or skill_lower in s.name.lower()
                or any(skill_lower == t.lower() for t in s.tags)
                for s in agent.skills
            )
        ]

    def clear(self) -> None:
        """Reset the in-memory registry."""
        self._agents.clear()


# Application-scoped registry instance
registry = AgentRegistry()
