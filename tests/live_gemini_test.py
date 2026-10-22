"""Manual live smoke test for Google Gemini LLM Client.

This script executes a single minimal text generation call using the project's
configured GeminiClient and default model ('gemini-3.5-flash-lite').

It is intended for manual invocation as a module from the project root:
    uv run python -m tests.live_gemini_test

Requires live credentials in .env:
- GEMINI_API_KEY
"""

from __future__ import annotations

import asyncio
import inspect
import sys

from orchestrator.config import settings
from shared.exceptions import LLMConfigurationError, LLMProviderError
from shared.llm_client import GeminiClient


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


async def main() -> None:
    api_key = settings.gemini_api_key

    if not api_key:
        print(
            "ERROR: GEMINI_API_KEY is not configured in settings or .env. "
            "Please configure GEMINI_API_KEY before running this smoke test.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Determine configured default model from GeminiClient.generate_text signature
    sig = inspect.signature(GeminiClient.generate_text)
    default_model = sig.parameters.get("model").default  # type: ignore[union-attr]
    model_name = (
        default_model
        if default_model != inspect.Parameter.empty
        else "gemini-3.5-flash-lite"
    )

    print(f"Initializing GeminiClient with model: {model_name}")
    client = GeminiClient()
    prompt = "Please reply with: Gemini connection successful"

    print(f"Sending test prompt: '{prompt}'")

    try:
        response = await client.generate_text(prompt, model=model_name)
        cleaned = response.strip()

        if not cleaned:
            print(
                "ERROR: Live Gemini call returned an empty response.",
                file=sys.stderr,
            )
            sys.exit(1)

        print("\n--- Live Gemini Smoke Test Summary ---")
        print(f"Model: {model_name}")
        print("Status: SUCCESS")
        print(f"Response: {cleaned}")

    except LLMConfigurationError as exc:
        clean_msg = _redact(str(exc), api_key)
        print(
            f"ERROR: Configuration/Initialization failed: {clean_msg}",
            file=sys.stderr,
        )
        sys.exit(1)

    except LLMProviderError as exc:
        clean_msg = _redact(str(exc), api_key)
        print(
            f"ERROR: Gemini provider call failed: {clean_msg}",
            file=sys.stderr,
        )
        sys.exit(1)

    except Exception as exc:
        clean_msg = _redact(str(exc), api_key)
        print(
            f"ERROR: Unexpected error during Gemini smoke test: "
            f"{type(exc).__name__}: {clean_msg}",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
