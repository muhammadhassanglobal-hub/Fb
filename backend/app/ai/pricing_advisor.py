from __future__ import annotations

import statistics
from typing import Any

from backend.app.ai.llm_router import llm_router


class MarketPricingAdvisor:
    """
    Analyzes active competitor prices on Facebook Marketplace, filters fake/junk
    outlier listings (e.g., Rs. 1, Rs. 99, or 10x spam), and computes competitive pricing.
    """

    @staticmethod
    def filter_valid_prices(raw_prices: list[float], reference_price: float | None = None) -> list[float]:
        positive = [float(p) for p in raw_prices if p and float(p) > 50.0]
        if not positive:
            return []

        if reference_price and reference_price > 100:
            # Exclude fake Rs. 1 / token prices (< 25% of reference) and 4x typos
            filtered = [p for p in positive if (reference_price * 0.25) <= p <= (reference_price * 3.5)]
            if filtered:
                positive = filtered

        if len(positive) >= 5:
            med = statistics.median(positive)
            positive = [p for p in positive if (med * 0.35) <= p <= (med * 2.6)]

        return sorted(positive)

    def compute_recommendation(
        self,
        product_title: str,
        seller_target_price: float,
        competitor_items: list[dict[str, Any]],
        currency: str = "PKR",
    ) -> dict[str, Any]:
        raw_prices = [float(item.get("price", 0)) for item in competitor_items if item.get("price")]
        valid_prices = self.filter_valid_prices(raw_prices, reference_price=seller_target_price)

        if not valid_prices:
            fallback_rec = round(seller_target_price, 0) if seller_target_price > 0 else 0.0
            return {
                "sample_size": 0,
                "currency": currency,
                "market_min": fallback_rec,
                "market_max": fallback_rec,
                "market_avg": fallback_rec,
                "market_median": fallback_rec,
                "quick_sale_price": round(fallback_rec * 0.96, 0),
                "recommended_competitive_price": fallback_rec,
                "high_margin_price": round(fallback_rec * 1.05, 0),
                "strategy_note": "No direct active competitor prices matched; anchored to seller base price.",
            }

        market_min = min(valid_prices)
        market_max = max(valid_prices)
        market_avg = round(statistics.mean(valid_prices), 0)
        market_median = round(statistics.median(valid_prices), 0)

        # Position 2-3% below market median for high click-through rate while protecting margin
        competitive = round(market_median * 0.975, -1) if market_median >= 500 else round(market_median * 0.98, 0)
        if seller_target_price > 0:
            # Avoid recommending a catastrophic drop below 82% of seller's base price
            floor_guard = round(seller_target_price * 0.85, 0)
            competitive = max(competitive, floor_guard)

        quick_sale = round(min(market_median * 0.93, competitive * 0.96), 0)
        high_margin = round(max(market_avg, market_median * 1.04), 0)

        strategy = (
            f"Scanned {len(valid_prices)} active listings for '{product_title}'. "
            f"Market median is {currency} {market_median:,.0f} (range {currency} {market_min:,.0f} – {market_max:,.0f}). "
            f"Listing at {currency} {competitive:,.0f} undercuts the median slightly to boost search clicks."
        )

        # Optional AI strategic insight enrichment
        parsed, _ = llm_router.generate_structured(
            system_prompt=(
                "You are an E-Commerce Pricing Analyst. Return brief JSON: "
                '{"strategy_note": "1-2 crisp Roman Urdu sentences advising optimal price positioning"}'
            ),
            user_prompt=(
                f"Product: {product_title}\nSeller Price: {currency} {seller_target_price}\n"
                f"Competitor Median: {currency} {market_median}, Avg: {currency} {market_avg}, "
                f"Recommended: {currency} {competitive}"
            ),
            use_reasoning=True,
        )
        if parsed and parsed.get("strategy_note"):
            strategy = str(parsed["strategy_note"])

        return {
            "sample_size": len(valid_prices),
            "currency": currency,
            "market_min": market_min,
            "market_max": market_max,
            "market_avg": market_avg,
            "market_median": market_median,
            "quick_sale_price": quick_sale,
            "recommended_competitive_price": competitive,
            "high_margin_price": high_margin,
            "strategy_note": strategy,
        }


pricing_advisor = MarketPricingAdvisor()
