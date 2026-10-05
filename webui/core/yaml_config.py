import os
import re
import copy
import json
import tempfile
import threading
from typing import Dict, Any, Tuple, List, Optional
from ruamel.yaml import YAML

from .config import get_assistant_dir, RESOURCES_DIR

_YAML_LOCK = threading.Lock()

def _make_yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    return y

def get_config_path() -> str:
    return os.path.join(get_assistant_dir(), "config.yaml")

def get_example_config_path() -> str:
    target_example = os.path.join(get_assistant_dir(), "assets", "config", "config.example.yaml")
    if os.path.isfile(target_example):
        return target_example
    return os.path.join(RESOURCES_DIR, "config", "config.example.yaml")

def _recursive_update(target: Any, updates: Any):
    """递归原地更新字典/CommentedMap，保留其上的注释与格式元数据。"""
    if isinstance(target, dict) and isinstance(updates, dict):
        for k, v in updates.items():
            if k in target and isinstance(target[k], dict) and isinstance(v, dict):
                _recursive_update(target[k], v)
            else:
                target[k] = v
    else:
        raise TypeError("Both target and updates must be dict-like")

def _to_plain(val: Any) -> Any:
    """递归将 ruamel.yaml 的 CommentedMap/CommentedSeq 转换为普通 Python dict/list/标量。"""
    if isinstance(val, dict):
        return {k: _to_plain(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_to_plain(v) for v in val]
    return val

def load_march7th_config() -> Dict[str, Any]:
    """读取三月七小助手配置并返回纯净的 Python dict。"""
    with _YAML_LOCK:
        y = _make_yaml()
        config_path = get_config_path()
        if os.path.isfile(config_path):
            try:
                with open(config_path, "r", encoding="utf-8-sig") as f:
                    data = y.load(f)
                    if isinstance(data, dict):
                        return _to_plain(data)
            except Exception as e:
                print(f"[YamlConfig] 读取 {config_path} 出错: {e}")

        example_path = get_example_config_path()
        if os.path.isfile(example_path):
            try:
                with open(example_path, "r", encoding="utf-8-sig") as f:
                    data = y.load(f)
                    if isinstance(data, dict):
                        return _to_plain(data)
            except Exception as e:
                print(f"[YamlConfig] 读取示例配置 {example_path} 出错: {e}")

        return {}

def save_march7th_config(updates: Dict[str, Any]) -> Tuple[bool, str]:
    """以带注释的模板为基底进行原地合并，写入时保留全部注释。"""
    if not isinstance(updates, dict):
        return False, "更新参数必须为字典"

    with _YAML_LOCK:
        y = _make_yaml()
        config_path = get_config_path()
        example_path = get_example_config_path()

        base_tree = None
        has_existing_comments = False

        if os.path.isfile(config_path):
            try:
                with open(config_path, "r", encoding="utf-8-sig") as f:
                    txt = f.read()
                    if "#" in txt:
                        has_existing_comments = True
                with open(config_path, "r", encoding="utf-8-sig") as f:
                    loaded = y.load(f)
                    if isinstance(loaded, dict):
                        base_tree = loaded
            except Exception as e:
                print(f"[YamlConfig] 现有配置解析警告: {e}")

        if not has_existing_comments and os.path.isfile(example_path):
            try:
                with open(example_path, "r", encoding="utf-8-sig") as f:
                    template_tree = y.load(f)
                if isinstance(template_tree, dict):
                    if base_tree:
                        _recursive_update(template_tree, _to_plain(base_tree))
                    base_tree = template_tree
            except Exception as e:
                print(f"[YamlConfig] 加载模板示例失败: {e}")

        if base_tree is None:
            base_tree = y.load("{}") or {}

        _recursive_update(base_tree, copy.deepcopy(updates))

        target_dir = os.path.dirname(os.path.abspath(config_path))
        os.makedirs(target_dir, exist_ok=True)

        tmp_fd, tmp_path = tempfile.mkstemp(
            prefix=f"{os.path.basename(config_path)}.",
            suffix=".tmp",
            dir=target_dir
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                y.dump(base_tree, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, config_path)
            return True, "配置保存成功"
        except Exception as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return False, f"写入配置文件失败: {e}"

def parse_typed_value(raw_val: Any, val_type: str) -> Any:
    """根据类型转换输入值。"""
    if val_type == "bool":
        if isinstance(raw_val, str):
            return raw_val.strip().lower() in ("true", "1", "yes", "on")
        return bool(raw_val)
    elif val_type in ("int", "number"):
        try:
            val_str = str(raw_val).strip()
            return int(float(val_str))
        except (ValueError, TypeError):
            return 0
    elif val_type == "float":
        try:
            return float(raw_val)
        except (ValueError, TypeError):
            return 0.0
    elif val_type in ("list", "dict", "json"):
        if isinstance(raw_val, str):
            try:
                return json.loads(raw_val)
            except Exception:
                return raw_val
        return raw_val
    else:
        return str(raw_val) if raw_val is not None else ""

def save_single_config(key: str, value: Any, val_type: str = "str") -> Tuple[bool, str]:
    if not key or not str(key).strip():
        return False, "配置键名不能为空"
    key = str(key).strip()
    parsed_val = parse_typed_value(value, val_type)
    return save_march7th_config({key: parsed_val})

def load_instance_names() -> Dict[str, Any]:
    cand1 = os.path.join(get_assistant_dir(), "assets", "config", "instance_names.json")
    if os.path.isfile(cand1):
        try:
            with open(cand1, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass

    cand2 = os.path.join(RESOURCES_DIR, "config", "instance_names.json")
    if os.path.isfile(cand2):
        try:
            with open(cand2, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

# =========================================================================
# 官方 22 种推送渠道元数据（按官方自定义使用频率排序）
# 包含 display_name、description、support_image、tutorial（HTML 说明）
# 以及所有参数字段定义，与官方 setting_interface.py 完全对齐
# =========================================================================

NOTIFY_PROVIDERS: List[Dict[str, Any]] = [
    {
        "id": "winotify",
        "display_name": "Windows",
        "description": "Windows 原生通知",
        "support_image": False,
        "has_tutorial": False,
        "params": []
    },
    {
        "id": "telegram",
        "display_name": "Telegram",
        "description": "通常需要可访问 Telegram 网络",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "token", "title": "机器人令牌", "description": "获取方式：创建 Bot → @BotFather → /newbot → 获取 Token", "type": "text"},
            {"name": "userid", "title": "用户/群组 ID", "description": "接收通知的用户 ID 或群组 ID（以 - 开头）", "type": "text"},
            {"name": "api_url", "title": "自定义 API 地址", "description": "可选参数，自定义 Telegram API 地址，例如 api.telegram.org", "type": "text"},
            {"name": "proxies", "title": "代理配置", "description": "可选参数，例如 127.0.0.1:10808 或 socks5://127.0.0.1:1080，不填则使用系统 PAC 代理", "type": "text"},
            {"name": "thread_id", "title": "话题 ID", "description": "可选参数，开启 Topics 功能的群组需要填写对应的话题 ID", "type": "text"}
        ]
    },
    {
        "id": "onebot",
        "display_name": "OneBot",
        "description": "适用于 OneBot 协议（QQ 机器人）",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "endpoint", "title": "服务地址", "description": "OneBot 服务端点地址，例如 http://127.0.0.1:3000", "type": "text"},
            {"name": "token", "title": "访问令牌", "description": "可选参数，用于接口鉴权的 Access Token", "type": "text"},
            {"name": "user_id", "title": "目标 QQ", "description": "可选参数，私聊接收通知的目标 QQ 号", "type": "text"},
            {"name": "group_id", "title": "目标群号", "description": "可选参数，群消息接收通知的目标 QQ 群号", "type": "text"}
        ]
    },
    {
        "id": "wechatworkbot",
        "display_name": "企业微信机器人",
        "description": "企业微信机器人消息推送",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "key", "title": "机器人 Key", "description": "在企业微信群添加机器人获取的 webhook key", "type": "text"},
            {"name": "webhook_url", "title": "自定义 Webhook 地址", "description": "可选参数，自定义 Webhook 地址，不填则使用默认地址", "type": "text"}
        ]
    },
    {
        "id": "smtp",
        "display_name": "SMTP",
        "description": "常用于邮箱提醒",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "host", "title": "SMTP 服务器", "description": "SMTP 服务器地址，例如 smtp.qq.com", "type": "text"},
            {"name": "port", "title": "端口", "description": "SMTP 端口，SSL 默认 465，TLS 默认 587", "type": "text"},
            {"name": "user", "title": "用户名", "description": "邮箱账号，通常为完整邮箱地址", "type": "text"},
            {"name": "password", "title": "授权码/密码", "description": "邮箱授权码（非邮箱登录密码）", "type": "text"},
            {"name": "From", "title": "发件人", "description": "可选参数，发件人邮箱，不填则同用户名", "type": "text"},
            {"name": "To", "title": "收件人", "description": "可选参数，收件人邮箱，不填则发给自己", "type": "text"},
            {"name": "ssl", "title": "启用 SSL", "description": "通常配合 465 端口使用", "type": "bool"},
            {"name": "starttls", "title": "启用 STARTTLS", "description": "通常配合 587 端口使用", "type": "bool"},
            {"name": "ssl_unverified", "title": "允许不安全证书", "description": "跳过 SSL 证书校验，仅自建服务器使用", "type": "bool"},
            {"name": "plain_text", "title": "纯文本模式", "description": "使用纯文本而非 HTML 发送邮件", "type": "bool"}
        ]
    },
    {
        "id": "serverchanturbo",
        "display_name": "Server酱·Turbo版",
        "description": "微信推送，适合轻量通知",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "sctkey", "title": "SendKey", "description": "在 sct.ftqq.com 获取的 SendKey", "type": "text"},
            {"name": "channel", "title": "推送通道", "description": "可选参数，自定义消息通道（如 9=企业微信应用）", "type": "text"},
            {"name": "openid", "title": "接收人 OpenID", "description": "可选参数，推送给指定用户", "type": "text"}
        ]
    },
    {
        "id": "lark",
        "display_name": "飞书",
        "description": "飞书机器人推送",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "webhook", "title": "Webhook 地址", "description": "飞书群机器人的完整 Webhook 地址", "type": "text"},
            {"name": "secret", "title": "签名密钥", "description": "可选参数，安全设置中的签名校验密钥", "type": "text"},
            {"name": "keyword", "title": "自定义关键词", "description": "可选参数，安全设置中的自定义关键词", "type": "text"},
            {"name": "imageenable", "title": "启用图片推送", "description": "开启图片推送需要配置飞书应用凭证", "type": "bool"},
            {"name": "appid", "title": "应用 App ID", "description": "可选参数，推送图片时需要配置", "type": "text"},
            {"name": "secret", "title": "应用 App Secret", "description": "可选参数，推送图片时需要配置", "type": "text"},
            {"name": "content", "title": "消息内容模板", "description": "可选参数，自定义消息格式", "type": "text"}
        ]
    },
    {
        "id": "pushplus",
        "display_name": "Pushplus",
        "description": "Pushplus 通知服务",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "token", "title": "用户 Token", "description": "在 www.pushplus.plus 个人中心获取的 Token", "type": "text"},
            {"name": "channel", "title": "发送渠道", "description": "可选参数，wechat(默认)、webhook、cp 等", "type": "text"},
            {"name": "webhook", "title": "Webhook 编码", "description": "可选参数，发送到指定的 Webhook 机器人", "type": "text"},
            {"name": "callbackUrl", "title": "回调地址", "description": "可选参数，发送结果回调地址", "type": "text"}
        ]
    },
    {
        "id": "qmsg",
        "display_name": "Qmsg",
        "description": "Qmsg 酱 QQ 推送",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "key", "title": "Secret Key", "description": "在 qmsg.zendee.cn 申请的 Key", "type": "text"},
            {"name": "qq", "title": "接收 QQ", "description": "接收消息的 QQ 号或 QQ 群号", "type": "text"},
            {"name": "mode", "title": "发送模式", "description": "可选参数，send=私聊，group=群聊", "type": "text"}
        ]
    },
    {
        "id": "serverchan3",
        "display_name": "Server酱³",
        "description": "Server酱³ APP 推送",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "sendkey", "title": "SendKey", "description": "在 sc3.ft07.com 获取的 SendKey", "type": "text"}
        ]
    },
    {
        "id": "wechatworkapp",
        "display_name": "企业微信应用",
        "description": "企业微信应用消息推送",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "corpid", "title": "企业 ID", "description": "我的企业 → 企业信息底部的企业 ID", "type": "text"},
            {"name": "corpsecret", "title": "应用 Secret", "description": "自建应用详情中的 Secret", "type": "text"},
            {"name": "agentid", "title": "AgentId", "description": "自建应用详情中的 AgentId", "type": "text"},
            {"name": "touser", "title": "成员账号", "description": "可选参数，接收人账号，默认 @all", "type": "text"},
            {"name": "base_url", "title": "API 代理地址", "description": "可选参数，企业微信 API 代理地址", "type": "text"}
        ]
    },
    {
        "id": "dingtalk",
        "display_name": "钉钉",
        "description": "钉钉机器人推送",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "token", "title": "Access Token", "description": "钉钉群机器人 Webhook 中的 access_token", "type": "text"},
            {"name": "secret", "title": "加签密钥", "description": "安全设置中选择「加签」后的 SEC 开头密钥", "type": "text"}
        ]
    },
    {
        "id": "bark",
        "display_name": "Bark",
        "description": "适合 iOS 设备推送",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "key", "title": "推送 Key", "description": "在 Bark APP 中获取的唯一标识符", "type": "text"},
            {"name": "base_url", "title": "自建服务器地址", "description": "可选参数，自建 Bark 服务的地址", "type": "text"},
            {"name": "group", "title": "分组名", "description": "可选参数，Bark 通知分组", "type": "text"},
            {"name": "icon", "title": "图标 URL", "description": "可选参数，通知图标图片地址", "type": "text"},
            {"name": "sound", "title": "提示音", "description": "可选参数，通知铃声", "type": "text"},
            {"name": "url", "title": "点击跳转链接", "description": "可选参数，点击通知跳转的 URL", "type": "text"},
            {"name": "isarchive", "title": "是否归档", "description": "可选参数，1=归档，0=不归档", "type": "text"},
            {"name": "copy", "title": "复制内容", "description": "可选参数，通知携带的可复制文本", "type": "text"},
            {"name": "autocopy", "title": "自动复制", "description": "可选参数，收到通知是否自动复制", "type": "text"},
            {"name": "cipherkey", "title": "加密密钥", "description": "可选参数，端到端加密密钥", "type": "text"},
            {"name": "ciphermethod", "title": "加密算法", "description": "可选参数，加密方式（如 AES-128）", "type": "text"}
        ]
    },
    {
        "id": "discord",
        "display_name": "Discord",
        "description": "Discord Webhook 推送",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "webhook", "title": "Webhook URL", "description": "频道整合设置中创建的 Webhook URL", "type": "text"},
            {"name": "username", "title": "自定义用户名", "description": "可选参数，覆盖 Webhook 的显示名称", "type": "text"},
            {"name": "avatar_url", "title": "自定义头像 URL", "description": "可选参数，覆盖 Webhook 的头像", "type": "text"},
            {"name": "color", "title": "Embed 边框颜色", "description": "可选参数，十六进制色值（如 15829689）", "type": "text"}
        ]
    },
    {
        "id": "matrix",
        "display_name": "Matrix",
        "description": "适用于 Matrix 协议",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "homeserver", "title": "服务器地址", "description": "Matrix 服务器地址，例如 https://matrix.org", "type": "text"},
            {"name": "user_id", "title": "用户 ID", "description": "例如 @user:matrix.org", "type": "text"},
            {"name": "access_token", "title": "访问令牌", "description": "登录后获取的 access_token", "type": "text"},
            {"name": "room_id", "title": "房间 ID", "description": "消息发往的房间 ID", "type": "text"},
            {"name": "device_id", "title": "设备 ID", "description": "可选参数，十位大写字母数字组合", "type": "text"},
            {"name": "proxy", "title": "代理地址", "description": "可选参数，例如 socks5://127.0.0.1:1080", "type": "text"},
            {"name": "separately_text_media", "title": "文字媒体分开发送", "description": "分开发送文字和图片", "type": "bool"}
        ]
    },
    {
        "id": "pushdeer",
        "display_name": "Pushdeer",
        "description": "Pushdeer 通知服务",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "token", "title": "Pushkey", "description": "在 PushDeer APP 或控制台获取的 key", "type": "text"},
            {"name": "url", "title": "服务器地址", "description": "可选参数，自建服务器填写", "type": "text"}
        ]
    },
    {
        "id": "gotify",
        "display_name": "Gotify",
        "description": "Gotify 私有通知服务",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "url", "title": "服务地址", "description": "Gotify 服务根地址，例如 https://gotify.example.com", "type": "text"},
            {"name": "token", "title": "应用 Token", "description": "在 Gotify 中创建 Application 获取的 token", "type": "text"},
            {"name": "priority", "title": "优先级", "description": "消息优先级数值，默认 3", "type": "text"}
        ]
    },
    {
        "id": "kook",
        "display_name": "KOOK",
        "description": "KOOK 机器人推送",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "token", "title": "机器人 Token", "description": "开发者中心机器人的 Bot Token", "type": "text"},
            {"name": "target_id", "title": "目标 ID", "description": "接收消息的用户 ID 或频道 ID", "type": "text"},
            {"name": "chat_type", "title": "聊天类型", "description": "1 为私聊，9 为频道服务器，默认为 1", "type": "text"}
        ]
    },
    {
        "id": "meow",
        "display_name": "MeoW",
        "description": "适合 鸿蒙NEXT 设备推送",
        "support_image": False,
        "has_tutorial": True,
        "params": [
            {"name": "nickname", "title": "昵称/Token", "description": "MeoW 客户端生成的昵称标识", "type": "text"}
        ]
    },
    {
        "id": "gocqhttp",
        "display_name": "Go-cqhttp",
        "description": "Go-cqhttp（项目已停止维护，建议改用 OneBot）",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "endpoint", "title": "服务地址", "description": "Go-cqhttp HTTP API 地址", "type": "text"},
            {"name": "token", "title": "访问令牌", "description": "可选参数，Access Token 鉴权密钥", "type": "text"},
            {"name": "message_type", "title": "消息类型", "description": "private(私聊) 或 group(群聊)", "type": "text"},
            {"name": "user_id", "title": "目标 QQ", "description": "私聊时填写的 QQ 号", "type": "text"},
            {"name": "group_id", "title": "目标群号", "description": "群聊时填写的群号", "type": "text"}
        ]
    },
    {
        "id": "webhook",
        "display_name": "Webhook",
        "description": "可自定义请求方法、请求头和请求体",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "url", "title": "Webhook 地址", "description": "接收 HTTP 请求的目标 URL", "type": "text"},
            {"name": "method", "title": "请求方法", "description": "可选参数，GET / POST / PUT 等，默认为 POST", "type": "text"},
            {"name": "headers", "title": "请求头 (Headers)", "description": "可选参数，JSON 格式字符串，例如 {\"Authorization\": \"Bearer xxx\"}", "type": "text"},
            {"name": "body", "title": "请求体模板 (Body)", "description": "可选参数，支持 {title}、{content}、{image} 占位符", "type": "text"}
        ]
    },
    {
        "id": "custom",
        "display_name": "自定义通知",
        "description": "自定义 HTTP 请求推送",
        "support_image": True,
        "has_tutorial": True,
        "params": [
            {"name": "url", "title": "请求地址", "description": "目标 URL，可包含 query 参数", "type": "text"},
            {"name": "method", "title": "请求方法", "description": "GET 或 POST，默认为 POST", "type": "text"},
            {"name": "datatype", "title": "数据类型", "description": "data(表单) 或 json，默认为 data", "type": "text"},
            {"name": "data", "title": "自定义数据", "description": "JSON 格式请求体数据模板", "type": "text"},
            {"name": "image", "title": "图片模板", "description": "可选参数，图片 Base64 占位模板", "type": "text"}
        ]
    }
]

NOTIFY_TEMPLATE_FIELDS = [
    {"key": "Title", "label": "通知标题", "desc": "各推送消息的总标题，默认「三月七小助手|･ω･)」"},
    {"key": "TestMessage", "label": "测试消息内容", "desc": "点击「测试消息推送」时发送的内容"},
    {"key": "ContinueTime", "label": "下次运行提示", "desc": "支持 {time} 占位符"},
    {"key": "FullTime", "label": "开拓力回满提示", "desc": "支持 {power} 和 {time} 占位符，支持 \\n 换行"},
    {"key": "NewVersion", "label": "新版本提示", "desc": "支持 {version} 占位符"},
    {"key": "ErrorOccurred", "label": "错误提示", "desc": "支持 {error} 占位符"},
    {"key": "DailyPracticeCompleted", "label": "每日实训完成", "desc": "每日实训成功结束文案"},
    {"key": "DailyPracticeNotCompleted", "label": "每日实训未完成", "desc": "每日实训异常或失败文案"},
    {"key": "InstanceNotCompleted", "label": "清体力未完成", "desc": "支持 {error} 占位符"},
    {"key": "LevelCleared", "label": "挑战通关", "desc": "支持 {name} 和 {level} 占位符"},
    {"key": "LevelClearedWithIssue", "label": "挑战通关但领奖失败", "desc": "支持 {name} 和 {level} 占位符，支持 \\n 换行"},
    {"key": "SimulatedUniverseCompleted", "label": "模拟宇宙完成", "desc": "模拟宇宙通关文案"},
    {"key": "SimulatedUniverseRewardClaimed", "label": "模拟宇宙奖励已领取", "desc": "沉浸奖励领取文案"},
    {"key": "SimulatedUniverseNotCompleted", "label": "模拟宇宙未完成", "desc": "模拟宇宙异常结束文案"},
    {"key": "FightCompleted", "label": "锄大地完成", "desc": "锄大地跑图完毕文案"},
    {"key": "FightNotCompleted", "label": "锄大地未完成", "desc": "锄大地异常结束文案"},
    {"key": "RelicBagFull", "label": "遗器背包已满", "desc": "背包满溢预警提示"}
]

SETTING_CATEGORIES: List[Dict[str, Any]] = [
    {
        "id": "power",
        "name": "体力",
        "desc": "清体力总开关、副本刷取目标、体力计划、副本名称与支援角色配置",
        "fields": [
            {"key": "power_enable", "name": "启用清体力", "desc": "总开关。关闭后完整运行跳过清体力与历战余响", "type": "bool", "default": True},
            {"key": "instance_type", "name": "默认副本类型", "desc": "清体力目标副本类别", "type": "select", "options": ["拟造花萼（金）", "拟造花萼（赤）", "凝滞虚影", "侵蚀隧洞", "饰品提取"], "default": "拟造花萼（金）"},
            {"key": "instance_team_enable", "name": "自动切换队伍", "desc": "打副本时是否自动换到专属刷本配队", "type": "bool", "default": False},
            {"key": "instance_team_number", "name": "出战队伍序号", "desc": "副本专属队伍编号 (1-9)", "type": "select", "options": ["1", "2", "3", "4", "5", "6", "7", "8", "9"], "default": "6"},
            {"key": "borrow_enable", "name": "启用使用支援角色", "desc": "是否在刷副本时借用好友的支援角色", "type": "bool", "default": True},
            {"key": "borrow_character_enable", "name": "强制使用支援角色", "desc": "即使每日活跃任务已完成也坚持借用支援", "type": "bool", "default": False},
            {"key": "borrow_scroll_times", "name": "支援查找滚动次数", "desc": "在支援列表中向下滚动的查找深度 (1-10)", "type": "number", "default": 5},
            {"key": "build_target_enable", "name": "启用培养目标", "desc": "根据角色培养目标自动选择对应行迹与遗器素材副本", "type": "bool", "default": False},
            {"key": "build_target_scheme", "name": "培养目标识别方案", "desc": "instance(通过副本名称识别) 或 drop(通过掉落物匹配)", "type": "select", "options": ["instance", "drop"], "default": "instance"},
            {"key": "build_target_ornament_weekly_count", "name": "每周饰品提取次数", "desc": "目标有足够资源后，执行饰品提取的次数 (0-7)", "type": "number", "default": 1},
            {"key": "build_target_use_user_instance_when_only_erosion_and_ornament", "name": "仅遗器时用自定义副本", "desc": "培养目标仅包含侵蚀隧洞和饰品提取时，改用手动配置的副本", "type": "bool", "default": False},
            {"key": "break_down_level_four_relicset", "name": "自动分解四星遗器", "desc": "副本与宇宙完成后自动分解四星及以下遗器", "type": "bool", "default": False},
            {"key": "merge_immersifier", "name": "体力优先合成沉浸器", "desc": "达到指定上限后停止合成（建议直接饰品提取）", "type": "bool", "default": False},
            {"key": "merge_immersifier_limit", "name": "沉浸器合成上限", "desc": "合成沉浸器的目标最大数量 (1-12)", "type": "number", "default": 12},
            {"key": "echo_of_war_enable", "name": "启用历战余响", "desc": "每周体力优先刷取 3 次历战余响（周本）", "type": "bool", "default": False},
            {"key": "echo_of_war_start_day_of_week", "name": "历战余响开始星期", "desc": "从周几开始执行历战余响 (1-7)", "type": "number", "default": 1},
            {"key": "use_reserved_trailblaze_power", "name": "使用后备开拓力", "desc": "当开拓力不足时自动消耗后备开拓力", "type": "bool", "default": False},
            {"key": "use_fuel", "name": "使用燃料", "desc": "当开拓力不足时自动使用燃料道具补充", "type": "bool", "default": False},
            {"key": "tp_before_instance", "name": "副本前传送锚点", "desc": "进入副本前先传送到任意传送锚点以重置坐标状态", "type": "bool", "default": False}
        ]
    },
    {
        "id": "daily",
        "name": "日常",
        "desc": "每日实训、活跃度领奖、委托、签到与无名勋礼等日常任务自动化",
        "fields": [
            {"key": "daily_enable", "name": "启用日常任务", "desc": "每日实训全自动完成开关", "type": "bool", "default": True},
            {"key": "daily_material_enable", "name": "通过合成材料完成实训", "desc": "合成一次消耗品或材料以满足每日活跃", "type": "bool", "default": True},
            {"key": "daily_himeko_try_enable", "name": "通过姬子试用完成实训", "desc": "进入角色试用关卡以满足战斗实训", "type": "bool", "default": False},
            {"key": "daily_memory_one_enable", "name": "通过回忆一完成实训", "desc": "打一次混沌回忆第1层完成战斗实训", "type": "bool", "default": False},
            {"key": "reward_enable", "name": "启用领取奖励功能", "desc": "自动领取各项游戏内日常奖励", "type": "bool", "default": True},
            {"key": "reward_dispatch_enable", "name": "领取委托奖励", "desc": "自动收获并重新派遣委托", "type": "bool", "default": True},
            {"key": "reward_mail_enable", "name": "领取邮件奖励", "desc": "自动一键领取系统邮件附带物品", "type": "bool", "default": True},
            {"key": "reward_assist_enable", "name": "领取支援奖励", "desc": "领取好友使用自己角色带来的信用点收益", "type": "bool", "default": True},
            {"key": "reward_quest_enable", "name": "领取每日实训奖励", "desc": "领取 500 点日常活跃度奖励及星琼", "type": "bool", "default": True},
            {"key": "reward_srpass_enable", "name": "领取无名勋礼奖励", "desc": "自动领取大月卡/通行证等级奖励", "type": "bool", "default": True},
            {"key": "reward_redemption_code_enable", "name": "自动领取兑换码", "desc": "程序定期拉取最新官方兑换码并尝试激活", "type": "bool", "default": True},
            {"key": "activity_enable", "name": "启用活动功能", "desc": "活动模块总开关", "type": "bool", "default": True},
            {"key": "activity_dailycheckin_enable", "name": "自动签到活动", "desc": "自动点击米游社或游戏内签到面板", "type": "bool", "default": True}
        ]
    },
    {
        "id": "currencywars",
        "name": "货币战争",
        "desc": "全新货币战争玩法自动化策略与积分获取",
        "fields": [
            {"key": "currencywars_enable", "name": "启用货币战争", "desc": "是否自动执行货币战争周常积分获取", "type": "bool", "default": False},
            {"key": "currencywars_type", "name": "博弈模式", "desc": "博弈模式选择", "type": "select", "options": ["normal", "overclock"], "default": "overclock"},
            {"key": "currencywars_rank_difficulty", "name": "职级难度", "desc": "难度档位选择", "type": "select", "options": ["lowest", "current", "highest"], "default": "lowest"},
            {"key": "currencywars_bonus_enable", "name": "自动提取位面饰品", "desc": "领取积分后自动提取饰品消耗沉浸器", "type": "bool", "default": False},
            {"key": "currencywars_fast_mode", "name": "速通模式", "desc": "仅在首领节点装备武器以加快通关效率", "type": "bool", "default": True},
            {"key": "currencywars_strategy", "name": "战术策略", "desc": "阵容与构筑策略模板", "type": "select", "options": ["default", "aglaea"], "default": "default"}
        ]
    },
    {
        "id": "universe",
        "name": "差分宇宙",
        "desc": "差分宇宙及传统模拟宇宙全自动通关与沉浸奖励提取",
        "fields": [
            {"key": "weekly_divergent_enable", "name": "启用差分宇宙", "desc": "每周自动刷满差分宇宙积分", "type": "bool", "default": False},
            {"key": "weekly_divergent_type", "name": "演算模式", "desc": "常规演算 (normal) 或 周期演算 (cycle)", "type": "select", "options": ["cycle", "normal"], "default": "cycle"},
            {"key": "weekly_divergent_level", "name": "难度等级", "desc": "挑战星级难度 (1-6)", "type": "number", "default": 5},
            {"key": "weekly_divergent_bonus_enable", "name": "自动提取沉浸奖励", "desc": "通关后自动提取饰品", "type": "bool", "default": False},
            {"key": "weekly_divergent_stable_mode", "name": "低性能兼容模式", "desc": "提升低配置或云游戏环境下的按键与交互成功率", "type": "bool", "default": False},
            {"key": "universe_enable", "name": "启用传统模拟宇宙", "desc": "使用 Auto_Simulated_Universe 自动化核心通关", "type": "bool", "default": False},
            {"key": "universe_operation_mode", "name": "模拟宇宙运行模式", "desc": "exe 集成运行或源码运行", "type": "select", "options": ["exe", "source"], "default": "exe"},
            {"key": "divergent_station_priority_enable", "name": "启用自定义站点优先级", "desc": "自定义战斗、事件、奖励等区域的选择倾向", "type": "bool", "default": False}
        ]
    },
    {
        "id": "fight",
        "name": "锄大地",
        "desc": "星穹铁道全地图跑图、打怪、掉落物收集自动化",
        "fields": [
            {"key": "fight_enable", "name": "启用锄大地", "desc": "开启大地图自动清怪跑图", "type": "bool", "default": False},
            {"key": "fight_operation_mode", "name": "锄大地运行模式", "desc": "集成模式 (exe) 或源码模式 (source)", "type": "select", "options": ["exe", "source"], "default": "exe"},
            {"key": "fight_team_enable", "name": "自动切换队伍", "desc": "跑图时自动换到专属大世界跑图配队", "type": "bool", "default": False},
            {"key": "fight_team_number", "name": "出战队伍序号", "desc": "队伍预设编号 (1-9)", "type": "text", "default": "7"},
            {"key": "fight_map_version", "name": "地图版本", "desc": "跑图路线版本（常规或黄泉专用路线）", "type": "select", "options": ["不配置", "default", "HuangQuan"], "default": "不配置"},
            {"key": "fight_main_map", "name": "优先星球", "desc": "空间站(1), 雅利洛(2), 罗浮(3), 匹诺康尼(4), 翁法罗斯(5)", "type": "select", "options": ["0", "1", "2", "3", "4", "5"], "default": "0"},
            {"key": "fight_allow_snack_buy", "name": "自动购买秘技零食", "desc": "消耗信用点购买点心并随时补充秘技点", "type": "select", "options": ["不配置", "true", "false"], "default": "不配置"}
        ]
    },
    {
        "id": "immortal",
        "name": "逐光捡金",
        "desc": "高难挑战常驻玩法：混沌回忆、虚构叙事、末日幻影全自动通关与领奖",
        "fields": [
            {"key": "forgottenhall_enable", "name": "启用混沌回忆", "desc": "自动挑战深渊混沌回忆", "type": "bool", "default": False},
            {"key": "purefiction_enable", "name": "启用虚构叙事", "desc": "自动挑战虚构叙事群怪关卡", "type": "bool", "default": False},
            {"key": "apocalyptic_enable", "name": "启用末日幻影", "desc": "自动挑战末日幻影强敌首领", "type": "bool", "default": False}
        ]
    },
    {
        "id": "program",
        "name": "程序",
        "desc": "运行环境、游戏路径、启动器集成、任务完成后行为及窗口设置",
        "fields": [
            {"key": "log_level", "name": "日志输出等级", "desc": "INFO 记录关键流程，DEBUG 打印详细底层日志", "type": "select", "options": ["INFO", "DEBUG"], "default": "INFO"},
            {"key": "game_path", "name": "游戏本体路径", "desc": "本地 StarRail.exe 的完整安装绝对路径", "type": "text", "default": "C:\\Program Files\\Star Rail\\Game\\StarRail.exe"},
            {"key": "update_via_launcher", "name": "通过启动器更新", "desc": "游戏版本更新时自动拉起米哈游启动器并更新客户端", "type": "bool", "default": False},
            {"key": "start_game_timeout", "name": "启动游戏超时时间 (分)", "desc": "从拉起游戏到进入界面的最长等待分钟数", "type": "number", "default": 10},
            {"key": "pause_after_success", "name": "任务成功后暂停", "desc": "单次任务正常完成后在终端暂停以供查看结果", "type": "bool", "default": True},
            {"key": "exit_after_failure", "name": "任务失败后直接退出", "desc": "执行出错时不暂停控制台直接退出", "type": "bool", "default": False},
            {"key": "after_finish", "name": "全部任务完成后操作", "desc": "退出、循环执行、电脑关机、睡眠等", "type": "select", "options": ["None", "Exit", "Loop", "Shutdown", "Sleep", "Hibernate"], "default": "None"},
            {"key": "play_audio", "name": "任务完成提示音", "desc": "任务完成时播放提示音（pa.mp3）", "type": "bool", "default": False},
            {"key": "close_window_action", "name": "窗口关闭行为", "desc": "点击窗口叉号时的行为：ask(询问), minimize(最小化), close(直接退出)", "type": "select", "options": ["ask", "minimize", "close"], "default": "ask"}
        ]
    },
    {
        "id": "cloud",
        "name": "云游戏",
        "desc": "云·星穹铁道专用选项：内置浏览器、全屏、无窗口模式及超时管理",
        "fields": [
            {"key": "cloud_game_enable", "name": "启用云·星穹铁道", "desc": "开启后无论本地是否安装游戏均优先运行云游戏", "type": "bool", "default": True},
            {"key": "browser_type", "name": "浏览器类型", "desc": "集成专用版(integrated)、本地Chrome或Edge", "type": "select", "options": ["integrated", "chrome", "edge"], "default": "integrated"},
            {"key": "cloud_game_fullscreen_enable", "name": "云游戏全屏运行", "desc": "有窗口启动时自动最大化全屏", "type": "bool", "default": True},
            {"key": "cloud_game_use_paid_time", "name": "允许消耗付费时长", "desc": "免费时长用尽时是否允许扣除米云币/畅玩卡时长", "type": "bool", "default": False},
            {"key": "browser_headless_enable", "name": "无窗口后台运行 (Headless)", "desc": "不弹出浏览器窗口，在后台静默运行与抓帧", "type": "bool", "default": False},
            {"key": "browser_headless_restart_on_not_logged_in", "name": "未登录时弹出窗口", "desc": "无窗口模式下检测到登录失效自动弹出窗口供扫码", "type": "bool", "default": True},
            {"key": "cloud_game_max_queue_time", "name": "最大排队等待时间 (分)", "desc": "云游戏高峰期排队的最长容忍时间", "type": "number", "default": 60},
            {"key": "cloud_game_login_timeout", "name": "登录超时时间 (分)", "desc": "等待用户完成扫码登录的最长超时", "type": "number", "default": 20},
            {"key": "browser_scale_factor", "name": "渲染缩放比例", "desc": "画面比例缩放系数，默认 1.0", "type": "number", "default": 1.0}
        ]
    },
    {
        "id": "notify",
        "name": "推送",
        "desc": "任务完成状态与体力信息的消息推送渠道配置（支持 22 种国内外推送渠道）",
        "fields": [
            {"key": "notification_enable", "name": "启用消息推送", "desc": "总开关。关闭后所有消息推送将被禁用", "type": "bool", "default": True},
            {"key": "notify_level", "name": "通知级别", "desc": "推送所有通知 (all) 或仅推送错误通知 (error)", "type": "select", "options": ["all", "error"], "default": "all"},
            {"key": "notify_merge", "name": "合并推送消息", "desc": "开启后完整运行结束时将所有通知合并为一条发送", "type": "bool", "default": False},
            {"key": "notify_send_images", "name": "推送图片", "desc": "关闭后推送消息时不再发送截图", "type": "bool", "default": True}
        ]
    },
    {
        "id": "misc",
        "name": "杂项",
        "desc": "剧情跳过、自动战斗检测、OCR 加速模式与显示设置",
        "fields": [
            {"key": "autoplot_skip_enable", "name": "剧情自动跳过", "desc": "对话出现跳过按钮时自动点击", "type": "bool", "default": True},
            {"key": "autoplot_click_enable", "name": "对话自动选择", "desc": "出现分支剧情选项时自动选择进行", "type": "bool", "default": True},
            {"key": "auto_battle_detect_enable", "name": "自动战斗检测", "desc": "检测到未开启自动战斗时自动按 V 开启", "type": "bool", "default": True},
            {"key": "ocr_gpu_acceleration", "name": "OCR 加速模式", "desc": "自动选择 (auto), DirectML, CPU 等", "type": "select", "options": ["auto", "onnx_dml", "cpu", "openvino_cpu"], "default": "auto"},
            {"key": "auto_set_resolution_enable", "name": "自动调整分辨率", "desc": "自动将游戏分辨率设为 1920x1080 保证图像匹配精度", "type": "bool", "default": True},
            {"key": "use_background_screenshot", "name": "优先后台截图", "desc": "Windows 下即使窗口被遮挡也可完成自动化识别", "type": "bool", "default": True},
            {"key": "debug_mode_enable", "name": "启用调试模式", "desc": "在屏幕上绘制绿色半透明识别检测框", "type": "bool", "default": False}
        ]
    },
    {
        "id": "account",
        "name": "账号",
        "desc": "游戏账号管理与切换配置",
        "fields": [
            {"key": "locales", "name": "游戏语言/服务器", "desc": "游戏所选语言区域与服区", "type": "select", "options": ["zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR"], "default": "zh_CN"}
        ]
    }
]

def get_config_summary() -> Dict[str, Any]:
    """生成给前端使用的完整配置、分类清单、所有推送渠道元数据与未知配置项。"""
    values = load_march7th_config()
    all_cat_keys = set()
    for cat in SETTING_CATEGORIES:
        for f in cat["fields"]:
            all_cat_keys.add(f["key"])

    # 包含特殊由页面专门渲染的键（体力计划、副本名称、推送各渠道的启用开关与参数字段）
    special_keys = {"instance_names", "power_plan", "power_plan_keep", "notify_template"}
    for p in NOTIFY_PROVIDERS:
        pid = p["id"]
        special_keys.add(f"notify_{pid}_enable")
        for param in p.get("params", []):
            special_keys.add(f"notify_{pid}_{param['name']}")

    unknown_items = []
    for k in sorted(values.keys()):
        if k not in all_cat_keys and k not in special_keys:
            unknown_items.append(k)

    return {
        "values": values,
        "categories": SETTING_CATEGORIES,
        "notify_providers": NOTIFY_PROVIDERS,
        "notify_template_fields": NOTIFY_TEMPLATE_FIELDS,
        "unknown_items": unknown_items,
        "total_keys": len(values)
    }
