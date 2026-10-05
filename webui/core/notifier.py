import aiohttp
from typing import Dict, Any, Tuple, Optional
from .config import load_webui_config, save_webui_config
from .yaml_config import load_march7th_config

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
    m7a_cfg = load_march7th_config()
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
