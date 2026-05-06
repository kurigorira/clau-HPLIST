"""loader.py のユニットテスト。"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

import openpyxl
import pytest

from hplist.loader import load_file, _normalize, _parse_departments
from hplist.models import FacilityType


def _make_xlsx(rows: list[list], tmp_path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    p = tmp_path / "test.xlsx"
    wb.save(str(p))
    return p


def test_normalize():
    # 全角スペースは NFKC で半角に変換され、前後は strip、内部は保持
    assert _normalize("　内科　") == "内科"
    assert _normalize(None) == ""
    assert _normalize(123) == "123"


def test_parse_departments():
    assert _parse_departments("内科、外科、小児科") == ["内科", "外科", "小児科"]
    assert _parse_departments("内科 外科") == ["内科", "外科"]
    assert _parse_departments("") == []


def test_load_file_basic(tmp_path):
    path = _make_xlsx(
        [
            ["施設名", "所在地", "電話番号", "標榜診療科"],
            ["長崎クリニック", "長崎県長崎市中心町1-1", "095-000-0001", "内科、外科"],
            ["島原病院", "長崎県島原市本町2-2", "0957-00-0002", "内科"],
        ],
        tmp_path,
    )
    facilities = load_file(path, FacilityType.clinic)
    assert len(facilities) == 2
    assert facilities[0].name == "長崎クリニック"
    assert "内科" in facilities[0].departments
    assert "外科" in facilities[0].departments
    assert facilities[1].name == "島原病院"


def test_load_file_no_name_col(tmp_path):
    path = _make_xlsx([["住所", "電話"], ["長崎市", "095-000-0000"]], tmp_path)
    with pytest.raises(ValueError, match="施設名列"):
        load_file(path, FacilityType.hospital)


def test_load_file_skips_empty_names(tmp_path):
    path = _make_xlsx(
        [
            ["施設名", "所在地"],
            ["クリニックA", "長崎市"],
            ["", "長崎市"],
            ["クリニックB", "諫早市"],
        ],
        tmp_path,
    )
    facilities = load_file(path, FacilityType.clinic)
    assert len(facilities) == 2
