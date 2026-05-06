from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class FacilityType(str, Enum):
    hospital = "hospital"
    clinic = "clinic"


class Facility(BaseModel):
    id: str
    facility_type: FacilityType
    name: str
    address: str
    prefecture: str = "長崎県"
    phone: Optional[str] = None
    departments: list[str] = Field(default_factory=list)
    url: Optional[str] = None
    url_confidence: Optional[str] = None


class Schedule(BaseModel):
    day: str
    session: str


class Doctor(BaseModel):
    department: str
    name: str
    title: Optional[str] = None
    schedule: list[Schedule] = Field(default_factory=list)
    source_url: Optional[str] = None


class ExtractionResult(BaseModel):
    facility_id: str
    facility_name: str
    doctors: list[Doctor] = Field(default_factory=list)
    confidence: str = "low"
    error: Optional[str] = None
    source_url: Optional[str] = None
