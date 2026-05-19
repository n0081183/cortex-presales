"""Layered configuration.

Resolution order (later wins): defaults → config/runtime.toml →
CORTEX_* env vars → config/secrets.env.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from cortex_api._repo import repo_root

CONFIG_DIR = repo_root() / "config"


class AppSection(BaseSettings):
    bind_host: str = "127.0.0.1"
    bind_port: int = 8080
    default_locale: Literal["en", "pl"] = "en"
    supported_locales: list[Literal["en", "pl"]] = ["en", "pl"]
    expose_docs: bool = False


class PathsSection(BaseSettings):
    """User-overridable roots only."""
    data_root: Path = Field(default_factory=lambda: Path.home() / "cortex-presales")
    static_dir: Path = Path(__file__).parent / "static"
    templates_dir: Path = Path(__file__).parent / "templates"
    locales_dir: Path = Path(__file__).parent / "locales"


class NetworkSection(BaseSettings):
    allow_online: bool = False
    allow_online_modes: list[Literal["generate", "sync"]] = ["generate", "sync"]


class RetrievalSection(BaseSettings):
    top_k_dense: int = 50
    top_k_lexical: int = 50
    rrf_k: int = 60
    rerank_top_k: int = 10


class VerdictSection(BaseSettings):
    confidence_downgrade_threshold: float = 0.55
    require_citations: bool = True


class GenerateSection(BaseSettings):
    model: str = "claude-opus-4-7"
    max_tokens: int = 2000
    require_post_verification: bool = True
    timeout_seconds: int = 60


class SyncSection(BaseSettings):
    cortex_docs_rate_limit_rps: float = 1.0
    runpod_enabled: bool = False


class ObservabilitySection(BaseSettings):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "console"] = "json"


class SecretsSection(BaseSettings):
    anthropic_api_key: SecretStr | None = None
    runpod_api_key: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=CONFIG_DIR / "secrets.env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


class Settings(BaseSettings):
    app: AppSection = Field(default_factory=AppSection)
    paths: PathsSection = Field(default_factory=PathsSection)
    network: NetworkSection = Field(default_factory=NetworkSection)
    retrieval: RetrievalSection = Field(default_factory=RetrievalSection)
    verdict: VerdictSection = Field(default_factory=VerdictSection)
    generate: GenerateSection = Field(default_factory=GenerateSection)
    sync: SyncSection = Field(default_factory=SyncSection)
    observability: ObservabilitySection = Field(default_factory=ObservabilitySection)
    secrets: SecretsSection = Field(default_factory=SecretsSection)

    model_config = SettingsConfigDict(
        env_prefix="CORTEX_",
        env_nested_delimiter="__",
        extra="forbid",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        toml_path = CONFIG_DIR / "runtime.toml"
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        if toml_path.exists():
            sources.append(TomlConfigSettingsSource(settings_cls, toml_file=toml_path))
        sources.append(file_secret_settings)
        return tuple(sources)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
