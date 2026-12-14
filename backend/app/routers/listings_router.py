from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.ai.rewrite_engine import rewrite_engine
from backend.app.browser.marketplace_manager import marketplace_manager
from backend.app.browser.marketplace_publisher import marketplace_publisher
from backend.app.config import STORAGE_DIR
from backend.app.database import get_db
from backend.app.media.image_optimizer import image_modifier
from backend.app.models.account import FBAccount
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.models.task_log import SystemSetting
from backend.app.notifications.ws_manager import ws_manager
from backend.app.schemas.listing_schema import ListingApprovalRequest, MultiCityScheduleRequest

router = APIRouter(prefix="/api/listings", tags=["Marketplace Listings"])


def _to_web_asset_url(file_path: str) -> str:
    p = Path(file_path)
    try:
        rel = p.resolve().relative_to(STORAGE_DIR.resolve())
        return f"/storage/{rel.as_posix()}"
    except Exception:
        return file_path


def _serialize_listing(item: MarketplaceListing) -> dict[str, Any]:
    hashes = []
    try:
        hashes = json.loads(item.image_hashes_json or "[]")
    except Exception:
        pass

    return {
        "id": item.id,
        "product_id": item.product_id,
        "account_id": item.account_id,
        "account_name": item.account.account_name if item.account else f"Account #{item.account_id}",
        "target_city": item.target_city,
        "radius_km": item.radius_km,
        "language_choice": item.language_choice,
        "final_title": item.final_title,
        "final_description": item.final_description,
        "tags": item.tags,
        "listed_price": item.listed_price,
        "fb_category": item.fb_category,
        "fb_condition": item.fb_condition,
        "status": item.status,
        "fb_listing_url": item.fb_listing_url,
        "views_count": item.views_count,
        "saves_count": item.saves_count,
        "inquiries_count": item.inquiries_count,
        "renew_count": item.renew_count,
        "relist_iteration": item.relist_iteration,
        "processed_images": [_to_web_asset_url(p) for p in item.processed_images],
        "image_hashes": hashes,
        "scheduled_for": item.scheduled_for.isoformat() if item.scheduled_for else None,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "error_message": item.error_message,
    }


@router.get("")
def get_listings(
    status: str | None = Query(default=None),
    city: str | None = Query(default=None),
    account_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    query = db.query(MarketplaceListing)
    if status:
        query = query.filter(MarketplaceListing.status == status.upper())
    if city:
        query = query.filter(MarketplaceListing.target_city.ilike(f"%{city}%"))
    if account_id:
        query = query.filter(MarketplaceListing.account_id == account_id)

    rows = query.order_by(MarketplaceListing.created_at.desc()).limit(200).all()
    return [_serialize_listing(r) for r in rows]


@router.post("/multi-city")
def schedule_multi_city_listings(
    payload: MultiCityScheduleRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    product = db.query(MasterProduct).filter(MasterProduct.id == payload.product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="MasterProduct not found.")

    accounts = (
        db.query(FBAccount)
        .filter(FBAccount.id.in_(payload.account_ids), FBAccount.is_active.is_(True))
        .all()
    )
    if not accounts:
        raise HTTPException(status_code=400, detail="No active FB accounts found for provided account_ids.")

    mode_row = db.query(SystemSetting).filter(SystemSetting.key == "agent_mode").first()
    active_mode = (mode_row.value if mode_row else "APPROVAL").upper()
    target_status = "QUEUED" if active_mode == "AUTOPILOT" else "PENDING_APPROVAL"

    desc_map = {
        "ROMAN_URDU": product.description_roman_urdu or "",
        "ENGLISH": product.description_english or "",
        "URDU": product.description_urdu or "",
    }
    base_desc = desc_map.get(payload.language_choice, product.description_roman_urdu or "")
    base_title = product.seo_title or product.raw_title_hint or "Marketplace Deal"
    price = payload.listed_price or product.recommended_price or product.base_price

    created: list[MarketplaceListing] = []
    for idx, city in enumerate(payload.cities):
        acc = accounts[idx % len(accounts)]
        city_title, city_desc = rewrite_engine.rewrite_for_city_or_relist(
            base_title=base_title,
            base_description=base_desc,
            target_city=city,
            language_choice=payload.language_choice,
            iteration=idx + 1,
        )

        proc_imgs: list[str] = []
        hashes: list[dict[str, Any]] = []
        if product.raw_images:
            proc_imgs, hashes = image_modifier.batch_process_for_listing(
                product.raw_images, seed_key=f"mc_p{product.id}_{city}_{idx}"
            )

        item = MarketplaceListing(
            product_id=product.id,
            account_id=acc.id,
            target_city=city,
            radius_km=payload.radius_km,
            language_choice=payload.language_choice,
            final_title=city_title,
            final_description=city_desc,
            tags_json=product.tags_json,
            listed_price=price,
            fb_category=product.detected_category,
            fb_condition=product.detected_condition,
            hide_from_friends=payload.hide_from_friends,
            processed_images_json=json.dumps(proc_imgs),
            image_hashes_json=json.dumps(hashes),
            status=target_status,
            scheduled_for=datetime.now(timezone.utc) + timedelta(minutes=idx * 7),
        )
        db.add(item)
        created.append(item)

    db.commit()
    ws_manager.emit(
        "SUCCESS",
        "MULTI_CITY",
        f"Scheduled {len(created)} hash-unique city listings for '{base_title}' ({target_status}).",
    )
    return {"created_count": len(created), "status": target_status, "listing_ids": [c.id for c in created]}


@router.post("/{listing_id}/approve")
async def approve_listing_draft(
    listing_id: int,
    payload: ListingApprovalRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    item = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Listing not found.")

    if payload.final_title:
        item.final_title = payload.final_title.strip()[:150]
    if payload.final_description:
        item.final_description = payload.final_description.strip()
    if payload.listed_price:
        item.listed_price = payload.listed_price
    if payload.target_city:
        item.target_city = payload.target_city.strip()
    if payload.radius_km:
        item.radius_km = payload.radius_km

    item.status = "APPROVED"
    db.commit()

    ws_manager.emit(
        "SUCCESS",
        "APPROVAL",
        f"Approved listing #{item.id} ('{item.final_title}' - {item.target_city}).",
    )

    if payload.publish_immediately:
        pub_result = await marketplace_publisher.publish_listing(item.id)
        return {"approved": True, "publish_result": pub_result}

    return {"approved": True, "listing": _serialize_listing(item)}


@router.post("/approve-all")
def approve_all_pending_drafts(db: Session = Depends(get_db)) -> dict[str, int]:
    pending = (
        db.query(MarketplaceListing)
        .filter(MarketplaceListing.status == "PENDING_APPROVAL")
        .all()
    )
    for row in pending:
        row.status = "APPROVED"
    db.commit()
    ws_manager.emit("SUCCESS", "APPROVAL", f"Bulk-approved {len(pending)} pending Marketplace drafts.")
    return {"approved_count": len(pending)}


@router.post("/{listing_id}/publish-now")
async def publish_listing_immediately(
    listing_id: int, dry_run: bool = Query(default=False)
) -> dict[str, Any]:
    return await marketplace_publisher.publish_listing(listing_id, dry_run=dry_run)


@router.post("/{listing_id}/renew-relist")
async def trigger_renew_or_relist(listing_id: int) -> dict[str, Any]:
    return await marketplace_manager.renew_or_relist_stale_listing(listing_id)


@router.delete("/{listing_id}")
async def delete_listing(listing_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    item = db.query(MarketplaceListing).filter(MarketplaceListing.id == listing_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Listing not found.")

    if item.status == "ACTIVE" and item.account:
        await marketplace_manager._delete_remote_listing_if_present(item.account, item.final_title)

    db.delete(item)
    db.commit()
    return {"deleted": True, "listing_id": listing_id}
