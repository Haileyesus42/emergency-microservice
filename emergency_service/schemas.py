"""API request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class Coordinates(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_meters: float | None = Field(default=None, ge=0)


class EmergencyContactIn(BaseModel):
    id: str | None = None
    name: str
    phone: str | None = None
    relationship: str | None = None
    priority: int | None = None


class MedicalSnapshot(BaseModel):
    blood_type: str | None = None
    allergies: list[str] = Field(default_factory=list)
    medications: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    emergency_notes: str | None = None


class CaseCreate(BaseModel):
    type: str = Field(default="sos", min_length=1, max_length=32)
    user_id: str = Field(min_length=1, max_length=128)
    user: dict[str, Any] = Field(default_factory=dict)
    contacts: list[EmergencyContactIn] = Field(default_factory=list)
    medical: MedicalSnapshot | None = None

    coordinates: Coordinates | None = None
    location_label: str | None = Field(default=None, max_length=500)

    notify_contacts: bool = True
    notify_authorities: bool = False
    include_location: bool = True
    voice_dispatch: bool = True


class CaseAccepted(BaseModel):
    case_id: str
    status: str
    status_url: str
    duplicate: bool = False


class AttemptView(BaseModel):
    id: str
    contact_id: int | None
    channel: str
    provider: str
    provider_ref: str | None
    status: str
    amd_category: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime


class CaseStatusView(BaseModel):
    case_id: str
    user_id: str
    type: str
    status: str
    created_at: datetime
    updated_at: datetime
    finalized_at: datetime | None
    contact_count: int
    attempts: list[AttemptView]


class CancelResponse(BaseModel):
    case_id: str
    status: str


class AmdResult(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    reason: str | None = None
    transcript: str | None = None
