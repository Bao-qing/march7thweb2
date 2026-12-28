from aiohttp import web

from .assistant_data import load_channel_tutorials, load_notify_providers


async def handle_notify_tutorial(request: web.Request):
    """直接从三月七小助手目录读取指定推送渠道的官方 HTML 配置教程。"""
    provider_id = request.match_info.get("provider", "").strip().lower()
    if not provider_id:
        return web.json_response({"code": 1, "message": "缺少推送渠道标识"}, status=400)

    try:
        providers = load_notify_providers()
    except FileNotFoundError as e:
        return web.json_response({"code": 1, "message": str(e)}, status=404)
    except (ValueError, OSError) as e:
        return web.json_response({"code": 1, "message": str(e)}, status=500)

    provider_map = {p["id"]: p for p in providers}
    if provider_id not in provider_map:
        return web.json_response({"code": 1, "message": f"未知的推送渠道: {provider_id}"}, status=404)

    try:
        tutorials = load_channel_tutorials()
    except FileNotFoundError as e:
        return web.json_response({"code": 1, "message": str(e)}, status=404)
    except (ValueError, OSError) as e:
        return web.json_response({"code": 1, "message": str(e)}, status=500)

    html = tutorials.get(provider_id, "")
    disp = provider_map[provider_id].get("display_name", provider_id)
    if not html:
        return web.json_response({
            "code": 1,
            "message": f"三月七小助手的推送教程中未包含渠道「{disp}」的说明"
        }, status=404)

    return web.json_response({
        "code": 0,
        "data": {
            "provider": provider_id,
            "display_name": disp,
            "tutorial_html": html
        }
    })
