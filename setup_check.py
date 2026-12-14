from __future__ import annotations

import base64
import importlib
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

REQUIRED_MODULES = [
    ("fastapi", "FastAPI"),
    ("uvicorn", "Uvicorn"),
    ("sqlalchemy", "SQLAlchemy"),
    ("pydantic", "Pydantic"),
    ("httpx", "HTTPX"),
    ("playwright", "Playwright"),
    ("PIL", "Pillow"),
    ("cv2", "OpenCV"),
    ("apscheduler", "APScheduler"),
    ("pandas", "Pandas"),
]


def generate_vapid_keys_pair() -> tuple[str, str]:
    """Generate URL-safe base64 VAPID P-256 keypair using cryptography if available."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    priv_num = private_key.private_numbers().private_value
    priv_bytes = priv_num.to_bytes(32, "big")
    pub_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    priv_b64 = base64.urlsafe_b64encode(priv_bytes).rstrip(b"=").decode("ascii")
    pub_b64 = base64.urlsafe_b64encode(pub_bytes).rstrip(b"=").decode("ascii")
    return pub_b64, priv_b64


def ensure_env_and_vapid() -> None:
    env_path = PROJECT_ROOT / ".env"
    example_path = PROJECT_ROOT / ".env.example"

    if not env_path.exists() and example_path.exists():
        shutil.copyfile(example_path, env_path)
        print("[OK] Created .env from .env.example")

    if not env_path.exists():
        print("[WARN] .env and .env.example not found.")
        return

    content = env_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    has_pub = any(ln.startswith("VAPID_PUBLIC_KEY=") and len(ln.split("=", 1)[1].strip(' "')) > 10 for ln in lines)
    has_priv = any(ln.startswith("VAPID_PRIVATE_KEY=") and len(ln.split("=", 1)[1].strip(' "')) > 10 for ln in lines)

    if not (has_pub and has_priv):
        try:
            pub, priv = generate_vapid_keys_pair()
            updated: list[str] = []
            for ln in lines:
                if ln.startswith("VAPID_PUBLIC_KEY="):
                    updated.append(f'VAPID_PUBLIC_KEY="{pub}"')
                elif ln.startswith("VAPID_PRIVATE_KEY="):
                    updated.append(f'VAPID_PRIVATE_KEY="{priv}"')
                else:
                    updated.append(ln)
            env_path.write_text("\n".join(updated) + "\n", encoding="utf-8")
            print("[OK] Generated fresh VAPID Web Push keys and saved to .env")
        except Exception as exc:
            print(f"[WARN] Could not auto-generate VAPID keys (install cryptography/pywebpush): {exc}")
    else:
        print("[OK] VAPID Web Push keys already configured in .env")


def check_dependencies() -> bool:
    all_ok = True
    print(f"Python version: {sys.version.split()[0]}")
    for mod_name, label in REQUIRED_MODULES:
        try:
            importlib.import_module(mod_name)
            print(f"  [PASS] {label} ({mod_name})")
        except ImportError:
            print(f"  [MISS] {label} ({mod_name}) -> run: pip install -r requirements.txt")
            all_ok = False
    return all_ok


def check_llm_and_db() -> None:
    try:
        from backend.app.config import settings
        from backend.app.database import init_db

        settings.ensure_directories()
        init_db()
        print(f"[PASS] Database initialized ({settings.DATABASE_URL})")
        print(
            f"[INFO] Non-Claude LLM Stack: Primary={settings.PRIMARY_LLM_PROVIDER} | "
            f"Fallback={settings.FALLBACK_LLM_PROVIDER}"
        )

        gemini_ready = bool(settings.GEMINI_API_KEY and settings.GEMINI_API_KEY != "your_gemini_api_key_here")
        openai_ready = bool(settings.OPENAI_API_KEY and settings.OPENAI_API_KEY != "your_openai_api_key_here")
        print(f"  Gemini API Key: {'CONFIGURED' if gemini_ready else 'NOT SET (edit .env)'}")
        print(f"  OpenAI API Key: {'CONFIGURED' if openai_ready else 'NOT SET (edit .env)'}")
        print(f"  Local Ollama URL: {settings.OLLAMA_BASE_URL}")
    except Exception as exc:
        print(f"[WARN] Backend/DB init check skipped: {exc}")


def main() -> None:
    print("=== Autonomous FB Marketplace AI Agent — Environment & VAPID Setup Check ===")
    ensure_env_and_vapid()
    deps_ok = check_dependencies()
    if deps_ok:
        check_llm_and_db()
        print("\nNext step: Run 'playwright install chromium' (if not installed) and then 'python run_backend.py' or 'python run_desktop.py'.")
    else:
        print("\nInstall missing packages first: pip install -r requirements.txt && playwright install chromium")


if __name__ == "__main__":
    main()
