from __future__ import annotations

import random
from typing import Any

from backend.app.ai.llm_router import llm_router

TITLE_ANGLES = [
    "Trusted Local {kw} in {city} | Fast Same-Day Service",
    "Top-Rated {kw} ({city}) — Affordable & Reliable",
    "Professional {kw} Near {city} | Free Estimate",
    "24/7 {kw} Specialist — {city} & Nearby Areas",
    "Licensed & Insured {kw} Services | {city}",
    "Same-Day {kw} Help in {city} — Quality Guaranteed",
    "Best Value {kw} in {city} | Book Today",
    "Experienced {kw} Pro — Serving {city} Homes & Offices",
    "Affordable {kw} Repair & Setup — {city}",
    "On-Time Local {kw} | {city} Priority Booking",
    "Reliable {kw} Solutions in {city} — No Hidden Fees",
    "Expert {kw} Technician Available in {city}",
    "Quick Response {kw} — {city} Weekend & Weekday",
    "5-Star {kw} Service for {city} Residents",
    "Complete {kw} Package in {city} — Satisfaction First",
]

OPENERS = [
    "Need dependable {kw} support in {city}? Our local team delivers clean, on-time results.",
    "Looking for a reliable {kw} in {city}? Get transparent pricing and fast turnaround today.",
    "Upgrade or fix your space in {city} with experienced {kw} professionals you can trust.",
    "Serving {city} homeowners and businesses with fast, stress-free {kw} solutions.",
    "Skip the guesswork in {city} — book a vetted {kw} specialist with upfront rates.",
    "Fast, friendly, and detail-focused {kw} available across {city} and surrounding neighborhoods.",
]

CTAS = [
    "Message us directly on Facebook Marketplace with your {city} ZIP code for a fast quote!",
    "Send a quick message now to lock in your preferred time slot in {city}.",
    "Inbox your project details or phone number for a free, no-obligation estimate in {city}.",
    "Tap Message to check today's availability in {city} — same-day slots open!",
]


def generate_unique_batch_variants(
    seed_keyword: str,
    category: str,
    price: float,
    currency: str,
    cities: list[str],
    notes: str = "",
    language_choice: str = "ENGLISH",
) -> list[dict[str, Any]]:
    """
    Generates N completely unique SEO-friendly titles and descriptions (e.g., 30 tabs = 30 distinct
    titles, 30 distinct descriptions, 30 distinct locations) for worldwide Marketplace campaigns.
    """
    kw = " ".join(seed_keyword.strip().split()) or "Handyman"
    total = len(cities)

    # Attempt AI batch generation first when Gemini / OpenAI / Ollama key is configured
    system_prompt = (
        "You are a Worldwide Facebook Marketplace SEO Expert. Given a 1-word or short seed keyword "
        f"and {total} target cities, generate {total} COMPLETELY UNIQUE high-converting SEO titles "
        "(under 90 chars each) and unique persuasive descriptions (with bullet points & local CTA). "
        'Return ONLY JSON: {"items": [{"city": "...", "title": "...", "description": "..."}]}'
    )
    user_prompt = (
        f"Seed Keyword: {kw}\n"
        f"Category: {category}\n"
        f"Price: {currency} {price:,.0f}\n"
        f"Language: {language_choice}\n"
        f"Additional Notes: {notes or 'Fast, reliable, transparent pricing'}\n"
        f"Target Cities ({total}): {cities}\n"
        "Every single item must have a distinct title and distinct description wording."
    )

    parsed, _ = llm_router.generate_structured(system_prompt=system_prompt, user_prompt=user_prompt)
    if parsed and isinstance(parsed.get("items"), list) and len(parsed["items"]) >= total:
        out: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        for idx, city in enumerate(cities):
            raw_item = parsed["items"][idx]
            t = str(raw_item.get("title") or f"{kw} — {city}")[:95]
            if t in seen_titles:
                t = f"{t[:78]} ({city.split(',')[0]})"
            seen_titles.add(t)
            out.append(
                {
                    "city": city,
                    "title": t,
                    "description": str(raw_item.get("description") or ""),
                }
            )
        return out

    # Deterministic 100%-unique batch generator (works even without API keys!)
    results: list[dict[str, Any]] = []
    seen_titles_det: set[str] = set()
    notes_line = notes.strip() or "Upfront pricing, clean workmanship, and flexible scheduling"

    for idx, city in enumerate(cities):
        city_short = city.split(",")[0].strip()
        rng = random.Random(f"{kw}:{city}:{idx}")

        angle = TITLE_ANGLES[idx % len(TITLE_ANGLES)]
        title = angle.format(kw=kw, city=city_short)
        if idx >= len(TITLE_ANGLES):
            title = f"{kw} Pro #{idx + 1} — {city_short} | Fast Booking"
        while title in seen_titles_det:
            title = f"{title[:76]} • {city_short}"
        seen_titles_det.add(title[:95])

        opener = OPENERS[idx % len(OPENERS)].format(kw=kw, city=city_short)
        cta = CTAS[idx % len(CTAS)].format(city=city_short)

        bullets = [
            f"Service / Item: {kw} ({category})",
            f"Coverage Area: {city} & nearby neighborhoods",
            f"Starting Rate: {currency} {price:,.0f}",
            f"Highlights: {notes_line}",
        ]
        if idx % 2 == 1:
            bullets.reverse()

        bullet_block = "\n".join(f"• {b}" for b in bullets)

        if language_choice == "ROMAN_URDU":
            desc = (
                f"🔥 {title}\n\n"
                f"{city_short} mein reliable {kw} service/item ab asani se book karein.\n\n"
                f"{bullet_block}\n\n"
                f"📩 Booking ya free quote ke liye abhi Messenger par apna {city_short} area aur phone number bhejein!"
            )
        else:
            desc = (
                f"✅ {title}\n\n"
                f"{opener}\n\n"
                f"{bullet_block}\n\n"
                f"📩 {cta}"
            )

        results.append(
            {
                "city": city,
                "title": title[:95],
                "description": desc,
            }
        )

    return results
