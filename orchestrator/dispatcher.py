"""Orchestrator task dispatcher.

Receives a DelegateRequest, resolves the requested capability against the
agent registry, and forwards the request to the correct specialist agent
using the A2A SDK client.  Returns a DelegateResponse or raises an
appropriate HTTPException.

Design notes
------------
- Agent URLs come exclusively from the registry; no URLs are hard-coded here.
- The A2A Client (JSONRPC transport) is created per-call using the stored
  AgentCard so no shared mutable state is held.
- All error paths (unknown skill, no registered agent, connection error,
  task failure) are caught and surfaced as structured HTTPExceptions.
"""

import logging
from uuid import uuid4

import httpx
from a2a.client import ClientConfig, ClientFactory
from a2a.client.errors import A2AClientError, A2AClientTimeoutError
from a2a.types import (
    Message,
    Part,
    Role,
    SendMessageRequest,
    StreamResponse,
    Task,
    TaskState,
)
from fastapi import HTTPException, status

from orchestrator.registry import AgentRegistry
from shared.schemas import DelegateRequest, DelegateResponse

logger = logging.getLogger(__name__)

# Timeout (seconds) to wait for a specialist agent to respond.
_AGENT_TIMEOUT_SECONDS = 30.0


def _build_request_text(req: DelegateRequest) -> str:
    """Format the structured delegation request as a JSON message for the agent.

    Both the hotel and weather agent executors accept JSON-encoded input.
    Using JSON ensures unambiguous parsing regardless of special characters in
    field values (e.g. destination names that contain spaces or quotes).
    """
    import json
    from typing import Any

    payload: dict[str, Any] = {
        "capability": req.capability,
        "destination": req.destination,
        "start_date": str(req.start_date),
        "end_date": str(req.end_date),
    }
    if req.summary:
        payload["summary"] = req.summary
    if req.location:
        payload["location"] = req.location
    if req.description:
        payload["description"] = req.description

    return json.dumps(payload)


def _extract_result_text(response: StreamResponse) -> tuple[str, str]:
    """Extract the human-readable result text and task state from a StreamResponse.

    Returns (result_text, task_state_name).
    """
    # Non-streaming path: a Task with artifacts
    if response.HasField("task"):
        task: Task = response.task
        state_name = TaskState.Name(task.status.state)
        parts: list[str] = []
        for artifact in task.artifacts:
            for part in artifact.parts:
                if part.HasField("text"):
                    parts.append(part.text)
        result = (
            "\n".join(parts) if parts else f"Task completed with state {state_name}"
        )
        return result, state_name

    # Immediate message path (agent replied with a Message instead of a Task)
    if response.HasField("message"):
        msg: Message = response.message
        parts = []
        for part in msg.parts:
            if part.HasField("text"):
                parts.append(part.text)
        return "\n".join(
            parts
        ) if parts else "Agent returned an empty message.", "COMPLETED"

    return "Agent returned an unrecognised response.", "UNKNOWN"


async def dispatch(
    req: DelegateRequest,
    registry: AgentRegistry,
    httpx_client: httpx.AsyncClient | None = None,
) -> DelegateResponse:
    """Resolve and delegate a task to the appropriate specialist agent.

    Args:
        req: The structured delegation request from the caller.
        registry: The orchestrator's in-memory agent registry.
        httpx_client: Optional HTTPX async client (e.g. configured with
            ASGITransport for testing).

    Returns:
        A DelegateResponse with the agent's result.

    Raises:
        HTTPException 422: When the requested capability has no registered provider.
        HTTPException 503: When the specialist agent is unreachable.
        HTTPException 502: When the specialist agent returns a failure or
                           unrecognised response.
    """
    # 1. Resolve capability -> registered agent
    matching = registry.list(skill=req.capability)
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"No registered agent supports capability '{req.capability}'. "
                "Register the agent first via POST /agents/register."
            ),
        )

    # Use the first matching agent (registry returns agents in insertion order).
    agent_resp = matching[0]
    agent_card = registry.get_card(agent_resp.id)
    if agent_card is None:
        # Shouldn't happen, but guard defensively.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Registry inconsistency: card for agent '{agent_resp.id}' is missing."
            ),
        )

    # 2. Build the A2A SendMessageRequest
    task_text = _build_request_text(req)
    send_req = SendMessageRequest(
        message=Message(
            message_id=str(uuid4()),
            role=Role.ROLE_USER,
            parts=[Part(text=task_text)],
        ),
    )

    # 3. Create the A2A client from the stored AgentCard using the JSONRPC transport.
    #    A new httpx client per-call keeps the dispatcher stateless when not provided.
    owns_client = httpx_client is None
    client_to_use = httpx_client or httpx.AsyncClient(timeout=_AGENT_TIMEOUT_SECONDS)
    client_config = ClientConfig(
        streaming=False,
        httpx_client=client_to_use,
    )
    factory = ClientFactory(client_config)

    try:
        a2a_client = factory.create(agent_card)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Could not create A2A client for agent '{agent_resp.id}': {exc}. "
                "Ensure the agent card advertises a compatible protocol binding."
            ),
        ) from exc

    # 4. Send the message and collect the response.
    try:
        if owns_client:
            async with client_to_use:
                last_response: StreamResponse | None = None
                async for stream_resp in a2a_client.send_message(send_req):
                    last_response = stream_resp
                    # For non-streaming agents a single event is the complete response.
                    break
        else:
            last_response = None
            async for stream_resp in a2a_client.send_message(send_req):
                last_response = stream_resp
                break

    except A2AClientTimeoutError as exc:
        logger.warning("Timeout waiting for agent %s: %s", agent_resp.id, exc)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=(
                f"Agent '{agent_resp.id}' did not respond within "
                f"{_AGENT_TIMEOUT_SECONDS}s."
            ),
        ) from exc
    except A2AClientError as exc:
        cause = exc.__cause__
        if isinstance(cause, httpx.ConnectError) or "connection" in str(exc).lower():
            logger.warning("Could not connect to agent %s: %s", agent_resp.id, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    f"Could not connect to agent '{agent_resp.id}' at "
                    f"{agent_resp.url}. Ensure the agent service is running."
                ),
            ) from exc
        logger.warning("A2A communication error with agent %s: %s", agent_resp.id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"A2A communication error with agent '{agent_resp.id}': {exc}",
        ) from exc
    except httpx.ConnectError as exc:
        logger.warning("Could not connect to agent %s: %s", agent_resp.id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Could not connect to agent '{agent_resp.id}' at {agent_resp.url}. "
                "Ensure the agent service is running."
            ),
        ) from exc
    except httpx.TimeoutException as exc:
        logger.warning("Timeout waiting for agent %s: %s", agent_resp.id, exc)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=(
                f"Agent '{agent_resp.id}' did not respond within "
                f"{_AGENT_TIMEOUT_SECONDS}s."
            ),
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error communicating with agent %s", agent_resp.id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Unexpected error from agent '{agent_resp.id}': {exc}",
        ) from exc

    if last_response is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Agent '{agent_resp.id}' returned an empty response stream.",
        )

    # 5. Extract result text and check for failure states.
    result_text, task_state = _extract_result_text(last_response)
    failed_states = {
        TaskState.Name(TaskState.TASK_STATE_FAILED),
        TaskState.Name(TaskState.TASK_STATE_REJECTED),
    }
    if task_state in failed_states:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Agent '{agent_resp.id}' reported task failure "
                f"(state={task_state}): {result_text}"
            ),
        )

    return DelegateResponse(
        capability=req.capability,
        agent_id=agent_resp.id,
        result=result_text,
        task_state=task_state,
    )
