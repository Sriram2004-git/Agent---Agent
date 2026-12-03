# Travel Planner AI

Travel Planner AI is a multi-agent travel planning system built on Google's **Agent-to-Agent (A2A)** protocol and the **Model Context Protocol (MCP)**. It coordinates an Orchestrator service and specialist agents (Hotel Agent, Weather Agent, and Calendar Agent) alongside Google Gemini LLM to analyze travel requests, discover accommodations, retrieve weather data, synthesize complete itineraries, and schedule approved travel events in Google Calendar.

---

## Architecture & Data Sources

### Runtime Workflow

The system follows an asynchronous agentic workflow:

```text
User Travel Request
        │ (POST /tasks/plan)
        ▼
┌─────────────────────────────────────────────────────────────┐
│                       Orchestrator                          │
│  - Receives request & analyzes required capabilities (Gemini)│
│  - Validates capabilities against in-memory Agent Registry  │
└───────┬─────────────────────────────────────────────┬───────┘
        │ A2A JSON-RPC                                │ A2A JSON-RPC
        ▼                                             ▼
┌───────────────────────────────┐     ┌───────────────────────────────┐
│          Hotel Agent          │     │         Weather Agent         │
│  (Port 8001 - accommodation)  │     │    (Port 8002 - weather)      │
└───────────────┬───────────────┘     └───────────────┬───────────────┘
                │ Streamable HTTP                     │ In-process MCP
                ▼                                     ▼
┌───────────────────────────────┐     ┌───────────────────────────────┐
│       Airbnb MCP Server       │     │       Weather MCP Server      │
│     (HasData live search)     │     │   (November 2026 dataset)     │
└───────────────┬───────────────┘     └───────────────┬───────────────┘
                │ Listings                            │ Weather records
                └───────────────┬─────────────────────┘
                                │ Agent Contributions
                                ▼
┌─────────────────────────────────────────────────────────────┐
│                       Orchestrator                          │
│  - Synthesizes specialist contributions into itinerary (LLM)│
│  - Returns complete travel plan (PlanResponse)              │
└─────────────────────────────────────────────────────────────┘
```

### Component Roles

- **Orchestrator (Port 8000)**: Central coordination service and in-memory A2A Agent Card registry (`/agents`, `/agents/register`). Receives planning requests (`/tasks/plan`) or direct task delegations (`/tasks/delegate`), determines required capabilities using Gemini, dispatches tasks to registered specialist agents via the official A2A SDK JSON-RPC transport, synthesizes the final itinerary, and provides a two-stage safe calendar scheduling workflow (`/tasks/calendar/propose` → `/tasks/calendar/confirm`).
- **Hotel Agent (Port 8001)**: Specialist agent advertising the `accommodation-search` skill. Connects to the external HasData Airbnb MCP server over streamable HTTP, searches for live accommodation listings, and formats pricing, names, and booking URLs.
- **Weather Agent (Port 8002)**: Specialist agent advertising the `weather-lookup` skill. Interacts with the local Weather MCP server to retrieve daily temperatures, humidity, and weather conditions.
- **Calendar Agent (Port 8003)**: Specialist agent advertising the `calendar-scheduling` skill. Wraps the local Google Calendar MCP server to create all-day travel events in the user's Google Calendar. Events are only created after explicit two-stage orchestrator gating — no autonomous event creation.
- **Google Gemini LLM**: Utilizes `gemini-3.5-flash-lite` via `google-genai` for analyzing travel requirements and synthesizing specialist findings into a cohesive daily schedule.
- **Airbnb MCP Server**: HasData remote Model Context Protocol endpoint providing real-time Airbnb search tools.
- **Calendar MCP Server**: Local MCP server wrapping the Google Calendar REST API. Handles OAuth2 desktop authentication, date validation, RFC 5545 exclusive-end-date conversion (+1 day), and structured event creation.

### Important Data Source Notices & Scope Boundaries

> [!IMPORTANT]
> - **Synthetic Weather Data**: The bundled weather dataset located at `mcp_servers/weather_mcp/data/november_2026_weather.json` contains **synthetic demonstration data** for November 1–30, 2026 across Jaipur, Bengaluru, and Delhi. It does **not** reflect real-world forecasts or historical meteorological measurements.
> - **Live Airbnb Results**: Accommodation listings and prices are queried live from the HasData Airbnb MCP server. Availability and pricing are subject to external provider freshness and may change over time.
> - **Google Calendar — Explicit Opt-In**: The Calendar Agent creates real events in the authenticated user's Google Calendar. Events are only created after an explicit two-stage confirmation workflow (propose → confirm). The system never creates events autonomously as a side effect of hotel search or itinerary generation.
> - **Scope Boundaries**: Flights, car rentals, and tour bookings are **NOT implemented**.

---

## Prerequisites

Before running the project locally, verify the following prerequisites:

1. **Python**: Python `>= 3.12` (tested with Python 3.12, specified in `.python-version` and `pyproject.toml`).
2. **uv Package Manager**: Fast Python environment and package manager (`>= 0.5.0` recommended). Install via:
   - **Windows PowerShell**: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - **macOS / Linux**: `curl -LsSf https://astral.sh/uv/install.sh | sh`
3. **Git**: Required for repository cloning and version control.
4. **API Credentials**:
   - `GEMINI_API_KEY`: Required for Google Gemini LLM planning and synthesis. Obtain from [Google AI Studio](https://aistudio.google.com/).
   - `AIRBNB_MCP_ENDPOINT`: Endpoint URL for the HasData Airbnb MCP server.
   - `AIRBNB_MCP_API_KEY`: API key for the HasData Airbnb MCP service.
5. **Google Calendar Setup** *(Calendar Agent only — optional)*:
   - A Google Cloud project with the **Google Calendar API** enabled.
   - A **Desktop OAuth 2.0 Client ID** (`credentials.json`) downloaded from the Google Cloud Console.
   - Local OAuth token generated by running:
     ```powershell
     uv run python scripts/authorize_google_calendar.py
     ```
   - This opens a browser to authorize access and writes `token.json` to the project root.

> [!CAUTION]
> **API Key Security**: Never commit `.env`, `credentials.json`, or `token.json` to version control. All three files are listed in `.gitignore`.

---

## Live Testing & Diagnostics

The project includes live integration tests and diagnostic tools to verify connectivity with external APIs (Google Calendar, Airbnb, Gemini).

### ⚠️ Important Warnings
- **Real API Calls**: Live tests and tools make actual network requests to external providers.
- **Costs**: Depending on your API plan, these calls may incur costs.
- **Side Effects**: Live calendar tests create and then delete temporary events in your primary calendar.

### Running Live Tests
Live tests are disabled by default to prevent accidental API usage. To run them:
1. Ensure your `.env` file contains the required keys (`GEMINI_API_KEY`, `AIRBNB_MCP_API_KEY`, etc.).
2. Execute the tests with the `RUN_LIVE_CALENDAR_TESTS` environment variable:
   ```powershell
   $env:RUN_LIVE_CALENDAR_TESTS=1
   uv run pytest tests/live_calendar_test.py
   ```
3. For other live smoke tests:
   ```powershell
   uv run python -m tests.live_gemini_test
   uv run python tests/integration_live.py
   ```

### Diagnostic Tools
Useful scripts for debugging and exploring API capabilities are located in the `tools/` directory:
- `discover_airbnb_tools.py`: Lists available tools from the Airbnb MCP server.
- `live_hotel_search.py`: Executes a direct search via the Hotel Agent.
- `verify_live_search.py`: Performs a full-stack smoke test from Orchestrator to Agents.

Run them using:
```powershell
uv run python tools/<script_name>.py
```ain.py                   # Orchestrator FastAPI application (Port 8000)│   ├── planner.py                # Gemini-driven PlanningFlow & synthesis
│   ├── proposals.py              # Calendar Proposal store & two-stage safety gating
│   ├── registry.py               # In-memory A2A Agent Card registry
│   └── schemas.py                # PlanRequest, PlanResponse, Calendar schemas
├── agents/                       # Specialist Agents
│   ├── __init__.py
│   ├── hotel_agent/              # Hotel Specialist Agent (Port 8001)
│   │   ├── __init__.py
│   │   ├── agent.py              # Agent Card, executor & registration helper
│   │   ├── main.py               # FastAPI application & A2A JSON-RPC routes
│   │   └── mcp_client.py         # HasData Airbnb MCP client
│   ├── weather_agent/            # Weather Specialist Agent (Port 8002)
│   │   ├── __init__.py
│   │   ├── agent.py              # Agent Card, executor & registration helper
│   │   ├── main.py               # FastAPI application & A2A JSON-RPC routes
│   │   └── mcp_client.py         # Weather MCP resource client
│   └── calendar_agent/           # Calendar Specialist Agent (Port 8003)
│       ├── __init__.py
│       ├── agent.py              # Agent Card, executor & registration helper
│       ├── main.py               # FastAPI application & A2A JSON-RPC routes
│       └── mcp_client.py         # Calendar MCP client wrapper
├── mcp_servers/                  # Model Context Protocol servers
│   ├── __init__.py
│   ├── calendar_mcp/             # Google Calendar MCP server
│   │   ├── auth.py               # OAuth2 desktop authentication & token refresh
│   │   └── server.py             # Calendar MCP tool server (create_calendar_event)
│   └── weather_mcp/              # Local Weather MCP server
│       ├── data/
│       │   └── november_2026_weather.json # Synthetic November 2026 dataset
│       └── server.py             # Weather MCP server implementation
├── shared/                       # Shared models, exceptions, and clients
│   ├── __init__.py
│   ├── exceptions.py             # Custom LLM and MCP exceptions
│   ├── llm_client.py             # Asynchronous GeminiClient wrapper
│   └── schemas.py                # Registration and delegation schemas
├── tests/                        # Automated and live smoke test suites
│   ├── __init__.py
│   ├── integration_live.py       # End-to-end live integration test
│   ├── live_airbnb_test.py       # Manual Airbnb MCP live smoke test
│   ├── live_calendar_test.py     # Live Google Calendar integration test (opt-in)
│   ├── live_gemini_test.py       # Manual Gemini LLM live smoke test
│   ├── test_calendar_agent.py    # Calendar Agent unit tests
│   ├── test_calendar_mcp.py      # Calendar MCP server unit tests
│   ├── test_calendar_orchestration.py # Proposal/confirmation offline tests
│   ├── test_delegation.py        # A2A task delegation unit tests
│   ├── test_health.py            # Health check tests for all services
│   ├── test_hotel_agent.py       # Hotel Agent unit tests
│   ├── test_hotel_agent_mcp_client.py # Hotel Agent MCP client tests
│   ├── test_integration_mocked.py # Mocked end-to-end planning flow tests
│   ├── test_llm_client.py        # Gemini client unit tests
│   ├── test_planner.py           # PlanningFlow unit tests
│   ├── test_registry.py          # Registry and Agent Card tests
│   ├── test_weather_agent.py     # Weather Agent unit tests
│   └── test_weather_mcp.py       # Weather MCP server tests
├── .env.example                  # Environment configuration template
├── .gitignore                    # Git ignore file (includes .env, credentials.json, token.json)
├── pyproject.toml                # Project metadata, dependencies, and tools
├── requirements.txt              # Exported lock of runtime dependencies
├── uv.lock                       # Locked dependency graph
└── README.md
```

---

## Installation & Setup

### 1. Open or Clone the Repository

Navigate to the project root in Windows PowerShell:

```powershell
cd "c:\Users\THOUGHTCLAN\Documents\Agent 2 Agent"
```

### 2. Install Project Dependencies

Use `uv sync` to create a virtual environment (`.venv`) and install all runtime and development dependencies:

```powershell
uv sync
```

### 3. Configure Environment Variables

Create your local `.env` file from `.env.example`:

```powershell
Copy-Item .env.example .env
```

Open `.env` in your editor and configure your credentials:

```dotenv
# Google Gemini API Configuration (Required for /tasks/plan)
GEMINI_API_KEY=your_actual_gemini_api_key_here

# HasData Airbnb MCP Configuration (Required for live accommodation search)
AIRBNB_MCP_ENDPOINT=https://mcp.hasdata.com/mcp?apis=airbnb
AIRBNB_MCP_API_KEY=your_actual_hasdata_api_key_here

# Service URLs & Ports
ORCHESTRATOR_HOST=127.0.0.1
ORCHESTRATOR_PORT=8000
ORCHESTRATOR_URL=http://127.0.0.1:8000

HOTEL_AGENT_HOST=127.0.0.1
HOTEL_AGENT_PORT=8001
HOTEL_AGENT_URL=http://127.0.0.1:8001

WEATHER_AGENT_HOST=127.0.0.1
WEATHER_AGENT_PORT=8002
WEATHER_AGENT_URL=http://127.0.0.1:8002

# Calendar Agent Configuration (Required for Google Calendar scheduling)
CALENDAR_AGENT_HOST=127.0.0.1
CALENDAR_AGENT_PORT=8003
CALENDAR_AGENT_URL=http://127.0.0.1:8003

# Google Calendar OAuth 2.0 (Required for Calendar Agent)
# Download credentials.json from Google Cloud Console (Desktop OAuth client)
GOOGLE_CALENDAR_CREDENTIALS_FILE=credentials.json
GOOGLE_CALENDAR_TOKEN_FILE=token.json
```

---

## How to Run the Project Locally

To run the complete multi-agent system, start the **four microservices** in separate PowerShell terminals. The Orchestrator must start first. Keep all terminal windows open while interacting with the system.

> [!NOTE]
> The **Calendar Agent (Port 8003)** is optional if you only need hotel search and weather lookup. Start it only when you want to schedule Google Calendar events. It requires valid OAuth credentials (`credentials.json` + `token.json`).

### Step 1: Start the Services

#### Terminal 1: Orchestrator Service (Port 8000)

```powershell
uv run uvicorn orchestrator.main:app --host 127.0.0.1 --port 8000
```

#### Terminal 2: Hotel Specialist Agent (Port 8001)

```powershell
uv run uvicorn agents.hotel_agent.main:app --host 127.0.0.1 --port 8001
```

#### Terminal 3: Weather Specialist Agent (Port 8002)

```powershell
uv run uvicorn agents.weather_agent.main:app --host 127.0.0.1 --port 8002
```

#### Terminal 4: Calendar Specialist Agent (Port 8003) *(optional — requires OAuth credentials)*

```powershell
uv run uvicorn agents.calendar_agent.main:app --host 127.0.0.1 --port 8003
```

> [!TIP]
> **Troubleshooting Port Conflicts**: If any service fails to start with `[Errno 10048] error while attempting to bind on address`, a process is already occupying that port. Run the following command in PowerShell to identify the offending process:
> ```powershell
> Get-NetTCPConnection -LocalPort 8000, 8001, 8002, 8003 -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort, OwningProcess, State
> ```
> To stop the process, run `Stop-Process -Id <OwningProcess> -Force`.

---

### Step 2: Verify Health Checks

Open a fifth PowerShell terminal and verify all services are active:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8002/health
Invoke-RestMethod http://127.0.0.1:8003/health  # Only if Calendar Agent is running
```

**Expected Output:**

```powershell
status  service
------  -------
healthy orchestrator
healthy hotel-agent
healthy weather-agent
healthy calendar-agent
```

---

### Step 3: Register Specialist Agents with the Orchestrator

The specialist agents maintain A2A Agent Cards. Register agents with the Orchestrator's in-memory registry:

```powershell
# Register Hotel Agent (advertises 'accommodation-search')
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/register

# Register Weather Agent (advertises 'weather-lookup')
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8002/register

# Register Calendar Agent (advertises 'calendar-scheduling') — optional
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8003/register
```

**Expected Output:**

```powershell
success message
------- -------
   True Hotel agent successfully registered with orchestrator
   True Weather agent successfully registered with orchestrator
   True Calendar agent successfully registered with orchestrator
```

#### Inspect the Orchestrator Registry

Verify that both agents appear in the Orchestrator's active registry:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/agents | ConvertTo-Json -Depth 4
```

**Expected JSON Response:**

```json
{
  "agents": [
    {
      "id": "hotel-agent",
      "name": "hotel-agent",
      "description": "Specialist agent that checks accommodation availability for destinations and travel dates.",
      "url": "http://127.0.0.1:8001",
      "version": "0.2.0",
      "skills": [
        {
          "id": "accommodation-search",
          "name": "Accommodation Search",
          "description": "Searches for lodging and hotel availability for requested destinations and dates.",
          "tags": ["hotel", "accommodation", "lodging"]
        }
      ]
    },
    {
      "id": "weather-agent",
      "name": "weather-agent",
      "description": "Specialist agent that retrieves destination weather forecasts and conditions for requested travel dates.",
      "url": "http://127.0.0.1:8002",
      "version": "0.2.0",
      "skills": [
        {
          "id": "weather-lookup",
          "name": "Destination Weather Lookup",
          "description": "Retrieves destination weather forecasts and conditions for requested travel dates.",
          "tags": ["weather", "forecast", "climate"]
        }
      ]
    },
    {
      "id": "calendar-agent",
      "name": "calendar-agent",
      "description": "Specialist agent that creates all-day travel events in Google Calendar from explicitly confirmed scheduling requests.",
      "url": "http://127.0.0.1:8003",
      "version": "0.1.0",
      "skills": [
        {
          "id": "calendar-scheduling",
          "name": "Calendar Event Scheduling",
          "description": "Creates an all-day Google Calendar event for a confirmed travel itinerary.",
          "tags": ["calendar", "scheduling", "google-calendar", "event"]
        }
      ]
    }
  ],
  "count": 3
}
```

---

### Step 4: Generate a Complete Travel Plan (`POST /tasks/plan`)

Once the services are running and both agents are registered, invoke the full planning workflow.

#### Request Schema (`PlanRequest`)

| Field | Type | Required | Description | Example |
| :--- | :--- | :--- | :--- | :--- |
| `destination` | `string` | **Yes** | Destination city or region | `"Jaipur"` |
| `start_date` | `string` | **Yes** | Trip start date (`YYYY-MM-DD`) | `"2026-11-01"` |
| `end_date` | `string` | **Yes** | Trip end date (`YYYY-MM-DD`) | `"2026-11-05"` |
| `requested_services` | `list[string]` | No | Optional services to invoke (`"hotel"`, `"weather"`). If omitted, Gemini determines the required services. | `["hotel", "weather"]` |

#### Response Schema (`PlanResponse`)

| Field | Type | Description |
| :--- | :--- | :--- |
| `itinerary` | `string` | The synthesized travel plan formatted in Markdown, incorporating weather notes, accommodation options, and a daily itinerary. |
| `task_state` | `string` | Final task status (`"TASK_STATE_COMPLETED"`). |
| `agent_contributions` | `object` | Key-value mapping of capability IDs (`"accommodation-search"`, `"weather-lookup"`) to raw specialist responses. |

#### Copy-Paste PowerShell Example

Run this test scenario in PowerShell:

```powershell
$body = @{
    destination = "Jaipur"
    start_date = "2026-11-01"
    end_date = "2026-11-05"
    requested_services = @("hotel", "weather")
} | ConvertTo-Json

$response = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/tasks/plan" `
    -ContentType "application/json" `
    -Body $body `
    -TimeoutSec 60

# 1. Print Task State
Write-Host "Task Status: $($response.task_state)"

# 2. Print Synthesized Itinerary
Write-Host "`n================ ITINERARY ================"
Write-Host $response.itinerary

# 3. Print Specialist Contributions
Write-Host "`n=========== AGENT CONTRIBUTIONS ==========="
$response.agent_contributions.PSObject.Properties | ForEach-Object {
    Write-Host "`n--- [$($_.Name)] ---"
    Write-Host $_.Value
}
```

---

### Step 5: Delegate Individual Tasks (`POST /tasks/delegate`)

You can also delegate individual tasks directly to specialist agents without generating a full synthesized itinerary.

#### Accommodation Search Task

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/tasks/delegate `
  -ContentType "application/json" `
  -Body '{"destination":"Jaipur","start_date":"2026-11-01","end_date":"2026-11-05","capability":"accommodation-search"}'
```

#### Weather Lookup Task

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/tasks/delegate `
  -ContentType "application/json" `
  -Body '{"destination":"Jaipur","start_date":"2026-11-01","end_date":"2026-11-05","capability":"weather-lookup"}'
```

#### Delegation Schema Reference

##### Request (`DelegateRequest`)

| Field | Type | Description | Example |
| :--- | :--- | :--- | :--- |
| `destination` | `string` | Target city or region | `"Jaipur"` |
| `start_date` | `string` | Start date (`YYYY-MM-DD`) | `"2026-11-01"` |
| `end_date` | `string` | End date (`YYYY-MM-DD`) | `"2026-11-05"` |
| `capability` | `string` | Skill identifier (`"accommodation-search"` or `"weather-lookup"`) | `"accommodation-search"` |

##### Response (`DelegateResponse`)

| Field | Type | Description | Example |
| :--- | :--- | :--- | :--- |
| `capability` | `string` | The requested capability | `"accommodation-search"` |
| `agent_id` | `string` | Identity of the specialist handling the task | `"hotel-agent"` |
| `result` | `string` | The agent's structured response text | `"Found 18 accommodations in Jaipur..."` |
| `task_state` | `string` | Final A2A task status | `"TASK_STATE_COMPLETED"` |

---

### Step 6: Interactive Swagger Documentation

Each FastAPI service provides an interactive OpenAPI / Swagger UI:

- **Orchestrator Docs**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **Hotel Agent Docs**: [http://127.0.0.1:8001/docs](http://127.0.0.1:8001/docs)
- **Weather Agent Docs**: [http://127.0.0.1:8002/docs](http://127.0.0.1:8002/docs)
- **Calendar Agent Docs**: [http://127.0.0.1:8003/docs](http://127.0.0.1:8003/docs)

**To test via Swagger UI:**
1. Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) in your browser.
2. Expand the `POST /tasks/plan` endpoint.
3. Click **Try it out**.
4. Enter the JSON payload and click **Execute**.
5. View the response body, headers, and status code directly in the browser.

---

## Calendar Scheduling Workflow

The Calendar Agent uses a **two-stage safety gating** workflow to prevent accidental event creation:

### Stage 1 — Propose (`POST /tasks/calendar/propose`)

Creates a validated, uncreated event draft. **Does not call Google Calendar.** Returns a cryptographically unpredictable `proposal_id` and `is_created: false`.

#### Request Fields (`CalendarProposeRequest`)

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `destination` | `string` | Conditional | Travel destination (used for summary/location if `summary` is omitted) |
| `start_date` | `string` | **Yes** | Inclusive trip start date (`YYYY-MM-DD`) |
| `end_date` | `string` | **Yes** | Inclusive trip end date (`YYYY-MM-DD`) |
| `summary` | `string` | Conditional | Event title (if omitted, built from `destination`) |
| `location` | `string` | No | Optional event location |
| `description` | `string` | No | Optional event notes |
| `itinerary` | `string` | No | Synthesized itinerary text included as event notes |
| `hotel_suggestions` | `list[string]` | No | Hotel listings — always labelled as **suggestions, not bookings** |
| `hotel_booking_confirmed` | `bool` | No | Set `true` only if hotel booking is confirmed from a trusted source |

```powershell
$body = @{
    destination      = "Jaipur"
    start_date       = "2026-11-01"
    end_date         = "2026-11-05"
    hotel_suggestions = @("The Oberoi Rajvilas", "Jai Mahal Palace")
} | ConvertTo-Json

$proposal = Invoke-RestMethod -Method Post `
    -Uri "http://127.0.0.1:8000/tasks/calendar/propose" `
    -ContentType "application/json" `
    -Body $body

Write-Host "Proposal ID: $($proposal.proposal_id)"
Write-Host "Status:      $($proposal.status)"      # 'proposed'
Write-Host "Is Created:  $($proposal.is_created)" # False - no event created yet
Write-Host "Expires At:  $($proposal.expires_at)"
```

### Stage 2 — Confirm (`POST /tasks/calendar/confirm`)

Validates the proposal (freshness, tamper detection, duplicate/lock checks) and delegates to the Calendar Agent via A2A to create the real Google Calendar event.

> [!IMPORTANT]
> `confirmed` must be explicitly `true`. Setting it to `false` returns HTTP 400. An already-confirmed or timed-out proposal returns HTTP 409 to prevent duplicate event creation.

#### Request Fields (`CalendarConfirmRequest`)

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `proposal_id` | `string` | **Yes** | Proposal ID returned by `/tasks/calendar/propose` |
| `confirmed` | `bool` | **Yes** | Must be `true` to proceed |
| `draft` | `CalendarDraft` | No | Optional: if supplied, verified against stored proposal to detect tampering |

```powershell
$confirm = @{
    proposal_id = $proposal.proposal_id
    confirmed   = $true
} | ConvertTo-Json

$result = Invoke-RestMethod -Method Post `
    -Uri "http://127.0.0.1:8000/tasks/calendar/confirm" `
    -ContentType "application/json" `
    -Body $confirm

Write-Host "Status:    $($result.status)"     # 'confirmed'
Write-Host "Event ID:  $($result.event_id)"  # Real Google Calendar event ID
Write-Host "Event URL: $($result.event_url)" # Google Calendar HTML link
```

#### Proposal States

| State | Meaning |
| :--- | :--- |
| `proposed` | Draft created. Ready for confirmation. |
| `in_progress` | Confirmation in progress (lock held). |
| `confirmed` | Event created. No further confirmation allowed (HTTP 409). |
| `failed` | Confirmation failed due to agent error. A new proposal can be created. |
| `timed_out` | Previous confirmation timed out. Retry blocked to prevent duplicate events. Verify Google Calendar manually, then create a new proposal. |

---

## Standalone Weather MCP Server

The Weather MCP server can also be launched as a standalone standard I/O process:

- **Resource URI**: `weather://november-2026/daily-data`
- **Supported Cities**: Jaipur, Bengaluru, Delhi
- **Coverage Period**: November 1–30, 2026
- **Startup Command**:
  ```powershell
  uv run python -m mcp_servers.weather_mcp.server
  ```

---

## Testing & Quality Assurance

Testing is divided between **offline automated tests** (which mock external network calls and run without API keys) and **manual live smoke tests** (which require active credentials or running services).

### 1. Automated Test Suite (Offline)

Runs all unit, schema, and mocked integration tests (147 tests). Does not require running services, live API credentials, or Google OAuth tokens:

```powershell
uv run pytest -q
```

To run a specific test module:

```powershell
# Calendar orchestration tests (proposals, confirmations, safety gating)
uv run pytest tests/test_calendar_orchestration.py -v

# Calendar Agent unit tests
uv run pytest tests/test_calendar_agent.py -v

# Weather MCP tests
uv run pytest tests/test_weather_mcp.py -v
```

### 2. Code Quality & Formatting Checks

- **Run Ruff linter check**:
  ```powershell
  uv run ruff check .
  ```
- **Run Ruff format check**:
  ```powershell
  uv run ruff format --check .
  ```

### 3. Manual Live Smoke Tests (Credentials Required)

These scripts connect to real external providers or running services.

#### Live Google Gemini Smoke Test
Tests asynchronous generation via `GeminiClient` with the configured default model (`gemini-3.5-flash-lite`). Requires `GEMINI_API_KEY` in `.env`:

```powershell
uv run python -m tests.live_gemini_test
```

#### Live Airbnb MCP Smoke Test
Connects to the live HasData Airbnb MCP endpoint, validates tool schemas, and executes a real search for accommodations. Requires `AIRBNB_MCP_ENDPOINT` and `AIRBNB_MCP_API_KEY` in `.env`:

```powershell
uv run python -m tests.live_airbnb_test
```

#### Live Google Calendar Integration Test
Creates real Google Calendar events via the full propose → confirm workflow. Requires:
- `RUN_LIVE_CALENDAR_TESTS=1` environment variable (opt-in guard)
- Running Orchestrator (Port 8000) and Calendar Agent (Port 8003)
- Valid `credentials.json` and `token.json` in the project root

```powershell
$env:RUN_LIVE_CALENDAR_TESTS = "1"
uv run pytest tests/live_calendar_test.py -v -s
```

> [!WARNING]
> The live calendar test creates real events in your Google Calendar and attempts to delete them after each test. Review `tests/live_calendar_test.py` before running. Never run it with `uv run pytest -q` — it is skipped by default when the opt-in variable is unset.

#### Live End-to-End Integration Smoke Test
Executes a live end-to-end travel plan request against the running Orchestrator service. Requires **all services running**, both Hotel and Weather agents registered, and `GEMINI_API_KEY` set:

```powershell
uv run python -m tests.integration_live
```

---

## Troubleshooting Guide

| Issue | Cause | Solution |
| :--- | :--- | :--- |
| **`[Errno 10048]` Port already in use** | Port 8000, 8001, 8002, or 8003 is held by another process or a previous crashed run. | Run `Get-NetTCPConnection -LocalPort 8000, 8001, 8002, 8003` in PowerShell, identify the `OwningProcess`, and terminate it with `Stop-Process -Id <PID> -Force`. |
| **`GEMINI_API_KEY is not configured`** | `.env` was not created or `GEMINI_API_KEY` is missing/empty. | Ensure `.env` exists in the project root with a valid `GEMINI_API_KEY` value, then restart the Orchestrator service. |
| **`Missing AIRBNB_MCP_ENDPOINT or AIRBNB_MCP_API_KEY`** | HasData Airbnb credentials are missing from `.env`. | Configure `AIRBNB_MCP_ENDPOINT` and `AIRBNB_MCP_API_KEY` in `.env`, then restart the Hotel Agent service. |
| **Registration fails (`502 Bad Gateway` on `/register`)** | The Orchestrator on Port 8000 is not running or unreachable when the specialist registers. | Start the Orchestrator first (`uv run uvicorn orchestrator.main:app --port 8000`), confirm `http://127.0.0.1:8000/health` returns `healthy`, and retry the `/register` call. |
| **`422 Unprocessable Content` on `/tasks/plan`** | Request payload is missing required fields (`destination`, `start_date`, `end_date`) or has an invalid date format. | Ensure dates use `YYYY-MM-DD` format, `start_date <= end_date`, and all required fields are present. |
| **Provider Timeout / `504 Gateway Timeout`** | External HasData Airbnb MCP or Gemini API took longer than the configured timeout threshold. | Verify network connectivity, check whether the provider endpoint is healthy, and ensure client timeout is set to at least 45–60 seconds. |
| **No weather data found** | Destination or date is outside the November 2026 synthetic dataset. | Supported destinations are `Jaipur`, `Bengaluru`, and `Delhi` between `2026-11-01` and `2026-11-30`. |
| **`GoogleCalendarAuthError` on Calendar Agent start** | `credentials.json` or `token.json` is missing or invalid. | Download a Desktop OAuth client from Google Cloud Console, save as `credentials.json`, then run `uv run python -m mcp_servers.calendar_mcp.auth` to authorize and generate `token.json`. |
| **Calendar confirm returns HTTP 409** | Proposal was already confirmed, is in progress, or previously timed out. | If `timed_out`, check your Google Calendar manually. If the event was not created, generate a new proposal with `POST /tasks/calendar/propose`. |
| **Calendar confirm returns HTTP 400 (`Proposal expired`)** | The 15-minute TTL has elapsed since proposal creation. | Generate a new proposal — proposals expire after 900 seconds by default. |

---

## Known Limitations

- **In-memory state only**: The Proposal Store and Agent Registry are in-memory. They do not survive Orchestrator restarts. Re-register agents and recreate proposals after any restart.
- **Single-worker only**: The proposal lock mechanism is `asyncio`-based and does not coordinate across multiple Uvicorn workers (`--workers > 1`) or horizontal replicas. For multi-worker deployments, a distributed lock (e.g., Redis Redlock) and persistent proposal store are required.
- **No exactly-once Calendar guarantee**: If a confirmation request times out (HTTP 504), the Google Calendar API may have already created the event. Timed-out proposals are permanently blocked from retry to prevent duplicates. Verify your calendar manually and create a new proposal if the event was not created.
- **Synthetic weather data**: The weather dataset covers only Jaipur, Bengaluru, and Delhi for November 1–30, 2026. Dates or cities outside this range return no data.
- **No flight or transport booking**: The system does not implement flight search, car rental, or tour reservation.
- **Hotel listings are suggestions only**: Accommodation results from the Airbnb MCP are live search results, not confirmed reservations. The Calendar event description explicitly labels them as suggestions.


## Test branch initial commit

## Feature branch commit-1

## Feature branch commit-2

## Feature branch commit-3

## Feature branch commit-4