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

# 默认小助手路径留空，强制用户显式配置（或将 WebUI 放在小助手目录内时自动识别）
DEFAULT_ASSISTANT_DIR = ""

DEFAULT_WEBUI_CONFIG: Dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 8088,
    "password": "",
    "auth_enabled": False,
    "assistant_dir": "",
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
    # QQ 官方机器人推送与指令接入配置
    "qqbot_enabled": False,
    "qqbot_command_enabled": True,
    "qqbot_appid": "",
    "qqbot_client_secret": "",
    "qqbot_openid": "",
    "qqbot_group_openid": "",
    "qqbot_notify_update": True,
    "qqbot_notify_schedule": True,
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
    """获取当前配置的三月七小助手目录。未配置或失效时仅当 WebUI 目录本身即为小助手目录才回退，否则返回空串。"""
    cfg = load_webui_config()
    configured = str(cfg.get("assistant_dir") or "").strip()
    if configured and os.path.isdir(configured):
        return os.path.abspath(configured)
    if (
        os.path.isfile(os.path.join(WEBUI_ROOT, "main.py"))
        or os.path.isfile(os.path.join(WEBUI_ROOT, "March7th Assistant.exe"))
    ):
        return WEBUI_ROOT
    return ""

def require_assistant_dir() -> str:
    """获取已验证有效的三月七小助手目录，未配置或目录无效时抛出明确异常。"""
    base = get_assistant_dir()
    if not base or detect_assistant_mode(base) == "unknown":
        raise FileNotFoundError(
            "未配置有效的三月七小助手目录（未找到 main.py 或 March7th Assistant.exe），"
            "请先在「设置中心 → WebUI 服务设置」中配置「三月七小助手文件夹」"
        )
    return base

def detect_assistant_mode(target_dir: str = None) -> str:
    """识别目标目录的运行方式：executable / python_script / unknown"""
    base = os.path.abspath(target_dir) if target_dir else get_assistant_dir()
    if not base or not os.path.isdir(base):
        return "unknown"
    if os.path.exists(os.path.join(base, "March7th Assistant.exe")):
        return "executable"
    if os.path.exists(os.path.join(base, "main.py")):
        return "python_script"
    return "unknown"

def read_assistant_version(target_dir: str) -> str:
    """严格从目标目录的 assets/config/version.txt 读取版本，缺失时返回空串（不使用本地兜底副本）。"""
    if not target_dir or not os.path.isdir(target_dir):
        return ""
    version_file = os.path.join(target_dir, "assets", "config", "version.txt")
    if os.path.isfile(version_file):
        try:
            with open(version_file, "r", encoding="utf-8-sig") as f:
                return f.read().strip()
        except Exception:
            return ""
    return ""

def resolve_assistant_config_path(target_dir: str = None) -> str:
    """解析三月七小助手的 config.yaml 路径（兼容新版 userdata/config.yaml 与旧版根目录 config.yaml）。"""
    base = os.path.abspath(target_dir) if target_dir else require_assistant_dir()
    env_override = (os.environ.get("M7A_DATA_DIR") or "").strip()
    if env_override:
        data_dir = env_override if os.path.isabs(env_override) else os.path.abspath(os.path.join(base, env_override))
        return os.path.join(data_dir, "config.yaml")

    userdata_dir = os.path.join(base, "userdata")
    userdata_cfg = os.path.join(userdata_dir, "config.yaml")
    legacy_cfg = os.path.join(base, "config.yaml")

    if os.path.isfile(userdata_cfg):
        mig_file = os.path.join(userdata_dir, "migration.json")
        if os.path.isfile(mig_file) and os.path.isfile(legacy_cfg):
            try:
                with open(mig_file, "r", encoding="utf-8") as f:
                    if json.load(f).get("phase") == "moving":
                        return legacy_cfg
            except Exception:
                pass
        return userdata_cfg

    if os.path.isfile(legacy_cfg):
        return legacy_cfg

    if os.path.isdir(userdata_dir) or os.path.isfile(os.path.join(base, "utils", "paths.py")):
        return userdata_cfg

    return legacy_cfg

def build_dir_info(target_dir: str, is_default: bool = False) -> Dict[str, Any]:
    """检查并生成指定目录的环境信息字典"""
    if not target_dir or not os.path.isdir(target_dir):
        return {
            "path": target_dir or "",
            "is_default": is_default,
            "mode": "unknown",
            "has_exe": False,
            "has_main": False,
            "has_config": False,
            "config_rel_path": "",
            "has_assets": False,
            "has_git": False,
            "version": "",
            "valid": False,
        }
    base = os.path.abspath(target_dir)
    has_exe = os.path.exists(os.path.join(base, "March7th Assistant.exe"))
    has_main = os.path.exists(os.path.join(base, "main.py"))
    config_path = resolve_assistant_config_path(base)
    has_config = os.path.isfile(config_path)
    try:
        config_rel_path = os.path.relpath(config_path, base).replace("\\", "/")
    except ValueError:
        config_rel_path = config_path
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
        "config_rel_path": config_rel_path,
        "has_assets": has_assets,
        "has_git": has_git,
        "version": read_assistant_version(base),
        "valid": has_exe or has_main
    }
