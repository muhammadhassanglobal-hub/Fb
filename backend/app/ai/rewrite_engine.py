from __future__ import annotations

import random

from backend.app.ai.llm_router import llm_router


ROMAN_URDU_HOOKS = [
    "🌟 Special Offer ({city}):",
    "🔥 Fresh Stock Alert ({city}):",
    "✅ Verified Quality Deal ({city}):",
    "⚡ Fast Delivery Deal in {city}:",
    "💎 Top Condition Offer ({city}):",
]

ROMAN_URDU_CTAS = [
    "📲 Abhi inbox mein apna Naam, Address aur Mobile Number bhejein aur order confirm karein!",
    "📩 Serious buyers foran Messenger par rabta karein — fast dispatch available in {city}!",
    "💬 Stock mehdood hai! Abhi message kar ke apنا piece reserve karwayein.",
    "📞 Mazeed maloomat ya live video/photo dekhne ke liye abhi chat mein message karein!",
]

TITLE_SUFFIXES = [
    "Fast Delivery",
    "COD Available",
    "Verified Quality",
    "Ready Stock",
    "Best Market Rate",
    "A+ Condition",
]


class ListingRewriteEngine:
    """
    Rewrites listing titles and descriptions per target city and relist iteration
    so multi-city campaigns and relists maintain distinct text fingerprints without
    altering factual product specs or pricing.
    """

    def rewrite_for_city_or_relist(
        self,
        base_title: str,
        base_description: str,
        target_city: str,
        language_choice: str = "ROMAN_URDU",
        iteration: int = 0,
    ) -> tuple[str, str]:
        city_short = target_city.split(",")[0].strip()

        system_prompt = (
            "You rewrite Facebook Marketplace titles and descriptions for multi-city or relist campaigns "
            "so the wording is fresh and natural for the target city while keeping 100% accurate specs, "
            "price, warranty, and COD terms. Return ONLY JSON: "
            '{"rewritten_title": "...", "rewritten_description": "..."}'
        )
        user_prompt = (
            f"Target City: {city_short}\n"
            f"Language: {language_choice}\n"
            f"Relist Iteration: {iteration}\n"
            f"Original Title: {base_title}\n"
            f"Original Description:\n{base_description}\n"
            "Produce a fresh variation under 95 characters for title and well-structured bullets for description."
        )

        parsed, _provider = llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
        if parsed and parsed.get("rewritten_title") and parsed.get("rewritten_description"):
            return str(parsed["rewritten_title"])[:95], str(parsed["rewritten_description"])

        rng = random.Random(f"{base_title}:{city_short}:{iteration}")
        suffix = rng.choice(TITLE_SUFFIXES)
        clean_base = base_title.split("|")[0].strip()
        if city_short.lower() not in clean_base.lower():
            new_title = f"{clean_base} - {city_short} | {suffix}"[:95]
        else:
            new_title = f"{clean_base} | {suffix}"[:95]

        lines = [ln for ln in base_description.splitlines() if ln.strip()]
        hook = rng.choice(ROMAN_URDU_HOOKS).format(city=city_short)
        cta = rng.choice(ROMAN_URDU_CTAS).format(city=city_short)

        bullet_lines = [ln for ln in lines if ln.lstrip().startswith(("•", "-", "*"))]
        other_lines = [ln for ln in lines if ln not in bullet_lines]
        if len(bullet_lines) > 2:
            rng.shuffle(bullet_lines)

        body_core = "\n".join(other_lines[1:-1]) if len(other_lines) > 2 else "\n".join(other_lines)
        bullets_block = "\n".join(bullet_lines)

        rewritten_desc = f"{hook} {clean_base}\n\n{body_core}\n\n{bullets_block}\n\n📍 Target Location: {target_city}\n{cta}".strip()
        return new_title, rewritten_desc


rewrite_engine = ListingRewriteEngine()
