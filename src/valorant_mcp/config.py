"""Settings, read from environment variables or a .env file.

The token is a SecretStr so it never shows up in logs, reprs or tracebacks.
"""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    pandascore_token: SecretStr = SecretStr("")
    pandascore_base_url: str = "https://api.pandascore.co"
    http_timeout_s: float = 10.0
    max_retries: int = 2
    log_level: str = "WARNING"


def get_settings() -> Settings:
    return Settings()
