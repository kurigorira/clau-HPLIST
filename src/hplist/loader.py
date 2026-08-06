"""県公開 XLS/XLSX から施設マスタを読み込む。"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import pandas as pd

from .models import Facility, FacilityType


# 診療科名を含む可能性がある列名パターン
_DEPT_COLS = re.compile(
    r"(診療科|標榜科|科目|診療内容|標榜診療)", re.IGNORECASE
)
_NAME_COLS = re.compile(r"(施設名|病院名|医院名|診療所名|名称)", re.IGNORECASE)
_ADDR_COLS = re.compile(r"(住所|所在地|address)", re.IGNORECASE)
_TEL_COLS = re.compile(r"(電話|TEL|tel)", re.IGNORECASE)


def _normalize(s: object) -> str:
    if not isinstance(s, str):
        s = "" if pd.isna(s) else str(s)
    return unicodedata.normalize("NFKC", s).strip()


def _find_col(df: pd.DataFrame, pattern: re.Pattern) -> str | None:
    for col in df.columns:
        if pattern.search(str(col)):
            return col
    return None


def _parse_departments(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[、,，\s/・]+", raw)
    return [p.strip() for p in parts if p.strip()]


def _detect_engine(path: Path) -> str:
    """拡張子ではなく先頭バイトで形式を判定する。

    自治体の配布ファイルは拡張子が中身と一致しないことがある
    (.xls という名前の実体が xlsx、など) ため、マジックバイトを優先する。
    """
    with open(path, "rb") as fh:
        head = fh.read(8)

    if head.startswith(b"PK\x03\x04"):          # ZIP → xlsx
        return "openpyxl"
    if head.startswith(b"\xd0\xcf\x11\xe0"):    # OLE2 → 旧 xls (BIFF)
        return "xlrd"

    # 判別できない場合は拡張子にフォールバック
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return "openpyxl"
    if suffix == ".xls":
        return "xlrd"
    raise ValueError(f"Unsupported file type: {path.name}")


def _read_raw(path: Path) -> pd.DataFrame:
    return pd.read_excel(path, engine=_detect_engine(path), header=None, dtype=str)


def _detect_header_row(df: pd.DataFrame) -> int:
    """最初に「施設名」「病院名」「名称」のいずれかが登場する行をヘッダーとみなす。"""
    for i, row in df.iterrows():
        for cell in row:
            if isinstance(cell, str) and _NAME_COLS.search(cell):
                return int(i)
    return 0


def load_file(path: Path, facility_type: FacilityType) -> list[Facility]:
    raw = _read_raw(path)
    header_row = _detect_header_row(raw)
    df = pd.read_excel(
        path,
        engine=_detect_engine(path),
        header=header_row,
        dtype=str,
    )
    df.columns = [_normalize(c) for c in df.columns]

    name_col = _find_col(df, _NAME_COLS)
    addr_col = _find_col(df, _ADDR_COLS)
    tel_col = _find_col(df, _TEL_COLS)
    dept_col = _find_col(df, _DEPT_COLS)

    if name_col is None:
        raise ValueError(f"施設名列が見つかりません: {path}")

    facilities: list[Facility] = []
    for idx, row in df.iterrows():
        name = _normalize(row.get(name_col, ""))
        if not name:
            continue
        address = _normalize(row.get(addr_col, "")) if addr_col else ""
        phone = _normalize(row.get(tel_col, "")) if tel_col else None
        dept_raw = _normalize(row.get(dept_col, "")) if dept_col else ""
        departments = _parse_departments(dept_raw)

        facility_id = f"{facility_type.value}_{idx:05d}"
        facilities.append(
            Facility(
                id=facility_id,
                facility_type=facility_type,
                name=name,
                address=address,
                phone=phone or None,
                departments=departments,
            )
        )

    return facilities


def load_directory(data_dir: Path) -> list[Facility]:
    """data/ 以下の XLS/XLSX を全て読み込む。ファイル名で病院/診療所を判別。"""
    facilities: list[Facility] = []
    for path in sorted(data_dir.glob("**/*")):
        if path.suffix.lower() not in (".xls", ".xlsx"):
            continue
        name_lower = path.stem.lower()
        if any(kw in name_lower for kw in ("病院", "byouin", "hospital")):
            ftype = FacilityType.hospital
        else:
            ftype = FacilityType.clinic
        facilities.extend(load_file(path, ftype))

    return facilities
