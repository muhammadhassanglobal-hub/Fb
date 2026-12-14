from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import re
from pathlib import Path
from typing import Any

import httpx

from backend.app.config import ALLOWED_PROVIDERS, settings
from backend.app.database import db_session_scope
from backend.app.models.task_log import SystemSetting
from backend.app.notifications.ws_manager import ws_manager

logger = logging.getLogger("fb_marketplace.llm")

USER_AGENT = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


class NonClaudeLLMRouter:
    """
    Unified Multi-Provider AI Router:
      1. OpenRouter API (Primary — unified gateway for Vision, Text & Reasoning)
      2. Google Gemini API (gemini-2.5-flash / gemini-2.5-pro)
      3. OpenAI API (gpt-4o / o3-mini)
      4. Open-Source Models via Ollama or vLLM (qwen2.5-vl / deepseek-r1)
    """

    @staticmethod
    def _get_provider_order() -> list[str]:
        primary = settings.PRIMARY_LLM_PROVIDER
        fallback = settings.FALLBACK_LLM_PROVIDER
        try:
            with db_session_scope() as db:
                p_row = db.query(SystemSetting).filter(SystemSetting.key == "primary_llm_provider").first()
                f_row = db.query(SystemSetting).filter(SystemSetting.key == "fallback_llm_provider").first()
                if p_row and p_row.value in ALLOWED_PROVIDERS:
                    primary = p_row.value  # type: ignore[assignment]
                if f_row and f_row.value in ALLOWED_PROVIDERS:
                    fallback = f_row.value  # type: ignore[assignment]
        except Exception:
            pass

        order: list[str] = []
        for candidate in (primary, fallback, "openrouter", "gemini", "openai", "ollama"):
            if candidate in ALLOWED_PROVIDERS and candidate not in order:
                order.append(candidate)
        return order

    @staticmethod
    def extract_json(raw_text: str) -> dict[str, Any]:
        """Clean <think> blocks (DeepSeek-R1) and markdown code fences before parsing JSON."""
        cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
        fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
        if fence_match:
            cleaned = fence_match.group(1)
        else:
            brace_start = cleaned.find("{")
            brace_end = cleaned.rfind("}")
            if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
                cleaned = cleaned[brace_start : brace_end + 1]
        return json.loads(cleaned)

    @staticmethod
    def _encode_image(image_path: str | Path) -> tuple[str, str]:
        p = Path(image_path)
        mime, _ = mimetypes.guess_type(str(p))
        mime_type = mime or "image/jpeg"
        b64 = base64.b64encode(p.read_bytes()).decode("utf-8")
        return mime_type, b64

    def _call_openrouter(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str] | None = None,
        json_mode: bool = True,
        use_reasoning: bool = False,
    ) -> str:
        api_key = (settings.OPENROUTER_API_KEY or "").strip()
        if not api_key or api_key == "your_openrouter_api_key_here":
            raise RuntimeError("OPENROUTER_API_KEY is not configured.")

        if image_paths:
            model = settings.OPENROUTER_VISION_MODEL
        elif use_reasoning:
            model = settings.OPENROUTER_REASONING_MODEL
        else:
            model = settings.OPENROUTER_TEXT_MODEL

        extra_headers = {
            "HTTP-Referer": settings.OPENROUTER_SITE_URL,
            "X-Title": settings.OPENROUTER_APP_NAME,
        }
        return self._call_openai_compatible(
            base_url=settings.OPENROUTER_BASE_URL,
            api_key=api_key,
            model_name=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            image_paths=image_paths,
            json_mode=json_mode and ("deepseek-r1" not in model.lower()),
            is_reasoning_model=False,
            extra_headers=extra_headers,
        )

    def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str] | None = None,
        json_mode: bool = True,
    ) -> str:
        if not settings.GEMINI_API_KEY or settings.GEMINI_API_KEY == "your_gemini_api_key_here":
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        model_name = settings.GEMINI_VISION_MODEL if image_paths else settings.GEMINI_TEXT_MODEL
        parts: list[dict[str, Any]] = []

        for img_path in (image_paths or [])[:4]:
            p = Path(img_path)
            if p.exists():
                mime_type, b64_data = self._encode_image(p)
                parts.append({"inline_data": {"mime_type": mime_type, "data": b64_data}})

        parts.append({"text": user_prompt})

        generation_config: dict[str, Any] = {"temperature": 0.4}
        if json_mode:
            generation_config["response_mime_type"] = "application/json"

        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": generation_config,
        }

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={settings.GEMINI_API_KEY}"
        )
        with httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini returned empty candidates: {data}")
        content_parts = candidates[0].get("content", {}).get("parts", [])
        text_chunks = [part.get("text", "") for part in content_parts if "text" in part]
        return "\n".join(text_chunks).strip()

    def _call_openai_compatible(
        self,
        base_url: str,
        api_key: str,
        model_name: str,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str] | None = None,
        json_mode: bool = True,
        is_reasoning_model: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> str:
        user_content: Any
        if image_paths:
            content_blocks: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            for img_path in image_paths[:4]:
                p = Path(img_path)
                if p.exists():
                    mime_type, b64_data = self._encode_image(p)
                    content_blocks.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{b64_data}"},
                        }
                    )
            user_content = content_blocks
        else:
            user_content = user_prompt

        messages = [
            {"role": "developer" if is_reasoning_model else "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
        }
        if not is_reasoning_model:
            payload["temperature"] = 0.4
        if json_mode and "deepseek" not in model_name.lower():
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        if extra_headers:
            headers.update(extra_headers)

        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        with httpx.Client(timeout=75.0, headers=headers) as client:
            resp = client.post(endpoint, json=payload)
            resp.raise_for_status()
            data = resp.json()

        return str(data["choices"][0]["message"]["content"]).strip()

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str] | None = None,
        use_reasoning: bool = False,
    ) -> tuple[dict[str, Any] | None, str]:
        """
        Attempt configured LLM providers in priority order and parse JSON output.
        Returns (parsed_dict_or_None, provider_used).
        """
        errors: list[str] = []

        for provider in self._get_provider_order():
            try:
                if provider == "openrouter":
                    raw = self._call_openrouter(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        image_paths=image_paths,
                        json_mode=True,
                        use_reasoning=use_reasoning,
                    )
                elif provider == "gemini":
                    raw = self._call_gemini(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        image_paths=image_paths,
                        json_mode=True,
                    )
                elif provider == "openai":
                    if not settings.OPENAI_API_KEY or settings.OPENAI_API_KEY == "your_openai_api_key_here":
                        raise RuntimeError("OPENAI_API_KEY is not configured.")
                    if image_paths:
                        model = settings.OPENAI_VISION_MODEL
                        reasoning = False
                    elif use_reasoning:
                        model = settings.OPENAI_REASONING_MODEL
                        reasoning = model.startswith("o1") or model.startswith("o3")
                    else:
                        model = settings.OPENAI_TEXT_MODEL
                        reasoning = False

                    raw = self._call_openai_compatible(
                        base_url="https://api.openai.com/v1",
                        api_key=settings.OPENAI_API_KEY,
                        model_name=model,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        image_paths=image_paths,
                        json_mode=True,
                        is_reasoning_model=reasoning,
                    )
                elif provider == "ollama":
                    model = settings.OLLAMA_VISION_MODEL if image_paths else settings.OLLAMA_TEXT_MODEL
                    raw = self._call_openai_compatible(
                        base_url=settings.OLLAMA_BASE_URL,
                        api_key=settings.OLLAMA_API_KEY,
                        model_name=model,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        image_paths=image_paths,
                        json_mode=False,
                    )
                else:
                    continue

                parsed = self.extract_json(raw)
                ws_manager.emit("INFO", "LLM_ROUTER", f"Structured generation succeeded via '{provider}'.")
                return parsed, provider
            except Exception as exc:
                errors.append(f"{provider}: {exc}")
                logger.debug("Provider %s unavailable: %s", provider, exc)

        ws_manager.emit(
            "WARN",
            "LLM_ROUTER",
            "External LLM APIs unconfigured or unreachable; using deterministic built-in intelligence.",
            {"errors": errors},
        )
        return None, "builtin_deterministic"

    async def agenerate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[str] | None = None,
        use_reasoning: bool = False,
    ) -> tuple[dict[str, Any] | None, str]:
        """Non-blocking async wrapper for Playwright/FastAPI coroutines."""
        return await asyncio.to_thread(
            self.generate_structured,
            system_prompt,
            user_prompt,
            image_paths,
            use_reasoning,
        )


llm_router = NonClaudeLLMRouter()
