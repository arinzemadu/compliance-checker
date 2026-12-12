"""Compliance Checker API.

GET  /api/health   -> "ok"
GET  /api/regions  -> regions, their laws and WCAG targets
POST /api/scan     -> {"url": "...", "region": "uk"} -> per-criterion WCAG report

Scans run one or two at a time; others wait in a short queue. Rate limiting per IP
is done by nginx in front. Scanned URLs are not stored; logs keep only the host name.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse
from playwright.async_api import Error as PlaywrightError
from pydantic import BaseModel, Field

import netguard
import wcag
from scanner import Blocked, Busy, Scanner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


ALLOWED_PORTS = {None, 80, 443, 8080, 8443}
state: dict = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    proxy, port = await netguard.start_proxy()
    scanner = Scanner(
        proxy_port=port,
        max_concurrent=env_int("MAX_CONCURRENT_SCANS", 2),
        max_queue=env_int("MAX_QUEUED_SCANS", 10),
        queue_wait=env_int("QUEUE_WAIT_SECONDS", 60),
        scan_timeout=env_int("SCAN_TIMEOUT_SECONDS", 90),
    )
    await scanner.start()
    state["scanner"] = scanner
    yield
    await scanner.stop()
    proxy.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class ScanRequest(BaseModel):
    url: str = Field(max_length=2048)
    region: str = Field(default="other", max_length=20)


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


NOT_PUBLIC = "That address can't be scanned. Please enter a public website address."


@app.get("/api/health", response_class=PlainTextResponse)
async def health():
    return "ok"


@app.get("/api/regions")
async def regions():
    return list(wcag.REGIONS.values())


@app.post("/api/scan")
async def scan(req: ScanRequest):
    raw = req.url.strip()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return error(400, "That doesn't look like a web address.")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return error(400, "Please enter a web address starting with http:// or https://")
    if parts.username or parts.password or port not in ALLOWED_PORTS:
        return error(400, NOT_PUBLIC)
    if not await netguard.resolve_public(parts.hostname):
        return error(400, "We couldn't find that website, or it isn't a public address.")

    region = wcag.REGIONS.get(req.region) or wcag.REGIONS["other"]
    version = region["wcag"]
    log.info("scan %s (%s, WCAG %s)", parts.hostname, region["id"], version)

    try:
        result = await state["scanner"].scan(raw, wcag.AXE_TAGS[version])
    except Busy:
        return error(503, "The scanner is busy right now. Please try again in a minute.")
    except Blocked:
        return error(400, NOT_PUBLIC)
    except asyncio.TimeoutError:
        return error(504, "The website took too long to load.")
    except PlaywrightError as e:
        msg = str(e)
        log.warning("scan of %s failed: %s", parts.hostname, msg.splitlines()[0][:200])
        if "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_BLOCKED" in msg:
            return error(400, NOT_PUBLIC)
        if "ERR_NAME_NOT_RESOLVED" in msg:
            return error(400, "We couldn't find that website.")
        if "ERR_CERT" in msg or "SSL" in msg:
            return error(502, "The website's security certificate isn't valid.")
        return error(502, "We couldn't load that website. Please check the address and try again.")

    report = wcag.build_report(result["axe"], version)
    return {
        "url": raw,
        "final_url": result["final_url"],
        "title": result["title"],
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_ms": result["duration_ms"],
        "engine": f"axe-core {result['axe'].get('testEngine', {}).get('version', '')}".strip(),
        "region": {"id": region["id"], "name": region["name"]},
        "standard": f"WCAG {version} AA",
        **report,
    }
