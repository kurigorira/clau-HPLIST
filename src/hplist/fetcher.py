"""ホームページの HTML を取得する。

- httpx で通常の GET
- 本文が短い (<500 文字) 場合は Playwright でレンダリング
- robots.txt を尊重
- ドメインごとに 3 秒間隔
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

_USER_AGENT = "Mozilla/5.0 (compatible; hplist/0.1; +research)"

# 担当医情報がありそうなパスの候補 (優先順)
_DOCTOR_PATHS = [
    "/staff",
    "/doctor",
    "/doctors",
    "/medical-staff",
    "/physician",
    "/外来担当医",
    "/shinryou",
    "/gairai",
    "/iryou",
    "/about/staff",
    "/about/doctor",
    "/medical/staff",
    "/introduction",
    "/staff.html",
    "/doctor.html",
    "/gairai.html",
]

# ドメインごとの最終アクセス時刻
_last_access: dict[str, float] = defaultdict(float)
_RATE_LIMIT_SECS = 3.0


async def _rate_limit(domain: str) -> None:
    elapsed = time.monotonic() - _last_access[domain]
    if elapsed < _RATE_LIMIT_SECS:
        await asyncio.sleep(_RATE_LIMIT_SECS - elapsed)
    _last_access[domain] = time.monotonic()


def _is_allowed(url: str) -> bool:
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = RobotFileParser()
    rp.set_url(robots_url)
    try:
        rp.read()
    except Exception:
        return True
    return rp.can_fetch(_USER_AGENT, url)


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
async def _get_html(url: str, client: httpx.AsyncClient) -> str:
    domain = urlparse(url).netloc
    await _rate_limit(domain)
    resp = await client.get(
        url,
        headers={"User-Agent": _USER_AGENT},
        follow_redirects=True,
        timeout=20,
    )
    resp.raise_for_status()
    return resp.text


async def _playwright_render(url: str) -> str:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return ""

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page(user_agent=_USER_AGENT)
            await page.goto(url, wait_until="networkidle", timeout=30000)
            content = await page.content()
        finally:
            await browser.close()
    return content


async def fetch_page(url: str, client: httpx.AsyncClient) -> Optional[str]:
    """URL の HTML を取得。JS レンダリングが必要な場合は Playwright を使用。"""
    if not _is_allowed(url):
        return None
    try:
        html = await _get_html(url, client)
    except Exception:
        return None

    # 本文が短すぎる → Playwright でレンダリング
    if len(html) < 500:
        html = await _playwright_render(url) or html

    return html if html else None


async def fetch_doctor_pages(
    base_url: str, client: httpx.AsyncClient
) -> list[tuple[str, str]]:
    """base_url と担当医候補パスの HTML をまとめて取得。(url, html) のリストを返す。"""
    results: list[tuple[str, str]] = []

    # トップページ
    html = await fetch_page(base_url, client)
    if html:
        results.append((base_url, html))

    # 担当医候補パスを並列取得 (最大5並列)
    candidate_urls = [urljoin(base_url, path) for path in _DOCTOR_PATHS]
    semaphore = asyncio.Semaphore(5)

    async def _try(url: str) -> None:
        async with semaphore:
            h = await fetch_page(url, client)
            if h and len(h) > 500:
                results.append((url, h))

    await asyncio.gather(*[_try(u) for u in candidate_urls])
    return results
