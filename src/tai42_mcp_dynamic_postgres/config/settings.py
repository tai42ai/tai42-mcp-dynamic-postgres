"""PostgreSQL connection and pool settings read from ``PG_*`` variables."""

from functools import cache
from pathlib import Path
from typing import Mapping, Optional, Tuple, Type

from dotenv import dotenv_values
from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, DotEnvSettingsSource, PydanticBaseSettingsSource, SettingsConfigDict

ENV_PREFIX = "PG_"
ENV_FILE = ".env"


class InvalidSettingsError(ValueError):
    """A setting is missing or cannot be read; the message names its variable and never its value."""


class _ValuesAsWritten(DotEnvSettingsSource):
    """The ``.env`` file with each value as it is written; pydantic-settings would replace a ``${NAME}`` in it."""

    def _load_env_vars(self) -> Mapping[str, Optional[str]]:
        written = dotenv_values(ENV_FILE, interpolate=False)
        return {name.lower(): value for name, value in written.items() if value}


class PostgresSettings(BaseSettings):
    """Connection, pool, and generated-tools-directory settings.

    Each is read from the environment, then from a ``.env`` file in the folder the process is started in. An empty
    variable counts as absent.
    """

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=ENV_FILE,
        # A program that forwards a variable it has no value for sets it empty.
        env_ignore_empty=True,
        # The file may hold the variables of other programs.
        extra="ignore",
        # An error's text would show the values read, the password among them.
        hide_input_in_errors=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: Type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> Tuple[PydanticBaseSettingsSource, ...]:
        """Read the file by a source of its own, in the place of the one given."""
        return init_settings, env_settings, _ValuesAsWritten(settings_cls), file_secret_settings

    tools_dir: str = Field(
        "~/.cache/tai42-mcp-dynamic-postgres/tools",
        validate_default=True,
        description="Directory for generated tool files",
        validation_alias="TOOLS_DIR",
    )

    @field_validator("tools_dir")
    @classmethod
    def expand_tools_dir(cls, value: str) -> str:
        """Read a leading ``~`` as the home folder."""
        try:
            return str(Path(value).expanduser())
        except RuntimeError:
            raise ValueError("the home folder of its leading ~ is unknown") from None

    host: str = Field("localhost", description="PostgreSQL host")
    port: int = Field(5432, description="PostgreSQL port")
    # No defaults: db, user, and password must be supplied; a missing value raises
    # an error at startup rather than connecting with a default.
    db: str = Field(description="Database name")
    user: str = Field(description="Database user (use a least-privilege role)")
    password: SecretStr = Field(description="Database password")

    # Statement timeout (milliseconds) applied to every pooled connection. Caps a
    # runaway query so it cannot hold a pool slot indefinitely. 0 disables it.
    statement_timeout: int = Field(30000, description="Per-connection statement_timeout in milliseconds (0 disables)")

    # Pool configuration
    pool_min_size: int = Field(1, description="Minimum number of pooled connections")
    pool_max_size: int = Field(10, description="Maximum number of pooled connections")
    pool_timeout: int = Field(10, description="Pool acquire timeout in seconds")
    pool_max_lifetime: int = Field(300, description="Max lifetime of connection in seconds")


def _variable(location: str) -> str:
    """Name the variable of the field a validation error stands at; a field with an alias stands under it."""
    return f"{ENV_PREFIX}{location}".upper() if location in PostgresSettings.model_fields else location


@cache
def postgres_settings() -> PostgresSettings:
    """Return the settings of this process, read at the first call."""
    try:
        return PostgresSettings()  # pyright: ignore[reportCallIssue]
    except ValidationError as error:
        problems = [f"\n  {_variable(str(problem['loc'][0]))}: {problem['msg']}" for problem in error.errors()]
        raise InvalidSettingsError(
            f"Set these in the environment or in a .env file in the folder the server starts in:{''.join(problems)}"
        ) from None
