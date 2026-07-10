from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class BlindLinkErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool


class BlindLinkErrorResponse(BaseModel):
    detail: BlindLinkErrorDetail


class FamilyBlindLinkCodeCreateRequest(BaseModel):
    blind_user_name: str

    @field_validator("blind_user_name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        return value.strip()


class FamilyBlindLinkCodeCreateResponse(BaseModel):
    authorization_code: str
    blind_user_name: str
    expires_at: datetime
    expires_in: int


class FamilyProfileUpsertRequest(BaseModel):
    email: str
    phone: str
    name: str

    @field_validator("email", "phone", "name")
    @classmethod
    def trim_required_text(cls, value: str) -> str:
        return value.strip()


class FamilyProfileResponse(BaseModel):
    family_sub: str
    email: str
    phone: str
    name: str
    profile_completed: bool
    created_at: datetime
    updated_at: datetime


class FamilyProfileBootstrapResponse(BaseModel):
    profile_completed: bool
    suggested_email: str | None = None
    suggested_name: str | None = None
    profile: FamilyProfileResponse | None = None


class BlindLinkAuthorizeRequest(BaseModel):
    authorization_code: str
    device_label: str | None = None

    @field_validator("authorization_code")
    @classmethod
    def trim_code(cls, value: str) -> str:
        return value.strip()

    @field_validator("device_label")
    @classmethod
    def trim_device_label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class BlindLinkAuthorizeResponse(BaseModel):
    blind_user_id: str
    blind_user_name: str
    family_display_name: str | None = None
    linked_at: datetime
    blind_access_token: str
    token_type: str = "Bearer"
    device_label: str | None = None


class BlindIdentityResponse(BaseModel):
    blind_user_id: str
    blind_user_name: str
    family_display_name: str | None = None
    family_phone: str | None = None
    device_label: str | None = None
    linked_at: datetime
    last_seen_at: datetime | None = None
    last_location_at: datetime | None = None


class BlindLocationSnapshot(BaseModel):
    latitude: float
    longitude: float
    accuracy_meters: float | None = None
    altitude_meters: float | None = None
    speed_mps: float | None = None
    heading_degrees: float | None = None
    provider: str | None = None
    battery_level: float | None = None
    is_charging: bool | None = None
    captured_at: datetime
    updated_at: datetime


class FamilyBlindUserSummary(BaseModel):
    blind_user_id: str
    blind_user_name: str
    device_label: str | None = None
    linked_at: datetime
    last_seen_at: datetime | None = None
    last_location_at: datetime | None = None
    latest_location: BlindLocationSnapshot | None = None


class FamilyBlindUserListResponse(BaseModel):
    blind_users: list[FamilyBlindUserSummary]


class FamilyBlindUserLocationResponse(BaseModel):
    blind_user_id: str
    blind_user_name: str
    latest_location: BlindLocationSnapshot | None = None


class FamilyBlindUserMapResponse(BaseModel):
    blind_user_id: str
    blind_user_name: str
    refresh_interval_seconds: int
    stale_after_seconds: int
    latest_location: BlindLocationSnapshot | None = None
    route_history: list[BlindLocationSnapshot] = Field(default_factory=list)
    geofences: list["FamilyBlindUserGeofenceResponse"] = Field(default_factory=list)


class FamilyBlindUserDeleteResponse(BaseModel):
    blind_user_id: str
    deleted: bool


class BlindFamilyCallResponse(BaseModel):
    blind_user_id: str
    family_display_name: str | None = None
    family_phone: str
    tel_uri: str


class BlindLocationUpdateRequest(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_meters: float | None = Field(default=None, ge=0)
    altitude_meters: float | None = None
    speed_mps: float | None = Field(default=None, ge=0)
    heading_degrees: float | None = Field(default=None, ge=0, le=360)
    provider: str | None = None
    battery_level: float | None = Field(default=None, ge=0, le=1)
    is_charging: bool | None = None
    captured_at: datetime | None = None

    @field_validator("provider")
    @classmethod
    def trim_provider(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class BlindLocationUpdateResponse(BaseModel):
    blind_user_id: str
    recorded_at: datetime
    updated_at: datetime
    breached_geofences: list["FamilyBlindUserGeofenceResponse"] = Field(default_factory=list)


class BlindSosCreateRequest(BaseModel):
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy_meters: float | None = Field(default=None, ge=0)
    battery_level: float | None = Field(default=None, ge=0, le=1)
    is_charging: bool | None = None
    message: str | None = None

    @field_validator("message")
    @classmethod
    def trim_message(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class FamilySosEventResponse(BaseModel):
    sos_event_id: str
    blind_user_id: str
    blind_user_name: str
    family_display_name: str | None = None
    status: str
    message: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    accuracy_meters: float | None = None
    battery_level: float | None = None
    is_charging: bool | None = None
    created_at: datetime
    acknowledged_at: datetime | None = None
    email_sent_at: datetime | None = None
    email_error: str | None = None
    updated_at: datetime


class BlindSosCreateResponse(FamilySosEventResponse):
    pass


class FamilySosEventListResponse(BaseModel):
    sos_events: list[FamilySosEventResponse]


class FamilyBlindUserRouteHistoryResponse(BaseModel):
    blind_user_id: str
    blind_user_name: str
    locations: list[BlindLocationSnapshot]


class FamilyBlindUserGeofenceCreateRequest(BaseModel):
    label: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_meters: float = Field(ge=25, le=10000)
    enabled: bool = True

    @field_validator("label")
    @classmethod
    def trim_label(cls, value: str) -> str:
        return value.strip()


class FamilyBlindUserGeofenceResponse(BaseModel):
    geofence_id: str
    blind_user_id: str
    label: str
    latitude: float
    longitude: float
    radius_meters: float
    enabled: bool
    created_at: datetime
    updated_at: datetime


class FamilyBlindUserGeofenceListResponse(BaseModel):
    geofences: list[FamilyBlindUserGeofenceResponse]


class FamilyBlindUserGeofenceDeleteResponse(BaseModel):
    geofence_id: str
    deleted: bool


FamilyBlindUserMapResponse.model_rebuild()
BlindLocationUpdateResponse.model_rebuild()
