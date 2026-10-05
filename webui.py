#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
March7th Assistant WebUI 2.0
三月七小助手 - 网页端管理系统
"""
import os
import sys

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from webui.cli import main

if __name__ == "__main__":
    main()
