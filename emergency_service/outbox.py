"""Durable outbox operations."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import OutboxAction
from .utils import utcnow

PENDING = "pending"
PROCESSING = "processing"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

ACTIVE_STATES = (PENDING, PROCESSING)


def enqueue(
    session: Session,
    *,
    case_id: str,
    action: str,
    payload: dict | None = None,
) -> OutboxAction:
    row = OutboxAction(
        case_id=case_id,
        action=action,
        payload_json=json.dumps(payload or {}),
        state=PENDING,
        attempts=0,
        available_at=utcnow(),
    )
    session.add(row)
    return row


def claim_actions(
    session: Session,
    *,
    worker_id: str,
    settings: Settings,
    limit: int = 10,
) -> list[OutboxAction]:
    now = utcnow()
    stmt = (
        select(OutboxAction)
        .where(
            (
                (OutboxAction.state == PENDING)
                & (OutboxAction.available_at <= now)
            )
            | (
                (OutboxAction.state == PROCESSING)
                & (OutboxAction.lease_expires_at <= now)
            )
        )
        .order_by(OutboxAction.available_at.asc(), OutboxAction.id.asc())
        .limit(limit)
    )
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    rows = list(session.scalars(stmt).all())
    lease_until = now + timedelta(seconds=settings.outbox_lease_seconds)
    for row in rows:
        row.state = PROCESSING
        row.lease_owner = worker_id
        row.lease_expires_at = lease_until
    session.commit()
    return rows


def mark_done(session: Session, row: OutboxAction) -> None:
    row.state = DONE
    row.lease_owner = None
    row.lease_expires_at = None
    row.last_error = None


def mark_cancelled(session: Session, row: OutboxAction) -> None:
    row.state = CANCELLED
    row.lease_owner = None
    row.lease_expires_at = None


def retry_or_fail(
    session: Session,
    row: OutboxAction,
    *,
    settings: Settings,
    error: str,
) -> None:
    row.attempts += 1
    row.last_error = error[:2000]
    row.lease_owner = None
    row.lease_expires_at = None

    if row.attempts >= settings.outbox_max_attempts:
        row.state = FAILED
        return

    delay_seconds = min(60, 2 ** row.attempts)
    row.state = PENDING
    row.available_at = utcnow() + timedelta(seconds=delay_seconds)
