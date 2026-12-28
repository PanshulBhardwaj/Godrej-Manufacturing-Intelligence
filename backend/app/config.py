from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./godrej_mi.db"
    admin_token: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    upload_dir: str = "./uploads"
    max_upload_mb: int = 25
    max_upload_rows: int = 250_000
    auto_create_tables: bool = True
    auto_seed_demo: bool = True
    static_dir: str = "../frontend/dist"
    log_level: str = "INFO"
    automation_worker: bool = True             # run schedules and queued work inside this process
    answer_memory: bool = True                 # keep finished answers of read-only pages until the data changes
    automation_timezone: str = "Asia/Kolkata"  # schedules are written in this local time
    # Optional AI reasoning. Leave llm_provider empty to use fixed rules only.
    llm_provider: str = ""            # anthropic | openai | gemini | ollama ("openai" also covers any compatible server)
    llm_api_key: str = Field("", repr=False)
    llm_model: str = ""
    llm_base_url: str = ""            # only needed for a custom server
    llm_timeout_s: float = 90
    llm_max_calls: int = 14           # hard limit per question
    llm_allow_real_data: bool = False # figures from real (non-simulated) datasets may go to an outside AI provider

    # Deployment
    environment: str = "development"  # production switches on sign-in, secure cookies and HTTPS-only rules
    first_admin_name: str = ""
    first_admin_password: str = Field("", repr=False)
    log_format: str = "text"          # text | json
    backup_dir: str = "./backups"
    backup_keep: int = 7              # daily copies of an SQLite database; 0 = off. Use pg_dump or the host's backups for PostgreSQL
    integration_hosts: str = ""       # comma separated host names that integrations may call. Empty = none
    integration_folder: str = ""      # folder that file integrations may read. Empty = none
    smtp_host: str = ""               # empty = no e-mail is ever sent
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = Field("", repr=False)
    smtp_from: str = ""

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        """Hosts hand out postgres:// or postgresql://. Name the driver that is installed, or SQLAlchemy looks for another one."""
        head, sep, rest = v.partition("://")
        return f"postgresql+psycopg2://{rest}" if sep and head in ("postgres", "postgresql") else v

    @property
    def production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def upload_path(self) -> Path:
        p = Path(self.upload_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache
def get_settings() -> Settings:
    return Settings()
