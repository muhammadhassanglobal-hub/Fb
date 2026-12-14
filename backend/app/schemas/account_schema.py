from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AccountCreate(BaseModel):
    account_name: str = Field(..., min_length=2, max_length=120)
    fb_identifier: str = Field(..., min_length=3, max_length=180)
    proxy_url: str | None = Field(default=None, description="http://user:pass@ip:port or socks5://...")
    default_city: str = Field(default="Lahore, Pakistan", max_length=120)
    account_age_tier: Literal["NEW", "AGED"] = "AGED"
    daily_post_limit: int = Field(default=15, ge=1, le=50)
    custom_profile_dir: str | None = Field(
        default=None,
        description="Optional path to existing local Chrome/Chromium profile for Desktop mode",
    )


class CookieImportRequest(BaseModel):
    cookies: list[dict[str, Any]] = Field(
        ..., description="Exported Facebook session cookies array in Playwright/EditThisCookie format"
    )


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_name: str
    fb_identifier: str
    profile_dir: str
    proxy_url: str | None
    default_city: str
    account_age_tier: str
    health_status: str
    is_active: bool
    daily_post_limit: int
    posts_today: int
    total_active_listings: int
    last_post_at: datetime | None
    last_health_check_at: datetime | None
    last_error: str | None
