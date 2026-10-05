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

# 任务元数据（与前端卡片与选择框保持一致）
TASKS_METADATA = [
    {"id": "main", "name": "完整运行", "desc": "执行预设的全部日常任务流程", "avatar": "/assets/app/images/March7th.jpg", "role": "三月七", "primary": True},
    {"id": "routine", "name": "日常", "desc": "执行每日实训及领奖等日常事项", "avatar": "/assets/app/images/JingYuan.jpg", "role": "景元", "primary": True},
    {"id": "daily", "name": "每日实训", "desc": "仅自动完成每日活跃度实训", "avatar": "/assets/app/images/JingYuan.jpg", "role": "景元", "primary": False},
    {"id": "power", "name": "清体力", "desc": "根据配置自动刷取指定拟造花萼或遗器副本", "avatar": "/assets/app/images/March7th.jpg", "role": "三月七", "primary": False},
    {"id": "currencywars", "name": "货币战争", "desc": "货币战争自动化任务执行", "avatar": "/assets/app/images/Yanqing.jpg", "role": "彦卿", "primary": True},
    {"id": "divergent", "name": "差分宇宙", "desc": "差分宇宙自动化刷取与通关", "avatar": "/assets/app/images/Herta.jpg", "role": "黑塔", "primary": True},
    {"id": "fight", "name": "锄大地", "desc": "星穹铁道大地图锄大地跑图打怪", "avatar": "/assets/app/images/SilverWolf.jpg", "role": "银狼", "primary": True},
    {"id": "universe", "name": "模拟宇宙", "desc": "传统模拟宇宙自动化通关", "avatar": "/assets/app/images/Herta.jpg", "role": "黑塔", "primary": False},
    {"id": "forgottenhall", "name": "混沌回忆", "desc": "混沌回忆挑战与奖励领取", "avatar": "/assets/app/images/Bronya.jpg", "role": "布洛妮娅", "primary": True},
    {"id": "game", "name": "启动游戏", "desc": "启动游戏（本地客户端或内置云游戏）", "avatar": "/assets/app/images/March7th.jpg", "role": "三月七", "primary": False},
    {"id": "screen_test", "name": "界面可切换性测试", "desc": "以最短路径遍历游戏各层级界面", "avatar": "/assets/app/images/SilverWolf.jpg", "role": "银狼", "primary": False}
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

    def get_status(self) -> Dict[str, Any]:
        is_running = self.process is not None and self.process.returncode is None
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
            if self.process and self.process.returncode is None:
                return False, f"已有任务 [{self.current_task}] 正在运行中，请先停止该任务"

            cfg = load_webui_config()
            self.max_logs = int(cfg.get("max_logs") or 3000)
            assistant_dir = get_assistant_dir()
            exe_path = get_assistant_exe(assistant_dir)
            main_py = get_assistant_main_py(assistant_dir)

            if os.path.isfile(exe_path):
                cmd = [exe_path]
                if task_name:
                    cmd.append(task_name)
            elif os.path.isfile(main_py):
                python_exe = get_assistant_python(assistant_dir)
                cmd = [python_exe, main_py]
                if task_name:
                    cmd.append(task_name)
            else:
                msg = f"未在目录 {assistant_dir} 中找到 main.py 或 March7th Assistant.exe，请检查小助手目录配置！"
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
        """后台监控子进程输出并等待其结束"""
        task_name = self.current_task or "main"
        start_t = self.start_time or time.time()
        proc = self.process

        stdout_task = asyncio.create_task(self._read_stream(proc.stdout, "stdout"))
        stderr_task = asyncio.create_task(self._read_stream(proc.stderr, "stderr"))
        await asyncio.gather(stdout_task, stderr_task)
        ret_code = await proc.wait()

        duration = int(time.time() - start_t)
        status_text = "成功完成" if ret_code == 0 else f"退出码 {ret_code}"
        await self.broadcast_log(f"=== [系统] 任务 [{task_name}] 执行完毕，状态: {status_text} (总耗时: {duration}秒) ===", "system")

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
            if not self.process or self.process.returncode is not None:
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
