from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from backend.app.browser.profile_manager import browser_profile_manager
from backend.app.database import db_session_scope
from backend.app.models.account import FBAccount
from backend.app.notifications.web_push import push_service
from backend.app.notifications.ws_manager import ws_manager

CHECKPOINT_INDICATORS = (
    "/checkpoint/",
    "two_step_verification",
    "/recover/",
    "security_check",
    "account_disabled",
)


class FacebookSessionAuthenticator:
    """
    Verifies active Facebook login sessions, detects checkpoints/CAPTCHAs immediately
    to protect accounts from bans, and supports headful manual session onboarding.
    """

    @staticmethod
    async def inspect_page_security_state(page: Any) -> tuple[str, str]:
        """
        Inspect current page URL & cookies.
        Returns (health_status, diagnostic_message).
        """
        current_url = page.url.lower()

        for marker in CHECKPOINT_INDICATORS:
            if marker in current_url:
                return (
                    "PAUSED_CHECKPOINT",
                    f"Facebook security/verification screen detected ({marker}). Automation paused safely.",
                )

        # Check for CAPTCHA / Challenge text without attempting any bypass
        body_snippet = ""
        try:
            body_snippet = (await page.locator("body").inner_text(timeout=4000))[:1200].lower()
        except Exception:
            pass

        if "confirm you're human" in body_snippet or "we suspended your account" in body_snippet:
            return (
                "PAUSED_CHECKPOINT",
                "Account challenge notice detected on screen. Manual user review required.",
            )

        cookies = await page.context.cookies(["https://www.facebook.com"])
        cookie_names = {c.get("name") for c in cookies}

        if "c_user" in cookie_names and "xs" in cookie_names and "/login" not in current_url:
            return ("HEALTHY", "Authenticated session verified (c_user & xs cookies active).")

        return ("NEEDS_LOGIN", "No active authenticated Facebook session cookie found.")

    async def check_account_health(self, account_id: int) -> dict[str, Any]:
        with db_session_scope() as db:
            account = db.query(FBAccount).filter(FBAccount.id == account_id).first()
            if not account:
                raise ValueError(f"Account {account_id} not found.")

            try:
                async with browser_profile_manager.open_account_context(account) as context:
                    page = context.pages[0] if context.pages else await context.new_page()
                    await page.goto(
                        "https://www.facebook.com/marketplace/",
                        wait_until="domcontentloaded",
                        timeout=45000,
                    )
                    await asyncio.sleep(2.5)
                    status, message = await self.inspect_page_security_state(page)
            except Exception as exc:
                status = "SESSION_ERROR"
                message = f"Browser verification error: {exc}"

            account.health_status = status
            account.last_health_check_at = datetime.now(timezone.utc)
            account.last_error = None if status == "HEALTHY" else message

            if status == "PAUSED_CHECKPOINT":
                push_service.send_push_broadcast(
                    title=f"Account Alert: {account.account_name}",
                    body=message,
                    tag=f"checkpoint-{account.id}",
                )

            ws_manager.emit(
                "INFO" if status == "HEALTHY" else "WARN",
                "FB_AUTH",
                f"Health check [{account.account_name}]: {status} — {message}",
                {"account_id": account.id, "status": status},
            )
            return {"account_id": account.id, "health_status": status, "message": message}

    async def launch_manual_login_session(self, account_id: int, wait_seconds: int = 180) -> dict[str, Any]:
        """
        Opens a visible headful Chromium window bound to the account's isolated profile
        so the user can sign in once naturally and persist session cookies.
        """
        with db_session_scope() as db:
            account = db.query(FBAccount).filter(FBAccount.id == account_id).first()
            if not account:
                raise ValueError(f"Account {account_id} not found.")

            ws_manager.emit(
                "INFO",
                "FB_AUTH",
                f"Opening visible browser window for '{account.account_name}' manual sign-in ({wait_seconds}s window)...",
            )

            async with browser_profile_manager.open_account_context(account, force_headful=True) as context:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")

                elapsed = 0
                status = "NEEDS_LOGIN"
                message = "Login window timed out before c_user cookie appeared."
                while elapsed < wait_seconds:
                    await asyncio.sleep(3)
                    elapsed += 3
                    status, message = await self.inspect_page_security_state(page)
                    if status == "HEALTHY":
                        break

                account.health_status = status
                account.last_health_check_at = datetime.now(timezone.utc)
                account.last_error = None if status == "HEALTHY" else message

            ws_manager.emit(
                "SUCCESS" if status == "HEALTHY" else "WARN",
                "FB_AUTH",
                f"Manual login finished for '{account.account_name}': {status}",
            )
            return {"account_id": account.id, "health_status": status, "message": message}


fb_authenticator = FacebookSessionAuthenticator()
