from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import func

from backend.app.ai.pricing_advisor import pricing_advisor
from backend.app.browser.human_simulator import human_sim
from backend.app.browser.profile_manager import browser_profile_manager
from backend.app.database import db_session_scope
from backend.app.models.account import FBAccount
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.notifications.ws_manager import ws_manager

PRICE_EXTRACT_RE = re.compile(r"(?:PKR|Rs\.?|USD|\$)\s*([\d,]+)", re.IGNORECASE)


class MarketplaceCompetitorScanner:
    """
    Scans Facebook Marketplace search results for active competitor listings,
    calculates real-time competitive pricing recommendations, and generates
    trending category & demand intelligence reports.
    """

    async def scan_competitors_for_query(
        self,
        query: str,
        city_slug: str = "",
        seller_target_price: float = 0.0,
        currency: str = "PKR",
        account_id: int | None = None,
    ) -> dict[str, Any]:
        competitor_items: list[dict[str, Any]] = []

        with db_session_scope() as db:
            account = None
            if account_id:
                account = db.query(FBAccount).filter(FBAccount.id == account_id).first()
            if not account:
                account = (
                    db.query(FBAccount)
                    .filter(FBAccount.is_active.is_(True), FBAccount.health_status == "HEALTHY")
                    .first()
                )

            if account:
                encoded_q = quote_plus(f"{query} {city_slug}".strip())
                search_url = f"https://www.facebook.com/marketplace/search/?query={encoded_q}"
                ws_manager.emit(
                    "INFO",
                    "COMPETITOR_SCAN",
                    f"Scanning Marketplace competitors for '{query}' ({city_slug or 'All'})...",
                )
                try:
                    async with browser_profile_manager.open_account_context(account) as context:
                        page = context.pages[0] if context.pages else await context.new_page()
                        await page.goto(search_url, wait_until="domcontentloaded", timeout=55000)
                        await human_sim.random_pause(2.5, 4.0)
                        await human_sim.smooth_scroll(page, 850)

                        anchors = page.locator("a[href*='/marketplace/item/']")
                        count = min(await anchors.count(), 24)
                        for i in range(count):
                            card = anchors.nth(i)
                            txt = (await card.inner_text(timeout=2000)).strip()
                            href = await card.get_attribute("href") or ""
                            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                            price_val = 0.0
                            for ln in lines:
                                m = PRICE_EXTRACT_RE.search(ln)
                                if m:
                                    price_val = float(m.group(1).replace(",", ""))
                                    break
                            if price_val > 0 and lines:
                                competitor_items.append(
                                    {
                                        "title": lines[1] if len(lines) > 1 else lines[0],
                                        "price": price_val,
                                        "location": lines[-1] if len(lines) > 2 else city_slug,
                                        "url": f"https://www.facebook.com{href}" if href.startswith("/") else href,
                                    }
                                )
                except Exception as exc:
                    ws_manager.emit("WARN", "COMPETITOR_SCAN", f"Live browser scan fallback: {exc}")

        recommendation = pricing_advisor.compute_recommendation(
            product_title=query,
            seller_target_price=seller_target_price,
            competitor_items=competitor_items,
            currency=currency,
        )

        return {
            "query": query,
            "city": city_slug,
            "scanned_at": datetime.now(timezone.utc).isoformat(),
            "competitors_found": len(competitor_items),
            "competitor_listings": competitor_items[:15],
            "pricing_intelligence": recommendation,
        }

    async def scan_and_update_product(self, product_id: int) -> dict[str, Any]:
        with db_session_scope() as db:
            product = db.query(MasterProduct).filter(MasterProduct.id == product_id).first()
            if not product:
                raise ValueError(f"Product {product_id} not found.")
            query = product.seo_title or product.raw_title_hint or f"{product.detected_brand} {product.detected_model}"
            base_price = product.base_price
            currency = product.currency

        scan_res = await self.scan_competitors_for_query(
            query=query[:55],
            seller_target_price=base_price,
            currency=currency,
        )
        intel = scan_res["pricing_intelligence"]

        with db_session_scope() as db:
            product = db.query(MasterProduct).filter(MasterProduct.id == product_id).first()
            if product:
                product.market_min_price = intel["market_min"]
                product.market_max_price = intel["market_max"]
                product.market_avg_price = intel["market_avg"]
                product.recommended_price = intel["recommended_competitive_price"]
                product.last_competitor_scan_at = datetime.now(timezone.utc)

        return scan_res

    @staticmethod
    def build_trending_categories_report() -> dict[str, Any]:
        """Aggregates views, saves, inquiries, and conversion momentum by FB Marketplace category & city."""
        with db_session_scope() as db:
            cat_rows = (
                db.query(
                    MarketplaceListing.fb_category,
                    func.count(MarketplaceListing.id).label("listings"),
                    func.coalesce(func.sum(MarketplaceListing.views_count), 0).label("total_views"),
                    func.coalesce(func.sum(MarketplaceListing.saves_count), 0).label("total_saves"),
                    func.coalesce(func.sum(MarketplaceListing.inquiries_count), 0).label("total_inquiries"),
                    func.coalesce(func.avg(MarketplaceListing.listed_price), 0.0).label("avg_price"),
                )
                .group_by(MarketplaceListing.fb_category)
                .order_by(func.coalesce(func.sum(MarketplaceListing.views_count), 0).desc())
                .all()
            )

            city_rows = (
                db.query(
                    MarketplaceListing.target_city,
                    func.count(MarketplaceListing.id).label("listings"),
                    func.coalesce(func.sum(MarketplaceListing.views_count), 0).label("views"),
                )
                .group_by(MarketplaceListing.target_city)
                .order_by(func.coalesce(func.sum(MarketplaceListing.views_count), 0).desc())
                .all()
            )

        categories = [
            {
                "category": r.fb_category,
                "active_listings": int(r.listings),
                "total_views": int(r.total_views),
                "total_saves": int(r.total_saves),
                "total_inquiries": int(r.total_inquiries),
                "avg_listed_price": round(float(r.avg_price), 0),
                "demand_score": round(
                    int(r.total_views) * 1.0 + int(r.total_saves) * 5.0 + int(r.total_inquiries) * 12.0,
                    1,
                ),
            }
            for r in cat_rows
        ]

        top_cities = [
            {"city": r.target_city, "listings": int(r.listings), "views": int(r.views)}
            for r in city_rows
        ]

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "trending_categories": categories,
            "top_performing_cities": top_cities,
        }


competitor_scanner = MarketplaceCompetitorScanner()
