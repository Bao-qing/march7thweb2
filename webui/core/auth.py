import os
import secrets
from typing import Dict, Any
from .config import load_webui_config

def get_configured_password() -> str:
    """获取当前配置的 WebUI 访问密码"""
    env_pwd = os.environ.get("MARCH7TH_WEBUI_PASSWORD")
    if env_pwd:
        return env_pwd.strip()
    cfg = load_webui_config()
    return str(cfg.get("password") or "").strip()

def is_auth_enabled() -> bool:
    """判断当前是否需要密码认证（配置了密码即需要认证）"""
    if os.environ.get("MARCH7TH_WEBUI_PASSWORD"):
        return True
    cfg = load_webui_config()
    # 只要设置了密码，且 auth_enabled 不为 False，就要求密码认证
    pwd = str(cfg.get("password") or "").strip()
    if not pwd:
        return False
    return bool(cfg.get("auth_enabled", True))

def verify_password(password: str) -> bool:
    """验证输入的密码是否与配置相符"""
    configured = get_configured_password()
    if not is_auth_enabled() or not configured:
        return True
    return bool(password and secrets.compare_digest(password, configured))

def verify_token(token: str) -> bool:
    """密码即 Token：直接验证客户端传来的 Token 是否就是访问密码"""
    return verify_password(token)

def extract_token_from_request(headers: Dict[str, str], cookies: Dict[str, str], query: Dict[str, str]) -> str:
    """从 HTTP 请求中提取密码/Token (优先 Authorization: Bearer, 其次 X-Auth-Token, Cookie, Query)"""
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
