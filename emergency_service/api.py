"""FastAPI application and Node-facing emergency API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from .adapters import Adapters, build_adapters
from .config import Settings
from .db import init_db, make_engine, make_session_factory
from .models import EmergencyCase
from .schemas import (
    AmdResult,
    CancelResponse,
    CaseAccepted,
    CaseCreate,
    CaseStatusView,
    MediaReferenceIn,
    MediaReferenceView,
    SceneContextIn,
    SceneContextView,
)
from .security import verify_attempt_token, verify_service_request
from .workflow import (
    build_case_status,
    build_media_view,
    build_scene_context_view,
    cancel_case,
    create_case,
    record_amd_result,
    record_media_reference,
    record_scene_context,
)


def get_db(request: Request) -> Iterator[Any]:
    session = request.app.state.SessionLocal()
    try:
        yield session
    finally:
        session.close()


async def require_service(
    request: Request,
    service_id: str | None = Header(default=None, alias="X-Service-Id"),
    timestamp: str | None = Header(default=None, alias="X-Timestamp"),
    signature: str | None = Header(default=None, alias="X-Signature"),
) -> None:
    settings = request.app.state.settings
    if not settings.service_auth_required:
        return
    if not settings.service_secret:
        raise HTTPException(status_code=503, detail="Service authentication is not configured")

    body = await request.body()
    ok, reason = verify_service_request(
        secret=settings.service_secret,
        service_id=service_id or "",
        expected_service_id=settings.service_id,
        timestamp=timestamp or "",
        method=request.method,
        path=request.url.path,
        body=body,
        signature=signature or "",
    )
    if not ok:
        raise HTTPException(status_code=401, detail=reason)


def create_app(
    *,
    settings: Settings,
    engine=None,
    adapters: Adapters | None = None,
) -> FastAPI:
    if engine is None:
        engine = make_engine(settings)
    if settings.auto_create_tables:
        init_db(engine)

    app = FastAPI(
        title="Umojee Emergency",
        description="Safety-critical SOS intake and durable emergency orchestration.",
        version="0.1.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in settings.cors_allow_origins.split(",") if origin.strip()] or ["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.SessionLocal = make_session_factory(engine)
    app.state.adapters = adapters or build_adapters(settings)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/api/v1/emergency/cases",
        response_model=CaseAccepted,
        status_code=202,
        dependencies=[Depends(require_service)],
    )
    def create_emergency_case(
        payload: CaseCreate,
        idempotency_key: str = Header(..., alias="Idempotency-Key"),
        db=Depends(get_db),
    ) -> CaseAccepted:
        try:
            case, duplicate = create_case(
                db,
                payload=payload,
                idempotency_key=idempotency_key,
                settings=settings,
            )
        except Exception:
            db.rollback()
            raise
        return CaseAccepted(
            case_id=case.id,
            status=case.status,
            status_url=f"/api/v1/emergency/cases/{case.id}",
            duplicate=duplicate,
        )

    @app.get(
        "/api/v1/emergency/cases/{case_id}",
        response_model=CaseStatusView,
        dependencies=[Depends(require_service)],
    )
    def get_emergency_case(case_id: str, db=Depends(get_db)) -> CaseStatusView:
        case = db.get(EmergencyCase, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Emergency case not found")
        return build_case_status(db, case)

    @app.post(
        "/api/v1/emergency/cases/{case_id}/media",
        response_model=MediaReferenceView,
        dependencies=[Depends(require_service)],
    )
    def add_case_media(
        case_id: str,
        payload: MediaReferenceIn,
        db=Depends(get_db),
    ) -> MediaReferenceView:
        try:
            media = record_media_reference(db, case_id=case_id, payload=payload)
        except LookupError as exc:
            db.rollback()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_media_view(media)

    @app.post(
        "/api/v1/emergency/cases/{case_id}/scene-context",
        response_model=SceneContextView,
        dependencies=[Depends(require_service)],
    )
    def add_case_scene_context(
        case_id: str,
        payload: SceneContextIn,
        db=Depends(get_db),
    ) -> SceneContextView:
        try:
            context = record_scene_context(db, case_id=case_id, payload=payload)
        except LookupError as exc:
            db.rollback()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_scene_context_view(context)

    @app.post(
        "/api/v1/emergency/cases/{case_id}/cancel",
        response_model=CancelResponse,
        dependencies=[Depends(require_service)],
    )
    def cancel_emergency_case(case_id: str, db=Depends(get_db)) -> CancelResponse:
        case = cancel_case(db, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Emergency case not found")
        return CancelResponse(case_id=case.id, status=case.status)

    @app.post("/api/v1/emergency/internal/attempts/{attempt_id}/amd")
    def amd_result(
        attempt_id: str,
        payload: AmdResult,
        request: Request,
        x_attempt_token: str | None = Header(default=None, alias="X-Attempt-Token"),
        db=Depends(get_db),
    ) -> dict[str, Any]:
        settings: Settings = request.app.state.settings
        if not settings.agent_callback_secret:
            raise HTTPException(status_code=503, detail="Agent callback authentication is not configured")
        if not verify_attempt_token(
            attempt_id=attempt_id,
            secret=settings.agent_callback_secret,
            token=x_attempt_token,
        ):
            raise HTTPException(status_code=401, detail="Invalid attempt token")
        try:
            case = record_amd_result(
                db,
                attempt_id=attempt_id,
                category=payload.category,
                reason=payload.reason,
                transcript=payload.transcript,
            )
        except LookupError as exc:
            db.rollback()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": case.status, "case_id": case.id, "attempt_id": attempt_id}

    return app
