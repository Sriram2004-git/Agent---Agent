from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Orchestrator
    orchestrator_host: str = "127.0.0.1"
    orchestrator_port: int = 8000
    orchestrator_url: str = "http://127.0.0.1:8000"

    # Hotel Agent
    hotel_agent_host: str = "127.0.0.1"
    hotel_agent_port: int = 8001
    hotel_agent_url: str = "http://127.0.0.1:8001"

    # Airbnb MCP
    airbnb_mcp_endpoint: str = ""
    airbnb_mcp_api_key: str = ""

    # Weather Agent
    weather_agent_host: str = "127.0.0.1"
    weather_agent_port: int = 8002
    weather_agent_url: str = "http://127.0.0.1:8002"

    # Calendar Agent
    calendar_agent_host: str = "127.0.0.1"
    calendar_agent_port: int = 8003
    calendar_agent_url: str = "http://127.0.0.1:8003"
    calendar_proposal_ttl_seconds: int = 900

    # Gemini
    gemini_api_key: str = ""


settings = Settings()
