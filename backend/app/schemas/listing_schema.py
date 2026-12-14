from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MultiCityScheduleRequest(BaseModel):
    product_id: int
    account_ids: list[int] = Field(..., min_length=1)
    cities: list[str] = Field(..., min_length=1, description="e.g. ['Lahore', 'Karachi', 'Islamabad']")
    radius_km: int = Field(default=40, ge=5, le=200)
    language_choice: Literal["ROMAN_URDU", "ENGLISH", "URDU"] = "ROMAN_URDU"
    listed_price: float | None = None
    hide_from_friends: bool = True


class ListingApprovalRequest(BaseModel):
    final_title: str | None = Field(default=None, max_length=150)
    final_description: str | None = None
    listed_price: float | None = Field(default=None, gt=0)
    target_city: str | None = None
    radius_km: int | None = Field(default=None, ge=5, le=200)
    publish_immediately: bool = False


class ListingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    account_id: int
    target_city: str
    radius_km: int
    language_choice: str
    final_title: str
    final_description: str
    listed_price: float
    fb_category: str
    fb_condition: str
    status: str
    fb_listing_url: str | None
    views_count: int
    saves_count: int
    inquiries_count: int
    renew_count: int
    relist_iteration: int
    scheduled_for: datetime | None
    published_at: datetime | None
    error_message: str | None
