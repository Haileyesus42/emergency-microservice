"""Channel adapters.

The MVP uses deterministic mocks. Real Twilio, Africa's Talking, and LiveKit/Telnyx
adapters can implement the same methods in a later phase.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol


class WhatsAppAdapter(Protocol):
    provider_name: str

    def send(self, *, case_id: str, to: str, message: str) -> dict[str, Any]: ...


class SMSAdapter(Protocol):
    provider_name: str

    def send(self, *, case_id: str, to: str, message: str) -> dict[str, Any]: ...


class VoiceAdapter(Protocol):
    provider_name: str

    def dispatch(
        self,
        *,
        case_id: str,
        attempt_id: str,
        to: str,
        message: str,
    ) -> dict[str, Any]: ...


class AuthorityAdapter(Protocol):
    provider_name: str

    def notify(self, *, case_id: str, message: str) -> dict[str, Any]: ...


@dataclass
class MockAdapters:
    whatsapp: WhatsAppAdapter
    sms: SMSAdapter
    voice: VoiceAdapter
    authority: AuthorityAdapter


class MockWhatsApp:
    provider_name = "mock-whatsapp"

    def send(self, *, case_id: str, to: str, message: str) -> dict[str, Any]:
        return {
            "status": "sent",
            "provider": self.provider_name,
            "provider_ref": f"mock-wa-{uuid.uuid4().hex[:12]}",
        }


class MockSMS:
    provider_name = "mock-sms"

    def send(self, *, case_id: str, to: str, message: str) -> dict[str, Any]:
        return {
            "status": "sent",
            "provider": self.provider_name,
            "provider_ref": f"mock-sms-{uuid.uuid4().hex[:12]}",
        }


class MockVoice:
    provider_name = "mock-voice"

    def dispatch(
        self,
        *,
        case_id: str,
        attempt_id: str,
        to: str,
        message: str,
    ) -> dict[str, Any]:
        return {
            "status": "dialing",
            "provider": self.provider_name,
            "provider_ref": f"mock-call-{uuid.uuid4().hex[:12]}",
        }


class MockAuthority:
    provider_name = "mock-authority"

    def notify(self, *, case_id: str, message: str) -> dict[str, Any]:
        return {
            "status": "sent",
            "provider": self.provider_name,
            "provider_ref": f"mock-authority-{uuid.uuid4().hex[:12]}",
        }


def build_adapters() -> MockAdapters:
    return MockAdapters(
        whatsapp=MockWhatsApp(),
        sms=MockSMS(),
        voice=MockVoice(),
        authority=MockAuthority(),
    )
