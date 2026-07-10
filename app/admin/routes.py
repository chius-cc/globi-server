import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import URLSafeTimedSerializer

from app.core.config import ADMIN_PASSWORD_HASH, ADMIN_SECRET_KEY, ADMIN_USERNAME

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory="app/admin/templates")

if ADMIN_SECRET_KEY:
    _serializer = URLSafeTimedSerializer(ADMIN_SECRET_KEY, salt="admin-session")
else:
    _serializer = None

SESSION_MAX_AGE = 86400


def _session_data(request: Request) -> dict[str, Any] | None:
    if not _serializer:
        return None
    token = request.cookies.get("admin_session")
    if not token:
        return None
    try:
        return _serializer.loads(token, max_age=SESSION_MAX_AGE)
    except Exception:
        return None


def _require_auth(request: Request):
    session = _session_data(request)
    if not session:
        return RedirectResponse(url="/admin/login", status_code=302)
    request.state.session = session
    return None


async def _get_pool(request: Request):
    return getattr(request.app.state, "postgres_pool", None)


async def _get_redis(request: Request):
    return getattr(request.app.state, "redis", None)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str | None = None):
    if _session_data(request):
        return RedirectResponse(url="/admin", status_code=302)
    return templates.TemplateResponse(request, "login.html", {"error": error, "hide_nav": True})


@router.post("/login")
async def login_action(request: Request, username: str = Form(...), password: str = Form(...)):
    if not ADMIN_PASSWORD_HASH or not _serializer:
        return templates.TemplateResponse(request, "login.html", {"error": "管理后台未正确配置", "hide_nav": True}, status_code=503)

    if username != ADMIN_USERNAME:
        return templates.TemplateResponse(request, "login.html", {"error": "用户名或密码错误", "hide_nav": True}, status_code=401)

    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    if pw_hash != ADMIN_PASSWORD_HASH:
        return templates.TemplateResponse(request, "login.html", {"error": "用户名或密码错误", "hide_nav": True}, status_code=401)

    session = _serializer.dumps({"username": username})
    response = RedirectResponse(url="/admin", status_code=302)
    is_secure = request.url.scheme == "https"
    response.set_cookie(
        key="admin_session",
        value=session,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=is_secure,
        samesite="lax",
    )
    return response


@router.get("/logout")
async def logout():
    response = RedirectResponse(url="/admin/login", status_code=302)
    response.delete_cookie("admin_session")
    return response


@router.get("", response_class=HTMLResponse)
async def dashboard(request: Request):
    redirect = _require_auth(request)
    if redirect:
        return redirect

    pool = await _get_pool(request)
    redis = await _get_redis(request)

    stats: dict[str, Any] = {
        "family_accounts": 0,
        "blind_users": 0,
        "active_links": 0,
        "postgres_ok": False,
        "redis_ok": False,
        "chart_labels": "[]",
        "chat_counts": "[]",
        "stt_counts": "[]",
        "tts_counts": "[]",
    }

    if pool:
        try:
            row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM local_family_accounts")
            stats["family_accounts"] = row["cnt"] if row else 0
            row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM blind_users")
            stats["blind_users"] = row["cnt"] if row else 0
            row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM blind_users WHERE token_expires_at > NOW()")
            stats["active_links"] = row["cnt"] if row else 0
            stats["postgres_ok"] = True
        except Exception:
            stats["postgres_ok"] = False

    if redis:
        try:
            await redis.ping()
            stats["redis_ok"] = True
        except Exception:
            stats["redis_ok"] = False

    labels = []
    chat_counts = []
    stt_counts = []
    tts_counts = []
    for i in range(6, -1, -1):
        day = (datetime.now(UTC) - timedelta(days=i)).strftime("%m-%d")
        labels.append(f'"{day}"')
        chat_counts.append("0")
        stt_counts.append("0")
        tts_counts.append("0")

    if redis:
        try:
            for i in range(7):
                day_key = (datetime.now(UTC) - timedelta(days=i)).strftime("%Y%m%d")
                chat_c = await redis.get(f"stats:daily:{day_key}:chat") or 0
                stt_c = await redis.get(f"stats:daily:{day_key}:stt") or 0
                tts_c = await redis.get(f"stats:daily:{day_key}:tts") or 0
                chat_counts[6 - i] = str(int(chat_c))
                stt_counts[6 - i] = str(int(stt_c))
                tts_counts[6 - i] = str(int(tts_c))
        except Exception:
            pass

    stats["chart_labels"] = "[" + ",".join(labels) + "]"
    stats["chat_counts"] = "[" + ",".join(chat_counts) + "]"
    stats["stt_counts"] = "[" + ",".join(stt_counts) + "]"
    stats["tts_counts"] = "[" + ",".join(tts_counts) + "]"

    return templates.TemplateResponse(request, "dashboard.html", {
        "active_page": "dashboard",
        "stats": stats,
    })


@router.get("/family-accounts", response_class=HTMLResponse)
async def family_accounts(request: Request, q: str = "", page: int = Query(default=1, ge=1)):
    redirect = _require_auth(request)
    if redirect:
        return redirect

    pool = await _get_pool(request)
    if not pool:
        return templates.TemplateResponse(request, "family_accounts.html", {"active_page": "family_accounts", "accounts": [], "query": q, "page": 1, "total_pages": 1})

    per_page = 20
    offset = (page - 1) * per_page

    try:
        if q:
            count_row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM local_family_accounts WHERE email ILIKE $1", f"%{q}%")
            total = count_row["cnt"] if count_row else 0
            rows = await pool.fetch(
                """
                SELECT a.family_sub, a.email, a.email_verified_at, a.created_at, a.last_login_at,
                  (SELECT COUNT(*) FROM blind_users WHERE family_sub = a.family_sub) AS blind_count
                FROM local_family_accounts a
                WHERE a.email ILIKE $1
                ORDER BY a.created_at DESC
                LIMIT $2 OFFSET $3
                """,
                f"%{q}%", per_page, offset,
            )
        else:
            count_row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM local_family_accounts")
            total = count_row["cnt"] if count_row else 0
            rows = await pool.fetch(
                """
                SELECT a.family_sub, a.email, a.email_verified_at, a.created_at, a.last_login_at,
                  (SELECT COUNT(*) FROM blind_users WHERE family_sub = a.family_sub) AS blind_count
                FROM local_family_accounts a
                ORDER BY a.created_at DESC
                LIMIT $1 OFFSET $2
                """,
                per_page, offset,
            )
    except Exception:
        return templates.TemplateResponse(request, "family_accounts.html", {"active_page": "family_accounts", "accounts": [], "query": q, "page": 1, "total_pages": 1})

    accounts = [dict(r) for r in rows]
    total_pages = max(1, (total + per_page - 1) // per_page)

    return templates.TemplateResponse(request, "family_accounts.html", {
        "active_page": "family_accounts",
        "accounts": accounts,
        "query": q,
        "page": page,
        "total_pages": total_pages,
    })


@router.get("/blind-users", response_class=HTMLResponse)
async def blind_users(request: Request, q: str = "", page: int = Query(default=1, ge=1)):
    redirect = _require_auth(request)
    if redirect:
        return redirect

    pool = await _get_pool(request)
    if not pool:
        return templates.TemplateResponse(request, "blind_users.html", {"active_page": "blind_users", "users": [], "query": q, "page": 1, "total_pages": 1})

    per_page = 20
    offset = (page - 1) * per_page

    try:
        if q:
            count_row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM blind_users WHERE blind_user_name ILIKE $1", f"%{q}%")
            total = count_row["cnt"] if count_row else 0
            rows = await pool.fetch(
                """
                SELECT blind_user_name, family_display_name, device_label, last_seen_at, linked_at, token_expires_at
                FROM blind_users
                WHERE blind_user_name ILIKE $1
                ORDER BY linked_at DESC
                LIMIT $2 OFFSET $3
                """,
                f"%{q}%", per_page, offset,
            )
        else:
            count_row = await pool.fetchrow("SELECT COUNT(*) AS cnt FROM blind_users")
            total = count_row["cnt"] if count_row else 0
            rows = await pool.fetch(
                """
                SELECT blind_user_name, family_display_name, device_label, last_seen_at, linked_at, token_expires_at
                FROM blind_users
                ORDER BY linked_at DESC
                LIMIT $1 OFFSET $2
                """,
                per_page, offset,
            )
    except Exception:
        return templates.TemplateResponse(request, "blind_users.html", {"active_page": "blind_users", "users": [], "query": q, "page": 1, "total_pages": 1})

    users = []
    now = datetime.now(UTC)
    for r in rows:
        u = dict(r)
        u["is_online"] = u.get("last_seen_at") and (now - u["last_seen_at"]) < timedelta(minutes=5)
        users.append(u)

    total_pages = max(1, (total + per_page - 1) // per_page)

    return templates.TemplateResponse(request, "blind_users.html", {
        "active_page": "blind_users",
        "users": users,
        "query": q,
        "page": page,
        "total_pages": total_pages,
    })


@router.get("/usage", response_class=HTMLResponse)
async def usage(request: Request):
    redirect = _require_auth(request)
    if redirect:
        return redirect

    redis = await _get_redis(request)
    daily = {"chat": 0, "stt": 0, "tts": 0}
    labels = []
    trend_chat = []
    trend_stt = []
    trend_tts = []

    today = datetime.now(UTC).strftime("%Y%m%d")
    if redis:
        try:
            daily["chat"] = int(await redis.get(f"stats:daily:{today}:chat") or 0)
            daily["stt"] = int(await redis.get(f"stats:daily:{today}:stt") or 0)
            daily["tts"] = int(await redis.get(f"stats:daily:{today}:tts") or 0)
        except Exception:
            pass

    for i in range(29, -1, -1):
        d = (datetime.now(UTC) - timedelta(days=i)).strftime("%Y%m%d")
        label = (datetime.now(UTC) - timedelta(days=i)).strftime("%m-%d")
        labels.append(f'"{label}"')
        if redis:
            try:
                trend_chat.append(str(int(await redis.get(f"stats:daily:{d}:chat") or 0)))
                trend_stt.append(str(int(await redis.get(f"stats:daily:{d}:stt") or 0)))
                trend_tts.append(str(int(await redis.get(f"stats:daily:{d}:tts") or 0)))
            except Exception:
                trend_chat.append("0")
                trend_stt.append("0")
                trend_tts.append("0")
        else:
            trend_chat.append("0")
            trend_stt.append("0")
            trend_tts.append("0")

    return templates.TemplateResponse(request, "usage.html", {
        "active_page": "usage",
        "daily": daily,
        "trend_labels": "[" + ",".join(labels) + "]",
        "trend_chat": "[" + ",".join(trend_chat) + "]",
        "trend_stt": "[" + ",".join(trend_stt) + "]",
        "trend_tts": "[" + ",".join(trend_tts) + "]",
    })
