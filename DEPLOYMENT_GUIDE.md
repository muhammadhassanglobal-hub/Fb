# Autonomous FB Marketplace AI Agent v2.0 — Complete Setup & Build Guide

## 1. Quick Start on Windows / Linux / Mac (Local Run)

1. Extract the zip file.
2. Copy `.env.example` to `.env` and paste your `OPENROUTER_API_KEY` (or start the app and paste it directly inside **API Keys -> Save Keys Live**, which auto-creates `.env`).
   > **Security Note:** `.gitignore` automatically ignores `.env` so your API key is **never** uploaded to GitHub.
3. Install Python 3.11+ dependencies & Playwright Chromium browser:
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```
4. Start the backend + dashboard:
   ```bash
   python run_backend.py
   ```
   Open **http://localhost:8000** in your browser.
   - Click **API Keys -> Test OpenRouter** to verify live AI connection.
   - Go to **Accounts -> Add Account -> Manual Login** to log into Facebook once inside the isolated browser window.
   - Test listing safely first using **Dry-Run** (`POST /api/listings/{id}/publish-now?dry_run=true`) before going live.

---

## 2. Build Final Windows `.exe` & Android `.apk` via GitHub Actions (Zero Local SDK Needed!)

1. Create a **Private** GitHub repository (recommended).
2. Push this folder to GitHub:
   ```bash
   git init
   git add .
   git commit -m "Initial FB Marketplace AI Agent v2.0"
   git branch -M main
   git remote add origin https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
   git push -u origin main
   ```
3. Open your repository on GitHub -> click the **Actions** tab -> select **Build Windows EXE & Android APK**.
4. Wait ~6–10 minutes for both jobs to turn green:
   - **`FBMarketplaceAIAgent-Windows-EXE`**: Download & unzip `FBMarketplaceAIAgent-Windows-x64.zip`. Run `install_playwright_browser.bat` once, copy your `.env` next to `FBMarketplaceAIAgent.exe`, then double-click `FBMarketplaceAIAgent.exe`.
   - **`FBMarketplaceAIAgent-Android-APK`**: Download `FBMarketplaceAIAgent-debug.apk` and install it on your Android phone.
5. **Pairing Android APK with your Windows PC / VPS:**
   - Make sure your Windows PC running `FBMarketplaceAIAgent.exe` (or `python run_backend.py`) is on the same Wi-Fi (or hosted on a VPS).
   - Open the Android App -> tap **API Keys** -> enter **Backend Server URL** (e.g. `http://192.168.1.10:8000`) -> tap **Save Keys Live**.

*(Tip: Pushing a version tag like `git tag v2.0.0 && git push origin v2.0.0` automatically creates a GitHub Release with both `.exe` zip and `.apk` attached!)*
