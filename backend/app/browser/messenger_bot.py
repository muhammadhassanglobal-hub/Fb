from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any

from backend.app.ai.messenger_agent import messenger_ai_agent
from backend.app.browser.fb_authenticator import fb_authenticator
from backend.app.browser.human_simulator import human_sim
from backend.app.browser.profile_manager import AccountBrowserSnapshot, browser_profile_manager
from backend.app.config import ERROR_SNAPSHOTS_DIR
from backend.app.database import db_session_scope
from backend.app.models.account import FBAccount
from backend.app.models.inquiry import BuyerInquiry
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.models.task_log import SystemSetting
from backend.app.notifications.web_push import push_service
from backend.app.notifications.ws_manager import ws_manager

TIMESTAMP_ONLY_RE = re.compile(
    r"^(?:\d+\s*[smhdw]|just now|yesterday|today|active now|sent|seen|delivered|"
    r"(?:mon|tue|wed|thu|fri|sat|sun)(?:\s+\d{1,2}:\d{2}\s*(?:am|pm)?)?|\d{1,2}:\d{2}\s*(?:am|pm)?)$",
    re.IGNORECASE,
)


class MarketplaceMessengerBot:
    """
    Production-hardened Facebook Marketplace Messenger Auto-Responder:
    - Uses short DB transactions so SQLite never locks during browser polling
    - Dismisses/detects Messenger E2EE PIN popups safely
    - Opens each chat and reads ACTUAL message bubbles (never sidebar timestamps)
    - Detects whether the last message is from the buyer vs seller
    - Matches the exact Marketplace listing from the chat header text
    - Deduplicates replies via SHA-256 hash so buyers are NEVER spammed twice
    - Calls OpenRouter/LLM asynchronously without blocking the event loop
    """

    @staticmethod
    def is_auto_responder_enabled() -> bool:
        with db_session_scope() as db:
            row = db.query(SystemSetting).filter(SystemSetting.key == "auto_responder_enabled").first()
            return (row.value.lower() == "true") if row else True

    @staticmethod
    def _compute_msg_hash(thread_id: str, message_text: str) -> str:
        clean_msg = re.sub(r"\s+", " ", message_text.strip().lower())
        norm = f"{thread_id}::{clean_msg}"
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    @staticmethod
    async def _handle_e2ee_or_pin_modal(page: Any) -> bool:
        """
        Handles Messenger End-to-End Encryption restore/PIN popups.
        Returns False if a mandatory PIN blocks reading messages, True otherwise.
        """
        try:
            body_low = (await page.locator("body").inner_text(timeout=3000))[:1500].lower()
            if "enter your pin" in body_low or "restore your chat history" in body_low:
                for btn_name in ("Don't restore", "Not now", "Skip", "Close"):
                    btn = page.get_by_role("button", name=btn_name, exact=False).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click(timeout=2000)
                        await asyncio.sleep(0.8)
                        return True
                return False
        except Exception:
            pass
        return True

    @staticmethod
    async def _extract_chat_header_and_messages(page: Any) -> dict[str, Any]:
        """
        Reads the currently opened Messenger chat inside div[role='main'] using in-page JS:
        - Extracts buyer name & Marketplace listing title from the chat header
        - Extracts the latest 6 real message bubbles and classifies each as 'buyer' or 'seller'
          based on horizontal alignment relative to the chat container center + aria labels.
        """
        js_extract = """
        () => {
          const main = document.querySelector("div[role='main']") || document.body;
          const mainRect = main.getBoundingClientRect();
          const centerX = mainRect.left + (mainRect.width / 2);

          // 1. Extract Marketplace listing title if linked in chat header
          let listingTitle = "";
          const itemLinks = Array.from(main.querySelectorAll("a[href*='/marketplace/item/']"));
          for (const a of itemLinks) {
            const t = (a.innerText || "").trim();
            if (t.length >= 4) {
              listingTitle = t.split("\\n")[0].trim();
              break;
            }
          }

          // 2. Extract buyer name from header h2/h3/span
          let buyerName = "";
          const headerEl = main.querySelector("h2, h3, a[role='link'] span[dir='auto']");
          if (headerEl && headerEl.innerText) {
            buyerName = headerEl.innerText.trim().split("\\n")[0];
          }

          // 3. Extract actual message bubbles inside the message list
          const rows = Array.from(main.querySelectorAll("div[role='row'], div[data-scope='messages_table'] div[dir='auto']"));
          const messages = [];
          const seen = new Set();

          for (const row of rows) {
            const textNodes = Array.from(row.querySelectorAll("div[dir='auto'], span[dir='auto']"));
            const targets = textNodes.length ? textNodes : [row];
            for (const el of targets) {
              const txt = (el.innerText || "").trim();
              if (!txt || txt.length > 1500) continue;
              const rect = el.getBoundingClientRect();
              if (rect.width < 10 || rect.height < 10) continue;
              // Skip header area (top 110px of main) and bottom composer area
              if (rect.top < mainRect.top + 95 || rect.bottom > mainRect.bottom - 55) continue;

              const key = `${Math.round(rect.top)}:${txt.slice(0, 40)}`;
              if (seen.has(key)) continue;
              seen.add(key);

              const rowAria = (row.getAttribute("aria-label") || "").toLowerCase();
              const rowText = (row.innerText || "").toLowerCase();
              const bubbleCenter = rect.left + (rect.width / 2);
              const isSeller =
                rowAria.includes("you sent") ||
                rowText.startsWith("you sent") ||
                bubbleCenter > (centerX + 35);

              messages.push({
                sender: isSeller ? "seller" : "buyer",
                text: txt,
                top: Math.round(rect.top),
              });
            }
          }

          messages.sort((a, b) => a.top - b.top);
          return {
            buyerName,
            listingTitle,
            messages: messages.slice(-8),
          };
        }
        """
        try:
            data = await page.evaluate(js_extract)
            cleaned_msgs = []
            for m in data.get("messages") or []:
                txt = str(m.get("text") or "").strip()
                if not txt or TIMESTAMP_ONLY_RE.match(txt):
                    continue
                if txt.lower() in ("you sent", "marketplace", "view listing", "rate buyer", "mark as sold"):
                    continue
                cleaned_msgs.append({"sender": m.get("sender", "buyer"), "text": txt})
            data["messages"] = cleaned_msgs
            return data
        except Exception:
            return {"buyerName": "", "listingTitle": "", "messages": []}

    @staticmethod
    def _match_listing_from_catalog(
        header_title: str, catalog: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        if not catalog:
            return None
        if not header_title:
            return catalog[0]

        h_low = header_title.lower().strip()
        best_item = None
        best_score = 0.0
        for item in catalog:
            t_low = (item["final_title"] or "").lower().strip()
            if not t_low:
                continue
            if h_low in t_low or t_low in h_low:
                return item
            score = SequenceMatcher(None, h_low, t_low).ratio()
            if score > best_score:
                best_score = score
                best_item = item

        return best_item if best_score >= 0.42 else catalog[0]

    async def poll_account_inbox(self, account_id: int) -> dict[str, Any]:
        if not self.is_auto_responder_enabled():
            return {"account_id": account_id, "processed": 0, "status": "auto_responder_disabled"}

        # STEP 1: Short DB read — snapshot account, active listings, and existing inquiry hashes
        with db_session_scope() as db:
            account = db.query(FBAccount).filter(FBAccount.id == account_id).first()
            if not account or not account.is_active or account.health_status != "HEALTHY":
                return {"account_id": account_id, "processed": 0, "status": "account_not_ready"}

            acc_snap = AccountBrowserSnapshot.from_orm(account)

            active_listings = (
                db.query(MarketplaceListing)
                .filter(
                    MarketplaceListing.account_id == account.id,
                    MarketplaceListing.status == "ACTIVE",
                )
                .order_by(MarketplaceListing.published_at.desc())
                .all()
            )
            catalog: list[dict[str, Any]] = []
            for lst in active_listings:
                prod = db.query(MasterProduct).filter(MasterProduct.id == lst.product_id).first()
                catalog.append(
                    {
                        "listing_id": lst.id,
                        "final_title": lst.final_title,
                        "listed_price": lst.listed_price,
                        "min_price": prod.min_negotiation_price if prod else 0.0,
                        "currency": prod.currency if prod else "PKR",
                        "cod_available": prod.cod_available if prod else True,
                        "is_in_stock": prod.is_in_stock if prod else True,
                    }
                )

            existing_inquiries = (
                db.query(BuyerInquiry).filter(BuyerInquiry.account_id == account.id).all()
            )
            replied_hash_map = {
                inq.messenger_thread_id: inq.last_replied_message_hash
                for inq in existing_inquiries
                if inq.last_replied_message_hash
            }

        # STEP 2: Playwright Inbox Poll (zero open DB sessions)
        replied_count = 0
        leads_captured = 0
        skipped_already_replied = 0
        updates_to_persist: list[dict[str, Any]] = []

        try:
            async with browser_profile_manager.open_account_context(acc_snap) as context:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(
                    "https://www.facebook.com/marketplace/inbox",
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                await human_sim.random_pause(2.8, 4.2)

                sec_status, sec_msg = await fb_authenticator.inspect_page_security_state(page)
                if sec_status != "HEALTHY":
                    with db_session_scope() as db:
                        acc = db.query(FBAccount).filter(FBAccount.id == acc_snap.id).first()
                        if acc:
                            acc.health_status = sec_status
                            acc.last_error = sec_msg
                    return {"account_id": account_id, "processed": 0, "status": sec_msg}

                pin_ok = await self._handle_e2ee_or_pin_modal(page)
                if not pin_ok:
                    ws_manager.emit(
                        "WARN",
                        "MESSENGER_BOT",
                        f"Messenger E2EE PIN prompt detected on '{acc_snap.account_name}'. Enter PIN manually once in headful browser.",
                    )
                    return {"account_id": account_id, "processed": 0, "status": "E2EE_PIN_REQUIRED"}

                threads = page.locator(
                    "div[role='navigation'] a[href*='/messages/t/'], "
                    "div[role='grid'] div[role='row'], "
                    "a[href*='/messages/t/']"
                )
                total_threads = min(await threads.count(), 8)

                for idx in range(total_threads):
                    row_loc = threads.nth(idx)
                    try:
                        preview_txt = (await row_loc.inner_text(timeout=2500)).strip()
                    except Exception:
                        continue
                    if not preview_txt or "You:" in preview_txt:
                        continue

                    await human_sim.human_click(page, row_loc)
                    await human_sim.random_pause(1.8, 3.0)
                    await self._handle_e2ee_or_pin_modal(page)

                    thread_url = page.url
                    thread_id = thread_url.rstrip("/").split("/")[-1] or f"thread_{acc_snap.id}_{idx}"
                    chat_data = await self._extract_chat_header_and_messages(page)
                    messages = chat_data.get("messages") or []

                    if not messages:
                        continue

                    # Never reply if the latest actual message in the chat was sent by us (the seller)
                    latest_msg = messages[-1]
                    if latest_msg.get("sender") == "seller":
                        skipped_already_replied += 1
                        continue

                    last_buyer_msg = latest_msg["text"]
                    msg_hash = self._compute_msg_hash(thread_id, last_buyer_msg)

                    # Strict SHA-256 deduplication check
                    if replied_hash_map.get(thread_id) == msg_hash:
                        skipped_already_replied += 1
                        continue

                    preview_lines = [ln.strip() for ln in preview_txt.splitlines() if ln.strip()]
                    buyer_name = chat_data.get("buyerName") or (preview_lines[0] if preview_lines else "Buyer")
                    matched = self._match_listing_from_catalog(chat_data.get("listingTitle", ""), catalog)

                    history_lines = [
                        f"{'Seller' if m['sender'] == 'seller' else buyer_name}: {m['text']}"
                        for m in messages[-5:]
                    ]

                    # Non-blocking async LLM call via asyncio.to_thread
                    ai_decision = await asyncio.to_thread(
                        messenger_ai_agent.analyze_and_reply,
                        buyer_name=buyer_name,
                        buyer_message=last_buyer_msg,
                        product_title=matched["final_title"] if matched else "Marketplace Item",
                        listed_price=matched["listed_price"] if matched else 0.0,
                        min_price=matched["min_price"] if matched else 0.0,
                        currency=matched["currency"] if matched else "PKR",
                        cod_available=matched["cod_available"] if matched else True,
                        is_in_stock=matched["is_in_stock"] if matched else True,
                        conversation_history="\n".join(history_lines),
                    )

                    msg_box = page.locator(
                        "div[role='textbox'][contenteditable='true'], "
                        "div[aria-label='Message'][contenteditable='true']"
                    ).first
                    sent_ok = False
                    if await msg_box.count() > 0 and await msg_box.is_visible():
                        await human_sim.human_type(
                            page,
                            msg_box,
                            ai_decision["reply_text"],
                            clear_first=False,
                        )
                        await page.keyboard.press("Enter")
                        await human_sim.random_pause(1.2, 2.0)

                        # Verify message box cleared; if not, try clicking Send button
                        remaining_txt = (await msg_box.inner_text(timeout=2000)).strip()
                        if remaining_txt:
                            send_btn = page.locator(
                                "div[aria-label='Press enter to send'], button[aria-label='Send']"
                            ).first
                            if await send_btn.count() > 0 and await send_btn.is_visible():
                                await human_sim.human_click(page, send_btn)
                                await human_sim.random_pause(1.0, 1.8)
                                remaining_txt = (await msg_box.inner_text(timeout=2000)).strip()

                        if not remaining_txt:
                            sent_ok = True
                            replied_count += 1
                            replied_hash_map[thread_id] = msg_hash

                    updates_to_persist.append(
                        {
                            "thread_id": thread_id,
                            "thread_url": thread_url,
                            "buyer_name": buyer_name,
                            "last_buyer_msg": last_buyer_msg,
                            "msg_hash": msg_hash if sent_ok else None,
                            "listing_id": matched["listing_id"] if matched else None,
                            "ai_decision": ai_decision,
                            "sent_ok": sent_ok,
                        }
                    )

        except Exception as exc:
            ws_manager.emit("WARN", "MESSENGER_BOT", f"Inbox poll error on '{acc_snap.account_name}': {exc}")
            return {"account_id": account_id, "replied": replied_count, "error": str(exc)}

        # STEP 3: Short DB write to persist replies & leads
        if updates_to_persist:
            with db_session_scope() as db:
                for upd in updates_to_persist:
                    ai_dec = upd["ai_decision"]
                    inquiry_rec = (
                        db.query(BuyerInquiry)
                        .filter(
                            BuyerInquiry.account_id == account_id,
                            BuyerInquiry.messenger_thread_id == upd["thread_id"],
                        )
                        .first()
                    )
                    if not inquiry_rec:
                        inquiry_rec = BuyerInquiry(
                            listing_id=upd["listing_id"],
                            account_id=account_id,
                            messenger_thread_id=upd["thread_id"],
                            thread_url=upd["thread_url"],
                            buyer_name=upd["buyer_name"],
                            last_buyer_message=upd["last_buyer_msg"],
                        )
                        db.add(inquiry_rec)
                        if upd["listing_id"]:
                            lst = db.query(MarketplaceListing).filter(MarketplaceListing.id == upd["listing_id"]).first()
                            if lst:
                                lst.inquiries_count += 1

                    inquiry_rec.last_buyer_message = upd["last_buyer_msg"]
                    inquiry_rec.detected_intent = ai_dec["intent"]
                    inquiry_rec.offered_price = ai_dec["offered_price"]
                    if ai_dec.get("extracted_phone"):
                        inquiry_rec.extracted_phone = ai_dec["extracted_phone"]
                    if ai_dec.get("extracted_city"):
                        inquiry_rec.extracted_city = ai_dec["extracted_city"]
                    if ai_dec.get("extracted_address"):
                        inquiry_rec.extracted_address = ai_dec["extracted_address"]
                    inquiry_rec.auto_reply_sent = upd["sent_ok"]
                    inquiry_rec.auto_reply_text = ai_dec["reply_text"]
                    if upd["msg_hash"]:
                        inquiry_rec.last_replied_message_hash = upd["msg_hash"]
                        inquiry_rec.last_replied_at = datetime.now(timezone.utc)
                    inquiry_rec.is_serious_lead = ai_dec["is_serious_lead"]
                    inquiry_rec.requires_human_attention = ai_dec["requires_human_attention"]

                    if ai_dec["is_serious_lead"]:
                        leads_captured += 1
                        push_service.send_push_broadcast(
                            title=f"Hot Buyer Lead: {upd['buyer_name']}",
                            body=(
                                f"Phone: {ai_dec.get('extracted_phone') or 'In chat'} | "
                                f"Msg: {upd['last_buyer_msg'][:70]}"
                            ),
                            tag=f"lead-{upd['thread_id']}",
                        )

        return {
            "account_id": account_id,
            "replied": replied_count,
            "skipped_already_replied": skipped_already_replied,
            "serious_leads_captured": leads_captured,
        }


messenger_bot = MarketplaceMessengerBot()
