"""Application configuration."""

from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    """Settings loaded from environment variables and .env."""

    app_env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr
    api_key_pepper: SecretStr

    @model_validator(mode="after")
    def validate_production_secrets(self):
        """Reject weak or placeholder secrets in production."""

        if self.app_env == "production":
            pepper = self.api_key_pepper.get_secret_value()
            if len(pepper) < 32 or pepper.lower().startswith("replace-with-"):
                raise ValueError(
                    "Production API_KEY_PEPPER must be at least 32 characters "
                    "and must not be a placeholder."
                )

        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()


def normalize_database_url(database_url: str) -> str:
    """Normalize PostgreSQL URLs to the Psycopg 3 SQLAlchemy driver."""

    if database_url.startswith("postgres://"):
        database_url = "postgresql://" + database_url[len("postgres://") :]

    url = make_url(database_url)

    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")

    return url.render_as_string(hide_password=False)
