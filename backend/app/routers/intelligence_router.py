from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.browser.competitor_scanner import competitor_scanner
from backend.app.database import get_db
from backend.app.models.account import FBAccount
from backend.app.models.inquiry import BuyerInquiry
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.scheduler.rate_limiter import rate_limiter

router = APIRouter(prefix="/api/intelligence", tags=["Market Intelligence & KPIs"])


@router.get("/overview-kpis")
def get_dashboard_overview_kpis(db: Session = Depends(get_db)) -> dict[str, Any]:
    accounts = db.query(FBAccount).all()
    for acc in accounts:
        rate_limiter.refresh_daily_counter(acc)
    db.commit()

    active_accounts = [a for a in accounts if a.is_active]
    healthy_accounts = [a for a in active_accounts if a.health_status == "HEALTHY"]
    daily_quota_total = sum(a.daily_post_limit for a in active_accounts)
    posts_used_today = sum(a.posts_today for a in active_accounts)

    total_products = db.query(MasterProduct).count()
    active_listings = (
        db.query(MarketplaceListing).filter(MarketplaceListing.status == "ACTIVE").count()
    )
    pending_approval = (
        db.query(MarketplaceListing).filter(MarketplaceListing.status == "PENDING_APPROVAL").count()
    )
    queued_listings = (
        db.query(MarketplaceListing)
        .filter(MarketplaceListing.status.in_(["APPROVED", "QUEUED"]))
        .count()
    )

    sums = db.query(
        func.coalesce(func.sum(MarketplaceListing.views_count), 0),
        func.coalesce(func.sum(MarketplaceListing.saves_count), 0),
        func.coalesce(func.sum(MarketplaceListing.inquiries_count), 0),
    ).first()

    serious_leads = (
        db.query(BuyerInquiry).filter(BuyerInquiry.is_serious_lead.is_(True)).count()
    )

    return {
        "accounts_total": len(accounts),
        "accounts_healthy": len(healthy_accounts),
        "daily_posts_used": posts_used_today,
        "daily_posts_limit": daily_quota_total,
        "products_total": total_products,
        "listings_active": active_listings,
        "listings_pending_approval": pending_approval,
        "listings_queued": queued_listings,
        "total_views": int(sums[0]) if sums else 0,
        "total_saves": int(sums[1]) if sums else 0,
        "total_inquiries": int(sums[2]) if sums else 0,
        "serious_buyer_leads": serious_leads,
    }


@router.get("/scan")
async def scan_marketplace_competitors(
    query: str = Query(..., min_length=2),
    city: str = Query(default="Lahore"),
    target_price: float = Query(default=0.0),
    currency: str = Query(default="PKR"),
) -> dict[str, Any]:
    return await competitor_scanner.scan_competitors_for_query(
        query=query,
        city_slug=city,
        seller_target_price=target_price,
        currency=currency,
    )


@router.post("/products/{product_id}/refresh")
async def refresh_product_competitor_pricing(product_id: int) -> dict[str, Any]:
    try:
        return await competitor_scanner.scan_and_update_product(product_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/trending")
def get_trending_demand_report() -> dict[str, Any]:
    return competitor_scanner.build_trending_categories_report()
