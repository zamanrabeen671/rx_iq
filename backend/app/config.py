from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://rxiq:rxiq@localhost:5432/rxiq"
    anthropic_api_key: str = ""
    environment: Literal["dev", "prod"] = "dev"
    llm_model_dev: str = "claude-haiku-4-5-20251001"
    llm_model_prod: str = "claude-sonnet-5"
    embedding_model: str = "all-MiniLM-L6-v2"

    @property
    def llm_model(self) -> str:
        """Model to use for LLM agent calls, picked by `environment`."""
        return self.llm_model_prod if self.environment == "prod" else self.llm_model_dev


@lru_cache
def get_settings() -> Settings:
    return Settings()
