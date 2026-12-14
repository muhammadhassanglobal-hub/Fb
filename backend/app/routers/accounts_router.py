from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.browser.fb_authenticator import fb_authenticator
from backend.app.browser.profile_manager import browser_profile_manager
from backend.app.config import PROFILES_DIR, settings
from backend.app.database import get_db
from backend.app.models.account import FBAccount
from backend.app.notifications.ws_manager import ws_manager
from backend.app.scheduler.rate_limiter import rate_limiter
from backend.app.schemas.account_schema import AccountCreate, AccountResponse, CookieImportRequest

router = APIRouter(prefix="/api/accounts", tags=["Accounts"])


@router.get("", response_model=list[AccountResponse])
def list_accounts(db: Session = Depends(get_db)) -> list[FBAccount]:
    accounts = db.query(FBAccount).order_by(FBAccount.id.asc()).all()
    for acc in accounts:
        rate_limiter.refresh_daily_counter(acc)
    db.commit()
    return accounts


@router.post("", response_model=AccountResponse)
def create_account(payload: AccountCreate, db: Session = Depends(get_db)) -> FBAccount:
    existing = (
        db.query(FBAccount).filter(FBAccount.fb_identifier == payload.fb_identifier.strip()).first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Account with this Facebook identifier already exists.")

    if payload.custom_profile_dir:
        profile_dir = payload.custom_profile_dir.strip()
    else:
        slug = f"fb_profile_{uuid.uuid4().hex[:8]}"
        profile_Path = PROFILES_DIR / slug
        profile_Path.mkdir(parents=True, exist_ok=True)
        profile_dir = str(profile_Path)

    default_limit = (
        settings.DEFAULT_DAILY_POST_LIMIT_NEW
        if payload.account_age_tier == "NEW"
        else payload.daily_post_limit
    )

    acc = FBAccount(
        account_name=payload.account_name.strip(),
        fb_identifier=payload.fb_identifier.strip(),
        profile_dir=profile_dir,
        proxy_url=payload.proxy_url.strip() if payload.proxy_url else None,
        default_city=payload.default_city.strip(),
        account_age_tier=payload.account_age_tier,
        daily_post_limit=default_limit,
        health_status="NEEDS_LOGIN",
        is_active=True,
    )
    db.add(acc)
    db.commit()
    db.refresh(acc)

    ws_manager.emit(
        "SUCCESS",
        "ACCOUNTS",
        f"Registered isolated seller account '{acc.account_name}' (Limit: {acc.daily_post_limit}/day).",
    )
    return acc


@router.post("/{account_id}/cookies")
def import_account_cookies(
    account_id: int, payload: CookieImportRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    acc = db.query(FBAccount).filter(FBAccount.id == account_id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found.")

    normalized = browser_profile_manager.normalize_cookies(payload.cookies)
    if not normalized:
        raise HTTPException(status_code=400, detail="No valid cookie objects supplied.")

    cookie_names = {c["name"] for c in normalized}
    acc.cookies_json = json.dumps(normalized)
    if "c_user" in cookie_names and "xs" in cookie_names:
        acc.health_status = "HEALTHY"
        acc.last_error = None
    db.commit()

    ws_manager.emit(
        "SUCCESS",
        "ACCOUNTS",
        f"Imported {len(normalized)} session cookies for '{acc.account_name}' (Status: {acc.health_status}).",
    )
    return {"account_id": acc.id, "cookies_imported": len(normalized), "health_status": acc.health_status}


@router.post("/{account_id}/manual-login")
async def trigger_manual_login(
    account_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)
) -> dict[str, Any]:
    acc = db.query(FBAccount).filter(FBAccount.id == account_id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found.")

    background_tasks.add_task(fb_authenticator.launch_manual_login_session, account_id, 180)
    return {
        "status": "LAUNCHING_BROWSER",
        "account_id": account_id,
        "message": "Opening isolated Chromium window for manual Facebook sign-in (3-minute window).",
    }


@router.post("/{account_id}/health-check")
async def run_account_health_check(account_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    acc = db.query(FBAccount).filter(FBAccount.id == account_id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found.")
    return await fb_authenticator.check_account_health(account_id)


@router.patch("/{account_id}/toggle")
def toggle_account_active(account_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    acc = db.query(FBAccount).filter(FBAccount.id == account_id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found.")
    acc.is_active = not acc.is_active
    db.commit()
    return {"account_id": acc.id, "is_active": acc.is_active}


@router.delete("/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    acc = db.query(FBAccount).filter(FBAccount.id == account_id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found.")
    name = acc.account_name
    db.delete(acc)
    db.commit()
    ws_manager.emit("WARN", "ACCOUNTS", f"Deleted seller account '{name}'.")
    return {"deleted": True, "account_id": account_id}
