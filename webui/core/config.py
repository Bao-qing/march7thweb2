import os
import json
import time
from typing import Dict, Any, Tuple

# WebUI 项目根目录 (webui2 所在目录)
WEBUI_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEBUI_CONFIG_PATH = os.path.join(WEBUI_ROOT, "webui_config.json")
WEBUI_CONFIG_EXAMPLE_PATH = os.path.join(WEBUI_ROOT, "webui_config.example.json")
RESOURCES_DIR = os.path.join(WEBUI_ROOT, "webui", "resources")
STATIC_DIR = os.path.join(WEBUI_ROOT, "webui", "static")

# 默认偏好的三月七小助手路径 (在当前机器上的实际位置)
DEFAULT_ASSISTANT_DIR = r"F:\Mihoyo\March7thAssistant"

DEFAULT_WEBUI_CONFIG: Dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 8088,
    "password": "",
    "auth_enabled": False,
    "assistant_dir": DEFAULT_ASSISTANT_DIR if os.path.isdir(DEFAULT_ASSISTANT_DIR) else "",
    "max_logs": 3000,
    "session_days": 7,
    "auto_update_enabled": True,
    # 自动检查频率，可选 1h / 3h / 6h / 12h / daily（daily 时使用 auto_update_time）
    "auto_update_interval": "6h",
    "auto_update_time": "08:00",
    # 自定义更新命令：留空则默认执行 git pull + 子模块更新
    "update_command": "",
    "onebot_enabled": False,
    "onebot_endpoint": "",
    "onebot_token": "",
    "onebot_user_id": "",
    "onebot_group_id": "",
    "onebot_notify_update": True,
    "onebot_notify_schedule": True,
    # OneBot 接收端（指令控制）配置
    "onebot_server_enabled": False,
    "onebot_server_port": 5701,
    "onebot_server_host": "127.0.0.1",
    "onebot_server_secret": "",
    "onebot_server_prefix": "/",
    "onebot_server_allowed_users": "",
    "onebot_server_allowed_groups": "",
    "onebot_server_reply_at": True,
    "schedules": {
        "tasks": [],
        "history": []
    }
}

# 缓存的运行时配置
_runtime_config: Dict[str, Any] = {}
_cli_overrides: Dict[str, Any] = {}

def set_cli_override(key: str, value: Any):
    """设置通过 CLI 命令行传入的最高优先级覆盖项 (如 --host, --port, -P)"""
    if value is not None:
        _cli_overrides[key] = value

def load_webui_config() -> Dict[str, Any]:
    """读取 webui_config.json，并合并默认配置与 CLI 覆盖项"""
    global _runtime_config
    cfg = json.loads(json.dumps(DEFAULT_WEBUI_CONFIG))
    if os.path.exists(WEBUI_CONFIG_PATH):
        try:
            with open(WEBUI_CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception as e:
            print(f"[Config] 加载 webui_config.json 出错: {e}")
    elif os.path.exists(WEBUI_CONFIG_EXAMPLE_PATH):
        try:
            with open(WEBUI_CONFIG_EXAMPLE_PATH, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception as e:
            pass
    else:
        # 首次运行自动保存默认配置
        try:
            with open(WEBUI_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # 应用 CLI 传入的覆盖
    cfg.update(_cli_overrides)
    _runtime_config = cfg
    return cfg

def save_webui_config(updates: Dict[str, Any]) -> Tuple[bool, str]:
    """保存更新到 webui_config.json"""
    cfg = load_webui_config()
    cfg.update(updates)
    try:
        tmp_path = WEBUI_CONFIG_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        if os.path.exists(WEBUI_CONFIG_PATH):
            os.replace(tmp_path, WEBUI_CONFIG_PATH)
        else:
            os.rename(tmp_path, WEBUI_CONFIG_PATH)
        return True, "WebUI 配置保存成功"
    except Exception as e:
        return False, f"保存 WebUI 配置失败: {e}"

def get_assistant_dir() -> str:
    """获取当前配置的三月七小助手目录。若未指定或失效则尝试探测已知路径。"""
    cfg = load_webui_config()
    configured = str(cfg.get("assistant_dir") or "").strip()
    if configured and os.path.isdir(configured):
        return os.path.abspath(configured)
    if os.path.isdir(DEFAULT_ASSISTANT_DIR):
        return os.path.abspath(DEFAULT_ASSISTANT_DIR)
    return WEBUI_ROOT

def detect_assistant_mode(target_dir: str = None) -> str:
    """识别目标目录的运行方式：executable / python_script / unknown"""
    base = os.path.abspath(target_dir) if target_dir else get_assistant_dir()
    if os.path.exists(os.path.join(base, "March7th Assistant.exe")):
        return "executable"
    if os.path.exists(os.path.join(base, "main.py")):
        return "python_script"
    return "unknown"

def read_assistant_version(target_dir: str) -> str:
    """从目标目录的 assets/config/version.txt 读取版本"""
    version_file = os.path.join(target_dir, "assets", "config", "version.txt")
    if os.path.exists(version_file):
        try:
            with open(version_file, "r", encoding="utf-8-sig") as f:
                return f.read().strip()
        except Exception:
            pass
    bundled = os.path.join(RESOURCES_DIR, "config", "version.txt")
    if os.path.exists(bundled):
        try:
            with open(bundled, "r", encoding="utf-8-sig") as f:
                return f.read().strip()
        except Exception:
            pass
    return "v1.0.0"

def build_dir_info(target_dir: str, is_default: bool = False) -> Dict[str, Any]:
    """检查并生成指定目录的环境信息字典"""
    base = os.path.abspath(target_dir)
    has_exe = os.path.exists(os.path.join(base, "March7th Assistant.exe"))
    has_main = os.path.exists(os.path.join(base, "main.py"))
    has_config = os.path.exists(os.path.join(base, "config.yaml"))
    has_assets = os.path.exists(os.path.join(base, "assets"))
    has_git = os.path.exists(os.path.join(base, ".git"))
    mode = "executable" if has_exe else ("python_script" if has_main else "unknown")

    return {
        "path": base,
        "is_default": is_default,
        "mode": mode,
        "has_exe": has_exe,
        "has_main": has_main,
        "has_config": has_config,
        "has_assets": has_assets,
        "has_git": has_git,
        "version": read_assistant_version(base),
        "valid": has_exe or has_main
    }
