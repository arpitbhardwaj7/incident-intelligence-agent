import os
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=[".env", "../.env", os.path.join(_REPO_ROOT, ".env")],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: str = ""
    embedding_model: str = "all-MiniLM-L6-v2"
    chroma_persist_dir: str = os.path.join(_REPO_ROOT, "chroma_db")
    sqlite_db_path: str = os.path.join(_REPO_ROOT, "incidents.db")
    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    mcp_port: int = 8001
    max_postmortem_chars: int = 8000
    scrape_concurrency: int = 10


settings = Settings()
