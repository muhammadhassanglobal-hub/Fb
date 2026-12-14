from __future__ import annotations

from pathlib import Path

from PIL import Image

from backend.app.ai.llm_router import llm_router
from backend.app.schemas.product_schema import VisionAnalysisOutput

FB_MARKETPLACE_CATEGORIES = [
    "Electronics & Computers",
    "Mobile Phones & Accessories",
    "Vehicles",
    "Property Rentals",
    "Property for Sale",
    "Furniture",
    "Home & Kitchen Appliances",
    "Health, Beauty & Organic Grocery",
    "Clothing, Shoes & Accessories",
    "Tools & Home Improvement",
    "Sports & Outdoors",
    "Miscellaneous",
]

CATEGORY_KEYWORD_MAP: list[tuple[list[str], str, str]] = [
    (["honda", "toyota", "suzuki", "car", "bike", "cd70", "cg125", "corolla", "civic", "mehran", "alto"], "Vehicles", "VEHICLE"),
    (["house", "flat", "apartment", "portion", "plot", "marla", "kanal", "rent", "shop", "office"], "Property Rentals", "PROPERTY"),
    (["iphone", "samsung", "xiaomi", "redmi", "infinix", "tecno", "vivo", "oppo", "pta", "phone", "airpods"], "Mobile Phones & Accessories", "ITEM"),
    (["laptop", "macbook", "dell", "hp", "lenovo", "pc", "gaming", "gpu", "rtx", "monitor", "led", "camera"], "Electronics & Computers", "ITEM"),
    (["sofa", "bed", "mattress", "table", "chair", "wardrobe", "almari", "dining", "wood", "furniture"], "Furniture", "ITEM"),
    (["fridge", "ac", "inverter", "washing", "microwave", "oven", "juicer", "solar", "battery"], "Home & Kitchen Appliances", "ITEM"),
    (["honey", "organic", "herbal", "achar", "murabba", "shilajit", "oil", "desi", "ghee", "skin", "serum"], "Health, Beauty & Organic Grocery", "ITEM"),
]


class ProductVisionAnalyzer:
    """Extracts brand, model, dominant color, condition, category, and features from product photos."""

    @staticmethod
    def _dominant_color_name(image_paths: list[str]) -> str:
        if not image_paths:
            return "Standard"
        p = Path(image_paths[0])
        if not p.exists():
            return "Standard"
        try:
            with Image.open(p) as im:
                small = im.convert("RGB").resize((32, 32))
                pixels = list(small.getdata())
            r = sum(px[0] for px in pixels) / len(pixels)
            g = sum(px[1] for px in pixels) / len(pixels)
            b = sum(px[2] for px in pixels) / len(pixels)

            if r > 200 and g > 200 and b > 200:
                return "White / Silver"
            if r < 55 and g < 55 and b < 55:
                return "Matte Black"
            if r > g + 35 and r > b + 35:
                return "Red / Amber"
            if g > r + 25 and g > b + 25:
                return "Natural Green"
            if b > r + 25 and b > g + 25:
                return "Navy Blue"
            if r > 150 and g > 110 and b < 90:
                return "Golden / Wood Brown"
            return "Classic Neutral"
        except Exception:
            return "Standard"

    def analyze(
        self,
        image_paths: list[str],
        title_hint: str = "",
        raw_notes: str = "",
        base_price: float = 0.0,
    ) -> VisionAnalysisOutput:
        system_prompt = (
            "You are an expert Facebook Marketplace Product Vision Specialist. "
            "Inspect the uploaded product images plus any seller hint and return ONLY valid JSON matching:\n"
            "{\n"
            '  "brand": "Detected brand or Artisan/Generic",\n'
            '  "model": "Exact model/variant name",\n'
            '  "color": "Primary visible color/finish",\n'
            '  "condition": "One of: New | Used - Like New | Used - Good | Used - Fair",\n'
            f'  "marketplace_category": "Best match from {FB_MARKETPLACE_CATEGORIES}",\n'
            '  "listing_vertical": "One of: ITEM | VEHICLE | PROPERTY",\n'
            '  "key_features": ["5 to 7 concrete visible or verified product highlights"],\n'
            '  "estimated_market_min": number,\n'
            '  "estimated_market_max": number\n'
            "}"
        )
        user_prompt = (
            f"Seller Title Hint: {title_hint or 'None'}\n"
            f"Seller Rough Notes: {raw_notes or 'None'}\n"
            f"Seller Target Price: {base_price}\n"
            "Analyze the product images accurately and output strict JSON."
        )

        parsed, _provider = llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            image_paths=image_paths,
        )

        if parsed:
            try:
                condition = parsed.get("condition", "New")
                if condition not in ("New", "Used - Like New", "Used - Good", "Used - Fair"):
                    condition = "Used - Good" if "used" in str(condition).lower() else "New"
                vertical = str(parsed.get("listing_vertical", "ITEM")).upper()
                if vertical not in ("ITEM", "VEHICLE", "PROPERTY"):
                    vertical = "ITEM"
                return VisionAnalysisOutput(
                    brand=str(parsed.get("brand") or "Original"),
                    model=str(parsed.get("model") or title_hint or "Premium Edition"),
                    color=str(parsed.get("color") or self._dominant_color_name(image_paths)),
                    condition=condition,  # type: ignore[arg-type]
                    marketplace_category=str(parsed.get("marketplace_category") or "Miscellaneous"),
                    listing_vertical=vertical,  # type: ignore[arg-type]
                    key_features=[str(x) for x in (parsed.get("key_features") or [])][:7],
                    estimated_market_min=float(parsed.get("estimated_market_min") or base_price * 0.9),
                    estimated_market_max=float(parsed.get("estimated_market_max") or base_price * 1.15),
                )
            except Exception:
                pass

        # Deterministic fallback when offline / dry-run
        combined = f"{title_hint} {raw_notes}".lower()
        detected_cat = "Miscellaneous"
        detected_vertical = "ITEM"
        for keywords, cat_name, vert in CATEGORY_KEYWORD_MAP:
            if any(kw in combined for kw in keywords):
                detected_cat = cat_name
                detected_vertical = vert
                break

        cond = "New"
        if any(w in combined for w in ["used", "second hand", "10/9", "10/10", "slightly"]):
            cond = "Used - Like New"

        words = [w.capitalize() for w in title_hint.split() if len(w) > 1]
        brand = words[0] if words else "Premium"
        model = " ".join(words[1:4]) if len(words) > 1 else (title_hint or "Verified Product")
        color = self._dominant_color_name(image_paths)

        features = [
            f"100% Genuine {brand} quality verified before dispatch",
            f"Finish / Color: {color}",
            f"Condition: {cond} — neat & ready to use",
        ]
        if raw_notes:
            for line in [seg.strip() for seg in raw_notes.replace(",", "\n").splitlines() if seg.strip()][:4]:
                features.append(line)

        return VisionAnalysisOutput(
            brand=brand,
            model=model,
            color=color,
            condition=cond,  # type: ignore[arg-type]
            marketplace_category=detected_cat,
            listing_vertical=detected_vertical,  # type: ignore[arg-type]
            key_features=features[:7],
            estimated_market_min=round(base_price * 0.92, 2) if base_price else 0.0,
            estimated_market_max=round(base_price * 1.15, 2) if base_price else 0.0,
        )


vision_analyzer = ProductVisionAnalyzer()
