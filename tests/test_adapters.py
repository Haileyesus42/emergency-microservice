from __future__ import annotations

import json

import httpx
import pytest

from emergency_service.adapters import Adapters, TelnyxSMS, build_adapters
from emergency_service.config import Settings


def test_telnyx_sms_sends_message():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.telnyx.com/v2/messages"
        assert request.headers["authorization"] == "Bearer test-key"
        payload = json.loads(request.read())
        assert payload == {
            "from": "+251900000000",
            "to": "+251911111111",
            "text": "hello",
        }
        return httpx.Response(200, json={"data": {"id": "msg-123"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = TelnyxSMS(
        api_key="test-key",
        from_number="+251900000000",
        client=client,
    )
    result = adapter.send(case_id="emg_TEST-1", to="+251911111111", message="hello")
    assert result == {
        "status": "sent",
        "provider": "telnyx",
        "provider_ref": "msg-123",
    }


def test_telnyx_mode_requires_config():
    with pytest.raises(RuntimeError):
        build_adapters(Settings(_env_file=None, adapter_mode="telnyx"))


def test_mock_mode_uses_mock_adapters():
    adapters = build_adapters(Settings(_env_file=None, adapter_mode="mock"))
    assert isinstance(adapters, Adapters)
    assert adapters.sms.provider_name == "mock-sms"


def test_livekit_voice_requires_configuration():
    with pytest.raises(RuntimeError):
        build_adapters(Settings(_env_file=None, voice_adapter_mode="livekit"))
