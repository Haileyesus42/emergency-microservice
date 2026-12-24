from __future__ import annotations

import pytest

from emergency_service.adapters import resolve_sip_destination


def _resolve(to: str, *, linphone_trunk: str = "ST_LINPHONE") -> tuple[str, str, str | None]:
    return resolve_sip_destination(
        to,
        default_trunk_id="ST_TELNYX",
        linphone_trunk_id=linphone_trunk,
        linphone_sip_domain="sip.linphone.org",
        from_number="+12025550100",
    )


def test_pstn_uses_default_trunk():
    assert _resolve("+12025550102") == ("ST_TELNYX", "+12025550102", "+12025550100")


def test_free_linphone_sip_uri_uses_dedicated_trunk():
    assert _resolve("sip:haileemergencyp1@sip.linphone.org") == (
        "ST_LINPHONE",
        "haileemergencyp1",
        None,
    )


def test_unknown_sip_domain_is_rejected():
    with pytest.raises(RuntimeError):
        _resolve("sip:someone@example.com")


def test_missing_linphone_trunk_is_rejected():
    with pytest.raises(RuntimeError):
        _resolve("sip:haileemergencyp1@sip.linphone.org", linphone_trunk="")
