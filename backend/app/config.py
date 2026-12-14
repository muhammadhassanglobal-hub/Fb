from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, field_validator

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None  # type: ignore[assignment]


def _resolve_paths() -> tuple[Path, Path]:
    """
    Resolve bundled read-only assets root (BUNDLE_ROOT) and writable data root (PROJECT_ROOT).
    Handles both normal Python execution and PyInstaller frozen .exe bundles cleanly.
    """
    if getattr(sys, "frozen", False):
        bundle_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        data_root = Path(sys.executable).resolve().parent
        return bundle_root, data_root
    root = Path(__file__).resolve().parents[2]
    return root, root


BUNDLE_ROOT, PROJECT_ROOT = _resolve_paths()
ENV_FILE = PROJECT_ROOT / ".env"

if load_dotenv is not None and ENV_FILE.exists():
    load_dotenv(ENV_FILE)
elif ENV_FILE.exists():
    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

STORAGE_DIR = PROJECT_ROOT / "storage"
DB_DIR = STORAGE_DIR / "db"
PROFILES_DIR = STORAGE_DIR / "browser_profiles"
RAW_UPLOADS_DIR = STORAGE_DIR / "uploads" / "raw"
PROCESSED_UPLOADS_DIR = STORAGE_DIR / "uploads" / "processed"
ERROR_SNAPSHOTS_DIR = STORAGE_DIR / "error_snapshots"

ALLOWED_PROVIDERS = ("openrouter", "gemini", "openai", "ollama")


def _env_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


class Settings(BaseModel):
    """Centralized validated configuration supporting OpenRouter, Gemini, OpenAI, and Ollama."""

    APP_NAME: str = "Autonomous FB Marketplace AI Agent"
    APP_ENV: str = "production"
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    TIMEZONE: str = "Asia/Karachi"

    DATABASE_URL: str = f"sqlite:///{(DB_DIR / 'marketplace_agent.db').as_posix()}"
    AGENT_MODE: Literal["APPROVAL", "AUTOPILOT"] = "APPROVAL"

    # Multi-Provider LLM Stack (OpenRouter primary by default)
    PRIMARY_LLM_PROVIDER: Literal["openrouter", "gemini", "openai", "ollama"] = "openrouter"
    FALLBACK_LLM_PROVIDER: Literal["openrouter", "gemini", "openai", "ollama"] = "gemini"

    # 1. OpenRouter API (Unified Gateway for Vision, Text & Reasoning)
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OPENROUTER_VISION_MODEL: str = "google/gemini-2.5-flash"
    OPENROUTER_TEXT_MODEL: str = "google/gemini-2.5-flash"
    OPENROUTER_REASONING_MODEL: str = "deepseek/deepseek-r1"
    OPENROUTER_SITE_URL: str = "http://localhost:8000"
    OPENROUTER_APP_NAME: str = "Autonomous FB Marketplace AI Agent"

    # 2. Google Gemini API
    GEMINI_API_KEY: str = ""
    GEMINI_VISION_MODEL: str = "gemini-2.5-flash"
    GEMINI_TEXT_MODEL: str = "gemini-2.5-pro"

    # 3. OpenAI API
    OPENAI_API_KEY: str = ""
    OPENAI_VISION_MODEL: str = "gpt-4o"
    OPENAI_TEXT_MODEL: str = "gpt-4o"
    OPENAI_REASONING_MODEL: str = "o3-mini"

    # 4. Local Ollama / vLLM
    OLLAMA_BASE_URL: str = "http://localhost:11434/v1"
    OLLAMA_API_KEY: str = "ollama"
    OLLAMA_VISION_MODEL: str = "qwen2.5-vl:7b"
    OLLAMA_TEXT_MODEL: str = "deepseek-r1:14b"

    # Playwright & Anti-Ban Settings
    PLAYWRIGHT_HEADLESS: bool = False
    USE_XVFB_DISPLAY: bool = False
    DEFAULT_DAILY_POST_LIMIT_NEW: int = 6
    DEFAULT_DAILY_POST_LIMIT_AGED: int = 18
    MIN_INTER_POST_DELAY_SEC: int = 180
    MAX_INTER_POST_DELAY_SEC: int = 540
    LOW_VIEWS_RENEW_THRESHOLD: int = 25
    RENEW_AFTER_DAYS: int = 7
    MESSENGER_POLL_INTERVAL_MIN: int = 15
    AUTO_RESPONDER_ENABLED: bool = True

    # Store Importers
    SHOPIFY_STORE_DOMAIN: str = ""
    SHOPIFY_ADMIN_ACCESS_TOKEN: str = ""
    SHOPIFY_WEBHOOK_SECRET: str = ""

    WOOCOMMERCE_SITE_URL: str = ""
    WOOCOMMERCE_CONSUMER_KEY: str = ""
    WOOCOMMERCE_CONSUMER_SECRET: str = ""

    # Web Push Notifications
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    VAPID_CLAIMS_EMAIL: str = "mailto:admin@example.com"

    @field_validator("PRIMARY_LLM_PROVIDER", "FALLBACK_LLM_PROVIDER", mode="before")
    @classmethod
    def validate_providers(cls, value: str) -> str:
        cleaned = str(value or "").strip().lower()
        if cleaned not in ALLOWED_PROVIDERS:
            raise ValueError(f"Unsupported LLM provider '{cleaned}'. Allowed: {ALLOWED_PROVIDERS}")
        return cleaned

    @classmethod
    def from_env(cls) -> "Settings":
        overrides: dict[str, Any] = {}
        bool_fields = {
            "PLAYWRIGHT_HEADLESS",
            "USE_XVFB_DISPLAY",
            "AUTO_RESPONDER_ENABLED",
        }
        int_fields = {
            "PORT",
            "DEFAULT_DAILY_POST_LIMIT_NEW",
            "DEFAULT_DAILY_POST_LIMIT_AGED",
            "MIN_INTER_POST_DELAY_SEC",
            "MAX_INTER_POST_DELAY_SEC",
            "LOW_VIEWS_RENEW_THRESHOLD",
            "RENEW_AFTER_DAYS",
            "MESSENGER_POLL_INTERVAL_MIN",
        }

        for field_name in cls.model_fields:
            raw = os.getenv(field_name)
            if raw is None or raw == "":
                continue
            if field_name in bool_fields:
                overrides[field_name] = _env_bool(field_name, False)
            elif field_name in int_fields:
                overrides[field_name] = int(raw)
            else:
                overrides[field_name] = raw

        return cls(**overrides)

    def ensure_directories(self) -> None:
        for directory in (
            STORAGE_DIR,
            DB_DIR,
            PROFILES_DIR,
            RAW_UPLOADS_DIR,
            PROCESSED_UPLOADS_DIR,
            ERROR_SNAPSHOTS_DIR,
        ):
            directory.mkdir(parents=True, exist_ok=True)


settings = Settings.from_env()
settings.ensure_directories()
