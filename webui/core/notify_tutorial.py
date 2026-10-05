import json
from aiohttp import web

from ..core.yaml_config import NOTIFY_PROVIDERS

async def handle_notify_tutorial(request: web.Request):
    """返回指定推送渠道的官方 HTML 配置教程内容。"""
    provider_id = request.match_info.get("provider", "").strip().lower()
    valid_ids = {p["id"] for p in NOTIFY_PROVIDERS}
    if provider_id not in valid_ids:
        return web.json_response({"code": 1, "message": "未知的推送渠道"}, status=404)

    try:
        import os
        from ..core.config import RESOURCES_DIR, WEBUI_ROOT

        candidates = [
            os.path.join(RESOURCES_DIR, "config", "notify_tutorials.json"),
            os.path.join(WEBUI_ROOT, "scratch", "notify_meta_raw.json"),
        ]

        for p in candidates:
            if os.path.isfile(p):
                with open(p, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                entry = meta.get(provider_id)
                if isinstance(entry, dict):
                    t = entry.get("tutorial_html") or entry.get("tutorial") or ""
                    disp = entry.get("display_name", provider_id)
                    if t:
                        return web.json_response({
                            "code": 0,
                            "data": {
                                "provider": provider_id,
                                "display_name": disp,
                                "tutorial_html": t
                            }
                        })
    except Exception as e:
        print(f"[NotifyTutorial] 加载教程异常: {e}")

    return web.json_response({
        "code": 0,
        "data": {
            "provider": provider_id,
            "display_name": provider_id,
            "tutorial_html": "<p>暂无该渠道的详细教程。</p>"
        }
    })
