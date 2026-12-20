import asyncio
from urllib.parse import urlparse
from playwright.async_api import async_playwright
from app.config import get_settings
class BrowserSource:
    """Allowlisted public-page reader; never bypasses authentication or access controls."""
    async def read_public_page(self, url: str) -> dict[str, str]:
        cfg=get_settings(); parsed=urlparse(url); host=(parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host or not any(host == d or host.endswith("."+d) for d in cfg.allowed_browser_domains): raise ValueError("HTTPS URL must match an explicitly configured browser allowlist domain")
        async with async_playwright() as p:
            browser=await p.chromium.launch(headless=True); page=await browser.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000); await asyncio.sleep(max(0,cfg.browser_min_delay_seconds))
                return {"url":page.url,"title":await page.title(),"text":(await page.locator("body").inner_text())[:100000]}
            finally: await browser.close()
