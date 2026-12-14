from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from sqlalchemy.orm import Session

from backend.app.ai.copywriter import copywriter_engine
from backend.app.ai.pricing_advisor import pricing_advisor
from backend.app.ai.rewrite_engine import rewrite_engine
from backend.app.ai.vision_analyzer import vision_analyzer
from backend.app.media.image_optimizer import image_modifier
from backend.app.models.account import FBAccount
from backend.app.models.listing import MarketplaceListing
from backend.app.models.product import MasterProduct
from backend.app.models.task_log import SystemSetting
from backend.app.notifications.ws_manager import ws_manager

try:
    from langgraph.graph import END, StateGraph
    HAS_LANGGRAPH = True
except ImportError:  # pragma: no cover
    HAS_LANGGRAPH = False


class ListingPipelineState(TypedDict, total=False):
    raw_images: list[str]
    title_hint: str
    raw_notes: str
    base_price: float
    min_negotiation_price: float
    currency: str
    cod_available: bool
    delivery_details: str
    warranty_details: str
    target_cities: list[str]
    radius_km: int
    language_choice: str
    account_ids: list[int]
    competitor_samples: list[dict[str, Any]]
    vision_result: Any
    pricing_result: dict[str, Any]
    copy_result: Any


class AutonomousListingWorkflow:
    """
    LangGraph multi-stage pipeline:
      1. vision_node -> Extracts brand, model, color, condition, category, vertical
      2. pricing_node -> Calculates recommended price from competitor intelligence
      3. copy_node -> Generates SEO title, 3-language COD descriptions & 20 tags
      4. Persist MasterProduct + per-city hash-modified MarketplaceListings
         routing automatically to PENDING_APPROVAL or QUEUED (Auto-Pilot).
    """

    def __init__(self) -> None:
        self._compiled_graph = self._build_langgraph() if HAS_LANGGRAPH else None

    def _vision_node(self, state: ListingPipelineState) -> ListingPipelineState:
        ws_manager.emit("INFO", "WORKFLOW", "Step 1/3: Running Vision AI product inspection...")
        vision_res = vision_analyzer.analyze(
            image_paths=state.get("raw_images", []),
            title_hint=state.get("title_hint", ""),
            raw_notes=state.get("raw_notes", ""),
            base_price=state.get("base_price", 0.0),
        )
        return {**state, "vision_result": vision_res}

    def _pricing_node(self, state: ListingPipelineState) -> ListingPipelineState:
        ws_manager.emit("INFO", "WORKFLOW", "Step 2/3: Computing market pricing recommendation...")
        vision_res = state["vision_result"]
        title_ref = state.get("title_hint") or f"{vision_res.brand} {vision_res.model}"
        pricing_res = pricing_advisor.compute_recommendation(
            product_title=title_ref,
            seller_target_price=state.get("base_price", 0.0),
            competitor_items=state.get("competitor_samples", []),
            currency=state.get("currency", "PKR"),
        )
        return {**state, "pricing_result": pricing_res}

    def _copy_node(self, state: ListingPipelineState) -> ListingPipelineState:
        ws_manager.emit("INFO", "WORKFLOW", "Step 3/3: Generating SEO Title, Multilingual Copy & 20 Tags...")
        vision_res = state["vision_result"]
        cities = state.get("target_cities") or ["Lahore"]
        copy_res = copywriter_engine.generate_copy(
            vision=vision_res,
            price=state.get("base_price", 0.0),
            currency=state.get("currency", "PKR"),
            title_hint=state.get("title_hint", ""),
            cod_available=state.get("cod_available", True),
            delivery_details=state.get("delivery_details", "Cash on Delivery available nationwide"),
            warranty_details=state.get("warranty_details", "7-Day Checking Warranty"),
            target_city=cities[0],
        )
        return {**state, "copy_result": copy_res}

    def _build_langgraph(self) -> Any:
        graph = StateGraph(ListingPipelineState)
        graph.add_node("vision", self._vision_node)
        graph.add_node("pricing", self._pricing_node)
        graph.add_node("copywriter", self._copy_node)
        graph.set_entry_point("vision")
        graph.add_edge("vision", "pricing")
        graph.add_edge("pricing", "copywriter")
        graph.add_edge("copywriter", END)
        return graph.compile()

    def execute_and_persist(
        self,
        db: Session,
        raw_images: list[str],
        base_price: float,
        min_negotiation_price: float | None = None,
        title_hint: str = "",
        raw_notes: str = "",
        sku: str | None = None,
        currency: str = "PKR",
        stock_quantity: int = 10,
        source_type: str = "MANUAL",
        external_source_id: str | None = None,
        cod_available: bool = True,
        delivery_details: str = "Cash on Delivery (COD) nationwide & fast local delivery",
        warranty_details: str = "7-Day Checking Warranty",
        target_cities: list[str] | None = None,
        radius_km: int = 40,
        language_choice: str = "ROMAN_URDU",
        account_ids: list[int] | None = None,
        competitor_samples: list[dict[str, Any]] | None = None,
    ) -> tuple[MasterProduct, list[MarketplaceListing], str]:
        initial_state: ListingPipelineState = {
            "raw_images": raw_images,
            "title_hint": title_hint,
            "raw_notes": raw_notes,
            "base_price": base_price,
            "min_negotiation_price": min_negotiation_price or round(base_price * 0.88, 0),
            "currency": currency,
            "cod_available": cod_available,
            "delivery_details": delivery_details,
            "warranty_details": warranty_details,
            "target_cities": target_cities or ["Lahore, Pakistan"],
            "radius_km": radius_km,
            "language_choice": language_choice,
            "account_ids": account_ids or [],
            "competitor_samples": competitor_samples or [],
        }

        if self._compiled_graph is not None:
            final_state = self._compiled_graph.invoke(initial_state)
        else:
            s1 = self._vision_node(initial_state)
            s2 = self._pricing_node(s1)
            final_state = self._copy_node(s2)

        vision_res = final_state["vision_result"]
        pricing_res = final_state["pricing_result"]
        copy_res = final_state["copy_result"]

        final_sku = sku or f"SKU-{uuid.uuid4().hex[:8].upper()}"
        product = MasterProduct(
            sku=final_sku,
            raw_title_hint=title_hint,
            raw_notes=raw_notes,
            base_price=base_price,
            min_negotiation_price=min_negotiation_price or round(base_price * 0.88, 0),
            currency=currency,
            stock_quantity=stock_quantity,
            is_in_stock=stock_quantity > 0,
            source_type=source_type,
            external_source_id=external_source_id,
            raw_images_json=json.dumps(raw_images),
            detected_brand=vision_res.brand,
            detected_model=vision_res.model,
            detected_color=vision_res.color,
            detected_condition=vision_res.condition,
            detected_category=vision_res.marketplace_category,
            listing_vertical=vision_res.listing_vertical,
            key_features_json=json.dumps(vision_res.key_features),
            seo_title=copy_res.seo_title,
            description_roman_urdu=copy_res.description_roman_urdu,
            description_english=copy_res.description_english,
            description_urdu=copy_res.description_urdu,
            tags_json=json.dumps(copy_res.tags),
            cod_available=cod_available,
            delivery_details=delivery_details,
            warranty_details=warranty_details,
            market_avg_price=pricing_res.get("market_avg"),
            market_min_price=pricing_res.get("market_min"),
            market_max_price=pricing_res.get("market_max"),
            recommended_price=pricing_res.get("recommended_competitive_price"),
        )
        db.add(product)
        db.flush()

        # Check active Agent Safety Mode
        mode_row = db.query(SystemSetting).filter(SystemSetting.key == "agent_mode").first()
        active_mode = (mode_row.value if mode_row else "APPROVAL").upper()
        initial_listing_status = "QUEUED" if active_mode == "AUTOPILOT" else "PENDING_APPROVAL"

        # Resolve target accounts
        accounts: list[FBAccount] = []
        if account_ids:
            accounts = db.query(FBAccount).filter(FBAccount.id.in_(account_ids), FBAccount.is_active.is_(True)).all()
        if not accounts:
            accounts = db.query(FBAccount).filter(FBAccount.is_active.is_(True)).all()

        created_listings: list[MarketplaceListing] = []
        cities = target_cities or ["Lahore, Pakistan"]

        if accounts:
            base_desc_map = {
                "ROMAN_URDU": copy_res.description_roman_urdu,
                "ENGLISH": copy_res.description_english,
                "URDU": copy_res.description_urdu,
            }
            selected_base_desc = base_desc_map.get(language_choice, copy_res.description_roman_urdu)

            for idx, city in enumerate(cities):
                assigned_account = accounts[idx % len(accounts)]
                if idx == 0:
                    city_title = copy_res.seo_title
                    city_desc = selected_base_desc
                else:
                    city_title, city_desc = rewrite_engine.rewrite_for_city_or_relist(
                        base_title=copy_res.seo_title,
                        base_description=selected_base_desc,
                        target_city=city,
                        language_choice=language_choice,
                        iteration=idx,
                    )

                processed_imgs: list[str] = []
                hash_meta: list[dict[str, Any]] = []
                if raw_images:
                    processed_imgs, hash_meta = image_modifier.batch_process_for_listing(
                        raw_images, seed_key=f"p{product.id}_{city}_v0"
                    )

                staggered_time = datetime.now(timezone.utc) + timedelta(minutes=idx * 6)
                listing = MarketplaceListing(
                    product_id=product.id,
                    account_id=assigned_account.id,
                    target_city=city,
                    radius_km=radius_km,
                    language_choice=language_choice,
                    final_title=city_title,
                    final_description=city_desc,
                    tags_json=json.dumps(copy_res.tags),
                    listed_price=base_price,
                    fb_category=vision_res.marketplace_category,
                    fb_condition=vision_res.condition,
                    processed_images_json=json.dumps(processed_imgs),
                    image_hashes_json=json.dumps(hash_meta),
                    status=initial_listing_status,
                    scheduled_for=staggered_time,
                )
                db.add(listing)
                created_listings.append(listing)

            db.flush()

        ws_manager.emit(
            "SUCCESS",
            "WORKFLOW",
            f"Product '{product.seo_title}' prepared ({len(created_listings)} city listings in {initial_listing_status}).",
            {"product_id": product.id, "mode": active_mode},
        )
        return product, created_listings, active_mode


listing_workflow = AutonomousListingWorkflow()
