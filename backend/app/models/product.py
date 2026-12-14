from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MasterProduct(Base):
    """Master catalog item holding raw uploaded photos, Vision AI analysis, pricing & multilingual copy."""

    __tablename__ = "master_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sku: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    raw_title_hint: Mapped[str | None] = mapped_column(String(250), nullable=True)
    raw_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    base_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    min_negotiation_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    currency: Mapped[str] = mapped_column(String(12), default="PKR")

    stock_quantity: Mapped[int] = mapped_column(Integer, default=10)
    is_in_stock: Mapped[bool] = mapped_column(Boolean, default=True)

    source_type: Mapped[str] = mapped_column(String(30), default="MANUAL")  # MANUAL | CSV | SHOPIFY | WOOCOMMERCE
    external_source_id: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)

    # JSON array of local raw image file paths
    raw_images_json: Mapped[str] = mapped_column(Text, default="[]")

    # Vision AI Extracted Attributes
    detected_brand: Mapped[str | None] = mapped_column(String(120), nullable=True)
    detected_model: Mapped[str | None] = mapped_column(String(150), nullable=True)
    detected_color: Mapped[str | None] = mapped_column(String(80), nullable=True)
    detected_condition: Mapped[str] = mapped_column(String(60), default="New")
    detected_category: Mapped[str] = mapped_column(String(120), default="Miscellaneous")
    listing_vertical: Mapped[str] = mapped_column(
        String(40), default="ITEM"
    )  # ITEM | VEHICLE | PROPERTY
    key_features_json: Mapped[str] = mapped_column(Text, default="[]")

    # AI Generated SEO Copy & 20 High-Search Tags
    seo_title: Mapped[str | None] = mapped_column(String(150), nullable=True)
    description_roman_urdu: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_english: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_urdu: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags_json: Mapped[str] = mapped_column(Text, default="[]")

    # Delivery, COD & Warranty Terms
    cod_available: Mapped[bool] = mapped_column(Boolean, default=True)
    delivery_details: Mapped[str] = mapped_column(
        String(250), default="Cash on Delivery (COD) nationwide & same-day local delivery available"
    )
    warranty_details: Mapped[str] = mapped_column(
        String(200), default="7-day checking & replacement warranty"
    )

    # Market Competitor Intelligence
    market_avg_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_min_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_max_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    recommended_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_competitor_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    listings = relationship("MarketplaceListing", back_populates="product", cascade="all, delete-orphan")

    @property
    def raw_images(self) -> list[str]:
        try:
            return json.loads(self.raw_images_json or "[]")
        except json.JSONDecodeError:
            return []

    @property
    def key_features(self) -> list[str]:
        try:
            return json.loads(self.key_features_json or "[]")
        except json.JSONDecodeError:
            return []

    @property
    def tags(self) -> list[str]:
        try:
            return json.loads(self.tags_json or "[]")
        except json.JSONDecodeError:
            return []

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sku": self.sku,
            "base_price": self.base_price,
            "min_negotiation_price": self.min_negotiation_price,
            "currency": self.currency,
            "stock_quantity": self.stock_quantity,
            "is_in_stock": self.is_in_stock,
            "source_type": self.source_type,
            "detected_brand": self.detected_brand,
            "detected_model": self.detected_model,
            "detected_color": self.detected_color,
            "detected_condition": self.detected_condition,
            "detected_category": self.detected_category,
            "listing_vertical": self.listing_vertical,
            "key_features": self.key_features,
            "seo_title": self.seo_title,
            "description_roman_urdu": self.description_roman_urdu,
            "description_english": self.description_english,
            "description_urdu": self.description_urdu,
            "tags": self.tags,
            "raw_images": self.raw_images,
            "market_avg_price": self.market_avg_price,
            "recommended_price": self.recommended_price,
            "cod_available": self.cod_available,
            "delivery_details": self.delivery_details,
            "warranty_details": self.warranty_details,
        }
