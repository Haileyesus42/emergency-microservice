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


class MediaReferenceIn(BaseModel):
    media_id: str = Field(min_length=1, max_length=64)
    capture_id: str = Field(min_length=1, max_length=64)
    object_key: str = Field(min_length=1, max_length=1024)
    kind: str = Field(default="frame", max_length=32)
    content_type: str = Field(min_length=1, max_length=128)
    size_bytes: int = Field(ge=0)
    captured_at: datetime
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)


class MediaReferenceView(MediaReferenceIn):
    case_id: str
    created_at: datetime


class SceneContextIn(BaseModel):
    capture_id: str = Field(min_length=1, max_length=64)
    status: str = Field(default="completed", max_length=32)
    provider: str = Field(default="unknown", max_length=64)
    model: str | None = Field(default=None, max_length=128)
    summary: str = Field(default="", max_length=5000)
    hazards: list[str] = Field(default_factory=list)
    people_count: int | None = Field(default=None, ge=0)
    environment: str | None = Field(default=None, max_length=128)
    confidence: float | None = Field(default=None, ge=0, le=1)
    needs_human_review: bool = True
    frame_media_ids: list[str] = Field(default_factory=list)
    analyzed_at: datetime | None = None


class SceneContextView(SceneContextIn):
    scene_context_id: str
    case_id: str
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
    media: list[MediaReferenceView] = Field(default_factory=list)
    scene_context: SceneContextView | None = None


class CancelResponse(BaseModel):
    case_id: str
    status: str


class AmdResult(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    reason: str | None = None
    transcript: str | None = None
