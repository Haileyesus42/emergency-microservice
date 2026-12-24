from __future__ import annotations

import json

from sqlalchemy import select

from emergency_service.adapters import build_adapters
from emergency_service.models import EmergencyAttempt, EmergencyCase, EmergencySceneContext, OutboxAction
from emergency_service.security import attempt_token
from emergency_service.workflow import process_pending

from tests.conftest import create_payload, post_case, signed_headers


def post_media(emergency_app, case_id: str, payload: dict):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path = f"/api/v1/emergency/cases/{case_id}/media"
    headers = signed_headers(emergency_app["settings"], "POST", path, body)
    headers["Content-Type"] = "application/json"
    return emergency_app["client"].post(path, content=body, headers=headers)


def post_scene_context(emergency_app, case_id: str, payload: dict):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path = f"/api/v1/emergency/cases/{case_id}/scene-context"
    headers = signed_headers(emergency_app["settings"], "POST", path, body)
    headers["Content-Type"] = "application/json"
    return emergency_app["client"].post(path, content=body, headers=headers)



def test_health_is_public(emergency_app):
    response = emergency_app["client"].get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_case_requires_service_auth(emergency_app):
    payload = create_payload()
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    response = emergency_app["client"].post(
        "/api/v1/emergency/cases",
        content=body,
        headers={"Content-Type": "application/json", "Idempotency-Key": "no-auth"},
    )
    assert response.status_code == 401


def test_create_case_is_idempotent(emergency_app):
    payload = create_payload()
    first = post_case(emergency_app, payload, idempotency_key="idempotent-case")
    assert first.status_code == 202, first.text
    assert first.json()["duplicate"] is False

    second = post_case(emergency_app, payload, idempotency_key="idempotent-case")
    assert second.status_code == 202, second.text
    assert second.json()["duplicate"] is True
    assert second.json()["case_id"] == first.json()["case_id"]


def test_create_case_enqueues_outbox(emergency_app):
    response = post_case(emergency_app, create_payload())
    assert response.status_code == 202, response.text
    case_id = response.json()["case_id"]

    with emergency_app["session_factory"]() as session:
        case = session.get(EmergencyCase, case_id)
        assert case is not None
        actions = session.scalars(
            select(OutboxAction).where(OutboxAction.case_id == case_id)
        ).all()
        assert {action.action for action in actions} == {
            "notify_sms",
            "dispatch_voice",
        }


def test_worker_sends_digital_and_starts_voice(emergency_app):
    response = post_case(emergency_app, create_payload())
    case_id = response.json()["case_id"]

    with emergency_app["session_factory"]() as session:
        processed = process_pending(
            session,
            settings=emergency_app["settings"],
            adapters=build_adapters(),
            worker_id="test-worker",
        )
        assert processed == 2
        case = session.get(EmergencyCase, case_id)
        assert case is not None
        assert case.status == "in_progress"
        attempts = session.scalars(
            select(EmergencyAttempt).where(EmergencyAttempt.case_id == case_id)
        ).all()
        by_channel = {attempt.channel: attempt for attempt in attempts}
        assert set(by_channel) == {"sms", "voice"}
        assert by_channel["sms"].status == "sent"
        assert by_channel["voice"].status == "dialing"


def test_human_amd_result_finalizes_case(emergency_app):
    response = post_case(emergency_app, create_payload())
    case_id = response.json()["case_id"]

    with emergency_app["session_factory"]() as session:
        process_pending(
            session,
            settings=emergency_app["settings"],
            adapters=build_adapters(),
            worker_id="test-worker",
        )
        voice_attempt = session.scalar(
            select(EmergencyAttempt).where(
                EmergencyAttempt.case_id == case_id,
                EmergencyAttempt.channel == "voice",
            )
        )
        assert voice_attempt is not None
        attempt_id = voice_attempt.id

    token = attempt_token(
        attempt_id=attempt_id,
        secret=emergency_app["settings"].agent_callback_secret,
    )
    callback = emergency_app["client"].post(
        f"/api/v1/emergency/internal/attempts/{attempt_id}/amd",
        json={"category": "human", "reason": "human answered"},
        headers={"X-Attempt-Token": token},
    )
    assert callback.status_code == 200, callback.text
    assert callback.json()["status"] == "human_reached"

    with emergency_app["session_factory"]() as session:
        case = session.get(EmergencyCase, case_id)
        assert case is not None
        assert case.status == "human_reached"
        assert case.finalized_at is not None


def test_machine_amd_advances_to_next_contact(emergency_app):
    response = post_case(emergency_app, create_payload(contacts=2))
    case_id = response.json()["case_id"]

    with emergency_app["session_factory"]() as session:
        process_pending(
            session,
            settings=emergency_app["settings"],
            adapters=build_adapters(),
            worker_id="test-worker",
        )
        attempts = list(
            session.scalars(
                select(EmergencyAttempt).where(
                    EmergencyAttempt.case_id == case_id,
                    EmergencyAttempt.channel == "voice",
                )
            ).all()
        )
        assert len(attempts) == 1
        first_attempt_id = attempts[0].id

    token = attempt_token(
        attempt_id=first_attempt_id,
        secret=emergency_app["settings"].agent_callback_secret,
    )
    callback = emergency_app["client"].post(
        f"/api/v1/emergency/internal/attempts/{first_attempt_id}/amd",
        json={"category": "machine-vm", "reason": "voicemail"},
        headers={"X-Attempt-Token": token},
    )
    assert callback.status_code == 200, callback.text

    with emergency_app["session_factory"]() as session:
        process_pending(
            session,
            settings=emergency_app["settings"],
            adapters=build_adapters(),
            worker_id="test-worker",
        )
        voice_attempts = list(
            session.scalars(
                select(EmergencyAttempt)
                .where(
                    EmergencyAttempt.case_id == case_id,
                    EmergencyAttempt.channel == "voice",
                )
                .order_by(EmergencyAttempt.created_at.asc())
            ).all()
        )
        assert len(voice_attempts) == 2
        assert voice_attempts[1].status == "dialing"


def test_cancel_marks_case_and_pending_actions(emergency_app):
    response = post_case(emergency_app, create_payload())
    case_id = response.json()["case_id"]
    path = f"/api/v1/emergency/cases/{case_id}/cancel"
    body = b""
    headers = signed_headers(
        emergency_app["settings"],
        "POST",
        path,
        body,
    )

    cancel = emergency_app["client"].post(path, headers=headers)
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "cancelled"

    with emergency_app["session_factory"]() as session:
        case = session.get(EmergencyCase, case_id)
        assert case is not None
        assert case.status == "cancelled"


def test_voice_only_case_does_not_require_notify_contacts(emergency_app):
    payload = create_payload()
    payload["notify_contacts"] = False
    payload["voice_dispatch"] = True
    response = post_case(emergency_app, payload, idempotency_key="voice-only")
    assert response.status_code == 202, response.text
    case_id = response.json()["case_id"]

    with emergency_app["session_factory"]() as session:
        actions = session.scalars(
            select(OutboxAction).where(OutboxAction.case_id == case_id)
        ).all()
        assert {action.action for action in actions} == {"dispatch_voice"}
        process_pending(
            session,
            settings=emergency_app["settings"],
            adapters=build_adapters(),
            worker_id="test-worker",
        )
        attempts = session.scalars(
            select(EmergencyAttempt).where(EmergencyAttempt.case_id == case_id)
        ).all()
        assert {attempt.channel for attempt in attempts} == {"voice"}


def test_sms_skips_sip_only_contact(emergency_app):
    payload = create_payload()
    payload["contacts"][0]["phone"] = "sip:haileemergencyp1@sip.linphone.org"
    payload["voice_dispatch"] = False
    response = post_case(emergency_app, payload, idempotency_key="sip-sms-skip")
    assert response.status_code == 202, response.text
    case_id = response.json()["case_id"]

    with emergency_app["session_factory"]() as session:
        process_pending(
            session,
            settings=emergency_app["settings"],
            adapters=build_adapters(),
            worker_id="test-worker",
        )
        attempts = session.scalars(
            select(EmergencyAttempt).where(EmergencyAttempt.case_id == case_id)
        ).all()
        assert attempts == []

def test_media_and_scene_context_are_attached_to_case(emergency_app):
    response = post_case(emergency_app, create_payload())
    assert response.status_code == 202, response.text
    case_id = response.json()["case_id"]

    media_response = post_media(
        emergency_app,
        case_id,
        {
            "media_id": "media-test-1",
            "capture_id": "cap-test-1",
            "object_key": f"emergency/{case_id}/cap-test-1/frame-001.jpg",
            "kind": "frame",
            "content_type": "image/jpeg",
            "size_bytes": 84231,
            "captured_at": "2026-12-24T18:00:00Z",
            "width": 640,
            "height": 480,
        },
    )
    assert media_response.status_code == 200, media_response.text
    assert media_response.json()["case_id"] == case_id

    scene_response = post_scene_context(
        emergency_app,
        case_id,
        {
            "capture_id": "cap-test-1",
            "status": "completed",
            "provider": "groq",
            "model": "qwen/qwen3.8-27b",
            "summary": "A person is on the ground near a road.",
            "hazards": ["person_down"],
            "people_count": 1,
            "environment": "outdoor_road",
            "confidence": 0.72,
            "needs_human_review": True,
            "frame_media_ids": ["media-test-1"],
            "analyzed_at": "2026-12-24T18:00:06Z",
        },
    )
    assert scene_response.status_code == 200, scene_response.text
    assert scene_response.json()["case_id"] == case_id
    assert scene_response.json()["summary"] == "A person is on the ground near a road."

    status_path = f"/api/v1/emergency/cases/{case_id}"
    status_response = emergency_app["client"].get(
        status_path,
        headers=signed_headers(emergency_app["settings"], "GET", status_path, b""),
    )
    assert status_response.status_code == 200, status_response.text
    data = status_response.json()
    assert data["status"] == "accepted"
    assert data["media"][0]["media_id"] == "media-test-1"
    assert data["scene_context"]["capture_id"] == "cap-test-1"
    assert data["scene_context"]["frame_media_ids"] == ["media-test-1"]


def test_media_and_scene_context_require_service_auth(emergency_app):
    response = post_case(emergency_app, create_payload())
    case_id = response.json()["case_id"]

    media = emergency_app["client"].post(
        f"/api/v1/emergency/cases/{case_id}/media",
        json={},
    )
    scene = emergency_app["client"].post(
        f"/api/v1/emergency/cases/{case_id}/scene-context",
        json={},
    )
    assert media.status_code == 401
    assert scene.status_code == 401


def test_scene_context_is_idempotent_and_validates_media(emergency_app):
    response = post_case(emergency_app, create_payload())
    case_id = response.json()["case_id"]
    payload = {
        "capture_id": "cap-test-2",
        "status": "completed",
        "provider": "groq",
        "model": "qwen/qwen3.8-27b",
        "summary": "Smoke is visible.",
        "hazards": ["smoke"],
        "people_count": 0,
        "needs_human_review": False,
        "frame_media_ids": [],
    }

    first = post_scene_context(emergency_app, case_id, payload)
    second = post_scene_context(emergency_app, case_id, payload)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["scene_context_id"] == second.json()["scene_context_id"]

    with emergency_app["session_factory"]() as session:
        contexts = session.scalars(
            select(EmergencySceneContext).where(
                EmergencySceneContext.case_id == case_id
            )
        ).all()
        assert len(contexts) == 1

    bad = post_scene_context(
        emergency_app,
        case_id,
        {**payload, "capture_id": "cap-test-3", "frame_media_ids": ["missing-media"]},
    )
    assert bad.status_code == 400
