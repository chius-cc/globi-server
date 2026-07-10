# Globi 管理后台设计

## 概述

FastAPI + Jinja2 渲染的轻量运维管理后台，Bootstrap 5 CDN 零构建，侧边栏布局。

## 页面结构

| 路由 | 页面 | 功能 |
|------|------|------|
| `/admin/login` | 登录页 | 管理员登录（独立密码） |
| `/admin` | 仪表盘 | 系统健康概览 + 统计数据 |
| `/admin/family-accounts` | 家属账号 | 列表、搜索（邮箱）、查看邮箱验证状态、关联盲人数量、冻结/解冻（禁止登录） |
| `/admin/blind-users` | 盲人用户 | 列表、查看所属家属、关联的绑定码状态、设备标签 |
| `/admin/usage` | 用量统计 | 聊天/STT/TTS 调用量趋势、活跃用户 |
| `/admin/settings` | 系统设置 | （留空，后续扩展） |

## 文件结构

```
app/admin/
  __init__.py           # 空
  routes.py             # 路由定义
  service.py            # 后台业务逻辑（查询统计等）
  utils.py              # auth 辅助
  templates/
    base.html           # 基础模板（侧边栏 + 顶栏）
    login.html          # 登录页
    dashboard.html      # 仪表盘
    family_accounts.html
    blind_users.html
    usage.html
```

## 认证方案

后台采用独立 Session 认证，不依赖现有 API 的 JWT：

1. 管理员凭据通过环境变量 `ADMIN_USERNAME` / `ADMIN_PASSWORD_HASH` 配置
2. 登录后写 Cookie Session（httponly + secure）
3. 所有 `/admin/*` 路由检查 Session

## 实现顺序

1. `app/admin/__init__.py` + `app/admin/templates/base.html`
2. `app/admin/routes.py` + 登录页
3. 仪表盘
4. 家属账号列表
5. 盲人用户列表
6. 用量统计
7. 注册路由到 `app/main.py`

## 技术细节

- **CSS/JS**: Bootstrap 5 + Bootstrap Icons (CDN)
- **Session**: `itsdangerous`（FastAPI 自带依赖中已有 `python-jose`，再用 `itsdangerous` 做 session 签名）
- **Chart**: Chart.js (CDN) 用于用量统计图表
- **表格**: Bootstrap Table 或手动 server-side 分页
