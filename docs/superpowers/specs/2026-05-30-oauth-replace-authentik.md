# OAuth 多平台登录 — 替换 Authentik

## 概述

删除 Authentik OIDC，改为自建多平台 OAuth 登录（GitHub、Microsoft、QQ）。OAuth 登录后签发与本地账号兼容的 JWT，现有 `linking/*` 等模块完全无需修改。

## 文件变更

### 删除
| 文件 | 原因 |
|------|------|
| `app/auth/service.py` | 纯 Authentik OIDC 逻辑 |
| `app/auth/schemas.py` → 6 个 Authentik schema | AuthConfigResponse, AuthorizeUrl*, TokenExchangeRequest, Logout* |

### 修改
| 文件 | 改动 |
|------|------|
| `app/core/config.py` | 删 `AUTHENTIK_*` (10个)，加 `GITHUB_*` `MICROSOFT_*` `QQ_*` |
| `app/auth/routes.py` | 删 5 条 Authentik 路由，加 `/api/auth/oauth/{provider}/authorize` + `/api/auth/oauth/{provider}/cb` |
| `app/auth/deps.py` | 移入 `verify_access_token`（原在 service.py），改验证逻辑 |
| `app/auth/storage.py` | 加 `oauth_accounts` 表 |
| `app/main.py` | 更新描述 |

### 新增
| 文件 | 内容 |
|------|------|
| `app/auth/oauth_service.py` | 统一 OAuth 处理器：authorize URL、code 交换、用户查询、账号关联、JWT 签发 |

## 统一 JWT 策略

OAuth 登录后签发的 JWT 与本地账号格式一致：

```python
{
    "sub": family_sub,           # 统一格式 "github_xxx" | "ms_xxx" | "qq_xxx"
    "email": "...",
    "preferred_username": "...",
    "iss": "globi-server-local", # 同一 issuer
    "iat": ...,
    "exp": ...,
    "token_use": "access",
    "source": "github" | "microsoft" | "qq"  # 区分来源
}
```

`is_local_access_token()` 检查 `iss == "globi-server-local"` 且 `token_use == "access"` 通过，
然后由 `LOCAL_AUTH_JWT_SECRET` 验签——**OAuth token 走同一路径**。

## DB 新表

```sql
CREATE TABLE IF NOT EXISTS oauth_accounts (
    provider TEXT NOT NULL,          -- github | microsoft | qq
    provider_user_id TEXT NOT NULL,  -- 平台用户 ID
    family_sub TEXT NOT NULL REFERENCES local_family_accounts(family_sub) ON DELETE CASCADE,
    email TEXT,
    name TEXT,
    avatar_url TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (provider, provider_user_id)
);
```

用户第一次通过某平台登录时 → 创建 `local_family_accounts` + `oauth_accounts`
后续登录 → 查 `oauth_accounts` → 直接签发 JWT

## 移动端流程

```
App → POST /api/auth/oauth/github/authorize
  ← { url: "https://github.com/login/oauth/authorize?..." }

App 打开系统浏览器 → 用户授权 → 平台 302 到后端 callback
后端换 code → 查用户信息 → 创建/关联账号 → 签发 JWT → 302 回 app scheme

App 拦截 globi://auth-callback?token=xxx → 存 token → 完成
```

## 三个平台差异

| | GitHub | Microsoft | QQ |
|--|--------|-----------|-----|
| authorize | `https://github.com/login/oauth/authorize` | `https://login.microsoftonline.com/common/oauth2/v2.0/authorize` | `https://graph.qq.com/oauth2.0/authorize` |
| token | `https://github.com/login/oauth/access_token` | `https://login.microsoftonline.com/common/oauth2/v2.0/token` | `https://graph.qq.com/oauth2.0/token` |
| userinfo | `https://api.github.com/user` | `https://graph.microsoft.com/v1.0/me` | `https://graph.qq.com/user/get_user_info` |
| 用户 ID | `id` (int) | `id` (string) | `openid` |
| 用户邮箱 | `email` (需 user:email scope) | `mail` 或 `userPrincipalName` | 无（需单独申请） |
| 头像 | `avatar_url` | 无（需 Graph API） | `figureurl_qq_2` |

## 实施顺序

1. `config.py` 配置 + `oauth_accounts` 表
2. `deps.py` 改造（verify_access_token 移入 + 简化）
3. `oauth_service.py` 统一处理器
4. `routes.py` 删旧加新
5. 删除 `service.py`、清理 schemas
6. 更新 docker-compose + CI/CD
