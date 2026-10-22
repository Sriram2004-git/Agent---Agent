from unittest.mock import MagicMock, patch

import pytest

from orchestrator.config import settings
from shared.exceptions import LLMConfigurationError, LLMProviderError
from shared.llm_client import GeminiClient


@pytest.mark.asyncio
async def test_gemini_client_success():
    """Test successful text generation with a mocked provider."""
    # Mock the genai.Client and its response
    mock_response = MagicMock()
    mock_response.text = "Hello, I am Gemini!"

    with patch("google.genai.Client") as MockClient:
        mock_instance = MockClient.return_value
        mock_instance.models.generate_content.return_value = mock_response

        # Ensure API key is set in settings for the test
        with patch.object(settings, "gemini_api_key", "test-key"):
            client = GeminiClient()
            result = await client.generate_text("Hi!")

            assert result == "Hello, I am Gemini!"
            mock_instance.models.generate_content.assert_called_once()


@pytest.mark.asyncio
async def test_gemini_client_missing_config():
    """Test error handling when GEMINI_API_KEY is missing."""
    with patch.object(settings, "gemini_api_key", ""):
        client = GeminiClient()
        with pytest.raises(LLMConfigurationError) as excinfo:
            await client.generate_text("Hi!")
        assert "GEMINI_API_KEY is not configured" in str(excinfo.value)


@pytest.mark.asyncio
async def test_gemini_client_empty_response():
    """Test handling of empty responses from the provider."""
    mock_response = MagicMock()
    mock_response.text = ""

    with patch("google.genai.Client") as MockClient:
        mock_instance = MockClient.return_value
        mock_instance.models.generate_content.return_value = mock_response

        with patch.object(settings, "gemini_api_key", "test-key"):
            client = GeminiClient()
            result = await client.generate_text("Hi!")
            assert result == ""


@pytest.mark.asyncio
async def test_gemini_client_provider_error():
    """Test handling of provider-level exceptions."""
    with patch("google.genai.Client") as MockClient:
        mock_instance = MockClient.return_value
        mock_instance.models.generate_content.side_effect = Exception(
            "API Quota Exceeded"
        )

        with patch.object(settings, "gemini_api_key", "test-key"):
            client = GeminiClient()
            with pytest.raises(LLMProviderError) as excinfo:
                await client.generate_text("Hi!")
            assert "Gemini provider error" in str(excinfo.value)
