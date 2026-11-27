<p align="right">
  English | <a href="./README.zh.md">简体中文</a>
</p>

<h1 align="center">globi-server</h1>

<p align="center">
  Python/FastAPI backend server for Globi (领航助手) — an assistive safety communication platform for visually impaired individuals and their families.
</p>

<p align="center">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-blue.svg">
  <img alt="Language" src="https://img.shields.io/badge/Language-Python-3776AB.svg">
  <img alt="Framework" src="https://img.shields.io/badge/Framework-FastAPI-009688.svg">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-Support-2496ED.svg">
</p>

## What It Does

`globi-server` acts as the secure, high-performance core for the Globi mobile application. It handles user state, processes AI audio-visual interaction, records blind-mode locations, and delivers family management portals.

| Module | Description | Key Tech |
|---|---|---|
| **AI Assistant** | Audio transcription (STT), Qwen chatbot, speech synthesis (TTS) | DashScope SDK, DeepSeek API, MinIO |
| **User Authentication** | OIDC-style GitHub OAuth login & local email credentials | JWT (HS256), SMTP |
| **Location & Link** | Visual-impaired client location tracking and pairing codes | PostgreSQL, Redis |
| **Admin Dashboard** | Minimal server ops control, usage counters, active users | Jinja2 templates, Bootstrap 5 |

## Requirements

| Service | Requirement | Purpose |
|---|---|---|
| **Python** | 3.10+ | FastAPI application execution |
| **PostgreSQL** | 15+ | Relational data persistence (users, locations) |
| **Redis** | 7+ | Real-time session contexts, usage stats, rate limiting |
| **MinIO / S3** | S3-Compatible API | Temporary audio hosting for STT Paraformer |
| **SMTP Server** | Any standard mail server | Verification codes for local email credentials |

## Quick Start

### Local Development

1. **Clone the Repository:**
   ```bash
   git clone https://github.com/chius-cc/globi-server.git
   cd globi-server
   ```

2. **Setup Virtual Environment & Dependencies:**
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables:**
   Create a `.env` file based on the environment variables defined in the next section.

4. **Run Server:**
   ```bash
   fastapi dev app/main.py --port 8000
   # or: uvicorn app.main:app --reload --port 8000
   ```
   Open `http://localhost:8000/docs` to view API Swagger.

### Run with Docker

Build and launch the application alongside PostgreSQL and Redis:
```bash
docker compose up -d --build
# Open http://localhost:30080/api/health/live to test live probe
```

---

## Configuration Reference

### 1. Database Connections
The following variables connect the app to PostgreSQL and Redis:
```env
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
POSTGRES_USER=chius
POSTGRES_PASSWORD=your-postgres-password
POSTGRES_DB=chiusdb

REDIS_HOST=127.0.0.1
REDIS_PORT=6379
REDIS_PASSWORD=your-redis-password
REDIS_DB=0
```

### 2. AI Assistant (DashScope & DeepSeek)
- **STT (Paraformer-v2)**: Converts uploaded audio bytes into texts. Requires S3/MinIO bucket.
- **Chatbot (Qwen-Plus / DeepSeek)**: Processes prompts. Qwen is the primary model; DeepSeek acts as the automatic fallback if Qwen encounters 5xx errors or timeouts.
- **TTS (Cosyvoice-v3-flash)**: Synthesizes texts into audio bytes. Default voice is `longxiaochun_v3`.

```env
DASHSCOPE_API_KEY=your-dashscope-key
DASHSCOPE_CHAT_MODEL=qwen3.5-flash
DASHSCOPE_STT_MODEL=paraformer-v2
DASHSCOPE_TTS_MODEL=cosyvoice-v3-flash
DASHSCOPE_TTS_VOICE=longxiaochun_v3

DEEPSEEK_API_KEY=your-deepseek-key
DEEPSEEK_MODEL=deepseek-v4-pro
```

### 3. MinIO / S3 Object Storage
Used to upload temp audio files for Paraformer-v2 STT processing:
```env
MINIO_ENDPOINT=http://localhost:9000
MINIO_BUCKET=globi
MINIO_ACCESS_KEY=minio-access-key
MINIO_SECRET_KEY=minio-secret-key
MINIO_AUDIO_PREFIX=assistant-audio
MINIO_PRESIGNED_URL_EXPIRES_SECONDS=900
MINIO_PUBLIC_BASE_URL=http://localhost:9000/globi # optional
```

### 4. Authentication & SMTP Mailer
Enables OAuth (GitHub) and traditional email register/reset authentication flow:
```env
GITHUB_CLIENT_ID=your-github-client-id
GITHUB_CLIENT_SECRET=your-github-client-secret
OAUTH_CALLBACK_BASE_URL=http://localhost:8000

LOCAL_AUTH_JWT_SECRET=your-jwt-signing-secret
LOCAL_AUTH_JWT_ISSUER=globi-server-local

SMTP_HOST=smtp.resend.com
SMTP_PORT=465
SMTP_SECURE=true
SMTP_USER=resend
SMTP_PASS=your-smtp-password
SMTP_FROM=Globi <noreply@notify.chius.cc>
```

### 5. Web Admin Panel
The backend hosts a simple browser dashboard accessible at `/admin`. Non-database admin user details are configured via hashes:
```env
ADMIN_USERNAME=admin
ADMIN_PASSWORD_HASH=your-sha256-password-hash  # echo -n "password" | sha256sum
ADMIN_SECRET_KEY=your-admin-session-secret-key
```

---

## Core Features

- **Robust Fallback Engine**: Chat operations fall back to DeepSeek transparently on DashScope timeouts or connection failure.
- **Zero-Trust Coupling**: Blind-mode client pairing uses simple 8-digit random codes (`/api/linking/`) avoiding heavy password schemes.
- **Active Probes**: `/api/health/live` and `/api/health/ready` check DB and Redis health, suitable for Kubernetes deployments.
- **Auditing Panel**: Track daily client audio uploads, assistant counts, and active connections at a glance.
