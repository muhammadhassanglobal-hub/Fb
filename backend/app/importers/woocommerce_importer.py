from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.app.ai.workflow_graph import listing_workflow
from backend.app.browser.marketplace_manager import marketplace_manager
from backend.app.config import settings
from backend.app.importers.csv_excel_importer import USER_AGENT, csv_excel_importer
from backend.app.models.product import MasterProduct
from backend.app.notifications.ws_manager import ws_manager


class WooCommerceStoreImporter:
    """
    Imports products from a WooCommerce store via REST API v3 and syncs stock status
    changes directly to active Facebook Marketplace listings.
    """

    def sync_products(
        self,
        db: Session,
        site_url: str | None = None,
        consumer_key: str | None = None,
        consumer_secret: str | None = None,
        target_cities: list[str] | None = None,
        language_choice: str = "ROMAN_URDU",
        per_page: int = 25,
    ) -> dict[str, Any]:
        base = (site_url or settings.WOOCOMMERCE_SITE_URL).strip().rstrip("/")
        ck = (consumer_key or settings.WOOCOMMERCE_CONSUMER_KEY).strip()
        cs = (consumer_secret or settings.WOOCOMMERCE_CONSUMER_SECRET).strip()
        if not base or not ck or not cs:
            raise ValueError("WooCommerce site URL, consumer key, and consumer secret are required.")

        endpoint = f"{base}/wp-json/wc/v3/products?status=publish&per_page={min(per_page, 100)}"
        with httpx.Client(
            timeout=35.0,
            auth=(ck, cs),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        ) as client:
            resp = client.get(endpoint)
            resp.raise_for_status()
            items = resp.json()

        imported = 0
        updated = 0

        for wp in items:
            ext_id = str(wp.get("id"))
            title = str(wp.get("name") or "WooCommerce Item")
            price = float(wp.get("price") or wp.get("regular_price") or 0.0)
            sku = str(wp.get("sku") or f"WOO-{ext_id}")
            stock_status = str(wp.get("stock_status") or "instock")
            stock_qty = int(wp.get("stock_quantity") or (10 if stock_status == "instock" else 0))
            desc_plain = re.sub(r"<[^>]+>", " ", str(wp.get("short_description") or wp.get("description") or ""))

            existing = (
                db.query(MasterProduct)
                .filter(
                    MasterProduct.source_type == "WOOCOMMERCE",
                    MasterProduct.external_source_id == ext_id,
                )
                .first()
            )
            if existing:
                existing.stock_quantity = stock_qty
                existing.is_in_stock = stock_status == "instock" and stock_qty > 0
                updated += 1
                continue

            img_urls = ",".join(im.get("src", "") for im in (wp.get("images") or [])[:5] if im.get("src"))
            local_imgs = csv_excel_importer._download_or_resolve_images(img_urls, sku)

            listing_workflow.execute_and_persist(
                db=db,
                raw_images=local_imgs,
                base_price=price,
                title_hint=title,
                raw_notes=desc_plain[:900],
                sku=sku,
                stock_quantity=stock_qty,
                source_type="WOOCOMMERCE",
                external_source_id=ext_id,
                target_cities=target_cities or ["Lahore, Pakistan"],
                language_choice=language_choice,
            )
            imported += 1

        db.commit()
        ws_manager.emit(
            "SUCCESS",
            "WOOCOMMERCE_SYNC",
            f"WooCommerce sync complete: {imported} imported, {updated} stock records refreshed.",
        )
        return {"imported": imported, "updated_stock": updated}

    async def handle_stock_webhook(self, db: Session, payload: dict[str, Any]) -> dict[str, Any]:
        ext_id = str(payload.get("id") or "")
        product = (
            db.query(MasterProduct)
            .filter(
                MasterProduct.source_type == "WOOCOMMERCE",
                MasterProduct.external_source_id == ext_id,
            )
            .first()
        )
        if not product:
            return {"handled": False, "reason": "Product not tracked"}

        stock_status = str(payload.get("stock_status") or "instock")
        qty = int(payload.get("stock_quantity") or (5 if stock_status == "instock" else 0))
        product.stock_quantity = max(0, qty)
        product.is_in_stock = stock_status == "instock" and qty > 0
        db.commit()

        if not product.is_in_stock:
            sync_res = await marketplace_manager.mark_sold_or_delete_for_product(
                product_id=product.id, action="MARK_SOLD"
            )
            return {"handled": True, "out_of_stock_sync": sync_res}

        return {"handled": True, "stock_quantity": qty}


woocommerce_importer = WooCommerceStoreImporter()
