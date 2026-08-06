"""url_finder.py のユニットテスト (外部 API 呼び出しはモック)。"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from hplist.models import Facility, FacilityType
from hplist.url_finder import (
    _build_queries,
    _core_name,
    _extract_city,
    _parse_ddg_links,
    _score_url,
    find_url,
)


def _facility(name="長崎クリニック", address="長崎県長崎市中心町1-1"):
    return Facility(
        id="clinic_00001",
        facility_type=FacilityType.clinic,
        name=name,
        address=address,
    )


def test_score_url_portal_excluded():
    assert _score_url("https://caloo.jp/hospitals/detail/1234", "x") == 0.0
    assert _score_url("https://mednavi.jp/clinic/1234", "x") == 0.0


def test_score_url_or_jp_preferred():
    score = _score_url("https://nagasaki-clinic.or.jp/", "x")
    assert score >= 0.7


def test_score_url_generic():
    score = _score_url("https://example.co.jp/", "x")
    assert 0.0 < score < 1.0


def test_parse_ddg_links_decodes_redirects():
    """DDG の結果は //duckduckgo.com/l/?uddg=... というリダイレクト形式。"""
    html = (
        '<a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.michinoo.or.jp%2F&rut=x">A</a>'
        '<a href="/settings">設定</a>'
        '<a href="https://duckduckgo.com/about">about</a>'
    )
    assert _parse_ddg_links(html) == ["https://www.michinoo.or.jp/"]


def test_parse_ddg_links_filters_portals():
    html = '<a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fcaloo.jp%2Fhospitals%2F1">x</a>'
    assert _parse_ddg_links(html) == []


@pytest.mark.parametrize(
    "name,expected",
    [
        ("医療法人 厚生会 道ノ尾病院", "道ノ尾病院"),
        ("医療法人社団　和仁会　和仁会病院", "和仁会病院"),
        ("井上病院", "井上病院"),
        ("地方独立行政法人 長崎市立病院機構", "長崎市立病院機構"),
    ],
)
def test_core_name_strips_corporate_prefix(name, expected):
    assert _core_name(name) == expected


@pytest.mark.parametrize(
    "address,expected",
    [
        ("長崎県長崎市虹が丘町1-1", "長崎市"),      # 町名以下は落とす
        ("長崎県佐世保市大和町5", "佐世保市"),
        ("長崎県西彼杵郡時津町浦郷1", "西彼杵郡時津町"),
        ("長崎市宝町3-1", "長崎市"),                 # 県名なしでも動く
    ],
)
def test_extract_city(address, expected):
    assert _extract_city(address) == expected


def test_build_queries_prefers_core_name():
    f = _facility(name="医療法人 厚生会 道ノ尾病院", address="長崎県長崎市虹が丘町1-1")
    queries = _build_queries(f)
    assert queries[0] == "道ノ尾病院 長崎市"
    assert len(queries) == len(set(queries))


@pytest.mark.asyncio
async def test_find_url_google_hit(monkeypatch):
    import httpx

    async def mock_google(query, client):
        return ["https://nagasaki-clinic.or.jp/"]

    async def mock_bing(query, client):
        return []

    async def mock_ddg(query, client):
        return []

    monkeypatch.setattr("hplist.url_finder._search_google", mock_google)
    monkeypatch.setattr("hplist.url_finder._search_bing", mock_bing)
    monkeypatch.setattr("hplist.url_finder._search_duckduckgo", mock_ddg)

    async with httpx.AsyncClient() as client:
        url, conf = await find_url(_facility(), client)

    assert url == "https://nagasaki-clinic.or.jp/"
    assert conf in ("high", "medium")


@pytest.mark.asyncio
async def test_find_url_no_results(monkeypatch):
    import httpx

    async def mock_empty(query, client):
        return []

    monkeypatch.setattr("hplist.url_finder._search_google", mock_empty)
    monkeypatch.setattr("hplist.url_finder._search_bing", mock_empty)
    monkeypatch.setattr("hplist.url_finder._search_duckduckgo", mock_empty)

    async with httpx.AsyncClient() as client:
        url, conf = await find_url(_facility(), client)

    assert url is None
    assert conf == "none"
