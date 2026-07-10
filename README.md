## Globi-V 项目的主 server 程序

### PostgreSQL 与 Redis 配置

数据库和缓存通过环境变量接入，不要把密码硬编码进代码库。

PostgreSQL：

- `POSTGRES_HOST`
- `POSTGRES_PORT`，默认 `5432`
- `POSTGRES_USER`
- `POSTGRES_PASSWORD`
- `POSTGRES_DB`
- `POSTGRES_MIN_POOL_SIZE`，默认 `1`
- `POSTGRES_MAX_POOL_SIZE`，默认 `5`
- `POSTGRES_TIMEOUT`，默认 `10`

Redis：

- `REDIS_HOST`
- `REDIS_PORT`，默认 `6379`
- `REDIS_PASSWORD`
- `REDIS_DB`，默认 `0`
- `REDIS_TIMEOUT`，默认 `5`

示例：

```env
POSTGRES_HOST=your-postgres-host
POSTGRES_PORT=5432
POSTGRES_USER=<from-secret>
POSTGRES_PASSWORD=<from-secret>
POSTGRES_DB=<from-secret>

REDIS_HOST=your-redis-host
REDIS_PORT=6379
REDIS_PASSWORD=<from-secret>
REDIS_DB=0
```

健康检查接口：

- `GET /api/health/live`: 存活探针
- `GET /api/health/ready`: 就绪探针，会实际检查 PostgreSQL 和 Redis 连通性

### GitHub OAuth 登录

支持 GitHub 第三方登录。后端处理授权码交换 + JWT 签发，移动端流程：

```
App → POST /api/auth/oauth/github/authorize → 获取 GitHub 登录 URL
App 打开系统浏览器 → 用户授权 → GitHub 302 到后端 callback
后端换 code → 查用户信息 → 创建/关联账号 → 签发 JWT → 302 回 globi://auth-callback?token=xxx
```

环境变量：

```env
GITHUB_CLIENT_ID=your-client-id
GITHUB_CLIENT_SECRET=<from-secret>
OAUTH_CALLBACK_BASE_URL=https://api.example.com
```

### 盲人模式助手 API

当前已按 Flutter `fastapi.md` 契约补齐基础盲人助手接口：

- `POST /api/assistant/sessions`: 创建盲人模式助手会话
- `POST /api/assistant/chat`: 发送文本消息并返回 `assistant_message`
- `POST /api/assistant/speech-to-text`: 上传音频并返回识别后的文本
- `POST /api/assistant/text-to-speech`: 输入文本并返回音频二进制

说明：

- 助手会话当前依赖 Redis 保存上下文和限流状态。
- 如果 Redis 未配置，助手接口会返回标准错误 JSON，而不是 HTML 错误页。
- 当前助手已支持接入阿里云百炼和 DeepSeek 官方 API：
  - Chat: 优先 `qwen3.5-flash`，DashScope 5xx/超时时 fallback 到 `deepseek-v4-pro`
  - STT: `paraformer-v2`
  - TTS: `cosyvoice-v3-flash`

阿里云百炼配置：

```env
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
DASHSCOPE_AUDIO_BASE_URL=https://dashscope.aliyuncs.com/api/v1
DASHSCOPE_API_KEY=<from-secret>
DASHSCOPE_CHAT_MODEL=qwen3.5-flash
DASHSCOPE_STT_MODEL=paraformer-v2
DASHSCOPE_TTS_MODEL=cosyvoice-v3-flash
DASHSCOPE_TTS_VOICE=longxiaochun_v3
# optional
DASHSCOPE_TTS_WEBSOCKET_URL=wss://dashscope.aliyuncs.com/api-ws/v1/inference
```

DeepSeek fallback 配置：

```env
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_API_KEY=<from-secret>
DEEPSEEK_MODEL=deepseek-v4-pro
```

说明：

- `chat` 优先走 DashScope OpenAI 兼容接口；如果 DashScope 返回 5xx、超时或网络错误，并且配置了 `DEEPSEEK_API_KEY`，会 fallback 到 DeepSeek 官方 OpenAI 兼容接口。
- `paraformer-v2` 不支持直接传本地文件字节，后端会先把音频临时上传到 MinIO，再提交识别任务。
- `text-to-speech` 默认改为 `cosyvoice-v3-flash`，直接使用百炼内置音色，不再要求你先创建自定义 voice_id。
- 推荐默认音色是 `longxiaochun_v3`。如果你想换声音，只需要改 `DASHSCOPE_TTS_VOICE`。
- 常见可选音色示例：`longxiaochun_v3`、`longxiaoxia_v3`、`longanyun_v3`、`longanwen_v3`、`longanyang`。

MinIO / S3 兼容对象存储配置：

```env
MINIO_ENDPOINT=https://s3.example.com
MINIO_BUCKET=public
MINIO_ACCESS_KEY=<from-secret>
MINIO_SECRET_KEY=<from-secret>
MINIO_AUDIO_PREFIX=assistant-audio
MINIO_PRESIGNED_URL_EXPIRES_SECONDS=900
# optional: 如果你的对象可直接公网访问，建议显式填写
MINIO_PUBLIC_BASE_URL=https://s3.example.com/public
# optional: 仅当 MINIO_ENDPOINT 不带 http/https 时才需要
MINIO_SECURE=true
```

说明：

- STT 依赖 MinIO 或其他 S3 兼容对象存储，因为 `paraformer-v2` 需要公网可访问音频 URL。
- 如果配置了 `MINIO_PUBLIC_BASE_URL`，后端会直接返回公网对象地址。
- 如果未配置 `MINIO_PUBLIC_BASE_URL`，后端会回退到临时签名 URL。
- 当前 TTS 接口支持 `wav` 和 `mp3` 两种输出格式。

### 本地邮箱密码认证 API

后端内置本地邮箱密码登录链路，与 GitHub OAuth 并存。

- `POST /api/auth/local/register`: 提交 `email` 和 `password`，创建本地家属账号并发送 6 位邮箱验证码
- `POST /api/auth/local/verify-email`: 提交 `email` 和 `code`，完成邮箱验证
- `POST /api/auth/local/resend-verification-code`: 重新发送邮箱验证码
- `POST /api/auth/local/login`: 提交 `email` 和 `password`，返回本地 access token / refresh token
- `POST /api/auth/local/refresh`: 用本地 refresh token 刷新 access token
- `POST /api/auth/local/logout`: 撤销本地 refresh token
- `POST /api/auth/local/forgot-password`: 发送 6 位重置密码验证码
- `POST /api/auth/local/reset-password`: 提交 `email`、`code`、`new_password` 重置密码
- `POST /api/auth/local/change-password`: 登录态下提交 `old_password`、`new_password` 修改密码

说明：

- 所有 access token（本地或 GitHub）都可以访问 `/api/family/*` 接口。
- `GET /api/auth/me` 同时支持本地 token 和 GitHub token；本地账号返回 `source=local`，GitHub 返回 `source=github`。

推荐环境变量：

```env
LOCAL_AUTH_JWT_SECRET=<from-secret>
LOCAL_AUTH_JWT_ISSUER=globi-server-local
LOCAL_AUTH_JWT_ALGORITHM=HS256
LOCAL_AUTH_ACCESS_TOKEN_EXPIRES_MINUTES=15
LOCAL_AUTH_REFRESH_TOKEN_EXPIRES_DAYS=30
LOCAL_AUTH_PASSWORD_MIN_LENGTH=8
LOCAL_AUTH_EMAIL_CODE_LENGTH=6
LOCAL_AUTH_EMAIL_CODE_TTL_SECONDS=600
LOCAL_AUTH_RESET_CODE_TTL_SECONDS=600
LOCAL_AUTH_EMAIL_CODE_MAX_ATTEMPTS=5
LOCAL_AUTH_EMAIL_SEND_COOLDOWN_SECONDS=60
LOCAL_AUTH_RATE_LIMIT_WINDOW_SECONDS=60
LOCAL_AUTH_REGISTER_LIMIT_PER_WINDOW=5
LOCAL_AUTH_LOGIN_LIMIT_PER_WINDOW=10
LOCAL_AUTH_VERIFY_LIMIT_PER_WINDOW=10
LOCAL_AUTH_RESEND_LIMIT_PER_WINDOW=5
LOCAL_AUTH_FORGOT_PASSWORD_LIMIT_PER_WINDOW=5
LOCAL_AUTH_RESET_PASSWORD_LIMIT_PER_WINDOW=10
LOCAL_AUTH_OAUTH_REFRESH_LIMIT_PER_WINDOW=10
LOCAL_AUTH_OAUTH_LOGOUT_LIMIT_PER_WINDOW=20
```

邮件服务环境变量：

```env
SMTP_HOST=smtp.resend.com
SMTP_PORT=465
SMTP_SECURE=true
SMTP_USER=resend
SMTP_PASS=<from-secret>
SMTP_FROM=Your App <noreply@example.com>
SMTP_TIMEOUT_SECONDS=10
```

说明：

- 邮箱验证和重置密码都使用 6 位数字验证码。
- SMTP 凭据与 `LOCAL_AUTH_JWT_SECRET` 必须通过 Secret 注入，不要明文写入仓库。

### 管理后台

内建轻量运维管理后台，FastAPI + Jinja2 + Bootstrap 5。

- 地址: `/admin`
- 认证: 独立管理员账号（非数据库用户）

环境变量：

```env
ADMIN_USERNAME=admin
ADMIN_PASSWORD_HASH=<from-secret>  # echo -n "your-password" | sha256sum
ADMIN_SECRET_KEY=<from-secret>
```

页面：

- 仪表盘 — 系统健康概览 + 7 天调用趋势
- 家属账号 — 搜索、邮箱验证状态、关联盲人数量
- 盲人用户 — 搜索、在线状态、最近定位
- 用量统计 — 今日调用 + 30 天趋势（数据来自 Redis）

### 认证流程

1. 移动端调 `GET /api/auth/oauth/config` 获取可用登录方式。
2. **GitHub 登录**: 调 `POST /api/auth/oauth/github/authorize` → 打开系统浏览器授权 → 后端接收回调 → 签发 JWT。
3. **本地登录**: 现有邮箱密码登录流程不变。
4. 之后访问受保护接口时，统一带 `Authorization: Bearer <access_token>`。
5. access token 过期后调 `POST /api/auth/local/refresh` 刷新。
