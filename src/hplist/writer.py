"""抽出結果を Excel (xlsx) に書き出す。

Sheet 1 "一覧" : 全件フラット (施設名, 診療科, 医師名, 役職, 曜日, 午前/午後, 出典URL)
Sheet 2 "要確認" : confidence=low または doctors=0 の施設
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import ExtractionResult, Facility, FacilityType

_HEADER_FILL = PatternFill("solid", fgColor="4472C4")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
_WARN_FILL = PatternFill("solid", fgColor="FFE699")

_FLAT_HEADERS = [
    "施設ID", "施設種別", "施設名", "住所", "電話", "診療科",
    "医師名", "役職", "担当曜日", "担当時間帯", "HP URL", "信頼度", "出典ページ",
]

_REVIEW_HEADERS = [
    "施設ID", "施設種別", "施設名", "住所", "電話", "HP URL", "信頼度", "エラー",
]


def _write_header(ws, headers: list[str]) -> None:
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")


def _auto_width(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=0)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max_len + 4, 50)


def write_excel(
    results: list[ExtractionResult],
    facilities: dict[str, Facility],
    output_path: Path,
) -> None:
    wb = Workbook()
    ws_flat = wb.active
    ws_flat.title = "一覧"
    ws_review = wb.create_sheet("要確認")

    _write_header(ws_flat, _FLAT_HEADERS)
    _write_header(ws_review, _REVIEW_HEADERS)

    flat_row = 2
    review_row = 2

    for result in results:
        f = facilities.get(result.facility_id)
        ftype = f.facility_type.value if f else ""
        address = f.address if f else ""
        phone = f.phone or "" if f else ""
        url = f.url or "" if f else ""

        ftype_label = "病院" if ftype == FacilityType.hospital.value else "診療所"

        needs_review = result.confidence == "low" or not result.doctors

        if needs_review:
            ws_review.cell(review_row, 1, result.facility_id)
            ws_review.cell(review_row, 2, ftype_label)
            ws_review.cell(review_row, 3, result.facility_name)
            ws_review.cell(review_row, 4, address)
            ws_review.cell(review_row, 5, phone)
            ws_review.cell(review_row, 6, url)
            ws_review.cell(review_row, 7, result.confidence)
            ws_review.cell(review_row, 8, result.error or "")
            for col in range(1, 9):
                ws_review.cell(review_row, col).fill = _WARN_FILL
            review_row += 1

        if not result.doctors:
            ws_flat.cell(flat_row, 1, result.facility_id)
            ws_flat.cell(flat_row, 2, ftype_label)
            ws_flat.cell(flat_row, 3, result.facility_name)
            ws_flat.cell(flat_row, 4, address)
            ws_flat.cell(flat_row, 5, phone)
            ws_flat.cell(flat_row, 11, url)
            ws_flat.cell(flat_row, 12, result.confidence)
            flat_row += 1
            continue

        for doc in result.doctors:
            if doc.schedule:
                for sched in doc.schedule:
                    ws_flat.cell(flat_row, 1, result.facility_id)
                    ws_flat.cell(flat_row, 2, ftype_label)
                    ws_flat.cell(flat_row, 3, result.facility_name)
                    ws_flat.cell(flat_row, 4, address)
                    ws_flat.cell(flat_row, 5, phone)
                    ws_flat.cell(flat_row, 6, doc.department)
                    ws_flat.cell(flat_row, 7, doc.name)
                    ws_flat.cell(flat_row, 8, doc.title or "")
                    ws_flat.cell(flat_row, 9, sched.day)
                    ws_flat.cell(flat_row, 10, sched.session)
                    ws_flat.cell(flat_row, 11, url)
                    ws_flat.cell(flat_row, 12, result.confidence)
                    ws_flat.cell(flat_row, 13, doc.source_url or "")
                    flat_row += 1
            else:
                ws_flat.cell(flat_row, 1, result.facility_id)
                ws_flat.cell(flat_row, 2, ftype_label)
                ws_flat.cell(flat_row, 3, result.facility_name)
                ws_flat.cell(flat_row, 4, address)
                ws_flat.cell(flat_row, 5, phone)
                ws_flat.cell(flat_row, 6, doc.department)
                ws_flat.cell(flat_row, 7, doc.name)
                ws_flat.cell(flat_row, 8, doc.title or "")
                ws_flat.cell(flat_row, 11, url)
                ws_flat.cell(flat_row, 12, result.confidence)
                ws_flat.cell(flat_row, 13, doc.source_url or "")
                flat_row += 1

    _auto_width(ws_flat)
    _auto_width(ws_review)
    ws_flat.freeze_panes = "A2"
    ws_review.freeze_panes = "A2"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
