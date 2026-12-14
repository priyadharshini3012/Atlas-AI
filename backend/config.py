"""Centralized configuration management for ATLAS.

Reads all secrets and runtime parameters exclusively from environment variables
(and an optional .env file during local development). API keys are never
hardcoded or exposed to the frontend.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _int_env(name: str, default: int, minimum: int = 1, maximum: int = 100) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


@dataclass(frozen=True)
class Config:
    """Immutable runtime configuration snapshot."""

    gemini_api_key: str
    tavily_api_key: str
    gemini_model: str
    database_path: Path
    max_search_iterations: int
    max_queries_per_round: int
    max_results_per_query: int
    request_timeout: int
    flask_port: int
    flask_debug: bool


def load_config(db_path_override: str | Path | None = None) -> Config:
    """Build a Config instance from current environment variables."""
    raw_db = str(db_path_override) if db_path_override else os.getenv("DATABASE_PATH", "database/atlas.db")
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    return Config(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
        database_path=db_path,
        max_search_iterations=_int_env("MAX_SEARCH_ITERATIONS", 3, minimum=1, maximum=6),
        max_queries_per_round=_int_env("MAX_QUERIES_PER_ROUND", 4, minimum=1, maximum=8),
        max_results_per_query=_int_env("MAX_RESULTS_PER_QUERY", 5, minimum=1, maximum=10),
        request_timeout=_int_env("REQUEST_TIMEOUT", 30, minimum=5, maximum=120),
        flask_port=_int_env("FLASK_PORT", 5000, minimum=1, maximum=65535),
        flask_debug=os.getenv("FLASK_ENV", "development").strip().lower() == "development",
    )
