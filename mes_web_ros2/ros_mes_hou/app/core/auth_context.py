"""认证上下文解析：只做尽力解析，不校验权限，也不抛登录异常。

放在 app.core 是因为请求日志中间件（app.core.request_log）也需要知道操作员
用户名。若把函数留在 app.api.deps，app.core 就会反向依赖 app.api，形成分层
倒置。解码规则与登录/鉴权完全一致（同一 SECRET_KEY / ALGORITHM）。
"""
from __future__ import annotations

from jose import jwt

from app.core.security import ALGORITHM, SECRET_KEY


def resolve_operator_from_authorization(auth_header: str | None) -> str:
    """从 Authorization 头尽力解析操作员用户名（仅用于日志，不校验权限、不打印 Token）。"""
    text = (auth_header or "").strip()
    if not text.lower().startswith("bearer "):
        return "anonymous"
    token = text[7:].strip()
    if not token:
        return "anonymous"
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return str(payload.get("sub") or "anonymous")
    except Exception:
        return "anonymous"
