from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class AssistantSessionCreateRequest(BaseModel):
    mode: str
    client: str
    locale: str

    @field_validator("mode")
    @classmethod
    def validate_mode(cls, value: str) -> str:
        return value.strip()


class AssistantCapabilities(BaseModel):
    text_chat: bool
    speech_to_text: bool
    text_to_speech: bool


class AssistantSessionCreateResponse(BaseModel):
    session_id: str
    created_at: datetime
    expires_in: int
    mode: str
    locale: str
    greeting: str
    capabilities: AssistantCapabilities


class AssistantChatRequest(BaseModel):
    session_id: str
    message: str
    input_type: str
    mode: str
    expect_voice_friendly: bool

    @field_validator("session_id", "input_type", "mode")
    @classmethod
    def trim_required_fields(cls, value: str) -> str:
        return value.strip()

    @field_validator("message")
    @classmethod
    def trim_message(cls, value: str) -> str:
        return value.strip()


class AssistantMessageResponse(BaseModel):
    id: str
    role: str
    text: str
    created_at: datetime


class AssistantUsageResponse(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class AssistantChatResponse(BaseModel):
    session_id: str
    assistant_message: AssistantMessageResponse
    suggestions: list[str] | None = None
    usage: AssistantUsageResponse | None = None
    trace_id: str


class AssistantSpeechToTextResponse(BaseModel):
    session_id: str
    transcript: str
    duration_ms: int
    detected_locale: str
    trace_id: str


class AssistantTextToSpeechRequest(BaseModel):
    session_id: str
    text: str
    voice: str | None = None
    format: str
    speaking_rate: float | None = 1.0

    @field_validator("session_id", "text", "format")
    @classmethod
    def trim_values(cls, value: str) -> str:
        return value.strip()


class AssistantErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool


class AssistantErrorResponse(BaseModel):
    detail: AssistantErrorDetail | str | dict[str, Any]
