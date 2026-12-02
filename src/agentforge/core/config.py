"""Validated process configuration; credentials never appear in repr or responses."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

RunMode = Literal["dev", "local", "hosted"]


class Settings(BaseSettings):
    internal_signing_key: SecretStr | None = Field(default=None, repr=False)
    model_config = SettingsConfigDict(
        env_prefix="AGENTFORGE_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )
    host: Literal["127.0.0.1", "::1"] = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)
    state_dir: Path = Path(".agentforge")
    run_mode: RunMode = "dev"
    # Exact Origin allowlist for browser clients (comma-separated in env).
    # Empty = reject any request that sends Origin (CLI/no-Origin still allowed).
    # Dev example: http://127.0.0.1:5173 — never bake deliverable origins into defaults.
    allowed_origins: list[str] = Field(default_factory=list)
    # Optional SPA build directory for same-origin hosting (index.html + assets/).
    frontend_dist_dir: Path | None = None
    api_token: SecretStr | None = Field(default=None, repr=False)
    database_url: SecretStr | None = Field(default=None, repr=False)
    # Driver/worker URL with queue schema DML. API role alone cannot enqueue.
    queue_database_url: SecretStr | None = Field(default=None, repr=False)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    expected_alembic_revision: str = "20261115_0030"
    # D17 / BE-13: optional platform builtin executor. Default off — listing
    # config never starts sessions, workers, or model calls.
    builtin_executor_enabled: bool = False
    # Interview/default: arbitrary host PowerShell terminal commands stay off.
    # Structured execution uses /api/v1/runner tickets + registered profiles.
    host_terminal_commands_enabled: bool = False
    # Adapter ProcessSupervisor keeps live Job/Popen handles in-process only.
    # Default requires a single sticky control worker for start/stop/inspect of
    # the same executionRef. Multi-worker routing is not implemented.
    execution_supervisor_single_worker: bool = True

    @field_validator("internal_signing_key")
    @classmethod
    def valid_internal_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < 32:
            raise ValueError("Internal signing key must contain at least 32 characters")
        return value

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def split_allowed_origins(cls, value: object) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("allowed_origins must be a list or comma-separated string")

    @field_validator("allowed_origins")
    @classmethod
    def validate_allowed_origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            if not origin.startswith(("http://", "https://")):
                raise ValueError(f"Origin must be an absolute http(s) URL: {origin}")
            if origin.endswith("/"):
                raise ValueError(f"Origin must not end with a slash: {origin}")
        return value

    @field_validator("frontend_dist_dir", mode="before")
    @classmethod
    def empty_frontend_dist_dir(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @field_validator("api_token")
    @classmethod
    def valid_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            token = value.get_secret_value()
            if (
                len(token) < 32
                or len(token) > 512
                or not token.isascii()
                or any(c.isspace() for c in token)
            ):
                raise ValueError("API token must be 32-512 non-whitespace ASCII characters")
        return value

    @staticmethod
    def _validate_pg_url(value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            try:
                url = make_url(value.get_secret_value())
                if url.drivername != "postgresql+psycopg" or not url.database:
                    raise ValueError
            except (ValueError, ArgumentError):
                raise ValueError("Use a postgresql+psycopg URL with an existing database") from None
        return value

    @field_validator("database_url")
    @classmethod
    def valid_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        return cls._validate_pg_url(value)

    @field_validator("queue_database_url")
    @classmethod
    def valid_queue_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        return cls._validate_pg_url(value)

    def require_queue_database_url(self) -> SecretStr:
        """URL for Procrastinate defer/work — must have queue schema privileges."""
        if self.queue_database_url is not None:
            return self.queue_database_url
        raise ValueError(
            "Set AGENTFORGE_QUEUE_DATABASE_URL to a driver/worker role with queue DML; "
            "AGENTFORGE_DATABASE_URL (API role) cannot access schema queue"
        )

    @model_validator(mode="after")
    def absolute_state_dir(self) -> "Settings":
        object.__setattr__(self, "state_dir", self.state_dir.expanduser().resolve())
        return self

    @property
    def token_path(self) -> Path:
        return self.state_dir / "credentials" / "api-token"

    @property
    def credential_registry_path(self) -> Path:
        return self.state_dir / "credentials" / "registry.json"

    @property
    def runtime_dir(self) -> Path:
        return self.state_dir / "runtime"

    @property
    def runtime_record_path(self) -> Path:
        return self.runtime_dir / "instance.json"

    @property
    def control_path(self) -> Path:
        return self.runtime_dir / "control.json"

    @property
    def log_path(self) -> Path:
        return self.state_dir / "logs" / "api.log"

    @property
    def base_url(self) -> str:
        address = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{address}:{self.port}"
