from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://rxiq:rxiq@localhost:5432/rxiq"
    # Temporarily Groq (free tier) instead of Anthropic — see CLAUDE.md.
    groq_api_key: str = ""
    environment: Literal["dev", "prod"] = "dev"
    llm_model_dev: str = "llama-3.1-8b-instant"
    llm_model_prod: str = "llama-3.3-70b-versatile"
    embedding_model: str = "all-MiniLM-L6-v2"

    @property
    def llm_model(self) -> str:
        """Model to use for LLM agent calls, picked by `environment`."""
        return self.llm_model_prod if self.environment == "prod" else self.llm_model_dev


@lru_cache
def get_settings() -> Settings:
    return Settings()
