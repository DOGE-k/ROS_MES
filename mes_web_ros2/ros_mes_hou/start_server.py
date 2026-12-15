#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ROS2 后端启动脚本：监听 0.0.0.0:8000。

等价于 `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000`（不带 --reload）。
2026-12-15 起删除 ROS1 时代针对 Python 3.8 / 旧 OpenSSL 的 cryptography 兼容补丁：
本线依赖 cryptography 48.x 与 pydantic 2.x，不存在该场景。
"""

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)
