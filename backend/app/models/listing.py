from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MarketplaceListing(Base):
    """Per-city / per-account Facebook Marketplace listing instance with unique image hashes & copy."""

    __tablename__ = "marketplace_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("master_products.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("fb_accounts.id", ondelete="CASCADE"), index=True)

    target_city: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    radius_km: Mapped[int] = mapped_column(Integer, default=40)
    language_choice: Mapped[str] = mapped_column(
        String(30), default="ROMAN_URDU"
    )  # ROMAN_URDU | ENGLISH | URDU

    final_title: Mapped[str] = mapped_column(String(150), nullable=False)
    final_description: Mapped[str] = mapped_column(Text, nullable=False)
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    listed_price: Mapped[float] = mapped_column(Float, nullable=False)
    fb_category: Mapped[str] = mapped_column(String(120), default="Miscellaneous")
    fb_condition: Mapped[str] = mapped_column(String(60), default="New")
    hide_from_friends: Mapped[bool] = mapped_column(Boolean, default=True)

    # Hash-modified image paths and verified SHA256 + perceptual dHash logs
    processed_images_json: Mapped[str] = mapped_column(Text, default="[]")
    image_hashes_json: Mapped[str] = mapped_column(Text, default="[]")

    # Workflow Lifecycle Status:
    # PENDING_APPROVAL | APPROVED | QUEUED | PUBLISHING | ACTIVE | SOLD | DELETED | FAILED
    status: Mapped[str] = mapped_column(String(40), default="PENDING_APPROVAL", index=True)

    fb_listing_id: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    fb_listing_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    views_count: Mapped[int] = mapped_column(Integer, default=0)
    saves_count: Mapped[int] = mapped_column(Integer, default=0)
    inquiries_count: Mapped[int] = mapped_column(Integer, default=0)
    renew_count: Mapped[int] = mapped_column(Integer, default=0)
    relist_iteration: Mapped[int] = mapped_column(Integer, default=0)

    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_renewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_metrics_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    product = relationship("MasterProduct", back_populates="listings")
    account = relationship("FBAccount", back_populates="listings")
    inquiries = relationship("BuyerInquiry", back_populates="listing", cascade="all, delete-orphan")

    @property
    def processed_images(self) -> list[str]:
        try:
            return json.loads(self.processed_images_json or "[]")
        except json.JSONDecodeError:
            return []

    @property
    def tags(self) -> list[str]:
        try:
            return json.loads(self.tags_json or "[]")
        except json.JSONDecodeError:
            return []
