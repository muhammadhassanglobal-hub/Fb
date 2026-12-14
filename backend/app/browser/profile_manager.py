from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncGenerator
from urllib.parse import urlparse

from backend.app.config import PROFILES_DIR, settings
from backend.app.database import db_session_scope
from backend.app.models.account import FBAccount
from backend.app.notifications.ws_manager import ws_manager

DEFAULT_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)

STEALTH_INIT_JS = """
(() => {
  Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
  Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en', 'ur-PK'] });
  Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
  Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
  Object.defineProperty(navigator, 'deviceMemory', { get: () => 8 });
  Object.defineProperty(navigator, 'plugins', {
    get: () => [
      { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
      { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
      { name: 'Native Client', filename: 'internal-nacl-plugin', description: '' },
    ],
  });
  window.chrome = window.chrome || { runtime: {}, loadTimes: () => ({}), csi: () => ({}) };

  const origQuery = window.navigator.permissions && window.navigator.permissions.query;
  if (origQuery) {
    window.navigator.permissions.query = (parameters) => (
      parameters && parameters.name === 'notifications'
        ? Promise.resolve({ state: Notification.permission })
        : origQuery.call(window.navigator.permissions, parameters)
    );
  }

  try {
    const getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(param) {
      if (param === 37445) return 'Google Inc. (Intel)';
      if (param === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics Direct3D11 vs_5_0 ps_5_0)';
      return getParameter.call(this, param);
    };
  } catch (e) {}
})();
"""


@dataclass
class AccountBrowserSnapshot:
    id: int
    account_name: str
    profile_dir: str
    proxy_url: str | None
    user_agent: str | None
    cookies_json: str | None

    @classmethod
    def from_orm(cls, acc: FBAccount) -> "AccountBrowserSnapshot":
        return cls(
            id=acc.id,
            account_name=acc.account_name,
            profile_dir=acc.profile_dir,
            proxy_url=acc.proxy_url,
            user_agent=acc.user_agent,
            cookies_json=acc.cookies_json,
        )


class BrowserProfileManager:
    """
    Manages isolated persistent Chromium profiles per Facebook seller account
    with proxy isolation, cookie persistence, and hardened anti-detection stealth.
    """

    @staticmethod
    def resolve_profile_dir(account: FBAccount | AccountBrowserSnapshot) -> Path:
        p = Path(account.profile_dir)
        if not p.is_absolute():
            p = PROFILES_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    @staticmethod
    def parse_proxy(proxy_url: str | None) -> dict[str, str] | None:
        if not proxy_url or not proxy_url.strip():
            return None
        parsed = urlparse(proxy_url.strip())
        if not parsed.scheme or not parsed.hostname:
            return None
        server = f"{parsed.scheme}://{parsed.hostname}"
        if parsed.port:
            server += f":{parsed.port}"
        proxy_cfg: dict[str, str] = {"server": server}
        if parsed.username:
            proxy_cfg["username"] = parsed.username
        if parsed.password:
            proxy_cfg["password"] = parsed.password
        return proxy_cfg

    @staticmethod
    def normalize_cookies(raw_cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for ck in raw_cookies:
            name = ck.get("name")
            value = ck.get("value")
            if not name or value is None:
                continue
            domain = ck.get("domain") or ".facebook.com"
            same_site_raw = str(ck.get("sameSite", "None")).capitalize()
            if same_site_raw not in ("Strict", "Lax", "None"):
                same_site_raw = "None"
            entry: dict[str, Any] = {
                "name": str(name),
                "value": str(value),
                "domain": str(domain),
                "path": str(ck.get("path") or "/"),
                "secure": bool(ck.get("secure", True)),
                "httpOnly": bool(ck.get("httpOnly", False)),
                "sameSite": same_site_raw,
            }
            exp = ck.get("expirationDate") or ck.get("expires")
            if exp and float(exp) > 0:
                entry["expires"] = int(float(exp))
            normalized.append(entry)
        return normalized

    @staticmethod
    def _persist_cookies_to_db(account_id: int, fresh_cookies: list[dict[str, Any]]) -> None:
        try:
            with db_session_scope() as db:
                acc = db.query(FBAccount).filter(FBAccount.id == account_id).first()
                if acc:
                    acc.cookies_json = json.dumps(fresh_cookies)
        except Exception:
            pass

    @asynccontextmanager
    async def open_account_context(
        self,
        account: FBAccount | AccountBrowserSnapshot,
        force_headful: bool = False,
    ) -> AsyncGenerator[Any, None]:
        from playwright.async_api import async_playwright

        profile_path = self.resolve_profile_dir(account)
        headless = False if force_headful else settings.PLAYWRIGHT_HEADLESS
        proxy_cfg = self.parse_proxy(account.proxy_url)

        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--no-default-browser-check",
            "--disable-dev-shm-usage",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--window-size=1366,860",
        ]

        ws_manager.emit(
            "INFO",
            "BROWSER_PROFILE",
            f"Launching isolated profile for '{account.account_name}' (headless={headless})",
            {"account_id": account.id, "proxy": bool(proxy_cfg)},
        )

        async with async_playwright() as pw:
            context = await pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_path),
                headless=headless,
                proxy=proxy_cfg,  # type: ignore[arg-type]
                user_agent=account.user_agent or DEFAULT_DESKTOP_UA,
                viewport={"width": 1366, "height": 860},
                locale="en-US",
                timezone_id=settings.TIMEZONE,
                args=launch_args,
            )
            try:
                await context.add_init_script(STEALTH_INIT_JS)
                if account.cookies_json:
                    try:
                        saved_cookies = self.normalize_cookies(json.loads(account.cookies_json))
                        if saved_cookies:
                            await context.add_cookies(saved_cookies)
                    except Exception as exc:
                        ws_manager.emit("WARN", "BROWSER_PROFILE", f"Cookie restore skipped: {exc}")

                yield context

                try:
                    fresh_cookies = await context.cookies(["https://www.facebook.com"])
                    if fresh_cookies:
                        if isinstance(account, FBAccount):
                            account.cookies_json = json.dumps(fresh_cookies)
                        else:
                            self._persist_cookies_to_db(account.id, fresh_cookies)
                except Exception:
                    pass
            finally:
                await context.close()


browser_profile_manager = BrowserProfileManager()
