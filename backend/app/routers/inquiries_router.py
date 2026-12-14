from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.app.ai.messenger_agent import messenger_ai_agent
from backend.app.database import get_db
from backend.app.models.inquiry import BuyerInquiry
from backend.app.scheduler.cron_manager import cron_manager

router = APIRouter(prefix="/api/inquiries", tags=["Buyer Inquiries & Messenger Auto-Responder"])


class SimulateInquiryRequest(BaseModel):
    buyer_name: str = "Ali Raza"
    buyer_message: str
    product_title: str = "Original Wireless Earbuds ANC"
    listed_price: float = 4500.0
    min_price: float = 3900.0
    currency: str = "PKR"
    cod_available: bool = True


@router.get("")
def list_buyer_inquiries(
    serious_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    q = db.query(BuyerInquiry)
    if serious_only:
        q = q.filter(BuyerInquiry.is_serious_lead.is_(True))
    rows = q.order_by(BuyerInquiry.updated_at.desc()).limit(100).all()
    return [
        {
            "id": r.id,
            "listing_id": r.listing_id,
            "account_id": r.account_id,
            "buyer_name": r.buyer_name,
            "last_buyer_message": r.last_buyer_message,
            "detected_intent": r.detected_intent,
            "offered_price": r.offered_price,
            "extracted_phone": r.extracted_phone,
            "extracted_address": r.extracted_address,
            "auto_reply_sent": r.auto_reply_sent,
            "auto_reply_text": r.auto_reply_text,
            "is_serious_lead": r.is_serious_lead,
            "requires_human_attention": r.requires_human_attention,
            "thread_url": r.thread_url,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]


@router.post("/simulate-reply")
def simulate_messenger_negotiation(payload: SimulateInquiryRequest) -> dict[str, Any]:
    return messenger_ai_agent.analyze_and_reply(
        buyer_name=payload.buyer_name,
        buyer_message=payload.buyer_message,
        product_title=payload.product_title,
        listed_price=payload.listed_price,
        min_price=payload.min_price,
        currency=payload.currency,
        cod_available=payload.cod_available,
    )


@router.post("/poll-now")
async def poll_messenger_inboxes_now() -> dict[str, Any]:
    return await cron_manager.job_poll_messenger_inquiries()


@router.patch("/{inquiry_id}/resolve")
def mark_inquiry_handled(inquiry_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.query(BuyerInquiry).filter(BuyerInquiry.id == inquiry_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Inquiry not found.")
    row.requires_human_attention = False
    db.commit()
    return {"id": row.id, "requires_human_attention": False}
