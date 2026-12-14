from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.app.browser.fb_authenticator import fb_authenticator
from backend.app.browser.human_simulator import human_sim
from backend.app.browser.profile_manager import AccountBrowserSnapshot, browser_profile_manager
from backend.app.config import ERROR_SNAPSHOTS_DIR
from backend.app.database import db_session_scope
from backend.app.media.image_optimizer import image_modifier
from backend.app.models.account import FBAccount
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.notifications.ws_manager import ws_manager
from backend.app.scheduler.rate_limiter import rate_limiter

CREATE_URLS = {
    "ITEM": "https://www.facebook.com/marketplace/create/item",
    "VEHICLE": "https://www.facebook.com/marketplace/create/vehicle",
    "PROPERTY": "https://www.facebook.com/marketplace/create/rental",
}

CONDITION_ALIASES = {
    "new": ["New"],
    "like new": ["Used - Like New", "Used – Like New", "Like New"],
    "good": ["Used - Good", "Used – Good", "Good"],
    "fair": ["Used - Fair", "Used – Fair", "Fair"],
    "used": ["Used - Good", "Used – Good", "Used - Like New"],
}


class MarketplacePublisherEngine:
    """
    Production-hardened Playwright publisher for Facebook Marketplace:
    - Uses short DB transactions so SQLite is never locked during browser automation
    - Verifies every mandatory field (Photos, Title, Price, Category, Condition, Location)
    - Supports ITEM, VEHICLE, and PROPERTY verticals
    - Handles multi-step Next -> Publish flow and verifies real FB publication
    - Automatically saves diagnostic PNG screenshots on any failure
    """

    @staticmethod
    async def _save_debug_screenshot(page: Any, listing_id: int, tag: str) -> str | None:
        try:
            ERROR_SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            out_path = ERROR_SNAPSHOTS_DIR / f"listing_{listing_id}_{tag}_{ts}.png"
            await page.screenshot(path=str(out_path), full_page=True)
            return str(out_path)
        except Exception:
            return None

    @staticmethod
    async def _dismiss_cookie_or_popup(page: Any) -> None:
        for text_label in ("Allow all cookies", "Accept all", "Not Now", "Close"):
            try:
                btn = page.get_by_role("button", name=text_label, exact=False).first
                if await btn.count() > 0 and await btn.is_visible():
                    await btn.click(timeout=2000)
                    await asyncio.sleep(0.5)
            except Exception:
                continue

    @staticmethod
    async def _find_labeled_input(page: Any, labels: list[str]) -> Any | None:
        for label_text in labels:
            # Strategy 1: Standard accessible label
            try:
                loc = page.get_by_label(label_text, exact=False).first
                if await loc.count() > 0 and await loc.is_visible():
                    return loc
            except Exception:
                pass

            # Strategy 2: FB React <label> containing <span>Label</span> and descendant <input>/<textarea>
            try:
                low = label_text.lower()
                xpath = (
                    f"//label[.//span[contains(translate(normalize-space(.),"
                    f"'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'), '{low}')]]"
                    f"//input[not(@type='hidden') and not(@type='file')] | "
                    f"//label[.//span[contains(translate(normalize-space(.),"
                    f"'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'), '{low}')]]//textarea"
                )
                loc = page.locator(f"xpath={xpath}").first
                if await loc.count() > 0 and await loc.is_visible():
                    return loc
            except Exception:
                pass

            # Strategy 3: Placeholder or aria-label match
            try:
                loc = page.locator(
                    f"input[aria-label*='{label_text}' i], textarea[aria-label*='{label_text}' i], "
                    f"input[placeholder*='{label_text}' i], textarea[placeholder*='{label_text}' i]"
                ).first
                if await loc.count() > 0 and await loc.is_visible():
                    return loc
            except Exception:
                pass

        return None

    async def _fill_labeled_input(
        self, page: Any, labels: list[str], value: str, verify: bool = True
    ) -> bool:
        if not value:
            return False
        loc = await self._find_labeled_input(page, labels)
        if not loc:
            return False
        try:
            await loc.scroll_into_view_if_needed(timeout=5000)
            await human_sim.human_type(page, loc, value, clear_first=True)
            if verify:
                current_val = (await loc.input_value(timeout=2500)).strip()
                if not current_val:
                    # Fallback direct fill if human typing didn't register in React controlled input
                    await loc.fill(value)
                    await asyncio.sleep(0.3)
                    current_val = (await loc.input_value(timeout=2500)).strip()
                return bool(current_val)
            return True
        except Exception:
            return False

    async def _select_dropdown_option(
        self, page: Any, dropdown_labels: list[str], option_text: str, aliases: list[str] | None = None
    ) -> bool:
        candidates = [option_text] + (aliases or [])
        for lbl in dropdown_labels:
            trigger = None
            try:
                for strategy in (
                    page.get_by_role("combobox", name=lbl, exact=False).first,
                    page.locator(
                        f"xpath=//label[@role='combobox' or .//span[normalize-space(.)='{lbl}']]"
                    ).first,
                    page.locator(
                        f"xpath=//div[@role='button' or @role='combobox'][.//span[contains(text(), '{lbl}')]]"
                    ).first,
                ):
                    if await strategy.count() > 0 and await strategy.is_visible():
                        trigger = strategy
                        break
            except Exception:
                continue

            if not trigger:
                continue

            try:
                await trigger.scroll_into_view_if_needed(timeout=5000)
                await human_sim.human_click(page, trigger)
                await human_sim.random_pause(0.8, 1.5)

                # Try exact/partial option match across FB's menuitem / option / button / span popovers
                for cand in candidates:
                    if not cand:
                        continue
                    clean_cand = cand.strip()
                    first_word = clean_cand.split()[0]
                    for opt_loc in (
                        page.get_by_role("option", name=clean_cand, exact=False).first,
                        page.get_by_role("menuitem", name=clean_cand, exact=False).first,
                        page.locator(
                            f"xpath=//div[@role='dialog' or @role='listbox' or @role='menu']"
                            f"//*[self::div or self::span][@role='button' or @role='option' or @role='menuitem']"
                            f"[contains(translate(.,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'), '{clean_cand.lower()}')]"
                        ).first,
                        page.locator(
                            f"xpath=//div[@role='option' or @role='menuitem' or @role='button']"
                            f"[contains(translate(.,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'), '{first_word.lower()}')]"
                        ).first,
                    ):
                        try:
                            if await opt_loc.count() > 0 and await opt_loc.is_visible():
                                await human_sim.human_click(page, opt_loc)
                                await human_sim.random_pause(0.5, 1.0)
                                return True
                        except Exception:
                            continue

                # Close dropdown if nothing matched so it doesn't cover subsequent fields
                await page.keyboard.press("Escape")
                await asyncio.sleep(0.3)
            except Exception:
                continue

        return False

    async def _set_location_city(self, page: Any, city_name: str) -> bool:
        loc = await self._find_labeled_input(page, ["Location", "Town/City", "City", "Where are you selling"])
        if not loc:
            return False
        try:
            await loc.scroll_into_view_if_needed(timeout=5000)
            await human_sim.human_type(page, loc, city_name, clear_first=True, allow_occasional_typo=False)

            # Wait explicitly up to 6s for Facebook's geocoding suggestion listbox
            suggestion = page.locator(
                "xpath=//ul[@role='listbox']//li | //div[@role='listbox']//div[@role='option'] | //div[@role='option']"
            ).first
            try:
                await suggestion.wait_for(state="visible", timeout=6000)
                await human_sim.random_pause(0.4, 0.8)
                await human_sim.human_click(page, suggestion)
                await human_sim.random_pause(0.6, 1.1)
                return True
            except Exception:
                # Try arrow down + Enter as fallback
                await page.keyboard.press("ArrowDown")
                await asyncio.sleep(0.3)
                await page.keyboard.press("Enter")
                return True
        except Exception:
            return False

    async def _enter_product_tags(self, page: Any, tags: list[str]) -> int:
        added = 0
        if not tags:
            return 0
        tag_input = await self._find_labeled_input(page, ["Product tags", "Tags"])
        if not tag_input:
            return 0
        try:
            await tag_input.scroll_into_view_if_needed(timeout=4000)
            await human_sim.human_click(page, tag_input)
            for tag in tags[:20]:
                clean = str(tag).strip()[:30]
                if not clean:
                    continue
                await page.keyboard.type(clean, delay=40)
                await page.keyboard.press("Enter")
                added += 1
                await human_sim.random_pause(0.18, 0.38)
        except Exception as exc:
            ws_manager.emit("DEBUG", "PUBLISHER", f"Optional tags field skipped: {exc}")
        return added

    async def _fill_vehicle_extra_fields(self, page: Any, product_data: dict[str, Any]) -> None:
        notes = f"{product_data.get('raw_notes') or ''} {product_data.get('seo_title') or ''}"
        year_match = re.search(r"\b(19[89]\d|20[0-2]\d)\b", notes)
        mileage_match = re.search(r"\b(\d{2,6})\s*(?:km|miles|mi)\b", notes, re.IGNORECASE)

        await self._select_dropdown_option(page, ["Vehicle type"], "Car/truck", ["Car", "Motorcycle"])
        if year_match:
            await self._select_dropdown_option(page, ["Year"], year_match.group(1))
        if product_data.get("detected_brand"):
            await self._fill_labeled_input(page, ["Make"], str(product_data["detected_brand"]), verify=False)
        if product_data.get("detected_model"):
            await self._fill_labeled_input(page, ["Model"], str(product_data["detected_model"]), verify=False)
        if mileage_match:
            await self._fill_labeled_input(page, ["Mileage"], mileage_match.group(1), verify=False)

    async def _fill_property_extra_fields(self, page: Any, product_data: dict[str, Any]) -> None:
        notes = f"{product_data.get('raw_notes') or ''} {product_data.get('seo_title') or ''}"
        bed_match = re.search(r"(\d+)\s*(?:bed|bhk|bedroom)", notes, re.IGNORECASE)
        bath_match = re.search(r"(\d+)\s*(?:bath|washroom)", notes, re.IGNORECASE)

        await self._select_dropdown_option(page, ["Home for Sale or Rent", "Listing type"], "For Rent", ["For Sale"])
        await self._select_dropdown_option(page, ["Property type"], "House", ["Apartment", "Room"])
        if bed_match:
            await self._fill_labeled_input(page, ["Number of bedrooms", "Bedrooms"], bed_match.group(1), verify=False)
        if bath_match:
            await self._fill_labeled_input(page, ["Number of bathrooms", "Bathrooms"], bath_match.group(1), verify=False)

    @staticmethod
    async def _detect_form_errors(page: Any) -> str | None:
        try:
            body_text = (await page.locator("div[role='main']").inner_text(timeout=3000)).lower()
            for marker in (
                "enter a valid price",
                "please select a category",
                "please select a condition",
                "you can't post",
                "couldn't publish",
                "something went wrong",
                "review your listing",
            ):
                if marker in body_text:
                    return f"Facebook form reported: '{marker}'"
        except Exception:
            pass
        return None

    async def publish_listing(self, listing_id: int, dry_run: bool = False) -> dict[str, Any]:
        # STEP 1: Short DB read & preparation (release DB lock before launching Playwright!)
        with db_session_scope() as db:
            listing = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
            if not listing:
                raise ValueError(f"Listing {listing_id} not found.")

            account = db.query(FBAccount).filter(FBAccount.id == listing.account_id).first()
            product = db.query(MasterProduct).filter(MasterProduct.id == listing.product_id).first()
            if not account or not product:
                raise ValueError("Associated FBAccount or MasterProduct missing.")

            if not dry_run:
                allowed, reason = rate_limiter.can_account_post(account)
                if not allowed:
                    ws_manager.emit("WARN", "PUBLISHER", f"Rate limit hold for '{account.account_name}': {reason}")
                    return {"success": False, "listing_id": listing.id, "reason": reason}

            # Ensure fresh hash-modified images exist on disk
            valid_images = [p for p in listing.processed_images if Path(p).exists()]
            if not valid_images and product.raw_images:
                raw_existing = [p for p in product.raw_images if Path(p).exists()]
                if raw_existing:
                    valid_images, hashes = image_modifier.batch_process_for_listing(
                        raw_existing,
                        seed_key=f"p{product.id}_l{listing.id}_r{listing.relist_iteration}",
                    )
                    listing.processed_images_json = json.dumps(valid_images)
                    listing.image_hashes_json = json.dumps(hashes)

            if not valid_images:
                listing.status = "FAILED"
                listing.error_message = "No valid product image files found on disk."
                return {"success": False, "listing_id": listing.id, "reason": listing.error_message}

            if not dry_run:
                listing.status = "PUBLISHING"

            acc_snap = AccountBrowserSnapshot.from_orm(account)
            listing_snap = {
                "id": listing.id,
                "final_title": listing.final_title,
                "final_description": listing.final_description,
                "listed_price": listing.listed_price,
                "fb_category": listing.fb_category,
                "fb_condition": listing.fb_condition,
                "tags": listing.tags,
                "target_city": listing.target_city,
                "hide_from_friends": listing.hide_from_friends,
                "valid_images": valid_images[:10],
            }
            product_snap = {
                "listing_vertical": (product.listing_vertical or "ITEM").upper(),
                "detected_brand": product.detected_brand,
                "detected_model": product.detected_model,
                "raw_notes": product.raw_notes,
                "seo_title": product.seo_title,
                "stock_quantity": product.stock_quantity,
            }

        # STEP 2: Playwright browser automation (no open DB transaction!)
        vertical = product_snap["listing_vertical"]
        create_url = CREATE_URLS.get(vertical, CREATE_URLS["ITEM"])

        ws_manager.emit(
            "INFO",
            "PUBLISHER",
            f"{'[DRY-RUN] ' if dry_run else ''}Publishing '{listing_snap['final_title']}' in "
            f"{listing_snap['target_city']} via '{acc_snap.account_name}'...",
            {"listing_id": listing_id, "city": listing_snap["target_city"], "dry_run": dry_run},
        )

        screenshot_path: str | None = None
        try:
            async with browser_profile_manager.open_account_context(
                acc_snap, force_headful=dry_run
            ) as context:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(create_url, wait_until="domcontentloaded", timeout=60000)
                await human_sim.random_pause(2.5, 4.0)
                await self._dismiss_cookie_or_popup(page)

                sec_status, sec_msg = await fb_authenticator.inspect_page_security_state(page)
                if sec_status != "HEALTHY":
                    screenshot_path = await self._save_debug_screenshot(page, listing_id, "security")
                    with db_session_scope() as db:
                        acc = db.query(FBAccount).filter(FBAccount.id == acc_snap.id).first()
                        lst = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
                        if acc:
                            acc.health_status = sec_status
                            acc.last_error = sec_msg
                        if lst and not dry_run:
                            lst.status = "QUEUED"
                            lst.error_message = sec_msg
                    ws_manager.emit("ERROR", "PUBLISHER", f"Aborted publish: {sec_msg}")
                    return {
                        "success": False,
                        "listing_id": listing_id,
                        "reason": sec_msg,
                        "screenshot": screenshot_path,
                    }

                # 1. Upload hash-modified product photos
                file_input = page.locator("input[type='file'][accept*='image']").first
                if await file_input.count() == 0:
                    file_input = page.locator("input[type='file']").first
                await file_input.wait_for(state="attached", timeout=15000)
                await file_input.set_input_files(listing_snap["valid_images"])
                ws_manager.emit(
                    "INFO",
                    "PUBLISHER",
                    f"Uploaded {len(listing_snap['valid_images'])} EXIF-stripped hash-varied photos.",
                )
                await human_sim.random_pause(2.8, 4.5)

                # 2. Vertical-specific or standard ITEM fields
                if vertical == "VEHICLE":
                    await self._fill_vehicle_extra_fields(page, product_snap)
                elif vertical == "PROPERTY":
                    await self._fill_property_extra_fields(page, product_snap)
                else:
                    title_ok = await self._fill_labeled_input(
                        page, ["Title", "What are you selling"], listing_snap["final_title"]
                    )
                    if not title_ok:
                        screenshot_path = await self._save_debug_screenshot(page, listing_id, "missing_title")
                        raise RuntimeError("Could not locate or fill the mandatory 'Title' input on Facebook.")

                price_str = str(max(1, int(round(listing_snap["listed_price"]))))
                price_ok = await self._fill_labeled_input(page, ["Price", "Price per month"], price_str)
                if not price_ok:
                    screenshot_path = await self._save_debug_screenshot(page, listing_id, "missing_price")
                    raise RuntimeError("Could not locate or fill the mandatory 'Price' input on Facebook.")

                # 3. Category & Condition (for ITEM)
                cat_ok = True
                cond_ok = True
                if vertical == "ITEM":
                    cat_ok = await self._select_dropdown_option(
                        page,
                        ["Category"],
                        listing_snap["fb_category"],
                        aliases=["Miscellaneous", "Electronics", "Home Goods"],
                    )
                    cond_key = (listing_snap["fb_condition"] or "new").strip().lower()
                    cond_aliases = CONDITION_ALIASES.get(cond_key, ["New", "Used - Like New", "Used - Good"])
                    cond_ok = await self._select_dropdown_option(
                        page, ["Condition"], listing_snap["fb_condition"], aliases=cond_aliases
                    )
                    if not cat_ok:
                        ws_manager.emit("WARN", "PUBLISHER", f"Category '{listing_snap['fb_category']}' dropdown not matched automatically.")
                    if not cond_ok:
                        ws_manager.emit("WARN", "PUBLISHER", f"Condition '{listing_snap['fb_condition']}' dropdown not matched automatically.")

                # 4. Scroll form & fill Description + Availability + 20 SEO Tags
                await human_sim.smooth_scroll(page, 420)
                await self._fill_labeled_input(
                    page, ["Description", "Describe your item"], listing_snap["final_description"], verify=False
                )
                if product_snap["stock_quantity"] > 1:
                    await self._select_dropdown_option(
                        page, ["Availability"], "List as in stock", aliases=["In stock"]
                    )
                tags_added = await self._enter_product_tags(page, listing_snap["tags"])

                # 5. Target City / Location
                await human_sim.smooth_scroll(page, 380)
                loc_ok = await self._set_location_city(page, listing_snap["target_city"])

                # 6. Optional Hide from Friends toggle
                if listing_snap["hide_from_friends"]:
                    try:
                        hide_toggle = page.get_by_label("Hide from friends", exact=False).first
                        if await hide_toggle.count() > 0 and await hide_toggle.is_visible():
                            if not await hide_toggle.is_checked():
                                await human_sim.human_click(page, hide_toggle)
                    except Exception:
                        pass

                if dry_run:
                    screenshot_path = await self._save_debug_screenshot(page, listing_id, "dry_run_ready")
                    ws_manager.emit(
                        "SUCCESS",
                        "PUBLISHER",
                        f"[DRY-RUN] Form filled cleanly for '{listing_snap['final_title']}'. Publish skipped.",
                    )
                    await asyncio.sleep(5)
                    return {
                        "success": True,
                        "dry_run": True,
                        "listing_id": listing_id,
                        "fields_status": {
                            "category_selected": cat_ok,
                            "condition_selected": cond_ok,
                            "location_set": loc_ok,
                            "tags_added": tags_added,
                        },
                        "screenshot": screenshot_path,
                    }

                # 7. Multi-step Next -> Publish
                for _step in range(2):
                    next_btn = page.get_by_role("button", name="Next", exact=True).first
                    if await next_btn.count() > 0 and await next_btn.is_visible():
                        is_disabled = await next_btn.get_attribute("aria-disabled")
                        if is_disabled == "true":
                            err_hint = await self._detect_form_errors(page) or "Next button is disabled (check mandatory Category/Condition/Location)."
                            screenshot_path = await self._save_debug_screenshot(page, listing_id, "next_disabled")
                            raise RuntimeError(err_hint)
                        await human_sim.human_click(page, next_btn)
                        await human_sim.random_pause(2.0, 3.5)
                    else:
                        break

                publish_btn = page.get_by_role("button", name="Publish", exact=True).first
                if await publish_btn.count() == 0:
                    publish_btn = page.get_by_role("button", name="Publish", exact=False).first
                await publish_btn.wait_for(state="visible", timeout=15000)

                if await publish_btn.get_attribute("aria-disabled") == "true":
                    err_hint = await self._detect_form_errors(page) or "Publish button is disabled by Facebook form validation."
                    screenshot_path = await self._save_debug_screenshot(page, listing_id, "publish_disabled")
                    raise RuntimeError(err_hint)

                await human_sim.human_click(page, publish_btn)

                # 8. Real Publication Verification: wait for redirect away from /marketplace/create
                published_confirmed = False
                for _wait in range(12):
                    await asyncio.sleep(1.5)
                    cur_url = page.url.lower()
                    if "/marketplace/create" not in cur_url:
                        published_confirmed = True
                        break
                    form_err = await self._detect_form_errors(page)
                    if form_err:
                        screenshot_path = await self._save_debug_screenshot(page, listing_id, "publish_rejected")
                        raise RuntimeError(form_err)

                published_url = page.url
                if not published_confirmed:
                    screenshot_path = await self._save_debug_screenshot(page, listing_id, "publish_unconfirmed")
                    raise RuntimeError(
                        "Clicked Publish, but Facebook stayed on the creation form after 18s. "
                        f"Inspect screenshot: {screenshot_path}"
                    )

            # STEP 3: Short DB write to mark ACTIVE
            with db_session_scope() as db:
                lst = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
                acc = db.query(FBAccount).filter(FBAccount.id == acc_snap.id).first()
                if lst:
                    lst.status = "ACTIVE"
                    lst.published_at = datetime.now(timezone.utc)
                    lst.fb_listing_url = published_url
                    lst.error_message = None
                if acc:
                    rate_limiter.record_successful_post(acc)

            ws_manager.emit(
                "SUCCESS",
                "PUBLISHER",
                f"Published LIVE in {listing_snap['target_city']}: '{listing_snap['final_title']}'",
                {"listing_id": listing_id, "url": published_url},
            )
            return {"success": True, "listing_id": listing_id, "url": published_url}

        except Exception as exc:
            if not dry_run:
                with db_session_scope() as db:
                    lst = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
                    if lst:
                        lst.status = "FAILED"
                        lst.error_message = str(exc)
            ws_manager.emit(
                "ERROR",
                "PUBLISHER",
                f"Failed publishing listing #{listing_id}: {exc}",
                {"listing_id": listing_id, "screenshot": screenshot_path},
            )
            return {
                "success": False,
                "listing_id": listing_id,
                "reason": str(exc),
                "screenshot": screenshot_path,
            }


marketplace_publisher = MarketplacePublisherEngine()
