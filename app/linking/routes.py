import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import BLIND_LINK_RATE_LIMIT_MAX_ATTEMPTS, BLIND_LINK_RATE_LIMIT_WINDOW_SECONDS
from app.core.request import get_client_ip
from app.auth.deps import verify_access_token
from app.linking.schemas import (
    BlindFamilyCallResponse,
    BlindIdentityResponse,
    BlindLinkAuthorizeRequest,
    BlindLinkAuthorizeResponse,
    BlindLinkErrorResponse,
    BlindLocationUpdateRequest,
    BlindLocationUpdateResponse,
    BlindSosCreateRequest,
    BlindSosCreateResponse,
    FamilyBlindUserDeleteResponse,
    FamilyBlindUserGeofenceCreateRequest,
    FamilyBlindUserGeofenceDeleteResponse,
    FamilyBlindUserGeofenceListResponse,
    FamilyBlindUserGeofenceResponse,
    FamilyBlindLinkCodeCreateRequest,
    FamilyBlindLinkCodeCreateResponse,
    FamilyBlindUserListResponse,
    FamilyBlindUserMapResponse,
    FamilyBlindUserLocationResponse,
    FamilyBlindUserRouteHistoryResponse,
    FamilyBlindUserSummary,
    FamilySosEventListResponse,
    FamilySosEventResponse,
    FamilyProfileBootstrapResponse,
    FamilyProfileResponse,
    FamilyProfileUpsertRequest,
)
from app.linking.service import BlindLinkService, BlindLinkServiceError

router = APIRouter()
family_security = HTTPBearer(auto_error=False)
blind_security = HTTPBearer(auto_error=False)

_rate_limit_store: dict[str, list[float]] = {}
_location_subscribers: dict[str, set[WebSocket]] = {}
_sos_subscribers: dict[str, set[WebSocket]] = {}


def _check_rate_limit(client_ip: str) -> bool:
    now = time.time()
    window = BLIND_LINK_RATE_LIMIT_WINDOW_SECONDS
    max_attempts = BLIND_LINK_RATE_LIMIT_MAX_ATTEMPTS

    if client_ip not in _rate_limit_store:
        _rate_limit_store[client_ip] = []

    timestamps = _rate_limit_store[client_ip]
    timestamps[:] = [t for t in timestamps if now - t < window]

    if len(timestamps) >= max_attempts:
        return False

    timestamps.append(now)
    return True


def _get_client_ip(request: Request) -> str:
    return get_client_ip(request)


async def _broadcast_location_event(blind_user_id: str, payload: dict[str, Any]) -> None:
    subscribers = _location_subscribers.get(blind_user_id)
    if not subscribers:
        return
    stale: list[WebSocket] = []
    for websocket in list(subscribers):
        try:
            await websocket.send_json(payload)
        except Exception:
            stale.append(websocket)
    for websocket in stale:
        subscribers.discard(websocket)
    if not subscribers:
        _location_subscribers.pop(blind_user_id, None)


async def _broadcast_sos_event(family_sub: str, payload: dict[str, Any]) -> None:
    subscribers = _sos_subscribers.get(family_sub)
    if not subscribers:
        return
    stale: list[WebSocket] = []
    for websocket in list(subscribers):
        try:
            await websocket.send_json(payload)
        except Exception:
            stale.append(websocket)
    for websocket in stale:
        subscribers.discard(websocket)
    if not subscribers:
        _sos_subscribers.pop(family_sub, None)


def _service(request: Request) -> BlindLinkService:
    postgres_pool = getattr(request.app.state, "postgres_pool", None)
    if postgres_pool is None:
        raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True)
    return BlindLinkService(postgres_pool)


def _blind_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise BlindLinkServiceError(401, "blind_token_missing", "缺少盲人访问凭证。", False)
    return credentials.credentials.strip()


async def _family_claims(credentials: HTTPAuthorizationCredentials | None) -> dict[str, Any]:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise BlindLinkServiceError(401, "family_token_missing", "缺少家属登录凭证，请先登录。", False)

    try:
        return await verify_access_token(credentials.credentials.strip())
    except HTTPException:
        raise BlindLinkServiceError(401, "invalid_token", "登录态无效，请重新登录。", False)


def _error_response(exc: BlindLinkServiceError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": {
                "code": exc.code,
                "message": exc.message,
                "retryable": exc.retryable,
            }
        },
    )


@router.post(
    "/api/family/profile",
    response_model=FamilyProfileResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def upsert_family_profile(
    payload: FamilyProfileUpsertRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.upsert_family_profile(payload, claims)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/profile/bootstrap",
    response_model=FamilyProfileBootstrapResponse,
    responses={401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def get_family_profile_bootstrap(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.get_family_profile_bootstrap(claims)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/family/blind-link-codes",
    response_model=FamilyBlindLinkCodeCreateResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 409: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def create_family_blind_link_code(
    payload: FamilyBlindLinkCodeCreateRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.create_family_link_code(payload, claims)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/blind-users",
    response_model=FamilyBlindUserListResponse,
    responses={401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def list_family_blind_users(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.list_family_blind_users(claims)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/blind-users/{blind_user_id}",
    response_model=FamilyBlindUserSummary,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def get_family_blind_user(
    blind_user_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.get_family_blind_user(claims, blind_user_id)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/blind-users/{blind_user_id}/location",
    response_model=FamilyBlindUserLocationResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def get_family_blind_user_location(
    blind_user_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.get_family_blind_user_location(claims, blind_user_id)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/blind-users/{blind_user_id}/map",
    response_model=FamilyBlindUserMapResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def get_family_blind_user_map(
    blind_user_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.get_family_blind_user_map(claims, blind_user_id)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/blind-users/{blind_user_id}/route-history",
    response_model=FamilyBlindUserRouteHistoryResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def get_family_blind_user_route_history(
    blind_user_id: str,
    request: Request,
    hours: int = Query(default=24, ge=1, le=168),
    limit: int = Query(default=500, ge=1, le=2000),
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.get_family_blind_user_route_history(claims, blind_user_id, hours=hours, limit=limit)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/blind-users/{blind_user_id}/geofences",
    response_model=FamilyBlindUserGeofenceListResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def list_family_blind_user_geofences(
    blind_user_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.list_family_blind_user_geofences(claims, blind_user_id)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/family/blind-users/{blind_user_id}/geofences",
    response_model=FamilyBlindUserGeofenceResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def create_family_blind_user_geofence(
    blind_user_id: str,
    payload: FamilyBlindUserGeofenceCreateRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.create_family_blind_user_geofence(claims, blind_user_id, payload)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.delete(
    "/api/family/blind-users/{blind_user_id}/geofences/{geofence_id}",
    response_model=FamilyBlindUserGeofenceDeleteResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def delete_family_blind_user_geofence(
    blind_user_id: str,
    geofence_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.delete_family_blind_user_geofence(claims, blind_user_id, geofence_id)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.websocket("/ws/family/blind-users/{blind_user_id}/location")
async def family_blind_user_location_ws(websocket: WebSocket, blind_user_id: str, token: str = Query(default="")):
    await websocket.accept()
    try:
        claims = await verify_access_token(token.strip())
        service = _service(websocket)
        await service.get_family_blind_user(claims, blind_user_id)
    except Exception:
        await websocket.close(code=1008)
        return

    subscribers = _location_subscribers.setdefault(blind_user_id, set())
    subscribers.add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        subscribers.discard(websocket)
        if not subscribers:
            _location_subscribers.pop(blind_user_id, None)


@router.delete(
    "/api/family/blind-users/{blind_user_id}",
    response_model=FamilyBlindUserDeleteResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def delete_family_blind_user(
    blind_user_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.delete_family_blind_user(claims, blind_user_id)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/family/sos-events",
    response_model=FamilySosEventListResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def list_family_sos_events(
    request: Request,
    status: str = Query(default="active"),
    limit: int = Query(default=100, ge=1, le=200),
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        return await service.list_family_sos_events(claims, status=status, limit=limit)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/family/sos-events/{sos_event_id}/acknowledge",
    response_model=FamilySosEventResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def acknowledge_family_sos_event(
    sos_event_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(family_security),
):
    try:
        service = _service(request)
        claims = await _family_claims(credentials)
        result = await service.acknowledge_family_sos_event(claims, sos_event_id)
        family_sub = str(claims.get("sub") or "").strip()
        await _broadcast_sos_event(
            family_sub,
            {"type": "sos_acknowledged", "sos_event": result.model_dump(mode="json")},
        )
        return result
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.websocket("/ws/family/sos-events")
async def family_sos_events_ws(websocket: WebSocket, token: str = Query(default="")):
    await websocket.accept()
    try:
        claims = await verify_access_token(token.strip())
        family_sub = str(claims.get("sub") or "").strip()
        if not family_sub:
            raise ValueError("missing sub")
    except Exception:
        await websocket.close(code=1008)
        return

    subscribers = _sos_subscribers.setdefault(family_sub, set())
    subscribers.add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        subscribers.discard(websocket)
        if not subscribers:
            _sos_subscribers.pop(family_sub, None)


@router.post(
    "/api/blind/link",
    response_model=BlindLinkAuthorizeResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 409: {"model": BlindLinkErrorResponse}, 410: {"model": BlindLinkErrorResponse}, 429: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def redeem_blind_link_code(payload: BlindLinkAuthorizeRequest, request: Request):
    client_ip = _get_client_ip(request)
    if not _check_rate_limit(client_ip):
        return JSONResponse(
            status_code=429,
            content={
                "detail": {
                    "code": "rate_limit_exceeded",
                    "message": "授权码尝试次数过多，请稍后再试。",
                    "retryable": True,
                }
            },
        )

    try:
        service = _service(request)
        return await service.redeem_blind_link_code(payload)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/blind/family-call",
    response_model=BlindFamilyCallResponse,
    responses={401: {"model": BlindLinkErrorResponse}, 404: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def get_blind_family_call(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(blind_security),
):
    try:
        service = _service(request)
        blind_user = await service.authenticate_blind_token(_blind_token(credentials))
        return await service.get_blind_family_call(blind_user)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.get(
    "/api/blind/me",
    response_model=BlindIdentityResponse,
    responses={401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def blind_me(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(blind_security),
):
    try:
        service = _service(request)
        blind_user = await service.authenticate_blind_token(_blind_token(credentials))
        return await service.blind_me(blind_user)
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/blind/location",
    response_model=BlindLocationUpdateResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def update_blind_location(
    payload: BlindLocationUpdateRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(blind_security),
):
    try:
        service = _service(request)
        blind_user = await service.authenticate_blind_token(_blind_token(credentials))
        result = await service.update_blind_location(blind_user, payload)
        await _broadcast_location_event(
            blind_user["blind_user_id"],
            {
                "type": "location_update",
                "blind_user_id": blind_user["blind_user_id"],
                "location": {
                    "latitude": payload.latitude,
                    "longitude": payload.longitude,
                    "accuracy_meters": payload.accuracy_meters,
                    "altitude_meters": payload.altitude_meters,
                    "speed_mps": payload.speed_mps,
                    "heading_degrees": payload.heading_degrees,
                    "provider": payload.provider,
                    "battery_level": payload.battery_level,
                    "is_charging": payload.is_charging,
                    "captured_at": result.recorded_at.isoformat(),
                    "updated_at": result.updated_at.isoformat(),
                },
                "breached_geofences": [geofence.model_dump(mode="json") for geofence in result.breached_geofences],
            },
        )
        return result
    except BlindLinkServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/blind/sos",
    response_model=BlindSosCreateResponse,
    responses={400: {"model": BlindLinkErrorResponse}, 401: {"model": BlindLinkErrorResponse}, 503: {"model": BlindLinkErrorResponse}},
)
async def create_blind_sos_event(
    payload: BlindSosCreateRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(blind_security),
):
    try:
        service = _service(request)
        blind_user = await service.authenticate_blind_token(_blind_token(credentials))
        result = await service.create_blind_sos_event(blind_user, payload)
        await _broadcast_sos_event(
            blind_user["family_sub"],
            {"type": "sos_created", "sos_event": result.model_dump(mode="json")},
        )
        return result
    except BlindLinkServiceError as exc:
        return _error_response(exc)
