"""Channel adapters.

The MVP defaults to deterministic mocks. The Telnyx SMS adapter is available
when ADAPTER_MODE=telnyx. Real voice dispatch via LiveKit SIP/Telnyx is a
separate future integration; the voice adapter remains a mock for now.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .config import Settings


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
class Adapters:
    sms: SMSAdapter
    voice: VoiceAdapter
    authority: AuthorityAdapter


class MockSMS:
    provider_name = "mock-sms"

    def send(self, *, case_id: str, to: str, message: str) -> dict[str, Any]:
        return {
            "status": "sent",
            "provider": self.provider_name,
            "provider_ref": f"mock-sms-{uuid.uuid4().hex[:12]}",
        }


class TelnyxSMS:
    provider_name = "telnyx"

    def __init__(
        self,
        *,
        api_key: str,
        from_number: str,
        endpoint: str = "https://api.telnyx.com/v2/messages",
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise RuntimeError("TELNYX_API_KEY is required for ADAPTER_MODE=telnyx")
        if not from_number:
            raise RuntimeError("TELNYX_FROM_NUMBER is required for ADAPTER_MODE=telnyx")
        self._api_key = api_key
        self._from_number = from_number
        self._endpoint = endpoint
        self._client = client or httpx.Client(timeout=15.0)

    def send(self, *, case_id: str, to: str, message: str) -> dict[str, Any]:
        response = self._client.post(
            self._endpoint,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            json={"from": self._from_number, "to": to, "text": message},
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"Telnyx SMS failed: HTTP {response.status_code}: {response.text[:300]}"
            )
        data = response.json() if response.content else {}
        message_id = None
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            message_id = data["data"].get("id")
        return {
            "status": "sent",
            "provider": self.provider_name,
            "provider_ref": str(message_id) if message_id else None,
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


def build_adapters(settings: Settings | None = None) -> Adapters:
    mode = (settings.adapter_mode if settings else "mock").strip().lower()
    if mode == "mock":
        sms: SMSAdapter = MockSMS()
    elif mode == "telnyx":
        if settings is None:
            raise RuntimeError("Settings are required for ADAPTER_MODE=telnyx")
        sms = TelnyxSMS(
            api_key=settings.telnyx_api_key,
            from_number=settings.telnyx_from_number,
        )
    else:
        raise RuntimeError(f"Unknown ADAPTER_MODE={mode!r}")

    return Adapters(
        sms=sms,
        voice=MockVoice(),
        authority=MockAuthority(),
    )
