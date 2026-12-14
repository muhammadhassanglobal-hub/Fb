from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.ai.llm_router import llm_router
from backend.app.config import BUNDLE_ROOT, ENV_FILE, settings
from backend.app.database import get_db
from backend.app.models.task_log import SystemSetting, TaskExecutionLog
from backend.app.notifications.web_push import push_service
from backend.app.notifications.ws_manager import ws_manager
from backend.app.scheduler.cron_manager import cron_manager
from backend.app.schemas.settings_schema import (
    ApiKeysUpdateRequest,
    ModeUpdateRequest,
    PushSubscriptionRequest,
    SettingsResponse,
    TestLLMRequest,
)

router = APIRouter(prefix="/api", tags=["Scheduler, Safety Modes & Notifications"])


def _get_setting_map(db: Session) -> dict[str, str]:
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows}


def _upsert_setting(db: Session, key: str, value: str) -> None:
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))


def _mask_key(raw: str) -> str:
    val = (raw or "").strip()
    placeholders = (
        "your_openrouter_api_key_here",
        "your_gemini_api_key_here",
        "your_openai_api_key_here",
    )
    if not val or val in placeholders:
        return ""
    if len(val) <= 10:
        return "****"
    return f"{val[:8]}...{val[-4:]}"


def _write_env_updates(updates: dict[str, str]) -> None:
    if not updates:
        return
    if not ENV_FILE.exists():
        example = BUNDLE_ROOT / ".env.example"
        if example.exists():
            ENV_FILE.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            ENV_FILE.write_text("", encoding="utf-8")

    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    remaining = dict(updates)
    new_lines: list[str] = []

    for ln in lines:
        replaced = False
        for k, v in list(remaining.items()):
            if ln.startswith(f"{k}="):
                new_lines.append(f'{k}="{v}"')
                del remaining[k]
                replaced = True
                break
        if not replaced:
            new_lines.append(ln)

    for k, v in remaining.items():
        new_lines.append(f'{k}="{v}"')

    ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


@router.get("/scheduler/checklist")
def get_daily_cron_checklist(db: Session = Depends(get_db)) -> dict[str, Any]:
    recent_logs = (
        db.query(TaskExecutionLog)
        .order_by(TaskExecutionLog.started_at.desc())
        .limit(20)
        .all()
    )
    return {
        "timezone": settings.TIMEZONE,
        "daily_tasks": cron_manager.get_daily_checklist_status(),
        "recent_executions": [
            {
                "id": lg.id,
                "task_name": lg.task_name,
                "status": lg.status,
                "items_processed": lg.items_processed,
                "summary": lg.summary,
                "started_at": lg.started_at.isoformat() if lg.started_at else None,
                "completed_at": lg.completed_at.isoformat() if lg.completed_at else None,
            }
            for lg in recent_logs
        ],
    }


@router.post("/scheduler/run/{job_id}")
async def run_scheduled_task_now(job_id: str) -> dict[str, Any]:
    try:
        return await cron_manager.trigger_job_manually(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/settings", response_model=SettingsResponse)
def get_runtime_settings(db: Session = Depends(get_db)) -> SettingsResponse:
    smap = _get_setting_map(db)
    openrouter_mask = _mask_key(settings.OPENROUTER_API_KEY)
    gemini_mask = _mask_key(settings.GEMINI_API_KEY)
    openai_mask = _mask_key(settings.OPENAI_API_KEY)
    return SettingsResponse(
        agent_mode=smap.get("agent_mode", settings.AGENT_MODE),
        primary_llm_provider=smap.get("primary_llm_provider", settings.PRIMARY_LLM_PROVIDER),
        fallback_llm_provider=smap.get("fallback_llm_provider", settings.FALLBACK_LLM_PROVIDER),
        auto_responder_enabled=smap.get("auto_responder_enabled", "true").lower() == "true",
        low_views_threshold=int(smap.get("low_views_threshold", str(settings.LOW_VIEWS_RENEW_THRESHOLD))),
        renew_after_days=int(smap.get("renew_after_days", str(settings.RENEW_AFTER_DAYS))),
        timezone=settings.TIMEZONE,
        vapid_public_key=settings.VAPID_PUBLIC_KEY,
        openrouter_configured=bool(openrouter_mask),
        openrouter_masked=openrouter_mask,
        openrouter_text_model=settings.OPENROUTER_TEXT_MODEL,
        openrouter_vision_model=settings.OPENROUTER_VISION_MODEL,
        gemini_configured=bool(gemini_mask),
        gemini_masked=gemini_mask,
        openai_configured=bool(openai_mask),
        openai_masked=openai_mask,
        ollama_base_url=settings.OLLAMA_BASE_URL,
    )


@router.put("/settings", response_model=SettingsResponse)
def update_runtime_settings(
    payload: ModeUpdateRequest, db: Session = Depends(get_db)
) -> SettingsResponse:
    _upsert_setting(db, "agent_mode", payload.agent_mode.upper())
    if payload.primary_llm_provider:
        settings.PRIMARY_LLM_PROVIDER = payload.primary_llm_provider
        _upsert_setting(db, "primary_llm_provider", payload.primary_llm_provider.lower())
    if payload.fallback_llm_provider:
        settings.FALLBACK_LLM_PROVIDER = payload.fallback_llm_provider
        _upsert_setting(db, "fallback_llm_provider", payload.fallback_llm_provider.lower())
    if payload.auto_responder_enabled is not None:
        _upsert_setting(
            db, "auto_responder_enabled", "true" if payload.auto_responder_enabled else "false"
        )
    if payload.low_views_threshold is not None:
        _upsert_setting(db, "low_views_threshold", str(payload.low_views_threshold))
    if payload.renew_after_days is not None:
        _upsert_setting(db, "renew_after_days", str(payload.renew_after_days))

    db.commit()
    ws_manager.emit(
        "INFO",
        "SETTINGS",
        f"Updated runtime safety settings (Mode: {payload.agent_mode.upper()}).",
    )
    return get_runtime_settings(db)


@router.post("/settings/api-keys", response_model=SettingsResponse)
def save_api_keys_from_ui(
    payload: ApiKeysUpdateRequest, db: Session = Depends(get_db)
) -> SettingsResponse:
    env_updates: dict[str, str] = {}

    if payload.openrouter_api_key:
        clean_or = payload.openrouter_api_key.strip()
        settings.OPENROUTER_API_KEY = clean_or
        env_updates["OPENROUTER_API_KEY"] = clean_or

    if payload.openrouter_text_model:
        clean_tm = payload.openrouter_text_model.strip()
        settings.OPENROUTER_TEXT_MODEL = clean_tm
        env_updates["OPENROUTER_TEXT_MODEL"] = clean_tm

    if payload.openrouter_vision_model:
        clean_vm = payload.openrouter_vision_model.strip()
        settings.OPENROUTER_VISION_MODEL = clean_vm
        env_updates["OPENROUTER_VISION_MODEL"] = clean_vm

    if payload.gemini_api_key:
        settings.GEMINI_API_KEY = payload.gemini_api_key.strip()
        env_updates["GEMINI_API_KEY"] = settings.GEMINI_API_KEY

    if payload.openai_api_key:
        settings.OPENAI_API_KEY = payload.openai_api_key.strip()
        env_updates["OPENAI_API_KEY"] = settings.OPENAI_API_KEY

    if payload.ollama_base_url:
        clean_url = payload.ollama_base_url.strip().rstrip("/")
        settings.OLLAMA_BASE_URL = clean_url
        env_updates["OLLAMA_BASE_URL"] = clean_url

    if payload.primary_llm_provider:
        settings.PRIMARY_LLM_PROVIDER = payload.primary_llm_provider
        _upsert_setting(db, "primary_llm_provider", payload.primary_llm_provider)
        env_updates["PRIMARY_LLM_PROVIDER"] = payload.primary_llm_provider

    if payload.fallback_llm_provider:
        settings.FALLBACK_LLM_PROVIDER = payload.fallback_llm_provider
        _upsert_setting(db, "fallback_llm_provider", payload.fallback_llm_provider)
        env_updates["FALLBACK_LLM_PROVIDER"] = payload.fallback_llm_provider

    _write_env_updates(env_updates)
    db.commit()

    ws_manager.emit(
        "SUCCESS",
        "SETTINGS",
        "Updated AI API keys & provider configuration live (no restart needed).",
    )
    return get_runtime_settings(db)


@router.post("/settings/test-llm")
def test_llm_connection(payload: TestLLMRequest) -> dict[str, Any]:
    start = time.perf_counter()
    provider = payload.provider
    try:
        if provider == "openrouter":
            raw = llm_router._call_openrouter(
                system_prompt='Return JSON: {"ok": true}',
                user_prompt="ping",
                json_mode=True,
            )
        elif provider == "gemini":
            raw = llm_router._call_gemini(
                system_prompt='Return JSON: {"ok": true}',
                user_prompt="ping",
                json_mode=True,
            )
        elif provider == "openai":
            if not settings.OPENAI_API_KEY or settings.OPENAI_API_KEY == "your_openai_api_key_here":
                raise RuntimeError("OPENAI_API_KEY is not set.")
            raw = llm_router._call_openai_compatible(
                base_url="https://api.openai.com/v1",
                api_key=settings.OPENAI_API_KEY,
                model_name=settings.OPENAI_TEXT_MODEL,
                system_prompt='Return JSON: {"ok": true}',
                user_prompt="ping",
                json_mode=True,
            )
        else:
            raw = llm_router._call_openai_compatible(
                base_url=settings.OLLAMA_BASE_URL,
                api_key=settings.OLLAMA_API_KEY,
                model_name=settings.OLLAMA_TEXT_MODEL,
                system_prompt='Return JSON: {"ok": true}',
                user_prompt="ping",
                json_mode=False,
            )
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return {
            "ok": True,
            "provider": provider,
            "latency_ms": elapsed_ms,
            "sample_response": raw[:120],
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return {
            "ok": False,
            "provider": provider,
            "latency_ms": elapsed_ms,
            "error": str(exc),
        }


@router.post("/notifications/subscribe")
def subscribe_web_push(payload: PushSubscriptionRequest) -> dict[str, Any]:
    sub_id = push_service.register_subscription(
        endpoint=payload.endpoint,
        p256dh=payload.keys.p256dh,
        auth=payload.keys.auth,
        device_label=payload.device_label,
    )
    return {"subscribed": True, "subscription_id": sub_id}
