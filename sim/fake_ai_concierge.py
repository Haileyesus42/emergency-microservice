"""Minimal fake AI Concierge for local SOS simulation.

Implements the two endpoints Node's emergency trigger expects:
  POST /api/v1/emergency/context
  POST /api/v1/emergency/webhook

It does not call Twilio, WhatsApp, or any LLM. It exists only to exercise the
public-edge -> emergency-service path without the real AI service.
"""

from __future__ import annotations

import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Fake AI Concierge", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

TEST_PHONE = os.getenv("TEST_PHONE", "sip:haileemergencyp1@sip.linphone.org")
TEST_NAME = os.getenv("TEST_NAME", "Simulated Traveler")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "fake-ai-concierge"}


@app.post("/api/v1/emergency/context")
async def emergency_context(request: Request) -> dict:
    body = await request.json()
    return {
        "user": {
            "id": str(body.get("user_id", "sim-user")),
            "name": TEST_NAME,
            "phone": TEST_PHONE,
        },
        "contacts": [
            {
                "id": "sim-contact-1",
                "name": "Linphone Test Contact",
                "phone": TEST_PHONE,
                "relationship": "self",
                "priority": 1,
            }
        ],
        "medical": {
            "blood_type": "O+",
            "allergies": [],
            "medications": [],
            "conditions": [],
            "emergency_notes": "Simulated SOS test. No real medical data.",
        },
        "location": {
            "label": "Bole, Addis Ababa",
            "coordinates": {
                "latitude": 9.03,
                "longitude": 38.74,
                "accuracy_meters": 20,
            },
        },
        "trip": None,
        "journey": None,
    }


@app.post("/api/v1/emergency/webhook")
async def emergency_webhook(request: Request) -> dict:
    body = await request.json()
    # The fake only acknowledges; it participates in no real notification.
    return {
        "status": "sent",
        "provider": "fake-ai-concierge",
        "channel": "whatsapp-simulated",
        "voice_dispatch": bool(body.get("voice_dispatch", False)),
        "contacts": len(body.get("contacts") or []),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("FAKE_AI_PORT", "8090")))
