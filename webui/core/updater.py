import os
import asyncio
from typing import Dict, Any, List, Tuple
from .config import get_assistant_dir, load_webui_config, read_assistant_version
from .process_manager import process_manager
from .notifier import send_onebot_message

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
    """把更新结果推送到 OneBot（若已启用）"""
    cfg = load_webui_config()
    if not (cfg.get("onebot_enabled") and cfg.get("onebot_notify_update", True)):
        return
    asyncio.create_task(send_onebot_message(
        "【三月七小助手】代码更新成功" if ok else "【三月七小助手】代码更新失败",
        f"{'最新代码已拉取完成' if ok else '更新失败'}：\n{detail}"
    ))

async def run_git_pull() -> Tuple[bool, str]:
    """在三月七小助手目录安全执行 git pull 以及 submodule 更新"""
    assistant_dir = get_assistant_dir()
    if not _is_git_repo(assistant_dir):
        msg = f"目录 {assistant_dir} 不是 Git 仓库，无法执行 git pull"
        await process_manager.broadcast_log(f"[自动更新] {msg}", "stderr")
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
        return False, err
    except FileNotFoundError:
        err = "系统中未找到 git 命令，请确认已安装 Git 并配置到环境变量 PATH 中"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        return False, err
    except Exception as e:
        err = f"执行更新发生异常: {e}"
        await process_manager.broadcast_log(f"[自动更新] {err}", "error")
        return False, err

async def _run_custom_update(command: str) -> Tuple[bool, str]:
    """在三月七小助手目录执行自定义更新命令（交由系统 shell 解释）"""
    assistant_dir = get_assistant_dir()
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
    """检测三月七小助手是否有可拉取的上游更新。

    注意：必须先 `git fetch` 再比较。只跑 `git status` 只会拿本地那份陈旧的
    跟踪引用做比较，除非别处刚好 fetch 过，否则永远报告“已是最新”。
    另外 fetch 必须跟着分支真实配置的上游远端走（上游未必叫 origin），
    否则会去拉一个与比较对象无关的远端，同样永远“落后 0”。
    版本号与提交数均用 rev-list / show 等与语言环境无关的方式获取。
    """
    assistant_dir = get_assistant_dir()
    is_git = _is_git_repo(assistant_dir)
    current_ver = read_assistant_version(assistant_dir)

    info: Dict[str, Any] = {
        "current_version": current_ver,
        "latest_version": current_ver,
        "has_update": False,
        "behind": 0,
        "release_note": "",
        "is_git_repo": is_git,
        "error": None,
    }

    if not is_git:
        info["error"] = "当前小助手不是 Git 仓库部署，无法比对上游版本（安装包部署请手动更新）"
        return info

    # 1) 先确定上游分支及其所属远端。
    #    必须跟着分支真实配置的 upstream 走：上游未必叫 origin（例如 fork 别名 mine），
    #    写死 fetch origin 会去拉一个与比较对象无关的远端，结果永远“落后 0”。
    code, out, _ = await _run_git(
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        assistant_dir, timeout=15.0
    )
    upstream = out.strip() if code == 0 else ""
    remote = ""
    if upstream:
        # 远端名以 branch.<name>.remote 为准（远端名自身可能含斜杠）
        code, branch, _ = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"], assistant_dir, timeout=15.0)
        if code == 0 and branch.strip():
            c, r, _ = await _run_git(
                ["config", "--get", f"branch.{branch.strip()}.remote"], assistant_dir, timeout=15.0
            )
            if c == 0:
                remote = r.strip()
        if not remote or remote == ".":
            # 回退：从上游引用名里取第一段（"mine/main" -> "mine"）
            first = upstream.split("/", 1)[0]
            remote = "" if first == upstream else first

    # 2) 拉取该远端最新引用（只更新远端跟踪引用，不触碰工作区与本地分支）。
    #    没有上游配置时不带远端参数，git 默认取 origin。
    fetch_args = ["fetch", "--prune", "--no-tags", "--quiet"]
    if remote:
        fetch_args.append(remote)
    try:
        code, _, err = await _run_git(fetch_args, assistant_dir, timeout=60.0)
    except asyncio.TimeoutError:
        info["error"] = "连接远端超时（60 秒），请检查网络或 Git 代理配置"
        return info
    except FileNotFoundError:
        info["error"] = "系统中未找到 git 命令，请确认已安装 Git 并配置到环境变量 PATH 中"
        return info
    except Exception as e:
        info["error"] = f"执行 git fetch 异常: {e}"
        return info

    if code != 0:
        info["error"] = f"git fetch 失败：{(err.strip() or '未知错误')[:200]}"
        return info

    # 3) 上游未配置时，回退到缺省的 origin/*
    if not upstream:
        for candidate in ("origin/HEAD", "origin/main", "origin/master"):
            c, _, _ = await _run_git(["rev-parse", "--verify", "--quiet", candidate], assistant_dir, timeout=15.0)
            if c == 0:
                upstream = candidate
                break
    if not upstream:
        info["error"] = "无法确定上游分支（本地分支未设置 upstream）"
        return info
    info["upstream"] = upstream

    # 4) 落后的提交数
    code, out, err = await _run_git(["rev-list", "--count", f"HEAD..{upstream}"], assistant_dir, timeout=15.0)
    if code != 0:
        info["error"] = f"git rev-list 失败：{(err.strip() or '未知错误')[:200]}"
        return info
    try:
        behind = int(out.strip())
    except ValueError:
        behind = 0

    info["behind"] = behind
    if behind <= 0:
        return info

    info["has_update"] = True

    # 5) 上游版本号：优先直接读上游提交里的 version.txt
    upstream_ver = ""
    code, out, _ = await _run_git(
        ["show", f"{upstream}:assets/config/version.txt"], assistant_dir, timeout=15.0
    )
    if code == 0 and out.strip():
        upstream_ver = out.strip().splitlines()[0].strip()

    if upstream_ver and upstream_ver != current_ver:
        info["latest_version"] = upstream_ver
    else:
        # 版本号未变（例如只有 CI/文档提交），退回用提交数表达
        info["latest_version"] = f"{current_ver} (+{behind} 个提交)"

    # 6) 更新说明：上游新增提交标题
    code, out, _ = await _run_git(
        ["log", "--oneline", "--no-decorate", f"HEAD..{upstream}"], assistant_dir, timeout=15.0
    )
    if code == 0:
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        info["release_note"] = "\n".join(lines[:10])

    return info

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
                        "[自动更新] 检测到远端有更新，自动执行更新...",
                        "system"
                    )
                    await run_update()
        except Exception as e:
            print(f"[AutoUpdate] 检查更新异常: {e}")
        # 每 6 小时检查一次
        await asyncio.sleep(6 * 3600)
