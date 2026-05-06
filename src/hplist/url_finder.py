"""施設名からホームページ URL を自動探索する。

優先順:
  1. Google Custom Search API (GOOGLE_API_KEY + GOOGLE_CSE_ID)
  2. Bing Web Search API (BING_SUBSCRIPTION_KEY)
  3. DuckDuckGo HTML スクレイプ (API キー不要、低速)
"""
from __future__ import annotations

import os
import re
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

from .models import Facility

# 公式サイトとは無関係のポータル・辞書系ドメインを除外
_PORTAL_PATTERNS = re.compile(
    r"(jimdo|wix|clinicaltrials|caloo|mednavi|medley|"
    r"病院なび|医療法人|homelike|iryou-navi|jmap|"
    r"minkabu|ehospital|byoin-navi|kango|clinics|"
    r"kakuyasu-hikaku|facebook|instagram|twitter|"
    r"tabelog|hotpepper|map\.google|maps\.apple|"
    r"wikipedia|wikimedia|amazon|rakuten|yahoo\.co\.jp/shopping)",
    re.IGNORECASE,
)


def _score_url(url: str, facility_name: str) -> float:
    """URLの「公式っぽさ」を 0〜1 でスコアリング。"""
    if _PORTAL_PATTERNS.search(url):
        return 0.0
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    score = 0.5
    # カタカナ・ひらがなは URL に出にくいので施設名の読み仮名をローマ字化する代わりに
    # ドメインに "clinic", "hospital", "med", "cl", "hp" が含まれると加点
    if re.search(r"(clinic|hospital|med|cl\.|hp\.|hosp)", domain):
        score += 0.2
    # 独自ドメインは加点
    if not re.search(r"\.(jp\.net|or\.jp|ne\.jp|co\.jp|ac\.jp|go\.jp|jp)$", domain):
        score -= 0.1
    # or.jp (医療法人系) は最優先
    if domain.endswith(".or.jp"):
        score += 0.3
    return min(max(score, 0.0), 1.0)


def _build_queries(facility: Facility) -> list[str]:
    name = facility.name
    city = _extract_city(facility.address)
    queries = [f"{name} {city} 公式サイト"]
    if facility.departments:
        queries.append(f"{name} {city} {facility.departments[0]} 外来 担当医")
    queries.append(f"{name} {city}")
    return queries


def _extract_city(address: str) -> str:
    m = re.search(r"長崎県(.{2,6}[市町村])", address)
    return m.group(1) if m else ""


async def _search_google(query: str, client: httpx.AsyncClient) -> list[str]:
    api_key = os.getenv("GOOGLE_API_KEY", "")
    cse_id = os.getenv("GOOGLE_CSE_ID", "")
    if not api_key or not cse_id:
        return []
    resp = await client.get(
        "https://www.googleapis.com/customsearch/v1",
        params={"key": api_key, "cx": cse_id, "q": query, "num": 5, "lr": "lang_ja"},
        timeout=10,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    return [item["link"] for item in items]


async def _search_bing(query: str, client: httpx.AsyncClient) -> list[str]:
    key = os.getenv("BING_SUBSCRIPTION_KEY", "")
    if not key:
        return []
    resp = await client.get(
        "https://api.bing.microsoft.com/v7.0/search",
        headers={"Ocp-Apim-Subscription-Key": key},
        params={"q": query, "mkt": "ja-JP", "count": 5},
        timeout=10,
    )
    resp.raise_for_status()
    results = resp.json().get("webPages", {}).get("value", [])
    return [r["url"] for r in results]


async def _search_duckduckgo(query: str, client: httpx.AsyncClient) -> list[str]:
    """DuckDuckGo の HTML 検索結果からリンクを抽出 (フォールバック)。"""
    resp = await client.get(
        "https://html.duckduckgo.com/html/",
        params={"q": query},
        headers={"User-Agent": "Mozilla/5.0 (compatible; hplist/0.1; +research)"},
        timeout=15,
        follow_redirects=True,
    )
    urls: list[str] = []
    for m in re.finditer(r'<a[^>]+href="(https?://[^"]+)"', resp.text):
        url = m.group(1)
        if not _PORTAL_PATTERNS.search(url):
            urls.append(url)
        if len(urls) >= 5:
            break
    return urls


async def find_url(
    facility: Facility, client: httpx.AsyncClient
) -> tuple[Optional[str], str]:
    """施設の公式 URL を探索。(url, confidence) を返す。confidence: high/medium/low"""
    for query in _build_queries(facility):
        candidates: list[str] = []
        for search_fn in (_search_google, _search_bing, _search_duckduckgo):
            try:
                results = await search_fn(query, client)
                if results:
                    candidates = results
                    break
            except Exception:
                continue

        if not candidates:
            continue

        scored = sorted(candidates, key=lambda u: _score_url(u, facility.name), reverse=True)
        best = scored[0]
        if _score_url(best, facility.name) >= 0.5:
            confidence = "high" if _score_url(best, facility.name) >= 0.7 else "medium"
            return best, confidence

    return None, "none"
