import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from ruvie.services.chat.context import ContextPolicy


# Read the repository-root .env, independent of the current working directory.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


@dataclass(frozen=True)
class EmbeddingProfile:
    """Server-side vector-space configuration stored with indexed documents."""

    model_id: str
    dimension: int
    distance_metric: str

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise RuntimeError("EMBEDDING_MODEL_ID is required")
        if self.dimension != 1024:
            raise RuntimeError("EMBEDDING_DIMENSION must be 1024")
        if self.distance_metric != "cosine":
            raise RuntimeError("EMBEDDING_DISTANCE_METRIC must be cosine")


@dataclass(frozen=True)
class LlmProviderSettings:
    """LLM endpoint with optional model/key; settings stay on the server."""
    base_url: str
    model: str = ""
    api_key: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if not self.base_url.strip():
            raise RuntimeError("LLM_BASE_URL is required when LLM settings are provided")


@dataclass(frozen=True)
class EmbeddingProviderSettings:
    """Runtime connection settings for the embedding provider."""

    base_url: str
    api_key: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if not self.base_url.strip():
            raise RuntimeError("embedding base URL is required")


@dataclass(frozen=True)
class Settings:
    """Validated database, provider and browser/network permissions."""
    database_url: str
    embedding_profile: EmbeddingProfile
    embedding_provider: EmbeddingProviderSettings | None
    llm: LlmProviderSettings | None
    auth_allowed_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    llm_allowed_local_origins: tuple[str, ...] = ()
    llm_settings_encryption_key: str | None = field(default=None, repr=False)

    chat_context_policy: ContextPolicy = field(default_factory=ContextPolicy)

    def __post_init__(self) -> None:
        """Validate the server-owned credential encryption key."""
        if self.llm_settings_encryption_key is not None:
            from ruvie.services.ai.secrets import LlmSecretStore

            # Validate without retaining or logging the server secret in public metadata.
            LlmSecretStore(self.llm_settings_encryption_key)


def load_settings() -> Settings:
    """Read .env without overriding shell values; return validated server settings."""
    load_dotenv(ENV_FILE, override=False)
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    embedding_provider = None  # Credentials are resolved from PostgreSQL, never env.
    # Obsolete personal/server fallback variables must never bypass organization policy.
    llm = None
    origins = tuple(
        value.strip().rstrip("/")
        for value in os.getenv(
            "AUTH_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if value.strip()
    )
    # Exact scheme/host/port origins; an empty list denies HTTP and private destinations.
    local_origins = tuple(
        value.strip().rstrip("/")
        for value in os.getenv("LLM_ALLOWED_LOCAL_ORIGINS", "").split(",")
        if value.strip()
    )
    return Settings(
        database_url,
        EmbeddingProfile(
            "baai/bge-m3",
            1024,
            "cosine",
        ),
        embedding_provider,
        llm,
        origins,
        local_origins,
        os.getenv("LLM_SETTINGS_ENCRYPTION_KEY", "").strip() or None,
        ContextPolicy(context_window=int(os.getenv('CHAT_CONTEXT_WINDOW', '8192')),
            answer_output_reserve=int(os.getenv('CHAT_CONTEXT_ANSWER_OUTPUT_RESERVE', '1536')),
            safety_margin=int(os.getenv('CHAT_CONTEXT_SAFETY_MARGIN', '512'))),
    )
