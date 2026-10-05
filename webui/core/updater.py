import os
import asyncio
from typing import Dict, Any, Tuple
from .config import get_assistant_dir, load_webui_config, read_assistant_version
from .process_manager import process_manager
from .notifier import send_onebot_message

async def run_git_pull() -> Tuple[bool, str]:
    """在三月七小助手目录安全执行 git pull 以及 submodule 更新"""
    assistant_dir = get_assistant_dir()
    git_dir = os.path.join(assistant_dir, ".git")
    if not os.path.isdir(git_dir):
        msg = f"目录 {assistant_dir} 不是 Git 仓库，无法执行 git pull"
        await process_manager.broadcast_log(f"[自动更新] {msg}", "stderr")
        return False, msg

    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["PYTHONIOENCODING"] = "utf-8"

    cmd = ["git", "-c", "safe.directory=*", "pull"]
    await process_manager.broadcast_log(f"[自动更新] 开始在 {assistant_dir} 执行 git pull 拉取最新代码...", "system")

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=assistant_dir,
            env=env
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=90.0)
        out_msg = (stdout.decode("utf-8", errors="replace") + "\n" + stderr.decode("utf-8", errors="replace")).strip()

        if proc.returncode == 0:
            await process_manager.broadcast_log(f"[自动更新] git pull 执行完成:\n{out_msg}", "stdout")
            # 尝试同步子模块
            sub_cmd = ["git", "-c", "safe.directory=*", "submodule", "update", "--init", "--recursive"]
            try:
                sub_proc = await asyncio.create_subprocess_exec(
                    *sub_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=assistant_dir,
                    env=env
                )
                await asyncio.wait_for(sub_proc.communicate(), timeout=90.0)
                await process_manager.broadcast_log("[自动更新] 子模块同步更新完成", "stdout")
            except Exception as se:
                await process_manager.broadcast_log(f"[自动更新] 子模块同步跳过: {se}", "stderr")

            cfg = load_webui_config()
            if cfg.get("onebot_enabled") and cfg.get("onebot_notify_update", True):
                asyncio.create_task(send_onebot_message(
                    "【三月七小助手】代码更新成功",
                    f"最新代码已拉取完成：\n{out_msg}"
                ))
            return True, out_msg or "更新拉取成功"
        else:
            err = f"git pull 执行失败 (退出码 {proc.returncode}):\n{out_msg}"
            await process_manager.broadcast_log(f"[自动更新] {err}", "error")
            cfg = load_webui_config()
            if cfg.get("onebot_enabled") and cfg.get("onebot_notify_update", True):
                asyncio.create_task(send_onebot_message(
                    "【三月七小助手】代码更新失败",
                    f"git pull 发生异常 (退出码 {proc.returncode})：\n{out_msg}"
                ))
            return False, err
    except asyncio.TimeoutError:
        err = "执行 git pull 操作超时 (90秒)"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        return False, err
    except FileNotFoundError:
        err = "系统中未找到 git 命令，请确认已安装 Git 并配置到环境变量 PATH 中"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        return False, err
    except Exception as e:
        err = f"执行更新发生异常: {e}"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        return False, err

async def check_update_info() -> Dict[str, Any]:
    """检测版本更新信息"""
    assistant_dir = get_assistant_dir()
    is_git = os.path.isdir(os.path.join(assistant_dir, ".git"))
    current_ver = read_assistant_version(assistant_dir)

    has_update = False
    latest_ver = current_ver
    release_note = ""
    err_msg = None

    if is_git:
        try:
            # 异步执行 git remote update 检查上游
            proc = await asyncio.create_subprocess_exec(
                "git", "-c", "safe.directory=*", "status", "-uno",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=assistant_dir
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
            status_text = stdout.decode("utf-8", errors="replace")
            if "behind" in status_text.lower() or "可快进" in status_text:
                has_update = True
                latest_ver = "最新版本可用"
                release_note = "远端仓库有更新可拉取"
        except Exception as e:
            err_msg = str(e)

    return {
        "current_version": current_ver,
        "latest_version": latest_ver,
        "has_update": has_update,
        "release_note": release_note,
        "is_git_repo": is_git,
        "error": err_msg
    }

async def auto_update_loop():
    """后台定时检查并自动拉取更新"""
    await asyncio.sleep(10)
    while True:
        try:
            cfg = load_webui_config()
            if cfg.get("auto_update_enabled", True):
                info = await check_update_info()
                if info.get("has_update") and info.get("is_git_repo"):
                    await process_manager.broadcast_log(
                        f"[自动更新] 检测到远端有更新，自动执行 git pull...",
                        "system"
                    )
                    await run_git_pull()
        except Exception as e:
            print(f"[AutoUpdate] 检查更新异常: {e}")
        # 每 6 小时检查一次
        await asyncio.sleep(6 * 3600)
