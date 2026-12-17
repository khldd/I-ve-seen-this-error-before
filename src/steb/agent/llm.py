"""Chat model factory for the agent.

``LLM_PROVIDER`` selects the backend:

* ``anthropic`` (default) - Claude through ``langchain-anthropic`` (needs ``ANTHROPIC_API_KEY``).
* ``ollama`` - a local model through ``langchain-ollama`` (nothing leaves the machine).
* ``openai`` - through ``langchain-openai`` (optional, install it separately).
* ``fake`` - no LLM at all: the agent answers extractively from the retrieved records. Used in
  tests, offline demos, and as an automatic fallback when the configured provider is unusable.
"""

from __future__ import annotations

import os
from typing import Any

from steb.config import Settings

__all__ = ["get_chat_model", "DEFAULT_MODELS", "LLMUnavailableError"]

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o-mini",
    "ollama": "llama3.1",
    "gemini": "gemini-2.5-flash",
}


class LLMUnavailableError(RuntimeError):
    """Raised when the configured provider cannot be used (missing key or package)."""


def get_chat_model(settings: Settings) -> Any | None:
    """Create the configured LangChain chat model.

    Args:
        settings: Settings (``llm_provider``, ``llm_model``, ``ollama_base_url``).

    Returns:
        A LangChain ``BaseChatModel``, or ``None`` for the ``fake`` provider.

    Raises:
        LLMUnavailableError: If the provider is unknown, its package is missing, or its API key
            is not set.
    """
    provider = settings.llm_provider.lower().strip()
    model = settings.llm_model or DEFAULT_MODELS.get(provider, "")
    if provider == "fake":
        return None
    if provider == "anthropic":
        if not os.environ.get("ANTHROPIC_API_KEY") and not _dotenv_has("ANTHROPIC_API_KEY"):
            raise LLMUnavailableError("ANTHROPIC_API_KEY is not set (or use LLM_PROVIDER=ollama)")
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=model, temperature=0, max_tokens=1024)  # type: ignore[call-arg]
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=model, base_url=settings.ollama_base_url, temperature=0)
    if provider == "openai":
        try:
            from langchain_openai import ChatOpenAI  # type: ignore[import-not-found]
        except ImportError as exc:
            raise LLMUnavailableError(
                "install langchain-openai to use LLM_PROVIDER=openai"
            ) from exc
        return ChatOpenAI(model=model, temperature=0)
    if provider == "gemini":
        if not os.environ.get("GOOGLE_API_KEY") and not _dotenv_has("GOOGLE_API_KEY"):
            raise LLMUnavailableError("GOOGLE_API_KEY is not set")

        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:
            raise LLMUnavailableError(
                "install langchain-google-genai to use Gemini"
            ) from exc

        return ChatGoogleGenerativeAI(
            model=model,
            temperature=0,
        )

    
    raise LLMUnavailableError(f"unknown LLM_PROVIDER {settings.llm_provider!r}")


def _dotenv_has(key: str) -> bool:
    """Load ``key`` from ``.env`` into the environment if it is set there."""
    try:
        from dotenv import dotenv_values
    except ImportError:  # pragma: no cover
        return False
    value = dotenv_values(".env").get(key)
    if value:
        os.environ[key] = value
        return True
    return False
