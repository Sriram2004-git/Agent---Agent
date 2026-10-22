import asyncio
import json

from a2a.server.agent_execution import RequestContext
from a2a.server.events.event_queue import EventQueue

from agents.hotel_agent.agent import HotelAgentExecutor


class MockRequestContext(RequestContext):
    def __init__(self, user_input: str):
        super().__init__(call_context=None, task_id="test-task", context_id="test-ctx")
        self._user_input = user_input

    def get_user_input(self) -> str:
        return self._user_input


class MockEventQueue(EventQueue):
    def __init__(self):
        self.artifacts = []

    async def add_artifact(self, parts, name):
        self.artifacts.append((name, parts))

    async def complete(self):
        pass

    async def cancel(self):
        pass

    async def enqueue_event(self, event):
        pass


async def main():
    # Input payload as the orchestrator would send it
    payload = {
        "destination": "Jaipur",
        "start_date": "2026-11-01",
        "end_date": "2026-11-05",
        "guests": 2,
    }
    user_input = json.dumps(payload)

    ctx = MockRequestContext(user_input)
    queue = MockEventQueue()
    executor = HotelAgentExecutor()

    print("Executing Hotel Agent search for Jaipur...")
    await executor.execute(ctx, queue)

    # Extract the result
    for name, parts in queue.artifacts:
        if name == "accommodation-result":
            print("\n--- LIVE SEARCH RESULT ---")
            print(parts[0].text)
            print("--------------------------")
            return

    print("No accommodation result found in artifacts.")


if __name__ == "__main__":
    asyncio.run(main())
