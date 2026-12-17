"""Application configuration loaded from environment variables / ``.env``.

A single typed :class:`Settings` object covers storage paths, capture limits, the LLM provider,
embedding / reranker models, retrieval parameters and agent loop limits. Values come from the
process environment first, then from a ``.env`` file in the current directory (see
``.env.example``). Use :func:`get_settings` everywhere instead of instantiating ``Settings``
directly so that tests can swap the configuration with :func:`reset_settings`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed steb configuration.

    Attributes:
        steb_home: Directory holding the SQLite database, indexes and caches.
        max_stderr_bytes: Cap on the stderr bytes kept from a captured command.
        max_diff_bytes: Cap on the size of a stored fix diff.
        llm_provider: ``anthropic``, ``openai`` or ``ollama``.
        llm_model: Model id for the chosen provider (empty means the provider default).
        ollama_base_url: Base URL of a local Ollama server.
        embedding_model: sentence-transformers model id for dense retrieval.
        reranker_model: Cross-encoder model id for optional reranking.
        retrieval_top_k: Default number of results returned by retrieval.
        rrf_k: The ``k`` constant of Reciprocal Rank Fusion.
        agent_max_corrective_loops: Maximum number of query rewrites by the agent.
        agent_retrieval_mode: Retrieval mode used by the agent (``hybrid_rerank`` by default).
        agent_context_hits: Maximum number of sources shown to the generator.
        relevance_threshold: Minimum confidence for a retrieved hit to count as strong.
        verify_with_llm: Also ask the LLM to judge citation support (when an LLM is used).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,  # `EMBEDDING_MODEL=` in .env keeps the default
    )

    steb_home: Path = Field(default_factory=lambda: Path.home() / ".steb")
    max_stderr_bytes: int = 200_000
    max_diff_bytes: int = 100_000

    llm_provider: str = "anthropic"
    llm_model: str = ""
    ollama_base_url: str = "http://localhost:11434"

    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    retrieval_top_k: int = 5
    rrf_k: int = 60

    dense_backend: str = "sqlite"

    agent_max_corrective_loops: int = 2
    agent_retrieval_mode: str = "hybrid_rerank"
    agent_context_hits: int = 4
    relevance_threshold: float = 0.65
    verify_with_llm: bool = True

    @property
    def db_path(self) -> Path:
        """Path of the SQLite database file."""
        return self.steb_home / "steb.db"

    @property
    def index_dir(self) -> Path:
        """Directory holding the vector index."""
        return self.steb_home / "index"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first use.

    Returns:
        The cached :class:`Settings` instance.
    """
    settings = Settings()
    settings.steb_home = settings.steb_home.expanduser()
    return settings


def reset_settings() -> None:
    """Forget the cached settings so the next :func:`get_settings` call reloads them."""
    get_settings.cache_clear()
