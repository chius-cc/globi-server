# Admin Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a lightweight web admin backend for Globi server ops.

**Architecture:** FastAPI + Jinja2 templates with Bootstrap 5 (CDN). No build step. Session-based auth via signed cookies, independent from API JWT. Sidebar layout, server-side pagination.

**Tech Stack:** FastAPI, Jinja2, Bootstrap 5, Bootstrap Icons, Chart.js, itsdangerous

---

### Task 1: Config + Dependencies

**Files:**
- Modify: `app/core/config.py`
- Modify: `requirements.txt`

- [ ] **Add admin config vars to `app/core/config.py`**

```python
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip()
ADMIN_PASSWORD_HASH = _env_optional("ADMIN_PASSWORD_HASH")
ADMIN_SECRET_KEY = _env_optional("ADMIN_SECRET_KEY")

def is_admin_configured() -> bool:
    return bool(ADMIN_PASSWORD_HASH) and bool(ADMIN_SECRET_KEY)
```

Add after the existing `is_smtp_configured()` function.

- [ ] **Add `itsdangerous` to `requirements.txt`**

```txt
itsdangerous
```

Place after the existing `httpx` line (alphabetical order).

- [ ] **Commit**

```bash
git add app/core/config.py requirements.txt
git commit -m "feat(admin): add config and itsdangerous dependency"
```

---

### Task 2: Admin Templates - Base Layout + Login

**Files:**
- Create: `app/admin/__init__.py`
- Create: `app/admin/templates/base.html`
- Create: `app/admin/templates/login.html`

- [ ] **Create `app/admin/__init__.py`**

Empty file.

- [ ] **Create `app/admin/templates/base.html`**

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{% block title %}Globi 管理后台{% endblock %}</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
  <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css" rel="stylesheet">
  {% block extra_head %}{% endblock %}
</head>
<body>
  {% if not hide_nav %}
  <nav class="navbar navbar-dark bg-dark px-3">
    <a class="navbar-brand" href="/admin">
      <i class="bi bi-gear-fill"></i> Globi 管理
    </a>
    <div class="d-flex align-items-center gap-3">
      <span class="text-light small">{{ request.session.get('username', '') }}</span>
      <a href="/admin/logout" class="btn btn-outline-light btn-sm">
        <i class="bi bi-box-arrow-right"></i> 退出
      </a>
    </div>
  </nav>
  <div class="container-fluid">
    <div class="row">
      <nav class="col-md-2 d-none d-md-block bg-light sidebar pt-3" style="min-height: calc(100vh - 56px);">
        <div class="d-flex flex-column gap-1">
          <a href="/admin" class="btn btn-{% if active_page == 'dashboard' %}primary{% else %}light{% endif %} text-start w-100">
            <i class="bi bi-speedometer2"></i> 仪表盘
          </a>
          <a href="/admin/family-accounts" class="btn btn-{% if active_page == 'family_accounts' %}primary{% else %}light{% endif %} text-start w-100">
            <i class="bi bi-people"></i> 家属账号
          </a>
          <a href="/admin/blind-users" class="btn btn-{% if active_page == 'blind_users' %}primary{% else %}light{% endif %} text-start w-100">
            <i class="bi bi-person-wheelchair"></i> 盲人用户
          </a>
          <a href="/admin/usage" class="btn btn-{% if active_page == 'usage' %}primary{% else %}light{% endif %} text-start w-100">
            <i class="bi bi-graph-up"></i> 用量统计
          </a>
        </div>
      </nav>
      <main class="col-md-10 ms-sm-auto px-4 py-4">
        {% block content %}{% endblock %}
      </main>
    </div>
  </div>
  {% else %}
    {% block content %}{% endblock %}
  {% endif %}
  <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
```

- [ ] **Create `app/admin/templates/login.html`**

```html
{% extends "base.html" %}
{% block title %}管理员登录{% endblock %}
{% block content %}
<div class="container" style="max-width: 400px; margin-top: 15vh;">
  <h3 class="text-center mb-4"><i class="bi bi-shield-lock"></i> Globi 管理后台</h3>
  {% if error %}
  <div class="alert alert-danger">{{ error }}</div>
  {% endif %}
  <form method="post">
    <div class="mb-3">
      <label class="form-label">用户名</label>
      <input type="text" name="username" class="form-control" required autofocus>
    </div>
    <div class="mb-3">
      <label class="form-label">密码</label>
      <input type="password" name="password" class="form-control" required>
    </div>
    <button type="submit" class="btn btn-dark w-100">登录</button>
  </form>
</div>
{% endblock %}
```

- [ ] **Commit**

```bash
git add app/admin/__init__.py app/admin/templates/base.html app/admin/templates/login.html
git commit -m "feat(admin): add base layout and login template"
```

---

### Task 3: Admin Templates - Dashboard + Family Accounts + Blind Users + Usage

**Files:**
- Create: `app/admin/templates/dashboard.html`
- Create: `app/admin/templates/family_accounts.html`
- Create: `app/admin/templates/blind_users.html`
- Create: `app/admin/templates/usage.html`

- [ ] **Create `app/admin/templates/dashboard.html`**

```html
{% extends "base.html" %}
{% block title %}仪表盘{% endblock %}
{% block extra_head %}
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
{% endblock %}
{% block content %}
<h4 class="mb-4">仪表盘</h4>

<div class="row g-3 mb-4">
  <div class="col-sm-6 col-lg-3">
    <div class="card border-0 shadow-sm">
      <div class="card-body">
        <div class="d-flex justify-content-between">
          <div>
            <div class="text-muted small">家属账号</div>
            <div class="h3 mb-0">{{ stats.family_accounts }}</div>
          </div>
          <i class="bi bi-people fs-1 text-primary opacity-25"></i>
        </div>
      </div>
    </div>
  </div>
  <div class="col-sm-6 col-lg-3">
    <div class="card border-0 shadow-sm">
      <div class="card-body">
        <div class="d-flex justify-content-between">
          <div>
            <div class="text-muted small">盲人用户</div>
            <div class="h3 mb-0">{{ stats.blind_users }}</div>
          </div>
          <i class="bi bi-person-wheelchair fs-1 text-success opacity-25"></i>
        </div>
      </div>
    </div>
  </div>
  <div class="col-sm-6 col-lg-3">
    <div class="card border-0 shadow-sm">
      <div class="card-body">
        <div class="d-flex justify-content-between">
          <div>
            <div class="text-muted small">活跃绑定</div>
            <div class="h3 mb-0">{{ stats.active_links }}</div>
          </div>
          <i class="bi bi-link-45deg fs-1 text-info opacity-25"></i>
        </div>
      </div>
    </div>
  </div>
  <div class="col-sm-6 col-lg-3">
    <div class="card border-0 shadow-sm">
      <div class="card-body">
        <div class="d-flex justify-content-between">
          <div>
            <div class="text-muted small">系统状态</div>
            <div class="h3 mb-0">
              {% if stats.postgres_ok and stats.redis_ok %}
              <span class="text-success"><i class="bi bi-check-circle-fill"></i></span>
              {% else %}
              <span class="text-danger"><i class="bi bi-exclamation-circle-fill"></i></span>
              {% endif %}
            </div>
          </div>
          <i class="bi bi-hdd-stack fs-1 text-secondary opacity-25"></i>
        </div>
        <div class="mt-1 small">
          PG: {% if stats.postgres_ok %}<span class="text-success">OK</span>{% else %}<span class="text-danger">ERR</span>{% endif %}
          · Redis: {% if stats.redis_ok %}<span class="text-success">OK</span>{% else %}<span class="text-danger">ERR</span>{% endif %}
        </div>
      </div>
    </div>
  </div>
</div>

<div class="card border-0 shadow-sm">
  <div class="card-header bg-white">
    <h5 class="mb-0">近 7 天助手调用趋势</h5>
  </div>
  <div class="card-body">
    <canvas id="usageChart" height="100"></canvas>
  </div>
</div>

<script>
const ctx = document.getElementById('usageChart').getContext('2d');
new Chart(ctx, {
  type: 'line',
  data: {
    labels: {{ stats.chart_labels | safe }},
    datasets: [
      { label: '聊天', data: {{ stats.chat_counts }}, borderColor: '#0d6efd', tension: 0.2 },
      { label: 'STT', data: {{ stats.stt_counts }}, borderColor: '#198754', tension: 0.2 },
      { label: 'TTS', data: {{ stats.tts_counts }}, borderColor: '#dc3545', tension: 0.2 }
    ]
  },
  options: { responsive: true, plugins: { legend: { position: 'bottom' } } }
});
</script>
{% endblock %}
```

- [ ] **Create `app/admin/templates/family_accounts.html`**

```html
{% extends "base.html" %}
{% block title %}家属账号{% endblock %}
{% block content %}
<h4 class="mb-3">家属账号</h4>

<form class="row g-2 mb-3" method="get">
  <div class="col-auto">
    <input type="text" name="q" class="form-control" placeholder="搜索邮箱..." value="{{ query or '' }}">
  </div>
  <div class="col-auto">
    <button class="btn btn-outline-primary" type="submit"><i class="bi bi-search"></i> 搜索</button>
    <a href="/admin/family-accounts" class="btn btn-outline-secondary">清除</a>
  </div>
</form>

<div class="table-responsive">
  <table class="table table-hover align-middle">
    <thead class="table-light">
      <tr>
        <th>邮箱</th>
        <th>邮箱验证</th>
        <th>关联盲人</th>
        <th>注册时间</th>
        <th>最后登录</th>
        <th>状态</th>
      </tr>
    </thead>
    <tbody>
      {% for acc in accounts %}
      <tr>
        <td>{{ acc.email }}</td>
        <td>
          {% if acc.email_verified_at %}
          <span class="badge bg-success">已验证</span>
          {% else %}
          <span class="badge bg-warning text-dark">未验证</span>
          {% endif %}
        </td>
        <td>{{ acc.blind_count }}</td>
        <td class="small">{{ acc.created_at.strftime('%Y-%m-%d %H:%M') if acc.created_at else '-' }}</td>
        <td class="small">{{ acc.last_login_at.strftime('%Y-%m-%d %H:%M') if acc.last_login_at else '-' }}</td>
        <td><span class="badge bg-success">正常</span></td>
      </tr>
      {% else %}
      <tr><td colspan="6" class="text-center text-muted py-4">暂无数据</td></tr>
      {% endfor %}
    </tbody>
  </table>
</div>

{% if total_pages > 1 %}
<nav>
  <ul class="pagination pagination-sm justify-content-center">
    {% for p in range(1, total_pages + 1) %}
    <li class="page-item {% if p == page %}active{% endif %}">
      <a class="page-link" href="?q={{ query or '' }}&page={{ p }}">{{ p }}</a>
    </li>
    {% endfor %}
  </ul>
</nav>
{% endif %}
{% endblock %}
```

- [ ] **Create `app/admin/templates/blind_users.html`**

```html
{% extends "base.html" %}
{% block title %}盲人用户{% endblock %}
{% block content %}
<h4 class="mb-3">盲人用户</h4>

<form class="row g-2 mb-3" method="get">
  <div class="col-auto">
    <input type="text" name="q" class="form-control" placeholder="搜索姓名..." value="{{ query or '' }}">
  </div>
  <div class="col-auto">
    <button class="btn btn-outline-primary" type="submit"><i class="bi bi-search"></i> 搜索</button>
    <a href="/admin/blind-users" class="btn btn-outline-secondary">清除</a>
  </div>
</form>

<div class="table-responsive">
  <table class="table table-hover align-middle">
    <thead class="table-light">
      <tr>
        <th>姓名</th>
        <th>所属家属</th>
        <th>设备标签</th>
        <th>在线状态</th>
        <th>最近定位</th>
        <th>绑定时间</th>
      </tr>
    </thead>
    <tbody>
      {% for u in users %}
      <tr>
        <td>{{ u.blind_user_name }}</td>
        <td class="small">{{ u.family_display_name or '-' }}</td>
        <td class="small">{{ u.device_label or '-' }}</td>
        <td>
          {% if u.is_online %}
          <span class="badge bg-success">在线</span>
          {% else %}
          <span class="badge bg-secondary">离线</span>
          {% endif %}
        </td>
        <td class="small">
          {% if u.last_seen_at %}
          {{ u.last_seen_at.strftime('%m-%d %H:%M') }}
          {% else %}-{% endif %}
        </td>
        <td class="small">{{ u.linked_at.strftime('%Y-%m-%d') if u.linked_at else '-' }}</td>
      </tr>
      {% else %}
      <tr><td colspan="6" class="text-center text-muted py-4">暂无数据</td></tr>
      {% endfor %}
    </tbody>
  </table>
</div>

{% if total_pages > 1 %}
<nav>
  <ul class="pagination pagination-sm justify-content-center">
    {% for p in range(1, total_pages + 1) %}
    <li class="page-item {% if p == page %}active{% endif %}">
      <a class="page-link" href="?q={{ query or '' }}&page={{ p }}">{{ p }}</a>
    </li>
    {% endfor %}
  </ul>
</nav>
{% endif %}
{% endblock %}
```

- [ ] **Create `app/admin/templates/usage.html`**

```html
{% extends "base.html" %}
{% block title %}用量统计{% endblock %}
{% block extra_head %}
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
{% endblock %}
{% block content %}
<h4 class="mb-3">用量统计</h4>

<div class="row g-3 mb-4">
  <div class="col-sm-4">
    <div class="card border-0 shadow-sm text-center">
      <div class="card-body">
        <div class="text-muted small">今日聊天</div>
        <div class="h2 mb-0">{{ daily.chat }}</div>
      </div>
    </div>
  </div>
  <div class="col-sm-4">
    <div class="card border-0 shadow-sm text-center">
      <div class="card-body">
        <div class="text-muted small">今日 STT</div>
        <div class="h2 mb-0">{{ daily.stt }}</div>
      </div>
    </div>
  </div>
  <div class="col-sm-4">
    <div class="card border-0 shadow-sm text-center">
      <div class="card-body">
        <div class="text-muted small">今日 TTS</div>
        <div class="h2 mb-0">{{ daily.tts }}</div>
      </div>
    </div>
  </div>
</div>

<div class="card border-0 shadow-sm">
  <div class="card-header bg-white">
    <h5 class="mb-0">近 30 天趋势</h5>
  </div>
  <div class="card-body">
    <canvas id="trendChart" height="100"></canvas>
  </div>
</div>

<script>
const ctx = document.getElementById('trendChart').getContext('2d');
new Chart(ctx, {
  type: 'line',
  data: {
    labels: {{ trend_labels | safe }},
    datasets: [
      { label: '聊天', data: {{ trend_chat }}, borderColor: '#0d6efd', tension: 0.2, fill: true, backgroundColor: 'rgba(13,110,253,0.05)' },
      { label: 'STT', data: {{ trend_stt }}, borderColor: '#198754', tension: 0.2, fill: true, backgroundColor: 'rgba(25,135,84,0.05)' },
      { label: 'TTS', data: {{ trend_tts }}, borderColor: '#dc3545', tension: 0.2, fill: true, backgroundColor: 'rgba(220,53,69,0.05)' }
    ]
  },
  options: { responsive: true, plugins: { legend: { position: 'bottom' } } }
});
</script>
{% endblock %}
```

- [ ] **Commit**

```bash
git add app/admin/templates/dashboard.html app/admin/templates/family_accounts.html app/admin/templates/blind_users.html app/admin/templates/usage.html
git commit -m "feat(admin): add all admin page templates"
```

---

### Task 4: Admin Routes + Service

**Files:**
- Create: `app/admin/routes.py`
- Modify: `app/main.py`

- [ ] **Create `app/admin/routes.py`**

This is the main routes file. It contains:

1. A session helper (sign/unsign with itsdangerous)
2. An auth dependency that redirects to login if no valid session
3. Login/logout routes
4. Dashboard route
5. Family accounts list route (with search + pagination)
6. Blind users list route (with search + pagination)
7. Usage stats route

```python
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import URLSafeTimedSerializer

from app.core.config import ADMIN_PASSWORD_HASH, ADMIN_SECRET_KEY, ADMIN_USERNAME

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory="app/admin/templates")
serializer = URLSafeTimedSerializer(ADMIN_SECRET_KEY, salt="admin-session")
SESSION_MAX_AGE = 86400


def _session_data(request: Request) -> dict[str, Any] | None:
    token = request.cookies.get("admin_session")
    if not token:
        return None
    try:
        return serializer.loads(token, max_age=SESSION_MAX_AGE)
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
    return templates.TemplateResponse("login.html", {"request": request, "error": error, "hide_nav": True})


@router.post("/login")
async def login_action(request: Request, username: str = Form(...), password: str = Form(...)):
    if not ADMIN_PASSWORD_HASH:
        return templates.TemplateResponse("login.html", {"request": request, "error": "管理后台未配置密码", "hide_nav": True}, status_code=503)

    if username != ADMIN_USERNAME:
        return templates.TemplateResponse("login.html", {"request": request, "error": "用户名或密码错误", "hide_nav": True}, status_code=401)

    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    if pw_hash != ADMIN_PASSWORD_HASH:
        return templates.TemplateResponse("login.html", {"request": request, "error": "用户名或密码错误", "hide_nav": True}, status_code=401)

    session = serializer.dumps({"username": username})
    response = RedirectResponse(url="/admin", status_code=302)
    response.set_cookie(
        key="admin_session",
        value=session,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=False,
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

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "active_page": "dashboard",
        "stats": stats,
    })


@router.get("/family-accounts", response_class=HTMLResponse)
async def family_accounts(request: Request, q: str = "", page: int = 1):
    redirect = _require_auth(request)
    if redirect:
        return redirect

    pool = await _get_pool(request)
    if not pool:
        return templates.TemplateResponse("family_accounts.html", {"request": request, "active_page": "family_accounts", "accounts": [], "query": q, "page": 1, "total_pages": 1})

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
        return templates.TemplateResponse("family_accounts.html", {"request": request, "active_page": "family_accounts", "accounts": [], "query": q, "page": 1, "total_pages": 1})

    accounts = [dict(r) for r in rows]
    total_pages = max(1, (total + per_page - 1) // per_page)

    return templates.TemplateResponse("family_accounts.html", {
        "request": request,
        "active_page": "family_accounts",
        "accounts": accounts,
        "query": q,
        "page": page,
        "total_pages": total_pages,
    })


@router.get("/blind-users", response_class=HTMLResponse)
async def blind_users(request: Request, q: str = "", page: int = 1):
    redirect = _require_auth(request)
    if redirect:
        return redirect

    pool = await _get_pool(request)
    if not pool:
        return templates.TemplateResponse("blind_users.html", {"request": request, "active_page": "blind_users", "users": [], "query": q, "page": 1, "total_pages": 1})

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
        return templates.TemplateResponse("blind_users.html", {"request": request, "active_page": "blind_users", "users": [], "query": q, "page": 1, "total_pages": 1})

    users = []
    now = datetime.now(UTC)
    for r in rows:
        u = dict(r)
        u["is_online"] = u.get("last_seen_at") and (now - u["last_seen_at"]) < timedelta(minutes=5)
        users.append(u)

    total_pages = max(1, (total + per_page - 1) // per_page)

    return templates.TemplateResponse("blind_users.html", {
        "request": request,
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

    return templates.TemplateResponse("usage.html", {
        "request": request,
        "active_page": "usage",
        "daily": daily,
        "trend_labels": "[" + ",".join(labels) + "]",
        "trend_chat": "[" + ",".join(trend_chat) + "]",
        "trend_stt": "[" + ",".join(trend_stt) + "]",
        "trend_tts": "[" + ",".join(trend_tts) + "]",
    })
```

- [ ] **Register admin router in `app/main.py`**

Add import and include:

```python
from app.admin.routes import router as admin_router
```

After the existing router imports, add:

```python
app.include_router(admin_router)
```

After the existing `app.include_router(...)` block.

- [ ] **Commit**

```bash
git add app/admin/routes.py app/main.py
git commit -m "feat(admin): add routes, session auth, dashboard, family accounts, blind users, usage"
```

---

### Task 5: Integrate Stats Counting in Assistant Service

**Files:**
- Modify: `app/assistant/service.py`

Add Redis stats counter calls in `chat()`, `speech_to_text()`, and `text_to_speech()` methods, so the dashboard charts show real data.

- [ ] **Add stats counter in `_generate_reply`**

In the `chat()` method, after successfully getting a reply (before returning), add:

```python
try:
    today = datetime.now(UTC).strftime("%Y%m%d")
    await self._redis.incr(f"stats:daily:{today}:chat")
except Exception:
    pass
```

Place it right before `return AssistantChatResponse(...)` (after line 160).

- [ ] **Add stats counter in `speech_to_text`**

In `speech_to_text()`, after successfully getting a transcript (before returning), add:

```python
try:
    today = datetime.now(UTC).strftime("%Y%m%d")
    await self._redis.incr(f"stats:daily:{today}:stt")
except Exception:
    pass
```

Place it right before `return AssistantSpeechToTextResponse(...)` (after line 222).

- [ ] **Add stats counter in `text_to_speech`**

In `text_to_speech()`, after successfully synthesizing speech (before returning), add:

```python
try:
    today = datetime.now(UTC).strftime("%Y%m%d")
    await self._redis.incr(f"stats:daily:{today}:tts")
except Exception:
    pass
```

Place it right before `return audio_bytes, content_type, {"X-Trace-Id": trace_id}` (after line 269).

- [ ] **Commit**

```bash
git add app/assistant/service.py
git commit -m "feat(admin): add daily usage stats counters in assistant service"
```

---

### Self-Review

1. **Spec coverage:** All pages from spec covered (dashboard, family-accounts, blind-users, usage, login). Session auth implemented as designed.
2. **Placeholder scan:** No TBD/TODO, all code blocks are complete.
3. **Type consistency:** `_session_data` returns `dict | None`, `_require_auth` returns `RedirectResponse | None` - consistent usage across all routes.
4. **No placeholders, no references to undefined functions.**
