"""SQLite キャッシュ: 途中再開・差分再実行に対応。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Optional

from .models import ExtractionResult, Facility


_DDL = """
CREATE TABLE IF NOT EXISTS facilities (
    id          TEXT PRIMARY KEY,
    name        TEXT,
    url         TEXT,
    url_conf    TEXT,
    updated_at  TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS pages (
    facility_id TEXT,
    url         TEXT,
    html_hash   TEXT,
    fetched_at  TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (facility_id, url)
);
CREATE TABLE IF NOT EXISTS extractions (
    facility_id TEXT PRIMARY KEY,
    result_json TEXT,
    extracted_at TEXT DEFAULT (datetime('now'))
);
"""


class Cache:
    def __init__(self, db_path: Path) -> None:
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.executescript(_DDL)
        self._conn.commit()

    # --- facilities ---

    def save_facility_url(self, facility: Facility) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO facilities (id, name, url, url_conf) VALUES (?,?,?,?)",
            (facility.id, facility.name, facility.url, facility.url_confidence),
        )
        self._conn.commit()

    def get_facility_url(self, facility_id: str) -> tuple[Optional[str], Optional[str]]:
        row = self._conn.execute(
            "SELECT url, url_conf FROM facilities WHERE id=?", (facility_id,)
        ).fetchone()
        return (row[0], row[1]) if row else (None, None)

    # --- pages ---

    def page_needs_fetch(self, facility_id: str, url: str, current_html: Optional[str]) -> bool:
        row = self._conn.execute(
            "SELECT html_hash FROM pages WHERE facility_id=? AND url=?",
            (facility_id, url),
        ).fetchone()
        if row is None:
            return True
        if current_html is None:
            return False
        new_hash = hashlib.md5(current_html.encode()).hexdigest()
        return row[0] != new_hash

    def save_page(self, facility_id: str, url: str, html: str) -> None:
        html_hash = hashlib.md5(html.encode()).hexdigest()
        self._conn.execute(
            "INSERT OR REPLACE INTO pages (facility_id, url, html_hash) VALUES (?,?,?)",
            (facility_id, url, html_hash),
        )
        self._conn.commit()

    # --- extractions ---

    def save_extraction(self, result: ExtractionResult) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO extractions (facility_id, result_json) VALUES (?,?)",
            (result.facility_id, result.model_dump_json()),
        )
        self._conn.commit()

    def get_extraction(self, facility_id: str) -> Optional[ExtractionResult]:
        row = self._conn.execute(
            "SELECT result_json FROM extractions WHERE facility_id=?", (facility_id,)
        ).fetchone()
        if row is None:
            return None
        return ExtractionResult.model_validate_json(row[0])

    def all_extractions(self) -> list[ExtractionResult]:
        rows = self._conn.execute("SELECT result_json FROM extractions").fetchall()
        return [ExtractionResult.model_validate_json(r[0]) for r in rows]

    def close(self) -> None:
        self._conn.close()
