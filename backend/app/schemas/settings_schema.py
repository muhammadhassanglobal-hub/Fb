from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ProviderName = Literal["openrouter", "gemini", "openai", "ollama"]


class ModeUpdateRequest(BaseModel):
    agent_mode: Literal["APPROVAL", "AUTOPILOT"]
    primary_llm_provider: ProviderName | None = None
    fallback_llm_provider: ProviderName | None = None
    auto_responder_enabled: bool | None = None
    low_views_threshold: int | None = Field(default=None, ge=0, le=10000)
    renew_after_days: int | None = Field(default=None, ge=1, le=30)


class ApiKeysUpdateRequest(BaseModel):
    openrouter_api_key: str | None = None
    openrouter_text_model: str | None = None
    openrouter_vision_model: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    ollama_base_url: str | None = None
    primary_llm_provider: ProviderName | None = None
    fallback_llm_provider: ProviderName | None = None


class TestLLMRequest(BaseModel):
    provider: ProviderName


class SettingsResponse(BaseModel):
    agent_mode: str
    primary_llm_provider: str
    fallback_llm_provider: str
    auto_responder_enabled: bool
    low_views_threshold: int
    renew_after_days: int
    timezone: str
    vapid_public_key: str
    openrouter_configured: bool = False
    openrouter_masked: str = ""
    openrouter_text_model: str = "google/gemini-2.5-flash"
    openrouter_vision_model: str = "google/gemini-2.5-flash"
    gemini_configured: bool = False
    gemini_masked: str = ""
    openai_configured: bool = False
    openai_masked: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscriptionRequest(BaseModel):
    endpoint: str
    keys: PushSubscriptionKeys
    device_label: str = "Android/Desktop PWA"
