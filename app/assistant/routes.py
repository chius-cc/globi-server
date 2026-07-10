from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response

from app.assistant.schemas import (
    AssistantChatResponse,
    AssistantChatRequest,
    AssistantErrorResponse,
    AssistantSessionCreateRequest,
    AssistantSessionCreateResponse,
    AssistantSpeechToTextResponse,
    AssistantTextToSpeechRequest,
)
from app.assistant.service import AssistantService, AssistantServiceError, get_request_identifier
from app.core.config import ASSISTANT_AUDIO_MAX_BYTES

router = APIRouter()


def _service(request: Request) -> AssistantService:
    redis_client = getattr(request.app.state, "redis", None)
    if redis_client is None:
        raise AssistantServiceError(503, "assistant_unavailable", "语音助手暂时不可用，请稍后再试。", True)
    return AssistantService(redis_client)


def _error_response(exc: AssistantServiceError) -> JSONResponse:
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
    "/api/assistant/sessions",
    response_model=AssistantSessionCreateResponse,
    responses={400: {"model": AssistantErrorResponse}, 429: {"model": AssistantErrorResponse}, 503: {"model": AssistantErrorResponse}},
)
async def create_session(payload: AssistantSessionCreateRequest, request: Request):
    try:
        service = _service(request)
        identifier = get_request_identifier(request)
        return await service.create_session(payload, identifier)
    except AssistantServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/assistant/chat",
    response_model=AssistantChatResponse,
    responses={400: {"model": AssistantErrorResponse}, 404: {"model": AssistantErrorResponse}, 413: {"model": AssistantErrorResponse}, 429: {"model": AssistantErrorResponse}, 503: {"model": AssistantErrorResponse}},
)
async def chat(payload: AssistantChatRequest, request: Request):
    try:
        service = _service(request)
        identifier = get_request_identifier(request)
        return await service.chat(payload, identifier)
    except AssistantServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/assistant/speech-to-text",
    response_model=AssistantSpeechToTextResponse,
    responses={400: {"model": AssistantErrorResponse}, 404: {"model": AssistantErrorResponse}, 413: {"model": AssistantErrorResponse}, 429: {"model": AssistantErrorResponse}, 503: {"model": AssistantErrorResponse}},
)
async def speech_to_text(
    request: Request,
    session_id: str = Form(...),
    mode: str = Form(...),
    locale: str = Form(default="zh-CN"),
    audio_format: str = Form(...),
    audio: UploadFile = File(...),
):
    try:
        service = _service(request)
        identifier = get_request_identifier(request)
        chunks: list[bytes] = []
        total_bytes = 0
        while chunk := await audio.read(1024 * 1024):
            total_bytes += len(chunk)
            if total_bytes > ASSISTANT_AUDIO_MAX_BYTES:
                raise AssistantServiceError(413, "audio_too_large", "语音文件过大，请缩短录音后重试。", False)
            chunks.append(chunk)
        audio_bytes = b"".join(chunks)
        return await service.speech_to_text(
            session_id=session_id,
            mode=mode,
            locale=locale,
            audio_format=audio_format,
            audio_bytes=audio_bytes,
            identifier=identifier,
        )
    except AssistantServiceError as exc:
        return _error_response(exc)


@router.post(
    "/api/assistant/text-to-speech",
    responses={400: {"model": AssistantErrorResponse}, 404: {"model": AssistantErrorResponse}, 413: {"model": AssistantErrorResponse}, 429: {"model": AssistantErrorResponse}, 503: {"model": AssistantErrorResponse}},
)
async def text_to_speech(payload: AssistantTextToSpeechRequest, request: Request):
    try:
        service = _service(request)
        identifier = get_request_identifier(request)
        audio_bytes, content_type, headers = await service.text_to_speech(payload, identifier)
        return Response(content=audio_bytes, media_type=content_type, headers=headers)
    except AssistantServiceError as exc:
        return _error_response(exc)
