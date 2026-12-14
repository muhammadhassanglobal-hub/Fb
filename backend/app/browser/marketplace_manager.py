from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.app.ai.rewrite_engine import rewrite_engine
from backend.app.browser.fb_authenticator import fb_authenticator
from backend.app.browser.human_simulator import human_sim
from backend.app.browser.marketplace_publisher import marketplace_publisher
from backend.app.browser.profile_manager import browser_profile_manager
from backend.app.database import db_session_scope
from backend.app.media.image_optimizer import image_modifier
from backend.app.models.account import FBAccount
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.notifications.ws_manager import ws_manager

VIEWS_PATTERN = re.compile(r"(\d[\d,]*)\s*(?:views|clicks|listing views)", re.IGNORECASE)
SAVES_PATTERN = re.compile(r"(\d[\d,]*)\s*(?:saves|saved)", re.IGNORECASE)


class MarketplaceLifecycleManager:
    """
    Manages post-publication listing lifecycle:
    1. 08:00 AM Metrics Sync: Extracts views & saves from /marketplace/you/selling
    2. 09:00 AM Auto-Renew / Delete & Relist: Boosts 7+ day or low-view listings
    3. Out-of-Stock / Sold Sync: Marks listings Sold or Deletes when stock hits 0
    """

    async def sync_account_listing_metrics(self, account_id: int) -> dict[str, Any]:
        updated_count = 0
        with db_session_scope() as db:
            account = db.query(FBAccount).filter(FBAccount.id == account_id).first()
            if not account or not account.is_active:
                return {"account_id": account_id, "updated": 0, "reason": "Inactive account"}

            active_listings = (
                db.query(MarketplaceListing)
                .filter(
                    MarketplaceListing.account_id == account.id,
                    MarketplaceListing.status == "ACTIVE",
                )
                .all()
            )
            if not active_listings:
                return {"account_id": account_id, "updated": 0}

            ws_manager.emit(
                "INFO",
                "LISTING_MANAGER",
                f"Syncing views & saves for {len(active_listings)} active listings on '{account.account_name}'...",
            )

            try:
                async with browser_profile_manager.open_account_context(account) as context:
                    page = context.pages[0] if context.pages else await context.new_page()
                    await page.goto(
                        "https://www.facebook.com/marketplace/you/selling",
                        wait_until="domcontentloaded",
                        timeout=60000,
                    )
                    await human_sim.random_pause(2.5, 4.0)

                    sec_status, sec_msg = await fb_authenticator.inspect_page_security_state(page)
                    if sec_status != "HEALTHY":
                        account.health_status = sec_status
                        account.last_error = sec_msg
                        return {"account_id": account_id, "updated": 0, "reason": sec_msg}

                    await human_sim.smooth_scroll(page, 900)
                    cards_text = await page.locator("div[role='main']").inner_text(timeout=10000)

                    for item in active_listings:
                        short_title = item.final_title[:28]
                        idx = cards_text.find(short_title)
                        if idx != -1:
                            window = cards_text[idx : idx + 350]
                            v_match = VIEWS_PATTERN.search(window)
                            s_match = SAVES_PATTERN.search(window)
                            if v_match:
                                item.views_count = int(v_match.group(1).replace(",", ""))
                            if s_match:
                                item.saves_count = int(s_match.group(1).replace(",", ""))
                        item.last_metrics_sync_at = datetime.now(timezone.utc)
                        updated_count += 1

                    account.total_active_listings = len(active_listings)
            except Exception as exc:
                ws_manager.emit("ERROR", "LISTING_MANAGER", f"Metrics sync error: {exc}")
                return {"account_id": account_id, "updated": updated_count, "error": str(exc)}

        ws_manager.emit("SUCCESS", "LISTING_MANAGER", f"Updated metrics for {updated_count} listings.")
        return {"account_id": account_id, "updated": updated_count}

    async def renew_or_relist_stale_listing(
        self, listing_id: int, max_native_renews: int = 4
    ) -> dict[str, Any]:
        should_publish_relist_id: int | None = None

        with db_session_scope() as db:
            listing = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
            if not listing:
                return {"success": False, "reason": "Listing not found"}

            account = db.query(FBAccount).filter(FBAccount.id == listing.account_id).first()
            product = db.query(MasterProduct).filter(MasterProduct.id == listing.product_id).first()
            if not account or not product:
                return {"success": False, "reason": "Account or Product missing"}

            # Case A: Native Facebook Renew available (< max_native_renews)
            if listing.renew_count < max_native_renews:
                try:
                    async with browser_profile_manager.open_account_context(account) as context:
                        page = context.pages[0] if context.pages else await context.new_page()
                        await page.goto(
                            "https://www.facebook.com/marketplace/you/selling",
                            wait_until="domcontentloaded",
                            timeout=60000,
                        )
                        await human_sim.random_pause(2.5, 3.8)
                        sec_status, sec_msg = await fb_authenticator.inspect_page_security_state(page)
                        if sec_status != "HEALTHY":
                            account.health_status = sec_status
                            return {"success": False, "reason": sec_msg}

                        card_more = page.locator(
                            f"xpath=//div[contains(., \"{listing.final_title[:24]}\")]"
                            f"//div[@aria-label='More' or @role='button'][contains(@aria-label,'More')]"
                        ).first
                        if await card_more.count() > 0:
                            await human_sim.human_click(page, card_more)
                            renew_opt = page.get_by_role("menuitem", name="Renew listing", exact=False).first
                            if await renew_opt.count() > 0 and await renew_opt.is_visible():
                                await human_sim.human_click(page, renew_opt)
                                listing.renew_count += 1
                                listing.last_renewed_at = datetime.now(timezone.utc)
                                ws_manager.emit(
                                    "SUCCESS",
                                    "LISTING_MANAGER",
                                    f"Native Renew #{listing.renew_count} completed for '{listing.final_title}'.",
                                )
                                return {"success": True, "action": "NATIVE_RENEW", "listing_id": listing.id}
                except Exception as exc:
                    ws_manager.emit("WARN", "LISTING_MANAGER", f"Native renew unavailable, switching to Delete & Relist: {exc}")

            # Case B: Delete & Fresh Relist with Modified Image Hashes + Rewritten Copy
            await self._delete_remote_listing_if_present(account, listing.final_title)
            listing.status = "DELETED"

            next_iter = listing.relist_iteration + 1
            new_title, new_desc = rewrite_engine.rewrite_for_city_or_relist(
                base_title=product.seo_title or listing.final_title,
                base_description=listing.final_description,
                target_city=listing.target_city,
                language_choice=listing.language_choice,
                iteration=next_iter,
            )

            new_images: list[str] = []
            new_hashes: list[dict[str, Any]] = []
            if product.raw_images:
                new_images, new_hashes = image_modifier.batch_process_for_listing(
                    product.raw_images,
                    seed_key=f"relist_p{product.id}_{listing.target_city}_v{next_iter}",
                )

            relisted = MarketplaceListing(
                product_id=product.id,
                account_id=account.id,
                target_city=listing.target_city,
                radius_km=listing.radius_km,
                language_choice=listing.language_choice,
                final_title=new_title,
                final_description=new_desc,
                tags_json=listing.tags_json,
                listed_price=product.recommended_price or listing.listed_price,
                fb_category=listing.fb_category,
                fb_condition=listing.fb_condition,
                hide_from_friends=listing.hide_from_friends,
                processed_images_json=json.dumps(new_images),
                image_hashes_json=json.dumps(new_hashes),
                status="QUEUED",
                relist_iteration=next_iter,
                scheduled_for=datetime.now(timezone.utc) + timedelta(minutes=3),
            )
            db.add(relisted)
            db.flush()
            should_publish_relist_id = relisted.id

        if should_publish_relist_id:
            ws_manager.emit(
                "INFO",
                "LISTING_MANAGER",
                f"Queued fresh hash-modified Relist #{should_publish_relist_id}.",
            )
            return {"success": True, "action": "DELETE_AND_RELIST_QUEUED", "new_listing_id": should_publish_relist_id}

        return {"success": False, "reason": "Relist creation skipped"}

    async def mark_sold_or_delete_for_product(
        self, product_id: int, action: str = "MARK_SOLD"
    ) -> dict[str, Any]:
        """Automatically marks active FB listings as Sold or Deletes them when product stock reaches 0."""
        affected = 0
        with db_session_scope() as db:
            product = db.query(MasterProduct).filter(MasterProduct.id == product_id).first()
            if not product:
                return {"affected": 0, "reason": "Product not found"}

            product.stock_quantity = 0
            product.is_in_stock = False

            listings = (
                db.query(MarketplaceListing)
                .filter(
                    MarketplaceListing.product_id == product_id,
                    MarketplaceListing.status.in_(["ACTIVE", "QUEUED", "APPROVED", "PENDING_APPROVAL"]),
                )
                .all()
            )

            for item in listings:
                if item.status == "ACTIVE":
                    account = db.query(FBAccount).filter(FBAccount.id == item.account_id).first()
                    if account:
                        if action == "DELETE":
                            await self._delete_remote_listing_if_present(account, item.final_title)
                        else:
                            await self._mark_remote_listing_sold(account, item.final_title)
                item.status = "DELETED" if action == "DELETE" else "SOLD"
                affected += 1

        ws_manager.emit(
            "SUCCESS",
            "INVENTORY_SYNC",
            f"Inventory sync applied '{action}' across {affected} listings for Product #{product_id}.",
        )
        return {"product_id": product_id, "action": action, "affected": affected}

    @staticmethod
    async def _mark_remote_listing_sold(account: FBAccount, title: str) -> None:
        try:
            async with browser_profile_manager.open_account_context(account) as context:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(
                    "https://www.facebook.com/marketplace/you/selling",
                    wait_until="domcontentloaded",
                    timeout=50000,
                )
                await human_sim.random_pause(2.0, 3.2)
                sold_btn = page.locator(
                    f"xpath=//div[contains(., \"{title[:24]}\")]//span[contains(text(),'Mark as sold')]"
                ).first
                if await sold_btn.count() > 0:
                    await human_sim.human_click(page, sold_btn)
                    await human_sim.random_pause(1.5, 2.5)
        except Exception as exc:
            ws_manager.emit("WARN", "INVENTORY_SYNC", f"Remote Mark-as-Sold warning: {exc}")

    @staticmethod
    async def _delete_remote_listing_if_present(account: FBAccount, title: str) -> None:
        try:
            async with browser_profile_manager.open_account_context(account) as context:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(
                    "https://www.facebook.com/marketplace/you/selling",
                    wait_until="domcontentloaded",
                    timeout=50000,
                )
                await human_sim.random_pause(2.0, 3.2)
                more_btn = page.locator(
                    f"xpath=//div[contains(., \"{title[:24]}\")]//div[contains(@aria-label,'More')]"
                ).first
                if await more_btn.count() > 0:
                    await human_sim.human_click(page, more_btn)
                    del_item = page.get_by_role("menuitem", name="Delete listing", exact=False).first
                    if await del_item.count() > 0:
                        await human_sim.human_click(page, del_item)
                        confirm_btn = page.get_by_role("button", name="Delete").first
                        if await confirm_btn.count() > 0:
                            await human_sim.human_click(page, confirm_btn)
                            await human_sim.random_pause(1.5, 2.5)
        except Exception as exc:
            ws_manager.emit("WARN", "LISTING_MANAGER", f"Remote delete skipped: {exc}")


marketplace_manager = MarketplaceLifecycleManager()
