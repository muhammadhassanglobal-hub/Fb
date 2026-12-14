from __future__ import annotations

from backend.app.ai.llm_router import llm_router
from backend.app.schemas.product_schema import GeneratedCopyOutput, VisionAnalysisOutput


class MarketplaceCopywriter:
    """
    Generates High-CTR Facebook Marketplace SEO Titles, 3 structured persuasive descriptions
    (Roman Urdu, English, Urdu script) with COD/delivery/warranty & CTA, and 20 high-search tags.
    """

    def generate_copy(
        self,
        vision: VisionAnalysisOutput,
        price: float,
        currency: str = "PKR",
        title_hint: str = "",
        cod_available: bool = True,
        delivery_details: str = "Cash on Delivery (COD) all over Pakistan & fast local delivery",
        warranty_details: str = "7-Day Checking Warranty",
        target_city: str = "Pakistan",
    ) -> GeneratedCopyOutput:
        system_prompt = (
            "You are a high-converting Facebook Marketplace SEO Copywriter for South Asia & global social commerce. "
            "Write buyer-focused, honest, click-worthy Marketplace copy and output ONLY valid JSON:\n"
            "{\n"
            '  "seo_title": "Keyword-rich FB Marketplace title under 92 chars (Brand + Model + Key Spec + Condition)",\n'
            '  "description_roman_urdu": "Persuasive Roman Urdu listing with hook, bullet specs, COD/delivery, warranty & Messenger CTA",\n'
            '  "description_english": "Persuasive English listing with hook, bullet specs, COD/delivery, warranty & Messenger CTA",\n'
            '  "description_urdu": "Persuasive Urdu script listing with bullet specs, COD/delivery, warranty & Messenger CTA",\n'
            '  "tags": ["exactly 20 high-search lowercase buyer keywords without # symbol"]\n'
            "}"
        )

        user_prompt = (
            f"Brand: {vision.brand}\n"
            f"Model: {vision.model}\n"
            f"Title Hint: {title_hint}\n"
            f"Color: {vision.color}\n"
            f"Condition: {vision.condition}\n"
            f"Category: {vision.marketplace_category}\n"
            f"Price: {currency} {price:,.0f}\n"
            f"Primary City: {target_city}\n"
            f"Key Features: {', '.join(vision.key_features)}\n"
            f"COD Available: {'Yes' if cod_available else 'No'}\n"
            f"Delivery Info: {delivery_details}\n"
            f"Warranty Info: {warranty_details}\n"
            "Return strict JSON with seo_title, description_roman_urdu, description_english, description_urdu, and 20 tags."
        )

        parsed, _provider = llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

        if parsed and parsed.get("seo_title"):
            tags = [str(t).lstrip("#").strip().lower() for t in (parsed.get("tags") or []) if str(t).strip()]
            tags = self._pad_to_twenty_tags(tags, vision, target_city, cod_available)
            return GeneratedCopyOutput(
                seo_title=str(parsed["seo_title"])[:98],
                description_roman_urdu=str(parsed.get("description_roman_urdu") or ""),
                description_english=str(parsed.get("description_english") or ""),
                description_urdu=str(parsed.get("description_urdu") or ""),
                tags=tags[:20],
            )

        # Deterministic high-converting copy builder
        core_name = title_hint.strip() if title_hint.strip() else f"{vision.brand} {vision.model}".strip()
        cod_badge = " | COD Available" if cod_available else ""
        seo_title = f"{core_name} ({vision.condition}) - {vision.color}{cod_badge}"[:95]

        bullets_ru = "\n".join(f"• {feat}" for feat in vision.key_features) or f"• Brand: {vision.brand} ({vision.condition})"
        bullets_en = bullets_ru

        cod_line_ru = (
            f"🚚 Delivery: {delivery_details} (Parcel khol kar ya check kar ke tasalli karein)."
            if cod_available
            else f"🚚 Delivery / Pickup: {delivery_details}"
        )

        desc_roman_urdu = (
            f"🔥 {core_name} — Behtareen Quality aur Munasib Qeemat ({currency} {price:,.0f})!\n\n"
            f"Agar aap original aur reliable {core_name} talash kar rahe hain toh yeh listing aap ke liye hai.\n\n"
            f"✨ Key Features & Details:\n"
            f"{bullets_ru}\n"
            f"• Color / Finish: {vision.color}\n"
            f"• Condition: {vision.condition}\n\n"
            f"{cod_line_ru}\n"
            f"🛡️ Warranty: {warranty_details}\n\n"
            f"📩 Order book karne ya mazeed details ke liye abhi Messenger par apna Naam, City aur Phone Number message karein — limited stock available hai!"
        )

        desc_english = (
            f"🔥 {core_name} — {vision.condition} | {currency} {price:,.0f}\n\n"
            f"Upgrade with a verified {core_name} ready for immediate dispatch or local pickup.\n\n"
            f"✨ Key Specifications:\n"
            f"{bullets_en}\n"
            f"• Color / Finish: {vision.color}\n"
            f"• Condition: {vision.condition}\n\n"
            f"🚚 Shipping & Payment: {delivery_details}\n"
            f"🛡️ Peace of Mind: {warranty_details}\n\n"
            f"📩 Message right now on Messenger with your City & Contact Number to reserve yours before stock runs out!"
        )

        desc_urdu = (
            f"🌟 {core_name} — شاندار کوالٹی اور مناسب قیمت ({currency} {price:,.0f})\n\n"
            f"✨ اہم خصوصیات:\n"
            f"{bullets_en}\n"
            f"• کلر: {vision.color} | کنڈیشن: {vision.condition}\n\n"
            f"🚚 ڈیلیوری: پورے پاکستان میں کیش آن ڈیلیوری (COD) اور لوکل ڈیلیوری دستیاب ہے۔\n"
            f"🛡️ وارنٹی: {warranty_details}\n\n"
            f"📩 آرڈر بک کرنے یا مزید معلومات کے لیے ابھی میسنجر پر اپنا نام، شہر اور فون نمبر بھیجیں!"
        )

        tags = self._pad_to_twenty_tags([], vision, target_city, cod_available, core_name)
        return GeneratedCopyOutput(
            seo_title=seo_title,
            description_roman_urdu=desc_roman_urdu,
            description_english=desc_english,
            description_urdu=desc_urdu,
            tags=tags[:20],
        )

    @staticmethod
    def _pad_to_twenty_tags(
        seed_tags: list[str],
        vision: VisionAnalysisOutput,
        target_city: str,
        cod_available: bool,
        core_name: str = "",
    ) -> list[str]:
        city_clean = target_city.split(",")[0].strip().lower()
        candidates = list(seed_tags) + [
            vision.brand.lower(),
            vision.model.lower(),
            f"{vision.brand} {vision.model}".lower().strip(),
            core_name.lower().strip(),
            vision.marketplace_category.lower(),
            vision.color.lower(),
            vision.condition.lower(),
            f"{city_clean} marketplace",
            f"buy in {city_clean}",
            "cash on delivery" if cod_available else "local pickup",
            "cod pakistan",
            "best price",
            "urgent sale",
            "original quality",
            "verified seller",
            "fast delivery",
            "wholesale rate",
            "online shopping pakistan",
            "top rated",
            "limited stock",
            "discount deal",
            "home delivery",
            "warranty included",
            "genuine product",
        ]
        unique: list[str] = []
        for item in candidates:
            cleaned = " ".join(item.replace("#", "").split())[:35]
            if cleaned and len(cleaned) >= 2 and cleaned not in unique:
                unique.append(cleaned)
            if len(unique) >= 20:
                break
        while len(unique) < 20:
            unique.append(f"deal {len(unique) + 1}")
        return unique[:20]


copywriter_engine = MarketplaceCopywriter()
