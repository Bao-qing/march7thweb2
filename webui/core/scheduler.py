import time
import uuid
import asyncio
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
from .config import load_webui_config, save_webui_config
from .process_manager import process_manager
from .notifier import send_onebot_message

def _parse_hhmm(s: str) -> tuple[int, int]:
    try:
        parts = s.split(":")
        return int(parts[0]), int(parts[1])
    except Exception:
        return 8, 0

class Scheduler:
    """定时任务调度器：支持单次、每日、每周、周期性间隔调度，内置防冲突与历史记录"""

    def __init__(self):
        self.tasks: List[Dict[str, Any]] = []
        self.history: List[Dict[str, Any]] = []
        self.max_history = 200
        self.lock = asyncio.Lock()
        self._load()

    def _load(self):
        data = load_webui_config().get("schedules") or {}
        if isinstance(data, dict):
            self.tasks = data.get("tasks", []) or []
            self.history = data.get("history", []) or []
        else:
            self.tasks = []
            self.history = []

    def _save(self):
        save_webui_config({
            "schedules": {
                "tasks": self.tasks,
                "history": self.history
            }
        })

    def compute_next_run(self, task: Dict[str, Any], from_ts: float = None) -> Optional[float]:
        """计算指定任务在 from_ts（默认为当前时间）之后的下一个触发时间戳（秒）"""
        if from_ts is None:
            from_ts = time.time()
        sched_type = task.get("type", "daily")

        if sched_type == "once":
            dt_str = task.get("datetime", "")
            if not dt_str:
                return None
            try:
                dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
                ts = dt.timestamp()
                return ts if ts > from_ts else None
            except Exception:
                return None

        if sched_type == "interval":
            minutes = int(task.get("interval_minutes", 60) or 60)
            return from_ts + max(1, minutes) * 60

        h, m = _parse_hhmm(task.get("time", "08:00"))
        base = datetime.fromtimestamp(from_ts)

        if sched_type == "daily":
            nxt = base.replace(hour=h, minute=m, second=0, microsecond=0)
            if nxt.timestamp() <= from_ts:
                nxt += timedelta(days=1)
            return nxt.timestamp()

        if sched_type == "weekly":
            days = task.get("days", [1])
            if not days:
                days = [1]
            for i in range(8):
                cand = base.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(days=i)
                # cand.weekday() 为 0~6，对应周一至周日 (1~7)
                if (cand.weekday() + 1) in days and cand.timestamp() > from_ts:
                    return cand.timestamp()
            return None

        return None

    def refresh_next_runs(self):
        """刷新缺失下次运行时间的任务"""
        now = time.time()
        for t in self.tasks:
            if t.get("enabled", True) and t.get("next_run_ts") is None:
                t["next_run_ts"] = self.compute_next_run(t, now)

    def add_task(self, data: Dict[str, Any]) -> Dict[str, Any]:
        task = {
            "id": uuid.uuid4().hex[:8],
            "task": data.get("task", "main"),
            "name": data.get("name", ""),
            "type": data.get("type", "daily"),
            "time": data.get("time", "08:00"),
            "datetime": data.get("datetime", ""),
            "days": data.get("days", [1]),
            "interval_minutes": int(data.get("interval_minutes", 60) or 60),
            "conflict": data.get("conflict", "skip"),
            "enabled": bool(data.get("enabled", True)),
            "next_run_ts": None,
            "last_run_ts": None,
            "last_result": None,
            "run_count": 0,
            "created_at": time.time()
        }
        task["next_run_ts"] = self.compute_next_run(task)
        self.tasks.append(task)
        self._save()
        return task

    def update_task(self, task_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for t in self.tasks:
            if t["id"] == task_id:
                for k in ("task", "name", "type", "time", "datetime", "days", "interval_minutes", "conflict", "enabled"):
                    if k in data:
                        t[k] = data[k]
                t["next_run_ts"] = self.compute_next_run(t)
                self._save()
                return t
        return None

    def delete_task(self, task_id: str) -> bool:
        for i, t in enumerate(self.tasks):
            if t["id"] == task_id:
                self.tasks.pop(i)
                self._save()
                return True
        return False

    def toggle_task(self, task_id: str, enabled: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        for t in self.tasks:
            if t["id"] == task_id:
                t["enabled"] = not t.get("enabled", True) if enabled is None else bool(enabled)
                if t["enabled"] and t.get("next_run_ts") is None:
                    t["next_run_ts"] = self.compute_next_run(t)
                self._save()
                return t
        return None

    def add_history(self, task_id: str, status: str, message: str):
        entry = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "task_id": task_id,
            "status": status,
            "message": message
        }
        self.history.append(entry)
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history:]
        self._save()

    async def execute(self, task: Dict[str, Any]):
        """执行指定定时任务并根据策略处理冲突"""
        task_id = task["id"]
        task_name = task.get("task", "main")
        conflict = task.get("conflict", "skip")
        now = time.time()

        is_running = process_manager.process is not None and process_manager.process.returncode is None

        if is_running:
            if conflict == "skip":
                msg = f"当前已有任务正在执行，本次调度跳过（{task_name}）"
                self.add_history(task_id, "skipped", msg)
                task["last_run_ts"] = now
                task["last_result"] = "skipped"
                task["next_run_ts"] = self.compute_next_run(task, now)
                self._save()

                cfg = load_webui_config()
                if cfg.get("onebot_enabled") and cfg.get("onebot_notify_schedule", True):
                    asyncio.create_task(send_onebot_message(
                        f"【三月七小助手】定时任务已跳过: {task_name}",
                        f"原因: 检测到已有任务正在运行，按策略跳过本次执行。"
                    ))
                return
            else:
                await process_manager.stop_task()
                self.add_history(task_id, "interrupt", f"因任务冲突，已强制打断前一个任务以执行 {task_name}")
                await asyncio.sleep(1.5)

        success, start_msg = await process_manager.start_task(task_name)
        task["last_run_ts"] = now
        task["run_count"] = task.get("run_count", 0) + 1
        task["last_result"] = "started" if success else "failed"

        # 如果是单次任务，执行后自动禁用
        if task.get("type") == "once":
            task["enabled"] = False
            task["next_run_ts"] = None
        else:
            task["next_run_ts"] = self.compute_next_run(task, now)

        self.add_history(task_id, "started" if success else "failed", f"任务 [{task_name}] 调度启动: {start_msg}")
        self._save()

        cfg = load_webui_config()
        if cfg.get("onebot_enabled") and cfg.get("onebot_notify_schedule", True):
            asyncio.create_task(send_onebot_message(
                f"【三月七小助手】定时任务触发: {task_name}",
                f"启动状态: {'成功' if success else '失败'}\n详情: {start_msg}"
            ))

    async def check_due(self):
        """扫描并执行已到期的任务"""
        due = []
        async with self.lock:
            now = time.time()
            for t in self.tasks:
                if not t.get("enabled", True):
                    continue
                nxt = t.get("next_run_ts")
                if nxt is not None and now >= nxt:
                    due.append(t)

        for t in due:
            await self.execute(t)

    async def run_loop(self):
        """后台轮询主循环"""
        while True:
            try:
                await self.check_due()
            except Exception as e:
                print(f"[Scheduler] 调度扫描异常: {e}")
            await asyncio.sleep(15)

scheduler = Scheduler()
