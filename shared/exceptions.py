class LLMError(Exception):
    """Base exception for LLM client errors."""

    pass


class LLMConfigurationError(LLMError):
    """Raised when LLM configuration (e.g. API key) is missing or invalid."""

    pass


class LLMProviderError(LLMError):
    """Raised when the LLM provider returns an error or fails to generate a response."""

    pass
