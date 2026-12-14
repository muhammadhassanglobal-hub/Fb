from __future__ import annotations

import random
from datetime import datetime, timezone

import pytz

from backend.app.config import settings
from backend.app.models.account import FBAccount


class AccountRateLimiter:
    """
    Protects Facebook accounts from Marketplace spam bans:
    - Resets daily post counter cleanly at local midnight (Asia/Karachi or configured TZ)
    - Enforces per-account daily hard posting caps (NEW vs AGED tiers)
    - Enforces minimum inter-listing human cooldown delays
    """

    def _today_str(self) -> str:
        tz = pytz.timezone(settings.TIMEZONE)
        return datetime.now(tz).strftime("%Y-%m-%d")

    def refresh_daily_counter(self, account: FBAccount) -> None:
        today = self._today_str()
        if account.posts_counter_date != today:
            account.posts_today = 0
            account.posts_counter_date = today
            if account.health_status == "RATE_LIMITED":
                account.health_status = "HEALTHY"

    def can_account_post(self, account: FBAccount) -> tuple[bool, str]:
        if not account.is_active:
            return False, "Account is disabled."
        if account.health_status in ("PAUSED_CHECKPOINT", "DISABLED"):
            return False, f"Account paused due to security status: {account.health_status}"

        self.refresh_daily_counter(account)

        effective_limit = account.daily_post_limit
        if effective_limit <= 0:
            effective_limit = (
                settings.DEFAULT_DAILY_POST_LIMIT_NEW
                if account.account_age_tier == "NEW"
                else settings.DEFAULT_DAILY_POST_LIMIT_AGED
            )

        if account.posts_today >= effective_limit:
            account.health_status = "RATE_LIMITED"
            return (
                False,
                f"Daily posting limit reached ({account.posts_today}/{effective_limit} today).",
            )

        if account.last_post_at:
            last_dt = account.last_post_at
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            elapsed_sec = (datetime.now(timezone.utc) - last_dt).total_seconds()
            if elapsed_sec < settings.MIN_INTER_POST_DELAY_SEC:
                remaining = int(settings.MIN_INTER_POST_DELAY_SEC - elapsed_sec)
                return False, f"Cooldown active: wait {remaining}s before next listing."

        return True, "Ready"

    def record_successful_post(self, account: FBAccount) -> None:
        self.refresh_daily_counter(account)
        account.posts_today += 1
        account.total_active_listings += 1
        account.last_post_at = datetime.now(timezone.utc)
        if account.posts_today >= account.daily_post_limit:
            account.health_status = "RATE_LIMITED"

    @staticmethod
    def next_human_inter_post_delay_seconds() -> int:
        return random.randint(
            settings.MIN_INTER_POST_DELAY_SEC,
            max(settings.MIN_INTER_POST_DELAY_SEC + 30, settings.MAX_INTER_POST_DELAY_SEC),
        )


rate_limiter = AccountRateLimiter()
