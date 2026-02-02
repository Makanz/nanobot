"""Fallback provider that tries primary, then falls back on error."""

from typing import Any

from loguru import logger

from nanobot.providers.base import LLMProvider, LLMResponse


class FallbackProvider(LLMProvider):
    """Provider that tries primary, falls back to secondary on failure."""

    def __init__(self, primary: LLMProvider, fallback: LLMProvider):
        """Initialize fallback provider.

        Args:
            primary: Primary provider to try first
            fallback: Fallback provider to use if primary fails
        """
        super().__init__(api_key=None, api_base=None)
        self.primary = primary
        self.fallback = fallback
        self.failure_count = 0
        self.max_failures_before_switch = 3  # After 3 failures, use fallback

    def get_default_model(self) -> str:
        """Get the default model from primary provider."""
        return self.primary.get_default_model()

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        """Try primary provider, fallback on error.

        Args:
            messages: List of message dicts with 'role' and 'content'
            tools: Optional list of tool definitions
            model: Model identifier
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature

        Returns:
            LLMResponse from either primary or fallback provider
        """
        # If too many failures, go straight to fallback
        if self.failure_count >= self.max_failures_before_switch:
            logger.warning(
                f"Too many primary failures ({self.failure_count}), "
                "using fallback provider"
            )
            return await self._call_fallback(
                messages, tools, model, max_tokens, temperature
            )

        # Try primary
        try:
            logger.debug("Attempting primary provider (Claude Code)")
            response = await self.primary.chat(
                messages=messages,
                tools=tools,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            # Success - reset failure counter
            self.failure_count = 0
            logger.debug("Primary provider succeeded")
            return response

        except Exception as e:
            logger.warning(f"Primary provider failed: {e}, trying fallback")
            self.failure_count += 1

            # Try fallback
            return await self._call_fallback(
                messages, tools, model, max_tokens, temperature
            )

    async def _call_fallback(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        model: str | None,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        """Call fallback provider.

        Args:
            messages: List of message dicts with 'role' and 'content'
            tools: Optional list of tool definitions
            model: Model identifier
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature

        Returns:
            LLMResponse from fallback provider

        Raises:
            RuntimeError: If both primary and fallback fail
        """
        try:
            logger.debug("Using fallback provider (API)")
            return await self.fallback.chat(
                messages=messages,
                tools=tools,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as e:
            logger.error(f"Both primary and fallback failed: {e}")
            raise RuntimeError(
                "All providers failed. Check configuration and connectivity."
            )
