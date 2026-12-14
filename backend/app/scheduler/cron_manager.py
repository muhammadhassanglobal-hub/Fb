from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend.app.browser.competitor_scanner import competitor_scanner
from backend.app.browser.marketplace_manager import marketplace_manager
from backend.app.browser.marketplace_publisher import marketplace_publisher
from backend.app.browser.messenger_bot import messenger_bot
from backend.app.config import settings
from backend.app.database import db_session_scope
from backend.app.models.account import FBAccount
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.models.task_log import SystemSetting, TaskExecutionLog
from backend.app.notifications.web_push import push_service
from backend.app.notifications.ws_manager import ws_manager
from backend.app.scheduler.rate_limiter import rate_limiter


class DailyAutonomousCronManager:
    """
    APScheduler Autonomous Daily Routine Orchestrator:
      - 08:00 AM: Check views, saves & ranking across all active listings
      - 09:00 AM: Auto-Renew or Delete & Relist 7-day-old / low-view listings
      - 10:00 AM: Publish queued/approved multi-city listings with human delays
      - 06:00 PM: Scan competitor prices & push daily performance summary to Desktop/Android
      - Every 15 min: Poll Marketplace Messenger inbox for buyer inquiries & COD leads
    """

    DAILY_ROUTINE_META = [
        {
            "job_id": "morning_metrics_0800",
            "time_label": "08:00 AM",
            "title": "Active Listings Views, Saves & Ranking Audit",
        },
        {
            "job_id": "auto_renew_relist_0900",
            "time_label": "09:00 AM",
            "title": "7-Day Old & Low-View Auto-Renew / Hash-Modified Relist",
        },
        {
            "job_id": "publish_queue_1000",
            "time_label": "10:00 AM",
            "title": "Queued Multi-City Listings Stealth Publisher",
        },
        {
            "job_id": "evening_intel_summary_1800",
            "time_label": "06:00 PM",
            "title": "Competitor Price Scan & Desktop/Android Push Summary",
        },
    ]

    def __init__(self) -> None:
        self.tz = pytz.timezone(settings.TIMEZONE)
        self.scheduler = AsyncIOScheduler(timezone=self.tz)
        self._started = False

    def start(self) -> None:
        if self._started:
            return

        self.scheduler.add_job(
            self.job_morning_metrics_audit,
            CronTrigger(hour=8, minute=0, timezone=self.tz),
            id="morning_metrics_0800",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.job_auto_renew_and_relist,
            CronTrigger(hour=9, minute=0, timezone=self.tz),
            id="auto_renew_relist_0900",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.job_publish_queued_listings,
            CronTrigger(hour=10, minute=0, timezone=self.tz),
            id="publish_queue_1000",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.job_evening_competitor_and_summary,
            CronTrigger(hour=18, minute=0, timezone=self.tz),
            id="evening_intel_summary_1800",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.job_poll_messenger_inquiries,
            IntervalTrigger(minutes=max(5, settings.MESSENGER_POLL_INTERVAL_MIN), timezone=self.tz),
            id="messenger_inbox_poller",
            replace_existing=True,
        )

        self.scheduler.start()
        self._started = True
        ws_manager.emit(
            "SUCCESS",
            "SCHEDULER",
            f"Daily Autonomous APScheduler active ({settings.TIMEZONE}: 08:00, 09:00, 10:00, 18:00).",
        )

    def shutdown(self) -> None:
        if self._started:
            self.scheduler.shutdown(wait=False)
            self._started = False

    @staticmethod
    def _begin_task_log(task_name: str) -> int:
        with db_session_scope() as db:
            entry = TaskExecutionLog(task_name=task_name, status="RUNNING")
            db.add(entry)
            db.flush()
            return entry.id

    @staticmethod
    def _finish_task_log(
        log_id: int, status: str, items_processed: int, summary: str, details: dict[str, Any] | None = None
    ) -> None:
        with db_session_scope() as db:
            entry = db.query(TaskExecutionLog).filter(TaskExecutionLog.id == log_id).first()
            if entry:
                entry.status = status
                entry.items_processed = items_processed
                entry.summary = summary
                entry.details_json = json.dumps(details or {})
                entry.completed_at = datetime.now(timezone.utc)

    async def job_morning_metrics_audit(self) -> dict[str, Any]:
        """08:00 AM Routine: Sync views, saves, and active health across all enabled FB accounts."""
        log_id = self._begin_task_log("morning_metrics_0800")
        ws_manager.emit("INFO", "CRON_0800", "Starting 08:00 AM active listings metrics audit...")

        account_ids: list[int] = []
        with db_session_scope() as db:
            accounts = db.query(FBAccount).filter(FBAccount.is_active.is_(True)).all()
            account_ids = [a.id for a in accounts]

        total_synced = 0
        results: list[dict[str, Any]] = []
        for acc_id in account_ids:
            res = await marketplace_manager.sync_account_listing_metrics(acc_id)
            total_synced += int(res.get("updated", 0))
            results.append(res)

        summary = f"Synced views & saves for {total_synced} active listings across {len(account_ids)} accounts."
        self._finish_task_log(log_id, "COMPLETED", total_synced, summary, {"results": results})
        ws_manager.emit("SUCCESS", "CRON_0800", summary)
        return {"job_id": "morning_metrics_0800", "synced": total_synced, "summary": summary}

    async def job_auto_renew_and_relist(self) -> dict[str, Any]:
        """09:00 AM Routine: Auto-renew or Delete & Relist 7+ day old or low-view listings."""
        log_id = self._begin_task_log("auto_renew_relist_0900")
        ws_manager.emit("INFO", "CRON_0900", "Starting 09:00 AM stale & low-view renew/relist sweep...")

        with db_session_scope() as db:
            low_views_row = db.query(SystemSetting).filter(SystemSetting.key == "low_views_threshold").first()
            days_row = db.query(SystemSetting).filter(SystemSetting.key == "renew_after_days").first()
            low_views_cutoff = int(low_views_row.value) if low_views_row else settings.LOW_VIEWS_RENEW_THRESHOLD
            renew_days = int(days_row.value) if days_row else settings.RENEW_AFTER_DAYS

            age_cutoff = datetime.now(timezone.utc) - timedelta(days=renew_days)
            min_age_for_low_views = datetime.now(timezone.utc) - timedelta(days=2)

            candidates = (
                db.query(MarketplaceListing)
                .filter(MarketplaceListing.status == "ACTIVE")
                .all()
            )
            stale_ids: list[int] = []
            for item in candidates:
                pub = item.published_at or item.created_at
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
                if pub <= age_cutoff or (pub <= min_age_for_low_views and item.views_count < low_views_cutoff):
                    stale_ids.append(item.id)

        processed = 0
        actions: list[dict[str, Any]] = []
        for lid in stale_ids[:15]:
            outcome = await marketplace_manager.renew_or_relist_stale_listing(lid)
            actions.append(outcome)
            if outcome.get("success"):
                processed += 1
            await asyncio.sleep(4)

        summary = f"Processed {processed}/{len(stale_ids)} stale or low-view listings for renew/relist."
        self._finish_task_log(log_id, "COMPLETED", processed, summary, {"actions": actions})
        ws_manager.emit("SUCCESS", "CRON_0900", summary)
        return {"job_id": "auto_renew_relist_0900", "processed": processed, "summary": summary}

    async def job_publish_queued_listings(self, apply_human_delays: bool = True) -> dict[str, Any]:
        """
        10:00 AM Routine: Publishes eligible listings in queue respecting Approval vs Auto-Pilot mode
        and human-like inter-listing delays.
        """
        log_id = self._begin_task_log("publish_queue_1000")
        ws_manager.emit("INFO", "CRON_1000", "Starting 10:00 AM queued listings publishing wave...")

        with db_session_scope() as db:
            mode_row = db.query(SystemSetting).filter(SystemSetting.key == "agent_mode").first()
            mode = (mode_row.value if mode_row else "APPROVAL").upper()

            eligible_statuses = ["APPROVED", "QUEUED"] if mode == "AUTOPILOT" else ["APPROVED"]
            now_utc = datetime.now(timezone.utc)

            rows = (
                db.query(MarketplaceListing)
                .filter(MarketplaceListing.status.in_(eligible_statuses))
                .order_by(MarketplaceListing.scheduled_for.asc(), MarketplaceListing.id.asc())
                .limit(25)
                .all()
            )
            target_ids = [
                r.id
                for r in rows
                if r.scheduled_for is None
                or (
                    r.scheduled_for.replace(tzinfo=timezone.utc)
                    if r.scheduled_for.tzinfo is None
                    else r.scheduled_for
                )
                <= now_utc + timedelta(hours=1)
            ]

        published_count = 0
        outcomes: list[dict[str, Any]] = []

        for idx, lid in enumerate(target_ids):
            if idx > 0 and apply_human_delays:
                wait_sec = rate_limiter.next_human_inter_post_delay_seconds()
                ws_manager.emit(
                    "INFO",
                    "CRON_1000",
                    f"Human pacing delay: waiting {wait_sec}s before publishing next queued listing...",
                )
                await asyncio.sleep(wait_sec)

            res = await marketplace_publisher.publish_listing(lid)
            outcomes.append(res)
            if res.get("success"):
                published_count += 1

        summary = f"Published {published_count}/{len(target_ids)} eligible listings (Mode: {mode})."
        self._finish_task_log(log_id, "COMPLETED", published_count, summary, {"outcomes": outcomes})
        ws_manager.emit("SUCCESS", "CRON_1000", summary)
        return {"job_id": "publish_queue_1000", "published": published_count, "summary": summary}

    async def job_evening_competitor_and_summary(self) -> dict[str, Any]:
        """06:00 PM Routine: Scan competitor prices & send daily performance summary to Desktop/Android."""
        log_id = self._begin_task_log("evening_intel_summary_1800")
        ws_manager.emit("INFO", "CRON_1800", "Starting 06:00 PM competitor price scan & daily summary...")

        with db_session_scope() as db:
            products = (
                db.query(MasterProduct)
                .filter(MasterProduct.is_in_stock.is_(True))
                .order_by(MasterProduct.updated_at.desc())
                .limit(10)
                .all()
            )
            prod_ids = [p.id for p in products]

        scanned = 0
        for pid in prod_ids:
            try:
                await competitor_scanner.scan_and_update_product(pid)
                scanned += 1
            except Exception as exc:
                ws_manager.emit("WARN", "CRON_1800", f"Competitor scan skipped for product #{pid}: {exc}")

        with db_session_scope() as db:
            active_total = (
                db.query(MarketplaceListing).filter(MarketplaceListing.status == "ACTIVE").count()
            )
            listings = (
                db.query(MarketplaceListing).filter(MarketplaceListing.status == "ACTIVE").all()
            )
            total_views = sum(x.views_count for x in listings)
            total_saves = sum(x.saves_count for x in listings)
            total_inquiries = sum(x.inquiries_count for x in listings)

        summary = (
            f"Active Listings: {active_total} | Total Views: {total_views:,} | "
            f"Saves: {total_saves:,} | Buyer Chats: {total_inquiries} | Competitor Scans: {scanned}"
        )

        push_service.send_push_broadcast(
            title="06:00 PM Marketplace Daily Summary",
            body=summary,
            tag="daily-summary-1800",
        )

        self._finish_task_log(log_id, "COMPLETED", scanned, summary)
        ws_manager.emit("SUCCESS", "CRON_1800", summary)
        return {"job_id": "evening_intel_summary_1800", "scanned_products": scanned, "summary": summary}

    async def job_poll_messenger_inquiries(self) -> dict[str, Any]:
        with db_session_scope() as db:
            accounts = (
                db.query(FBAccount)
                .filter(FBAccount.is_active.is_(True), FBAccount.health_status == "HEALTHY")
                .all()
            )
            acc_ids = [a.id for a in accounts]

        total_replied = 0
        for aid in acc_ids:
            res = await messenger_bot.poll_account_inbox(aid)
            total_replied += int(res.get("replied", 0))
        return {"replied": total_replied}

    def get_daily_checklist_status(self) -> list[dict[str, Any]]:
        today_local = datetime.now(self.tz).date()
        checklist: list[dict[str, Any]] = []

        with db_session_scope() as db:
            for meta in self.DAILY_ROUTINE_META:
                last_log = (
                    db.query(TaskExecutionLog)
                    .filter(TaskExecutionLog.task_name == meta["job_id"])
                    .order_by(TaskExecutionLog.started_at.desc())
                    .first()
                )
                ran_today = False
                status = "PENDING"
                summary = "Scheduled automatically for today."
                last_run_iso = None

                if last_log and last_log.started_at:
                    started_utc = (
                        last_log.started_at.replace(tzinfo=timezone.utc)
                        if last_log.started_at.tzinfo is None
                        else last_log.started_at
                    )
                    started_local = started_utc.astimezone(self.tz)
                    last_run_iso = started_local.isoformat()
                    if started_local.date() == today_local:
                        ran_today = True
                        status = last_log.status
                        summary = last_log.summary or status

                job_obj = self.scheduler.get_job(meta["job_id"]) if self._started else None
                next_run = (
                    job_obj.next_run_time.isoformat()
                    if (job_obj and job_obj.next_run_time)
                    else None
                )

                checklist.append(
                    {
                        "job_id": meta["job_id"],
                        "time_label": meta["time_label"],
                        "title": meta["title"],
                        "completed_today": ran_today and status == "COMPLETED",
                        "status": status,
                        "summary": summary,
                        "last_run_at": last_run_iso,
                        "next_run_at": next_run,
                    }
                )
        return checklist

    async def trigger_job_manually(self, job_id: str) -> dict[str, Any]:
        dispatch = {
            "morning_metrics_0800": self.job_morning_metrics_audit,
            "auto_renew_relist_0900": self.job_auto_renew_and_relist,
            "publish_queue_1000": lambda: self.job_publish_queued_listings(apply_human_delays=False),
            "evening_intel_summary_1800": self.job_evening_competitor_and_summary,
            "messenger_inbox_poller": self.job_poll_messenger_inquiries,
        }
        if job_id not in dispatch:
            raise ValueError(f"Unknown scheduler job_id '{job_id}'.")
        return await dispatch[job_id]()


cron_manager = DailyAutonomousCronManager()
