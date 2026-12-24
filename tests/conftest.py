from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from emergency_service.adapters import build_adapters
from emergency_service.api import create_app
from emergency_service.config import Settings
from emergency_service.security import sign_service_request


@pytest.fixture()
def emergency_app():
    settings = Settings(
        _env_file=None,
        database_url="sqlite+pysqlite://",
        auto_create_tables=True,
        service_id="umojee-node",
        service_secret="test-service-secret",
        service_auth_required=True,
        agent_callback_secret="test-agent-secret",
    )
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    adapters = build_adapters()
    app = create_app(settings=settings, engine=engine, adapters=adapters)
    yield {
        "app": app,
        "settings": settings,
        "engine": engine,
        "adapters": adapters,
        "client": TestClient(app),
        "session_factory": app.state.SessionLocal,
    }
    engine.dispose()


def signed_headers(settings: Settings, method: str, path: str, body: bytes) -> dict[str, str]:
    timestamp = str(int(time.time()))
    signature = sign_service_request(
        secret=settings.service_secret,
        service_id=settings.service_id,
        timestamp=timestamp,
        method=method,
        path=path,
        body=body,
    )
    return {
        "X-Service-Id": settings.service_id,
        "X-Timestamp": timestamp,
        "X-Signature": signature,
    }


def create_payload(*, contacts: int = 1) -> dict:
    return {
        "type": "sos",
        "user_id": "user-123",
        "user": {"name": "Test Traveler"},
        "contacts": [
            {
                "id": f"contact-{index}",
                "name": f"Contact {index}",
                "phone": f"+25190000000{index}",
                "relationship": "friend",
                "priority": index,
            }
            for index in range(1, contacts + 1)
        ],
        "medical": {
            "blood_type": "O+",
            "allergies": ["penicillin"],
            "medications": [],
            "conditions": [],
            "emergency_notes": "Patient is conscious",
        },
        "coordinates": {
            "latitude": 9.03,
            "longitude": 38.74,
            "accuracy_meters": 20,
        },
        "location_label": "Bole, Addis Ababa",
        "include_location": True,
        "notify_contacts": True,
        "notify_authorities": False,
        "voice_dispatch": True,
    }


def post_case(emergency_app, payload: dict, *, idempotency_key: str = "case-test-1"):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = signed_headers(
        emergency_app["settings"],
        "POST",
        "/api/v1/emergency/cases",
        body,
    )
    headers["Content-Type"] = "application/json"
    headers["Idempotency-Key"] = idempotency_key
    return emergency_app["client"].post(
        "/api/v1/emergency/cases",
        content=body,
        headers=headers,
    )
