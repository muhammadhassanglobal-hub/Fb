from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from backend.app.ai.workflow_graph import listing_workflow
from backend.app.config import RAW_UPLOADS_DIR
from backend.app.notifications.ws_manager import ws_manager

USER_AGENT = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


class CSVExcelBulkImporter:
    """
    Imports bulk products from CSV or Excel (.xlsx) files, downloads remote product
    image URLs safely, and queues staggered multi-city listings.
    """

    @staticmethod
    def _download_or_resolve_images(raw_field: str, sku_hint: str) -> list[str]:
        saved_paths: list[str] = []
        entries = [
            seg.strip()
            for seg in str(raw_field or "").replace("|", ",").replace(";", ",").split(",")
            if seg.strip() and seg.strip().lower() != "nan"
        ]

        for idx, item in enumerate(entries[:6]):
            if item.startswith(("http://", "https://")):
                try:
                    with httpx.Client(
                        timeout=25.0,
                        follow_redirects=True,
                        headers={"User-Agent": USER_AGENT},
                    ) as client:
                        resp = client.get(item)
                        resp.raise_for_status()
                        dest = RAW_UPLOADS_DIR / f"{sku_hint}_{idx}_{uuid.uuid4().hex[:6]}.jpg"
                        with Image.open(io.BytesIO(resp.content)) as im:
                            im.convert("RGB").save(dest, format="JPEG", quality=93)
                        saved_paths.append(str(dest))
                except Exception as exc:
                    ws_manager.emit("WARN", "BULK_IMPORT", f"Image URL download failed ({item}): {exc}")
            else:
                local_p = Path(item)
                if local_p.exists():
                    saved_paths.append(str(local_p.resolve()))

        # If row had no reachable photo, create a clean branded placeholder card so draft preview does not crash
        if not saved_paths:
            fallback_path = RAW_UPLOADS_DIR / f"{sku_hint}_card_{uuid.uuid4().hex[:6]}.jpg"
            card = Image.new("RGB", (1080, 1080), color=(26, 32, 44))
            draw = ImageDraw.Draw(card)
            draw.rectangle([(60, 60), (1020, 1020)], outline=(56, 189, 248), width=6)
            draw.text((110, 480), f"Product SKU: {sku_hint}", fill=(241, 245, 249))
            card.save(fallback_path, format="JPEG", quality=92)
            saved_paths.append(str(fallback_path))

        return saved_paths

    @staticmethod
    def _pick_col(row: dict[str, Any], aliases: list[str], default: Any = "") -> Any:
        lower_map = {str(k).strip().lower(): v for k, v in row.items()}
        for alias in aliases:
            if alias in lower_map and pd.notna(lower_map[alias]):
                return lower_map[alias]
        return default

    def import_file(
        self,
        db: Session,
        file_bytes: bytes,
        filename: str,
        default_cities: list[str] | None = None,
        language_choice: str = "ROMAN_URDU",
        account_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        lower_name = filename.lower()
        if lower_name.endswith((".xlsx", ".xls")):
            df = pd.read_excel(io.BytesIO(file_bytes))
        else:
            df = pd.read_csv(io.BytesIO(file_bytes))

        records = df.to_dict(orient="records")
        imported_products = 0
        queued_listings = 0
        errors: list[str] = []

        for idx, row in enumerate(records, start=1):
            try:
                title = str(self._pick_col(row, ["title", "name", "product_name", "item"], "")).strip()
                price_raw = self._pick_col(row, ["price", "base_price", "sale_price", "rate"], 0)
                price = float(str(price_raw).replace(",", "").strip() or 0)
                if not title and price <= 0:
                    continue

                min_p_raw = self._pick_col(row, ["min_price", "floor_price", "min_negotiation_price"], 0)
                min_price = float(str(min_p_raw).replace(",", "").strip() or 0) or round(price * 0.88, 0)
                sku = str(
                    self._pick_col(row, ["sku", "id", "code"], f"BULK-{idx:03d}-{uuid.uuid4().hex[:5].upper()}")
                ).strip()
                notes = str(self._pick_col(row, ["description", "notes", "details", "features"], "")).strip()
                stock = int(float(self._pick_col(row, ["stock", "quantity", "inventory"], 10) or 10))
                currency = str(self._pick_col(row, ["currency"], "PKR")).strip() or "PKR"
                cities_str = str(self._pick_col(row, ["cities", "city", "locations"], "")).strip()

                if cities_str and cities_str.lower() != "nan":
                    cities = [c.strip() for c in cities_str.replace("|", ";").split(";") if c.strip()]
                else:
                    cities = default_cities or ["Lahore, Pakistan"]

                img_field = str(self._pick_col(row, ["images", "image_urls", "image", "photo_url"], ""))
                img_paths = self._download_or_resolve_images(img_field, sku)

                _prod, listings, _mode = listing_workflow.execute_and_persist(
                    db=db,
                    raw_images=img_paths,
                    base_price=price,
                    min_negotiation_price=min_price,
                    title_hint=title,
                    raw_notes=notes,
                    sku=sku,
                    currency=currency,
                    stock_quantity=stock,
                    source_type="CSV",
                    target_cities=cities,
                    language_choice=language_choice,
                    account_ids=account_ids,
                )
                imported_products += 1
                queued_listings += len(listings)
            except Exception as exc:
                errors.append(f"Row {idx}: {exc}")

        db.commit()
        ws_manager.emit(
            "SUCCESS",
            "BULK_IMPORT",
            f"Imported {imported_products} products ({queued_listings} city listings) from '{filename}'.",
        )
        return {
            "filename": filename,
            "imported_products": imported_products,
            "created_listings": queued_listings,
            "errors": errors,
        }


csv_excel_importer = CSVExcelBulkImporter()
