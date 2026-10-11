import re
import hmac
import hashlib
import json
import time
import asyncio
import ipaddress
from typing import Dict, Any, List, Optional, Tuple
from aiohttp import web

from .config import load_webui_config
from .process_manager import process_manager
from .scheduler import scheduler

# CQ 码过滤正则
CQ_CODE_RE = re.compile(r'\[CQ:[^\]]+\]')

# 中英文任务别名映射表（严格兼容官方任务与常用中文别名）
TASK_ALIASES: Dict[str, str] = {
    # 完整运行
    "完整运行": "main",
    "一键运行": "main",
    "全部": "main",
    "main": "main",

    # 日常
    "日常": "routine",
    "日常完整": "routine",
    "日常完整流程": "routine",
    "routine": "routine",
    "每日": "daily",
    "每日实训": "daily",
    "实训": "daily",
    "daily": "daily",

    # 清体力
    "清体力": "power",
    "体力": "power",
    "刷体力": "power",
    "power": "power",

    # 货币战争
    "货币战争": "currencywars",
    "currencywars": "currencywars",
    "货币战争循环": "currencywarsloop",
    "currencywarsloop": "currencywarsloop",
    "货币战争中途接管": "currencywarstemp",
    "currencywarstemp": "currencywarstemp",

    # 差分宇宙 / 模拟宇宙
    "差分宇宙": "divergent",
    "差分": "divergent",
    "divergent": "divergent",
    "差分宇宙循环": "divergentloop",
    "差分循环": "divergentloop",
    "divergentloop": "divergentloop",
    "差分宇宙中途接管": "divergenttemp",
    "divergenttemp": "divergenttemp",
    "模拟宇宙": "universe",
    "宇宙": "universe",
    "universe": "universe",
    "模拟宇宙原生界面": "universe_gui",
    "universe_gui": "universe_gui",
    "模拟宇宙更新": "universe_update",
    "universe_update": "universe_update",

    # 锄大地
    "锄大地": "fight",
    "跑图": "fight",
    "fight": "fight",
    "锄大地原生界面": "fight_gui",
    "fight_gui": "fight_gui",
    "锄大地更新": "fight_update",
    "fight_update": "fight_update",

    # 逐光捡金 (常驻挑战)
    "混沌回忆": "forgottenhall",
    "混沌": "forgottenhall",
    "深渊": "forgottenhall",
    "forgottenhall": "forgottenhall",
    "虚构叙事": "purefiction",
    "虚构": "purefiction",
    "purefiction": "purefiction",
    "末日幻影": "apocalyptic",
    "末日": "apocalyptic",
    "apocalyptic": "apocalyptic",

    # 游戏与工具
    "启动游戏": "game",
    "游戏": "game",
    "game": "game",
    "更新游戏": "game_update",
    "game_update": "game_update",
    "预下载游戏": "game_pre_download",
    "预下载": "game_pre_download",
    "game_pre_download": "game_pre_download",
    "测试推送": "notify",
    "测试通知": "notify",
    "notify": "notify",
    "兑换码": "redemption",
    "领兑换码": "redemption",
    "redemption": "redemption",
    "界面测试": "screen_test",
    "界面可切换性测试": "screen_test",
    "screen_test": "screen_test",
}

# 任务中文名称清单（用于输出展示）
TASK_DISPLAY_NAMES: Dict[str, str] = {
    "main": "完整运行",
    "routine": "日常完整流程",
    "daily": "每日实训",
    "power": "清体力",
    "currencywars": "货币战争",
    "currencywarsloop": "货币战争循环",
    "currencywarstemp": "货币战争中途接管",
    "divergent": "差分宇宙",
    "divergentloop": "差分宇宙循环",
    "divergenttemp": "差分宇宙中途接管",
    "universe": "模拟宇宙",
    "universe_gui": "模拟宇宙原生界面",
    "universe_update": "模拟宇宙更新",
    "fight": "锄大地",
    "fight_gui": "锄大地原生界面",
    "fight_update": "锄大地更新",
    "forgottenhall": "混沌回忆",
    "purefiction": "虚构叙事",
    "apocalyptic": "末日幻影",
    "game": "启动游戏",
    "game_update": "更新游戏",
    "game_pre_download": "预下载游戏",
    "notify": "测试消息推送",
    "redemption": "兑换码",
    "screen_test": "界面可切换性测试",
}

def parse_list(s: Any) -> List[str]:
    """将逗号或分号分隔的字符串转换为列表"""
    if not s:
        return []
    if isinstance(s, list):
        return [str(x).strip() for x in s if str(x).strip()]
    return [x.strip() for x in str(s).replace("，", ",").replace("；", ",").replace(";", ",").split(",") if x.strip()]

def extract_plain_text(event: Dict[str, Any]) -> str:
    """提取 OneBot 事件消息中的纯文本内容（剥离 CQ 码）"""
    msg = event.get("message")
    if isinstance(msg, str):
        return CQ_CODE_RE.sub("", msg).strip()

    if isinstance(msg, list):
        texts = []
        for seg in msg:
            if isinstance(seg, dict) and seg.get("type") == "text":
                t = (seg.get("data") or {}).get("text", "")
                if t:
                    texts.append(t)
        if texts:
            return "".join(texts).strip()

    raw = event.get("raw_message")
    if isinstance(raw, str):
        return CQ_CODE_RE.sub("", raw).strip()

    return ""

def is_loopback_addr(addr: str) -> bool:
    """判断地址是否为本地回环（兼容 localhost、127.0.0.0/8 与 IPv6 ::1）"""
    if not addr:
        return False
    text = str(addr).strip().strip("[]").split("%")[0]
    if text.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False

def verify_signature(secret: str, body_bytes: bytes, signature_header: str) -> bool:
    """校验 OneBot 上报的 HMAC SHA1 签名（X-Signature: sha1=...）"""
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha1="):
        return False
    expected = signature_header[5:].strip().lower()
    mac = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha1)
    actual = mac.hexdigest().lower()
    return hmac.compare_digest(expected, actual)

def resolve_task_id(input_str: str) -> Optional[str]:
    """解析输入的任务名或别名并返回内置任务 ID"""
    if not input_str:
        return None
    k = input_str.strip()
    if not k:
        return None
    # 优先查别名表
    if k in TASK_ALIASES:
        return TASK_ALIASES[k]
    k_lower = k.lower()
    if k_lower in TASK_ALIASES:
        return TASK_ALIASES[k_lower]
    # 纯英文且在已知任务字典中
    if k_lower in TASK_DISPLAY_NAMES:
        return k_lower
    return None

def format_duration(seconds: float) -> str:
    """格式化持续时间为可读文本"""
    s = max(0, int(seconds))
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    if h > 0:
        return f"{h}小时{m}分{sec}秒"
    if m > 0:
        return f"{m}分{sec}秒"
    return f"{sec}秒"

def help_text() -> str:
    return (
        "【三月七小助手 OneBot 控制台】\n"
        "/状态                查看运行状态\n"
        "/任务                列出可用任务\n"
        "/启动 <任务名>       启动指定任务\n"
        "/停止                停止当前任务\n"
        "/日志 [行数]         查看最近日志（默认20行）\n"
        "/定时                查看定时任务列表\n"
        "/帮助                显示本帮助\n\n"
        "任务名支持英文 ID 或中文别名（如 /每日、/清体力、/差分宇宙 等）\n"
        "亦可直接输入 /main、/每日、/体力 等快速启动"
    )

async def cmd_status() -> str:
    status = process_manager.get_status()
    lines = []
    if status.get("is_running"):
        task_id = status.get("current_task") or "main"
        task_name = TASK_DISPLAY_NAMES.get(task_id, task_id)
        dur = format_duration(status.get("duration", 0))
        lines.append(f"【当前状态：正在运行】")
        lines.append(f"任务：{task_name} ({task_id})")
        lines.append(f"运行耗时：{dur}")
        if status.get("pid"):
            lines.append(f"进程 PID：{status.get('pid')}")
    else:
        lines.append("【当前状态：空闲】")
        lines.append("当前无正在运行的任务。")

    # 定时任务统计
    scheduler.refresh_next_runs()
    enabled_tasks = [t for t in scheduler.tasks if t.get("enabled", True)]
    if enabled_tasks:
        lines.append(f"\n已启用定时任务：{len(enabled_tasks)} 个")
        # 寻找最近的一个下次执行任务
        now = time.time()
        upcoming = [t for t in enabled_tasks if t.get("next_run_ts") and t["next_run_ts"] > now]
        if upcoming:
            upcoming.sort(key=lambda x: x["next_run_ts"])
            next_t = upcoming[0]
            left_sec = next_t["next_run_ts"] - now
            t_name = next_t.get("name") or TASK_DISPLAY_NAMES.get(next_t.get("task", ""), next_t.get("task", ""))
            lines.append(f"下一任务：{t_name} @ {next_t.get('time') or '--:--'} (约 {format_duration(left_sec)} 后)")

    return "\n".join(lines)

def cmd_tasks() -> str:
    lines = ["【可用任务清单】"]
    categories = [
        ("完整运行", ["main"]),
        ("日常", ["routine", "daily", "power"]),
        ("货币战争", ["currencywars", "currencywarsloop", "currencywarstemp"]),
        ("差分宇宙", ["divergent", "divergentloop", "divergenttemp", "universe", "universe_gui", "universe_update"]),
        ("锄大地", ["fight", "fight_gui", "fight_update"]),
        ("逐光捡金", ["forgottenhall", "purefiction", "apocalyptic"]),
        ("其他", ["game", "game_update", "game_pre_download", "notify", "redemption", "screen_test"]),
    ]
    for cat_name, task_ids in categories:
        items = []
        for tid in task_ids:
            name = TASK_DISPLAY_NAMES.get(tid, tid)
            items.append(f"{name}({tid})")
        lines.append(f"● {cat_name}：{'、'.join(items)}")

    lines.append("\n使用示例：/启动 daily 或直接 /每日")
    return "\n".join(lines)

async def cmd_start(arg_str: str) -> str:
    task_id = resolve_task_id(arg_str)
    if not task_id:
        return f"未识别的任务名称：{arg_str}\n发送 /任务 可查看完整任务列表。"

    task_name = TASK_DISPLAY_NAMES.get(task_id, task_id)
    success, msg = await process_manager.start_task(task_id)
    if success:
        return f"已成功启动任务：{task_name} ({task_id})"
    else:
        return f"启动失败：{msg}"

async def cmd_stop() -> str:
    success, msg = await process_manager.stop_task()
    return msg

def cmd_logs(arg_str: str) -> str:
    n = 20
    if arg_str:
        try:
            n = int(arg_str.strip())
            n = max(1, min(50, n))
        except Exception:
            pass

    logs = process_manager.logs
    if not logs:
        return "当前暂无运行日志。"

    selected = logs[-n:]
    lines = []
    for entry in selected:
        t = entry.get("time", "")
        text = entry.get("text", "")
        lines.append(f"[{t}] {text}" if t else text)

    combined = "\n".join(lines)
    max_len = 1800
    if len(combined) > max_len:
        combined = "...\n" + combined[-max_len:]
    return f"【控制台最新 {len(selected)} 行日志】\n{combined}"

def cmd_schedule() -> str:
    scheduler.refresh_next_runs()
    tasks = scheduler.tasks
    if not tasks:
        return "当前未配置任何定时任务。"

    lines = ["【定时任务列表】"]
    for t in tasks:
        flag = "●" if t.get("enabled", True) else "○"
        status_suffix = "" if t.get("enabled", True) else " (已停用)"
        t_id = t.get("task", "")
        t_name = TASK_DISPLAY_NAMES.get(t_id, t_id)
        sched_desc = t.get("type", "daily")
        if t.get("type") == "daily":
            sched_desc = f"每日 {t.get('time', '08:00')}"
        elif t.get("type") == "weekly":
            sched_desc = f"每周 {t.get('time', '08:00')}"
        elif t.get("type") == "once":
            sched_desc = f"单次 {t.get('datetime', '')}"
        elif t.get("type") == "interval":
            sched_desc = f"每隔 {t.get('interval_minutes', 60)} 分钟"

        lines.append(f"{flag} {t_name} [{sched_desc}]{status_suffix}")

    return "\n".join(lines)

async def dispatch_command(cmd: str, arg_str: str) -> Optional[str]:
    """核心命令分发器"""
    c = cmd.lower()
    if c in ("help", "帮助", "h", "?", "？"):
        return help_text()

    if c in ("status", "状态", "state"):
        return await cmd_status()

    if c in ("tasks", "任务", "任务列表", "list"):
        return cmd_tasks()

    if c in ("start", "启动", "运行", "run"):
        if not arg_str:
            return "用法：/启动 <任务名>，例如 /启动 main 或 /启动 每日"
        return await cmd_start(arg_str)

    if c in ("stop", "停止", "取消", "终止"):
        return await cmd_stop()

    if c in ("log", "logs", "日志"):
        return cmd_logs(arg_str)

    if c in ("schedule", "定时", "计划", "定时任务"):
        return cmd_schedule()

    # 快捷任务指令（例如直接输入 /main、/每日、/货币战争 等）
    direct_task_id = resolve_task_id(cmd)
    if direct_task_id:
        return await cmd_start(cmd)

    return f"未知指令：{cmd}\n发送 /帮助 可查看可用指令列表。"

async def process_onebot_event(event: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """处理一条 OneBot 事件，如果是命令则返回 Quick Operation 回复字典"""
    if event.get("post_type") != "message":
        return None

    msg_type = event.get("message_type")
    user_id = str(event.get("user_id") or "")
    group_id = str(event.get("group_id") or "") if msg_type == "group" else ""

    # 白名单安全过滤
    if msg_type == "group":
        allowed_groups = parse_list(cfg.get("onebot_server_allowed_groups"))
        if allowed_groups and group_id not in allowed_groups:
            return None
    elif msg_type == "private":
        allowed_users = parse_list(cfg.get("onebot_server_allowed_users"))
        if allowed_users and user_id not in allowed_users:
            return None
    else:
        return None

    raw_text = extract_plain_text(event)
    if not raw_text:
        return None

    # 命令前缀校验
    prefixes = parse_list(cfg.get("onebot_server_prefix") or "/")
    if not prefixes:
        prefixes = ["/", "／"]
    # 增加全角斜杠兼容
    if "/" in prefixes and "／" not in prefixes:
        prefixes.append("／")

    matched_prefix = None
    for p in prefixes:
        if raw_text.startswith(p):
            matched_prefix = p
            break

    if not matched_prefix:
        return None

    cmd_line = raw_text[len(matched_prefix):].strip()
    if not cmd_line:
        return None

    parts = cmd_line.split(maxsplit=1)
    cmd = parts[0]
    arg_str = parts[1].strip() if len(parts) > 1 else ""

    try:
        reply_text = await dispatch_command(cmd, arg_str)
    except Exception as e:
        reply_text = f"指令执行发生异常：{e}"

    if not reply_text:
        return None

    # 构建 OneBot v11 Quick Operation 响应
    reply_payload: Dict[str, Any] = {
        "reply": reply_text,
        "auto_escape": True
    }
    if msg_type == "group" and cfg.get("onebot_server_reply_at", True):
        reply_payload["at_sender"] = True

    return reply_payload

async def handle_onebot_request(request: web.Request) -> web.Response:
    """处理来自 OneBot 上报的 HTTP POST 请求"""
    cfg = load_webui_config()
    secret = str(cfg.get("onebot_server_secret") or "").strip()

    # 未配置签名密钥时只信任本机请求，避免任意可达主机执行 /启动 等控制指令
    if not secret and not is_loopback_addr(request.remote or ""):
        return web.Response(
            text=(
                "403 Forbidden: 未配置 onebot_server_secret 签名密钥时，仅接受来自本机 (127.0.0.1/::1) 的请求。\n"
                "如需从其他主机上报，请在 WebUI 设置中配置签名密钥。\n"
            ),
            status=403,
            content_type="text/plain",
            charset="utf-8"
        )

    if request.method == "GET":
        return web.Response(text="March7th Assistant OneBot Webhook is running.\n", content_type="text/plain", charset="utf-8")

    if request.method != "POST":
        return web.Response(text="Method Not Allowed", status=405)

    try:
        body_bytes = await request.read()
    except Exception as e:
        return web.Response(text=f"Bad Request: {e}", status=400)

    # 校验签名
    if secret:
        sig_header = request.headers.get("X-Signature", "")
        if not verify_signature(secret, body_bytes, sig_header):
            return web.Response(text="Signature mismatch", status=401)

    try:
        event = json.loads(body_bytes.decode("utf-8", errors="replace"))
    except Exception as e:
        return web.Response(text=f"Invalid JSON: {e}", status=400)

    reply_data = await process_onebot_event(event, cfg)
    if reply_data:
        return web.json_response(reply_data)
    else:
        return web.json_response({})

class OneBotServerManager:
    """独立端口 OneBot 监听服务管理器"""

    def __init__(self):
        self.runner: Optional[web.AppRunner] = None
        self.site: Optional[web.TCPSite] = None
        self.running: bool = False
        self.current_host: str = ""
        self.current_port: int = 0
        self.lock = asyncio.Lock()

    def get_status(self) -> Dict[str, Any]:
        cfg = load_webui_config()
        enabled = bool(cfg.get("onebot_server_enabled", False))
        port = int(cfg.get("onebot_server_port") or 5701)
        host = str(cfg.get("onebot_server_host") or "127.0.0.1").strip()
        secret = str(cfg.get("onebot_server_secret") or "").strip()
        return {
            "enabled": enabled,
            "running": self.running,
            "host": self.current_host if self.running else host,
            "port": self.current_port if self.running else port,
            "secret_configured": bool(secret),
            # 对外可达却无签名密钥：独立服务会拒绝启动，主端口 webhook 也会拒绝非本机请求
            "insecure_bind": enabled and not secret and not is_loopback_addr(host),
        }

    async def start(self):
        async with self.lock:
            cfg = load_webui_config()
            if not cfg.get("onebot_server_enabled", False):
                return

            port = int(cfg.get("onebot_server_port") or 5701)
            host = str(cfg.get("onebot_server_host") or "127.0.0.1").strip()
            secret = str(cfg.get("onebot_server_secret") or "").strip()
            if port <= 0:
                # 端口 <= 0 表示仅使用主 WebUI 端口的 /api/onebot/webhook 接收，不开启独立端口
                return

            if not secret and not is_loopback_addr(host):
                # 无签名密钥又对外监听，等于把任务控制权交给任意可达主机，拒绝启动
                self.running = False
                print(
                    f"[OneBotServer] 已拒绝启动：监听地址 {host} 对外可达，但未配置 onebot_server_secret 签名密钥。"
                    f"请配置签名密钥，或将监听地址改为 127.0.0.1。"
                )
                return

            if self.running:
                if self.current_host == host and self.current_port == port:
                    return
                await self._stop_locked()

            try:
                app = web.Application()
                app.router.add_get("/", handle_onebot_request)
                app.router.add_post("/", handle_onebot_request)
                app.router.add_get("/webhook", handle_onebot_request)
                app.router.add_post("/webhook", handle_onebot_request)

                self.runner = web.AppRunner(app)
                await self.runner.setup()
                self.site = web.TCPSite(self.runner, host=host, port=port)
                await self.site.start()
                self.running = True
                self.current_host = host
                self.current_port = port
                print(f"[OneBotServer] 消息接收服务已启动，正在监听 http://{host}:{port}/")
            except Exception as e:
                self.running = False
                print(f"[OneBotServer] 启动独立接收服务失败: {e}")

    async def _stop_locked(self):
        if self.site:
            try:
                await self.site.stop()
            except Exception:
                pass
            self.site = None

        if self.runner:
            try:
                await self.runner.cleanup()
            except Exception:
                pass
            self.runner = None

        self.running = False
        self.current_host = ""
        self.current_port = 0

    async def stop(self):
        async with self.lock:
            await self._stop_locked()

    async def reload(self):
        await self.stop()
        await self.start()

# 单例服务对象
onebot_receiver = OneBotServerManager()
