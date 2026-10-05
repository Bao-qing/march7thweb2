import os
import json
import time
import secrets
from typing import Dict, Any
from .config import load_webui_config, WEBUI_ROOT

SESSION_CACHE_FILE = os.path.join(WEBUI_ROOT, ".session_cache.json")

# 活跃会话内存存储 {token: {"created_at": float, "last_active": float, "expires_at": float}}
_ACTIVE_SESSIONS: Dict[str, Dict[str, float]] = {}

def _load_sessions_from_disk():
    global _ACTIVE_SESSIONS
    if os.path.exists(SESSION_CACHE_FILE):
        try:
            with open(SESSION_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            if isinstance(data, dict):
                _ACTIVE_SESSIONS = {
                    k: v for k, v in data.items()
                    if isinstance(v, dict) and v.get("expires_at", 0) > now
                }
        except Exception:
            _ACTIVE_SESSIONS = {}

def _save_sessions_to_disk():
    try:
        now = time.time()
        valid = {
            k: v for k, v in _ACTIVE_SESSIONS.items()
            if isinstance(v, dict) and v.get("expires_at", 0) > now
        }
        tmp = SESSION_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(valid, f, ensure_ascii=False)
        if os.path.exists(SESSION_CACHE_FILE):
            os.replace(tmp, SESSION_CACHE_FILE)
        else:
            os.rename(tmp, SESSION_CACHE_FILE)
    except Exception:
        pass

# 模块加载时初始化本地已保存的 Session
_load_sessions_from_disk()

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
    _save_sessions_to_disk()
    return token

def verify_token(token: str) -> bool:
    """验证会话 Token 是否有效"""
    if not is_auth_enabled():
        return True
    if not token:
        return False
    if token not in _ACTIVE_SESSIONS:
        _load_sessions_from_disk()
    if token not in _ACTIVE_SESSIONS:
        return False
    session = _ACTIVE_SESSIONS[token]
    now = time.time()
    if now > session.get("expires_at", 0):
        _ACTIVE_SESSIONS.pop(token, None)
        _save_sessions_to_disk()
        return False
    session["last_active"] = now
    return True

def destroy_session(token: str):
    """注销指定 Token"""
    if token:
        _ACTIVE_SESSIONS.pop(token, None)
        _save_sessions_to_disk()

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
