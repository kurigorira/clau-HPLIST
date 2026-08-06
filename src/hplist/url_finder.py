"""施設名からホームページ URL を自動探索する。

優先順:
  1. Google Custom Search API (GOOGLE_API_KEY + GOOGLE_CSE_ID)
  2. Bing Web Search API (BING_SUBSCRIPTION_KEY)
  3. DuckDuckGo HTML スクレイプ (API キー不要、低速)
"""
from __future__ import annotations

import logging
import os
import re
from html import unescape as html_unescape
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .models import Facility

log = logging.getLogger(__name__)

# 同じ設定ミスを施設ごとに繰り返し出さないための抑制
_warned: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning(message)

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


# 法人格の接頭辞。検索語に混ざると精度が落ちるので落とす。
_CORP_PREFIX = re.compile(
    r"^(地方独立行政法人|独立行政法人|国立大学法人|社会福祉法人|特定医療法人|"
    r"社会医療法人|医療法人社団|医療法人財団|一般社団法人|一般財団法人|"
    r"公益社団法人|公益財団法人|医療法人|日本赤十字社)\s*"
)


def _core_name(name: str) -> str:
    """「医療法人 厚生会 道ノ尾病院」→「道ノ尾病院」。

    法人格を除いたうえで、空白区切りなら最後のトークンが施設名そのもの
    (前は運営母体の会名) であることが多い。
    """
    cleaned = _CORP_PREFIX.sub("", name).strip()
    tokens = [t for t in re.split(r"[\s　]+", cleaned) if t]
    if len(tokens) > 1:
        return tokens[-1]
    return cleaned or name


def _build_queries(facility: Facility) -> list[str]:
    name = facility.name
    core = _core_name(name)
    city = _extract_city(facility.address)

    queries = [f"{core} {city}"]
    if core != name:
        queries.append(f"{name} {city}")
    if facility.departments:
        queries.append(f"{core} {city} {facility.departments[0]} 外来 担当医")

    # 重複を除きつつ順序を保つ
    seen: set[str] = set()
    return [q for q in queries if not (q in seen or seen.add(q))]


def _extract_city(address: str) -> str:
    """住所から市区町村までを取り出す (町名以下は検索語として冗長なので落とす)。"""
    s = re.sub(r"[\s　]", "", address)
    s = re.sub(r"^長崎県", "", s)

    for pattern in (r"(.+?市)", r"(.+?郡.+?[町村])", r"(.+?[町村])"):
        m = re.match(pattern, s)
        if m:
            return m.group(1)
    return ""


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
    if resp.status_code != 200:
        # 設定ミス (cx が不正、API 未有効化など) は毎回同じ理由で失敗するので、
        # 握りつぶさず Google が返した理由をそのまま出す。
        detail = ""
        try:
            err = resp.json().get("error", {})
            reason = ""
            if err.get("errors"):
                reason = err["errors"][0].get("reason", "")
            detail = f"{err.get('message', '')} {reason}".strip()
        except Exception:
            detail = resp.text[:200]
        _warn_once(
            f"google:{resp.status_code}",
            f"Google Custom Search が {resp.status_code} を返しました: {detail}\n"
            f"  → GOOGLE_CSE_ID / GOOGLE_API_KEY を確認してください "
            f"(cx が不正だと 400 になります)",
        )
        return []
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


def _parse_ddg_links(html: str) -> list[str]:
    """DuckDuckGo の結果ページから外部サイトの URL を取り出す。

    結果リンクは `//duckduckgo.com/l/?uddg=<percent-encoded>` という
    プロトコル相対のリダイレクト形式なので、uddg を復元する必要がある。
    """
    urls: list[str] = []
    seen: set[str] = set()

    for m in re.finditer(r'href="([^"]+)"', html):
        href = html_unescape(m.group(1))

        if "uddg=" in href:                      # リダイレクト経由の結果リンク
            qs = parse_qs(urlparse(href if "//" not in href[:2] else "https:" + href).query)
            target = (qs.get("uddg") or [""])[0]
            if not target:
                continue
            url = unquote(target)
        elif href.startswith("http"):            # 稀に直リンクのことがある
            url = href
        else:
            continue

        host = urlparse(url).netloc.lower()
        if not host or "duckduckgo.com" in host:
            continue
        if _PORTAL_PATTERNS.search(url):
            continue
        if url in seen:
            continue
        seen.add(url)
        urls.append(url)
        if len(urls) >= 5:
            break

    return urls


async def _search_serper(query: str, client: httpx.AsyncClient) -> list[str]:
    """Serper.dev (Google 検索の代理 API)。キー1個だけで使える。"""
    key = os.getenv("SERPER_API_KEY", "")
    if not key:
        return []
    resp = await client.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": key, "Content-Type": "application/json"},
        json={"q": query, "gl": "jp", "hl": "ja", "num": 5},
        timeout=15,
    )
    if resp.status_code != 200:
        _warn_once(
            f"serper:{resp.status_code}",
            f"Serper が {resp.status_code} を返しました: {resp.text[:200]}",
        )
        return []
    return [r["link"] for r in resp.json().get("organic", []) if r.get("link")]


async def _search_brave(query: str, client: httpx.AsyncClient) -> list[str]:
    """Brave Search API。こちらもキー1個だけ。"""
    key = os.getenv("BRAVE_API_KEY", "")
    if not key:
        return []
    resp = await client.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": key, "Accept": "application/json"},
        params={"q": query, "country": "JP", "search_lang": "jp", "count": 5},
        timeout=15,
    )
    if resp.status_code != 200:
        _warn_once(
            f"brave:{resp.status_code}",
            f"Brave Search が {resp.status_code} を返しました: {resp.text[:200]}",
        )
        return []
    return [r["url"] for r in resp.json().get("web", {}).get("results", []) if r.get("url")]


async def _search_duckduckgo(query: str, client: httpx.AsyncClient) -> list[str]:
    """DuckDuckGo の HTML 版を叩く (API キー不要のフォールバック)。"""
    # lite 版 + POST のほうがボット判定を受けにくい
    resp = await client.post(
        "https://lite.duckduckgo.com/lite/",
        data={"q": query},
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ja,en-US;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        timeout=15,
        follow_redirects=True,
    )

    # 202 は結果ではなくボット判定チャレンジ。無言で 0 件にすると原因が見えない。
    if resp.status_code == 202 or "anomaly" in resp.text[:2000].lower():
        _warn_once(
            "ddg:blocked",
            "DuckDuckGo にボット判定でブロックされました (202)。"
            "URL 探索の成功率が大きく下がります。\n"
            "  → GOOGLE_API_KEY / GOOGLE_CSE_ID の設定を推奨します",
        )
        return []
    if resp.status_code != 200:
        return []

    return _parse_ddg_links(resp.text)


# 検索バックエンド: (表示名, 必要な環境変数, 関数)
# 上から順に試し、最初に結果を返したものを採用する。
BACKENDS: list[tuple[str, tuple[str, ...], object]] = [
    ("Google Custom Search", ("GOOGLE_API_KEY", "GOOGLE_CSE_ID"), _search_google),
    ("Serper.dev", ("SERPER_API_KEY",), _search_serper),
    ("Brave Search", ("BRAVE_API_KEY",), _search_brave),
    ("Bing Web Search", ("BING_SUBSCRIPTION_KEY",), _search_bing),
    ("DuckDuckGo", (), _search_duckduckgo),
]


def configured_backends() -> list[str]:
    """キーが設定済みのバックエンド名 (DuckDuckGo は常に利用可能扱い)。"""
    return [
        name
        for name, env_vars, _ in BACKENDS
        if env_vars and all(os.getenv(v) for v in env_vars)
    ]


async def find_url(
    facility: Facility, client: httpx.AsyncClient
) -> tuple[Optional[str], str]:
    """施設の公式 URL を探索。(url, confidence) を返す。confidence: high/medium/low"""
    for query in _build_queries(facility):
        candidates: list[str] = []
        for _name, _env, search_fn in BACKENDS:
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
