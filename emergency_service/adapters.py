"""Channel adapters.

The MVP defaults to deterministic mocks. The Telnyx SMS adapter is available
when ADAPTER_MODE=telnyx. Real voice dispatch via LiveKit SIP/Telnyx is a
separate future integration; the voice adapter remains a mock for now.
"""

from __future__ import annotations

import asyncio
import json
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
        metadata: dict[str, Any] | None = None,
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
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "status": "dialing",
            "provider": self.provider_name,
            "provider_ref": f"mock-call-{uuid.uuid4().hex[:12]}",
        }


def resolve_sip_destination(
    to: str,
    *,
    default_trunk_id: str,
    linphone_trunk_id: str,
    linphone_sip_domain: str,
    from_number: str | None,
) -> tuple[str, str, str | None]:
    """Resolve a PSTN number or free-Linphone SIP URI to a trunk and SIP user.

    LiveKit's sip_call_to field accepts a phone number or SIP user, not a full
    SIP URI. For a configured free-Linphone domain, strip the URI to the SIP
    user and use the dedicated outbound trunk. Other SIP domains are rejected.
    """
    if not to.lower().startswith("sip:"):
        return default_trunk_id, to, from_number
    target = to[4:]
    if "@" not in target:
        raise RuntimeError("SIP contact must include a domain, e.g. sip:user@sip.linphone.org")
    user, domain = target.split("@", 1)
    if domain.lower() != linphone_sip_domain.lower():
        raise RuntimeError(
            f"SIP contact domain {domain!r} does not match the configured "
            f"free-SIP route {linphone_sip_domain!r}"
        )
    if not linphone_trunk_id:
        raise RuntimeError(
            "LIVEKIT_LINPHONE_OUTBOUND_TRUNK_ID is required for free-Linphone SIP contacts"
        )
    return linphone_trunk_id, user, None


class LiveKitVoice:
    """Dispatch an emergency agent and place an outbound SIP call via Telnyx.

    Requires LIVEKIT_* and LIVEKIT_OUTBOUND_TRUNK_ID. The actual
    umojee-emergency-agent worker runs separately (emergency_service.agent).
    """

    provider_name = "livekit"

    def __init__(
        self,
        *,
        url: str,
        api_key: str,
        api_secret: str,
        outbound_trunk_id: str,
        agent_name: str,
        from_number: str = "",
        linphone_trunk_id: str = "",
        linphone_sip_domain: str = "sip.linphone.org",
        ringing_timeout_seconds: int = 30,
        max_call_duration_seconds: int = 600,
    ) -> None:
        if not all((url, api_key, api_secret, outbound_trunk_id, agent_name)):
            raise RuntimeError(
                "LiveKit voice requires LIVEKIT_URL, LIVEKIT_API_KEY, "
                "LIVEKIT_API_SECRET, LIVEKIT_OUTBOUND_TRUNK_ID, and EMERGENCY_AGENT_NAME"
            )
        try:
            from livekit import api as livekit_api
        except ImportError as exc:
            raise RuntimeError("livekit-api is required for VOICE_ADAPTER_MODE=livekit") from exc
        self._api = livekit_api
        self._url = url
        self._api_key = api_key
        self._api_secret = api_secret
        self._outbound_trunk_id = outbound_trunk_id
        self._linphone_trunk_id = linphone_trunk_id
        self._linphone_sip_domain = linphone_sip_domain
        self._agent_name = agent_name
        self._from_number = from_number
        self._ringing_timeout_seconds = ringing_timeout_seconds
        self._max_call_duration_seconds = max_call_duration_seconds

    def dispatch(
        self,
        *,
        case_id: str,
        attempt_id: str,
        to: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        room = f"emergency-{case_id}-{attempt_id[-8:]}"
        sip_trunk_id, sip_call_to, sip_number = resolve_sip_destination(
            to,
            default_trunk_id=self._outbound_trunk_id,
            linphone_trunk_id=self._linphone_trunk_id,
            linphone_sip_domain=self._linphone_sip_domain,
            from_number=self._from_number,
        )
        payload = dict(metadata or {})
        payload.setdefault("eventId", case_id)
        payload.setdefault("attemptId", attempt_id)

        async def _run() -> Any:
            client = self._api.LiveKitAPI(self._url, self._api_key, self._api_secret)
            try:
                await client.agent_dispatch.create_dispatch(
                    self._api.CreateAgentDispatchRequest(
                        agent_name=self._agent_name,
                        room=room,
                        metadata=json.dumps(payload),
                    )
                )
                request = self._api.CreateSIPParticipantRequest(
                    room_name=room,
                    sip_trunk_id=sip_trunk_id,
                    sip_call_to=sip_call_to,
                    participant_identity=f"contact-{attempt_id[-8:]}",
                    participant_name="Emergency contact",
                    wait_until_answered=True,
                )
                request.ringing_timeout.FromSeconds(self._ringing_timeout_seconds)
                request.max_call_duration.FromSeconds(self._max_call_duration_seconds)
                if sip_number:
                    request.sip_number = sip_number
                return await client.sip.create_sip_participant(request)
            except Exception:
                try:
                    await client.room.delete_room(self._api.DeleteRoomRequest(room=room))
                except Exception:
                    pass
                raise
            finally:
                await client.aclose()

        try:
            participant = asyncio.run(_run())
        except Exception as exc:
            return {
                "status": "failed",
                "provider": self.provider_name,
                "room_name": room,
                "error": str(exc)[:1000],
            }
        return {
            "status": "dialing",
            "provider": self.provider_name,
            "room_name": room,
            "provider_ref": getattr(participant, "sip_call_id", None),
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

    voice_mode = (settings.voice_adapter_mode if settings else "mock").strip().lower()
    if voice_mode == "mock":
        voice: VoiceAdapter = MockVoice()
    elif voice_mode == "livekit":
        if settings is None:
            raise RuntimeError("Settings are required for VOICE_ADAPTER_MODE=livekit")
        voice = LiveKitVoice(
            url=settings.livekit_url,
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
            outbound_trunk_id=settings.livekit_outbound_trunk_id,
            linphone_trunk_id=settings.livekit_linphone_outbound_trunk_id,
            linphone_sip_domain=settings.livekit_linphone_sip_domain,
            agent_name=settings.emergency_agent_name,
            from_number=settings.telnyx_from_number,
            ringing_timeout_seconds=settings.ringing_timeout_seconds,
            max_call_duration_seconds=settings.max_call_duration_seconds,
        )
    else:
        raise RuntimeError(f"Unknown VOICE_ADAPTER_MODE={voice_mode!r}")

    return Adapters(
        sms=sms,
        voice=voice,
        authority=MockAuthority(),
    )
