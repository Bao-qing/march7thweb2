import os
import time
import secrets
from typing import Dict, Any
from .config import load_webui_config

# 活跃会话内存存储 {token: {"created_at": float, "last_active": float, "expires_at": float}}
_ACTIVE_SESSIONS: Dict[str, Dict[str, float]] = {}

def get_configured_password() -> str:
    """获取当前配置的 WebUI 登录密码"""
    env_pwd = os.environ.get("MARCH7TH_WEBUI_PASSWORD")
    if env_pwd:
        return env_pwd.strip()
    cfg = load_webui_config()
    return str(cfg.get("password") or "").strip()

def is_auth_enabled() -> bool:
    """判断当前是否需要登录密码认证"""
    if os.environ.get("MARCH7TH_WEBUI_PASSWORD"):
        return True
    cfg = load_webui_config()
    return bool(cfg.get("auth_enabled") and cfg.get("password"))

def verify_password(password: str) -> bool:
    """验证输入的密码是否与配置相符"""
    configured = get_configured_password()
    if not is_auth_enabled():
        return True
    return bool(password and secrets.compare_digest(password, configured))

def create_session() -> str:
    """为登录成功的客户端生成新的 Session Token"""
    cfg = load_webui_config()
    days = int(cfg.get("session_days") or 7)
    token = secrets.token_urlsafe(32)
    now = time.time()
    _ACTIVE_SESSIONS[token] = {
        "created_at": now,
        "last_active": now,
        "expires_at": now + days * 86400
    }
    return token

def verify_token(token: str) -> bool:
    """验证会话 Token 是否有效"""
    if not is_auth_enabled():
        return True
    if not token or token not in _ACTIVE_SESSIONS:
        return False
    session = _ACTIVE_SESSIONS[token]
    now = time.time()
    if now > session.get("expires_at", 0):
        _ACTIVE_SESSIONS.pop(token, None)
        return False
    session["last_active"] = now
    return True

def destroy_session(token: str):
    """注销指定 Token"""
    if token:
        _ACTIVE_SESSIONS.pop(token, None)

def extract_token_from_request(headers: Dict[str, str], cookies: Dict[str, str], query: Dict[str, str]) -> str:
    """从 HTTP 请求中提取 Token (支持 Authorization Header, X-Auth-Token, Cookie, Query 参数)"""
    auth_header = headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    if "X-Auth-Token" in headers:
        return headers["X-Auth-Token"].strip()
    if "m7a_session" in cookies:
        return cookies["m7a_session"].strip()
    if "token" in query:
        return query["token"].strip()
    return ""
