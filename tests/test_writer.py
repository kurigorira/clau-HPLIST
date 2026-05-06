"""writer.py のユニットテスト。"""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from hplist.models import Doctor, ExtractionResult, Facility, FacilityType, Schedule
from hplist.writer import write_excel


def _make_facility(fid="clinic_00001", name="テストクリニック"):
    return Facility(
        id=fid,
        facility_type=FacilityType.clinic,
        name=name,
        address="長崎県長崎市テスト町1-1",
        phone="095-000-0000",
        url="https://test-clinic.or.jp/",
    )


def test_write_excel_basic(tmp_path):
    facility = _make_facility()
    result = ExtractionResult(
        facility_id="clinic_00001",
        facility_name="テストクリニック",
        confidence="high",
        doctors=[
            Doctor(
                department="内科",
                name="山田 太郎",
                title="院長",
                schedule=[Schedule(day="月", session="午前")],
                source_url="https://test-clinic.or.jp/staff",
            )
        ],
    )
    out = tmp_path / "out.xlsx"
    write_excel([result], {"clinic_00001": facility}, out)
    assert out.exists()

    wb = openpyxl.load_workbook(str(out))
    ws = wb["一覧"]
    # ヘッダー行 + データ行 1件
    assert ws.max_row == 2
    # 医師名が書き込まれている
    row_data = [ws.cell(2, c).value for c in range(1, 14)]
    assert "山田 太郎" in row_data
    assert "内科" in row_data


def test_write_excel_review_sheet(tmp_path):
    facility = _make_facility()
    result = ExtractionResult(
        facility_id="clinic_00001",
        facility_name="テストクリニック",
        confidence="low",
        doctors=[],
        error="HP なし",
    )
    out = tmp_path / "out.xlsx"
    write_excel([result], {"clinic_00001": facility}, out)
    wb = openpyxl.load_workbook(str(out))
    ws = wb["要確認"]
    assert ws.max_row == 2
    assert ws.cell(2, 7).value == "low"
