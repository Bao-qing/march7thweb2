import asyncio
import hashlib
import json
import re
import time
import aiohttp
from typing import Dict, Any, Tuple, Optional
from .config import load_webui_config, save_webui_config
from .yaml_config import load_march7th_config

QQBOT_TOKEN_API = "https://bots.qq.com/app/getAppAccessToken"
QQBOT_API_BASE = "https://api.sgroup.qq.com"
QQBOT_GATEWAY_API = f"{QQBOT_API_BASE}/gateway"
QQBOT_INTENTS = 1 << 25  # GROUP_AND_C2C_EVENT：单聊/群聊消息与机器人事件
QQBOT_TOKEN_EXPIRE_MARGIN = 60  # access_token 提前 60 秒视为过期
QQBOT_MAX_CONTENT_LENGTH = 2000  # 主动消息正文长度上限
QQBOT_BIND_TIMEOUT = 60  # 自动绑定 openid 超时时间（秒）
_QQBOT_URL_RE = re.compile(r"https?://[^\s<>\"'\]）)]+", re.IGNORECASE)

# access_token 缓存：{(appid, secret_hash): (access_token, 有效截止时间戳)}
_qqbot_token_cache: Dict[Tuple[str, str], Tuple[str, float]] = {}

async def send_onebot_message(title: str, content: str = "", override_config: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    """发送 OneBot QQ 机器人消息推送"""
    cfg = load_webui_config()
    if override_config:
        cfg = {**cfg, **override_config}

    # 判断是否启用
    if not cfg.get("onebot_enabled") and not (override_config and override_config.get("onebot_enabled")):
        return False, "OneBot 推送未启用"

    raw_endpoint = str(cfg.get("onebot_endpoint") or "").strip()
    if not raw_endpoint:
        return False, "OneBot 服务端点未配置"

    token = str(cfg.get("onebot_token") or "").strip()
    user_id = str(cfg.get("onebot_user_id") or "").strip()
    group_id = str(cfg.get("onebot_group_id") or "").strip()

    if not user_id and not group_id:
        return False, "未配置接收目标（请填写 QQ 用户 ID 或群号）"

    if not raw_endpoint.startswith("http://") and not raw_endpoint.startswith("https://"):
        raw_endpoint = f"http://{raw_endpoint}"

    full_message = f"{title}\n{content}".strip() if title and content else (title or content)

    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    targets = []
    clean_ep = raw_endpoint.rstrip("/")

    if clean_ep.endswith("/send_private_msg"):
        uid = int(user_id) if user_id.isdigit() else user_id
        targets.append((clean_ep, {"user_id": uid, "message": full_message, "auto_escape": False}))
    elif clean_ep.endswith("/send_group_msg"):
        gid = int(group_id) if group_id.isdigit() else group_id
        targets.append((clean_ep, {"group_id": gid, "message": full_message, "auto_escape": False}))
    elif clean_ep.endswith("/send_msg"):
        if user_id:
            uid = int(user_id) if user_id.isdigit() else user_id
            targets.append((clean_ep, {"message_type": "private", "user_id": uid, "message": full_message}))
        if group_id:
            gid = int(group_id) if group_id.isdigit() else group_id
            targets.append((clean_ep, {"message_type": "group", "group_id": gid, "message": full_message}))
    else:
        if user_id:
            uid = int(user_id) if user_id.isdigit() else user_id
            targets.append((f"{clean_ep}/send_private_msg", {"user_id": uid, "message": full_message, "auto_escape": False}))
        if group_id:
            gid = int(group_id) if group_id.isdigit() else group_id
            targets.append((f"{clean_ep}/send_group_msg", {"group_id": gid, "message": full_message, "auto_escape": False}))

    results = []
    success_count = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        for url, payload in targets:
            try:
                async with session.post(url, json=payload, headers=headers) as resp:
                    resp_text = await resp.text()
                    if resp.status == 200:
                        success_count += 1
                        results.append(f"成功 [{url}]: {resp_text[:100]}")
                    else:
                        results.append(f"HTTP {resp.status} [{url}]: {resp_text[:100]}")
            except Exception as e:
                results.append(f"请求失败 [{url}]: {e}")

    summary = "; ".join(results)
    return (success_count > 0, summary)

def import_onebot_from_march7th() -> Tuple[bool, str]:
    """从 March7thAssistant 的 config.yaml 导入 OneBot 配置项到 WebUI 配置中"""
    try:
        m7a_cfg = load_march7th_config()
    except (FileNotFoundError, ValueError, OSError) as e:
        return False, str(e)
    endpoint = str(m7a_cfg.get("notify_onebot_endpoint") or "").strip()
    token = str(m7a_cfg.get("notify_onebot_token") or "").strip()
    user_id = str(m7a_cfg.get("notify_onebot_user_id") or "").strip()
    group_id = str(m7a_cfg.get("notify_onebot_group_id") or "").strip()
    enabled = bool(m7a_cfg.get("notify_onebot_enable", False))

    if not endpoint and not user_id and not group_id:
        return False, "三月七小助手的 config.yaml 中未检测到有效的 OneBot 配置信息"

    updates = {
        "onebot_enabled": enabled,
        "onebot_endpoint": endpoint,
        "onebot_token": token,
        "onebot_user_id": user_id,
        "onebot_group_id": group_id
    }
    ok, msg = save_webui_config(updates)
    if ok:
        return True, "成功从三月七小助手配置导入 OneBot 设置"
    return False, msg


async def _qqbot_post_json(
    session: aiohttp.ClientSession,
    url: str,
    payload: Dict[str, Any],
    access_token: Optional[str] = None,
) -> Dict[str, Any]:
    """POST JSON 请求并解析响应体，失败时抛出带服务端原文的异常。"""
    headers = {"Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = f"QQBot {access_token}"
    async with session.post(url, json=payload, headers=headers) as resp:
        text = await resp.text()
        try:
            data = json.loads(text)
        except Exception:
            data = None
        if resp.status < 400 and isinstance(data, dict) and not data.get("code"):
            return data
        detail = text.strip() or f"HTTP {resp.status}"
        raise RuntimeError(detail)


async def _get_qqbot_access_token(
    session: aiohttp.ClientSession,
    appid: str,
    client_secret: str,
) -> str:
    """获取 QQ 官方机器人 access_token（带缓存，提前 60 秒过期）。"""
    secret_hash = hashlib.sha256(client_secret.encode("utf-8")).hexdigest()
    cache_key = (appid, secret_hash)
    cached = _qqbot_token_cache.get(cache_key)
    if cached and cached[1] > time.time():
        return cached[0]

    try:
        data = await _qqbot_post_json(
            session,
            QQBOT_TOKEN_API,
            {"appId": appid, "clientSecret": client_secret},
        )
    except Exception as e:
        raise RuntimeError(f"获取 access_token 失败: {e}")

    token = data.get("access_token")
    if not token:
        raise RuntimeError("获取 access_token 失败: 服务端未返回 access_token")
    try:
        expires_in = int(data.get("expires_in"))
    except (TypeError, ValueError):
        expires_in = 7200
    _qqbot_token_cache[cache_key] = (
        token,
        time.time() + max(expires_in - QQBOT_TOKEN_EXPIRE_MARGIN, 0),
    )
    return token


def invalidate_qqbot_token_cache(appid: str, client_secret: str) -> None:
    """清除指定凭证对应的 access_token 缓存。"""
    secret_hash = hashlib.sha256(client_secret.encode("utf-8")).hexdigest()
    _qqbot_token_cache.pop((appid, secret_hash), None)


async def get_qqbot_gateway_url(session: aiohttp.ClientSession, access_token: str) -> str:
    """获取 QQ 官方机器人 WebSocket 网关地址。"""
    async with session.get(
        QQBOT_GATEWAY_API,
        headers={"Authorization": f"QQBot {access_token}"},
    ) as resp:
        text = await resp.text()
        try:
            gw_data = json.loads(text)
        except Exception:
            gw_data = None
        if resp.status < 400 and isinstance(gw_data, dict) and gw_data.get("url"):
            return str(gw_data["url"])
        detail = text.strip() or f"HTTP {resp.status}"
        raise RuntimeError(f"获取网关地址失败: {detail}")


def _sanitize_qqbot_urls(text: str) -> str:
    """将消息中的 URL 脱敏为纯文本，避免触发 QQ 开放平台禁止外链校验。"""
    def _replace(match: re.Match) -> str:
        raw = match.group(0)
        return raw.replace("://", "：//").replace(".", "·")
    return _QQBOT_URL_RE.sub(_replace, text)


def _is_qqbot_token_error(err_text: str) -> bool:
    lower = err_text.lower()
    return "11244" in lower or "http 401" in lower or "invalid token" in lower or "token" in lower and "expired" in lower


def _is_qqbot_url_error(err_text: str) -> bool:
    lower = err_text.lower()
    return "40054005" in lower or "304003" in lower or "url" in lower or "链接" in err_text


async def reply_qqbot_message(
    appid: str,
    client_secret: str,
    target_type: str,
    target_id: str,
    content: str,
    msg_id: Optional[str] = None,
    msg_seq: int = 1,
    session: Optional[aiohttp.ClientSession] = None,
) -> Tuple[bool, str]:
    """通过 QQ 官方机器人发送被动回复消息（携带 msg_id 不消耗主动推送额度）。"""
    appid = str(appid or "").strip()
    client_secret = str(client_secret or "").strip()
    target_id = str(target_id or "").strip()
    text = str(content or "").strip()

    if not appid or not client_secret:
        return False, "请先配置机器人 AppID 和 AppSecret"
    if not target_id:
        return False, "缺少回复目标标识"
    if not text:
        return False, "回复内容为空"

    if target_type == "user":
        url = f"{QQBOT_API_BASE}/v2/users/{target_id}/messages"
    elif target_type == "group":
        url = f"{QQBOT_API_BASE}/v2/groups/{target_id}/messages"
    else:
        return False, f"不支持的目标类型: {target_type}"

    if len(text) > QQBOT_MAX_CONTENT_LENGTH:
        text = text[: QQBOT_MAX_CONTENT_LENGTH - 1] + "…"

    async def _send_with_session(client_session: aiohttp.ClientSession) -> Tuple[bool, str]:
        nonlocal msg_seq
        payload: Dict[str, Any] = {"content": text, "msg_type": 0}
        if msg_id:
            payload["msg_id"] = msg_id
            payload["msg_seq"] = max(1, int(msg_seq))

        try:
            access_token = await _get_qqbot_access_token(client_session, appid, client_secret)
        except Exception as e:
            return False, str(e)

        try:
            await _qqbot_post_json(client_session, url, payload, access_token=access_token)
            return True, "回复成功"
        except Exception as e:
            err_str = str(e)
            # token 失效时清缓存并重试一次
            if _is_qqbot_token_error(err_str):
                invalidate_qqbot_token_cache(appid, client_secret)
                try:
                    access_token = await _get_qqbot_access_token(client_session, appid, client_secret)
                    await _qqbot_post_json(client_session, url, payload, access_token=access_token)
                    return True, "回复成功"
                except Exception as retry_err:
                    err_str = str(retry_err)

            # 日志等内容含 URL 被 QQ 开放平台拦截时，脱敏 URL 后用递增 msg_seq 重试一次
            if _is_qqbot_url_error(err_str):
                sanitized = _sanitize_qqbot_urls(text)
                if sanitized != text:
                    retry_payload = dict(payload)
                    retry_payload["content"] = sanitized[:QQBOT_MAX_CONTENT_LENGTH]
                    if msg_id:
                        retry_payload["msg_seq"] = max(1, int(msg_seq)) + 1
                    try:
                        await _qqbot_post_json(client_session, url, retry_payload, access_token=access_token)
                        return True, "回复成功（已自动脱敏链接）"
                    except Exception as retry_err:
                        err_str = str(retry_err)

            return False, err_str[:300]

    if session is not None and not session.closed:
        return await _send_with_session(session)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as own_session:
        return await _send_with_session(own_session)


def parse_qqbot_event(event_type: Optional[str], data: Dict[str, Any]) -> Optional[Tuple[str, Optional[str], bool]]:
    """解析 QQ 开放平台网关事件中的收件标识。

    返回 (目标类型 user/group, 标识值, 是否需要校验码)，无法识别时返回 None。
    """
    if event_type == "C2C_MESSAGE_CREATE":
        return "user", (data.get("author") or {}).get("user_openid"), True
    if event_type == "FRIEND_ADD":
        return "user", data.get("openid"), False
    if event_type in ("GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE"):
        return "group", data.get("group_openid"), True
    if event_type == "GROUP_ADD_ROBOT":
        return "group", data.get("group_openid"), False
    return None


async def send_qqbot_message(
    title: str,
    content: str = "",
    override_config: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """发送 QQ 官方机器人（QQ 开放平台）主动消息推送。"""
    cfg = load_webui_config()
    if override_config:
        cfg = {**cfg, **override_config}

    if not cfg.get("qqbot_enabled") and not (override_config and override_config.get("qqbot_enabled")):
        return False, "QQ 官方机器人推送未启用"

    # YAML 未加引号的纯数字会被解析为 int，统一归一化为字符串
    appid = str(cfg.get("qqbot_appid") or "").strip()
    client_secret = str(cfg.get("qqbot_client_secret") or "").strip()
    openid = str(cfg.get("qqbot_openid") or "").strip()
    group_openid = str(cfg.get("qqbot_group_openid") or "").strip()

    if not appid or not client_secret:
        return False, "请先配置机器人 AppID 和 AppSecret"
    if not openid and not group_openid:
        return False, "未配置接收目标（请填写 openid 或 group_openid）"

    full_message = f"{title}\n{content}".strip() if title and content else (title or content)
    if len(full_message) > QQBOT_MAX_CONTENT_LENGTH:
        full_message = full_message[: QQBOT_MAX_CONTENT_LENGTH - 1] + "…"

    targets = []
    if group_openid:
        targets.append(("群聊", f"{QQBOT_API_BASE}/v2/groups/{group_openid}/messages"))
    if openid:
        targets.append(("单聊", f"{QQBOT_API_BASE}/v2/users/{openid}/messages"))

    results = []
    success_count = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        try:
            access_token = await _get_qqbot_access_token(session, appid, client_secret)
        except Exception as e:
            return False, str(e)

        for name, url in targets:
            try:
                await _qqbot_post_json(
                    session,
                    url,
                    {"content": full_message, "msg_type": 0},
                    access_token=access_token,
                )
                success_count += 1
                results.append(f"{name}发送成功")
            except Exception as e:
                results.append(f"{name}发送失败: {str(e)[:200]}")

    return (success_count > 0, "；".join(results))


def import_qqbot_from_march7th() -> Tuple[bool, str]:
    """从 March7thAssistant 的 config.yaml 导入 QQ 官方机器人配置到 WebUI 配置中。"""
    try:
        m7a_cfg = load_march7th_config()
    except (FileNotFoundError, ValueError, OSError) as e:
        return False, str(e)
    appid = str(m7a_cfg.get("notify_qqbot_appid") or "").strip()
    client_secret = str(m7a_cfg.get("notify_qqbot_client_secret") or "").strip()
    openid = str(m7a_cfg.get("notify_qqbot_openid") or "").strip()
    group_openid = str(m7a_cfg.get("notify_qqbot_group_openid") or "").strip()
    enabled = bool(m7a_cfg.get("notify_qqbot_enable", False))

    if not appid and not client_secret and not openid and not group_openid:
        return False, "三月七小助手的 config.yaml 中未检测到有效的 QQ 官方机器人配置信息"

    updates = {
        "qqbot_enabled": enabled,
        "qqbot_appid": appid,
        "qqbot_client_secret": client_secret,
        "qqbot_openid": openid,
        "qqbot_group_openid": group_openid,
    }
    ok, msg = save_webui_config(updates)
    if ok:
        return True, "成功从三月七小助手配置导入 QQ 官方机器人设置"
    return False, msg


async def capture_qqbot_openid(
    appid: str,
    client_secret: str,
    mode: str,
    verify_code: Optional[str] = None,
    timeout: float = QQBOT_BIND_TIMEOUT,
) -> Tuple[bool, str]:
    """通过临时 WebSocket 连接监听 QQ 开放平台事件，自动获取 openid / group_openid。"""
    appid = str(appid or "").strip()
    client_secret = str(client_secret or "").strip()
    if mode not in ("user", "group"):
        return False, '绑定模式必须是 "user" 或 "group"'
    if not appid or not client_secret:
        return False, "请先填写机器人 AppID 与 AppSecret"

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        try:
            access_token = await _get_qqbot_access_token(session, appid, client_secret)
            gateway_url = await get_qqbot_gateway_url(session, access_token)
        except Exception as e:
            return False, str(e)

        state: Dict[str, Any] = {"seq": None}
        heartbeat_task: Optional[asyncio.Task] = None

        try:
            async with session.ws_connect(gateway_url, heartbeat=None) as ws:
                async def _heartbeat_loop(interval_sec: float):
                    while True:
                        await asyncio.sleep(interval_sec)
                        await ws.send_json({"op": 1, "d": state["seq"]})

                await ws.send_json({
                    "op": 2,
                    "d": {
                        "token": f"QQBot {access_token}",
                        "intents": QQBOT_INTENTS,
                        "shard": [0, 1],
                    },
                })

                async def _listen() -> Tuple[bool, str]:
                    nonlocal heartbeat_task
                    async for msg in ws:
                        if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        try:
                            payload = json.loads(msg.data)
                        except Exception:
                            continue

                        op = payload.get("op")
                        if op == 10:  # Hello
                            interval = (payload.get("d") or {}).get("heartbeat_interval") or 45000
                            if heartbeat_task:
                                heartbeat_task.cancel()
                            heartbeat_task = asyncio.create_task(_heartbeat_loop(max(interval / 1000.0, 1.0)))
                            continue
                        if op == 11:  # 心跳 ACK
                            continue
                        if op == 1:  # 服务端催心跳
                            await ws.send_json({"op": 1, "d": state["seq"]})
                            continue
                        if op == 9:
                            return False, "鉴权失败或未开通单聊/群聊事件权限，请在 QQ 开放平台申请后重试"
                        if op == 7:
                            return False, "网关要求重连，请重新发起绑定"
                        if op != 0:
                            continue
                        if payload.get("s") is not None:
                            state["seq"] = payload["s"]

                        parsed = parse_qqbot_event(payload.get("t"), payload.get("d") or {})
                        if not parsed:
                            continue
                        target_type, value, need_verify = parsed
                        if target_type != mode or not value:
                            continue
                        if need_verify and verify_code and verify_code not in ((payload.get("d") or {}).get("content") or ""):
                            continue
                        return True, str(value)

                    return False, "网关连接已关闭，请重新发起绑定"

                return await asyncio.wait_for(_listen(), timeout=timeout)
        except asyncio.TimeoutError:
            if mode == "user":
                return False, f"绑定超时，请在 {int(timeout)} 秒内用 QQ 私聊机器人并发送验证码"
            return False, f"绑定超时，请在 {int(timeout)} 秒内在群聊中 @ 机器人并发送验证码，或将机器人拉进目标群"
        except Exception as e:
            return False, f"绑定异常: {e}"
        finally:
            if heartbeat_task:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except (asyncio.CancelledError, Exception):
                    pass


async def _run_and_log_notification(coro, channel_label: str, title: str) -> None:
    """执行后台事件推送并将失败原因输出到控制台与实时日志，避免异常静默丢失。"""
    try:
        ok, detail = await coro
        if not ok:
            msg = f"[消息推送] {channel_label} 推送失败（{title}）：{detail}"
            print(msg)
            from .process_manager import process_manager
            await process_manager.broadcast_log(msg, "stderr")
    except Exception as e:
        msg = f"[消息推送] {channel_label} 推送异常（{title}）：{e}"
        print(msg)
        try:
            from .process_manager import process_manager
            await process_manager.broadcast_log(msg, "stderr")
        except Exception:
            pass


def dispatch_webui_notifications(event_type: str, title: str, content: str) -> None:
    """按配置向已启用的 WebUI 通知渠道（OneBot / QQ 官方机器人）异步分发事件通知。"""
    cfg = load_webui_config()
    flag = f"notify_{event_type}"
    if cfg.get("onebot_enabled") and cfg.get(f"onebot_{flag}", True):
        asyncio.create_task(_run_and_log_notification(send_onebot_message(title, content), "OneBot", title))
    if cfg.get("qqbot_enabled") and cfg.get(f"qqbot_{flag}", True):
        asyncio.create_task(_run_and_log_notification(send_qqbot_message(title, content), "QQ官方机器人", title))
