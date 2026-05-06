"""url_finder.py のユニットテスト (外部 API 呼び出しはモック)。"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from hplist.models import Facility, FacilityType
from hplist.url_finder import _score_url, find_url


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
