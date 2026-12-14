from __future__ import annotations

import json
import logging
from typing import Any

from backend.app.config import settings
from backend.app.database import db_session_scope
from backend.app.models.task_log import PushSubscription
from backend.app.notifications.ws_manager import ws_manager

logger = logging.getLogger("fb_marketplace.push")

try:
    from pywebpush import WebPushException, webpush
except ImportError:  # pragma: no cover
    webpush = None  # type: ignore[assignment]
    WebPushException = Exception  # type: ignore[assignment,misc]


class WebPushNotificationService:
    """Dispatches VAPID Web Push alerts to Android PWA & Desktop subscribers."""

    def register_subscription(
        self, endpoint: str, p256dh: str, auth: str, device_label: str = "Android/Desktop PWA"
    ) -> int:
        with db_session_scope() as db:
            existing = (
                db.query(PushSubscription).filter(PushSubscription.endpoint == endpoint).first()
            )
            if existing:
                existing.p256dh_key = p256dh
                existing.auth_key = auth
                existing.device_label = device_label
                db.flush()
                return existing.id

            sub = PushSubscription(
                endpoint=endpoint,
                p256dh_key=p256dh,
                auth_key=auth,
                device_label=device_label,
            )
            db.add(sub)
            db.flush()
            return sub.id

    def send_push_broadcast(
        self,
        title: str,
        body: str,
        url: str = "/",
        tag: str = "marketplace-alert",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, int]:
        ws_manager.emit(
            "INFO",
            "PUSH_NOTIFY",
            f"{title}: {body}",
            {"url": url, "tag": tag, **(extra or {})},
        )

        if not settings.VAPID_PRIVATE_KEY or not settings.VAPID_PUBLIC_KEY or webpush is None:
            return {"sent": 0, "skipped_no_vapid": 1}

        payload = json.dumps(
            {
                "title": title,
                "body": body,
                "url": url,
                "tag": tag,
                "data": extra or {},
            }
        )

        sent = 0
        failed = 0
        expired_ids: list[int] = []

        with db_session_scope() as db:
            subs = db.query(PushSubscription).all()
            for sub in subs:
                try:
                    webpush(
                        subscription_info={
                            "endpoint": sub.endpoint,
                            "keys": {"p256dh": sub.p256dh_key, "auth": sub.auth_key},
                        },
                        data=payload,
                        vapid_private_key=settings.VAPID_PRIVATE_KEY,
                        vapid_claims={"sub": settings.VAPID_CLAIMS_EMAIL},
                        timeout=10,
                    )
                    sent += 1
                except WebPushException as exc:
                    failed += 1
                    status_code = getattr(getattr(exc, "response", None), "status_code", None)
                    if status_code in (404, 410):
                        expired_ids.append(sub.id)
                    logger.warning("WebPush delivery error: %s", exc)
                except Exception as exc:
                    failed += 1
                    logger.warning("Unexpected WebPush error: %s", exc)

            if expired_ids:
                db.query(PushSubscription).filter(PushSubscription.id.in_(expired_ids)).delete(
                    synchronize_session=False
                )

        return {"sent": sent, "failed": failed, "pruned": len(expired_ids)}


push_service = WebPushNotificationService()
