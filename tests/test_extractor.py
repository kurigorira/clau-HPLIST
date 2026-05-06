"""extractor.py のユニットテスト (Claude API はスタブ)。"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from hplist.extractor import extract_from_pages
from hplist.models import Facility, FacilityType


def _facility():
    return Facility(
        id="hospital_00001",
        facility_type=FacilityType.hospital,
        name="長崎大学病院",
        address="長崎県長崎市坂本1-7-1",
        url="https://www.mh.nagasaki-u.ac.jp/",
    )


def _make_claude_stub(doctors_response):
    """Claude API レスポンスをスタブする。"""

    class FakeBlock:
        type = "tool_use"
        name = "extract_doctors"
        input = doctors_response

    class FakeResponse:
        content = [FakeBlock()]

    client = MagicMock()
    client.messages.create.return_value = FakeResponse()
    return client


def test_extract_basic():
    client = _make_claude_stub(
        {
            "confidence": "high",
            "doctors": [
                {
                    "department": "内科",
                    "name": "山田 太郎",
                    "title": "院長",
                    "schedule": [{"day": "月", "session": "午前"}],
                }
            ],
        }
    )
    html = "<html><body>外来担当医 山田太郎 内科 月曜午前</body></html>"
    result = extract_from_pages(_facility(), [("https://example.or.jp/staff", html)], client)
    assert len(result.doctors) == 1
    assert result.doctors[0].name == "山田 太郎"
    assert result.doctors[0].department == "内科"
    assert result.confidence == "high"


def test_extract_deduplication():
    client = _make_claude_stub(
        {
            "confidence": "medium",
            "doctors": [
                {"department": "内科", "name": "田中 花子", "schedule": []},
                {"department": "内科", "name": "田中 花子", "schedule": []},
            ],
        }
    )
    html = "<html><body>田中花子 内科</body></html>"
    result = extract_from_pages(
        _facility(),
        [("https://example.or.jp/staff", html), ("https://example.or.jp/gairai", html)],
        client,
    )
    assert len(result.doctors) == 1


def test_extract_empty_html():
    client = _make_claude_stub({"confidence": "low", "doctors": []})
    result = extract_from_pages(_facility(), [], client)
    assert result.doctors == []
    assert result.confidence == "low"
