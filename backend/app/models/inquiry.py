from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class BuyerInquiry(Base):
    """Messenger buyer thread tracking negotiation bounds, auto-responses, deduplication, and COD leads."""

    __tablename__ = "buyer_inquiries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    listing_id: Mapped[int | None] = mapped_column(
        ForeignKey("marketplace_listings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_id: Mapped[int] = mapped_column(ForeignKey("fb_accounts.id", ondelete="CASCADE"), index=True)

    messenger_thread_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    thread_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    buyer_name: Mapped[str] = mapped_column(String(150), default="Marketplace Buyer")

    last_buyer_message: Mapped[str] = mapped_column(Text, nullable=False)
    last_replied_message_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    last_replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    detected_intent: Mapped[str] = mapped_column(
        String(40), default="AVAILABILITY"
    )  # AVAILABILITY | PRICE_NEGOTIATION | COD_DELIVERY | ORDER_CONFIRMATION | OTHER
    offered_price: Mapped[float | None] = mapped_column(Float, nullable=True)

    extracted_phone: Mapped[str | None] = mapped_column(String(50), index=True, nullable=True)
    extracted_city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    extracted_address: Mapped[str | None] = mapped_column(Text, nullable=True)

    auto_reply_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_reply_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_serious_lead: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    requires_human_attention: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    listing = relationship("MarketplaceListing", back_populates="inquiries")
    account = relationship("FBAccount", back_populates="inquiries")
