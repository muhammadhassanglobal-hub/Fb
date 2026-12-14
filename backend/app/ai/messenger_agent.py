from __future__ import annotations

import re
from typing import Any

from backend.app.ai.llm_router import llm_router

PHONE_REGEX = re.compile(r"(?:\+92|0092|92|0)?3\d{2}[-\s]?\d{7}\b|\+?\d{10,14}\b")
PRICE_OFFER_REGEX = re.compile(r"\b(\d{3,8})\b")


class MessengerAutoResponderAI:
    """
    Handles buyer Messenger inquiries via OpenRouter / Gemini / OpenAI / Ollama:
    - Replies naturally to 'Is this still available?' with recent conversation context
    - Enforces strict min_negotiation_price floor on buyer price offers
    - Extracts buyer phone number, city & delivery address for COD order alerts
    """

    @staticmethod
    def extract_phone(text: str) -> str | None:
        match = PHONE_REGEX.search(text)
        return match.group(0).strip() if match else None

    @staticmethod
    def extract_price_offer(text: str, listed_price: float) -> float | None:
        lower = text.lower()
        offer_cues = ("final", "offer", "last", "lagao", "de do", "mein", "price", "rate", "kardo", "rs", "pkr")
        if not any(cue in lower for cue in offer_cues) and not text.strip().isdigit():
            return None

        for match in PRICE_OFFER_REGEX.findall(text.replace(",", "")):
            val = float(match)
            if listed_price > 0 and (listed_price * 0.2) <= val <= (listed_price * 1.2):
                return val
        return None

    def analyze_and_reply(
        self,
        buyer_name: str,
        buyer_message: str,
        product_title: str,
        listed_price: float,
        min_price: float,
        currency: str = "PKR",
        cod_available: bool = True,
        is_in_stock: bool = True,
        conversation_history: str = "",
    ) -> dict[str, Any]:
        phone = self.extract_phone(buyer_message)
        offered_price = self.extract_price_offer(buyer_message, listed_price)

        if not is_in_stock:
            return {
                "intent": "OUT_OF_STOCK",
                "offered_price": offered_price,
                "extracted_phone": phone,
                "extracted_city": None,
                "extracted_address": None,
                "is_serious_lead": False,
                "requires_human_attention": False,
                "reply_text": (
                    f"Salam {buyer_name}! Yeh item abhi sold out ho chuka hai. "
                    "Naya stock aate hi hum aap ko update kar denge. Shukriya!"
                ),
            }

        effective_floor = min_price if min_price > 0 else round(listed_price * 0.90, 0)

        system_prompt = (
            "You are a polite, sharp human seller on Facebook Marketplace replying in natural Roman Urdu "
            "(or English if the buyer writes purely formal English). Follow STRICT guardrails:\n"
            f"1. Product: {product_title} | Listed Price: {currency} {listed_price:,.0f} | "
            f"STRICT MINIMUM FLOOR: {currency} {effective_floor:,.0f}.\n"
            "2. NEVER accept an offer below the minimum floor; counter politely at or slightly above the floor.\n"
            "3. Ask serious buyers for their Name, Complete Delivery Address, City, and Active Mobile Number for COD.\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "intent": "AVAILABILITY | PRICE_NEGOTIATION | COD_DELIVERY | ORDER_CONFIRMATION | OTHER",\n'
            '  "extracted_city": "city name if buyer mentioned a city else null",\n'
            '  "extracted_address": "address string if buyer shared address else null",\n'
            '  "is_serious_lead": boolean,\n'
            '  "requires_human_attention": boolean,\n'
            '  "reply_text": "short human-like reply (1-3 sentences)"\n'
            "}"
        )

        user_prompt = f"Buyer ({buyer_name}) latest message: {buyer_message}"
        if conversation_history:
            user_prompt = f"Recent chat history:\n{conversation_history}\n\n{user_prompt}"

        parsed, _ = llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

        if parsed and parsed.get("reply_text"):
            reply_text = str(parsed["reply_text"])
            if offered_price is not None and offered_price < effective_floor:
                counter_price = round((listed_price + effective_floor) / 2.0, -1)
                counter_price = max(counter_price, effective_floor)
                reply_text = (
                    f"Salam {buyer_name} bhai! {currency} {offered_price:,.0f} mein possible nahi ho sakay ga. "
                    f"Aap ke liye final special discount price {currency} {counter_price:,.0f} ho jaye gi. "
                    "Order confirm karne ke liye apna City, Address aur Phone Number bhej dein."
                )

            addr = parsed.get("extracted_address")
            city = parsed.get("extracted_city")
            serious = bool(parsed.get("is_serious_lead")) or bool(phone) or bool(addr)
            return {
                "intent": str(parsed.get("intent") or "AVAILABILITY"),
                "offered_price": offered_price,
                "extracted_phone": phone,
                "extracted_city": str(city) if city else None,
                "extracted_address": str(addr) if addr else None,
                "is_serious_lead": serious,
                "requires_human_attention": bool(parsed.get("requires_human_attention")) or serious,
                "reply_text": reply_text,
            }

        # Deterministic human-like fallback rules
        msg_lower = buyer_message.lower()
        address_guess = None
        if any(k in msg_lower for k in ("house", "street", "block", "phase", "town", "colony", "road", "mohalla", "chak")):
            address_guess = buyer_message.strip()

        if phone or address_guess:
            return {
                "intent": "ORDER_CONFIRMATION",
                "offered_price": offered_price,
                "extracted_phone": phone,
                "extracted_city": None,
                "extracted_address": address_guess,
                "is_serious_lead": True,
                "requires_human_attention": True,
                "reply_text": (
                    f"Bohat shukriya {buyer_name}! Aap ki details note kar li gayi hain. "
                    "Hamari team abhi call/message kar ke aap ka order dispatch confirm karti hai."
                ),
            }

        if offered_price is not None:
            if offered_price >= effective_floor:
                return {
                    "intent": "PRICE_NEGOTIATION",
                    "offered_price": offered_price,
                    "extracted_phone": None,
                    "extracted_city": None,
                    "extracted_address": None,
                    "is_serious_lead": True,
                    "requires_human_attention": True,
                    "reply_text": (
                        f"Done {buyer_name}! {currency} {offered_price:,.0f} mein deal final karte hain. "
                        "Apna mukammal Delivery Address, City aur Mobile Number bhej dein taake parcel book kar dein."
                    ),
                }
            counter = max(effective_floor, round((listed_price + effective_floor) / 2.0, 0))
            return {
                "intent": "PRICE_NEGOTIATION",
                "offered_price": offered_price,
                "extracted_phone": None,
                "extracted_city": None,
                "extracted_address": None,
                "is_serious_lead": False,
                "requires_human_attention": False,
                "reply_text": (
                    f"Salam {buyer_name}! {currency} {offered_price:,.0f} bohat kam hai, original A+ quality hai. "
                    f"Aap ke liye bilkul final {currency} {counter:,.0f} lag jayenge. Bataiye book kar dein?"
                ),
            }

        if any(k in msg_lower for k in ("cod", "delivery", "cash on delivery", "courier", "bhej")):
            cod_msg = (
                "Jee bilkul! Pure Pakistan mein Cash on Delivery (COD) available hai."
                if cod_available
                else "Local delivery aur pickup available hai."
            )
            return {
                "intent": "COD_DELIVERY",
                "offered_price": None,
                "extracted_phone": None,
                "extracted_city": None,
                "extracted_address": None,
                "is_serious_lead": False,
                "requires_human_attention": False,
                "reply_text": f"Salam {buyer_name}! {cod_msg} Apna City aur Phone Number share kar dein.",
            }

        return {
            "intent": "AVAILABILITY",
            "offered_price": None,
            "extracted_phone": None,
            "extracted_city": None,
            "extracted_address": None,
            "is_serious_lead": False,
            "requires_human_attention": False,
            "reply_text": (
                f"Jee {buyer_name}, yeh {product_title} bilkul available hai ({currency} {listed_price:,.0f})! "
                "Aap kis shehar (city) se hain? Cash on Delivery ya local pickup dono mil jayenge."
            ),
        }


messenger_ai_agent = MessengerAutoResponderAI()
