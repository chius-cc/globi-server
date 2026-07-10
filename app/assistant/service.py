import asyncio
import logging
from io import BytesIO
import mimetypes
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlparse
from uuid import uuid4

import dashscope
import httpx
from dashscope.audio.tts_v2 import AudioFormat, SpeechSynthesizer
from fastapi import Request
from minio import Minio
from redis.asyncio import Redis

from app.assistant.schemas import (
    AssistantCapabilities,
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantMessageResponse,
    AssistantSessionCreateRequest,
    AssistantSessionCreateResponse,
    AssistantSpeechToTextResponse,
    AssistantTextToSpeechRequest,
    AssistantUsageResponse,
)
from app.assistant.session_store import AssistantSessionStore
from app.core.config import (
    ASSISTANT_AUDIO_MAX_BYTES,
    ASSISTANT_CHAT_LIMIT_PER_WINDOW,
    ASSISTANT_MESSAGE_MAX_LENGTH,
    ASSISTANT_RATE_LIMIT_WINDOW_SECONDS,
    ASSISTANT_SESSION_HISTORY_LIMIT,
    ASSISTANT_SESSION_LIMIT_PER_WINDOW,
    ASSISTANT_SESSION_TTL_SECONDS,
    ASSISTANT_STT_LIMIT_PER_WINDOW,
    ASSISTANT_TTS_LIMIT_PER_WINDOW,
    ASSISTANT_TTS_TEXT_MAX_LENGTH,
    DASHSCOPE_API_KEY,
    DASHSCOPE_AUDIO_BASE_URL,
    DASHSCOPE_BASE_URL,
    DASHSCOPE_CHAT_MAX_TOKENS,
    DASHSCOPE_CHAT_MODEL,
    DASHSCOPE_CHAT_TEMPERATURE,
    DASHSCOPE_CHAT_TIMEOUT_SECONDS,
    DEEPSEEK_API_KEY,
    DEEPSEEK_BASE_URL,
    DEEPSEEK_MAX_TOKENS,
    DEEPSEEK_MODEL,
    DEEPSEEK_TEMPERATURE,
    DEEPSEEK_TIMEOUT_SECONDS,
    DASHSCOPE_STT_MODEL,
    DASHSCOPE_STT_POLL_INTERVAL_SECONDS,
    DASHSCOPE_STT_POLL_TIMEOUT_SECONDS,
    DASHSCOPE_STT_SUBMIT_TIMEOUT_SECONDS,
    DASHSCOPE_TTS_MODEL,
    DASHSCOPE_TTS_TIMEOUT_SECONDS,
    DASHSCOPE_TTS_VOICE,
    DASHSCOPE_TTS_WEBSOCKET_URL,
    MINIO_ACCESS_KEY,
    MINIO_AUDIO_PREFIX,
    MINIO_BUCKET,
    MINIO_ENDPOINT,
    MINIO_PRESIGNED_URL_EXPIRES_SECONDS,
    MINIO_PUBLIC_BASE_URL,
    MINIO_SECRET_KEY,
    MINIO_SECURE,
    is_dashscope_configured,
    is_deepseek_configured,
    is_minio_configured,
)
from app.core.request import get_client_ip

VOICE_FRIENDLY_SYSTEM_PROMPT = (
    "你是面向盲人模式的中文 AI 助手。"
    "回答必须适合语音朗读。"
    "使用简体中文。"
    "先说结论，再说建议。"
    "优先短句。"
    "常规情况下控制在 1 到 3 句。"
    "常规情况下控制在 120 个汉字以内。"
    "不要使用 Markdown、表格、代码块、emoji。"
    "如果问题复杂，先给最关键的一句，再补一两句可执行建议。"
    "如果涉及出行、安全、医疗、财务等高风险内容，要谨慎，并在不确定时建议联系家属或专业人员。"
)

logger = logging.getLogger(__name__)


if DASHSCOPE_API_KEY:
    dashscope.api_key = DASHSCOPE_API_KEY
if DASHSCOPE_TTS_WEBSOCKET_URL:
    dashscope.base_websocket_api_url = DASHSCOPE_TTS_WEBSOCKET_URL


class AssistantServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str, retryable: bool):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable


class AssistantService:
    def __init__(self, redis_client: Redis):
        self._redis = redis_client
        self._store = AssistantSessionStore(redis_client)

    async def create_session(self, payload: AssistantSessionCreateRequest, identifier: str) -> AssistantSessionCreateResponse:
        self._validate_session_request(payload)
        await self._enforce_rate_limit(identifier, "sessions", ASSISTANT_SESSION_LIMIT_PER_WINDOW)

        session_id = self._generate_id("asst_sess")
        session = await self._store.create_session(
            session_id=session_id,
            mode=payload.mode,
            client=payload.client,
            locale=payload.locale,
        )

        return AssistantSessionCreateResponse(
            session_id=session_id,
            created_at=self._parse_iso(session["created_at"]),
            expires_in=ASSISTANT_SESSION_TTL_SECONDS,
            mode=payload.mode,
            locale=payload.locale,
            greeting="你好，我是 Globi 助手。你可以直接问我问题。",
            capabilities=AssistantCapabilities(
                text_chat=is_dashscope_configured() or is_deepseek_configured(),
                speech_to_text=is_dashscope_configured(),
                text_to_speech=is_dashscope_configured() and bool(DASHSCOPE_TTS_VOICE),
            ),
        )

    async def chat(self, payload: AssistantChatRequest, identifier: str) -> AssistantChatResponse:
        await self._enforce_rate_limit(identifier, "chat", ASSISTANT_CHAT_LIMIT_PER_WINDOW)
        self._validate_chat_request(payload)
        self._ensure_chat_available()

        session = await self._store.get_session(payload.session_id)
        if session is None:
            if await self._store.was_session_seen(payload.session_id):
                raise AssistantServiceError(410, "session_expired", "会话已过期，请重新开始。", True)
            raise AssistantServiceError(404, "session_not_found", "会话不存在，请重新开始。", True)

        if session.get("mode") != payload.mode:
            raise AssistantServiceError(400, "invalid_request", "会话模式不匹配，请重新开始。", False)

        user_message = {
            "id": self._generate_id("msg"),
            "role": "user",
            "text": payload.message,
            "created_at": self._now_iso(),
        }
        session = await self._store.append_message(payload.session_id, user_message)
        if session is None:
            raise AssistantServiceError(410, "session_expired", "会话已过期，请重新开始。", True)

        assistant_text, usage, trace_id = await self._generate_reply(session)
        if not assistant_text:
            raise AssistantServiceError(503, "model_unavailable", "语音助手暂时不可用，请稍后再试。", True)

        assistant_message = {
            "id": self._generate_id("msg"),
            "role": "assistant",
            "text": assistant_text,
            "created_at": self._now_iso(),
        }
        await self._store.append_message(payload.session_id, assistant_message)

        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)

        try:
            today = datetime.now(UTC).strftime("%Y%m%d")
            await self._redis.incr(f"stats:daily:{today}:chat")
        except Exception:
            pass

        return AssistantChatResponse(
            session_id=payload.session_id,
            assistant_message=AssistantMessageResponse(
                id=assistant_message["id"],
                role="assistant",
                text=assistant_text,
                created_at=self._parse_iso(assistant_message["created_at"]),
            ),
            suggestions=self._build_suggestions(payload.message),
            usage=AssistantUsageResponse(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=int(usage.get("total_tokens") or (prompt_tokens + completion_tokens)),
            ),
            trace_id=trace_id,
        )

    async def speech_to_text(
        self,
        session_id: str,
        mode: str,
        locale: str,
        audio_format: str,
        audio_bytes: bytes,
        identifier: str,
    ) -> AssistantSpeechToTextResponse:
        await self._enforce_rate_limit(identifier, "speech_to_text", ASSISTANT_STT_LIMIT_PER_WINDOW)
        self._ensure_dashscope_available(for_tts=False)

        normalized_session_id = session_id.strip()
        session = await self._store.get_session(normalized_session_id)
        if session is None:
            if await self._store.was_session_seen(normalized_session_id):
                raise AssistantServiceError(410, "session_expired", "会话已过期，请重新开始。", True)
            raise AssistantServiceError(404, "session_not_found", "会话不存在，请重新开始。", True)

        if mode.strip() != "blind":
            raise AssistantServiceError(400, "invalid_request", "当前仅支持盲人模式语音助手。", False)

        normalized_format = audio_format.strip().lower()
        if not normalized_format:
            raise AssistantServiceError(400, "invalid_request", "缺少音频格式。", False)

        if not audio_bytes:
            raise AssistantServiceError(400, "invalid_request", "音频不能为空。", False)

        if len(audio_bytes) > ASSISTANT_AUDIO_MAX_BYTES:
            raise AssistantServiceError(413, "invalid_request", "音频太大，请缩短后重试。", False)

        import tempfile
        import os

        # Save audio bytes to a temp file
        with tempfile.NamedTemporaryFile(suffix=f".{normalized_format}", delete=False) as temp_file:
            temp_file.write(audio_bytes)
            temp_path = temp_file.name

        model_name = (DASHSCOPE_STT_MODEL or "").strip().lower()
        try:
            if "qwen3-asr" in model_name or "qwen-asr" in model_name:
                transcript, duration_ms, trace_id = await self._transcribe_multimodal_sdk(temp_path, locale)
            else:
                task_id, trace_id = await self._submit_stt_task_sdk(temp_path, locale)
                task_result = await self._poll_stt_task_sdk(task_id)
                transcript, duration_ms = await self._read_stt_transcript(task_result)
        finally:
            try:
                os.unlink(temp_path)
            except Exception:
                pass

        if not transcript:
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别失败，请再试一次。", True)

        try:
            today = datetime.now(UTC).strftime("%Y%m%d")
            await self._redis.incr(f"stats:daily:{today}:stt")
        except Exception:
            pass

        return AssistantSpeechToTextResponse(
            session_id=normalized_session_id,
            transcript=transcript,
            duration_ms=duration_ms,
            detected_locale=locale or "zh-CN",
            trace_id=trace_id,
        )

    async def text_to_speech(
        self,
        payload: AssistantTextToSpeechRequest,
        identifier: str,
    ) -> tuple[bytes, str, dict[str, str]]:
        await self._enforce_rate_limit(identifier, "text_to_speech", ASSISTANT_TTS_LIMIT_PER_WINDOW)
        self._ensure_dashscope_available(for_tts=True)

        session = await self._store.get_session(payload.session_id)
        if session is None:
            if await self._store.was_session_seen(payload.session_id):
                raise AssistantServiceError(410, "session_expired", "会话已过期，请重新开始。", True)
            raise AssistantServiceError(404, "session_not_found", "会话不存在，请重新开始。", True)

        if not payload.text:
            raise AssistantServiceError(400, "invalid_request", "朗读文本不能为空。", False)

        if len(payload.text) > ASSISTANT_TTS_TEXT_MAX_LENGTH:
            raise AssistantServiceError(413, "invalid_request", "朗读文本太长，请缩短后重试。", False)

        normalized_format = payload.format.lower()
        if normalized_format not in {"wav", "mp3"}:
            raise AssistantServiceError(400, "invalid_request", "当前仅支持 wav 或 mp3 格式语音播报。", False)

        speaking_rate = 1.0 if payload.speaking_rate is None else float(payload.speaking_rate)
        if not 0.5 <= speaking_rate <= 2.0:
            raise AssistantServiceError(400, "invalid_request", "语速范围应在 0.5 到 2.0 之间。", False)

        voice = (payload.voice or "").strip()
        model_name = (DASHSCOPE_TTS_MODEL or "").strip().lower()

        if "qwen-tts" in model_name or "qwen3-tts" in model_name:
            supported_qwen_voices = {"cherry", "bella", "sunny"}
            if not voice or voice.lower() not in supported_qwen_voices:
                voice = (DASHSCOPE_TTS_VOICE or "Cherry").strip()
        else:
            if not voice:
                voice = (DASHSCOPE_TTS_VOICE or "").strip()
        if not voice:
            raise AssistantServiceError(503, "tts_failed", "语音播报暂未配置完成，请稍后再试。", False)

        audio_bytes, content_type, trace_id = await self._synthesize_speech(
            text=payload.text,
            voice=voice,
            audio_format=normalized_format,
            speaking_rate=speaking_rate,
        )

        try:
            today = datetime.now(UTC).strftime("%Y%m%d")
            await self._redis.incr(f"stats:daily:{today}:tts")
        except Exception:
            pass

        return audio_bytes, content_type, {"X-Trace-Id": trace_id}

    async def _generate_reply(self, session: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        messages = [{"role": "system", "content": VOICE_FRIENDLY_SYSTEM_PROMPT}]
        for item in session.get("messages", [])[-ASSISTANT_SESSION_HISTORY_LIMIT:]:
            role = item.get("role")
            text = (item.get("text") or "").strip()
            if role in {"user", "assistant"} and text:
                messages.append({"role": role, "content": text})

        if not is_dashscope_configured():
            return await self._generate_deepseek_reply(messages)

        try:
            response = await self._post_chat_completion(
                base_url=DASHSCOPE_BASE_URL,
                api_key=DASHSCOPE_API_KEY or "",
                model=DASHSCOPE_CHAT_MODEL,
                messages=messages,
                timeout=DASHSCOPE_CHAT_TIMEOUT_SECONDS,
                temperature=DASHSCOPE_CHAT_TEMPERATURE,
                max_tokens=DASHSCOPE_CHAT_MAX_TOKENS,
            )
        except httpx.TimeoutException as exc:
            if is_deepseek_configured():
                return await self._generate_deepseek_reply(messages)
            raise AssistantServiceError(504, "model_timeout", "语音助手响应较慢，请稍后再试。", True) from exc
        except httpx.HTTPError as exc:
            if is_deepseek_configured():
                return await self._generate_deepseek_reply(messages)
            raise AssistantServiceError(503, "model_unavailable", "语音助手暂时不可用，请稍后再试。", True) from exc

        if response.is_error:
            if response.status_code >= 500 and is_deepseek_configured():
                return await self._generate_deepseek_reply(messages)
            raise self._dashscope_error_from_response(response, default_code="model_unavailable")

        data = response.json()
        choices = data.get("choices") or []
        message = choices[0].get("message") if choices else None
        content = message.get("content") if isinstance(message, dict) else ""
        text = self._sanitize_reply(str(content or ""))
        return text, data.get("usage") or {}, str(data.get("id") or self._generate_id("trace"))

    async def _generate_deepseek_reply(self, messages: list[dict[str, str]]) -> tuple[str, dict[str, Any], str]:
        try:
            response = await self._post_chat_completion(
                base_url=DEEPSEEK_BASE_URL,
                api_key=DEEPSEEK_API_KEY or "",
                model=DEEPSEEK_MODEL,
                messages=messages,
                timeout=DEEPSEEK_TIMEOUT_SECONDS,
                temperature=DEEPSEEK_TEMPERATURE,
                max_tokens=DEEPSEEK_MAX_TOKENS,
            )
        except httpx.TimeoutException as exc:
            raise AssistantServiceError(504, "model_timeout", "语音助手响应较慢，请稍后再试。", True) from exc
        except httpx.HTTPError as exc:
            raise AssistantServiceError(503, "model_unavailable", "语音助手暂时不可用，请稍后再试。", True) from exc

        if response.is_error:
            raise self._dashscope_error_from_response(response, default_code="model_unavailable")

        data = response.json()
        choices = data.get("choices") or []
        message = choices[0].get("message") if choices else None
        content = message.get("content") if isinstance(message, dict) else ""
        text = self._sanitize_reply(str(content or ""))
        return text, data.get("usage") or {}, str(data.get("id") or self._generate_id("trace"))

    async def _post_chat_completion(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        timeout: float,
        temperature: float,
        max_tokens: int,
    ) -> httpx.Response:
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                },
            )

    async def _transcribe_multimodal_sdk(self, file_path: str, locale: str) -> tuple[str, int, str]:
        import dashscope

        def _call():
            return dashscope.MultiModalConversation.call(
                api_key=DASHSCOPE_API_KEY,
                model=DASHSCOPE_STT_MODEL,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"audio": f"file://{file_path}"}
                        ]
                    }
                ],
                result_format="message",
                asr_options={
                    "enable_lid": True,
                    "enable_itn": False
                }
            )

        try:
            response = await asyncio.to_thread(_call)
        except Exception as exc:
            logger.exception("DashScope multimodal STT failed")
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别失败，请稍后再试。", True) from exc

        if response.status_code != 200:
            logger.warning("DashScope Multimodal STT SDK error response: %s", response)
            raise AssistantServiceError(
                response.status_code,
                "speech_decode_failed",
                f"语音识别失败: {response.message or response.code}",
                True
            )

        # Parse robustly
        choices = []
        if hasattr(response, "output") and hasattr(response.output, "choices"):
            choices = response.output.choices or []
        elif isinstance(response, dict):
            choices = response.get("output", {}).get("choices") or []

        transcript = ""
        if choices:
            choice = choices[0]
            message = None
            if hasattr(choice, "message"):
                message = choice.message
            elif isinstance(choice, dict):
                message = choice.get("message")

            content = None
            if message is not None:
                if hasattr(message, "content"):
                    content = message.content
                elif isinstance(message, dict):
                    content = message.get("content")

            if isinstance(content, list) and len(content) > 0:
                item = content[0]
                if isinstance(item, dict):
                    transcript = item.get("text") or ""
                elif hasattr(item, "get"):
                    transcript = item.get("text") or ""
                elif hasattr(item, "text"):
                    transcript = item.text or ""
            elif isinstance(content, str):
                transcript = content

        trace_id = response.request_id or self._generate_id("trace")
        return transcript.strip(), 0, trace_id

    async def _submit_stt_task_sdk(self, file_path: str, locale: str) -> tuple[str, str]:
        from dashscope.audio.asr import Transcription
        language_hints = self._build_language_hints(locale)

        def _post():
            return Transcription.post(
                model=DASHSCOPE_STT_MODEL,
                file_urls=[f"file://{file_path}"],
                language_hints=language_hints,
                disfluency_removal_enabled=True,
            )

        try:
            response = await asyncio.to_thread(_post)
        except Exception as exc:
            logger.exception("DashScope STT submit failed via SDK")
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别提交失败，请稍后再试。", True) from exc

        if response.status_code != 200:
            logger.warning("DashScope STT SDK error response: %s", response)
            raise AssistantServiceError(
                response.status_code,
                "speech_decode_failed",
                f"语音识别失败: {response.message or response.code}",
                True
            )

        task_id = response.output.task_id
        return task_id, response.request_id

    async def _poll_stt_task_sdk(self, task_id: str) -> dict[str, Any]:
        from dashscope.audio.asr import Transcription
        deadline = asyncio.get_running_loop().time() + DASHSCOPE_STT_POLL_TIMEOUT_SECONDS

        def _get():
            return Transcription.get(task_id=task_id)

        while True:
            try:
                response = await asyncio.to_thread(_get)
            except Exception as exc:
                logger.exception("DashScope STT poll failed via SDK")
                raise AssistantServiceError(503, "model_unavailable", "语音识别查询失败，请稍后再试。", True) from exc

            if response.status_code != 200:
                logger.warning("DashScope STT SDK poll error response: %s", response)
                raise AssistantServiceError(
                    response.status_code,
                    "speech_decode_failed",
                    f"语音识别查询失败: {response.message or response.code}",
                    True
                )

            task_status = response.output.task_status
            if task_status == "SUCCEEDED":
                results_list = []
                for res in response.output.results:
                    results_list.append({
                        "subtask_status": res.subtask_status,
                        "transcription_url": res.transcription_url
                    })
                return {
                    "output": {
                        "results": results_list
                    }
                }

            if task_status in {"FAILED", "CANCELED"}:
                logger.warning("DashScope STT task failed or canceled: %s", response)
                raise AssistantServiceError(503, "speech_decode_failed", "语音识别失败，请再试一次。", True)

            if asyncio.get_running_loop().time() >= deadline:
                raise AssistantServiceError(504, "model_timeout", "语音识别超时，请稍后再试。", True)

            await asyncio.sleep(DASHSCOPE_STT_POLL_INTERVAL_SECONDS)

    async def _submit_stt_task(self, file_url: str, locale: str) -> tuple[str, str]:
        language_hints = self._build_language_hints(locale)

        try:
            async with httpx.AsyncClient(timeout=DASHSCOPE_STT_SUBMIT_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    f"{DASHSCOPE_AUDIO_BASE_URL}/services/audio/asr/transcription",
                    headers={
                        "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
                        "Content-Type": "application/json",
                        "X-DashScope-Async": "enable",
                    },
                    json={
                        "model": DASHSCOPE_STT_MODEL,
                        "input": {"file_urls": [file_url]},
                        "parameters": {
                            "language_hints": language_hints,
                            "disfluency_removal_enabled": True,
                        },
                    },
                )
        except httpx.TimeoutException as exc:
            raise AssistantServiceError(504, "model_timeout", "语音识别超时，请稍后再试。", True) from exc
        except httpx.HTTPError as exc:
            raise AssistantServiceError(503, "model_unavailable", "语音识别暂时不可用，请稍后再试。", True) from exc

        if response.is_error:
            raise self._dashscope_error_from_response(response, default_code="speech_decode_failed")

        data = response.json()
        output = data.get("output") or {}
        task_id = output.get("task_id")
        if not task_id:
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别任务创建失败，请稍后再试。", True)

        return str(task_id), str(data.get("request_id") or task_id)

    async def _poll_stt_task(self, task_id: str) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + DASHSCOPE_STT_POLL_TIMEOUT_SECONDS

        while True:
            try:
                async with httpx.AsyncClient(timeout=DASHSCOPE_STT_SUBMIT_TIMEOUT_SECONDS) as client:
                    response = await client.get(
                        f"{DASHSCOPE_AUDIO_BASE_URL}/tasks/{task_id}",
                        headers={"Authorization": f"Bearer {DASHSCOPE_API_KEY}"},
                    )
            except httpx.TimeoutException as exc:
                raise AssistantServiceError(504, "model_timeout", "语音识别超时，请稍后再试。", True) from exc
            except httpx.HTTPError as exc:
                raise AssistantServiceError(503, "model_unavailable", "语音识别暂时不可用，请稍后再试。", True) from exc

            if response.is_error:
                raise self._dashscope_error_from_response(response, default_code="speech_decode_failed")

            data = response.json()
            output = data.get("output") or {}
            task_status = output.get("task_status")

            if task_status == "SUCCEEDED":
                return data

            if task_status in {"FAILED", "CANCELED"}:
                raise AssistantServiceError(503, "speech_decode_failed", "语音识别失败，请再试一次。", True)

            if asyncio.get_running_loop().time() >= deadline:
                raise AssistantServiceError(504, "model_timeout", "语音识别超时，请稍后再试。", True)

            await asyncio.sleep(DASHSCOPE_STT_POLL_INTERVAL_SECONDS)

    async def _read_stt_transcript(self, task_result: dict[str, Any]) -> tuple[str, int]:
        output = task_result.get("output") or {}
        results = output.get("results") or []
        if not results:
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别失败，请再试一次。", True)

        first_result = results[0]
        if first_result.get("subtask_status") != "SUCCEEDED":
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别失败，请再试一次。", True)

        transcription_url = first_result.get("transcription_url")
        if not transcription_url:
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别结果缺失，请稍后再试。", True)

        try:
            async with httpx.AsyncClient(timeout=DASHSCOPE_STT_SUBMIT_TIMEOUT_SECONDS) as client:
                response = await client.get(transcription_url)
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            raise AssistantServiceError(504, "model_timeout", "语音识别超时，请稍后再试。", True) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别结果读取失败，请稍后再试。", True) from exc

        transcripts = data.get("transcripts") or []
        text = " ".join((item.get("text") or "").strip() for item in transcripts if item.get("text"))
        text = self._sanitize_transcript(text)
        duration_ms = int((data.get("properties") or {}).get("original_duration_in_milliseconds") or 0)
        return text, duration_ms

    async def _synthesize_speech(
        self,
        text: str,
        voice: str,
        audio_format: str,
        speaking_rate: float,
    ) -> tuple[bytes, str, str]:
        try:
            audio_bytes, trace_id = await asyncio.to_thread(
                self._synthesize_speech_sync,
                text,
                voice,
                audio_format,
                speaking_rate,
            )
        except AssistantServiceError:
            raise
        except Exception as exc:
            raise AssistantServiceError(503, "tts_failed", "语音播报暂时不可用，请稍后再试。", True) from exc

        if not audio_bytes:
            raise AssistantServiceError(503, "tts_failed", "语音播报生成失败，请稍后再试。", True)

        return audio_bytes, self._tts_content_type(audio_format), trace_id

    def _synthesize_speech_sync(
        self,
        text: str,
        voice: str,
        audio_format: str,
        speaking_rate: float,
    ) -> tuple[bytes, str]:
        model_name = (DASHSCOPE_TTS_MODEL or "").strip().lower()
        if "qwen-tts" in model_name or "qwen3-tts" in model_name:
            import dashscope.audio.qwen_tts
            try:
                response = dashscope.audio.qwen_tts.SpeechSynthesizer.call(
                    model=DASHSCOPE_TTS_MODEL,
                    text=text,
                    voice=voice,
                    format=audio_format,
                    api_key=DASHSCOPE_API_KEY,
                )
                if response.status_code != 200:
                    logger.warning("Qwen-TTS failed via SDK: status_code=%s message=%s", response.status_code, response.message)
                    raise AssistantServiceError(
                        response.status_code,
                        "tts_failed",
                        f"语音合成失败: {response.message or response.code}",
                        True
                    )
                audio_bytes = response.get_audio_data()
                trace_id = response.request_id or self._generate_id("trace")
                return bytes(audio_bytes or b""), trace_id
            except Exception as exc:
                if isinstance(exc, AssistantServiceError):
                    raise
                raise self._dashscope_tts_error(exc) from exc

        try:
            synthesizer = SpeechSynthesizer(
                model=DASHSCOPE_TTS_MODEL,
                voice=voice,
                format=self._resolve_tts_audio_format(audio_format),
                speech_rate=speaking_rate,
            )
            audio_bytes = synthesizer.call(
                text,
                timeout_millis=int(DASHSCOPE_TTS_TIMEOUT_SECONDS * 1000),
            )
        except Exception as exc:
            raise self._dashscope_tts_error(exc) from exc

        trace_id = str(synthesizer.get_last_request_id() or self._generate_id("trace"))
        return bytes(audio_bytes or b""), trace_id

    async def _upload_audio_to_minio(self, object_key: str, audio_bytes: bytes, audio_format: str) -> str:
        client = self._build_minio_client()
        content_type = mimetypes.types_map.get(f".{audio_format}", "application/octet-stream")

        try:
            # Ensure bucket exists before upload
            bucket_exists = await asyncio.to_thread(client.bucket_exists, MINIO_BUCKET)
            if not bucket_exists:
                await asyncio.to_thread(client.make_bucket, MINIO_BUCKET)

            await asyncio.to_thread(
                client.put_object,
                MINIO_BUCKET,
                object_key,
                BytesIO(audio_bytes),
                len(audio_bytes),
                content_type=content_type,
            )
            if MINIO_PUBLIC_BASE_URL:
                return self._build_minio_public_url(object_key)

            signed_url = await asyncio.to_thread(
                client.presigned_get_object,
                MINIO_BUCKET,
                object_key,
                expires=timedelta(seconds=MINIO_PRESIGNED_URL_EXPIRES_SECONDS),
            )
        except Exception as exc:
            logger.exception("MinIO audio upload failed: bucket=%s key=%s endpoint=%s", MINIO_BUCKET, object_key, MINIO_ENDPOINT)
            raise AssistantServiceError(503, "internal_error", "音频上传失败，请稍后再试。", True) from exc

        return signed_url

    async def _delete_minio_object(self, object_key: str) -> None:
        try:
            client = self._build_minio_client()
            await asyncio.to_thread(client.remove_object, MINIO_BUCKET, object_key)
        except Exception:
            return

    def _build_minio_client(self) -> Minio:
        endpoint = (MINIO_ENDPOINT or "").strip()
        secure = MINIO_SECURE

        if "://" in endpoint:
            parsed = urlparse(endpoint)
            secure = parsed.scheme == "https"
            endpoint = parsed.netloc

        return Minio(
            endpoint,
            access_key=MINIO_ACCESS_KEY,
            secret_key=MINIO_SECRET_KEY,
            secure=secure,
        )

    def _build_minio_public_url(self, object_key: str) -> str:
        base_url = (MINIO_PUBLIC_BASE_URL or "").rstrip("/")
        return f"{base_url}/{quote(object_key, safe='/')}"

    def _build_minio_object_key(self, audio_format: str) -> str:
        prefix = f"{MINIO_AUDIO_PREFIX}/" if MINIO_AUDIO_PREFIX else ""
        return f"{prefix}{datetime.now(UTC).strftime('%Y/%m/%d')}/{self._generate_id('audio')}.{audio_format}"

    def _build_language_hints(self, locale: str) -> list[str]:
        normalized = (locale or "zh-CN").lower()
        if normalized.startswith("zh"):
            return ["zh", "en"]
        if normalized.startswith("en"):
            return ["en"]
        if normalized.startswith("ja"):
            return ["ja"]
        if normalized.startswith("ko"):
            return ["ko"]
        return ["zh", "en"]

    def _resolve_tts_audio_format(self, audio_format: str) -> Any:
        if audio_format == "wav":
            return AudioFormat.WAV_22050HZ_MONO_16BIT
        if audio_format == "mp3":
            return AudioFormat.MP3_22050HZ_MONO_256KBPS
        raise AssistantServiceError(400, "invalid_request", "当前仅支持 wav 或 mp3 格式语音播报。", False)

    def _tts_content_type(self, audio_format: str) -> str:
        if audio_format == "mp3":
            return "audio/mpeg"
        return "audio/wav"

    async def _enforce_rate_limit(self, identifier: str, action: str, limit: int) -> None:
        key = f"assistant:rate_limit:{action}:{identifier}"
        current = await self._redis.incr(key)
        if current == 1:
            await self._redis.expire(key, ASSISTANT_RATE_LIMIT_WINDOW_SECONDS)

        if current > limit:
            raise AssistantServiceError(429, "rate_limited", "请求过于频繁，请稍后再试。", True)

    def _ensure_dashscope_available(self, *, for_tts: bool) -> None:
        if not is_dashscope_configured():
            code = "tts_failed" if for_tts else "model_unavailable"
            raise AssistantServiceError(503, code, "语音助手暂时不可用，请稍后再试。", False)

    def _ensure_chat_available(self) -> None:
        if not is_dashscope_configured() and not is_deepseek_configured():
            raise AssistantServiceError(503, "model_unavailable", "语音助手暂时不可用，请稍后再试。", False)

    def _ensure_minio_available(self) -> None:
        if not is_minio_configured():
            raise AssistantServiceError(503, "speech_decode_failed", "语音识别暂未配置完成，请稍后再试。", False)

    def _validate_session_request(self, payload: AssistantSessionCreateRequest) -> None:
        if payload.mode != "blind":
            raise AssistantServiceError(400, "invalid_request", "当前仅支持盲人模式助手。", False)

        if not payload.client:
            raise AssistantServiceError(400, "invalid_request", "缺少客户端标识。", False)

        if not payload.locale:
            raise AssistantServiceError(400, "invalid_request", "缺少语言标识。", False)

    def _validate_chat_request(self, payload: AssistantChatRequest) -> None:
        if not payload.session_id:
            raise AssistantServiceError(400, "invalid_request", "缺少会话标识。", False)

        if payload.mode != "blind":
            raise AssistantServiceError(400, "invalid_request", "当前仅支持盲人模式助手。", False)

        if payload.input_type != "text":
            raise AssistantServiceError(400, "invalid_request", "当前仅支持文字输入。", False)

        if not payload.message:
            raise AssistantServiceError(400, "invalid_message", "请输入你想说的话。", False)

        if len(payload.message) > ASSISTANT_MESSAGE_MAX_LENGTH:
            raise AssistantServiceError(413, "invalid_message", "输入太长，请缩短后重试。", False)

    def _build_suggestions(self, message: str) -> list[str]:
        normalized = message.strip()
        if "天气" in normalized:
            return ["帮我总结今天要带什么", "提醒我出门前检查什么"]
        if "家属" in normalized or "消息" in normalized:
            return ["帮我把这句话说得更简短", "帮我再补一句报平安"]
        if "出门" in normalized or "路" in normalized:
            return ["请再给我两步提醒", "帮我强调最危险的一步"]
        return ["帮我换一种更简单的说法", "请再简短一点"]

    def _sanitize_reply(self, text: str) -> str:
        cleaned = text.replace("```", " ")
        cleaned = re.sub(r"[#>*_`\-]+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        sentences = [segment.strip() for segment in re.split(r"(?<=[。！？!?])", cleaned) if segment.strip()]
        if len(sentences) > 3:
            cleaned = "".join(sentences[:3])
        else:
            cleaned = "".join(sentences) if sentences else cleaned
        cleaned = re.sub(r"[\U00010000-\U0010ffff]", "", cleaned)
        if len(cleaned) > 120:
            cleaned = f"{cleaned[:118].rstrip()}。"
        return cleaned.strip()

    def _sanitize_transcript(self, text: str) -> str:
        cleaned = re.sub(r"\s+", " ", text).strip()
        if len(cleaned) > ASSISTANT_MESSAGE_MAX_LENGTH:
            cleaned = cleaned[:ASSISTANT_MESSAGE_MAX_LENGTH].strip()
        return cleaned

    def _dashscope_error_from_response(self, response: httpx.Response, default_code: str) -> AssistantServiceError:
        code = default_code
        message = "语音助手暂时不可用，请稍后再试。"
        retryable = True

        try:
            data = response.json()
        except ValueError:
            data = {}

        error = data.get("error") if isinstance(data, dict) else None
        upstream_code = ""
        upstream_message = ""
        if isinstance(error, dict):
            upstream_code = str(error.get("code") or "")
            upstream_message = str(error.get("message") or "")
        elif isinstance(data, dict):
            upstream_code = str(data.get("code") or "")
            upstream_message = str(data.get("message") or "")

        logger.warning(
            "DashScope request failed: status=%s default_code=%s upstream_code=%s upstream_message=%s response=%s",
            response.status_code,
            default_code,
            upstream_code,
            upstream_message,
            data,
        )

        if response.status_code == 429:
            code = "rate_limited"
            message = "请求过于频繁，请稍后再试。"
        elif response.status_code == 504:
            code = "model_timeout"
            message = "语音助手响应较慢，请稍后再试。"
        elif response.status_code in {500, 502, 503}:
            code = default_code
            message = "语音助手暂时不可用，请稍后再试。"
        elif response.status_code in {400, 401, 403}:
            code = default_code
            message = "语音助手配置异常，请稍后再试。"
            retryable = False

        if default_code == "speech_decode_failed" and response.status_code in {400, 403}:
            message = "语音识别服务无法读取录音，请稍后再试。"
            retryable = True

        if upstream_code == "invalid_api_key":
            message = "语音助手配置异常，请稍后再试。"
            retryable = False

        return AssistantServiceError(response.status_code, code, message, retryable)

    def _dashscope_tts_error(self, exc: Exception) -> AssistantServiceError:
        message = str(exc).lower()
        if "timeout" in message:
            return AssistantServiceError(504, "model_timeout", "语音播报超时，请稍后再试。", True)
        if "api key" in message or "invalid_api_key" in message or "unauthorized" in message or "forbidden" in message:
            return AssistantServiceError(503, "tts_failed", "语音播报配置异常，请稍后再试。", False)
        return AssistantServiceError(503, "tts_failed", "语音播报暂时不可用，请稍后再试。", True)

    def _generate_id(self, prefix: str) -> str:
        return f"{prefix}_{uuid4().hex}"

    def _now_iso(self) -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")

    def _parse_iso(self, value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))


def get_request_identifier(request: Request) -> str:
    return get_client_ip(request)
