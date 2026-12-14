from __future__ import annotations

import base64
import hashlib
import hmac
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


class ShopifyStoreImporter:
    """
    Syncs active catalog products & inventory from a Shopify store (Admin REST API)
    and automatically marks Marketplace listings Sold when Shopify stock drops to 0.
    """

    @staticmethod
    def verify_webhook_hmac(raw_body: bytes, hmac_header: str | None) -> bool:
        if not settings.SHOPIFY_WEBHOOK_SECRET:
            return True
        if not hmac_header:
            return False
        digest = hmac.new(
            settings.SHOPIFY_WEBHOOK_SECRET.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).digest()
        computed = base64.b64encode(digest).decode("utf-8")
        return hmac.compare_digest(computed, hmac_header)

    def sync_products(
        self,
        db: Session,
        store_domain: str | None = None,
        access_token: str | None = None,
        target_cities: list[str] | None = None,
        language_choice: str = "ROMAN_URDU",
        limit: int = 25,
    ) -> dict[str, Any]:
        domain = (store_domain or settings.SHOPIFY_STORE_DOMAIN).strip().replace("https://", "").rstrip("/")
        token = (access_token or settings.SHOPIFY_ADMIN_ACCESS_TOKEN).strip()
        if not domain or not token:
            raise ValueError("Shopify store domain and Admin API access token are required.")

        url = f"https://{domain}/admin/api/2024-10/products.json?status=active&limit={min(limit, 100)}"
        headers = {
            "X-Shopify-Access-Token": token,
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }

        with httpx.Client(timeout=35.0, headers=headers) as client:
            resp = client.get(url)
            resp.raise_for_status()
            products_data = resp.json().get("products", [])

        imported = 0
        updated_stock = 0

        for sp in products_data:
            ext_id = str(sp.get("id"))
            title = str(sp.get("title") or "Shopify Product")
            body_html = str(sp.get("body_html") or "")
            plain_notes = re.sub(r"<[^>]+>", " ", body_html)
            variants = sp.get("variants") or [{}]
            first_var = variants[0]
            price = float(first_var.get("price") or 0.0)
            sku = str(first_var.get("sku") or f"SHP-{ext_id}")
            total_stock = sum(int(v.get("inventory_quantity") or 0) for v in variants)

            existing = (
                db.query(MasterProduct)
                .filter(
                    MasterProduct.source_type == "SHOPIFY",
                    MasterProduct.external_source_id == ext_id,
                )
                .first()
            )
            if existing:
                existing.stock_quantity = max(0, total_stock)
                existing.is_in_stock = total_stock > 0
                updated_stock += 1
                continue

            img_urls = ",".join(img.get("src", "") for img in (sp.get("images") or [])[:5] if img.get("src"))
            local_imgs = csv_excel_importer._download_or_resolve_images(img_urls, sku)

            listing_workflow.execute_and_persist(
                db=db,
                raw_images=local_imgs,
                base_price=price,
                title_hint=title,
                raw_notes=plain_notes[:900],
                sku=sku,
                stock_quantity=max(1, total_stock) if total_stock >= 0 else 5,
                source_type="SHOPIFY",
                external_source_id=ext_id,
                target_cities=target_cities or ["Lahore, Pakistan", "Karachi, Pakistan"],
                language_choice=language_choice,
            )
            imported += 1

        db.commit()
        ws_manager.emit(
            "SUCCESS",
            "SHOPIFY_SYNC",
            f"Shopify sync complete: {imported} new products imported, {updated_stock} inventory records updated.",
        )
        return {"imported": imported, "updated_stock": updated_stock}

    async def handle_product_webhook(self, db: Session, payload: dict[str, Any]) -> dict[str, Any]:
        ext_id = str(payload.get("id") or "")
        if not ext_id:
            return {"handled": False, "reason": "Missing Shopify product id"}

        product = (
            db.query(MasterProduct)
            .filter(
                MasterProduct.source_type == "SHOPIFY",
                MasterProduct.external_source_id == ext_id,
            )
            .first()
        )
        if not product:
            return {"handled": False, "reason": "Product not tracked in agent"}

        variants = payload.get("variants") or []
        total_qty = sum(int(v.get("inventory_quantity") or 0) for v in variants)
        product.stock_quantity = max(0, total_qty)
        product.is_in_stock = total_qty > 0
        db.commit()

        if total_qty <= 0:
            res = await marketplace_manager.mark_sold_or_delete_for_product(
                product_id=product.id, action="MARK_SOLD"
            )
            return {"handled": True, "out_of_stock_sync": res}

        return {"handled": True, "stock_quantity": total_qty}


shopify_importer = ShopifyStoreImporter()
