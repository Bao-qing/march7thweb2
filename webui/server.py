import os
import json
import asyncio
from aiohttp import web
from typing import Dict, Any

from .core.config import (
    WEBUI_ROOT, STATIC_DIR, RESOURCES_DIR,
    load_webui_config, save_webui_config,
    get_assistant_dir, detect_assistant_mode, build_dir_info
)
from .core.auth import (
    is_auth_enabled, verify_password,
    verify_token, extract_token_from_request
)
from .core.yaml_config import (
    load_march7th_config, save_march7th_config,
    save_single_config, load_instance_names, get_config_summary
)
from .core.process_manager import (
    process_manager, get_tasks_metadata,
    is_cloud_game_running, get_cloud_game_processes, kill_cloud_game
)
from .core.scheduler import scheduler
from .core.updater import check_update_info, run_update, auto_update_loop
from .core.notifier import (
    send_onebot_message,
    import_onebot_from_march7th,
    send_qqbot_message,
    import_qqbot_from_march7th,
    QQBOT_BIND_TIMEOUT,
)
from .core.notify_tutorial import handle_notify_tutorial
from .core.onebot_receiver import handle_onebot_request, onebot_receiver
from .core.qqbot_receiver import (
    qqbot_receiver,
    sync_qqbot_shortcuts,
    clear_qqbot_shortcuts,
)

# ===================== HTTP 认证中间件 =====================
@web.middleware
async def auth_middleware(request: web.Request, handler):
    path = request.path
    # 白名单免认证路径
    if (
        path in ("/", "/api/auth/login", "/api/auth/status", "/api/onebot/webhook", "/onebot")
        or path.startswith("/assets/")
        or path.startswith("/static/")
    ):
        return await handler(request)

    if is_auth_enabled():
        token = extract_token_from_request(
            request.headers,
            request.cookies,
            request.query
        )
        if not verify_token(token):
            return web.json_response({
                "code": 401,
                "message": "未授权访问，请先登录 WebUI",
                "auth_required": True
            }, status=401)

    return await handler(request)

# ===================== 路由处理函数 =====================

async def handle_index(request: web.Request):
    index_path = os.path.join(STATIC_DIR, "index.html")
    if not os.path.isfile(index_path):
        return web.Response(text="index.html not found", status=404)
    return web.FileResponse(index_path, headers={"Cache-Control": "no-cache"})

async def handle_assets(request: web.Request):
    rel_path = request.match_info.get("path", "").lstrip("/\\")
    root = os.path.abspath(RESOURCES_DIR)
    full_path = os.path.abspath(os.path.join(root, rel_path))
    # 归一化后按目录边界比较：既挡住 ../ 越权，也避免 resources_xxx 这类同前缀目录被误放行
    norm_root = os.path.normcase(root) + os.sep
    if not os.path.normcase(full_path).startswith(norm_root):
        raise web.HTTPForbidden()
    if not os.path.isfile(full_path):
        raise web.HTTPNotFound()
    return web.FileResponse(full_path)

# ---- 认证 API ----
async def handle_auth_status(request: web.Request):
    auth_req = is_auth_enabled()
    token = extract_token_from_request(request.headers, request.cookies, request.query)
    logged_in = verify_token(token) if auth_req else True
    return web.json_response({
        "code": 0,
        "data": {
            "auth_required": auth_req,
            "logged_in": logged_in
        }
    })

async def handle_auth_login(request: web.Request):
    if not is_auth_enabled():
        return web.json_response({"code": 0, "message": "无需认证", "data": {"token": ""}})
    try:
        data = await request.json()
    except Exception:
        data = {}
    password = str(data.get("password") or "")
    if not verify_password(password):
        return web.json_response({"code": 1, "message": "访问密码错误，拒绝登录"}, status=401)

    # 会话有效时长（天）由 session_days 配置决定，限制在 1~365 天
    days = load_webui_config().get("session_days")
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(365, days))

    # 密码直签直用：Token 即密码本身
    resp = web.json_response({
        "code": 0,
        "message": "登录成功",
        "data": {"token": password}
    })
    resp.set_cookie("m7a_session", password, max_age=days * 86400, path="/")
    return resp

async def handle_auth_logout(request: web.Request):
    resp = web.json_response({"code": 0, "message": "已安全退出登录"})
    resp.del_cookie("m7a_session", path="/")
    return resp

# ---- 进程与任务控制 API ----
async def handle_status(request: web.Request):
    return web.json_response({
        "code": 0,
        "data": process_manager.get_status()
    })

async def handle_tasks_list(request: web.Request):
    try:
        tasks = get_tasks_metadata()
    except FileNotFoundError as e:
        return web.json_response({"code": 1, "message": str(e)}, status=404)
    except (ValueError, OSError) as e:
        return web.json_response({"code": 1, "message": str(e)}, status=500)
    return web.json_response({
        "code": 0,
        "data": tasks
    })

async def handle_task_start(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    task_name = str(data.get("task") or "main").strip()
    success, msg = await process_manager.start_task(task_name)
    return web.json_response({
        "code": 0 if success else 1,
        "message": msg
    })

async def handle_task_stop(request: web.Request):
    success, msg = await process_manager.stop_task()
    return web.json_response({
        "code": 0 if success else 1,
        "message": msg
    })

# ---- 实时日志流 SSE ----
async def handle_logs_stream(request: web.Request):
    resp = web.StreamResponse(
        status=200,
        reason="OK",
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
    await resp.prepare(request)

    queue = asyncio.Queue()
    # 先发送已有日志缓存
    for item in process_manager.logs[-200:]:
        payload = f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
        await resp.write(payload.encode("utf-8"))

    process_manager.subscribers.add(queue)
    try:
        while True:
            item = await queue.get()
            payload = f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
            await resp.write(payload.encode("utf-8"))
    except (asyncio.CancelledError, ConnectionResetError):
        pass
    finally:
        process_manager.subscribers.discard(queue)

    return resp

# ---- 三月七小助手 config.yaml 管理 ----
async def handle_get_config(request: web.Request):
    try:
        summary = get_config_summary()
    except FileNotFoundError as e:
        return web.json_response({"code": 1, "message": str(e)}, status=404)
    except (ValueError, OSError) as e:
        return web.json_response({"code": 1, "message": str(e)}, status=500)
    return web.json_response({
        "code": 0,
        "data": summary
    })

async def handle_save_config(request: web.Request):
    try:
        updates = await request.json()
    except Exception as e:
        return web.json_response({"code": 1, "message": f"参数格式错误: {e}"})
    if not isinstance(updates, dict):
        return web.json_response({"code": 1, "message": "请求体必须为 JSON 键值对对象"})
    ok, msg = save_march7th_config(updates)
    return web.json_response({"code": 0 if ok else 1, "message": msg})

async def handle_save_config_item(request: web.Request):
    try:
        try:
            data = await request.json()
        except Exception:
            text = await request.text()
            data = json.loads(text.replace("'", '"'))

        key = str(data.get("key") or "").strip()
        val = data.get("value")
        val_type = str(data.get("type") or "str").strip()
        if not key:
            return web.json_response({"code": 1, "message": "配置键名不能为空"})

        ok, msg = save_single_config(key, val, val_type)
        return web.json_response({"code": 0 if ok else 1, "message": msg})
    except Exception as e:
        return web.json_response({"code": 1, "message": f"修改配置失败: {e}"})

async def handle_instance_names(request: web.Request):
    try:
        data = load_instance_names()
    except FileNotFoundError as e:
        return web.json_response({"code": 1, "message": str(e)}, status=404)
    except (ValueError, OSError) as e:
        return web.json_response({"code": 1, "message": str(e)}, status=500)
    return web.json_response({"code": 0, "data": data})

# ---- 定时任务 API ----
async def handle_schedules_list(request: web.Request):
    scheduler.refresh_next_runs()
    is_running = process_manager.is_running()
    return web.json_response({
        "code": 0,
        "data": {
            "tasks": scheduler.tasks,
            "history": scheduler.history[-50:][::-1],
            "is_running": is_running
        }
    })

async def handle_schedule_create(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"code": 1, "message": "参数格式错误"})
    task = scheduler.add_task(data)
    return web.json_response({"code": 0, "message": "定时任务已创建", "data": task})

async def handle_schedule_update(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"code": 1, "message": "参数格式错误"})
    task_id = str(data.get("id") or "").strip()
    task = scheduler.update_task(task_id, data)
    if not task:
        return web.json_response({"code": 1, "message": "未找到指定的定时任务"})
    return web.json_response({"code": 0, "message": "定时任务已更新", "data": task})

async def handle_schedule_delete(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"code": 1, "message": "参数格式错误"})
    task_id = str(data.get("id") or "").strip()
    if scheduler.delete_task(task_id):
        return web.json_response({"code": 0, "message": "定时任务已删除"})
    return web.json_response({"code": 1, "message": "未找到指定的定时任务"})

async def handle_schedule_toggle(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"code": 1, "message": "参数格式错误"})
    task_id = str(data.get("id") or "").strip()
    enabled = data.get("enabled")
    task = scheduler.toggle_task(task_id, enabled)
    if not task:
        return web.json_response({"code": 1, "message": "未找到指定的定时任务"})
    status_text = "已启用" if task["enabled"] else "已停用"
    return web.json_response({"code": 0, "message": status_text, "data": task})

async def handle_schedule_run_now(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"code": 1, "message": "参数格式错误"})
    task_id = str(data.get("id") or "").strip()
    for t in scheduler.tasks:
        if t["id"] == task_id:
            asyncio.create_task(scheduler.execute(t))
            return web.json_response({"code": 0, "message": "已触发定时任务执行"})
    return web.json_response({"code": 1, "message": "未找到指定的定时任务"})

# ---- WebUI 服务设置 API ----
async def handle_get_webui_config(request: web.Request):
    cfg = load_webui_config()
    safe = dict(cfg)
    safe.pop("schedules", None)
    safe["has_password"] = bool(safe.get("password"))
    safe["password"] = "******" if safe.get("password") else ""
    assistant_dir = get_assistant_dir()
    safe["effective_assistant_dir"] = assistant_dir
    safe["mode"] = detect_assistant_mode(assistant_dir)
    safe["dir_info"] = build_dir_info(
        assistant_dir,
        is_default=not bool(str(cfg.get("assistant_dir") or "").strip())
    )
    safe["onebot_server_status"] = onebot_receiver.get_status()
    safe["qqbot_receiver_status"] = qqbot_receiver.get_status()
    return web.json_response({"code": 0, "data": safe})

async def handle_check_assistant_dir(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    target = str(data.get("path") or "").strip()
    if not target:
        return web.json_response({
            "code": 0,
            "data": build_dir_info(get_assistant_dir(), is_default=True)
        })
    if not os.path.exists(target):
        return web.json_response({"code": 1, "message": "该路径不存在，请检查文件夹地址是否正确"})
    if not os.path.isdir(target):
        return web.json_response({"code": 1, "message": "该路径不是文件夹"})
    return web.json_response({"code": 0, "data": build_dir_info(target)})

async def handle_save_webui_config(request: web.Request):
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"code": 1, "message": f"参数格式错误: {e}"})

    allowed_keys = (
        "password", "auth_enabled", "host", "port", "max_logs", "session_days",
        "auto_update_enabled", "auto_update_interval", "auto_update_time",
        "update_command", "assistant_dir",
        "onebot_enabled", "onebot_endpoint",
        "onebot_token", "onebot_user_id", "onebot_group_id", "onebot_notify_update",
        "onebot_notify_schedule",
        "qqbot_enabled", "qqbot_command_enabled", "qqbot_appid", "qqbot_client_secret",
        "qqbot_openid", "qqbot_group_openid",
        "qqbot_notify_update", "qqbot_notify_schedule",
        "onebot_server_enabled", "onebot_server_port", "onebot_server_host",
        "onebot_server_secret", "onebot_server_prefix",
        "onebot_server_allowed_users", "onebot_server_allowed_groups",
        "onebot_server_reply_at"
    )
    updates = {}
    for k in allowed_keys:
        if k in data:
            if k == "password":
                if data[k] != "******":
                    updates[k] = str(data[k]).strip()
            elif k in (
                "auth_enabled", "auto_update_enabled", "onebot_enabled",
                "onebot_notify_update", "onebot_notify_schedule",
                "qqbot_enabled", "qqbot_command_enabled", "qqbot_notify_update", "qqbot_notify_schedule",
                "onebot_server_enabled", "onebot_server_reply_at"
            ):
                updates[k] = bool(data[k])
            elif k in ("port", "max_logs", "session_days", "onebot_server_port"):
                try:
                    updates[k] = int(data[k])
                except (ValueError, TypeError):
                    pass
            elif k in (
                "onebot_endpoint", "onebot_token", "onebot_user_id", "onebot_group_id",
                "qqbot_appid", "qqbot_client_secret", "qqbot_openid", "qqbot_group_openid",
                "assistant_dir", "host", "onebot_server_host", "onebot_server_secret",
                "onebot_server_prefix", "onebot_server_allowed_users", "onebot_server_allowed_groups",
                "update_command", "auto_update_interval", "auto_update_time"
            ):
                updates[k] = str(data[k]).strip()

    target_dir = updates.get("assistant_dir")
    if target_dir and not os.path.isdir(target_dir):
        return web.json_response({"code": 1, "message": "指定的三月七小助手文件夹不存在，设置未保存"})

    ok, msg = save_webui_config(updates)
    if ok:
        asyncio.create_task(onebot_receiver.reload())
        asyncio.create_task(qqbot_receiver.reload())
    assistant_dir = get_assistant_dir()
    return web.json_response({
        "code": 0 if ok else 1,
        "message": msg,
        "data": {
            "effective_assistant_dir": assistant_dir,
            "mode": detect_assistant_mode(assistant_dir)
        }
    })

async def handle_check_update(request: web.Request):
    info = await check_update_info()
    return web.json_response({"code": 0, "data": info})

async def handle_execute_update(request: web.Request):
    ok, msg = await run_update()
    return web.json_response({"code": 0 if ok else 1, "message": msg})

async def handle_notify_test(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}

    title = data.get("title", "三月七小助手 - WebUI 测试推送")
    content = data.get("message") or data.get("content") or "三月七小助手 OneBot 机器人推送测试成功 🌸🎉"

    override = {"onebot_enabled": True}
    for k in ("onebot_endpoint", "onebot_token", "onebot_user_id", "onebot_group_id"):
        if k in data and data[k] is not None:
            override[k] = str(data[k]).strip()
    if "endpoint" in data and data["endpoint"] is not None:
        override["onebot_endpoint"] = str(data["endpoint"]).strip()
    if "token" in data and data["token"] is not None:
        override["onebot_token"] = str(data["token"]).strip()
    if "user_id" in data and data["user_id"] is not None:
        override["onebot_user_id"] = str(data["user_id"]).strip()
    if "group_id" in data and data["group_id"] is not None:
        override["onebot_group_id"] = str(data["group_id"]).strip()

    ok, msg = await send_onebot_message(title, content, override_config=override)
    return web.json_response({"code": 0 if ok else 1, "message": msg})

async def handle_notify_import(request: web.Request):
    ok, msg = import_onebot_from_march7th()
    return web.json_response({"code": 0 if ok else 1, "message": msg})

async def handle_qqbot_test(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}

    title = data.get("title", "三月七小助手 - WebUI 测试推送")
    content = data.get("message") or data.get("content") or "三月七小助手 QQ 官方机器人推送测试成功 🌸🎉"

    override = {"qqbot_enabled": True}
    for key in ("qqbot_appid", "qqbot_client_secret", "qqbot_openid", "qqbot_group_openid"):
        if key in data and data[key] is not None:
            override[key] = str(data[key]).strip()
    for short, full in (
        ("appid", "qqbot_appid"),
        ("client_secret", "qqbot_client_secret"),
        ("openid", "qqbot_openid"),
        ("group_openid", "qqbot_group_openid"),
    ):
        if short in data and data[short] is not None:
            override[full] = str(data[short]).strip()

    ok, msg = await send_qqbot_message(title, content, override_config=override)
    return web.json_response({"code": 0 if ok else 1, "message": msg})

async def handle_qqbot_import(request: web.Request):
    ok, msg = import_qqbot_from_march7th()
    if ok:
        asyncio.create_task(qqbot_receiver.reload())
    return web.json_response({"code": 0 if ok else 1, "message": msg})

async def handle_qqbot_status(request: web.Request):
    return web.json_response({"code": 0, "data": qqbot_receiver.get_status()})

async def handle_qqbot_sync_shortcuts(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}

    appid = data.get("appid") if data.get("appid") is not None else data.get("qqbot_appid")
    client_secret = (
        data.get("client_secret")
        if data.get("client_secret") is not None
        else data.get("qqbot_client_secret")
    )
    ok, msg, detail = await sync_qqbot_shortcuts(appid=appid, client_secret=client_secret)
    return web.json_response({"code": 0 if ok else 1, "message": msg, "data": detail})

async def handle_qqbot_clear_shortcuts(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}

    appid = data.get("appid") if data.get("appid") is not None else data.get("qqbot_appid")
    client_secret = (
        data.get("client_secret")
        if data.get("client_secret") is not None
        else data.get("qqbot_client_secret")
    )
    ok, msg = await clear_qqbot_shortcuts(appid=appid, client_secret=client_secret)
    return web.json_response({"code": 0 if ok else 1, "message": msg})

_qqbot_bind_lock = asyncio.Lock()

async def handle_qqbot_bind(request: web.Request):
    try:
        data = await request.json()
    except Exception:
        data = {}

    cfg = load_webui_config()
    appid = str(data.get("appid") if data.get("appid") is not None else cfg.get("qqbot_appid") or "").strip()
    client_secret = str(
        data.get("client_secret") if data.get("client_secret") is not None else cfg.get("qqbot_client_secret") or ""
    ).strip()
    mode = str(data.get("mode") or "").strip().lower()
    verify_code = str(data.get("verify_code") or "").strip() or None
    save_to_webui = bool(data.get("save", False))

    if mode not in ("user", "group"):
        return web.json_response({"code": 1, "message": "绑定类型无效，请选择 user 或 group"})
    if not appid or not client_secret:
        return web.json_response({"code": 1, "message": "请先填写机器人 AppID 与 AppSecret"})

    if _qqbot_bind_lock.locked():
        return web.json_response({"code": 1, "message": "已有绑定监听正在进行中，请等待完成或超时后再试"}, status=409)

    async with _qqbot_bind_lock:
        ok, result = await qqbot_receiver.capture_openid(
            appid=appid,
            client_secret=client_secret,
            mode=mode,
            verify_code=verify_code,
            timeout=QQBOT_BIND_TIMEOUT,
        )
    if not ok:
        return web.json_response({"code": 1, "message": result})

    key = "qqbot_openid" if mode == "user" else "qqbot_group_openid"
    if save_to_webui:
        save_webui_config({
            "qqbot_appid": appid,
            "qqbot_client_secret": client_secret,
            key: result,
        })
        asyncio.create_task(qqbot_receiver.reload())
    return web.json_response({
        "code": 0,
        "message": "绑定成功",
        "data": {"mode": mode, "key": key, "value": result},
    })

# ---- 云游戏 API ----
async def handle_cloud_game_status(request: web.Request):
    return web.json_response({
        "code": 0,
        "data": {
            "running": is_cloud_game_running(),
            "processes": len(get_cloud_game_processes())
        }
    })

async def handle_cloud_game_launch(request: web.Request):
    if is_cloud_game_running():
        return web.json_response({"code": 0, "message": "云游戏已在运行中"})
    success, msg = await process_manager.start_task("game")
    return web.json_response({"code": 0 if success else 1, "message": msg})

async def handle_cloud_game_stop(request: web.Request):
    count = kill_cloud_game()
    if process_manager.current_task == "game":
        await process_manager.stop_task()
    return web.json_response({
        "code": 0,
        "message": f"已成功停止云游戏进程 ({count} 个进程关闭)"
    })

# ===================== 应用初始化与服务启动 =====================
def create_app() -> web.Application:
    app = web.Application(middlewares=[auth_middleware])

    # 注册路由
    app.router.add_get("/", handle_index)
    app.router.add_get("/assets/{path:.*}", handle_assets)
    app.router.add_static("/static/", path=STATIC_DIR, name="static")

    # API 路由
    app.router.add_get("/api/auth/status", handle_auth_status)
    app.router.add_post("/api/auth/login", handle_auth_login)
    app.router.add_post("/api/auth/logout", handle_auth_logout)

    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/tasks", handle_tasks_list)
    app.router.add_post("/api/tasks/start", handle_task_start)
    app.router.add_post("/api/tasks/stop", handle_task_stop)
    app.router.add_get("/api/logs/stream", handle_logs_stream)

    app.router.add_get("/api/config", handle_get_config)
    app.router.add_post("/api/config", handle_save_config)
    app.router.add_post("/api/config/item", handle_save_config_item)
    app.router.add_get("/api/instance_names", handle_instance_names)

    app.router.add_get("/api/schedules", handle_schedules_list)
    app.router.add_post("/api/schedules", handle_schedule_create)
    app.router.add_post("/api/schedules/update", handle_schedule_update)
    app.router.add_post("/api/schedules/delete", handle_schedule_delete)
    app.router.add_post("/api/schedules/toggle", handle_schedule_toggle)
    app.router.add_post("/api/schedules/run", handle_schedule_run_now)

    app.router.add_get("/api/webui/config", handle_get_webui_config)
    app.router.add_post("/api/webui/config", handle_save_webui_config)
    app.router.add_post("/api/webui/check_dir", handle_check_assistant_dir)
    app.router.add_get("/api/webui/check_update", handle_check_update)
    app.router.add_post("/api/webui/execute_update", handle_execute_update)
    app.router.add_post("/api/webui/notify/test", handle_notify_test)
    app.router.add_post("/api/webui/notify/import_config", handle_notify_import)
    app.router.add_post("/api/webui/notify/qqbot/test", handle_qqbot_test)
    app.router.add_post("/api/webui/notify/qqbot/import_config", handle_qqbot_import)
    app.router.add_post("/api/webui/notify/qqbot/bind", handle_qqbot_bind)
    app.router.add_get("/api/webui/notify/qqbot/status", handle_qqbot_status)
    app.router.add_post("/api/webui/notify/qqbot/sync_shortcuts", handle_qqbot_sync_shortcuts)
    app.router.add_post("/api/webui/notify/qqbot/clear_shortcuts", handle_qqbot_clear_shortcuts)

    app.router.add_get("/api/notify/tutorial/{provider}", handle_notify_tutorial)

    # OneBot Webhook 消息接收路由（支持 /api/onebot/webhook 和 /onebot）
    app.router.add_get("/api/onebot/webhook", handle_onebot_request)
    app.router.add_post("/api/onebot/webhook", handle_onebot_request)
    app.router.add_get("/onebot", handle_onebot_request)
    app.router.add_post("/onebot", handle_onebot_request)

    app.router.add_get("/api/cloud_game/status", handle_cloud_game_status)
    app.router.add_post("/api/cloud_game/launch", handle_cloud_game_launch)
    app.router.add_post("/api/cloud_game/stop", handle_cloud_game_stop)

    # 启动后台任务
    async def on_startup(app_instance):
        app_instance["scheduler_task"] = asyncio.create_task(scheduler.run_loop())
        app_instance["updater_task"] = asyncio.create_task(auto_update_loop())
        app_instance["onebot_receiver_task"] = asyncio.create_task(onebot_receiver.start())
        app_instance["qqbot_receiver_task"] = asyncio.create_task(qqbot_receiver.start())

    async def on_cleanup(app_instance):
        if "scheduler_task" in app_instance:
            app_instance["scheduler_task"].cancel()
        if "updater_task" in app_instance:
            app_instance["updater_task"].cancel()
        if "onebot_receiver_task" in app_instance:
            app_instance["onebot_receiver_task"].cancel()
        if "qqbot_receiver_task" in app_instance:
            app_instance["qqbot_receiver_task"].cancel()
        await onebot_receiver.stop()
        await qqbot_receiver.stop()
        if process_manager.process and process_manager.process.returncode is None:
            await process_manager.stop_task()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    return app

def run_server(host: str = "127.0.0.1", port: int = 8080):
    """启动 WebUI HTTP 服务"""
    app = create_app()
    print("=" * 60)
    print(" [March7th Assistant WebUI 2.0] 三月七小助手网页端管理系统")
    print(f" -> WebUI 地址: http://{host}:{port}")
    print(f" -> 小助手目录: {get_assistant_dir() or '未配置（请在 WebUI 设置中指定）'}")
    print("=" * 60)
    web.run_app(app, host=host, port=port)
