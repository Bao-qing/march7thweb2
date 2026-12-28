import os
import re
import asyncio
import aiohttp
from datetime import datetime, timedelta
from typing import Dict, Any, List, Tuple
from .config import get_assistant_dir, load_webui_config, read_assistant_version
from .process_manager import process_manager
from .notifier import dispatch_webui_notifications

# 强制 git 使用英文输出与禁交互：
#   - LC_ALL/LANG=C 避免中文 locale 下靠关键词解析输出（旧实现正是因此失效）
#   - GIT_TERMINAL_PROMPT/GIT_ASKPASS 避免凭据缺失时卡住等待输入
_GIT_ENV_OVERRIDES = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "echo",
    "LC_ALL": "C",
    "LANG": "C",
    "PYTHONIOENCODING": "utf-8",
}

# 版本基准：官方仓库的 GitHub Release（与官方 GUI 的检查更新同源）
UPDATE_REPO = "moesnow/March7thAssistant"
GITHUB_RELEASE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"

# 匹配 v2026.10.3 / 2026.10.3 / v2026.9.26-beta 之类
_VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)(?:[-+](.+))?$")

def parse_version(text: str) -> Tuple[Tuple[int, ...], str]:
    """解析版本号为 (数字段元组, 预发布标识)。无法解析时返回 ((), "")。"""
    m = _VERSION_RE.match(str(text or "").strip())
    if not m:
        return (), ""
    return tuple(int(x) for x in m.group(1).split(".")), (m.group(2) or "")

def compare_versions(a: str, b: str) -> int:
    """比较版本号：a>b 返回 1，a<b 返回 -1，相等或无法解析返回 0。"""
    nums_a, pre_a = parse_version(a)
    nums_b, pre_b = parse_version(b)
    if not nums_a or not nums_b:
        return 0

    width = max(len(nums_a), len(nums_b))
    va = nums_a + (0,) * (width - len(nums_a))
    vb = nums_b + (0,) * (width - len(nums_b))
    if va != vb:
        return 1 if va > vb else -1

    # 数字段相同：带预发布后缀的低于正式版（1.0-beta < 1.0）
    if bool(pre_a) != bool(pre_b):
        return -1 if pre_a else 1
    if pre_a != pre_b:
        return 1 if pre_a > pre_b else -1
    return 0

async def _fetch_latest_release() -> Dict[str, Any]:
    """查询官方仓库最新 release（不含预发布版）。失败时返回 {"error": ...}。"""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "March7thAssistant-WebUI",
    }
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(GITHUB_RELEASE_API, headers=headers) as resp:
            if resp.status == 404:
                return {"error": f"官方仓库没有可用的 release（{UPDATE_REPO}）"}
            if resp.status == 403:
                return {"error": "GitHub API 访问受限（可能触发速率限制），请稍后再试"}
            if resp.status != 200:
                return {"error": f"GitHub API 返回 HTTP {resp.status}"}
            data = await resp.json(content_type=None)

    if not isinstance(data, dict):
        return {"error": "GitHub 返回内容格式异常"}
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return {"error": "GitHub 返回的 release 缺少 tag_name"}
    return {
        "tag": tag,
        "note": str(data.get("body") or "").strip(),
        "url": str(data.get("html_url") or ""),
        "published_at": str(data.get("published_at") or ""),
        "prerelease": bool(data.get("prerelease")),
    }

async def _run_git(args: List[str], cwd: str, timeout: float = 60.0) -> Tuple[int, str, str]:
    """执行 git 子命令，返回 (退出码, stdout, stderr)。"""
    env = os.environ.copy()
    env.update(_GIT_ENV_OVERRIDES)
    proc = await asyncio.create_subprocess_exec(
        "git", "-c", "safe.directory=*", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    except asyncio.CancelledError:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    return proc.returncode, stdout.decode("utf-8", errors="replace"), stderr.decode("utf-8", errors="replace")

def _is_git_repo(path: str) -> bool:
    """.git 既可能是目录，也可能是 worktree/submodule 的 gitfile，两种都算仓库"""
    return os.path.exists(os.path.join(path, ".git"))

def _notify_update(ok: bool, detail: str):
    """把更新结果推送到已启用的通知渠道（OneBot / QQ 官方机器人）"""
    dispatch_webui_notifications(
        "update",
        "【三月七小助手】代码更新成功" if ok else "【三月七小助手】代码更新失败",
        f"{'最新代码已拉取完成' if ok else '更新失败'}：\n{detail}",
    )

async def run_git_pull() -> Tuple[bool, str]:
    """在三月七小助手目录安全执行 git pull 以及 submodule 更新"""
    assistant_dir = get_assistant_dir()
    if not assistant_dir:
        msg = "未配置有效的三月七小助手目录，无法执行更新"
        await process_manager.broadcast_log(f"[自动更新] {msg}", "error")
        _notify_update(False, msg)
        return False, msg
    if not _is_git_repo(assistant_dir):
        msg = f"目录 {assistant_dir} 不是 Git 仓库，无法执行 git pull"
        await process_manager.broadcast_log(f"[自动更新] {msg}", "stderr")
        _notify_update(False, msg)
        return False, msg

    await process_manager.broadcast_log(f"[自动更新] 开始在 {assistant_dir} 执行 git pull 拉取最新代码...", "system")

    try:
        code, stdout, stderr = await _run_git(["pull"], assistant_dir, timeout=90.0)
        out_msg = (stdout + "\n" + stderr).strip()

        if code == 0:
            await process_manager.broadcast_log(f"[自动更新] git pull 执行完成:\n{out_msg}", "stdout")
            # 尝试同步子模块
            try:
                await _run_git(["submodule", "update", "--init", "--recursive"], assistant_dir, timeout=90.0)
                await process_manager.broadcast_log("[自动更新] 子模块同步更新完成", "stdout")
            except Exception as se:
                await process_manager.broadcast_log(f"[自动更新] 子模块同步跳过: {se}", "stderr")

            _notify_update(True, out_msg)
            return True, out_msg or "更新拉取成功"
        else:
            err = f"git pull 执行失败 (退出码 {code}):\n{out_msg}"
            await process_manager.broadcast_log(f"[自动更新] {err}", "error")
            _notify_update(False, err)
            return False, err
    except asyncio.TimeoutError:
        err = "执行 git pull 操作超时 (90秒)"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        _notify_update(False, err)
        return False, err
    except FileNotFoundError:
        err = "系统中未找到 git 命令，请确认已安装 Git 并配置到环境变量 PATH 中"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        _notify_update(False, err)
        return False, err
    except Exception as e:
        err = f"执行更新发生异常: {e}"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        _notify_update(False, err)
        return False, err

async def _run_custom_update(command: str) -> Tuple[bool, str]:
    """在三月七小助手目录执行自定义更新命令（交由系统 shell 解释）"""
    assistant_dir = get_assistant_dir()
    if not assistant_dir:
        err = "未配置有效的三月七小助手目录，无法执行自定义更新命令"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        _notify_update(False, err)
        return False, err
    await process_manager.broadcast_log(f"[自动更新] 执行自定义更新命令: {command}", "system")

    env = os.environ.copy()
    env.update(_GIT_ENV_OVERRIDES)

    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=assistant_dir,
            env=env
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300.0)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            raise
    except asyncio.TimeoutError:
        err = "自定义更新命令执行超时 (300秒)"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        _notify_update(False, err)
        return False, err
    except Exception as e:
        err = f"执行自定义更新命令发生异常: {e}"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        _notify_update(False, err)
        return False, err

    out_msg = (stdout.decode("utf-8", errors="replace") + "\n" + stderr.decode("utf-8", errors="replace")).strip()

    if proc.returncode == 0:
        await process_manager.broadcast_log(f"[自动更新] 自定义更新命令执行完成:\n{out_msg}", "stdout")
        _notify_update(True, out_msg)
        return True, out_msg or "自定义更新命令执行成功"

    err = f"自定义更新命令失败 (退出码 {proc.returncode}):\n{out_msg}"
    await process_manager.broadcast_log(f"[自动更新] {err}", "error")
    _notify_update(False, err)
    return False, err

async def run_update() -> Tuple[bool, str]:
    """执行更新：配置了自定义更新命令就用它，否则回退到默认的 git pull。"""
    command = str(load_webui_config().get("update_command") or "").strip()
    if command:
        return await _run_custom_update(command)
    return await run_git_pull()

async def check_update_info() -> Dict[str, Any]:
    """检测三月七小助手是否有官方新版本。

    版本基准为官方仓库的 GitHub Release（与官方 GUI 的检查更新同源），
    本地版本读 assets/config/version.txt。
    刻意不依赖本地 git 上游：fork 部署的上游往往停在旧版本，靠 git 永远看不到官方发布。
    """
    assistant_dir = get_assistant_dir()
    current_ver = read_assistant_version(assistant_dir)

    info: Dict[str, Any] = {
        "current_version": current_ver,
        "latest_version": current_ver,
        "has_update": False,
        "release_note": "",
        "release_url": "",
        "published_at": "",
        "repo": UPDATE_REPO,
        "assistant_dir": assistant_dir,
        "is_git_repo": _is_git_repo(assistant_dir) if assistant_dir else False,
        "error": None,
    }

    if not assistant_dir:
        info["error"] = "未配置有效的三月七小助手目录，请先在「设置中心 → WebUI 服务设置」中配置"
        return info

    if not current_ver:
        info["error"] = f"未在三月七小助手目录中找到版本文件：{os.path.join(assistant_dir, 'assets', 'config', 'version.txt')}"
        return info

    try:
        release = await _fetch_latest_release()
    except asyncio.TimeoutError:
        info["error"] = "连接 GitHub 超时（20 秒），请检查网络或代理设置"
        return info
    except aiohttp.ClientError as e:
        info["error"] = f"访问 GitHub 失败: {e}"
        return info
    except Exception as e:
        info["error"] = f"检查更新异常: {e}"
        return info

    if release.get("error"):
        info["error"] = release["error"]
        return info

    tag = release["tag"]
    info["latest_version"] = tag
    info["release_note"] = (release.get("note") or "")[:2000]
    info["release_url"] = release.get("url") or ""
    info["published_at"] = release.get("published_at") or ""

    if compare_versions(tag, current_ver) > 0:
        info["has_update"] = True

    return info

def _seconds_until(hhmm: str) -> float:
    """距下一个 HH:MM 时刻的秒数（今天已过则算到明天）。"""
    try:
        parts = str(hhmm or "").split(":")
        hour, minute = int(parts[0]), int(parts[1])
    except (ValueError, IndexError):
        hour, minute = 8, 0
    hour = max(0, min(23, hour))
    minute = max(0, min(59, minute))

    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max(60.0, (target - now).total_seconds())

def _next_update_delay() -> float:
    """按配置计算下一次自动检查的等待秒数。"""
    cfg = load_webui_config()
    interval = str(cfg.get("auto_update_interval") or "6h").strip().lower()
    if interval == "daily":
        return _seconds_until(cfg.get("auto_update_time") or "08:00")
    try:
        hours = int(interval.rstrip("h"))
    except ValueError:
        hours = 6
    return max(1, min(24, hours)) * 3600

async def auto_update_loop():
    """后台定时检查并按配置执行更新"""
    await asyncio.sleep(10)
    while True:
        try:
            cfg = load_webui_config()
            if cfg.get("auto_update_enabled", True):
                info = await check_update_info()
                # 非 Git 部署也可以靠自定义更新命令更新
                can_update = bool(info.get("is_git_repo")) or bool(str(cfg.get("update_command") or "").strip())
                if info.get("has_update") and not info.get("error") and can_update:
                    await process_manager.broadcast_log(
                        f"[自动更新] 检测到新版本 {info.get('latest_version')}，自动执行更新...",
                        "system"
                    )
                    await run_update()
        except Exception as e:
            print(f"[AutoUpdate] 检查更新异常: {e}")
        # 等待时长由 auto_update_interval / auto_update_time 决定
        await asyncio.sleep(_next_update_delay())
