import random
import time

from playwright_stealth import Stealth  # type: ignore
from playwright.async_api import Browser, BrowserContext, Page, Route, Request
from typing import Optional, List, Tuple, Dict, Any
from worker.constants import PROXIES, MEDIA_EXTENSIONS, BLOCKED_ADS, USER_AGENTS

class BaseScraper:
    """Common functionality shared by all scrapers."""

    def __init__(
        self, company_id: int, company_name: str, session_logger, browser: Browser
    ):
        self.company_id = company_id
        self.company_name = company_name
        self.session_logger = session_logger
        self.browser = browser
        
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    async def create_page(self) -> Page:
        """Create and return a new page within the current browser context."""
        assert self.context is not None, "Context not initialized"

        page = await self.context.new_page()

        return page

    def get_context(self) -> BrowserContext:
        """Return the current browser context, asserting it has been initialized."""
        assert self.context is not None

        return self.context
    
    def get_random_proxy(self, proxies: List[str]) -> Optional[dict]:
        """Return a random proxy config dict compatible with Playwright."""
        if not proxies:
            return None

        proxy_str = random.choice(proxies)

        # Never write proxy credentials to logs. Only the server address is
        # useful for diagnostics and is safe to retain.
        proxy_server = proxy_str.rsplit("@", 1)[-1]
        self.session_logger.info(f"Using proxy server: {proxy_server}")

        # Handle both "username:password@host:port" and "host:port" formats
        if "@" in proxy_str:
            creds, server = proxy_str.split("@", 1)
            username, password = creds.split(":", 1)
            return {
                "server": f"http://{server}",
                "username": username,
                "password": password,
            }
        else:
            return {"server": f"http://{proxy_str}"}

    def intercept_requests(
        self,
        route: Route,
        request: Request,
    ):
        """Intercept and block unwanted requests (media + ads)."""
        url = request.url
        hostname = ""

        try:
            hostname = url.split("/")[2]
        except Exception:
            pass

        if request.resource_type in {
            "media",
            "font",
            "beacon",
        }:
            # self.logger.info(f"Blocked resource: {request.resource_type} -> {hostname}")
            return route.abort()

        # Block media files
        if any(url.lower().endswith(ext.replace("*", "")) for ext in MEDIA_EXTENSIONS):
            self.session_logger.debug(f"Blocked media: {url}")
            return route.abort()

        # Block ad/tracker domains
        if any(domain in hostname for domain in BLOCKED_ADS):
            self.session_logger.debug(f"Blocked ad/tracker: {hostname}")
            return route.abort()

        return route.continue_()

    async def create_context_with_proxy(self) -> BrowserContext:
        """Create a new browser context using a random user agent and proxy (if provided)."""
        context_options: Dict[str, Any] = {
            "user_agent": random.choice(USER_AGENTS),
            "viewport": {"width": 1920, "height": 1080},
            "locale": random.choice(["en-US", "en-GB", "fr-FR", "de-DE"]),
            "java_script_enabled": True,
        }

        proxy = self.get_random_proxy(PROXIES)
        if proxy:
            context_options["proxy"] = proxy

        context = await self.browser.new_context(**context_options)
        stealth = Stealth()
        await stealth.apply_stealth_async(context)
    
        await context.route(
            "**/*",
            lambda route, request: self.intercept_requests(
                route, request
            ),
        )

        self.context = context

        return context

    async def clean_contexts_playwright(self):
        """Close the current browser context and reset it to None."""
        try:
            if getattr(self, "context", None) and self.context:
                await self.context.close()
            self.context = None
            self.session_logger.info("Playwright contexts closed cleanly.")
        except Exception as e:
            self.session_logger.warning(f"Error while cleaning Playwright: {e}")

    async def restart_context(self) -> None:
        """Fully restarts the Playwright browser and context."""
        await self.clean_contexts_playwright()
        await self.create_context_with_proxy()
        self.session_logger.info("Playwright context restarted successfully.")
