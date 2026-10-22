import asyncio

import httpx

from orchestrator.config import settings


async def run_live_smoke_test():
    print("--- Starting Live Integration Smoke Test ---")

    # 1. Check Configuration
    endpoint = settings.orchestrator_url
    api_key = settings.gemini_api_key

    if not api_key:
        print("ERROR: GEMINI_API_KEY not found in environment. Skipping live test.")
        return

    print(f"Targeting Orchestrator at: {endpoint}")

    # 2. Execute Plan Request
    payload = {
        "destination": "Jaipur",
        "start_date": "2026-11-01",
        "end_date": "2026-11-05",
        "requested_services": ["hotel", "weather"],
    }

    try:
        async with httpx.AsyncClient() as client:
            print("Sending request to /tasks/plan...")
            response = await client.post(
                f"{endpoint}/tasks/plan", json=payload, timeout=60.0
            )

            if response.status_code != 200:
                print(f"ERROR: Request failed with status {response.status_code}")
                print(f"Response: {response.text}")
                return

            data = response.json()
            print("\n--- Live Response Received ---")
            print(f"Task State: {data.get('task_state')}")
            print(f"Itinerary: {data.get('itinerary')[:200]}...")

            contributions = data.get("agent_contributions", {})
            print(f"Contributions: {list(contributions.keys())}")

            if (
                "weather-lookup" in contributions
                and "accommodation-search" in contributions
            ):
                print(
                    "\nSUCCESS: Both agent contributions are present in the live plan."
                )
            else:
                print("\nWARNING: Some agent contributions are missing.")

    except Exception as e:
        print(f"ERROR: Unexpected exception during live test: {e}")


if __name__ == "__main__":
    asyncio.run(run_live_smoke_test())
