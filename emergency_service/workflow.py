"""Case creation, durable outbox actions, and state transitions."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import outbox
from .adapters import Adapters
from .config import Settings
from .models import (
    EmergencyAttempt,
    EmergencyCase,
    EmergencyContact,
    EmergencyEvent,
    EmergencyMedia,
    EmergencySceneContext,
)
from .schemas import (
    AttemptView,
    CaseCreate,
    CaseStatusView,
    MediaReferenceIn,
    MediaReferenceView,
    SceneContextIn,
    SceneContextView,
)
from .utils import new_id, utcnow

FINAL_CASE_STATUSES = {
    "human_reached",
    "no_human_reached",
    "notified",
    "cancelled",
}
CASE_STATUS_ACCEPTED = "accepted"
CASE_STATUS_IN_PROGRESS = "in_progress"


def add_event(
    session: Session,
    *,
    case_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> EmergencyEvent:
    event = EmergencyEvent(
        case_id=case_id,
        event_type=event_type,
        payload_json=json.dumps(payload or {}, default=str),
    )
    session.add(event)
    return event


def _contact_name(case: EmergencyCase) -> str:
    user = json.loads(case.user_json or "{}")
    return str(user.get("name") or user.get("fullName") or "an Umojee traveler")


def _location_text(case: EmergencyCase, *, include_location: bool) -> str:
    location = json.loads(case.location_json or "{}")
    if not include_location:
        return "Location withheld by traveler"
    label = location.get("label")
    coordinates = location.get("coordinates")
    if label and coordinates:
        return f"{label} ({coordinates['latitude']:.6f}, {coordinates['longitude']:.6f})"
    if label:
        return str(label)
    if coordinates:
        return f"{coordinates['latitude']:.6f}, {coordinates['longitude']:.6f}"
    return "Location unavailable"


def build_alert_message(case: EmergencyCase) -> str:
    flags = json.loads(case.flags_json or "{}")
    message = (
        f"EMERGENCY ALERT from Umojee. {_contact_name(case)} triggered "
        f"{case.type.upper()}. Location: "
        f"{_location_text(case, include_location=bool(flags.get('include_location', True)))}. "
        f"Case ID: {case.id}. Please contact the traveler or local emergency services."
    )
    return message


def create_case(
    session: Session,
    *,
    payload: CaseCreate,
    idempotency_key: str,
    settings: Settings,
) -> tuple[EmergencyCase, bool]:
    existing = session.scalar(
        select(EmergencyCase).where(EmergencyCase.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing, True

    case = EmergencyCase(
        id=new_id("emg"),
        user_id=payload.user_id,
        type=payload.type,
        status=CASE_STATUS_ACCEPTED,
        idempotency_key=idempotency_key,
        user_json=json.dumps(payload.user, default=str),
        location_json=json.dumps(
            {
                "label": payload.location_label,
                "coordinates": payload.coordinates.model_dump()
                if payload.coordinates
                else None,
            },
            default=str,
        ),
        medical_json=json.dumps(
            payload.medical.model_dump() if payload.medical else {},
            default=str,
        ),
        flags_json=json.dumps(
            {
                "notify_contacts": payload.notify_contacts,
                "notify_authorities": payload.notify_authorities,
                "include_location": payload.include_location,
                "voice_dispatch": payload.voice_dispatch,
            },
            default=str,
        ),
    )
    session.add(case)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        existing = session.scalar(
            select(EmergencyCase).where(EmergencyCase.idempotency_key == idempotency_key)
        )
        if existing is None:
            raise
        return existing, True

    contacts = payload.contacts[: max(0, settings.max_contacts)]
    for index, contact in enumerate(contacts):
        session.add(
            EmergencyContact(
                case_id=case.id,
                external_id=contact.id,
                name=contact.name,
                phone=contact.phone,
                relationship=contact.relationship,
                priority=contact.priority,
                position=index,
            )
        )
    session.flush()

    if payload.notify_contacts:
        outbox.enqueue(session, case_id=case.id, action="notify_sms")
    if payload.voice_dispatch and any(contact.phone for contact in contacts):
        outbox.enqueue(session, case_id=case.id, action="dispatch_voice")
    if payload.notify_authorities:
        outbox.enqueue(session, case_id=case.id, action="notify_authorities")

    add_event(session, case_id=case.id, event_type="case.created")
    session.commit()
    return case, False


def record_media_reference(
    session: Session,
    *,
    case_id: str,
    payload: MediaReferenceIn,
) -> EmergencyMedia:
    case = session.get(EmergencyCase, case_id)
    if case is None:
        raise LookupError("Emergency case not found")
    existing = session.get(EmergencyMedia, payload.media_id)
    if existing is not None:
        if existing.case_id != case_id:
            raise ValueError("media_id already belongs to another case")
        return existing

    media = EmergencyMedia(
        id=payload.media_id,
        case_id=case_id,
        capture_id=payload.capture_id,
        object_key=payload.object_key,
        kind=payload.kind,
        content_type=payload.content_type,
        size_bytes=payload.size_bytes,
        captured_at=payload.captured_at,
        width=payload.width,
        height=payload.height,
    )
    session.add(media)
    add_event(
        session,
        case_id=case_id,
        event_type="media.recorded",
        payload={
            "media_id": media.id,
            "capture_id": media.capture_id,
            "object_key": media.object_key,
            "kind": media.kind,
        },
    )
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = session.get(EmergencyMedia, payload.media_id)
        if existing is None:
            raise
    return media


def record_scene_context(
    session: Session,
    *,
    case_id: str,
    payload: SceneContextIn,
) -> EmergencySceneContext:
    case = session.get(EmergencyCase, case_id)
    if case is None:
        raise LookupError("Emergency case not found")

    existing = session.scalar(
        select(EmergencySceneContext).where(
            EmergencySceneContext.case_id == case_id,
            EmergencySceneContext.capture_id == payload.capture_id,
        )
    )
    if existing is not None:
        return existing

    media_ids = list(dict.fromkeys(payload.frame_media_ids))
    if media_ids:
        found = set(
            session.scalars(
                select(EmergencyMedia.id).where(
                    EmergencyMedia.case_id == case_id,
                    EmergencyMedia.id.in_(media_ids),
                )
            ).all()
        )
        missing = sorted(set(media_ids) - found)
        if missing:
            raise ValueError(f"Unknown media reference(s) for this case: {', '.join(missing)}")

    context = EmergencySceneContext(
        id=new_id("scene"),
        case_id=case_id,
        capture_id=payload.capture_id,
        status=payload.status,
        provider=payload.provider,
        model=payload.model,
        summary=payload.summary,
        hazards_json=json.dumps(payload.hazards, default=str),
        people_count=payload.people_count,
        environment=payload.environment,
        confidence=payload.confidence,
        needs_human_review=payload.needs_human_review,
        frame_media_ids_json=json.dumps(media_ids, default=str),
        analyzed_at=payload.analyzed_at,
    )
    session.add(context)
    add_event(
        session,
        case_id=case_id,
        event_type="scene_context.recorded",
        payload={
            "scene_context_id": context.id,
            "capture_id": context.capture_id,
            "status": context.status,
            "provider": context.provider,
            "model": context.model,
            "confidence": context.confidence,
        },
    )
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = session.scalar(
            select(EmergencySceneContext).where(
                EmergencySceneContext.case_id == case_id,
                EmergencySceneContext.capture_id == payload.capture_id,
            )
        )
        if existing is None:
            raise
        return existing
    return context


def build_media_view(media: EmergencyMedia) -> MediaReferenceView:
    return MediaReferenceView(
        media_id=media.id,
        case_id=media.case_id,
        capture_id=media.capture_id,
        object_key=media.object_key,
        kind=media.kind,
        content_type=media.content_type,
        size_bytes=media.size_bytes,
        captured_at=media.captured_at,
        width=media.width,
        height=media.height,
        created_at=media.created_at,
    )


def build_scene_context_view(context: EmergencySceneContext) -> SceneContextView:
    return SceneContextView(
        scene_context_id=context.id,
        case_id=context.case_id,
        capture_id=context.capture_id,
        status=context.status,
        provider=context.provider,
        model=context.model,
        summary=context.summary,
        hazards=json.loads(context.hazards_json or "[]"),
        people_count=context.people_count,
        environment=context.environment,
        confidence=context.confidence,
        needs_human_review=context.needs_human_review,
        frame_media_ids=json.loads(context.frame_media_ids_json or "[]"),
        analyzed_at=context.analyzed_at,
        created_at=context.created_at,
        updated_at=context.updated_at,
    )


def build_case_status(session: Session, case: EmergencyCase) -> CaseStatusView:
    attempts = list(
        session.scalars(
            select(EmergencyAttempt)
            .where(EmergencyAttempt.case_id == case.id)
            .order_by(EmergencyAttempt.created_at.asc(), EmergencyAttempt.id.asc())
        ).all()
    )
    contact_count = int(
        session.scalar(
            select(func.count()).select_from(EmergencyContact).where(
                EmergencyContact.case_id == case.id
            )
        )
        or 0
    )
    media = list(
        session.scalars(
            select(EmergencyMedia)
            .where(EmergencyMedia.case_id == case.id)
            .order_by(EmergencyMedia.captured_at.asc(), EmergencyMedia.created_at.asc())
        ).all()
    )
    scene_context = session.scalar(
        select(EmergencySceneContext)
        .where(EmergencySceneContext.case_id == case.id)
        .order_by(EmergencySceneContext.created_at.desc(), EmergencySceneContext.id.desc())
        .limit(1)
    )
    return CaseStatusView(
        case_id=case.id,
        user_id=case.user_id,
        type=case.type,
        status=case.status,
        created_at=case.created_at,
        updated_at=case.updated_at,
        finalized_at=case.finalized_at,
        contact_count=contact_count,
        attempts=[
            AttemptView(
                id=attempt.id,
                contact_id=attempt.contact_id,
                channel=attempt.channel,
                provider=attempt.provider,
                provider_ref=attempt.provider_ref,
                status=attempt.status,
                amd_category=attempt.amd_category,
                error=attempt.error,
                created_at=attempt.created_at,
                updated_at=attempt.updated_at,
            )
            for attempt in attempts
        ],
        media=[build_media_view(item) for item in media],
        scene_context=build_scene_context_view(scene_context) if scene_context else None,
    )


def cancel_case(session: Session, case_id: str) -> EmergencyCase | None:
    case = session.get(EmergencyCase, case_id)
    if case is None:
        return None
    if case.status not in FINAL_CASE_STATUSES:
        case.status = "cancelled"
        case.finalized_at = utcnow()
        add_event(session, case_id=case.id, event_type="case.cancelled")
        for row in session.scalars(
            select(outbox.OutboxAction).where(
                outbox.OutboxAction.case_id == case.id,
                outbox.OutboxAction.state.in_(outbox.ACTIVE_STATES),
            )
        ).all():
            outbox.mark_cancelled(session, row)
        session.commit()
    return case


def _contacts_in_order(session: Session, case_id: str) -> list[EmergencyContact]:
    rows = list(
        session.scalars(
            select(EmergencyContact)
            .where(EmergencyContact.case_id == case_id)
            .order_by(
                func.coalesce(EmergencyContact.priority, 999999).asc(),
                EmergencyContact.position.asc(),
            )
        ).all()
    )
    return rows


def _add_attempt(
    session: Session,
    *,
    case: EmergencyCase,
    contact: EmergencyContact | None,
    channel: str,
    provider: str,
    status: str,
    provider_ref: str | None = None,
    error: str | None = None,
    amd_category: str | None = None,
) -> EmergencyAttempt:
    attempt = EmergencyAttempt(
        id=new_id("att"),
        case_id=case.id,
        contact_id=contact.id if contact is not None else None,
        channel=channel,
        provider=provider,
        provider_ref=provider_ref,
        status=status,
        error=error,
        amd_category=amd_category,
    )
    session.add(attempt)
    return attempt


def _send_sms(
    session: Session,
    *,
    case: EmergencyCase,
    adapters: Adapters,
) -> None:
    if case.status == "cancelled":
        return
    message = build_alert_message(case)
    adapter = adapters.sms
    for contact in _contacts_in_order(session, case.id):
        if not contact.phone or contact.phone.lower().startswith("sip:"):
            continue
        try:
            result = adapter.send(case_id=case.id, to=contact.phone, message=message)
        except Exception as exc:
            result = {
                "status": "failed",
                "provider": getattr(adapter, "provider_name", "unknown"),
                "error": str(exc),
            }
        _add_attempt(
            session,
            case=case,
            contact=contact,
            channel="sms",
            provider=str(result.get("provider") or getattr(adapter, "provider_name", "unknown")),
            status=str(result.get("status") or "unknown"),
            provider_ref=str(result["provider_ref"]) if result.get("provider_ref") else None,
            error=str(result["error"]) if result.get("error") else None,
        )
    if case.status == CASE_STATUS_ACCEPTED:
        case.status = CASE_STATUS_IN_PROGRESS
    add_event(
        session,
        case_id=case.id,
        event_type="sms.processed",
        payload={"contacts": len(_contacts_in_order(session, case.id))},
    )


def _dispatch_next_voice(
    session: Session,
    *,
    case: EmergencyCase,
    adapters: Adapters,
) -> None:
    if case.status in FINAL_CASE_STATUSES:
        return
    voice_attempts = list(
        session.scalars(
            select(EmergencyAttempt).where(
                EmergencyAttempt.case_id == case.id,
                EmergencyAttempt.channel == "voice",
            )
        ).all()
    )
    if any(attempt.status == "dialing" for attempt in voice_attempts):
        return

    attempted_contact_ids = {
        attempt.contact_id for attempt in voice_attempts if attempt.contact_id is not None
    }
    message = build_alert_message(case)
    flags = json.loads(case.flags_json or "{}")
    medical = json.loads(case.medical_json or "{}")
    for contact in _contacts_in_order(session, case.id):
        if not contact.phone or contact.id in attempted_contact_ids:
            continue
        attempt = _add_attempt(
            session,
            case=case,
            contact=contact,
            channel="voice",
            provider=getattr(adapters.voice, "provider_name", "unknown"),
            status="dialing",
        )
        session.flush()
        metadata = {
            "eventId": case.id,
            "attemptId": attempt.id,
            "attemptNumber": len(voice_attempts) + 1,
            "user": {"fullName": _contact_name(case)},
            "emergency": {
                "triggerSource": case.type,
                "triggeredAt": case.created_at.isoformat() if case.created_at else None,
                "locationDescription": _location_text(
                    case, include_location=bool(flags.get("include_location", True))
                ),
            },
            "medical": medical,
            "contact": {
                "fullName": contact.name,
                "relationship": contact.relationship or "",
            },
        }
        try:
            result = adapters.voice.dispatch(
                case_id=case.id,
                attempt_id=attempt.id,
                to=contact.phone,
                message=message,
                metadata=metadata,
            )
        except Exception as exc:
            attempt.status = "failed"
            attempt.error = str(exc)[:2000]
            add_event(
                session,
                case_id=case.id,
                event_type="voice.attempt_failed",
                payload={"attempt_id": attempt.id, "contact_id": contact.id, "error": str(exc)},
            )
            session.flush()
            continue
        attempt.provider = str(
            result.get("provider") or getattr(adapters.voice, "provider_name", "unknown")
        )
        attempt.provider_ref = (
            str(result["provider_ref"]) if result.get("provider_ref") else None
        )
        attempt.status = str(result.get("status") or "dialing")
        if attempt.status == "failed":
            attempt.error = str(result.get("error") or "voice dispatch failed")[:2000]
            add_event(
                session,
                case_id=case.id,
                event_type="voice.attempt_failed",
                payload={
                    "attempt_id": attempt.id,
                    "contact_id": contact.id,
                    "error": attempt.error,
                },
            )
            session.flush()
            continue
        case.status = CASE_STATUS_IN_PROGRESS
        add_event(
            session,
            case_id=case.id,
            event_type="voice.attempt_started",
            payload={"attempt_id": attempt.id, "contact_id": contact.id},
        )
        session.flush()
        return

    add_event(
        session,
        case_id=case.id,
        event_type="voice.no_more_contacts",
        payload={"attempted": len(voice_attempts)},
    )
    session.flush()


def _finalize_if_idle(session: Session, case: EmergencyCase) -> None:
    if case.status in FINAL_CASE_STATUSES:
        return
    session.flush()
    active_actions = int(
        session.scalar(
            select(func.count()).select_from(outbox.OutboxAction).where(
                outbox.OutboxAction.case_id == case.id,
                outbox.OutboxAction.state.in_(outbox.ACTIVE_STATES),
            )
        )
        or 0
    )
    if active_actions:
        return
    voice_attempts = list(
        session.scalars(
            select(EmergencyAttempt).where(
                EmergencyAttempt.case_id == case.id,
                EmergencyAttempt.channel == "voice",
            )
        ).all()
    )
    if any(attempt.status == "dialing" for attempt in voice_attempts):
        return
    attempts = list(
        session.scalars(
            select(EmergencyAttempt).where(EmergencyAttempt.case_id == case.id)
        ).all()
    )
    if any(attempt.status == "human_reached" for attempt in voice_attempts):
        case.status = "human_reached"
    elif voice_attempts:
        case.status = "no_human_reached"
    elif attempts:
        case.status = "notified"
    else:
        case.status = "notified"
    case.finalized_at = utcnow()
    add_event(
        session,
        case_id=case.id,
        event_type="case.finalized",
        payload={"status": case.status},
    )


def _process_action(
    session: Session,
    *,
    action: outbox.OutboxAction,
    case: EmergencyCase,
    settings: Settings,
    adapters: Adapters,
) -> None:
    if case.status == "cancelled":
        return
    if action.action == "notify_sms":
        _send_sms(session, case=case, adapters=adapters)
    elif action.action == "dispatch_voice":
        _dispatch_next_voice(session, case=case, adapters=adapters)
    elif action.action == "notify_authorities":
        try:
            result = adapters.authority.notify(case_id=case.id, message=build_alert_message(case))
        except Exception as exc:
            result = {
                "status": "failed",
                "provider": getattr(adapters.authority, "provider_name", "unknown"),
                "error": str(exc),
            }
        _add_attempt(
            session,
            case=case,
            contact=None,
            channel="authority",
            provider=str(
                result.get("provider")
                or getattr(adapters.authority, "provider_name", "unknown")
            ),
            status=str(result.get("status") or "unknown"),
            provider_ref=str(result["provider_ref"]) if result.get("provider_ref") else None,
            error=str(result["error"]) if result.get("error") else None,
        )
        add_event(
            session,
            case_id=case.id,
            event_type="authority.processed",
            payload={"status": result.get("status")},
        )
    else:
        raise ValueError(f"Unsupported outbox action {action.action!r}")


def process_pending(
    session: Session,
    *,
    settings: Settings,
    adapters: Adapters,
    worker_id: str,
    limit: int = 10,
) -> int:
    rows = outbox.claim_actions(
        session,
        worker_id=worker_id,
        settings=settings,
        limit=limit,
    )
    for row in rows:
        action_id = row.id
        try:
            case = session.get(EmergencyCase, row.case_id)
            if case is None:
                outbox.mark_done(session, row)
                session.commit()
                continue
            _process_action(
                session,
                action=row,
                case=case,
                settings=settings,
                adapters=adapters,
            )
            outbox.mark_done(session, row)
            _finalize_if_idle(session, case)
            session.commit()
        except Exception as exc:
            session.rollback()
            row = session.get(outbox.OutboxAction, action_id)
            if row is None:
                continue
            outbox.retry_or_fail(
                session,
                row,
                settings=settings,
                error=str(exc),
            )
            add_event(
                session,
                case_id=row.case_id,
                event_type="outbox.action_failed",
                payload={"action_id": row.id, "action": row.action, "error": str(exc)},
            )
            session.commit()
    return len(rows)


def record_amd_result(
    session: Session,
    *,
    attempt_id: str,
    category: str,
    reason: str | None = None,
    transcript: str | None = None,
) -> EmergencyCase:
    attempt = session.get(EmergencyAttempt, attempt_id)
    if attempt is None:
        raise LookupError("attempt not found")
    if attempt.channel != "voice":
        raise ValueError("AMD results are only valid for voice attempts")
    case = session.get(EmergencyCase, attempt.case_id)
    if case is None:
        raise LookupError("case not found")
    if case.status in {"human_reached", "cancelled"}:
        return case
    if attempt.status != "dialing":
        return case

    normalized = (category or "").strip().lower()
    attempt.amd_category = normalized
    add_event(
        session,
        case_id=case.id,
        event_type="amd.result",
        payload={
            "attempt_id": attempt.id,
            "category": normalized,
            "reason": reason,
            "transcript": transcript,
        },
    )
    if normalized == "human":
        attempt.status = "human_reached"
        case.status = "human_reached"
        case.finalized_at = utcnow()
        add_event(
            session,
            case_id=case.id,
            event_type="case.finalized",
            payload={"status": case.status},
        )
        session.commit()
        return case

    attempt.status = "machine" if "machine" in normalized or "ivr" in normalized else "failed"
    outbox.enqueue(session, case_id=case.id, action="dispatch_voice")
    add_event(
        session,
        case_id=case.id,
        event_type="voice.attempt_completed",
        payload={"attempt_id": attempt.id, "category": normalized},
    )
    session.commit()
    return case
