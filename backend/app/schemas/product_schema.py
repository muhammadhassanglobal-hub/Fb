from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class VisionAnalysisOutput(BaseModel):
    brand: str = "Generic"
    model: str = "Standard Edition"
    color: str = "Multi-color"
    condition: Literal["New", "Used - Like New", "Used - Good", "Used - Fair"] = "New"
    marketplace_category: str = "Miscellaneous"
    listing_vertical: Literal["ITEM", "VEHICLE", "PROPERTY"] = "ITEM"
    key_features: list[str] = Field(default_factory=list)
    estimated_market_min: float = 0.0
    estimated_market_max: float = 0.0


class GeneratedCopyOutput(BaseModel):
    seo_title: str
    description_roman_urdu: str
    description_english: str
    description_urdu: str
    tags: list[str] = Field(default_factory=list, max_length=20)


class ProductCreateResponse(BaseModel):
    product_id: int
    sku: str
    seo_title: str
    detected_brand: str | None
    detected_model: str | None
    detected_color: str | None
    detected_condition: str
    detected_category: str
    listing_vertical: str
    key_features: list[str]
    description_roman_urdu: str
    description_english: str
    description_urdu: str
    tags: list[str]
    base_price: float
    min_negotiation_price: float
    recommended_price: float | None
    queued_listings_count: int
    mode_applied: str
