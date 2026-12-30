import asyncio
import json
import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
import aiohttp

from .config import load_webui_config
from .notifier import (
    QQBOT_API_BASE,
    QQBOT_BIND_TIMEOUT,
    QQBOT_INTENTS,
    _get_qqbot_access_token,
    _is_qqbot_token_error,
    capture_qqbot_openid,
    get_qqbot_gateway_url,
    invalidate_qqbot_token_cache,
    parse_qqbot_event,
    reply_qqbot_message,
)
from .onebot_receiver import dispatch_command, get_task_display_names

# 过滤 QQ 官方机器人群聊 @ 占位标签，例如 <@!123456> 或 <@!HEX_OPENID>
_QQBOT_MENTION_RE = re.compile(r"<@!?[^>\s]+>")
_RECENT_MSG_LIMIT = 200
_MIN_BACKOFF = 3.0
_MAX_BACKOFF = 60.0
_AUTH_ERROR_BACKOFF = 30.0
QQBOT_SHORTCUT_PANEL_REMARK = "march7thweb2"

# 指令面板常用任务快捷项：(任务ID, 指令名, 描述)
_PANEL_TASK_PRESETS: List[Tuple[str, str, str]] = [
    ("main", "/一键运行", "执行完整一条龙任务"),
    ("daily", "/每日", "执行每日实训"),
    ("power", "/体力", "清理开拓力"),
    ("divergent", "/差分", "运行差分宇宙"),
    ("fight", "/跑图", "执行锄大地跑图"),
    ("forgottenhall", "/混沌", "挑战混沌回忆"),
    ("purefiction", "/虚构", "挑战虚构叙事"),
    ("apocalyptic", "/末日", "挑战末日幻影"),
]

# 单聊底部菜单「日常任务」子菜单项：(任务ID, 菜单按钮名, 发送指令)
_MENU_TASK_PRESETS: List[Tuple[str, str, str]] = [
    ("main", "一键运行", "/一键运行"),
    ("daily", "每日实训", "/每日"),
    ("power", "清理体力", "/体力"),
    ("divergent", "差分宇宙", "/差分"),
    ("fight", "锄大地跑图", "/跑图"),
]


def build_qqbot_menu_payload() -> Dict[str, Any]:
    """构建 QQ 官方机器人单聊底部自定义菜单（PUT /v2/menu）。"""
    available = get_task_display_names()
    task_sub_items = [
        {"name": label, "type": "send_message", "send_message": cmd}
        for tid, label, cmd in _MENU_TASK_PRESETS
        if not available or tid in available
    ]
    if not task_sub_items:
        task_sub_items = [
            {"name": label, "type": "send_message", "send_message": cmd}
            for _, label, cmd in _MENU_TASK_PRESETS
        ]

    return {
        "menu": {
            "items": [
                {"name": "运行状态", "type": "send_message", "send_message": "/状态"},
                {
                    "name": "日常任务",
                    "type": "menu",
                    "sub_menu_items": task_sub_items[:5],
                },
                {
                    "name": "控制管理",
                    "type": "menu",
                    "sub_menu_items": [
                        {"name": "停止当前任务", "type": "send_message", "send_message": "/停止"},
                        {"name": "查看最新日志", "type": "send_message", "send_message": "/日志"},
                        {"name": "查看定时任务", "type": "send_message", "send_message": "/定时"},
                        {"name": "全部任务列表", "type": "send_message", "send_message": "/任务"},
                        {"name": "指令使用帮助", "type": "send_message", "send_message": "/帮助"},
                    ],
                },
            ]
        }
    }


def build_qqbot_panel_items() -> List[Dict[str, Any]]:
    """构建 QQ 官方机器人指令面板条目（单聊/群聊 / 快捷栏，最多 20 项）。"""
    items: List[Dict[str, Any]] = [
        {"type": "command", "name": "/状态", "desc": "查看运行状态与下次定时", "only_admin": False},
        {"type": "command", "name": "/任务", "desc": "列出全部可用任务", "only_admin": False},
        {"type": "command", "name": "/启动", "desc": "启动指定任务（后接任务名）", "only_admin": False},
        {"type": "command", "name": "/停止", "desc": "停止当前正在运行的任务", "only_admin": False},
        {"type": "command", "name": "/日志", "desc": "查看控制台最新日志", "only_admin": False},
        {"type": "command", "name": "/定时", "desc": "查看定时任务列表", "only_admin": False},
        {"type": "command", "name": "/帮助", "desc": "查看可用指令说明", "only_admin": False},
    ]

    available = get_task_display_names()
    for tid, cmd_name, desc in _PANEL_TASK_PRESETS:
        if available and tid not in available:
            continue
        items.append({
            "type": "command",
            "name": cmd_name,
            "desc": desc,
            "only_admin": False,
        })
    return items[:20]


async def _qqbot_api_request(
    session: aiohttp.ClientSession,
    appid: str,
    client_secret: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """调用 QQ 开放平台 v2 REST 接口（支持自动鉴权与 token 失效重试）。"""
    url = f"{QQBOT_API_BASE}{path}"

    async def _once() -> Dict[str, Any]:
        token = await _get_qqbot_access_token(session, appid, client_secret)
        headers = {"Authorization": f"QQBot {token}"}
        kwargs: Dict[str, Any] = {"headers": headers}
        if payload is not None:
            headers["Content-Type"] = "application/json"
            kwargs["json"] = payload
        async with session.request(method, url, **kwargs) as resp:
            text = await resp.text()
            try:
                data = json.loads(text) if text.strip() else {}
            except Exception:
                data = None
            if resp.status < 400 and isinstance(data, dict) and not data.get("code"):
                return data
            detail = text.strip() or f"HTTP {resp.status}"
            raise RuntimeError(detail)

    try:
        return await _once()
    except Exception as e:
        if _is_qqbot_token_error(str(e)):
            invalidate_qqbot_token_cache(appid, client_secret)
            return await _once()
        raise


async def sync_qqbot_shortcuts(
    appid: Optional[str] = None,
    client_secret: Optional[str] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """幂等同步 QQ 官方机器人单聊底部菜单与单聊/群聊指令面板（/ 快捷栏）。"""
    cfg = load_webui_config()
    eff_appid = str(appid if appid is not None else cfg.get("qqbot_appid") or "").strip()
    eff_secret = str(client_secret if client_secret is not None else cfg.get("qqbot_client_secret") or "").strip()
    if not eff_appid or not eff_secret:
        return False, "请先填写机器人 AppID 与 AppSecret", {}

    menu_payload = build_qqbot_menu_payload()
    panel_items = build_qqbot_panel_items()
    detail: Dict[str, Any] = {"menu_version": None, "panels": {}}
    errors: List[str] = []

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        # 1. 更新单聊底部自定义菜单
        try:
            menu_resp = await _qqbot_api_request(
                session, eff_appid, eff_secret, "PUT", "/v2/menu", menu_payload
            )
            detail["menu_version"] = menu_resp.get("version")
        except Exception as e:
            errors.append(f"单聊菜单同步失败: {str(e)[:180]}")

        # 2. 幂等同步单聊与群聊指令面板
        for scope in ("c2c", "group"):
            scope_label = "单聊" if scope == "c2c" else "群聊"
            try:
                list_resp = await _qqbot_api_request(
                    session, eff_appid, eff_secret, "GET", f"/v2/panels?scope={scope}"
                )
                records = list_resp.get("records") or []
                matched_ids = [
                    str(rec.get("panel_id"))
                    for rec in records
                    if isinstance(rec, dict)
                    and rec.get("panel_id")
                    and (rec.get("panel") or {}).get("remark") == QQBOT_SHORTCUT_PANEL_REMARK
                ]

                panel_body = {"remark": QQBOT_SHORTCUT_PANEL_REMARK, "items": panel_items}
                if matched_ids:
                    primary_id = matched_ids[0]
                    await _qqbot_api_request(
                        session,
                        eff_appid,
                        eff_secret,
                        "PUT",
                        f"/v2/panels/{primary_id}",
                        {"panel": panel_body},
                    )
                    # 清理历史多余的同标识面板，避免占用 20 个配额
                    for dup_id in matched_ids[1:]:
                        try:
                            await _qqbot_api_request(
                                session, eff_appid, eff_secret, "DELETE", f"/v2/panels/{dup_id}"
                            )
                        except Exception:
                            pass
                    detail["panels"][scope] = {"action": "updated", "panel_id": primary_id}
                else:
                    created = await _qqbot_api_request(
                        session,
                        eff_appid,
                        eff_secret,
                        "POST",
                        "/v2/panels",
                        {
                            "scope": scope,
                            "target_type": "all",
                            "panel": panel_body,
                        },
                    )
                    detail["panels"][scope] = {
                        "action": "created",
                        "panel_id": created.get("panel_id", ""),
                    }
            except Exception as e:
                errors.append(f"{scope_label}指令面板同步失败: {str(e)[:180]}")

    if errors:
        return False, "；".join(errors), detail
    return (
        True,
        f"快捷栏同步成功：已更新单聊底部菜单与单聊/群聊指令面板（共 {len(panel_items)} 条指令）",
        detail,
    )


async def clear_qqbot_shortcuts(
    appid: Optional[str] = None,
    client_secret: Optional[str] = None,
) -> Tuple[bool, str]:
    """清空由本 WebUI 注册的 QQ 官方机器人底部菜单与指令面板。"""
    cfg = load_webui_config()
    eff_appid = str(appid if appid is not None else cfg.get("qqbot_appid") or "").strip()
    eff_secret = str(client_secret if client_secret is not None else cfg.get("qqbot_client_secret") or "").strip()
    if not eff_appid or not eff_secret:
        return False, "请先填写机器人 AppID 与 AppSecret"

    errors: List[str] = []
    removed_panels = 0

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        try:
            await _qqbot_api_request(
                session, eff_appid, eff_secret, "PUT", "/v2/menu", {"menu": {"items": []}}
            )
        except Exception as e:
            errors.append(f"清空单聊菜单失败: {str(e)[:180]}")

        for scope in ("c2c", "group"):
            scope_label = "单聊" if scope == "c2c" else "群聊"
            try:
                list_resp = await _qqbot_api_request(
                    session, eff_appid, eff_secret, "GET", f"/v2/panels?scope={scope}"
                )
                for rec in list_resp.get("records") or []:
                    if (
                        isinstance(rec, dict)
                        and rec.get("panel_id")
                        and (rec.get("panel") or {}).get("remark") == QQBOT_SHORTCUT_PANEL_REMARK
                    ):
                        await _qqbot_api_request(
                            session,
                            eff_appid,
                            eff_secret,
                            "DELETE",
                            f"/v2/panels/{rec['panel_id']}",
                        )
                        removed_panels += 1
            except Exception as e:
                errors.append(f"清空{scope_label}指令面板失败: {str(e)[:180]}")

    if errors:
        return False, "；".join(errors)
    return True, f"已清空单聊底部菜单并移除 {removed_panels} 个快捷指令面板"


def extract_qqbot_command(raw_content: str) -> Optional[Tuple[str, str]]:
    """提取 QQ 官方机器人消息中的指令名与参数（仅响应以 / 或 ／ 开头的消息）。"""
    if not raw_content:
        return None
    cleaned = _QQBOT_MENTION_RE.sub("", str(raw_content)).strip()
    if not cleaned:
        return None

    if cleaned.startswith("/"):
        cmd_line = cleaned[1:].strip()
    elif cleaned.startswith("／"):
        cmd_line = cleaned[1:].strip()
    else:
        return None

    if not cmd_line:
        return None

    parts = cmd_line.split(maxsplit=1)
    cmd = parts[0]
    arg_str = parts[1].strip() if len(parts) > 1 else ""
    return cmd, arg_str


class QqBotReceiverManager:
    """QQ 官方机器人 WebSocket 长连接指令接收服务。

    仅当「启用 QQ 官方机器人推送 (qqbot_enabled)」与
    「启用 QQ 官方机器人指令接入 (qqbot_command_enabled)」同时开启，
    且配置了 AppID 与 AppSecret 时才建立网关连接。
    """

    def __init__(self):
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._active_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._target_sig: Optional[Tuple[str, str]] = None
        self._paused_for_bind: bool = False

        self.state: str = "stopped"  # stopped | connecting | connected | error
        self.bot_name: str = ""
        self.last_error: str = ""
        self._session_id: Optional[str] = None
        self._seq: Optional[int] = None

        self._recent_msg_ids: "OrderedDict[str, float]" = OrderedDict()
        self._bind_waiter: Optional[Dict[str, Any]] = None
        self._command_tasks: set = set()

    @staticmethod
    def _effective_credentials(cfg: Dict[str, Any]) -> Tuple[bool, str, str]:
        push_enabled = bool(cfg.get("qqbot_enabled", False))
        cmd_enabled = bool(cfg.get("qqbot_command_enabled", True))
        appid = str(cfg.get("qqbot_appid") or "").strip()
        secret = str(cfg.get("qqbot_client_secret") or "").strip()
        effective = push_enabled and cmd_enabled and bool(appid) and bool(secret)
        return effective, appid, secret

    def get_status(self) -> Dict[str, Any]:
        cfg = load_webui_config()
        push_enabled = bool(cfg.get("qqbot_enabled", False))
        cmd_enabled = bool(cfg.get("qqbot_command_enabled", True))
        appid = str(cfg.get("qqbot_appid") or "").strip()
        secret = str(cfg.get("qqbot_client_secret") or "").strip()
        openid = str(cfg.get("qqbot_openid") or "").strip()
        group_openid = str(cfg.get("qqbot_group_openid") or "").strip()
        has_credentials = bool(appid and secret)
        has_target = bool(openid or group_openid)
        effective = push_enabled and cmd_enabled and has_credentials

        if not cmd_enabled:
            derived_state = "disabled"
        elif not push_enabled:
            derived_state = "waiting_push"
        elif not has_credentials:
            derived_state = "missing_credentials"
        else:
            derived_state = self.state

        return {
            "push_enabled": push_enabled,
            "command_enabled": cmd_enabled,
            "effective_enabled": push_enabled and cmd_enabled,
            "has_credentials": has_credentials,
            "has_target": has_target,
            "state": derived_state,
            "connected": effective and self.state == "connected",
            "bot_name": self.bot_name if (effective and self.state == "connected") else "",
            "error": self.last_error if (effective and self.state == "error") else "",
        }

    def is_connected_for(self, appid: str, client_secret: str) -> bool:
        return (
            self.state == "connected"
            and self._target_sig == (appid, client_secret)
            and self._active_ws is not None
            and not self._active_ws.closed
        )

    async def start(self) -> None:
        async with self._lock:
            if self._paused_for_bind:
                return
            await self._sync_locked()

    async def reload(self) -> None:
        async with self._lock:
            if self._paused_for_bind:
                return
            await self._sync_locked()

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def _sync_locked(self) -> None:
        cfg = load_webui_config()
        effective, appid, secret = self._effective_credentials(cfg)

        if not effective:
            if self._task is not None:
                await self._stop_locked()
            return

        new_sig = (appid, secret)
        if self._task is not None and not self._task.done() and self._target_sig == new_sig:
            # 凭证与生效状态均未变更，保持现有长连接不断开
            return

        await self._stop_locked()
        self._target_sig = new_sig
        self._session_id = None
        self._seq = None
        self._stop_event = asyncio.Event()
        self.state = "connecting"
        self.last_error = ""
        self.bot_name = ""
        self._task = asyncio.create_task(self._run_loop(appid, secret, self._stop_event))

    async def _stop_locked(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

        if self._active_ws is not None and not self._active_ws.closed:
            try:
                await self._active_ws.close()
            except Exception:
                pass
        self._active_ws = None

        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

        self._cancel_bind_waiter(ConnectionError("QQ 官方机器人网关连接已停止"))
        self._stop_event = None
        self._target_sig = None
        self.state = "stopped"
        self.bot_name = ""
        self.last_error = ""
        self._session_id = None
        self._seq = None

    def _cancel_bind_waiter(self, exc: Exception) -> None:
        waiter = self._bind_waiter
        self._bind_waiter = None
        if waiter is not None:
            fut = waiter.get("future")
            if fut is not None and not fut.done():
                fut.set_exception(exc)

    async def capture_openid(
        self,
        appid: str,
        client_secret: str,
        mode: str,
        verify_code: Optional[str] = None,
        timeout: float = QQBOT_BIND_TIMEOUT,
    ) -> Tuple[bool, str]:
        """与长连接指令接收服务协同获取 openid / group_openid，避免同 AppID 双连抢占会话。"""
        appid = str(appid or "").strip()
        client_secret = str(client_secret or "").strip()
        if mode not in ("user", "group"):
            return False, '绑定模式必须是 "user" 或 "group"'
        if not appid or not client_secret:
            return False, "请先填写机器人 AppID 与 AppSecret"

        start_ts = time.monotonic()

        # 情况 1：当前已用相同凭证保持在线连接，直接复用在线事件流完成零重连绑定
        if self.is_connected_for(appid, client_secret):
            loop = asyncio.get_running_loop()
            future: asyncio.Future = loop.create_future()
            self._bind_waiter = {
                "mode": mode,
                "verify_code": verify_code,
                "future": future,
            }
            try:
                value = await asyncio.wait_for(future, timeout=timeout)
                return True, str(value)
            except asyncio.TimeoutError:
                if mode == "user":
                    return False, f"绑定超时，请在 {int(timeout)} 秒内用 QQ 私聊机器人并发送验证码"
                return False, f"绑定超时，请在 {int(timeout)} 秒内在群聊中 @ 机器人并发送验证码，或将机器人拉进目标群"
            except ConnectionError:
                # 在线连接中途断开：若还有充裕时间则继续走临时独立连接兜底
                remaining = timeout - (time.monotonic() - start_ts)
                if remaining < 5:
                    return False, "网关连接中断，请重新发起绑定"
                timeout = remaining
            finally:
                if self._bind_waiter and self._bind_waiter.get("future") is future:
                    self._bind_waiter = None

        # 情况 2：同 AppID 正在连接/重连中，先暂停长连接避免双连互踢，绑定结束后自动恢复
        paused = False
        async with self._lock:
            if self._task is not None and self._target_sig is not None and self._target_sig[0] == appid:
                self._paused_for_bind = True
                paused = True
                await self._stop_locked()

        try:
            return await capture_qqbot_openid(
                appid=appid,
                client_secret=client_secret,
                mode=mode,
                verify_code=verify_code,
                timeout=timeout,
            )
        finally:
            if paused:
                async with self._lock:
                    self._paused_for_bind = False
                    await self._sync_locked()

    async def _sleep_or_stop(self, stop_event: asyncio.Event, delay: float) -> bool:
        """等待指定秒数，若提前收到停止信号返回 True。"""
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            return True
        except asyncio.TimeoutError:
            return False

    async def _run_loop(self, appid: str, client_secret: str, stop_event: asyncio.Event) -> None:
        backoff = _MIN_BACKOFF
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            while not stop_event.is_set():
                self.state = "connecting"
                heartbeat_task: Optional[asyncio.Task] = None
                sent_resume = False
                auth_error = False

                try:
                    access_token = await _get_qqbot_access_token(session, appid, client_secret)
                    gateway_url = await get_qqbot_gateway_url(session, access_token)

                    async with session.ws_connect(gateway_url, heartbeat=None) as ws:
                        self._active_ws = ws
                        ack_state = {"missed": 0}

                        async def _heartbeat_loop(interval_sec: float):
                            while not stop_event.is_set() and not ws.closed:
                                await asyncio.sleep(interval_sec)
                                if stop_event.is_set() or ws.closed:
                                    break
                                if ack_state["missed"] >= 2:
                                    print("[QQBotReceiver] 心跳连续超时，主动断开准备重连")
                                    await ws.close()
                                    break
                                ack_state["missed"] += 1
                                await ws.send_json({"op": 1, "d": self._seq})

                        async for msg in ws:
                            if stop_event.is_set():
                                break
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
                                interval_ms = (payload.get("d") or {}).get("heartbeat_interval") or 45000
                                if heartbeat_task:
                                    heartbeat_task.cancel()
                                heartbeat_task = asyncio.create_task(
                                    _heartbeat_loop(max(float(interval_ms) / 1000.0, 1.0))
                                )
                                if self._session_id and self._seq is not None:
                                    sent_resume = True
                                    await ws.send_json({
                                        "op": 6,
                                        "d": {
                                            "token": f"QQBot {access_token}",
                                            "session_id": self._session_id,
                                            "seq": self._seq,
                                        },
                                    })
                                else:
                                    sent_resume = False
                                    await ws.send_json({
                                        "op": 2,
                                        "d": {
                                            "token": f"QQBot {access_token}",
                                            "intents": QQBOT_INTENTS,
                                            "shard": [0, 1],
                                        },
                                    })
                                continue

                            if op == 11:  # Heartbeat ACK
                                ack_state["missed"] = 0
                                continue

                            if op == 1:  # 服务端要求立即心跳
                                await ws.send_json({"op": 1, "d": self._seq})
                                continue

                            if op == 7:  # 网关要求重连
                                print("[QQBotReceiver] 收到网关重连指令 (op=7)，准备重新连接")
                                break

                            if op == 9:  # Invalid Session
                                resumable = bool(payload.get("d"))
                                if not resumable:
                                    self._session_id = None
                                    self._seq = None
                                if not sent_resume:
                                    auth_error = True
                                    invalidate_qqbot_token_cache(appid, client_secret)
                                    self.state = "error"
                                    self.last_error = "鉴权失败或未开通单聊/群聊事件权限，请在 QQ 开放平台检查配置"
                                    print(f"[QQBotReceiver] {self.last_error}")
                                else:
                                    print("[QQBotReceiver] 会话恢复失败 (op=9)，将重新鉴权连接")
                                break

                            if op != 0:
                                continue

                            if payload.get("s") is not None:
                                self._seq = payload["s"]

                            event_type = payload.get("t")
                            event_data = payload.get("d") or {}

                            if event_type == "READY":
                                self._session_id = event_data.get("session_id") or self._session_id
                                self.bot_name = str((event_data.get("user") or {}).get("username") or "").strip()
                                self.state = "connected"
                                self.last_error = ""
                                backoff = _MIN_BACKOFF
                                label = f"（{self.bot_name}）" if self.bot_name else ""
                                print(f"[QQBotReceiver] 已连接 QQ 开放平台网关{label}，开始监听聊天指令")
                                continue

                            if event_type == "RESUMED":
                                self.state = "connected"
                                self.last_error = ""
                                backoff = _MIN_BACKOFF
                                print("[QQBotReceiver] QQ 开放平台网关会话已恢复")
                                continue

                            self._handle_dispatch_event(event_type, event_data, appid, client_secret, session)

                except asyncio.CancelledError:
                    break
                except Exception as e:
                    if not stop_event.is_set():
                        self.state = "error"
                        self.last_error = str(e)[:160]
                        print(f"[QQBotReceiver] 网关连接异常: {self.last_error}")
                finally:
                    self._active_ws = None
                    if heartbeat_task:
                        heartbeat_task.cancel()
                        try:
                            await heartbeat_task
                        except (asyncio.CancelledError, Exception):
                            pass
                    self._cancel_bind_waiter(ConnectionError("QQ 官方机器人网关连接中断"))

                if stop_event.is_set():
                    break

                if not auth_error and self.state == "connected":
                    self.state = "connecting"

                wait_sec = _AUTH_ERROR_BACKOFF if auth_error else backoff
                if await self._sleep_or_stop(stop_event, wait_sec):
                    break
                if not auth_error:
                    backoff = min(backoff * 2.0, _MAX_BACKOFF)

    def _remember_msg_id(self, msg_id: str) -> bool:
        """记录已处理的 msg_id；若重复则返回 True。"""
        if not msg_id:
            return False
        if msg_id in self._recent_msg_ids:
            return True
        self._recent_msg_ids[msg_id] = time.time()
        while len(self._recent_msg_ids) > _RECENT_MSG_LIMIT:
            self._recent_msg_ids.popitem(last=False)
        return False

    def _handle_dispatch_event(
        self,
        event_type: Optional[str],
        data: Dict[str, Any],
        appid: str,
        client_secret: str,
        session: aiohttp.ClientSession,
    ) -> None:
        # 1. 优先响应正在进行中的「绑定单聊 / 绑定群聊」监听
        waiter = self._bind_waiter
        if waiter is not None:
            fut = waiter.get("future")
            if fut is not None and not fut.done():
                parsed = parse_qqbot_event(event_type, data)
                if parsed:
                    target_type, value, need_verify = parsed
                    verify_code = waiter.get("verify_code")
                    content_text = str(data.get("content") or "")
                    if (
                        target_type == waiter.get("mode")
                        and value
                        and (not need_verify or not verify_code or verify_code in content_text)
                    ):
                        self._bind_waiter = None
                        fut.set_result(str(value))
                        return

        # 2. 仅处理单聊与群聊 @ 机器人消息事件
        if event_type not in ("C2C_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE"):
            return

        msg_id = str(data.get("id") or "").strip()
        if self._remember_msg_id(msg_id):
            return

        parsed_cmd = extract_qqbot_command(str(data.get("content") or ""))
        if not parsed_cmd:
            return
        cmd, arg_str = parsed_cmd

        # 3. 实时读取最新配置做开关与绑定目标白名单校验
        cfg = load_webui_config()
        if not cfg.get("qqbot_enabled", False) or not cfg.get("qqbot_command_enabled", True):
            return

        if event_type == "C2C_MESSAGE_CREATE":
            target_type = "user"
            target_id = str((data.get("author") or {}).get("user_openid") or "").strip()
            allowed_target = str(cfg.get("qqbot_openid") or "").strip()
            if not allowed_target or target_id != allowed_target:
                print("[QQBotReceiver] 忽略未绑定单聊 openid 发来的指令（请先在 WebUI 绑定单聊）")
                return
        else:
            target_type = "group"
            target_id = str(data.get("group_openid") or "").strip()
            allowed_target = str(cfg.get("qqbot_group_openid") or "").strip()
            if not allowed_target or target_id != allowed_target:
                print("[QQBotReceiver] 忽略未绑定群聊 group_openid 发来的指令（请先在 WebUI 绑定群聊）")
                return

        task = asyncio.create_task(
            self._execute_and_reply(
                appid=appid,
                client_secret=client_secret,
                target_type=target_type,
                target_id=target_id,
                msg_id=msg_id,
                cmd=cmd,
                arg_str=arg_str,
                session=session,
            )
        )
        self._command_tasks.add(task)
        task.add_done_callback(self._command_tasks.discard)

    async def _execute_and_reply(
        self,
        appid: str,
        client_secret: str,
        target_type: str,
        target_id: str,
        msg_id: str,
        cmd: str,
        arg_str: str,
        session: Optional[aiohttp.ClientSession] = None,
    ) -> None:
        try:
            reply_text = await dispatch_command(cmd, arg_str, platform_name="QQ 官方机器人")
        except Exception as e:
            reply_text = f"指令执行发生异常：{e}"

        if not reply_text:
            return

        ok, detail = await reply_qqbot_message(
            appid=appid,
            client_secret=client_secret,
            target_type=target_type,
            target_id=target_id,
            content=reply_text,
            msg_id=msg_id,
            msg_seq=1,
            session=session,
        )
        if not ok:
            log_msg = f"[QQBotReceiver] 回复指令 /{cmd} 失败：{detail}"
            print(log_msg)
            try:
                from .process_manager import process_manager
                await process_manager.broadcast_log(log_msg, "stderr")
            except Exception:
                pass


# 单例服务对象
qqbot_receiver = QqBotReceiverManager()
