from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class FBAccount(Base):
    """Isolated Facebook seller profile with persistent browser directory & rate-limit state."""

    __tablename__ = "fb_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    account_name: Mapped[str] = mapped_column(String(120), nullable=False)
    fb_identifier: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    profile_dir: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    proxy_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    default_city: Mapped[str] = mapped_column(String(120), default="Lahore, Pakistan")
    account_age_tier: Mapped[str] = mapped_column(String(20), default="AGED")  # NEW | AGED
    health_status: Mapped[str] = mapped_column(
        String(40), default="NEEDS_LOGIN"
    )  # HEALTHY | NEEDS_LOGIN | PAUSED_CHECKPOINT | RATE_LIMITED | DISABLED
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    daily_post_limit: Mapped[int] = mapped_column(Integer, default=15)
    posts_today: Mapped[int] = mapped_column(Integer, default=0)
    posts_counter_date: Mapped[str | None] = mapped_column(String(15), nullable=True)
    total_active_listings: Mapped[int] = mapped_column(Integer, default=0)

    cookies_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_post_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    listings = relationship("MarketplaceListing", back_populates="account", cascade="all, delete-orphan")
    inquiries = relationship("BuyerInquiry", back_populates="account", cascade="all, delete-orphan")
