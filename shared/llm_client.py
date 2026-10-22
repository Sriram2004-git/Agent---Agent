"""Gemini LLM Client for the Travel Planner AI.

Provides a typed interface for asynchronous text generation using the
google-genai SDK.
"""

from __future__ import annotations

import logging

from google import genai

from orchestrator.config import settings
from shared.exceptions import LLMConfigurationError, LLMProviderError

logger = logging.getLogger(__name__)


class GeminiClient:
    """Client for interacting with Google Gemini LLM.

    Handles client initialization, asynchronous generation, and
    controlled error handling.
    """

    def __init__(self):
        self.api_key = settings.gemini_api_key
        self._client: genai.Client | None = None

    async def _ensure_client(self):
        """Initialize the GenAI client if it hasn't been created yet."""
        if self._client is not None:
            return

        if not self.api_key:
            raise LLMConfigurationError("GEMINI_API_KEY is not configured in settings.")

        try:
            # Initialize the Google GenAI client
            self._client = genai.Client(api_key=self.api_key)
        except Exception as e:
            logger.exception("Failed to initialize Gemini client")
            raise LLMConfigurationError(
                f"Could not initialize Gemini client: {e}"
            ) from e

    async def generate_text(
        self, prompt: str, model: str = "gemini-3.5-flash-lite"
    ) -> str:
        """
        Generate text asynchronously based on the provided prompt.

        Args:
            prompt: The input text to send to the LLM.
            model: The model identifier to use. Defaults to 'gemini-2.0-flash'.

        Returns:
            The generated text response.

        Raises:
            LLMConfigurationError: If the API key is missing.
            LLMProviderError: If the provider fails to generate a response.
        """
        await self._ensure_client()

        try:
            # Use the asynchronous generation interface
            # Note: google-genai SDK uses a synchronous-looking call for some
            # methods, but we wrap it to maintain the async interface required
            # by the orchestrator.
            response = self._client.models.generate_content(
                model=model,
                contents=prompt,
            )

            if not response or not response.text:
                return ""

            return response.text

        except Exception as e:
            logger.exception("Error during Gemini text generation")
            raise LLMProviderError(f"Gemini provider error: {e}") from e
