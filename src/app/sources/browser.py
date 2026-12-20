import asyncio
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from playwright.async_api import async_playwright

from app.config import get_settings


class BrowserSource:
    """Allowlisted public-page reader; respects robots.txt and never bypasses access controls."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def _allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and bool(host) and any(
            host == domain or host.endswith("." + domain)
            for domain in self.settings.allowed_browser_domains
        )

    async def _robots_allows(self, url: str) -> bool:
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        async with httpx.AsyncClient(
            timeout=self.settings.http_timeout_seconds,
            headers={"User-Agent": self.settings.http_user_agent},
            follow_redirects=True,
        ) as client:
            response = await client.get(robots_url)
        if response.status_code == 404:
            return True
        response.raise_for_status()
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(response.text.splitlines())
        return parser.can_fetch(self.settings.http_user_agent, url)

    async def read_public_page(self, url: str, click_selectors: list[str] | None = None) -> dict[str, str]:
        if not self._allowed(url):
            raise ValueError("HTTPS URL must match an explicitly configured browser allowlist domain")
        if not await self._robots_allows(url):
            raise PermissionError("robots.txt disallows this page for the configured user agent")
        selectors = click_selectors or []
        if len(selectors) > 10:
            raise ValueError("At most 10 click selectors may be supplied")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            page = await browser.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                if not self._allowed(page.url):
                    raise PermissionError("Navigation redirected outside the configured domain allowlist")
                await asyncio.sleep(max(0, self.settings.browser_min_delay_seconds))
                for selector in selectors:
                    element = page.locator(selector).first
                    tag_name = await element.evaluate("(el) => el.tagName.toLowerCase()")
                    button_type = await element.get_attribute("type")
                    if tag_name != "a" and not (tag_name == "button" and button_type == "button"):
                        raise ValueError("Only links and non-submit buttons may be clicked")
                    await element.click(timeout=5000)
                    await page.wait_for_load_state("domcontentloaded", timeout=10000)
                    if not self._allowed(page.url):
                        raise PermissionError("Click navigated outside the configured domain allowlist")
                    await asyncio.sleep(max(0, self.settings.browser_min_delay_seconds))
                return {
                    "url": page.url,
                    "title": await page.title(),
                    "text": (await page.locator("body").inner_text())[:100000],
                }
            finally:
                await browser.close()
