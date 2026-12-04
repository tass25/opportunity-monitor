"""
Application settings — all config loaded from .env via Pydantic.

Swap database, change LLM model, toggle headless browser,
or update filters — all without touching code.
"""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{PROJECT_ROOT / 'data' / 'opportunities.db'}"

    groq_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    llm_temperature: float = 0.1

    collector_timeout_seconds: int = 60
    collector_max_retries: int = 3
    collector_politeness_delay: float = 2.0

    browser_headless: bool = True
    browser_max_steps: int = 20

    j360_email: str = ""
    j360_password: str = ""

    gep_username: str = ""
    gep_password: str = ""

    log_level: str = "INFO"

    # Filters — applied globally unless overridden per source
    filter_regions: list[str] = Field(
        default=["Africa", "Eastern Africa", "Western Africa", "Northern Africa", "Central Africa"]
    )
    filter_keywords: list[str] = Field(
        default=["consulting", "technical assistance", "data", "digital", "IT", "advisory"]
    )


settings = Settings()
