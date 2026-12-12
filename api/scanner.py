"""Headless Chromium + axe-core. One shared browser, a fresh context per scan."""

import asyncio
import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Browser, Error as PlaywrightError, async_playwright

from netguard import resolve_public

log = logging.getLogger("scanner")
AXE_JS = (Path(__file__).parent / "vendor" / "axe.min.js").read_text()


class Busy(Exception):
    """Too many scans waiting."""


class Blocked(Exception):
    """The page (or a redirect) went to a non-public address."""


class Scanner:
    def __init__(self, proxy_port: int, max_concurrent: int, max_queue: int,
                 queue_wait: float, scan_timeout: float):
        self.proxy_port = proxy_port
        self.sem = asyncio.Semaphore(max_concurrent)
        self.max_queue = max_queue
        self.queue_wait = queue_wait
        self.scan_timeout = scan_timeout
        self.waiting = 0
        self._pw = None
        self._browser: Browser | None = None
        self._launch_lock = asyncio.Lock()

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        try:
            await self._get_browser()
        except Exception as e:  # don't stop the API from starting; retry on first scan
            log.error("browser launch failed: %s", e)

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    async def _get_browser(self) -> Browser:
        async with self._launch_lock:
            if self._browser and self._browser.is_connected():
                return self._browser
            log.info("launching Chromium")
            self._browser = await self._pw.chromium.launch(
                headless=True,
                args=[
                    "--disable-dev-shm-usage",
                    # WebRTC UDP would bypass the proxy.
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--disable-features=WebRtcHideLocalIpsWithMdns",
                ],
                # Every connection goes through the filtering proxy. Playwright also adds
                # <-loopback>, so localhost isn't exempt from the proxy.
                proxy={"server": f"http://127.0.0.1:{self.proxy_port}"},
            )
            return self._browser

    async def scan(self, url: str, tags: list[str]) -> dict:
        if self.waiting >= self.max_queue:
            raise Busy()
        self.waiting += 1
        try:
            await asyncio.wait_for(self.sem.acquire(), self.queue_wait)
        except asyncio.TimeoutError:
            raise Busy()
        finally:
            self.waiting -= 1
        try:
            return await asyncio.wait_for(self._scan(url, tags), self.scan_timeout)
        finally:
            self.sem.release()

    async def _scan(self, url: str, tags: list[str]) -> dict:
        started = time.monotonic()
        browser = await self._get_browser()
        context = await browser.new_context(
            bypass_csp=True,          # strict CSPs would block the injected axe script
            accept_downloads=False,
            service_workers="block",
            viewport={"width": 1280, "height": 900},
            user_agent=None,
        )
        try:
            page = await context.new_page()
            try:
                await page.goto(url, wait_until="load", timeout=45_000)
            except PlaywrightError as e:
                if "Timeout" not in str(e):
                    raise
                # Slow page (ads, trackers): scan what has rendered so far.
            try:
                await page.wait_for_load_state("networkidle", timeout=5_000)
            except PlaywrightError:
                pass

            # A redirect to a non-public address is refused by the proxy and leaves the
            # browser on an error page: report that instead of scanning the error page.
            final = urlsplit(page.url)
            if final.scheme not in ("http", "https") or not await resolve_public(final.hostname or ""):
                raise Blocked()

            await page.add_script_tag(content=AXE_JS)
            axe = await page.evaluate(
                """(tags) => axe.run(document, {
                       runOnly: { type: 'tag', values: tags },
                       resultTypes: ['violations', 'incomplete'],
                   })""",
                tags,
            )
            return {
                "final_url": page.url,
                "title": (await page.title())[:300],
                "axe": axe,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        finally:
            await context.close()
