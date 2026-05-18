"""Central configuration for the OSM AI Mirror prototype."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from dotenv import load_dotenv
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")


class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    Attributes:
        db_host: PostgreSQL host.
        db_port: PostgreSQL port.
        db_name: Target application database name.
        db_user: Application database user.
        db_password: Application database password.
        db_admin_user: Maintenance database user for migrations.
        db_admin_password: Optional maintenance database password.
        text_embed_model: Local sentence-transformers model name.
        text_embed_dimensions: Expected semantic embedding dimensions.
        geom_embed_dimensions: Expected geometry embedding dimensions.
        geom_embed_h3_resolutions: H3 resolutions used for spatial encoding.
        schema_version: Normalization schema version.
        text_embed_version: Semantic embedding version string.
        geom_embed_version: Geometry embedding version string.
        gateway_host: Local gateway bind host.
        gateway_port: Local gateway port.
        gateway_env: Gateway environment label.
        data_dir: Directory for PBF extracts and temporary data.
        data_timestamp: Optional source extract timestamp.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str = Field(default="localhost", validation_alias="DB_HOST")
    db_port: int = Field(default=5432, validation_alias="DB_PORT")
    db_name: str = Field(default="osm_mirror", validation_alias="DB_NAME")
    db_user: str = Field(default="osm", validation_alias="DB_USER")
    db_password: SecretStr = Field(
        default=SecretStr(""), validation_alias="DB_PASSWORD"
    )
    db_admin_user: str = Field(default="postgres", validation_alias="DB_ADMIN_USER")
    db_admin_password: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="DB_ADMIN_PASSWORD",
    )
    text_embed_model: str = Field(
        default="nomic-ai/nomic-embed-text-v1.5",
        validation_alias="TEXT_EMBED_MODEL",
    )
    text_embed_dimensions: int = Field(
        default=768, validation_alias="TEXT_EMBED_DIMENSIONS"
    )
    geom_embed_dimensions: int = Field(
        default=256, validation_alias="GEOM_EMBED_DIMENSIONS"
    )
    geom_embed_h3_resolutions: Annotated[tuple[int, ...], NoDecode] = Field(
        default=(3, 4, 5, 6, 7, 8),
        validation_alias="GEOM_EMBED_H3_RESOLUTIONS",
    )
    schema_version: str = Field(default="v0.1", validation_alias="SCHEMA_VERSION")
    text_embed_version: str = Field(
        default="nomic-ai/nomic-embed-text-v1.5-schema-v0.1",
        validation_alias="TEXT_EMBED_VERSION",
    )
    geom_embed_version: str = Field(
        default="h3-multires-r3-r8-256d-schema-v0.1",
        validation_alias="GEOM_EMBED_VERSION",
    )
    gateway_host: str = Field(default="127.0.0.1", validation_alias="GATEWAY_HOST")
    gateway_port: int = Field(default=8000, validation_alias="GATEWAY_PORT")
    gateway_env: str = Field(default="development", validation_alias="GATEWAY_ENV")
    data_dir: Path = Field(default=Path("data"), validation_alias="DATA_DIR")
    data_timestamp: str | None = Field(default=None, validation_alias="DATA_TIMESTAMP")

    @field_validator("geom_embed_h3_resolutions", mode="before")
    @classmethod
    def parse_resolutions(cls, value: object) -> tuple[int, ...]:
        """Parse comma-separated H3 resolution values.

        Args:
            value: Existing tuple/list or comma-separated string.

        Returns:
            Parsed integer tuple.

        Raises:
            ValueError: If no resolutions are supplied.
        """

        if isinstance(value, str):
            parsed = tuple(
                int(item.strip()) for item in value.split(",") if item.strip()
            )
        elif isinstance(value, list | tuple):
            parsed = tuple(int(item) for item in value)
        else:
            parsed = ()
        if not parsed:
            raise ValueError("At least one H3 resolution is required.")
        return parsed

    @property
    def database_dsn(self) -> str:
        """Return the application database DSN."""

        password = self.db_password.get_secret_value()
        auth = f"{self.db_user}:{password}" if password else self.db_user
        return f"postgresql://{auth}@{self.db_host}:{self.db_port}/{self.db_name}"

    @property
    def maintenance_dsn(self) -> str:
        """Return the maintenance database DSN used by migrations."""

        password = self.db_admin_password.get_secret_value()
        auth = f"{self.db_admin_user}:{password}" if password else self.db_admin_user
        return f"postgresql://{auth}@{self.db_host}:{self.db_port}/postgres"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""

    return Settings()
