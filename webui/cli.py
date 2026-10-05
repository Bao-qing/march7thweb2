#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import argparse

# 确保 Windows 控制台正确使用 UTF-8
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from .core.config import set_cli_override, load_webui_config
from .server import run_server

def main():
    parser = argparse.ArgumentParser(
        description="三月七小助手 - 网页端管理系统 (WebUI 2.0)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument("--host", default=None, help="监听 IP 地址 (如 127.0.0.1 或 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="监听端口 (默认 8088)")
    parser.add_argument("-P", "--password", default=None, help="强制设置 WebUI 访问密码")
    parser.add_argument("--assistant-dir", default=None, help="指定三月七小助手所在目录")
    args = parser.parse_args()

    if args.host:
        set_cli_override("host", args.host)
    if args.port:
        set_cli_override("port", args.port)
    if args.password is not None:
        set_cli_override("password", args.password)
        set_cli_override("auth_enabled", bool(args.password))
    if args.assistant_dir:
        set_cli_override("assistant_dir", os.path.abspath(args.assistant_dir))

    cfg = load_webui_config()
    host = cfg.get("host") or "127.0.0.1"
    port = int(cfg.get("port") or 8088)

    run_server(host=host, port=port)

if __name__ == "__main__":
    main()
