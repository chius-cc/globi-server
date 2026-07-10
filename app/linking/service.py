import secrets
import math
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

from asyncpg.exceptions import UniqueViolationError

from app.auth.email_service import EmailDeliveryError, EmailService
from app.core.config import (
    BLIND_ACCESS_TOKEN_BYTES,
    BLIND_ACCESS_TOKEN_EXPIRES_DAYS,
    BLIND_DEVICE_LABEL_MAX_LENGTH,
    BLIND_LINK_CODE_LENGTH,
    BLIND_LINK_CODE_TTL_SECONDS,
    BLIND_LOCATION_PROVIDER_MAX_LENGTH,
    BLIND_USER_NAME_MAX_LENGTH,
    FAMILY_LOCATION_POLL_INTERVAL_SECONDS,
    FAMILY_LOCATION_STALE_AFTER_SECONDS,
    FAMILY_PROFILE_EMAIL_MAX_LENGTH,
    FAMILY_PROFILE_NAME_MAX_LENGTH,
    FAMILY_PROFILE_PHONE_MAX_LENGTH,
)
from app.linking.schemas import (
    BlindFamilyCallResponse,
    BlindIdentityResponse,
    BlindLinkAuthorizeRequest,
    BlindLinkAuthorizeResponse,
    BlindLocationSnapshot,
    BlindLocationUpdateRequest,
    BlindLocationUpdateResponse,
    BlindSosCreateRequest,
    BlindSosCreateResponse,
    FamilyBlindUserGeofenceCreateRequest,
    FamilyBlindUserGeofenceDeleteResponse,
    FamilyBlindUserGeofenceListResponse,
    FamilyBlindUserGeofenceResponse,
    FamilyBlindUserDeleteResponse,
    FamilyBlindLinkCodeCreateRequest,
    FamilyBlindLinkCodeCreateResponse,
    FamilyBlindUserRouteHistoryResponse,
    FamilyBlindUserListResponse,
    FamilyBlindUserMapResponse,
    FamilyBlindUserLocationResponse,
    FamilyBlindUserSummary,
    FamilySosEventListResponse,
    FamilySosEventResponse,
    FamilyProfileBootstrapResponse,
    FamilyProfileResponse,
    FamilyProfileUpsertRequest,
)
from app.linking.storage import BlindLinkStore


CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class BlindLinkServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str, retryable: bool):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable


class BlindLinkService:
    def __init__(self, postgres_pool: Any):
        self._store = BlindLinkStore(postgres_pool)
        self._email_service = EmailService()

    async def get_family_profile_bootstrap(self, claims: dict[str, Any]) -> FamilyProfileBootstrapResponse:
        family_sub, _family_display_name = self._family_context(claims)
        try:
            profile = await self._store.get_family_profile(family_sub)
        except Exception as exc:
            raise BlindLinkServiceError(503, "family_profile_unavailable", "家属资料服务暂时不可用，请稍后再试。", True) from exc

        if profile is None:
            return FamilyProfileBootstrapResponse(
                profile_completed=False,
                suggested_email=self._family_email(claims),
                suggested_name=self._family_name(claims),
                profile=None,
            )

        return FamilyProfileBootstrapResponse(
            profile_completed=True,
            suggested_email=profile["email"],
            suggested_name=profile["name"],
            profile=self._to_family_profile_response(profile),
        )

    async def upsert_family_profile(
        self,
        payload: FamilyProfileUpsertRequest,
        claims: dict[str, Any],
    ) -> FamilyProfileResponse:
        family_sub, _family_display_name = self._family_context(claims)
        email = payload.email.strip()
        phone = payload.phone.strip()
        name = payload.name.strip()

        if not email:
            raise BlindLinkServiceError(400, "invalid_request", "邮箱不能为空。", False)
        if "@" not in email or email.startswith("@") or email.endswith("@"):
            raise BlindLinkServiceError(400, "invalid_request", "邮箱格式不正确。", False)
        if len(email) > FAMILY_PROFILE_EMAIL_MAX_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "邮箱太长，请缩短后重试。", False)

        if not phone:
            raise BlindLinkServiceError(400, "invalid_request", "电话号码不能为空。", False)
        if len(phone) > FAMILY_PROFILE_PHONE_MAX_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "电话号码太长，请缩短后重试。", False)

        if not name:
            raise BlindLinkServiceError(400, "invalid_request", "姓名不能为空。", False)
        if len(name) > FAMILY_PROFILE_NAME_MAX_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "姓名太长，请缩短后重试。", False)

        now = datetime.now(UTC)
        try:
            profile = await self._store.upsert_family_profile(
                family_sub=family_sub,
                email=email,
                phone=phone,
                name=name,
                now=now,
            )
        except Exception as exc:
            raise BlindLinkServiceError(503, "family_profile_unavailable", "家属资料保存失败，请稍后再试。", True) from exc

        return self._to_family_profile_response(profile)

    async def create_family_link_code(
        self,
        payload: FamilyBlindLinkCodeCreateRequest,
        claims: dict[str, Any],
    ) -> FamilyBlindLinkCodeCreateResponse:
        family_sub, family_display_name = self._family_context(claims)
        profile = await self._require_family_profile(family_sub)
        blind_user_name = payload.blind_user_name.strip()
        if not blind_user_name:
            raise BlindLinkServiceError(400, "invalid_request", "盲人姓名不能为空。", False)
        if len(blind_user_name) > BLIND_USER_NAME_MAX_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "盲人姓名太长，请缩短后重试。", False)

        created_at = datetime.now(UTC)
        expires_at = created_at + timedelta(seconds=BLIND_LINK_CODE_TTL_SECONDS)

        try:
            await self._store.cleanup_expired_link_codes()
        except Exception as exc:
            raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True) from exc

        for _ in range(6):
            authorization_code = self._generate_authorization_code()
            try:
                await self._store.create_link_code(
                    code_id=self._generate_id("link_code"),
                    code_hash=self._hash_text(self._normalize_code(authorization_code)),
                    family_sub=family_sub,
                    family_display_name=profile["name"] if profile.get("name") else family_display_name,
                    blind_user_name=blind_user_name,
                    created_at=created_at,
                    expires_at=expires_at,
                )
                return FamilyBlindLinkCodeCreateResponse(
                    authorization_code=authorization_code,
                    blind_user_name=blind_user_name,
                    expires_at=expires_at,
                    expires_in=BLIND_LINK_CODE_TTL_SECONDS,
                )
            except Exception as exc:
                if self._is_unique_violation(exc):
                    continue
                raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True) from exc

        raise BlindLinkServiceError(503, "blind_link_unavailable", "授权码生成失败，请稍后再试。", True)

    async def redeem_blind_link_code(self, payload: BlindLinkAuthorizeRequest) -> BlindLinkAuthorizeResponse:
        code = self._normalize_code(payload.authorization_code)
        if len(code) != BLIND_LINK_CODE_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "授权码格式不正确。", False)

        device_label = payload.device_label
        if device_label and len(device_label) > BLIND_DEVICE_LABEL_MAX_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "设备名称太长，请缩短后重试。", False)

        blind_user_id = self._generate_id("blind_user")
        blind_access_token = f"blind_{secrets.token_urlsafe(BLIND_ACCESS_TOKEN_BYTES)}"
        linked_at = datetime.now(UTC)
        token_expires_at = linked_at + timedelta(days=BLIND_ACCESS_TOKEN_EXPIRES_DAYS)

        try:
            result = await self._store.redeem_link_code(
                code_hash=self._hash_text(code),
                blind_user_id=blind_user_id,
                blind_token_hash=self._hash_text(blind_access_token),
                device_label=device_label,
                linked_at=linked_at,
                token_expires_at=token_expires_at,
            )
        except Exception as exc:
            if self._is_unique_violation(exc):
                raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True) from exc
            raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True) from exc

        status = result.get("status")
        if status == "invalid":
            raise BlindLinkServiceError(404, "authorization_code_invalid", "授权码不存在，请重新确认。", False)
        if status == "used":
            raise BlindLinkServiceError(409, "authorization_code_used", "授权码已被使用，请重新生成。", False)
        if status == "expired":
            raise BlindLinkServiceError(410, "authorization_code_expired", "授权码已过期，请让家属重新生成。", True)

        blind_user = result["blind_user"]
        return BlindLinkAuthorizeResponse(
            blind_user_id=blind_user["blind_user_id"],
            blind_user_name=blind_user["blind_user_name"],
            family_display_name=blind_user.get("family_display_name"),
            linked_at=blind_user["linked_at"],
            blind_access_token=blind_access_token,
            token_type="Bearer",
            device_label=blind_user.get("device_label"),
        )

    async def authenticate_blind_token(self, blind_access_token: str) -> dict[str, Any]:
        normalized_token = blind_access_token.strip()
        if not normalized_token:
            raise BlindLinkServiceError(401, "blind_token_missing", "缺少盲人访问凭证。", False)

        try:
            blind_user = await self._store.get_blind_user_by_token_hash(self._hash_text(normalized_token))
        except Exception as exc:
            raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True) from exc

        if blind_user is None:
            raise BlindLinkServiceError(401, "blind_token_invalid", "盲人访问凭证无效，请重新绑定。", False)

        token_expires_at = blind_user.get("token_expires_at")
        if token_expires_at and datetime.now(UTC) > token_expires_at:
            raise BlindLinkServiceError(401, "blind_token_expired", "盲人访问凭证已过期，请重新绑定。", False)

        return blind_user

    async def blind_me(self, blind_user: dict[str, Any]) -> BlindIdentityResponse:
        seen_at = datetime.now(UTC)
        try:
            await self._store.update_last_seen(blind_user["blind_user_id"], seen_at)
        except Exception as exc:
            raise BlindLinkServiceError(503, "blind_link_unavailable", "绑定服务暂时不可用，请稍后再试。", True) from exc

        return BlindIdentityResponse(
            blind_user_id=blind_user["blind_user_id"],
            blind_user_name=blind_user["blind_user_name"],
            family_display_name=blind_user.get("family_display_name"),
            family_phone=blind_user.get("family_phone"),
            device_label=blind_user.get("device_label"),
            linked_at=blind_user["linked_at"],
            last_seen_at=seen_at,
            last_location_at=blind_user.get("last_location_at"),
        )

    async def get_blind_family_call(self, blind_user: dict[str, Any]) -> BlindFamilyCallResponse:
        family_phone = str(blind_user.get("family_phone") or "").strip()
        if not family_phone:
            raise BlindLinkServiceError(404, "family_phone_not_found", "当前绑定家属还没有填写电话号码。", False)

        return BlindFamilyCallResponse(
            blind_user_id=blind_user["blind_user_id"],
            family_display_name=blind_user.get("family_display_name"),
            family_phone=family_phone,
            tel_uri=f"tel:{family_phone}",
        )

    async def update_blind_location(
        self,
        blind_user: dict[str, Any],
        payload: BlindLocationUpdateRequest,
    ) -> BlindLocationUpdateResponse:
        provider = payload.provider
        if provider and len(provider) > BLIND_LOCATION_PROVIDER_MAX_LENGTH:
            raise BlindLinkServiceError(400, "invalid_request", "定位来源字段太长，请缩短后重试。", False)

        recorded_at = payload.captured_at or datetime.now(UTC)
        updated_at = datetime.now(UTC)

        try:
            await self._store.upsert_location(
                blind_user_id=blind_user["blind_user_id"],
                latitude=payload.latitude,
                longitude=payload.longitude,
                accuracy_meters=payload.accuracy_meters,
                altitude_meters=payload.altitude_meters,
                speed_mps=payload.speed_mps,
                heading_degrees=payload.heading_degrees,
                provider=provider,
                battery_level=payload.battery_level,
                is_charging=payload.is_charging,
                captured_at=recorded_at,
                updated_at=updated_at,
            )
            geofences = await self._store.list_enabled_geofences_for_blind_user(blind_user["blind_user_id"])
        except Exception as exc:
            raise BlindLinkServiceError(503, "location_unavailable", "定位上传暂时不可用，请稍后再试。", True) from exc

        breached_geofences = [
            self._to_geofence_response(geofence)
            for geofence in geofences
            if self._distance_meters(payload.latitude, payload.longitude, geofence["latitude"], geofence["longitude"])
            > geofence["radius_meters"]
        ]

        return BlindLocationUpdateResponse(
            blind_user_id=blind_user["blind_user_id"],
            recorded_at=recorded_at,
            updated_at=updated_at,
            breached_geofences=breached_geofences,
        )

    async def create_blind_sos_event(
        self,
        blind_user: dict[str, Any],
        payload: BlindSosCreateRequest,
    ) -> BlindSosCreateResponse:
        if (payload.latitude is None) != (payload.longitude is None):
            raise BlindLinkServiceError(400, "invalid_request", "SOS 定位必须同时包含经纬度。", False)

        now = datetime.now(UTC)
        try:
            row = await self._store.create_sos_event(
                sos_event_id=self._generate_id("sos"),
                blind_user_id=blind_user["blind_user_id"],
                family_sub=blind_user["family_sub"],
                message=payload.message,
                latitude=payload.latitude,
                longitude=payload.longitude,
                accuracy_meters=payload.accuracy_meters,
                battery_level=payload.battery_level,
                is_charging=payload.is_charging,
                now=now,
            )
        except Exception as exc:
            raise BlindLinkServiceError(503, "sos_unavailable", "SOS 求助暂时无法发送，请稍后再试。", True) from exc

        row["blind_user_name"] = blind_user["blind_user_name"]
        row["family_display_name"] = blind_user.get("family_display_name")
        row = await self._send_sos_record_email(row, blind_user)
        return BlindSosCreateResponse(**self._sos_response_data(row))

    async def list_family_sos_events(
        self,
        claims: dict[str, Any],
        status: str = "active",
        limit: int = 100,
    ) -> FamilySosEventListResponse:
        family_sub, _family_display_name = self._family_context(claims)
        safe_status = status.strip().lower() or "active"
        if safe_status not in {"active", "acknowledged", "all"}:
            raise BlindLinkServiceError(400, "invalid_request", "SOS 状态参数不正确。", False)
        safe_limit = max(1, min(limit, 200))

        try:
            rows = await self._store.list_sos_events(
                family_sub,
                None if safe_status == "all" else safe_status,
                safe_limit,
            )
        except Exception as exc:
            raise BlindLinkServiceError(503, "sos_unavailable", "SOS 列表暂时不可用，请稍后再试。", True) from exc

        return FamilySosEventListResponse(
            sos_events=[FamilySosEventResponse(**self._sos_response_data(row)) for row in rows]
        )

    async def acknowledge_family_sos_event(
        self,
        claims: dict[str, Any],
        sos_event_id: str,
    ) -> FamilySosEventResponse:
        family_sub, _family_display_name = self._family_context(claims)
        sos_event_id = sos_event_id.strip()
        if not sos_event_id:
            raise BlindLinkServiceError(400, "invalid_request", "缺少 SOS 事件标识。", False)

        try:
            row = await self._store.acknowledge_sos_event(family_sub, sos_event_id, datetime.now(UTC))
        except Exception as exc:
            raise BlindLinkServiceError(503, "sos_unavailable", "SOS 确认暂时不可用，请稍后再试。", True) from exc

        if row is None:
            raise BlindLinkServiceError(404, "sos_event_not_found", "未找到对应的 SOS 求助。", False)
        return FamilySosEventResponse(**self._sos_response_data(row))

    async def list_family_blind_users(self, claims: dict[str, Any]) -> FamilyBlindUserListResponse:
        family_sub, _family_display_name = self._family_context(claims)
        try:
            rows = await self._store.list_family_blind_users(family_sub)
        except Exception as exc:
            raise BlindLinkServiceError(503, "location_unavailable", "定位服务暂时不可用，请稍后再试。", True) from exc
        return FamilyBlindUserListResponse(blind_users=[self._to_family_user_summary(row) for row in rows])

    async def get_family_blind_user(self, claims: dict[str, Any], blind_user_id: str) -> FamilyBlindUserSummary:
        family_sub, _family_display_name = self._family_context(claims)
        blind_user_id = blind_user_id.strip()
        if not blind_user_id:
            raise BlindLinkServiceError(400, "invalid_request", "缺少盲人用户标识。", False)

        try:
            row = await self._store.get_family_blind_user(family_sub, blind_user_id)
        except Exception as exc:
            raise BlindLinkServiceError(503, "location_unavailable", "定位服务暂时不可用，请稍后再试。", True) from exc

        if row is None:
            raise BlindLinkServiceError(404, "blind_user_not_found", "未找到对应的盲人用户。", False)
        return self._to_family_user_summary(row)

    async def get_family_blind_user_location(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
    ) -> FamilyBlindUserLocationResponse:
        blind_user = await self.get_family_blind_user(claims, blind_user_id)
        return FamilyBlindUserLocationResponse(
            blind_user_id=blind_user.blind_user_id,
            blind_user_name=blind_user.blind_user_name,
            latest_location=blind_user.latest_location,
        )

    async def get_family_blind_user_map(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
    ) -> FamilyBlindUserMapResponse:
        blind_user = await self.get_family_blind_user(claims, blind_user_id)
        return FamilyBlindUserMapResponse(
            blind_user_id=blind_user.blind_user_id,
            blind_user_name=blind_user.blind_user_name,
            refresh_interval_seconds=FAMILY_LOCATION_POLL_INTERVAL_SECONDS,
            stale_after_seconds=FAMILY_LOCATION_STALE_AFTER_SECONDS,
            latest_location=blind_user.latest_location,
            route_history=[],
            geofences=[],
        )

    async def get_family_blind_user_route_history(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
        *,
        hours: int = 24,
        limit: int = 500,
    ) -> FamilyBlindUserRouteHistoryResponse:
        blind_user = await self.get_family_blind_user(claims, blind_user_id)
        safe_hours = max(1, min(hours, 168))
        safe_limit = max(1, min(limit, 2000))
        since = datetime.now(UTC) - timedelta(hours=safe_hours)
        try:
            rows = await self._store.list_location_history(blind_user.blind_user_id, since, safe_limit)
        except Exception as exc:
            raise BlindLinkServiceError(503, "location_unavailable", "历史轨迹暂时不可用，请稍后再试。", True) from exc
        return FamilyBlindUserRouteHistoryResponse(
            blind_user_id=blind_user.blind_user_id,
            blind_user_name=blind_user.blind_user_name,
            locations=[self._to_location_snapshot(row) for row in rows],
        )

    async def list_family_blind_user_geofences(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
    ) -> FamilyBlindUserGeofenceListResponse:
        family_sub, _family_display_name = self._family_context(claims)
        await self.get_family_blind_user(claims, blind_user_id)
        try:
            rows = await self._store.list_geofences(family_sub, blind_user_id)
        except Exception as exc:
            raise BlindLinkServiceError(503, "geofence_unavailable", "安全区域暂时不可用，请稍后再试。", True) from exc
        return FamilyBlindUserGeofenceListResponse(geofences=[self._to_geofence_response(row) for row in rows])

    async def create_family_blind_user_geofence(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
        payload: FamilyBlindUserGeofenceCreateRequest,
    ) -> FamilyBlindUserGeofenceResponse:
        family_sub, _family_display_name = self._family_context(claims)
        await self.get_family_blind_user(claims, blind_user_id)
        label = payload.label.strip()
        if not label:
            raise BlindLinkServiceError(400, "invalid_request", "安全区域名称不能为空。", False)
        if len(label) > 80:
            raise BlindLinkServiceError(400, "invalid_request", "安全区域名称太长，请缩短后重试。", False)
        now = datetime.now(UTC)
        try:
            row = await self._store.create_geofence(
                geofence_id=self._generate_id("geofence"),
                family_sub=family_sub,
                blind_user_id=blind_user_id,
                label=label,
                latitude=payload.latitude,
                longitude=payload.longitude,
                radius_meters=payload.radius_meters,
                enabled=payload.enabled,
                now=now,
            )
        except Exception as exc:
            raise BlindLinkServiceError(503, "geofence_unavailable", "安全区域保存失败，请稍后再试。", True) from exc
        return self._to_geofence_response(row)

    async def delete_family_blind_user_geofence(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
        geofence_id: str,
    ) -> FamilyBlindUserGeofenceDeleteResponse:
        family_sub, _family_display_name = self._family_context(claims)
        await self.get_family_blind_user(claims, blind_user_id)
        try:
            deleted = await self._store.delete_geofence(family_sub, blind_user_id, geofence_id.strip())
        except Exception as exc:
            raise BlindLinkServiceError(503, "geofence_unavailable", "安全区域删除失败，请稍后再试。", True) from exc
        if not deleted:
            raise BlindLinkServiceError(404, "geofence_not_found", "未找到对应的安全区域。", False)
        return FamilyBlindUserGeofenceDeleteResponse(geofence_id=geofence_id, deleted=True)

    async def delete_family_blind_user(
        self,
        claims: dict[str, Any],
        blind_user_id: str,
    ) -> FamilyBlindUserDeleteResponse:
        family_sub, _family_display_name = self._family_context(claims)
        blind_user_id = blind_user_id.strip()
        if not blind_user_id:
            raise BlindLinkServiceError(400, "invalid_request", "缺少盲人用户标识。", False)

        try:
            deleted = await self._store.delete_family_blind_user(family_sub, blind_user_id)
        except Exception as exc:
            raise BlindLinkServiceError(503, "blind_link_unavailable", "删除绑定关系失败，请稍后再试。", True) from exc

        if not deleted:
            raise BlindLinkServiceError(404, "blind_user_not_found", "未找到对应的盲人用户。", False)

        return FamilyBlindUserDeleteResponse(blind_user_id=blind_user_id, deleted=True)

    def _family_context(self, claims: dict[str, Any]) -> tuple[str, str | None]:
        family_sub = str(claims.get("sub") or "").strip()
        if not family_sub:
            raise BlindLinkServiceError(401, "invalid_token", "登录态无效，请重新登录。", False)

        family_display_name = self._first_non_empty(
            claims.get("name"),
            claims.get("preferred_username"),
            claims.get("email"),
        )
        return family_sub, family_display_name

    def _family_email(self, claims: dict[str, Any]) -> str | None:
        email = self._first_non_empty(claims.get("email"))
        return email

    def _family_name(self, claims: dict[str, Any]) -> str | None:
        name = self._first_non_empty(claims.get("name"), claims.get("preferred_username"))
        return name

    async def _require_family_profile(self, family_sub: str) -> dict[str, Any]:
        try:
            profile = await self._store.get_family_profile(family_sub)
        except Exception as exc:
            raise BlindLinkServiceError(503, "family_profile_unavailable", "家属资料服务暂时不可用，请稍后再试。", True) from exc

        if profile is None:
            raise BlindLinkServiceError(409, "family_profile_incomplete", "请先完善家属基本信息后再继续绑定盲人。", False)
        return profile

    def _to_family_profile_response(self, row: dict[str, Any]) -> FamilyProfileResponse:
        return FamilyProfileResponse(
            family_sub=row["family_sub"],
            email=row["email"],
            phone=row["phone"],
            name=row["name"],
            profile_completed=True,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _to_family_user_summary(self, row: dict[str, Any]) -> FamilyBlindUserSummary:
        latest_location = None
        if row.get("location_latitude") is not None and row.get("location_longitude") is not None:
            latest_location = BlindLocationSnapshot(
                latitude=float(row["location_latitude"]),
                longitude=float(row["location_longitude"]),
                accuracy_meters=self._optional_float(row.get("location_accuracy_meters")),
                altitude_meters=self._optional_float(row.get("location_altitude_meters")),
                speed_mps=self._optional_float(row.get("location_speed_mps")),
                heading_degrees=self._optional_float(row.get("location_heading_degrees")),
                provider=row.get("location_provider"),
                battery_level=self._optional_float(row.get("location_battery_level")),
                is_charging=row.get("location_is_charging"),
                captured_at=row["location_captured_at"],
                updated_at=row["location_updated_at"],
            )

        return FamilyBlindUserSummary(
            blind_user_id=row["blind_user_id"],
            blind_user_name=row["blind_user_name"],
            device_label=row.get("device_label"),
            linked_at=row["linked_at"],
            last_seen_at=row.get("last_seen_at"),
            last_location_at=row.get("last_location_at"),
            latest_location=latest_location,
        )

    def _to_location_snapshot(self, row: dict[str, Any]) -> BlindLocationSnapshot:
        return BlindLocationSnapshot(
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            accuracy_meters=self._optional_float(row.get("accuracy_meters")),
            altitude_meters=self._optional_float(row.get("altitude_meters")),
            speed_mps=self._optional_float(row.get("speed_mps")),
            heading_degrees=self._optional_float(row.get("heading_degrees")),
            provider=row.get("provider"),
            battery_level=self._optional_float(row.get("battery_level")),
            is_charging=row.get("is_charging"),
            captured_at=row["captured_at"],
            updated_at=row["updated_at"],
        )

    def _to_geofence_response(self, row: dict[str, Any]) -> FamilyBlindUserGeofenceResponse:
        return FamilyBlindUserGeofenceResponse(
            geofence_id=row["geofence_id"],
            blind_user_id=row["blind_user_id"],
            label=row["label"],
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            radius_meters=float(row["radius_meters"]),
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _sos_response_data(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "sos_event_id": row["sos_event_id"],
            "blind_user_id": row["blind_user_id"],
            "blind_user_name": row["blind_user_name"],
            "family_display_name": row.get("family_display_name"),
            "status": row["status"],
            "message": row.get("message"),
            "latitude": self._optional_float(row.get("latitude")),
            "longitude": self._optional_float(row.get("longitude")),
            "accuracy_meters": self._optional_float(row.get("accuracy_meters")),
            "battery_level": self._optional_float(row.get("battery_level")),
            "is_charging": row.get("is_charging"),
            "created_at": row["created_at"],
            "acknowledged_at": row.get("acknowledged_at"),
            "email_sent_at": row.get("email_sent_at"),
            "email_error": row.get("email_error"),
            "updated_at": row["updated_at"],
        }

    async def _send_sos_record_email(self, row: dict[str, Any], blind_user: dict[str, Any]) -> dict[str, Any]:
        try:
            profile = await self._store.get_family_profile(blind_user["family_sub"])
            family_email = str(profile.get("email") if profile else "").strip()
            if not family_email:
                return row

            await self._email_service.send_sos_record(
                to_email=family_email,
                blind_user_name=blind_user["blind_user_name"],
                created_at=row["created_at"].astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
                latitude=self._optional_float(row.get("latitude")),
                longitude=self._optional_float(row.get("longitude")),
                accuracy_meters=self._optional_float(row.get("accuracy_meters")),
                battery_level=self._optional_float(row.get("battery_level")),
                is_charging=row.get("is_charging"),
            )
            updated = await self._store.update_sos_email_status(
                row["sos_event_id"],
                email_sent_at=datetime.now(UTC),
                email_error=None,
                updated_at=datetime.now(UTC),
            )
            return updated or row
        except EmailDeliveryError:
            updated = await self._store.update_sos_email_status(
                row["sos_event_id"],
                email_sent_at=None,
                email_error="email_delivery_failed",
                updated_at=datetime.now(UTC),
            )
            return updated or row
        except Exception:
            return row

    def _distance_meters(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        radius = 6371000.0
        p1 = math.radians(lat1)
        p2 = math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    def _generate_authorization_code(self) -> str:
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(BLIND_LINK_CODE_LENGTH))
        if BLIND_LINK_CODE_LENGTH == 8:
            return f"{raw[:4]}-{raw[4:]}"
        return raw

    def _normalize_code(self, code: str) -> str:
        return "".join(character for character in code.upper() if character.isalnum())

    def _hash_text(self, value: str) -> str:
        return sha256(value.encode("utf-8")).hexdigest()

    def _generate_id(self, prefix: str) -> str:
        return f"{prefix}_{uuid4().hex}"

    def _first_non_empty(self, *values: Any) -> str | None:
        for value in values:
            text = str(value or "").strip()
            if text:
                return text
        return None

    def _optional_float(self, value: Any) -> float | None:
        if value is None:
            return None
        return float(value)

    def _is_unique_violation(self, exc: Exception) -> bool:
        return isinstance(exc, UniqueViolationError)
