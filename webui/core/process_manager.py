import os
import sys
import re
import time
import asyncio
import psutil
from typing import Dict, Any, List, Tuple, Set, Optional, Callable
from .config import get_assistant_dir, load_webui_config, detect_assistant_mode

# ANSI 终端控制序列过滤正则
ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|[\x00-\x08\x0b\x0c\x0e-\x1f]')

def strip_ansi(text: str) -> str:
    """过滤 ANSI 控制符，避免前端终端乱码"""
    return ANSI_ESCAPE_RE.sub("", text)

def get_assistant_python(base_dir: str = None) -> str:
    """获取三月七小助手专用的 Python 解释器（优先使用虚拟环境中的 Python）"""
    base = base_dir or get_assistant_dir()
    candidates = (
        os.path.join(base, ".venv", "Scripts", "python.exe"),
        os.path.join(base, "venv", "Scripts", "python.exe"),
        os.path.join(base, ".venv", "bin", "python"),
        os.path.join(base, "venv", "bin", "python"),
    )
    for p in candidates:
        if os.path.isfile(p):
            return p
    return sys.executable

def get_assistant_exe(base_dir: str = None) -> str:
    base = base_dir or get_assistant_dir()
    return os.path.join(base, "March7th Assistant.exe")

def get_assistant_main_py(base_dir: str = None) -> str:
    base = base_dir or get_assistant_dir()
    return os.path.join(base, "main.py")

# 任务元数据（按官方 7 大功能模块划分，支持子任务下拉选择）
TASKS_METADATA = [
    {
        "id": "main",
        "name": "完整运行",
        "desc": "执行预设的全部日常任务流程",
        "avatar": "/assets/app/images/March7th.jpg",
        "role": "三月七",
        "primary": True,
        "sub_tasks": [
            {"id": "main", "name": "完整运行", "desc": "执行预设的全部日常任务流程"}
        ]
    },
    {
        "id": "routine",
        "name": "日常",
        "desc": "执行每日实训及领奖等日常事项",
        "avatar": "/assets/app/images/JingYuan.jpg",
        "role": "景元",
        "primary": True,
        "sub_tasks": [
            {"id": "routine", "name": "日常完整流程", "desc": "每日实训与奖励统一全自动处理"},
            {"id": "daily", "name": "每日实训", "desc": "仅自动完成每日活跃度实训并领奖"},
            {"id": "power", "name": "清体力", "desc": "根据配置自动刷取指定副本或遗器"}
        ]
    },
    {
        "id": "currencywars",
        "name": "货币战争",
        "desc": "全新货币战争玩法自动化策略与积分获取",
        "avatar": "/assets/app/images/Yanqing.jpg",
        "role": "彦卿",
        "primary": True,
        "sub_tasks": [
            {"id": "currencywars", "name": "货币战争", "desc": "货币战争常规运行一次"},
            {"id": "currencywarsloop", "name": "货币战争循环", "desc": "货币战争持续循环刷取"},
            {"id": "currencywarstemp", "name": "货币战争中途接管", "desc": "中途接管当前进行中的对局"}
        ]
    },
    {
        "id": "divergent",
        "name": "差分宇宙",
        "desc": "差分宇宙与传统模拟宇宙全自动通关",
        "avatar": "/assets/app/images/Herta.jpg",
        "role": "黑塔",
        "primary": True,
        "sub_tasks": [
            {"id": "divergent", "name": "差分宇宙", "desc": "差分宇宙常规运行一次"},
            {"id": "divergentloop", "name": "差分宇宙循环", "desc": "差分宇宙自动循环刷取"},
            {"id": "divergenttemp", "name": "差分宇宙中途接管", "desc": "中途接管差分宇宙对局"},
            {"id": "universe", "name": "模拟宇宙", "desc": "传统模拟宇宙自动化通关"},
            {"id": "universe_gui", "name": "模拟宇宙原生界面", "desc": "打开模拟宇宙独立原生窗口"},
            {"id": "universe_update", "name": "模拟宇宙更新", "desc": "更新模拟宇宙资源与脚本"}
        ]
    },
    {
        "id": "fight",
        "name": "锄大地",
        "desc": "星穹铁道全地图跑图打怪与掉落物收集",
        "avatar": "/assets/app/images/SilverWolf.jpg",
        "role": "银狼",
        "primary": True,
        "sub_tasks": [
            {"id": "fight", "name": "锄大地", "desc": "全地图自动跑图打怪"},
            {"id": "fight_gui", "name": "锄大地原生界面", "desc": "打开锄大地独立原生窗口"},
            {"id": "fight_update", "name": "锄大地更新", "desc": "更新锄大地地图路线脚本"}
        ]
    },
    {
        "id": "forgottenhall",
        "name": "逐光捡金",
        "desc": "混沌回忆、虚构叙事、末日幻影常驻挑战",
        "avatar": "/assets/app/images/Bronya.jpg",
        "role": "布洛妮娅",
        "primary": True,
        "sub_tasks": [
            {"id": "forgottenhall", "name": "混沌回忆", "desc": "自动挑战混沌回忆关卡"},
            {"id": "purefiction", "name": "虚构叙事", "desc": "自动挑战虚构叙事群怪关卡"},
            {"id": "apocalyptic", "name": "末日幻影", "desc": "自动挑战末日幻影首领关卡"}
        ]
    },
    {
        "id": "game",
        "name": "其他",
        "desc": "游戏客户端、更新与辅助工具",
        "avatar": "/assets/app/images/March7th.jpg",
        "role": "三月七",
        "primary": False,
        "sub_tasks": [
            {"id": "game", "name": "启动游戏", "desc": "启动游戏（本地客户端或内置云游戏）"},
            {"id": "game_update", "name": "更新游戏", "desc": "通过启动器检查并更新游戏客户端"},
            {"id": "game_pre_download", "name": "预下载游戏", "desc": "通过启动器预下载新版本游戏资源"},
            {"id": "notify", "name": "测试消息推送", "desc": "发送一条测试通知到已配置的推送渠道"},
            {"id": "redemption", "name": "兑换码", "desc": "自动拉取最新官方兑换码并尝试激活"},
            {"id": "screen_test", "name": "界面可切换性测试", "desc": "以最短路径遍历游戏各层级界面"}
        ]
    }
]

class ProcessManager:
    """三月七小助手进程管理与实时日志分发中心"""

    def __init__(self):
        self.process: Optional[asyncio.subprocess.Process] = None
        self.current_task: Optional[str] = None
        self.start_time: Optional[float] = None
        self.banner_detected: bool = False
        self.logs: List[Dict[str, str]] = []
        self.max_logs: int = 3000
        self.subscribers: Set[asyncio.Queue] = set()
        self.lock = asyncio.Lock()
        self.on_task_finished_callbacks: List[Callable] = []

    def _is_alive(self) -> bool:
        """精准检测当前任务进程在操作系统中是否真实存活"""
        if self.process is None:
            return False
        if self.process.returncode is not None:
            return False
        try:
            return psutil.pid_exists(self.process.pid)
        except Exception:
            return False

    def is_running(self) -> bool:
        """对外公开的运行态判断，与 get_status 共用同一套探活口径"""
        alive = self._is_alive()
        # 实时存活兜底：若进程在操作系统中已死亡但状态变量尚未清理，立即解除
        if self.process is not None and not alive:
            self.process = None
            self.current_task = None
            self.start_time = None
        return alive

    def get_status(self) -> Dict[str, Any]:
        is_running = self.is_running()
        duration = int(time.time() - self.start_time) if (is_running and self.start_time) else 0
        assistant_dir = get_assistant_dir()
        return {
            "is_running": is_running,
            "current_task": self.current_task if is_running else None,
            "duration": duration,
            "pid": self.process.pid if is_running else None,
            "banner_detected": self.banner_detected if is_running else False,
            "mode": detect_assistant_mode(assistant_dir),
            "executable_found": os.path.exists(get_assistant_exe(assistant_dir)),
            "assistant_dir": assistant_dir
        }

    async def broadcast_log(self, text: str, stream: str = "stdout"):
        """向所有在线客户端分发一条实时日志并追加到环形缓冲区"""
        entry = {
            "time": time.strftime("%H:%M:%S"),
            "stream": stream,
            "text": text
        }
        self.logs.append(entry)
        if len(self.logs) > self.max_logs:
            self.logs.pop(0)

        # 检测任务开始横幅
        if "开始运行" in text or "March7th Assistant" in text or "--- 开始运行" in text:
            self.banner_detected = True

        for q in list(self.subscribers):
            try:
                q.put_nowait(entry)
            except Exception:
                pass

    async def _read_stream(self, stream, stream_name: str):
        while True:
            line = await stream.readline()
            if not line:
                break
            try:
                decoded = line.decode("utf-8", errors="replace").rstrip("\r\n")
            except Exception:
                decoded = str(line)
            clean_line = strip_ansi(decoded)
            if clean_line:
                await self.broadcast_log(clean_line, stream_name)

    async def start_task(self, task_name: str = "main", extra_args: List[str] = None) -> Tuple[bool, str]:
        """异步拉起三月七小助手进程执行指定任务"""
        async with self.lock:
            if self.process is not None:
                if not self._is_alive():
                    # 旧进程已不在运行，自动重置清理，避免状态锁死
                    self.process = None
                    self.current_task = None
                    self.start_time = None
                else:
                    return False, f"已有任务 [{self.current_task}] 正在运行中，请先停止该任务"

            cfg = load_webui_config()
            self.max_logs = int(cfg.get("max_logs") or 3000)
            assistant_dir = get_assistant_dir()
            runner_py = os.path.join(assistant_dir, "web", "runner.py")
            exe_path = get_assistant_exe(assistant_dir)
            main_py = get_assistant_main_py(assistant_dir)

            # 优先使用专为无头任务执行设计的 web/runner.py，其次使用可执行文件，再次使用 main.py
            if os.path.isfile(runner_py):
                python_exe = get_assistant_python(assistant_dir)
                cmd = [python_exe, runner_py]
                if task_name:
                    cmd.append(task_name)
            elif os.path.isfile(exe_path):
                cmd = [exe_path]
                if task_name:
                    cmd.append(task_name)
            elif os.path.isfile(main_py):
                python_exe = get_assistant_python(assistant_dir)
                cmd = [python_exe, main_py]
                if task_name:
                    cmd.append(task_name)
            else:
                msg = f"未在目录 {assistant_dir} 中找到 web/runner.py 或 main.py 或 March7th Assistant.exe，请检查小助手目录配置！"
                await self.broadcast_log(msg, "error")
                return False, msg

            if extra_args:
                cmd.extend(extra_args)

            cmd_display = " ".join(cmd)
            self.banner_detected = False
            await self.broadcast_log(f"=== [系统] 启动任务: {task_name or 'main'} (工作目录: {assistant_dir}) ===", "system")
            await self.broadcast_log(f"=== [系统] 执行命令: {cmd_display} ===", "system")

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"
            env["GIT_TERMINAL_PROMPT"] = "0"
            # 关键环境变量：通知小助手处于无头管理模式，跳过 pause_on_error / pause_on_success 等 input("按回车继续") 阻塞
            env["MARCH7TH_GUI_STARTED"] = "true"
            env["MARCH7TH_DOCKER_STARTED"] = "true"

            try:
                self.process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=assistant_dir,
                    env=env
                )
                self.current_task = task_name or "main"
                self.start_time = time.time()
                asyncio.create_task(self._monitor_process())
                return True, f"任务 [{self.current_task}] 启动成功 (PID: {self.process.pid})"
            except Exception as e:
                err_msg = f"启动进程失败: {e}"
                await self.broadcast_log(err_msg, "error")
                return False, err_msg

    async def _monitor_process(self):
        """后台监控子进程输出并等待其结束（绝不死等管道流 EOF）"""
        task_name = self.current_task or "main"
        start_t = self.start_time or time.time()
        proc = self.process

        stdout_task = asyncio.create_task(self._read_stream(proc.stdout, "stdout"))
        stderr_task = asyncio.create_task(self._read_stream(proc.stderr, "stderr"))

        # 核心修复：优先等待进程本身退出（无论管道是否被孙子进程继承，进程结束即代表任务完成）
        try:
            ret_code = await proc.wait()
        except Exception as e:
            ret_code = -1
            print(f"[ProcessManager] 等待进程退出异常: {e}")

        # 给流读取任务最多 1.5 秒收取剩余缓冲区日志，超时直接取消流任务，杜绝卡死
        try:
            await asyncio.wait_for(asyncio.gather(stdout_task, stderr_task, return_exceptions=True), timeout=1.5)
        except (asyncio.TimeoutError, Exception):
            stdout_task.cancel()
            stderr_task.cancel()

        duration = int(time.time() - start_t)
        status_text = "成功完成" if ret_code == 0 else f"退出码 {ret_code}"
        await self.broadcast_log(f"=== [系统] 任务 [{task_name}] 执行完毕，状态: {status_text} (总耗时: {duration}秒) ===", "system")

        # 立即解除运行中标记与变量占用
        self.process = None
        self.current_task = None
        self.start_time = None

        # 触发完成回调
        for cb in self.on_task_finished_callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    asyncio.create_task(cb(task_name, ret_code, duration))
                else:
                    cb(task_name, ret_code, duration)
            except Exception as e:
                print(f"[ProcessManager] 任务完成回调异常: {e}")

    async def stop_task(self) -> Tuple[bool, str]:
        """强制终止当前正在运行的任务进程树"""
        async with self.lock:
            if not self._is_alive():
                # 进程已退出或从未启动：顺带清理残留状态，避免与 is_running 口径不一致
                self.process = None
                self.current_task = None
                self.start_time = None
                return False, "当前无正在运行的任务"

            pid = self.process.pid
            task_name = self.current_task
            try:
                parent = psutil.Process(pid)
                # 递归杀掉所有子进程
                children = parent.children(recursive=True)
                for child in children:
                    try:
                        child.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                parent.kill()
                await self.broadcast_log(f"=== [系统] 任务 [{task_name}] 已被用户手动强制终止 (PID: {pid}) ===", "system")
                self.process = None
                self.current_task = None
                self.start_time = None
                return True, f"任务 [{task_name}] 已成功终止"
            except psutil.NoSuchProcess:
                self.process = None
                self.current_task = None
                self.start_time = None
                return True, "进程已提前退出"
            except Exception as e:
                err_msg = f"终止任务失败: {e}"
                await self.broadcast_log(err_msg, "error")
                return False, err_msg

def get_cloud_game_processes() -> List[psutil.Process]:
    """检测当前系统中运行的云游戏浏览器进程"""
    matched = []
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            name = (proc.info['name'] or '').lower()
            if 'chrome' in name or 'chromedriver' in name or 'edge' in name:
                cmdline = ' '.join(proc.info.get('cmdline') or [])
                if '--march-7th-assistant-sr-cloud-game' in cmdline:
                    matched.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return matched

def is_cloud_game_running() -> bool:
    return len(get_cloud_game_processes()) > 0

def kill_cloud_game() -> int:
    procs = get_cloud_game_processes()
    count = 0
    for proc in procs:
        try:
            proc.kill()
            count += 1
        except Exception:
            pass
    return count

# 单例进程管理器
process_manager = ProcessManager()
