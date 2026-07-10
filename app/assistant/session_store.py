import json
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis

from app.core.config import (
    ASSISTANT_SESSION_HISTORY_LIMIT,
    ASSISTANT_SESSION_REDIS_PREFIX,
    ASSISTANT_SESSION_TOMBSTONE_TTL_SECONDS,
    ASSISTANT_SESSION_TTL_SECONDS,
)


class AssistantSessionStore:
    def __init__(self, redis_client: Redis):
        self._redis = redis_client

    def _key(self, session_id: str) -> str:
        return f"{ASSISTANT_SESSION_REDIS_PREFIX}{session_id}"

    def _marker_key(self, session_id: str) -> str:
        return f"{ASSISTANT_SESSION_REDIS_PREFIX}seen:{session_id}"

    async def create_session(self, session_id: str, mode: str, client: str, locale: str) -> dict[str, Any]:
        created_at = datetime.now(UTC).isoformat()
        payload = {
            "session_id": session_id,
            "created_at": created_at,
            "mode": mode,
            "client": client,
            "locale": locale,
            "messages": [],
        }
        await self._redis.set(self._key(session_id), json.dumps(payload, ensure_ascii=True), ex=ASSISTANT_SESSION_TTL_SECONDS)
        await self._redis.set(self._marker_key(session_id), "1", ex=ASSISTANT_SESSION_TOMBSTONE_TTL_SECONDS)
        return payload

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        raw = await self._redis.get(self._key(session_id))
        if raw is None:
            return None
        return json.loads(raw)

    async def save_session(self, session: dict[str, Any]) -> None:
        session_id = session["session_id"]
        messages = session.get("messages", [])[-ASSISTANT_SESSION_HISTORY_LIMIT:]
        session["messages"] = messages
        await self._redis.set(self._key(session_id), json.dumps(session, ensure_ascii=True), ex=ASSISTANT_SESSION_TTL_SECONDS)

    async def append_message(self, session_id: str, message: dict[str, Any]) -> dict[str, Any] | None:
        session = await self.get_session(session_id)
        if session is None:
            return None

        session.setdefault("messages", []).append(message)
        await self.save_session(session)
        return session

    async def was_session_seen(self, session_id: str) -> bool:
        return bool(await self._redis.exists(self._marker_key(session_id)))
