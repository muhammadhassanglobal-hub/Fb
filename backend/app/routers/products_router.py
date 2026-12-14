from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from backend.app.ai.workflow_graph import listing_workflow
from backend.app.browser.marketplace_manager import marketplace_manager
from backend.app.config import RAW_UPLOADS_DIR
from backend.app.database import get_db
from backend.app.importers.csv_excel_importer import csv_excel_importer
from backend.app.importers.shopify_importer import shopify_importer
from backend.app.importers.woocommerce_importer import woocommerce_importer
from backend.app.models.product import MasterProduct
from backend.app.schemas.product_schema import ProductCreateResponse

router = APIRouter(prefix="/api/products", tags=["Products & Bulk Importers"])


@router.get("")
def list_products(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    items = db.query(MasterProduct).order_by(MasterProduct.created_at.desc()).all()
    return [item.to_summary_dict() for item in items]


@router.post("/upload", response_model=ProductCreateResponse)
async def upload_product_and_generate_ai_listing(
    images: list[UploadFile] = File(..., description="1 to 10 product photos"),
    base_price: float = Form(..., gt=0),
    min_negotiation_price: float | None = Form(default=None),
    title_hint: str = Form(default=""),
    raw_notes: str = Form(default=""),
    target_cities: str = Form(default="Lahore, Pakistan"),
    radius_km: int = Form(default=40),
    language_choice: str = Form(default="ROMAN_URDU"),
    cod_available: bool = Form(default=True),
    delivery_details: str = Form(default="Cash on Delivery (COD) nationwide & local delivery"),
    warranty_details: str = Form(default="7-Day Checking Warranty"),
    stock_quantity: int = Form(default=10),
    account_ids_csv: str = Form(default=""),
    db: Session = Depends(get_db),
) -> ProductCreateResponse:
    saved_paths: list[str] = []
    batch_tag = uuid.uuid4().hex[:8]

    for idx, upload in enumerate(images[:10]):
        ext = ".jpg"
        if upload.filename and "." in upload.filename:
            ext = "." + upload.filename.rsplit(".", 1)[-1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                ext = ".jpg"
        dest = RAW_UPLOADS_DIR / f"prod_{batch_tag}_{idx}{ext}"
        content = await upload.read()
        if not content:
            continue
        dest.write_bytes(content)
        saved_paths.append(str(dest))

    if not saved_paths:
        raise HTTPException(status_code=400, detail="At least one valid image file is required.")

    cities_list = [c.strip() for c in target_cities.replace("|", ";").split(";") if c.strip()]
    if len(cities_list) == 1 and "," in cities_list[0] and "pakistan" not in cities_list[0].lower():
        cities_list = [c.strip() for c in cities_list[0].split(",") if c.strip()]

    acc_ids = [int(x.strip()) for x in account_ids_csv.split(",") if x.strip().isdigit()]

    product, listings, mode_applied = listing_workflow.execute_and_persist(
        db=db,
        raw_images=saved_paths,
        base_price=base_price,
        min_negotiation_price=min_negotiation_price,
        title_hint=title_hint,
        raw_notes=raw_notes,
        stock_quantity=stock_quantity,
        cod_available=cod_available,
        delivery_details=delivery_details,
        warranty_details=warranty_details,
        target_cities=cities_list or ["Lahore, Pakistan"],
        radius_km=radius_km,
        language_choice=language_choice.upper(),
        account_ids=acc_ids,
    )
    db.commit()
    db.refresh(product)

    return ProductCreateResponse(
        product_id=product.id,
        sku=product.sku,
        seo_title=product.seo_title or "",
        detected_brand=product.detected_brand,
        detected_model=product.detected_model,
        detected_color=product.detected_color,
        detected_condition=product.detected_condition,
        detected_category=product.detected_category,
        listing_vertical=product.listing_vertical,
        key_features=product.key_features,
        description_roman_urdu=product.description_roman_urdu or "",
        description_english=product.description_english or "",
        description_urdu=product.description_urdu or "",
        tags=product.tags,
        base_price=product.base_price,
        min_negotiation_price=product.min_negotiation_price,
        recommended_price=product.recommended_price,
        queued_listings_count=len(listings),
        mode_applied=mode_applied,
    )


@router.post("/import/csv")
async def bulk_import_csv_or_excel(
    file: UploadFile = File(...),
    default_cities: str = Form(default="Lahore, Pakistan;Karachi, Pakistan"),
    language_choice: str = Form(default="ROMAN_URDU"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded CSV/Excel file is empty.")
    cities = [c.strip() for c in default_cities.replace("|", ";").split(";") if c.strip()]
    return csv_excel_importer.import_file(
        db=db,
        file_bytes=raw_bytes,
        filename=file.filename or "catalog.csv",
        default_cities=cities,
        language_choice=language_choice.upper(),
    )


@router.post("/import/shopify")
def sync_shopify_catalog(
    store_domain: str | None = Form(default=None),
    access_token: str | None = Form(default=None),
    target_cities: str = Form(default="Lahore, Pakistan;Karachi, Pakistan"),
    language_choice: str = Form(default="ROMAN_URDU"),
    limit: int = Form(default=25),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cities = [c.strip() for c in target_cities.split(";") if c.strip()]
    try:
        return shopify_importer.sync_products(
            db=db,
            store_domain=store_domain,
            access_token=access_token,
            target_cities=cities,
            language_choice=language_choice.upper(),
            limit=limit,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/webhooks/shopify")
async def shopify_inventory_webhook(
    request: Request,
    x_shopify_hmac_sha256: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    raw_body = await request.body()
    if not shopify_importer.verify_webhook_hmac(raw_body, x_shopify_hmac_sha256):
        raise HTTPException(status_code=401, detail="Invalid Shopify webhook HMAC signature.")
    payload = await request.json()
    return await shopify_importer.handle_product_webhook(db, payload)


@router.post("/import/woocommerce")
def sync_woocommerce_catalog(
    site_url: str | None = Form(default=None),
    consumer_key: str | None = Form(default=None),
    consumer_secret: str | None = Form(default=None),
    target_cities: str = Form(default="Lahore, Pakistan"),
    language_choice: str = Form(default="ROMAN_URDU"),
    per_page: int = Form(default=25),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cities = [c.strip() for c in target_cities.split(";") if c.strip()]
    try:
        return woocommerce_importer.sync_products(
            db=db,
            site_url=site_url,
            consumer_key=consumer_key,
            consumer_secret=consumer_secret,
            target_cities=cities,
            language_choice=language_choice.upper(),
            per_page=per_page,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/webhooks/woocommerce")
async def woocommerce_stock_webhook(
    request: Request, db: Session = Depends(get_db)
) -> dict[str, Any]:
    payload = await request.json()
    return await woocommerce_importer.handle_stock_webhook(db, payload)


@router.post("/{product_id}/out-of-stock")
async def mark_product_sold_or_deleted(
    product_id: int,
    action: str = "MARK_SOLD",
) -> dict[str, Any]:
    clean_action = "DELETE" if action.upper() == "DELETE" else "MARK_SOLD"
    return await marketplace_manager.mark_sold_or_delete_for_product(product_id, action=clean_action)


@router.get("/expand-cities")
def preview_state_cities(state: str, count: int = 30) -> dict[str, Any]:
    from backend.app.ai.geo_expander import expand_state_to_cities
    cities = expand_state_to_cities(state_or_region=state, count=count)
    return {"state": state, "count": len(cities), "cities": cities}


@router.post("/auto-campaign")
async def create_worldwide_auto_campaign(
    seed_keyword: str = Form(..., description="1-word or short seed like 'Handyman'"),
    state_or_region: str = Form(..., description="State or region name like 'California'"),
    category: str = Form(default="Home Services & Handyman"),
    tab_count: int = Form(default=30),
    base_price: float = Form(default=99.0),
    min_negotiation_price: float = Form(default=79.0),
    currency: str = Form(default="USD"),
    language_choice: str = Form(default="ENGLISH"),
    notes: str = Form(default=""),
    images: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    import json
    from datetime import datetime, timedelta, timezone
    from PIL import Image, ImageDraw
    from backend.app.ai.batch_campaign_generator import generate_unique_batch_variants
    from backend.app.ai.geo_expander import expand_state_to_cities
    from backend.app.media.image_optimizer import image_modifier
    from backend.app.models.account import FBAccount
    from backend.app.models.listing import MarketplaceListing
    from backend.app.models.task_log import SystemSetting
    from backend.app.notifications.ws_manager import ws_manager

    clean_count = max(1, min(tab_count, 60))
    cities = expand_state_to_cities(state_or_region=state_or_region, count=clean_count)

    # Save uploaded photos or generate a clean branded service/product card image
    saved_paths: list[str] = []
    batch_tag = uuid.uuid4().hex[:8]
    for idx, upload in enumerate(images[:6]):
        content = await upload.read()
        if content:
            dest = RAW_UPLOADS_DIR / f"camp_{batch_tag}_{idx}.jpg"
            dest.write_bytes(content)
            saved_paths.append(str(dest))

    if not saved_paths:
        card_path = RAW_UPLOADS_DIR / f"camp_{batch_tag}_card.jpg"
        card = Image.new("RGB", (1080, 1080), (15, 23, 42))
        draw = ImageDraw.Draw(card)
        draw.rectangle([(60, 60), (1020, 1020)], outline=(56, 189, 248), width=8)
        draw.text((120, 440), f"{seed_keyword.upper()} SERVICES", fill=(248, 250, 252))
        draw.text((120, 520), f"Region: {state_or_region} ({clean_count} Cities)", fill=(56, 189, 248))
        card.save(card_path, format="JPEG", quality=93)
        saved_paths.append(str(card_path))

    variants = generate_unique_batch_variants(
        seed_keyword=seed_keyword,
        category=category,
        price=base_price,
        currency=currency,
        cities=cities,
        notes=notes,
        language_choice=language_choice.upper(),
    )

    product = MasterProduct(
        sku=f"CAMP-{batch_tag.upper()}",
        raw_title_hint=seed_keyword,
        raw_notes=notes,
        base_price=base_price,
        min_negotiation_price=min_negotiation_price,
        currency=currency.upper(),
        stock_quantity=999,
        is_in_stock=True,
        source_type="AUTO_CAMPAIGN",
        raw_images_json=json.dumps(saved_paths),
        detected_brand=seed_keyword.title(),
        detected_model=state_or_region.title(),
        detected_condition="New",
        detected_category=category,
        listing_vertical="ITEM",
        seo_title=variants[0]["title"],
        description_english=variants[0]["description"],
    )
    db.add(product)
    db.flush()

    mode_row = db.query(SystemSetting).filter(SystemSetting.key == "agent_mode").first()
    active_mode = (mode_row.value if mode_row else "APPROVAL").upper()
    target_status = "QUEUED" if active_mode == "AUTOPILOT" else "PENDING_APPROVAL"

    accounts = db.query(FBAccount).filter(FBAccount.is_active.is_(True)).all()
    if not accounts:
        # Create a default local profile placeholder so campaign creation never blocks
        default_acc = FBAccount(
            account_name="Primary Worldwide Seller",
            fb_identifier="default_seller_profile",
            profile_dir=str(RAW_UPLOADS_DIR.parent.parent / "browser_profiles" / "default_worldwide"),
            default_city=cities[0],
            account_age_tier="AGED",
            daily_post_limit=30,
            health_status="NEEDS_LOGIN",
            is_active=True,
        )
        db.add(default_acc)
        db.flush()
        accounts = [default_acc]

    created_ids: list[int] = []
    for idx, var in enumerate(variants):
        acc = accounts[idx % len(accounts)]
        proc_imgs, hashes = image_modifier.batch_process_for_listing(
            saved_paths, seed_key=f"c{product.id}_t{idx}"
        )
        row = MarketplaceListing(
            product_id=product.id,
            account_id=acc.id,
            target_city=var["city"],
            radius_km=40,
            language_choice=language_choice.upper(),
            final_title=var["title"],
            final_description=var["description"],
            listed_price=base_price,
            fb_category=category,
            fb_condition="New",
            processed_images_json=json.dumps(proc_imgs),
            image_hashes_json=json.dumps(hashes),
            status=target_status,
            scheduled_for=datetime.now(timezone.utc) + timedelta(minutes=idx * 4),
        )
        db.add(row)
        db.flush()
        created_ids.append(row.id)

    db.commit()
    ws_manager.emit(
        "SUCCESS",
        "AUTO_CAMPAIGN",
        f"Generated {len(created_ids)} unique '{seed_keyword}' listings across {state_or_region} ({target_status}).",
    )
    return {
        "product_id": product.id,
        "seed_keyword": seed_keyword,
        "state_or_region": state_or_region,
        "tab_count": len(created_ids),
        "status": target_status,
        "preview_variants": variants[:5],
        "listing_ids": created_ids,
    }
