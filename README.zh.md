<p align="right">
  <a href="./README.md">English</a> | 简体中文
</p>

<h1 align="center">globi-server</h1>

<p align="center">
  Globi (领航助手) 后端服务程序 — 专为视障人士及其家属设计的辅助安全通信平台核心后端。
</p>

<p align="center">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-blue.svg">
  <img alt="Language" src="https://img.shields.io/badge/Language-Python-3776AB.svg">
  <img alt="Framework" src="https://img.shields.io/badge/Framework-FastAPI-009688.svg">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-Support-2496ED.svg">
</p>

## 项目简介

`globi-server` 为 Globi 移动端应用提供安全、高性能的数据支撑与业务逻辑。包含视障用户的语音 AI 交互、实时位置上报、家属配对管理及轻量运维管理后台。

| 形态 / 模块 | 说明 | 核心技术 |
|---|---|---|
| **AI 语音助手** | 包含语音识别 (STT)、大模型对话、语音合成 (TTS) | 阿里云百炼 SDK、DeepSeek API、MinIO |
| **用户认证** | 支持本地邮箱密码及 GitHub OAuth 第三方登录认证 | JWT (HS256)、SMTP 邮件服务 |
| **位置与绑定** | 视障端实时位置上报与盲人/家属账号的 8 位码免密配对 | PostgreSQL、Redis |
| **运维管理后台** | 监控系统运行状态、查询用户列表、分析接口调用用量趋势 | Jinja2 模板、Bootstrap 5 |

## 环境要求

| 任务 / 服务 | 最低要求 | 用途 |
|---|---|---|
| **Python** | 3.10+ | 运行 FastAPI 主应用 |
| **PostgreSQL** | 15+ | 关系型数据持久化存储（用户、位置及绑定历史） |
| **Redis** | 7+ | 会话状态上下文、全局限流控制及用量计数 |
| **MinIO / S3** | 兼容 S3 协议 API | 用于 STT 识别前暂存音频文件 |
| **SMTP 服务** | 任意标准邮件服务器 | 发送本地邮箱注册及找回密码验证码 |

## 快速开始

### 本地开发部署

1. **克隆仓库：**
   ```bash
   git clone https://github.com/chius-me/globi-server.git
   cd globi-server
   ```

2. **配置虚拟环境并安装依赖：**
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

3. **配置环境变量：**
   在项目根目录下创建 `.env` 文件，具体变量定义请参考下方的 [环境变量配置参考](#环境变量配置参考)。

4. **启动服务：**
   ```bash
   fastapi dev app/main.py --port 8000
   # 或者：uvicorn app.main:app --reload --port 8000
   ```
   访问 `http://localhost:8000/docs` 可查看并调试 API 接口。

### 使用 Docker 运行

使用 Docker Compose 一键启动主应用及 PostgreSQL 和 Redis 容器：
```bash
docker compose up -d --build
# 访问 http://localhost:30080/api/health/live 测试服务是否正常启动
```

---

## 环境变量配置参考

### 1. 数据库与缓存配置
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

### 2. AI 助手配置 (阿里云百炼 & DeepSeek)
- **语音识别 (STT)**：使用 `paraformer-v2` 模型。由于该模型需要公网可访问的音频 URL，上传的录音会先在 MinIO 暂存。
- **AI 对话 (Chat)**：默认优先调用百炼 `qwen3.5-flash`；当百炼服务返回 5xx、超时或不可达时，会自动 fallback 到 DeepSeek 官方的 `deepseek-v4-pro`。
- **语音合成 (TTS)**：使用 `cosyvoice-v3-flash` 模型，默认推荐音色为 `longxiaochun_v3`。

```env
DASHSCOPE_API_KEY=your-dashscope-key
DASHSCOPE_CHAT_MODEL=qwen3.5-flash
DASHSCOPE_STT_MODEL=paraformer-v2
DASHSCOPE_TTS_MODEL=cosyvoice-v3-flash
DASHSCOPE_TTS_VOICE=longxiaochun_v3

DEEPSEEK_API_KEY=your-deepseek-key
DEEPSEEK_MODEL=deepseek-v4-pro
```

### 3. MinIO / S3 对象存储配置
```env
MINIO_ENDPOINT=http://localhost:9000
MINIO_BUCKET=globi
MINIO_ACCESS_KEY=minio-access-key
MINIO_SECRET_KEY=minio-secret-key
MINIO_AUDIO_PREFIX=assistant-audio
MINIO_PRESIGNED_URL_EXPIRES_SECONDS=900
MINIO_PUBLIC_BASE_URL=http://localhost:9000/globi # 可选
```

### 4. 身份认证与邮件服务配置
支持 GitHub 三方授权和本地邮箱验证码流：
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

### 5. 运维管理后台配置
管理员可在浏览器中访问 `/admin` 进入后台。管理员密码为独立的明文 SHA256 值：
```env
ADMIN_USERNAME=admin
ADMIN_PASSWORD_HASH=your-sha256-password-hash  # echo -n "password" | sha256sum
ADMIN_SECRET_KEY=your-admin-session-secret-key
```

---

## 核心特性

- **双重智能容灾**：Chat 模块在百炼超时或遭遇调用受限时，零延迟自动切换至 DeepSeek 备用链路。
- **免密快速绑定**：视障客户端使用 8 位随机配对码（生成于家属端），免去了传统的繁琐注册绑定流程。
- **Kubernetes 就绪**：提供了 `/api/health/live`（存活）和 `/api/health/ready`（就绪，实际验证 DB/Redis 连通性）探针接口。
- **直观的监控仪表**：集成轻量 Jinja 控制面板，方便管理员查看今日 API 调用统计与注册用户状态。
