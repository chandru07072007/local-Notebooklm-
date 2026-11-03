"""Authentication and session management for Google NotebookLM."""
import json
from pathlib import Path
from typing import Dict, Optional
from local_notebook.config import SESSION_PATH


class GoogleAuthManager:
    def __init__(self, session_path: Optional[Path] = None):
        self.session_path = session_path or SESSION_PATH

    def is_authenticated(self) -> bool:
        cookies = self.load_cookies()
        if not cookies:
            return False
        # Essential Google auth cookies
        essential = ["SID", "HSID", "SSID", "SAPISID", "__Secure-1PSID"]
        return any(k in cookies for k in essential)

    def load_cookies(self) -> Dict[str, str]:
        if not self.session_path.exists():
            return {}
        try:
            with open(self.session_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
                elif isinstance(data, list):
                    # List of cookie dicts from browser devtools/playwright
                    return {c["name"]: c["value"] for c in data if "name" in c and "value" in c}
        except Exception:
            return {}
        return {}

    def save_cookies(self, cookies: Dict[str, str]):
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.session_path, "w", encoding="utf-8") as f:
            json.dump(cookies, f, indent=2)

    def import_from_cookie_string(self, cookie_string: str):
        """Parses standard HTTP Cookie header string: key=val; key2=val2."""
        cookies = {}
        parts = cookie_string.split(";")
        for part in parts:
            if "=" in part:
                k, v = part.strip().split("=", 1)
                cookies[k.strip()] = v.strip()
        self.save_cookies(cookies)
        return cookies

    def import_from_file(self, file_path: str):
        """Loads cookies from a JSON file."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                cookies = data
            elif isinstance(data, list):
                cookies = {c["name"]: c["value"] for c in data if "name" in c and "value" in c}
            else:
                raise ValueError("Unrecognized cookie format. Expected JSON dict or list of objects.")
        self.save_cookies(cookies)
        return cookies

    def launch_browser_login(self) -> bool:
        """Launches interactive Chromium via Playwright to log into Google and capture cookies."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise ImportError(
                "Playwright is not installed. Run 'pip install playwright && playwright install chromium' "
                "or import cookies manually using 'local-notebook login --cookie-string <string>'."
            )

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context()
            page = context.new_page()
            page.goto("https://notebooklm.google.com")

            # Wait for user to log in and reach NotebookLM interface
            print("Please log into your Google Account in the browser window...")
            page.wait_for_url("https://notebooklm.google.com/**", timeout=120000)

            # Extract cookies
            cookies_list = context.cookies()
            cookie_dict = {c["name"]: c["value"] for c in cookies_list}
            self.save_cookies(cookie_dict)
            browser.close()
            return True
