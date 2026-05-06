"""Claude API (tool_use) を使って HTML から担当医情報を構造化抽出する。"""
from __future__ import annotations

import json
import os
from typing import Any

import anthropic
import trafilatura
from tenacity import retry, stop_after_attempt, wait_exponential

from .models import Doctor, ExtractionResult, Facility, Schedule

_MODEL = "claude-haiku-4-5-20251001"
_MAX_INPUT_CHARS = 12000  # trafilatura 後のテキスト上限

_SYSTEM_PROMPT = """あなたは日本の医療機関サイトから外来担当医情報を抽出する専門家です。
与えられたテキストから、外来診療の担当医師の情報を正確に抽出してください。

抽出ルール:
- 担当医師の「氏名」「診療科」「担当曜日・午前/午後」を抽出する
- 氏名は姓名をスペースで区切り、敬称 (先生/Dr. 等) は除く
- 診療科は標準的な名称に統一する (例: 「内科・消化器」→「消化器内科」)
- 担当曜日は「月火水木金土日」で表現する
- 情報が不明な場合は省略し、無理に推測しない
- 院長・副院長などの役職があれば title に含める"""

_EXTRACT_TOOL: dict[str, Any] = {
    "name": "extract_doctors",
    "description": "外来担当医情報を構造化して返す",
    "input_schema": {
        "type": "object",
        "properties": {
            "doctors": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "department": {"type": "string", "description": "診療科名"},
                        "name": {"type": "string", "description": "医師氏名 (敬称なし)"},
                        "title": {"type": "string", "description": "役職 (院長など)"},
                        "schedule": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "day": {"type": "string", "description": "曜日 (月/火/水/木/金/土/日)"},
                                    "session": {"type": "string", "description": "午前/午後/終日"},
                                },
                                "required": ["day"],
                            },
                        },
                    },
                    "required": ["department", "name"],
                },
            },
            "confidence": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "抽出の信頼度",
            },
        },
        "required": ["doctors", "confidence"],
    },
}


def _extract_text(html: str) -> str:
    text = trafilatura.extract(html, include_tables=True, no_fallback=False)
    if not text:
        # trafilatura がテキストを取れない場合 (単純 HTML 等) はタグを除去してフォールバック
        import re
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
    return (text or "")[:_MAX_INPUT_CHARS]


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def _call_claude(text: str, client: anthropic.Anthropic) -> dict[str, Any]:
    response = client.messages.create(
        model=_MODEL,
        max_tokens=2048,
        system=[
            {
                "type": "text",
                "text": _SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        tools=[_EXTRACT_TOOL],
        tool_choice={"type": "tool", "name": "extract_doctors"},
        messages=[
            {
                "role": "user",
                "content": f"以下のテキストから外来担当医情報を抽出してください:\n\n{text}",
            }
        ],
    )
    for block in response.content:
        if block.type == "tool_use" and block.name == "extract_doctors":
            return block.input
    return {"doctors": [], "confidence": "low"}


def extract_from_pages(
    facility: Facility,
    pages: list[tuple[str, str]],
    client: anthropic.Anthropic,
) -> ExtractionResult:
    """複数ページ (url, html) から担当医を抽出して ExtractionResult を返す。"""
    all_doctors: list[Doctor] = []
    best_confidence = "low"
    best_url = facility.url

    for url, html in pages:
        text = _extract_text(html)
        if not text:
            continue
        try:
            raw = _call_claude(text, client)
        except Exception as e:
            continue

        confidence = raw.get("confidence", "low")
        if confidence == "high" or (confidence == "medium" and best_confidence == "low"):
            best_confidence = confidence
            best_url = url

        for doc_raw in raw.get("doctors", []):
            schedules = [
                Schedule(day=s.get("day", ""), session=s.get("session", ""))
                for s in doc_raw.get("schedule", [])
            ]
            all_doctors.append(
                Doctor(
                    department=doc_raw.get("department", ""),
                    name=doc_raw.get("name", ""),
                    title=doc_raw.get("title"),
                    schedule=schedules,
                    source_url=url,
                )
            )

    # 重複除去 (同名・同診療科)
    seen: set[tuple[str, str]] = set()
    unique_doctors: list[Doctor] = []
    for doc in all_doctors:
        key = (doc.name, doc.department)
        if key not in seen:
            seen.add(key)
            unique_doctors.append(doc)

    return ExtractionResult(
        facility_id=facility.id,
        facility_name=facility.name,
        doctors=unique_doctors,
        confidence=best_confidence,
        source_url=best_url,
    )
